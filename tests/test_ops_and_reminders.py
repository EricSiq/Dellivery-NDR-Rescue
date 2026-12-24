from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import eval_api, ops, reminders
from backend.config import get_settings
from backend.main import app
from backend.store import Base, Conversation


@pytest.fixture
def database(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'ops.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(ops, "Session", sessions)
    monkeypatch.setattr(eval_api, "Session", sessions)
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_tms_key", "demo-key")
    monkeypatch.setattr(settings, "ops_username", "demo")
    monkeypatch.setattr(settings, "ops_password", "password")
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    with sessions.begin() as session:
        for cid, key in (("mine", "demo-key"), ("other", "other-key")):
            session.add(Conversation(id=cid, awb=cid, ndr_id=cid, tenant_id=eval_api.tenant_id(key),
                                     credential=eval_api.cipher().encrypt(key.encode()).decode(),
                                     created_at=datetime.now(timezone.utc) - timedelta(minutes=16)))
    yield sessions
    engine.dispose()


async def test_ops_tenant_and_policy(database):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/ops/conversations")).status_code == 401
        client.auth = ("demo", "password")
        rows = (await client.get("/api/ops/conversations")).json()
        assert [row["id"] for row in rows] == ["mine"]
        assert (await client.post("/api/ops/conversations/other/takeover")).status_code == 404
        assert (await client.post("/api/ops/conversations/mine/takeover")).status_code == 200
        assert (await client.post("/api/ops/conversations/mine/reply", json={"text": "Hello"})).status_code == 200
        assert (await client.post("/api/ops/conversations/mine/reply", json={"text": "Free delivery discount"})).status_code == 422
        assert (await client.post("/api/ops/conversations/mine/handback")).status_code == 200
        result = await client.put("/api/ops/brands/Wakefit", json={"tone": "formal", "allowed_actions": ["reattempt"]})
        assert result.json()["allowed_actions"] == ["reattempt"]


def test_reminder_then_handoff_once(database):
    now = datetime.now(timezone.utc)
    tenant = eval_api.tenant_id("demo-key")
    assert reminders.advance(now, tenant, sessions=database) == {"reminded": 1, "handed_off": 0}
    assert reminders.advance(now, tenant, sessions=database) == {"reminded": 0, "handed_off": 0}
    assert reminders.advance(now + timedelta(minutes=15), tenant, sessions=database) == {"reminded": 0, "handed_off": 1}
    with database() as session:
        assert session.get(Conversation, "mine").state == "HUMAN_TAKEOVER"
        assert session.get(Conversation, "other").reminder_sent is False
