# Explainability for the Ops Console

Read-only decision explanations grounded in recorded events and deterministic policy outcomes. Explainability never alters the customer-facing decision path and never presents model-generated text as authoritative reasoning.

---

## Design principles

1. **Decision timeline:** Concise, actor-coded sequence (`ndr_ingested` → `turn` → `action_proposed` → `policy_outcome` → `customer_confirmation` → `write_result` / `write_discrepancy`). Masked by default; links each step to its source event, timestamp, and status.
2. **Policy outcome:** Shows the rule, result, active policy version, rejected input value (e.g., Sunday date or unserviceable pincode), and deterministically validated alternatives — never raw prompts or credentials.
3. **Uncertainty and handoff:** Explains why automation paused (ambiguous date, unavailable serviceability check, model fallback, unsafe output, or write discrepancy) with the next permitted operator action and evidence.
4. **Outcome provenance:** Separates **Requested**, **Confirmed**, **Submitted**, **Verified**, and **Delivered**, linking each TMS observation timestamp (`observed_at`). A scheduled reattempt is not proof of delivery; suspected fake attempts are flagged as unverified claims for review.
5. **Evaluation breakdown:** Displays aggregate accuracy, sample count, and errors sliced by language and reason code with evaluation version, exclusions, and small-sample caveats. See [Google's data analysis guidance](https://developers.google.com/machine-learning/guides/good-data-analysis).

> **No fake confidence meters:** Do not display raw LLM self-scores as probabilities. Any confidence metric requires calibration on a held-out labeled set ([probability calibration](https://scikit-learn.org/stable/modules/calibration.html)).

---

## Outcome provenance flow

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

## Implemented walkthrough

1. **Wrong-slot discrepancy:** Enable the local wrong-slot fault in the simulator, request a reattempt, and confirm it. Automation enters `HUMAN_TAKEOVER` with expected vs. observed slots recorded. Click **Explain decision**, repair the local synthetic booking, and verify TMS state — the original discrepancy remains intact and `outcome_provenance` includes `observed_at`.
2. **Guardrail overrides & fallback transparency:** Send `"Deliver in eight days morning"` (or an instruction override / refund demand). The explanation displays structured `guardrail_override` events (`rule`, `model_value`, `enforced`), `fallback_reason` (`no_key`, `model_unavailable`, `local_safety`), `policy_outcome` with valid non-Sunday IST `alternatives`, `policy_snapshot`, and `handoff.uncertainty_notes`.
3. **Evaluation breakdown:** Expand **AI evaluation breakdown & guardrails** under **Pilot outcomes** to view live tenant fallback/guardrail/discrepancy counts alongside the checked-in `evals/results/latest_summary.json` slice (language, reason code, error taxonomy, version, exclusions, and small-sample caveats).

Live corrections require an authorized operator to resolve the booking in the real TMS before verifying.
