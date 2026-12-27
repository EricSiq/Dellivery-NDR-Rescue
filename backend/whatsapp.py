"""WhatsApp Cloud API transport for a single explicitly configured pilot tenant."""
import json
import hashlib
import hmac
import re

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from backend.config import get_settings
from backend.store import ChannelBinding, ChannelIdentity, Conversation, Session, ShipmentChannelAssociation

router = APIRouter(prefix="/api/webhooks/whatsapp")


def validate_whatsapp(config):
    if not (config.whatsapp_phone_id.isdigit() and config.whatsapp_access_token
            and re.fullmatch(r"v\d+\.\d+", config.whatsapp_graph_version)
            and config.whatsapp_tenant_id):
        raise RuntimeError("WhatsApp credentials and Graph API version are required")
    try:
        templates = json.loads(config.whatsapp_templates_json)
        if not isinstance(templates, dict) or not templates:
            raise ValueError
        for languages in templates.values():
            for template in languages.values():
                if not template["name"] or not template["language"]:
                    raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RuntimeError("Invalid WhatsApp template configuration") from None


@router.get("")
async def verify_challenge(request: Request):
    config = get_settings()
    token = request.query_params.get("hub.verify_token", "")
    if (not config.messaging_webhooks_enabled or not config.whatsapp_verify_token
            or request.query_params.get("hub.mode") != "subscribe"
            or not hmac.compare_digest(token.encode(), config.whatsapp_verify_token.encode())):
        raise HTTPException(403, "Verification failed")
    challenge = request.query_params.get("hub.challenge", "")
    if not challenge or len(challenge) > 256:
        raise HTTPException(400, "Invalid challenge")
    return PlainTextResponse(challenge)


def normalized_events(payload, phone_id):
    """Translate only supported Meta messages and statuses for this phone ID."""
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        raise ValueError("Invalid webhook object")
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if str(value.get("metadata", {}).get("phone_number_id", "")) != phone_id:
                continue
            for message in value.get("messages", []):
                mid, sender = message.get("id"), message.get("from")
                kind = message.get("type")
                if kind == "text":
                    body = message.get("text", {}).get("body")
                elif kind == "button":
                    body = message.get("button", {}).get("text")
                elif kind == "interactive":
                    selection = message.get("interactive", {})
                    body = (selection.get("button_reply") or selection.get("list_reply") or {}).get("title")
                else:
                    continue
                if not all(isinstance(v, str) and v for v in (mid, sender, body)):
                    continue
                yield {"event_id": f"wa:{phone_id}:message:{mid}", "external_id": phone_id,
                       "type": "message", "sender_id": sender, "text": body}
            for status in value.get("statuses", []):
                mid, state = status.get("id"), status.get("status")
                mapped = {"sent": "ACCEPTED", "delivered": "DELIVERED",
                          "read": "READ", "failed": "FAILED"}.get(state)
                if isinstance(mid, str) and mid and mapped:
                    yield {"event_id": f"wa:{phone_id}:status:{mid}:{state}",
                           "external_id": phone_id, "type": "receipt",
                           "provider_message_id": mid, "status": mapped}


@router.post("")
async def receive_webhook(request: Request):
    from backend.messaging import persist_webhook_event

    config = get_settings()
    if not config.messaging_webhooks_enabled or not config.whatsapp_app_secret or not config.whatsapp_phone_id:
        raise HTTPException(404, "Not found")
    raw = await request.body()
    expected = "sha256=" + hmac.new(config.whatsapp_app_secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), request.headers.get("x-hub-signature-256", "").encode()):
        raise HTTPException(401, "Invalid webhook signature")
    try:
        events = list(normalized_events(json.loads(raw), config.whatsapp_phone_id))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(400, "Invalid webhook payload") from None
    for event in events:
        encoded = json.dumps(event, sort_keys=True, ensure_ascii=False).encode()
        try:
            result = persist_webhook_event("whatsapp", event, encoded, allow_routing_review=True)
        except HTTPException as error:
            if error.status_code == 403 and error.detail == "Unknown or disabled channel sender binding":
                # Unprovisioned senders cannot be routed or authorized.
                continue
            raise
        if result["status"] == "not_found":
            # The send response may not have been committed yet. Meta can retry.
            raise HTTPException(503, "Receipt not yet associated")
    return {"status": "ok"}


