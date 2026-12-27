# Technical Decisions and Implementation Rationale

Preserves **why** each architectural decision was made and flags historical choices superseded during implementation. For live implementation, verification, and external acceptance status, see the **single canonical capability matrix** in [ProductionReadiness.md](ProductionReadiness.md#capability-matrix).

---

## Decision index

| # | Decision | Status pointer | Key rationale / note |
| --- | --- | --- | --- |
| 1 | Delivery order | [Capability matrix](ProductionReadiness.md#capability-matrix) | Pincode checks, native HI/TA replies, inbound Web Speech demo, and gated outbound voice pipeline (`backend/voice.py`, off by default) shipped. |
| 2 | Contract | [Capability matrix](ProductionReadiness.md#capability-matrix) | Exact anonymous eval routes behind `ENABLE_EVAL_HOOKS=true` (forced off in `AUTH_MODE=production`). Demo Basic Auth in demo mode; RBAC bearer auth in production. |
| 3 | Technology | **Historical** | Original note suggested React. Shipped console is zero-build static HTML/CSS/JS mounted at `/ui/` by FastAPI. |
| 4 | Sandbox contract | [Capability matrix](ProductionReadiness.md#capability-matrix) | Disposable sandbox tenant contract documented in [References.md](References.md). |
| 5 | Ingestion | [Capability matrix](ProductionReadiness.md#capability-matrix) | On-demand **Sync NDRs** (50/page, `next_page`, persisted checkpoints). Optional 60s poller off by default. |
| 6 | Quota | [Capability matrix](ProductionReadiness.md#capability-matrix) | `RateLimiter` (local) and `DatabaseRateLimiter` (`COORDINATOR_MODE=database`, `pg_advisory_xact_lock`, 25 RPM with 5 reserved interactive slots). |
| 7 | Writes | [Capability matrix](ProductionReadiness.md#capability-matrix) | Outbox entry committed atomically with `Idempotency-Key` and Fernet-sealed payload before POST. |
| 8 | Lost acknowledgments | [Capability matrix](ProductionReadiness.md#capability-matrix) | `GET`-before-retry, same key/payload up to 4 POSTs. Uncertain writes require matching state + operation-keyed timeline event for `SUCCEEDED_RECONCILED`. |
| 9 | Workers | [Capability matrix](ProductionReadiness.md#capability-matrix) | Durable outbox leasing with `FOR UPDATE SKIP LOCKED` on PostgreSQL, fencing tokens, lease reclaim, and no DB tx held across HTTP. |
| 10 | State ownership | [Capability matrix](ProductionReadiness.md#capability-matrix) | Deterministic state machine, `STOP` precedence, `conversations.version` CAS (`transition_conversation_cas()`). |
| 11 | Outcome policy | [Capability matrix](ProductionReadiness.md#capability-matrix) | Explicit confirmation (plus `CONFIRM <code>` on live WhatsApp), IST `today..+3` excluding Sunday, rechecked at dispatch. |
| 12 | Address and payment | [Capability matrix](ProductionReadiness.md#capability-matrix) | 6-digit + `valid` + `serviceable` check, shipment `address.city` fallback, explicit `has_city_conflict()` clarification. |
| 13 | Language & extraction | [Capability matrix](ProductionReadiness.md#capability-matrix) | Script hints + strict JSON (`classification-v2`), single-call Gemini/Groq → local rules. Template-only replies. See [ModelCard.md](ModelCard.md). |
| 14 | Opt-out & reminders | [Capability matrix](ProductionReadiness.md#capability-matrix) | Immediate `STOP` suppression across all states (normalized phone keys in `008`/`011`). Native WhatsApp adapter (`backend/whatsapp.py`) implemented behind flags pending external acceptance. |
| 15 | PII & guardrails | [Capability matrix](ProductionReadiness.md#capability-matrix) | `PRIVATE{n}TOKEN` masking, promise filters, `MultiFernet` rotation (`backend/crypto.py`), data-minimized `conversation_memory`. |
| 16 | Access | [Capability matrix](ProductionReadiness.md#capability-matrix) | Demo Basic Auth in `AUTH_MODE=demo`; tenant-scoped bearer RBAC (`viewer`, `operator`, `admin`, `service`) in `AUTH_MODE=production`. External IdP/SSO pending. |
| 17 | Metrics | [Capability matrix](ProductionReadiness.md#capability-matrix) | Distinct AWB metrics separating generated openings from receipt-confirmed contacts, terminal delivery denominators, and explicit missing-input cost reasons. |
| 18 | Observability | [Capability matrix](ProductionReadiness.md#capability-matrix) | Redacted JSON logging + `X-Correlation-ID` (`backend/logging_config.py`), worker and operational health endpoints. External alerting pending. |
| 19 | Infrastructure | **Historical** | Render free tier is already deployed ([Deployment.md](Deployment.md)). Cold start ~28s, warm ~109 ms. Free PostgreSQL expires after 30 days. |
| 20 | Acceptance | [Capability matrix](ProductionReadiness.md#capability-matrix) | Clean-checkout evaluation provenance ([`latest_summary.json`](../evals/results/latest_summary.json)) kept separate from live-model studies ([CustomerWorkflowValidation.md](CustomerWorkflowValidation.md), [memory-evaluation.md](memory-evaluation.md)). |

---

## Original pre-implementation rationale (reference)

Concise record of the design intent established prior to implementation:

- **Priority & scope (1–3):** Pincode serviceability and native HI/TA replies early; lightweight voice fallback later with consent/`STOP`/takeover checks; preserve exact eval contracts behind `ENABLE_EVAL_HOOKS=true`; adopt FastAPI + PostgreSQL + zero-build static HTML/CSS/JS (instead of React) for fast, dependency-light deploys.
- **TMS & reliability (4–9):** Verify sandbox behavior empirically; default to on-demand paginated sync (poller off); cap shared limiter at 25 RPM (5 reserved for interactive writes); commit outbox intents atomically with stable `Idempotency-Key`; reconcile lost ACKs via `GET` + operation-keyed timeline before retrying (max 4 POSTs); lease jobs with `FOR UPDATE SKIP LOCKED` and fencing tokens without holding DB transactions across HTTP.
- **Conversation & safety (10–15):** Deterministic state machine with CAS versioning and `STOP` precedence; explicit confirmation and IST `today..+3` excluding Sundays; 6-digit + `valid` + `serviceable` pincodes with city fallback/conflict checks; structured extraction with template-only replies; one reminder then Ops handoff; PII masking before model/telemetry boundaries with live messaging/retention gated.
- **Operations, metrics & rollout (16–20):** Server-side tenant isolation; explicit denominators separating scheduled reattempts from observed deliveries; redacted structured telemetry; Render demo with poller off; separate tracking for implemented, locally verified, live-sandbox verified, and externally accepted gates.
