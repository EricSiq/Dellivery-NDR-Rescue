# Conversation memory evaluation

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
