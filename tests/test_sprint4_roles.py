import asyncio

import pytest

from backend import config, main, worker


@pytest.mark.asyncio
async def test_split_roles_require_database_coordination(monkeypatch):
    monkeypatch.setattr(main, "settings", config.Settings(process_role="web", coordinator_mode="local"))
    with pytest.raises(RuntimeError, match="COORDINATOR_MODE"):
        async with main.lifespan(None):
            pass
    monkeypatch.setattr(main, "settings", config.Settings(process_role="worker", coordinator_mode="database",
                                                           require_postgres=False))
    with pytest.raises(RuntimeError, match="REQUIRE_POSTGRES"):
        async with main.lifespan(None):
            pass


def test_production_rejects_fake_outbound():
    settings = config.Settings(auth_mode="production", outbound_messaging_enabled=True)
    with pytest.raises(RuntimeError, match="live channel adapter"):
        main.validate_hosted_configuration(settings)


def test_pilot_allowlist(monkeypatch):
    from backend import messaging
    settings = config.Settings(pilot_tenant_allowlist="tenant-a, tenant-b")
    monkeypatch.setattr(messaging, "get_settings", lambda: settings)
    assert messaging.tenant_in_pilot("tenant-a")
    assert not messaging.tenant_in_pilot("tenant-c")


@pytest.mark.asyncio
async def test_worker_sweep_runs_recovery_and_stops(monkeypatch):
    from backend import reminders, recovery
    calls = []
    completed = asyncio.Event()
    loop = asyncio.get_running_loop()

    def advance():
        calls.append("reminders")

    async def recover():
        calls.append("recovery")
        loop.call_soon(completed.set)

    monkeypatch.setattr(reminders, "advance", advance)
    monkeypatch.setattr(recovery, "recover_pending", recover)
    worker.start_sweep()
    await asyncio.wait_for(completed.wait(), 3)
    await worker.stop_sweep()
    assert calls == ["reminders", "recovery"]
