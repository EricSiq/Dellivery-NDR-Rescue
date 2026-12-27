# Customer workflow validation

## Repository and memory-footprint cleanup

Published documentation is restricted to the client/operator/model-manager
allowlist in `.gitignore`. Eight internal plans/logs/design notes and fifteen
superseded evaluation dumps were archived locally under ignored `.local-archive/`
and removed from the current Git tree. Existing history is unchanged. Current
acceptance artifacts, two cited paired-study sources, code, tests and fixtures
remain versioned. References to retired developer documents were replaced with
maintained user-facing guides.

Generated cache paths totaling 76.62 MiB of apparent file bytes were removed.
Physical reclamation may differ because uv uses hard links. The working virtual
environment, credentials, databases and business/conversation memory were kept.
The production image installs dependencies without a cache and removes the uv
build tool before the runtime layer is finalized; it starts directly via .venv.

Metrics now select only the columns required for aggregation, count accepted
sends in SQL and scan event histories in batches of 64 rather than retaining
all histories and encrypted payloads. A synthetic 40-conversation regression
(with 256 KiB private pending/outbox/outbound payloads per conversation) dropped
peak traced Python allocations from 40.51 MiB to 0.31 MiB (99.24% reduction),
while preserving the checked dashboard counts and cost. This is a controlled
allocation benchmark, not production RSS or a constant-memory guarantee.

Local verification: 285 PostgreSQL tests passed with zero skips and one existing
dependency deprecation warning; full Chrome workflow, seven interaction checks,
24/24 unseen synthetic cases, Ruff, JavaScript syntax, documentation links and
history secret scan passed. The final reviewed snapshot also verifies bounded
auth-cache role changes/revocation, worker heartbeat threading and UTC-normalized
resolution times with negative intervals excluded. The final Docker image passed UI/Ops/confirmed-write,
PostgreSQL restart persistence and split web/worker recovery smokes. Exact
measurements are in [resource cleanup evidence](../evals/results/resource_cleanup.json).
### Current release acceptance

Application source `416b2b1c6321ca2d391200709afe0b5271582f20` is live on Render. A clean detached checkout
passed 300/300 local-rules pilot cases with zero errors and recorded
`working_tree_dirty: false`. No backend or test files changed after the
285-test PostgreSQL snapshot; the final frontend separately passed the complete
Chrome workflow, rebuilt-container checks and deployed acceptance.

The strict live smoke verified actual Gemini provenance, confirmation and TMS
reattempt, takeover silence, operator reply, handback, STOP/TMS opt-out and
post-STOP silence. Seven controlled delayed-response checks passed on the
deployed assets. The broader live run passed all seven journeys across
22 turns: 8 Gemini extractions, 5 local-rules fallbacks after model unavailability and 1 local safety interception.
Browser errors and horizontal overflow were zero at 1440/390/320px.

Model availability is still a demo risk: an earlier strict attempt encountered
model unavailability before confirmation; its later rerun passed. The final
broader run also exercised fallback. A passing customer workflow is therefore
not a claim of uninterrupted provider access or measured live-model accuracy.
No blind mutation retries or model retries were added.

The final outcome refresh reported 31 shipments checked, zero errors; 2 observed RTOs, 0 delivered rescues. It correctly leaves
receipt-confirmed contact at zero and delivered-rescue cost unavailable where
rates or delivered outcomes are absent. Current sanitized sources are
`customer_journeys_latest.json`, `client_metrics_latest.json` and
`latest_summary.json` in `evals/results/`.

Remaining external gates: consenting-handset/provider delivery, courier display,
qualified bilingual review, invoice-backed all-in costs and hosted multi-worker
recovery. No real messaging, microphone capture or destructive retention was
enabled. Future documentation/test/evidence-only commits have separate package
SHAs; the tested application source above remains the provenance anchor.

## In-depth console audit — 27 December 2026

This review covers the public synthetic demo and its current application assets,
not handset delivery or real customer data. Historical developer checkpoints are archived locally and in Git history. The latest source/deployment evidence is recorded below.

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
Historical source `3882248` passed 7/7 journeys with 13 Gemini calls and
279 PostgreSQL tests. These are historical checkpoints; current results and
provider fallback counts are in the release acceptance section above. Baseline
failures remain preserved in `evals/results/customer_journeys_baseline.json`
and `customer_interactions_before.json`. The latest reports replace current
acceptance snapshots, without rewriting earlier Git history. The client refresh can be repeated with:

```sh
python -m browser_tests.client_metrics_audit https://dellivery-ndr-rescue-6lww.onrender.com --execute-live --output evals/results/client_metrics_latest.json
```

The baseline and final mobile/desktop captures had no page overflow. Repeated
tests leave synthetic audit state and aged SLA timestamps in the demo; reserve
fresh AWBs for presentation. This is not evidence of real 30-minute contact.
