# Dellivery NDR Rescue — System Architecture

## 1. High-Level Architecture & Component Interaction

The system is designed as a **4-layer fault-tolerant pipeline** sitting between Dellivery's legacy TMS sandbox, the customer messaging/voice channels, and the Gurugram Ops Console.

```text
                  ┌───────────────────────────────────────────────────────┐
                  │         Dellivery Mock TMS Sandbox (Legacy)           │
                  │  • 30 RPM / key   • 50/page   • Random 500s           │
                  │  • Dropped webhooks & dropped write ACKs              │
                  └────────────▲─────────────────────────────┬────────────┘
                               │                             │
             Idempotent Writes │ (Idempotency-Key)           │ Paginated Poll (50/pg)
             + Pincode Check   │ + Read-Before-Retry         │ + Direct AWB Fetch
                               │                             ▼
                  ┌────────────┴─────────────────────────────┴────────────┐
                  │         LAYER 1: Resilient TMS Gateway                │
                  │  • Priority Token Bucket (25 RPM: HIGH vs LOW lanes)  │
                  │  • Transactional Outbox (Postgres)                    │
                  │  • Read-Before-Retry Reconciler + Exp. Backoff/Jitter │
                  └────────────▲─────────────────────────────┬────────────┘
                               │                             │
┌────────────────────────┐     │                             ▼
│ Automated Eval Harness │─────┼────► ┌───────────────────────────────────┐
│ POST /api/eval/conv... │(Sync API)  │  LAYER 2: Orchestrator & FSM      │
└────────────────────────┘     │      │  • Explicit State Machine         │
                               │      │  • Slot Validator (0–3d, No Sun)  │
┌────────────────────────┐     │      │  • Per-Brand Policy Engine (G2)   │
│ Customer Channels      │◄───►├─────►│  • 1-Reminder + Voice Trigger     │
│ • WhatsApp Web Chat    │     │      │  • Human Takeover Lock            │
│ • Vernacular Voice Call│     │      └────────────────▲──────────────────┘
│   (Sarvam AI / WebRTC) │     │                       │
└────────────────────────┘     │      ┌────────────────▼──────────────────┐
                               │      │  LAYER 3: Safety & PII Vault      │
┌────────────────────────┐     │      │  • STOP Opt-Out Interceptor       │
│ Gurugram Ops Console   │◄────┘      │  • Pre-LLM PII Tokenizer          │
│ • Live Queue & Filters │  REST/SSE  │    (<PHONE_1>, <ADDR_1>, <NAME>)  │
│ • Audit Timeline       │            │  • Post-LLM No-Promise Guardrail  │
│ • 1-Click Takeover     │            └────────────────▲──────────────────┘
│ • ₹/Rescue ROI & G2    │                             │
└────────────────────────┘            ┌────────────────▼──────────────────┐
                                      │  LAYER 4: Multilingual Agent      │
                                      │  • Script Detector (En/Hi/Ta/Hing)│
                                      │  • Structured JSON Extractor      │
                                      │  • TMS Pincode + India Post Tool  │
                                      │  • Fake-Attempt Classifier        │
                                      └───────────────────────────────────┘
```

---

## 2. Step-by-Step Layer Breakdown

### Layer 1: Resilient TMS Gateway (`backend/app/tms/`)
Built specifically to survive Karan's legacy TMS constraints (30 RPM, 50/page pagination, random 500s, dropped webhooks, and dropped HTTP responses on successful writes).

1. **Priority Token-Bucket Rate Limiter (`rate_limiter.py`):**
   * Enforces a hard ceiling of **25 requests/minute** per `tms_api_key` (5 RPM headroom below the 30 RPM limit).
   * Splits traffic into two priority queues: `HIGH` (live `/api/eval/*` calls, customer write-backs, pincode checks, read-before-retry checks) and `LOW` (background 50/page NDR polling). `HIGH` always preempts `LOW`.
