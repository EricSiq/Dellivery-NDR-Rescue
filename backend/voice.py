"""Gated outbound voice follow-up pipeline for unanswered NDR reminders.

Defaults to disabled (OUTBOUND_VOICE_ENABLED=false). Supports:
- LocalFakeVoiceAdapter (VOICE_PROVIDER=local_fake): in-process simulation only.
- WebhookVoiceAdapter (VOICE_PROVIDER=webhook): signed HTTPS submission to an
  approved external PSTN/IVR carrier gateway (requires explicit consent and DND
  verification plus carrier-side recipient resolution, status callbacks, and
  voice-originated opt-out propagation).

Durable voice jobs live in `outbound_messages` (channel="voice",
kind="voice_followup", idempotency_key="voice:<conversation_id>").
Calls already accepted by an external provider cannot be retracted locally;
STOP cancels queued/unclaimed jobs and blocks future attempts.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import uuid
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select, update

from backend.config import get_settings
from backend.coordination import is_postgres, lock_shipment_xact
from backend.policy import effective_language
from backend.store import Conversation, OutboundMessage

IST = ZoneInfo("Asia/Kolkata")
MIN_INACTIVITY_MINUTES = 30
ACTIVE_LOCK_SECONDS = 60
ALLOWED_ACCEPT_STATUSES = frozenset({200, 201, 202})
TERMINAL_ACCEPTED_STATUSES = frozenset({"ACCEPTED", "DELIVERED", "READ"})

VOICE_SCRIPTS = {
    "en": (
        "Hello, this is a delivery update from Dellivery. We could not complete your shipment "
        "attempt. Please reply in chat to pick a morning, afternoon, or evening slot, update your "
        "address, switch to prepaid, or say STOP to opt out."
    ),
    "hinglish": (
        "Namaste, yeh Dellivery ki taraf se delivery update hai. Aapka order deliver nahi ho saka. "
        "Kripya chat mein slot, naya address, ya prepaid option choose karein, ya STOP bhejein."
    ),
    "hi": (
        "नमस्ते, यह डेलिवरी की ओर से आपके ऑर्डर का अपडेट है। डिलीवरी पूरी नहीं हो सकी। "
        "कृपया चैट में नया समय, पता, या प्रीपेड विकल्प चुनें, या बंद करने के लिए STOP कहें।"
    ),
    "ta": (
        "வணக்கம், இது டெலிவரி ஆர்டர் புதுப்பிப்பு. உங்கள் டெலிவரி முடியவில்லை. "
        "தயவுசெய்து சாட்டில் புதிய நேரம், முகவரி அல்லது ப்ரீபெய்ட் விருப்பத்தைத் தேர்வு செய்யவும், "
        "அல்லது STOP எனத் தெரிவிக்கவும்."
    ),
}


@dataclass(frozen=True)
class VoiceCallResult:
    status: str  # "simulated" | "accepted" | "failed" | "unknown"
    provider: str
    provider_call_id: str | None = None
    reason: str | None = None


class LocalFakeVoiceAdapter:
    """In-process simulator that never dials a real phone number."""

    name = "local_fake"

    def place_call(self, *, tenant_id: str, conversation_id: str, language: str, script: str,
                   idempotency_key: str, consent_verified: bool, dnd_checked: bool) -> VoiceCallResult:
        return VoiceCallResult(
            status="simulated",
            provider=self.name,
            provider_call_id=f"sim-call:{idempotency_key}",
        )


class WebhookVoiceAdapter:
    """Signed HTTPS adapter for an approved external PSTN/IVR carrier gateway.

    Carrier contract:
    - Request includes `tenant_id`, `conversation_id`, `recipient_ref`
      (`conv:<conversation_id>` — resolved server-side by the carrier/backend
      binding without logging raw phone numbers), `language`, `script`,
      `idempotency_key`, `consent_verified`, and `dnd_checked`.
    - Acceptance requires HTTP 200/201/202 with JSON containing a non-empty
      string `call_id`. Redirects are never followed.
    - Status callbacks (answered/completed/failed) and voice-originated STOP
      opt-out propagation must be integrated separately per carrier contract.
    """

    name = "webhook"

    def __init__(self, url: str, secret: str, transport=None):
        self.url = url
        self.secret = secret
        self.transport = transport

    def place_call(self, *, tenant_id: str, conversation_id: str, language: str, script: str,
                   idempotency_key: str, consent_verified: bool, dnd_checked: bool) -> VoiceCallResult:
        payload = json.dumps({
            "event_id": idempotency_key,
            "tenant_id": tenant_id,
            "conversation_id": conversation_id,
            "recipient_ref": f"conv:{conversation_id}",
            "language": language,
            "script": script,
            "idempotency_key": idempotency_key,
            "consent_verified": consent_verified,
            "dnd_checked": dnd_checked,
        }, sort_keys=True, ensure_ascii=False).encode("utf-8")
        sig = "sha256=" + hmac.new(self.secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        try:
            with httpx.Client(transport=self.transport, timeout=15, follow_redirects=False) as client:
                response = client.post(
                    self.url,
                    content=payload,
                    headers={"Content-Type": "application/json", "X-Voice-Signature": sig,
                             "Idempotency-Key": idempotency_key},
                )
        except (httpx.TimeoutException, httpx.TransportError):
            return VoiceCallResult(status="unknown", provider=self.name, reason="transport_ambiguous")

        if 300 <= response.status_code < 400:
            return VoiceCallResult(status="failed", provider=self.name, reason=f"redirect_{response.status_code}")
        if response.status_code >= 500:
            return VoiceCallResult(status="unknown", provider=self.name, reason=f"http_{response.status_code}")
        if response.status_code not in ALLOWED_ACCEPT_STATUSES:
            return VoiceCallResult(status="failed", provider=self.name, reason=f"http_{response.status_code}")
        try:
            body = response.json()
        except ValueError:
            return VoiceCallResult(status="unknown", provider=self.name, reason="malformed_response")
        call_id = body.get("call_id") if isinstance(body, dict) else None
        if not isinstance(call_id, str) or not call_id.strip():
            return VoiceCallResult(status="failed", provider=self.name, reason="missing_call_id")
        return VoiceCallResult(status="accepted", provider=self.name, provider_call_id=call_id.strip())


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def validate_voice_configuration(config) -> None:
    if not config.outbound_voice_enabled:
        return
    provider = (config.voice_provider or "").strip().lower()
    if provider == "webhook":
        if not config.voice_webhook_url.startswith("https://") or not config.voice_webhook_secret.strip():
            raise RuntimeError("VOICE_PROVIDER=webhook requires an https:// VOICE_WEBHOOK_URL and VOICE_WEBHOOK_SECRET")
        return
    if provider != "local_fake":
        raise RuntimeError("Unsupported VOICE_PROVIDER; use 'local_fake' or 'webhook'")
    if (config.auth_mode or "demo").strip().lower() == "production":
        raise RuntimeError("Production outbound voice requires VOICE_PROVIDER=webhook with an approved carrier gateway")


def is_quiet_hours_ist(now: datetime, start_hour: int, end_hour: int) -> bool:
    hour = _aware(now).astimezone(IST).hour
    if start_hour == end_hour:
        return False
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def next_calling_window_utc(now: datetime, start_hour: int, end_hour: int) -> datetime:
    """Return `now` if callable in IST, else the start of the next open window (UTC)."""
    now_utc = _aware(now)
    if not is_quiet_hours_ist(now_utc, start_hour, end_hour):
        return now_utc
    local = now_utc.astimezone(IST)
    candidate = local.replace(hour=end_hour, minute=0, second=0, microsecond=0)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def _last_customer_activity(row: Conversation) -> datetime:
    latest = _aware(row.created_at)
    for event in row.events or ():
        if event.get("type") in {"reminder", "silence_handoff", "voice_call_queued",
                                 "voice_call_simulated", "voice_call_accepted",
                                 "voice_call_failed", "voice_call_unknown",
                                 "voice_deferred_quiet_hours"}:
            continue
        if not event.get("at"):
            continue
        try:
            ts = _aware(datetime.fromisoformat(event["at"]))
            if ts > latest:
                latest = ts
        except (ValueError, TypeError):
            pass
    return latest


def _has_unanswered_silence_handoff(row: Conversation) -> bool:
    last_handoff = -1
    last_customer = -1
    for idx, event in enumerate(row.events or ()):
        etype = event.get("type")
        if etype == "silence_handoff":
            last_handoff = idx
        elif etype in {"turn", "customer_during_takeover"}:
            last_customer = idx
    return last_handoff >= 0 and last_customer < last_handoff


def voice_block_reason(row: Conversation, now: datetime, settings=None) -> str | None:
    settings = settings or get_settings()
    now = _aware(now)
    if not settings.outbound_voice_enabled:
        return "outbound_voice_disabled"
    if row.suppressed or row.state == "OPTED_OUT":
        return "suppressed"
    if row.state != "HUMAN_TAKEOVER":
        return "invalid_state"
    if not row.reminder_sent:
        return "reminder_not_sent"
    if not _has_unanswered_silence_handoff(row):
        return "not_silence_handoff"
    if (now - _last_customer_activity(row)) < timedelta(minutes=MIN_INACTIVITY_MINUTES):
        return "recent_customer_activity"
    if is_quiet_hours_ist(now, settings.quiet_hours_start_ist, settings.quiet_hours_end_ist):
        return "quiet_hours_ist"
    return None


def _conversation_language(session, row: Conversation) -> str:
    language = next((e["language"] for e in reversed(row.events or ()) if "language" in e), "en")
    return effective_language(session, row.tenant_id, row.brand, language)


def enqueue_voice_followup_in_session(session, row: Conversation, *, now: datetime, settings=None) -> OutboundMessage:
    """Create or return the durable pending voice job inside the caller's transaction."""
    settings = settings or get_settings()
    now = _aware(now)
    idempotency_key = f"voice:{row.id}"
    existing = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == idempotency_key)).first()
    if existing is not None:
        return existing
    due_at = next_calling_window_utc(now, settings.quiet_hours_start_ist, settings.quiet_hours_end_ist)
    language = _conversation_language(session, row)
    job = OutboundMessage(
        id=str(uuid.uuid4()),
        idempotency_key=idempotency_key,
        tenant_id=row.tenant_id,
        conversation_id=row.id,
        channel="voice",
        kind="voice_followup",
        template_name="ndr_voice_followup",
        payload={"language": language, "recipient_ref": f"conv:{row.id}"},
        status="QUEUED",
        next_attempt_at=due_at,
        created_at=now,
        updated_at=now,
    )
    session.add(job)
    return job


