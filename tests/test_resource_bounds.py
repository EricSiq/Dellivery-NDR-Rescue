import gc
from types import SimpleNamespace

import httpx
import pytest

from backend import tms
from backend.locks import LockPool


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
