# Technical decisions before implementation

The historical hackathon decisions below remain useful context. Production decisions and owner approvals are tracked in [Production readiness](ProductionReadiness.md) and the [implementation prompt](ProductionImplementationPrompt.md).

Status: recommendations for the hackathon, not established implementation facts. The [discovery note](discovery.md), [architecture](system_architecture.md), and [references](References.md) supply context. Validate sandbox capabilities before committing to any TMS-specific behavior. Record decision owner, date, evidence, alternatives, and consequences as choices are made.

## Priority and scope

1. **Delivery order.** Ship TMS pincode serviceability and native Hindi and Tamil script replies in M3 on Day 2. Ship a lightweight browser-callable Sarvam or Web Speech fallback for eligible non-responders on Day 4. Check consent, STOP and takeover before voice.
2. **Contract.** Preserve both eval routes and exact bodies. `ENABLE_EVAL_HOOKS=true` is their sole access gate. Apply simple demo authentication only to Ops Console routes and document the disposable Ops login in the README once configured.
3. **Technology.** FastAPI, PostgreSQL, React and a structured-output model are reasonable defaults. Pin tested dependencies and lock frontend dependencies. Choose versions based on verified support, free quotas and deployment compatibility. The proposed files in the architecture are a plan, not an existing implementation.

## TMS and reliability

4. **Sandbox contract.** Inspect real documentation and test isolated tenant behavior for auth, pagination, mutation schemas, errors, idempotency, opt-out and serviceability. Record responses with secrets and PII removed. Do not invent endpoints or assume headers are honored.
5. **Ingestion.** Default to **Sync NDRs** for paginated Ops sync and targeted eval/demo AWB fetches. Leave the optional 60-second poller off by default. Deduplicate and commit checkpoints with processed pages.
6. **Quota.** Share one limiter per TMS credential across processes and replicas. Use a conservative 25 requests per rolling minute, including reads, retries and serviceability calls, until sandbox tests establish the actual window. Prioritize customer writes and reconciliation over background polling, with bounded queues and starvation monitoring. A conventional token bucket with an initial burst does not necessarily enforce a strict rolling-minute limit. Respect `Retry-After` and timeouts.
7. **Writes.** Commit confirmation, state change and a unique outbox entry together. Persist a stable `Idempotency-Key` and the confirmed payload. Send that key on every POST, including the first. Serialize conflicting actions per shipment.
8. **Lost acknowledgements.** After any timeout or 5xx, GET the shipment. If the exact effect landed, mark `SUCCEEDED_RECONCILED`. For reattempts, compare `next_attempt.date` and `next_attempt.slot` and corroborate with the timeline. If absent, retry with backoff using the identical key and payload, up to four total POST attempts. Retry failed reads within deadline before another POST. Escalate after exhaustion or unresolved reads.
9. **Workers.** Use a durable outbox with lease expiry and bounded backoff with jitter. A database claim such as `FOR UPDATE SKIP LOCKED` can distribute queue work, but does not make external writes exactly once. See [PostgreSQL locking](https://www.postgresql.org/docs/current/sql-select.html). Reconcile after worker crashes. Avoid holding a database transaction across a network call.

## Conversation and safety

10. **State ownership.** Persist a deterministic state machine, version or lock each conversation and reject stale confirmations. New customer details invalidate a pending confirmation. A human takeover cancels pending AI sends and coordinates with in-flight writes. Define behavior for messages arriving during takeover and for handback.
11. **Outcome policy.** Require explicit confirmation for reattempt, address update, prepaid and return. Resolve relative dates using Asia/Kolkata and a recorded reference time. Validate today through three days ahead and exclude Sundays; offer only a valid date inside that window, or hand off if none exists. Never silently substitute a date. Confirm slot values and address fields against the actual TMS contract.
12. **Address and payment.** Require six digits and both TMS flags, `valid` and `serviceable`. Use the customer city or fallback to shipment `address.city`, because the live pincode response has no city. Ask if the fallback is absent or a conflict is known. Confirm the resolved city and use the fixed write defaults in [References](References.md). TMS owns payment links.
13. **Language and extraction.** Use script detection as a hint, not a complete language classifier. Support English, Hinglish, Devanagari Hindi and Tamil through representative tests. Constrain structured output, validate types and allowed values, and treat invalid or ambiguous output as a clarification or handoff. Fix model versions where possible and measure both models independently before enabling fallback.
14. **Opt-out and reminders.** Detect STOP before model invocation, persist suppression immediately and cancel pending sends and voice. Call the documented opt-out route and reconcile unknown outcomes without lifting suppression. Permit one acknowledgment. Schedule at most one reminder, then hand off to ops. Recheck consent, terminal state and takeover before dispatch. Agree on thresholds and opt-out scope with the owner.
15. **PII and guardrails.** Prefer data minimization and deterministic, context-aware masking before model and telemetry boundaries. Address and name detection is imperfect, so route uncertainty to a safe fallback and measure leakage. Validate replies with policy controls and safe templates, including multilingual cases. See [Security](Security.md).

## Operations, metrics and rollout

16. **Access.** Select a minimal authenticated demo access model for ops, with server-side authorization on every shipment and action. Avoid exposing real customer data through public demo links. Specify session, tenant and eval isolation before deployment.
17. **Metrics.** Agree denominators, time windows and source of truth for contacted, resolved, rescued, RTO rate, reattempt success, time to resolve and cost per rescue. A scheduled reattempt is not a confirmed delivery. Separate model, message, voice and infrastructure costs and mark estimates. Avoid division by zero and small-sample claims.
18. **Observability.** Use structured metadata, correlation IDs, safe error classes, queue age, rate-limit utilization, ambiguous writes and worker heartbeat. No prompt, raw message, credentials or unmasked address in logs. Set alert thresholds for the demo and document recovery.
19. **Infrastructure.** Leave the poller off by default so Neon can suspend and TMS quota stays available. Test cold and warm grader latency. Compare Koyeb if Render misses the deadline and pre-warm before grading if permitted. See [Deployment](Deployment.md).
20. **Acceptance.** Freeze a traceable set of layer, integration, 300-conversation and live deployment checks before implementing. Treat numeric targets as goals to measure, not guaranteed outcomes. See [Testing](Testing.md).

## Decisions requiring evidence

Test IST date rollover and budget bulk sync separately from eval. A seeded scan needs 40 page requests at 50 records per page, spanning more than one window at 25 RPM.

Confirm TMS endpoint shapes and idempotency semantics, tenant/key scope, authoritative read consistency, dataset rights and labels, opt-out semantics, live customer consent and retention, brand policies, provider data-use terms, reminder timing, voice feasibility, quota budgets, and evaluator access. Escalate unresolved external contracts rather than presenting assumptions as guarantees.
