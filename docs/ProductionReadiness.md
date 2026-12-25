# Production readiness

## Readiness matrix

| Phase / Capability | Implemented | Locally tested | PG-Docker verified | Staging verified | Approved for production |
| --- | :---: | :---: | :---: | :---: | :---: |
| Phase 0 — Baseline & threat model | Yes | Yes | Yes | Pending | Pending |
| Phase 1 — Versioned migrations (`backend/migrations.py`, `schema_migrations`) | Yes | Yes | Yes | Pending | Pending |
| Phase 1 — Production bearer auth & RBAC (`backend/auth.py`, `AUTH_MODE=production`) | Yes | Yes | Yes | Pending | Pending |
| Phase 1 — Redacted JSON logging & `X-Correlation-ID` (`backend/logging_config.py`) | Yes | Yes | Yes | Pending | Pending |
| Phase 1 — `MultiFernet` key rotation (`backend/crypto.py`) | Yes | Yes | Yes | Pending | Pending |
| Phase 2 — Outbox/checkpoint leases, fencing tokens, CAS & `SKIP LOCKED` (`backend/coordination.py`) | Yes | Yes | Yes | Pending | Pending |
| Phase 2 — Shared DB rolling TMS rate limiter (`DatabaseRateLimiter`) | Yes | Yes | Yes | Pending | Pending |
| Phase 2 — Fenced recovery without DB tx across HTTP (`backend/recovery.py`) | Yes | Yes | Yes | Pending | Pending |
| Phase 3 — Channel interface, local fake, signed webhooks & outbound queue (`backend/messaging.py`) | Yes | Yes | Yes | Pending | Pending |
| Phase 3 — Live WhatsApp/SMS BSP provider adapter | No (disabled by default) | N/A | N/A | Pending | Pending |
| Phase 4 — Data inventory, legal holds, retention runner, deletion audit (`backend/retention.py`) | Yes | Yes | Yes | Pending | Pending |
| Phase 5 — Tenant-scoped worker health (`GET /api/ops/health/workers`) & secret scan | Yes | Yes | Yes | Pending | Pending |
| Phase 5 — Independent security review & staging DR drill | No | N/A | N/A | Pending | Pending |
| Phase 6 — Canary rollout & kill switch (`OUTBOUND_MESSAGING_ENABLED=false`) | Config ready | Yes | Yes | Pending | Pending |

## Verification snapshot (26 December 2026)

- `TEST_POSTGRES_URL=... uv run pytest -q` → **203 passed, 0 skipped, 1 Starlette deprecation warning** against real PostgreSQL 16 (including concurrent two-worker `FOR UPDATE SKIP LOCKED`, `pg_advisory_xact_lock` shared rate limiting, lease-expiry reclaim, and stale fencing-token rejection).
- `node --check frontend/app.js` → passed.
- `uv run python -m scripts.check_secrets --history` → **0 potential issues**.
- Demo contracts (`AUTH_MODE=demo`, `ENABLE_EVAL_HOOKS=true`, Basic Auth 403 login behavior) remain preserved. All outbound provider flags default to `false` (`OUTBOUND_MESSAGING_ENABLED=false`, `MESSAGING_WEBHOOKS_ENABLED=false`, `RETENTION_ENABLED=false`).

## Operational runbooks

### Kill switch & incident response
1. Set `OUTBOUND_MESSAGING_ENABLED=false` and `MESSAGING_WEBHOOKS_ENABLED=false` immediately to halt external messaging without dropping audit data or active suppression records.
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
1. Revert the application image to the previous known-good revision. Migrations `001`–`004` are strictly additive/forward-compatible so older code continues running without destructive down-migrations.
2. Run `POST /api/ops/recover` or allow fenced recovery workers to reconcile in-flight operations using their original idempotency keys.

## Decisions still required from owners

- Select the messaging provider (WABA/BSP/SMS), approved templates, consent rules, spend limits, and webhook secret rotation schedule.
- Select production identity provider / token issuance & rotation process for `PRODUCTION_PRINCIPALS_JSON`.
- Approve per-category retention periods (`DATA_INVENTORY`), deletion exceptions, legal holds, backup expiry, and data-owner sign-off.
- Assign on-call ownership, alert thresholds, staging environment access, independent security review, and canary rollout approval.

Keep outbound integrations disabled until these gates are signed off.
