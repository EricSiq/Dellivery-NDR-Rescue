# Dellivery NDR Rescue — System Architecture

This document describes the planned architecture. [ARCHITECTURE.md](../ARCHITECTURE.md) describes the implemented single-process demo and its limitations.

## 1. High-Level Architecture & Component Interaction

The system is a **4-layer fault-tolerant pipeline** sitting between Dellivery's legacy Mock TMS Sandbox, the customer chat/voice channels, and the Gurugram Ops Console.

```text
                  ┌───────────────────────────────────────────────────────┐
                  │         Dellivery Mock TMS Sandbox (Verified)         │
                  │  • 30 RPM / key (429 + Retry-After)  • 50/page        │
                  │  • Random 500s • Dropped webhooks & dropped write ACKs│
                  └────────────▲─────────────────────────────┬────────────┘
                               │                             │
      POST /v1/shipments/{awb} │ (Idempotency-Key)           │ GET /v1/ndr (50/pg)
      GET  /v1/pincodes/{pin}  │ + Read-Before-Retry         │ GET /v1/shipments/{awb}
                               │                             ▼
                  ┌────────────┴─────────────────────────────┴────────────┐
                  │         LAYER 1: Resilient TMS Gateway                │
                  │  • Per-Key Sliding-Window Limiter (25 RPM: HIGH/LOW)  │
                  │  • Transactional Outbox (Postgres)                    │
                  │  • Read-Before-Retry Reconciler + Exp. Backoff/Jitter │
                  └────────────▲─────────────────────────────┬────────────┘
                               │                             │
┌────────────────────────┐     │                             ▼
│ Automated Eval Harness │─────┼────► ┌───────────────────────────────────┐
│ POST /api/eval/conv... │(Sync API)  │  LAYER 2: Orchestrator & FSM      │
└────────────────────────┘     │      │  • Explicit State Machine         │
                               │      │  • Slot Validator (IST 0–3d, !Sun)│
┌────────────────────────┐     │      │  • Per-Brand Policy Engine (G2)   │
│ Customer Channels      │◄───►├─────►│  • 1-Reminder + Voice Trigger     │
│ • WhatsApp Web Chat    │     │      │  • Human Takeover Lock            │
│ • Vernacular Voice Call│     │      └────────────────▲──────────────────┘
│   (Sarvam AI / WebRTC) │     │                       │
└────────────────────────┘     │      ┌────────────────▼──────────────────┐
                               │      │  LAYER 3: Safety & PII Vault      │
┌────────────────────────┐     │      │  • STOP Interceptor (All States)  │
│ Gurugram Ops Console   │◄────┘      │  • Pre-LLM PII Tokenizer (Fernet) │
│ • Live Queue & Filters │  REST/SSE  │    (<PHONE_1>, <ADDR_1>, <NAME>)  │
│ • Audit Timeline       │            │  • Post-LLM No-Promise Guardrail  │
│ • 1-Click Takeover     │            └────────────────▲──────────────────┘
│ • ₹/Rescue ROI & G2    │                             │
└────────────────────────┘            ┌────────────────▼──────────────────┐
                                      │  LAYER 4: Multilingual Agent      │
                                      │  • Script Detector (En/Hi/Ta/Hing)│
                                      │  • Structured JSON Extractor      │
                                      │  • TMS Pincode Check + City Fill  │
                                      │  • Fake-Attempt Classifier        │
                                      └───────────────────────────────────┘
```

---

## 2. Verified Mock TMS Sandbox Contract

