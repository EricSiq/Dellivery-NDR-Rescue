import gc
import tracemalloc
from types import SimpleNamespace

import httpx
import pytest

from backend import tms
from backend.locks import LockPool


def test_metrics_avoid_loading_private_payloads(tmp_path, monkeypatch):
    """A dashboard read must stay small even when stored private payloads are large."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.config import get_settings
    from backend.metrics import calculate
    from backend.store import Base, Conversation, Outbox, OutboundMessage

    settings = get_settings()
    monkeypatch.setattr(settings, "chat_message_cost_inr", 1.0)
    monkeypatch.setattr(settings, "pilot_fixed_cost_inr", 0.0)
    engine = create_engine(f"sqlite:///{tmp_path / 'metrics-memory.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    private_payload = {"sealed": "x" * (256 * 1024)}
    try:
        with sessions.begin() as session:
            for index in range(40):
                cid = str(index)
                session.add(Conversation(id=cid, awb=cid, ndr_id=cid, tenant_id="tenant",
                    credential="encrypted", pending=private_payload, state="RESOLVED", events=[{"type": "opening"}]))
                session.add(Outbox(key=cid, conversation_id=cid, action="reattempt",
                    payload=private_payload, status="SUCCEEDED"))
                session.add(OutboundMessage(id=cid, idempotency_key=cid, tenant_id="tenant",
                    conversation_id=cid, channel="whatsapp", kind="opening", template_name="ndr_opening",
                    payload=private_payload, status="ACCEPTED"))
        gc.collect()
        tracemalloc.start()
        try:
            with sessions() as session:
                result = calculate(session, "tenant")
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert result["contacted"] == result["resolved"] == result["scheduled"] == 40
        assert result["estimated_total_inr"] == 40.0
        assert peak < 6 * 1024 * 1024, f"Metrics loaded private payloads: {peak / 1024 / 1024:.2f} MiB peak"
    finally:
        engine.dispose()


def test_lock_pool_retains_only_in_use_locks():
    pool = LockPool()
    lock = pool["conversation"]
    assert pool["conversation"] is lock
    del lock
    gc.collect()
    assert len(pool.locks) == 0


async def test_tms_credential_capacity_expires_without_evicting_active_keys(monkeypatch):
    clock = [0]
    monkeypatch.setattr(tms, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    limiter = tms.RateLimiter(max_keys=2)
    await limiter.acquire("one", max_wait=0)
    await limiter.acquire("two", max_wait=0)
    with pytest.raises(httpx.TransportError, match="capacity"):
        await limiter.acquire("three", max_wait=0)
    await limiter.acquire("one", max_wait=0)
    clock[0] = 61
    await limiter.acquire("three", max_wait=0)
    assert len(limiter.windows) == 1
