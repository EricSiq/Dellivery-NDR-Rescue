# Testing and Evaluation Plan

Verification strategy covering unit/integration tests, PostgreSQL concurrency, Docker/split-worker smoke tests, dataset replay, and release gates. For current results, see [CustomerWorkflowValidation.md](CustomerWorkflowValidation.md); for open external gates, see [ProductionReadiness.md](ProductionReadiness.md).

---

## Current evidence overview

- **PostgreSQL 16 integration:** Migrations `001`–`012`, concurrency, atomic receipts, fenced recovery, and outbound voice `STOP`-race tests (`tests/test_runtime_integration.py`, `tests/test_voice_outbound.py`).
- **Deterministic replay & unseen OOD:** 300-case local-rules pilot replay (`evals/results/latest_summary.json`) and committed 24-case unseen synthetic OOD suite (`evals/ood_synthetic.jsonl`).
- **Live-model & browser checks:** Paired multilingual Gemini memory studies ([memory-evaluation.md](memory-evaluation.md)), browser console smoke (`browser_tests/smoke.py`), and opt-in live sandbox contract suite (`evals/live_integration.py`).
- **References:** [pytest fixtures](https://docs.pytest.org/en/stable/how-to/fixtures.html) · [Playwright best practices](https://playwright.dev/docs/best-practices) · [OWASP WSTG](https://owasp.org/www-project-web-security-testing-guide/).

## Footprint and packaging checks

- **Metrics memory bound:** Must stay below `6 MiB` traced peak Python allocations on the 40-conversation private-payload fixture while preserving exact counts/costs (does not measure production RSS).
- **Container & split smokes:** Build the Docker image and run `evals.container_smoke`, `evals.hosted_smoke`, and `evals.split_smoke` against the same tag. Runtime image must exclude `.local-archive`, test tools, private files, and the `uv` installer.

```bash
uv run pytest tests/test_resource_bounds.py tests/test_metrics.py -q
```

To avoid recreating local caches during cleanup verification, set `PYTHONDONTWRITEBYTECODE=1` and pass `-p no:cacheprovider` / `--no-cache`.

---

## Layer test matrix

| Layer | Key cases and expected evidence |
| --- | --- |
| **Ingestion** | Paginated manual sync, targeted eval/demo fetches, zero idle polling by default (60s when enabled), duplicates, empty pages, checkpoint recovery |
| **Limiter & client** | Shared rolling-window 25 RPM cap across workers (incl. retries/reconciliation), priority, `429` / `Retry-After`, timeouts, 5xx, no process-local bypass |
| **Outbox & writes** | Lost ACK → `SUCCEEDED_RECONCILED` without extra POST; absent timeout/5xx → `GET` before retry, identical key/payload, max 4 POSTs; concurrent confirms, crashes, exhaustion, timeline evidence |
| **Orchestrator** | All transitions, stale confirmation rejection, concurrent turns, takeover/handback, all 5 reason codes, refusal/abuse/off-topic/discount, zero unconfirmed writes |
| **Dates & address** | IST rollover, `today..+3`, Sunday rejection; both pincode flags even on HTTP 200; shipment `address.city` fallback & conflict check; fixed note/reason |
| **Safety & PII** | Known/free-text variants across scripts, malformed/cross-session token rejection, log/exception/prompt capture, injection, forbidden promises, `STOP` before model & during queued sends |
| **LLM adapter** | Strict schema, missing/extra fields, invalid JSON, timeout, cooldown, quota exhaustion, fallback rules, provider comparison |
| **Scheduler & voice** | One reminder then Ops handoff; browser Web Speech fallback; gated outbound voice queue, consent/DND, quiet hours, `STOP` race, strict gateway response contract |
| **API & console** | Exact anonymous grader payloads behind `ENABLE_EVAL_HOOKS=true`; separate Ops auth; cold/warm latency; queue, timeline, filters, access, and metrics |

## Dataset evaluation protocol

1. **Pilot corpus (300 cases, external):** `94` EN, `88` Hinglish, `69` HI, `49` TA (including `21` empty-turn non-response cases and `11` `must_reject_pincode` cases). Use `--stratified 30` for fast iteration and all 300 for release regression replay against local mock TMS.
2. **Scoring & slicing:** Count a case correct only when all applicable gold assertions pass. Report write accuracy and behavior-only accuracy separately, with confusion categories (`wrong_action`, `wrong_slot`, `wrong_address`, `missing_action`, `unnecessary_action`), language/reason/brand slices, exclusions, and small-sample caveats.
3. **Cost denominator:** Total attributable messaging + model + voice INR divided by observed `DELIVERED` rescues only (report `undefined` / `unavailable` when denominator or inputs are missing). Never label scheduled reattempt cost as rescue cost.
4. **Live sandbox separation:** Keep the 15–20-case live sandbox integration suite separate from deterministic replay results. Always record revision, environment, schema, model, prompt, policy, and dataset digests.

## Release gates

Block release on any leaked secret or fixture PII, unauthorized action, missing confirmation, duplicate remote reschedule in fault tests, `STOP` followed by outreach, prohibited promise in critical cases, broken required eval hooks, or inaccessible demo. Triage ambiguous outcomes explicitly — never convert them into passes.
