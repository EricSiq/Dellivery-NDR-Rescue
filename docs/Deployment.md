# Deployment

The current deployment is a single-worker demo. Follow the [production implementation gates](ProductionImplementationPrompt.md) and [readiness assessment](ProductionReadiness.md) before enabling real messaging or multiple workers.

## Current deployment

The [public Render console](https://dellivery-ndr-rescue-6lww.onrender.com/) serves the static UI and FastAPI in one process. The readiness endpoint is `/health/ready`. Hosted mode uses PostgreSQL and a disposable TMS tenant. See [handover](../handover.md) for live validation results and limitations.

## Configure Render

1. Deploy the Docker service using `render.yaml` and configure `DATABASE_URL`, `DEMO_TMS_KEY`, `ENCRYPTION_KEY`, `OPS_USERNAME` and `OPS_PASSWORD` in Render secrets. Keep the encryption key stable across deploys.
2. Set `REQUIRE_POSTGRES=true`, `ENABLE_EVAL_HOOKS=true` for the isolated grader sandbox and `DEMO_LOCAL_TMS=false`. Eval routes accept the documented payloads without Ops authentication. Ops routes use Basic Auth.
3. Configure the approved Gemini or Groq credentials and model limits privately. Keep the NDR poller off by default. Use Sync NDRs on demand.
4. Set Render's health check path to `/health/ready`. Verify readiness, the UI and Ops login in a fresh browser. Keep credentials out of Git.

## Validation and limits

The public smoke and authenticated model checks are documented in [handover](../handover.md). A 20-minute idle probe on revision `7ade747` measured 28.375 seconds for the first readiness request and 109 ms warm. Platform spin-down was not independently observed. Check the grader deadline and pre-warm if permitted. Free PostgreSQL expires after 30 days. Export required data before expiry and arrange replacement storage.

## Operate and recover

Monitor health, error rate, queue age, failed and ambiguous writes, TMS 429s, polling lag, worker heartbeat, model availability, cost and usage. Logs contain correlation IDs and sanitized events only. Check quotas before the walkthrough and wake the free service in advance if allowed. Cold-start latency and background delay must remain explicit limitations.

For a bad release, pause automated outbound work, retain audit and ambiguous intents, roll back the application to a known revision, and use forward-compatible migrations or a reviewed database recovery plan. Reconcile in-flight writes before resuming. Rotate exposed secrets immediately. Do not reset or replay a TMS mutation blindly.

## Submission gate

Verify the remote is the authorized public repository, no secrets or sensitive data appear in tracked files or history, and required README and architecture documentation exist when implementation is submitted. The challenge asks for commits across five days. Record work honestly and do not fabricate commit dates. A working public live link, feature status, test results and AI usage log belong in the eventual README.
# Split web and worker staging

The default `PROCESS_ROLE=combined` preserves the demo deployment. For separate services, set `PROCESS_ROLE=web` on the API and `PROCESS_ROLE=worker` on the worker. Both require `REQUIRE_POSTGRES=true`, `COORDINATOR_MODE=database` and the same PostgreSQL database and encryption keys. Keep eval hooks disabled in staging.

For local staging, create an ignored `.env.staging` with the database URL, encryption keys and authentication settings. Use an isolated PostgreSQL database. Run `docker compose -f compose.sprint4.yaml build web`, then `docker compose -f compose.sprint4.yaml up -d`. The worker uses the same image. Verify `/health/ready`, worker heartbeats and queue age. Stop the worker during a synthetic job, restart it and inspect the outbox for duplicate effects. Scale the web service behind a load balancer when testing multiple replicas.

For hosted staging, configure a separate background service running `.venv/bin/python -m backend.worker` with the same image digest and environment. Hosting plans and database costs depend on the selected platform. The demo Render blueprint remains available for its existing deployment.

Set `PILOT_TENANT_ALLOWLIST` to comma-separated tenant IDs to restrict queued sends. Production outbound startup currently fails until a live provider adapter is integrated. Before a canary, rehearse backup restoration with sends disabled, reconcile suppression and idempotency records, verify courier visibility and obtain client approval. Record recovery time and data loss against agreed objectives.

