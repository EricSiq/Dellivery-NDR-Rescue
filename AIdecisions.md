# AI decisions

- Work in the existing rescue repository. Preserve the sibling pilot pack as read-only.
- Use FastAPI, SQLAlchemy and PostgreSQL as planned. Use SQLite for isolated local tests when PostgreSQL is unavailable.
- Start with the TMS adapter and persisted action state. Keep the exact eval contract and gate it with ENABLE_EVAL_HOOKS.
- Track verification in handover.md. Use actual elapsed time for the five-hour work window. Account usage pools are controlled by the host.
- Start with a single-process rolling limiter. Shared coordination is still needed before running multiple instances.
- Use Fernet to encrypt the upstream credential stored with each conversation. Require ENCRYPTION_KEY before accepting eval requests.
- Implement the initial conversation path with one model call per non-confirmation turn. Deterministic validation and explicit confirmation control writes.
- Use static HTML, CSS and browser JavaScript served by FastAPI for the first Ops console. This keeps the demo deployable as one service.
- Use a local HTTP mock transport for the 300-case replay. Live model quality needs configured provider credentials.
- Serialize conversation turns with process-local locks. Multi-instance deployment needs database coordination before enabling writes.
- Use an on-demand sync task and explicit reminder check in the initial console. Durable scheduling and restart recovery remain pending.
