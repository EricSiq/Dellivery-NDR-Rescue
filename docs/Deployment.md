# Deployment

See [current workflow validation](CustomerWorkflowValidation.md) for release evidence and [production readiness](ProductionReadiness.md) for outstanding acceptance gates. Native WhatsApp configuration is documented below.

The current deployment is a single-worker demo. Follow the [production implementation gates](ProductionReadiness.md) and [readiness assessment](ProductionReadiness.md) before enabling real messaging or multiple workers.

## Current deployment

The [public Render console](https://dellivery-ndr-rescue-6lww.onrender.com/) serves the static UI and FastAPI in one process. The readiness endpoint is `/health/ready`. Hosted mode uses PostgreSQL and a disposable TMS tenant. See [current validation](CustomerWorkflowValidation.md) for live validation results and limitations.

## Configure Render

1. Deploy the Docker service using `render.yaml` and configure `DATABASE_URL`, `DEMO_TMS_KEY`, `ENCRYPTION_KEY`, `OPS_USERNAME` and `OPS_PASSWORD` in Render secrets. Keep the encryption key stable across deploys.
2. Set `REQUIRE_POSTGRES=true`, `ENABLE_EVAL_HOOKS=true` for the isolated grader sandbox and `DEMO_LOCAL_TMS=false`. Eval routes accept the documented payloads without Ops authentication. Ops routes use Basic Auth.
3. Configure the approved Gemini or Groq credentials and model limits privately. Keep the NDR poller off by default. Use Sync NDRs on demand.
4. Set Render's health check path to `/health/ready`. Verify readiness, the UI and Ops login in a fresh browser. Keep credentials out of Git.

## Validation and limits

The public smoke and authenticated model checks are documented in [current validation](CustomerWorkflowValidation.md). A 20-minute idle probe on revision `7ade747` measured 28.375 seconds for the first readiness request and 109 ms warm. Platform spin-down was not independently observed. Check the grader deadline and pre-warm if permitted. Free PostgreSQL expires after 30 days. Export required data before expiry and arrange replacement storage.

## Operate and recover

Monitor health, error rate, queue age, failed and ambiguous writes, TMS 429s, polling lag, worker heartbeat, model availability, cost and usage. Logs contain correlation IDs and sanitized events only. Check quotas before the walkthrough and wake the free service in advance if allowed. Cold-start latency and background delay must remain explicit limitations.

For a bad release, pause automated outbound work, retain audit and ambiguous intents, roll back the application to a known revision, and use forward-compatible migrations or a reviewed database recovery plan. Reconcile in-flight writes before resuming. Rotate exposed secrets immediately. Do not reset or replay a TMS mutation blindly.

## Submission gate

Verify the remote is the authorized public repository, no secrets or sensitive data appear in tracked files or history, and required README and architecture documentation exist when implementation is submitted. The challenge asks for commits across five days. Record work honestly and do not fabricate commit dates. A working public live link, feature status, test results and AI usage log belong in the eventual README.
# Split web and worker staging

An inactive [staging blueprint](../deploy/render.staging.yaml) defines separate web, worker and PostgreSQL resources. It has not been applied. Review Render plan availability, worker charges and the database expiry before creating a Blueprint from this file on the intended branch. Keep the existing demo blueprint unchanged.

Set the same `ENCRYPTION_KEY` and `PRODUCTION_PRINCIPALS_JSON` securely on both services. The latter is an array of objects containing `token_sha256`, `tenant_id`, `actor_id` and `role`. Generate a high-entropy bearer token locally and store only its SHA-256 digest in the configuration. Use the console's Production token sign-in option with the original token. Keep tokens in a password manager. Configure approved model keys privately if needed. The blueprint keeps outbound messaging and eval hooks disabled. Configure provider credentials and obtain a separate canary approval before enabling sends.

Verify web readiness, authenticated worker heartbeat and tenant boundaries after deployment. Use synthetic data for recovery and model checks. Do not interpret a successful readiness check as provider delivery or courier visibility evidence.

The default `PROCESS_ROLE=combined` preserves the demo deployment. For separate services, set `PROCESS_ROLE=web` on the API and `PROCESS_ROLE=worker` on the worker. Both require `REQUIRE_POSTGRES=true`, `COORDINATOR_MODE=database` and the same PostgreSQL database and encryption keys. Keep eval hooks disabled in staging.

For local staging, create an ignored `.env.staging` with the database URL, encryption keys and authentication settings. Use an isolated PostgreSQL database. Run `docker compose -f compose.sprint4.yaml build web`, then `docker compose -f compose.sprint4.yaml up -d`. The worker uses the same image. Verify `/health/ready`, worker heartbeats and queue age. Stop the worker during a synthetic job, restart it and inspect the outbox for duplicate effects. Scale the web service behind a load balancer when testing multiple replicas.

For hosted staging, configure a separate background service running `.venv/bin/python -m backend.worker` with the same image digest and environment. Hosting plans and database costs depend on the selected platform. The demo Render blueprint remains available for its existing deployment.

Set `PILOT_TENANT_ALLOWLIST` to restrict queued sends. WhatsApp requires a single matching tenant, approved templates and signed webhook configuration. Production rejects the fake adapter. Before a canary, rehearse backup restoration with sends disabled, reconcile suppression and idempotency records, verify courier visibility and obtain client approval. Record recovery time and data loss against agreed objectives.

# WhatsApp pilot configuration

Set `CHANNEL_PROVIDER=whatsapp`, `WHATSAPP_PHONE_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_GRAPH_VERSION` and `WHATSAPP_TENANT_ID`. Set `PILOT_TENANT_ALLOWLIST` to the same tenant ID. Use a supported Graph API version and approved templates from the client's WhatsApp Business account. Store tokens in the hosting secret manager.

`WHATSAPP_TEMPLATES_JSON` maps internal template names and language codes to approved provider names and locale codes. For example, `{"ndr_opening":{"en":{"name":"approved_opening","language":"en_US","body_parameter":true}}}`. Enable a body parameter only when the approved template defines one. Configure each supported language and message type. Operator replies require an approved compatible template.

Configure `WHATSAPP_APP_SECRET` and `WHATSAPP_VERIFY_TOKEN` for the native `/api/webhooks/whatsapp` callback. Alternatively, a trusted gateway may sign normalized requests using `MESSAGING_WEBHOOK_SECRET`, `x-webhook-timestamp` and `x-webhook-signature`. Use the phone ID as `external_id`, stable event IDs and the provider message ID for receipts. Native ambiguous replies enter the tenant-scoped routing review queue.

Test with an approved handset and inspect actual delivery receipts before enabling a pilot. Reconcile `UNKNOWN_NEEDS_REVIEW` sends manually before attempting another message. Import all COD shipments, including pending outcomes, through `PUT /api/ops/pilot/cohorts/cod` using an administrator token. Supply channel and voice costs in INR when known. Cohort cost fields exclude model and fixed costs.

