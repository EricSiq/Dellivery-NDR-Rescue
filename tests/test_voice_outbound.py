import asyncio
from datetime import datetime, timedelta, timezone
import os
import threading

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend import agent, metrics, reminders, voice
from backend.config import Settings, get_settings
from backend.coordination import lock_shipment_xact
from backend.store import Base, Conversation, Outbox, OutboundMessage, ShipmentObservation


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


def test_ambiguous_200_without_call_id_is_unknown_and_not_retried(monkeypatch):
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
    assert res200["status"] == "unknown" and res200["reason"] == "missing_call_id"
    again200 = voice.trigger_voice_followup(sessions, "e200", "t1", now=now, adapter=a200,
                                            consent_verified=True, dnd_checked=True)
    assert again200["status"] == "needs_review"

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
    again503 = voice.trigger_voice_followup(sessions, "s503", "t1", now=now, adapter=a503,
                                            consent_verified=True, dnd_checked=True)
    assert again503["status"] == "needs_review"
    engine.dispose()


def test_expired_sending_lease_moves_to_unknown_without_redial(monkeypatch):
    engine, sessions = _make_sessions()
    now = _seed(sessions, cid="exp1")
    with sessions.begin() as session:
        session.add(OutboundMessage(
            id="m-exp", idempotency_key="voice:exp1", tenant_id="t1", conversation_id="exp1",
            channel="voice", kind="voice_followup", template_name="ndr_voice_followup",
            payload={"language": "en", "recipient_ref": "conv:exp1", "consent_verified": True, "dnd_checked": True},
            status="SENDING", lease_owner="dead-worker",
            lease_expires_at=now - timedelta(seconds=10), fencing_token=1, attempts=1,
            created_at=now - timedelta(minutes=2), updated_at=now - timedelta(minutes=2),
        ))
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)
    calls = {"n": 0}

    class CountingAdapter:
        name = "webhook"

        def place_call(self, **kwargs):
            calls["n"] += 1
            return voice.VoiceCallResult(status="accepted", provider="webhook", provider_call_id="c1")

    res = voice.dispatch_due_voice_calls(sessions, tenant_id="t1", now=now, adapter=CountingAdapter())
    assert res["expired_to_review"] == 1 and res["processed"] == 0 and calls["n"] == 0
    manual = voice.trigger_voice_followup(sessions, "exp1", "t1", now=now, adapter=CountingAdapter(),
                                          consent_verified=True, dnd_checked=True)
    assert manual["status"] == "needs_review" and manual["reason"] == "expired_sending_lease" and calls["n"] == 0
    engine.dispose()


def test_retry_backoff_permanent_failure_and_attempt_cap(monkeypatch):
    engine, sessions = _make_sessions()
    now = _seed(sessions, cid="retry429")
    _seed(sessions, cid="perm400")
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)
    calls = {"n": 0}

    def handler_429(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429)
        return httpx.Response(202, json={"call_id": "carrier-ok-1"})

    adapter = voice.WebhookVoiceAdapter("https://carrier.example/voice", "sec",
                                        transport=httpx.MockTransport(handler_429))

    first = voice.trigger_voice_followup(sessions, "retry429", "t1", now=now, adapter=adapter,
                                         consent_verified=True, dnd_checked=True)
    assert first["status"] == "failed" and first["reason"] == "http_429"

    # Immediate manual retry must respect the 5-minute backoff delay.
    too_early = voice.trigger_voice_followup(sessions, "retry429", "t1", now=now + timedelta(minutes=1),
                                             adapter=adapter, consent_verified=True, dnd_checked=True)
    assert too_early["status"] == "blocked" and too_early["reason"] == "retry_not_due" and calls["n"] == 1

    # Dispatcher picks up due FAILED job once backoff expires.
    due_at = now + timedelta(minutes=voice.RETRY_BACKOFF_MINUTES + 1)
    dispatched = voice.dispatch_due_voice_calls(sessions, tenant_id="t1", now=due_at, adapter=adapter)
    assert dispatched["processed"] == 1 and dispatched["outcomes"]["accepted"] == 1 and calls["n"] == 2

    third = voice.trigger_voice_followup(sessions, "retry429", "t1", now=due_at, adapter=adapter,
                                         consent_verified=True, dnd_checked=True)
    assert third["status"] == "already_placed" and calls["n"] == 2

    # Permanent 400 moves directly to DEAD_LETTER and is never retried.
    perm_adapter = voice.WebhookVoiceAdapter("https://carrier.example/voice", "sec",
                                             transport=httpx.MockTransport(lambda req: httpx.Response(400)))
    p1 = voice.trigger_voice_followup(sessions, "perm400", "t1", now=now, adapter=perm_adapter,
                                      consent_verified=True, dnd_checked=True)
    assert p1["status"] == "failed" and p1["reason"] == "http_400"
    p2 = voice.trigger_voice_followup(sessions, "perm400", "t1", now=now + timedelta(hours=1),
                                      adapter=perm_adapter, consent_verified=True, dnd_checked=True)
    assert p2["status"] == "blocked" and p2["reason"] == "permanent_failure"
    engine.dispose()


