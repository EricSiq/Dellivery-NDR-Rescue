# Optional explainability for the ops console

These features are optional and must not change the customer-facing decision path or reduce core reliability. They explain recorded evidence and deterministic policy decisions. Start after mandatory features and safety tests work. Avoid presenting model-generated reasoning as an authoritative account of how a model reached a decision.

## Recommended features

1. **Decision timeline.** Show a concise, authorized sequence such as NDR received, customer requested a slot, slot validated, confirmation received, write attempted and TMS state verified. Each item links to its source event, timestamp and status. Distinguish observed facts, model-extracted candidates, deterministic validation and operator action. Mask customer information by default.
2. **Policy outcome.** Show the applicable rule and result, such as a requested Sunday being outside the allowed schedule. Record policy version and the input value needed to understand the result. Offer valid alternatives only after deterministic validation. Avoid leaking the full prompt or credentials.
3. **Uncertainty and handoff.** Show why automation paused, such as an ambiguous date, unavailable serviceability check, unsafe model output or unresolved write response. Provide an operator with the next permitted action and relevant evidence, without claiming that the customer's intent is known with certainty.
4. **Outcome provenance.** Display separate labels for requested, confirmed, submitted, verified and delivered. A TMS response or read should be associated with the relevant operation and timestamp. A scheduled reattempt is not evidence of delivery. Flag suspected fake attempts as unverified claims for investigation, never as a finding of courier misconduct.
5. **Evaluation breakdown.** Show aggregate outcome accuracy, sample count and errors by language and reason, with the evaluation version and exclusions. Small slices are uncertain. [Google's data analysis guidance](https://developers.google.com/machine-learning/guides/good-data-analysis) explains slicing and changing group composition.

## Optional confidence display

Do not label a model's self-reported score as a probability or use it as an automatic authority. If a confidence measure is considered, evaluate calibration on a representative held-out labeled set and report sample size and limitations. [Probability calibration](https://scikit-learn.org/stable/modules/calibration.html) describes the meaning of calibrated scores. Keep thresholds and handoff behavior governed by tested policy, with a safe default when evidence is insufficient.

## Implementation sequence and acceptance

For the walkthrough, replay a wrong-reschedule case. Show the original requested and confirmed slot, the rule result and the slot observed in TMS. If the two differ, show the discrepancy and handoff with links to the related events. Record a correction as a new event, preserve the original evidence and require the normal confirmation gate for any new write.

First define the event schema and provenance in [Security](Security.md), then build a read-only timeline using already recorded events. Next add rule and handoff explanations from deterministic system state. Finally consider aggregate evaluation displays. Run replay tests to verify explanations match the underlying event, policy version and TMS state. Test missing events, corrections, access control, masking and multilingual labels. Confirm that enabling the display leaves prompts, action selection, confirmation and write behavior unchanged. Do not expose hidden chain-of-thought, raw secrets, sensitive prompts or unverified claims.
## Implemented walkthrough

```mermaid
flowchart LR
    REQ["1. Requested (Customer Turn)"] --> GRD["Guardrail Check (override logged if vetoed)"]
    GRD --> CONF["2. Confirmed (Action + Payload)"]
    CONF --> SUB["3. Submitted (Outbox Idempotency-Key)"]
    SUB --> VER{"4. Verified (TMS Effect Match?)"}
    VER -->|Yes| OBS["Await Separate Delivery Observation"]
    OBS -->|TMS DELIVERED| DEL["5. Delivered (Observed Outcome)"]
    VER -->|Mismatch| DISC["write_discrepancy (Expected vs Observed)"]
    DISC --> PAUSE["HUMAN_TAKEOVER (Automation Paused)"]
    PAUSE --> REP["Operator Repair + Verify Correction"]
    REP --> VER
```

1. **Wrong-slot discrepancy:** Enable the wrong-slot fault in the simulator, request a reattempt and confirm it. The conversation enters human takeover with the expected and observed slot in its timeline. Select the conversation, click **Explain decision**, correct the local synthetic booking and verify the TMS state. The original discrepancy remains in the timeline and `outcome_provenance` includes `observed_at`.
2. **Guardrail overrides & fallback transparency:** Send `"Deliver in eight days morning"` (or an instruction override / refund demand) with a model enabled or in local-rules mode. The explanation shows structured `guardrail_override` events (`rule`, `model_value`, `enforced`), `fallback_reason` (`no_key`, `model_unavailable`, `local_safety`), `policy_outcome` with deterministic `alternatives` (valid non-Sunday IST dates), `policy_snapshot`, and `handoff.uncertainty_notes`.
3. **Evaluation breakdown:** Open **AI evaluation breakdown & guardrails** under Pilot outcomes to inspect live tenant fallback/guardrail/discrepancy counts alongside the checked-in `evals/results/latest_summary.json` slice (language, reason code, error taxonomy, version, exclusions, and small-sample caveats).

Live corrections require an authorized operator to resolve the booking in the TMS first.
