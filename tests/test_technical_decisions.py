"""Regression tests verifying TechnicalDecisions.md #6, #8, #10, #12, and #14."""
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import agent, config, crypto, eval_api, ops, reminders, store
from backend.coordination import DatabaseRateLimiter, transition_conversation_cas
from backend.mock_tms import MockTMS
from backend.tms import effect_landed


def test_effect_landed_corroborates_timeline():
    payload = {"date": "2026-12-27", "slot": "morning", "note": "Customer confirmed reattempt"}
    shipment_ok = {
        "status": "REATTEMPT_SCHEDULED",
        "next_attempt": {"date": "2026-12-27", "slot": "morning"},
        "timeline": [{"event": "REATTEMPT_SCHEDULED"}],
    }
    assert effect_landed(shipment_ok, "reattempt", payload) is True

    # Missing/empty timeline rejects reconciliation when timeline field is present.
    assert effect_landed({**shipment_ok, "timeline": []}, "reattempt", payload) is False
    assert effect_landed({**shipment_ok, "timeline": [{"event": "ADDRESS_UPDATED"}]}, "reattempt", payload) is False

    # Contradictory date/slot in timeline entry rejects reconciliation.
    assert effect_landed(
        {**shipment_ok, "timeline": [{"event": "REATTEMPT_SCHEDULED", "date": "2026-12-28", "slot": "evening"}]},
        "reattempt",
        payload,
    ) is False
    assert effect_landed(
        {**shipment_ok, "timeline": [{"event": "REATTEMPT_SCHEDULED", "date": "2026-12-27", "slot": "morning"}]},
        "reattempt",
        payload,
    ) is True

    # Other mutation timeline checks.
    assert effect_landed({"status": "RTO_CONFIRMED", "timeline": []}, "rto", {}) is False
    assert effect_landed({"status": "RTO_CONFIRMED", "timeline": [{"event": "RTO_CONFIRMED"}]}, "rto", {}) is True
    assert effect_landed({"opted_out": True, "timeline": []}, "opt_out", {}) is False
    assert effect_landed({"opted_out": True, "timeline": [{"event": "CUSTOMER_OPTED_OUT"}]}, "opt_out", {}) is True


def test_city_conflict_detected_and_clarified():
    entities = {"line1": "12 MG Road", "landmark": "Metro", "city": "Pune", "pincode": "400001"}
    shipment = {"address": {"city": "Pune"}}
    conflicting_pin = {"pincode": "400001", "valid": True, "serviceable": True, "city": "Mumbai"}
    matching_pin = {"pincode": "400001", "valid": True, "serviceable": True, "city": "mumbai"}
    no_city_pin = {"pincode": "411021", "valid": True, "serviceable": True}

    assert agent.has_city_conflict(entities, shipment, conflicting_pin) is True
    with pytest.raises(ValueError, match="City conflict"):
        agent.resolve_address(entities, shipment, conflicting_pin)

    # Fallback shipment city also triggers conflict if pincode service disagrees.
    no_cust_city = {"line1": "12 MG Road", "landmark": "Metro", "pincode": "400001"}
    assert agent.has_city_conflict(no_cust_city, shipment, conflicting_pin) is True

    # Matching city (case-insensitive) and pincode without city both pass.
    assert agent.has_city_conflict({**entities, "city": "Mumbai"}, shipment, matching_pin) is False
    assert agent.resolve_address({**entities, "city": "Mumbai"}, shipment, matching_pin)["city"] == "Mumbai"
    assert agent.resolve_address({**entities, "pincode": "411021"}, shipment, no_city_pin)["city"] == "Pune"


