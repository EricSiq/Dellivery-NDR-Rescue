from datetime import datetime, timedelta, timezone
import asyncio
import json
from pathlib import Path
import httpx
import uuid
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, Query
from sqlalchemy import select, update
from pydantic import BaseModel, Field

from backend.auth import Principal, is_demo_auto_login_enabled, require_role, resolve_tenant
from backend.config import get_settings
from backend.coordination import (
    claim_sync_checkpoint,
    default_worker_id,
    lock_shipment_xact,
    record_heartbeat,
    release_sync_checkpoint,
    transition_conversation_cas,
    worker_health_summary,
)
from backend.store import (
    BrandConfig,
    Conversation,
    DeletionRequest,
    Outbox,
    OutboundMessage,
    PilotCohortShipment,
    Session,
    ShipmentObservation,
    SyncCheckpoint,
)
from backend import eval_api, memory, retention, tenants
from backend.explain import build_explanation
from backend.tms import TMSClient
from backend.recovery import recover_pending
from backend.diagnostics import trace_context
from backend.agent import safe_reply, private_prompt
from backend.policy import ALL_ACTIONS, ALL_LANGUAGES, PILOT_BRANDS, get_policy
from backend.metrics import aware, calculate
from backend.tms import effect_landed
from backend.clock import source_timestamp

router = APIRouter(prefix="/api/ops")
logger = logging.getLogger(__name__)
sync_task: asyncio.Task | None = None
sync_statuses: dict[str, dict] = {}
poller_task: asyncio.Task | None = None


def _get_sync_status(tenant: str) -> dict:
    return sync_statuses.setdefault(tenant, {"state": "idle", "processed": 0})


def _get_outcome_status(tenant: str) -> dict:
    return outcome_statuses.setdefault(tenant, {"state": "idle", "checked": 0, "errors": 0})

require_viewer = require_role("viewer", "operator", "admin", "service")
require_operator = require_role("operator", "admin", "service")
require_admin = require_role("admin")


class ChannelIdentityUpdate(BaseModel):
    enabled: bool = True


@router.get("/ui-mode")
def ui_mode():
    settings = get_settings()
    mode = (settings.auth_mode or "demo").strip().lower()
    return {
        "auth_mode": "production" if mode == "production" else "demo",
        "auto_login": is_demo_auto_login_enabled(settings),
    }


@router.put("/messaging/whatsapp/identity/{phone_id}")
def whatsapp_identity(phone_id: str, body: ChannelIdentityUpdate, principal: Principal = Depends(require_admin)):
    from backend.store import ChannelIdentity
    tenant = resolve_tenant(principal)
    config = get_settings()
    if not phone_id.isdigit() or phone_id != config.whatsapp_phone_id or tenant != config.whatsapp_tenant_id:
        raise HTTPException(403, "Configured WhatsApp identity required")
    with Session.begin() as session:
        row = session.get(ChannelIdentity, ("whatsapp", phone_id))
        if row and row.tenant_id != tenant:
            raise HTTPException(409, "Channel identity belongs to another tenant")
        if row:
            row.enabled = body.enabled
        else:
            session.add(ChannelIdentity(channel="whatsapp", external_id=phone_id,
                                        tenant_id=tenant, enabled=body.enabled))
    return {"enabled": body.enabled}


@router.get("/messaging/routing-review")
def routing_reviews(principal: Principal = Depends(require_operator)):
    """List ambiguous inbound events without exposing message bodies."""
    from backend.crypto import unseal
    from backend.store import ChannelBinding, InboundEvent, ShipmentChannelAssociation
    tenant = resolve_tenant(principal)
    with Session() as session:
        rows = session.scalars(select(InboundEvent).where(
            InboundEvent.tenant_id == tenant, InboundEvent.status == "routing_review",
        ).order_by(InboundEvent.received_at).limit(100))
        result = []
        for row in rows:
            sender = unseal(row.payload).get("sender_id") if row.payload else None
            candidates = set()
            for model in (ChannelBinding, ShipmentChannelAssociation):
                candidates.update(session.scalars(select(model.conversation_id).where(
                    model.tenant_id == tenant, model.channel == row.channel,
                    model.external_id == row.external_id, model.sender_id == sender,
                    model.enabled.is_(True),
                )))
            result.append({"event_id": row.provider_event_id, "channel": row.channel,
                           "received_at": row.received_at, "candidate_conversation_ids": sorted(candidates)})
        return result


class RoutingResolution(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=128)


@router.post("/messaging/routing-review/{event_id}")
def resolve_routing(event_id: str, body: RoutingResolution, principal: Principal = Depends(require_operator)):
    from backend.crypto import unseal
    from backend.store import ChannelBinding, InboundEvent, ShipmentChannelAssociation
    tenant = resolve_tenant(principal)
    with Session.begin() as session:
        row = session.scalars(select(InboundEvent).where(
            InboundEvent.provider_event_id == event_id, InboundEvent.tenant_id == tenant,
        ).with_for_update()).first()
        if not row or row.status != "routing_review" or not row.payload:
            raise HTTPException(404, "Routing review not found")
        sender = unseal(row.payload).get("sender_id")
        matches = any(session.scalars(select(model.conversation_id).where(
            model.tenant_id == tenant, model.channel == row.channel,
            model.external_id == row.external_id, model.sender_id == sender,
            model.conversation_id == body.conversation_id, model.enabled.is_(True),
        )).first() for model in (ChannelBinding, ShipmentChannelAssociation))
        conv = session.get(Conversation, body.conversation_id)
        if not matches or not conv or conv.tenant_id != tenant or conv.suppressed:
            raise HTTPException(409, "Conversation is not an active recipient association")
        row.conversation_id = body.conversation_id
        row.status = "persisted"
    return {"status": "persisted"}


