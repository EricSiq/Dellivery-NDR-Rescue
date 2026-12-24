"""Pilot metrics with explicit denominators and observed delivery outcomes."""
from datetime import datetime, timezone
from statistics import median

from sqlalchemy import select

from backend.config import get_settings
from backend.store import Conversation, Outbox, ShipmentObservation


def aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def calculate(session, tenant):
    rows = list(session.scalars(select(Conversation).where(Conversation.tenant_id == tenant)))
    operations = list(session.scalars(select(Outbox).join(
        Conversation, Outbox.conversation_id == Conversation.id).where(Conversation.tenant_id == tenant)))
    observations = {row.awb: row.status for row in session.scalars(select(ShipmentObservation).where(
        ShipmentObservation.tenant_id == tenant))}
    contacted = {r.awb for r in rows if any(e.get("type") == "opening" for e in r.events)}
    resolved = {r.awb for r in rows if r.state == "RESOLVED"}
    awbs = {r.id: r.awb for r in rows}
    scheduled = {awbs[r.conversation_id] for r in operations
                 if r.action == "reattempt" and r.status.startswith("SUCCEEDED") and r.conversation_id in awbs}
    interventions = {awbs[r.conversation_id] for r in operations
                     if r.action in {"reattempt", "address_update", "prepaid"}
                     and r.status.startswith("SUCCEEDED") and r.conversation_id in awbs}
    delivered = {awb for awb in interventions if observations.get(awb) == "DELIVERED"}
    confirmed_rto = {awb for awb in resolved if observations.get(awb) == "RTO_CONFIRMED"}
    elapsed = []
    message_count = 0
    model_cost = 0.0
    unpriced = False
    for row in rows:
        for event in row.events:
            if event.get("type") in {"opening", "reminder", "operator_reply", "turn"}:
                message_count += 1
            usage = event.get("usage") or {}
            if usage.get("provider"):
                cost = usage.get("estimated_inr")
                if cost is None:
                    unpriced = True
                else:
                    model_cost += cost
            if event.get("state") == "RESOLVED" and event.get("at"):
                try:
                    elapsed.append((datetime.fromisoformat(event["at"]) - aware(row.created_at)).total_seconds() / 60)
                except (ValueError, TypeError):
                    pass
    settings = get_settings()
    total = None
    if not unpriced and settings.chat_message_cost_inr is not None and settings.pilot_fixed_cost_inr is not None:
        total = model_cost + message_count * settings.chat_message_cost_inr + settings.pilot_fixed_cost_inr
    return {
        "contacted": len(contacted), "resolved": len(resolved),
        "opted_out": len({r.awb for r in rows if r.suppressed}), "scheduled": len(scheduled),
        "observed_delivered_rescues": len(delivered), "observed_rto_confirmed": len(confirmed_rto),
        "resolved_with_observed_status": sum(awb in observations for awb in resolved),
        "median_resolution_minutes": median(elapsed) if elapsed else None,
        "estimated_model_inr": None if unpriced else model_cost,
        "estimated_total_inr": total,
        "estimated_inr_per_delivered_rescue": total / len(delivered) if total is not None and delivered else None,
        "scope": "Distinct AWBs in this demo tenant; delivered requires an observed DELIVERED status.",
        "cost_basis": "Configured chat and fixed costs plus model estimates; excludes untracked voice costs.",
    }
