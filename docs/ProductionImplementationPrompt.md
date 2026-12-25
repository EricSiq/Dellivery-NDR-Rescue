# Production implementation prompt

Copy the prompt below into a coding agent working in this repository. The
phases include implementation instructions and release gates. Production
activation requires separate authorization.

---

## Objective

Act as the engineer responsible for moving Dellivery NDR Rescue from its
single-worker demo to a production-capable service. Work incrementally in this
repository. Preserve the existing demo and grader contracts while introducing
production capabilities behind explicit configuration. Build, test and document
each phase before proceeding. Do not claim production readiness from local tests
alone.

## Read first

Read `README.md`, `ARCHITECTURE.md`, `docs/system_architecture.md`,
`docs/DataFlow.md`, `docs/Security.md`, `docs/TechnicalDecisions.md`,
`docs/Deployment.md`, `docs/Testing.md`, `docs/conversation-memory.md`,
`docs/CustomerWorkflowValidation.md`, `docs/References.md`, `plan.md`,
`AIdecisions.md` and `handover.md`. Inspect the actual implementation in
`backend/eval_api.py`, `ops.py`, `tms.py`, `recovery.py`, `reminders.py`,
`memory.py`, `store.py`, `locks.py`, `llm.py`, `policy.py` and
`frontend/app.js`. Review tests and CI. Treat documentation as evidence to
verify against code. Keep the sibling pilot pack read-only and keep raw
fixtures, secrets and customer data out of Git.

## Constraints

- Preserve the public eval request and response shapes and their unauthenticated
  sandbox behavior when `ENABLE_EVAL_HOOKS=true`. Disable these hooks in
  production. Keep demo Ops authentication separate from production identity.
- Preserve STOP precedence, explicit confirmation, brand policy, IST/Sunday
  validation, pincode checks, encrypted drafts, stable TMS idempotency keys,
  GET-before-retry and bounded write attempts. Never replay an ambiguous write
  under a new key.
- Keep model input minimized, the ledger free of raw PII and customer-visible
  replies grounded. Treat customer and provider content as untrusted. Never
  place credentials, raw prompts, addresses or transcripts in logs.
- Default all outbound integrations to disabled. Use synthetic fixtures and
  local fakes until the owner authorizes a specific provider, environment,
  credentials, data processing terms and spend. Do not send real messages,
  change cloud resources, rotate secrets or deploy without authorization.
- Prefer PostgreSQL and the existing FastAPI/SQLAlchemy stack. Add dependencies
  only when justified. Use versioned migrations and backward-compatible rollout
  steps. Keep existing SQLite tests working where applicable.

## Phase 0 — establish the baseline

1. Inventory state transitions, data stores, TMS writes, model calls, timers,
   tenant boundaries and process-local coordination. Record current tests,
   deployment assumptions and known gaps.
2. Write a short threat model covering forged webhooks, replay, cross-tenant
   access, prompt injection, opt-out races, lost acknowledgments, worker crashes,
   sensitive data exposure and privilege escalation.
3. Record architecture decisions and open owner decisions. Select a messaging
   provider only after confirming supported regions, consent, templates,
   signatures, delivery receipts and cost. Define retention periods and legal
   hold requirements with the data owner.

Gate: baseline tests pass, risks and assumptions are documented, and external
dependencies have explicit owners. Do not invent provider credentials or policy.

## Phase 1 — production data and authorization foundations

1. Add versioned migrations with a tested upgrade path from the current schema.
   Keep migrations compatible with rolling deployments. Use PostgreSQL
   integration tests for locking and transaction behavior.
2. Define authenticated production tenant identity and role-based access for
   operators and services. Scope every resource query to the authenticated
   tenant. Preserve demo Basic Auth only in the demo configuration.
3. Add least-privilege secret handling, key rotation planning, audit events and
   redacted structured logging. Do not expose unrestricted transcript or prompt
   inspection in production.

Gate: tests deny cross-tenant reads and writes, unauthenticated operations and
privilege escalation. Migration tests cover existing data and mixed-version
deployment assumptions.

## Phase 2 — distributed coordination

1. Replace process-local correctness assumptions with PostgreSQL-backed
   coordination. Design transactional claims with lease expiry and fencing
   tokens for outbox work, timers and sync checkpoints. Use row locks or
   `SKIP LOCKED` where appropriate. A stale worker must not commit after
   losing its lease.