The live probes exercised tenant creation, listing, shipment reads, all five writes and three pincode outcomes in disposable tenants. The write acknowledgments arrived normally. Fault coverage remains a separate integration check. [Sandbox reference](https://d2fx6o52qv8n2b.cloudfront.net/) · [Observed results](References.md)

| Operation | Method & Path | Verified Request / Response Behavior |
| :--- | :--- | :--- |
| **List NDRs** | `GET /v1/ndr` | Query: `status=open\|closed`, `page`, `per_page=50`, or `awb`. Returns `{data, page, per_page, total, next_page}`. Follow `next_page` until `null`. |
| **Read Shipment** | `GET /v1/shipments/{awb}` | Returns `{awb, brand, status, payment_mode, cod_amount, address, next_attempt, opted_out, timeline}`. Authoritative source for Read-Before-Retry. |
| **Schedule Reattempt** | `POST /v1/shipments/{awb}/reattempt` | Body: `{date: "YYYY-MM-DD", slot: "morning\|afternoon\|evening", note}`. Verified via `status == "REATTEMPT_SCHEDULED"`, `next_attempt.{date,slot}`, and `REATTEMPT_SCHEDULED` in `timeline`. |
| **Update Address** | `POST /v1/shipments/{awb}/address` | Body: `{line1, landmark, city, pincode}`. If customer omits `city`, auto-fill from existing shipment's `address.city`. |
| **Switch to Prepaid** | `POST /v1/shipments/{awb}/payment-mode` | Body: `{mode: "prepaid"}`. TMS triggers payment link. |
| **Confirm RTO** | `POST /v1/shipments/{awb}/rto` | Body: `{reason}`. |
| **Opt-Out** | `POST /v1/shipments/{awb}/opt-out` | Empty JSON object. Verify the resulting `opted_out` flag and its scope in contract tests. |
| **Pincode Check** | `GET /v1/pincodes/{pincode}` | Returns **HTTP 200** for both valid and invalid pins with `{pincode, valid, serviceable}` (**no `city` field**). Must inspect `valid && serviceable` in body. |

---

## 3. Step-by-Step Layer Breakdown

### Layer 1: Resilient TMS Gateway (`backend/app/tms/`)
1. **Per-Key Sliding-Window Rate Limiter (`rate_limiter.py`):**
   * Enforces a strict **25 requests per rolling 60-second window** per `tms_api_key` (avoiding initial token-bucket bursts that can trip the 30 RPM cap) and honors `Retry-After` headers on HTTP 429.
   * Splits traffic into `HIGH` priority (eval hooks, live write-backs, pincode checks, read-before-retry) and `LOW` priority (background 50/page NDR polling). `HIGH` always preempts `LOW`.
2. **Paginated Polling (`client.py`):**
   * Default to the Ops **Sync NDRs** button and targeted AWB fetches for eval/demo. Bulk sync follows `next_page` until null. A full 2,000-record scan takes 40 requests, so keep it off the synchronous eval path. The optional 60-second poller is off by default.
3. **Transactional Outbox & Read-Before-Retry (`reconciler.py`):**
   * Every TMS mutation is persisted in `tms_outbox` with a deterministic `idempotency_key = sha256(awb + ndr_id + action + canonical_payload)` and sent with the `Idempotency-Key` header.
   * **Handling Lost Write Responses:** On timeout or `5xx`, the reconciler **never blindly retries**. It first calls `GET /v1/shipments/{awb}` and checks authoritative state:
     * `reattempt`: `status == "REATTEMPT_SCHEDULED"` and `next_attempt == {date, slot}`
     * `address_update`: compare the returned city, pincode and line1 with the confirmed address. Check timeline evidence for any required field absent from the shipment response.
     * `prepaid`: `payment_mode == "PREPAID_PENDING"` with the issued `payment_link` and `PAYMENT_LINK_SENT` evidence.
     * `rto`: `status` indicates RTO confirmed
     * `opt_out`: `opted_out == true`
   * If the effect landed, mark `SUCCEEDED_RECONCILED` and record it in the timeline. If absent, retry the identical payload and key with backoff and jitter, up to four POST attempts total. Retry failed reads within the deadline before another POST. Escalate exhausted or unresolved operations to Ops.

### Layer 2: Conversation Orchestrator & Finite State Machine (`backend/app/agent/orchestrator.py`)
* **Explicit FSM (Postgres-backed):** `INITIATED` → `AWAITING_CUSTOMER` → `COLLECTING_DETAILS` → `AWAITING_CONFIRMATION` → `WRITING_TO_TMS` → `RESOLVED` | `RTO_CONFIRMED` | `OPTED_OUT` | `CLOSED_POLITELY` | `HUMAN_TAKEOVER` | `VOICE_FALLBACK`.
* **IST Date & Slot Validator:** Resolves relative dates (`kal`, `parso`, `tomorrow`, `நாளை`, `நாளை மறுநாள்`) in `Asia/Kolkata` (IST). Enforces `today <= date <= today + 3 days`, **no Sundays**, and slots strictly in `{morning, afternoon, evening}`. Never silently substitutes an invalid date—offers the nearest valid slot for confirmation.
* **Confirmation Gate:** Summarizes the exact proposed action (`reattempt`, `address_update`, `prepaid`, `rto`) and requires explicit confirmation before writing. Any new/changed customer detail invalidates the pending action and requires fresh confirmation.
* **No-Reply & Human Takeover:** Send one reminder, then hand off to Ops if silence continues. Day 4 adds a browser-callable voice fallback for eligible non-responders. Check consent, STOP and takeover before launch. Takeover suppresses automated replies while keeping STOP active.
* **Per-Brand Policy Engine (G2):** Loads per-brand JSON config (tone, allowed actions, fallback language) for all 10 pilot brands.

### Layer 3: Encrypted PII Vault & Safety Middleware (`backend/app/agent/safety.py`)
1. **Pre-LLM `STOP` Opt-Out Interceptor (Runs in ALL states):** Matches `STOP`, `stop bhejna band karo`, `बंद करो`, `நிறுத்து`, `unsubscribe` *before* LLM, takeover, or terminal-state gates. Persists local suppression, cancels pending reminders/voice, calls `POST /v1/shipments/{awb}/opt-out`, sends one polite confirmation, and blocks all future outreach.
2. **Pre-LLM Deterministic PII Vault (Encrypted):** Replaces phone numbers, customer names, and street addresses with per-conversation opaque tokens (`<PHONE_1>`, `<CUSTOMER_NAME>`, `<ADDR_1>`) before any LLM call or log write. Reversible mappings in `pii_vault` are encrypted at rest with Fernet/AES-GCM (`PII_ENCRYPTION_KEY`).
3. **Post-LLM No-Promise Guardrail:** Scans generated replies across EN, Hinglish, Hindi, and Tamil for forbidden promises (`refund`, `discount`, `cashback`, `free delivery`, `छूट`, `தள்ளுபடி`), replacing violations with a compliant template offering only re-attempt or RTO.

### Layer 4: Multilingual Agent, Pincode Tool & Bonus Features (`backend/app/agent/`)
* **Per-Turn Script & Language Detection:** Detects Devanagari (`\u0900-\u097F` → Hindi script), Tamil (`\u0B80-\u0BFF` → Tamil script), Hinglish markers (Roman script), and English.
* **Single-call structured extraction:** Use one masked model request for language, intent, entities and reply. Validate its JSON locally and capture token counts. Test Gemini 3.5 Flash-Lite and a Groq fallback available on the project account on Day 1. See [plan](../plan.md).
* **Pincode serviceability and native script (M3, Day 2):** Require six digits and both pincode flags. The response contains no city. Use the customer city or existing shipment `address.city`. Ask for city if missing or known to conflict, and include it in confirmation. Use the fixed write defaults in [References](References.md). Ship native Devanagari Hindi and Tamil replies on the same milestone.
* **Fake Delivery Attempt Flagging (Angle B):** When `reason_code` is `CUSTOMER_REFUSED` or `CUSTOMER_NOT_REACHABLE` and the customer claims the rider never called/visited, flags `suspected_fake_attempt = true` as an **unverified claim for ops review** while neutrally scheduling a verified re-attempt.
* **Browser voice fallback (Day 4):** Ship a lightweight Sarvam or Web Speech call demo. Reuse the chat orchestrator, safety policy and confirmation gates. Track browser sessions separately from actual outbound phone calls.

---

## 4. End-to-End Dataflows

### Flow A: Automated Eval Path (Synchronous Contract)
1. `POST /api/eval/conversations` with `{"awb", "tms_api_key"}` (enabled only when `ENABLE_EVAL_HOOKS=true`; unauthenticated to preserve the exact evaluator contract):
   * Fetches the NDR via the AWB filter on `GET /v1/ndr` and reads `GET /v1/shipments/{awb}` in the high-priority lane using `tms_api_key`.
   * Stores an **encrypted, short-lived** `tms_api_key_enc` binding on the `conversation` row so subsequent `/messages` turns can authenticate TMS writes without logging the key.
   * Generates reason-specific opening → returns `{"conversation_id", "messages": [{"text": "..."}]}`.
2. `POST /api/eval/conversations/{id}/messages` with `{"text": "..."}`:
   * Runs Layer 3 (`STOP` check → PII mask) → Layer 4 (language/intent extraction + `GET /v1/pincodes/{pin}` if address).
   * On `abuse` → `CLOSED_POLITELY`, **no TMS write-back**. On `off_topic` → redirect, **no write-back**. On `discount_demand` → refuse promise, **no write-back**.
   * On customer confirmation → writes to `tms_outbox` and **synchronously** executes Layer 1's Read-Before-Retry write-back before returning `{"messages": [{"text": "..."}]}`.

### Flow B: Live Ops & Simulator Path
* Ops Console (protected by simple demo login documented in `README.md`) displays live queue, filters, masked chat, immutable per-shipment timeline, 1-click Human Takeover, Brand Config Editor (G2), and KPI cards (honestly distinguishing **₹ / scheduled reattempt** in sandbox from **₹ / delivered rescue** in production).

---

## 5. Relational Data Model (PostgreSQL)

```text
shipments (awb PK, ndr_id UNIQUE, brand, reason_code, courier_remark, attempt_no,
           attempted_at, cod_amount, address_city, customer_lang, status,
           suspected_fake_attempt, created_at)
    │
    ├── 1:N ──► conversations (id PK, awb FK, state, detected_lang, pending_action_json,
    │                          pending_version, tms_api_key_enc, reminder_sent_at,
    │                          voice_triggered_at, taken_over_by, total_tokens,
    │                          estimated_cost_inr, created_at, updated_at)
    │               │
    │               ├── 1:N ──► messages (id PK, conversation_id FK, sender [customer|agent|ops],
    │               │                     channel [chat|voice], content_masked, content_raw_enc,
    │               │                     detected_lang, created_at)
    │               └── 1:N ──► pii_vault (token PK, conversation_id FK, pii_type, raw_value_enc)
    │
    ├── 1:N ──► tms_outbox (idempotency_key PK, awb FK, action_type, payload_json,
    │                       status [PENDING|IN_FLIGHT|SUCCEEDED|SUCCEEDED_RECONCILED|DEAD_LETTER],
    │                       attempts, last_error, created_at, updated_at)
    │
    └── 1:N ──► shipment_timeline (id PK, awb FK, event_type, actor [system|agent|ops|tms],
                                   metadata_json, created_at)

brand_configs (brand_name PK, tone, allow_address_update, allow_prepaid_switch,
               allowed_languages_json, max_reschedule_days, updated_at)
```

---

## 6. Free Tech Stack, Deployment & Trade-Offs

| Component | Stack | Free Hosting | Rationale |
| :--- | :--- | :--- | :--- |
| **Backend API** | Python 3.11 + FastAPI + `httpx` | **Koyeb** / **Render** (Free) | Native `async` for priority rate-limiter queues & sync eval hooks |
| **Database** | PostgreSQL (SQLAlchemy + Alembic) | **Neon.tech** (Free) | ACID transactions for `tms_outbox`, idempotency, and encrypted `pii_vault` |
| **LLM** | Gemini 3.5 Flash-Lite and account-tested Groq fallback | Verify project quotas on Day 1 | Measure native-script quality, schema validity, latency and INR cost |
| **Voice (Day 4)** | Sarvam AI or Web Speech | Verify credits and browser support | Test native speech, microphone access and fallback in incognito |
| **Frontend** | React + Vite + Tailwind CSS | **Vercel** (Free) | Instant HTTPS, split-screen WhatsApp Simulator + Ops Console |

### Key Trade-Offs
1. **On-demand sync:** Defaults to manual bulk sync and targeted fetches. Each full seeded scan takes 40 requests. Keeping the optional poller off reduces quota use and lets Neon suspend between workloads.
2. **Synchronous Outbox Flush in Eval Hooks vs. Async Worker in Prod:** Guarantees automated tests see the updated TMS state immediately on HTTP 200 while preserving the exact same `tms_outbox` + Read-Before-Retry reliability path.
3. **Single-Call Structured LLM + Deterministic Python FSM:** Eliminates multi-step tool-loop latency, keeps unit cost well below Ritu's **₹10/rescue** finance ceiling, and ensures business rules (IST dates, no Sundays, pincode validity, no promises) are enforced deterministically.
