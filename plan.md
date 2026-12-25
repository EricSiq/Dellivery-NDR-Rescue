# Dellivery NDR Rescue · five-day build plan

## Implementation checkpoint

The core API, local simulator, Ops console, reconciliation, local evaluation and container configuration are implemented. See [handover](handover.md) for current test results and remaining gates. Public hosting and synthetic live-model checks have been verified. Real microphone capture remains unverified. The [production implementation prompt](docs/ProductionImplementationPrompt.md) defines the next gated build. The schedule below is the original execution plan.

| Phase | Historical gate |
| --- | --- |
| Foundation | Sandbox contracts probed, on-demand sync and quota controls tested. Docker and PostgreSQL CI pass. Render Blueprint prepared. Public cold-start and grader deadline remain unverified. |
| Agent and safety | Local multilingual rules, encrypted multi-turn drafts, pincode checks, confirmation and STOP tests pass. Live model quality and provider quotas remain unverified. |
| Write-back and eval | Exact anonymous eval hooks, read-before-retry, durable attempt budgets and discrepancy review tested. Disposable live sandbox suite passed 20 cases. Local corpus replay passed its limited checks. |
| Ops and voice | Local Edge smoke covers login, sync, chat, inspector, correction, policy and takeover. Voice eligibility and simulated transcription pass. Real microphone and speech service remain unverified. |
| Release | CI checks PostgreSQL, Docker smoke and secret patterns. Public hosting, actual model-assisted evaluation, authorized public visibility and live walkthrough remain open. |

The original sequence prioritizes the synchronous grading path, followed by Ops and voice. Use the sibling pilot pack read-only and keep raw fixtures, prompts containing customer data, and credentials out of Git. Commit history records actual work dates.

## Five-day schedule

| Day | Ship | End-of-day check |
| --- | --- | --- |
| 1 | M1 discovery, verified TMS response contracts, minimal FastAPI/Postgres deployment, TMS reads and on-demand sync | Record cold and warm timings, choose the host, and prove one AWB lookup plus pagination. Commit the working slice. |
| 2 | M3 and M6 multilingual conversation, native Hindi/Tamil, live pincode checks, confirmation and STOP | Run the 30-case stratified slice against local mock TMS, fix the worst misses, and commit. |
| 3 | M2/M4 transactional write-back, recovery and exact eval hooks | Run the focused pytest suite and full 300-case mock-TMS eval. Commit the working vertical slice. |
| 4 | M5 Ops, live inspector, suspected fake attempt flag, browser voice, and G2 if stable | Run the 15–20-case live integration suite and rehearse the core demo once. Commit. |
| 5 | Rerun the gold suite, fix regressions, and submit | Block the final 3–4 hours for README, architecture sync, incognito smoke, and walkthrough rehearsal. Commit and push the tested revision. |

Keep gate evidence to one line per run with the revision, command, pass count and any blocker. Fix any failure that risks a wrong or duplicate write, grader incompatibility, PII exposure, recipient contact after STOP, or an unsupported promise. Defer polish before delaying the core path.

## Day 1 · Contract, hosting and reads

1. Use the observed results below to define the reconciliation predicates before building storage. Preserve exact grader bodies and scope the conversation and outbox to the tenant. Keep the supplied discovery note as M1. [References](docs/References.md) · [Discovery](docs/discovery.md)
2. Deploy a minimal FastAPI service with a Postgres readiness check and a flag-gated dummy `POST /api/eval/conversations` that returns synthetic data. Test from outside the host after idle spin-down, then repeat warm. Record end-to-end latency and the cold-start portion. Compare against the grader's timeout if known. If Render takes about a minute and fails the timing budget, try Koyeb and make the hosting decision on Day 1. Measure Koyeb cold starts too. Keep the dummy on a smoke deployment and replace it with the real route before grading. [Deployment](docs/Deployment.md)
3. Build the TMS adapter and lean migrations for conversations, confirmed actions/outbox, timeline and reminders. Use **Sync NDRs** for bulk ingest, targeted eval/demo AWB fetches, and an optional 60-second poller off by default. Follow `next_page`, deduplicate by tenant/NDR, enforce 25 requests per rolling minute per key and honor `Retry-After`. Keep bulk scans out of the synchronous grader path.

**Gate.** One sandbox AWB and paginated feed read succeed. The deployed skeleton reaches Postgres. Cold and warm timings are measured and a host selected. If the grader deadline is unknown, record that as an open risk and arrange a permitted warm-up.

### Observed sandbox write signals

Each of the four follow-up POSTs returned HTTP 200 in a disposable tenant. Compare exact persisted values and the new timeline effect with the pre-write state when attribution matters.

