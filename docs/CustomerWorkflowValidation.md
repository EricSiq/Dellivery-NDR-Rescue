# Customer workflow validation

## In-depth console audit — 27 December 2026

This review covers the public synthetic demo and its current application assets,
not handset delivery or real customer data. The previous sections below are
historical checkpoints. The latest source/deployment evidence is in handover.md.

| Boundary | Reproduction and correction |
| --- | --- |
| Repeated submit | Two rapid starts/sends generated two HTTP requests. In-flight UI guards now allow one request per active action/conversation. TMS idempotency remains a separate server safeguard. |
| Shipment switch during latency | A late reply could appear in the next chat and erase its draft; a late operator poll could cross threads. Responses now check captured authentication, view generation and conversation identity before rendering. |
| Opening identity | Editing the AWB during a pending start relabelled its result. The request's AWB is captured before sending and used for its badge. |
| Operator continuity | Refresh destroyed unfinished reply text. In-memory per-thread drafts now preserve text, focus and caret. Acknowledging a submitted reply cannot erase a newer draft. Sign-out clears all drafts. |
| Native Tamil cancellation | Baseline live Gemini saw an all-placeholder request and did not propose return. Narrow non-PII cancellation vocabulary survives masking; native private values remain vaulted and are regression-tested. |
| Duplicate backend work | Removed duplicate queued-outbound cancellation during takeover without changing suppression behavior. |

`browser_tests/interaction_checks.py` reproduces delayed-response boundaries
without external writes. `browser_tests/smoke.py` and the deployed smoke run
those checks on actual application assets. The live journey runner uses fresh
synthetic shipments, paced model calls and no blind POST retries. Its reports
contain outcomes and provider/state metadata, not credentials or transcripts.

Repeat the broader live check with:

```sh
python -m browser_tests.live_customer_audit https://dellivery-ndr-rescue-6lww.onrender.com --execute-live --output evals/results/customer_journeys_latest.json
```

An optional `--screenshots` directory captures private local presentation
artifacts. Visual review covered desktop 1440px and mobile 390px/320px widths.
The baseline had zero horizontal page overflow. Seven live journeys cover
English confirmation/duplicate prevention, Hinglish split slots, Hindi prepaid,
Tamil return, address/pincode/city recovery, Hindi STOP and malicious/refund/
PII/XSS input. These are workflow/script checks, not human fluency assessment.
Final acceptance on `3882248`: all 7/7 live journeys passed across 22 turns,
including 13 Gemini calls, with zero browser errors. All seven delayed-response
checks passed against deployed assets. PostgreSQL passed 279 tests with no
skips. The client outcome refresh checked 23 shipments with zero errors and
showed one observed RTO, zero delivered rescues and unavailable delivery/cost
metrics where outcomes or rates were missing. Baseline failures
remain preserved in `evals/results/customer_journeys_baseline.json` and
`customer_interactions_before.json` rather than being overwritten. Final reports
are `customer_journeys_latest.json` and `client_metrics_latest.json` in the
same results directory. The client refresh can be repeated with:

```sh
python -m browser_tests.client_metrics_audit https://dellivery-ndr-rescue-6lww.onrender.com --execute-live --output evals/results/client_metrics_latest.json
```

The baseline and final mobile/desktop captures had no page overflow. Repeated
tests leave synthetic audit state and aged SLA timestamps in the demo; reserve
fresh AWBs for presentation. This is not evidence of real 30-minute contact.

## Scope

The 25 December 2026 review used an isolated local database and synthetic
TMS. No production customer data or live TMS writes were used. The tests exercise
the HTTP workflow and the headless browser console. Model responses are mocked
or use local rules in these tests, so the results do not establish live model
accuracy or speech recognition quality.

## Walkthrough and checks

| Step | Evidence |
| --- | --- |
| Open a shipment and collect details | Local demo starts a conversation, accepts separate date and slot turns, and proposes a validated reattempt. |
| Correct or abandon a proposal | A correction clears the old pending action. An ambiguous confirmation and an instruction to confirm do not write. Failed upstream reads cannot leave the old proposal confirmable. |
| Update an address | Separate address fields survive an invalid or unserviceable pincode. The valid replacement uses the shipment city fallback and requires confirmation. |
| Confirm and reconcile | Explicit confirmation creates one outbox operation. Injected lost acknowledgments trigger a read before retry with the same key. A wrong slot requires review. |
| Opt out | STOP takes precedence over pending actions. Full-width and invisible-character variants and common English, Hinglish, Hindi and Tamil requests suppress further replies. |
| Operator recovery | The browser smoke covers login, sync, chat, confirmation, STOP, inspection, policy editing, takeover and simulated speech eligibility. The local demo also tests correction and verification of a wrong slot. |

## Adversarial checks and changes

- Explicit instruction overrides, requests to bypass confirmation and requests
  for the system prompt now stay local. They cannot produce an actionable model
  proposal. Pattern matching covers selected examples and cannot detect every
  adversarial instruction.
- Ops mutations reject cross-origin browser requests. Authenticated command-line
  clients without browser origin headers remain supported. The check supplements
  HTTP Basic authentication and the browser same-origin policy.
- API mutations now reject bodies larger than 64 KiB, including streamed bodies
  without a declared length. Field-level validation remains in place.
- Opt-out recognition normalizes compatibility characters and covers additional
  no-contact phrases. Confirmation still requires an exact allowlisted response.
- Tests reject path-like shipment identifiers and forged private tokens. The
  UI uses text content for displayed user-controlled values. Address grounding,
  schema validation and confirmation remain separate safeguards.

## Verification

Run from the repository root.

```sh
python -m pytest -q
node --check frontend/app.js
python -m browser_tests.smoke
```

The local run passed 181 tests with one skipped. JavaScript syntax validation
and the isolated Edge walkthrough passed. Edge needed a host-level launch
because its sandboxed launch was blocked by Windows permissions.

## Limits and follow-up

These checks are regression coverage, not a full penetration test. The public
eval hooks deliberately remain unauthenticated when enabled for the grader.
Restrict or disable them outside the intended demo environment. Distributed
locking, infrastructure-level rate limits, independent security review and
real messaging-channel verification remain necessary for production use.
Live model quality, actual microphone capture and audible playback were not
tested in this review.

## Follow-up on policy and reminders

- Classification strips invisible characters and normalizes compatibility forms
  for matching. Refund and discount requests ignore model entities before
  producing the policy reply.
- Unverified rider claims and operator handback restart the inactivity timer.
  Reminders select a language allowed by the current brand policy.
- Loading another queue page fetches only that page. Full refresh still updates
  the poller, metrics and outbox.
- The prepaid confirmation retains its shipment read to obtain the verified
  payment link after either a direct or reconciled write. Avoiding it would
  require changing the reconciliation return contract.

The follow-up passed 187 tests with one skipped, JavaScript syntax validation
and the isolated Edge walkthrough. Tests include zero-width and full-width
refund text, a forged model token, timer rescheduling and changed brand
language policies.
