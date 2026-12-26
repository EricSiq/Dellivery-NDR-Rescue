"""End-to-end runtime integration tests for distributed safety, tenant credentials, messaging, and retention."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import time
import uuid

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from backend import auth, config, coordination, crypto, eval_api, main, messaging, migrations, ops, recovery, retention, store, tenants
from backend.mock_tms import MockTMS
from backend.tms import TMSClient, effect_landed


def _db(tmp_path, monkeypatch, **settings_overrides):
    engine = create_engine(f"sqlite:///{tmp_path / 'rt.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()
    settings = config.Settings(encryption_key=key, **settings_overrides)
    for mod in (store, eval_api, ops, messaging, retention):
        monkeypatch.setattr(mod, "Session", sessions)
    monkeypatch.setattr(store, "engine", engine)
    for mod in (auth, crypto, eval_api, ops, messaging, recovery, retention, tenants):
        monkeypatch.setattr(mod, "get_settings", lambda s=settings: s)
    store.initialize()
    return engine, sessions, settings


def test_production_requires_postgres_and_database_coordinator():
    tok = "prod-tok"
    principals = json.dumps([
        {"token_sha256": auth.hash_token(tok), "tenant_id": "t-a", "role": "admin", "actor_id": "a1"}
    ])
    with pytest.raises(RuntimeError, match="COORDINATOR_MODE=database"):
        auth.validate_auth_configuration(config.Settings(
            auth_mode="production", production_principals_json=principals,
            coordinator_mode="local", require_postgres=True,
        ))
    with pytest.raises(RuntimeError, match="REQUIRE_POSTGRES=true"):
        auth.validate_auth_configuration(config.Settings(
            auth_mode="production", production_principals_json=principals,
            coordinator_mode="database", require_postgres=False,
        ))


def test_timeline_corroboration_bound_to_operation():
    payload = {"date": "2026-12-27", "slot": "morning", "note": "Customer confirmed reattempt"}
    shipment_with_old_event = {
        "status": "REATTEMPT_SCHEDULED",
        "next_attempt": {"date": "2026-12-27", "slot": "morning"},
        "timeline": [{"event": "REATTEMPT_SCHEDULED", "date": "2026-12-27", "slot": "morning"}],
    }
    # Old event at index 0 cannot corroborate a newer write when pre_timeline_count == 1.
    assert effect_landed(shipment_with_old_event, "reattempt", payload, pre_timeline_count=1) is False

    # New matching event at index 1 DOES corroborate.
    shipment_with_new = {
        **shipment_with_old_event,
        "timeline": [
            {"event": "REATTEMPT_SCHEDULED", "date": "2026-12-26", "slot": "evening"},
            {"event": "REATTEMPT_SCHEDULED", "date": "2026-12-27", "slot": "morning", "idempotency_key": "k-new"},
        ],
    }
    assert effect_landed(shipment_with_new, "reattempt", payload, key="k-old", pre_timeline_count=1) is False
    assert effect_landed(shipment_with_new, "reattempt", payload, key="k-new", pre_timeline_count=1) is True


def test_atomic_recovery_rolls_back_conversation_on_stale_lease(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch, coordinator_mode="database")
    try:
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c1", awb="AWB1", ndr_id="N1", tenant_id="t1",
                credential=crypto.encrypt_text("k"), state="WRITING_TO_TMS", version=3, events=[],
            ))
            session.add(store.Outbox(
                key="op1", conversation_id="c1", action="reattempt",
                payload=crypto.seal({"slot": "morning"}), status="PENDING",
            ))
        tok1 = coordination.claim_outbox(sessions, "op1", "w1")
        with sessions.begin() as session:
            session.get(store.Outbox, "op1").lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        tok2 = coordination.claim_outbox(sessions, "op1", "w2")
        assert tok2 > tok1

        def mutate_conv(conv):
            conv.state = "RESOLVED"
            conv.events = [*conv.events, {"type": "recovery", "state": "RESOLVED"}]

        # Stale worker-1 MUST fail atomically without altering conversation state or version.
        assert coordination.complete_outbox_and_update_conversation(
            sessions, "op1", "w1", tok1, "SUCCEEDED_RECONCILED", "c1", mutate_conv
        ) is False
        with sessions() as session:
            conv = session.get(store.Conversation, "c1")
            assert conv.state == "WRITING_TO_TMS"
            assert conv.version == 3
            assert conv.events == []
            assert session.get(store.Outbox, "op1").status == "IN_FLIGHT"

        # Active worker-2 updates BOTH atomically and increments version.
        assert coordination.complete_outbox_and_update_conversation(
            sessions, "op1", "w2", tok2, "SUCCEEDED_RECONCILED", "c1", mutate_conv
        ) is True
        with sessions() as session:
            conv = session.get(store.Conversation, "c1")
            assert conv.state == "RESOLVED"
            assert conv.version == 4
            assert session.get(store.Outbox, "op1").status == "SUCCEEDED_RECONCILED"
    finally:
        engine.dispose()


async def test_stale_confirmation_rejected_and_versions_increment(tmp_path, monkeypatch):
    engine, sessions, _ = _db(
        tmp_path, monkeypatch, enable_eval_hooks=True, coordinator_mode="database",
        gemini_api_key="", groq_api_key="",
    )
    mock = MockTMS({
        "AWB1": {
            "awb": "AWB1", "ndr_id": "NDR1", "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Wakefit",
            "customer": {"preferred_language": "en"}, "status": "NDR", "payment_mode": "COD",
            "opted_out": False, "next_attempt": None, "timeline": [],
        }
    })
    orig_init = eval_api.TMSClient.__init__
    monkeypatch.setattr(
        eval_api.TMSClient, "__init__",
        lambda self, base_url, k, lim, transport=None: orig_init(self, base_url, k, lim, transport=mock.transport()),
    )
    from datetime import date
    from backend.clock import fixed_date
    try:
        with fixed_date(date(2026, 12, 28)):
            started = await eval_api.start(eval_api.StartRequest(awb="AWB1", tms_api_key="t-key"))
            cid = started["conversation_id"]
            await eval_api.message(cid, eval_api.MessageRequest(text="Deliver tomorrow morning"))
            with sessions() as session:
                v_after_proposal = session.get(store.Conversation, cid).version
                assert v_after_proposal >= 1

            # Stale expected_version returns 409 and sends zero POSTs.
            with pytest.raises(Exception) as exc:
                await eval_api.message(
                    cid, eval_api.MessageRequest(text="Yes, correct", expected_version=v_after_proposal - 1)
                )
            assert getattr(exc.value, "status_code", None) == 409
            assert not [r for r in mock.requests if r[0] == "POST"]

            # Fresh expected_version succeeds and bumps version.
            await eval_api.message(
                cid, eval_api.MessageRequest(text="Yes, correct", expected_version=v_after_proposal)
            )
            with sessions() as session:
                conv = session.get(store.Conversation, cid)
                assert conv.state == "RESOLVED"
                assert conv.version > v_after_proposal
    finally:
        engine.dispose()


def test_two_production_tenants_distinct_tms_credentials(tmp_path, monkeypatch):
    admin_a, admin_b = "tok-a", "tok-b"
    principals = json.dumps([
        {"token_sha256": auth.hash_token(admin_a), "tenant_id": "tenant-a", "role": "admin", "actor_id": "a"},
        {"token_sha256": auth.hash_token(admin_b), "tenant_id": "tenant-b", "role": "admin", "actor_id": "b"},
    ])
    engine, sessions, _ = _db(
        tmp_path, monkeypatch,
        auth_mode="production", require_postgres=True, coordinator_mode="database",
        production_principals_json=principals,
    )
    try:
        client = TestClient(main.app)
        assert client.get(
            "/api/ops/tenant/tms-credential/status", headers={"Authorization": f"Bearer {admin_a}"}
        ).json() == {"tenant_id": "tenant-a", "configured": False}

        assert client.put(
            "/api/ops/tenant/tms-credential", headers={"Authorization": f"Bearer {admin_a}"},
            json={"tms_api_key": "tms-key-alpha"},
        ).status_code == 200
        assert client.put(
            "/api/ops/tenant/tms-credential", headers={"Authorization": f"Bearer {admin_b}"},
            json={"tms_api_key": "tms-key-beta"},
        ).status_code == 200

        # Status never returns raw keys.
        status_resp = client.get(
            "/api/ops/tenant/tms-credential/status", headers={"Authorization": f"Bearer {admin_a}"}
        )
        assert status_resp.json() == {"tenant_id": "tenant-a", "configured": True}
        assert "alpha" not in status_resp.text and "beta" not in status_resp.text

        assert tenants.resolve_tenant_tms_key(sessions, "tenant-a") == "tms-key-alpha"
        assert tenants.resolve_tenant_tms_key(sessions, "tenant-b") == "tms-key-beta"
    finally:
        engine.dispose()


async def test_end_to_end_local_messaging_lifecycle(tmp_path, monkeypatch):
    engine, sessions, settings = _db(
        tmp_path, monkeypatch,
        messaging_webhooks_enabled=True, outbound_messaging_enabled=True,
        messaging_webhook_secret="sec-e2e", quiet_hours_start_ist=23, quiet_hours_end_ist=6,
        gemini_api_key="", groq_api_key="",
    )
    mock = MockTMS({
        "AWB1": {
            "awb": "AWB1", "ndr_id": "NDR1", "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Wakefit",
            "customer": {"preferred_language": "en"}, "status": "NDR", "payment_mode": "COD",
            "opted_out": False, "next_attempt": None, "timeline": [],
        }
    })
    orig_init = eval_api.TMSClient.__init__
    monkeypatch.setattr(
        eval_api.TMSClient, "__init__",
        lambda self, base_url, k, lim, transport=None: orig_init(self, base_url, k, lim, transport=mock.transport()),
    )
    with sessions.begin() as session:
        session.add(store.ChannelIdentity(channel="whatsapp", external_id="biz-1", tenant_id="t-a", enabled=True))
        session.add(store.Conversation(
            id="c1", awb="AWB1", ndr_id="NDR1", tenant_id="t-a",
            credential=crypto.encrypt_text("k"), state="AWAITING_CUSTOMER", events=[],
        ))
        session.add(store.ChannelBinding(
            channel="whatsapp", external_id="biz-1", sender_id="wa:+910000000001",
            tenant_id="t-a", conversation_id="c1", enabled=True,
        ))
        session.add(store.Conversation(
            id="c2", awb="AWB2", ndr_id="NDR2", tenant_id="t-a",
            credential=crypto.encrypt_text("k"), state="AWAITING_CUSTOMER", events=[],
        ))
    try:
        client = TestClient(main.app)

        def post_signed(payload: dict):
            raw = json.dumps(payload).encode("utf-8")
            ts = str(int(time.time()))
            sig = messaging.compute_webhook_signature(raw, ts, settings.messaging_webhook_secret)
            return client.post(
                "/api/webhooks/messaging/whatsapp", content=raw,
                headers={"Content-Type": "application/json", "X-Webhook-Signature": sig, "X-Webhook-Timestamp": ts},
            )

        # Sender binding stops spoofed conversation_id.
        assert post_signed({
            "event_id": "e-spoof", "external_id": "biz-1", "sender_id": "wa:+910000000001",
            "conversation_id": "c2", "type": "message", "text": "hello",
        }).status_code == 403

        # Valid inbound message persists encrypted payload (raw text absent in DB).
        assert post_signed({
            "event_id": "e-1", "external_id": "biz-1", "sender_id": "wa:+910000000001",
            "type": "message", "text": "Deliver tomorrow morning",
        }).status_code == 200
        with sessions() as session:
            ev = session.get(store.InboundEvent, "e-1")
            assert ev.conversation_id == "c1"
            assert "Deliver tomorrow" not in json.dumps(ev.payload)

        # Process inbound -> real agent turn -> queues reply -> idempotent on re-run.
        res1 = await messaging.process_pending_inbound(sessions)
        assert res1 == {"processed": 1, "failed": 0, "skipped": 0, "stale_lease": 0}
        assert await messaging.process_pending_inbound(sessions) == {
            "processed": 0, "failed": 0, "skipped": 0, "stale_lease": 0
        }

        # Dispatch outbound reply via LocalFakeChannel during daytime IST.
        adapter = messaging.LocalFakeChannel()
        day_ist = datetime(2026, 12, 27, 11, 0, tzinfo=timezone.utc)
        dispatched = await messaging.dispatch_outbound_batch(sessions, adapter=adapter, now=day_ist)
        assert dispatched["dispatched"] == 1
        assert len(adapter.sent) == 1
        provider_id = adapter.sent[0]["provider_message_id"]

        # Signed receipt transitions outbound message to DELIVERED.
        assert post_signed({
            "event_id": "e-rcpt", "external_id": "biz-1", "type": "receipt",
            "provider_message_id": provider_id, "status": "DELIVERED",
        }).json()["status"] == "DELIVERED"
    finally:
        engine.dispose()


async def test_sync_ndrs_checkpoint_lease_prevents_overlap(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch, coordinator_mode="database", demo_tms_key="k")
    try:
        tenants.set_tenant_tms_key(sessions, "t1", "k", "admin")
        # Hold the lease externally so sync_ndrs sees lease_busy.
        tok = coordination.claim_sync_checkpoint(sessions, "t1", "other-worker", lease_seconds=120)
        assert tok == 1
        assert await ops.sync_ndrs(tenant="t1") == "lease_busy"
    finally:
        engine.dispose()


def test_scheduled_retention_all_tenants_respects_holds(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch, retention_enabled=True, memory_retention_days=7)
    try:
        old = datetime.now(timezone.utc) - timedelta(days=20)
        with sessions.begin() as session:
            for tid, cid in (("t1", "c1"), ("t2", "c2")):
                session.add(store.Conversation(
                    id=cid, awb=cid, ndr_id=cid, tenant_id=tid,
                    credential=crypto.encrypt_text("k"), state="RESOLVED", created_at=old,
                    events=[{"type": "turn", "transcript_sealed": crypto.seal({"customer": "secret"})}],
                ))
        retention.create_legal_hold(sessions, "t2", "c2", "AUDIT", "admin")
        results = retention.run_retention_all_tenants(sessions, dry_run=False)
        assert results["t1"]["scrubbed"] == 1
        assert results["t2"]["scrubbed"] == 0 and results["t2"]["skipped_legal_hold"] == 1
    finally:
        engine.dispose()


async def test_postgres_stop_race_and_atomic_recovery(monkeypatch):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated PostgreSQL test database")
    schema = "test_rt_" + uuid.uuid4().hex
    admin = create_engine(store.database_url(url))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        store.database_url(url), connect_args={"options": f"-csearch_path={schema}"},
        pool_size=6, max_overflow=6,
    )
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        key = Fernet.generate_key().decode()
        settings = config.Settings(encryption_key=key, coordinator_mode="database", enable_eval_hooks=True)
        for mod in (store, eval_api, ops, messaging, retention):
            monkeypatch.setattr(mod, "Session", sessions)
        for mod in (crypto, eval_api, recovery):
            monkeypatch.setattr(mod, "get_settings", lambda s=settings: s)
        migrations.upgrade(engine)
        assert "006_inbound_leases" in migrations.applied_versions(engine)
        assert "007_inbound_receipts" in migrations.applied_versions(engine)

        # Concurrent first-time sync_checkpoints insert race: exactly one wins, no IntegrityError.
        c1, c2 = await asyncio.gather(
            asyncio.to_thread(coordination.claim_sync_checkpoint, sessions, "brand-new-tenant", "w1", 60),
            asyncio.to_thread(coordination.claim_sync_checkpoint, sessions, "brand-new-tenant", "w2", 60),
        )
        assert sorted([c1 is not None, c2 is not None]) == [False, True]

        # Concurrent inbound event claim: two workers never claim the same event; stale token rejected.
        with sessions.begin() as session:
            for i in range(2):
                session.add(store.InboundEvent(
                    provider_event_id=f"pg-in-{i}", tenant_id="t1", channel="whatsapp",
                    external_id="biz-1", conversation_id="pg-c1",
                    payload_hash=f"h-{i}", payload=crypto.seal({"text": "hi"}), status="persisted",
                ))
        in_a, in_b = await asyncio.gather(
            asyncio.to_thread(messaging.claim_inbound_batch, sessions, "in-w1", 10, 60),
            asyncio.to_thread(messaging.claim_inbound_batch, sessions, "in-w2", 10, 60),
        )
        ids_a = {item[0] for item in in_a}
        ids_b = {item[0] for item in in_b}
        assert ids_a.isdisjoint(ids_b)
        assert ids_a | ids_b == {"pg-in-0", "pg-in-1"}

        # Simulate crash (lease expired) -> reclaim increments fencing token and blocks stale finish.
        sample_id, _, _, _, _, sample_tok = (in_a or in_b)[0]
        stale_owner = "in-w1" if any(item[0] == sample_id for item in in_a) else "in-w2"
        with sessions.begin() as session:
            session.get(store.InboundEvent, sample_id).lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        reclaimed = messaging.claim_inbound_batch(sessions, "in-w3", limit=10, lease_seconds=60)
        assert any(item[0] == sample_id and item[5] == sample_tok + 1 for item in reclaimed)
        assert messaging._finish_inbound(sessions, sample_id, stale_owner, sample_tok, "processed") is False
        assert messaging._finish_inbound(sessions, sample_id, "in-w3", sample_tok + 1, "processed") is True

        with sessions.begin() as session:
            session.add(store.Conversation(
                id="pg-c1", awb="PG1", ndr_id="N1", tenant_id="t1",
                credential=crypto.encrypt_text("k"), state="AWAITING_CONFIRMATION", version=1,
                pending={"action": "reattempt", "payload": crypto.seal({"date": "2026-12-27", "slot": "morning", "note": "Customer confirmed reattempt"})},
                events=[],
            ))
            session.add(store.Outbox(
                key="pg-op1", conversation_id="pg-c1", action="reattempt",
                payload=crypto.seal({"date": "2026-12-27", "slot": "morning", "note": "Customer confirmed reattempt"}),
                status="PENDING", pre_timeline_count=0,
            ))

        # Two workers compete: one applies STOP via advisory lock + CAS, one runs stale-version confirmation CAS.
        def worker_stop():
            with sessions.begin() as session:
                coordination.lock_shipment_xact(session, "t1", "PG1")
                conv = session.get(store.Conversation, "pg-c1")
                if not conv.suppressed:
                    conv.suppressed = True
                    conv.state = "OPTED_OUT"
                    conv.pending = None
                    conv.version = int(conv.version or 0) + 1
                    return True
                return False

        def worker_confirm_stale():
            with sessions.begin() as session:
                coordination.lock_shipment_xact(session, "t1", "PG1")
                return coordination.transition_conversation_cas(
                    session, "pg-c1", 1, state="WRITING_TO_TMS"
                )

        # Run STOP first then stale confirm concurrently via threads.
        r_stop, r_confirm = await asyncio.gather(
            asyncio.to_thread(worker_stop),
            asyncio.to_thread(worker_confirm_stale),
        )
        with sessions() as session:
            conv = session.get(store.Conversation, "pg-c1")
            # If STOP won the lock first: confirm fails (version 1->2).
            # If confirm won first: confirm succeeds (1->2), then STOP still wins (2->3).
            if r_stop and not r_confirm:
                assert conv.suppressed is True and conv.state == "OPTED_OUT" and conv.version == 2
            elif r_stop and r_confirm:
                assert conv.suppressed is True and conv.state == "OPTED_OUT" and conv.version == 3
            else:
                assert False, f"STOP must always win: stop={r_stop}, confirm={r_confirm}"

        # Real PG-16 atomic inbound rollback when lease is stolen mid-turn.
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="pg-in-conv", awb="PG-IN", ndr_id="N-IN", tenant_id="t1",
                credential=crypto.encrypt_text("k"), state="AWAITING_CUSTOMER", version=0, events=[],
            ))
            session.add(store.InboundEvent(
                provider_event_id="pg-evt-atomic", tenant_id="t1", channel="whatsapp",
                external_id="biz-1", conversation_id="pg-in-conv",
                payload_hash="h-atomic", payload=crypto.seal({"text": "hello"}), status="persisted",
            ))
        claimed_1 = messaging.claim_inbound_batch(sessions, "pg-w1", limit=10, lease_seconds=60)
        evt_id, _, _, _, _, tok_1 = [c for c in claimed_1 if c[0] == "pg-evt-atomic"][0]
        # Expire lease and steal with worker 2.
        with sessions.begin() as session:
            session.get(store.InboundEvent, evt_id).lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        claimed_2 = messaging.claim_inbound_batch(sessions, "pg-w2", limit=10, lease_seconds=60)
        assert any(c[0] == evt_id and c[5] == tok_1 + 1 for c in claimed_2)
        # Stale worker 1 tries to commit conversation CAS + inbound finalization atomically -> must roll back both.
        stale_ctx = {"event_id": evt_id, "worker_id": "pg-w1", "fencing_token": tok_1, "tenant_id": "t1", "channel": "whatsapp"}
        with pytest.raises(messaging.StaleInboundLease):
            with sessions() as session:
                assert eval_api._cas_or_raise(
                    session, "pg-in-conv", 0, "t1", "PG-IN", inbound_ctx=stale_ctx, state="COLLECTING_DETAILS"
                )
                eval_api._finalize_inbound_tx(session, stale_ctx, "pg-in-conv", ["stale reply"])
                session.commit()
        with sessions() as session:
            conv = session.get(store.Conversation, "pg-in-conv")
            assert conv.state == "AWAITING_CUSTOMER" and conv.version == 0
            assert session.get(store.InboundReceipt, evt_id) is None
            assert list(session.scalars(select(store.OutboundMessage).where(store.OutboundMessage.conversation_id == "pg-in-conv"))) == []
            assert session.get(store.InboundEvent, evt_id).lease_owner == "pg-w2"
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_receipt_webhook_atomic_retry_on_failure(tmp_path, monkeypatch):
    engine, sessions, settings = _db(
        tmp_path, monkeypatch,
        messaging_webhooks_enabled=True, outbound_messaging_enabled=True,
        messaging_webhook_secret="sec-rcpt",
    )
    with sessions.begin() as session:
        session.add(store.ChannelIdentity(channel="whatsapp", external_id="biz-1", tenant_id="t-a", enabled=True))
        session.add(store.Conversation(
            id="c1", awb="AWB1", ndr_id="NDR1", tenant_id="t-a",
            credential=crypto.encrypt_text("k"), state="AWAITING_CUSTOMER", events=[],
        ))
        session.add(store.OutboundMessage(
            id="m1", idempotency_key="ik1", tenant_id="t-a", conversation_id="c1",
            channel="whatsapp", kind="reply", template_name="ndr_confirmation",
            payload=crypto.seal({"body": "ok"}), status="ACCEPTED", provider_message_id="pm-atomic-1",
        ))
    orig_apply = messaging._apply_receipt_in_session
    calls = {"n": 0}

    def flaky_apply(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash before commit")
        return orig_apply(*args, **kwargs)

    monkeypatch.setattr(messaging, "_apply_receipt_in_session", flaky_apply)
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        body = json.dumps({
            "event_id": "evt-rcpt-atomic", "external_id": "biz-1", "type": "receipt",
            "provider_message_id": "pm-atomic-1", "status": "DELIVERED",
        }).encode("utf-8")
        ts = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Signature": messaging.compute_webhook_signature(body, ts, settings.messaging_webhook_secret),
            "X-Webhook-Timestamp": ts,
        }
        # First delivery crashes mid-transaction -> event_id is NOT burned.
        assert client.post("/api/webhooks/messaging/whatsapp", content=body, headers=headers).status_code == 500
        with sessions() as session:
            assert session.get(store.InboundEvent, "evt-rcpt-atomic") is None
            assert session.get(store.OutboundMessage, "m1").status == "ACCEPTED"

        # Retry succeeds atomically.
        resp = client.post("/api/webhooks/messaging/whatsapp", content=body, headers=headers)
        assert resp.status_code == 200 and resp.json()["status"] == "DELIVERED"
        with sessions() as session:
            assert session.get(store.OutboundMessage, "m1").status == "DELIVERED"
            assert session.get(store.InboundEvent, "evt-rcpt-atomic").status == "receipt_DELIVERED"
    finally:
        engine.dispose()


async def test_ordinary_turn_cas_races_stop_and_takeover(tmp_path, monkeypatch):
    from backend.agent import Extraction
    engine, sessions, _ = _db(
        tmp_path, monkeypatch, enable_eval_hooks=True, coordinator_mode="database",
        gemini_api_key="fake-key", groq_api_key="",
    )
    mock = MockTMS({
        "AWB1": {
            "awb": "AWB1", "ndr_id": "NDR1", "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Wakefit",
            "customer": {"preferred_language": "en"}, "status": "NDR", "payment_mode": "COD",
            "opted_out": False, "next_attempt": None, "timeline": [],
        }
    })
    orig_init = eval_api.TMSClient.__init__
    monkeypatch.setattr(
        eval_api.TMSClient, "__init__",
        lambda self, base_url, k, lim, transport=None: orig_init(self, base_url, k, lim, transport=mock.transport()),
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_extract(*args, **kwargs):
        entered.set()
        await release.wait()
        return Extraction(detected_language="en", intent="unknown", usage={"provider": "test"})

    monkeypatch.setattr(eval_api, "extract", slow_extract)
    try:
        def seed(cid):
            with sessions.begin() as session:
                session.add(store.Conversation(
                    id=cid, awb="AWB1", ndr_id=f"NDR-{cid}", tenant_id="t1",
                    credential=crypto.encrypt_text("k"), state="AWAITING_CUSTOMER", version=0, events=[],
                ))

        # 1) Simultaneous turn bumps version during extraction -> slow turn fails with 409.
        seed("c-turn")
        t1 = asyncio.create_task(eval_api.process_message("c-turn", eval_api.MessageRequest(text="hello"), internal=True))
        await entered.wait()
        with sessions.begin() as session:
            assert coordination.transition_conversation_cas(
                session, "c-turn", 0, state="COLLECTING_DETAILS", events=[{"type": "other"}]
            )
        release.set()
        with pytest.raises(Exception) as exc:
            await t1
        assert getattr(exc.value, "status_code", None) == 409
        with sessions() as session:
            conv = session.get(store.Conversation, "c-turn")
            assert conv.version == 1 and conv.events == [{"type": "other"}]
            assert list(session.scalars(select(store.ConversationMemory).where(store.ConversationMemory.conversation_id == "c-turn"))) == []

        # 2) STOP during extraction -> slow turn suppresses cleanly and never overwrites OPTED_OUT.
        entered.clear()
        release.clear()
        seed("c-stop")
        t2 = asyncio.create_task(eval_api.process_message("c-stop", eval_api.MessageRequest(text="hello"), internal=True))
        await entered.wait()
        await eval_api.stop_conversation("c-stop", "STOP")
        release.set()
        res = await t2
        assert res == {"messages": []}
        with sessions() as session:
            conv = session.get(store.Conversation, "c-stop")
            assert conv.suppressed is True and conv.state == "OPTED_OUT"

        # 3) Operator takeover during extraction -> slow turn fails with 409 and preserves HUMAN_TAKEOVER.
        entered.clear()
        release.clear()
        seed("c-take")
        t3 = asyncio.create_task(eval_api.process_message("c-take", eval_api.MessageRequest(text="hello"), internal=True))
        await entered.wait()
        with sessions.begin() as session:
            assert coordination.transition_conversation_cas(session, "c-take", 0, state="HUMAN_TAKEOVER")
        release.set()
        with pytest.raises(Exception) as exc3:
            await t3
        assert getattr(exc3.value, "status_code", None) == 409
        with sessions() as session:
            assert session.get(store.Conversation, "c-take").state == "HUMAN_TAKEOVER"
    finally:
        engine.dispose()


async def test_inbound_crash_recovery_and_stale_lease_rollback(tmp_path, monkeypatch):
    from backend.agent import Extraction
    from datetime import date
    from backend.clock import fixed_date

    engine, sessions, _ = _db(
        tmp_path, monkeypatch, enable_eval_hooks=True, coordinator_mode="database",
        gemini_api_key="fake-key", groq_api_key="",
    )
    mock = MockTMS({
        "AWB1": {
            "awb": "AWB1", "ndr_id": "NDR1", "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Wakefit",
            "customer": {"preferred_language": "en"}, "status": "NDR", "payment_mode": "COD",
            "opted_out": False, "next_attempt": None, "timeline": [],
        }
    })
    orig_init = eval_api.TMSClient.__init__
    monkeypatch.setattr(
        eval_api.TMSClient, "__init__",
        lambda self, base_url, k, lim, transport=None: orig_init(self, base_url, k, lim, transport=mock.transport()),
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_extract(*args, **kwargs):
        entered.set()
        await release.wait()
        return Extraction(detected_language="en", intent="unknown", usage={"provider": "test"})

    monkeypatch.setattr(eval_api, "extract", slow_extract)
    try:
        # 1) Worker 1 loses lease mid-extraction -> atomic rollback of conversation, receipt, and outbound.
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c-in1", awb="AWB1", ndr_id="NDR1", tenant_id="t1",
                credential=crypto.encrypt_text("k"), state="AWAITING_CUSTOMER", version=0, events=[],
            ))
            session.add(store.InboundEvent(
                provider_event_id="evt-stale-1", tenant_id="t1", channel="whatsapp",
                external_id="biz-1", conversation_id="c-in1",
                payload_hash="h1", payload=crypto.seal({"text": "hello"}), status="persisted",
            ))
        w1 = asyncio.create_task(messaging.process_pending_inbound(sessions, worker_id="w1"))
        await entered.wait()
        with sessions.begin() as session:
            session.get(store.InboundEvent, "evt-stale-1").lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        reclaimed = messaging.claim_inbound_batch(sessions, "w2", limit=10, lease_seconds=60)
        assert any(r[0] == "evt-stale-1" and r[5] == 2 for r in reclaimed)
        release.set()
        res1 = await w1
        assert res1["stale_lease"] == 1 and res1["processed"] == 0
        with sessions() as session:
            conv = session.get(store.Conversation, "c-in1")
            assert conv.version == 0 and conv.events == []
            assert session.get(store.InboundReceipt, "evt-stale-1") is None
            assert list(session.scalars(select(store.OutboundMessage).where(store.OutboundMessage.conversation_id == "c-in1"))) == []

        # 2) Applied receipt present while event still processing -> reclaim does not re-apply turn.
        with sessions.begin() as session:
            session.add(store.InboundReceipt(
                event_id="evt-done", tenant_id="t1", conversation_id="c-in1", stage="applied",
            ))
            session.add(store.InboundEvent(
                provider_event_id="evt-done", tenant_id="t1", channel="whatsapp",
                external_id="biz-1", conversation_id="c-in1",
                payload_hash="h2", payload=crypto.seal({"text": "should not rerun"}),
                status="processing", lease_owner="dead",
                lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5), fencing_token=1,
            ))
        res2 = await messaging.process_pending_inbound(sessions, worker_id="w3")
        assert res2["processed"] == 1
        with sessions() as session:
            assert session.get(store.InboundEvent, "evt-done").status == "processed"
            assert session.get(store.Conversation, "c-in1").version == 0

        # 3) Crash after confirmation Step 1 (receipt='confirming', Outbox='SUCCEEDED') -> finishes cleanly once.
        with fixed_date(date(2026, 12, 28)):
            with sessions.begin() as session:
                session.add(store.Conversation(
                    id="c-conf", awb="AWB1", ndr_id="NDR1", tenant_id="t1",
                    credential=crypto.encrypt_text("k"), state="RESOLVED", version=2, pending=None,
                    events=[{"type": "opening", "language": "en"}],
                ))
                session.add(store.Outbox(
                    key="op-conf-1", conversation_id="c-conf", action="reattempt",
                    payload=crypto.seal({"date": "2026-12-29", "slot": "morning", "note": "Customer confirmed reattempt"}),
                    status="SUCCEEDED",
                ))
                session.add(store.InboundReceipt(
                    event_id="evt-conf-1", tenant_id="t1", conversation_id="c-conf",
                    stage="confirming", operation_key="op-conf-1",
                ))
                session.add(store.InboundEvent(
                    provider_event_id="evt-conf-1", tenant_id="t1", channel="whatsapp",
                    external_id="biz-1", conversation_id="c-conf",
                    payload_hash="h3", payload=crypto.seal({"text": "yes"}),
                    status="processing", lease_owner="dead",
                    lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5), fencing_token=1,
                ))
            res3 = await messaging.process_pending_inbound(sessions, worker_id="w4")
            assert res3["processed"] == 1
            assert not [r for r in mock.requests if r[0] == "POST"]
            with sessions() as session:
                assert session.get(store.InboundReceipt, "evt-conf-1").stage == "applied"
                assert session.get(store.InboundEvent, "evt-conf-1").status == "processed"
                outs = list(session.scalars(select(store.OutboundMessage).where(store.OutboundMessage.conversation_id == "c-conf")))
                assert len(outs) == 1 and outs[0].idempotency_key == "reply:evt-conf-1:0"
    finally:
        engine.dispose()


async def test_audit_fixes_heartbeat_503_webhook_secret_ops_cas_and_reminders(tmp_path, monkeypatch):
    from backend import reminders

    # #5: Webhook enabled without secret fails startup validation.
    with pytest.raises(RuntimeError, match="MESSAGING_WEBHOOK_SECRET"):
        main.validate_hosted_configuration(config.Settings(
            messaging_webhooks_enabled=True, messaging_webhook_secret="",
        ))

    engine, sessions, _ = _db(
        tmp_path, monkeypatch,
        coordinator_mode="database", outbound_messaging_enabled=True,
        ops_username="ops", ops_password="pw", demo_tms_key="k",
    )
    monkeypatch.setattr(reminders, "get_settings", lambda: messaging.get_settings())
    try:
        # #2: recover_pending records a recovery worker heartbeat.
        monkeypatch.setattr(recovery, "Session", sessions)
        await recovery.recover_pending()
        summary = coordination.worker_health_summary(sessions)
        assert any(w["role"] == "recovery" for w in summary["workers"])

        # #3: read_transcript & operator_reply bump version under CAS.
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c-ops", awb="AWB-O", ndr_id="N-O", tenant_id=eval_api.tenant_id("k"),
                credential=crypto.encrypt_text("k"), state="HUMAN_TAKEOVER", version=1,
                events=[{"type": "opening", "text": "hi", "language": "en"}],
            ))
            session.add(store.ChannelBinding(
                channel="whatsapp", external_id="business", sender_id="synthetic",
                tenant_id=eval_api.tenant_id("k"), conversation_id="c-ops", enabled=True,
            ))
        ops.read_transcript("c-ops", "ops", eval_api.tenant_id("k"), "admin")
        with sessions() as session:
            assert session.get(store.Conversation, "c-ops").version == 2
        principal = auth.Principal(actor_id="ops", tenant_id=eval_api.tenant_id("k"), role="operator", auth_mode="demo")
        await ops.operator_reply("c-ops", ops.OperatorMessage(text="We will check this."), principal=principal)
        with sessions() as session:
            assert session.get(store.Conversation, "c-ops").version == 3

        # #4: Transient 503 on a confirming receipt re-queues with backoff instead of permanent failure.
        with sessions.begin() as session:
            session.add(store.InboundReceipt(
                event_id="evt-503", tenant_id="t1", conversation_id="c-ops",
                stage="confirming", operation_key="op-503",
            ))
            session.add(store.InboundEvent(
                provider_event_id="evt-503", tenant_id="t1", channel="whatsapp",
                external_id="biz-1", conversation_id="c-ops",
                payload_hash="h503", payload=crypto.seal({"text": "yes"}), status="persisted",
            ))

        async def fail_503(*args, **kwargs):
            from fastapi import HTTPException
            raise HTTPException(503, "TMS unavailable")

        monkeypatch.setattr(eval_api, "finish_inbound_confirmation", fail_503)
        res = await messaging.process_pending_inbound(sessions, worker_id="w503")
        assert res["failed"] == 0
        with sessions() as session:
            ev = session.get(store.InboundEvent, "evt-503")
            assert ev.status == "persisted" and ev.error_class == "HTTP503"
            assert ev.lease_expires_at is not None

        # #7: Reminder marks reminder_sent=True and enqueues OutboundMessage in the same transaction.
        old = datetime.now(timezone.utc) - timedelta(minutes=20)
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c-rem", awb="AWB-R", ndr_id="N-R", tenant_id="t1",
                credential=crypto.encrypt_text("k"), state="AWAITING_CUSTOMER", version=0,
                created_at=old, events=[{"type": "opening", "language": "en", "at": old.isoformat()}],
            ))
        rem_res = reminders.advance(sessions=sessions)
        assert rem_res["reminded"] == 1
        with sessions() as session:
            assert session.get(store.Conversation, "c-rem").reminder_sent is True
            outs = list(session.scalars(select(store.OutboundMessage).where(
                store.OutboundMessage.idempotency_key == "reminder:c-rem"
            )))
            assert len(outs) == 1
    finally:
        engine.dispose()
