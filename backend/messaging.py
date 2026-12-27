"""Channel abstraction, local fake adapter, signed inbound webhooks, and outbound delivery queue."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from typing import Protocol
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.config import get_settings
from backend.coordination import default_worker_id, is_postgres, record_heartbeat
from backend.crypto import seal, unseal
from backend.store import (
    ChannelBinding,
    ChannelIdentity,
    Conversation,
    InboundEvent,
    InboundReceipt,
    OutboundMessage,
    RecipientSuppression,
    ShipmentChannelAssociation,
    Session,
)


def lock_recipient(session, tenant, channel, sender):
    from backend.coordination import lock_shipment_xact
    phone = recipient_phone(sender)
    scope = f"phone:{phone}" if phone else f"{channel}:{sender}"
    lock_shipment_xact(session, tenant, f"recipient:{scope}")


def recipient_phone(sender):
    """Recognize Indian mobile numbers in provider sender IDs."""
    compact = re.sub(r"[\s()+-]", "", sender)
    if re.fullmatch(r"[6-9]\d{9}", compact):
        return "91" + compact
    if re.fullmatch(r"91[6-9]\d{9}", compact):
        return compact
    return None


def recipient_suppressed(session, tenant, channel, sender):
    phone = recipient_phone(sender)
    return (session.get(RecipientSuppression, (tenant, channel, sender)) is not None
            or bool(phone and session.get(RecipientSuppression, (tenant, "phone", phone))))


def bound_recipient_suppressed(session, tenant, channel, conversation_id):
    for model in (ChannelBinding, ShipmentChannelAssociation):
        senders = session.scalars(select(model.sender_id).where(
            model.tenant_id == tenant, model.channel == channel,
            model.conversation_id == conversation_id, model.enabled.is_(True),
        ))
        if any(recipient_suppressed(session, tenant, channel, sender) for sender in senders):
            return True
    return False


def tenant_in_pilot(tenant):
    allowed = {value.strip() for value in get_settings().pilot_tenant_allowlist.split(",") if value.strip()}
    return not allowed or tenant in allowed


def suppress_recipient(session, tenant, channel, sender):
    lock_recipient(session, tenant, channel, sender)
    if session.get(RecipientSuppression, (tenant, channel, sender)) is None:
        session.add(RecipientSuppression(tenant_id=tenant, channel=channel, sender_id=sender))
    phone = recipient_phone(sender)
    if phone and session.get(RecipientSuppression, (tenant, "phone", phone)) is None:
        session.add(RecipientSuppression(tenant_id=tenant, channel="phone", sender_id=phone))
    legacy = select(ChannelBinding.conversation_id).where(
        ChannelBinding.tenant_id == tenant, ChannelBinding.channel == channel,
        ChannelBinding.sender_id == sender,
    )
    associations = select(ShipmentChannelAssociation.conversation_id).where(
        ShipmentChannelAssociation.tenant_id == tenant, ShipmentChannelAssociation.channel == channel,
        ShipmentChannelAssociation.sender_id == sender,
    )
    conversations = legacy.union(associations)
    session.execute(update(OutboundMessage).where(
        OutboundMessage.tenant_id == tenant, OutboundMessage.channel == channel,
        OutboundMessage.conversation_id.in_(conversations),
        OutboundMessage.status == "QUEUED", OutboundMessage.kind != "opt_out_ack",
    ).values(status="CANCELLED", error_class="recipient_suppressed"))


class StaleInboundLease(Exception):
    """Raised when an inbound worker lost its lease before committing."""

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
_RECEIPT_RANK = {"QUEUED": 0, "ACCEPTED": 1, "DELIVERED": 2, "READ": 3}
_TERMINAL_RECEIPTS = frozenset({"READ", "CANCELLED"})


@dataclass(frozen=True)
class SendResult:
    status: str  # "accepted" | "failed" | "unknown" | "retryable"
    provider_message_id: str | None = None
    error_class: str | None = None
    retry_after_seconds: int | None = None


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
    if (not secret or not re.fullmatch(r"[0-9]{1,12}", timestamp_header or "")
            or not re.fullmatch(r"v1=[0-9a-f]{64}", signature_header.strip())):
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


def enqueue_outbound_in_session(
    session,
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
    if not tenant_in_pilot(tenant_id):
        raise PermissionError("Tenant outside pilot")
    if template_name not in APPROVED_TEMPLATES:
        raise ValueError("Unapproved messaging template")
    now = now or datetime.now(timezone.utc)
    key = idempotency_key or hashlib.sha256(
        f"{tenant_id}:{conversation_id}:{channel}:{kind}:{template_name}:{uuid.uuid4().hex}".encode()
    ).hexdigest()
    existing = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == key)).first()
    if existing is not None:
        return {"id": existing.id, "idempotency_key": existing.idempotency_key, "status": existing.status,
                "deduplicated": True}
    conv = session.get(Conversation, conversation_id)
    if not conv or conv.tenant_id != tenant_id:
        raise LookupError("Conversation not found")
    if conv.suppressed and kind != "opt_out_ack":
        raise PermissionError("Conversation opted out")
    if kind != "opt_out_ack" and bound_recipient_suppressed(session, tenant_id, channel, conversation_id):
        raise PermissionError("Recipient opted out")
    recipients = set()
    for model in (ChannelBinding, ShipmentChannelAssociation):
        recipients.update(session.execute(select(model.external_id, model.sender_id).where(
            model.tenant_id == tenant_id, model.conversation_id == conversation_id,
            model.channel == channel, model.enabled.is_(True),
        )).all())
    recipient = None
    if len(recipients) == 1:
        external_id, sender_id = recipients.pop()
        recipient = {"external_id": external_id, "sender_id": sender_id}
    msg_id = uuid.uuid4().hex
    session.add(OutboundMessage(
        id=msg_id,
        idempotency_key=key,
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        channel=channel,
        kind=kind,
        template_name=template_name,
        payload=seal({"body": body, "recipient": recipient, "language": next(
            (event["language"] for event in reversed(conv.events or []) if event.get("language")), "en")}),
        status="QUEUED",
        created_at=now,
        updated_at=now,
    ))
    return {"id": msg_id, "idempotency_key": key, "status": "QUEUED", "deduplicated": False}


def enqueue_bound_message(session, conversation, kind, template_name, body, key):
    """Queue only when a trusted channel binding exists."""
    if not get_settings().outbound_messaging_enabled:
        return None
    binding = session.scalars(select(ShipmentChannelAssociation).where(
        ShipmentChannelAssociation.tenant_id == conversation.tenant_id,
        ShipmentChannelAssociation.conversation_id == conversation.id,
        ShipmentChannelAssociation.enabled.is_(True),
    ).order_by(ShipmentChannelAssociation.channel, ShipmentChannelAssociation.external_id,
               ShipmentChannelAssociation.sender_id)).first()
    if binding is None:
        binding = session.scalars(select(ChannelBinding).where(
        ChannelBinding.tenant_id == conversation.tenant_id,
        ChannelBinding.conversation_id == conversation.id,
        ChannelBinding.enabled.is_(True),
        ).order_by(ChannelBinding.channel, ChannelBinding.external_id, ChannelBinding.sender_id)).first()
    if binding is None:
        raise HTTPException(409, "Verified channel binding required")
    return enqueue_outbound_in_session(
        session, tenant_id=conversation.tenant_id, conversation_id=conversation.id,
        channel=binding.channel, kind=kind, template_name=template_name,
        body=body, idempotency_key=key,
    )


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
    with sessions.begin() as session:
        return enqueue_outbound_in_session(
            session,
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            channel=channel,
            kind=kind,
            template_name=template_name,
            body=body,
            idempotency_key=idempotency_key,
            now=now,
        )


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


def authorize_dispatch(sessions, message_id, worker_id, token):
    """Serialize the send reservation with STOP. Reserved sends may already be in flight."""
    with sessions.begin() as session:
        message = session.get(OutboundMessage, message_id)
        if not message or message.lease_owner != worker_id or message.fencing_token != token:
            return False
        senders = set()
        for model in (ChannelBinding, ShipmentChannelAssociation):
            senders.update(session.scalars(select(model.sender_id).where(
                model.tenant_id == message.tenant_id, model.channel == message.channel,
                model.conversation_id == message.conversation_id, model.enabled.is_(True),
            )))
        for sender in sorted(senders):
            lock_recipient(session, message.tenant_id, message.channel, sender)
        session.refresh(message)
        conv = session.get(Conversation, message.conversation_id)
        blocked = not conv or not tenant_in_pilot(message.tenant_id)
        if conv and conv.state == "HUMAN_TAKEOVER" and message.kind not in {"operator_reply", "opt_out_ack"}:
            blocked = True
        if message.kind != "opt_out_ack":
            blocked = blocked or conv.suppressed or bound_recipient_suppressed(
                session, message.tenant_id, message.channel, message.conversation_id)
        if message.lease_owner != worker_id or message.fencing_token != token or message.status != "QUEUED":
            return False
        message.status = "CANCELLED" if blocked else "SENDING"
        message.updated_at = datetime.now(timezone.utc)
        if blocked:
            message.lease_owner = None
            message.lease_expires_at = None
        return not blocked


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
        outside_pilot = not tenant_in_pilot(msg.tenant_id)
        if kind != "opt_out_ack":
            suppressed = suppressed or bound_recipient_suppressed(session, msg.tenant_id, channel, conversation_id)

    if outside_pilot:
        return "CANCELLED" if _finish_outbound(
            sessions, message_id, worker_id, token, status="CANCELLED", error_class="outside_pilot"
        ) else "stale_lease"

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

    decoded = unseal(sealed_payload)
    body = decoded["body"]
    if not authorize_dispatch(sessions, message_id, worker_id, token):
        return "cancelled_or_stale"
    started = time.monotonic()
    from backend.whatsapp import WhatsAppChannel
    recipient_arg = {"recipient": decoded.get("recipient"), "language": decoded.get("language")} if isinstance(adapter, WhatsAppChannel) else {}
    result = await adapter.send(
        channel=channel,
        conversation_id=conversation_id,
        template_name=template_name,
        body=body,
        idempotency_key=idem_key,
        **recipient_arg,
    )
    latency_ms = round((time.monotonic() - started) * 1000)
    if result.status == "retryable":
        delay = min(300, max(1, result.retry_after_seconds or 30, 2 ** (attempts + 1)))
        retry = attempts + 1 < 4
        ok = _finish_outbound(
            sessions, message_id, worker_id, token, status="QUEUED" if retry else "FAILED",
            attempts=attempts + 1, error_class=result.error_class, provider_latency_ms=latency_ms,
            next_attempt_at=now + timedelta(seconds=delay) if retry else None,
        )
        return ("RETRY_SCHEDULED" if retry else "FAILED") if ok else "stale_lease"
    if result.status == "accepted":
        ok = _finish_outbound(
            sessions, message_id, worker_id, token,
            status="ACCEPTED", provider_message_id=result.provider_message_id,
            attempts=attempts + 1, error_class=None, next_attempt_at=None, provider_latency_ms=latency_ms,
        )
        return "ACCEPTED" if ok else "stale_lease"
    if result.status == "unknown":
        ok = _finish_outbound(
            sessions, message_id, worker_id, token,
            status="UNKNOWN_NEEDS_REVIEW", attempts=attempts + 1, error_class=result.error_class,
            provider_latency_ms=latency_ms,
        )
        return "UNKNOWN_NEEDS_REVIEW" if ok else "stale_lease"
    ok = _finish_outbound(
        sessions, message_id, worker_id, token,
        status="FAILED", attempts=attempts + 1, error_class=result.error_class, provider_latency_ms=latency_ms,
    )
    return "FAILED" if ok else "stale_lease"


def _apply_receipt_in_session(
    session,
    tenant_id: str,
    provider_message_id: str,
    receipt_status: str,
    receipt_at: datetime | None = None,
) -> str:
    normalized = (receipt_status or "").strip().upper()
    if normalized not in {"ACCEPTED", "DELIVERED", "READ", "FAILED"}:
        raise ValueError("Unsupported receipt status")
    now = receipt_at or datetime.now(timezone.utc)
    msg = session.scalars(select(OutboundMessage).where(
        OutboundMessage.tenant_id == tenant_id,
        OutboundMessage.provider_message_id == provider_message_id,
    ).with_for_update()).first()
    if not msg:
        return "not_found"
    current = msg.status
    if current in {"DELIVERED", "READ"} and normalized == "FAILED":
        return "ignored"
    if current == "FAILED" and normalized not in {"DELIVERED", "READ"}:
        return "ignored"
    if current in _TERMINAL_RECEIPTS or current == normalized:
        return "ignored"
    if normalized in _RECEIPT_RANK and current in _RECEIPT_RANK and _RECEIPT_RANK[normalized] < _RECEIPT_RANK[current]:
        return "ignored"
    msg.status = normalized
    if not (current == "DELIVERED" and normalized == "READ" and msg.receipt_at):
        msg.receipt_at = now
    msg.updated_at = now
    return normalized


def apply_receipt(
    sessions,
    tenant_id: str,
    provider_message_id: str,
    receipt_status: str,
    receipt_at: datetime | None = None,
) -> str:
    """Apply a delivery receipt safely, ignoring duplicate or out-of-order regressions."""
    with sessions.begin() as session:
        return _apply_receipt_in_session(session, tenant_id, provider_message_id, receipt_status, receipt_at)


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

    return persist_webhook_event(channel, payload, raw_body)


def persist_webhook_event(channel: str, payload: dict, raw_body: bytes, *, allow_routing_review=False):
    """Persist an already authenticated, normalized provider event."""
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
        if not receipt_provider_id or receipt_status not in {"ACCEPTED", "DELIVERED", "READ", "FAILED"}:
            raise HTTPException(422, "Invalid receipt event")

    conv_id = str(payload["conversation_id"]).strip() if payload.get("conversation_id") else None
    sender_id = str(payload.get("sender_id") or "").strip() or None
    msg_text = str(payload["text"]).strip() if isinstance(payload.get("text"), str) else None
    if event_type == "message" and msg_text is not None and len(msg_text) > 4000:
        raise HTTPException(422, "Message text too long")
    sealed_inbound = seal({"text": msg_text, "sender_id": sender_id}) if event_type == "message" and msg_text else None
    payload_hash = hashlib.sha256(raw_body).hexdigest()
    receipt_status_result = None
    try:
        with Session.begin() as session:
            mapping = session.get(ChannelIdentity, (channel, external_id))
            if not mapping or not mapping.enabled:
                raise HTTPException(403, "Unknown or disabled channel identity")
            if claimed_tenant is not None and str(claimed_tenant) != mapping.tenant_id:
                raise HTTPException(403, "Tenant identity mismatch")
            tenant_id = mapping.tenant_id
            routing_review = False
            if event_type == "message":
                if not sender_id:
                    raise HTTPException(422, "sender_id is required for inbound messages")
                binding = session.get(ChannelBinding, (channel, external_id, sender_id))
                if binding is None or not binding.enabled or binding.tenant_id != tenant_id:
                    raise HTTPException(403, "Unknown or disabled channel sender binding")
                candidates = set(session.scalars(select(ShipmentChannelAssociation.conversation_id).where(
                    ShipmentChannelAssociation.tenant_id == tenant_id,
                    ShipmentChannelAssociation.channel == channel,
                    ShipmentChannelAssociation.external_id == external_id,
                    ShipmentChannelAssociation.sender_id == sender_id,
                    ShipmentChannelAssociation.enabled.is_(True),
                )))
                if not candidates:
                    candidates = {binding.conversation_id}
                if conv_id and conv_id not in candidates:
                    raise HTTPException(403, "Channel sender conversation mismatch")
                if not conv_id and len(candidates) != 1:
                    from backend.agent import is_stop
                    if msg_text and is_stop(msg_text):
                        conv_id = sorted(candidates)[0]
                    elif allow_routing_review:
                        routing_review = True
                    else:
                        raise HTTPException(409, "Conversation identifier required for multiple shipments")
                if not routing_review:
                    conv_id = conv_id or next(iter(candidates))
                # Suppress at ingress, before a worker can dispatch another send.
                # Conversation/TMS opt-out is completed by the durable inbound worker.
                from backend.agent import is_stop
                if msg_text and is_stop(msg_text):
                    suppress_recipient(session, tenant_id, channel, sender_id)
            if conv_id is not None:
                conv = session.get(Conversation, conv_id)
                if not conv or conv.tenant_id != tenant_id:
                    raise HTTPException(403, "Conversation tenant mismatch")
            event_row = InboundEvent(
                provider_event_id=event_id,
                tenant_id=tenant_id,
                channel=channel,
                external_id=external_id,
                conversation_id=conv_id,
                payload_hash=payload_hash,
                payload=sealed_inbound,
                status="routing_review" if routing_review else "persisted",
            )
            if event_type == "receipt":
                # Persist and apply in one transaction so a crash cannot burn event_id unapplied.
                receipt_status_result = _apply_receipt_in_session(
                    session,
                    tenant_id=tenant_id,
                    provider_message_id=receipt_provider_id,
                    receipt_status=receipt_status,
                )
                if receipt_status_result == "not_found":
                    # A receipt can arrive before the send response is committed.
                    # Leave its ID unconsumed so the provider can retry.
                    return {"status": "not_found", "event_id": event_id}
                event_row.status = f"receipt_{receipt_status_result}"
                event_row.processed_at = datetime.now(timezone.utc)
            session.add(event_row)
    except IntegrityError:
        return {"status": "duplicate", "event_id": event_id}

    if event_type == "receipt":
        return {"status": receipt_status_result, "event_id": event_id}

    return {"status": "routing_review" if routing_review else "persisted", "event_id": event_id}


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


def finish_inbound_in_session(
    session,
    event_id: str,
    worker_id: str,
    fencing_token: int,
    status: str,
    error_class: str | None = None,
    defer_seconds: int = 0,
) -> bool:
    now = datetime.now(timezone.utc)
    lease_expires_at = now + timedelta(seconds=defer_seconds) if status == "persisted" and defer_seconds > 0 else None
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
            lease_expires_at=lease_expires_at,
            processed_at=now if status != "persisted" else None,
        ),
        execution_options={"synchronize_session": False},
    )
    return (result.rowcount or 0) == 1


def record_inbound_receipt_in_session(
    session,
    *,
    event_id: str,
    tenant_id: str,
    conversation_id: str,
    stage: str = "applied",
    operation_key: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    receipt = session.get(InboundReceipt, event_id)
    if receipt is None:
        session.add(InboundReceipt(
            event_id=event_id,
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            stage=stage,
            operation_key=operation_key,
            created_at=now,
            updated_at=now,
        ))
    else:
        receipt.stage = stage
        if operation_key is not None:
            receipt.operation_key = operation_key
        receipt.updated_at = now


def verify_inbound_lease_in_session(session, inbound_ctx: dict) -> bool:
    row = session.execute(
        select(InboundEvent.provider_event_id).where(
            InboundEvent.provider_event_id == inbound_ctx["event_id"],
            InboundEvent.lease_owner == inbound_ctx["worker_id"],
            InboundEvent.fencing_token == inbound_ctx["fencing_token"],
        )
    ).first()
    return row is not None


def finalize_inbound_in_session(
    session,
    inbound_ctx: dict,
    conversation_id: str,
    messages: list[str],
    *,
    kind: str = "reply",
    template_name: str = "ndr_confirmation",
    stage: str = "applied",
    operation_key: str | None = None,
) -> bool:
    """Atomically write processing receipt, enqueue outbound replies, and finish fenced lease."""
    event_id = inbound_ctx["event_id"]
    tenant_id = inbound_ctx["tenant_id"]
    channel = inbound_ctx["channel"]
    if not finish_inbound_in_session(
        session, event_id, inbound_ctx["worker_id"], inbound_ctx["fencing_token"], "processed"
    ):
        return False
    record_inbound_receipt_in_session(
        session,
        event_id=event_id,
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        stage=stage,
        operation_key=operation_key,
    )
    for idx, body in enumerate(messages):
        text = str(body or "").strip()
        if not text:
            continue
        try:
            enqueue_outbound_in_session(
                session,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                channel=channel,
                kind=kind,
                template_name=template_name,
                body=text,
                idempotency_key=f"reply:{event_id}:{idx}",
            )
        except PermissionError:
            pass
    return True


def _finish_inbound(
    sessions,
    event_id: str,
    worker_id: str,
    fencing_token: int,
    status: str,
    error_class: str | None = None,
    defer_seconds: int = 0,
) -> bool:
    with sessions.begin() as session:
        return finish_inbound_in_session(
            session, event_id, worker_id, fencing_token, status, error_class, defer_seconds=defer_seconds
        )


async def process_pending_inbound(sessions=None, limit: int = 20, worker_id: str | None = None) -> dict:
    """Process claimed inbound message events exactly once using leases, fencing tokens, receipts, and CAS."""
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
        inbound_ctx = {
            "event_id": event_id,
            "worker_id": worker_id,
            "fencing_token": fencing_token,
            "tenant_id": tenant_id,
            "channel": channel,
        }
        try:
            with sessions() as session:
                receipt = session.get(InboundReceipt, event_id)
                receipt_stage = receipt.stage if receipt else None
                receipt_op = receipt.operation_key if receipt else None
            if receipt_stage == "applied":
                # Already committed to conversation; never re-apply on lease recovery.
                if _finish_inbound(sessions, event_id, worker_id, fencing_token, "processed"):
                    processed += 1
                else:
                    stale += 1
                continue
            if receipt_stage == "confirming" and receipt_op:
                async with eval_api.conversation_locks[conv_id]:
                    await eval_api.finish_inbound_confirmation(conv_id, receipt_op, inbound_ctx)
                processed += 1
                continue
            content = unseal(sealed_payload)
            text = str(content.get("text") or "").strip()
            if not text:
                raise ValueError("Empty inbound message")
            if is_stop(text):
                await eval_api.stop_conversation(conv_id, text, inbound_ctx=inbound_ctx)
            else:
                async with eval_api.conversation_locks[conv_id]:
                    with sessions() as session:
                        conv = session.get(Conversation, conv_id)
                        expected_ver = int(conv.version or 0) if conv else None
                    await eval_api.process_message(
                        conv_id,
                        eval_api.MessageRequest(text=text, expected_version=expected_ver),
                        internal=True,
                        inbound_ctx=inbound_ctx,
                    )
            processed += 1
        except StaleInboundLease:
            stale += 1
        except HTTPException as error:
            if error.status_code == 409:
                # Re-queue cleanly when a concurrent STOP/correction won the version race.
                _finish_inbound(sessions, event_id, worker_id, fencing_token, "persisted",
                                error_class="VersionConflict")
            elif error.status_code == 503:
                with sessions() as session:
                    receipt = session.get(InboundReceipt, event_id)
                    confirming = receipt is not None and receipt.stage == "confirming"
                if confirming:
                    # Keep confirming receipts retryable so transient TMS 503s do not strand replies.
                    _finish_inbound(sessions, event_id, worker_id, fencing_token, "persisted",
                                    error_class="HTTP503", defer_seconds=30)
                elif _finish_inbound(sessions, event_id, worker_id, fencing_token, "failed",
                                     error_class="HTTP503"):
                    failed += 1
                else:
                    stale += 1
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
    if adapter is None:
        if get_settings().channel_provider == "whatsapp":
            from backend.whatsapp import WhatsAppChannel
            adapter = WhatsAppChannel()
        else:
            adapter = LocalFakeChannel()
    worker_id = worker_id or default_worker_id("outbound")
    now = now or datetime.now(timezone.utc)
    with sessions.begin() as session:
        session.execute(update(OutboundMessage).where(
            OutboundMessage.status == "SENDING", OutboundMessage.lease_expires_at <= now,
        ).values(status="UNKNOWN_NEEDS_REVIEW", error_class="SendLeaseExpired",
                 lease_owner=None, lease_expires_at=None))
    with sessions() as session:
        ids = list(session.scalars(
            select(OutboundMessage.id)
            .where(
                OutboundMessage.status == "QUEUED",
                OutboundMessage.channel != "voice",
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
            in_res = await process_pending_inbound(Session)
            out_res = await dispatch_outbound_batch(Session, worker_id=worker_id)
            await asyncio.to_thread(record_heartbeat, Session, worker_id, "messaging", "ok", {
                "inbound_processed": in_res.get("processed", 0),
                "outbound_dispatched": out_res.get("dispatched", 0),
            })
        except Exception as error:
            logger.warning("Messaging worker iteration failed (%s)", type(error).__name__)
            try:
                await asyncio.to_thread(record_heartbeat, Session, worker_id, "messaging", "error",
                                        {"error": type(error).__name__})
            except Exception:
                pass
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
