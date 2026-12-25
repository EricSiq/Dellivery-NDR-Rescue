from datetime import date

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import eval_api, ops
from backend.clock import reference_date
from backend.config import get_settings
from backend.demo_tms import demo_mock
from backend.main import app
from backend.store import Base, Conversation, ConversationMemory
from backend.tms import RateLimiter


async def test_details_can_be_supplied_in_separate_turns(monkeypatch):
    settings = get_settings()
    for key, value in {
        "enable_eval_hooks": True, "demo_local_tms": True, "demo_tms_key": "local-demo",
        "encryption_key": Fernet.generate_key().decode(), "gemini_api_key": "", "groq_api_key": "",
        "ops_username": "demo", "ops_password": "test-only",
    }.items():
        monkeypatch.setattr(settings, key, value)
    demo_mock.cache_clear()
    token = reference_date.set(date(2026, 12, 21))
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(eval_api, "Session", sessions)
    monkeypatch.setattr(ops, "Session", sessions)
    monkeypatch.setattr(eval_api, "limiter", RateLimiter(limit=1000))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def start(awb):
                response = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "local-demo"})
                response.raise_for_status()
                return response.json()["conversation_id"]

            async def say(cid, text):
                response = await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
                response.raise_for_status()
                return response.json()["messages"]

            cid = await start("DEMO0001")
            voice = f"/api/ops/simulator/{cid}/voice-eligibility"
            assert (await client.get(voice, auth=("demo", "test-only"))).json()["eligible"]
            await say(cid, "Deliver tomorrow")
            assert not (await client.get(voice, auth=("demo", "test-only"))).json()["eligible"]
            with sessions() as session:
                pending = session.get(Conversation, cid).pending
                assert pending["draft_action"] == "reattempt"
                assert "date" not in pending["draft"]
            assert "confirm" in (await say(cid, "morning"))[0]["text"].lower()
            await say(cid, "Yes, correct")
            assert demo_mock().shipments["DEMO0001"]["next_attempt"]["date"] == "2026-12-22"

            cid = await start("DEMO0002")
            await say(cid, "address: 12 Sample Road")
            await say(cid, "landmark: School")
            assert "pincode" in (await say(cid, "41102"))[0]["text"].lower()
            rejected = await say(cid, "999999")
            assert "pincode" in rejected[0]["text"].lower()
            assert "serviceable" in rejected[0]["text"].lower()
            with sessions() as session:
                pending = session.get(Conversation, cid).pending
                assert eval_api.unseal(pending["draft"]) == {"line1": "12 Sample Road", "landmark": "School"}
            assert "confirm" in (await say(cid, "411021"))[0]["text"].lower()
            await say(cid, "Yes, correct")
            address = demo_mock().shipments["DEMO0002"]["address"]
            assert address == {"line1": "12 Sample Road", "landmark": "School", "city": "Pune", "pincode": "411021"}
            with sessions() as session:
                events = session.get(Conversation, cid).events
                assert {"action_proposed", "customer_confirmation", "write_result"} <= {e["type"] for e in events}
                assert "12 Sample Road" not in str(events)
                assert "411021" not in str(events)
                memory_rows = list(session.scalars(select(ConversationMemory).where(
                    ConversationMemory.conversation_id == cid)))
                assert memory_rows[-1].facts["write_status"] == "SUCCEEDED"
                assert all("Sample Road" not in str(item.facts) and "411021" not in str(item.facts)
                           for item in memory_rows)

            cid = await start("DEMO0003")
            await say(cid, "पता: १२ नमूना रोड, पास: स्कूल, पिनकोड: ४११०२१")
            await say(cid, "हाँ सही है")
            assert demo_mock().shipments["DEMO0003"]["address"]["pincode"] == "411021"
            cid = await start("DEMO0004")
            await say(cid, "முகவரி: ௧௨ மாதிரி சாலை, அருகில்: பள்ளி, பின்கோடு: ௪௧௧௦௨௧")
            await say(cid, "ஆம் சரி")
            assert demo_mock().shipments["DEMO0004"]["address"]["pincode"] == "411021"

            demo_mock().shipments["DEMO0007"]["address"]["city"] = ""
            cid = await start("DEMO0007")
            response = await say(cid, "address: 12 Sample Road, near School, pincode 411021")
            assert "city" in response[0]["text"].lower()
            with sessions() as session:
                pending = session.get(Conversation, cid).pending
                assert eval_api.unseal(pending["draft"]) == {
                    "line1": "12 Sample Road", "landmark": "School", "pincode": "411021"}
            assert "confirm" in (await say(cid, "city: Pune"))[0]["text"].lower()
            await say(cid, "Yes, correct")
            assert demo_mock().shipments["DEMO0007"]["address"]["city"] == "Pune"
    finally:
        reference_date.reset(token)
        demo_mock.cache_clear()
        engine.dispose()