def test_get_limiter_returns_database_limiter_in_database_mode(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'lim.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(eval_api, "Session", sessions)
    monkeypatch.setattr(eval_api, "_db_limiter", None)
    monkeypatch.setattr(eval_api, "get_settings", lambda: config.Settings(coordinator_mode="database"))
    try:
        assert isinstance(eval_api.get_limiter(), DatabaseRateLimiter)
    finally:
        eval_api._db_limiter = None
        engine.dispose()


def test_cas_version_enforced_on_takeover_and_reminders(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'cas.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()
    settings = config.Settings(encryption_key=key, demo_tms_key="demo-k", outbound_messaging_enabled=False)
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(store, "Session", sessions)
    monkeypatch.setattr(ops, "Session", sessions)
    monkeypatch.setattr(ops, "get_settings", lambda: settings)
    monkeypatch.setattr(reminders, "get_settings", lambda: settings)
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    store.initialize()
    try:
        tenant = eval_api.tenant_id("demo-k")
        old = datetime.now(timezone.utc) - timedelta(minutes=20)
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c1", awb="AWB1", ndr_id="N1", tenant_id=tenant,
                credential=crypto.encrypt_text("demo-k"),
                state="AWAITING_CUSTOMER", version=0, created_at=old, events=[],
            ))
        # Reminder advances version atomically and runs once.
        assert reminders.advance(tenant=tenant, sessions=sessions) == {"reminded": 1, "handed_off": 0}
        assert reminders.advance(tenant=tenant, sessions=sessions) == {"reminded": 0, "handed_off": 0}
        with sessions() as session:
            conv = session.get(store.Conversation, "c1")
            assert conv.version == 1
            assert conv.reminder_sent is True
            # Outbound messaging disabled -> nothing enqueued.
            from sqlalchemy import select
            assert list(session.scalars(select(store.OutboundMessage))) == []

        # Takeover increments version again; stale version CAS fails.
        assert ops.take_over_locked("c1", tenant=tenant, actor_id="op1") == {"state": "HUMAN_TAKEOVER"}
        with sessions.begin() as session:
            conv = session.get(store.Conversation, "c1")
            assert conv.version == 2
            assert transition_conversation_cas(session, "c1", 1, state="RESOLVED") is False
    finally:
        engine.dispose()


def test_reminders_enqueue_outbound_only_when_enabled(tmp_path, monkeypatch):
    from sqlalchemy import select
    from backend import messaging

    engine = create_engine(f"sqlite:///{tmp_path / 'rem.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()
    settings = config.Settings(encryption_key=key, outbound_messaging_enabled=True)
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(store, "Session", sessions)
    monkeypatch.setattr(reminders, "get_settings", lambda: settings)
    monkeypatch.setattr(messaging, "get_settings", lambda: settings)
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    store.initialize()
    try:
        old = datetime.now(timezone.utc) - timedelta(minutes=20)
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c1", awb="AWB1", ndr_id="N1", tenant_id="t1",
                credential=crypto.encrypt_text("k"),
                state="AWAITING_CUSTOMER", version=0, created_at=old, events=[],
            ))
        assert reminders.advance(tenant="t1", sessions=sessions) == {"reminded": 1, "handed_off": 0}
        with sessions() as session:
            msgs = list(session.scalars(select(store.OutboundMessage)))
            assert len(msgs) == 1
            assert msgs[0].template_name == "ndr_reminder"
            assert msgs[0].status == "QUEUED"
    finally:
        engine.dispose()


async def test_eval_city_conflict_reply_and_policy_event(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'city.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()
    settings = config.Settings(
        encryption_key=key, enable_eval_hooks=True, demo_local_tms=False,
        gemini_api_key="", groq_api_key="",
    )
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(store, "Session", sessions)
    monkeypatch.setattr(eval_api, "Session", sessions)
    monkeypatch.setattr(eval_api, "get_settings", lambda: settings)
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    store.initialize()

    class ConflictMock(MockTMS):
        async def handle(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/pincodes/400001":
                return httpx.Response(200, json={"pincode": "400001", "valid": True, "serviceable": True, "city": "Mumbai"})
            return await super().handle(request)

    mock = ConflictMock({
        "AWB1": {
            "awb": "AWB1", "ndr_id": "NDR1", "reason_code": "ADDRESS_ISSUE", "brand": "Wakefit",
            "customer": {"preferred_language": "en"}, "status": "NDR", "payment_mode": "COD",
            "opted_out": False, "next_attempt": None,
            "address": {"line1": "10 Road", "landmark": "Gate", "city": "Pune", "pincode": "411021"},
            "timeline": [],
        }
    })
    orig_init = eval_api.TMSClient.__init__
    monkeypatch.setattr(
        eval_api.TMSClient, "__init__",
        lambda self, base_url, k, lim, transport=None: orig_init(self, base_url, k, lim, transport=mock.transport()),
    )
    try:
        started = await eval_api.start(eval_api.StartRequest(awb="AWB1", tms_api_key="test-key"))
        cid = started["conversation_id"]
        resp = await eval_api.message(
            cid, eval_api.MessageRequest(text="Update address: 12 MG Road, landmark: Metro, pincode: 400001")
        )
        assert resp["messages"][0]["text"] == agent.REPLIES["en"]["city_conflict"]
        with sessions() as session:
            conv = session.get(store.Conversation, cid)
            assert conv.state == "COLLECTING_DETAILS"
            assert any(e.get("rule") == "city_conflict" and e.get("result") == "conflict" for e in conv.events)
    finally:
        engine.dispose()
