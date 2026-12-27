"""Data inventory, legal holds, tenant-scoped retention, deletion requests, and key rotation."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
import uuid

from sqlalchemy import delete, select

from backend.config import get_settings
from backend.crypto import rotate_sealed, rotate_token
from backend.store import (
    Conversation,
    ConversationMemory,
    DeletionRequest,
    InboundEvent,
    InboundReceipt,
    LegalHold,
    Outbox,
    OutboundMessage,
    RetentionCheckpoint,
    Session,
    TmsRateEvent,
)

logger = logging.getLogger(__name__)
_retention_task: asyncio.Task | None = None

UNRESOLVED_OUTBOX = frozenset({"PENDING", "IN_FLIGHT", "NEEDS_REVIEW", "DEAD_LETTER"})
_SENSITIVE_EVENT_KEYS = frozenset({"transcript_sealed", "sealed", "customer", "reply", "text"})

DATA_INVENTORY = (
    {"category": "transcripts", "classification": "restricted_pii", "default_retention_days": 30,
     "legal_hold_protected": True, "deletion_mode": "scrub_sealed_fields"},
    {"category": "credentials", "classification": "secret", "default_retention_days": 30,
     "legal_hold_protected": True, "deletion_mode": "rotate_or_revoke_with_owner"},
    {"category": "drafts", "classification": "restricted_pii", "default_retention_days": 7,
     "legal_hold_protected": True, "deletion_mode": "clear_pending_draft"},
    {"category": "memory", "classification": "pseudonymous_metadata", "default_retention_days": 7,
     "legal_hold_protected": False, "deletion_mode": "delete_rows"},
    {"category": "outbox", "classification": "operational_audit", "default_retention_days": 90,
     "legal_hold_protected": True, "deletion_mode": "preserve_unresolved_and_audit"},
    {"category": "audit_events", "classification": "operational_audit", "default_retention_days": 365,
     "legal_hold_protected": True, "deletion_mode": "preserve_non_pii_fields"},
    {"category": "observations", "classification": "operational_metadata", "default_retention_days": 90,
     "legal_hold_protected": False, "deletion_mode": "owner_defined"},
    {"category": "inbound_events", "classification": "webhook_dedup", "default_retention_days": 30,
     "legal_hold_protected": True, "deletion_mode": "delete_rows"},
    {"category": "outbound_messages", "classification": "restricted_pii", "default_retention_days": 30,
     "legal_hold_protected": True, "deletion_mode": "redact_terminal_payload"},
    {"category": "logs", "classification": "sanitized_telemetry", "default_retention_days": 30,
     "legal_hold_protected": False, "deletion_mode": "infra_log_expiry"},
    {"category": "backups", "classification": "encrypted_snapshot", "default_retention_days": 30,
     "legal_hold_protected": True, "deletion_mode": "snapshot_expiry_plus_replay_deletions"},
)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _has_active_hold(session, tenant_id: str, conversation_id: str) -> bool:
    return session.scalars(select(LegalHold.id).where(
        LegalHold.tenant_id == tenant_id,
        LegalHold.conversation_id == conversation_id,
        LegalHold.active.is_(True),
    )).first() is not None


def _has_unresolved_outbox(session, conversation_id: str) -> bool:
    return session.scalars(select(Outbox.key).where(
        Outbox.conversation_id == conversation_id,
        Outbox.status.in_(UNRESOLVED_OUTBOX),
    )).first() is not None


def _has_linked_payload(session, conv: Conversation) -> bool:
    outbound = session.scalars(select(OutboundMessage).where(
        OutboundMessage.tenant_id == conv.tenant_id, OutboundMessage.conversation_id == conv.id,
        OutboundMessage.status.in_(["QUEUED", "ACCEPTED", "DELIVERED", "READ", "FAILED", "CANCELLED"]),
    ))
    if any(msg.status == "QUEUED" or msg.payload != {"redacted": True} for msg in outbound):
        return True
    inbound_payloads = session.scalars(select(InboundEvent.payload).where(
        InboundEvent.tenant_id == conv.tenant_id, InboundEvent.conversation_id == conv.id,
        InboundEvent.status.not_in(["persisted", "processing", "routing_review"]),
        InboundEvent.payload.is_not(None),
    ))
    # JSON null may be stored as a JSON value rather than SQL NULL.
    return any(payload is not None for payload in inbound_payloads)


def _scrub_conversation(session, conv: Conversation) -> dict:
    """Scrub sensitive customer text/drafts while preserving opt-out suppression and audit metadata."""
    events_scrubbed = 0
    new_events = []
    for event in conv.events or []:
        if any(key in event for key in _SENSITIVE_EVENT_KEYS):
            events_scrubbed += 1
            cleaned = {k: v for k, v in event.items() if k not in _SENSITIVE_EVENT_KEYS}
            cleaned["redacted"] = True
            new_events.append(cleaned)
        else:
            new_events.append(event)
    if events_scrubbed:
        conv.events = new_events
    draft_cleared = 0
    if conv.pending is not None:
        conv.pending = None
        draft_cleared = 1
    memory_deleted = session.execute(delete(ConversationMemory).where(
        ConversationMemory.tenant_id == conv.tenant_id,
        ConversationMemory.conversation_id == conv.id,
    )).rowcount or 0
    outbound_redacted = 0
    for msg in session.scalars(select(OutboundMessage).where(
        OutboundMessage.tenant_id == conv.tenant_id,
        OutboundMessage.conversation_id == conv.id,
        OutboundMessage.status.in_(["QUEUED", "ACCEPTED", "DELIVERED", "READ", "FAILED", "CANCELLED"]),
    ).with_for_update()):
        if msg.status == "QUEUED":
            msg.status = "CANCELLED"
            msg.error_class = "privacy_redaction"
        if msg.payload != {"redacted": True}:
            msg.payload = {"redacted": True}
            outbound_redacted += 1
    inbound_redacted = 0
    for evt in session.scalars(select(InboundEvent).where(
        InboundEvent.tenant_id == conv.tenant_id, InboundEvent.conversation_id == conv.id,
        InboundEvent.status.not_in(["persisted", "processing", "routing_review"]),
    )):
        if evt.payload is not None:
            evt.payload = None
            inbound_redacted += 1
    return {
        "events_scrubbed": events_scrubbed,
        "draft_cleared": draft_cleared,
        "memory_deleted": memory_deleted,
        "outbound_redacted": outbound_redacted,
        "inbound_redacted": inbound_redacted,
        "suppression_preserved": bool(conv.suppressed),
    }


def create_legal_hold(sessions, tenant_id: str, conversation_id: str, reason_code: str, created_by: str) -> dict:
    with sessions.begin() as session:
        conv = session.get(Conversation, conversation_id)
        if not conv or conv.tenant_id != tenant_id:
            raise LookupError("Conversation not found")
        hold_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        session.add(LegalHold(
            id=hold_id, tenant_id=tenant_id, conversation_id=conversation_id,
            reason_code=reason_code, active=True, created_by=created_by, created_at=now,
        ))
    return {"id": hold_id, "conversation_id": conversation_id, "reason_code": reason_code,
            "active": True, "created_at": now.isoformat()}


def release_legal_hold(sessions, tenant_id: str, hold_id: str) -> dict:
    with sessions.begin() as session:
        hold = session.get(LegalHold, hold_id)
        if not hold or hold.tenant_id != tenant_id:
            raise LookupError("Legal hold not found")
        hold.active = False
        hold.released_at = datetime.now(timezone.utc)
    return {"id": hold_id, "active": False}


def list_legal_holds(sessions, tenant_id: str, active_only: bool = True) -> list[dict]:
    with sessions() as session:
        query = select(LegalHold).where(LegalHold.tenant_id == tenant_id)
        if active_only:
            query = query.where(LegalHold.active.is_(True))
        return [{
            "id": h.id, "conversation_id": h.conversation_id, "reason_code": h.reason_code,
            "active": h.active, "created_by": h.created_by,
            "created_at": h.created_at.isoformat(),
            "released_at": h.released_at.isoformat() if h.released_at else None,
        } for h in session.scalars(query.order_by(LegalHold.created_at.desc()))]


def execute_deletion_request(sessions, tenant_id: str, conversation_id: str, requested_by: str) -> dict:
    req_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    with sessions.begin() as session:
        conv = session.get(Conversation, conversation_id)
        if not conv or conv.tenant_id != tenant_id:
            session.add(DeletionRequest(
                id=req_id, tenant_id=tenant_id, target_id=conversation_id,
                requested_by=requested_by, status="NOT_FOUND", summary={}, created_at=now, completed_at=now,
            ))
            return {"id": req_id, "status": "NOT_FOUND", "summary": {}}
        if _has_active_hold(session, tenant_id, conversation_id):
            session.add(DeletionRequest(
                id=req_id, tenant_id=tenant_id, target_id=conversation_id,
                requested_by=requested_by, status="BLOCKED_LEGAL_HOLD", summary={}, created_at=now, completed_at=now,
            ))
            return {"id": req_id, "status": "BLOCKED_LEGAL_HOLD", "summary": {}}
        unresolved = _has_unresolved_outbox(session, conversation_id)
        summary = _scrub_conversation(session, conv)
        summary["unresolved_outbox_preserved"] = unresolved
        summary["credential_and_identifiers_retained"] = True
        summary["unprocessed_messages_retained"] = bool(session.scalars(select(OutboundMessage.id).where(
            OutboundMessage.tenant_id == tenant_id, OutboundMessage.conversation_id == conversation_id,
            OutboundMessage.status.in_(["QUEUED", "SENDING", "UNKNOWN_NEEDS_REVIEW"]),
        )).first() or session.scalars(select(InboundEvent.provider_event_id).where(
            InboundEvent.tenant_id == tenant_id, InboundEvent.conversation_id == conversation_id,
            InboundEvent.status.in_(["persisted", "processing", "routing_review"]),
        )).first())
        status = "COMPLETED" if any(
            summary[k] for k in ("events_scrubbed", "draft_cleared", "memory_deleted", "outbound_redacted", "inbound_redacted")
        ) else "ALREADY_DELETED"
        session.add(DeletionRequest(
            id=req_id, tenant_id=tenant_id, target_id=conversation_id,
            requested_by=requested_by, status=status, summary=summary, created_at=now, completed_at=now,
        ))
        return {"id": req_id, "status": status, "summary": summary}


def run_retention(
    sessions,
    tenant_id: str,
    *,
    dry_run: bool = True,
    batch_size: int = 100,
    offset: int = 0,
    retention_days: int | None = None,
    now: datetime | None = None,
) -> dict:
    """Tenant-scoped, bounded-batch retention job respecting legal holds and unresolved writes."""
    now = _aware(now or datetime.now(timezone.utc))
    days = max(1, retention_days if retention_days is not None else get_settings().data_retention_days)
    cutoff = now - timedelta(days=days)
    limit = max(1, min(batch_size, 500))
    skip = max(0, offset)
    candidates = 0
    scrubbed = 0
    skipped_hold = 0
    skipped_unresolved = 0
    inbound_pruned = 0
    rate_pruned = 0

    with sessions.begin() as session:
        rows = session.scalars(
            select(Conversation)
            .where(Conversation.tenant_id == tenant_id, Conversation.created_at < cutoff)
            .order_by(Conversation.created_at.asc(), Conversation.id.asc())
            .offset(skip)
            .execution_options(yield_per=100)
        )
        for conv in rows:
            has_pii = bool(conv.pending) or any(
                any(k in e for k in _SENSITIVE_EVENT_KEYS) for e in (conv.events or [])
            )
            if not has_pii:
                has_pii = _has_linked_payload(session, conv)
            if not has_pii:
                continue
            candidates += 1
            if _has_active_hold(session, tenant_id, conv.id):
                skipped_hold += 1
                continue
            if _has_unresolved_outbox(session, conv.id):
                skipped_unresolved += 1
                continue
            scrubbed += 1
            if not dry_run:
                _scrub_conversation(session, conv)
            if scrubbed >= limit:
                break

        expired_inbound = session.scalars(
            select(InboundEvent).where(
                InboundEvent.tenant_id == tenant_id, InboundEvent.received_at < cutoff,
                InboundEvent.status.not_in(["persisted", "processing", "routing_review"]),
            ).order_by(InboundEvent.received_at, InboundEvent.provider_event_id)
             .execution_options(yield_per=100)
        )
        for evt in expired_inbound:
            if evt.conversation_id and _has_active_hold(session, tenant_id, evt.conversation_id):
                skipped_hold += 1
                continue
            inbound_pruned += 1
            if not dry_run:
                session.execute(delete(InboundReceipt).where(InboundReceipt.event_id == evt.provider_event_id))
                session.delete(evt)
            if inbound_pruned >= limit:
                break

        rate_cutoff = now - timedelta(hours=1)
        if dry_run:
            rate_pruned = len(list(session.scalars(
                select(TmsRateEvent.id).where(TmsRateEvent.created_at < rate_cutoff).limit(limit)
            )))
        else:
            rate_pruned = session.execute(
                delete(TmsRateEvent).where(TmsRateEvent.created_at < rate_cutoff)
            ).rowcount or 0
            cp = session.get(RetentionCheckpoint, (tenant_id, "conversations"))
            if cp is None:
                cp = RetentionCheckpoint(
                    tenant_id=tenant_id, category="conversations",
                    deleted_count=scrubbed, skipped_hold_count=skipped_hold,
                    last_run_at=now, state="complete",
                )
                session.add(cp)
            else:
                cp.deleted_count += scrubbed
                cp.skipped_hold_count += skipped_hold
                cp.last_run_at = now
                cp.state = "complete"

    return {
        "dry_run": dry_run,
        "retention_days": days,
        "candidates": candidates,
        "scrubbed": scrubbed,
        "skipped_legal_hold": skipped_hold,
        "skipped_unresolved_outbox": skipped_unresolved,
        "inbound_events_pruned": inbound_pruned,
        "rate_events_pruned": rate_pruned,
    }


def rotate_tenant_ciphertexts(sessions, tenant_id: str, limit: int = 100, offset: int = 0) -> dict:
    """Re-encrypt tenant ciphertexts under the current primary Fernet key in deterministic pages."""
    page_size = max(1, min(limit, 500))
    skip = max(0, offset)
    rotated_conversations = 0
    rotated_outbox = 0
    rotated_outbound = 0
    with sessions.begin() as session:
        for conv in session.scalars(
            select(Conversation).where(Conversation.tenant_id == tenant_id)
            .order_by(Conversation.id.asc()).offset(skip).limit(page_size)
        ):
            changed = False
            new_cred = rotate_token(conv.credential)
            if new_cred != conv.credential:
                conv.credential = new_cred
                changed = True
            if isinstance(conv.pending, dict):
                pending = dict(conv.pending)
                pending_changed = False
                for field in ("payload", "draft"):
                    if isinstance(pending.get(field), dict) and "encrypted" in pending[field]:
                        new_val = rotate_sealed(pending[field])
                        if new_val != pending[field]:
                            pending[field] = new_val
                            pending_changed = True
                if pending_changed:
                    conv.pending = pending
                    changed = True
            new_events = []
            ev_changed = False
            for event in conv.events or []:
                ev = dict(event)
                for field in ("transcript_sealed", "sealed"):
                    if isinstance(ev.get(field), dict) and "encrypted" in ev[field]:
                        new_val = rotate_sealed(ev[field])
                        if new_val != ev[field]:
                            ev[field] = new_val
                            ev_changed = True
                new_events.append(ev)
            if ev_changed:
                conv.events = new_events
                changed = True
            if changed:
                rotated_conversations += 1
        for item in session.scalars(
            select(Outbox).join(Conversation, Outbox.conversation_id == Conversation.id)
            .where(Conversation.tenant_id == tenant_id)
            .order_by(Outbox.key.asc()).offset(skip).limit(page_size)
        ):
            if isinstance(item.payload, dict) and "encrypted" in item.payload:
                new_val = rotate_sealed(item.payload)
                if new_val != item.payload:
                    item.payload = new_val
                    rotated_outbox += 1
        for msg in session.scalars(
            select(OutboundMessage).where(OutboundMessage.tenant_id == tenant_id)
            .order_by(OutboundMessage.id.asc()).offset(skip).limit(page_size)
        ):
            if isinstance(msg.payload, dict) and "encrypted" in msg.payload:
                new_val = rotate_sealed(msg.payload)
                if new_val != msg.payload:
                    msg.payload = new_val
                    rotated_outbound += 1
    return {
        "rotated_conversations": rotated_conversations,
        "rotated_outbox": rotated_outbox,
        "rotated_outbound": rotated_outbound,
    }


def run_retention_all_tenants(sessions=None, *, batch_size: int = 100, dry_run: bool = False) -> dict:
    sessions = sessions or Session
    with sessions() as session:
        tenants = sorted(set(session.scalars(select(Conversation.tenant_id).distinct())))
    results = {}
    for tenant in tenants:
        results[tenant] = run_retention(sessions, tenant, dry_run=dry_run, batch_size=batch_size)
    return results


async def _retention_loop(interval_seconds: int = 3600):
    from backend.coordination import default_worker_id, record_heartbeat
    worker_id = default_worker_id("retention")
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            results = await asyncio.to_thread(run_retention_all_tenants, Session, batch_size=100, dry_run=False)
            await asyncio.to_thread(record_heartbeat, Session, worker_id, "retention", "ok", {"tenants": len(results)})
        except Exception as error:
            logger.warning("Scheduled retention failed (%s)", type(error).__name__)
            try:
                await asyncio.to_thread(record_heartbeat, Session, worker_id, "retention", "error",
                                        {"error": type(error).__name__})
            except Exception:
                pass


def start_retention_scheduler():
    global _retention_task
    if get_settings().retention_enabled and (_retention_task is None or _retention_task.done()):
        _retention_task = asyncio.create_task(_retention_loop())


async def stop_retention_scheduler():
    global _retention_task
    if _retention_task is not None:
        _retention_task.cancel()
        await asyncio.gather(_retention_task, return_exceptions=True)
        _retention_task = None
