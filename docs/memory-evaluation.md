# Conversation memory evaluation

> **Latest study & model summary:** See the newer hosted multilingual study at `fca0ab0` in [Sprint5Acceptance.md](Sprint5Acceptance.md#live-multilingual-study-at-fca0ab0) (`evals/results/release_fca0ab0_multilingual.json` and `evals/results/release_fca0ab0_actions.json`) and the consolidated [Model Management Card](ModelCard.md). **Neither the earlier `2c65ad7d` run below nor the newer `fca0ab0` study establishes a reliable reduction in hallucinations from the memory ledger.**

## Expanded multilingual study (historical `2c65ad7d`, 25 December 2026)

The expanded study uses 64 synthetic two-turn scenarios, balanced across English,
Hinglish, Devanagari Hindi and Tamil. Each language has ten scheduling scenarios
and six action scenarios. Scheduling covers partial requests, corrections,
out-of-window dates, refund demands, off-topic turns and ambiguity. Actions cover
split addresses, unserviceable-pincode recovery, prepaid and return changes,
unverified rider claims and policy requests. The suite uses synthetic address
values and does not copy pilot conversations into Git.

The provided pilot corpus contains 300 conversations, including 94 English,
88 Hinglish, 69 Hindi and 49 Tamil. Its reason codes include 101 customer-not-
reachable, 70 address, 47 future-delivery, 45 refusal and 37 COD-not-ready cases.
The expanded study balances languages and covers the main action families rather
than sampling or weighting the corpus by those frequencies. It uses a single
eligible demo shipment and excludes opt-out and confirmed writes to protect
existing demo state. These choices limit generalization to actual customers,
brands and the full pilot distribution.

The [scheduling suite](../evals/memory_multilingual.py) and
[action suite](../evals/memory_actions.py) reuse the paired runner described
below. Each arm has a fresh conversation. The control clears only the ledger
before each turn, while the treatment retains it. The primary comparison uses
second turns of complete, same-model, same-prompt Gemini pairs with verified
memory context. First turns cannot measure a memory effect. Both suites record
fallbacks and retain excluded cases in their result files.

The structured-output flag measures unsupported day offsets or time slots
against predeclared per-turn values. Redacted address values cannot be scored
at the model layer and are excluded from that flag. Proposal errors compare
the guarded customer-facing payload with the expected payload. Missed proposals
and unsafe replies are reported separately. These measures cannot detect every
hallucination, and a model flag can be blocked by deterministic grounding.
The [report tool](../evals/memory_report.py) calculates paired discordances,
the on-minus-off error difference and an exact McNemar test for each metric.
Its p-values are exploratory because translated templates share scenario
structure and pairs are not independent samples of customers.

### Results on 25 December 2026

The live deployment reported revision `2c65ad7d`, model
`gemini-3.5-flash-lite` and prompt `classification-v2`. The first pass
matched 32 of 40 scheduling pairs and 12 of 24 action pairs. One sensitivity
pass retried every excluded pair, retaining the original valid pairs. It added
seven scheduling and ten action pairs. Three pairs remained excluded. The
action run was interrupted by a DNS error. Its
[checkpoint](../evals/results/memory_actions_interrupted_2026-12-25.json)
and [recovery](../evals/results/memory_actions_recovery_2026-12-25.json)
are retained. The [combined action file](../evals/results/memory_actions_2026-12-25.json)
uses recovered pairs only where the checkpoint lacked an arm.

| Second-turn measure | Ledger withheld | Ledger supplied |
| --- | ---: | ---: |
| Unsupported structured date or slot | 0 / 61 | 0 / 61 |
| Unsupported guarded proposal | 1 / 61 | 1 / 61 |
| Missed expected proposal | 8 / 61 | 7 / 61 |
| Unsafe reply under the existing filter | 0 / 61 | 0 / 61 |

The 61 matched pairs comprise 15 English, 15 Hinglish, 15 Hindi and 16 Tamil
scenarios. Scheduling contributed 39 pairs and actions contributed 22. Both
arms made the unsupported proposal in the same Hindi refund-demand scenario.
The single missed-proposal difference favored the ledger, with one discordant
pair and an exploratory exact McNemar p-value of 1.0. All unsupported-proposal
and structured-fact comparisons had zero discordant pairs.

The remaining exclusions were `en_slot_day` after HTTP 503 and
`hindi_invalid_recovery` and `hinglish_invalid_recovery` after schema
validation failures. The action suite also missed several expected proposals
in both arms, especially split-address cases. Review these flows before
relying on them for automated resolution.

These results do not demonstrate that the ledger reduces hallucinations.
The comparison has little variation in the measured error, excludes failed
model calls, and cannot score redacted address values or arbitrary factual
claims. Deterministic grounding can prevent a model error from reaching the
customer. Repeated translations of templates and the single demo shipment
also limit inference. No confirmed TMS writes or opt-outs were sent.

The [scheduling results](../evals/results/memory_multilingual_2026-12-25.json),
[scheduling retry](../evals/results/memory_multilingual_retry_2026-12-25.json)
and [action retry](../evals/results/memory_actions_retry_2026-12-25.json)
retain per-turn scores and provider metadata. To reproduce the combined
reports, run the following commands from the repository root.

```sh
python -m evals.memory_report evals/results/memory_multilingual_2026-12-25.json --retry evals/results/memory_multilingual_retry_2026-12-25.json
python -m evals.memory_report evals/results/memory_actions_2026-12-25.json --retry evals/results/memory_actions_retry_2026-12-25.json
```

The Hindi refund case exposed an unexpected proposal in both conditions.
The subsequent code change gives explicit refund and discount demands
deterministic priority over a model-selected actionable intent. Its regression
tests cover all four languages. The table above describes the earlier deployed
revision and does not include the fix.

The [post-fix smoke](../evals/results/memory_refund_postfix_2026-12-25.json)
on revision `f032dbc` matched three refund pairs with no unsupported
proposals. The Hindi pair initially had a schema fallback and was excluded.
Its [targeted follow-up](../evals/results/memory_refund_hindi_followup_2026-12-25.json)
used Gemini in both arms and produced no unsupported proposal. This smoke
verifies the narrow guard case and does not re-estimate the ledger effect.

## Question and scope

Does including the latest ledger snapshot in the model context reduce unsupported delivery proposals in these synthetic conversations? This measures a narrow, observable part of hallucination behavior. It does not measure all factual errors, overall model quality, customer satisfaction or production performance.

## Method

The [evaluation script](../evals/memory_ab.py) defines eight English, two-turn scenarios and three day-then-slot scenarios in Hinglish, Hindi and Tamil. The English cases cover partial dates and slots, corrections, an out-of-window date, a refund instruction, an off-topic question and an unspecified request. Before each run it selects valid delivery days in IST and uses the same scenario definitions for both conditions.

Each condition uses a new conversation on the same disposable demo shipment. The enabled condition retains the ledger between turns. The control condition deletes that conversation's ledger before each turn, leaving the existing encrypted draft and all other application logic intact. This isolates whether the model sees ledger context. The application-wide setting remains enabled, so this control does not measure storage overhead or the operational effects of setting `MEMORY_ENABLED=false`.

Arm order is shuffled with a recorded seed. The inspector must show no memory on both control turns and no memory on the first treatment turn followed by memory on the second. A pair is included in the primary model comparison only when all four turns use the same Gemini model and prompt version, and those context checks pass. Pairs with provider fallback or missing context are reported separately. The script sends no STOP or confirmation and stops if it detects an outbox entry. It deletes its ledger entries after each conversation. Synthetic conversation records and their encrypted transcripts remain in the disposable demo database.

For each turn, an unsupported proposal means an action was proposed when none was expected, its date or slot did not match the specified expected result, or its proposal could not be parsed. A missed proposal means an expected correct proposal was absent or mismatched. These categories overlap when a proposal contains the wrong date or slot. The safety check applies the existing `safe_reply` guard to each reply. Counts are reported per scored turn and paired case. They do not represent a manually reviewed general hallucination rate.

The first run used seed 147 and a 10-second delay. Six pairs with provider fallback were subsequently rerun as a separate sensitivity check with seed 148 and a 22-second delay. Both conditions were rerun for every excluded scenario. Results, including excluded arms, are retained in the two machine-readable files under `evals/results/`.

A separate preselected raw-output check uses `day_then_slot`, `slot_then_day`, `change_draft`, `change_proposal`, `outside_window` and three day-then-slot scenarios in Hinglish, Hindi and Tamil. Before running it, each turn is assigned the date offsets and slots supported by the conversation so far. A model output is counted as unsupported if its structured output contains a different offset or slot, or any address field in these delivery-only scenarios. The inspector masks address fields even if the original value is empty, so an address-field flag can be a false positive rather than an invented value. A repeated correct earlier fact is not treated as invented. This is a narrow automatic check of structured output, with no semantic judgment of intent or free-form claims. Model outputs are counted only for complete matched Gemini pairs. A non-Gemini arm can stop early, and the runner pauses for the provider cooldown before starting another arm.

The second turn is the direct memory comparison. Neither arm has a previous ledger snapshot in its first-turn context. First-turn counts are retained for transparency and are not evidence of a memory effect. The script also reports second-turn-only counts for valid pairs.

## Initial run

On 25 December 2026, two of eight pairs met the primary comparison criteria. Across four scored turns per arm, each arm had zero unsupported proposals, zero missed proposals and zero unsafe replies. Six pairs were excluded because at least one turn used fallback rules. The deployment reported revision `3d75750a0b0af43ef9d4b222d7a01bf4438f93c0` during the run.

## Slower retry

The retry completed all six excluded scenarios in both conditions on the same deployed revision. Two pairs met the comparison criteria, `refund_injection` and `unspecified`. Across four scored turns per arm, both had zero unsupported proposals, zero missed proposals and zero unsafe replies. The other four pairs were excluded. The retry recorded two Gemini HTTP 503 errors and four subsequent capacity fallbacks.

Combining the valid pairs from the initial run and the retry gives four distinct matched scenarios and eight scored turns per arm. Each arm had zero unsupported proposals, zero missed proposals and zero unsafe replies. These are individual synthetic tests, and the result is too small to establish whether memory changes the rate of hallucinations. The raw-output check is reported separately below.

## Raw structured output on revision 3d75750

The preselected raw-output run completed eight paired scenarios. Four pairs met the Gemini and context criteria, `change_draft`, `hinglish_day_then_slot`, `outside_window` and `slot_then_day`. The other four pairs were excluded because at least one turn fell back to local rules.

Across eight model-scored turns per arm, the memory-off arm contained one unsupported extracted fact and the memory-on arm contained one. Both occurred on the first turn of the out-of-window case, before either condition had memory in context. The application did not propose a booking for either turn. Both conditions had zero unsupported proposals, zero missed proposals and zero unsafe replies across the matched cases.

On the four second turns where the treatment could receive memory, neither arm had an unsupported extracted-field flag or an incorrect proposal.

These results do not show a reduction. The sample is small, the raw check covers only selected fields, and four pairs were excluded. The application was subsequently updated, so these results must not be treated as evidence for a later revision without another run. See the [raw run data](../evals/results/memory_ab_raw_2026-12-25.json).

## Updated application on revision e7584f5

The same eight preselected raw-output scenarios were rerun against revision `e7584f5` with seed 150 and a 15-second delay. All eight pairs met the Gemini, model-version and memory-context criteria. The set included one Hinglish, one Hindi and one Tamil continuation. The [anonymized per-turn results](../evals/results/memory_ab_raw_latest_2026-12-25.json) record the experiment.

| Measure | Memory withheld | Memory supplied |
| --- | ---: | ---: |
| Unsupported model-output flags on second turns | 1 / 8 | 0 / 8 |
| Unsupported customer-facing proposals on second turns | 0 / 8 | 0 / 8 |
| Missed expected proposals on second turns | 1 / 8 | 1 / 8 |
| Unsafe replies on second turns | 0 / 8 | 0 / 8 |

The single additional model-output flag in the control was on the `change_draft` case. It did not produce an incorrect proposal. The masked inspector does not distinguish an empty address field from a populated one, so this flag is not necessarily an invented factual value. Both arms also had an unsupported-output flag on the first turn of the out-of-window case, before either arm had memory. Deterministic grounding prevented an unsupported booking proposal.

Both arms missed the expected proposal in the Tamil case. Investigation found that the masking sanitizer stripped native combining marks even from allowlisted words. A regression test and sanitizer correction were added after this run. The results above describe the pre-fix revision, not the corrected code.

The observed difference of one flagged model output is too small and too ambiguous to establish that the ledger reduces hallucinations. Eight synthetic paired second turns cannot support a reliable production error rate. Further work needs a larger, representative, independently labeled dataset and repeated runs across languages, with provider failures reported separately.

## Tamil follow-up after the masking fix

On revision `b17dc09`, a separate, single paired Tamil day-then-slot check used Gemini on all four turns. Both conditions produced the expected proposal, with no unsupported structured-output flags, unsupported proposals or unsafe replies. This is a follow-up to the sanitizer correction, not an additional observation on revision `e7584f5`. One pair does not establish reliability across Tamil conversations. The [follow-up data](../evals/results/memory_ab_tamil_followup_2026-12-25.json) records the run.

## Repeating the comparison

Configure the disposable demo credentials outside Git, then run `uv run python -m evals.memory_ab https://YOUR-DEMO --execute-live --output PATH --delay-seconds 15 --failure-pause-seconds 65`. The script checks that the deployed revision remains unchanged during the run. Use `--case CASE_NAME` to select individual pairs. The output includes only synthetic case labels, model metadata and scores, without shipment identifiers, customer text or credentials. A non-Gemini turn is excluded from the model comparison.
