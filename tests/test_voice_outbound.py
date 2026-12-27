from datetime import datetime, timedelta, timezone
import os
import threading

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend import agent, reminders, voice
from backend.config import Settings, get_settings
from backend.store import Base, Conversation, OutboundMessage


def _make_sessions():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def _seed(
    sessions,
    *,
    cid="c1",
    tenant="t1",
    state="HUMAN_TAKEOVER",
    suppressed=False,
    reminder_sent=True,
    lang="en",
    with_silence_handoff=True,
    recent_reply=False,
    created_minutes_ago=45,
):
    now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)  # 11:30 IST (daytime)
    events = [{"type": "opening", "language": lang, "at": (now - timedelta(minutes=created_minutes_ago - 1)).isoformat()}]
    if with_silence_handoff:
        events.append({"type": "silence_handoff", "at": (now - timedelta(minutes=1)).isoformat()})
    if recent_reply:
        events.append({"type": "turn", "language": lang, "at": (now - timedelta(minutes=1)).isoformat()})
    with sessions.begin() as session:
        session.add(Conversation(
            id=cid, awb=f"AWB-{cid}", ndr_id=f"NDR-{cid}", credential="enc",
            tenant_id=tenant, brand="TestBrand", state=state,
            suppressed=suppressed, reminder_sent=reminder_sent,
            created_at=now - timedelta(minutes=created_minutes_ago),
            events=events,
        ))
    return now


def test_voice_scripts_are_safe_and_cover_all_four_languages():
    assert set(voice.VOICE_SCRIPTS) == {"en", "hinglish", "hi", "ta"}
    for script in voice.VOICE_SCRIPTS.values():
        assert agent.safe_reply(script) is True
        assert "STOP" in script


def test_voice_startup_validation_rules():
    voice.validate_voice_configuration(Settings(outbound_voice_enabled=False, voice_provider="sarvam"))
    with pytest.raises(RuntimeError, match="Unsupported VOICE_PROVIDER"):
        voice.validate_voice_configuration(Settings(outbound_voice_enabled=True, voice_provider="sarvam"))
    with pytest.raises(RuntimeError, match="https://"):
        voice.validate_voice_configuration(Settings(
            outbound_voice_enabled=True, voice_provider="webhook",
            voice_webhook_url="http://insecure.example/voice", voice_webhook_secret="sec",
        ))
    voice.validate_voice_configuration(Settings(
        outbound_voice_enabled=True, voice_provider="webhook",
        voice_webhook_url="https://carrier.example/voice", voice_webhook_secret="sec",
    ))
    with pytest.raises(RuntimeError, match="Production outbound voice"):
        voice.validate_voice_configuration(
            Settings(outbound_voice_enabled=True, voice_provider="local_fake", auth_mode="production")
        )


def test_voice_strict_non_responder_eligibility(monkeypatch):
    engine, sessions = _make_sessions()
    daytime = _seed(sessions, cid="ok")
    _seed(sessions, cid="stop", suppressed=True)
    _seed(sessions, cid="no_rem", reminder_sent=False)
    _seed(sessions, cid="writing", state="WRITING_TO_TMS")
    _seed(sessions, cid="manual_takeover", with_silence_handoff=False)
    _seed(sessions, cid="replied", recent_reply=True)
    _seed(sessions, cid="too_soon", created_minutes_ago=10)
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)

    assert voice.trigger_voice_followup(sessions, "stop", "t1", now=daytime)["reason"] == "suppressed"
    assert voice.trigger_voice_followup(sessions, "no_rem", "t1", now=daytime)["reason"] == "reminder_not_sent"
    assert voice.trigger_voice_followup(sessions, "writing", "t1", now=daytime)["reason"] == "invalid_state"
    assert voice.trigger_voice_followup(sessions, "manual_takeover", "t1", now=daytime)["reason"] == "not_silence_handoff"
    assert voice.trigger_voice_followup(sessions, "replied", "t1", now=daytime)["reason"] == "not_silence_handoff"
    assert voice.trigger_voice_followup(sessions, "too_soon", "t1", now=daytime)["reason"] == "recent_customer_activity"

    midnight_ist = datetime(2026, 12, 24, 18, 30, tzinfo=timezone.utc)
    assert voice.trigger_voice_followup(sessions, "ok", "t1", now=midnight_ist)["reason"] == "quiet_hours_ist"
    engine.dispose()


