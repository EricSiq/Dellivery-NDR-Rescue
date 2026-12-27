# Data Flow and Layer Contracts

End-to-end request lifecycle, idempotent TMS write-back sequence, and failure boundaries. For deployment and acceptance status, see [ProductionReadiness.md](ProductionReadiness.md); for system topology, see [ARCHITECTURE.md](../ARCHITECTURE.md); for live sandbox observations, see [References.md](References.md); for trust boundaries, see [Security.md](Security.md).

---

## Overview

```mermaid
flowchart LR
  T[TMS NDR feed] --> G[TMS gateway and polling]
  G --> D[(Postgres state and timeline)]
  D --> O[Conversation orchestrator]
  C[Customer chat] <--> O
  O --> S[Safety and PII masking]
  S --> L[Structured language model]
  L --> O
  O --> B[Confirmation and policy validation]
  B --> X[Transactional outbox]
  X --> G
  D --> U[Ops console and metrics]
  U --> O
```

## 1. Ingest and open

1. **Paginated sync:** Ops **Sync NDRs** follows `next_page` through the shared limiter and commits pages with checkpoints and tenant-scoped deduplication. Optional 60s poller stays off by default.
2. **Context storage:** Stores shipment/NDR context, source timestamps, and ingestion time. Changing feeds can cause gaps; disclose cursor limits and protect PII per [Security.md](Security.md).
3. **Conversation open:** Creates or resumes a conversation under uniqueness rules, picks a reason/brand/language-specific opening, and queues the bound recipient snapshot for the worker. Acceptance and delivery are recorded separately; unknown sends require review.
4. **Eval entry point:** `POST /api/eval/conversations` fetches the specified AWB with the supplied TMS key, creates the conversation, and returns `conversation_id` and `messages` (never returning the key or internal metadata).

## 2. Receive and interpret a turn

1. **Scope & serialize:** Validates input limits, tenant scope, and turn serialization. `ENABLE_EVAL_HOOKS=true` is the sole gate for anonymous eval routes; Ops routes require auth.
2. **`STOP` precedence:** Checked before terminal-state and takeover gates. Persists suppression, cancels pending sends, sends TMS opt-out via the gateway, emits one acknowledgment, and suppresses all further outreach (including Ops and voice). Ambiguous TMS opt-out keeps local suppression active.
3. **Mask & extract:** Replaces structured and free-text PII before any external model call. LLM returns strict JSON intent/entities (untrusted). Schema failures, missing fields, or unsafe content trigger clarification or handoff.
4. **Deterministic policy:** Enforces brand policy, IST `today..+3` excluding Sundays (rechecked at dispatch), 6-digit + `valid` + `serviceable` pincode, and shipment `address.city` fallback (clarifying if missing or conflicting). Uses the fixed note and reason from [References.md](References.md).
5. **Confirm gate:** Sends a precise summary and stores the encrypted pending payload. Live inbound messages must include the latest proposal's confirmation code; eval accepts its documented plain confirmation. Changed requests invalidate the pending action before upstream reads.

## 3. Confirm, write, and reconcile

1. **Atomic intent commit:** Under version checks / DB coordination, verifies no takeover or suppression, records confirmation, moves to `WRITING_TO_TMS`, and inserts the `tms_outbox` row in one commit.
2. **Idempotent dispatch:** Sends the persisted intent through the shared limiter with its stable `Idempotency-Key`. Recovery handles pending/interrupted work using PostgreSQL leases and fencing tokens in database mode.
3. **Lost-ACK reconciliation:** On timeout or 5xx, performs `GET /v1/shipments/{awb}`. Matching state + operation-keyed timeline event marks `SUCCEEDED_RECONCILED`; conflicting bookings go to `HUMAN_TAKEOVER`; absent effects retry the exact key and payload (up to 4 POSTs total).
4. **Verified update:** Records the verified result, source, and timestamps in the timeline before notifying the customer. A scheduled reattempt is never reported as a delivered shipment.
5. **Eval response timing:** `POST /api/eval/conversations/{id}/messages` returns `messages` only after synchronous write-back completes; timeouts or ambiguous outcomes are not reported as success.

```mermaid
sequenceDiagram
    actor C as Customer
    participant A as Orchestrator (eval_api / recovery)
    participant D as DB Outbox & Ledger
    participant T as Dellivery TMS API
    actor O as Ops Console

    C->>A: Explicit confirmation
    A->>D: Atomic commit (WRITING_TO_TMS + outbox key + encrypted payload)
    A->>T: POST mutation with Idempotency-Key
    alt HTTP 200 confirmed
        T-->>A: Applied state
        A->>D: Mark SUCCEEDED + RESOLVED (version CAS)
        A-->>C: Static confirmation reply
    else Timeout or HTTP 5xx (lost ACK)
        T--xA: Response lost
        A->>T: GET /v1/shipments/{awb} (read before retry)
        alt Matching state and timeline event
            T-->>A: Effect landed
            A->>D: Mark SUCCEEDED_RECONCILED + RESOLVED
            A-->>C: Static confirmation reply
        else Absent effect (under 4 total POSTs)
            T-->>A: Not applied yet
            A->>T: Retry exact key and payload with backoff
        else Conflicting booking or exhausted
            T-->>A: Mismatch or unknown
            A->>D: Mark NEEDS_REVIEW + write_discrepancy + HUMAN_TAKEOVER
            A-->>O: Pause automation and show Expected vs Observed diff
        end
    end
```

## 4. Background and operations

The worker sweeps persisted reminders and hands off to Ops after the silence window. Browser Web Speech is available as an opt-in inbound demo with consent, `STOP`, and takeover checks. The Ops console renders masked queues, timelines, takeover/handback, operator replies, external correction verification, and distinct-event metrics with explicit denominators.

## Failure boundaries

| Failure | Expected behavior |
| --- | --- |
| **TMS 429 or temporary read failure** | Respect `Retry-After`, bounded backoff, and queue age; preserve state |
| **Write response lost** | `GET` shipment first; retry absent effect with same key/payload; escalate after 4 POSTs or unresolved read deadline |
| **Model unavailable or invalid JSON** | Clarify with safe templates or hand off; zero unconfirmed mutations |
| **Pincode provider unavailable** | Mark serviceability unknown and hand off (never assume serviceable) |
| **Process restart** | Recover durable jobs and leases, recheck state, and reconcile in-flight writes |
| **Duplicate input or concurrent takeover** | Deduplicate and serialize; reject stale confirmation; suppress AI when taken over |
