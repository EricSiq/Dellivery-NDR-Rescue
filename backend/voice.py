"""Gated outbound voice follow-up pipeline for unanswered NDR reminders.

Defaults to disabled (OUTBOUND_VOICE_ENABLED=false) and ships only a simulated
local adapter (VOICE_PROVIDER=local_fake). Live PSTN carrier dialing requires an
approved provider adapter, consent/DND review, and carrier credentials.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
from zoneinfo import ZoneInfo

import httpx

from backend.config import get_settings
from backend.coordination import lock_shipment_xact, transition_conversation_cas
from backend.policy import effective_language
from backend.store import Conversation

IST = ZoneInfo("Asia/Kolkata")
TERMINAL_STATES = frozenset({"RESOLVED", "CLOSED_POLITELY", "OPTED_OUT"})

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
    status: str  # "simulated" | "failed" | "blocked"
    provider: str
    provider_call_id: str | None = None
    reason: str | None = None


class LocalFakeVoiceAdapter:
    """In-process simulator that never dials a real phone number."""

    name = "local_fake"

    def place_call(self, *, conversation_id: str, language: str, script: str, idempotency_key: str) -> VoiceCallResult:
        return VoiceCallResult(
            status="simulated",
            provider=self.name,
            provider_call_id=f"sim-call:{idempotency_key}",
        )


class WebhookVoiceAdapter:
    """Signed HTTPS adapter for an approved external PSTN/IVR carrier gateway."""

    name = "webhook"

    def __init__(self, url: str, secret: str, transport=None):
        self.url = url
        self.secret = secret
        self.transport = transport

    def place_call(self, *, conversation_id: str, language: str, script: str, idempotency_key: str) -> VoiceCallResult:
        payload = json.dumps({
            "event_id": idempotency_key,
            "conversation_id": conversation_id,
            "language": language,
            "script": script,
            "idempotency_key": idempotency_key,
        }, sort_keys=True, ensure_ascii=False).encode("utf-8")
        sig = "sha256=" + hmac.new(self.secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        try:
            with httpx.Client(transport=self.transport, timeout=15) as client:
                response = client.post(
                    self.url,
                    content=payload,
                    headers={"Content-Type": "application/json", "X-Voice-Signature": sig,
                             "Idempotency-Key": idempotency_key},
                )
            if response.is_error:
                return VoiceCallResult(status="failed", provider=self.name, reason=f"http_{response.status_code}")
            body = response.json() if response.content else {}
            call_id = body.get("call_id") if isinstance(body, dict) else None
            return VoiceCallResult(status="queued", provider=self.name, provider_call_id=call_id)
        except (httpx.HTTPError, ValueError):
            return VoiceCallResult(status="failed", provider=self.name, reason="transport_error")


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
    hour = now.astimezone(IST).hour
    if start_hour == end_hour:
        return False
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def voice_block_reason(row: Conversation, now: datetime, settings=None) -> str | None:
    settings = settings or get_settings()
    if not settings.outbound_voice_enabled:
        return "outbound_voice_disabled"
    if row.suppressed or row.state == "OPTED_OUT":
        return "suppressed"
    if row.state in TERMINAL_STATES:
        return "terminal_state"
    if not row.reminder_sent:
        return "reminder_not_sent"
    if is_quiet_hours_ist(now, settings.quiet_hours_start_ist, settings.quiet_hours_end_ist):
        return "quiet_hours_ist"
    return None


def _conversation_language(session, row: Conversation) -> str:
    language = next((e["language"] for e in reversed(row.events or ()) if "language" in e), "en")
    return effective_language(session, row.tenant_id, row.brand, language)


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
    """Attempt one idempotent, policy-gated outbound voice call for a non-responder."""
    settings = get_settings()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if adapter is None:
        validate_voice_configuration(settings)
        if (settings.voice_provider or "").strip().lower() == "webhook":
            adapter = WebhookVoiceAdapter(settings.voice_webhook_url, settings.voice_webhook_secret)
        else:
            adapter = LocalFakeVoiceAdapter()
    idempotency_key = f"voice:{conversation_id}"

    with sessions.begin() as session:
        row = session.get(Conversation, conversation_id)
        if not row or row.tenant_id != tenant_id:
            raise LookupError("Conversation not found")
        lock_shipment_xact(session, tenant_id, row.awb)
        reason = voice_block_reason(row, now, settings)
        if reason is not None:
            return {"status": "blocked", "reason": reason, "simulated": adapter.name == "local_fake"}
        if adapter.name != "local_fake" and not (consent_verified and dnd_checked):
            return {"status": "blocked", "reason": "consent_or_dnd_unverified", "simulated": False}
        if any(e.get("type") in {"voice_call_simulated", "voice_call_queued"} and e.get("operation") == idempotency_key
               for e in (row.events or ())):
            return {
                "status": "already_placed",
                "operation": idempotency_key,
                "provider_call_id": f"sim-call:{idempotency_key}" if adapter.name == "local_fake" else None,
                "simulated": adapter.name == "local_fake",
            }
        language = _conversation_language(session, row)
        script = VOICE_SCRIPTS.get(language, VOICE_SCRIPTS["en"])
        result = adapter.place_call(
            conversation_id=row.id,
            language=language,
            script=script,
            idempotency_key=idempotency_key,
        )
        event = {
            "type": "voice_call_simulated" if result.status == "simulated" else "voice_call_queued",
            "at": now.isoformat(),
            "operation": idempotency_key,
            "provider": result.provider,
            "language": language,
            "status": result.status,
        }
        updated = transition_conversation_cas(
            session, row.id, int(row.version or 0),
            events=[*(row.events or ()), event],
        )
        if not updated:
            return {"status": "conflict", "reason": "concurrent_state_change"}
        return {
            "status": result.status,
            "operation": idempotency_key,
            "provider": result.provider,
            "provider_call_id": result.provider_call_id,
            "language": language,
            "simulated": result.provider == "local_fake",
        }
