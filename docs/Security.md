# Security, privacy and data integrity

The [production readiness assessment](ProductionReadiness.md) records the initial threat model and owner decisions. The [implementation prompt](ProductionImplementationPrompt.md) defines identity, retention and independent review gates.

Implementation status is recorded in [ARCHITECTURE.md](../ARCHITECTURE.md). The demo uses local tokenization, encrypted credentials and pending payloads, tenant-scoped Ops access, and deterministic action validation. Production data use still requires a privacy review, retention controls and shared coordination.

The [conversation memory design](conversation-memory.md) describes the ledger's strict field allowlist, seven-day default retention, tenant-scoping and deletion boundaries. Ledger metadata remains linkable to a person and requires access controls.

The controls below describe the design and remaining production requirements. Use synthetic data for the public demonstration until the data owner authorizes real customer data and applicable retention and processing terms. [OWASP logging](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html), [authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) and [LLM prompt injection guidance](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html) provide implementation references.

## Trust boundaries

| Boundary | Data and risks | Required controls |
| --- | --- | --- |
| Browser to API | Customer and operator messages, takeover and shipment actions | HTTPS, authenticated ops, object-level authorization, input limits, safe output encoding, CSRF protection where cookies are used, explicit CORS origins |
| TMS to gateway | Credentials, NDRs, mutable shipment state | Verified TLS, secret storage, schema validation, tenant isolation, quota enforcement and safe error handling |
| API to model | Untrusted customer text and possible PII | Minimize and mask before sending, provider terms review, restricted outbound credentials, bounded inputs and validated outputs |
| API to database and workers | PII, state, action intents and logs | Least privilege, encrypted transport and storage, transactions, row-level concurrency control, audited access and durable jobs |
| Telemetry and console | Event history and operational views | Allow-listed fields, masked logs and traces, authorization, retention, export control and safe rendering |

## PII lifecycle and model boundary

1. Inventory names, phone numbers, addresses, AWBs, landmarks, pincode, message text, voice recordings, API keys and derived identifiers. Define purpose, owner, access, retention and deletion for each. AWBs and pseudonymous identifiers may still identify people.
2. Accept only fields necessary for the workflow. Do not forward TMS payloads wholesale. Keep raw text out of application logs, exceptions, analytics, traces and prompt debugging. Disable request-body capture and redact headers, URLs and error reports at the source.
3. Before any external model call, replace known structured customer fields and detected free-text phone, name and address spans with scoped opaque tokens. Normalize variants carefully for detection while preserving needed context. Resolve addresses and pincodes locally where feasible. Tokens must be unique per conversation and unforgeable or validated against a per-session map. Never allow a customer-supplied token to resolve to another session's data.
4. Free-form multilingual addresses and names cannot be reliably identified by simple regular expressions. Test representative scripts, transliteration, obfuscation and unknown fields. If sensitive content cannot be safely masked, use deterministic prompts or human handoff; do not claim zero leakage from masking alone. Keep model-provider retention, location, training and fallback terms under review.
5. Store any necessary reversible mapping and raw messages encrypted with managed keys separate from the database, restricted to service identities and authorized ops. Use established authenticated encryption libraries and key management, with rotation and access auditing. Define deletion across mappings, messages, exports, backups and voice. Do not store plaintext `raw_value` as shown in the conceptual architecture without these protections.
6. Detokenize only in an authorized channel and only for expected tokens. Verify generated text cannot introduce unknown tokens or reveal data from another conversation. Redact displays by default, provide least-privilege access to raw details only when needed, and record access.

## Safety and action integrity

- Treat customer messages, courier remarks, retrieved data and model output as untrusted. Instructions in those fields cannot modify policies or authorize actions. Models propose structured intent; deterministic server logic enforces permissions, dates, confirmation and state.
- Intercept STOP before model processing in every conversation state. Persist suppression and cancel pending sends in the same transaction. Use a send claim guarded by current suppression, then recheck before dispatch. Track messages already handed to a provider separately because they may be impossible to retract. Allow one deduplicated acknowledgment and keep suppression active if TMS opt-out fails or remains ambiguous.
- The grader sends its TMS key only at conversation creation. Use it for the upstream sandbox bearer header and bind the opaque conversation ID to its tenant and expiring server-side credential reference. Keep the key and request body out of logs.
- Never promise discounts, refunds or free delivery. Use tested multilingual policy templates and output checks with a conservative fallback. Filters reduce risk but cannot prove semantic safety across every language.
- Bind confirmation to action, payload and version. Live inbound replies must include the latest proposal's code. Customer changes invalidate it. Serialize competing confirmations and takeover. After a timeout or 5xx, read the shipment and retry an absent effect with the exact key and payload within four total POST attempts. Reconciliation requires matching operation-keyed evidence.
- `ENABLE_EVAL_HOOKS=true` is the sole eval route gate. Require no app login, cookie or extra auth header there. Apply simple demo authentication only to Ops Console routes. Publish disposable sandbox-only Ops credentials in the README once configured. Keep upstream keys and actual credentials in secret storage.

## Provenance and audit

Record source, tenant-scoped shipment reference, NDR identifier, ingestion and source times, conversation and event IDs, actor type, state transition, policy version, model and prompt version, candidate versus confirmed action, outbox operation ID, sanitized TMS response category, reconciliation result and operator actions. Use server timestamps and a stable ordering key; record uncertainty and corrections as new events. Avoid storing sensitive payloads in timeline metadata. Correlation IDs must contain no PII or credentials. [OpenTelemetry](https://opentelemetry.io/docs/concepts/context-propagation/) warns against putting secrets or PII in propagated baggage.

Restrict audit writes and reads, protect against alteration and deletion, monitor gaps, and test restoration. Append-only application permissions improve accountability but are not proof against a privileged database administrator. If stronger tamper evidence is needed, use independently protected checkpoints and a reviewed design. Audit records should distinguish a proposed action, customer confirmation, attempted write, verified success and ambiguous outcome.

## Secrets, incident response and verification

Retention defaults to `DATA_RETENTION_DAYS=30` for conversation and inbound scrubbing. Memory has its separate `MEMORY_RETENTION_DAYS` setting. Deletion removes linked processed inbound payloads and terminal outbound payloads and cancels queued sends. In-flight or uncertain messages, unresolved writes, credentials, identifiers, legal holds and suppression records require separate review. The deletion response identifies retained exceptions. Obtain data-owner approval for the complete retention and credential-revocation policy.

CI audits locked runtime dependencies against OSV with `uv audit --frozen --no-dev`. The cryptography update to 50.0.2 resolves the advisories reported for 48.0.1. The reported issues concern certificate verification and PKCS#7 decryption. Application encryption uses Fernet. Review new findings and upgrade affected dependencies before release. The audit requires network access and does not cover operating-system packages or replace an independent security review.

Use environment-specific secret management and distinct sandbox credentials. Never commit keys, production data, database URLs or copied logs. Scan staged changes and repository history before publishing. Rotate exposed credentials, revoke access, assess impact, preserve sanitized evidence, notify the owner and document recovery. Set retention, deletion and incident contacts before real usage.

Security acceptance requires tests for masking across scripts and error paths, prompt injection, cross-tenant access, authorization bypass, opt-out races, false promises, token spoofing, untrusted HTML, log leakage, lost write responses and restoration. See [Testing](Testing.md). No test corpus can prove all PII is detected or all harmful output blocked.
