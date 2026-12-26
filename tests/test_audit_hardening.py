"""Regression coverage for client-facing audit findings."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from backend import eval_api, messaging, retention, store, whatsapp
from backend.tms import WriteDiscrepancy, effect_landed, reconcile_write
from test_runtime_integration import _db


def test_retention_skips_clean_rows_and_redacts_linked_data(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    try:
        with sessions.begin() as session:
            for cid, days, events in [("clean", 50, []), ("private", 40, [{"sealed": "synthetic"}])]:
                session.add(store.Conversation(id=cid, tenant_id="t", awb=cid, ndr_id=cid,
                    credential="unused", created_at=now - timedelta(days=days), events=events))
            session.add(store.InboundEvent(provider_event_id="in", tenant_id="t", channel="whatsapp",
                external_id="phone", conversation_id="private", payload_hash="hash",
                payload={"encrypted": "synthetic"}, status="processed"))
            session.add(store.OutboundMessage(id="out", idempotency_key="out", tenant_id="t",
                conversation_id="private", channel="whatsapp", kind="reply",
                template_name="ndr_confirmation", payload={"encrypted": "synthetic"}, status="ACCEPTED"))
        result = retention.run_retention(sessions, "t", dry_run=False, batch_size=1, retention_days=30, now=now)
        assert result["scrubbed"] == 1
        with sessions() as session:
            assert "sealed" not in session.get(store.Conversation, "private").events[0]
            assert session.get(store.InboundEvent, "in").payload is None
            assert session.get(store.OutboundMessage, "out").payload == {"redacted": True}
    finally:
        engine.dispose()


def test_uncertain_tms_requires_operation_evidence():
    payload = {"date": "2026-12-29", "slot": "morning"}
    shipment = {"status": "REATTEMPT_SCHEDULED", "next_attempt": payload}
    assert not effect_landed(shipment, "reattempt", payload, key="new")
    shipment["timeline"] = [{"event": "REATTEMPT_SCHEDULED"}]
    assert not effect_landed(shipment, "reattempt", payload, key="new")
    shipment["timeline"][0]["operation_key"] = "new"
    assert effect_landed(shipment, "reattempt", payload, key="new")


@pytest.mark.asyncio
@pytest.mark.parametrize(("action", "payload", "shipment"), [
    ("address_update", {"line1": "A", "landmark": "B", "city": "C", "pincode": "411021"},
     {"address": {"line1": "A", "landmark": "B", "city": "C", "pincode": "411021"}}),
    ("prepaid", {}, {"payment_mode": "PREPAID_PENDING", "payment_link": "synthetic"}),
    ("rto", {}, {"status": "RTO_CONFIRMED"}),
    ("opt_out", {}, {"opted_out": True}),
])
async def test_matching_state_without_operation_evidence_never_retries(action, payload, shipment):
    class Client:
        writes = 0

        async def write(self, *args):
            self.writes += 1
            raise httpx.ReadTimeout("synthetic lost response")

        async def shipment(self, awb):
            return shipment

    client = Client()
    with pytest.raises(WriteDiscrepancy):
        await reconcile_write(client, "A", action, payload, "operation")
    assert client.writes == 1


def test_retention_scrubs_linked_payload_even_without_transcript(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    try:
        with sessions.begin() as session:
            for cid, age in [("clean", 50), ("linked", 40)]:
                session.add(store.Conversation(id=cid, tenant_id="t", awb=cid, ndr_id=cid,
                    credential="unused", created_at=now - timedelta(days=age), events=[]))
            session.add(store.OutboundMessage(id="out", idempotency_key="out", tenant_id="t",
                conversation_id="linked", channel="whatsapp", kind="reply",
                template_name="operator_reply", payload={"encrypted": "synthetic"}, status="ACCEPTED"))
            session.add(store.InboundEvent(provider_event_id="in", tenant_id="t", channel="whatsapp",
                external_id="phone", conversation_id="linked", payload_hash="hash",
                payload={"encrypted": "synthetic"}, status="processed"))
        first = retention.run_retention(sessions, "t", dry_run=False, batch_size=1, retention_days=30, now=now)
        second = retention.run_retention(sessions, "t", dry_run=False, batch_size=1, retention_days=30, now=now)
        assert first["scrubbed"] == 1
        assert second["scrubbed"] == 0
        with sessions() as session:
            assert session.get(store.OutboundMessage, "out").payload == {"redacted": True}
            assert session.get(store.InboundEvent, "in").payload is None
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_inbound_confirmation_is_bound_to_latest_proposal(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch, outbound_messaging_enabled=True)
    try:
        with sessions.begin() as session:
            session.add(store.Conversation(id="c", tenant_id="t", awb="A", ndr_id="N",
                credential=eval_api.cipher().encrypt(b"synthetic").decode(), state="AWAITING_CONFIRMATION",
                pending={"action": "prepaid", "payload": eval_api.seal({"mode": "prepaid"}),
                         "confirmation_code": "ABC123456789"}, events=[]))
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="phone", tenant_id="t"))
            session.add(store.ChannelBinding(channel="whatsapp", external_id="phone", sender_id="recipient",
                tenant_id="t", conversation_id="c"))
        for index, text in enumerate(["Yes, correct", "CONFIRM OLD123456789"]):
            event = {"event_id": f"e{index}", "external_id": "phone", "type": "message",
                     "sender_id": "recipient", "text": text}
            messaging.persist_webhook_event("whatsapp", event, str(event).encode())
            result = await messaging.process_pending_inbound(sessions)
            assert result["processed"] == 1
        with sessions() as session:
            assert session.get(store.Conversation, "c").state == "AWAITING_CONFIRMATION"
            assert not list(session.scalars(select(store.Outbox)))
        assert eval_api.bound_confirmation("CONFIRM ABC123456789", {"confirmation_code": "ABC123456789"})
        assert not eval_api.bound_confirmation("தமிழ்", {"confirmation_code": "ABC123456789"})
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_inbound_proposal_issues_code_and_only_matching_code_writes(tmp_path, monkeypatch):
    from backend import config
    from backend.demo_tms import demo_mock
    engine, sessions, settings = _db(tmp_path, monkeypatch, outbound_messaging_enabled=True,
                               demo_local_tms=True, demo_tms_key="local-demo")
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    demo_mock.cache_clear()
    try:
        with sessions.begin() as session:
            session.add(store.Conversation(id="c", tenant_id="t", awb="DEMO0001", ndr_id="NDR0001",
                credential=eval_api.cipher().encrypt(b"local-demo").decode(), state="AWAITING_CUSTOMER",
                events=[]))
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="phone", tenant_id="t"))
            session.add(store.ChannelBinding(channel="whatsapp", external_id="phone", sender_id="recipient",
                tenant_id="t", conversation_id="c"))

        async def deliver(event_id, text):
            event = {"event_id": event_id, "external_id": "phone", "type": "message",
                     "sender_id": "recipient", "text": text}
            messaging.persist_webhook_event("whatsapp", event, str(event).encode())
            result = await messaging.process_pending_inbound(sessions)
            with sessions() as session:
                error = session.get(store.InboundEvent, event_id).error_class
            assert result["processed"] == 1, (result, error)

        await deliver("proposal", "Switch to prepaid")
        with sessions() as session:
            pending = session.get(store.Conversation, "c").pending
            code = pending["confirmation_code"]
            assert pending["action"] == "prepaid"
        await deliver("wrong", "CONFIRM WRONG")
        assert not [r for r in demo_mock().requests if r[0] == "POST"]
        await deliver("correct", "CONFIRM " + code)
        with sessions() as session:
            assert session.get(store.Conversation, "c").state == "RESOLVED"
        assert len([r for r in demo_mock().requests if r[0] == "POST"]) == 1
    finally:
        demo_mock.cache_clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_whatsapp_rejects_changed_recipient_and_static_operator_template(tmp_path, monkeypatch):
    engine, sessions, settings = _db(tmp_path, monkeypatch)
    settings.whatsapp_tenant_id = "t"
    settings.whatsapp_phone_id = "123"
    settings.whatsapp_templates_json = '{"operator_reply":{"en":{"name":"approved","language":"en_US"}}}'
    monkeypatch.setattr(whatsapp, "Session", sessions)
    monkeypatch.setattr(whatsapp, "get_settings", lambda: settings)
    try:
        with sessions.begin() as session:
            session.add(store.Conversation(id="c", tenant_id="t", awb="A", ndr_id="N",
                credential="unused", events=[]))
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="123", tenant_id="t"))
            session.add(store.ShipmentChannelAssociation(conversation_id="c", tenant_id="t",
                channel="whatsapp", external_id="123", sender_id="new"))
        def unexpected(request):
            raise AssertionError("No provider request should be made")
        adapter = whatsapp.WhatsAppChannel(httpx.MockTransport(unexpected))
        args = {"channel": "whatsapp", "conversation_id": "c", "template_name": "operator_reply",
                "body": "We will check", "idempotency_key": "key"}
        changed = await adapter.send(**args, recipient={"external_id": "123", "sender_id": "old"})
        assert changed.error_class == "RecipientBindingChanged"
        static = await adapter.send(**args, recipient={"external_id": "123", "sender_id": "new"})
        assert static.error_class == "TemplateCannotCarryReply"
    finally:
        engine.dispose()


def test_receipt_progression_preserves_delivery_time(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch)
    try:
        with sessions.begin() as session:
            session.add(store.OutboundMessage(id="m", idempotency_key="m", tenant_id="t",
                conversation_id="c", channel="whatsapp", kind="opening", template_name="ndr_opening",
                payload={}, status="ACCEPTED", provider_message_id="provider"))
        assert messaging.apply_receipt(sessions, "t", "provider", "FAILED") == "FAILED"
        delivered_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        assert messaging.apply_receipt(sessions, "t", "provider", "DELIVERED", delivered_at) == "DELIVERED"
        assert messaging.apply_receipt(sessions, "t", "provider", "READ") == "READ"
        assert messaging.apply_receipt(sessions, "t", "provider", "FAILED") == "ignored"
        with sessions() as session:
            row = session.get(store.OutboundMessage, "m")
            assert row.status == "READ"
            assert row.receipt_at.replace(tzinfo=timezone.utc) == delivered_at
    finally:
        engine.dispose()
