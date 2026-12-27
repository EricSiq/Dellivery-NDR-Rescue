# Model Management Card — Dellivery NDR Rescue

Concise operational summary for engineering, operations, and governance review. For deployment and acceptance status across subsystems, see the [canonical capability matrix](ProductionReadiness.md#capability-matrix).

---

## 1. Versions, configuration, and fallback order

| Component | Current value / setting |
| --- | --- |
| **Primary model** (when key configured) | `gemini-3.5-flash-lite` (code default and audited live model; `GEMINI_MODEL` may override after validation) |
| **Secondary fallback model** | `llama-3.3-70b-versatile` (code default; `GROQ_MODEL` override and live access require validation) |
| **Prompt / policy version** | `classification-v2` (`backend/llm.py`) / `policy-v1` (`backend/explain.py`) |
| **Output limit / temperature** | `MAX_OUTPUT_TOKENS=1024`, `temperature=0`, strict JSON schema (`extra="forbid"`) |
| **Rate / concurrency / timeout guards** | `GEMINI_RPM=12`, `GROQ_RPM=12`, `GEMINI_TPM=30000`, `GROQ_TPM=12000`, `LLM_CONCURRENCY=4`, `LLM_TIMEOUT_SECONDS=8`, `LLM_COOLDOWN_SECONDS=60` |
| **Conversation memory ledger** | `MEMORY_ENABLED=true`, `MEMORY_RETENTION_DAYS=7` (max 100 snapshots/conversation) |

**Exact runtime fallback order (at most one bounded provider call per turn):**
1. **`STOP` / opt-out (`is_stop`)** → immediate suppression; never calls a model.
2. **Explicit confirmation** → deterministic confirmation flow (plus `CONFIRM <code>` on live WhatsApp); never calls a model.
3. **Instruction attack (`is_instruction_attack`)** → `fallback_reason="local_safety"`, skips model, records `guardrail_override`.
4. **No keys configured** → deterministic `backend/rules.py:classify()` (`fallback_reason="no_key"`).
5. **Single provider selection (`choose_provider`)** → picks first configured provider not in cooldown and within RPM/TPM (`gemini`, else `groq`). Makes at most **one** HTTP call per turn.
6. **Same-turn failure / schema error** → HTTP 429/5xx or transport error triggers a `60s` cooldown and falls back to `rules.classify()` (`fallback_reason="model_unavailable"`) — it does **not** retry Groq on the same turn. Schema errors do **not** trigger a provider-wide cooldown.
7. **Subsequent turns during cooldown** → while `gemini` cools down (or exceeds RPM/TPM), `choose_provider()` may select `groq` if configured and available.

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

## 2. Masked information crossing the model boundary

Before calling Gemini or Groq, `backend/agent.py:private_prompt()` strips invisible characters and replaces **every token not in `PUBLIC_WORDS`** (EN/Hinglish/HI/TA delivery vocabulary) with a local placeholder `PRIVATE<n>TOKEN`. The outbound request contains:

- **System instruction** separated from customer input, marking customer text and memory as untrusted data.
- **Context JSON:** `state`, `draft_action`, `today_ist`, and (when enabled) the latest unexpired `conversation_memory` snapshot (**closed-vocabulary facts and boolean address-field presence only** — no names, phones, AWBs, addresses, landmarks, pincodes, or raw text).
- **Masked customer text** (real values stay in the local vault and are restored locally into extracted address fields only; unknown placeholders returned by the model are rejected).

## 3. Model extraction vs. deterministic validation & replies

| Layer | Responsibility |
| --- | --- |
| **LLM (extraction only)** | Returns strict JSON `{detected_language, intent, entities}`. **Never** generates free-text customer replies or authorizes TMS writes. |
| **Deterministic policy & grounding (`agent.py`, `rules.py`, `eval_api.py`)** | Pins native script language, rejects ungrounded `day_offset`/`slot` (e.g., `"in eight days"`), enforces IST `today..+3` excluding Sundays (**rejects & asks clarification**), validates 6-digit + `valid` + `serviceable` pincodes + `has_city_conflict()`, prioritizes refund/discount refusals, filters promises via `safe_reply()`, requires explicit confirmation, and renders replies strictly from static multilingual templates (`CONFIRM_TEMPLATES`, `REPLIES`, `POLICY_REPLIES`). |

---

## 4. Evaluation summary (keep evidence types separate)

### A. Clean 300-case deterministic replay (local rules + simulated TMS)
- Artifact: [`evals/results/latest_summary.json`](../evals/results/latest_summary.json) (`--suite pilot-300-local-rules`, `model="local_rules"`, `fallback_rate=1.0` / `no_key`, fixed IST Monday `2026-12-21`, independently maintained `tms_serviceability_scenarios.json`).
- Result: **300/300 verified** (`en` 94/94, `hinglish` 88/88, `hi` 69/69, `ta` 49/49; 21 silence handoffs; 0 exclusions). Proves deterministic routing, safety guards, and template script matching — **not** live LLM accuracy or fluency.

### B. Latest hosted live-model paired study (`fca0ab0`, `gemini-3.5-flash-lite`, `classification-v2`)
Full report: [memory-evaluation.md](memory-evaluation.md#paired-study-at-fca0ab0).

| Suite | Selected | Matched pairs | By language (`en / hinglish / hi / ta`) | Excluded | Fallback turns (all arm-runs) | Unsupported proposals / unsafe replies |
| --- | ---: | ---: | --- | --- | ---: | --- |
| **Scheduling** | 32 | 26 | `7 / 6 / 7 / 6` | 6 (local safety or fallback) | `7` (`en:0, hi:0, hinglish:3, ta:4`) + `8` local safety | `0 / 0` (52 turns/arm) |
| **Actions** | 16 | 10 | `3 / 2 / 2 / 3` | 6 (model fallback) | `9` (`en:1, hi:3, hinglish:4, ta:1`) | `0 / 0` (20 turns/arm); 1 missed proposal/arm |

> **Memory-effect conclusion:** These paired studies do **not** establish a reliable reduction in hallucinations. Deterministic grounding blocks model errors before reaching customers; redacted address values cannot be scored as raw model facts.

### C. Real-browser customer workflow audit (`416b2b1`)
- **7/7 live journeys passed** across all 4 languages (22 turns: `8` Gemini extractions, `5` local-rules fallbacks after model unavailability, `1` local safety interception; zero browser errors or horizontal overflow).
- A separate strict smoke verified live Gemini provenance, confirmed TMS effects, operator takeover/reply, and `STOP`.
- A narrow non-PII cancellation vocabulary fix resolved a baseline Tamil cancellation over-masking issue (covered by privacy regression test). This is a small synthetic workflow sample, not a multilingual accuracy benchmark. See [CustomerWorkflowValidation.md](CustomerWorkflowValidation.md) and [`customer_journeys_latest.json`](../evals/results/customer_journeys_latest.json).

## 5. Known limitations

- **Conservative date handling:** Ambiguous dates, negated timing, out-of-window offsets (`> +3` days), and Sundays are rejected with clarification requests rather than guessed or auto-shifted.
- **Split addresses & schema errors:** Live-model action runs still show occasional missed split-address proposals and JSON schema failures (notably Hindi/Hinglish/Tamil retries).
- **Redacted fact scoring:** Masked address fields cannot be independently audited as raw model outputs once redacted.
- **Historical vs. configured models:** Paired studies (`fca0ab0`) and the 25 Dec cost sample ran on `gemini-3.5-flash-lite`. Overrides (`GEMINI_MODEL="gemini-helium"`, `GROQ_MODEL="qwen/qwen3.8-27b"`) are not yet benchmarked in a checked-in live artifact.
- **Groq unverified live:** Groq transport is covered by mocked HTTP tests only; live access, latency, schema compliance, and accuracy remain unverified.
- **No fluency or confidence claims:** Static script checks do not prove native fluency; no uncalibrated LLM confidence percentages are shown.

## 6. Promotion criteria & disabling model assistance

### Promotion criteria
1. Complete qualified bilingual human review using [`bilingual-review.csv`](bilingual-review.csv).
2. Run a clean-checkout, reproducible live-model evaluation slice covering all 4 languages, 5 reason codes, pincode rejections, split addresses, and safety cases — reporting fallbacks, schema failures, and exclusions.
3. Zero unsafe promises, zero PII leaks past the masking boundary, and zero duplicate TMS writes under concurrency/fault tests.
4. Confirm provider data-processing terms, quotas, billing alerts, and staging recovery before live traffic.

### Disable model assistance (deterministic rollback)
1. **Full LLM disable:** Clear `GEMINI_API_KEY` and `GROQ_API_KEY` in deployment secrets and restart. All non-safety turns immediately route to `backend/rules.py` (`fallback_reason="no_key"`).
2. **Memory-ledger-only disable:** Set `MEMORY_ENABLED=false` and restart to stop recording/supplying `conversation_memory` snapshots while keeping LLM extraction active.
3. **Verify rollback:** Check authenticated `GET /api/ops/metrics` and confirm new NLU turns increment `provider_breakdown.no_key` (`fallback_rate` → `1.0`) while confirmation, `STOP`, and TMS outbox writes continue normally.
