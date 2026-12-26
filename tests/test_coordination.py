"""Phase 2 tests: distributed outbox leases, fencing tokens, CAS, and shared rate limits."""
import asyncio
from datetime import datetime, timedelta, timezone
import os
import uuid

from cryptography.fernet import Fernet
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from backend import config, coordination, crypto, eval_api, migrations, recovery, store
from backend.mock_tms import MockTMS
from backend.tms import TMSClient


def _sqlite_sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'coord.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(store, "Session", sessions)
    monkeypatch.setattr(eval_api, "Session", sessions)
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(crypto, "get_settings", lambda: config.Settings(encryption_key=key))
    monkeypatch.setattr(recovery, "get_settings", lambda: config.Settings(encryption_key=key, coordinator_mode="database"))
    store.initialize()
    return engine, sessions


def _seed_conv_and_outbox(sessions, conv_id="c1", awb="AWB1", key="op1", action="reattempt",
                          payload=None, suppressed=False, state="WRITING_TO_TMS"):
    target_date = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    if target_date.weekday() == 6:
        target_date += timedelta(days=1)
    payload = payload or {"date": target_date.isoformat(), "slot": "morning", "note": "Customer confirmed reattempt"}
    with sessions.begin() as session:
        session.add(store.Conversation(
            id=conv_id, awb=awb, ndr_id=f"NDR-{conv_id}", tenant_id="t1",
            credential=crypto.encrypt_text("fake-tms-key"),
            state=state, suppressed=suppressed, brand="Wakefit",
            events=[{"type": "opening", "text": "hi", "language": "en"}],
        ))
        session.add(store.Outbox(
            key=key, conversation_id=conv_id, action=action,
            payload=crypto.seal(payload), status="PENDING", attempts=0,
        ))
    return payload


def test_outbox_claim_lease_expiry_and_stale_fencing(tmp_path, monkeypatch):
    engine, sessions = _sqlite_sessions(tmp_path, monkeypatch)
    try:
        _seed_conv_and_outbox(sessions)
        now = datetime.now(timezone.utc)
        tok1 = coordination.claim_outbox(sessions, "op1", "worker-1", lease_seconds=30, now=now)
        assert tok1 == 1
        # Second worker cannot claim while lease is active.
        assert coordination.claim_outbox(sessions, "op1", "worker-2", lease_seconds=30, now=now + timedelta(seconds=10)) is None
        # After lease expires, worker-2 reclaims with incremented fencing token.
        tok2 = coordination.claim_outbox(sessions, "op1", "worker-2", lease_seconds=30, now=now + timedelta(seconds=31))
        assert tok2 == 2
        # Stale worker-1 cannot increment attempts or finalize!
        assert coordination.increment_outbox_attempt_fenced(sessions, "op1", "worker-1", tok1) is False
        assert coordination.complete_outbox_fenced(sessions, "op1", "worker-1", tok1, "SUCCEEDED") is False
        # Active worker-2 can increment and finalize.
        assert coordination.increment_outbox_attempt_fenced(sessions, "op1", "worker-2", tok2) is True
        assert coordination.complete_outbox_fenced(sessions, "op1", "worker-2", tok2, "SUCCEEDED") is True
        with sessions() as session:
            row = session.get(store.Outbox, "op1")
            assert row.status == "SUCCEEDED"
            assert row.attempts == 1
            assert row.fencing_token == 2
    finally:
        engine.dispose()


def test_conversation_cas_and_sync_checkpoint_lease(tmp_path, monkeypatch):
    engine, sessions = _sqlite_sessions(tmp_path, monkeypatch)
    try:
        _seed_conv_and_outbox(sessions, state="AWAITING_CUSTOMER")
        with sessions.begin() as session:
            assert coordination.transition_conversation_cas(session, "c1", 0, state="COLLECTING_DETAILS") is True
            # Stale version fails.
            assert coordination.transition_conversation_cas(session, "c1", 0, state="RESOLVED") is False

        now = datetime.now(timezone.utc)
        t1 = coordination.claim_sync_checkpoint(sessions, "t1", "w1", lease_seconds=60, now=now)
        assert t1 == 1
        assert coordination.claim_sync_checkpoint(sessions, "t1", "w2", lease_seconds=60, now=now + timedelta(seconds=5)) is None
        assert coordination.release_sync_checkpoint(sessions, "t1", "w2", t1) is False
        assert coordination.release_sync_checkpoint(sessions, "t1", "w1", t1, state="complete") is True
    finally:
        engine.dispose()


async def test_database_rate_limiter_reserves_interactive_capacity(tmp_path, monkeypatch):
    engine, sessions = _sqlite_sessions(tmp_path, monkeypatch)
    try:
        limiter = coordination.DatabaseRateLimiter(sessions, limit=5, reserve_interactive=2)
        # Background gets 3 slots (5 - 2).
        for _ in range(3):
            await limiter.acquire("tenant-key", max_wait=0.1, background=True)
        with pytest.raises(httpx.TransportError, match="rate limit"):
            await limiter.acquire("tenant-key", max_wait=0.05, background=True)
        # Interactive still gets the 2 reserved slots.
        await limiter.acquire("tenant-key", max_wait=0.1, background=False)
        await limiter.acquire("tenant-key", max_wait=0.1, background=False)
        with pytest.raises(httpx.TransportError, match="rate limit"):
            await limiter.acquire("tenant-key", max_wait=0.05, background=False)
    finally:
        engine.dispose()