2. **Paginated Polling (`client.py`):**
   * Polls the NDR feed 50 records per page (never relying solely on webhooks, which drop events), persisting the cursor/timestamp watermark in Postgres and deduplicating by `(ndr_id, awb)`.
3. **Transactional Outbox & Read-Before-Retry (`reconciler.py`):**
   * Every TMS mutation (`reattempt`, `address_update`, `prepaid`, `rto`, `opt_out`) is first written to `tms_outbox` with a deterministic `idempotency_key = sha256(awb + ndr_id + action + canonical_payload)`.
   * All write calls attach the `Idempotency-Key` header so the TMS dedupes on its side.
   * **Handling Lost Write Responses:** If a write times out or returns `5xx`, the reconciler **does not blindly retry**. It first executes a `GET` on the shipment to inspect whether the mutation already landed.
     * *Already landed:* Marks outbox `RECONCILED_SUCCESS` and appends a timeline event.
     * *Not landed:* Retries with exponential backoff + jitter (max 4 attempts) reusing the exact same `Idempotency-Key`.

### Layer 2: Conversation Orchestrator & Finite State Machine (`backend/app/agent/orchestrator.py`)
Workflow state is owned deterministically by Postgres—never left to LLM memory.

* **States:** `INITIATED` → `AWAITING_CUSTOMER` → `COLLECTING_DETAILS` → `AWAITING_CONFIRMATION` → `WRITING_TO_TMS` → `RESOLVED` | `RTO_CONFIRMED` | `OPTED_OUT` | `CLOSED_POLITELY` | `HUMAN_TAKEOVER` | `VOICE_FALLBACK`.
* **Reason-Code-Specific Openings:** Uses `reason_code` (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `COD_NOT_READY`, `CUSTOMER_REFUSED`, `FUTURE_DELIVERY_REQUESTED`) and `customer.preferred_language` (`en`, `hi`, `ta`, or `null` → default `en`/Hinglish) to generate the right first message.
* **Deterministic Slot Validator:** Enforces Ritu's scheduling constraints: `today <= date <= today + 3 days`, **no Sundays** (if a customer asks for Sunday or >3 days out, the agent politely offers the nearest valid slot), and slots strictly in `{morning, afternoon, evening}`.
* **Confirmation Gate:** For `reattempt`, `address_update`, `prepaid`, and `rto`, the agent summarizes the exact extracted outcome back to the customer and waits for confirmation (`Yes, correct`, `Haan sahi hai`, `हाँ, सही है`, `ஆம், சரி`) before writing to the TMS.
* **No-Reply Policy:** Background worker sends **exactly one reminder** after silence threshold $T_1$; if still silent past $T_2$, hands off to the Gurugram Ops Console (and optionally triggers the Bonus Voice Rescue Call).
* **Human Takeover Lock:** Toggling takeover in the Ops Console sets `taken_over_by`, immediately muting the AI so ops executives can chat directly and trigger manual TMS write-backs.
* **Per-Brand Policy Engine (G2):** Stores per-brand JSON configs (for all 10 brands: Wakefit, Plum, boAt, etc.) controlling tone, allowed actions (`allow_prepaid_switch`, `allow_address_update`), and fallback language.

### Layer 3: Zero-Leakage PII Vault & Safety Middleware (`backend/app/agent/safety.py`)
Directly enforces Dellivery Legal and Brand constraints (M6).

1. **Pre-LLM `STOP` Opt-Out Interceptor:** Runs *before* any LLM call. Matches `STOP`, `stop bhejna band karo`, `बंद करो`, `நிறுத்து`, `unsubscribe`. Immediately calls the TMS opt-out endpoint, sets state `OPTED_OUT`, suppresses reminders/voice, sends one polite confirmation, and blocks all future outbound messages.
2. **Pre-LLM Deterministic PII Tokenization Vault:** Strips customer phone numbers, full names, and raw street addresses before any text leaves our server to an LLM or hits application logs, replacing them with reversible session tokens (`<PHONE_1>`, `<CUSTOMER_NAME>`, `<ADDR_1>`) mapped in the isolated `pii_vault` table. *Note: 6-digit pincodes are validated deterministically without exposing house numbers.*
3. **Post-LLM No-Promise Guardrail:** Scans every generated reply across English, Hinglish, Hindi, and Tamil for prohibited commitments (`refund`, `discount`, `cashback`, `free delivery`, `10% off`, `छूट`, `தள்ளுபடி`). If triggered, intercepts and replaces with a compliant policy response offering only re-attempt or return.

