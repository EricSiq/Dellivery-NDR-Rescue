from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import eval_api, recovery
from backend.config import get_settings
from backend.mock_tms import MockTMS
from backend.store import Base, Conversation, Outbox
from backend.tms import TMSClient


@pytest.mark.asyncio
async def test_recovery_reviews_matching_state_without_operation_key(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "encryption_key", Fernet.generate_key().decode())
    engine = create_engine(f"sqlite:///{tmp_path / 'unkeyed.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(recovery, "Session", sessions)
    mock = MockTMS({"AWB": {"status": "RTO_CONFIRMED", "timeline": ["RTO_CONFIRMED"]}})
    monkeypatch.setattr(recovery, "TMSClient",
                        lambda base, key, limiter: TMSClient("https://mock.test", key, limiter, mock.transport()))
    try:
        with sessions.begin() as session:
            session.add(Conversation(id="c", awb="AWB", ndr_id="n",
                credential=eval_api.cipher().encrypt(b"test").decode(), state="WRITING_TO_TMS"))
            session.add(Outbox(key="key", conversation_id="c", action="rto",
                payload=eval_api.seal({"reason": "synthetic"}), status="IN_FLIGHT"))
        assert await recovery.recover_pending() == {"recovered": 0, "failed": 1}
        assert mock.requests == [("GET", "/v1/shipments/AWB")]
        with sessions() as session:
            assert session.get(Outbox, "key").status == "NEEDS_REVIEW"
            assert session.get(Conversation, "c").state == "HUMAN_TAKEOVER"
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_recovery_reads_before_replaying_landed_action(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "encryption_key", Fernet.generate_key().decode())
    engine = create_engine(f"sqlite:///{tmp_path / 'recovery.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(recovery, "Session", sessions)
    mock = MockTMS({"AWB": {"status": "REATTEMPT_SCHEDULED", "timeline": [
        {"event": "REATTEMPT_SCHEDULED", "operation_key": "key"}], "next_attempt": {
        "date": "2026-12-25", "slot": "morning"}}})
    monkeypatch.setattr(recovery, "TMSClient",
                        lambda base, key, limiter: TMSClient("https://mock.test", key, limiter, mock.transport()))
    payload = {"date": "2026-12-25", "slot": "morning"}
    with sessions.begin() as session:
        session.add(Conversation(id="c", awb="AWB", ndr_id="n",
                                 credential=eval_api.cipher().encrypt(b"test").decode(), state="WRITING_TO_TMS"))
        session.add(Outbox(key="key", conversation_id="c", action="reattempt", payload=eval_api.seal(payload),
                           status="IN_FLIGHT"))
    assert await recovery.recover_pending() == {"recovered": 1, "failed": 0}
    assert mock.requests == [("GET", "/v1/shipments/AWB")]
    with sessions() as session:
        assert session.get(Outbox, "key").status == "SUCCEEDED_RECONCILED"
        assert session.get(Conversation, "c").state == "RESOLVED"
    engine.dispose()


async def test_future_retry_is_not_dispatched(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(recovery, "Session", sessions)
    with sessions.begin() as session:
        session.add(Conversation(id="c", awb="A", ndr_id="n", credential="unused"))
        session.add(Outbox(key="k", conversation_id="c", action="reattempt", payload={}, status="PENDING",
                           next_attempt_at=datetime.now(timezone.utc) + timedelta(minutes=5)))
    assert await recovery.recover_one("k") is None
    engine.dispose()


async def test_stop_during_recovery_prevents_another_post(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "encryption_key", Fernet.generate_key().decode())
    engine = create_engine(f"sqlite:///{tmp_path / 'stop.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(recovery, "Session", sessions)
    mock = MockTMS({"AWB": {"status": "NDR", "address": {}}})
    monkeypatch.setattr(recovery, "TMSClient",
                        lambda base, key, limiter: TMSClient("https://mock.test", key, limiter, mock.transport()))
    writes = []

    async def interrupted(client, awb, action, payload, key, before_attempt, attempts_used, pre_timeline_count=None):
        before_attempt()
        writes.append(key)
        with sessions.begin() as session:
            row = session.get(Conversation, "c")
            row.suppressed = True
            row.state = "OPTED_OUT"
        before_attempt()
        writes.append(key)

    monkeypatch.setattr(recovery, "reconcile_write", interrupted)
    with sessions.begin() as session:
        session.add(Conversation(id="c", awb="AWB", ndr_id="n",
                                 credential=eval_api.cipher().encrypt(b"test").decode()))
        session.add(Outbox(key="key", conversation_id="c", action="address_update",
                           payload=eval_api.seal({"line1": "New Road"})))
    assert await recovery.recover_one("key") == "failed"
    assert writes == ["key"]
    assert await recovery.recover_one("key") == "failed"
    with sessions() as session:
        assert session.get(Outbox, "key").status == "CANCELLED"
    engine.dispose()
