# Security, Privacy, and Data Integrity

Trust boundaries, PII lifecycle, safety controls, and retention guardrails. For open owner approvals and external gates, see [ProductionReadiness.md](ProductionReadiness.md); for memory-ledger specifics, see [conversation-memory.md](conversation-memory.md); for architecture boundaries, see [ARCHITECTURE.md](../ARCHITECTURE.md).

> **Synthetic demo scope:** Use synthetic data for the public demonstration until the data owner authorizes real customer data, retention schedules, and provider terms. References: [OWASP Logging](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html) · [OWASP Authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) · [OWASP LLM Prompt Injection](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html).

---

## Trust boundaries

| Boundary | Data & risks | Controls |
| --- | --- | --- |
| **Browser → API** | Customer/operator messages, takeover, shipment actions | HTTPS, authenticated Ops, object-level auth, input limits, safe output encoding, explicit CORS origins |
| **TMS → Gateway** | Credentials, NDRs, mutable shipment state | Verified TLS, secret storage, schema validation, tenant isolation, 25 RPM cap, safe error handling |
| **API → Model** | Untrusted customer text and potential PII | Pre-LLM `PRIVATE{n}TOKEN` masking, bounded inputs, strict JSON output, provider terms review |
| **API → DB & workers** | PII, state, action intents, logs | Least privilege, Fernet encryption, transactions, DB locks/CAS (`COORDINATOR_MODE=database`), audited access |
| **Telemetry & console** | Event history and operational views | Allow-listed fields, masked logs/traces, authorization, retention, safe DOM rendering |

## PII lifecycle and model boundary

1. **Inventory & minimize:** Track names, phones, addresses, AWBs, landmarks, pincodes, transcripts, voice recordings, keys, and pseudonymous IDs (AWBs remain linkable). Accept only fields needed for the workflow; never log raw request bodies, headers, URLs, or exceptions.
2. **Pre-LLM masking:** Strip invisible characters and replace unknown tokens with per-conversation `PRIVATE{n}TOKEN` placeholders before any external model call. Keep real values in the local vault; reject unknown tokens returned by the model so no cross-session substitution can occur.
3. **Multilingual caveat:** Regex/allow-list masking reduces risk but cannot guarantee detection of every free-form multilingual name or address. Fall back to deterministic templates/handoff when needed; never claim zero leakage from masking alone. Review model-provider retention/training terms before sending real data.
4. **Encrypted storage & reveal:** Store credentials, pending payloads, and sealed transcripts encrypted via Fernet (`MultiFernet` rotation supported). Default console views stay masked; **Reveal transcript** requires auth, audits access, and sends `Cache-Control: no-store`.
5. **Detokenize safely:** Restore masked values locally only inside an authorized channel for expected fields.

## Safety and action integrity

- **Untrusted input:** Customer text, courier remarks, memory snapshots, and model outputs never alter policy or authorize writes. Models propose structured JSON; deterministic server logic enforces permissions, dates, confirmation, and state.
- **`STOP` precedence:** Checked before model calls in every state. Persists suppression and cancels pending sends in the same transaction; rechecks suppression before dispatch; keeps local suppression active even if TMS opt-out fails or is ambiguous.
- **No unauthorized promises:** Static multilingual templates and `safe_reply` block discounts, refunds, and free-delivery promises (tested protection, not an absolute proof across every phrasing).
- **Eval vs. Ops auth:** `ENABLE_EVAL_HOOKS=true` is the sole gate for anonymous eval routes (forced off in `AUTH_MODE=production`). TMS keys are sent only at conversation creation and bound server-side. Ops uses Basic Auth in demo mode and tenant-scoped hashed bearer RBAC in production mode.
- **Bound confirmations & retries:** Live inbound replies require the latest proposal's confirmation code. Customer edits invalidate pending proposals. Ambiguous writes perform `GET` before retrying the exact `Idempotency-Key` and payload (max 4 POSTs total).

## Provenance, audit, and retention

- **Audit trail:** Records tenant-scoped shipment/NDR IDs, ingestion/source timestamps, event IDs, actor type, state transition, policy/model/prompt version, candidate vs. confirmed action, outbox key, sanitized TMS outcome, and operator actions — with zero PII or secrets in `X-Correlation-ID` or structured logs ([OpenTelemetry propagation guidance](https://opentelemetry.org/docs/concepts/context-propagation/)).
- **Retention defaults:** `DATA_RETENTION_DAYS=30` (conversation/inbound scrubbing) and `MEMORY_RETENTION_DAYS=7` (ledger snapshots). Deletion removes linked processed inbound and terminal outbound payloads and cancels queued sends; legal holds, suppression records, unresolved writes, and credentials remain retained and reported explicitly.
- **Dependency audit:** CI runs `uv audit --frozen --no-dev` against OSV (`cryptography` updated to `50.0.2` to clear `48.0.1` advisories). Application encryption uses Fernet. This does not cover OS packages or replace an independent security review.
- **Incident response:** Never commit keys, DB URLs, or copied logs. Scan staged files and Git history (`scripts.check_secrets --history`) before publishing. Rotate exposed secrets immediately and preserve sanitized evidence.