def _require_demo_mode():
    if (get_settings().auth_mode or "demo").strip().lower() == "production":
        raise HTTPException(403, "Demo endpoint disabled in production mode")


def demo_tenant():
    key = get_settings().demo_tms_key
    if not key:
        raise HTTPException(503, "Configure a disposable demo TMS key")
    return eval_api.tenant_id(key)


class BrandPolicyUpdate(BaseModel):
    tone: Literal["neutral", "formal", "friendly"]
    allowed_actions: list[Literal["reattempt", "address_update", "prepaid", "rto"]]
    allowed_languages: list[Literal["en", "hinglish", "hi", "ta"]] = Field(
        default_factory=lambda: list(ALL_LANGUAGES), min_length=1)


@router.get("/brands")
def brands(principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        names = set(PILOT_BRANDS) | set(session.scalars(select(Conversation.brand).where(
            Conversation.tenant_id == tenant, Conversation.brand != "")))
        return [get_policy(session, tenant, name) for name in sorted(names)]


@router.put("/brands/{brand}")
def update_brand(brand: str, body: BrandPolicyUpdate, principal: Principal = Depends(require_admin)):
    tenant = resolve_tenant(principal)
    if not 1 <= len(brand) <= 100:
        raise HTTPException(422, "Invalid brand")
    with Session.begin() as session:
        row = session.get(BrandConfig, (tenant, brand))
        if not row:
            row = BrandConfig(tenant_id=tenant, brand=brand)
            session.add(row)
        row.tone = body.tone
        row.allowed_actions = [action for action in ALL_ACTIONS if action in body.allowed_actions]
        row.allowed_languages = [lang for lang in ALL_LANGUAGES if lang in body.allowed_languages]
    return {"brand": brand, "tone": body.tone, "allowed_actions": row.allowed_actions,
            "allowed_languages": row.allowed_languages}


@router.get("/conversations")
def conversations(state: str | None = None, offset: int = Query(default=0, ge=0),
                  brand: str | None = None, reason: str | None = None,
                  search: str | None = Query(default=None, max_length=200),
                  claim_only: bool = False,
                  principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        query = select(Conversation).where(Conversation.tenant_id == tenant)
        if state:
            query = query.where(Conversation.state == state)
        if brand:
            query = query.where(Conversation.brand == brand)
        if reason:
            query = query.where(Conversation.reason_code == reason)
        if claim_only:
            query = query.where(Conversation.suspected_fake_attempt.is_(True))
        if search:
            pattern = "%" + search.replace("/", "//").replace("%", "/%").replace("_", "/_") + "%"
            from sqlalchemy import or_
            query = query.where(or_(*(column.ilike(pattern, escape="/") for column in
                (Conversation.awb, Conversation.brand, Conversation.reason_code, Conversation.state))))
        return [{"id": row.id, "awb": row.awb, "state": row.state, "suppressed": row.suppressed,
                 "brand": row.brand, "reason_code": row.reason_code,
                 "contact_due_at": (aware(row.ndr_at) + timedelta(minutes=30)).isoformat() if row.ndr_at else None,
                 "owner": next((event.get("username") for event in reversed(row.events or [])
                                if event.get("type") == "human_takeover"), None)
                          if row.state == "HUMAN_TAKEOVER" else None,
                 "suspected_fake_attempt": row.suspected_fake_attempt,
                 "events": [{k: v for k, v in event.items() if k not in {"sealed", "transcript_sealed"}}
                            for event in row.events]}
                for row in session.scalars(query.order_by(Conversation.created_at.desc(), Conversation.id.desc()).offset(offset).limit(200))]


@router.get("/queue-filters")
def queue_filters(principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        brands = session.scalars(select(Conversation.brand).where(
            Conversation.tenant_id == tenant).distinct().order_by(Conversation.brand)).all()
        reasons = session.scalars(select(Conversation.reason_code).where(
            Conversation.tenant_id == tenant).distinct().order_by(Conversation.reason_code)).all()
        return {"brands": [value for value in brands if value], "reasons": [value for value in reasons if value]}


@router.get("/conversations/{identifier}/transcript")
async def transcript(identifier: str, response: Response, principal: Principal = Depends(require_admin)):
    if (get_settings().auth_mode or "demo").strip().lower() == "production" and not get_settings().allow_production_transcript_reveal:
        raise HTTPException(403, "Transcript reveal is disabled in production mode")
    response.headers["Cache-Control"] = "no-store"
    tenant = resolve_tenant(principal)
    async with eval_api.conversation_locks[identifier]:
        return read_transcript(identifier, principal.actor_id, tenant, principal.role)


@router.get("/conversations/{identifier}/explain")
async def explain(identifier: str, response: Response, principal: Principal = Depends(require_viewer)):
    response.headers["Cache-Control"] = "no-store"
    tenant = resolve_tenant(principal)
    async with eval_api.conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != tenant:
                raise HTTPException(404, "Conversation not found")
            outbox_rows = list(session.scalars(select(Outbox).where(Outbox.conversation_id == identifier)))
            obs = session.get(ShipmentObservation, (row.tenant_id, row.awb))
            policy_snap = get_policy(session, tenant, row.brand) if row.brand else None
            return build_explanation(
                row,
                outbox_rows,
                obs.status if obs else None,
                observed_at=obs.observed_at if obs else None,
                policy_snapshot=policy_snap,
            )


@router.get("/conversations/{identifier}/memory")
async def get_memory(identifier: str, response: Response, principal: Principal = Depends(require_viewer)):
    response.headers["Cache-Control"] = "no-store"
    tenant = resolve_tenant(principal)
    async with eval_api.conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != tenant:
                raise HTTPException(404, "Conversation not found")
            history = memory.entries(session, row)
            return {"latest": history[0]["facts"] if history else {}, "entries": history}


@router.delete("/conversations/{identifier}/memory")
async def delete_memory(identifier: str, response: Response, principal: Principal = Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    tenant = resolve_tenant(principal)
    async with eval_api.conversation_locks[identifier]:
        with Session.begin() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != tenant:
                raise HTTPException(404, "Conversation not found")
            count = memory.remove(session, row.tenant_id, row.id)
            return {"deleted": count}


def read_transcript(identifier: str, username: str, tenant: str | None = None, role: str | None = None):
    tenant = demo_tenant() if tenant is None else tenant
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        messages = []
        for event in row.events:
            if event.get("type") == "opening":
                messages.append({"role": "agent", "text": event["text"]})
            elif event.get("type") == "operator_reply" and "sealed" in event:
                messages.append({"role": "operator", "text": eval_api.unseal(event["sealed"])["text"]})
            elif "transcript_sealed" in event:
                content = eval_api.unseal(event["transcript_sealed"])
                for key in ("customer", "reply"):
                    if key in content:
                        messages.append({"role": "agent" if key == "reply" else key, "text": content[key]})
        audit = {"type": "transcript_viewed", "username": username,
                 "at": datetime.now(timezone.utc).isoformat()}
        if role:
            audit["role"] = role
        lock_shipment_xact(session, row.tenant_id, row.awb)
        if not transition_conversation_cas(
            session, identifier, int(row.version or 0), events=[*row.events, audit]
        ):
            raise HTTPException(409, "Conversation state changed concurrently")
    return {"messages": messages}


@router.get("/outbox")
def outbox(principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        query = select(Outbox).join(Conversation, Outbox.conversation_id == Conversation.id).where(
            Conversation.tenant_id == tenant)
        return [{"operation": row.key[:12], "conversation_id": row.conversation_id,
                 "action": row.action, "status": row.status}
                for row in session.scalars(query.order_by(Conversation.created_at.desc(), Outbox.key.desc()).limit(200))]


@router.post("/conversations/{identifier}/takeover")
async def takeover(identifier: str, principal: Principal = Depends(require_operator)):
    tenant = resolve_tenant(principal)
    async with eval_api.conversation_locks[identifier]:
        return take_over_locked(identifier, tenant, principal.actor_id)


def take_over_locked(identifier: str, tenant: str | None = None, actor_id: str | None = None):
    tenant = demo_tenant() if tenant is None else tenant
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            raise HTTPException(409, "Conversation opted out")
        event = {"type": "human_takeover", "at": datetime.now(timezone.utc).isoformat()}
        if actor_id:
            event["username"] = actor_id
        if not transition_conversation_cas(
            session, identifier, int(row.version or 0),
            state="HUMAN_TAKEOVER", pending=None, events=[*row.events, event],
        ):
            raise HTTPException(409, "Conversation state changed concurrently")
        session.execute(update(Outbox).where(Outbox.conversation_id == identifier,
            Outbox.action != "opt_out", Outbox.status == "PENDING", Outbox.attempts == 0).values(status="CANCELLED"))
        session.execute(update(OutboundMessage).where(
            OutboundMessage.conversation_id == identifier, OutboundMessage.status == "QUEUED",
            OutboundMessage.kind.not_in(["operator_reply", "opt_out_ack"]),
        ).values(status="CANCELLED", error_class="operator_takeover"))
        return {"state": "HUMAN_TAKEOVER"}


class DemoFault(BaseModel):
    fault: Literal["wrong_slot", "lost_ack", "none"]


@router.post("/demo/fault")
def demo_fault(body: DemoFault, principal: Principal = Depends(require_admin)):
    _require_demo_mode()
    if not get_settings().demo_local_tms:
        raise HTTPException(403, "Local synthetic TMS only")
    from backend.demo_tms import demo_mock
    mock = demo_mock()
    mock.wrong_next_slot = body.fault == "wrong_slot"
    mock.drop_next_ack = body.fault == "lost_ack"
    return {"fault": body.fault}


@router.post("/conversations/{identifier}/verify-correction")
async def verify_correction(identifier: str, principal: Principal = Depends(require_operator)):
    tenant = resolve_tenant(principal)
    async with eval_api.conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != tenant:
                raise HTTPException(404, "Conversation not found")
            scope = (row.tenant_id, row.awb)
        async with eval_api.shipment_locks[scope]:
            return await verify_correction_locked(identifier, tenant, principal.actor_id)


async def verify_correction_locked(identifier: str, tenant: str | None = None, actor_id: str | None = None):
    tenant = demo_tenant() if tenant is None else tenant
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        item = session.scalars(select(Outbox).where(Outbox.conversation_id == identifier,
                                                    Outbox.status == "NEEDS_REVIEW")).first()
        if not item:
            raise HTTPException(409, "No discrepancy to verify")
        payload = eval_api.unseal(item.payload) if "encrypted" in item.payload else item.payload
        credential = eval_api.cipher().decrypt(row.credential.encode()).decode()
        client = TMSClient(get_settings().tms_base_url, credential, eval_api.get_limiter())
        try:
            shipment = await client.shipment(row.awb)
        finally:
            await client.close()
        if not effect_landed(shipment, item.action, payload):
            raise HTTPException(409, "TMS still differs. Correct the booking in the TMS first.")
        lock_shipment_xact(session, row.tenant_id, row.awb)
        session.refresh(row)
        new_state = row.state if row.suppressed else "RESOLVED"
        event = {"type": "correction_verified", "state": new_state,
                 "at": datetime.now(timezone.utc).isoformat()}
        if actor_id:
            event["username"] = actor_id
        if not transition_conversation_cas(
            session, identifier, int(row.version or 0),
            state=new_state, events=[*row.events, event],
        ):
            session.rollback()
            raise HTTPException(409, "Conversation state changed concurrently")
        item.status = "SUCCEEDED_RECONCILED"
        session.commit()
        return {"state": new_state}


@router.post("/conversations/{identifier}/repair-demo")
def repair_demo(identifier: str, principal: Principal = Depends(require_admin)):
    _require_demo_mode()
    if not get_settings().demo_local_tms:
        raise HTTPException(403, "Local synthetic TMS only")
    from backend.demo_tms import demo_mock
    tenant = resolve_tenant(principal)
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            raise HTTPException(409, "Conversation opted out")
        item = session.scalars(select(Outbox).where(Outbox.conversation_id == identifier,
            Outbox.status == "NEEDS_REVIEW", Outbox.action == "reattempt")).first()
        if not item:
            raise HTTPException(409, "No simulated reattempt discrepancy")
        payload = eval_api.unseal(item.payload)
        shipment = demo_mock().shipments.get(row.awb)
        if not shipment:
            raise HTTPException(404, "Synthetic shipment not found")
        shipment["status"] = "REATTEMPT_SCHEDULED"
        shipment["next_attempt"] = {field: payload[field] for field in ("date", "slot")}
        shipment.setdefault("timeline", []).append({"event": "DEMO_EXTERNAL_CORRECTION"})
    return {"state": "synthetic TMS corrected; verify correction next"}


class OperatorMessage(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    submission_id: str | None = Field(default=None, min_length=1, max_length=128,
                                      pattern=r"^[A-Za-z0-9_-]+$")


class CourierObservation(BaseModel):
    operation_key: str = Field(min_length=1, max_length=128)
    evidence_reference: str = Field(min_length=1, max_length=200)
    observed_at: datetime
    cutoff_at: datetime


@router.post("/conversations/{identifier}/courier-observation")
async def record_courier_observation(identifier: str, body: CourierObservation,
                                     principal: Principal = Depends(require_operator)):
    """Record an operator's observation of the courier surface for a successful write."""
    if body.observed_at.utcoffset() is None or body.cutoff_at.utcoffset() is None:
        raise HTTPException(422, "Timezone-aware timestamps required")
    tenant = resolve_tenant(principal)
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        lock_shipment_xact(session, tenant, row.awb)
        session.refresh(row)
        operation = session.get(Outbox, body.operation_key)
        if not operation or operation.conversation_id != identifier or not operation.status.startswith("SUCCEEDED"):
            raise HTTPException(409, "Successful operation required")
        event = {
            "type": "courier_observation", "operation": operation.key,
            "evidence_reference": body.evidence_reference, "actor": principal.actor_id,
            "observed_at": body.observed_at.isoformat(), "cutoff_at": body.cutoff_at.isoformat(),
            "before_cutoff": body.observed_at <= body.cutoff_at,
            "at": datetime.now(timezone.utc).isoformat(),
        }
        if not transition_conversation_cas(session, identifier, int(row.version or 0),
                                           events=[*row.events, event]):
            raise HTTPException(409, "Conversation state changed concurrently")
        return event


class ContactBindingRequest(BaseModel):
    channel: Literal["whatsapp", "sms"]
    external_id: str = Field(min_length=1, max_length=200)
    sender_id: str = Field(min_length=1, max_length=200)
    consent_reference: str = Field(min_length=1, max_length=200)


@router.post("/conversations/{identifier}/contact")
async def provision_contact(identifier: str, body: ContactBindingRequest,
                            principal: Principal = Depends(require_role("admin"))):
    """Provision a client-verified, consented recipient and queue the opening."""
    from backend.store import ChannelBinding, ChannelIdentity, ShipmentChannelAssociation
    from backend.messaging import enqueue_bound_message, lock_recipient, recipient_suppressed

    tenant = resolve_tenant(principal)
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        lock_recipient(session, tenant, body.channel, body.sender_id)
        if recipient_suppressed(session, tenant, body.channel, body.sender_id):
            raise HTTPException(409, "Recipient opted out")
        lock_shipment_xact(session, tenant, row.awb)
        session.refresh(row)
        if row.suppressed:
            raise HTTPException(409, "Conversation opted out")
        identity = session.get(ChannelIdentity, (body.channel, body.external_id))
        if not identity or not identity.enabled or identity.tenant_id != tenant:
            raise HTTPException(403, "Channel identity unavailable")
        binding = session.get(ChannelBinding, (body.channel, body.external_id, body.sender_id))
        if binding and binding.tenant_id != tenant:
            raise HTTPException(409, "Recipient binding belongs to another tenant")
        if not binding:
            session.add(ChannelBinding(channel=body.channel, external_id=body.external_id,
                                       sender_id=body.sender_id, tenant_id=tenant,
                                       conversation_id=identifier, enabled=True))
            session.flush()
        if binding and not binding.enabled:
            raise HTTPException(409, "Recipient binding disabled")
        association_key = (identifier, body.channel, body.external_id, body.sender_id)
        association = session.get(ShipmentChannelAssociation, association_key)
        if not association:
            session.add(ShipmentChannelAssociation(
                conversation_id=identifier, channel=body.channel, external_id=body.external_id,
                sender_id=body.sender_id, tenant_id=tenant, enabled=True,
            ))
            session.flush()
        elif not association.enabled or association.tenant_id != tenant:
            raise HTTPException(409, "Shipment channel association disabled")
        language = next((e.get("language") for e in reversed(row.events or []) if e.get("language")), "en")
        opening = eval_api.LOCAL_OPENINGS.get(language, eval_api.OPENINGS).get(
            row.reason_code, "How can we help with your delivery?")
        result = enqueue_bound_message(session, row, "opening", "ndr_opening", opening,
                                       "opening:" + identifier)
        if result is None:
            raise HTTPException(409, "Outbound messaging disabled")
        if not result["deduplicated"]:
            row.events = [*row.events, {"type": "contact_provisioned", "actor": principal.actor_id,
                          "consent_reference": body.consent_reference,
                          "at": datetime.now(timezone.utc).isoformat()}]
        return result


@router.get("/conversations/{identifier}/message-status")
def message_status(identifier: str, principal: Principal = Depends(require_viewer)):
    from backend.store import OutboundMessage
    tenant = resolve_tenant(principal)
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        return [{"kind": msg.kind, "status": msg.status, "created_at": msg.created_at.isoformat(),
                 "updated_at": msg.updated_at.isoformat(), "error_class": msg.error_class,
                 "attempts": msg.attempts,
                 "next_attempt_at": msg.next_attempt_at.isoformat() if msg.next_attempt_at else None}
                for msg in session.scalars(select(OutboundMessage).where(
                    OutboundMessage.tenant_id == tenant, OutboundMessage.conversation_id == identifier,
                ).order_by(OutboundMessage.created_at.desc(), OutboundMessage.id.desc()).limit(20))]


@router.post("/conversations/{identifier}/reply")
async def operator_reply(identifier: str, body: OperatorMessage, principal: Principal = Depends(require_operator)):
    tenant = resolve_tenant(principal)
    if get_settings().auth_mode == "production" and not body.submission_id:
        raise HTTPException(422, "Submission identifier required")
    import hashlib
    from backend.store import OutboundMessage
    key = "operator:" + hashlib.sha256(
        f"{tenant}:{identifier}:{principal.actor_id}:{body.submission_id or uuid.uuid4().hex}".encode()
    ).hexdigest()
    async with eval_api.conversation_locks[identifier]:
        with Session.begin() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != tenant:
                raise HTTPException(404, "Conversation not found")
            lock_shipment_xact(session, row.tenant_id, row.awb)
            session.refresh(row)
            existing = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == key)).first()
            if existing:
                if existing.payload == {"redacted": True}:
                    return {"messages": [], "deduplicated": True, "status": "REDACTED"}
                if eval_api.unseal(existing.payload).get("body") != body.text:
                    raise HTTPException(409, "Submission identifier reused with different text")
                return {"messages": [{"text": body.text}], "deduplicated": True}
            for prior in row.events or []:
                if prior.get("submission_key") == key:
                    if not prior.get("sealed") or eval_api.unseal(prior["sealed"]).get("text") != body.text:
                        raise HTTPException(409, "Submission identifier reused with different text")
                    return {"messages": [{"text": body.text}], "deduplicated": True}
            if row.suppressed or row.state != "HUMAN_TAKEOVER":
                raise HTTPException(422, "Submission not accepted. Human takeover required.")
            if not safe_reply(body.text):
                raise HTTPException(422, "Unsupported promise")
            masked, _ = private_prompt(body.text)
            event = {"type": "operator_reply", "reply": masked,
                     "username": principal.actor_id,
                     "submission_key": key,
                     "sealed": eval_api.seal({"text": body.text}),
                     "at": datetime.now(timezone.utc).isoformat()}
            lock_shipment_xact(session, row.tenant_id, row.awb)
            if not transition_conversation_cas(
                session, identifier, int(row.version or 0), events=[*row.events, event]
            ):
                raise HTTPException(409, "Conversation state changed concurrently")
            from backend.messaging import enqueue_bound_message
            enqueue_bound_message(session, row, "operator_reply", "operator_reply",
                                  body.text, key)
    return {"messages": [{"text": body.text}]}


@router.post("/conversations/{identifier}/handback")
async def handback(identifier: str, principal: Principal = Depends(require_operator)):
    tenant = resolve_tenant(principal)
    async with eval_api.conversation_locks[identifier]:
        with Session.begin() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != tenant:
                raise HTTPException(404, "Conversation not found")
            if row.suppressed or row.state != "HUMAN_TAKEOVER":
                raise HTTPException(409, "Conversation cannot be handed back")
            unresolved = session.scalars(select(Outbox.key).where(
                Outbox.conversation_id == identifier,
                Outbox.status.in_(["PENDING", "IN_FLIGHT", "NEEDS_REVIEW"]))).first()
            if unresolved:
                raise HTTPException(409, "Verify the TMS correction before handback")
            reminded = row.reminder_sent
            if not transition_conversation_cas(
                session, identifier, int(row.version or 0),
                state="COLLECTING_DETAILS",
                events=[*row.events, {"type": "handback", "username": principal.actor_id,
                                      "at": datetime.now(timezone.utc).isoformat()}],
            ):
                raise HTTPException(409, "Conversation state changed concurrently")
        from backend import reminders
        reminders.cancel(identifier)
        reminders.schedule(identifier, datetime.now(timezone.utc), reminded)
    return {"state": "COLLECTING_DETAILS"}


@router.get("/simulator/{identifier}/operator-messages")
def operator_messages(identifier: str, response: Response, principal: Principal = Depends(require_operator)):
    _require_demo_mode()
    response.headers["Cache-Control"] = "no-store"
    tenant = resolve_tenant(principal)
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            return {"messages": []}
        return {"messages": [eval_api.unseal(event["sealed"]) for event in row.events
                             if event.get("type") == "operator_reply"]}


@router.get("/simulator/{identifier}/voice-eligibility")
def voice_eligibility(identifier: str, principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        return {"eligible": not row.suppressed and row.state == "AWAITING_CUSTOMER"}


class VoiceCallRequest(BaseModel):
    consent_verified: bool = False
    dnd_checked: bool = False


@router.post("/conversations/{identifier}/voice-call")
def trigger_conversation_voice_call(
    identifier: str,
    body: VoiceCallRequest = VoiceCallRequest(),
    principal: Principal = Depends(require_operator),
):
    from backend.voice import trigger_voice_followup
    tenant = resolve_tenant(principal)
    try:
        return trigger_voice_followup(
            Session, identifier, tenant,
            consent_verified=body.consent_verified,
            dnd_checked=body.dnd_checked,
            approved_by=principal.actor_id,
        )
    except LookupError:
        raise HTTPException(404, "Conversation not found") from None
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from None


class CohortShipmentInput(BaseModel):
    awb: str = Field(min_length=1, max_length=100)
    status: Literal["PENDING", "DELIVERED", "RTO_CONFIRMED"]
    channel_cost_inr: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    voice_cost_inr: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class CohortImport(BaseModel):
    cohort_id: str = Field(min_length=1, max_length=100)
    shipments: list[CohortShipmentInput] = Field(min_length=1, max_length=1000)


@router.put("/pilot/cohorts/cod")
def import_cod_cohort(body: CohortImport, principal: Principal = Depends(require_admin)):
    """Upsert the client's complete COD cohort in batches, including pending shipments."""
    tenant = resolve_tenant(principal)
    if len({row.awb for row in body.shipments}) != len(body.shipments):
        raise HTTPException(422, "Duplicate AWB in batch")
    with Session.begin() as session:
        for item in body.shipments:
            key = (tenant, body.cohort_id, item.awb)
            row = session.get(PilotCohortShipment, key)
            if row is None:
                row = PilotCohortShipment(tenant_id=tenant, cohort_id=body.cohort_id, awb=item.awb)
                session.add(row)
            row.status = item.status
            row.channel_cost_inr = item.channel_cost_inr
            row.voice_cost_inr = item.voice_cost_inr
    return {"upserted": len(body.shipments)}


@router.get("/metrics")
def metrics(principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        return calculate(session, tenant)


@router.get("/eval-summary")
def eval_summary(principal: Principal = Depends(require_viewer)):
    """Serve checked-in sanitized evaluation summary JSON for the Ops Evaluation Breakdown view."""
    resolve_tenant(principal)
    summary_path = Path(__file__).resolve().parent.parent / "evals" / "results" / "latest_summary.json"
    if not summary_path.is_file():
        return {"available": False}
    try:
        data = json.loads(summary_path.read_text(encoding="utf-8"))
        return {"available": True, **data}
    except (OSError, ValueError):
        return {"available": False}


outcome_task: asyncio.Task | None = None
outcome_statuses: dict[str, dict] = {}


async def refresh_outcomes(tenant: str | None = None):
    settings = get_settings()
    tenant = tenant or demo_tenant()
    status_bucket = _get_outcome_status(tenant)
    tms_key = tenants.resolve_tenant_tms_key(Session, tenant)
    client = TMSClient(settings.tms_base_url, tms_key, eval_api.get_limiter())
    client.max_rate_wait = None
    client.background = True
    try:
        with Session() as session:
            candidates = set(session.scalars(select(Conversation.awb).join(
                Outbox, Outbox.conversation_id == Conversation.id).where(
                Conversation.tenant_id == tenant, Outbox.status.like("SUCCEEDED%"),
                Outbox.action.in_(["reattempt", "address_update", "prepaid", "rto"]))))
            existing = {r.awb: r.observed_at for r in session.scalars(select(ShipmentObservation).where(
                ShipmentObservation.tenant_id == tenant))}
            awbs = sorted(candidates, key=lambda awb: (awb in existing, str(existing.get(awb, ""))))[:50]
        for awb in awbs:
            try:
                shipment = await client.shipment(awb)
                status = str(shipment.get("status") or "UNKNOWN")[:80]
                with Session.begin() as session:
                    row = session.get(ShipmentObservation, (tenant, awb))
                    if not row:
                        row = ShipmentObservation(tenant_id=tenant, awb=awb, status=status)
                        session.add(row)
                    row.status = status
                    row.observed_at = datetime.now(timezone.utc)
                status_bucket["checked"] += 1
            except httpx.HTTPError:
                status_bucket["errors"] += 1
        status_bucket["state"] = "complete"
    except Exception as error:
        logger.warning("Outcome refresh failed (%s)", type(error).__name__)
        status_bucket["state"] = "failed"
    finally:
        await client.close()


@router.post("/refresh-outcomes")
async def start_outcomes(principal: Principal = Depends(require_operator)):
    _require_demo_mode()
    global outcome_task
    tenant = resolve_tenant(principal)
    status_bucket = _get_outcome_status(tenant)
    if outcome_task is None or outcome_task.done():
        status_bucket.update(state="running", checked=0, errors=0)
        outcome_task = asyncio.create_task(refresh_outcomes(tenant=tenant))
    return dict(status_bucket)


@router.get("/refresh-outcomes")
def outcomes_progress(principal: Principal = Depends(require_viewer)):
    return dict(_get_outcome_status(resolve_tenant(principal)))


class DemoStart(BaseModel):
    awb: str = Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=100)


@router.post("/simulator/start")
async def simulator_start(body: DemoStart, principal: Principal = Depends(require_operator)):
    _require_demo_mode()
    settings = get_settings()
    if not settings.demo_tms_key:
        raise HTTPException(503, "Configure a disposable demo TMS key")
    return await eval_api.start(eval_api.StartRequest(awb=body.awb, tms_api_key=settings.demo_tms_key))


@router.post("/simulator/{identifier}/messages")
async def simulator_message(identifier: str, body: eval_api.MessageRequest,
                            principal: Principal = Depends(require_operator)):
    _require_demo_mode()
    tenant = resolve_tenant(principal)
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
    diagnostics = {}
    token = trace_context.set(diagnostics)
    try:
        response = await eval_api.message(identifier, body)
    finally:
        trace_context.reset(token)
    diagnostics.update(inspector_status(identifier, principal))
    return {**response, "inspector": diagnostics}


@router.get("/simulator/{identifier}/inspector-status")
def inspector_status(identifier: str, principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        conversation = session.get(Conversation, identifier)
        if not conversation or conversation.tenant_id != tenant:
            raise HTTPException(404, "Conversation not found")
        query = select(Outbox).where(Outbox.conversation_id == identifier)
        return {"state": conversation.state, "outbox": [
            {"operation": row.key[:12], "action": row.action, "status": row.status,
             "attempts": row.attempts, "next_attempt_at": row.next_attempt_at}
            for row in session.scalars(query)]}


async def sync_ndrs(tenant: str | None = None):
    settings = get_settings()
    tenant = tenant or demo_tenant()
    status_bucket = _get_sync_status(tenant)
    tms_key = tenants.resolve_tenant_tms_key(Session, tenant)
    use_lease = (settings.coordinator_mode or "local").strip().lower() == "database"
    worker_id = default_worker_id("sync")
    lease_token = None
    if use_lease:
        lease_token = claim_sync_checkpoint(Session, tenant, worker_id, lease_seconds=120)
        if lease_token is None:
            status_bucket["state"] = "running"
            return "lease_busy"
    client = TMSClient(settings.tms_base_url, tms_key, eval_api.get_limiter())
    client.max_rate_wait = None
    client.background = True
    try:
        credential = eval_api.cipher().encrypt(tms_key.encode()).decode()
        with Session.begin() as session:
            checkpoint = session.get(SyncCheckpoint, tenant)
            if not checkpoint and not use_lease:
                checkpoint = SyncCheckpoint(tenant_id=tenant, next_page=1, processed=0)
                session.add(checkpoint)
            if checkpoint.state == "complete":
                checkpoint.next_page = 1
                checkpoint.processed = 0
            checkpoint.state = "running"
            page_number = checkpoint.next_page
            status_bucket["processed"] = checkpoint.processed
        while page_number:
            result = await client.request("GET", "/v1/ndr", params={
                "status": "open", "page": page_number, "per_page": 50})
            rows = result.get("data")
            if not isinstance(rows, list) or any(
                not isinstance(row, dict) or any(not isinstance(row.get(field), str) or not row[field]
                    for field in ("awb", "ndr_id", "reason_code")) for row in rows
            ):
                raise ValueError("Invalid NDR rows")
            next_page = result.get("next_page")
            if next_page is not None and (not isinstance(next_page, int) or next_page <= page_number):
                raise ValueError("Invalid pagination")
            with Session.begin() as session:
                checkpoint = session.get(SyncCheckpoint, tenant)
                if use_lease and (checkpoint is None or checkpoint.lease_owner != worker_id
                                  or checkpoint.fencing_token != lease_token):
                    return "stale_lease"
                awbs = [row["awb"] for row in result["data"]]
                existing = {tuple(item) for item in session.execute(select(Conversation.awb, Conversation.ndr_id).where(
                    Conversation.tenant_id == tenant, Conversation.awb.in_(awbs)))}
                suppressed = set(session.scalars(select(Conversation.awb).where(
                    Conversation.tenant_id == tenant, Conversation.awb.in_(awbs), Conversation.suppressed.is_(True))))
                for row in result["data"]:
                    identity = (row["awb"], row["ndr_id"])
                    if identity not in existing:
                        session.add(Conversation(id=str(uuid.uuid4()), awb=row["awb"], ndr_id=row["ndr_id"],
                                                 credential=credential, tenant_id=tenant, brand=row.get("brand", ""),
                                                 state="OPTED_OUT" if row["awb"] in suppressed else "QUEUED",
                                                 ndr_at=source_timestamp(row.get("attempted_at")),
                                                 suppressed=row["awb"] in suppressed,
                                                 reason_code=row["reason_code"],
                                                 events=[{"type": "ndr_ingested", "at": datetime.now(timezone.utc).isoformat()}]))
                        existing.add(identity)
                checkpoint.processed += len(result["data"])
                checkpoint.next_page = next_page or 1
                checkpoint.state = "running" if next_page else "complete"
                status_bucket["processed"] = checkpoint.processed
            page_number = next_page
        if use_lease and lease_token is not None:
            release_sync_checkpoint(Session, tenant, worker_id, lease_token, state="complete")
        status_bucket["state"] = "complete"
        record_heartbeat(Session, worker_id, "sync", "ok", {"processed": status_bucket["processed"]})
        return "complete"
    except Exception as error:
        logger.warning("NDR sync failed (%s)", type(error).__name__)
        status_bucket["state"] = "failed"
        record_heartbeat(Session, worker_id, "sync", "error", {"error": type(error).__name__})
        if use_lease and lease_token is not None:
            release_sync_checkpoint(Session, tenant, worker_id, lease_token, state="failed")
        else:
            with Session.begin() as session:
                checkpoint = session.get(SyncCheckpoint, tenant)
                if checkpoint:
                    checkpoint.state = "failed"
        return "failed"
    finally:
        await client.close()


@router.post("/sync")
async def start_sync(principal: Principal = Depends(require_operator)):
    _require_demo_mode()
    global sync_task
    tenant = resolve_tenant(principal)
    if not get_settings().demo_tms_key:
        raise HTTPException(503, "Configure a disposable demo TMS key")
    status_bucket = _get_sync_status(tenant)
    if sync_task is None or sync_task.done():
        status_bucket.update(state="running", processed=0)
        sync_task = asyncio.create_task(sync_ndrs(tenant=tenant))
    return dict(status_bucket)


@router.get("/sync")
def sync_progress(principal: Principal = Depends(require_viewer)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        checkpoint = session.get(SyncCheckpoint, tenant)
        if checkpoint and (sync_task is None or sync_task.done()) and checkpoint.state in {"running", "failed"}:
            return {"state": "interrupted" if checkpoint.state == "running" else "failed",
                    "processed": checkpoint.processed, "next_page": checkpoint.next_page}
    return dict(_get_sync_status(tenant))


async def poll_ndrs():
    while True:
        await asyncio.sleep(60)
        if get_settings().demo_tms_key:
            await start_sync()


def set_poller(enabled):
    global poller_task
    if enabled and (poller_task is None or poller_task.done()):
        poller_task = asyncio.create_task(poll_ndrs())
    elif not enabled and poller_task is not None:
        poller_task.cancel()
        poller_task = None


class PollerSetting(BaseModel):
    enabled: bool


@router.get("/poller")
def poller_status(principal: Principal = Depends(require_viewer)):
    return {"enabled": poller_task is not None and not poller_task.done(), "interval_seconds": 60}


@router.post("/poller")
async def configure_poller(body: PollerSetting, principal: Principal = Depends(require_admin)):
    _require_demo_mode()
    if body.enabled:
        resolve_tenant(principal)
    set_poller(body.enabled)
    return {"enabled": poller_task is not None and not poller_task.done(), "interval_seconds": 60}


def start_services():
    set_poller(get_settings().enable_ndr_poller and bool(get_settings().demo_tms_key)
               and (get_settings().auth_mode or "demo").strip().lower() == "demo")


async def stop_services():
    global poller_task
    pending = [task for task in (poller_task, sync_task, outcome_task) if task is not None]
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    poller_task = None


@router.post("/recover")
async def recover(principal: Principal = Depends(require_operator)):
    return await recover_pending(resolve_tenant(principal))


@router.post("/check-reminders")
def check_reminders(principal: Principal = Depends(require_operator)):
    from backend.reminders import advance
    return advance(tenant=resolve_tenant(principal))


class RetentionRunRequest(BaseModel):
    dry_run: bool = True
    batch_size: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class LegalHoldCreate(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=128)
    reason_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")


class DeletionRequestBody(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=128)


@router.get("/health/workers")
def workers_health(principal: Principal = Depends(require_admin)):
    tenant = resolve_tenant(principal)
    summary = worker_health_summary(Session, tenant_id=tenant)
    with Session() as session:
        outbound_failed = len(list(session.scalars(select(OutboundMessage.id).where(
            OutboundMessage.tenant_id == tenant,
            OutboundMessage.status.in_(["FAILED", "UNKNOWN_NEEDS_REVIEW"]),
        ))))
    summary["outbound_failed_or_unknown"] = outbound_failed
    return summary


@router.get("/health/operations")
def operations_health(principal: Principal = Depends(require_viewer)):
    from backend.observability import operational_summary
    with Session() as session:
        return operational_summary(session, resolve_tenant(principal))


@router.get("/retention/inventory")
def retention_inventory(principal: Principal = Depends(require_admin)):
    return {"inventory": list(retention.DATA_INVENTORY)}


@router.post("/retention/run")
def retention_run(body: RetentionRunRequest, principal: Principal = Depends(require_admin)):
    if not body.dry_run and not get_settings().retention_enabled:
        raise HTTPException(403, "Retention deletion is disabled (RETENTION_ENABLED=false)")
    return retention.run_retention(
        Session,
        resolve_tenant(principal),
        dry_run=body.dry_run,
        batch_size=body.batch_size,
        offset=body.offset,
        retention_days=body.retention_days,
    )


@router.get("/legal-holds")
def get_legal_holds(active_only: bool = True, principal: Principal = Depends(require_admin)):
    return {"holds": retention.list_legal_holds(Session, resolve_tenant(principal), active_only=active_only)}


@router.post("/legal-holds")
def add_legal_hold(body: LegalHoldCreate, principal: Principal = Depends(require_admin)):
    try:
        return retention.create_legal_hold(Session, resolve_tenant(principal), body.conversation_id,
                                 body.reason_code, principal.actor_id)
    except LookupError:
        raise HTTPException(404, "Conversation not found") from None


@router.post("/legal-holds/{hold_id}/release")
def release_hold(hold_id: str, principal: Principal = Depends(require_admin)):
    try:
        return retention.release_legal_hold(Session, resolve_tenant(principal), hold_id)
    except LookupError:
        raise HTTPException(404, "Legal hold not found") from None


@router.get("/deletions")
def list_deletions(principal: Principal = Depends(require_admin)):
    tenant = resolve_tenant(principal)
    with Session() as session:
        rows = session.scalars(
            select(DeletionRequest)
            .where(DeletionRequest.tenant_id == tenant)
            .order_by(DeletionRequest.created_at.desc())
            .limit(200)
        )
        return {"deletions": [{
            "id": r.id, "target_id": r.target_id, "requested_by": r.requested_by,
            "status": r.status, "summary": r.summary, "created_at": r.created_at.isoformat(),
        } for r in rows]}


@router.post("/deletions")
def create_deletion(body: DeletionRequestBody, principal: Principal = Depends(require_admin)):
    return retention.execute_deletion_request(Session, resolve_tenant(principal), body.conversation_id, principal.actor_id)


class TenantCredentialUpdate(BaseModel):
    tms_api_key: str = Field(min_length=1, max_length=512)


@router.get("/tenant/tms-credential/status")
def tenant_credential_status(principal: Principal = Depends(require_admin)):
    tenant = resolve_tenant(principal)
    return {"tenant_id": tenant, "configured": tenants.has_tenant_tms_key(Session, tenant)}


@router.put("/tenant/tms-credential")
def update_tenant_credential(body: TenantCredentialUpdate, principal: Principal = Depends(require_admin)):
    tenant = resolve_tenant(principal)
    try:
        tenants.set_tenant_tms_key(Session, tenant, body.tms_api_key, principal.actor_id)
    except ValueError as err:
        raise HTTPException(422, str(err)) from None
    return {"tenant_id": tenant, "configured": True}


@router.post("/crypto/rotate")
def rotate_crypto(limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
                  principal: Principal = Depends(require_admin)):
    return retention.rotate_tenant_ciphertexts(Session, resolve_tenant(principal), limit=limit, offset=offset)