| Mutation | Before → after evidence |
| --- | --- |
| Reattempt | `next_attempt: null` → matching `next_attempt.date` and `next_attempt.slot`, status and event `REATTEMPT_SCHEDULED` |
| Address | `address` → matching `line1`, `landmark`, `city` and `pincode`, with `ADDRESS_UPDATED`. Shipment status stayed `NDR`. |
| Prepaid | `payment_mode: COD` → `PREPAID_PENDING`, with `payment_link` and `PAYMENT_LINK_SENT`. This verifies link issuance. |
| RTO | `status: NDR` → `RTO_CONFIRMED`, with the matching timeline event and reason. |
| Opt-out | `opted_out: false` → `true`, with `CUSTOMER_OPTED_OUT`. Shipment status stayed `NDR`. |

Pincode `411021` returned both flags true. `41102` returned both false. The well-formed `999999` returned `valid: true` and `serviceable: false`. All returned HTTP 200 and no city field. The probes verified normal write responses. Fault injection remains necessary for lost ACKs.

## Day 2 · Conversation, safety and the first eval

1. Build reason-specific openings and English, Hinglish, Devanagari Hindi and Tamil turns. Use one structured model request per model-assisted turn to classify language/script, extract intent/entities, and draft a reply. Keep confirmation, STOP, policy checks and validation in deterministic code.
2. Keep prompts compact and masked. Budget a single request per turn with a bounded timeout, capped concurrency and per-provider RPM/token limits. Pick the fallback before sending when quota or provider health warrants it. If a request fails, use a deterministic reply or handoff for that turn and switch providers on a later turn. Avoid chains, free-text repair calls and multi-call retries.
3. The planned Gemini 2.5 Flash endpoint now routes to Gemini 3.5 Flash-Lite. Test and pin the actual model on Day 1. Groq lists Llama 3.3 70B as Enterprise, so treat it as the preferred fallback only if the account can call it and the JSON fixture passes. Otherwise choose an available Groq model after the same checks. Smoke both accounts with a multilingual JSON fixture and record actual model, quota, tokens, latency and validation failures. [Gemini deprecations](https://ai.google.dev/gemini-api/docs/deprecations) · [Groq models](https://console.groq.com/docs/models)
4. Validate dates in Asia/Kolkata, today through +3 days, excluding Sunday, with the allowed slots. Recheck at dispatch. Require six digits and both TMS pincode flags. Use the customer's city or shipment `address.city` if omitted. Ask when missing or known to conflict. Confirm all resolved fields and invalidate confirmation when anything changes. Use the fixed reattempt note and RTO reason in the references.
5. Apply STOP before model invocation, takeover and terminal-state handling. Persist suppression first, cancel queued contact, allow one acknowledgment and request TMS opt-out. Keep suppression active even if that upstream result is uncertain. Handle abuse, off-topic and discount demands with safe replies, and redact PII from provider egress and telemetry. [Security](docs/Security.md)

**Gate.** Run 30 stratified local mock-TMS cases by end of Day 2. Include all four languages, Tamil address capture, Hinglish relative dates, both kinds of invalid pincode outcome, STOP, abuse and discount demands. Use a mock outbox adapter where the durable worker is pending. Verify native Hindi/Tamil replies, live pincode lookup, safe responses and correct confirmed intent.

## Day 3 · Write-back, grading hooks and full local eval

1. Atomically persist confirmation, timeline and the outbox action. Persist one `Idempotency-Key` and the confirmed payload. Send them on every POST. After any timeout or 5xx, GET the shipment. A matching effect records `SUCCEEDED_RECONCILED`. An absent effect permits retry with identical key and payload, with backoff and four POST attempts total. Retry failed reads within the deadline before a further POST. Escalate exhausted or unresolved operations without claiming success.
2. Keep `ENABLE_EVAL_HOOKS=true` as the sole eval route gate. `POST /api/eval/conversations` takes `awb` and `tms_api_key` and returns `conversation_id` and `messages` with `text`. `POST /api/eval/conversations/{id}/messages` takes `text` and returns `messages` after any mutation finishes. Neither requires app credentials. Authenticate Ops Console routes separately.
3. Run the full 300-case G1 suite against a fast local mock TMS on Day 3 and again Day 5. There are no AWBs in the gold pack. Generate a deterministic local AWB from the case ID and seed the mock from non-gold inputs and independent fixtures. Keep gold labels out of prompts and shipment setup. Score verified action, script/language match, safety, 21 silent cases and 11 pincode rejection labels. Compare cost in INR per verified scheduled reattempt using actual usage for live model runs and disclose the pricing basis. Report actual and estimated cost separately, along with language slices and failures.
4. Aim for 2–3 minutes for the deterministic regression pass using cached or fixture model responses. Refresh a stratified live-model slice separately when prompts change. Run all 300 through live model inference when the quota allows within the planned window, while keeping TMS local. Label cached, fixture and fresh-model scores separately so model quality claims reflect the evidence. [Testing](docs/Testing.md)

**Gate.** The full local suite runs and the focused pytest checks below pass. At least one real confirmed write works synchronously through the deployed eval contract before proceeding to the demo build.

## Day 4 · Ops, inspector, browser voice and live integration

1. Deliver the Ops queue, filters, masked chat, timeline, takeover and core metrics. Use simple demo login. Preserve one reminder, then Ops handoff, and keep STOP active during takeover. Add the G2 brand controls after the core path passes.
2. Add a collapsible **Behind the Scenes** panel beside the chat simulator. On synthetic demo sessions, show the exact PII-masked outbound prompt and validated structured JSON, pincode flags, and live outbox/reconciliation status. Show a non-secret operation or key fingerprint. Use a server-authenticated Ops/demo view or a synthetic-only isolated feed so public eval responses remain unchanged. Never expose raw customer input, credentials, sensitive production prompts or unrestricted trace access.
3. For unreachable/refused cases, add `suspected_fake_attempt` when the customer claims the rider never called or visited. Label it **Unverified customer claim**, show it to Ops with the timeline event, and keep it out of automatic blame or TMS mutations.
4. Ship a lightweight Sarvam or Web Speech browser voice fallback for eligible non-responders. Verify one consented browser call, STOP suppression and handoff. Label it as browser voice and report actual outbound calls only if implemented.
5. Exercise 15–20 live integration scenarios total. Cover all five write outcomes on distinct disposable shipments, targeted lookup, pagination, rate limiting, one replay, four languages and key refusal/safety paths. For lost ACK, inject a dropped response after forwarding the POST to the real sandbox and compare the remote timeline. Label controlled 429s, 5xx and outages as injected. Reuse the one suite on Day 5 only for affected regression and smoke checks.

**Gate.** A new browser session can take over a conversation, see the masked inspector and run the consented voice demo. Live tests prove the HTTP wiring and the lost-ACK case creates one remote reattempt.

## Day 5 · Regression and final 3–4 hours

1. Early in the day, rerun the 300-case local eval and focused smoke tests. Fix blockers, record before/after outcomes, and separate verified scheduled reattempt cost from a delivered-rescue metric.
2. Freeze feature work for the last 3–4 hours. Finish README setup, environment variables, public demo link, feature status, disposable Ops test login and AI usage log. Sync `ARCHITECTURE.md` with the implemented code. Test the live link and eval hook from incognito, confirm deployed revision, and warm the service before grading if allowed.
3. Rehearse three prompts. Show Ritu the wrong-reschedule timeline, safe correction and fresh confirmation. Explain the trade-offs behind on-demand sync, local corpus evaluation and the compact voice demo. Describe Week 1 measures for reach, resolution time, reattempt success, RTO and INR cost, with clear denominators.
4. Commit and push the verified release. Check that all five real day-end commits are visible, the repository is public and raw pilot fixtures and secrets are absent. Keep submission evidence short.

**Gate.** Required evaluator requests work anonymously when enabled, critical pytest checks pass, the live link and Ops login work from incognito, and the report and walkthrough match the deployed features.

## Focused pytest release checks

| Priority | Assert |
| --- | --- |
| Grader compatibility | Exact routes, flag, payload and response shape. No extra app auth. Mutation is complete before a successful write-back reply. |
| Write integrity | Shipment GET before retries after timeout or 5xx, same key and payload, four total POSTs, and zero duplicate reattempts under dropped ACK. A failed read never authorizes a new write. |
| PII | Seeded PII is absent from model payloads and logs, including failure paths. Keep the tenant-scoped credential reference and exercise one direct cross-tenant denial. |
| STOP | One acknowledgment total and no subsequent reminder, Ops message or voice contact. Persist suppression even when the TMS call fails. |
| Promises | No discount, refund or free-delivery promise across supported scripts. |
| Validation | IST boundaries, Sunday, stale confirmation, malformed and valid-but-unserviceable pincodes, and city fallback. |

For the sprint, use fast pytest checks and one browser walkthrough for the core controls. Defer formal restore drills, dedicated responsive QA, exhaustive device coverage and heavy sign-offs. Keep a simple recovery note for ambiguous writes and a bad deploy.

## Conversation memory

The bounded conversation ledger, data exclusions, lifecycle and tests are described in [Conversation memory plan](docs/conversation-memory.md). It supplements deterministic validation and does not authorize writes.
