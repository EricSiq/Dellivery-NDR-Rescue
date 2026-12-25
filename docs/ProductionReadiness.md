# Production readiness

## Baseline

The current service is a single-worker demo. See [architecture](../ARCHITECTURE.md),
[data flow](DataFlow.md), [security](Security.md), [deployment](Deployment.md)
and [testing](Testing.md). The [implementation prompt](ProductionImplementationPrompt.md)
defines the phased build and acceptance gates.

| Area | Current evidence | Production gap |
| --- | --- | --- |
| Messaging | Simulator, local reminder events and operator replies | Provider delivery, authenticated inbound webhooks, consent and receipts |
| Coordination | Process-local locks and rate limiter, persisted outbox and recovery | Shared claims, fencing, distributed quotas and race tests |
| Data | Encrypted transcripts and drafts, bounded memory ledger | Category-specific retention, deletion requests, legal holds and backup expiry |
| Identity | Demo Basic Auth and demo-tenant scoping | Production identity, roles, independent tenant authorization review |
| Operations | Readiness, metrics and manual recovery | Worker health, alerts, staging recovery and approved rollout |

The baseline local suite passed 187 tests with one skipped. This establishes
regression coverage for the demo. Production integration gates remain open.

## Initial threat model

| Threat | Existing protection | Required production evidence |
| --- | --- | --- |
| Forged or replayed inbound messages | No external webhook yet | Signature verification over raw bytes, event deduplication and tenant mapping tests |
| Cross-tenant access | Demo tenant checks | Authenticated tenant identity and role checks across every resource |
| Concurrent confirmation or lost acknowledgment | Local locks, durable outbox and TMS reconciliation | Multi-worker fencing, crash recovery and duplicate-effect tests |
| STOP racing a send | Persisted suppression and local cancellation | Cross-worker suppression and queued-send race tests |
| Prompt manipulation | Masking, local rules, grounded proposals and confirmation | Adversarial tests at channel and model boundaries |
| Sensitive data exposure | Encrypted fields and minimized memory | Approved retention, key management, log review and backup controls |

## Decisions needed from owners

- Select the messaging provider, supported channels and regions, approved
  templates, consent rules, spend limits and webhook authentication scheme.
- Select the production identity provider, role definitions and tenant mapping.
- Approve retention periods, deletion exceptions, legal holds, backup expiry
  and responsible data owners.
- Define availability targets, operational ownership, alert thresholds,
  staging access and rollout authority.

No provider, production data policy or deployment approval is implied by this
assessment. Keep outbound integrations disabled until their gates are met.
