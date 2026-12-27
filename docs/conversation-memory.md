# Conversation Memory Design

Data-minimized, conversation-scoped workflow ledger (`conversation_memory`) used to interpret follow-up messages and explain proposal formation. For retention/deletion gates beyond the ledger TTL, see [ProductionReadiness.md](ProductionReadiness.md); for paired study results, see [memory-evaluation.md](memory-evaluation.md).

---

## Core rules

1. **Strict allow-list:** Stores closed-vocabulary workflow facts only — `state`, `action`, `language`, validated delivery `date` and `slot`, boolean address-field presence flags, unverified rider claim flag, and confirmed write status.
2. **Excluded fields:** Never stores names, phones, emails, AWBs, addresses, landmarks, pincodes, raw customer text, credentials, model text, or arbitrary strings. Private fields remain exclusively in the encrypted draft.
3. **Untrusted context only:** Scoped to the current conversation and tenant. Only the latest unexpired snapshot (with source and timestamp) is passed to the model. Memory can **never** authorize a write, bypass `STOP`, override a newer customer message, or skip policy, date, pincode, confirmation, or TMS checks.
4. **Append-only corrections:** Corrections insert new snapshots so the newest applicable fact wins while preserving history.

## Retention, config, and API

| Setting / endpoint | Behavior |
| --- | --- |
| `MEMORY_ENABLED` | Defaults to `true`. Set `false` to stop recording and supplying memory snapshots without disabling LLM extraction. |
| `MEMORY_RETENTION_DAYS` | Defaults to `7` (minimum `1`). Expired entries are excluded from reads immediately; physical pruning runs at startup, hourly, and on subsequent writes. |
| Row cap | Up to `100` snapshots per conversation. |
| `GET /api/ops/conversations/{id}/memory` | Authenticated, tenant-scoped read of up to 100 unexpired snapshots (source + timestamp). |
| `DELETE /api/ops/conversations/{id}/memory` | Deletes ledger entries for that conversation only (does **not** delete encrypted transcripts, outbox rows, or suppression records). |

## Risks and limits

- **Linkability:** Conversation IDs, dates, and metadata remain linkable through the app database — pseudonymization does not make data anonymous. Access controls, backups, and data-owner approval remain required before real-customer use.
- **No proven hallucination reduction:** Memory can reduce certain grounding errors, but paired studies ([memory-evaluation.md](memory-evaluation.md)) have not established a statistically reliable benefit.
- **Host limits:** In the free-tier demo, host sleep or DB outages can delay physical TTL cleanup; multi-replica production uses PostgreSQL coordination.

## References

- [OWASP RAG Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/RAG_Security_Cheat_Sheet.html)
- [OWASP AI Agent Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html)
- [NIST Generative AI Profile (NIST AI 600-1)](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf)
