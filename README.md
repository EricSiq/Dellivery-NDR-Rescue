# Dellivery NDR Rescue

FastAPI service and Ops console (`/ui/`) for resolving failed Cash-on-Delivery attempts (NDRs) across English, Hinglish, Devanagari Hindi, and Tamil — with masked LLM extraction, deterministic policy guardrails, explicit confirmation gates, and idempotent TMS write-back.

```mermaid
flowchart LR
    C["Customer Turn (EN / Hinglish / HI / TA)"] --> G["Pre-LLM Gate (STOP, Confirmation, Injection)"]
    G -->|"Normal turn"| M["PII Masking (PRIVATE{n}TOKEN Vault)"]
    M --> L["Single-Call LLM Extraction (Gemini / Groq)"]
    L --> P["Deterministic Policy (Dates, Pincode, City, Brand)"]
    G -->|"Fallback / safety"| P
    P -->|"Static template"| R["Confirm Reply (No Free-Text LLM Output)"]
    R -->|"Explicit confirm"| O["Transactional Outbox (Idempotency-Key + CAS)"]
    O -->|"GET-before-retry"| T["Dellivery TMS API (30 RPM; App Cap 25)"]
    T --> U["Ops Console (/ui/, Explainability & Metrics)"]
    G -->|"STOP"| S["Suppress + Cancel Sends + TMS Opt-Out"]
```

## Submission quick check

