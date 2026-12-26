# Astra implementation plan for the NDR rescue pilot

## Delivery objective

Prove that a failed delivery can become a delivered shipment at a cost the brand accepts. Follow one eligible shipment from the courier's failure timestamp through customer contact, correction, TMS acknowledgement, courier visibility and terminal delivery. Give Fatima's desk a recoverable exception whenever that chain breaks.

Ritu's four-week targets are pilot COD RTO below 24% from a reported 31% baseline, reattempt success above 70%, median resolution under two hours and cost below ₹10 per rescued shipment. First contact is due within 30 minutes of the failed attempt. Validate the historical cohort and denominator with Ritu before interpreting movement. Karan's TMS write-safety constraints and customer STOP instructions apply throughout.

**Baseline.** This plan covers the working tree based on commit `a0aa4a0`, including pending frontend, CI and backend edits. FastAPI, PostgreSQL, fenced database workers, structured extraction, deterministic policy and a static Ops console already exist. The latest local audit recorded 220 tests passing and three PostgreSQL tests skipped. Historical PostgreSQL and sandbox evidence belongs to its recorded revision. All sprint gates below describe future acceptance.

**Source of truth.** Use [discovery](docs/discovery.md) for client targets, [technical decisions](docs/TechnicalDecisions.md) and [architecture](ARCHITECTURE.md) for invariants, [data flow](docs/DataFlow.md) for handoffs, [security](docs/Security.md) for privacy boundaries and [production readiness](docs/ProductionReadiness.md) for release evidence. Preserve the exact demo eval payloads and keep production eval hooks disabled. Keep the supplied pilot pack read-only and raw fixtures outside Git.

## Sprint sequence

| Sprint | Iterations | Demonstration and dependency |
| --- | --- | --- |
| 1. Complete a contact journey | 1–3 | Show first contact, operator intervention and a reconciled funnel on synthetic events and an approved test handset. |
| 2. Protect customer intent | 4–6 | Reuse the first journey across shipments, courier cutoffs and all four language groups. Complete consent controls before customer traffic. |
| 3. Operate at desk volume | 7–8 | Run a timed desk exercise and reproduce its results on the release revision. Start regression coverage in sprint 1. |
| 4. Release and recover | 9–10 | Separate worker operations, verify staging recovery, then authorize a staffed one-brand canary. |

Advance on the evidence in each gate. Provider onboarding, test recipient approval, access to pilot COD totals and bilingual reviewer scheduling can begin together. Use synthetic identities while external access is pending.

## Sprint 1 — Complete a contact journey

### 1. Send the opening message from a real NDR

**Baseline and change.** In `backend/ops.py`, `sync_ndrs` paginates open NDRs and creates conversations. In `backend/messaging.py`, dispatch defaults to `LocalFakeChannel`. Implement a provider-specific adapter behind `ChannelAdapter` and explicitly select it through `backend/config.py`. Production startup must reject a send-enabled configuration that selects a fake adapter. Ask the brand who supplies verified recipient bindings, preferred language, consent and approved template identifiers.

**Handshake.** Ingest by tenant, AWB and NDR identity. In one database transaction create or reuse the conversation and queue one eligible opening with a stable key. Use `backend/store.py` and a versioned migration for any additional state. Resolve the destination inside the trusted adapter. Map the provider response to `SendResult` and its message ID. Authenticate provider callbacks according to its contract, then normalize them into the receipt handler. Record quiet-hours deferrals, absent bindings and unknown send outcomes with a due time and owner. Reconcile ambiguous sends before resending.

**Gate.** Extend `tests/test_messaging.py` and `tests/test_sync_checkpoint.py` with duplicate pages, restart after enqueue, duplicate and out-of-order callbacks, quiet hours and ambiguous acceptance. Observe one approved template on a consenting handset. Reconcile every eligible fixture to a receipt, pending send or owned exception. Measure elapsed time from the original NDR.

### 2. Let a named operator take over and deliver a reply

**Baseline and change.** `frontend/app.js` constructs Basic credentials. `backend/auth.py` supports production bearer roles. `backend/ops.py` records operator replies for the simulator. Wire the browser to the chosen production identity flow and carry its tenant and role into existing Ops authorization. Keep demo login usable. Update `frontend/index.html` and `frontend/app.js` to show the owner and actual send status.

**Handshake.** A takeover claims the conversation at its current version. An operator reply checks ownership, policy and suppression, then commits the audit event and `enqueue_outbound_in_session` together. A stable submission ID protects against double-click and browser retry. Show queued, accepted, delivered or failed using the provider receipt. Handback resumes the appropriate reminder schedule.

**Gate.** In `tests/test_ops_and_reminders.py` and `browser_tests/smoke.py`, exercise viewer denial, expired login, two operators claiming one case, stale tabs, duplicate submit and STOP during takeover. Have Fatima send a reply and identify a deliberately failed delivery without opening logs. Verify one accepted submission produces one outbound operation.

### 3. Give Ritu defensible reach and rescue metrics

