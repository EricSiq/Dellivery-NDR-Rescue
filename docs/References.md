# Implementation Research References

Historical sandbox observations, layer handshakes, and external documentation links. For current implementation and verification status, see [ARCHITECTURE.md](../ARCHITECTURE.md) and [CustomerWorkflowValidation.md](CustomerWorkflowValidation.md).

> **Research snapshot:** Re-check live pricing, model availability, terms, and sandbox contracts before production deployment.

---

## Project contract & Mock TMS API

With `ENABLE_EVAL_HOOKS=true`, anonymous eval routes (`POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages`) accept the exact grader JSON payloads without app auth.

Verified against the public [sandbox reference](https://d2fx6o52qv8n2b.cloudfront.net/) on **24 December 2026** (`POST /v1/sandbox/tenants` → `Authorization: Bearer <key>`, **30 RPM/key**, HTTP `429` + `Retry-After`, `Idempotency-Key` header on writes; retention/conflict semantics undocumented publicly):

| Operation | Method & path | Key fields / observed behavior |
| --- | --- | --- |
| **List / find NDRs** | `GET /v1/ndr` | `status=open\|closed`, `page`, `per_page=50`, or `awb`; follow `next_page` until `null` |
| **Read shipment** | `GET /v1/shipments/{awb}` | Shipment state, `next_attempt`, `address`, and `timeline` |
| **Reattempt** | `POST /v1/shipments/{awb}/reattempt` | `date` (`YYYY-MM-DD` IST), `slot` (`morning\|afternoon\|evening`), fixed `note`: `Customer confirmed reattempt` |
| **Address** | `POST /v1/shipments/{awb}/address` | `line1`, `landmark`, `city`, `pincode` (use explicit city or shipment `address.city`; clarify if missing/conflicting) |
| **Prepaid** | `POST /v1/shipments/{awb}/payment-mode` | `mode: "prepaid"` → sets `PREPAID_PENDING`, returns `payment_link` + `PAYMENT_LINK_SENT` |
| **Return (RTO)** | `POST /v1/shipments/{awb}/rto` | Fixed `reason`: `Customer confirmed return` → `RTO_CONFIRMED` |
| **Opt-out** | `POST /v1/shipments/{awb}/opt-out` | `{}` → sets `opted_out: true` + `CUSTOMER_OPTED_OUT` |
| **Serviceability** | `GET /v1/pincodes/{pincode}` | Check `valid` & `serviceable` even on HTTP 200 (no city returned) |
| **Webhooks / seed** | `POST /v1/webhooks` · `POST /v1/sandbox/ndr` | Documented event `ndr.created`; synthetic test NDR creation |

### Live sandbox observations (24 Dec 2026)

- **Pagination:** Returned `data` (50 rows), `page: 1`, `per_page: 50`, `total: 2000`, `next_page: 2`.
- **Pincode probes (all HTTP 200, no city):** `411021` (`valid: true, serviceable: true`), `41102` (both `false`), `999999` (`valid: true, serviceable: false`).
- **Write probes:** Reattempt set `REATTEMPT_SCHEDULED` + `next_attempt`; address updated all four fields + `ADDRESS_UPDATED` (status unchanged); prepaid set `PREPAID_PENDING` + `PAYMENT_LINK_SENT`; RTO set `RTO_CONFIRMED`; opt-out set `opted_out: true` + `CUSTOMER_OPTED_OUT` (status unchanged).

## Layer handshakes

1. **TMS → Ingestion:** Authenticate, paginate NDRs, persist checkpoints, and deduplicate events.
2. **Ingestion → Orchestrator:** Store shipment/NDR IDs, reason code, and source timestamps; orchestrator owns state.
3. **Channel → Safety & Agent:** Intercept `STOP`, mask PII, and extract structured JSON intent (treat all text as untrusted).
4. **Agent → Orchestrator:** Validate IST dates, brand policy, and pincodes deterministically; confirm exact action before writing.
5. **Outbox → TMS:** Commit stable `Idempotency-Key` before POST; on timeout/5xx, `GET` shipment first (`SUCCEEDED_RECONCILED` if matched, retry exact key/payload up to 4 POSTs if absent).
6. **Gateway → Console:** Record outcomes with timestamps and correlation IDs; takeover blocks concurrent automation.

## External documentation

- **Backend & DB:** [FastAPI deployment](https://fastapi.tiangolo.com/deployment/concepts/) · [Docker](https://fastapi.tiangolo.com/deployment/docker/) · [Lifespan](https://fastapi.tiangolo.com/advanced/events/) · [HTTPX timeouts](https://www.python-httpx.org/advanced/timeouts/) · [SQLAlchemy transactions](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html) · [Alembic](https://alembic.sqlalchemy.org/en/latest/tutorial.html) · [PostgreSQL isolation](https://www.postgresql.org/docs/current/transaction-iso.html)
- **Security:** [OWASP prompt injection](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html)
- **Models & speech:** [Gemini structured output](https://ai.google.dev/gemini-api/docs/structured-output) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Gemini terms](https://ai.google.dev/gemini-api/terms) *(no personal/sensitive data on unpaid tier)* · [Groq docs](https://console.groq.com/docs/overview) · [structured outputs](https://console.groq.com/docs/structured-outputs) · [rate limits](https://console.groq.com/docs/rate-limits) · [data handling](https://console.groq.com/docs/your-data) · [Sarvam docs](https://docs.sarvam.ai/) · [API reference](https://docs.sarvam.ai/api-reference/introduction)
- **Postal & hosting:** [India Post](https://www.indiapost.gov.in/) *(valid postal code ≠ courier serviceability)* · [Render free tier](https://render.com/docs/free) · [Neon plans](https://neon.com/docs/introduction/plans) · [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [React](https://react.dev/learn) · [Vite](https://vite.dev/guide/static-deploy) · [MDN SSE](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server_sent_events)

## Open research items

Verify production TMS lost-ACK idempotency scope/retention, authoritative read fields, consistency lag, pincode coverage, and opt-out scope, plus provider privacy terms and legal requirements with the data owner before real customer use.
