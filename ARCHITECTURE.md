# Implemented architecture

The [production readiness assessment](docs/ProductionReadiness.md) separates implemented and locally verified coordination, messaging, identity and retention from external acceptance. Real messaging, customer data use and production traffic remain gated.

## System diagram

```mermaid
flowchart LR
    EVAL["Automated Grader (/api/eval/conversations*)"] --> API
    UI["Ops Console & Chat Simulator (/ui/, HTML/CSS/JS)"] --> API
    WA["WhatsApp / Gateway Webhooks (Disabled by Default)"] -.-> API

    subgraph APP["FastAPI Service (combined demo or web + worker)"]
        API["main.py (Auth, RBAC, Security Headers, CSP)"]
        ORCH["Orchestrator (eval_api.py, ops.py, policy.py)"]
        SAFE["Safety & PII Vault (agent.py, rules.py, explain.py)"]
        LLM["Single-Call Adapter (llm.py: Gemini or Groq)"]
        BG["Workers (recovery.py, reminders.py, retention.py)"]
        API --> ORCH
        ORCH --> SAFE
        SAFE -->|"Masked prompt"| LLM
        ORCH --> BG
    end

    COORD["coordination.py (PG Advisory Locks, SKIP LOCKED, CAS)"]
    DB[("PostgreSQL 16 / SQLite (Migrations 001-012)")]
    TMS["Dellivery TMS API (Mock or Sandbox, 25 RPM Cap)"]

    ORCH --> COORD
    BG --> COORD
    COORD --> DB
    ORCH --> TMS
    BG --> TMS
```

## Conversation lifecycle

`STOP` is checked before every state and takeover gate so customer opt-out always wins. Automated writes pause immediately into `HUMAN_TAKEOVER` on operator intervention, silence handoff, or a TMS write discrepancy.

```mermaid
stateDiagram-v2
    [*] --> QUEUED: NDR ingested
    QUEUED --> AWAITING_CUSTOMER: Opening generated
    AWAITING_CUSTOMER --> COLLECTING_DETAILS: Request missing details
    COLLECTING_DETAILS --> AWAITING_CONFIRMATION: Valid proposal built
    AWAITING_CUSTOMER --> AWAITING_CONFIRMATION: Complete valid request
    AWAITING_CONFIRMATION --> COLLECTING_DETAILS: Customer edits details
    AWAITING_CONFIRMATION --> CLOSED_POLITELY: Customer declines
    AWAITING_CONFIRMATION --> WRITING_TO_TMS: Explicit confirm + outbox commit
    WRITING_TO_TMS --> RESOLVED: SUCCEEDED or SUCCEEDED_RECONCILED
    WRITING_TO_TMS --> HUMAN_TAKEOVER: NEEDS_REVIEW or write_discrepancy
    AWAITING_CUSTOMER --> HUMAN_TAKEOVER: Silence handoff or takeover
    COLLECTING_DETAILS --> HUMAN_TAKEOVER: Silence handoff or takeover
    AWAITING_CONFIRMATION --> HUMAN_TAKEOVER: Takeover
    HUMAN_TAKEOVER --> COLLECTING_DETAILS: Operator handback
    HUMAN_TAKEOVER --> RESOLVED: Discrepancy verified in TMS
    QUEUED --> OPTED_OUT: STOP
    AWAITING_CUSTOMER --> OPTED_OUT: STOP
    COLLECTING_DETAILS --> OPTED_OUT: STOP
    AWAITING_CONFIRMATION --> OPTED_OUT: STOP
    WRITING_TO_TMS --> OPTED_OUT: STOP (reconcile accepted writes)
    HUMAN_TAKEOVER --> OPTED_OUT: STOP
    RESOLVED --> OPTED_OUT: STOP
    CLOSED_POLITELY --> OPTED_OUT: STOP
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

## Trade-offs and limits

| Choice | Alternative considered | Why this trade-off was chosen |
| --- | --- | --- |
| Zero-build static HTML/CSS/JS (`/ui/`) | React + bundler | Zero build step, zero external CDNs, fast Render deploys, easy auditability |
| Structured LLM extraction + static multilingual templates | Free-text LLM replies | Eliminates unauthorized discount/refund promises and prompt-injection drift |
| Single-call provider selection (Gemini or Groq → local rules) | Parallel/chained multi-LLM retries | Bounded latency/cost (8s timeout, 60s cooldown); predictable fallback behavior |
| Combined free-tier demo (`COORDINATOR_MODE=local`) with DB-coordinated split mode implemented (`COORDINATOR_MODE=database`) | Always-on multi-service cluster | Keeps sandbox demo free while preserving PG16 advisory locks, `SKIP LOCKED` leases, fencing tokens, and CAS for production |
| Reject Sundays / ambiguous dates and ask clarification | Auto-shift to next valid day | Avoids silently scheduling a delivery slot the customer did not confirm |

The free-tier demo runs one combined application process (`PROCESS_ROLE=combined`, `COORDINATOR_MODE=local`), where locks, TMS rate limits, provider quotas and scheduled tasks are process-local. For multi-replica deployments, `PROCESS_ROLE=web|worker` with `COORDINATOR_MODE=database` and PostgreSQL enables advisory locks, `SKIP LOCKED` leases, fencing tokens, shared rate limiting and CAS versioning (see `backend/coordination.py` and [production readiness](docs/ProductionReadiness.md)). A suspended host can delay reminders and recovery until wake-up. The synthetic local TMS is in memory and resets on restart.

Use PostgreSQL and managed secrets for hosted persistence. Forward-only migrations `001`–`012` are implemented in `backend/migrations.py`. A production rollout still needs approved backup/rollback drills, retention and access controls, live messaging acceptance, and provider/data-owner approval.

## Verification

The pytest suite covers API contracts, safety, tenant access, policy, reminders and reconciliation. `evals.run_eval` replays the external corpus against a local TMS using a fixed IST date. `evals.live_integration` creates a disposable tenant for opt-in live write verification. The two suites serve different purposes and their results must be reported separately.
