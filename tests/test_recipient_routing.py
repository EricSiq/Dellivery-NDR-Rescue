import pytest
import httpx
from fastapi import HTTPException
from sqlalchemy import select

from backend import auth, eval_api, messaging, ops, store
from test_runtime_integration import _db


@pytest.mark.asyncio
async def test_multiple_shipments_reply_dedup_and_opt_out(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch, outbound_messaging_enabled=True,
                              ops_username="ops", ops_password="pw", demo_tms_key="k")
    tenant = eval_api.tenant_id("k")
    admin = auth.Principal(actor_id="admin", tenant_id=tenant, role="admin", auth_mode="demo")
    try:
        with sessions.begin() as session:
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="business",
                                              tenant_id=tenant, enabled=True))
            for identifier in ("one", "two"):
                session.add(store.Conversation(id=identifier, tenant_id=tenant, awb=identifier,
                            ndr_id=identifier, credential=eval_api.cipher().encrypt(b"k").decode(),
                            state="QUEUED", events=[]))
        contact = ops.ContactBindingRequest(channel="whatsapp", external_id="business",
                                            sender_id="recipient", consent_reference="synthetic")
        await ops.provision_contact("one", contact, admin)
        await ops.provision_contact("two", contact, admin)
        await ops.takeover("two", admin)
        reply = ops.OperatorMessage(text="We will check.", submission_id="submission-1")
        await ops.operator_reply("two", reply, admin)
        assert (await ops.operator_reply("two", reply, admin))["deduplicated"]
        await ops.handback("two", admin)
        assert (await ops.operator_reply("two", reply, admin))["deduplicated"]
        await ops.takeover("two", admin)
        with pytest.raises(HTTPException) as error:
            await ops.operator_reply("two", ops.OperatorMessage(text="Different", submission_id="submission-1"), admin)
        assert error.value.status_code == 409
        with sessions.begin() as session:
            message = session.scalars(select(store.OutboundMessage).where(
                store.OutboundMessage.kind == "operator_reply")).first()
            message.payload = {"redacted": True}
        redacted = await ops.operator_reply("two", reply, admin)
        assert redacted["status"] == "REDACTED"
        assert redacted["messages"] == []
        with sessions.begin() as session:
            assert len(list(session.scalars(select(store.ShipmentChannelAssociation)))) == 2
            messaging.suppress_recipient(session, tenant, "whatsapp", "recipient")
        with sessions() as session:
            assert all(row.status == "CANCELLED" for row in session.scalars(select(store.OutboundMessage)))
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_whatsapp_transport_uses_bound_recipient(tmp_path, monkeypatch):
    from backend import whatsapp
    engine, sessions, settings = _db(tmp_path, monkeypatch)
    tenant = eval_api.tenant_id("k")
    config = settings.model_copy(update={
        "whatsapp_phone_id": "12345", "whatsapp_access_token": "test-token",
        "whatsapp_graph_version": "v23.0", "whatsapp_tenant_id": tenant,
        "whatsapp_templates_json": '{"ndr_opening":{"en":{"name":"approved_opening","language":"en_US"}}}',
    })
    monkeypatch.setattr(whatsapp, "Session", sessions)
    monkeypatch.setattr(whatsapp, "get_settings", lambda: config)
    try:
        with sessions.begin() as session:
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="12345", tenant_id=tenant))
            session.add(store.Conversation(id="one", tenant_id=tenant, awb="A", ndr_id="N",
                                           credential="sealed", state="QUEUED", events=[]))
            session.add(store.ShipmentChannelAssociation(conversation_id="one", channel="whatsapp",
                        external_id="12345", sender_id="919876543210", tenant_id=tenant, enabled=True))
        def respond(request):
            import json
            assert request.url.path == "/v23.0/12345/messages"
            assert json.loads(request.content)["to"] == "919876543210"
            return httpx.Response(200, json={"messages": [{"id": "wamid.test"}]})
        result = await whatsapp.WhatsAppChannel(httpx.MockTransport(respond)).send(
            channel="whatsapp", conversation_id="one", template_name="ndr_opening",
            body="hello", idempotency_key="key", recipient={"external_id": "12345", "sender_id": "919876543210"})
        assert result.status == "accepted" and result.provider_message_id == "wamid.test"
        rate_limited = await whatsapp.WhatsAppChannel(httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"retry-after": "45"})
        )).send(channel="whatsapp", conversation_id="one", template_name="ndr_opening",
                body="hello", idempotency_key="key", recipient={"external_id": "12345", "sender_id": "919876543210"})
        assert rate_limited.status == "retryable" and rate_limited.retry_after_seconds == 45
        uncertain = await whatsapp.WhatsAppChannel(httpx.MockTransport(
            lambda request: httpx.Response(503)
        )).send(channel="whatsapp", conversation_id="one", template_name="ndr_opening",
                body="hello", idempotency_key="key", recipient={"external_id": "12345", "sender_id": "919876543210"})
        assert uncertain.status == "unknown"
    finally:
        engine.dispose()


def test_phone_suppression_cross_channel_and_cohort_metrics(tmp_path, monkeypatch):
    from backend import metrics
    engine, sessions, _ = _db(tmp_path, monkeypatch)
    try:
        with sessions.begin() as session:
            messaging.suppress_recipient(session, "tenant", "whatsapp", "+91 9876543210")
            session.flush()
            assert messaging.recipient_suppressed(session, "tenant", "sms", "919876543210")
            assert not messaging.recipient_suppressed(session, "other", "sms", "919876543210")
            session.add(store.PilotCohortShipment(tenant_id="tenant", cohort_id="week1",
                        awb="A", status="RTO_CONFIRMED", channel_cost_inr=2, voice_cost_inr=0))
            session.add(store.PilotCohortShipment(tenant_id="tenant", cohort_id="week1",
                        awb="B", status="PENDING"))
            session.flush()
            cohort = metrics.calculate(session, "tenant")["cod_cohorts"]["week1"]
            assert cohort["cod_shipments"] == 2 and cohort["rto_rate"] is None
            assert cohort["observed_rto_fraction"] == 0.5 and cohort["channel_cost_inr"] is None
    finally:
        engine.dispose()
