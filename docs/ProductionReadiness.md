# Production readiness & canonical capability matrix

This document holds the **single canonical capability matrix** for the repository. [README.md](../README.md), [TechnicalDecisions.md](TechnicalDecisions.md), and [current validation](CustomerWorkflowValidation.md) link here instead of maintaining separate status summaries.

Statuses separate **code implementation** from **local verification**, **live sandbox verification**, and **external production acceptance**. Nothing is approved for live production traffic until provider, bilingual review, security review, staging DR, and owner sign-offs are closed.

## Capability matrix

| Area / Capability | Implemented | Locally verified | Live sandbox verified | Awaiting external acceptance |
| --- | --- | --- | --- | --- |
| **Versioned DB schema & migrations (`001`–`012`, incl. `012_provider_latency`)** | Yes (`backend/migrations.py`) | Yes (SQLite + PostgreSQL 16 concurrent upgrades) | Render PostgreSQL running forward-only schema | Production backup/rollback & retention-owner policy |
| **TMS reads, pagination & 5 confirmed mutations** | Yes (`backend/tms.py`, `backend/eval_api.py`) | Yes (mock fault matrix) | Yes (disposable sandbox 20-case suite & 5-action smoke) | Target production TMS contract & courier app display |
| **Idempotency, lost-ACK recovery & timeline corroboration** | Yes (`backend/recovery.py`, `tms.effect_landed`) | Yes (timeout/5xx/crash/reconcile tests) | Yes (injected lost ACK in disposable sandbox; local fault demo) | Confirm operation-key timeline evidence in target prod TMS |
| **Distributed coordination (`SKIP LOCKED`, leases, fencing, shared rate limiter, CAS)** | Yes (`backend/coordination.py`, `COORDINATOR_MODE=database`) | Yes (multi-worker PostgreSQL 16 race & crash tests) | No (Render demo runs single combined service) | Separate hosted web + worker staging soak & failover drill |
| **Production bearer auth, RBAC & tenant-scoped TMS credentials** | Yes (`backend/auth.py`, `backend/tenants.py`, `AUTH_MODE=production`) | Yes (role, tenant isolation, startup guard tests) | No (public demo uses `AUTH_MODE=demo` Basic Auth) | External IdP/SSO, token issuance & credential rotation |
| **Multilingual extraction, deterministic templates & guardrails** | Yes (`backend/agent.py`, `backend/rules.py`, `backend/llm.py`, `backend/policy.py`) | Yes (unit tests + clean 300-case local-rules replay; **not** model accuracy) | Yes (hosted Gemini spot checks + `fca0ab0` paired study on `gemini-3.5-flash-lite`; Groq mocked only) | Qualified bilingual human fluency review; validation of any model override and live Groq access |
| **Conversation memory ledger (`conversation_memory`)** | Yes (`backend/memory.py`, 7-day default TTL, delete endpoint) | Yes (data-minimization, TTL, tenant isolation, delete tests) | Yes (paired synthetic studies at `2c65ad7d` & `fca0ab0`) | No statistically reliable hallucination reduction shown yet |
| **Ops console, queue filters, takeover/handback, XAI & eval snapshot** | Yes (`frontend/`, `backend/ops.py`, `backend/explain.py`; brand `tone` applies primarily to opening greetings, not extensive per-brand styling) | Yes (Playwright Chromium smoke + XSS/auth/eval-summary tests) | Yes (deployed Chrome smoke on Render; simulator only) | Real 40-person desk usability & accessibility review |
| **Reminders & silence handoff** | Yes (`backend/reminders.py`, atomic version-guarded + optional enqueue) | Yes (timer, dedup, STOP cancellation, split-worker tests) | Simulated clock & manual trigger only | Live channel reminder delivery & quiet-hours compliance |
| **Native WhatsApp Cloud API adapter & signed webhook** | Yes (`backend/whatsapp.py`, disabled by default) | Yes (signature, challenge, routing, template, receipt, snapshot tests) | No (flags off in public demo) | Approved Meta templates, dedicated WABA phone, consenting handset delivery & STOP |
| **Normalized gateway webhook, outbound queue & receipts** | Yes (`backend/messaging.py`, disabled by default) | Yes (atomic receipts, sender binding, fenced inbound/outbound, `503` retry) | No (flags off in public demo) | Live BSP/SMS provider agreement, webhook secret rotation |
| **Browser voice demo & gated outbound voice pipeline** | Yes (`frontend/app.js` Web Speech + `backend/voice.py` `local_fake` & signed HTTPS `webhook` carrier adapter, disabled by default) | Yes (synthetic `SpeechRecognition` + unit tests for `STOP`, quiet hours, consent/DND gate, HMAC signing, idempotency, multilingual scripts, tenant isolation) | Yes (headless Chrome speech synthesis events on public URL; outbound voice flag off) | Approved PSTN carrier gateway, DND/consent legal sign-off, real microphone consent/recognition |
| **Metrics, receipt-based contact SLA & COD cohorts** | Yes (`backend/metrics.py`, `010_pilot_cohorts`) | Yes (unit tests for receipt vs. generated contact, denominators, cost reasons) | Partial (sandbox UI displays metrics; no real provider receipts or invoices) | Real channel/voice invoices & mature 4-week COD cohort outcomes |
| **Retention, legal holds, deletion audit & `MultiFernet` rotation** | Yes (`backend/retention.py`, `backend/crypto.py`, `RETENTION_ENABLED=false`) | Yes (legal hold, linked deletion, rotation, local PG restore drill) | No (destructive retention disabled on demo) | Owner-approved retention schedule, independent deletion ledger & staging DR drill |
| **Observability, secret scan & CI/CD** | Yes (`backend/logging_config.py`, `GET /api/ops/health/{workers,operations}`, CI) | Yes (redacted logs, Ruff, secret scan, Docker/split smokes) | `/health/ready` & Ops reads verified on Render | External alerting, on-call ownership, independent security review |
| **Canary rollout & kill switch** | Config ready (`OUTBOUND_MESSAGING_ENABLED=false`, etc.) | Yes (startup guard tests) | N/A | Owner canary sign-off & staging acceptance |

