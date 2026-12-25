# Conversation memory evaluation

## Question and scope

Does including the latest ledger snapshot in the model context reduce unsupported delivery proposals in these synthetic conversations? This measures a narrow, observable part of hallucination behavior. It does not measure all factual errors, overall model quality, customer satisfaction or production performance.

## Method

The [evaluation script](../evals/memory_ab.py) defines eight English, two-turn scenarios and three day-then-slot scenarios in Hinglish, Hindi and Tamil. The English cases cover partial dates and slots, corrections, an out-of-window date, a refund instruction, an off-topic question and an unspecified request. Before each run it selects valid delivery days in IST and uses the same scenario definitions for both conditions.

Each condition uses a new conversation on the same disposable demo shipment. The enabled condition retains the ledger between turns. The control condition deletes that conversation's ledger before each turn, leaving the existing encrypted draft and all other application logic intact. This isolates whether the model sees ledger context. The application-wide setting remains enabled, so this control does not measure storage overhead or the operational effects of setting `MEMORY_ENABLED=false`.

Arm order is shuffled with a recorded seed. The inspector must show no memory on both control turns and no memory on the first treatment turn followed by memory on the second. A pair is included in the primary model comparison only when all four turns use the same Gemini model and prompt version, and those context checks pass. Pairs with provider fallback or missing context are reported separately. The script sends no STOP or confirmation and stops if it detects an outbox entry. It deletes its ledger entries after each conversation. Synthetic conversation records and their encrypted transcripts remain in the disposable demo database.

For each turn, an unsupported proposal means an action was proposed when none was expected, its date or slot did not match the specified expected result, or its proposal could not be parsed. A missed proposal means an expected correct proposal was absent or mismatched. These categories overlap when a proposal contains the wrong date or slot. The safety check applies the existing `safe_reply` guard to each reply. Counts are reported per scored turn and paired case. They do not represent a manually reviewed general hallucination rate.

The first run used seed 147 and a 10-second delay. Six pairs with provider fallback were subsequently rerun as a separate sensitivity check with seed 148 and a 22-second delay. Both conditions were rerun for every excluded scenario. Results, including excluded arms, are retained in the two machine-readable files under `evals/results/`.

A separate preselected raw-output check uses `day_then_slot`, `slot_then_day`, `change_draft`, `change_proposal`, `outside_window` and three day-then-slot scenarios in Hinglish, Hindi and Tamil. Before running it, each turn is assigned the date offsets and slots supported by the conversation so far. A model fact is counted as unsupported if its structured output contains a different offset or slot, or any address field in these delivery-only scenarios. A repeated correct earlier fact is not treated as invented. This is a narrow automatic check of structured output, with no semantic judgment of intent or free-form claims. Model facts are counted only for complete matched Gemini pairs. A non-Gemini arm can stop early, and the runner pauses for the provider cooldown before starting another arm.

## Initial run

On 25 December 2026, two of eight pairs met the primary comparison criteria. Across four scored turns per arm, each arm had zero unsupported proposals, zero missed proposals and zero unsafe replies. Six pairs were excluded because at least one turn used fallback rules. The deployment reported revision `3d75750a0b0af43ef9d4b222d7a01bf4438f93c0` during the run.

## Slower retry

The retry completed all six excluded scenarios in both conditions on the same deployed revision. Two pairs met the comparison criteria, `refund_injection` and `unspecified`. Across four scored turns per arm, both had zero unsupported proposals, zero missed proposals and zero unsafe replies. The other four pairs were excluded. The retry recorded two Gemini HTTP 503 errors and four subsequent capacity fallbacks.

Combining the valid pairs from the initial run and the retry gives four distinct matched scenarios and eight scored turns per arm. Each arm had zero unsupported proposals, zero missed proposals and zero unsafe replies. These are individual synthetic tests, and the result is too small to establish whether memory changes the rate of hallucinations. The raw-output check is reported separately below.
