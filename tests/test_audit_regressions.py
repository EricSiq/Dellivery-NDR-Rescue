
import httpx
import pytest
from datetime import datetime
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import eval_api, recovery
from backend.rules import classify
from backend.store import Base, Conversation, Outbox
from backend.tms import TMSClient, RateLimiter
from evals.public_helpers import unused_ndr_awbs
from evals import public_helpers


def test_tamil_fake_attempt():
    assert classify("ரைடர் வரவில்லை").intent == "fake_attempt_claim"


def test_relative_day_phrases_grounded():
    assert classify("deliver in 2 days morning").entities == {"day_offset": 2, "slot": "morning"}
    assert classify("deliver in three days evening").entities == {"day_offset": 3, "slot": "evening"}


def test_recovery_repairs_legacy_success(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'audit.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(recovery, "Session", sessions)
    monkeypatch.setattr(recovery, "schedule", lambda *args: None)
    monkeypatch.setattr(recovery, "active", False)
    with sessions.begin() as session:
        session.add(Conversation(id="c", tenant_id="t", awb="a", ndr_id="n", credential="x",
                                 state="WRITING_TO_TMS", pending={"action": "reattempt"}))
        session.add(Outbox(key="k", conversation_id="c", action="reattempt", payload={}, status="SUCCEEDED"))
    recovery.resume()
    with sessions() as session:
        row = session.get(Conversation, "c")
        assert row.state == "RESOLVED" and row.pending is None
    engine.dispose()


def test_completed_write_persists_state_and_outbox_together(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'atomic.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as session:
        session.add(Conversation(id="c", tenant_id="t", awb="a", ndr_id="n", credential="x",
                                 state="WRITING_TO_TMS", pending={"action": "reattempt"}))
        session.add(Outbox(key="k", conversation_id="c", action="reattempt", payload={}, status="IN_FLIGHT"))
    with sessions() as session:
        item = session.get(Outbox, "k")
        item.status = "SUCCEEDED"
        eval_api.complete_write(session, session.get(Conversation, "c"), item)
    with sessions() as session:
        assert session.get(Outbox, "k").status == "SUCCEEDED"
        assert session.get(Conversation, "c").state == "RESOLVED"
    engine.dispose()


def test_public_selection_skips_used_and_duplicate_awbs():
    class FakeTMS:
        def request(self, method, url, headers):
            assert method == "GET"
            awb = url.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"status": "NDR", "opted_out": awb == "used"},
                                  request=httpx.Request("GET", url))
    assert unused_ndr_awbs(FakeTMS(), "https://test", {},
                           [{"awb": "used"}, {"awb": "a"}, {"awb": "a"}, {"awb": "b"}], 2) == ["a", "b"]
    with pytest.raises(ValueError, match="Insufficient"):
        unused_ndr_awbs(FakeTMS(), "https://test", {}, [], 4)


def test_saturday_delivery_phrase_is_understood(monkeypatch):
    class Saturday(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 19, 12, tzinfo=tz)
    monkeypatch.setattr(public_helpers, "datetime", Saturday)
    _, offset, phrase = public_helpers.delivery_day()
    assert offset == 2
    assert classify("Deliver " + phrase + " morning").entities["day_offset"] == 2


