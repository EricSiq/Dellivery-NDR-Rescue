# Handover

## Latest customer/client audit acceptance — 27 December 2026

Tested application and audited runtime source:
`38822487c093674f37f617a08265d3e06a4d2bc2`.
Render deployment: `dep-dcofi9eq1p3s73d124cg`. Exact-revision readiness passed.
This evidence update adds documentation, sanitized results and a client-metrics
audit runner; application code is unchanged from the tested source.

Reproduced and fixed six UI failures: duplicate starts/sends, stale customer
and operator responses crossing chat boundaries, incorrect opening AWB labels
and unsent operator drafts lost on refresh. Seven controlled delayed-response
checks also cover preserving a newer draft when an earlier reply is accepted.
Text, focus and caret survive inspector refresh; sign-out clears in-memory drafts.
The deployed smoke passed the real operator/TMS/STOP flow and all seven checks
against deployed assets. No automatic retry of an uncertain POST was added.

The live baseline passed 6/7 journeys. Tamil cancellation was over-masked and
Gemini returned unknown. Narrow native delivery vocabulary and its privacy
regression corrected it. On the new source, all 7/7 live journeys passed:
22 customer turns, 13 Gemini calls, one deterministic injection interception,
zero browser errors and no model-unavailable fallback. Coverage includes
English ambiguous/repeated confirmation, Hinglish split slots, Hindi prepaid,
Tamil return, malformed pincode recovery with city fallback, Hindi STOP,
unverified rider claim, invisible refund demand, injection, PII masking and XSS.

The client's outcome-refresh button checked 23 shipments with zero errors.
The UI showed one observed confirmed return, zero delivered rescues and zero
terminal scheduled outcomes. Delivery rate remained unavailable; rescue cost
remained unavailable with explicit missing-input reasons. Scheduled shipments
were not counted as deliveries. Desktop 1440px and mobile 390px/320px had zero
horizontal page overflow; private local screenshots were visually inspected.

Full PostgreSQL 16 suite: 279 passed, zero skipped, one dependency deprecation
warning, 36.59 seconds. Full local Chrome workflow, Ruff, JavaScript syntax,
secret scan and the clean 300/300 deterministic replay passed. The replay
records source 3882248 and working_tree_dirty=false. Baseline and final sanitized
reports are preserved in evals/results/customer_*.json and client_metrics_latest.json.
See docs/CustomerWorkflowValidation.md for reproduction commands and boundaries.

No real handset, microphone, courier display or production failover was tested.
Bilingual human acceptance, mature cohort economics and production security
approval remain external gates. Sandbox timestamps are aged; contact timing is
not a real receipt SLA. Anonymous GitHub access last returned 404, so the owner
must ensure judge access; repository visibility was not changed.
All earlier entries below preserve historical evidence revisions.

## Historical integrated release acceptance — 27 December 2026

Tested application source: `047a3521bb14d2f69a6e3a8a4ed44113429f9c0a`
(initial successful deployment `dep-dcoej2bbc2fs7389quhg`). Audited deployed
release: `a79448c72da3c97c8c30aea60db461fc974082b2`
(Render `dep-dcoejugm7kps739b9kng`). The latter adds documentation and evaluation
evidence with identical application code. Exact-revision readiness and the full
live workflow passed again on a79448c. See [SUBMISSION.md](SUBMISSION.md) for
package revision semantics and the submission checklist.
Both GitHub main and sprint-5-production-readiness contain the integrated
frontend, including concurrent commit `643ad9f` and inspector guard `f3d2652`.
The submission-package update changes documentation only; any subsequent
auto-deployment SHA is distinct from these frozen audit evidence revisions.

The full live Chrome workflow passed login, tenant queue and inspection,
twelve KPI cards, tenant-aware no-send scenario shortcuts, negated timing
clarification, actual Gemini model/prompt provenance, explicit confirmation,
verified TMS reattempt, takeover silence, operator reply visibility, handback,
STOP, post-STOP silence and sign-out. A direct shipment read confirmed
opted_out and the original morning slot. The prior candidate's inspector
failure was fixed with selection/authentication/generation guards and did not
recur in this run. These checks establish simulator and sandbox behavior.

The full disposable PostgreSQL 16 suite passed 278 tests with no skips in
40.42 seconds and one Starlette/httpx deprecation warning. Full local Chrome
smoke passed, including deferred inspector races, hosted-style AWB selection,
RTO display, sign-out timer/filter cleanup and injected waiting-reconciliation
503 handling. The UI preserves input, gives recovery guidance and makes one
HTTP attempt, without retrying an uncertain write automatically. Fourteen
metrics/explainability tests passed again after evaluation-artifact refresh.
Ruff, JavaScript syntax and history secret scan passed (zero potential issues).

The clean-checkout 300-case replay at `047a352` passed 300/300 with zero errors.
The published summary records working_tree_dirty=false, local rules, simulated
TMS and fixture digests; image_digest remains null. This is deterministic
pipeline evidence, not live-model accuracy or native fluency acceptance.

Queue priority applies to loaded rows by workflow state rather than global
SLA order. Configured rescue cost excludes untracked costs and remains an
estimate. Real handset delivery, courier display, qualified bilingual review,
invoice-backed economics and independent hosted worker recovery remain
external acceptance gates. Browser microphone verification remains deferred.
Keep real messaging and destructive retention disabled pending owner approval.
Older entries below are historical checkpoints.