2. Persist conversation version checks and serialize transitions per
   tenant/shipment. Coordinate suppression and confirmation so STOP blocks
   subsequent outbound work across workers. Recheck suppression and policy
   immediately before dispatch.
3. Enforce shared per-TMS-key quotas with capacity reserved for interactive
   work. Persist retry schedules and attempt budgets. Reconcile ambiguous
   writes using the original idempotency key.
4. Add worker health, bounded retries, dead-letter review and safe shutdown.
   Avoid holding database transactions open across network calls.

Gate: run two independent workers against PostgreSQL. Test concurrent
confirmation, duplicate delivery, lease expiry, crash after remote success,
STOP racing dispatch, stale fencing tokens and shared quota exhaustion.
Assert one remote effect and no post-suppression outreach.

## Phase 3 — messaging integration

1. Define a channel interface for inbound messages, outbound sends and delivery
   receipts. Implement a local fake first, then the approved provider adapter.
2. Authenticate webhooks using the provider's documented signature scheme,
   verify raw request bytes, enforce timestamp tolerance where supported and
   deduplicate provider event IDs. Map verified channel identities to tenants
   server-side. Reject untrusted or mismatched mappings.
3. Persist inbound events before processing. Use a transactional outbound
   queue with stable message IDs and provider idempotency where available.
   Track accepted, delivered, failed and unknown states separately.
4. Enforce consent, opt-out, quiet hours, approved templates and channel
   rules. Connect reminders and human handoff to the same delivery queue.
   Process duplicate, delayed and out-of-order receipts safely.
5. Add provider timeouts, bounded retry and reconciliation. If delivery cannot
   be established, surface uncertainty for review rather than blindly resending.

Gate: test signed and forged webhooks, replay, duplicates, out-of-order events,
provider outages, STOP during queued delivery and receipt reconciliation.
Use a provider sandbox only after approval.

## Phase 4 — retention and deletion

1. Inventory transcripts, credentials, drafts, memory, outbox, audit events,
   observations, logs and backups. Define data classification, purpose,
   retention and deletion ownership per category.
2. Implement configurable, tenant-scoped retention jobs with bounded batches,
   durable checkpoints and idempotent deletion. Respect legal holds and
   preserve unresolved write evidence and opt-out suppression as required.
3. Provide authenticated, authorized deletion requests with an audit record
   that avoids raw PII. Define backup expiry and restore procedures that do not
   resurrect deleted data. Provide dry-run counts and operational controls.
4. Validate encryption and key access. Document key rotation and recovery,
   including old ciphertext and backup dependencies.

Gate: test expiry boundaries, cross-tenant isolation, legal holds, repeated
deletion, interrupted jobs and restore behavior. Obtain data-owner approval
for production retention values before enabling deletion.

## Phase 5 — security and operational review

1. Review the threat model against implemented controls. Test webhook replay,
   injection, privilege escalation, CSRF, request limits, secret exposure,
   tenant isolation, unsafe URLs and dependency vulnerabilities.
2. Add metrics and alerts for queue age, failed deliveries, unresolved writes,
   suppression violations, quota pressure, lease failures and retention jobs.
   Use correlation IDs without sensitive payloads.
3. Document incident response, backup and restore, secret rotation, rollback,
   reconciliation and on-call ownership. Run a staging recovery exercise.
4. Request an independent security review before production activation.

Gate: resolve critical findings, demonstrate recovery in staging, and record
remaining risks with owners. A passing automated suite does not replace review.

## Phase 6 — controlled rollout

1. Deploy migrations and services to an approved staging environment.
2. Run synthetic end-to-end tests across all four languages, including
   address recovery, corrections, opt-out, human takeover and lost acknowledgments.
3. Run a small authorized provider sandbox trial. Compare actual receipts,
   outcome metrics and costs with expectations.
4. Use a limited canary with monitoring, a kill switch for outbound messages,
   a rollback plan and explicit approval. Expand only after the owner accepts
   the evidence.

## Working method and deliverables

At each phase inspect the current code, state the smallest change set, implement
it, run focused tests and the full suite, and review the diff. Record decisions
in `AIdecisions.md`, operational status in `handover.md`, and update the
relevant architecture, security, deployment and testing documents. Record
commands, results, revision and limitations. Commit coherent changes after
verification and push only to the authorized repository.

Stop before any external activation requiring missing authorization. Report the
specific blocker, completed work and next gate. End with a readiness matrix
that distinguishes implemented, locally tested, staging verified and approved
for production. Never mark an untested gate as passed.
