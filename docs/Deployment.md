# Deployment roadmap

This plan targets a free hackathon demonstration. Provider plans, regional availability, terms and quotas change. Verify them at deployment time and obtain data-owner approval before processing real data. Free hosting cannot by itself guarantee availability or timely background work.

## 1. Select and budget services

1. Verify a free static frontend, API web service and managed PostgreSQL fit the project and account terms. Candidate references are [Vercel Hobby](https://vercel.com/docs/plans/hobby), [Render free services](https://render.com/docs/free) and [Neon plans](https://neon.com/docs/introduction/plans). Confirm permitted use, limits, expected usage and whether a payment method or overage billing applies. Alternative providers require the same review.
2. Render documents spin-down after 15 minutes without inbound traffic and a wake-up of about one minute. Budget that separately from the synchronous eval deadline. Render also offers free static hosting if the selected frontend plan is unsuitable. Neon documents free scale-to-zero and usage limits. Estimate the 300-conversation evaluation load, including retries and model quotas, and reserve headroom. [Render free services](https://render.com/docs/free) · [Neon plans](https://neon.com/docs/introduction/plans)
3. Choose a durable scheduler or demonstrate a single process with durable database jobs, leases, restart recovery and visible missed-job handling. A sleeping web service cannot guarantee timely background reminders. If no free always-on worker is available, disclose the limitation and exercise recovery during the walkthrough.

## 2. Prepare build and configuration

1. Use separate local, test and demo environments and isolated TMS tenants. Pin dependencies, commit reproducible lockfiles when implementation begins, and run migrations explicitly. Keep secrets in the provider's secret store, never in frontend variables or repository history.
2. Configure database TLS, allowed frontend origin, API base URL, model and provider settings, TMS base URL and credential, timezone, logging, quotas and `ENABLE_EVAL_HOOKS`. Maintain a non-secret `.env.example` when code exists. Scope keys to the minimum needed and rotate test credentials after exposure.
3. Build frontend and backend in clean environments. Bind the backend to the platform-provided port and provide liveness and readiness checks that do not expose secrets. Keep one API instance initially if the limiter or scheduler is process-local; before scaling, make quota and job coordination shared.
4. Apply reviewed migrations with a backup and rollback plan. Check database connections, TLS, schema version and a safe read. Avoid storing durable data on an ephemeral filesystem.

## 3. Release and verify

1. Deploy the backend, verify health and a sanitized dependency check, then deploy the frontend pointing at the correct HTTPS origin. Verify CORS, authentication and object-level access from a fresh browser session.
2. Enable eval hooks only for the intended demo, confirm evaluator access without breaking the required payloads, and use an isolated sandbox key. Test both exact routes and synchronous write-back against the mock TMS, including a lost response.
3. Run a complete synthetic conversation, valid confirmation, TMS verification, timeline, takeover, opt-out and dashboard check. Test a cold start, restart during a pending job, reconnect to Postgres, and restore from a backup or documented reset. Confirm frontend in an incognito window without disclosing secrets.
4. Record deployment URL, revision, migration version, environment, tested model, test timestamp, known limitations, quota remaining and a safe demo account procedure in the eventual README. Ensure access credentials are shared securely rather than embedded publicly.

## 4. Operate and recover

Monitor health, error rate, queue age, failed and ambiguous writes, TMS 429s, polling lag, worker heartbeat, model availability, cost and usage. Logs contain correlation IDs and sanitized events only. Check quotas before the walkthrough and wake the free service in advance if allowed. Cold-start latency and background delay must remain explicit limitations.

For a bad release, pause automated outbound work, retain audit and ambiguous intents, roll back the application to a known revision, and use forward-compatible migrations or a reviewed database recovery plan. Reconcile in-flight writes before resuming. Rotate exposed secrets immediately. Do not reset or replay a TMS mutation blindly.

## Submission gate

Verify the remote is the authorized public repository, no secrets or sensitive data appear in tracked files or history, and required README and architecture documentation exist when implementation is submitted. The challenge asks for commits across five days. Record work honestly and do not fabricate commit dates. A working public live link, feature status, test results and AI usage log belong in the eventual README.
