# Conversation-memory evaluation

## Question and scope

Does supplying the latest data-minimized ledger snapshot reduce unsupported
structured delivery facts or proposals? This is a narrow pipeline comparison,
not a measure of all hallucinations, native fluency or delivered-rescue impact.
No reliable memory benefit has been established.

## Method

Use the same synthetic scenarios in memory-on and memory-off arms, with new
conversations, recorded arm order, source revision, model and prompt versions.
The control deletes its ledger context between turns; encrypted drafts and
all deterministic policy remain unchanged. Score complete matched pairs only
when provider/version and context checks pass, and report every exclusion and
fallback separately. Never pass gold outcomes into model context. Do not confirm
TMS writes or send STOP in paired extraction-only experiments.

## Paired study at fca0ab0

The retained hosted study used Gemini `gemini-3.5-flash-lite` and prompt
`classification-v2`. It selected 32 scheduling and 16 action cases across
English, Hinglish, Hindi and Tamil, with two turns per arm.

| Suite | Matched pairs | Excluded pairs | Unsupported fact flags on/off | Unsupported proposals / unsafe replies |
| --- | --- | --- | --- | --- |
| Scheduling | 26/32 | 6 (safety interception or provider fallback) | 5/52 vs 6/52 turns; second turns 1/26 vs 2/26 | 0 / 0 in both arms |
| Actions | 10/16 | 6 (provider fallback) | 5/20 vs 5/20 turns | 0 / 0 in both arms; one missed proposal per arm |

These small selected samples do not establish statistical benefit. Address
values are masked in inspector output and cannot be independently scored as
raw extracted facts. Template safety and script checks do not establish
native-language fluency. Qualified bilingual review remains open.

Retained evidence: [scheduling](../evals/results/release_fca0ab0_multilingual.json)
and [actions](../evals/results/release_fca0ab0_actions.json). Summarize without
model calls or secret access:

```sh
python -m evals.release_report evals/results/release_fca0ab0_multilingual.json evals/results/release_fca0ab0_actions.json
```

Earlier development reports and interrupted/retry dumps are preserved in Git
history and ignored local archives. They are not needed for current operation.
The [model card](ModelCard.md) distinguishes this paired study from the clean
300-case deterministic replay and the newer real-browser customer audit.
Use [conversation memory](conversation-memory.md) for retention and privacy
behavior and [current validation](CustomerWorkflowValidation.md) for release evidence.
