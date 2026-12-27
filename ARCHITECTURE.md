# Implemented Architecture

System design, conversation state machine, data model, and explicit trade-offs for **Dellivery NDR Rescue**. For live deployment and external acceptance status across subsystems, see the [canonical capability matrix](docs/ProductionReadiness.md#capability-matrix). Real messaging, customer data use, and production traffic remain gated.

---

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

| Table | Primary key | Purpose | Encrypted / masked fields |
| --- | --- | --- | --- |
| `conversations` | `id` | Workflow state, tenant/AWB/NDR link, `brand`, `reason_code`, `suppressed`, `suspected_fake_attempt`, `reminder_sent`, `ndr_at`, audit events | `credential` (Fernet), `pending` payloads/drafts (Fernet), event `transcript_sealed` (Fernet), default `events` masked |
| `tms_outbox` | `key` (SHA-256) | Idempotent TMS write intent, attempt count, reconciliation status (`PENDING`, `IN_FLIGHT`, `SUCCEEDED`, `SUCCEEDED_RECONCILED`, `NEEDS_REVIEW`, `DEAD_LETTER`, `CANCELLED`), `next_attempt_at` | `payload` (Fernet-encrypted JSON) |
| `conversation_memory` | `id` | Privacy-minimized workflow snapshot ledger with 7-day default TTL and tenant-scoped delete | Allow-listed vocab fields & address-field presence flags only (no raw text/values) |
| `brand_configs` | `(tenant_id, brand)` | Per-brand `tone`, `allowed_actions`, and `allowed_languages` guardrails | Non-PII configuration |
| `shipment_observations` | `(tenant_id, awb)` | Cached TMS delivery status (`DELIVERED`, `RTO_CONFIRMED`, etc.) for honest outcome metrics | Non-PII status string + timestamp |
| `sync_checkpoints` | `tenant_id` | Paginated NDR sync cursor (`next_page`, `processed`, `state`) for crash/restart recovery | Non-PII cursor metadata |

## Request path

`backend/main.py` serves both the static console and the API. Anonymous eval routes are mounted only when `ENABLE_EVAL_HOOKS=true`; Ops routes use HTTP Basic Auth in demo mode (scoped to the configured demo TMS key) or bearer RBAC in `AUTH_MODE=production`.

1. **Ingest (`eval_api.start`):** Reads the shipment and NDR, checks local suppression and the TMS opt-out flag, then creates or resumes a queued conversation.
2. **Serialize & opt-out (`eval_api.message`):** Serializes turns per conversation and shipment (in-process locks in local mode; DB locks and CAS in database mode). `STOP` runs first and persists suppression across conversations for the same tenant and AWB.
3. **Mask & extract (`agent.py` + `llm.py`):** Supplies language hints, `PRIVATE{n}TOKEN` tokenization, deterministic validation, and static reply templates. `llm.py` makes at most one structured provider call per turn (Gemini preferred, Groq during cooldown/capacity limits, local rules otherwise). Model-proposed delivery days must match the local parser against the customer's original text; unrecognized expressions require clarification.
4. **Validate policy:** Address updates require a 6-digit, valid, serviceable pincode and a city from the customer or shipment (with conflict checks). Confirmed actions are checked against active brand policy. Reattempt dates are validated in IST, excluding Sundays.
5. **Persist & write (`tms_outbox`):** Commits the confirmed payload and stable `Idempotency-Key` before calling the TMS. Ambiguous writes trigger a shipment `GET`: matching state + operation-keyed timeline event records `SUCCEEDED_RECONCILED`; otherwise the same key and payload retry up to four POSTs total. Mismatched effects escalate to `HUMAN_TAKEOVER`.

## Storage and recovery

- **Schema & encryption (`store.py`, `migrations.py`):** Forward-only migrations `001`–`012` run on startup. Credentials, pending payloads, and sealed transcripts use Fernet (`MultiFernet` rotation supported). Default timelines keep masked customer text, safe replies, proposals, confirmations, write outcomes, state changes, and usage metadata; address summaries store field names only.
- **Conversation memory (`memory.py`):** Stores minimal, validated workflow snapshots and boolean address-field presence flags (no raw text, names, phones, addresses, landmarks, or pincodes). Only the latest unexpired tenant-scoped snapshot is supplied as untrusted context. See [docs/conversation-memory.md](docs/conversation-memory.md).
- **Recovery (`recovery.py`):** Checks incomplete outbox operations on startup and after transient failures. Reads the TMS before retrying, rechecks policy and date validity, preserves the attempt budget, and escalates exhausted/rejected writes for operator review.
- **Reminders (`reminders.py`):** Schedules one reminder after 15 minutes and a silence handoff after 30 minutes, resuming from persisted timestamps on startup. Real channel delivery and receipts remain gated behind external provider acceptance.

## Operations

- **Ops API (`ops.py`):** On-demand NDR sync (with per-page checkpoints and optional 60s poller off by default), queue filtering, takeover, operator replies, handback, brand policy editing, metrics, and the built-in simulator. Unverified claims about missed rider visits are flagged for review.
- **Outcome refresh:** Reads up to 50 resolved shipments per run, deduplicates AWBs, and separates scheduled attempts, confirmed returns, and observed deliveries. Cost estimates require configured rates and exclude untracked voice spend.
- **Console (`frontend/`):** Zero-build static HTML, CSS, and JavaScript. Browser Web Speech recognition is opt-in and sends a reviewed transcript through the same chat path.

## Trade-offs and limits

| Choice | Alternative considered | Why this trade-off was chosen |
| --- | --- | --- |
| Zero-build static HTML/CSS/JS (`/ui/`) | React + bundler | Zero build step, zero external CDNs, fast Render deploys, easy auditability |
| Structured LLM extraction + static multilingual templates | Free-text LLM replies | Eliminates unauthorized discount/refund promises and prompt-injection drift |
| Single-call provider selection (Gemini or Groq → local rules) | Parallel/chained multi-LLM retries | Bounded latency/cost (8s timeout, 60s cooldown); predictable fallback behavior |
| Combined free-tier demo (`COORDINATOR_MODE=local`) with DB-coordinated split mode (`COORDINATOR_MODE=database`) | Always-on multi-service cluster | Keeps sandbox demo free while preserving PG16 advisory locks, `SKIP LOCKED` leases, fencing tokens, and CAS for production |
| Reject Sundays / ambiguous dates and ask clarification | Auto-shift to next valid day | Avoids silently scheduling a delivery slot the customer did not confirm |

> **Runtime caveat:** The free-tier demo runs `PROCESS_ROLE=combined` / `COORDINATOR_MODE=local` (process-local locks, rate limits, and timers). Multi-replica production uses `PROCESS_ROLE=web|worker` with `COORDINATOR_MODE=database` and PostgreSQL (see `backend/coordination.py` and [docs/ProductionReadiness.md](docs/ProductionReadiness.md)). A suspended host can delay reminders and recovery until wake-up, and the in-memory mock TMS resets on restart.

---

## Verification

- **Automated tests (`pytest`):** Covers API contracts, safety, tenant isolation, policy, reminders, coordination, and reconciliation.
- **Pilot replay (`evals.run_eval`):** Replays the external corpus against a local mock TMS with a fixed IST date (deterministic pipeline regression check).
- **Live sandbox (`evals.live_integration`):** Creates a disposable tenant for opt-in live write verification. Keep the two suites reported separately.
