# Deployment roadmap

## Current state

The repository includes a single-worker Dockerfile, CI, health endpoints and a static console served by FastAPI. Configure a managed PostgreSQL URL and secrets through the hosting platform. The public deployment and cold-start checks remain unverified. See [README](../README.md) for setup and [handover](../handover.md) for blockers.

## Render sandbox deployment

1. Review the current [free service limits](https://render.com/docs/free) and [Blueprint specification](https://render.com/docs/blueprint-spec). Render documents a 15-minute idle spin-down and approximately one-minute wake time. Free local files are ephemeral.
2. In an authorized Render account, create a Blueprint from this repository's `render.yaml`. The Blueprint selects a free Docker web service and prompts for `DATABASE_URL` and `DEMO_TMS_KEY`. Supply a TLS-enabled managed PostgreSQL URL and a disposable TMS sandbox key. Grant Render access to the private repository if needed.
3. Render generates the Fernet key and Ops password. Retrieve the password from the service's environment for the authorized demo operator. Keep both secrets out of Git. Add model keys only after reviewing provider terms and quotas.
4. Verify `/health/ready`, `/ui/` and Ops login. Hosted mode refuses to start with SQLite, missing demo credentials or an invalid encryption key. The anonymous eval hooks are enabled for the isolated sandbox.
5. After at least 15 minutes without traffic, measure the first request and warm latency. For an authorized sandbox AWB, set `PROBE_TMS_KEY` privately and run `uv run python -m evals.host_probe https://YOUR-SERVICE.onrender.com --awb YOUR_SANDBOX_AWB --eval-first --expect-revision COMMIT_SHA`. This creates two conversations and performs TMS reads. It does not send a confirmation or perform a write. Use `--idle-seconds 960` only if you intend the probe to wait.
6. Verify the UI in a fresh browser and record the URL, revision and measured timings in the README. Compare the result with the actual grader deadline. If Render is too slow, evaluate another authorized host while time remains.

The probe's first request is only a cold-start measurement when the service was actually idle. Render's generated 256-bit secret is compatible with Fernet's base64 key format. The deployment has not been created or measured from this workspace.

This plan targets a free hackathon demonstration. Provider plans, regional availability, terms and quotas change. Verify them at deployment time and obtain data-owner approval before processing real data. Free hosting cannot by itself guarantee availability or timely background work.

## 1. Select and budget services

1. Verify a free static frontend, API web service and managed PostgreSQL fit the project and account terms. Candidate references are [Vercel Hobby](https://vercel.com/docs/plans/hobby), [Render free services](https://render.com/docs/free) and [Neon plans](https://neon.com/docs/introduction/plans). Confirm permitted use, limits, expected usage and whether a payment method or overage billing applies. Alternative providers require the same review.
2. Render documents about one minute to wake after idle spin-down. Measure cold and warm synchronous eval latency against the grader deadline before grading. Compare Koyeb with the same checks if Render misses the deadline, and pre-warm before grading if permitted. Koyeb also supports scale-to-zero. [Render free services](https://render.com/docs/free) · [Koyeb instances](https://www.koyeb.com/docs/reference/instances)
3. Default to **Sync NDRs** and targeted eval/demo fetches. Leave the optional 60-second poller off to conserve TMS requests and let Neon suspend. Keep reminders durable and recover overdue jobs after wake-up. [Neon plans](https://neon.com/docs/introduction/plans)

## 2. Prepare build and configuration

1. Use separate local, test and demo environments and isolated TMS tenants. Pin dependencies, commit reproducible lockfiles when implementation begins, and run migrations explicitly. Keep secrets in the provider's secret store, never in frontend variables or repository history.
2. Configure database TLS, allowed frontend origin, API base URL, model and provider settings, TMS base URL and credential, timezone, logging, quotas and `ENABLE_EVAL_HOOKS`. Maintain a non-secret `.env.example` when code exists. Scope keys to the minimum needed and rotate test credentials after exposure.
3. Build frontend and backend in clean environments. Bind the backend to the platform-provided port and provide liveness and readiness checks that do not expose secrets. Keep one API instance initially if the limiter or scheduler is process-local; before scaling, make quota and job coordination shared.
4. Apply reviewed migrations with a backup and rollback plan. Check database connections, TLS, schema version and a safe read. Avoid storing durable data on an ephemeral filesystem.

## 3. Release and verify

1. Deploy the container, verify health and a sanitized dependency check, then open the bundled console at `/ui/`. Verify authentication and object-level access from a fresh browser session.
2. Enable the grader routes solely with `ENABLE_EVAL_HOOKS=true`. Run both exact payloads without app login, cookie or auth header. Verify synchronous write-back with a dropped acknowledgment and a transient write failure. Apply simple demo authentication only to Ops Console routes.
3. Run a complete synthetic conversation, valid confirmation, TMS verification, timeline, takeover, opt-out and dashboard check. Test a cold start, restart during a pending job, reconnect to Postgres, and restore from a backup or documented reset. Confirm frontend in an incognito window without disclosing secrets.
4. Record the deployment URL, revision, test results, limits and disposable Ops demo login in the README once configured. Keep TMS keys, real account credentials and infrastructure secrets in secret storage.

## 4. Operate and recover

Monitor health, error rate, queue age, failed and ambiguous writes, TMS 429s, polling lag, worker heartbeat, model availability, cost and usage. Logs contain correlation IDs and sanitized events only. Check quotas before the walkthrough and wake the free service in advance if allowed. Cold-start latency and background delay must remain explicit limitations.

For a bad release, pause automated outbound work, retain audit and ambiguous intents, roll back the application to a known revision, and use forward-compatible migrations or a reviewed database recovery plan. Reconcile in-flight writes before resuming. Rotate exposed secrets immediately. Do not reset or replay a TMS mutation blindly.

## Submission gate

Verify the remote is the authorized public repository, no secrets or sensitive data appear in tracked files or history, and required README and architecture documentation exist when implementation is submitted. The challenge asks for commits across five days. Record work honestly and do not fabricate commit dates. A working public live link, feature status, test results and AI usage log belong in the eventual README.
