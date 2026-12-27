# Implemented architecture

The [production readiness assessment](docs/ProductionReadiness.md) separates implemented and locally verified coordination, messaging, identity and retention from external acceptance. Real messaging, customer data use and production traffic remain gated.

## System diagram

```mermaid
flowchart LR
    TMS["Mock / Sandbox TMS API (30 RPM, paginated, 5xx)"]
    UI["Ops Console & Chat Simulator (/ui/, static HTML/CSS/JS)"]
    EVAL["Automated Grader (/api/eval/conversations*)"]
    API["FastAPI App (backend/main.py, SecurityHeadersMiddleware)"]
    ORCH["Orchestrator (eval_api.py, ops.py, explain.py, policy.py)"]
    AGENT["Agent & Safety (agent.py: PRIVATE{n}TOKEN, templates, rules.py)"]
    LLM["LLM Adapter (llm.py: Gemini -> Groq -> Local Rules)"]
    BG["Background Workers (recovery.py, reminders.py, sync_ndrs)"]
    DB[("SQLAlchemy DB (PostgreSQL / SQLite)")]

    EVAL --> API
    UI --> API
    API --> ORCH
    ORCH --> AGENT
    AGENT --> LLM
    ORCH --> DB
    ORCH --> TMS
    BG --> DB
    BG --> TMS
```

## Data model

| Table | Primary Key | Purpose | Encrypted / Masked Fields |
| --- | --- | --- | --- |
| `conversations` | `id` | Workflow state, tenant/AWB/NDR link, `brand`, `reason_code`, `suppressed`, `suspected_fake_attempt`, `reminder_sent`, `ndr_at`, audit events | `credential` (Fernet), `pending` payloads/drafts (Fernet), event `transcript_sealed` (Fernet), default `events` masked |
| `tms_outbox` | `key` (SHA-256) | Idempotent TMS write intent, attempt count, reconciliation status (`PENDING`, `IN_FLIGHT`, `SUCCEEDED`, `SUCCEEDED_RECONCILED`, `NEEDS_REVIEW`, `DEAD_LETTER`, `CANCELLED`), `next_attempt_at` | `payload` (Fernet-encrypted JSON) |
| `conversation_memory` | `id` | Privacy-minimized workflow snapshot ledger with 7-day default TTL and tenant-scoped delete | Allow-listed vocab fields & address-field presence flags only (no raw text/values) |
| `brand_configs` | `(tenant_id, brand)` | Per-brand `tone`, `allowed_actions`, and `allowed_languages` guardrails | Non-PII configuration |
| `shipment_observations` | `(tenant_id, awb)` | Cached TMS delivery status (`DELIVERED`, `RTO_CONFIRMED`, etc.) for honest outcome metrics | Non-PII status string + timestamp |
| `sync_checkpoints` | `tenant_id` | Paginated NDR sync cursor (`next_page`, `processed`, `state`) for crash/restart recovery | Non-PII cursor metadata |

## Request path

The FastAPI application in `backend/main.py` serves the static console and the API. The anonymous eval routes are mounted only behind the `ENABLE_EVAL_HOOKS` check. Ops routes require HTTP Basic authentication and are scoped to the configured demo TMS key. The public eval response contains the documented message fields.

1. `eval_api.start` reads the shipment and NDR, checks local suppression and the TMS opt-out flag, then creates or resumes a queued conversation.
2. `eval_api.message` serializes turns by conversation and shipment within the process using locks retained while in use. STOP is handled first and persists suppression across conversations for the same tenant and AWB.
3. `agent.py` supplies language hints, tokenization, deterministic validation and safe reply templates. `llm.py` makes at most one structured provider request per turn. Gemini is preferred and Groq is selected when capacity or cooldown requires it. Local rules handle missing or unavailable providers.

