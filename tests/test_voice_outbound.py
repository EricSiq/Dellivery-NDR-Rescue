from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import agent, reminders, voice
from backend.config import Settings, get_settings
from backend.store import Base, Conversation


def _make_sessions():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def _seed(sessions, *, cid="c1", tenant="t1", state="HUMAN_TAKEOVER", suppressed=False, reminder_sent=True, lang="en"):
    now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)  # 11:30 IST (daytime)
    with sessions.begin() as session:
        session.add(Conversation(
            id=cid, awb=f"AWB-{cid}", ndr_id=f"NDR-{cid}", credential="enc",
            tenant_id=tenant, brand="TestBrand", state=state,
            suppressed=suppressed, reminder_sent=reminder_sent,
            created_at=now - timedelta(minutes=45),
            events=[{"type": "opening", "language": lang, "at": (now - timedelta(minutes=44)).isoformat()}],
        ))
    return now


def test_voice_scripts_are_safe_and_cover_all_four_languages():
    assert set(voice.VOICE_SCRIPTS) == {"en", "hinglish", "hi", "ta"}
    for script in voice.VOICE_SCRIPTS.values():
        assert agent.safe_reply(script) is True
        assert "STOP" in script


def test_voice_startup_validation_rejects_unimplemented_live_provider():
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


def test_webhook_voice_adapter_requires_consent_and_dnd_and_signs_request(monkeypatch):
    import httpx
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["sig"] = request.headers.get("X-Voice-Signature", "")
        captured["key"] = request.headers.get("Idempotency-Key", "")
        return httpx.Response(200, json={"call_id": "carrier-123"})

    engine, sessions = _make_sessions()
    now = _seed(sessions, cid="w1", tenant="t1", lang="en", reminder_sent=True)
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)
    adapter = voice.WebhookVoiceAdapter(
        "https://carrier.example/voice", "test-secret", transport=httpx.MockTransport(handler)
    )

    blocked = voice.trigger_voice_followup(sessions, "w1", "t1", now=now, adapter=adapter)
    assert blocked["status"] == "blocked"
    assert blocked["reason"] == "consent_or_dnd_unverified"
    assert not captured

    queued = voice.trigger_voice_followup(
        sessions, "w1", "t1", now=now, adapter=adapter, consent_verified=True, dnd_checked=True
    )
    assert queued["status"] == "queued"
    assert queued["provider_call_id"] == "carrier-123"
    assert queued["simulated"] is False
    assert captured["sig"].startswith("sha256=")
    assert captured["key"] == "voice:w1"
    dup = voice.trigger_voice_followup(
        sessions, "w1", "t1", now=now, adapter=adapter, consent_verified=True, dnd_checked=True
    )
    assert dup["status"] == "already_placed"
    engine.dispose()


def test_voice_disabled_by_default_blocks_call(monkeypatch):
    engine, sessions = _make_sessions()
    now = _seed(sessions)
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", False)
    result = voice.trigger_voice_followup(sessions, "c1", "t1", now=now)
    assert result["status"] == "blocked"
    assert result["reason"] == "outbound_voice_disabled"
    engine.dispose()


def test_voice_gates_stop_quiet_hours_reminder_and_terminal(monkeypatch):
    engine, sessions = _make_sessions()
    daytime = _seed(sessions, cid="ok", reminder_sent=True)
    _seed(sessions, cid="stop", suppressed=True, reminder_sent=True)
    _seed(sessions, cid="no_rem", reminder_sent=False)
    _seed(sessions, cid="done", state="RESOLVED", reminder_sent=True)
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)

    assert voice.trigger_voice_followup(sessions, "stop", "t1", now=daytime)["reason"] == "suppressed"
    assert voice.trigger_voice_followup(sessions, "no_rem", "t1", now=daytime)["reason"] == "reminder_not_sent"
    assert voice.trigger_voice_followup(sessions, "done", "t1", now=daytime)["reason"] == "terminal_state"

    midnight_ist = datetime(2026, 12, 24, 18, 30, tzinfo=timezone.utc)  # 00:00 IST
    assert voice.trigger_voice_followup(sessions, "ok", "t1", now=midnight_ist)["reason"] == "quiet_hours_ist"
    engine.dispose()


def test_voice_simulates_once_idempotently_and_preserves_tenant_isolation(monkeypatch):
    engine, sessions = _make_sessions()
    now = _seed(sessions, cid="c1", tenant="t1", lang="hi", reminder_sent=True)
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)

    with pytest.raises(LookupError):
        voice.trigger_voice_followup(sessions, "c1", "other-tenant", now=now)

    first = voice.trigger_voice_followup(sessions, "c1", "t1", now=now)
    assert first["status"] == "simulated"
    assert first["simulated"] is True
    assert first["language"] == "hi"
    assert first["operation"] == "voice:c1"

    second = voice.trigger_voice_followup(sessions, "c1", "t1", now=now)
    assert second["status"] == "already_placed"
    with sessions() as session:
        row = session.get(Conversation, "c1")
        assert sum(1 for e in row.events if e.get("type") == "voice_call_simulated") == 1
        assert row.version == 1
    engine.dispose()


def test_reminders_handoff_queues_or_defers_voice_when_enabled(monkeypatch):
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
        r1 = session.get(Conversation, "r1")
        r2 = session.get(Conversation, "r2")
        assert r1.state == "HUMAN_TAKEOVER"
        assert any(e.get("type") == "voice_call_queued" for e in r1.events)
        assert r2.state == "HUMAN_TAKEOVER"
        assert any(e.get("type") == "voice_deferred_quiet_hours" for e in r2.events)
    engine.dispose()