def test_webhook_rejects_empty_200_redirects_and_marks_5xx_unknown(monkeypatch):
    engine, sessions = _make_sessions()
    now = _seed(sessions, cid="e200")
    _seed(sessions, cid="r302")
    _seed(sessions, cid="s503")
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)

    a200 = voice.WebhookVoiceAdapter(
        "https://carrier.example/voice", "sec",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
    )
    res200 = voice.trigger_voice_followup(sessions, "e200", "t1", now=now, adapter=a200,
                                          consent_verified=True, dnd_checked=True)
    assert res200["status"] == "failed" and res200["reason"] == "missing_call_id"

    a302 = voice.WebhookVoiceAdapter(
        "https://carrier.example/voice", "sec",
        transport=httpx.MockTransport(lambda req: httpx.Response(302, headers={"Location": "https://other.example"})),
    )
    res302 = voice.trigger_voice_followup(sessions, "r302", "t1", now=now, adapter=a302,
                                          consent_verified=True, dnd_checked=True)
    assert res302["status"] == "failed" and res302["reason"] == "redirect_302"

    a503 = voice.WebhookVoiceAdapter(
        "https://carrier.example/voice", "sec",
        transport=httpx.MockTransport(lambda req: httpx.Response(503)),
    )
    res503 = voice.trigger_voice_followup(sessions, "s503", "t1", now=now, adapter=a503,
                                          consent_verified=True, dnd_checked=True)
    assert res503["status"] == "unknown"
    # Uncertain acceptance must require review, never blind redial.
    again = voice.trigger_voice_followup(sessions, "s503", "t1", now=now, adapter=a503,
                                         consent_verified=True, dnd_checked=True)
    assert again["status"] == "needs_review"
    engine.dispose()


def test_failed_call_is_retryable_and_accepted_is_idempotent(monkeypatch):
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429)
        return httpx.Response(202, json={"call_id": "carrier-ok-1"})

    engine, sessions = _make_sessions()
    now = _seed(sessions, cid="retry1")
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)
    adapter = voice.WebhookVoiceAdapter("https://carrier.example/voice", "sec",
                                        transport=httpx.MockTransport(handler))

    first = voice.trigger_voice_followup(sessions, "retry1", "t1", now=now, adapter=adapter,
                                         consent_verified=True, dnd_checked=True)
    assert first["status"] == "failed" and first["reason"] == "http_429"

    second = voice.trigger_voice_followup(sessions, "retry1", "t1", now=now, adapter=adapter,
                                          consent_verified=True, dnd_checked=True)
    assert second["status"] == "accepted" and second["provider_call_id"] == "carrier-ok-1"

    third = voice.trigger_voice_followup(sessions, "retry1", "t1", now=now, adapter=adapter,
                                         consent_verified=True, dnd_checked=True)
    assert third["status"] == "already_placed" and calls["n"] == 2
    engine.dispose()


