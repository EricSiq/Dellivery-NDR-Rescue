"""Phase 3 tests: signed webhooks, tenant identity mapping, outbound queue, quiet hours, and receipts."""
from datetime import datetime, timezone
import json
import time
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import config, crypto, main, messaging, store


def _setup(tmp_path, monkeypatch, **overrides):
    engine = create_engine(f"sqlite:///{tmp_path / 'msg.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()
    settings = config.Settings(
        encryption_key=key,
        messaging_webhooks_enabled=overrides.pop("messaging_webhooks_enabled", True),
        outbound_messaging_enabled=overrides.pop("outbound_messaging_enabled", True),
        messaging_webhook_secret=overrides.pop("messaging_webhook_secret", "whsec-test-secret"),
        messaging_webhook_tolerance_seconds=300,
        quiet_hours_start_ist=21,
        quiet_hours_end_ist=8,
        **overrides,
    )
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(store, "Session", sessions)
    monkeypatch.setattr(messaging, "Session", sessions)
    monkeypatch.setattr(messaging, "get_settings", lambda: settings)
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    store.initialize()
    with sessions.begin() as session:
        session.add(store.ChannelIdentity(channel="whatsapp", external_id="biz-1", tenant_id="tenant-a", enabled=True))
        session.add(store.ChannelIdentity(channel="whatsapp", external_id="biz-off", tenant_id="tenant-b", enabled=False))
        session.add(store.Conversation(
            id="c1", awb="AWB1", ndr_id="NDR1", tenant_id="tenant-a",
            credential=crypto.encrypt_text("dummy"), state="AWAITING_CUSTOMER",
            suppressed=False, events=[],
        ))
        session.add(store.ChannelBinding(
            channel="whatsapp", external_id="biz-1", sender_id="wa:+919999000001",
            tenant_id="tenant-a", conversation_id="c1", enabled=True,
        ))
    return engine, sessions, settings


def _signed_headers(raw_body: bytes, secret: str, ts: int | None = None):
    timestamp = str(int(time.time()) if ts is None else ts)
    sig = messaging.compute_webhook_signature(raw_body, timestamp, secret)
    return {
        "Content-Type": "application/json",
        "X-Webhook-Signature": sig,
        "X-Webhook-Timestamp": timestamp,
    }


def test_webhook_disabled_by_default(tmp_path, monkeypatch):
    engine, _, _ = _setup(tmp_path, monkeypatch, messaging_webhooks_enabled=False)
    try:
        client = TestClient(main.app)
        resp = client.post("/api/webhooks/messaging/whatsapp", content=b"{}")
        assert resp.status_code == 404
    finally:
        engine.dispose()


def test_webhook_signature_tamper_replay_and_tenant_mapping(tmp_path, monkeypatch):
    engine, sessions, settings = _setup(tmp_path, monkeypatch)
    try:
        client = TestClient(main.app)
        body = json.dumps({
            "event_id": "evt-1",
            "external_id": "biz-1",
            "sender_id": "wa:+919999000001",
            "type": "message",
            "conversation_id": "c1",
            "text": "kal subah",
        }).encode("utf-8")

        # Missing signature rejected.
        assert client.post("/api/webhooks/messaging/whatsapp", content=body).status_code == 401
        # Tampered raw byte rejected.
        tampered = body.replace(b"kal subah", b"kal shaam")
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=tampered,
            headers=_signed_headers(body, settings.messaging_webhook_secret),
        ).status_code == 401
        # Stale timestamp rejected.
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=body,
            headers=_signed_headers(body, settings.messaging_webhook_secret, ts=int(time.time()) - 600),
        ).status_code == 401
        # Disabled or unknown channel identity rejected.
        bad_id = json.dumps({"event_id": "evt-x", "external_id": "biz-off", "type": "message"}).encode()
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=bad_id,
            headers=_signed_headers(bad_id, settings.messaging_webhook_secret),
        ).status_code == 403
        # Claimed tenant mismatch rejected.
        mismatch = json.dumps({
            "event_id": "evt-y", "external_id": "biz-1", "type": "message", "tenant_id": "tenant-b"
        }).encode()
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=mismatch,
            headers=_signed_headers(mismatch, settings.messaging_webhook_secret),
        ).status_code == 403
        # Oversized body rejected.
        big = b'{"event_id":"' + b"a" * 70000 + b'"}'
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=big,
            headers=_signed_headers(big, settings.messaging_webhook_secret),
        ).status_code == 413

        # Valid signed webhook persisted; replay deduplicated.
        r1 = client.post(
            "/api/webhooks/messaging/whatsapp", content=body,
            headers=_signed_headers(body, settings.messaging_webhook_secret),
        )
        assert r1.status_code == 200 and r1.json()["status"] == "persisted"
        r2 = client.post(
            "/api/webhooks/messaging/whatsapp", content=body,
            headers=_signed_headers(body, settings.messaging_webhook_secret),
        )
        assert r2.status_code == 200 and r2.json()["status"] == "duplicate"

        # Invalid receipt status returns 422 without burning event_id.
        bad_receipt = json.dumps({
            "event_id": "evt-rcpt-1", "external_id": "biz-1", "type": "receipt",
            "provider_message_id": "pm-1", "status": "BOGUS",
        }).encode()
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=bad_receipt,
            headers=_signed_headers(bad_receipt, settings.messaging_webhook_secret),
        ).status_code == 422
        good_receipt = json.dumps({
            "event_id": "evt-rcpt-1", "external_id": "biz-1", "type": "receipt",
            "provider_message_id": "pm-1", "status": "DELIVERED",
        }).encode()
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=good_receipt,
            headers=_signed_headers(good_receipt, settings.messaging_webhook_secret),
        ).status_code == 200

        # Cross-tenant conversation_id on webhook rejected.
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c-tenant-b", awb="AWB-B", ndr_id="NDR-B", tenant_id="tenant-b",
                credential=crypto.encrypt_text("dummy"), state="AWAITING_CUSTOMER", events=[],
            ))
        cross_conv = json.dumps({
            "event_id": "evt-cross", "external_id": "biz-1", "sender_id": "wa:+919999000001",
            "type": "message", "conversation_id": "c-tenant-b",
        }).encode()
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=cross_conv,
            headers=_signed_headers(cross_conv, settings.messaging_webhook_secret),
        ).status_code == 403

        # Missing sender_id rejected with 422; unbound sender targeting same-tenant conversation rejected with 403.
        no_sender = json.dumps({
            "event_id": "evt-nosender", "external_id": "biz-1", "type": "message",
            "conversation_id": "c1", "text": "hello",
        }).encode()
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=no_sender,
            headers=_signed_headers(no_sender, settings.messaging_webhook_secret),
        ).status_code == 422
        unbound = json.dumps({
            "event_id": "evt-unbound", "external_id": "biz-1", "sender_id": "wa:+919999999999",
            "type": "message", "conversation_id": "c1", "text": "hijack",
        }).encode()
        assert client.post(
            "/api/webhooks/messaging/whatsapp", content=unbound,
            headers=_signed_headers(unbound, settings.messaging_webhook_secret),
        ).status_code == 403
    finally:
        engine.dispose()


