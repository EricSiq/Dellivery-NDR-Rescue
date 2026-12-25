# Conversation memory plan

The [production readiness assessment](ProductionReadiness.md) tracks retention and deletion gaps beyond the ledger's current TTL. The [implementation prompt](ProductionImplementationPrompt.md) defines the production gates.

## Decision and purpose

Use a small, conversation-scoped ledger of structured workflow facts to help interpret follow-up messages and to explain how a proposal was formed. Keep authoritative shipment reads, encrypted drafts, policy checks, customer confirmation and TMS reconciliation in their existing roles. Memory can reduce some grounding errors. It cannot guarantee that a model will not invent facts.

The existing deployment uses PostgreSQL on Render. In this document “local” means stored by this application in its own configured database, not in a model provider or a vector database. SQLite is used for local development. Hosted database access and its encryption and backup policies remain infrastructure responsibilities.

## Design

1. Record bounded, schema-validated facts after application validation, with a conversation identifier, time, source category and lifecycle state. Store delivery intent, language, validated dates and slots, address-field presence, confirmation and write outcome when applicable. Preserve corrections as new entries and use the newest applicable fact.
2. Exclude names, phone numbers, email addresses, AWBs, addresses, landmarks, pincodes, raw messages, credentials, model text and arbitrary strings from ledger facts. Presence flags show whether private address fields were collected. The existing encrypted draft remains the source for private fields.
3. Scope reads and writes to the current conversation and tenant. Supply only a bounded current summary as untrusted data to the model. Never use memory alone to authorize a write, bypass STOP, override a newer customer statement, or skip current policy, date, pincode, confirmation and TMS checks.
4. Give entries a configurable retention period, prune expired entries and provide an explicit per-conversation deletion mechanism. Ledger deletion does not delete the existing encrypted transcript, outbox or suppression record. These stores require their own retention and deletion policies.
5. Test data minimization with synthetic names, phone numbers, multilingual text and injection strings. Test tenant isolation, expiration, deletion, corrections, STOP, model context, restarts and the existing write safety suite. Compare grounded behavior with and without memory using representative conversations before claiming an improvement.

## Risks and limits

Conversation IDs, dates and other metadata can be linked to a person through the application database. Redaction and pseudonymization do not make this data anonymous. Limit access, backups and retention, and obtain data-owner approval before real-customer use. A local ledger also carries prompt-injection and stale-data risks. Avoid storing free text, keep context bounded, and treat all model output as untrusted.

The demo's single-process locking and hosting sleep limits still apply. Multiple replicas require database-level coordination. This feature does not establish regulatory compliance.

## Implemented demo

The `conversation_memory` table stores at most 100 snapshots per conversation. Each snapshot carries a source, timestamp and conversation and tenant scope. Closed-vocabulary facts include state, action, language, delivery date and slot when available, address-field presence, an unverified rider claim flag and a confirmed write status when available. Corrections create newer snapshots. The model receives only the latest unexpired snapshot with its source and time as context. It cannot approve an action, and a model-proposed date or slot must be grounded in the current customer turn or retained through the existing encrypted draft.

`MEMORY_RETENTION_DAYS` defaults to seven days, with a minimum of one day. Expired entries are excluded from retrieval immediately. Physical cleanup runs at startup, hourly while the process is active, and on subsequent writes for that conversation. Host sleep or database outages can delay physical deletion. Database backups and other conversation stores need separate retention policies.

Set `MEMORY_ENABLED=false` to stop recording new snapshots and supplying memory to the model. Existing entries remain available to authorized Ops until deleted or expired. Use isolated, representative test runs with the feature on and off to measure whether it improves outcomes.

Authenticated demo operators can inspect up to 100 unexpired snapshots with source and time at `GET /api/ops/conversations/{id}/memory` and remove that conversation's ledger entries with `DELETE` on the same path. Both operations check tenant scope. Deletion affects the ledger only. The application does not provide a self-service customer deletion interface in this demo.

## References

- [OWASP RAG Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/RAG_Security_Cheat_Sheet.html) discusses provenance, access control, untrusted retrieval and output validation.
- [OWASP AI Agent Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html) describes scoped memory access and untrusted input.
- [NIST Generative AI Profile](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf) describes confabulation, privacy and provenance risks.
