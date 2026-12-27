# Deployment

Operational guide for the single-worker Render demo, split web/worker staging, and WhatsApp pilot configuration. See [CustomerWorkflowValidation.md](CustomerWorkflowValidation.md) for release evidence and [ProductionReadiness.md](ProductionReadiness.md) for external acceptance gates.

---

## Current demo deployment (Render)

The [public Render console](https://dellivery-ndr-rescue-6lww.onrender.com/ui/) serves the static UI and FastAPI in one process (`PROCESS_ROLE=combined`, `COORDINATOR_MODE=local`). Readiness is exposed at `/health/ready` against PostgreSQL and a disposable sandbox TMS tenant.

### Configure Render

1. Deploy the Docker service using [`render.yaml`](../render.yaml) and set `DATABASE_URL`, `DEMO_TMS_KEY`, `ENCRYPTION_KEY`, `OPS_USERNAME`, and `OPS_PASSWORD` in Render secrets (keep `ENCRYPTION_KEY` stable across deploys).
2. Set `REQUIRE_POSTGRES=true`, `ENABLE_EVAL_HOOKS=true` (isolated grader sandbox only), and `DEMO_LOCAL_TMS=false`. Eval routes accept the documented payloads anonymously; Ops routes use Basic Auth.
3. Configure Gemini/Groq keys and model limits privately. Leave the optional 60s NDR poller **off** by default and use **Sync NDRs** on demand.
4. Set the Render health-check path to `/health/ready`. Verify readiness, UI load, and Ops login in an incognito window.

### Free-tier limits & monitoring

- **Cold start & expiry:** An idle probe on revision `7ade747` measured `28.375s` cold and `109 ms` warm. Free PostgreSQL expires after 30 days — export required data beforehand.
- **Monitor:** Health, error rate, queue age, failed/ambiguous writes, TMS 429s, polling lag, worker heartbeats, model availability, cost, and usage. Logs contain correlation IDs and sanitized events only.
- **Bad release rollback:** Pause outbound flags (`OUTBOUND_MESSAGING_ENABLED=false`, `OUTBOUND_VOICE_ENABLED=false`, `MESSAGING_WEBHOOKS_ENABLED=false`, `RETENTION_ENABLED=false`), keep audit and ambiguous intents intact, roll back to a known image, and reconcile in-flight writes before resuming. Never replay a TMS mutation under a new key.

---

## Split web and worker staging

An inactive blueprint at [`deploy/render.staging.yaml`](../deploy/render.staging.yaml) defines separate web, worker, and PostgreSQL resources. It has **not** been applied; review Render plan availability, worker cost, and DB expiry before creating a Blueprint.

- **Environment:** Set `PROCESS_ROLE=web` on the API and `PROCESS_ROLE=worker` on the background worker (running `.venv/bin/python -m backend.worker`), both with `REQUIRE_POSTGRES=true`, `COORDINATOR_MODE=database`, `ENABLE_EVAL_HOOKS=false`, and the **same** `DATABASE_URL`, `ENCRYPTION_KEY`, and `PRODUCTION_PRINCIPALS_JSON`.
- **Principals format:** JSON array of `{token_sha256, tenant_id, actor_id, role}` objects. Store only SHA-256 digests in config; use the raw high-entropy token via the console's **Production token** option.
- **Local staging (`compose.sprint4.yaml`):** Put secrets in ignored `.env.staging`, then run:

```bash
docker compose -f compose.sprint4.yaml build web
docker compose -f compose.sprint4.yaml up -d
```

- **Pre-canary checks:** Verify `/health/ready`, worker heartbeats, and tenant boundaries; test killing and restarting the worker during a synthetic job; set `PILOT_TENANT_ALLOWLIST` to restrict queued sends; rehearse backup restore with sends disabled; confirm courier-app visibility and owner sign-off.

---

## WhatsApp pilot configuration

Production rejects the fake adapter and requires a single matching tenant in `PILOT_TENANT_ALLOWLIST`, approved Meta templates, and signed webhooks.

| Variable | Purpose |
| --- | --- |
| `CHANNEL_PROVIDER=whatsapp` | Enables native WhatsApp Cloud API adapter (`backend/whatsapp.py`) |
| `WHATSAPP_PHONE_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_GRAPH_VERSION`, `WHATSAPP_TENANT_ID` | Meta WABA credentials and scoped tenant (store tokens in secret manager) |
| `WHATSAPP_TEMPLATES_JSON` | Maps internal template names and language codes to approved provider names, e.g. `{"ndr_opening":{"en":{"name":"approved_opening","language":"en_US","body_parameter":true}}}` |
| `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` | Verifies native `/api/webhooks/whatsapp` callbacks (or use gateway HMAC via `MESSAGING_WEBHOOK_SECRET`, `x-webhook-timestamp`, `x-webhook-signature`) |

Before enabling a pilot, test on an approved handset and inspect real delivery receipts. Reconcile `UNKNOWN_NEEDS_REVIEW` sends manually before retrying. Import all COD shipments (including pending outcomes) via `PUT /api/ops/pilot/cohorts/cod` with an admin token.

---

## Pre-submission gate

Confirm the remote is public, no secrets or sensitive data appear in tracked files or history, `README.md` and `ARCHITECTURE.md` reflect the current code, and the live link works in incognito. Record work and commit history honestly.
