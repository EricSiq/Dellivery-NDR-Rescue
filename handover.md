# Handover

## Current state

Implementation is starting from the five-day plan. The documentation and sandbox probes are available in plan.md and docs. The repository contains uncommitted documentation changes from the previous session.

## Constraints

Work in the rescue repository. The sibling pilot pack is read-only. Keep keys and raw fixtures out of Git. User requested a five-hour work limit and a separate AI decision log.

## Verification

The backend foundation, TMS client, initial encrypted conversation storage, eval routes and model adapter are in place. Dependencies installed with uv after network access was enabled. The import check hit an incompatible route introspection assumption, so endpoint tests remain pending.

Verification on 24 December 2026 ran four core pytest checks successfully. They cover script and STOP detection, date boundaries, address fallback and serviceability, operation keys and basic masking. The eval routes still need HTTP integration tests. Model calls and live deployment remain unverified.

Next implement and verify the conversation flow with mock TMS and model responses, add concurrency protection and durable outbox recovery, and finish Ops, simulator, voice and evaluation. Configure a real Fernet key and provider credentials through environment variables. Docker engine access was denied during the initial check. Deployment and live model calls remain pending.

## Latest implementation

The HTTP tests, reconciliation fault tests and local mock transport pass with 10 pytest checks. The local eval runner accepts the external pilot JSONL and uses generated AWBs. A three-case smoke run without model credentials matched one case. The runner needs fuller scoring and fresh model runs.

Ops login, queue, takeover, sync, metrics endpoints and a static simulator shell are present. The browser uses the configured disposable DEMO_TMS_KEY and requires eval hooks enabled for the shared conversation path. The console inspector currently shows outbox status. Voice, full brand policy, automatic reminder scheduling, durable outbox recovery, migrations, deployment and full browser verification remain pending.

Run `.venv/Scripts/python.exe -m pytest -q` from the repo. Set ENCRYPTION_KEY to a generated Fernet key, OPS_PASSWORD, DEMO_TMS_KEY and provider credentials in a local .env. Set ENABLE_EVAL_HOOKS=true for the demo. Start with `.venv/Scripts/python.exe -m uvicorn backend.main:app` and open /ui/.