## Historical release acceptance — 27 December 2026

Runtime candidate `914901cf959ff047c8b999480969b45db5a6ab5e` was pushed to
GitHub main and deployed successfully as Render `dep-dco916om7kps7395j7ug`.
HTTPS readiness confirmed the exact SHA. First observed readiness took
13,219 ms and the next took 94 ms; this is not an idle cold-start measurement.

The live Chrome workflow passed login, queue, inspection, all twelve KPI
cards and revised labels, negated timing clarification, actual Gemini model
and prompt provenance, explicit confirmation, successful TMS reattempt,
takeover silence, operator reply visibility, handback, STOP opt-out, subsequent
silence and sign-out clearing. A direct TMS read confirmed opted_out and the
original morning slot. Authenticated metrics exposed a missing-cost reason.
These are simulator and sandbox checks, not handset or courier acceptance.

Disposable PostgreSQL 16 verification passed 277 tests with no skips and one
Starlette/httpx deprecation warning. The six metrics tests passed again after
stronger assertions. Ruff, JavaScript syntax and history secret scan passed.
A clean-checkout replay at `914901c` passed 300/300 with zero errors, using
local rules and simulated TMS. The checked-in summary preserves that source
revision and explicitly disclaims live-model accuracy and native fluency.

This evidence update changes documentation and evaluation artifacts only.
Real handset delivery, courier display, bilingual human review, invoice-backed
economics and independent hosted worker recovery remain external gates.
Older deployment and test entries below are historical checkpoints.