def test_reminders_create_durable_queue_and_resume_after_quiet_hours(monkeypatch):
    engine, sessions = _make_sessions()
    daytime = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)  # 11:30 IST
    night = datetime(2026, 12, 24, 17, 30, tzinfo=timezone.utc)  # 23:00 IST
    with sessions.begin() as session:
        session.add(Conversation(
            id="r1", awb="A1", ndr_id="N1", credential="enc", tenant_id="t",
            state="AWAITING_CUSTOMER", reminder_sent=True,
            created_at=daytime - timedelta(minutes=35), events=[],
        ))
        session.add(Conversation(
            id="r2", awb="A2", ndr_id="N2", credential="enc", tenant_id="t",
            state="AWAITING_CUSTOMER", reminder_sent=True,
            created_at=night - timedelta(minutes=35), events=[],
        ))
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)

    reminders.advance(now=daytime, tenant="t", identifier="r1", sessions=sessions)
    reminders.advance(now=night, tenant="t", identifier="r2", sessions=sessions)
    with sessions() as session:
        j1 = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == "voice:r1")).first()
        j2 = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == "voice:r2")).first()
        assert j1 is not None and j1.status == "QUEUED" and j1.channel == "voice"
        assert j2 is not None and j2.status == "QUEUED"
        # Next open IST calling window after 23:00 IST is 08:00 IST next day (02:30 UTC).
        next_due = j2.next_attempt_at.replace(tzinfo=timezone.utc) if j2.next_attempt_at.tzinfo is None else j2.next_attempt_at
        assert next_due == datetime(2026, 12, 25, 2, 30, tzinfo=timezone.utc)

    # Triggering queued daytime job must ACTUALLY dispatch (never return already_placed).
    res = voice.trigger_voice_followup(sessions, "r1", "t", now=daytime)
    assert res["status"] == "simulated"

    # Quiet-hours job is skipped during night, then automatically dispatched at 08:05 IST.
    assert voice.dispatch_due_voice_calls(sessions, tenant_id="t", now=night)["processed"] == 0
    morning = datetime(2026, 12, 25, 2, 35, tzinfo=timezone.utc)
    after = voice.dispatch_due_voice_calls(sessions, tenant_id="t", now=morning)
    assert after["processed"] == 1 and after["outcomes"]["simulated"] == 1
    engine.dispose()


def test_stop_race_blocks_dispatch_on_postgres(monkeypatch):
    pg_url = os.getenv("TEST_POSTGRES_URL")
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not set")
    engine = create_engine(pg_url)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    cid = "pg-voice-stop-race"
    now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    with sessions.begin() as session:
        old = session.get(Conversation, cid)
        if old:
            session.delete(old)
        old_msg = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == f"voice:{cid}")).first()
        if old_msg:
            session.delete(old_msg)
    with sessions.begin() as session:
        session.add(Conversation(
            id=cid, awb="PG-VOICE-RACE-AWB", ndr_id="N-RACE", credential="enc",
            tenant_id="t-race", brand="Test", state="HUMAN_TAKEOVER",
            suppressed=False, reminder_sent=True,
            created_at=now - timedelta(minutes=45),
            events=[{"type": "opening", "language": "en", "at": (now - timedelta(minutes=44)).isoformat()},
                    {"type": "silence_handoff", "at": (now - timedelta(minutes=1)).isoformat()}],
        ))
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)
    dispatched = []

    class CountingAdapter:
        name = "local_fake"

        def place_call(self, **kwargs):
            dispatched.append(kwargs)
            return voice.VoiceCallResult(status="simulated", provider="local_fake", provider_call_id="sim:1")

    def mark_stop():
        with sessions.begin() as s:
            row = s.get(Conversation, cid)
            row.suppressed = True
            row.state = "OPTED_OUT"

    def run_voice():
        voice.trigger_voice_followup(sessions, cid, "t-race", now=now, adapter=CountingAdapter())

    t1 = threading.Thread(target=mark_stop)
    t2 = threading.Thread(target=run_voice)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    with sessions() as session:
        row = session.get(Conversation, cid)
        assert row.suppressed is True
        if dispatched:
            # Only allowed if voice completed before STOP took the lock.
            assert any(e.get("type") == "voice_call_simulated" for e in row.events)
        else:
            assert not any(e.get("type") == "voice_call_simulated" for e in row.events)
    with sessions.begin() as session:
        old_msg = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == f"voice:{cid}")).first()
        if old_msg:
            session.delete(old_msg)
        row = session.get(Conversation, cid)
        if row:
            session.delete(row)
    engine.dispose()
