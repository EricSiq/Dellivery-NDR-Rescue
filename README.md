# Dellivery NDR Rescue

A FastAPI application for resolving non-delivery reports, confirming customer requests and recording outcomes in the Dellivery TMS. The Ops console and chat simulator are served at `/ui/`.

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
| **Test logins** | Local example: `demo` / `demo-only-change-me` (`DEMO_LOCAL_TMS=true`); hosted disposable Ops login supplied privately in the submission form |
| **Feature status** | [Feature status](#feature-status) · [Canonical capability matrix](docs/ProductionReadiness.md#capability-matrix) |
| **AI usage log** | [AI usage log](#ai-usage-log) |
| **Architecture (diagram, data model, trade-offs)** | [ARCHITECTURE.md](ARCHITECTURE.md) |
| **Required eval endpoints** | `POST /api/eval/conversations` and `POST /api/eval/conversations/{conversation_id}/messages` (`ENABLE_EVAL_HOOKS=true`, [contract details](#live-sandbox-and-hosted-configuration)) |

The [final submission package](SUBMISSION.md) contains the live links, exact tested and audited-deployment revisions, verification results, known limitations and six-minute walkthrough.

The application also keeps a data-minimized conversation ledger in its configured database. Its snapshots contain workflow facts and address-field presence, without customer text or address values. The default retention is seven days. See the [conversation memory design](docs/conversation-memory.md) for access, deletion and privacy limits.

The [memory evaluation](docs/memory-evaluation.md) records the paired synthetic comparison and its limitations.
The [customer workflow validation](docs/CustomerWorkflowValidation.md) records edge cases, security checks and verification limits.
The [readiness assessment](docs/ProductionReadiness.md) defines production acceptance gates and remaining owner decisions.

The [workflow validation guide](docs/CustomerWorkflowValidation.md) records current acceptance evidence; [deployment](docs/Deployment.md) covers native WhatsApp setup. The [model management card](docs/ModelCard.md) summarizes model versions, masking boundary, evaluation results, limitations, and rollback.

## Documentation and repository hygiene

The published documentation is limited to maintained client, operator and model-manager guides. Start with [submission](SUBMISSION.md), [architecture](ARCHITECTURE.md), [deployment](docs/Deployment.md), [model management](docs/ModelCard.md), [security](docs/Security.md), [testing](docs/Testing.md) and [current validation](docs/CustomerWorkflowValidation.md). The discovery, data-flow, technical-decision, contract-reference, explainability and memory guides provide supporting detail.

Internal plans, AI work logs, duplicate design notes and superseded result dumps are excluded by the documentation/evidence allowlists in `.gitignore`. Existing local copies were preserved under ignored `.local-archive/`; they remain available in Git history. Removing them from the current tree does not rewrite history. Code, tests, synthetic fixtures, deployment configuration, current acceptance evidence and the two cited paired-study sources remain tracked.

Generated caches, coverage output, virtual environments, runtime databases and secrets stay out of Git and Docker build context. The working environment and databases are preserved during cleanup. Production installation uses `uv sync --no-cache --frozen --no-dev --no-install-project`; the image removes the uv build tool afterward and starts directly from `.venv/bin/uvicorn`. Never purge the conversation ledger or production data as a disk-cleanup shortcut; follow the approved retention policy.

## Run locally

Install Python 3.11+ and uv, then run `uv sync --frozen`. Copy `.env.example` to `.env` and set a Fernet key using `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep the generated key and all credentials private.

For a fully local synthetic demo, set the following values in your private `.env`.

| Variable | Local demo value |
| --- | --- |
| `ENABLE_EVAL_HOOKS` | `true` |
| `DEMO_LOCAL_TMS` | `true` |
| `DEMO_TMS_KEY` | `local-demo` |
| `OPS_USERNAME` | `demo` |
| `OPS_PASSWORD` | `demo-only-change-me` |
| `ENCRYPTION_KEY` | Your generated Fernet key |

Run `uv run uvicorn backend.main:app --reload` and open [the console](http://127.0.0.1:8000/ui/). Sign in with the local demo login above. Start a chat with `DEMO0001`, or sync the 20 synthetic NDRs first. Try “Deliver tomorrow morning”, review the proposed slot and reply “Yes, correct”. The date must be within the permitted window and cannot be Sunday. Try STOP, takeover, operator reply and handback in separate conversations. The in-memory synthetic TMS resets on restart, so use a fresh local database for each demo session.

The local login is an example for a disposable environment. Change it before exposing the console. Do not use the local mock with real customer data.

## Live sandbox and hosted configuration

Set `DEMO_LOCAL_TMS=false` and use a disposable sandbox `DEMO_TMS_KEY` for Ops. Create a tenant through the documented TMS sandbox endpoint and keep its key in the secret store. Configure `DATABASE_URL` with a TLS-enabled PostgreSQL URL for durable hosting. SQLite is the local default. PostgreSQL URLs using `postgres://` or `postgresql://` are normalized to psycopg.

Set `GEMINI_API_KEY` and optionally `GROQ_API_KEY`, `GEMINI_MODEL`, and `GROQ_MODEL` for model-assisted extraction. Code defaults in `backend/config.py`, `.env.example`, and `render.yaml` are `gemini-3.5-flash-lite` and `llama-3.3-70b-versatile`; current local/deployment overrides are configured as `GEMINI_MODEL="gemini-helium"` and `GROQ_MODEL="qwen/qwen3.8-27b"`. Verify the selected models, structured-JSON support, and quotas on the actual accounts (historical paired studies and the 25 Dec cost sample ran on `gemini-3.5-flash-lite`). Without credentials the application uses conservative local rules. The model receives a tokenized prompt, and confirmed address values are restored locally. Configure provider RPM, concurrency, timeout and cooldown through the variables in `.env.example`. Optional INR-per-million input/output rates enable estimated model-cost reporting. The eval report also uses configured chat and fixed cost allocations to estimate INR per scheduled reattempt. Confirm provider terms before using any non-synthetic data.

Use **Refresh delivery outcomes** to read up to 50 shipments with successful interventions from TMS on demand. Metrics count distinct AWBs and only count observed `DELIVERED` shipments as delivered rescues. The scheduled delivery rate excludes pending outcomes. **Opening generated** and **Median opening time** measure simulator/queue generation time only; **Receipt-confirmed contact** requires provider delivery receipts (`DELIVERED`/`READ`). Configure `CHAT_MESSAGE_COST_INR` and `PILOT_FIXED_COST_INR` for an estimated cost calculation. **Est. ₹ / delivered rescue** displays a configured **estimate** once model prices, priced sends, chat/fixed rates, and observed `DELIVERED` outcomes are all present (otherwise `unavailable` with the missing-input reason); invoice-backed actuals remain separate for finance validation. A pilot-wide RTO rate requires the full COD shipment denominator.

The queue shows a masked timeline. Select a conversation and choose **Reveal transcript** to view its encrypted messages in the authenticated demo console. Access is recorded and the response is not cached. Use synthetic data and define retention and deletion controls before handling real customer messages.

The eval hooks are disabled by default. Enable them for the sandbox grader with `ENABLE_EVAL_HOOKS=true`. The exact anonymous requests are

~~~json
POST /api/eval/conversations
{"awb":"AWB","tms_api_key":"sandbox-key"}
~~~

~~~json
POST /api/eval/conversations/{conversation_id}/messages
{"text":"Yes, correct"}
~~~

The first response contains `conversation_id` and `messages`. The second contains `messages`. Ops endpoints use HTTP Basic authentication. Serve the application over HTTPS and use a disposable demo login. The anonymous eval gate is intended for an isolated sandbox deployment.

## Verification

Add `--stratified 30` to the local replay command for a repeatable language/action slice including pincode rejection and safety cases. The selector uses gold labels to choose cases only. Run the full corpus for the release check.

The browser smoke defaults to installed Edge. Set `BROWSER_CHANNEL=chrome` to use installed Chrome, as in CI.

Run `uv run pytest -q` and `node --check frontend/app.js`. With Microsoft Edge installed, run `uv run --group browser python -m browser_tests.smoke` for an isolated headless console walkthrough. This exercises the synthetic UI without microphone access. To replay the external pilot corpus without TMS traffic, run `uv run python -m evals.run_eval PATH_TO_SAMPLE_CONVERSATIONS`. The corpus stays outside Git. The replay uses a fixed Monday in IST, a local mock TMS and the configured model or local rules. Its action, detail, safety and template checks are limited automated assertions. Review language quality and behavior manually.

The opt-in command `uv run python -m evals.live_integration --execute-live` creates a disposable sandbox tenant and performs 20 write scenarios. It tests pagination, all five mutations, repeated confirmations, invalid pincodes and an injected lost acknowledgment. It consumes TMS quota and can take several minutes.

## Deployment

Build the included Dockerfile or run `uv run uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1`. Configure secrets through the host. Check `/health/live` and `/health/ready`, then measure cold and warm eval latency on the actual host. The single-replica demo uses local coordination by default (`COORDINATOR_MODE=local`); production multi-replica deployments require PostgreSQL and `COORDINATOR_MODE=database` (forward-only migrations `001`–`012`, advisory locks, leases, and fencing tokens).

For a local image smoke, run `docker build -t dellivery-ndr-rescue:local-check .` followed by `uv run python -m evals.container_smoke`. The test starts and removes its own synthetic container.

Run `uv run python -m evals.hosted_smoke` to verify hosted-mode startup and restart persistence against a disposable PostgreSQL container. Docker may need to pull `postgres:16`.

Open the [public Ops console and walkthrough](https://dellivery-ndr-rescue-6lww.onrender.com/). The public readiness endpoint is [health/ready](https://dellivery-ndr-rescue-6lww.onrender.com/health/ready). See [deployment](docs/Deployment.md), [implemented architecture](ARCHITECTURE.md), [technical decisions](docs/TechnicalDecisions.md) and [current validation](docs/CustomerWorkflowValidation.md).

An optional [Render Blueprint](render.yaml) is included for an isolated sandbox deployment. The deployment guide covers required secrets and the cold-start probe.

## Feature status

See the **single canonical capability matrix** in [docs/ProductionReadiness.md](docs/ProductionReadiness.md#capability-matrix) for current implementation, local verification, live sandbox verification, and external acceptance status across all subsystems (including migrations `001`–`012`, native WhatsApp Cloud API adapter `backend/whatsapp.py`, bearer RBAC in `AUTH_MODE=production`, receipt-based contact metrics, inbound browser Web Speech, and the gated outbound voice follow-up pipeline `backend/voice.py` with simulated `local_fake` adapter — live PSTN carrier dialing remains unimplemented).

## Live validation

Run `uv run python -m evals.public_smoke https://dellivery-ndr-rescue-6lww.onrender.com --execute-live` to create a disposable TMS tenant and verify public write-back, duplicate confirmation and STOP. Existing Ops credentials can be supplied through `PROBE_OPS_USERNAME` and `PROBE_OPS_PASSWORD` to check login and recovery.

For authenticated checks, securely load `OPS_USERNAME`, `OPS_PASSWORD` and `DEMO_TMS_KEY` from the ignored local `.env.ops.local` file or your secret manager. Run `uv run python -m evals.public_ops https://dellivery-ndr-rescue-6lww.onrender.com --execute-live` for chat, write-back, STOP and recovery. Run `uv run python -m evals.public_models https://dellivery-ndr-rescue-6lww.onrender.com --execute-live` for the four-language deployed model check. These commands modify only the configured disposable demo tenant.

With the browser dependency group and Chrome installed, `uv run --group browser python -m browser_tests.public_voice https://dellivery-ndr-rescue-6lww.onrender.com --execute-live` checks native speech synthesis events in headless Chrome. It creates a demo conversation and does not access the microphone. Audible speaker output and microphone recognition require a separate interactive check.

The Render demo uses a free PostgreSQL database. Render expires free databases after 30 days. Export needed data and arrange a replacement before expiry. See [Render free limits](https://render.com/docs/free).

**Public demo Ops login:** Disposable sandbox-only Ops credentials (`OPS_USERNAME` / `OPS_PASSWORD`) are stored outside Git in `.env.ops.local` and Render environment variables — **provide the disposable demo login in the hackathon submission form** so graders can sign in using an incognito window without committing secrets to a public repository. Keep `DEMO_TMS_KEY` and `ENCRYPTION_KEY` strictly private.

After 20 minutes without application requests, the first readiness response on revision `7ade747` took 28.4 seconds. The next took 109 ms. This is consistent with a free-instance wake-up. Allow for a slow first request during the walkthrough.

Run `uv run python -m evals.live_models --provider gemini --execute-live --delay-seconds 7` with the provider key in the environment. The checks use synthetic messages. The live cost harness is `uv run python -m evals.live_cost --execute-live` and requires explicit INR token rates and messaging and fixed-cost allocations.

### Unit economics: separate denominators and unvalidated ceilings

| Metric / Basis | Value | Denominator & Evidence Status |
| --- | --- | --- |
| Historical model-only sample (25 Dec 2026) | **₹0.02273** / *scheduled reattempt* | Synthetic sample of 4 Gemini 3.5 Flash-Lite reattempts ($0.30/M input, $2.50/M output at ₹92.75/USD; messaging, voice, and fixed costs = ₹0). **Not** a delivered rescue and **not** an invoice. See [Google pricing](https://ai.google.dev/gemini-api/docs/pricing) and [reference FX](https://currencyrate.live/usd-inr). |
| Configured cost estimate per *observed delivered rescue* | **Estimate only** (currently `unavailable`) | Displays a configured estimate via `estimated_inr_per_delivered_rescue` once model prices, priced sends, chat/fixed rates, and observed TMS `DELIVERED` outcomes exist (otherwise `unavailable` with the missing-input reason). Invoice-backed actuals are required separately for finance validation. |
| Internal scoping assumption (not client target) | ₹1.50 – ₹3.00 / rescued shipment | Earlier illustrative estimate adding assumed WhatsApp session fees and retry/voice overhead. **Unvalidated** against actual invoices. |
| Client escalation ceiling / RTO freight cost | < ₹10 ceiling; ₹150–₹200 RTO freight | Stated in the client brief/transcript as pilot targets/benchmarks. Neither the < ₹10 all-in ceiling nor avoided-RTO savings have been validated in a live pilot cohort. |

A **scheduled reattempt** is not an **observed delivered rescue**. Do not compare ₹0.02273 directly against ₹1.50–₹3.00 or ₹10 without matching denominators and including all channel, voice, and fixed costs.

## Walkthrough

1. Start a synthetic chat, propose a delivery slot and confirm it. Show the outbox and the masked inspector.
2. For the wrong-reschedule walkthrough with Ritu, enable the local wrong-slot fault, start a fresh reattempt and confirm it. Select the conversation and click **Explain decision** to inspect the expected (`date · slot`) and observed slots. Correct the synthetic booking and verify the TMS state. The original discrepancy remains visible. In a live sandbox, an authorized operator must correct the booking in TMS before verification.
3. Explain on-demand sync and the separate local and live tests.

| Interview prompt | Key talking points |
| --- | --- |
| **Wrong reschedule (Ops head role-play)** | Show the immutable audit timeline (`action_proposed` → `customer_confirmation` → `write_discrepancy` with expected vs. observed slot), explain why automation paused into `HUMAN_TAKEOVER` rather than double-booking, verify the TMS correction, and preserve the original discrepancy event. |
| **Scoping trade-offs** | Sandbox demo runs single-worker FastAPI on Render free tier with `AUTH_MODE=demo` and `OUTBOUND_MESSAGING_ENABLED=false`; production RBAC, PostgreSQL coordination, migrations `001`–`012`, and the native WhatsApp adapter (`backend/whatsapp.py`) are implemented behind flags while outbound PSTN, approved templates, IdP/SSO, and live pilot acceptance remain open. |
| **Week-1 rollout metrics** | Opening generated vs. receipt-confirmed contact (`< 30 min` client target), resolved count, median resolution time (`< 2 hr` target), observed `DELIVERED` rate among terminal scheduled outcomes, confirmed RTO rate, and ₹ per **observed delivered rescue** (requires configured cost inputs and observed deliveries; invoices validate actuals). |

## AI usage log

- **Codex:** Initial planning, backend implementation, tests, live integration checks, and documentation.
- **Antigravity / Gemini:** Layer-by-layer audits, PII redaction & explainability API, multilingual edge-case fixes, paper-technical Ops console overhaul (see `frontend/` and `ARCHITECTURE.md`), real-user QA, security headers/CORS/Render audit fixes, and per-brand language/reminder/prepaid updates.
- Engineering choices and verification evidence are recorded in [technical decisions](docs/TechnicalDecisions.md) and [current validation](docs/CustomerWorkflowValidation.md).
