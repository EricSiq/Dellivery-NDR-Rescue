"""Channel abstraction, local fake adapter, signed inbound webhooks, and outbound delivery queue."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Protocol
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.config import get_settings
from backend.coordination import default_worker_id, is_postgres
from backend.crypto import seal, unseal
from backend.store import ChannelBinding, ChannelIdentity, Conversation, InboundEvent, OutboundMessage, Session

router = APIRouter(prefix="/api/webhooks/messaging")
logger = logging.getLogger(__name__)
_dispatch_task: asyncio.Task | None = None

IST = ZoneInfo("Asia/Kolkata")
APPROVED_TEMPLATES = frozenset({
    "ndr_opening",
    "ndr_reminder",
    "ndr_confirmation",
    "ndr_opt_out_ack",
    "operator_reply",
})
VALID_CHANNELS = frozenset({"whatsapp", "sms", "local_fake"})
_RECEIPT_RANK = {"QUEUED": 0, "ACCEPTED": 1, "DELIVERED": 2}
_TERMINAL_RECEIPTS = frozenset({"DELIVERED", "FAILED", "CANCELLED"})


@dataclass(frozen=True)
class SendResult:
    status: str  # "accepted" | "failed" | "unknown"
    provider_message_id: str | None = None
    error_class: str | None = None


class ChannelAdapter(Protocol):
    async def send(self, *, channel: str, conversation_id: str, template_name: str,
                   body: str, idempotency_key: str) -> SendResult: ...


class LocalFakeChannel:
    """Deterministic in-memory adapter for offline tests (never sends real messages)."""

    def __init__(self, mode: str = "accepted"):
        self.mode = mode  # "accepted" | "failed" | "timeout"
        self.sent: list[dict] = []

    async def send(self, *, channel: str, conversation_id: str, template_name: str,
                   body: str, idempotency_key: str) -> SendResult:
        if self.mode == "timeout":
            return SendResult(status="unknown", error_class="TimeoutError")
        if self.mode == "failed":
            return SendResult(status="failed", error_class="ProviderRejected")
        msg_id = f"fake-{hashlib.sha256(idempotency_key.encode()).hexdigest()[:16]}"
        self.sent.append({
            "channel": channel,
            "conversation_id": conversation_id,
            "template_name": template_name,
            "idempotency_key": idempotency_key,
            "provider_message_id": msg_id,
        })
        return SendResult(status="accepted", provider_message_id=msg_id)


def compute_webhook_signature(raw_body: bytes, timestamp: str, secret: str) -> str:
    signed = f"{timestamp}.".encode("ascii") + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"v1={digest}"


def verify_webhook_signature(
    raw_body: bytes,
    signature_header: str,
    timestamp_header: str,
    secret: str,
    tolerance_seconds: int = 300,
    now_ts: int | None = None,
) -> bool:
    if not secret or not signature_header or not timestamp_header:
        return False
    try:
        ts = int(timestamp_header)
    except ValueError:
        return False
    current = int(time.time()) if now_ts is None else int(now_ts)
    if abs(current - ts) > max(1, tolerance_seconds):
        return False
    expected = compute_webhook_signature(raw_body, timestamp_header, secret)
    return secrets.compare_digest(expected.encode("ascii"), signature_header.strip().encode("ascii"))


def is_quiet_hours_ist(now: datetime | None = None, start_hour: int = 21, end_hour: int = 8) -> bool:
    local = (now or datetime.now(timezone.utc)).astimezone(IST)
    hour = local.hour
    if start_hour == end_hour:
        return False
    if start_hour > end_hour:
        return hour >= start_hour or hour < end_hour
    return start_hour <= hour < end_hour


def next_allowed_send_time_ist(now: datetime | None = None, start_hour: int = 21, end_hour: int = 8) -> datetime:
    current = (now or datetime.now(timezone.utc)).astimezone(IST)
    if not is_quiet_hours_ist(current, start_hour, end_hour):
        return current.astimezone(timezone.utc)
    candidate = current.replace(hour=end_hour, minute=0, second=0, microsecond=0)
    if candidate <= current:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def enqueue_outbound(
    sessions,
    *,
    tenant_id: str,
    conversation_id: str,
    channel: str,
    kind: str,
    template_name: str,
    body: str,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> dict:
    if channel not in VALID_CHANNELS:
        raise ValueError("Unsupported messaging channel")
    if template_name not in APPROVED_TEMPLATES:
        raise ValueError("Unapproved messaging template")
    now = now or datetime.now(timezone.utc)
    key = idempotency_key or hashlib.sha256(
        f"{tenant_id}:{conversation_id}:{channel}:{kind}:{template_name}:{uuid.uuid4().hex}".encode()
    ).hexdigest()
    with sessions.begin() as session:
        existing = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == key)).first()
        if existing is not None:
            return {"id": existing.id, "idempotency_key": existing.idempotency_key, "status": existing.status,
                    "deduplicated": True}
        conv = session.get(Conversation, conversation_id)
        if not conv or conv.tenant_id != tenant_id:
            raise LookupError("Conversation not found")
        if conv.suppressed and kind != "opt_out_ack":
            raise PermissionError("Conversation opted out")
        msg_id = uuid.uuid4().hex
        session.add(OutboundMessage(
            id=msg_id,
            idempotency_key=key,
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            channel=channel,
            kind=kind,
            template_name=template_name,
            payload=seal({"body": body}),
            status="QUEUED",
            created_at=now,
            updated_at=now,
        ))
    return {"id": msg_id, "idempotency_key": key, "status": "QUEUED", "deduplicated": False}


def _claim_outbound(sessions, message_id: str, worker_id: str, lease_seconds: int = 60,
                    now: datetime | None = None) -> int | None:
    now = now or datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=max(1, lease_seconds))
    eligible = and_(
        OutboundMessage.id == message_id,
        OutboundMessage.status == "QUEUED",
        or_(OutboundMessage.next_attempt_at.is_(None), OutboundMessage.next_attempt_at <= now),
        or_(OutboundMessage.lease_expires_at.is_(None), OutboundMessage.lease_expires_at <= now),
    )
    with sessions.begin() as session:
        if is_postgres(session):
            row = session.scalars(select(OutboundMessage).where(eligible).with_for_update(skip_locked=True)).first()
            if row is None:
                return None
            row.fencing_token = int(row.fencing_token or 0) + 1
            row.lease_owner = worker_id
            row.lease_expires_at = expires_at
            row.updated_at = now
            return row.fencing_token
        result = session.execute(
            update(OutboundMessage)
            .where(eligible)
            .values(
                lease_owner=worker_id,
                lease_expires_at=expires_at,
                fencing_token=OutboundMessage.fencing_token + 1,
                updated_at=now,
            ),
            execution_options={"synchronize_session": False},
        )
        if (result.rowcount or 0) != 1:
            return None
        row = session.get(OutboundMessage, message_id)
        return int(row.fencing_token) if row else None


def _finish_outbound(sessions, message_id: str, worker_id: str, token: int, **values) -> bool:
    values["lease_owner"] = None
    values["lease_expires_at"] = None
    values["updated_at"] = datetime.now(timezone.utc)
    with sessions.begin() as session:
        result = session.execute(
            update(OutboundMessage)
            .where(
                OutboundMessage.id == message_id,
                OutboundMessage.lease_owner == worker_id,
                OutboundMessage.fencing_token == token,
            )
            .values(**values),
            execution_options={"synchronize_session": False},
        )
        return (result.rowcount or 0) == 1


async def dispatch_outbound_one(
    sessions,
    message_id: str,
    adapter: ChannelAdapter,
    worker_id: str,
    now: datetime | None = None,
) -> str:
    """Dispatch a single queued message safely with suppression, quiet-hours, and fencing checks."""
    settings = get_settings()
    if not settings.outbound_messaging_enabled:
        return "disabled"
    now = now or datetime.now(timezone.utc)
    token = _claim_outbound(sessions, message_id, worker_id, now=now)
    if token is None:
        return "skipped"

    with sessions() as session:
        msg = session.get(OutboundMessage, message_id)
        if not msg:
            return "skipped"
        conv = session.get(Conversation, msg.conversation_id)
        suppressed = bool(conv.suppressed) if conv else True
        kind = msg.kind
        channel = msg.channel
        conversation_id = msg.conversation_id
        template_name = msg.template_name
        idem_key = msg.idempotency_key
        attempts = int(msg.attempts or 0)
        sealed_payload = msg.payload

    if suppressed and kind != "opt_out_ack":
        return "CANCELLED" if _finish_outbound(
            sessions, message_id, worker_id, token, status="CANCELLED", error_class="suppressed"
        ) else "stale_lease"

    if kind != "opt_out_ack" and is_quiet_hours_ist(
        now, settings.quiet_hours_start_ist, settings.quiet_hours_end_ist
    ):
        resume_at = next_allowed_send_time_ist(
            now, settings.quiet_hours_start_ist, settings.quiet_hours_end_ist
        )
        return "DEFERRED_QUIET_HOURS" if _finish_outbound(
            sessions, message_id, worker_id, token, status="QUEUED", next_attempt_at=resume_at
        ) else "stale_lease"

    body = unseal(sealed_payload)["body"]
    result = await adapter.send(
        channel=channel,
        conversation_id=conversation_id,
        template_name=template_name,
        body=body,
        idempotency_key=idem_key,
    )
    if result.status == "accepted":
        ok = _finish_outbound(
            sessions, message_id, worker_id, token,
            status="ACCEPTED", provider_message_id=result.provider_message_id,
            attempts=attempts + 1, error_class=None, next_attempt_at=None,
        )
        return "ACCEPTED" if ok else "stale_lease"
    if result.status == "unknown":
        ok = _finish_outbound(
            sessions, message_id, worker_id, token,
            status="UNKNOWN_NEEDS_REVIEW", attempts=attempts + 1, error_class=result.error_class,
        )
        return "UNKNOWN_NEEDS_REVIEW" if ok else "stale_lease"
    ok = _finish_outbound(
        sessions, message_id, worker_id, token,
        status="FAILED", attempts=attempts + 1, error_class=result.error_class,
    )
    return "FAILED" if ok else "stale_lease"


def apply_receipt(
    sessions,
    tenant_id: str,
    provider_message_id: str,
    receipt_status: str,
    receipt_at: datetime | None = None,
) -> str:
    """Apply a delivery receipt safely, ignoring duplicate or out-of-order regressions."""
    normalized = (receipt_status or "").strip().upper()
    if normalized not in {"ACCEPTED", "DELIVERED", "FAILED"}:
        raise ValueError("Unsupported receipt status")
    now = receipt_at or datetime.now(timezone.utc)
    with sessions.begin() as session:
        msg = session.scalars(select(OutboundMessage).where(
            OutboundMessage.tenant_id == tenant_id,
            OutboundMessage.provider_message_id == provider_message_id,
        )).first()
        if not msg:
            return "not_found"
        current = msg.status
        if current in _TERMINAL_RECEIPTS or current == normalized:
            return "ignored"
        if normalized in _RECEIPT_RANK and current in _RECEIPT_RANK and _RECEIPT_RANK[normalized] < _RECEIPT_RANK[current]:
            return "ignored"
        msg.status = normalized
        msg.receipt_at = now
        msg.updated_at = now
        return normalized


@router.post("/{channel}")
async def inbound_webhook(channel: str, request: Request):
    settings = get_settings()
    if not settings.messaging_webhooks_enabled:
        raise HTTPException(404, "Not found")
    if channel not in VALID_CHANNELS:
        raise HTTPException(404, "Unsupported channel")

    raw_body = await request.body()
    sig = request.headers.get("x-webhook-signature", "")
    ts = request.headers.get("x-webhook-timestamp", "")
    if not verify_webhook_signature(
        raw_body, sig, ts, settings.messaging_webhook_secret,
        tolerance_seconds=settings.messaging_webhook_tolerance_seconds,
    ):
        raise HTTPException(401, "Invalid webhook signature")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise HTTPException(400, "Invalid JSON payload") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "Expected JSON object")

    event_id = str(payload.get("event_id") or "").strip()
    external_id = str(payload.get("external_id") or "").strip()
    event_type = str(payload.get("type") or "").strip().lower()
    claimed_tenant = payload.get("tenant_id")
    if not event_id or not external_id or event_type not in {"message", "receipt"}:
        raise HTTPException(422, "Invalid webhook event envelope")
    receipt_provider_id = ""
    receipt_status = ""
    if event_type == "receipt":
        receipt_provider_id = str(payload.get("provider_message_id") or "").strip()
        receipt_status = str(payload.get("status") or "").strip().upper()
        if not receipt_provider_id or receipt_status not in {"ACCEPTED", "DELIVERED", "FAILED"}:
            raise HTTPException(422, "Invalid receipt event")

    conv_id = str(payload["conversation_id"]).strip() if payload.get("conversation_id") else None
    sender_id = str(payload.get("sender_id") or "").strip() or None
    msg_text = str(payload["text"]).strip() if isinstance(payload.get("text"), str) else None
    if event_type == "message" and msg_text is not None and len(msg_text) > 4000:
        raise HTTPException(422, "Message text too long")
    sealed_inbound = seal({"text": msg_text, "sender_id": sender_id}) if event_type == "message" and msg_text else None
    payload_hash = hashlib.sha256(raw_body).hexdigest()
    try:
        with Session.begin() as session:
            mapping = session.get(ChannelIdentity, (channel, external_id))
            if not mapping or not mapping.enabled:
                raise HTTPException(403, "Unknown or disabled channel identity")
            if claimed_tenant is not None and str(claimed_tenant) != mapping.tenant_id:
                raise HTTPException(403, "Tenant identity mismatch")
            tenant_id = mapping.tenant_id
            if event_type == "message":
                if not sender_id:
                    raise HTTPException(422, "sender_id is required for inbound messages")
                binding = session.get(ChannelBinding, (channel, external_id, sender_id))
                if binding is None or not binding.enabled or binding.tenant_id != tenant_id:
                    raise HTTPException(403, "Unknown or disabled channel sender binding")
                if conv_id is not None and conv_id != binding.conversation_id:
                    raise HTTPException(403, "Channel sender conversation mismatch")
                conv_id = binding.conversation_id
            if conv_id is not None:
                conv = session.get(Conversation, conv_id)
                if not conv or conv.tenant_id != tenant_id:
                    raise HTTPException(403, "Conversation tenant mismatch")
            session.add(InboundEvent(
                provider_event_id=event_id,
                tenant_id=tenant_id,
                channel=channel,
                external_id=external_id,
                conversation_id=conv_id,
                payload_hash=payload_hash,
                payload=sealed_inbound,
                status="persisted",
            ))
    except IntegrityError:
        return {"status": "duplicate", "event_id": event_id}

    if event_type == "receipt":
        status = apply_receipt(
            Session,
            tenant_id=tenant_id,
            provider_message_id=receipt_provider_id,
            receipt_status=receipt_status,
        )
        return {"status": status, "event_id": event_id}

    return {"status": "persisted", "event_id": event_id}


def claim_inbound_batch(
    sessions,
    worker_id: str,
    limit: int = 20,
    lease_seconds: int = 60,
    now: datetime | None = None,
) -> list[tuple[str, str, str, str | None, dict | None, int]]:
    """Atomically claim persisted/expired-lease inbound events with fencing tokens."""
    now = now or datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=max(1, lease_seconds))
    eligible = and_(
        InboundEvent.status.in_(["persisted", "processing"]),
        InboundEvent.payload.isnot(None),
        or_(InboundEvent.lease_expires_at.is_(None), InboundEvent.lease_expires_at <= now),
    )
    claimed: list[tuple[str, str, str, str | None, dict | None, int]] = []
    with sessions.begin() as session:
        query = (
            select(InboundEvent)
            .where(eligible)
            .order_by(InboundEvent.received_at.asc(), InboundEvent.provider_event_id.asc())
            .limit(max(1, min(limit, 100)))
        )
        if is_postgres(session):
            rows = list(session.scalars(query.with_for_update(skip_locked=True)))
            for row in rows:
                row.status = "processing"
                row.lease_owner = worker_id
                row.lease_expires_at = expires_at
                row.fencing_token = int(row.fencing_token or 0) + 1
                claimed.append((
                    row.provider_event_id, row.tenant_id, row.channel,
                    row.conversation_id, row.payload, row.fencing_token,
                ))
            return claimed
        candidates = [r.provider_event_id for r in session.scalars(query)]
    for event_id in candidates:
        with sessions.begin() as session:
            result = session.execute(
                update(InboundEvent)
                .where(InboundEvent.provider_event_id == event_id, eligible)
                .values(
                    status="processing",
                    lease_owner=worker_id,
                    lease_expires_at=expires_at,
                    fencing_token=InboundEvent.fencing_token + 1,
                ),
                execution_options={"synchronize_session": False},
            )
            if (result.rowcount or 0) == 1:
                row = session.get(InboundEvent, event_id)
                if row is not None:
                    claimed.append((
                        row.provider_event_id, row.tenant_id, row.channel,
                        row.conversation_id, row.payload, int(row.fencing_token),
                    ))
    return claimed


def _finish_inbound(
    sessions,
    event_id: str,
    worker_id: str,
    fencing_token: int,
    status: str,
    error_class: str | None = None,
) -> bool:
    with sessions.begin() as session:
        result = session.execute(
            update(InboundEvent)
            .where(
                InboundEvent.provider_event_id == event_id,
                InboundEvent.lease_owner == worker_id,
                InboundEvent.fencing_token == fencing_token,
            )
            .values(
                status=status,
                error_class=error_class,
                lease_owner=None,
                lease_expires_at=None,
                processed_at=datetime.now(timezone.utc) if status != "persisted" else None,
            ),
            execution_options={"synchronize_session": False},
        )
        return (result.rowcount or 0) == 1


async def process_pending_inbound(sessions=None, limit: int = 20, worker_id: str | None = None) -> dict:
    """Process claimed inbound message events exactly once using leases, fencing tokens, and CAS."""
    from backend import eval_api
    from backend.agent import is_stop

    sessions = sessions or Session
    worker_id = worker_id or default_worker_id("inbound")
    items = claim_inbound_batch(sessions, worker_id, limit=limit)
    processed = 0
    failed = 0
    skipped = 0
    stale = 0

    for event_id, tenant_id, channel, conv_id, sealed_payload, fencing_token in items:
        if not conv_id:
            if _finish_inbound(sessions, event_id, worker_id, fencing_token, "skipped_unbound"):
                skipped += 1
            else:
                stale += 1
            continue
        try:
            content = unseal(sealed_payload)
            text = str(content.get("text") or "").strip()
            if not text:
                raise ValueError("Empty inbound message")
            if is_stop(text):
                result = await eval_api.stop_conversation(conv_id, text)
                kind, template = "opt_out_ack", "ndr_opt_out_ack"
            else:
                async with eval_api.conversation_locks[conv_id]:
                    with sessions() as session:
                        conv = session.get(Conversation, conv_id)
                        expected_ver = int(conv.version or 0) if conv else None
                    result = await eval_api.process_message(
                        conv_id,
                        eval_api.MessageRequest(text=text, expected_version=expected_ver),
                        internal=True,
                    )
                kind, template = "reply", "ndr_confirmation"
            for idx, message in enumerate(result.get("messages") or []):
                body = str(message.get("text") or "").strip()
                if not body:
                    continue
                try:
                    enqueue_outbound(
                        sessions,
                        tenant_id=tenant_id,
                        conversation_id=conv_id,
                        channel=channel,
                        kind=kind,
                        template_name=template,
                        body=body,
                        idempotency_key=f"reply:{event_id}:{idx}",
                    )
                except PermissionError:
                    pass
            if _finish_inbound(sessions, event_id, worker_id, fencing_token, "processed"):
                processed += 1
            else:
                stale += 1
        except HTTPException as error:
            if error.status_code == 409:
                # Re-queue cleanly when a concurrent STOP/correction won the version race.
                _finish_inbound(sessions, event_id, worker_id, fencing_token, "persisted",
                                error_class="VersionConflict")
            elif _finish_inbound(sessions, event_id, worker_id, fencing_token, "failed",
                                 error_class=f"HTTP{error.status_code}"):
                failed += 1
            else:
                stale += 1
        except Exception as error:
            if _finish_inbound(sessions, event_id, worker_id, fencing_token, "failed",
                                 error_class=type(error).__name__):
                failed += 1
            else:
                stale += 1
    return {"processed": processed, "failed": failed, "skipped": skipped, "stale_lease": stale}


async def dispatch_outbound_batch(
    sessions=None,
    adapter: ChannelAdapter | None = None,
    worker_id: str | None = None,
    limit: int = 20,
    now: datetime | None = None,
) -> dict:
    sessions = sessions or Session
    if not get_settings().outbound_messaging_enabled:
        return {"disabled": True, "dispatched": 0}
    adapter = adapter or LocalFakeChannel()
    worker_id = worker_id or default_worker_id("outbound")
    now = now or datetime.now(timezone.utc)
    with sessions() as session:
        ids = list(session.scalars(
            select(OutboundMessage.id)
            .where(
                OutboundMessage.status == "QUEUED",
                or_(OutboundMessage.next_attempt_at.is_(None), OutboundMessage.next_attempt_at <= now),
            )
            .order_by(OutboundMessage.created_at.asc(), OutboundMessage.id.asc())
            .limit(max(1, min(limit, 100)))
        ))
    counts: dict[str, int] = {}
    for msg_id in ids:
        outcome = await dispatch_outbound_one(sessions, msg_id, adapter, worker_id, now=now)
        counts[outcome] = counts.get(outcome, 0) + 1
    return {"disabled": False, "dispatched": len(ids), "outcomes": counts}


async def _outbound_loop(interval_seconds: int = 15):
    worker_id = default_worker_id("outbound-loop")
    while True:
        try:
            await process_pending_inbound(Session)
            await dispatch_outbound_batch(Session, worker_id=worker_id)
        except Exception as error:
            logger.warning("Messaging worker iteration failed (%s)", type(error).__name__)
        await asyncio.sleep(interval_seconds)


def start_outbound_worker():
    global _dispatch_task
    if get_settings().outbound_messaging_enabled and (_dispatch_task is None or _dispatch_task.done()):
        _dispatch_task = asyncio.create_task(_outbound_loop())


async def stop_outbound_worker():
    global _dispatch_task
    if _dispatch_task is not None:
        _dispatch_task.cancel()
        await asyncio.gather(_dispatch_task, return_exceptions=True)
        _dispatch_task = None
