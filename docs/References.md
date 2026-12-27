# Implementation research references

The current implementation and its verification status are described in [ARCHITECTURE.md](../ARCHITECTURE.md) and [current validation](CustomerWorkflowValidation.md). The sandbox observations below are historical evidence.

Research snapshot. Check current documentation, pricing, availability, terms and sandbox behavior before deployment. The planned architecture contains proposed components. [Implemented architecture](../ARCHITECTURE.md) records the current code boundaries.

## Project contract and boundaries

Read [discovery](discovery.md) and [architecture](../ARCHITECTURE.md) first. With `ENABLE_EVAL_HOOKS=true`, `POST /api/eval/conversations` accepts `awb` and `tms_api_key` and returns `conversation_id` and `messages` containing `text`. `POST /api/eval/conversations/{id}/messages` accepts `text` and returns `messages` after write-back. Both accept the exact grader requests without app authentication.

## Mock TMS API

Verified against the sandbox's public reference on 24 December 2026. Obtain a tenant key with `POST /v1/sandbox/tenants` and a `name` field. Send it as `Authorization: Bearer <key>` to the sandbox. The limit is 30 requests per minute per key. A quota response is HTTP 429 with `Retry-After`. Writes accept `Idempotency-Key`. The public reference does not specify its retention, conflict behavior or retry guarantees. [Sandbox reference](https://d2fx6o52qv8n2b.cloudfront.net/)

| Operation | Method and path | Request fields or result |
| --- | --- | --- |
| List or find NDRs | `GET /v1/ndr` | `status=open\|closed`, `page`, `per_page=50`, or filter by `awb`. Follow `next_page` until null. |
| Read shipment | `GET /v1/shipments/{awb}` | Shipment, status and timeline. Verify which fields prove each action applied. |
| Reattempt | `POST /v1/shipments/{awb}/reattempt` | `date` as YYYY-MM-DD, `slot` as morning, afternoon or evening, and fixed `note` of `Customer confirmed reattempt`. Date window uses IST. |
| Address | `POST /v1/shipments/{awb}/address` | `line1`, `landmark`, `city`, `pincode`. Use explicit city or shipment `address.city`, and confirm it. Ask if unavailable or known to conflict. |
| Prepaid | `POST /v1/shipments/{awb}/payment-mode` | `mode` set to `prepaid`. |
| Return | `POST /v1/shipments/{awb}/rto` | Fixed `reason` of `Customer confirmed return` after confirmation. |
| Opt-out | `POST /v1/shipments/{awb}/opt-out` | Empty JSON object. Verify the effect and its scope. |
| Courier serviceability | `GET /v1/pincodes/{pincode}` | Check `valid` and `serviceable` even on HTTP 200. |
| Webhook registration | `POST /v1/webhooks` | `url`. The documented event is `ndr.created`. Verify delivery and authentication before use. |
| Create test NDR | `POST /v1/sandbox/ndr` | `reason_code`, `language`, `customer_name`. Use synthetic values. |

### Live sandbox observations

- The feed returned `data` with 50 rows, `page: 1`, `per_page: 50`, `total: 2000`, and `next_page: 2`.
- Shipment GET showed `next_attempt: null` before the write. Afterward, status was `REATTEMPT_SCHEDULED`, `next_attempt` contained the requested `date` and `slot`, and the timeline gained a `REATTEMPT_SCHEDULED` event. The POST acknowledgment arrived normally, so the probe did not verify deduplication or lost-ACK recovery.
- All three pincode probes returned HTTP 200 without a city. `411021` returned both flags true, malformed `41102` returned both false, and `999999` returned `valid: true` and `serviceable: false`.
- Four follow-up writes returned HTTP 200 on separate sandbox shipments. Address GET showed all four confirmed fields and `ADDRESS_UPDATED`. Prepaid changed `payment_mode` from `COD` to `PREPAID_PENDING` and exposed `payment_link` and `PAYMENT_LINK_SENT`. RTO changed shipment status to `RTO_CONFIRMED` with a matching timeline event. Opt-out set `opted_out: true` and added `CUSTOMER_OPTED_OUT`. Address and opt-out left shipment status unchanged.

The supplied pilot pack README states that each sandbox key receives its own seeded copy of 2,000 events with distinct AWB and NDR prefixes and fresh attempt times. Its 300-conversation file contains `conversation_id`, `reason_code`, `language`, `city`, `brand`, `customer_turns` and `gold`. A read-only count found 21 empty customer-turn lists. Those cases represent non-response, according to the pack README. Confirm how source examples map to sandbox shipments before replay; do not assume identifiers match across tenants.