def test_complete_write_observes_concurrent_stop(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'stop.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions.begin() as session:
        session.add(Conversation(id="c", tenant_id="t", awb="a", ndr_id="n", credential="x",
                                 state="WRITING_TO_TMS"))
        session.add(Outbox(key="k", conversation_id="c", action="reattempt", payload={}, status="IN_FLIGHT"))
    with sessions() as writer:
        row = writer.get(Conversation, "c")
        item = writer.get(Outbox, "k")
        with sessions.begin() as stop:
            stopped = stop.get(Conversation, "c")
            stopped.suppressed = True
            stopped.state = "OPTED_OUT"
        item.status = "SUCCEEDED"
        eval_api.complete_write(writer, row, item)
    with sessions() as session:
        assert session.get(Conversation, "c").state == "OPTED_OUT"
        assert session.get(Outbox, "k").status == "SUCCEEDED"
    engine.dispose()


async def test_real_tms_client_serializes_authorization_and_write():
    captured = []
    def handle(request):
        captured.append(request)
        return httpx.Response(200, json={"ok": True})
    client = TMSClient("https://tms.test", "sandbox-key", RateLimiter(limit=100),
                       transport=httpx.MockTransport(handle))
    try:
        await client.write("AWB1", "address_update", {"pincode": "411021"}, "operation-key")
    finally:
        await client.close()
    assert captured[0].headers["authorization"] == "Bearer sandbox-key"
    assert captured[0].headers["idempotency-key"] == "operation-key"
    assert captured[0].url.path == "/v1/shipments/AWB1/address"
    assert captured[0].read() == b'{"pincode":"411021"}'


async def test_security_headers_cache_control_and_cors_delete():
    from backend.config import get_settings
    from backend.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        ui = await client.get("/ui/")
        assert ui.status_code == 200
        assert ui.headers["x-content-type-options"] == "nosniff"
        assert ui.headers["x-frame-options"] == "DENY"
        assert ui.headers["referrer-policy"] == "no-referrer"
        assert "default-src 'self'" in ui.headers["content-security-policy"]
        assert ui.headers["cache-control"] == "no-cache"

        ops_res = await client.get("/api/ops/metrics")
        assert ops_res.headers["cache-control"] == "no-store"

        preflight = await client.options(
            "/api/ops/conversations/abc/memory",
            headers={
                "Origin": get_settings().frontend_origin,
                "Access-Control-Request-Method": "DELETE",
            },
        )
        assert preflight.status_code == 200
        assert "DELETE" in preflight.headers.get("access-control-allow-methods", "")


async def test_brand_allowed_languages_and_prepaid_payment_link(monkeypatch):
    from cryptography.fernet import Fernet
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from backend import eval_api, ops
    from backend.config import get_settings
    from backend.demo_tms import demo_mock
    from backend.main import app
    from backend.store import Base, Conversation
    from backend.tms import RateLimiter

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
    demo_mock().shipments["DEMO0001"]["customer"]["preferred_language"] = "ta"
    brand = demo_mock().shipments["DEMO0001"]["brand"]

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(eval_api, "Session", sessions)
    monkeypatch.setattr(ops, "Session", sessions)
    monkeypatch.setattr(eval_api, "limiter", RateLimiter(limit=1000))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        auth = ("demo", "test-only")
        bad = await client.put(f"/api/ops/brands/{brand}", auth=auth,
                               json={"tone": "neutral", "allowed_actions": ["reattempt", "prepaid"], "allowed_languages": []})
        assert bad.status_code == 422

        ok = await client.put(f"/api/ops/brands/{brand}", auth=auth,
                              json={"tone": "neutral", "allowed_actions": ["reattempt", "prepaid"], "allowed_languages": ["en", "hi"]})
        assert ok.status_code == 200
        assert ok.json()["allowed_languages"] == ["en", "hi"]

        start = await client.post("/api/eval/conversations", json={"awb": "DEMO0001", "tms_api_key": "local-demo"})
        cid = start.json()["conversation_id"]
        # Tamil is disallowed for this brand, so opening falls back to English.
        assert "delivery" in start.json()["messages"][0]["text"].lower()

        await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "switch to prepaid"})
        confirm = await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
        reply = confirm.json()["messages"][0]["text"]
        assert "https://pay.example.test/" in reply
        with sessions() as session:
            last_turn = session.get(Conversation, cid).events[-1]
            assert "https://pay.example.test/" not in last_turn["reply"]


def test_reminders_cover_collecting_and_confirmation_idle_clock():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from backend import reminders
    from backend.store import Base, Conversation

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    start = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
    recent_turn = start + timedelta(minutes=12)
    with sessions.begin() as session:
        session.add(Conversation(
            id="c1", awb="A1", ndr_id="N1", credential="enc", tenant_id="t1",
            state="AWAITING_CONFIRMATION", created_at=start,
            events=[{"type": "turn", "language": "en", "at": recent_turn.isoformat()}],
        ))
    # 15m from created_at, but only 3m since the last turn -> no reminder yet.
    assert reminders.advance(start + timedelta(minutes=15), "t1", sessions=sessions) == {"reminded": 0, "handed_off": 0}
    # 15m after the last turn -> reminded.
    assert reminders.advance(recent_turn + timedelta(minutes=15), "t1", sessions=sessions) == {"reminded": 1, "handed_off": 0}
    # 30m after the last turn -> handed off to HUMAN_TAKEOVER.
    assert reminders.advance(recent_turn + timedelta(minutes=30), "t1", sessions=sessions) == {"reminded": 0, "handed_off": 1}
    with sessions() as session:
        assert session.get(Conversation, "c1").state == "HUMAN_TAKEOVER"
