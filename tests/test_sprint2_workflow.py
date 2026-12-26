import pytest
from fastapi import HTTPException

from backend import auth, eval_api, messaging, metrics, ops, store
from test_runtime_integration import _db


@pytest.mark.asyncio
async def test_contact_takeover_and_recipient_suppression(tmp_path, monkeypatch):
    engine, sessions, _ = _db(
        tmp_path, monkeypatch, outbound_messaging_enabled=True,
        quiet_hours_start_ist=23, quiet_hours_end_ist=0,
        ops_username="ops", ops_password="pw", demo_tms_key="k",
    )
    tenant = eval_api.tenant_id("k")
    admin = auth.Principal(actor_id="admin", tenant_id=tenant, role="admin", auth_mode="demo")
    try:
        with sessions.begin() as session:
            session.add(store.ChannelIdentity(channel="whatsapp", external_id="business",
                                              tenant_id=tenant, enabled=True))
            session.add(store.Conversation(id="first", tenant_id=tenant, awb="A", ndr_id="N1",
                                            credential=eval_api.cipher().encrypt(b"k").decode(),
                                            state="QUEUED", reason_code="ADDRESS_ISSUE", events=[]))
            session.add(store.Conversation(id="second", tenant_id=tenant, awb="B", ndr_id="N2",
                                            credential=eval_api.cipher().encrypt(b"k").decode(),
                                            state="QUEUED", events=[]))
        request = ops.ContactBindingRequest(channel="whatsapp", external_id="business",
                                             sender_id="synthetic", consent_reference="test-consent")
        first = await ops.provision_contact("first", request, admin)
        again = await ops.provision_contact("first", request, admin)
        assert again["deduplicated"] and first["id"] == again["id"]
        adapter = messaging.LocalFakeChannel()
        # Exercise dispatch outside quiet hours independently of the machine clock.
        from datetime import datetime, timezone
        now = datetime(2026, 12, 21, 7, tzinfo=timezone.utc)
        assert await messaging.dispatch_outbound_one(sessions, first["id"], adapter, "test", now) == "ACCEPTED"
        with sessions() as session:
            provider_id = session.get(store.OutboundMessage, first["id"]).provider_message_id
        assert messaging.apply_receipt(sessions, tenant, provider_id, "DELIVERED", now) == "DELIVERED"
        assert messaging.apply_receipt(sessions, tenant, provider_id, "DELIVERED", now) == "ignored"
        await ops.takeover("first", admin)
        await ops.operator_reply("first", ops.OperatorMessage(text="We will check your address."), admin)
        with sessions.begin() as session:
            assert metrics.calculate(session, tenant)["opening_accepted"] == 1
            assert metrics.calculate(session, tenant)["opening_delivered"] == 1
            session.add(store.Outbox(key="synthetic-write", conversation_id="first",
                                     action="address_update", payload={}, status="SUCCEEDED"))
            session.add(store.ShipmentObservation(tenant_id=tenant, awb="A", status="DELIVERED"))
            session.flush()
            assert metrics.calculate(session, tenant)["observed_delivered_rescues"] == 1
            messaging.suppress_recipient(session, tenant, "whatsapp", "synthetic")
        with pytest.raises(HTTPException) as error:
            await ops.provision_contact("second", request, admin)
        assert error.value.status_code == 409
        with sessions() as session:
            assert not messaging.recipient_suppressed(session, "other-tenant", "whatsapp", "synthetic")
            assert metrics.calculate(session, tenant)["opening_delivered"] == 1
    finally:
        engine.dispose()
