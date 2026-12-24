from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import get_settings
from backend.metrics import calculate
from backend.store import Base, Conversation, Outbox, ShipmentObservation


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
    with sessions() as session:
        result = calculate(session, "t")
        assert result["scheduled"] == 1
        assert result["estimated_inr_per_delivered_rescue"] is None
    with sessions.begin() as session:
        session.add(ShipmentObservation(tenant_id="t", awb="a", status="DELIVERED"))
    with sessions() as session:
        result = calculate(session, "t")
        assert result["observed_delivered_rescues"] == 1
        assert result["estimated_inr_per_delivered_rescue"] == 4.0
        assert calculate(session, "other")["contacted"] == 0
    engine.dispose()
