"""Pilot metrics with explicit denominators and observed delivery outcomes."""
from datetime import datetime, timezone
from statistics import median

from sqlalchemy import func, select

from backend.config import get_settings
from backend.store import Conversation, Outbox, OutboundMessage, PilotCohortShipment, ShipmentObservation


def aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def calculate(session, tenant):
    cohort_rows = list(session.scalars(select(PilotCohortShipment).where(PilotCohortShipment.tenant_id == tenant)))
    cohorts = {}
    for row in cohort_rows:
        cohort = cohorts.setdefault(row.cohort_id, {"cod_shipments": 0, "delivered": 0, "rto": 0,
                                                     "pending": 0, "channel_cost_inr": 0.0, "voice_cost_inr": 0.0})
        cohort["cod_shipments"] += 1
        cohort[{"DELIVERED": "delivered", "RTO_CONFIRMED": "rto", "PENDING": "pending"}[row.status]] += 1
        for field in ("channel_cost_inr", "voice_cost_inr"):
            value = getattr(row, field)
            cohort[field] = None if value is None or cohort[field] is None else cohort[field] + value
    for cohort in cohorts.values():
        cohort["rto_rate"] = cohort["rto"] / cohort["cod_shipments"] if not cohort["pending"] else None
        cohort["observed_rto_fraction"] = cohort["rto"] / cohort["cod_shipments"]
    # Dashboard aggregation never needs encrypted payloads or credentials.
    openings = session.execute(select(OutboundMessage.conversation_id, OutboundMessage.status,
                                     OutboundMessage.receipt_at).where(
        OutboundMessage.tenant_id == tenant, OutboundMessage.kind == "opening"
    )).all()
    rows = session.execute(select(Conversation.id, Conversation.awb, Conversation.state,
                                  Conversation.suppressed, Conversation.ndr_at).where(
                                      Conversation.tenant_id == tenant)).all()
    operations = session.execute(select(Outbox.conversation_id, Outbox.action, Outbox.status).join(
        Conversation, Outbox.conversation_id == Conversation.id).where(Conversation.tenant_id == tenant)).all()
    observations = {row.awb: row.status for row in session.execute(select(
        ShipmentObservation.awb, ShipmentObservation.status).where(ShipmentObservation.tenant_id == tenant))}
    contacted = set()
    resolved = {r.awb for r in rows if r.state == "RESOLVED"}
    awbs = {r.id: r.awb for r in rows}
    scheduled = {awbs[r.conversation_id] for r in operations
                 if r.action == "reattempt" and r.status.startswith("SUCCEEDED") and r.conversation_id in awbs}
    interventions = {awbs[r.conversation_id] for r in operations
                     if r.action in {"reattempt", "address_update", "prepaid"}
                     and r.status.startswith("SUCCEEDED") and r.conversation_id in awbs}
    delivered = {awb for awb in interventions if observations.get(awb) == "DELIVERED"}
    for row in cohort_rows:
        cohort = cohorts[row.cohort_id]
        cohort.setdefault("delivered_rescues", 0)
        if row.awb in interventions and row.status == "DELIVERED":
            cohort["delivered_rescues"] += 1
    for cohort in cohorts.values():
        costs = (cohort["channel_cost_inr"], cohort["voice_cost_inr"])
        cohort["channel_voice_inr_per_rescue"] = (
            sum(costs) / cohort["delivered_rescues"]
            if all(value is not None for value in costs) and cohort["delivered_rescues"] else None
        )
    observed_scheduled = {awb for awb in scheduled if awb in observations}
    terminal_scheduled = {awb for awb in observed_scheduled if observations[awb] in {"DELIVERED", "RTO_CONFIRMED"}}
    delivered_scheduled = {awb for awb in terminal_scheduled if observations[awb] == "DELIVERED"}
    rto_awbs = {awbs[r.conversation_id] for r in operations if r.action == "rto"
                and r.status.startswith("SUCCEEDED") and r.conversation_id in awbs}
    confirmed_rto = {awb for awb in rto_awbs if observations.get(awb) == "RTO_CONFIRMED"}
    elapsed = []
    contact_minutes = {}
    message_count = session.scalar(select(func.count()).select_from(OutboundMessage).where(
        OutboundMessage.tenant_id == tenant,
        OutboundMessage.channel != "voice",
        OutboundMessage.status.in_(["ACCEPTED", "DELIVERED", "READ"]),
    )) or 0
    voice_accepted_rows = session.execute(select(OutboundMessage.payload, OutboundMessage.provider_message_id).where(
        OutboundMessage.tenant_id == tenant,
        OutboundMessage.channel == "voice",
        OutboundMessage.status.in_(["ACCEPTED", "DELIVERED", "READ"]),
    )).all()
    voice_simulated_calls = sum(
        1 for row in voice_accepted_rows
        if (row.payload or {}).get("simulated") or str(row.provider_message_id or "").startswith("sim-call:")
    )
    voice_real_calls = len(voice_accepted_rows) - voice_simulated_calls
    voice_uncertain_calls = session.scalar(select(func.count()).select_from(OutboundMessage).where(
        OutboundMessage.tenant_id == tenant,
        OutboundMessage.channel == "voice",
        OutboundMessage.status == "UNKNOWN_NEEDS_REVIEW",
    )) or 0
    uncertain_messages = bool(session.scalars(select(OutboundMessage.id).where(
        OutboundMessage.tenant_id == tenant,
        OutboundMessage.channel != "voice",
        OutboundMessage.status == "UNKNOWN_NEEDS_REVIEW",
    ).limit(1)).first())
    model_cost = 0.0
    unpriced = False
    provider_counts = {}
    fallback_turns = 0
    scored_turns = 0
    guardrail_counts = {}
    discrepancy_count = 0
    # Process event histories in bounded batches, retaining only aggregate facts.
    event_rows = session.execute(select(Conversation.awb, Conversation.ndr_at,
                                       Conversation.created_at, Conversation.events).where(
                                           Conversation.tenant_id == tenant).execution_options(yield_per=64))
    for row in event_rows:
        for event in row.events:
            etype = event.get("type")
            if etype == "opening":
                contacted.add(row.awb)
            if etype == "opening" and event.get("at") and row.ndr_at:
                try:
                    contacted_at = aware(datetime.fromisoformat(event["at"]))
                    minutes = (contacted_at - aware(row.ndr_at)).total_seconds() / 60
                    if minutes >= 0:
                        prior = contact_minutes.get(row.awb)
                        if not prior or contacted_at < prior[0]:
                            contact_minutes[row.awb] = (contacted_at, minutes)
                except (ValueError, TypeError):
                    pass
            if etype == "guardrail_override":
                rule = str(event.get("rule") or "unknown")
                guardrail_counts[rule] = guardrail_counts.get(rule, 0) + 1
            elif etype == "write_discrepancy":
                discrepancy_count += 1
            usage = event.get("usage") or {}
            if etype == "turn":
                reason = event.get("fallback_reason")
                prov = usage.get("provider") or event.get("provider")
                if reason or prov:
                    label = reason or prov
                    scored_turns += 1
                    provider_counts[label] = provider_counts.get(label, 0) + 1
                    if reason:
                        fallback_turns += 1
            if usage.get("provider") and usage.get("provider") != "local safety":
                cost = usage.get("estimated_inr")
                if cost is None:
                    unpriced = True
                else:
                    model_cost += cost
            if event.get("state") == "RESOLVED" and event.get("at"):
                try:
                    resolved_at = aware(datetime.fromisoformat(event["at"]))
                    minutes = (resolved_at - aware(row.created_at)).total_seconds() / 60
                    if minutes >= 0:
                        elapsed.append(minutes)
                except (ValueError, TypeError):
                    pass
    settings = get_settings()
    contact_values = [minutes for _, minutes in contact_minutes.values()]
    delivered_contacts = {}
    by_id = {row.id: row for row in rows}
    for opening in openings:
        conv = by_id.get(opening.conversation_id)
        if opening.status in {"DELIVERED", "READ"} and opening.receipt_at and conv and conv.ndr_at:
            minutes = (aware(opening.receipt_at) - aware(conv.ndr_at)).total_seconds() / 60
            if minutes >= 0:
                delivered_contacts[conv.awb] = min(delivered_contacts.get(conv.awb, minutes), minutes)
    total = None
    if (not unpriced and not uncertain_messages and voice_real_calls == 0
            and settings.chat_message_cost_inr is not None and settings.pilot_fixed_cost_inr is not None):
        total = model_cost + message_count * settings.chat_message_cost_inr + settings.pilot_fixed_cost_inr
    cost_per_rescue = total / len(delivered) if total is not None and delivered else None
    cost_reason = None
    if cost_per_rescue is None:
        missing = []
        if unpriced:
            missing.append("unpriced model turns")
        if uncertain_messages:
            missing.append("unknown send status")
        if voice_real_calls > 0:
            missing.append("missing voice pricing")
        if settings.chat_message_cost_inr is None:
            missing.append("missing chat rate")
        if settings.pilot_fixed_cost_inr is None:
            missing.append("missing fixed cost")
        if not delivered:
            missing.append("no observed delivered rescues")
        cost_reason = "; ".join(missing) or "missing cost inputs"
    return {
        "cod_cohorts": cohorts,
        "receipt_contacted_shipments": len(delivered_contacts),
        "receipt_contact_under_30min": sum(minutes < 30 for minutes in delivered_contacts.values()),
        "receipt_contact_median_minutes": median(delivered_contacts.values()) if delivered_contacts else None,
        "opening_queued": len(openings),
        "opening_accepted": sum(row.status in {"ACCEPTED", "DELIVERED", "READ"} for row in openings),
        "opening_delivered": sum(row.status in {"DELIVERED", "READ"} for row in openings),
        "opening_failed": sum(row.status == "FAILED" for row in openings),
        "contacted": len(contacted), "resolved": len(resolved),
        "opted_out": len({r.awb for r in rows if r.suppressed}), "scheduled": len(scheduled),
        "observed_delivered_rescues": len(delivered), "observed_rto_confirmed": len(confirmed_rto),
        "scheduled_with_observed_status": len(observed_scheduled),
        "scheduled_with_terminal_outcome": len(terminal_scheduled),
        "observed_scheduled_delivery_rate": len(delivered_scheduled) / len(terminal_scheduled) if terminal_scheduled else None,
        "first_contact_samples": len(contact_minutes),
        "median_first_contact_minutes": median(contact_values) if contact_values else None,
        "first_contact_under_2min": sum(value < 2 for value in contact_values),
        "first_contact_under_30min": sum(value < 30 for value in contact_values),
        "resolved_with_observed_status": sum(awb in observations for awb in resolved),
        "median_resolution_minutes": median(elapsed) if elapsed else None,
        "estimated_model_inr": None if unpriced else model_cost,
        "estimated_total_inr": total,
        "estimated_inr_per_delivered_rescue": cost_per_rescue,
        "delivered_rescue_cost_reason": cost_reason,
        "voice_simulated_calls": voice_simulated_calls,
        "voice_real_calls": voice_real_calls,
        "voice_uncertain_calls": voice_uncertain_calls,
        "provider_breakdown": provider_counts,
        "fallback_rate": fallback_turns / scored_turns if scored_turns else None,
        "guardrail_overrides": guardrail_counts,
        "guardrail_override_total": sum(guardrail_counts.values()),
        "discrepancy_count": discrepancy_count,
        "scope": "Distinct AWBs in the tenant. Legacy contact means an opening was generated; receipt contact requires a delivered opening.",
        "sla_basis": "Generated contact uses opening time; receipt contact uses delivery receipt time. Missing or negative intervals are excluded.",
        "delivery_rate_basis": "Observed DELIVERED divided by observed DELIVERED or RTO_CONFIRMED among scheduled AWBs; pending outcomes excluded.",
        "cost_basis": "Estimated accepted outbound messages, configured fixed costs and model usage; excludes untracked voice and provider billing adjustments. Unknown sends make total unpriced.",
    }
