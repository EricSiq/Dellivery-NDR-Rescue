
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
        def get(self, url, headers):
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
