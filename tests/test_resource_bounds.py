import gc
import asyncio
import threading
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


@pytest.mark.parametrize("service", ["messaging", "retention"])
async def test_worker_heartbeats_do_not_block_the_event_loop(monkeypatch, service):
    from backend import coordination, messaging, retention

    loop = asyncio.get_running_loop()
    observed = asyncio.Event()
    heartbeat_threads = []

    def heartbeat(*args, **kwargs):
        heartbeat_threads.append(threading.get_ident())
        loop.call_soon_threadsafe(observed.set)

    async def inbound(*args, **kwargs):
        return {"processed": 0}

    async def outbound(*args, **kwargs):
        return {"dispatched": 0}

    monkeypatch.setattr(coordination, "record_heartbeat", heartbeat)
    monkeypatch.setattr(messaging, "record_heartbeat", heartbeat)
    monkeypatch.setattr(messaging, "process_pending_inbound", inbound)
    monkeypatch.setattr(messaging, "dispatch_outbound_batch", outbound)
    monkeypatch.setattr(retention, "run_retention_all_tenants", lambda *a, **k: {})
    worker = messaging._outbound_loop if service == "messaging" else retention._retention_loop
    task = asyncio.create_task(worker(interval_seconds=0.01))
    try:
        await asyncio.wait_for(observed.wait(), timeout=2)
        assert heartbeat_threads and all(t != threading.get_ident() for t in heartbeat_threads)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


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