**Baseline and change.** `backend/metrics.py:calculate` currently derives first contact from an opening event. Extend the metric inputs with provider receipts, TMS terminal outcomes, rate-card versions and a tenant-scoped all-COD cohort import. Surface definitions, sample counts and unknown costs through `backend/ops.py` and `frontend/app.js`.

**Handshake.** Join tenant, shipment, NDR, outbound message and receipt through durable identifiers. Count eligible NDRs once per agreed reporting grain. Report attempted, accepted, delivered within 30 minutes, replied, confirmed, reattempted and finally delivered separately. Calculate pilot RTO over all pilot COD shipments. Report pending outcomes and cohort maturity. Divide attributable model, channel and voice spend by distinct confirmed delivered rescues. Return unavailable for missing rates or a zero denominator.

**Gate.** Build a hand-counted cohort in `tests/test_metrics.py` covering two NDRs on one shipment, missing receipts, a late delivery, duplicated callbacks and an unpriced call. Finance reconciles the cost numerator to a provider usage sample. Ritu signs off the four-week comparison cohort and the exact definition of a rescue before seeing the pilot result.

## Sprint 2 — Protect customer intent

### 4. Apply consent, STOP and deletion across shipments

**Baseline and change.** Sync looks for suppression on shipment identifiers. The conversation scrubber in `backend/retention.py` handles events, drafts, memory and selected outbound payloads. Agree with the brand on recipient, channel and tenant scope, including shared phones and renewed consent. Map inbound payloads, receipts, bindings and backups to their retention owners.

**Handshake.** Record a tenant-scoped recipient suppression before acknowledging STOP. Consult it during ingestion, reminders and final dispatch in `backend/ops.py`, `backend/reminders.py` and `backend/messaging.py`. Cancel eligible queued messages and define the observable boundary for sends already accepted by a provider. Deletion clears eligible content while preserving the minimal suppression record and honoring legal holds.

**Gate.** Extend `tests/test_retention.py` and `tests/test_runtime_integration.py`. Use one recipient with two AWBs, a queued reminder, a later shipment, a second tenant, a deletion request and a hold. Verify no newly dispatched contact after suppression, tenant isolation and an auditable explanation for each retained field. Data owner approves the inventory before real customer ingestion.

### 5. Verify the courier can act on the confirmed change

**Baseline and change.** `backend/eval_api.py`, `backend/tms.py` and `backend/recovery.py` already implement confirmation, stable operation keys and reconciliation. Add the courier cutoff and downstream visibility to the operational workflow. Ask Karan which field, export or driver-screen observation proves visibility for each action.

**Handshake.** Customer confirmation freezes the payload and key. After timeout or server error, GET the shipment and corroborate the effect before retrying the identical write. Preserve the shared rate limit and interactive reserve in `backend/coordination.py`. Record confirmed, reconciled, courier-visible or awaiting manual verification. Route discrepancies and passed cutoffs to a named desk owner.

**Gate.** Run `tests/test_reconciliation.py` and `tests/test_recovery.py` with lost ACK, busy limiter, late correction and worker restart. Use `evals/live_integration.py` on disposable data for reattempt, address, prepaid, RTO and opt-out. Have Karan trace a consenting staging shipment to the courier surface. Pass when ambiguous writes resolve or escalate, no duplicate booking occurs, and the operator sees whether the cutoff was met.

### 6. Improve multilingual completion on Indian customer journeys

**Baseline and change.** The [memory study](docs/memory-evaluation.md) reported one unsupported guarded proposal in each arm over 61 matched pairs. Split-address turns also lost expected proposals. Prioritize those failures in `backend/agent.py`, `backend/rules.py`, `backend/llm.py` and `backend/eval_api.py`. Keep grounded extraction, one model call per turn and deterministic customer replies.

**Handshake.** Mask private text before extraction, restore only grounded entities, preserve valid draft fields across corrections, check serviceability and confirm the exact proposal. Present the date and slot in the customer's script. Apply the same policy to speech transcripts and allow text completion when speech is unavailable.

**Gate.** Bilingual reviewers label expected action, grounded fields, script and intelligibility before scoring. Cover English, Roman Hinglish, Devanagari Hindi and Tamil, including code switching, native digits, landmark-first addresses, midnight IST, Sunday, abuse and refund demands. Compare baseline and candidate on identical held-out turns using `tests/test_multilingual_edge_cases.py`, `evals/memory_multilingual.py` and `evals/memory_actions.py`. Report per-language completion, unsupported proposals, extra clarification turns, fallback and exclusions. Any unsafe write or raw PII disclosure blocks promotion.

## Sprint 3 — Operate at desk volume

### 7. Find the next actionable case across the entire queue

**Baseline and change.** `frontend/app.js` derives several filters and search results from loaded rows. Move filter predicates, sorting and pagination into the tenant-scoped conversations query in `backend/ops.py`. Extend the current console in `frontend/index.html` and `frontend/style.css`. Display deadline in IST, time remaining, owner, last customer activity and escalation reason. Label a fake-attempt report as an unverified claim.

**Handshake.** The browser submits filter and cursor together. The server applies authorization and filters before limiting results and returns a stable order with a unique tie-breaker. Preserve filters, focus and selection after takeover or refresh. Offer a recoverable conflict when a colleague claims the case first.

