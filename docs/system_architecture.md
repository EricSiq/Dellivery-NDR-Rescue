# System architecture

For production targets and acceptance gates, see [Production readiness](ProductionReadiness.md) and the [implementation prompt](ProductionImplementationPrompt.md).

The current implementation is documented in [Implemented architecture](../ARCHITECTURE.md). It uses FastAPI, a static HTML/CSS/JavaScript console, SQLAlchemy with PostgreSQL on Render, and a single application process. The architecture document covers the request path, outbox, recovery, Ops and deployment limits.

See [Deployment](Deployment.md) for hosting configuration and [handover](../handover.md) for live validation results.