def _append_event(session, row: Conversation, event: dict) -> None:
    session.execute(
        update(Conversation)
        .where(Conversation.id == row.id)
        .values(version=int(row.version or 0) + 1, events=[*(row.events or ()), event]),
        execution_options={"synchronize_session": False},
    )


def trigger_voice_followup(
    sessions,
    conversation_id: str,
    tenant_id: str,
    *,
    now: datetime | None = None,
    adapter=None,
    consent_verified: bool = False,
    dnd_checked: bool = False,
) -> dict:
    """Claim and dispatch one durable, idempotent, policy-gated voice follow-up."""
    settings = get_settings()
    now = _aware(now or datetime.now(timezone.utc))
    if adapter is None:
        validate_voice_configuration(settings)
        if (settings.voice_provider or "").strip().lower() == "webhook":
            adapter = WebhookVoiceAdapter(settings.voice_webhook_url, settings.voice_webhook_secret)
        else:
            adapter = LocalFakeVoiceAdapter()
    idempotency_key = f"voice:{conversation_id}"
    lease_owner = f"voice-{uuid.uuid4().hex[:12]}"

    # Step 1: Under shipment lock, reload conversation + claim durable voice job.
    with sessions.begin() as session:
        row = session.get(Conversation, conversation_id)
        if not row or row.tenant_id != tenant_id:
            raise LookupError("Conversation not found")
        lock_shipment_xact(session, tenant_id, row.awb)
        if is_postgres(session):
            session.refresh(row)
        reason = voice_block_reason(row, now, settings)
        if reason is not None:
            return {"status": "blocked", "reason": reason, "simulated": adapter.name == "local_fake"}
        if adapter.name != "local_fake" and not (consent_verified and dnd_checked):
            return {"status": "blocked", "reason": "consent_or_dnd_unverified", "simulated": False}
        job = enqueue_voice_followup_in_session(session, row, now=now, settings=settings)
        session.flush()
        if job.status in TERMINAL_ACCEPTED_STATUSES:
            return {
                "status": "already_placed",
                "operation": idempotency_key,
                "provider_call_id": job.provider_message_id,
                "simulated": bool((job.payload or {}).get("simulated")),
            }
        if job.status == "UNKNOWN_NEEDS_REVIEW":
            return {
                "status": "needs_review",
                "operation": idempotency_key,
                "reason": job.error_class or "uncertain_acceptance",
                "simulated": adapter.name == "local_fake",
            }
        if job.status == "SENDING" and job.lease_expires_at and _aware(job.lease_expires_at) > now:
            return {"status": "in_flight", "operation": idempotency_key}
        if job.status == "CANCELLED":
            return {"status": "blocked", "reason": "cancelled", "simulated": adapter.name == "local_fake"}
        language = _conversation_language(session, row)
        script = VOICE_SCRIPTS.get(language, VOICE_SCRIPTS["en"])
        fencing_token = int(job.fencing_token or 0) + 1
        job.status = "SENDING"
        job.lease_owner = lease_owner
        job.lease_expires_at = now + timedelta(seconds=ACTIVE_LOCK_SECONDS)
        job.fencing_token = fencing_token
        job.attempts = int(job.attempts or 0) + 1
        job.payload = {
            "language": language,
            "recipient_ref": f"conv:{row.id}",
            "simulated": adapter.name == "local_fake",
        }
        job.updated_at = now
        awb = row.awb

    # Step 2: Recheck suppression & eligibility under lock immediately before HTTP.
    with sessions.begin() as session:
        lock_shipment_xact(session, tenant_id, awb)
        row = session.get(Conversation, conversation_id)
        job = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == idempotency_key)).first()
        if not row or not job or job.fencing_token != fencing_token:
            return {"status": "conflict", "reason": "stale_claim"}
        pre_reason = voice_block_reason(row, now, settings)
        if pre_reason is not None:
            job.status = "CANCELLED" if pre_reason == "suppressed" else "QUEUED"
            job.lease_owner = None
            job.lease_expires_at = None
            job.error_class = pre_reason
            job.updated_at = now
            return {"status": "blocked", "reason": pre_reason, "simulated": adapter.name == "local_fake"}

    # Step 3: External call outside DB transaction.
    result = adapter.place_call(
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        language=language,
        script=script,
        idempotency_key=idempotency_key,
        consent_verified=consent_verified,
        dnd_checked=dnd_checked,
    )

    # Step 4: Fenced finalization of durable job and audit timeline.
    with sessions.begin() as session:
        lock_shipment_xact(session, tenant_id, awb)
        row = session.get(Conversation, conversation_id)
        job = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == idempotency_key)).first()
        if not job or job.fencing_token != fencing_token:
            return {"status": "conflict", "reason": "stale_lease"}
        job.lease_owner = None
        job.lease_expires_at = None
        job.updated_at = now
        if result.status in {"simulated", "accepted"}:
            job.status = "ACCEPTED"
            job.provider_message_id = result.provider_call_id
            job.error_class = None
            event_type = "voice_call_simulated" if result.status == "simulated" else "voice_call_accepted"
        elif result.status == "unknown":
            job.status = "UNKNOWN_NEEDS_REVIEW"
            job.error_class = result.reason or "uncertain_acceptance"
            event_type = "voice_call_unknown"
        else:
            job.status = "FAILED"
            job.error_class = result.reason or "provider_rejected"
            job.next_attempt_at = now + timedelta(minutes=5)
            event_type = "voice_call_failed"
        if row is not None:
            _append_event(session, row, {
                "type": event_type,
                "at": now.isoformat(),
                "operation": idempotency_key,
                "provider": result.provider,
                "language": language,
                "status": result.status,
                "reason": result.reason,
            })
        return {
            "status": result.status,
            "operation": idempotency_key,
            "provider": result.provider,
            "provider_call_id": result.provider_call_id,
            "reason": result.reason,
            "language": language,
            "simulated": adapter.name == "local_fake",
        }


