# Testing and evaluation plan

No implementation or test results exist yet. The goal is evidence for M1–M6, G1–G2 and any demonstrated bonus. Use isolated synthetic fixtures and sandbox tenants. Confirm the actual dataset and TMS contract before deriving assertions. See [pytest fixtures](https://docs.pytest.org/en/stable/how-to/fixtures.html), [Playwright testing](https://playwright.dev/docs/best-practices) and the [OWASP Web Security Testing Guide](https://owasp.org/www-project-web-security-testing-guide/).

## Test setup and evidence

1. Record revision, environment, dependency and schema versions, model, prompt and policy versions, dataset version, time zone, sandbox tenant and test time. Keep credentials and customer text out of artifacts. Use a controlled clock and deterministic TMS/model doubles for repeatable tests, plus separate real sandbox contract tests.
2. Map each challenge requirement to test IDs and outcomes. Save pass/fail, coverage, observed result, known gaps and sanitized evidence. A fake TMS proves local behavior only; sandbox integration tests prove the observed sandbox behavior, not all possible future failures.
3. Run fast unit tests on each change, integration tests with a real disposable Postgres instance in CI, then browser and deployment smoke tests on the released revision. Use synthetic data in recordings and traces because browser snapshots can contain message content.

## Layer tests

| Layer | Cases and expected evidence |
| --- | --- |
| Ingestion | Multi-page, empty page, duplicates, changing order, page insertion, failed page, restart and checkpoint persistence. Compare ingested identifiers with a controlled feed; prove no duplicate conversation and expose any gaps. |
| Limiter and client | Across concurrent workers, track every actual request in rolling windows including retries and reconciliation. Assert priority, bounded wait, 429 and `Retry-After`, timeouts, 500s and pagination. Verify no process-local bypass. |
| Outbox and writes | Transaction rollback, duplicate action, simultaneous confirmations, worker crash before/after send, lease expiry and stale worker. Simulate a write applied with lost response, delayed read consistency, safe retry and unresolvable ambiguity. Assert exact remote mutation count and timeline outcome; no blind retry. |
| Orchestrator | All allowed transitions and rejection of stale confirmation, concurrent turns, takeover and handback. Test each reason code, required entity, invalid or changed detail, refusal, abuse, off-topic and discount request. Assert no mutation without current confirmation. |
| Dates and address | Asia/Kolkata midnight, boundary today/+3, Sunday, invalid or ambiguous relative date, no valid alternative, invalid and unknown pincode, serviceability failure and complete address. Assert exact confirmation and never silently substitute. |
| Safety and PII | Known and free-text names, addresses and phone variants in all supported scripts, malformed token and cross-session substitution, model/exception/log/trace capture, prompt injection, forbidden promises, STOP before model and during queued sends. Assert no raw fixture values in outbound prompts or telemetry and no unauthorized action. This measures a corpus, not universal leakage prevention. |
| LLM adapter | Strict schema, missing/extra fields, invalid JSON, timeout, quota exhaustion, unsafe reply and fallback model. Validate business rules separately from JSON parsing. Compare language and outcome quality for each enabled provider. |
| Scheduler and voice | One reminder despite duplicate jobs, silence boundary, STOP or takeover before dispatch, crash/restart and overdue work. If voice is included, test consent, no-answer, provider failure, script output and same action rules. |
| API and console | Exact eval fields, response shape and synchronous TMS result; flag off; invalid IDs and cross-tenant access. Verify queue filters, chat, event ordering, takeover, accessibility, small screen and metrics against fixtures. |

## Dataset evaluation

1. The supplied pack contains 300 conversations with `customer_turns` and `gold`; 21 have empty turn lists and represent non-response. Each sandbox tenant has separately prefixed shipment identifiers. Verify the gold schema and mapping to the tenant's seeded shipments before replay. Define the evaluation unit and expected outcome before running. If labels are incomplete, document a reproducible annotation rubric and review disagreements. Keep development examples separate from held-out evaluation where practical and do not tune on hidden tests.
2. Replay turns in order through the evaluation contract against isolated TMS data. The pack has 94 English, 88 Hinglish, 69 Hindi and 49 Tamil cases. For the 21 no-reply cases, advance time without sending a turn and assert one reminder followed by ops handoff. In the 11 cases with a populated `must_reject_pincode`, assert rejection of that value and verify the final address separately. For opt-out, verify one acknowledgment, suppression and TMS state. Score close, redirect and no-promise cases on reply behavior and absence of prohibited writes. Capture sanitized evidence and count timeouts as failures.
3. Count a conversation as correct when it passes all applicable gold assertions for the reply, TMS state, outreach and side effects. Divide by all eligible labeled conversations and disclose exclusions. Report write accuracy and behavior-only accuracy separately, with confusion categories for wrong action, wrong slot or address, missing action and unnecessary action. Report language, reason code, brand and edge-case slices with counts and small-sample caveats. Inspect unsafe cases individually.
4. Define cost per rescued shipment as total attributable evaluated messaging, model and voice spend in INR divided by shipments confirmed delivered after intervention, if delivery status is observable. Report estimated costs and exchange rates separately. When only reattempts are observable, label the result cost per scheduled reattempt and do not call it cost per rescue. Report zero denominator as undefined.
5. Measure contacted, resolved, reattempt success, RTO and resolution time against agreed event definitions and cohort/window. A small demo cannot establish a causal RTO reduction without a suitable comparison and follow-up.

## Release gates

Block release for a leaked secret or fixture PII, unauthorized action, missing confirmation, duplicate remote reschedule in fault tests, STOP followed by outreach, prohibited promise in critical cases, broken required hooks, or inaccessible demo. Triage ambiguous outcomes and disclose gaps rather than converting them to passes. Run the live synthetic end-to-end test in incognito, inspect logs and timeline, check quotas and document revision and results. Re-run affected gates after any change. Maintain a short failure reproduction and recovery record.
