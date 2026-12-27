# Conversation-Memory Evaluation

Paired synthetic comparison testing whether supplying the latest data-minimized `conversation_memory` snapshot reduces unsupported structured facts or proposals.

> **Key finding:** No statistically reliable memory benefit has been established. This is a narrow pipeline comparison — not a measure of all hallucinations, native fluency, or delivered-rescue impact.

---

## Method

- Same synthetic scenarios run in **memory-on** and **memory-off** arms with fresh conversations, recorded arm order, revision, model, and prompt versions.
- Control deletes ledger context between turns while keeping encrypted drafts and deterministic policy identical.
- Scores **complete matched pairs only** when provider/version and context checks pass; discloses every exclusion and fallback separately. Never passes gold outcomes into model context and never confirms TMS writes or sends `STOP`.

## Paired study at `fca0ab0`

Model: **`gemini-3.5-flash-lite`** · Prompt: **`classification-v2`** · Selected: 32 scheduling + 16 action cases across EN, Hinglish, HI, and TA (2 turns per arm).

| Suite | Matched pairs | Excluded pairs | Unsupported fact flags (on vs. off) | Unsupported proposals / unsafe replies |
| --- | ---: | --- | --- | --- |
| **Scheduling** | 26 / 32 | 6 (safety interception or provider fallback) | `5/52` vs. `6/52` turns (second turns `1/26` vs. `2/26`) | `0 / 0` in both arms |
| **Actions** | 10 / 16 | 6 (provider fallback) | `5/20` vs. `5/20` turns | `0 / 0` in both arms (1 missed proposal/arm) |

- Address values are masked in inspector output and cannot be independently scored as raw extracted facts.
- Template safety and script checks do not establish native-language fluency; qualified bilingual review remains open.

## Evidence & reproduction

- **Retained JSONs:** [`release_fca0ab0_multilingual.json`](../evals/results/release_fca0ab0_multilingual.json) · [`release_fca0ab0_actions.json`](../evals/results/release_fca0ab0_actions.json)
- **Summarize offline (no model calls or secrets):**

```bash
python -m evals.release_report evals/results/release_fca0ab0_multilingual.json evals/results/release_fca0ab0_actions.json
```

Earlier development reports and retry dumps remain in Git history and ignored local archives. See [ModelCard.md](ModelCard.md) for how this study compares to the clean 300-case deterministic replay and live-browser audit, [conversation-memory.md](conversation-memory.md) for retention/privacy rules, and [CustomerWorkflowValidation.md](CustomerWorkflowValidation.md) for release acceptance.
