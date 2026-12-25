"""Regression tests for rare-case and multilingual handling across agent, rules, and API."""
from datetime import date

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import eval_api, ops
from backend.agent import REPLIES, is_confirmation, is_stop, script_language
from backend.clock import fixed_date, reference_date
from backend.config import get_settings
from backend.demo_tms import demo_mock
from backend.main import app
from backend.rules import classify
from backend.store import Base, Conversation
from backend.tms import RateLimiter


def test_weekday_beyond_three_days_does_not_crash():
    with fixed_date(date(2026, 12, 25)):  # Friday
        wed = classify("deliver wednesday morning")
        assert wed.intent == "reattempt"
        assert "day_offset" not in wed.entities
        assert wed.entities["slot"] == "morning"
        thu = classify("deliver thursday evening")
        assert "day_offset" not in thu.entities and thu.entities["slot"] == "evening"
        sat = classify("deliver saturday morning")
        assert sat.entities == {"day_offset": 1, "slot": "morning"}
    with fixed_date(date(2026, 12, 23)):  # Wednesday
        mon = classify("deliver monday morning")
        assert "day_offset" not in mon.entities and mon.entities["slot"] == "morning"


def test_is_stop_avoids_false_positives_and_handles_invisible_and_variants():
    for safe_msg in (
        "Please stop the rider from coming before 5pm, I want delivery at 6pm",
        "Please stop by after 5pm",
        "address: 12 Road, landmark: bus stop",
    ):
        assert not is_stop(safe_msg), safe_msg
    for opt_out in (
        "STOP",
        "STOP please",
        "Please stop!",
        "S\u200bTOP",
        "कृपया बंद कीजिए",
        "message mat bhejo",
        "வேண்டாம் நிறுத்துங்க",
    ):
        assert is_stop(opt_out), opt_out


def test_is_confirmation_handles_invisible_and_polite_variants():
    for text in ("yes\u200b, correct", "haan ji", "जी हाँ"):
        assert is_confirmation(text), text
    assert not is_confirmation("yes, but evening")


def test_parse_address_separates_city_and_strips_multilingual_prefixes():
    eng = classify("address: 12 Road, landmark: Gate, city: Mumbai, pincode: 411021")
    assert eng.entities == {"line1": "12 Road", "landmark": "Gate", "city": "Mumbai", "pincode": "411021"}
    hi = classify("मेरा पता 42 राम नगर, पास शिव मंदिर, पिनकोड 411021")
    assert hi.entities == {"line1": "42 राम नगर", "landmark": "शिव मंदिर", "pincode": "411021"}
    ta = classify("என் முகவரி: 42 கோவில் தெரு, பள்ளி அருகில், 411021")
    assert ta.entities == {"line1": "42 கோவில் தெரு", "landmark": "பள்ளி", "pincode": "411021"}


@pytest.mark.parametrize("text,expected", [
    ("rider ne call nahi kiya", "fake_attempt_claim"),
    ("cancel my order", "rto"),
    ("wapas bhej do", "rto"),
    ("प्रीपेड करना है", "prepaid"),
    ("ஆன்லைன் பேமெண்ட் அனுப்புங்க", "prepaid"),
    ("आज का मैच कौन जीतेगा?", "off_topic"),
    ("இன்றைய கிரிக்கெட் ஸ்கோர் என்ன?", "off_topic"),
])
def test_multilingual_rule_intents(text, expected):
    assert classify(text).intent == expected


def test_script_language_prefers_majority_script():
    assert script_language("मेरा पता राम नगर, near க") == "hi"
    assert script_language("என் முகவரி கோவில் தெரு, क") == "ta"


def test_labeled_invalid_pincode_is_captured_for_rejection():
    eng = classify("Update address: 12 MG Road, landmark: City Mall, city: Pune, pincode: 123")
    assert eng.intent == "address_update"
    assert eng.entities == {"line1": "12 MG Road", "landmark": "City Mall", "city": "Pune", "pincode": "123"}
    assert classify("पता: 12 रोड, पिनकोड: 1234").entities["pincode"] == "1234"
    assert classify("முகவரி: 12 தெரு, பின்கோடு: 12345678").entities["pincode"] == "12345678"


async def test_sunday_rejection_policy_outcome_and_bcp47_locale(monkeypatch):
    settings = get_settings()
    for key, value in {
        "enable_eval_hooks": True,
        "demo_local_tms": True,
        "demo_tms_key": "local-demo",
        "encryption_key": Fernet.generate_key().decode(),
        "gemini_api_key": "",
        "groq_api_key": "",
        "ops_username": "demo",
        "ops_password": "test-only",
    }.items():
        monkeypatch.setattr(settings, key, value)
    demo_mock.cache_clear()
    demo_mock().shipments["DEMO0001"]["customer"]["preferred_language"] = "hi-IN"
    demo_mock().shipments["DEMO0002"]["customer"]["preferred_language"] = "ta-IN"
    token = reference_date.set(date(2026, 12, 25))  # Friday (+2 is Sunday)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(eval_api, "Session", sessions)
    monkeypatch.setattr(ops, "Session", sessions)
    monkeypatch.setattr(eval_api, "limiter", RateLimiter(limit=1000))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            hi_start = await client.post("/api/eval/conversations", json={"awb": "DEMO0001", "tms_api_key": "local-demo"})
            assert script_language(hi_start.json()["messages"][0]["text"]) == "hi"
            ta_start = await client.post("/api/eval/conversations", json={"awb": "DEMO0002", "tms_api_key": "local-demo"})
            assert script_language(ta_start.json()["messages"][0]["text"]) == "ta"

            cid = hi_start.json()["conversation_id"]
            resp = await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Deliver parso morning"})
            assert resp.json()["messages"][0]["text"] == REPLIES["hinglish"]["sunday_unavailable"]
            with sessions() as session:
                events = session.get(Conversation, cid).events
                assert any(e.get("type") == "policy_outcome" and e.get("rule") == "reattempt_window"
                           and e.get("result") == "sunday_unavailable" for e in events)
    finally:
        reference_date.reset(token)
        demo_mock.cache_clear()
        engine.dispose()