def dispatch_due_voice_calls(sessions, *, tenant_id: str | None = None, now: datetime | None = None,
                             adapter=None, limit: int = 20) -> dict:
    """Process due QUEUED voice jobs (including ones deferred past quiet hours)."""
    settings = get_settings()
    if not settings.outbound_voice_enabled:
        return {"disabled": True, "processed": 0}
    now = _aware(now or datetime.now(timezone.utc))
    if is_quiet_hours_ist(now, settings.quiet_hours_start_ist, settings.quiet_hours_end_ist):
        return {"disabled": False, "quiet_hours": True, "processed": 0}
    with sessions() as session:
        query = select(OutboundMessage.conversation_id, OutboundMessage.tenant_id).where(
            OutboundMessage.channel == "voice",
            OutboundMessage.status == "QUEUED",
            OutboundMessage.next_attempt_at <= now,
        ).order_by(OutboundMessage.next_attempt_at.asc()).limit(max(1, min(limit, 100)))
        if tenant_id is not None:
            query = query.where(OutboundMessage.tenant_id == tenant_id)
        due = list(session.execute(query).all())
    outcomes: dict[str, int] = {}
    for cid, tid in due:
        res = trigger_voice_followup(sessions, cid, tid, now=now, adapter=adapter)
        key = str(res.get("status") or "unknown")
        outcomes[key] = outcomes.get(key, 0) + 1
    return {"disabled": False, "processed": len(due), "outcomes": outcomes}