## Layer handshakes

1. TMS to ingestion: authenticate, obtain NDR pages, persist a durable checkpoint and deduplicate events. Establish actual pagination ordering and update behavior before claiming complete capture.
2. Ingestion to orchestrator: persist shipment and NDR identifiers, reason and source timestamps. The orchestrator owns state and validates transitions.
3. Channel to safety and agent: intercept opt-out, minimize and tokenize PII, classify customer intent into a validated schema. Treat all customer and courier text as untrusted.
4. Agent to orchestrator: pass a candidate action and entities. Deterministic policy validates language-independent dates, brand permissions and serviceability. Confirm the exact action with the customer before writing.
5. Persist one key per outbox operation and attach it to every write. After timeout or 5xx, read shipment state. Mark a matching effect `SUCCEEDED_RECONCILED`. Retry an absent effect with the identical key and payload, up to four POST attempts total.
6. Gateway to console: record attempted and verified outcomes with timestamps and correlation IDs. Human takeover must prevent concurrent automated actions. The eval endpoint waits for a verified result or returns an appropriate failure.

## Core implementation references

- [FastAPI deployment concepts](https://fastapi.tiangolo.com/deployment/concepts/) and [container deployment](https://fastapi.tiangolo.com/deployment/docker/) cover process lifecycle and worker topology. A per-process limiter or scheduler cannot enforce a global quota across replicas.
- [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/), [HTTPX timeouts](https://www.python-httpx.org/advanced/timeouts/), [SQLAlchemy transactions](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html), and [Alembic migration tutorial](https://alembic.sqlalchemy.org/en/latest/tutorial.html) are starting points for resource lifecycle, bounded network calls, transactions and schema changes. Verify the chosen versions.
- [React documentation](https://react.dev/learn), [Vite deployment](https://vite.dev/guide/static-deploy) and [MDN server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events) cover frontend state, static build deployment and one possible live update transport. Confirm hosting timeouts and authentication before selecting SSE.
- [PostgreSQL transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html) describes concurrency and retry requirements. Use database constraints and transactional state changes to enforce invariants.
- [OWASP prompt injection prevention](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html) describes untrusted input, action authorization and safe logging. Schema-valid model output still needs business validation.
- [Gemini API structured output](https://ai.google.dev/gemini-api/docs/structured-output), [pricing](https://ai.google.dev/gemini-api/docs/pricing), and [terms](https://ai.google.dev/gemini-api/terms) should be checked for the selected model, schema support, quotas and data use. Model availability and free-tier terms may change.
- Google bars sensitive, confidential and personal information from its Unpaid Services and describes product improvement and possible human review. Use synthetic, non-sensitive inputs for the free demo, including any fallback. Check availability and terms for the audience. [Gemini API terms](https://ai.google.dev/gemini-api/terms) · [Groq data handling](https://console.groq.com/docs/your-data)
- [Groq documentation](https://console.groq.com/docs/overview) is the starting point for model availability, structured output, limits and data policy. Verify fallback compatibility separately.
- [Sarvam documentation](https://docs.sarvam.ai/) is the starting point for optional speech APIs, languages, limits, consent and retention. Free credits and outbound telephony availability require verification.
- [Groq structured outputs](https://console.groq.com/docs/structured-outputs) and [rate limits](https://console.groq.com/docs/rate-limits) provide model-specific details to verify before fallback. [Sarvam API reference](https://docs.sarvam.ai/api-reference/introduction) should be checked for current speech endpoint schemas and audio formats.
- [India Post pincode lookup](https://www.indiapost.gov.in/) is useful geographic context. A valid postal code does not establish courier serviceability. Verify the TMS serviceability contract; the architecture's third-party postal API is not an India Post guarantee.

## Hosting references

- [Render free services](https://render.com/docs/free) describes suspension, restarts, quotas and database expiry. Its free service is intended for experimentation, with no uptime guarantee. Test cold starts and worker recovery.
- [Neon plans](https://neon.com/docs/introduction/plans) describes limits and scale-to-zero behavior. Check usage before the demo and test reconnects.
- [Vercel Hobby](https://vercel.com/docs/plans/hobby) describes free allowances. Verify plan terms and eligibility for the actual project and confirm the public demo is accessible in incognito.

## Open research items

Verify sandbox lost-response behavior, server-side idempotency scope and retention, authoritative read fields, consistency delay, pincode coverage and opt-out scope. Confirm how the fixture cases map to an isolated sandbox and how to obtain a stable IST clock during replay. Confirm provider privacy terms and legal requirements with the data owner before using real customer data. Record observed behavior and date alongside the source using sanitized evidence.
