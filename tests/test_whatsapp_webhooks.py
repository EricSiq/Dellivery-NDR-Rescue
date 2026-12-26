import hashlib
import hmac
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend import eval_api, messaging, ops, store, whatsapp
from backend.observability import operational_summary
from test_runtime_integration import _db


def test_native_webhook_signature_replay_routing_and_challenge(tmp_path, monkeypatch):
    engine, sessions, settings = _db(tmp_path, monkeypatch)
    config = settings.model_copy(update={
        "messaging_webhooks_enabled": True, "whatsapp_phone_id": "12345",
        "whatsapp_app_secret": "synthetic-secret", "whatsapp_verify_token": "synthetic-token",
    })
    monkeypatch.setattr(whatsapp, "get_settings", lambda: config)
    monkeypatch.setattr(messaging, "Session", sessions)
    monkeypatch.setattr(ops, "Session", sessions)
    tenant = eval_api.tenant_id("k")
    try:
        with sessions.begin() as session:
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="12345", tenant_id=tenant))
            for identifier in ("one", "two"):
                session.add(store.Conversation(id=identifier, tenant_id=tenant, awb=identifier,
                                               ndr_id=identifier, credential="sealed", state="QUEUED", events=[]))
                session.add(store.ShipmentChannelAssociation(conversation_id=identifier, tenant_id=tenant,
                            channel="whatsapp", external_id="12345", sender_id="919876543210"))
            session.add(store.ChannelBinding(channel="whatsapp", external_id="12345",
                        sender_id="919876543210", tenant_id=tenant, conversation_id="one"))
        app = FastAPI()
        app.include_router(whatsapp.router)
        client = TestClient(app)
        assert client.get("/api/webhooks/whatsapp", params={
            "hub.mode": "subscribe", "hub.verify_token": "synthetic-token", "hub.challenge": "42",
        }).text == "42"
        assert client.get("/api/webhooks/whatsapp", params={"hub.verify_token": "bad"}).status_code == 403
        raw = json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "12345"},
            "messages": [{"id": "wamid.1", "from": "919876543210", "type": "text",
                          "text": {"body": "Please deliver tomorrow"}}],
        }}]}]}).encode()
        assert client.post("/api/webhooks/whatsapp", content=raw).status_code == 401
        signature = "sha256=" + hmac.new(b"synthetic-secret", raw, hashlib.sha256).hexdigest()
        for _ in range(2):
            assert client.post("/api/webhooks/whatsapp", content=raw,
                               headers={"x-hub-signature-256": signature}).status_code == 200
        with sessions() as session:
            rows = list(session.scalars(select(store.InboundEvent)))
            assert len(rows) == 1 and rows[0].status == "routing_review"
            assert rows[0].conversation_id is None
        principal = ops.Principal(actor_id="admin", tenant_id=tenant, role="admin", auth_mode="demo")
        assert ops.resolve_routing("wa:12345:message:wamid.1",
                                   ops.RoutingResolution(conversation_id="two"), principal)["status"] == "persisted"
        with sessions() as session:
            assert session.get(store.InboundEvent, "wa:12345:message:wamid.1").conversation_id == "two"
        stop = {"event_id": "stop-1", "external_id": "12345", "type": "message",
                "sender_id": "919876543210", "text": "STOP"}
        messaging.persist_webhook_event("whatsapp", stop, b"stop", allow_routing_review=True)
        with sessions() as session:
            assert messaging.recipient_suppressed(session, tenant, "whatsapp", "919876543210")
            assert session.get(store.InboundEvent, "stop-1").conversation_id is not None
            assert operational_summary(session, tenant)["routing_reviews"] == 0
    finally:
        engine.dispose()


def test_native_status_mapping_and_foreign_phone():
    payload = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "123"},
        "statuses": [{"id": "a", "status": "read"}, {"id": "a", "status": "sent"},
                     {"id": "b", "status": "failed"}],
    }}]}]}
    events = list(whatsapp.normalized_events(payload, "123"))
    assert [event["status"] for event in events] == ["DELIVERED", "ACCEPTED", "FAILED"]
    assert list(whatsapp.normalized_events(payload, "456")) == []


def test_unassociated_receipt_can_be_retried(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch)
    monkeypatch.setattr(messaging, "Session", sessions)
    tenant = eval_api.tenant_id("k")
    try:
        with sessions.begin() as session:
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="123", tenant_id=tenant))
        event = {"event_id": "receipt-1", "external_id": "123", "type": "receipt",
                 "provider_message_id": "wamid.missing", "status": "DELIVERED"}
        for _ in range(2):
            assert messaging.persist_webhook_event("whatsapp", event, b"receipt")["status"] == "not_found"
        with sessions() as session:
            assert session.get(store.InboundEvent, "receipt-1") is None
    finally:
        engine.dispose()
