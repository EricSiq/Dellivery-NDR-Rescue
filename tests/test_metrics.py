from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import get_settings
from backend.metrics import calculate
from backend.store import Base, Conversation, Outbox, OutboundMessage, ShipmentObservation
from backend.clock import source_timestamp


def test_delivered_cost_requires_observed_status_and_prices(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "chat_message_cost_inr", 1.0)
    monkeypatch.setattr(settings, "pilot_fixed_cost_inr", 2.0)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as session:
        session.add(Conversation(id="c", awb="a", ndr_id="n", credential="encrypted", tenant_id="t",
                                 state="RESOLVED", events=[{"type": "opening"}, {"type": "turn",
                                 "state": "RESOLVED", "at": datetime.now(timezone.utc).isoformat()}]))
        session.add(Outbox(key="k", conversation_id="c", action="reattempt", payload={}, status="SUCCEEDED"))
        session.add(OutboundMessage(id="m", idempotency_key="m", tenant_id="t", conversation_id="c",
                                    channel="whatsapp", kind="opening", template_name="ndr_opening",
                                    payload={}, status="ACCEPTED"))
    with sessions() as session:
        result = calculate(session, "t")
        assert result["scheduled"] == 1
        assert result["estimated_inr_per_delivered_rescue"] is None
        assert "no observed delivered rescues" in result["delivered_rescue_cost_reason"]
    with sessions.begin() as session:
        session.add(ShipmentObservation(tenant_id="t", awb="a", status="DELIVERED"))
    with sessions() as session:
        result = calculate(session, "t")
        assert result["observed_delivered_rescues"] == 1
        assert result["estimated_inr_per_delivered_rescue"] == 3.0
        assert result["delivered_rescue_cost_reason"] is None
        assert calculate(session, "other")["contacted"] == 0
    engine.dispose()


@pytest.mark.parametrize(
    "chat_rate,fixed_cost,usage,send_status,expected_reason",
    [
        (None, 2.0, {}, "ACCEPTED", "missing chat rate"),
        (1.0, None, {}, "ACCEPTED", "missing fixed cost"),
        (1.0, 2.0, {"provider": "gemini", "estimated_inr": None}, "ACCEPTED", "unpriced model turns"),
        (1.0, 2.0, {}, "UNKNOWN_NEEDS_REVIEW", "unknown send status"),
    ],
)
def test_delivered_cost_unavailable_reasons(monkeypatch, chat_rate, fixed_cost, usage, send_status, expected_reason):
    settings = get_settings()
    monkeypatch.setattr(settings, "chat_message_cost_inr", chat_rate)
    monkeypatch.setattr(settings, "pilot_fixed_cost_inr", fixed_cost)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    events = [{"type": "opening"}]
    if usage:
        events.append({"type": "turn", "usage": usage})
    with sessions.begin() as session:
        session.add(Conversation(id="c", awb="a", ndr_id="n", credential="encrypted", tenant_id="t",
                                 state="RESOLVED", events=events))
        session.add(Outbox(key="k", conversation_id="c", action="reattempt", payload={}, status="SUCCEEDED"))
        session.add(OutboundMessage(id="m", idempotency_key="m", tenant_id="t", conversation_id="c",
                                    channel="whatsapp", kind="opening", template_name="ndr_opening",
                                    payload={}, status=send_status))
        session.add(ShipmentObservation(tenant_id="t", awb="a", status="DELIVERED"))
    with sessions() as session:
        result = calculate(session, "t")
        assert result["observed_delivered_rescues"] == 1
        assert result["estimated_total_inr"] is None
        assert result["estimated_inr_per_delivered_rescue"] is None
        assert result["delivered_rescue_cost_reason"] == expected_reason
    engine.dispose()


def test_contact_sla_uses_aware_source_and_observed_delivery_denominator():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    source = source_timestamp("2026-12-24T10:00:00+05:30")
    assert source == datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)
    assert source_timestamp("2026-12-24T10:00:00") is None
    with sessions.begin() as session:
        session.add(Conversation(id="c", awb="a", ndr_id="n", credential="x", tenant_id="t",
            ndr_at=source, events=[{"type": "opening", "at": "2026-12-24T04:31:00+00:00"}]))
        session.add(Outbox(key="k", conversation_id="c", action="reattempt", payload={}, status="SUCCEEDED"))
        session.add(ShipmentObservation(tenant_id="t", awb="a", status="DELIVERED"))
    with sessions() as session:
        result = calculate(session, "t")
        assert result["first_contact_samples"] == 1
        assert result["median_first_contact_minutes"] == 1
        assert result["first_contact_under_2min"] == 1
        assert result["observed_scheduled_delivery_rate"] == 1
    engine.dispose()


def test_resolution_time_handles_naive_timestamps_and_skips_negative_intervals():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    created = datetime(2026, 12, 24, 5, 0, tzinfo=timezone.utc)
    with sessions.begin() as session:
        session.add(Conversation(
            id="c1", awb="a1", ndr_id="n1", credential="x", tenant_id="t",
            created_at=created, state="RESOLVED",
            events=[{"type": "turn", "state": "RESOLVED", "at": "2026-12-24T05:12:00"}],
        ))
        session.add(Conversation(
            id="c2", awb="a2", ndr_id="n2", credential="x", tenant_id="t",
            created_at=created, state="RESOLVED",
            events=[{"type": "turn", "state": "RESOLVED", "at": "2026-12-24T04:55:00+00:00"}],
        ))
    with sessions() as session:
        result = calculate(session, "t")
        assert result["median_resolution_minutes"] == 12.0
    engine.dispose()