The model extracts classification and entities. Customer replies use templates. Provider requests separate system instructions and masked customer input, and record the model and prompt versions when usage is available. Model-proposed delivery days must match the local parser against the customer's original text. Unrecognized date expressions require clarification. The allowlist masks unknown words, but an allowed word can also be a person's name or an address component.
4. Address updates require a valid, serviceable pincode and a city from the customer or shipment. A confirmed action is checked against the current brand policy. Reattempt dates are validated in IST, excluding Sundays.
5. The application persists the confirmed payload and a stable operation key in the outbox before calling the TMS. An ambiguous write triggers a shipment read. A matching effect records `SUCCEEDED_RECONCILED`; otherwise the same key and payload can be retried up to four times. Reattempts check for an existing booking before dispatch. A mismatched acknowledged effect goes to human review.

## Storage and recovery

The conversation ledger stores minimal, validated workflow snapshots and address-field presence flags. It does not store customer text, address values, pincodes, names, contact details or model responses. A bounded, tenant-scoped latest snapshot may be supplied to the model as untrusted context. The [memory design](docs/conversation-memory.md) documents retention, deletion, pseudonymous metadata and the limits of this approach.

`store.py` defines SQLAlchemy tables for conversations, outbox operations and brand policy. Credentials, pending action payloads and full transcripts are encrypted with the configured Fernet key. The default timeline stores masked customer text, safe replies, proposals, confirmations, write outcomes, state changes and usage metadata. Address summaries contain field names only. An authenticated, tenant-scoped transcript view decrypts messages on request and records access. The initial schema is managed through forward-only versioned migrations `001`–`012` in `backend/migrations.py` on startup.

`recovery.py` checks incomplete outbox operations on startup and after transient failures. It reads the TMS before retrying, rechecks policy and date validity, and preserves the attempt budget. Exhausted or permanently rejected operations require operator review. The Ops console also provides a manual recovery action.

`reminders.py` schedules one reminder after 15 minutes and a handoff after 30 minutes of silence. Timers resume from persisted timestamps on startup. These are local timeline events for the simulator. A production chat channel and delivery receipts are still required for real outreach.

## Operations

`ops.py` provides on-demand NDR sync, queue filtering, takeover, operator replies, handback, policy editing, metrics and the simulator. The authenticated simulator can inspect the masked prompt, validated output, pincode flags and outbox status. Refresh outbox status on demand without continuous database polling. An unverified customer claim about a missed rider visit is flagged for review.

Sync checkpoints are committed with each page. The optional 60-second poller is off by default and skips overlapping syncs. Human takeover prevents new automated writes. A correction is verified against TMS state before a discrepancy is marked resolved.

The outcome refresh reads up to 50 resolved shipments per run and stores their latest TMS status. Metrics deduplicate AWBs and distinguish scheduled attempts, confirmed returns and observed deliveries. Estimated costs require configured rates and exclude untracked voice spend.

The UI in `frontend/` uses static HTML, CSS and JavaScript. Browser speech recognition is opt-in and sends a reviewed transcript through the same chat path. Speech availability and language support depend on the browser.

## Limits

The free-tier demo runs one combined application process (`PROCESS_ROLE=combined`, `COORDINATOR_MODE=local`), where locks, TMS rate limits, provider quotas and scheduled tasks are process-local. For multi-replica deployments, `PROCESS_ROLE=web|worker` with `COORDINATOR_MODE=database` and PostgreSQL enables advisory locks, `SKIP LOCKED` leases, fencing tokens, shared rate limiting and CAS versioning (see `backend/coordination.py` and [production readiness](docs/ProductionReadiness.md)). A suspended host can delay reminders and recovery until wake-up. The synthetic local TMS is in memory and resets on restart.

Use PostgreSQL and managed secrets for hosted persistence. Forward-only migrations `001`–`012` are implemented in `backend/migrations.py`. A production rollout still needs approved backup/rollback drills, retention and access controls, live messaging acceptance, and provider/data-owner approval.

## Verification

The pytest suite covers API contracts, safety, tenant access, policy, reminders and reconciliation. `evals.run_eval` replays the external corpus against a local TMS using a fixed IST date. `evals.live_integration` creates a disposable tenant for opt-in live write verification. The two suites serve different purposes and their results must be reported separately.
