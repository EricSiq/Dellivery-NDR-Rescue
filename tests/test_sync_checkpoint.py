import httpx
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend import eval_api, ops
from backend.config import get_settings
from backend.store import Base, Conversation, SyncCheckpoint


async def test_sync_resumes_after_failed_page(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_tms_key", "demo-key")
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(ops, "Session", sessions)
    calls = []

    class Client:
        def __init__(self, *args):
            pass

        async def request(self, method, path, params):
            page = params["page"]
            calls.append(page)
            if calls == [1, 2]:
                raise httpx.ReadTimeout("injected")
            return {"data": [{"awb": f"A{page}", "ndr_id": f"N{page}", "reason_code": "ADDRESS_ISSUE"}],
                    "next_page": 2 if page == 1 else None}

        async def close(self):
            pass

    monkeypatch.setattr(ops, "TMSClient", Client)
    await ops.sync_ndrs()
    await ops.sync_ndrs()
    assert calls == [1, 2, 2]
    with sessions() as session:
        checkpoint = session.get(SyncCheckpoint, eval_api.tenant_id("demo-key"))
        assert checkpoint.state == "complete"
        assert checkpoint.processed == 2
        assert len(list(session.scalars(select(Conversation)))) == 2
    engine.dispose()
