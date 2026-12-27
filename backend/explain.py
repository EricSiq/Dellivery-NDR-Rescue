"""Read-only, masked decision explanations built from recorded audit events."""

POLICY_VERSION = "policy-v1"

EVENT_META = {
    "ndr_ingested": ("tms", "fact"),
    "opening": ("system", "fact"),
    "turn": ("customer", "fact"),
    "action_proposed": ("model", "proposal"),
    "policy_outcome": ("policy", "validation"),
    "guardrail_override": ("policy", "validation"),
    "customer_confirmation": ("customer", "validation"),
    "write_result": ("tms", "write"),
    "write_discrepancy": ("tms", "handoff"),
    "correction_verified": ("operator", "write"),
    "recovery": ("system", "write"),
    "recovery_observed": ("system", "audit"),
    "human_takeover": ("operator", "handoff"),
    "silence_handoff": ("system", "handoff"),
    "voice_call_queued": ("policy", "write"),
    "voice_call_simulated": ("system", "write"),
    "voice_call_accepted": ("system", "write"),
    "voice_call_failed": ("system", "handoff"),
    "voice_call_unknown": ("system", "handoff"),
    "voice_deferred_quiet_hours": ("policy", "validation"),
    "handback": ("operator", "handoff"),
    "opt_out_requested": ("customer", "handoff"),
    "unverified_customer_claim": ("customer", "fact"),
    "operator_reply": ("operator", "fact"),
    "customer_during_takeover": ("customer", "fact"),
    "transcript_viewed": ("operator", "audit"),
}

SAFE_FIELDS = ("type", "at", "state", "action", "date", "slot", "fields_present",
               "operation", "status", "rule", "result", "policy_version", "language",
               "expected", "observed", "claim", "username",
               "provider", "model", "prompt_version", "fallback_reason",
               "model_value", "enforced", "alternatives", "observed_at")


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


def _uncertainty_notes(timeline):
    notes = []
    if any(item.get("fallback_reason") == "model_unavailable" for item in timeline):
        notes.append("model_fallback")
    if any(item.get("event_type") == "policy_outcome" and item.get("rule") == "reattempt_window" for item in timeline):
        notes.append("date_window_constrained")
    if any(item.get("event_type") == "policy_outcome" and item.get("rule") == "pincode_serviceability" for item in timeline):
        notes.append("serviceability_rejected")
    if any(item.get("event_type") == "guardrail_override" for item in timeline):
        notes.append("deterministic_guardrail_applied")
    return notes


def build_explanation(conversation, outbox_rows, observed_status=None, observed_at=None, policy_snapshot=None):
    timeline = [summarize_event(event) for event in conversation.events]
    policy_outcomes = [item for item in timeline if item["event_type"] == "policy_outcome"]
    guardrail_overrides = [item for item in timeline if item["event_type"] == "guardrail_override"]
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
        "observed_at": observed_at.isoformat() if hasattr(observed_at, "isoformat") else observed_at,
        "unverified_rider_claim": bool(conversation.suspected_fake_attempt),
        "operations": [{"operation": row.key[:12], "action": row.action,
                        "status": row.status, "attempts": row.attempts} for row in outbox_rows],
    }
    handoff = handoff_summary(conversation, outbox_rows)
    handoff["uncertainty_notes"] = _uncertainty_notes(timeline)
    result = {
        "conversation_id": conversation.id,
        "state": conversation.state,
        "policy_version": POLICY_VERSION,
        "decision_timeline": timeline,
        "policy_outcomes": policy_outcomes,
        "guardrail_overrides": guardrail_overrides,
        "handoff": handoff,
        "outcome_provenance": provenance,
    }
    if policy_snapshot:
        result["policy_snapshot"] = {
            k: policy_snapshot[k] for k in ("tone", "allowed_actions", "allowed_languages") if k in policy_snapshot
        }
    return result