class WhatsAppChannel:
    def __init__(self, transport=None):
        self.transport = transport

    async def send(self, *, channel, conversation_id, template_name, body, idempotency_key, recipient=None, language=None):
        from backend.messaging import SendResult

        settings = get_settings()
        if channel != "whatsapp":
            return SendResult("failed", error_class="UnsupportedChannel")
        if not isinstance(recipient, dict) or recipient.get("external_id") != settings.whatsapp_phone_id:
            return SendResult("failed", error_class="MissingRecipientSnapshot")
        with Session() as session:
            conv = session.get(Conversation, conversation_id)
            identity = session.get(ChannelIdentity, ("whatsapp", settings.whatsapp_phone_id))
            if (not conv or conv.tenant_id != settings.whatsapp_tenant_id or not identity
                    or not identity.enabled or identity.tenant_id != conv.tenant_id):
                return SendResult("failed", error_class="TenantMismatch")
            recipients = set()
            for model in (ShipmentChannelAssociation, ChannelBinding):
                recipients.update(session.scalars(select(model.sender_id).where(
                    model.tenant_id == conv.tenant_id, model.conversation_id == conversation_id,
                    model.channel == channel, model.external_id == settings.whatsapp_phone_id,
                    model.enabled.is_(True),
                )))
            from backend.policy import effective_language
            language = language or next((event["language"] for event in reversed(conv.events or [])
                                        if event.get("language")), "en")
            if effective_language(session, conv.tenant_id, conv.brand, language) != language:
                return SendResult("failed", error_class="LanguagePolicyChanged")
        if recipients != {recipient.get("sender_id")}:
            return SendResult("failed", error_class="RecipientBindingChanged")
        template = json.loads(settings.whatsapp_templates_json).get(template_name, {}).get(language)
        if not template:
            return SendResult("failed", error_class="MissingApprovedTemplate")
        if template_name in {"operator_reply", "ndr_confirmation"} and not template.get("body_parameter"):
            return SendResult("failed", error_class="TemplateCannotCarryReply")
        payload = {"messaging_product": "whatsapp", "to": recipients.pop(), "type": "template",
                   "template": {"name": template["name"], "language": {"code": template["language"]}}}
        if template.get("body_parameter"):
            payload["template"]["components"] = [{"type": "body", "parameters": [{"type": "text", "text": body}]}]
        url = f"https://graph.facebook.com/{settings.whatsapp_graph_version}/{settings.whatsapp_phone_id}/messages"
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=20) as client:
                response = await client.post(url, json=payload, headers={
                    "Authorization": f"Bearer {settings.whatsapp_access_token}",
                })
            if response.status_code == 429:
                retry_after = response.headers.get("retry-after", "")
                return SendResult("retryable", error_class="ProviderRateLimited",
                                  retry_after_seconds=int(retry_after) if retry_after.isdigit() else 30)
            if response.status_code >= 500:
                return SendResult("unknown", error_class="ProviderServerError")
            if response.is_error:
                try:
                    error = response.json().get("error", {})
                    code = error.get("code")
                except (ValueError, AttributeError):
                    code = None
                error_class = f"ProviderRejected_{code}" if type(code) is int else "ProviderRejected"
                return SendResult("failed", error_class=error_class)
            message_id = response.json()["messages"][0]["id"]
            if not isinstance(message_id, str) or not message_id:
                raise ValueError
            return SendResult("accepted", provider_message_id=message_id)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            return SendResult("unknown", error_class="ProviderOutcomeUnknown")