async def test_recover_one_fenced_stop_race_and_crash_reconcile(tmp_path, monkeypatch):
    engine, sessions = _sqlite_sessions(tmp_path, monkeypatch)
    try:
        # Case 1: STOP arrives after claim but before POST -> cancelled, zero POSTs.
        payload1 = _seed_conv_and_outbox(sessions, conv_id="c1", awb="AWB1", key="op1", suppressed=True)
        mock = MockTMS({
            "AWB1": {"awb": "AWB1", "ndr_id": "NDR-c1", "status": "NDR", "payment_mode": "COD",
                     "opted_out": False, "next_attempt": None, "timeline": []},
            "AWB2": {"awb": "AWB2", "ndr_id": "NDR-c2", "status": "REATTEMPT_SCHEDULED", "payment_mode": "COD",
                     "opted_out": False, "next_attempt": {"date": payload1["date"], "slot": payload1["slot"]},
                     "timeline": [{"event": "REATTEMPT_SCHEDULED", "operation_key": "op2"}]},
        })
        tok1 = coordination.claim_outbox(sessions, "op1", "w1")
        limiter = coordination.DatabaseRateLimiter(sessions, limit=25)
        outcome1 = await recovery.recover_one_fenced(
            "op1", "w1", tok1, sessions=sessions,
            client_factory=lambda cred: TMSClient("https://mock.local", cred, limiter, transport=mock.transport()),
        )
        assert outcome1 == "failed"
        with sessions() as session:
            assert session.get(store.Outbox, "op1").status == "CANCELLED"
        assert not [c for c in mock.requests if c[0] == "POST"]

        # Case 2: Remote already succeeded before crash -> reconciled without sending another POST.
        _seed_conv_and_outbox(sessions, conv_id="c2", awb="AWB2", key="op2", payload=payload1)
        tok2 = coordination.claim_outbox(sessions, "op2", "w1")
        outcome2 = await recovery.recover_one_fenced(
            "op2", "w1", tok2, sessions=sessions,
            client_factory=lambda cred: TMSClient("https://mock.local", cred, limiter, transport=mock.transport()),
        )
        assert outcome2 == "recovered"
        with sessions() as session:
            assert session.get(store.Outbox, "op2").status == "SUCCEEDED_RECONCILED"
            assert session.get(store.Conversation, "c2").state == "RESOLVED"
        assert not [c for c in mock.requests if c[0] == "POST"]

        # Worker heartbeat summary reports healthy vs stale workers.
        coordination.record_heartbeat(sessions, "w1", "recovery", "ok", {"batch": 2})
        summary = coordination.worker_health_summary(sessions, stale_seconds=90)
        assert summary["stale_workers"] == 0
        assert summary["workers"][0]["worker_id"] == "w1"
    finally:
        engine.dispose()


async def test_postgres_two_worker_skip_locked_and_fencing(monkeypatch):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated PostgreSQL test database")
    schema = "test_coord_" + uuid.uuid4().hex
    admin = create_engine(store.database_url(url))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        store.database_url(url),
        connect_args={"options": f"-csearch_path={schema}"},
        pool_size=6, max_overflow=6,
    )
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        key = Fernet.generate_key().decode()
        monkeypatch.setattr(crypto, "get_settings", lambda: config.Settings(encryption_key=key))
        monkeypatch.setattr(recovery, "get_settings", lambda: config.Settings(encryption_key=key, coordinator_mode="database"))
        migrations.upgrade(engine)
        assert "002_distributed_coordination" in migrations.applied_versions(engine)

        # Seed 4 outbox items.
        for i in range(4):
            _seed_conv_and_outbox(sessions, conv_id=f"c{i}", awb=f"AWB{i}", key=f"op{i}")

        # Two independent workers claim concurrently using FOR UPDATE SKIP LOCKED.
        batch_a, batch_b = await asyncio.gather(
            asyncio.to_thread(coordination.claim_outbox_batch, sessions, "worker-A", "t1", 4, 60),
            asyncio.to_thread(coordination.claim_outbox_batch, sessions, "worker-B", "t1", 4, 60),
        )
        keys_a = {k for k, _ in batch_a}
        keys_b = {k for k, _ in batch_b}
        assert keys_a.isdisjoint(keys_b)
        assert keys_a | keys_b == {f"op{i}" for i in range(4)}

        # Shared rate limiter across concurrent tasks respects ceiling strictly.
        limiter = coordination.DatabaseRateLimiter(sessions, limit=4, reserve_interactive=1)
        results = await asyncio.gather(
            *[limiter.acquire("pg-shared-key", max_wait=0.05, background=True) for _ in range(6)],
            return_exceptions=True,
        )
        granted = sum(1 for r in results if r is None)
        denied = sum(1 for r in results if isinstance(r, httpx.TransportError))
        assert granted == 3
        assert denied == 3

        # Stale worker rejected after lease expiry reclaim.
        first_key, first_tok = next(iter(batch_a or batch_b))
        with sessions.begin() as session:
            row = session.get(store.Outbox, first_key)
            row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        new_tok = coordination.claim_outbox(sessions, first_key, "worker-C", lease_seconds=60)
        assert new_tok == first_tok + 1
        assert coordination.complete_outbox_fenced(
            sessions, first_key,
            "worker-A" if any(k == first_key for k, _ in batch_a) else "worker-B",
            first_tok, "SUCCEEDED",
        ) is False
        assert coordination.complete_outbox_fenced(sessions, first_key, "worker-C", new_tok, "SUCCEEDED") is True
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