def test_webhook_auto_dispatch_requires_persisted_approval_evidence(monkeypatch):
    engine, sessions = _make_sessions()
    now = _seed(sessions, cid="unapproved")
    _seed(sessions, cid="approved")
    with sessions.begin() as session:
        r1 = session.get(Conversation, "unapproved")
        r2 = session.get(Conversation, "approved")
        voice.enqueue_voice_followup_in_session(session, r1, now=now)
        voice.enqueue_voice_followup_in_session(
            session, r2, now=now, consent_verified=True, dnd_checked=True, approved_by="ops-admin"
        )
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)
    calls = []
    adapter = voice.WebhookVoiceAdapter(
        "https://carrier.example/voice", "sec",
        transport=httpx.MockTransport(lambda req: (calls.append(req), httpx.Response(202, json={"call_id": "ok-9"}))[1]),
    )

    res = voice.dispatch_due_voice_calls(sessions, tenant_id="t1", now=now, adapter=adapter)
    assert res["processed"] == 2
    assert res["outcomes"].get("blocked") == 1
    assert res["outcomes"].get("accepted") == 1
    assert len(calls) == 1
    engine.dispose()


def test_voice_worker_loop_dispatches_queued_reminder_automatically(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'voice.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    with sessions.begin() as session:
        session.add(Conversation(
            id="auto1", awb="A-AUTO", ndr_id="N-AUTO", credential="enc", tenant_id="t",
            state="AWAITING_CUSTOMER", reminder_sent=True,
            created_at=now - timedelta(minutes=35), events=[],
        ))
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)
    monkeypatch.setattr(get_settings(), "voice_provider", "local_fake")
    reminders.advance(now=now, tenant="t", identifier="auto1", sessions=sessions)

    seen = []

    class FakeAdapter:
        name = "local_fake"

        def place_call(self, **kwargs):
            seen.append(kwargs)
            return voice.VoiceCallResult(status="simulated", provider="local_fake", provider_call_id="sim:auto1")

    monkeypatch.setattr(voice, "is_quiet_hours_ist", lambda *a, **kw: False)

    async def _run():
        # Start the real worker loop; do NOT call dispatch_due_voice_calls directly.
        voice.start_voice_worker(sessions, interval_seconds=0.05, adapter=FakeAdapter())
        try:
            for _ in range(40):
                if seen:
                    break
                await asyncio.sleep(0.05)
        finally:
            await voice.stop_voice_worker()

    asyncio.run(_run())
    assert len(seen) == 1 and seen[0]["conversation_id"] == "auto1"
    engine.dispose()


def test_voice_cost_does_not_contaminate_chat_metrics(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "chat_message_cost_inr", 2.0)
    monkeypatch.setattr(settings, "pilot_fixed_cost_inr", 10.0)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as session:
        session.add(Conversation(id="cv", awb="av", ndr_id="nv", credential="enc", tenant_id="tv",
                                 state="RESOLVED", events=[{"type": "opening"}]))
        session.add(Outbox(key="kv", conversation_id="cv", action="reattempt", payload={}, status="SUCCEEDED"))
        session.add(ShipmentObservation(tenant_id="tv", awb="av", status="DELIVERED"))
        session.add(OutboundMessage(
            id="vs", idempotency_key="voice:cv-sim", tenant_id="tv", conversation_id="cv",
            channel="voice", kind="voice_followup", template_name="ndr_voice_followup",
            payload={"simulated": True}, status="ACCEPTED", provider_message_id="sim-call:1",
        ))
    with sessions() as session:
        res = metrics.calculate(session, "tv")
        assert res["voice_simulated_calls"] == 1 and res["voice_real_calls"] == 0
        assert res["estimated_total_inr"] == 10.0  # ₹0 chat cost, ₹10 fixed only.

    with sessions.begin() as session:
        session.add(OutboundMessage(
            id="vr", idempotency_key="voice:cv-real", tenant_id="tv", conversation_id="cv",
            channel="voice", kind="voice_followup", template_name="ndr_voice_followup",
            payload={"simulated": False}, status="ACCEPTED", provider_message_id="carrier-1",
        ))
    with sessions() as session:
        res = metrics.calculate(session, "tv")
        assert res["voice_real_calls"] == 1
        assert res["estimated_total_inr"] is None
        assert "missing voice pricing" in res["delivered_rescue_cost_reason"]
    engine.dispose()


