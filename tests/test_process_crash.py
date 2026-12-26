"""Kill a worker after a simulated remote write, then recover on PostgreSQL."""
import asyncio
from datetime import timedelta
import multiprocessing
import os
import uuid

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from backend import config, coordination, crypto, messaging, migrations, recovery, store
from backend.clock import today_ist
from backend.tms import RateLimiter, TMSClient


def remote_transport(applied, writes, target, hang=False):
    async def handle(request):
        if request.method == "POST":
            with writes.get_lock():
                writes.value += 1
            applied.set()
            if hang:
                await asyncio.sleep(120)
        landed = applied.is_set()
        return httpx.Response(200, json={
            "awb": "SYNTHETIC", "status": "REATTEMPT_SCHEDULED" if landed else "NDR",
            "next_attempt": {"date": target, "slot": "morning"} if landed else None,
            "timeline": [{"event": "REATTEMPT_SCHEDULED", "operation_key": "crash-op"}] if landed else [],
        })
    return httpx.MockTransport(handle)


def interrupted_worker(url, schema, encryption_key, applied, writes, target):
    config.get_settings().encryption_key = encryption_key
    config.get_settings().coordinator_mode = "database"
    engine = create_engine(store.database_url(url), connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(engine, expire_on_commit=False)
    try:
        token = coordination.claim_outbox(sessions, "crash-op", "interrupted", lease_seconds=60)
        def factory(cred):
            return TMSClient("https://mock.invalid", cred, RateLimiter(limit=1000),
                             transport=remote_transport(applied, writes, target, hang=True))
        asyncio.run(recovery.recover_one_fenced("crash-op", "interrupted", token,
                                               sessions=sessions, client_factory=factory))
    finally:
        engine.dispose()


class InterruptedChannel:
    def __init__(self, applied, writes):
        self.applied, self.writes = applied, writes

    async def send(self, **kwargs):
        with self.writes.get_lock():
            self.writes.value += 1
        self.applied.set()
        await asyncio.sleep(120)
        return messaging.SendResult("accepted", provider_message_id="synthetic")


def interrupted_sender(url, schema, encryption_key, applied, writes):
    settings = config.get_settings()
    settings.encryption_key = encryption_key
    settings.outbound_messaging_enabled = True
    settings.quiet_hours_start_ist = settings.quiet_hours_end_ist = 0
    engine = create_engine(store.database_url(url), connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(engine, expire_on_commit=False)
    try:
        asyncio.run(messaging.dispatch_outbound_one(
            sessions, "send", InterruptedChannel(applied, writes), "interrupted"))
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_postgres_process_death_after_remote_write(monkeypatch):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated PostgreSQL test database")
    schema = "test_crash_" + uuid.uuid4().hex
    admin = create_engine(store.database_url(url))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(store.database_url(url), connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(engine, expire_on_commit=False)
    context = multiprocessing.get_context("spawn")
    applied, writes = context.Event(), context.Value("i", 0)
    process = None
    try:
        key = Fernet.generate_key().decode()
        settings = config.Settings(encryption_key=key, coordinator_mode="database")
        monkeypatch.setattr(crypto, "get_settings", lambda: settings)
        monkeypatch.setattr(recovery, "get_settings", lambda: settings)
        migrations.upgrade(engine)
        target = today_ist() + timedelta(days=1)
        if target.weekday() == 6:
            target += timedelta(days=1)
        payload = {"date": target.isoformat(), "slot": "morning", "note": "Customer confirmed reattempt"}
        with sessions.begin() as session:
            session.add(store.Conversation(id="c", tenant_id="t", awb="SYNTHETIC", ndr_id="n",
                credential=crypto.encrypt_text("synthetic"), state="WRITING_TO_TMS", brand="Wakefit", events=[]))
            session.add(store.Outbox(key="crash-op", conversation_id="c", action="reattempt",
                                     payload=crypto.seal(payload), status="PENDING"))
        process = context.Process(target=interrupted_worker, args=(url, schema, key, applied, writes, target.isoformat()))
        process.start()
        assert await asyncio.to_thread(applied.wait, 30), "Worker never reached the simulated write"
        process.terminate()
        await asyncio.to_thread(process.join, 10)
        assert not process.is_alive()
        from datetime import datetime, timezone
        token = coordination.claim_outbox(sessions, "crash-op", "replacement",
            now=datetime.now(timezone.utc) + timedelta(seconds=61))
        assert token == 2
        def factory(cred):
            return TMSClient("https://mock.invalid", cred, RateLimiter(limit=1000),
                             transport=remote_transport(applied, writes, target.isoformat()))
        result = await recovery.recover_one_fenced("crash-op", "replacement", token,
                                                  sessions=sessions, client_factory=factory)
        assert result == "recovered" and writes.value == 1
        with sessions() as session:
            assert session.get(store.Outbox, "crash-op").status == "SUCCEEDED_RECONCILED"
            assert session.get(store.Conversation, "c").state == "RESOLVED"
    finally:
        if process and process.is_alive():
            process.terminate()
            process.join(10)
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.mark.asyncio
async def test_postgres_process_death_during_send_is_not_resent(monkeypatch):
    from datetime import datetime, timezone

    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated PostgreSQL test database")
    schema = "test_send_crash_" + uuid.uuid4().hex
    admin = create_engine(store.database_url(url))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(store.database_url(url), connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(engine, expire_on_commit=False)
    context = multiprocessing.get_context("spawn")
    applied, writes = context.Event(), context.Value("i", 0)
    process = None
    try:
        key = Fernet.generate_key().decode()
        settings = config.Settings(encryption_key=key, outbound_messaging_enabled=True,
                                   quiet_hours_start_ist=0, quiet_hours_end_ist=0)
        monkeypatch.setattr(crypto, "get_settings", lambda: settings)
        monkeypatch.setattr(messaging, "get_settings", lambda: settings)
        migrations.upgrade(engine)
        with sessions.begin() as session:
            session.add(store.Conversation(id="c", tenant_id="t", awb="SYNTHETIC", ndr_id="n",
                credential=crypto.encrypt_text("synthetic"), state="AWAITING_CUSTOMER", events=[]))
            session.add(store.OutboundMessage(id="send", idempotency_key="send-key", tenant_id="t",
                conversation_id="c", channel="local_fake", kind="opening", template_name="ndr_opening",
                payload=crypto.seal({"body": "synthetic"}), status="QUEUED"))
        process = context.Process(target=interrupted_sender, args=(url, schema, key, applied, writes))
        process.start()
        assert await asyncio.to_thread(applied.wait, 30), "Worker never reached the simulated send"
        process.terminate()
        await asyncio.to_thread(process.join, 10)
        assert not process.is_alive()
        result = await messaging.dispatch_outbound_batch(
            sessions, adapter=InterruptedChannel(applied, writes),
            now=datetime.now(timezone.utc) + timedelta(seconds=61))
        assert result["dispatched"] == 0 and writes.value == 1
        with sessions() as session:
            assert session.get(store.OutboundMessage, "send").status == "UNKNOWN_NEEDS_REVIEW"
    finally:
        if process and process.is_alive():
            process.terminate()
            process.join(10)
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
