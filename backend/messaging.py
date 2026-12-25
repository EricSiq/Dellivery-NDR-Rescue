"""Channel abstraction, local fake adapter, signed inbound webhooks, and outbound delivery queue."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import time
from typing import Protocol
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.config import get_settings
from backend.coordination import is_postgres
from backend.crypto import seal, unseal
from backend.store import ChannelIdentity, Conversation, InboundEvent, OutboundMessage, Session

router = APIRouter(prefix="/api/webhooks/messaging")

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
    payload_hash = hashlib.sha256(raw_body).hexdigest()
    try:
        with Session.begin() as session:
            mapping = session.get(ChannelIdentity, (channel, external_id))
            if not mapping or not mapping.enabled:
                raise HTTPException(403, "Unknown or disabled channel identity")
            if claimed_tenant is not None and str(claimed_tenant) != mapping.tenant_id:
                raise HTTPException(403, "Tenant identity mismatch")
            tenant_id = mapping.tenant_id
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
