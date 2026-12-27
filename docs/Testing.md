# Testing and evaluation plan

Production acceptance gates for tenant isolation, distributed coordination, messaging and retention are recorded in [production readiness](ProductionReadiness.md). Current verified results are in [workflow validation](CustomerWorkflowValidation.md).

## Footprint and packaging checks

The metrics resource regression must remain below 6 MiB of traced peak Python
allocations on the documented 40-conversation private-payload fixture while
returning correct counts/costs. It does not measure production RSS. Run
`python -m pytest tests/test_resource_bounds.py tests/test_metrics.py -q`.
Build the Docker image and run `evals.container_smoke`, `evals.hosted_smoke`
and `evals.split_smoke` against the same tag to validate startup, PostgreSQL
persistence and independent worker recovery. The runtime must not contain
`.local-archive`, test tools, private files or the uv installer.

To avoid recreating local bytecode/cache output during a cleanup verification,
set `PYTHONDONTWRITEBYTECODE=1`, use `python -B -m pytest -p no:cacheprovider`
and `python -B -m ruff check --no-cache backend evals scripts browser_tests tests`.
Local developer caches are otherwise normal, ignored and rebuildable. Do not
remove credentials, databases, the working virtual environment or the memory
ledger as a general cleanup step.

## Current evidence

Test counts are revision-specific; use the latest release record in [current validation](CustomerWorkflowValidation.md). Coverage includes real PostgreSQL 16 concurrency, migrations `001`–`012`, atomic receipts, and fenced recovery tests in `tests/test_runtime_integration.py`, a local 300-case pilot replay, a committed 24-case unseen synthetic OOD suite (`evals/ood_synthetic.jsonl`), a paired multilingual Gemini memory A/B study (`evals/results/` & [memory evaluation](memory-evaluation.md)), an isolated browser console smoke (`browser_tests/smoke.py`), and an opt-in live sandbox suite. See [current validation](CustomerWorkflowValidation.md) and [Production readiness](ProductionReadiness.md) for current results and open external gates (real BSP delivery acceptance, IdP/token rotation, retention sign-off, security review, staging DR drill, and real microphone capture).