def test_stop_race_blocks_dispatch_on_postgres(monkeypatch):
    pg_url = os.getenv("TEST_POSTGRES_URL")
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not set")
    engine = create_engine(pg_url)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(get_settings(), "outbound_voice_enabled", True)

    def _reset_and_seed(cid: str, awb: str):
        with sessions.begin() as session:
            old_msg = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == f"voice:{cid}")).first()
            if old_msg:
                session.delete(old_msg)
            old = session.get(Conversation, cid)
            if old:
                session.delete(old)
        with sessions.begin() as session:
            session.add(Conversation(
                id=cid, awb=awb, ndr_id=f"N-{cid}", credential="enc",
                tenant_id="t-race", brand="Test", state="HUMAN_TAKEOVER",
                suppressed=False, reminder_sent=True,
                created_at=now - timedelta(minutes=45),
                events=[{"type": "opening", "language": "en", "at": (now - timedelta(minutes=44)).isoformat()},
                        {"type": "silence_handoff", "at": (now - timedelta(minutes=1)).isoformat()}],
            ))

    # Case A: STOP commits first -> voice MUST make zero adapter calls.
    cid_a = "pg-voice-stop-wins"
    awb_a = "PG-VOICE-STOP-WINS"
    _reset_and_seed(cid_a, awb_a)
    stop_committed = threading.Event()
    dispatched_a = []
    errors_a = []

    class AdapterA:
        name = "local_fake"

        def place_call(self, **kwargs):
            dispatched_a.append(kwargs)
            return voice.VoiceCallResult(status="simulated", provider="local_fake", provider_call_id="sim:a")

    def stop_first():
        try:
            with sessions.begin() as s:
                lock_shipment_xact(s, "t-race", awb_a)
                row = s.get(Conversation, cid_a)
                row.suppressed = True
                row.state = "OPTED_OUT"
            stop_committed.set()
        except BaseException as exc:
            errors_a.append(exc)
            stop_committed.set()

    def voice_after_stop():
        try:
            assert stop_committed.wait(timeout=5)
            voice.trigger_voice_followup(sessions, cid_a, "t-race", now=now, adapter=AdapterA())
        except BaseException as exc:
            errors_a.append(exc)

    t1 = threading.Thread(target=stop_first)
    t2 = threading.Thread(target=voice_after_stop)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not errors_a, f"Thread errors: {errors_a}"
    assert dispatched_a == [], "STOP committed first; voice must not call adapter"

    # Case B: Voice holds dispatch lock during HTTP -> STOP waits until dispatch commits.
    cid_b = "pg-voice-dispatch-first"
    awb_b = "PG-VOICE-DISPATCH-FIRST"
    _reset_and_seed(cid_b, awb_b)
    in_adapter = threading.Event()
    order = []
    errors_b = []

    class AdapterB:
        name = "local_fake"

        def place_call(self, **kwargs):
            order.append("adapter_start")
            in_adapter.set()
            threading.Event().wait(0.2)
            order.append("adapter_end")
            return voice.VoiceCallResult(status="simulated", provider="local_fake", provider_call_id="sim:b")

    def voice_first():
        try:
            res = voice.trigger_voice_followup(sessions, cid_b, "t-race", now=now, adapter=AdapterB())
            assert res["status"] == "simulated"
        except BaseException as exc:
            errors_b.append(exc)
            in_adapter.set()

    def stop_during_adapter():
        try:
            assert in_adapter.wait(timeout=5)
            with sessions.begin() as s:
                lock_shipment_xact(s, "t-race", awb_b)
                order.append("stop_acquired_lock")
                row = s.get(Conversation, cid_b)
                row.suppressed = True
                row.state = "OPTED_OUT"
        except BaseException as exc:
            errors_b.append(exc)

    t3 = threading.Thread(target=voice_first)
    t4 = threading.Thread(target=stop_during_adapter)
    t3.start()
    t4.start()
    t3.join(timeout=10)
    t4.join(timeout=10)
    assert not errors_b, f"Thread errors: {errors_b}"
    assert order == ["adapter_start", "adapter_end", "stop_acquired_lock"], order

    with sessions.begin() as session:
        for cid in (cid_a, cid_b):
            old_msg = session.scalars(select(OutboundMessage).where(OutboundMessage.idempotency_key == f"voice:{cid}")).first()
            if old_msg:
                session.delete(old_msg)
            old = session.get(Conversation, cid)
            if old:
                session.delete(old)
    engine.dispose()