async def test_outbound_queue_disabled_quiet_hours_stop_race_and_receipts(tmp_path, monkeypatch):
    engine, sessions, _ = _setup(tmp_path, monkeypatch, outbound_messaging_enabled=False)
    try:
        # Unapproved template rejected.
        with pytest.raises(ValueError, match="Unapproved"):
            messaging.enqueue_outbound(
                sessions, tenant_id="tenant-a", conversation_id="c1", channel="whatsapp",
                kind="reminder", template_name="freeform_promo", body="10% off",
            )
        # Idempotent enqueue.
        first = messaging.enqueue_outbound(
            sessions, tenant_id="tenant-a", conversation_id="c1", channel="whatsapp",
            kind="reminder", template_name="ndr_reminder", body="Need help?", idempotency_key="msg-key-1",
        )
        dup = messaging.enqueue_outbound(
            sessions, tenant_id="tenant-a", conversation_id="c1", channel="whatsapp",
            kind="reminder", template_name="ndr_reminder", body="Need help?", idempotency_key="msg-key-1",
        )
        assert first["deduplicated"] is False and dup["deduplicated"] is True and dup["id"] == first["id"]

        adapter = messaging.LocalFakeChannel(mode="accepted")
        # Outbound disabled by default flag -> no send.
        assert await messaging.dispatch_outbound_one(sessions, first["id"], adapter, "w1") == "disabled"
        assert adapter.sent == []

        # Enable outbound; quiet hours (22:00 IST) defers non-urgent send.
        settings_on = config.Settings(
            encryption_key=messaging.get_settings().encryption_key,
            outbound_messaging_enabled=True,
            quiet_hours_start_ist=21, quiet_hours_end_ist=8,
        )
        monkeypatch.setattr(messaging, "get_settings", lambda: settings_on)
        monkeypatch.setattr(crypto, "get_settings", lambda: settings_on)
        night_ist = datetime(2026, 12, 26, 22, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
        assert await messaging.dispatch_outbound_one(sessions, first["id"], adapter, "w1", now=night_ist) == "DEFERRED_QUIET_HOURS"
        assert adapter.sent == []

        # Daytime (10:00 IST) sends cleanly.
        day_ist = datetime(2026, 12, 27, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        assert await messaging.dispatch_outbound_one(sessions, first["id"], adapter, "w1", now=day_ist) == "ACCEPTED"
        assert len(adapter.sent) == 1
        provider_id = adapter.sent[0]["provider_message_id"]

        # Monotonic receipts: DELIVERED accepted, delayed ACCEPTED ignored, FAILED after DELIVERED ignored.
        assert messaging.apply_receipt(sessions, "tenant-a", provider_id, "DELIVERED") == "DELIVERED"
        assert messaging.apply_receipt(sessions, "tenant-a", provider_id, "ACCEPTED") == "ignored"
        assert messaging.apply_receipt(sessions, "tenant-a", provider_id, "FAILED") == "ignored"
        # Cross-tenant receipt cannot touch tenant-a's message.
        assert messaging.apply_receipt(sessions, "tenant-b", provider_id, "FAILED") == "not_found"

        # Timeout marks UNKNOWN_NEEDS_REVIEW (no blind resend).
        m_timeout = messaging.enqueue_outbound(
            sessions, tenant_id="tenant-a", conversation_id="c1", channel="whatsapp",
            kind="opening", template_name="ndr_opening", body="hi", idempotency_key="msg-timeout",
        )
        assert await messaging.dispatch_outbound_one(
            sessions, m_timeout["id"], messaging.LocalFakeChannel(mode="timeout"), "w1", now=day_ist
        ) == "UNKNOWN_NEEDS_REVIEW"

        # STOP racing a queued outbound message cancels before sending.
        m_race = messaging.enqueue_outbound(
            sessions, tenant_id="tenant-a", conversation_id="c1", channel="whatsapp",
            kind="reminder", template_name="ndr_reminder", body="still there?", idempotency_key="msg-race",
        )
        with sessions.begin() as session:
            session.get(store.Conversation, "c1").suppressed = True
        assert await messaging.dispatch_outbound_one(sessions, m_race["id"], adapter, "w1", now=day_ist) == "CANCELLED"
        assert len(adapter.sent) == 1  # no second message sent
    finally:
        engine.dispose()