## Verification snapshot

- **Test & verification counts:** Source `8adb7fe` (including gated outbound voice pipeline & signed webhook adapter) passed **292 PostgreSQL 16 tests, zero skips, one dependency warning (28.56s)**. Earlier Render-audited source `416b2b1` passed full Chrome workflow, three container checks, a clean 300/300 local-rules replay, Ruff, JavaScript syntax and secret scan. Live audit passed seven journeys across 22 turns (8 Gemini extractions, 5 local-rules fallbacks after model unavailability and 1 local safety interception), zero browser errors and zero horizontal overflow at 1440/390/320px.
- **Deployment status:** Tested and audited live Render source is `416b2b1c6321ca2d391200709afe0b5271582f20` (redeploy after merging `8adb7fe` to update live deployment). Strict deployed Gemini/TMS/operator/STOP workflow and seven controlled interaction checks passed. Client outcome refresh: 31 shipments checked, zero errors; 2 observed RTOs, 0 delivered rescues. Provider unavailability occurred in the broader run and was handled by local fallback. Later documentation/test/evidence-only commits remain distinct from these frozen evidence revisions. See [current validation](CustomerWorkflowValidation.md).
- **Demo isolation defaults:** `AUTH_MODE=demo` and `ENABLE_EVAL_HOOKS=true` apply only to the isolated sandbox deployment. All external/destructive flags default to `false` (`OUTBOUND_MESSAGING_ENABLED=false`, `OUTBOUND_VOICE_ENABLED=false`, `MESSAGING_WEBHOOKS_ENABLED=false`, `RETENTION_ENABLED=false`).
- **Evaluation provenance:** Check `evals/results/latest_summary.json` for `revision`, `revision_sha`, `working_tree_dirty`, `fixture_sha256`, `serviceability_fixture_sha256`, `configuration`, and `environment`. The 300-case replay uses **local rules + simulated TMS** and must not be cited as live LLM accuracy or native fluency.

## Operational runbooks

### Kill switch & incident response
1. Set `OUTBOUND_MESSAGING_ENABLED=false`, `OUTBOUND_VOICE_ENABLED=false`, `MESSAGING_WEBHOOKS_ENABLED=false`, and `RETENTION_ENABLED=false` immediately to halt external messaging, outbound voice calls, and automated scrubbing without dropping audit data or active suppression records.
2. Inspect `GET /api/ops/health/workers` and `GET /api/ops/health/operations` (tenant-scoped) for `stale_workers`, `outbox_needs_review`, `outbox_dead_letter`, and `outbound_failed_or_unknown`.
3. Never delete `tms_outbox` rows or replay ambiguous writes under a new `Idempotency-Key`. Always reconcile against TMS state first. Calls already accepted by an external voice provider cannot be retracted locally; cancel via the carrier gateway if supported.

### Key rotation (`MultiFernet`)
1. Generate a new Fernet key. Move the old key to `ENCRYPTION_PREVIOUS_KEYS` and set the new key as `ENCRYPTION_KEY`.
2. Restart the service; new writes encrypt under the primary key while old rows remain readable.
3. Page through `POST /api/ops/crypto/rotate?limit=100&offset=N` (admin role) for each tenant until all pages are rotated.
4. Remove the old key from `ENCRYPTION_PREVIOUS_KEYS` only after confirming decryption works across all active rows and documented backup expiry policy is satisfied.

### Backup, restore & deletion non-resurrection
1. Export `deletion_requests` and suppression keys before restoring an older snapshot (or maintain an independent deletion ledger).
2. After restoring a backup in staging/production, replay deletions and suppressions from the ledger before re-enabling customer traffic.
3. Never lower backup expiry below the legal-hold window; pause `RETENTION_ENABLED=false` during an active incident.

### Rollback
1. Verify schema compatibility before reverting the application image. Migrations `001`–`012` are forward-only; preserve a database backup before rollout.
2. Run `POST /api/ops/recover` or allow fenced recovery workers to reconcile in-flight operations using their original idempotency keys.

## Decisions still required from owners

- Approve Meta WhatsApp templates, dedicated pilot phone, consent policy, spend limits, and webhook secret rotation schedule.
- Select production identity provider / token issuance & rotation process for `PRODUCTION_PRINCIPALS_JSON` and tenant TMS credential provisioning.
- Approve per-category retention periods (`DATA_INVENTORY`), deletion exceptions, legal holds, backup expiry, and data-owner sign-off.
- Complete qualified bilingual human review (`docs/bilingual-review.csv`) and confirm courier app display on the target TMS.
- Assign on-call ownership, alert thresholds, separate staging web/worker infrastructure, independent security review, and canary rollout approval.

Keep outbound integrations and destructive retention disabled until these gates are signed off.
