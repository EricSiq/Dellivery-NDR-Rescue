# Production readiness

Status categories distinguish **foundations** from **runtime-integrated & verified** code and **unverified external gates**. Nothing is approved for live production traffic until staging, provider, security-review, and owner gates are signed off.

## Readiness matrix

| Phase / Capability | Status | Locally tested | PG-Docker verified | Staging verified | Approved for production |
| --- | --- | :---: | :---: | :---: | :---: |
| Phase 0 — Baseline & threat model | **Documented** | Yes | N/A | Pending | Pending |
| Phase 1 — Versioned migrations (`001`–`007`, `backend/migrations.py`, incl. `006_inbound_leases` & `007_inbound_receipts`) | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 1 — Production bearer auth & RBAC (`backend/auth.py`, `AUTH_MODE=production`) | **Runtime-integrated** (requires PG + DB coordinator) | Yes | Yes | Pending | Pending |
| Phase 1 — Tenant-scoped encrypted TMS credentials (`backend/tenants.py`) | **Runtime-integrated** (external IdP pending) | Yes | Yes | Pending | Pending |
| Phase 1 — Redacted JSON logging & `X-Correlation-ID` (`backend/logging_config.py`) | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 1 — `MultiFernet` key rotation (`backend/crypto.py`) | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 2 — Outbox/sync leases, fencing tokens, `SKIP LOCKED`, `lock_shipment_xact` (`backend/coordination.py`) | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 2 — Shared DB rolling TMS rate limiter (`DatabaseRateLimiter` via `get_limiter()`) | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 2 — Single-tx atomic fenced recovery (`recovery.recover_one_fenced()`) | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 2 — `conversations.version` CAS on every turn, proposal, confirm, takeover, handback, STOP, discrepancy & reminder | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 2 — Operation-bound timeline corroboration (`tms.effect_landed` with `pre_timeline_count`/`key`) | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 3 — Signed webhook, atomic receipt persistence, sender binding, fenced/receipted inbound processor, outbound worker & local fake (`backend/messaging.py`) | **Runtime-integrated (local fake)** | Yes | Yes | Pending | Pending |
| Phase 3 — WhatsApp Cloud API adapter and native signed webhook | **Runtime-integrated** (disabled by default) | Yes | Yes | Pending | Pending |
| Phase 4 — Data inventory, legal holds, retention scheduler, deletion audit (`backend/retention.py`) | **Runtime-integrated** (policy approval pending) | Yes | Yes | Pending | Pending |
| Phase 5 — Tenant-scoped worker health (`GET /api/ops/health/workers`) & secret scan | **Runtime-integrated** | Yes | Yes | Pending | Pending |
| Phase 5 — Independent security review & staging DR drill | **Not completed** | N/A | N/A | Pending | Pending |
| Phase 6 — Canary rollout & kill switch (`OUTBOUND_MESSAGING_ENABLED=false`) | **Config ready** | Yes | Yes | Pending | Pending |

See [Sprint 5 acceptance](Sprint5Acceptance.md) for current integration evidence and remaining gates. The following snapshot records the earlier baseline.

## Verification snapshot (26 December 2026)

- Real PostgreSQL 16 Docker run (`TEST_POSTGRES_URL=... uv run pytest -q`): **222 passed, 0 skipped, 1 Starlette deprecation warning** in 40.76s (including concurrent two-worker `SKIP LOCKED`, advisory-lock STOP-vs-confirmation race, atomic fenced recovery, sync checkpoint first-insert races, ordinary-turn CAS races during extraction, atomic webhook receipt persistence/retry, inbound `InboundReceipt` crash recovery, stale-lease rollback, confirming `503` retry backoff, Ops CAS/versioning, worker heartbeats, atomic reminders, tenant credentials, and end-to-end local messaging lifecycle).
- `node --check frontend/app.js` → passed.
- `uv run python -m scripts.check_secrets --history` → **0 potential issues**.
- Demo contracts (`AUTH_MODE=demo`, `ENABLE_EVAL_HOOKS=true`, Basic Auth 403 login behavior) remain preserved. All external/destructive flags default to `false` (`OUTBOUND_MESSAGING_ENABLED=false`, `MESSAGING_WEBHOOKS_ENABLED=false`, `RETENTION_ENABLED=false`).

## Operational runbooks

### Kill switch & incident response
1. Set `OUTBOUND_MESSAGING_ENABLED=false`, `MESSAGING_WEBHOOKS_ENABLED=false`, and `RETENTION_ENABLED=false` immediately to halt external messaging and automated scrubbing without dropping audit data or active suppression records.
2. Inspect `GET /api/ops/health/workers` (tenant-scoped) for `stale_workers`, `outbox_needs_review`, `outbox_dead_letter`, and `outbound_failed_or_unknown`.
3. Never delete `tms_outbox` rows or replay ambiguous writes under a new `Idempotency-Key`. Always reconcile against TMS state first.

### Key rotation (`MultiFernet`)
1. Generate a new Fernet key. Move the old key to `ENCRYPTION_PREVIOUS_KEYS` and set the new key as `ENCRYPTION_KEY`.
2. Restart the service; new writes encrypt under the primary key while old rows remain readable.
3. Page through `POST /api/ops/crypto/rotate?limit=100&offset=N` (admin role) for each tenant until all pages are rotated.
4. Remove the old key from `ENCRYPTION_PREVIOUS_KEYS` only after confirming decryption works across all active rows and documented backup expiry policy is satisfied.

### Backup, restore & deletion non-resurrection
1. Export `deletion_requests` before restoring an older snapshot (or maintain an independent deletion ledger).
2. After restoring a backup in staging/production, replay `POST /api/ops/deletions` for every `COMPLETED` target ID from the deletion ledger before re-enabling customer traffic.
3. Never lower backup expiry below the legal-hold window; pause `RETENTION_ENABLED=false` during an active incident.

### Rollback
1. Revert the application image to the previous known-good revision. Migrations `001`–`007` are strictly additive/forward-compatible so older code continues running without destructive down-migrations.
2. Run `POST /api/ops/recover` or allow fenced recovery workers to reconcile in-flight operations using their original idempotency keys.

## Decisions still required from owners

- Select the messaging provider (WABA/BSP/SMS), approved templates, consent rules, spend limits, and webhook secret rotation schedule.
- Select production identity provider / token issuance & rotation process for `PRODUCTION_PRINCIPALS_JSON` and tenant TMS credential provisioning.
- Approve per-category retention periods (`DATA_INVENTORY`), deletion exceptions, legal holds, backup expiry, and data-owner sign-off.
- Assign on-call ownership, alert thresholds, staging environment access, independent security review, and canary rollout approval.

Keep outbound integrations and destructive retention disabled until these gates are signed off.
