# Dellivery NDR Rescue

An in-progress FastAPI application for multilingual delivery recovery. It includes a TMS adapter, conversation API, local sandbox substitute and an Ops console at `/ui/`.

## Local setup

1. Install Python 3.11+ and uv.
2. Run `uv sync`.
3. Copy `.env.example` to `.env`. Generate a Fernet key with `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and set `ENCRYPTION_KEY`.
4. Set a disposable `OPS_PASSWORD`, `DEMO_TMS_KEY` and model provider credentials. Enable `ENABLE_EVAL_HOOKS=true` for the sandbox demo.
5. Run `uv run uvicorn backend.main:app --reload` and open `http://127.0.0.1:8000/ui/`. Sign in using the configured Ops username and password.

The default database is local SQLite. Set `DATABASE_URL` to a PostgreSQL SQLAlchemy connection URL for hosted use. Keep the environment file private. The current schema initializes on startup and needs migrations before a persistent deployment.

## Verification

Run `uv run pytest -q`. The external pilot JSONL can be evaluated with `uv run python -m evals.run_eval PATH_TO_SAMPLE_CONVERSATIONS`. Evaluation uses a local TMS and configured model credentials. Keep pilot data outside Git.

## Status

The API, initial conversation flow, TMS reconciliation, Ops shell and browser voice input are under development. The live model, full multilingual quality, durable recovery, scheduling and hosted deployment need further verification. See [handover](handover.md) and [AI decisions](AIdecisions.md) for current limitations.

## AI usage log

Codex assisted with planning, implementation, test scaffolding and documentation. Review the decision log for the engineering choices and verification history.
