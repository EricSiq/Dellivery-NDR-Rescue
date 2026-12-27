# Model Management Card — Dellivery NDR Rescue

Concise operational summary for engineering, operations, and governance review. For canonical deployment and acceptance status across subsystems, see [ProductionReadiness.md](ProductionReadiness.md#capability-matrix).

---

## 1. Versions, Configuration & Fallback Order

| Component | Current value / setting |
| --- | --- |
| Primary model (when key configured) | `gemini-3.5-flash-lite` (code default and observed live audit model; `GEMINI_MODEL` may override it after validation) |
| Secondary fallback model | `llama-3.3-70b-versatile` (code default; `GROQ_MODEL` overrides and live access/accuracy require validation) |
| Prompt version | `classification-v2` (`backend/llm.py`) |
| Policy version | `policy-v1` (`backend/explain.py`) |
| Output limit / temperature | `MAX_OUTPUT_TOKENS=1024`, `temperature=0`, strict JSON schema (`extra="forbid"`) |
| Rate / concurrency / timeout guards | `GEMINI_RPM=12`, `GROQ_RPM=12`, `GEMINI_TPM=30000`, `GROQ_TPM=12000`, `LLM_CONCURRENCY=4`, `LLM_TIMEOUT_SECONDS=8`, `LLM_COOLDOWN_SECONDS=60` |
| Conversation memory ledger | `MEMORY_ENABLED=true`, `MEMORY_RETENTION_DAYS=7` (max 100 snapshots/conversation) |

**Exact runtime fallback order (one bounded provider call per turn):**
1. **`STOP` / opt-out check** (`backend/agent.py:is_stop`) → immediate suppression, never calls a model.
2. **Explicit confirmation check** → deterministic confirmation flow (plus `CONFIRM <code>` on live WhatsApp), never calls a model.
3. **Instruction-attack check** (`is_instruction_attack`) → `fallback_reason="local_safety"`, skips model, records `guardrail_override`.
4. **No model keys configured** → deterministic `backend/rules.py:classify()`, `fallback_reason="no_key"`.
5. **Single provider selection (`backend/llm.py:choose_provider`)** → selects the first configured provider not in cooldown and within RPM/TPM: `gemini` first, else `groq`. At most **one** provider HTTP call is made per turn.
6. **Provider failure / schema error (same turn)** → on HTTP 429/5xx or transport error, sets a `60s` cooldown for that provider; **that turn** falls back directly to deterministic `backend/rules.py:classify()` (`fallback_reason="model_unavailable"`). It does **not** retry Groq on the same turn. Schema errors do **not** trigger a provider-wide cooldown.
7. **Subsequent turns during cooldown** → while `gemini` is cooling down (or over RPM/TPM), `choose_provider()` may select `groq` if configured, not in cooldown, and within limits.

```mermaid
flowchart TD
    IN["Customer Turn"] --> STOP{"is_stop()?"}
    STOP -->|Yes| SUP["Suppress + Cancel Sends + TMS Opt-Out (No LLM)"]
    STOP -->|No| CONF{"Pending Proposal + Explicit Confirm/Decline?"}
    CONF -->|Yes| DETC["Deterministic Confirm Flow (No LLM)"]
    CONF -->|No| ATK{"is_instruction_attack()?"}
    ATK -->|Yes| SAFE["guardrail_override + local_safety (No LLM)"]
    ATK -->|No| MASK["private_prompt() -> PRIVATE{n}TOKEN + Local Vault"]
    MASK --> KEY{"Any API Key Configured?"}
    KEY -->|No| RULES0["rules.classify() (fallback_reason: no_key)"]
    KEY -->|Yes| PICK["choose_provider(): One Provider (Gemini, else Groq)"]
    PICK -->|Capacity available| CALL["Single HTTP Call (temp 0, strict JSON, 8s timeout)"]
    PICK -->|No capacity| RULES1
    CALL -->|Valid JSON| VAL["Grounding, Date/Pincode Policy & Language Pin"]
    CALL -->|"429 / 5xx / timeout"| COOL["60s Cooldown + Same-Turn rules.classify() (model_unavailable)"]
    CALL -->|"Schema error"| RULES1["Same-Turn rules.classify() (No Provider Cooldown)"]
    COOL --> VAL
    RULES0 --> VAL
    RULES1 --> VAL
    VAL --> TPL["Static Multilingual Template Reply (Never Raw LLM Text)"]
```

---

## 2. Masked Information Crossing the Model Boundary

Before calling Gemini or Groq, `backend/agent.py:private_prompt()` strips invisible characters and replaces **every token not in `PUBLIC_WORDS`** (English, Hinglish, Hindi, Tamil delivery vocabulary) with a deterministic local placeholder `PRIVATE<n>TOKEN`. The request sends:

- **System instruction** separated from customer text, stating customer text and memory are untrusted data.
- **Context JSON:** `state`, `draft_action`, `today_ist`, and (when enabled) the latest unexpired `conversation_memory` snapshot containing **closed-vocabulary workflow facts and boolean address-field presence only** (no names, phones, AWBs, addresses, landmarks, pincodes, or raw text).
- **Masked customer text** (with `PRIVATE<n>TOKEN` placeholders; real values stay in the local in-memory vault and are restored locally into extracted address fields only). Unknown placeholders returned by the model are rejected.

---

## 3. Model Extraction vs. Deterministic Validation & Replies

| Layer | Responsibility |
| --- | --- |
| **LLM (extraction only)** | Returns strict JSON `{detected_language, intent, entities}`. **Never** generates free-text customer replies or authorizes TMS writes. |
| **Deterministic policy & grounding (`agent.py`, `rules.py`, `eval_api.py`)** | Enforces native-script language pinning, rejects ungrounded `day_offset`/`slot` (e.g., `"in eight days"`), enforces `today..+3` IST excluding Sundays (**rejects & asks clarification; does not auto-skip**), checks 6-digit pincode + TMS `valid` & `serviceable` flags + `has_city_conflict()`, prioritizes explicit refund/discount demands over model intents, blocks promises via `safe_reply()`, requires explicit confirmation, and emits all customer text from static multilingual templates (`CONFIRM_TEMPLATES`, `REPLIES`, `POLICY_REPLIES`). |

---

## 4. Evaluation Summary (Per-Language, Fallbacks & Exclusions)

**Keep these evidence types strictly separate:**

### A. Clean 300-case deterministic replay (local rules + simulated TMS)
- Recorded in [evals/results/latest_summary.json](../evals/results/latest_summary.json) (generated from a clean committed checkout with `--suite pilot-300-local-rules`).
- Uses `model="local_rules"`, `fallback_rate=1.0` (`no_key`), fixed IST Monday `2026-12-21`, and independently maintained `tms_serviceability_scenarios.json`.
- Proves **pipeline regression safety, deterministic routing, safety guards, and template script matching** (`en` 94/94, `hinglish` 88/88, `hi` 69/69, `ta` 49/49; 21 silence handoffs; 0 exclusions).
- Does **not** measure live LLM accuracy, generalization to unseen phrasing, or native-language fluency.

### B. Latest hosted live-model paired study (`fca0ab0`, `gemini-3.5-flash-lite`, `classification-v2`)
Full report: [paired-study evaluation](memory-evaluation.md#paired-study-at-fca0ab0) (`evals/results/release_fca0ab0_multilingual.json`, `release_fca0ab0_actions.json`).

| Suite | Selected | Matched pairs | Matched by language (`en / hinglish / hi / ta`) | Excluded (reason) | Fallback turns (all arm-runs) | Unsupported proposals / unsafe replies |
| --- | ---: | ---: | --- | --- | ---: | --- |
| Scheduling | 32 | 26 | `7 / 6 / 7 / 6` | 6 (local safety interception or model fallback) | `7` (`en:0, hi:0, hinglish:3, ta:4`) + `8` local safety | `0 / 0` (52 turns/arm) |
| Actions | 16 | 10 | `3 / 2 / 2 / 3` | 6 (model fallback) | `9` (`en:1, hi:3, hinglish:4, ta:1`) | `0 / 0` (20 turns/arm); 1 missed proposal/arm |

### C. Memory-effect conclusion

The paired studies do not establish a reliable reduction in hallucinations.
The retained primary study is summarized above with its exclusions and raw
sanitized sources. Earlier development runs are archived in Git history and
are not current acceptance evidence. Deterministic grounding can block model
errors before they reach customers; redacted address values cannot be scored
as raw model facts. See [the evaluation method](memory-evaluation.md).

### D. Real-browser customer/client workflow audit (`416b2b1`)

Seven live journeys passed across all four supported languages: 22 customer
turns, 8 Gemini extractions, 5 local-rules fallbacks after model unavailability and 1 local safety interception. Browser errors and horizontal overflow were zero.
A separate strict smoke verified actual Gemini provenance, confirmed TMS effects,
operator takeover/reply and STOP. The larger run demonstrates the integrated
fallback path as well as model-backed extraction; it must not be described as
an all-model accuracy score or uninterrupted provider availability.

A historical baseline Tamil cancellation failed because its delivery words
were all masked; a narrow vocabulary change and privacy test corrected it.
The current audit verified confirmed TMS effects, malformed pincode recovery,
city fallback, STOP, privacy and adversarial inputs. This is a small synthetic
workflow sample, not a multilingual accuracy benchmark or paired memory study.
Human fluency and memory-effect claims remain unchanged. See
[customer validation](CustomerWorkflowValidation.md) and
[results](../evals/results/customer_journeys_latest.json).

## 5. Known Limitations

- **Conservative date handling:** Ambiguous dates, negated timing, out-of-window offsets (`> +3` days), and Sundays are rejected with clarification requests rather than guessed or auto-shifted.
- **Split addresses & schema errors:** Live model action runs still exhibit occasional missed split-address proposals and JSON schema validation failures (notably in Hindi/Hinglish/Tamil retries).
- **Redacted fact scoring:** Masked address fields cannot be independently audited as raw model output values once redacted in the inspector.
- **Historical vs. configured models:** Historical paired studies (`fca0ab0`) and the 25 Dec cost sample ran on `gemini-3.5-flash-lite`. Current configured overrides (`GEMINI_MODEL="gemini-helium"`, `GROQ_MODEL="qwen/qwen3.8-27b"`) have not yet been benchmarked in a checked-in live evaluation artifact.
- **Groq unverified live:** Groq transport is covered by mocked HTTP tests only; live access, latency, schema compliance, and accuracy for `qwen/qwen3.8-27b` (and fallback default `llama-3.3-70b-versatile`) are unverified.
- **No fluency or confidence claims:** Static template/script checks do not prove native-language fluency. No uncalibrated LLM "confidence %" scores are displayed.

---

## 6. Promotion Criteria & Disabling Model Assistance

### Promotion criteria before production reliance
1. Complete qualified bilingual human review across all four languages using [bilingual-review.csv](bilingual-review.csv).
2. Run a clean-checkout, reproducible live-model evaluation slice covering all 4 languages, all 5 reason codes, pincode rejections, split addresses, and safety cases — reporting fallbacks, schema failures, and exclusions alongside accuracy.
3. Zero unsafe promises, zero PII leaks past the masking boundary, and zero duplicate TMS writes under concurrency/fault tests.
4. Confirm provider data-processing terms, quotas, billing alerts, and staging recovery before enabling real customer traffic.

### Procedure to disable model assistance (deterministic rollback)
1. **Full LLM disable:** Unset or clear `GEMINI_API_KEY` and `GROQ_API_KEY` in the deployment secret store and restart the service. All non-safety turns immediately route through deterministic `backend/rules.py` (`fallback_reason="no_key"`).
2. **Memory-ledger-only disable:** Set `MEMORY_ENABLED=false` and restart to stop recording new `conversation_memory` snapshots and supplying memory context to the model while keeping LLM extraction active.
3. **Verify rollback:** Call `GET /api/ops/metrics` (authenticated) and confirm new NLU turns increment `provider_breakdown.no_key` (with `fallback_rate` approaching `1.0`) while confirmation, `STOP`, and TMS outbox writes continue normally.