For current implementation, local verification, live sandbox verification, and remaining external acceptance status across all subsystems, use the **single canonical capability matrix** in [docs/ProductionReadiness.md](docs/ProductionReadiness.md#capability-matrix). For model governance, masking, evaluation limits, and rollback, see [docs/ModelCard.md](docs/ModelCard.md).

## Frontend UI/UX audit fixes & v2.2 polish — 27 December 2026

Implemented all recommendations from the headless Chromium `/ponytail-audit` (documented in [docs/UIUXDesign.md](docs/UIUXDesign.md)): UTC-aware `contact_due_at` (`backend/ops.py` + regression test), global `[hidden]` rule, live Queue/Inspector/KPI refresh after simulator turns, full sign-out reset, unclipped KPI labels/hints with 2-tier accenting, clean confirmation chat bubbles (no raw JSON in UI), single pre-auth primary CTA, accurate scroll-spy, humanized Explainability tokens + Guardrail Override diff rows + vertical trace rail, state-prioritized loaded Queue with relative SLA pills and reason tags, clickable **Ready to triage** empty guide, and sticky mobile pane tabs.

## Client-facing presentation tightening — 27 December 2026

- **Dashboard metrics & economics (`backend/metrics.py`, `frontend/`):** Renamed `Contacted` → `Opening generated`, `Median 1st contact` → `Median opening time` (`Simulator/queue only`), and `EVENT_LABELS.opening` → `Opening generated`; added dedicated `Receipt-confirmed contact` card (requiring provider `DELIVERED`/`READ` receipts) and `Est. ₹ / delivered rescue` card (displaying `unavailable` with explicit `delivered_rescue_cost_reason` when rates, sends, or observed `DELIVERED` outcomes are missing).
- **Documentation reconciliation:** Corrected unsupported claims in [docs/discovery.md](docs/discovery.md) (2,000 events vs. brands, unestablished baselines, ₹1.50–₹3.00 as internal assumption, Sunday rejection vs. auto-skip), reconciled [README.md](README.md) (native `backend/whatsapp.py`, migrations `001`–`012`, separate unit-economics denominators), linked [docs/TechnicalDecisions.md](docs/TechnicalDecisions.md) to the canonical matrix, added [docs/ModelCard.md](docs/ModelCard.md), linked the newer `fca0ab0` study prominently from [docs/memory-evaluation.md](docs/memory-evaluation.md), and expanded [docs/JudgeWalkthrough.md](docs/JudgeWalkthrough.md) with fresh synthetic AWBs and four distinct evidence layers.
- **Evaluation provenance & PG16 verification:** Upgraded `evals/run_eval.py` to record `revision_sha`, `environment`, `configuration`, `--suite`, and explicit local-rules warning without secrets (`latest_summary.json` generated from clean commit `8dcc286` with `working_tree_dirty: false`). Follow-up corrections fixed `ModelCard.md` single-call fallback order, separated configured estimates from invoice-backed actuals, added parameterized `delivered_rescue_cost_reason` tests, and passed **277 passed, 0 skipped** against disposable PostgreSQL 16. This was a pre-deployment checkpoint; subsequent releases and live evidence supersede it.

## Historical submission candidate at a6bc748

The candidate `a6bc748` is deployed and verified through HTTPS readiness.
The live browser smoke rejected negated timing, then passed Gemini proposal,
confirmation, TMS write-back, takeover silence, operator reply, handback,
STOP and sign-out. The deployed summary endpoint reports the labelled
300/300 local rules suite with its simulation warning. Readiness probes
measured 157 ms and 78 ms. These are observed requests, not an idle cold-start
measurement. The sandbox demonstration is submission-ready. Real handset,
courier display, bilingual review and production recovery remain external gates.

Scheduling negation and redacted operator retry fixes are implemented. The PostgreSQL suite passed 273 tests and local Chrome smoke passed. The
console summary is the full 300-case local rules replay, which passed 300/300.
Review-sheet input validation rejects incompatible or incomplete captures.
Deployment and final live checks are recorded in the newest acceptance entry.
All older entries below are historical checkpoints.

Earlier checkpoints below are historical. Use the newest release record and live health revision for current deployment status.
Render deployment `dep-dco6d7p5efls73egr7k0` is live at `308f120`.
HTTPS readiness returned that full SHA. First observed readiness took 5234 ms,
and the next request took 78 ms. These measurements do not establish an idle
cold-start bound.

The fresh Chrome workflow passed Gemini proposal provenance, confirmed TMS
reattempt, takeover silence, operator reply, handback, TMS opt-out and silence
after STOP. Login, queue, metrics and sign-out passed. Four language probes
used Gemini and matched English, Hinglish, Hindi and Tamil. The address
roundtrip used Gemini on three turns and reached confirmation. The eight-day
request remained collecting details. Injection used local safety.

Two initial probes failed on transient sandbox shipment-read 500s. The harness
now uses bounded read retries, and both checks passed on repeat. These are
simulator and sandbox observations. No real WhatsApp handset delivery or
courier display was established. Test and evidence changes are committed
separately from the application revision.

The follow-up audit fixes are implemented on the Sprint 5 branch. PostgreSQL
verification passed 268 tests with one dependency deprecation warning. Chrome
workflow smoke passed and the local replay verified 300/300 with zero errors.
The additional operator retry-after-handback check passed.

Queued automation is cancelled on takeover and checked again at dispatch.
Accepted operator submissions remain deduplicated after handback. Model schema
failures retain known token usage, provider output is stricter, and relative
date vocabulary has expanded. Message language is captured at enqueue and
provider failures expose sanitized diagnostics.

Evaluation reports now include all-case outcomes, and future synthetic runs
capture replies for blinded review. Historical files cannot supply missing
response text. Live provider and model evaluations were not repeated for these
changes. The Render demo still needs the new branch revision deployed before
its behavior can be claimed as externally verified.

Render now serves `fca0ab0` on `main`. The deployed Chrome walkthrough
passed on an unused demo shipment. The five-action disposable TMS smoke
passed with one event each. The live paired study matched 26 scheduling
and 10 action cases after exclusions. See [acceptance evidence](docs/Sprint5Acceptance.md)
for costs, latency and limitations, and [the judge walkthrough](docs/JudgeWalkthrough.md)
for the demo script. Real handset delivery, courier display, hosted worker
recovery and human bilingual review remain pending.

The follow-up audit verified the twelve reported controls against the Sprint 5
branch. Retention now also finds linked payloads when a conversation has no
remaining transcript. Uncertain TMS writes with matching state and no matching
operation evidence move to review without another POST, including on restart.
The console rejects responses from earlier sessions and retains the original
operator submission until the outcome is known. The full disposable PostgreSQL
suite passed 262 tests with one dependency warning. Chrome smoke and JavaScript
syntax checks passed. Real provider billing and handset delivery remain pending.

Audit hardening adds proposal confirmation codes, recipient snapshots, strict reconciliation evidence, retention fixes and sign-out cleanup. Local PostgreSQL tests passed 256 cases. Browser, container, split-service and restore smokes passed. The 300-case local rules replay passed. Live provider templates, courier visibility and bilingual acceptance remain unverified.

The cryptography upgrade to 50.0.2 passed 249 PostgreSQL tests, browser smoke and all three container smokes. The runtime OSV audit reports no known vulnerabilities. CI now repeats the dependency audit.

The current PostgreSQL suite passed 249 tests. Docker build, persistence, restore and split web/worker production-mode smoke checks passed locally. The split smoke is now in CI. Hosted staging and real provider acceptance remain pending.

Native WhatsApp startup validation now supports the Meta-only signing configuration. The latest local suite passed 243 tests with six PostgreSQL skips, and the local rules replay verified 300/300. Staging provisioning and external acceptance remain pending. See [Sprint 5 evidence](docs/Sprint5Acceptance.md).

## Sprint 5 integration

Native WhatsApp verification, routing review, immediate STOP suppression and operational signals are implemented. The local PostgreSQL suite passed 238 tests with no skips, and browser, container and hosted-persistence smokes passed. The 300-case local replay passed with zero errors. Hosted Gemini checks passed four language selections and the address and date cases. Injection was safely intercepted locally; the audit harness originally required Gemini even for that case and was corrected. Results concern the existing demo revision.

See [the acceptance guide](docs/Sprint5Acceptance.md) for setup, incident response and remaining handset, courier, staging restore, bilingual and security approval gates. No production configuration was changed.

The disposable live TMS smoke passed all five write types with one timeline event each, including an injected lost acknowledgment.

The bounded hosted paired follow-up matched 9 of 12 cases across four languages. Both arms had zero unsupported fact/proposal flags and three missed proposals. Three pairs were excluded. See [Sprint 5 acceptance](docs/Sprint5Acceptance.md) for limitations and result files.

Address recovery now has eight additional regression cases across four languages. The final PostgreSQL suite passed 246 tests and the local 300-case replay passed. The hosted demo has not received this fix.

The local PostgreSQL restore drill passed deletion and suppression replay with an unresolved operation preserved. Two process-crash tests passed for TMS write reconciliation and unknown-send suppression. The drill uses synthetic data and does not establish staging recovery objectives.

## Sprint 1–4 release audit

The local suite passed 235 tests with PostgreSQL enabled and one dependency deprecation warning. The browser smoke passed, including delayed search responses. The 300-case local evaluation passed 300/300 with 300 safety checks and 279/279 template script matches. Serviceability is simulated with a separately maintained scenario fixture; these results do not validate live TMS or model quality.

The local Docker image built successfully. Web readiness and worker startup passed. After terminating the disposable worker with an expired synthetic send lease, the restarted worker marked the send `UNKNOWN_NEEDS_REVIEW`. Disposable containers and the audit image were removed. Supply `RELEASE_IMAGE_DIGEST` in release evaluation for deployed-image provenance.

Production acceptance remains pending for real provider delivery and STOP behavior, courier-visible updates, live-model bilingual review and staging recovery/restore evidence. Preserve the current uncommitted changes when preparing a release.

## Controlled memory evaluation

The paired synthetic evaluation on revision `e7584f5` produced eight matched Gemini cases. On the second turn, where memory was present only in the treatment, the control had one unsupported structured-output flag and the treatment had none. Neither arm produced an unsupported proposal, and each missed the same Tamil proposal. The flag may include an empty masked address field. The small sample does not establish an accuracy improvement. See [memory evaluation](docs/memory-evaluation.md) for methods, exclusions and earlier results.

The masking sanitizer was corrected to preserve combining marks in allowlisted Hindi and Tamil words. A separate live Tamil follow-up on revision `b17dc09` produced the expected proposal in both memory conditions. This single follow-up is not a broad language-quality evaluation.

## Frontend UI/UX polish pass (v2.1) — 26 December 2026

A visual + `/ponytail-audit` pass was implemented across [frontend/index.html](frontend/index.html), [frontend/style.css](frontend/style.css), and [frontend/app.js](frontend/app.js), and documented in [docs/UIUXDesign.md](docs/UIUXDesign.md):

- **Above-the-fold triage:** Promoted the 3-column Queue / Inspector / Simulator workspace above `Pilot outcomes` (`workspaceTop` `1256px → 257px` on `1440×900` with Eval expanded), collapsed the login form after sign-in (`Signed in as <user>` + `Sign out` + secondary `Load queue`), moved `#queue-state` into the Queue pane header, and made side panes sticky on desktop (`>= 1201px`).
- **Explainability & Eval clarity:** Fixed `write_discrepancy` showing a green dot (now red dot + soft rose card; `guardrail_override` amber), humanized timeline event titles, formatted `expected`/`observed` slots with `fmtSlot()`, linked selected Queue rows to the Simulator (`Load in simulator` / `Active in simulator`), fixed `1 event` pluralization, and turned **AI evaluation breakdown & guardrails** into grouped summary badges + inline CSS progress bars inside `.table-wrap`.
- **Navigation, typography & mobile:** Added `IntersectionObserver` scroll-spy for `.seg-nav`, eliminated all sub-`11px` leaf text (`122 → 0`) and sub-`30px` chip buttons (`8 → 0`), and fixed mobile overflow at both `390px` (`424 → 390`) and `320px` (`408 → 320`).
- **Also pending commit in working tree:** Ruff dev setup + `.github/workflows/ci.yml` parallel 3-job hardening + `Dockerfile` shipping `evals/results/latest_summary.json` + `scripts/check_secrets.py` allowlisting `evals/ood_synthetic.jsonl` filename (while still scanning its contents for secrets).

## Frontend UI/UX overhaul & real-user QA — 25 December 2026

A full operational paper-technical UI/UX overhaul was planned in [docs/UIUXDesign.md](docs/UIUXDesign.md), implemented across [frontend/index.html](frontend/index.html), [frontend/style.css](frontend/style.css), and [frontend/app.js](frontend/app.js), visually inspected across desktop (`1440px`), tablet (`900px`), and mobile (`390px`/`320px`), and pushed in commits `5b8a52f` (explainability API, PII masking hardening, multilingual edge cases) and `2569135` (Ops console overhaul).

### Bugs & QoL issues caught during real-user/client QA and rectified

| Area | Issue found in live Playwright QA | Fix applied |
| --- | --- | --- |
| Pre-login actions | Clicking `Sync NDRs` or `Start chat` before signing in sent an empty `Authorization` header (triggering FastAPI `401` / browser Basic Auth prompt behavior). | Added `requireAuth()` guard showing `"Sign in with Demo username and password first."` before any fetch. |
| Error transparency | Non-OK responses showed bare `"Request failed: 409"` / `"422"` / `"403"`. | Added `formatHttpError()` to append FastAPI's JSON `detail` string while keeping the status code. |
| Stale state after mutations | `Sync NDRs` required manual `Load queue`, `#queue-state` change did not reload, and `Take over`, `Hand back`, and `Verify corrected TMS state` left stale badges in the inspector. | Added `refreshWorkspace()` and `refreshAndReselect()` to sync queue, KPIs, outbox, suggestions, and the active inspector (preserving expanded explanations). |
| Silent simulator buttons | `Send`, `Check for operator replies`, and `Refresh outbox status` silently returned when no chat was active. | Added warning feedback (`"Start a chat with a sandbox AWB first."`). |
| Keyboard & form ergonomics | `Operator reply` was not in a `<form>`, so pressing `Enter` did nothing and blank replies hit the server. | Wrapped in `<form class="reply-row">` with `type="submit"` and local blank-input guard. |
| Accessibility | `Operator reply` input and all 10 brand-policy tone `<select>` elements lacked explicit labels. | Added `aria-label="Operator reply"` and `aria-label="Tone for <brand>"`. |
| Navigation affordance | Clicking `Outbox` or `Policies` in the segmented top nav scrolled to a collapsed `<details>` header. | Auto-open the target section's `details.section-details` on nav click. |
| Mobile overflow & spacing | Visual inspection caught a `49px` mobile overflow from `.footer-inner .mono-label { white-space: nowrap }` and cramped spacing between `Outbox status`/`Brand policy` titles and badges. | Allowed footer label wrapping, added `min-width: 0` / `minmax(0, 1fr)` grid constraints, grouped summary title+badge cleanly, and formatted discrepancy slots as `date · slot`. |
| Invalid pincode feedback | Customer input `"Update address: ..., pincode: 123"` silently dropped `"123"` in `backend/rules.py` and replied with the generic clarify message. | Captured explicitly labeled invalid pincodes (`1–4` or `8+` digits) in `classify()` so `eval_api.py` records `invalid_format`, keeps the draft, and replies with `pincode_invalid`. Added regression test in `tests/test_multilingual_edge_cases.py`. |

### Verification evidence

- `node --check frontend/app.js` → passed.
- `uv run python -m scripts.check_secrets` → `0 potential issues`.
- `uv run pytest -q` → `136 passed, 1 skipped` (PostgreSQL test skipped locally because `TEST_POSTGRES_URL` is unset).
- `uv run --group browser python -m browser_tests.smoke` → `Local browser console smoke passed.` (zero JS errors).
- Live Playwright real-user matrix verified: pre-login guards, silent-click guards, nav auto-open, `403` detail, auto-refresh on `Sync NDRs` & `#queue-state`, invalid AWB `502` handling, Hinglish (`kal subah` / `haan ji`), Hindi (`कल सुबह` / `जी हाँ`), Tamil (`நாளை காலை` / `ஆம், சரி`), bad pincode draft preservation (`"That pincode is invalid or unserviceable..."`), `DEMO0001` fake-attempt claim warning (`Unverified rider claim`), `Take over` / `Hand back` badge refresh, `422` unsupported promise detail, `Enter` submit & blank guard on operator reply, `DEMO0006` wrong-slot discrepancy (`409 — TMS still differs` → repair → `Correction verified: RESOLVED` with `correction_verified` preserved), `View`/`Forget memory`, `Reveal transcript`, brand-policy persistence, 0 unlabeled inputs, 0 duplicate IDs, 0 JS errors, and `0px` horizontal overflow at `1440px`, `1024px`, `768px`, `390px`, and `320px`.

### Remaining frontend/deployment checks

- Confirm the Render free-tier web service redeploys cleanly from the latest pushed commit and test cold-start wake-hint UX against the live URL.
- Run `browser_tests/public_voice.py` against the live console when verifying hosted speech synthesis.
- Real microphone capture and audible speaker output remain deferred pending user consent.
- CI PostgreSQL integration test (`TEST_POSTGRES_URL`) runs in GitHub Actions.

## Conversation memory

The demo stores data-minimized conversation snapshots in the configured application database. The default retention is seven days and can be changed with `MEMORY_RETENTION_DAYS`. Authenticated tenant-scoped Ops endpoints can inspect the latest snapshot or delete a conversation's ledger entries. Cleanup excludes expired facts from reads immediately and removes rows at startup, during active hourly cleanup, and on later writes for that conversation. Existing transcripts, encrypted drafts, outbox records and backups have separate retention requirements. See [conversation memory](docs/conversation-memory.md).

On deployed revision `2aabd24`, a synthetic address conversation created a ledger entry without its sample address, pincode or AWB in the returned facts. The authenticated delete endpoint removed it. A separate three-turn synthetic check used Gemini for all turns, included memory context in each masked prompt and excluded the sample address, landmark and pincode from those prompts. Its three ledger entries were then deleted. These checks establish behavior for the synthetic examples only. No controlled memory-on versus memory-off accuracy evaluation has been completed.

## Model audit follow-up

The deployed revision `fb61a81` passed the synthetic Gemini address round-trip, out-of-window date and instruction-injection checks. The address case used Gemini on all three turns and reached confirmation with the expected synthetic fields. A previous run exposed a pincode placeholder rejected by the extraction length limit. The fix permits bounded privacy placeholders while retaining downstream pincode validation and unknown-token rejection.

In two later four-language checks, each language used Gemini successfully in at least one run, though neither run used Gemini for every case. Other turns fell back to local rules. The TMS sandbox returned intermittent HTTP 500 responses during test setup and checks succeeded after retry. Groq was covered with mocked HTTP requests only because no Groq credentials were available locally. These synthetic checks do not establish model reliability across real conversations.

The model request now separates instructions from masked customer input, supplies a compact Groq contract, and returns structured classification and entities without a generated reply. Gemini and Groq request formats are covered by mocked HTTP tests. Invalid model output no longer causes a provider-wide cooldown. Unknown privacy tokens are rejected, missing-city address drafts are retained, and fake-attempt turns include usage in metrics. Local and public live-model checks include synthetic address, out-of-window date and instruction-injection cases.

The first hosted audit on revision `ca6f125` found Gemini proposed a three-day offset for “in eight days”. Deterministic grounding against the unmasked customer text now rejects an unmatched offset. The injection case passed. The address case fell back to local rules for its last turn and therefore did not establish an all-Gemini pass.

## Latest audit follow-up

The Ops API supports an `offset` query parameter for queue records after the first 200. Sync and outcome refresh display their progress in the console. Rejected pincodes retain address drafts and prompt for a replacement. Reminder tasks are cancelled on STOP and successful writes. A fresh Render Blueprint requests a Gemini key and supplies a model default. The public deployment must be checked separately after the updated revision is deployed.

## Public validation update — 25 December 2026

The [public console and walkthrough](https://dellivery-ndr-rescue-6lww.onrender.com/) and readiness endpoint responded successfully. The public disposable-tenant smoke verified a scheduled reattempt in TMS, no duplicate write after repeated confirmation, an opt-out and suppression after STOP. The smoke creates a fresh sandbox tenant and does not expose its key.

Render configuration was updated through the connected MCP for Gemini, the sandbox eval gate and the previously missing encryption key. Public eval initially returned 404 and then 503 before the updated deployment became live. Keep the encryption key stable once records exist. The hosted demo accepts anonymous eval requests and must remain isolated from production.

The paced local Gemini validation passed five synthetic cases, including English, Hinglish, Hindi and Tamil. The four-case live model cost sample scheduled four reattempts using a local TMS and estimated ₹0.02273 in model tokens per scheduled reattempt. The estimate uses the rate assumptions in README and excludes messaging, hosting and voice.

The approved initial setup provisioned free Render PostgreSQL and configured a disposable demo tenant and Ops login. The authenticated public smoke passed login, inspector, Gemini proposal, confirmed TMS write, STOP suppression and the recovery endpoint. The deployed inspector also returned Gemini and the expected language for English, Hinglish, Hindi and Tamil. Hosted synthetic turn estimates ranged from ₹0.02190 to ₹0.02314 at the documented token rates.

The first readiness request after a 16-minute probe delay took 328 ms and the next took 94 ms. Deployments occurred during that interval. A later measurement on revision `7ade747` waited 20 minutes after deployment without app requests. The first readiness response took 28,375 ms and the next took 109 ms. This is consistent with a free-instance wake-up. Platform spin-down was not independently observed.

The demo login and TMS key are in the ignored local `.env.ops.local` file. Render free PostgreSQL expires after 30 days. Native Chrome speech synthesis emitted start and end events on the public console in a headless test. Physical speaker output was not verified. Microphone testing was skipped at the user's request. The recovery endpoint was reachable; the public check did not inject a lost acknowledgment into the hosted service. Local reconciliation tests cover that fault.

A database credential appeared in a tool result during setup. With approval, a replacement was created and configured on Render. The database showed one connection for the replacement and zero for the old credential. The old credential was revoked. Readiness and authenticated Ops reads passed afterward, with five conversations retained across deployment. Keep connection strings and all demo credentials out of Git.

## Current follow-up

- Real microphone recognition and audible speaker output remain unverified. Microphone testing was deferred by the user. Obtain fresh consent before testing it.
- Validate the walkthrough with Ritu and measure delivered-rescue costs using actual delivery outcomes and spend.
- Production messaging, distributed coordination, retention controls and a security review remain outside the public demo.
- The final documented deployment `adbbb29` returned ready and authenticated Ops reads after the documentation push.

## Historical notes

The public service at https://dellivery-ndr-rescue-6lww.onrender.com/ returned 404 at the root on revision `ecf5197`, while `/ui/` and `/health/ready` returned 200. The root redirect fix was pushed in `db06228`. The deployed revision `ff54b50` returned 200 after redirecting the root to `/ui/`, and readiness returned 200.

## Public deployment access check

Run `uv run python -m evals.live_models --provider gemini --execute-live` or select `groq` after securely configuring the corresponding API key. The command sends five synthetic requests and exits unsuccessfully if the provider or expected classifications fail. The local missing-key check returned the expected error.

The current workspace has Docker and the existing Render Blueprint. No Render, Koyeb, Neon, PostgreSQL, Gemini or Groq credentials were found in process or Windows user and machine environment variables. No repository `.env` exists. Hosting CLIs are unavailable.

To proceed, configure an authorized Render account with access to the private repository, a managed PostgreSQL URL, a disposable TMS key and model provider keys in the hosting secret store. Local model validation can use securely configured provider environment variables. After deployment, run the host probe and a synthetic model slice, then record the public URL, revision, latency and measured results here. Keep credentials out of Git and chat.

## State on 24 December 2026

The repository contains a working FastAPI conversation API, TMS adapter, encrypted outbox, recovery, local language rules, optional model adapters, Ops console, simulator, policy editor, reminders and browser voice input. Read [ARCHITECTURE.md](ARCHITECTURE.md) for the actual boundaries and [AIdecisions.md](AIdecisions.md) for decisions.

The sibling pilot pack remains read-only. Keep raw fixtures, credentials and database files out of Git. Work only in this repository. The user requested a five-hour maximum and asked to avoid weekly usage. Account usage controls are managed by the host.

The work window began at 17:23:51 UTC on 24 December 2026 and ends at 22:23:51 UTC. The GitHub repository is private. Hosting access and authorization to change repository visibility were requested from the user and remain pending. Do not change visibility or incur hosting charges without authorization.

The folder rename to `dellivery-ndr-rescue` was blocked by Windows access denial. Close the application holding the folder before renaming it. Git history and remote remain intact at the current path.

## Evidence

- `uv run pytest -q` passed 81 tests on Windows with Python 3.11. One PostgreSQL integration test was skipped locally and passed in GitHub CI on earlier revisions. The fault matrix covers all five writes with timeout and HTTP 500 before and after landing.
- The local browser smoke also passed the authenticated transcript reveal and hide workflow. Full messages are encrypted in the database and reveal access is audited. Production retention and deletion controls remain open.
- `node --check frontend/app.js` passed.
- A local Docker build and synthetic container smoke passed for readiness, UI, Ops and a confirmed write. CI now repeats the image smoke.
- A local hosted-mode smoke passed with disposable PostgreSQL, including application restart and persisted conversation/outbox state. CI is configured to repeat it.
- The latest five-case live sandbox smoke passed one case per mutation with a single timeline event. Chrome and Edge local browser smokes passed using synthetic speech.
- A full-history pattern scan found no potential secret matches beyond the allowed disposable CI database URL. Review history manually before any visibility change.
- The external 300-case replay passed 300 action/detail and limited safety/template checks using local rules and a fixed IST Monday. It tested 21 silence handoffs. The language hint matched 279 of 279 final replies after tuning Hinglish detection on the pilot corpus. This run used no model credentials and gives no evidence of live model quality or real delivery success.
- On revision `3e84118`, the opt-in live integration suite passed 20 of 20 scenarios on a new disposable TMS tenant. All five write types landed once. The first reattempt used an injected lost acknowledgment after the real POST. Pagination and invalid-pincode handling were exercised.
- The local headless Edge smoke passed login, sync, chat confirmation, STOP, inspector, wrong-slot correction, policy editing, takeover, handback and simulated speech eligibility. Microphone capture and speech synthesis were not verified. No public deployment or cold-start measurement has been verified.
- The Ops metrics now support on-demand delivery status refresh and estimated cost reporting. Delivery outcomes and configured prices are required for a delivered-rescue cost.
- The updated five-case live smoke passed one case per write type after the preflight and STOP changes. The full 20-case run also passed before those final changes. A local wrong-slot fault, human review and verified synthetic correction are covered by the demo workflow test.

## Run

GitHub Verify passed on commits `3e84118` and `3712e6f`, including PostgreSQL, Chrome, Docker and hosted restart smoke. The local 300-case deterministic replay also passed its limited checks after the encrypted transcript change. The final live integration evidence is recorded above.

Follow [README.md](README.md) for local synthetic setup, environment variables, demo login and commands. For a hosted instance, use PostgreSQL, HTTPS, one worker and a disposable TMS tenant. Enable the anonymous eval hooks only on the intended sandbox deployment.

## Historical remaining work as of 24 December

1. Configure real Gemini and Groq credentials and verify model availability, multilingual quality, quotas, pricing and data terms. Run a fresh model-assisted slice before a full corpus run.
2. Deploy using [render.yaml](render.yaml) and the [deployment guide](docs/Deployment.md) when an authorized hosting account and managed PostgreSQL URL are configured. Measure cold/warm latency, verify public eval routes and Ops login in a fresh browser, and record the URL and revision in the README.
3. Verify browser voice with explicit microphone consent. Speech recognition availability is browser dependent.
4. Add a real messaging channel and delivery receipts for production outreach. Current reminders and operator replies are simulator events.
5. Before multi-instance or production use, add distributed locks, shared quota coordination, leased outbox claims, versioned migrations, retention controls and a production security review.
6. Validate the walkthrough with Ritu and record delivered-rescue costs from actual delivery and spend data.

## Recovery

Use the authenticated Ops recovery button for pending operations. Recovery reads shipment state before any retry and retains the original key and attempt budget. Review dead letters and the remote timeline manually. Never replay a write with a new key just to clear an error. Preserve the encryption key for existing records.

## Audit follow-up

The audit fixes cover language hints before masking, write completion recovery, canonical operation keys, address draft retention, Ops locking and ordering, reminder deduplication and public smoke selection. Supporting architecture and deployment documents now link to the implemented design. See the test results in the latest commit for verification.

## Multilingual memory evaluation

The [expanded study](docs/memory-evaluation.md) matched 61 of 64 synthetic pairs on revision 2c65ad7d. Both arms had zero second-turn structured date/slot flags and one unsupported proposal. The follow-up guard is covered by local regression tests. Verify the deployed guard with the synthetic Hindi refund scenario after the new revision is ready. Split-address completion and provider schema failures remain areas for investigation.

The deployed refund guard on revision f032dbcb passed the targeted multilingual smoke. The initial Hindi pair fell back after a schema error, and a Gemini-only Hindi follow-up produced no unsupported proposal. These checks cover the guard only. The 61-pair ledger comparison remains the pre-fix study.

## Customer workflow validation

The [workflow review](docs/CustomerWorkflowValidation.md) records 181 passing tests, one skipped test, JavaScript syntax validation and the isolated Edge walkthrough. Live model quality and real microphone capture remain untested in this review.

## Policy and reminder follow-up

The [workflow validation](docs/CustomerWorkflowValidation.md) records the policy, timer and queue fixes. Local verification passed 187 tests with one skipped, JavaScript syntax validation and the isolated Edge walkthrough. The earlier memory study and its results remain unchanged.

## Production readiness planning

Phase 0 baseline and threat model are documented in [ProductionReadiness.md](docs/ProductionReadiness.md). The [implementation prompt](docs/ProductionImplementationPrompt.md) contains phase gates and test requirements. Baseline tests passed 187 with one skipped; production integrations and approvals remain open.

## Production foundation build & verification — 26 December 2026

Implemented Phases 1–4 plus Phase 5 telemetry/runbooks and completed a `/ponytail-audit` pass with targeted fixes:

- Commits on `main`: `c793278` (Phase 1: migrations, MultiFernet, redacted logging, RBAC), `ce7248f` (Phase 2: PG leases, fencing tokens, CAS, shared rate limiter), `24e833b` (Phase 3: messaging adapters, signed webhooks, outbound queue, receipts), `f76f2bd` (Phase 4: data inventory, legal holds, retention, deletion audit, key rotation, tenant-scoped worker health).
- Verification: `TEST_POSTGRES_URL=... uv run pytest -q` passed **203 tests, 0 skipped** against real PostgreSQL 16; `node --check frontend/app.js` passed; `uv run python -m scripts.check_secrets --history` reported **0 potential issues**.
- Open external gates: Live BSP/WABA adapter, staging DR drill, independent security review, production identity/retention sign-off, and canary approval remain pending. All outbound flags default to `false`.

## Runtime integration follow-up — 26 December 2026

Wired all previously unused coordination, messaging, tenant-credential, and retention primitives into the live runtime:

- **Distributed correctness (`005_runtime_integration`):** Production startup now requires `COORDINATOR_MODE=database` and `REQUIRE_POSTGRES=true`; `lock_shipment_xact()` serializes `(tenant_id, awb)` transitions in `eval_api.py` and atomic recovery; `conversations.version` increments on every turn/proposal/confirmation/STOP/fake-claim and stale `expected_version` confirmations return `409`; `recover_one_fenced()` updates `tms_outbox` and `conversations` in a single atomic fenced transaction (`complete_outbox_and_update_conversation`).
- **Operation-bound timeline verification:** `tms_outbox.pre_timeline_count` captured pre-write so `effect_landed()` only corroborates new timeline entries (or entries matching `idempotency_key`/`operation_key`).
- **Tenant credentials & sync leases:** Added `backend/tenants.py` (`tenant_credentials` encrypted store, demo fallback restricted to `AUTH_MODE=demo`) and `PUT`/`GET` admin endpoints; wired `claim_sync_checkpoint`/`release_sync_checkpoint` into `ops.sync_ndrs()`.
- **End-to-end local messaging & scheduled retention:** Encrypted inbound webhook payloads, enforced `ChannelBinding` sender-to-conversation checks, added idempotent `process_pending_inbound()`, `dispatch_outbound_batch()`, and gated background loops for outbound messaging (`OUTBOUND_MESSAGING_ENABLED=false`) and retention (`RETENTION_ENABLED=false`).
- **Verification:** `TEST_POSTGRES_URL=... uv run pytest -q` → **218 passed, 0 skipped, 1 Starlette deprecation warning** in 21.43s against real PostgreSQL 16; `node --check frontend/app.js` passed; `uv run python -m scripts.check_secrets --history` → **0 potential issues**.



## Documentation consistency check

Core architecture, data flow, security, deployment, testing, memory and decision
documents now link to the production readiness assessment and phased prompt.
The original five-day plan remains historical. Production gates remain open.
# Sprint 1 implementation checkpoint

Added administrator contact provisioning with consent reference, bound opening enqueue, operator reply enqueue and opening receipt counts. The local suite passed 220 tests with three PostgreSQL tests skipped. Live BSP delivery, handset verification, production identity and full cohort metrics remain open. Use the local fake for synthetic validation until a provider adapter is integrated.

# Sprint 2 checkpoint

Added recipient suppression, queued-send cancellation, provisioning and dispatch checks, and manual courier observation recording. Synthetic opening, takeover, reply, metrics and cross-shipment suppression checks passed. Full local suite recorded 221 passed and three PostgreSQL skips before the final queue cancellation change. Multilingual and reconciliation tests passed. Live provider, courier surface and bilingual client acceptance remain pending.

# Sprint 3 checkpoint

Server-side queue filters and tenant-wide facets are available. Queue cards show contact deadlines and recorded owners. Evaluation reports now include the fixture digest and reference clock.

Local verification recorded 222 passing tests and three PostgreSQL skips. The 300-case rules evaluation verified 289 cases with 300 safety passes. The strict gate failed on 11 address actions. Browser smoke failed during Chromium launch in the local environment. Run browser and PostgreSQL gates in CI before release.

# Sprint 4 checkpoint

Added split web and worker roles, durable recovery sweeps, a staging compose configuration, pilot tenant restrictions and production outbound startup protection. Documented staging and recovery procedures in Deployment.md.

Synthetic workflow tests cover opening acceptance and delivery receipts, operator takeover and reply, suppression and observed rescue metrics. Local Docker access was denied, so multi-container restart, restore and scaling exercises remain pending. PostgreSQL and live provider acceptance also remain pending.

# Audit fixes checkpoint

Added multi-shipment recipient associations, operator submission deduplication, normalized Indian phone suppression, a fenced send reservation, WhatsApp Cloud API transport, and COD cohort imports with receipt-based contact metrics. Migrations 009–011 backfill associations and suppression keys.

The local suite passed 228 tests with three PostgreSQL skips before the final additional cohort test. The 300-case local evaluation passed after correcting simulated pincode serviceability for rejection scenarios. This change improves the test environment's fidelity. Live model accuracy remains unverified. A signed provider webhook gateway, approved templates and real handset testing are required for the pilot.