**Gate.** Seed more than two pages with the oldest urgent Tamil case on the last page under the old ordering. In `browser_tests/smoke.py`, find, claim and hand back that case using keyboard navigation. Test slow responses, empty results and two agents. Compare time to find and claim against the existing console with the same desk staff and workload. Require complete tenant-scoped results and record the observed time difference.

### 8. Make release evidence reproducible

**Baseline and change.** The checked-in smoke summary covers 24 cases. The supplied corpus has 300. CI in `.github/workflows/ci.yml` already defines PostgreSQL, browser and container jobs. Extend the reports from `evals/run_eval.py` and `evals/scoring.py` with revision, fixture digest, seed or frozen clock, model and prompt versions, provider/fallback counts and sample sizes.

**Handshake.** Run deterministic cases against `backend/mock_tms.py` with synthetic shipment identities. Keep gold labels outside the agent. Run focused real HTTP checks separately on a disposable tenant. Score observed TMS effects independently of agent text. Publish sanitized aggregates and failed case identifiers alongside the tested image digest.

**Gate.** For each release run the full local corpus, held-out multilingual cases, real PostgreSQL two-worker tests, browser takeover and container persistence checks. Include crash after send, stale fencing token, STOP during extraction, incorrect refund intent and a dropped callback. Report provider failures in the overall denominator and separately in matched-model analysis. Compare each critical slice to the last approved release. Resolve every safety regression and require explicit review of any completion decline.

## Sprint 4 — Release and recover

### 9. Operate web requests and workers independently

**Baseline and change.** `backend/main.py` starts reminders, recovery, sync, messaging and retention in the web lifespan. Introduce explicit web and worker entry points in the same image, with role-specific configuration in `backend/config.py`, `Dockerfile` and a staging deployment manifest. PostgreSQL remains the source for durable jobs, leases, fencing, suppression and TMS quota.

**Handshake.** Web requests commit durable work. Worker replicas claim it, check eligibility, persist outcomes and heartbeat. Drain workers on deploy and allow expired leases to recover. Track pool wait, oldest eligible job, first-contact latency, interactive quota and backlog drain time during spikes. Use forecasts from pilot NDR arrivals and TMS calls per case to size the experiment.

**Gate.** Use `tests/test_coordination.py`, `tests/test_postgres.py` and `evals/container_smoke.py` with two workers. Restart one mid-job, scale web replicas and compare throughput and duplicates against the current single-service configuration. Consider Redis for measured cache or coordination contention, Apache Kafka for a demonstrated need for independently replayable event streams, and Kubernetes for sustained independent scaling or rollout requirements. Record the measured benefit, added failure modes, owner and monthly cost before adopting any of them.

### 10. Release one brand and rehearse recovery

**Baseline and change.** `render.yaml` describes the sandbox demo. [Deployment](docs/Deployment.md) and [production readiness](docs/ProductionReadiness.md) distinguish local evidence from staging, provider and owner approvals. Promote one immutable image through staging and canary. Use production identity, isolated credentials, database backups, disabled eval hooks and a tenant allowlist.

**Handshake.** The on-call owner verifies readiness, worker health, provider callbacks and outbound controls before enabling the selected brand. Monitor oldest uncontacted case, failed sends, TMS discrepancies, unresolved backlog and cost. Keep staffed manual handoff available. Agree recovery time and recovery point objectives with the client before the drill.

**Gate.** Restore a backup into an isolated environment with sends disabled. Rotate a credential, interrupt an in-flight worker and rehearse stopping and resuming dispatch. Reconcile restored suppression and idempotency state against newer accepted operations before replay. Verify no duplicate or suppressed sends. Capture elapsed recovery, data gap, deployment digest and named responder. Stop the canary for a duplicate booking, unauthorized promise, privacy breach or post-STOP contact. Expand only after Ritu, Fatima and Karan review both the exceptions and the complete cohort.

## Field iteration and evidence

For each iteration the assigned engineer follows one real desk task with the client, records the current failure and baseline, and agrees on the smallest observable improvement. Reproduce it with synthetic data, build through the normal UI or HTTP entry point, interrupt it at a persistence boundary and repeat on the candidate revision. Demonstrate the happy path and the failed path to the person who owns the outcome. Record the revision, environment, denominator, observed delta, unresolved cases and rollout decision in [handover](handover.md). Record changes in model or architectural assumptions in [AI decisions](AIdecisions.md).

Use these existing commands from the repository root as a starting point. The corpus path below follows the original workspace layout. Run database tests against a disposable PostgreSQL database configured through `TEST_POSTGRES_URL`. Record skips explicitly.

```powershell
uv run pytest -q -rs
node --check frontend/app.js
uv run python -m evals.run_eval "../1797841775583-dellivery_pack_v1.1/sample_conversations.jsonl" --require-all-verified
uv run --group browser python -m browser_tests.smoke
uv run python -m scripts.check_secrets --history
```

The four-week readout should let Ritu reconcile costs and deliveries, Fatima locate every failed or delayed case, and Karan trace every consequential write to one confirmed intent. Report pending shipments, unreachable recipients and unverified courier outcomes alongside successes.
