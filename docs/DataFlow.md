# Data flow and layer contracts

The [readiness assessment](ProductionReadiness.md) separates verified functionality from external acceptance. The flow below describes implemented paths and their deployment boundaries.

[Implemented architecture](../ARCHITECTURE.md) describes the deployment modes. [References](References.md) records live sandbox observations and remaining idempotency questions. See also [Security](Security.md).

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

1. Ops **Sync NDRs** requests pages and follows `next_page` through the shared limiter. Eval and demo entry points fetch targeted AWBs. Leave the optional 60-second poller off by default. Persist events and checkpoints together with tenant-scoped deduplication.
2. Store shipment and NDR context, source timestamps and ingestion time. A changing page feed may cause gaps; use a supported stable cursor or overlapping reconciliation, test and disclose limitations. Protect customer details as described in [Security](Security.md).
3. Create or resume the conversation under a uniqueness rule. The orchestrator selects an opening from reason code, brand policy and available language. Enqueue the bound recipient snapshot for the messaging worker. Provider acceptance and delivery are recorded separately. Unknown sends require review.
4. For evaluation, `POST /api/eval/conversations` fetches the specified AWB with the supplied TMS key, creates the conversation and returns `conversation_id` and `messages` containing `text`. Do not return the key or sensitive internal details.

## 2. Receive and interpret a turn

1. The channel passes the conversation ID, message and any deduplication identifier. Enforce input limits, scope the conversation to its tenant and serialize turns. `ENABLE_EVAL_HOOKS=true` is the sole eval route gate. Apply demo auth to Ops routes only.
2. Check STOP before terminal-state and takeover gates so it still works in those states. Persist local suppression, cancel pending outreach and make the documented TMS opt-out call through the gateway. Allow one acknowledgment, then suppress all further outreach, including ops and voice. Track an ambiguous TMS result separately while keeping local suppression active. A handover otherwise mutes automated conversation and moves control to ops.
3. Mask structured and free-text PII before any third-party model call. Language and intent extraction return a schema with candidate intent and entities. The model output is untrusted. Schema failure, low confidence, missing fields or unsafe content lead to clarification or handoff.
4. Apply brand policy and validate dates in Asia/Kolkata. Recheck today through +3 days and exclude Sunday before dispatch. For addresses, require six digits and both TMS flags. If omitted, use shipment `address.city` because the pincode API has no city. Ask if unavailable or known to conflict. Confirm the complete address. Use the fixed note and reason from [References](References.md).
5. The customer receives a summary of the precise proposed action. Store the encrypted pending payload. Live inbound messages must return the latest proposal's confirmation code. The eval contract also accepts its documented plain confirmation. A changed request invalidates the pending action before upstream reads and requires a new confirmation.

## 3. Confirm, write and reconcile

1. An explicit confirmation applies only to the current pending action. Database coordination and version checks serialize transitions in production mode. The handler checks takeover and suppression, records confirmation and timeline, transitions to writing, and inserts the outbox intent in one commit.
2. The confirmation handler sends the persisted intent through the shared limiter. Recovery handles interrupted or pending operations. Every write attempt carries the persisted `Idempotency-Key`. Distributed mode uses PostgreSQL leases and fencing tokens.
3. After timeout or 5xx, GET the shipment. If the confirmed effect and matching operation-keyed timeline event are present, mark `SUCCEEDED_RECONCILED`. For reattempts check status, `next_attempt.date` and `next_attempt.slot`. A conflicting booking goes to human review. If absent, retry the exact payload and key with backoff, up to four POST attempts total. Retry failed reads before another POST. Escalate exhausted or unresolved operations.
4. Record the verified result, source and timestamps in the timeline, update conversation state and notify the customer. Never claim an unverified write succeeded. A reattempt scheduled is not a delivered shipment.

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
5. The message evaluation endpoint returns its `messages` only after the action has finished, including synchronous write-back when applicable. A timeout or ambiguous outcome must not be represented as successful completion.

## 4. Background and operations

The worker sweeps persisted reminders and hands off to Ops after the reminder window. Browser Web Speech is available for eligible non-responders with consent. Recheck STOP and takeover before accepting a transcript. Host suspension can delay processing.

The ops console reads an authorized filtered queue, masked chat, timeline and defined metrics. Takeover and handback are audited state changes. Operators can send filtered simulator replies and verify externally corrected TMS state. Metrics derive from distinct events and observed outcomes with documented denominators. Retain provenance without exposing message bodies or secrets in telemetry.

## Failure boundaries

| Failure | Expected behavior |
| --- | --- |
| TMS 429 or temporary read failure | Respect rate guidance, bounded backoff and queue age; preserve state. |
| Write response lost | Read the shipment first, retry an absent effect with the same key and payload, and escalate after four total POST attempts or an unresolved read deadline. |
| Model unavailable or invalid JSON | Clarify with safe templates or hand off; no unconfirmed mutation. |
| Pincode provider unavailable | Mark serviceability unknown and hand off, not serviceable by assumption. |
| Process restart | Recover durable jobs and leases, recheck state, and reconcile in-flight writes. |
| Duplicate input or concurrent takeover | Deduplicate and serialize, reject stale confirmation and suppress AI when taken over. |
