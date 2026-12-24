# Data flow and layer contracts

This is a proposed flow based on [discovery](discovery.md) and [system architecture](system_architecture.md). The public sandbox routes are documented. Their response details, serviceability behavior and idempotency guarantees still need contract tests. See [References](References.md) and [Security](Security.md).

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

1. A scheduler requests NDR pages through the credential-scoped limiter. A webhook, if supported and authenticated, may trigger a fetch; polling remains a recovery path. Persist each source event and checkpoint transactionally using sandbox-proven identifiers and deduplication constraints.
2. Store shipment and NDR context, source timestamps and ingestion time. A changing page feed may cause gaps; use a supported stable cursor or overlapping reconciliation, test and disclose limitations. Protect customer details as described in [Security](Security.md).
3. Create or resume the conversation under a uniqueness rule. The orchestrator selects an opening from reason code, brand policy and available language. Deliver through the simulator and record the outbound event. Failures stay retryable without generating duplicate openings.
4. For evaluation, `POST /api/eval/conversations` fetches the specified AWB with the supplied TMS key, creates the conversation and returns `conversation_id` and `messages` containing `text`. Do not return the key or sensitive internal details.

## 2. Receive and interpret a turn

1. The channel passes conversation ID, message and a deduplication identifier if available to the API. Authenticate and authorize the channel, enforce size limits, and persist the inbound event with a correlation ID. Serialize turns for the conversation.
2. Check STOP before terminal-state and takeover gates so it still works in those states. Persist local suppression, cancel pending outreach and make the documented TMS opt-out call through the gateway. Allow one acknowledgment, then suppress all further outreach, including ops and voice. Track an ambiguous TMS result separately while keeping local suppression active. A handover otherwise mutes automated conversation and moves control to ops.
3. Mask structured and free-text PII before any third-party model call. Language and intent extraction return a schema with candidate intent and entities. The model output is untrusted. Schema failure, low confidence, missing fields or unsafe content lead to clarification or handoff.
4. Apply brand policy and validate action data. Resolve relative dates in Asia/Kolkata from the turn timestamp and recheck the today-through-+3-day window and Sunday restriction immediately before dispatch. If the confirmed date has expired, request fresh confirmation. Check pincode format and the TMS serviceability result, then validate the required city, house or flat number, and landmark. Hand off when serviceability is unknown.
5. The customer receives a concise summary of the precise proposed action. Record the pending action and its version. A changed request replaces the pending action and requires a new confirmation. Refusal or abuse closes politely according to the agreed policy, and unsupported or off-topic requests never cause a mutation.

## 3. Confirm, write and reconcile

1. An explicit confirmation applies only to the current version of the pending action. In a single database transaction lock the conversation, check takeover and suppression, record confirmation and timeline, transition to writing, and insert the unique outbox intent.
2. A worker claims the intent with a lease, sends the verified TMS request through the shared high-priority limiter, and records a sanitized result. If supported, it reuses a stable idempotency key for that operation. Confirmed responses and authoritative state determine the result.
3. A timeout or ambiguous 5xx enters an ambiguous state. Read shipment state through the limiter, allowing for observed consistency delays, and compare the exact target action. Mark verified only with sufficient evidence. Retry only when the remote contract establishes that retry is safe; otherwise hand off. Lease expiration after a crash follows the same reconciliation path.
4. Record the verified result, source and timestamps in the timeline, update conversation state and notify the customer. Never claim an unverified write succeeded. A reattempt scheduled is not a delivered shipment.
5. The message evaluation endpoint returns its `messages` only after the action has finished, including synchronous write-back when applicable. A timeout or ambiguous outcome must not be represented as successful completion.

## 4. Background and operations

Durable scheduled jobs check customer silence and send at most one reminder, with a fresh state, consent and takeover check immediately before dispatch. If still silent after an agreed threshold, route to ops. Optional voice must use the same consent, orchestration and safety checks. Persist job identity and lease state so restart or duplicate scheduling does not create extra contacts. Free-host sleep can delay jobs and must be visible in the console.

The ops console reads an authorized filtered queue, masked chat, timeline and defined metrics. Takeover and handback are transactional, audited state changes. Operator mutations go through the same validation and TMS gateway. Metrics derive from distinct events and verified outcomes with documented denominators. Retain provenance without exposing message bodies or secrets in telemetry.

## Failure boundaries

| Failure | Expected behavior |
| --- | --- |
| TMS 429 or temporary read failure | Respect rate guidance, bounded backoff and queue age; preserve state. |
| Write response lost | Reconcile before any safe retry; escalate unresolved ambiguity. |
| Model unavailable or invalid JSON | Clarify with safe templates or hand off; no unconfirmed mutation. |
| Pincode provider unavailable | Mark serviceability unknown and hand off, not serviceable by assumption. |
| Process restart | Recover durable jobs and leases, recheck state, and reconcile in-flight writes. |
| Duplicate input or concurrent takeover | Deduplicate and serialize, reject stale confirmation and suppress AI when taken over. |