| Requirement | Where to verify |
| --- | --- |
| **Live console (incognito)** | [https://dellivery-ndr-rescue-6lww.onrender.com/ui/](https://dellivery-ndr-rescue-6lww.onrender.com/ui/) · [readiness](https://dellivery-ndr-rescue-6lww.onrender.com/health/ready) |
| **Public repository** | [https://github.com/EricSiq/Dellivery-NDR-Rescue](https://github.com/EricSiq/Dellivery-NDR-Rescue) (HTTP 200 anonymously; 0 secrets in history) |
| **Setup & `.env.example`** | [Run locally](#run-locally) · [`.env.example`](.env.example) |
| **Test logins** | Local: `demo` / `demo-only-change-me` (or set `DEMO_AUTO_LOGIN=true` with `DEMO_LOCAL_TMS=true`); public sandbox demo uses zero-click `DEMO_AUTO_LOGIN=true` (`AUTH_MODE=demo` only; forbidden in production) |
| **Feature status** | [Feature status](#feature-status) · [Capability matrix](docs/ProductionReadiness.md#capability-matrix) |
| **AI usage log** | [AI usage log](#ai-usage-log) |
| **Architecture (diagram, data model, trade-offs)** | [ARCHITECTURE.md](ARCHITECTURE.md) |
| **Required eval endpoints** | `POST /api/eval/conversations` and `POST /api/eval/conversations/{conversation_id}/messages` (`ENABLE_EVAL_HOOKS=true`, [contract](#live-sandbox-and-hosted-configuration)) |

---

## Documentation map

| Guide | Purpose |
| --- | --- |
| [SUBMISSION.md](SUBMISSION.md) | Live links, exact tested/audited revisions, verification summary, and 6-minute walkthrough |
| [ARCHITECTURE.md](ARCHITECTURE.md) | System diagram, conversation state machine, data model, and explicit trade-offs |
| [docs/ProductionReadiness.md](docs/ProductionReadiness.md#capability-matrix) | Single canonical capability matrix, kill switches, and external acceptance gates |
| [docs/CustomerWorkflowValidation.md](docs/CustomerWorkflowValidation.md) | Latest live browser audit, delayed-response checks, and outcome refresh evidence |
| [docs/ModelCard.md](docs/ModelCard.md) | Model versions, masking boundary, fallback order, limitations, and rollback |
| [docs/discovery.md](docs/discovery.md) | Concise 2-page discovery and scoping baseline |
| [docs/DataFlow.md](docs/DataFlow.md) · [docs/TechnicalDecisions.md](docs/TechnicalDecisions.md) | Lost-ACK sequence diagram, layer contracts, and design rationale |
| [docs/Security.md](docs/Security.md) · [docs/Deployment.md](docs/Deployment.md) · [docs/Testing.md](docs/Testing.md) | Threat boundaries, Render/split-worker/WhatsApp setup, and test strategy |
| [docs/conversation-memory.md](docs/conversation-memory.md) · [docs/memory-evaluation.md](docs/memory-evaluation.md) | Data-minimized 7-day memory ledger and paired synthetic comparison |

> **Repository hygiene:** Internal plans, scratch logs, and superseded dumps are excluded via `.gitignore` allowlists and preserved in Git history (and ignored `.local-archive/`). Production Docker installs run `uv sync --no-cache --frozen --no-dev --no-install-project` and remove `uv` from the runtime image.

---

## Run locally

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync --frozen
cp .env.example .env
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set these values in your private `.env` for a fully local synthetic demo:

| Variable | Local demo value |
| --- | --- |
| `ENABLE_EVAL_HOOKS` | `true` |
| `DEMO_LOCAL_TMS` | `true` |
| `DEMO_TMS_KEY` | `local-demo` |
| `OPS_USERNAME` | `demo` |
| `OPS_PASSWORD` | `demo-only-change-me` |
| `ENCRYPTION_KEY` | Your generated Fernet key |

Start the server and open [http://127.0.0.1:8000/ui/](http://127.0.0.1:8000/ui/):

```bash
uv run uvicorn backend.main:app --reload
```

Sign in with **Load queue**, click **Sync NDRs** (20 synthetic shipments), start a chat with `DEMO0001`, and try `"Deliver tomorrow morning"` followed by `"Yes, correct"`. Try `STOP`, takeover, operator reply, and handback on separate fresh AWBs. The in-memory mock TMS resets on restart — use a fresh local DB per demo session and never use the local mock with real customer data.

---

## Live sandbox and hosted configuration

### Environment & model setup
- Set `DEMO_LOCAL_TMS=false` and store your disposable sandbox `DEMO_TMS_KEY` and TLS-enabled PostgreSQL `DATABASE_URL` in secrets (`postgres://` / `postgresql://` URLs are normalized to psycopg).
- Configure `GEMINI_API_KEY` and optionally `GROQ_API_KEY`, `GEMINI_MODEL`, and `GROQ_MODEL`.
  - **Code defaults** (`backend/config.py`, `.env.example`, `render.yaml`): `gemini-3.5-flash-lite` and `llama-3.3-70b-versatile`.
  - **Configured overrides:** `GEMINI_MODEL="gemini-helium"` and `GROQ_MODEL="qwen/qwen3.8-27b"` (verify structured-JSON support and account quotas; historical paired studies and the 25 Dec cost sample ran on `gemini-3.5-flash-lite`).
- Without model keys, the app uses deterministic local rules. Models only receive `PRIVATE{n}TOKEN`-masked text; confirmed address values are restored locally.

### Metrics, privacy & exact eval contract
- **Refresh delivery outcomes** reads up to 50 resolved shipments per run. Distinct AWBs are counted; only observed TMS `DELIVERED` counts as a delivered rescue.
- **Opening generated** / **Median opening time** measure simulator/queue generation only. **Receipt-confirmed contact** requires provider delivery receipts (`DELIVERED`/`READ`).
- **Est. ₹ / delivered rescue** shows a configured **estimate** once model prices, priced sends, `CHAT_MESSAGE_COST_INR`, `PILOT_FIXED_COST_INR`, and observed `DELIVERED` outcomes exist (otherwise `unavailable` with the missing-input reason). Invoice-backed actuals remain separate.
- Queue timelines are masked by default; **Reveal transcript** decrypts messages only in the authenticated demo console, audits access, and sends `Cache-Control: no-store`.

With `ENABLE_EVAL_HOOKS=true`, the isolated sandbox grader uses these exact anonymous endpoints (Ops routes use HTTP Basic Auth in demo mode or bearer RBAC in `AUTH_MODE=production`):

```json
POST /api/eval/conversations
{"awb": "AWB", "tms_api_key": "sandbox-key"}
```

```json
POST /api/eval/conversations/{conversation_id}/messages
{"text": "Yes, correct"}
```

Responses return `{"conversation_id", "messages"}` and `{"messages"}` respectively.

---

## Feature status

See the **single canonical capability matrix** in [docs/ProductionReadiness.md](docs/ProductionReadiness.md#capability-matrix) for implementation, local verification, live sandbox verification, and open external gates across all subsystems — including migrations `001`–`012`, PostgreSQL coordination (`COORDINATOR_MODE=database`), bearer RBAC, native WhatsApp Cloud API adapter (`backend/whatsapp.py`), browser Web Speech, and the gated outbound voice follow-up pipeline (`backend/voice.py` with `local_fake` simulator and signed HTTPS `webhook` carrier adapter, all disabled by default).

---

## Verification & live checks

```bash
uv run pytest -q                                  # Unit + integration tests (set TEST_POSTGRES_URL for PG16)
node --check frontend/app.js                      # Frontend syntax check
uv run ruff check backend evals scripts browser_tests tests
uv run python -m scripts.check_secrets --history  # Secret scan across repo & Git history
BROWSER_CHANNEL=chrome uv run --group browser python -m browser_tests.smoke
```

Additional opt-in suites (synthetic/disposable tenants only):

- **Pilot replay:** `uv run python -m evals.run_eval PATH_TO_SAMPLE_CONVERSATIONS` (add `--stratified 30` for a repeatable language/action slice; pilot corpus stays outside Git).
- **Live TMS contract (20 scenarios):** `uv run python -m evals.live_integration --execute-live`
- **Container & PG persistence:** `docker build -t dellivery-ndr-rescue:local-check .` then `uv run python -m evals.container_smoke` and `uv run python -m evals.hosted_smoke`
- **Public Render probes:** `evals.public_smoke`, `evals.public_ops`, `evals.public_models`, `browser_tests.public_voice` (`--execute-live`), reading Ops credentials from ignored `.env.ops.local`.
- **Live model & cost checks:** `evals.live_models --provider gemini --execute-live --delay-seconds 7` and `evals.live_cost --execute-live`

---

## Deployment notes

- Build the included `Dockerfile` or run `uv run uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1` (optional [Render Blueprint](render.yaml)).
- Demo runs `PROCESS_ROLE=combined` / `COORDINATOR_MODE=local`. Multi-replica production uses `PROCESS_ROLE=web|worker` with `REQUIRE_POSTGRES=true` and `COORDINATOR_MODE=database` (advisory locks, `SKIP LOCKED` leases, fencing tokens, CAS).
- **Render free-tier limits:** Instances sleep when idle (measured ~28.4s cold start vs. ~109 ms warm on revision `7ade747`), and free PostgreSQL expires after 30 days. The public sandbox uses `DEMO_AUTO_LOGIN=true` (`AUTH_MODE=demo`, strictly rejected in `AUTH_MODE=production`); no credentials are committed in Git.

---

## Unit economics (separate denominators)

| Metric / Basis | Value | Denominator & Evidence Status |
| --- | --- | --- |
| Historical model-only sample (25 Dec 2026) | **₹0.02273** / *scheduled reattempt* | 4 synthetic `gemini-3.5-flash-lite` reattempts ($0.30/M in, $2.50/M out at ₹92.75/USD; messaging, voice, fixed = ₹0). **Not** a delivered rescue or invoice. ([pricing](https://ai.google.dev/gemini-api/docs/pricing) · [FX](https://currencyrate.live/usd-inr)) |
| Configured estimate / *observed delivered rescue* | **Estimate only** (currently `unavailable`) | Computed via `estimated_inr_per_delivered_rescue` once rates, priced sends, and observed TMS `DELIVERED` outcomes exist; invoices required separately for actuals. |
| Internal scoping assumption | ₹1.50 – ₹3.00 / rescued shipment | Earlier illustrative estimate adding assumed WhatsApp/retry/voice overhead. **Unvalidated** against invoices. |
| Client target / RTO freight | `< ₹10` ceiling; ₹150–₹200 RTO freight | Stated in client brief/transcript as benchmarks. **Not** yet validated in a live pilot cohort. |

---

## Quick demo walkthrough

1. **Happy path:** Start a chat on a fresh AWB, propose a valid IST slot (no Sundays), confirm, and show the outbox + masked inspector.
2. **Wrong-slot discrepancy:** Enable the local wrong-slot fault, confirm a fresh reattempt, click **Explain decision** to inspect expected vs. observed slots, repair, and verify — original discrepancy remains visible.
3. **Safety & control:** Test invalid pincode → corrected city fallback, `STOP` suppression, takeover → operator reply → handback, and honest metrics/eval slices.

| Interview prompt | Key talking points |
| --- | --- |
| **Wrong reschedule (Ops head)** | Immutable timeline (`action_proposed` → `customer_confirmation` → `write_discrepancy`), pause into `HUMAN_TAKEOVER`, verified correction with original discrepancy preserved. |
| **Scoping trade-offs** | Single-worker free-tier demo with outbound flags off; PG16 coordination, RBAC, WhatsApp adapter, and gated voice webhook adapter implemented behind flags pending external sign-offs. |
| **Week-1 rollout metrics** | Opening generated vs. receipt-confirmed contact (`< 30 min` target), resolved count, median resolution (`< 2 hr` target), delivery rate among terminal scheduled outcomes, RTO rate, and ₹ / observed delivered rescue. |

---

## AI usage log

- **Codex:** Initial planning, backend implementation, tests, live integration checks, and documentation.
- **Antigravity / Gemini:** Layer-by-layer audits, PII redaction & explainability API, multilingual edge-case fixes, paper-technical Ops console polish (`frontend/` & `ARCHITECTURE.md`), Mermaid diagrams, real-user QA, security headers/CORS/Render audit fixes, gated outbound voice pipeline, and per-brand policy updates.
- Design choices and verification evidence are recorded in [docs/TechnicalDecisions.md](docs/TechnicalDecisions.md) and [docs/CustomerWorkflowValidation.md](docs/CustomerWorkflowValidation.md).