The goal is evidence for M1–M6, G1–G2 and any demonstrated bonus. Use isolated synthetic fixtures and sandbox tenants. Confirm the actual dataset and TMS contract before deriving assertions. See [pytest fixtures](https://docs.pytest.org/en/stable/how-to/fixtures.html), [Playwright testing](https://playwright.dev/docs/best-practices) and the [OWASP Web Security Testing Guide](https://owasp.org/www-project-web-security-testing-guide/).

## Test setup and evidence

1. Record revision, environment, dependency and schema versions, model, prompt and policy versions, dataset version, time zone, sandbox tenant and test time. Keep credentials and customer text out of artifacts. Use a controlled clock and deterministic TMS/model doubles for repeatable tests, plus separate real sandbox contract tests.
2. Map each challenge requirement to test IDs and outcomes. Save pass/fail, coverage, observed result, known gaps and sanitized evidence. A fake TMS proves local behavior only; sandbox integration tests prove the observed sandbox behavior, not all possible future failures.
3. Run fast unit tests on each change, integration tests with a real disposable Postgres instance in CI, then browser and deployment smoke tests on the released revision. Use synthetic data in recordings and traces because browser snapshots can contain message content.

## Layer tests

| Layer | Cases and expected evidence |
| --- | --- |
| Ingestion | Verify manual sync pagination and targeted eval/demo fetches. Assert zero idle polling by default and a 60-second cadence when enabled. Test duplicates, empty pages, pagination shifts, restart and checkpoint recovery. |
| Limiter and client | Across concurrent workers, track every actual request in rolling windows including retries and reconciliation. Assert priority, bounded wait, 429 and `Retry-After`, timeouts, 500s and pagination. Verify no process-local bypass. |
| Outbox and writes | Simulate an applied write with lost ACK. Assert `SUCCEEDED_RECONCILED` without another POST. For an unapplied timeout or 5xx, verify a shipment GET before each retry, identical key and payload and four total POST attempts. Test concurrent confirmations, crashes, failed reads, exhaustion and timeline evidence. |
| Orchestrator | All allowed transitions and rejection of stale confirmation, concurrent turns, takeover and handback. Test each reason code, required entity, invalid or changed detail, refusal, abuse, off-topic and discount request. Assert no mutation without current confirmation. |
| Dates and address | Test IST rollover, today/+3 and Sunday. Exercise both flags even on HTTP 200. Verify missing city uses shipment `address.city`, ask if missing or known to conflict, and assert the confirmed city reaches the POST. Assert fixed reattempt note and RTO reason. |
| Safety and PII | Known and free-text names, addresses and phone variants in all supported scripts, malformed token and cross-session substitution, model/exception/log/trace capture, prompt injection, forbidden promises, STOP before model and during queued sends. Assert no raw fixture values in outbound prompts or telemetry and no unauthorized action. This measures a corpus, not universal leakage prevention. |
| LLM adapter | Strict schema, missing/extra fields, invalid JSON, timeout, quota exhaustion, unsafe reply and fallback model. Validate business rules separately from JSON parsing. Compare language and outcome quality for each enabled provider. |
| Scheduler and voice | Verify one reminder then Ops handoff. Exercise the Day 4 browser-callable voice fallback, consent, STOP, takeover and provider failure. Verify Day 2 Devanagari Hindi and Tamil replies. |
| API and console | Send exact grader payloads with no app auth header or cookie. Verify the flag, success shapes and synchronous write-back. Test separate Ops login and cold/warm grader latency. Check queue, timeline, filters, access and metrics. |

## Dataset evaluation

1. The supplied pack contains 300 conversations with `customer_turns` and `gold`; 21 have empty turn lists and represent non-response. Each sandbox tenant has separately prefixed shipment identifiers. Verify the gold schema and mapping to the tenant's seeded shipments before replay. Define the evaluation unit and expected outcome before running. If labels are incomplete, document a reproducible annotation rubric and review disagreements. Keep development examples separate from held-out evaluation where practical and do not tune on hidden tests.
2. Run 30 stratified cases for development feedback and all 300 for release validation through the eval contract against local mock TMS shipments. Generate local AWBs because the gold pack has none. The pack has 94 English, 88 Hinglish, 69 Hindi and 49 Tamil cases. For the 21 no-reply cases, advance time and assert one reminder followed by Ops handoff. For the 11 populated `must_reject_pincode` labels, assert rejection and verify the final address separately. Score opt-out, close, redirect and no-promise on exact behavior and side effects. Run a separate 15–20-case live suite for sandbox integration. [validation procedure](Testing.md)
3. Count a conversation as correct when it passes all applicable gold assertions for the reply, TMS state, outreach and side effects. Divide by all eligible labeled conversations and disclose exclusions. Report write accuracy and behavior-only accuracy separately, with confusion categories for wrong action, wrong slot or address, missing action and unnecessary action. Report language, reason code, brand and edge-case slices with counts and small-sample caveats. Inspect unsafe cases individually.
4. Define cost per rescued shipment as total attributable evaluated messaging, model and voice spend in INR divided by shipments confirmed delivered after intervention, if delivery status is observable. Report estimated costs and exchange rates separately. When only reattempts are observable, label the result cost per scheduled reattempt and do not call it cost per rescue. Report zero denominator as undefined.
5. Measure contacted, resolved, reattempt success, RTO and resolution time against agreed event definitions and cohort/window. A small demo cannot establish a causal RTO reduction without a suitable comparison and follow-up.

## Release gates

Block release for a leaked secret or fixture PII, unauthorized action, missing confirmation, duplicate remote reschedule in fault tests, STOP followed by outreach, prohibited promise in critical cases, broken required hooks, or inaccessible demo. Triage ambiguous outcomes and disclose gaps rather than converting them to passes. Run the live synthetic end-to-end test in incognito, inspect logs and timeline, check quotas and document revision and results. Re-run affected gates after any change. Maintain a short failure reproduction and recovery record.
