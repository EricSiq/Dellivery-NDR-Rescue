"""Read-only, masked decision explanations built from recorded audit events."""

POLICY_VERSION = "policy-v1"

EVENT_META = {
    "ndr_ingested": ("tms", "fact"),
    "opening": ("system", "fact"),
    "turn": ("customer", "fact"),
    "action_proposed": ("model", "proposal"),
    "policy_outcome": ("policy", "validation"),
    "customer_confirmation": ("customer", "validation"),
    "write_result": ("tms", "write"),
    "write_discrepancy": ("tms", "handoff"),
    "correction_verified": ("operator", "write"),
    "recovery": ("system", "write"),
    "recovery_observed": ("system", "audit"),
    "human_takeover": ("operator", "handoff"),
    "silence_handoff": ("system", "handoff"),
    "handback": ("operator", "handoff"),
    "opt_out_requested": ("customer", "handoff"),
    "unverified_customer_claim": ("customer", "fact"),
    "operator_reply": ("operator", "fact"),
    "customer_during_takeover": ("customer", "fact"),
    "transcript_viewed": ("operator", "audit"),
}

SAFE_FIELDS = ("type", "at", "state", "action", "date", "slot", "fields_present",
               "operation", "status", "rule", "result", "policy_version", "language",
               "expected", "observed", "claim", "username")


def summarize_event(event):
    kind = event.get("type", "unknown")
    actor, category = EVENT_META.get(kind, ("system", "audit"))
    item = {"event_type": kind, "actor": actor, "category": category}
    for field in SAFE_FIELDS:
        if field != "type" and field in event and event[field] is not None:
            item[field] = event[field]
    if kind == "unverified_customer_claim":
        item["claim_status"] = "unverified_customer_claim"
    return item


def handoff_summary(conversation, outbox_rows):
    discrepancy = next((e for e in reversed(conversation.events) if e.get("type") == "write_discrepancy"), None)
    needs_review = [row for row in outbox_rows if row.status == "NEEDS_REVIEW"]
    dead_letters = [row for row in outbox_rows if row.status == "DEAD_LETTER"]
    silence = any(e.get("type") == "silence_handoff" for e in conversation.events)
    if conversation.suppressed:
        return {"paused": True, "reason": "customer_opted_out",
                "next_permitted_actions": [], "evidence": {}}
    if needs_review:
        evidence = ({"expected": discrepancy.get("expected"), "observed": discrepancy.get("observed"),
                     "action": discrepancy.get("action")} if discrepancy else {})
        return {"paused": True, "reason": "tms_write_discrepancy",
                "next_permitted_actions": ["correct_tms_booking", "verify_correction"],
                "evidence": evidence}
    if dead_letters:
        return {"paused": True, "reason": "write_requires_review",
                "next_permitted_actions": ["manual_tms_review"],
                "evidence": {"operations": [row.key[:12] for row in dead_letters]}}
    if conversation.state == "HUMAN_TAKEOVER":
        reason = "no_customer_reply_after_reminder" if silence else "operator_takeover"
        return {"paused": True, "reason": reason,
                "next_permitted_actions": ["operator_reply", "handback"],
                "evidence": {}}
    return {"paused": False, "reason": None, "next_permitted_actions": [], "evidence": {}}


def build_explanation(conversation, outbox_rows, observed_status=None):
    timeline = [summarize_event(event) for event in conversation.events]
    policy_outcomes = [item for item in timeline if item["event_type"] == "policy_outcome"]
    types = {item["event_type"] for item in timeline}
    verified = any(row.status.startswith("SUCCEEDED") and row.action != "opt_out" for row in outbox_rows)
    submitted = any(row.attempts > 0 and row.action != "opt_out" for row in outbox_rows)
    delivered = observed_status == "DELIVERED"
    provenance = {
        "requested": "action_proposed" in types or "turn" in types,
        "confirmed": "customer_confirmation" in types,
        "submitted": submitted,
        "verified": verified,
        "delivered": delivered,
        "observed_tms_status": observed_status,
        "unverified_rider_claim": bool(conversation.suspected_fake_attempt),
        "operations": [{"operation": row.key[:12], "action": row.action,
                        "status": row.status, "attempts": row.attempts} for row in outbox_rows],
    }
    return {
        "conversation_id": conversation.id,
        "state": conversation.state,
        "policy_version": POLICY_VERSION,
        "decision_timeline": timeline,
        "policy_outcomes": policy_outcomes,
        "handoff": handoff_summary(conversation, outbox_rows),
        "outcome_provenance": provenance,
    }
