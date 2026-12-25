"""End-to-end runtime integration tests for distributed safety, tenant credentials, messaging, and retention."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import time
import uuid

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import httpx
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
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
