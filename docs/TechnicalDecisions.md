# Technical decisions and implementation rationale

For current implementation status, local verification, live sandbox verification, and remaining external acceptance gates, see the **single canonical capability matrix** in [ProductionReadiness.md](ProductionReadiness.md#capability-matrix). This document preserves **why** each architectural decision was made and notes historical choices that were superseded during implementation.

| # | Decision | Status pointer | Key rationale / note |
| --- | --- | --- | --- |
| 1 | Delivery order | See [capability matrix](ProductionReadiness.md#capability-matrix) | Pincode checks, native HI/TA replies, and inbound browser Web Speech demo shipped. Outbound PSTN calling is not implemented. |
| 2 | Contract | See [capability matrix](ProductionReadiness.md#capability-matrix) | Exact anonymous eval routes behind `ENABLE_EVAL_HOOKS=true` (forced off in `AUTH_MODE=production`). Demo Basic Auth in demo mode; RBAC bearer auth in production mode. |
| 3 | Technology | **Historical** | Original note suggested React. Shipped console is zero-build static HTML/CSS/JS mounted at `/ui/` by FastAPI (see `frontend/` and `ARCHITECTURE.md`). |
| 4 | Sandbox contract | See [capability matrix](ProductionReadiness.md#capability-matrix) | Disposable sandbox tenant contract documented in `docs/References.md`. |
| 5 | Ingestion | See [capability matrix](ProductionReadiness.md#capability-matrix) | On-demand **Sync NDRs** (50/page, `next_page`, persisted checkpoints). Optional 60s poller off by default. |
| 6 | Quota | See [capability matrix](ProductionReadiness.md#capability-matrix) | `RateLimiter` (local) and `DatabaseRateLimiter` (`COORDINATOR_MODE=database`, `pg_advisory_xact_lock`, 25 RPM with 5 reserved interactive slots). |
| 7 | Writes | See [capability matrix](ProductionReadiness.md#capability-matrix) | Outbox entry persisted atomically with `Idempotency-Key` and Fernet-sealed payload before POST. |
| 8 | Lost acknowledgments | See [capability matrix](ProductionReadiness.md#capability-matrix) | GET-before-retry, same key/payload up to 4 POSTs. Uncertain writes require matching state and operation-keyed timeline event for `SUCCEEDED_RECONCILED`. |
| 9 | Workers | See [capability matrix](ProductionReadiness.md#capability-matrix) | Durable outbox leasing with `FOR UPDATE SKIP LOCKED` on PostgreSQL, fencing tokens, lease expiry reclaim, no DB tx across HTTP. |
| 10 | State ownership | See [capability matrix](ProductionReadiness.md#capability-matrix) | Deterministic state machine, `STOP` precedence, `conversations.version` CAS (`transition_conversation_cas()`). |
| 11 | Outcome policy | See [capability matrix](ProductionReadiness.md#capability-matrix) | Explicit confirmation (plus `CONFIRM <code>` on live WhatsApp), IST `today..+3` excluding Sunday, rechecked at dispatch. |
| 12 | Address and payment | See [capability matrix](ProductionReadiness.md#capability-matrix) | 6-digit + `valid` + `serviceable` check, shipment `address.city` fallback, explicit `has_city_conflict()` clarification. |
| 13 | Language and extraction | See [capability matrix](ProductionReadiness.md#capability-matrix) | Script hints + structured JSON (`classification-v2`), Gemini → Groq → local rules. Template-only replies. See [ModelCard.md](ModelCard.md). |
| 14 | Opt-out and reminders | See [capability matrix](ProductionReadiness.md#capability-matrix) | Immediate `STOP` suppression across all states (normalized phone keys in `008`/`011`). Native WhatsApp adapter (`backend/whatsapp.py`) is implemented behind flags; approved templates and handset delivery await external acceptance. |
| 15 | PII and guardrails | See [capability matrix](ProductionReadiness.md#capability-matrix) | `PRIVATE{n}TOKEN` masking, promise filters, `MultiFernet` rotation (`backend/crypto.py`), data-minimized `conversation_memory`. |
| 16 | Access | See [capability matrix](ProductionReadiness.md#capability-matrix) | Demo Basic Auth in `AUTH_MODE=demo`; tenant-scoped bearer RBAC (`viewer`, `operator`, `admin`, `service`) in `AUTH_MODE=production`. External IdP/SSO remains pending. |
| 17 | Metrics | See [capability matrix](ProductionReadiness.md#capability-matrix) | Distinct AWB metrics separating generated openings from receipt-confirmed contacts, terminal delivery rate denominators, and explicit missing-input cost reasons (`backend/metrics.py`). |
| 18 | Observability | See [capability matrix](ProductionReadiness.md#capability-matrix) | Redacted JSON logging + `X-Correlation-ID` (`backend/logging_config.py`), worker and operational health endpoints. External alerting pending. |
| 19 | Infrastructure | **Historical** | Render free tier is already deployed (`docs/Deployment.md`). Cold start ~28s, warm ~109 ms. Free PostgreSQL expires after 30 days. |
| 20 | Acceptance | See [capability matrix](ProductionReadiness.md#capability-matrix) | Tracked with clean-checkout evaluation provenance (`evals/results/latest_summary.json`) and separate live-model studies (`docs/CustomerWorkflowValidation.md`, `docs/memory-evaluation.md`). |

---

## Original pre-implementation rationale (reference)

The notes below preserve the original design intent before implementation.

### Priority and scope

1. **Delivery order.** Ship TMS pincode serviceability and native Hindi and Tamil script replies in M3 on Day 2. Ship a lightweight browser-callable Sarvam or Web Speech fallback for eligible non-responders on Day 4. Check consent, STOP and takeover before voice.
2. **Contract.** Preserve both eval routes and exact bodies. `ENABLE_EVAL_HOOKS=true` is their sole access gate in demo mode. Apply simple demo authentication only to Ops Console routes and keep production mode separate (`AUTH_MODE=production`).
3. **Technology.** FastAPI and PostgreSQL were adopted. The console shipped as static HTML/CSS/JS instead of React to keep builds zero-dependency and fast on Render.

### TMS and reliability

4. **Sandbox contract.** Inspect real documentation and test isolated tenant behavior for auth, pagination, mutation schemas, errors, idempotency, opt-out and serviceability.
5. **Ingestion.** Default to **Sync NDRs** for paginated Ops sync and targeted eval/demo AWB fetches. Leave the optional 60-second poller off by default.
6. **Quota.** Share one limiter per TMS credential across processes and replicas (`DatabaseRateLimiter` when `COORDINATOR_MODE=database`). Cap at 25 requests per rolling minute with 5 slots reserved for interactive traffic.
7. **Writes.** Commit confirmation, state change and a unique outbox entry together. Persist a stable `Idempotency-Key` and the confirmed payload.
8. **Lost acknowledgements.** After any timeout or 5xx, GET the shipment. Require matching state and an operation-keyed timeline event to mark the write `SUCCEEDED_RECONCILED`. Retry absent effects with the identical key and payload, up to four total POST attempts. Escalate insufficient or conflicting evidence.
9. **Workers.** Use durable outbox leases with `FOR UPDATE SKIP LOCKED`, fencing tokens and bounded backoff. Avoid holding a database transaction across a network call.

### Conversation and safety

10. **State ownership.** Persist a deterministic state machine, enforce optimistic `version` CAS on transitions, reject stale confirmations, and preserve human takeover and `STOP` precedence.
11. **Outcome policy.** Require explicit confirmation for reattempt, address update, prepaid and return. Validate today through +3 days in Asia/Kolkata excluding Sundays.
12. **Address and payment.** Require six digits and both TMS flags (`valid`, `serviceable`). Use customer city or shipment `address.city` fallback; clarify if missing or if the pincode source reports a conflicting city.
13. **Language and extraction.** Support English, Hinglish, Devanagari Hindi and Tamil through representative tests. Constrain structured output and use deterministic safe templates for replies.
14. **Opt-out and reminders.** Detect STOP before model invocation, persist suppression immediately, allow one acknowledgment, and schedule at most one reminder then hand off to Ops.
15. **PII and guardrails.** Minimize and mask PII before model and telemetry boundaries. Keep real messaging, retention deletion, and production data gated behind owner approval.

### Operations, metrics and rollout

16. **Access.** Enforce server-side authorization and tenant isolation on every resource.
17. **Metrics.** Keep explicit denominators and separate scheduled reattempts from confirmed deliveries.
18. **Observability.** Structured metadata, correlation IDs, redacted logs, worker health, and zero raw PII/credentials in telemetry.
19. **Infrastructure.** Render is deployed for the sandbox demo; keep poller off by default.
20. **Acceptance.** Track implemented, locally tested, live-sandbox-verified, and externally-accepted gates separately in the [canonical capability matrix](ProductionReadiness.md#capability-matrix).
