import httpx
from datetime import date
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import eval_api, ops
from backend.config import get_settings
from backend.demo_tms import demo_mock
from backend.clock import reference_date
from backend.main import app
from backend.store import Base


async def test_local_console_workflow(monkeypatch):
    settings = get_settings()
    values = {"enable_eval_hooks": True, "demo_local_tms": True, "demo_tms_key": "local-demo",
              "ops_username": "demo", "ops_password": "password", "encryption_key": Fernet.generate_key().decode(),
              "gemini_api_key": "", "groq_api_key": ""}
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)
    demo_mock.cache_clear()
    date_token = reference_date.set(date(2026, 12, 21))
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(eval_api, "Session", sessions)
    monkeypatch.setattr(ops, "Session", sessions)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     auth=("demo", "password")) as client:
            assert (await client.get("/ui/")).status_code == 200
            assert (await client.get("/health/live")).json()["status"] == "ok"
            assert (await client.post("/api/ops/sync")).json()["state"] == "running"
            await ops.sync_task
            queue = (await client.get("/api/ops/conversations?state=QUEUED")).json()
            assert len(queue) == 20
            start = await client.post("/api/ops/simulator/start", json={"awb": "DEMO0001"})
            cid = start.json()["conversation_id"]
            assert cid in {row["id"] for row in queue}
            path = f"/api/ops/simulator/{cid}/messages"
            reply = await client.post(path, json={"text": "Deliver today morning"})
            assert "outbox" in reply.json()["inspector"]
            confirm = await client.post(path, json={"text": "Yes, correct"})
            assert confirm.status_code == 200
            assert confirm.json()["inspector"]["outbox"][0]["status"] == "SUCCEEDED"
            metrics = (await client.get("/api/ops/metrics")).json()
            assert metrics["scheduled"] == 1
            assert metrics["observed_delivered_rescues"] == 0
            await client.post(path, json={"text": "STOP"})
            demo_mock().shipments["DEMO0001"]["status"] = "DELIVERED"
            await ops.refresh_outcomes()
            metrics = (await client.get("/api/ops/metrics")).json()
            assert metrics["observed_delivered_rescues"] == 1
            assert metrics["observed_scheduled_delivery_rate"] == 1
            assert metrics["first_contact_samples"] >= 1
            await client.post("/api/ops/demo/fault", json={"fault": "wrong_slot"})
            start = await client.post("/api/ops/simulator/start", json={"awb": "DEMO0006"})
            cid = start.json()["conversation_id"]
            path = f"/api/ops/simulator/{cid}/messages"
            await client.post(path, json={"text": "Deliver today morning"})
            result = await client.post(path, json={"text": "Yes, correct"})
            assert result.json()["inspector"]["outbox"][0]["status"] == "NEEDS_REVIEW"
            assert (await client.post(f"/api/ops/conversations/{cid}/verify-correction")).status_code == 409
            assert (await client.post(f"/api/ops/conversations/{cid}/repair-demo")).status_code == 200
            assert (await client.post(f"/api/ops/conversations/{cid}/verify-correction")).json()["state"] == "RESOLVED"
            events = demo_mock().shipments["DEMO0006"]["timeline"]
            assert sum(e["event"] == "REATTEMPT_SCHEDULED" for e in events) == 1
    finally:
        reference_date.reset(date_token)
        demo_mock.cache_clear()
        engine.dispose()
