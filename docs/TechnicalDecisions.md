# Technical decisions and implementation status

Status legend: **Implemented** (active in code & tested), **Partially implemented** (implemented behind a config flag or awaiting an external provider/approval), **Historical** (superseded by the actual build), **Planned** (not yet built). See [ARCHITECTURE.md](../ARCHITECTURE.md), [ProductionReadiness.md](ProductionReadiness.md), and [handover.md](../handover.md) for verified evidence.

## Status matrix

| # | Decision | Status | Actual implementation / remaining gap |
| --- | --- | --- | --- |
| 1 | Delivery order | **Implemented** | Pincode checks, native HI/TA replies, and browser Web Speech demo shipped. Outbound PSTN calling is not implemented. |
| 2 | Contract | **Implemented** | Exact anonymous eval routes behind `ENABLE_EVAL_HOOKS=true` (forced off in `AUTH_MODE=production`). Demo Basic Auth on Ops in demo mode; RBAC bearer auth in production mode. |
| 3 | Technology | **Historical** | Original note suggested React. The shipped console is zero-build static HTML/CSS/JS mounted at `/ui/` by FastAPI (see `docs/UIUXDesign.md`). |
| 4 | Sandbox contract | **Implemented** | Verified against disposable sandbox tenant (`docs/References.md`). |
| 5 | Ingestion | **Implemented** | On-demand **Sync NDRs** (50/page, `next_page`, persisted checkpoints). Optional 60s poller off by default. |
| 6 | Quota | **Implemented** | `RateLimiter` (demo/local) and `DatabaseRateLimiter` (`COORDINATOR_MODE=database`, `pg_advisory_xact_lock`, 25 RPM with 5 reserved interactive slots). All TMS callers in `eval_api.py`, `ops.py`, and `recovery.py` route through `get_limiter()`. |
| 7 | Writes | **Implemented** | Outbox entry persisted atomically with `Idempotency-Key` and Fernet-sealed payload before POST. |
| 8 | Lost acknowledgments | **Implemented** | GET-before-retry, same key/payload up to 4 POSTs. Uncertain writes require matching shipment state and an operation-keyed timeline event for `SUCCEEDED_RECONCILED`; insufficient evidence requires review. |
| 9 | Workers | **Implemented** | Durable outbox leasing with `FOR UPDATE SKIP LOCKED` on PostgreSQL, fencing tokens, lease expiry reclaim, and no DB tx held across HTTP in `recovery.recover_one_fenced()` (`COORDINATOR_MODE=database`). |
| 10 | State ownership | **Implemented** | Deterministic state machine, `STOP` precedence, and `conversations.version` CAS (`transition_conversation_cas()`) enforced on confirmation, `take_over_locked`, `handback`, and `reminders.advance()`. |
| 11 | Outcome policy | **Implemented** | Explicit confirmation, IST `today..+3` excluding Sunday, rechecked at dispatch. |
| 12 | Address and payment | **Implemented** | 6-digit + `valid` + `serviceable` check, shipment `address.city` fallback, and **explicit known city conflict check** (`has_city_conflict()`) returning `city_conflict` clarification when pincode response carries a conflicting city. |
| 13 | Language and extraction | **Implemented** | Script hints + structured JSON (`classification-v2`), Gemini → Groq → local rules. Template-only replies. Live Groq Enterprise access remains unverified. |
| 14 | Opt-out and reminders | **Partially implemented** | `STOP` suppression persisted immediately across all states. `reminders.advance()` uses atomic `version`-guarded conditional updates (safe across workers) and conditionally enqueues to `outbound_messages` when `OUTBOUND_MESSAGING_ENABLED=true`. Real WABA/SMS BSP delivery and approval remain pending. |
| 15 | PII and guardrails | **Implemented** | `PRIVATE{n}TOKEN` masking, promise filters, `MultiFernet` key rotation (`backend/crypto.py`), and data-minimized `conversation_memory`. Legal/data-owner sign-off for real customer data remains pending. |
| 16 | Access | **Partially implemented** | Demo Basic Auth in `AUTH_MODE=demo`; tenant-scoped bearer RBAC (`viewer`, `operator`, `admin`, `service`) in `AUTH_MODE=production`. External IdP/SSO integration remains pending. |
| 17 | Metrics | **Implemented** | Distinct AWB metrics, terminal delivery rate denominators, SLA and estimated cost bases (`backend/metrics.py`). Pilot RTO requires full COD denominator. |
| 18 | Observability | **Implemented** | Redacted JSON logging + `X-Correlation-ID` (`backend/logging_config.py`) and tenant-scoped `GET /api/ops/health/workers`. External alerting/on-call wiring remains pending. |
| 19 | Infrastructure | **Historical** | Render free tier is already deployed (`docs/Deployment.md`). Cold start ~28s, warm ~109 ms. Free PostgreSQL expires after 30 days. |
| 20 | Acceptance | **Partially implemented** | 200+ local & real PostgreSQL 16 tests, 300-case deterministic replay, 20-case sandbox integration, and secret scan pass. Staging DR drill, live BSP trial, and independent security review remain pending. |

---

## Original pre-implementation rationale (reference)

The notes below preserve the original design intent before implementation. Refer to the status matrix above and [ARCHITECTURE.md](../ARCHITECTURE.md) for current behavior.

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
20. **Acceptance.** Track implemented, locally tested, PG-verified, staging-verified, and production-approved gates separately in [ProductionReadiness.md](ProductionReadiness.md).