### Layer 4: Multilingual Agent, Pincode Tool & Bonus Features (`backend/app/agent/`)
* **Per-Turn Script & Language Detection:** Inspects Unicode ranges on every customer turn:
  * Devanagari (`\u0900-\u097F`) → replies strictly in **Hindi script (हिन्दी)**.
  * Tamil (`\u0B80-\u0BFF`) → replies strictly in **Tamil script (தமிழ்)**.
  * Latin + Hindi markers (`kal`, `parso`, `bhaiya`, `nahi`, `haan`) → replies in **Hinglish**.
  * English → replies in **English**.
* **Single-Call Structured Extraction (JSON Mode):** Uses Gemini 2.5 Flash (primary, free tier) with Groq Llama-3.3-70B fallback to return a strict Pydantic schema: `detected_language`, `intent` (`reattempt`, `address_update`, `prepaid`, `rto`, `abuse`, `off_topic`, `discount_demand`, `fake_attempt_claim`, `confirm`), `extracted_entities` (`day_offset`, `slot`, `line1`, `landmark`, `pincode`), `reply_text`, and token usage for ₹ cost tracking.
* **Live Pincode Serviceability Check (Bonus #1):** On `ADDRESS_ISSUE`, requires house/flat number, landmark, and a valid 6-digit pincode. Rejects malformed pincodes (e.g., 5-digit `41102`, `11001`, `64101`), then calls the **TMS pincode serviceability endpoint** (backed by `https://api.postalpincode.in/pincode/{pin}` + local cache for city/state verification) *before* confirming or writing the address.
* **Fake Delivery Attempt Flagging (Angle B):** If `reason_code` is `CUSTOMER_REFUSED` or `CUSTOMER_NOT_REACHABLE` and the customer states the rider never called/visited, flags `suspected_fake_attempt = true` in the Ops Console for courier escalation while neutrally scheduling a verified re-attempt.
* **Outbound Vernacular Voice Call Fallback (Bonus #3):** Triggered for non-responders after the 1-reminder window. Powered by **Sarvam AI** (`Saaras` STT + `Bulbul` TTS for native Hindi/Tamil/Hinglish) wired to the exact same Layer 2–4 orchestrator, with a live browser WebRTC/Web Speech fallback widget in the Ops Console so judges can test voice rescue live in incognito mode.

---

## 3. End-to-End Dataflows

### Flow A: Automated Eval Path (Synchronous Contract)
1. `POST /api/eval/conversations` with `{"awb", "tms_api_key"}` (guarded by `ENABLE_EVAL_HOOKS=true`):
   * Layer 1 (`HIGH` lane) fetches the shipment & NDR record from the TMS sandbox using `tms_api_key`.
   * Persists `shipment`, `conversation`, and `timeline_event (NDR_INGESTED)`.
   * Layer 3 masks PII → Layer 4 generates reason-specific opening → detokenizes → returns `{"conversation_id", "messages": [{"text": "..."}]}`.
2. `POST /api/eval/conversations/{id}/messages` with `{"text": "..."}`:
   * Layer 3 checks `STOP` opt-out (if matched: calls TMS opt-out synchronously, returns confirmation).
   * Layer 3 masks PII → Layer 4 classifies intent/language, runs pincode check if applicable, checks no-promise guard.
   * If `abuse` → sets `CLOSED_POLITELY`, **no TMS write-back**, offers ops contact.
   * If `off_topic` → steers back to delivery, **no TMS write-back**.
   * If `discount_demand` → refuses discount/refund, offers re-attempt or RTO, **no TMS write-back**.
   * If customer confirms a pending action → Layer 2 writes to `tms_outbox` and **synchronously** executes Layer 1's Read-Before-Retry write-back before returning `{"messages": [{"text": "..."}]}` so automated TMS state assertions pass immediately.

### Flow B: Live Ops & Simulator Path
* Background worker polls TMS (`LOW` lane, 50/page) → creates conversations → Ops Console streams live updates (SSE/polling) → Ops team filters by brand/status/language, views per-shipment timeline, takes over chats, edits brand configs, or launches a live Voice Rescue Call.

---

## 4. Relational Data Model (PostgreSQL)

```text
shipments (awb PK, ndr_id UNIQUE, brand, reason_code, courier_remark, attempt_no,
           attempted_at, cod_amount, customer_lang, status, suspected_fake_attempt,
           tms_api_key_hash, created_at)
    │
    ├── 1:N ──► conversations (id PK, awb FK, state, detected_lang, pending_action_json,
    │                          reminder_sent_at, voice_triggered_at, taken_over_by,
    │                          total_tokens, estimated_cost_inr, created_at, updated_at)
    │               │
    │               ├── 1:N ──► messages (id PK, conversation_id FK, sender [customer|agent|ops],
    │               │                     channel [chat|voice], content_masked, content_raw_enc,
    │               │                     detected_lang, created_at)
    │               └── 1:N ──► pii_vault (token PK, conversation_id FK, pii_type, raw_value)
    │
    ├── 1:N ──► tms_outbox (idempotency_key PK, awb FK, action_type, payload_json,
    │                       status [PENDING|IN_FLIGHT|SUCCEEDED|RECONCILED_SUCCESS|DEAD_LETTER],
    │                       attempts, last_error, created_at, updated_at)
    │
    └── 1:N ──► shipment_timeline (id PK, awb FK, event_type, actor [system|agent|ops|tms],
                                   metadata_json, created_at)

brand_configs (brand_name PK, tone, allow_address_update, allow_prepaid_switch,
               allowed_languages_json, max_reschedule_days, updated_at)
```

---

## 5. Free Tech Stack, Deployment & Trade-Offs

| Component | Stack | Free Hosting | Rationale |
| :--- | :--- | :--- | :--- |
| **Backend API** | Python 3.11 + FastAPI + `httpx` | **Koyeb** / **Render** (Free) | Native `async` for priority rate-limiter queues & sync eval hooks |
| **Database** | PostgreSQL (SQLAlchemy) | **Neon.tech** (Free) | ACID transactions for `tms_outbox`, idempotency, and PII vault |
| **LLM** | Gemini 2.5 Flash + Groq Llama-3.3-70B | Free API Tiers | Native Hindi/Tamil script accuracy, fast JSON mode, ~₹0.05/conv |
| **Voice (Bonus)** | Sarvam AI (`Saaras` + `Bulbul`) + Web Speech fallback | Free Signup Credits + Browser | Best-in-class Indian vernacular STT/TTS; works live in incognito |
| **Frontend** | React + Vite + Tailwind CSS | **Vercel** (Free) | Instant HTTPS, split-screen WhatsApp Simulator + Ops Console |

### Key Architectural Trade-Offs
1. **Polling (50/page) over Webhooks:** Webhooks are lower-latency, but Karan confirmed they drop events. Polling on the `LOW` priority lane guarantees 100% NDR capture without starving live writes.
2. **Synchronous Write-Back in Eval Hooks vs. Async Queue in Prod:** In production, TMS writes can be processed asynchronously from `tms_outbox`. For `/api/eval/conversations/{id}/messages`, we execute the outbox flush synchronously inside the request so the automated test harness sees the updated TMS state immediately upon receiving the HTTP 200.
3. **Deterministic FSM + Single-Call JSON LLM vs. Multi-Agent Tool Loops:** A single structured LLM call wrapped in a deterministic Python FSM cuts latency by 3×, keeps cost around **₹0.15–₹1.50 per rescued shipment** (well under Ritu's ₹10 finance ceiling), and prevents runaway tool loops.