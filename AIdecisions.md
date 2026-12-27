# AI decisions

## In-depth customer and client audit

Reproduced six console failures on the prior source using controlled delayed
responses: duplicate customer sends and starts, stale chat and operator-poll
responses crossing shipment boundaries, AWB label drift and lost operator
drafts. Simulator requests now use conversation/authentication/generation
snapshots with in-flight guards. Operator drafts remain in memory per thread,
preserve focus/caret on refresh, survive late acknowledgments of earlier text,
and are cleared on sign-out. Server write idempotency remains independent.

Seven deterministic browser checks cover these boundaries and acknowledgment
handling. They run locally and against deployed application assets with stubbed
responses, without extra model/TMS writes. A separate opt-in real-browser
journey suite exercises four languages, address recovery, prepaid, return,
confirmation, STOP, privacy, injection and responsive layouts on synthetic data.

The baseline live suite passed six of seven journeys. Tamil cancellation was
masked into private placeholders, so Gemini requested clarification instead of
proposing return. Added only common native delivery/cancellation words to the
allowlist; a regression proves private native names and phone digits remain
masked. No new model chains or deterministic authorization shortcuts were added.
Removed a duplicate takeover cancellation SQL statement. See the customer
workflow validation note and sanitized results for rollout evidence.

Source 3882248 passed all seven live journeys (22 turns, 13 Gemini calls,
zero browser errors), the full operator/TMS/STOP smoke and seven deployed
interaction checks. Client outcome refresh read 23 shipments without errors
and displayed the observed return and missing-cost basis honestly. PostgreSQL
passed 279 tests without skips; the clean local replay passed 300/300.

## Submission package and revision labels

Added SUBMISSION.md with public links, exact tested source and audited deployed
revision, scoped test results, limitations and a short walkthrough. The tested
application source is 047a352; a79448c adds only documentation/evaluation evidence
and passed a repeat live workflow. The submission package commit is separate.
Documentation-only auto-deployments may advance readiness SHA without changing
the application. Preserve the original test provenance rather than relabel it.
Credentials remain outside Git and belong in the private submission channel.

## Concurrent frontend integration review

Reviewed commit `643ad9f` with the inspector race guard from `f3d2652`.
RTO formatting matches the actual confirmed-return reason. Sign-out clears
search text, state and claim filters and cancels the pending search timer.
The simulator's 503 recovery guidance now matches both pending and waiting
reconciliation responses, preserving input and avoiding any automatic resend.
Browser regressions verify the actual waiting response, a single HTTP attempt,
retained input, RTO text and sign-out cleanup in the full workflow.

Integrated runtime `047a352` passed the complete live Gemini/TMS/operator/STOP
workflow on Render. The full PostgreSQL suite passed 278 tests without skips,
and the clean deterministic replay passed 300/300. The first failing candidate
is retained as historical evidence; only the successful integrated candidate
is the current acceptance basis. See handover.md for external limitations.

## Final client-facing release fixes

Use existing tenant-scoped queue data for scenario shortcuts rather than
hardcoded local mock AWBs. No new provisioning API or automatic send is added.
Restrict selection to unsuppressed initial states, and guide the operator when
no suitable loaded row exists. Keep state-based loaded-page queue ordering and
document its scope instead of adding a global scheduling system for the demo.

The full PostgreSQL 16 suite passed 278 tests without skips, and the local
Chrome workflow passed including shortcut boundary checks. Cost terminology,
revision-specific test evidence and historical release status are reconciled.
Live deployment evidence is maintained in handover.md.

The first final-candidate live run exposed stale inspector reselection after
simulator refreshes. Reselection now checks authentication epoch, refresh
generation and the current selected conversation before rendering or clearing
the inspector. Browser regressions defer completion while selection or refresh
generation changes. This preserves operator control during concurrent updates.

## Client-facing metrics release validation

Keep provider selection bounded to one HTTP call per customer turn. Provider
failures use local rules on that turn; a later turn may select Groq while Gemini
is cooling down. Cost-per-delivered-rescue remains a configured estimate until
reconciled against invoices. Four parameterized tests isolate missing chat and
fixed rates, unpriced model usage and unknown send status, asserting that an
observed delivery cannot make an incomplete cost calculation available.

The disposable PostgreSQL 16 suite passed 277 tests with no skips and one
dependency deprecation warning. The six metrics tests passed again after
strengthening assertions. Live acceptance also checks the twelve KPI cards
and the revised labels. Deployment results are recorded in handover.md.

Render `914901c` passed the full live Chrome workflow with actual Gemini
provenance, verified TMS reattempt and opt-out, operator takeover/reply,
handback and post-STOP silence. The new KPI labels and cost-reason API were
verified on the deployed application. The clean-checkout 300-case summary
was regenerated at this revision; model and provider acceptance remain
separate from deterministic replay evidence.

## Submission audit closure

The deployed candidate `a6bc748` passed the strengthened browser smoke
and the evaluation-summary contract check. The live test uses disposable
sandbox shipments and requires actual Gemini extraction for a valid proposal.

Negated scheduling expressions require clarification and clear pending timing.
The guard is applied after model extraction so a proposed rejected slot cannot
pass deterministic grounding. The customer must restate the complete timing.
Retained operator submission identifiers return a redacted acknowledgment when
their encrypted payload has been deleted, without decrypting or resending it.

The console now ships the full 300-case local rules summary with an explicit
suite label and simulation warning. Historical live model studies retain their
own revisions. Review exports reject incompatible suites, dates and missing
reply captures. Historical checkpoints are labelled separately from current
release evidence.

## Render validation of 308f120

Deployed the audit fixes through the existing tracked main branch. The live
browser smoke now requires Gemini provenance, verifies takeover silence,
checks operator reply visibility and reads TMS state after STOP. Sandbox read
500s exposed missing retries in the test harness. Reused bounded read retries
in the browser and shared shipment selector. Write requests remain unchanged.

## Follow-up audit implementation

Takeover cancels queued automated messages and dispatch rechecks takeover at
reservation. Sends already reserved retain the documented in-flight boundary.
Operator retries resolve existing submissions before requiring a fresh takeover.
New submissions rejected for missing takeover return a definitive validation
error so the console can release the pending identifier.

Model responses reject extra fields and provider-supplied usage. Trusted usage
is captured before schema validation and retained on local fallback. Relative
date parsing now recognizes two- and three-day phrases in Hinglish, Hindi and
Tamil while preserving deterministic grounding.

Outbound payloads snapshot language. WhatsApp revalidates current language
policy and exposes safe provider error codes. The console shows failure and
retry details. Integration runs exit unsuccessfully when any case fails.

Evaluation summaries include every arm by language alongside matched pairs.
New synthetic runs capture replies for bilingual review. Generate a worksheet
with `python -m evals.review_sheet --date YYYY-MM-DD --output REVIEW.csv
--results RESULTS.json --mapping-output MAPPING.json`. Keep the mapping separate
from reviewers. Historical result files lack captured replies and remain
unchanged. These changes do not establish a memory benefit or linguistic quality.

The release study uses matched model and prompt versions and excludes
fallback or locally intercepted turns from paired model scoring. The
observed scheduling difference is small and does not establish a memory
benefit. Keep deterministic policy authoritative and collect human
language review before claiming fluency.

When an uncertain TMS write has matching state but lacks operation evidence,
send it for review without retrying. Retention checks linked payloads even
when transcript fields are already clean. Browser responses are scoped to
the current sign-in session.

The client-readiness audit led to proposal-specific confirmation codes for live inbound messages, recipient snapshots, strict uncertain-write evidence and template-body checks. Retention now advances past clean records and reports retained data. Receipt and UI states distinguish queued, accepted, delivered and read.

The OSV runtime dependency audit reported advisories for cryptography 48.0.1. The lockfile now pins 50.0.2 and CI audits the frozen runtime dependencies. The application uses Fernet for encryption. The audit reported no known advisories after the upgrade.

## Sprint 5 integration

Added native signed WhatsApp webhook handling and a tenant-scoped routing review. STOP suppresses at ingress; uncertain provider sends remain reviewable because provider acceptance cannot be reliably deduplicated. A bounded retry handles explicit rate-limit rejection. Operational summaries expose aggregate signals without message bodies. See [the acceptance guide](docs/Sprint5Acceptance.md) for remaining external gates.

The bounded live paired evaluation found three missed address proposals in both arms. Explicit local address extraction now takes precedence over unknown or address model intents when it finds grounded fields. This preserves split-address recovery without accepting invented model values. Live verification of this branch remains pending.

The local restore drill verifies deletion and suppression replay after a PostgreSQL snapshot. Separate process-crash tests verify that uncertain sends require review and landed TMS writes reconcile without a duplicate. Staging recovery objectives still require owner approval and a real drill.

## Sprint 1–4 release audit

Serialize startup migrations with a PostgreSQL transaction advisory lock and use an immediate SQLite transaction for local migration tests. Ignore stale workspace refresh responses in the browser. Evaluation serviceability scenarios are maintained separately from scoring labels; held-out pincodes exercise the mock boundary. These synthetic scenarios cannot establish live TMS serviceability. Evaluation provenance records dirty status, fixture digest and the release image digest when supplied.

The local release audit exercised PostgreSQL, browser refresh ordering, a split web/worker image and recovery of an expired synthetic send lease. Unknown send outcomes require review. Provider delivery, courier visibility and live-model quality still require staging evidence before production approval.

## Memory comparison

The eight-pair synthetic comparison on revision `e7584f5` found one unsupported structured-output flag without memory and none with memory on the second turn. Both arms had zero unsupported proposals and missed the same Tamil proposal. This small and partly ambiguous result does not establish that the ledger reduces hallucinations. The test also identified native-script combining marks being stripped during prompt masking. See [the evaluation](docs/memory-evaluation.md).

After preserving combining marks in allowlisted native-script words, one paired live Tamil follow-up passed in both memory conditions. Unknown native-script words remain replaced with private tokens before punctuation sanitization. This does not make the allowlist a guarantee of complete PII removal.

## Frontend design system, UI/UX & QoL decisions

The Ops console (`frontend/index.html`, `frontend/style.css`, `frontend/app.js`) was redesigned around an operational **paper-technical** design system documented in [docs/UIUXDesign.md](docs/UIUXDesign.md) and grounded in nine skills from [`github.com/mengto/skills`](https://github.com/mengto/skills): `operational-enterprise-ai`, `light-mode-paper-technical`, `split-layout-technical`, `container-lines`, `number-details`, `beautiful-shadows`, `segmented-field-menu`, `no-ai-design-slop`, and `animation-systems`. *(Because the browser subagent's Chrome DevTools session timed out awaiting the local remote-debugging approval dialog, the repository's README, tree, and `SKILL.md` files were read directly from GitHub's public API/raw endpoints.)*

- **Zero-build, zero-CDN static architecture:** Retained plain HTML, CSS, and vanilla JS mounted by FastAPI at `/ui/` with no Node/bundler build step. This keeps Docker builds fast and deterministic on Render's free tier, eliminates external font/analytics network calls (honoring `docs/Security.md`), avoids headless/offline font failures, and covers English, Hinglish, Devanagari Hindi, and Tamil via native system font fallbacks.
- **Visual hierarchy & anti-slop discipline:** Paired a warm paper canvas (`#f3f2ed`) and `1px` container guide rails/corner squares with a deep spruce header rail (`#0f2b28`), segmented navigation dock, multi-layer neutral shadows, tabular numerals (`font-variant-numeric: tabular-nums`), and one restrained forest-teal accent (`#136f63`). Semantic badge colors map strictly to real workflow states (verified green, discrepancy/claim amber, takeover cobalt, opt-out/error crimson). Decorative glows, particle fields, and fake compliance badges are excluded.
- **Honest explainability, provenance & memory UX:** Replaced raw `<pre>` dumps with structured views backed by `GET /api/ops/conversations/{id}/explain` and `GET`/`DELETE /api/ops/conversations/{id}/memory`. The inspector separates automation-paused discrepancy evidence (`Expected` vs `Observed` formatted as `date · slot`), a 5-step outcome provenance bar (`Requested → Confirmed → Submitted → Verified → Delivered`), explicit unverified rider claim banners (never framed as courier misconduct), an actor-coded decision timeline, and gated transcript reveal. `Behind the Scenes` displays real `trace_context` fields (`provider`, `model`, `prompt_version`, `latency_ms`, `estimated_inr`, `outbox`) without exposing raw prompts or fabricated confidence scores.
- **Security & test-contract preservation:** All dynamic rendering uses `document.createElement` and `textContent` (zero `innerHTML` with untrusted content). Ops credentials stay strictly in JS memory (`localStorage`/`sessionStorage` unused). All existing DOM IDs, button names, `#queue button`, `#chat p`, and `#brands form` contracts remain intact for Playwright smoke and voice tests.
- **Motion, accessibility & responsiveness:** Restricted animations to `transform`/`opacity` (`150–240ms`, `prefers-reduced-motion` settles instantaneously), added `aria-label` attributes to the operator reply field and every brand-policy tone selector, kept `scroll-margin-top` clear of the sticky header, and constrained grid columns (`minmax(0, 1fr)`) plus footer label wrapping to guarantee `0px` horizontal overflow from `1440px` down to `320px`.
- **Real-user QoL & flow hardening:**
  - **Pre-login auth guard:** `requireAuth()` blocks Ops API fetches when signed out instead of sending an empty `Authorization` header that triggers FastAPI `401` + native browser Basic Auth dialogs.
  - **Structured HTTP error detail:** `formatHttpError()` surfaces FastAPI JSON `detail` alongside the HTTP status code (e.g., `403 — Invalid demo login`, `409 — TMS still differs`, `422 — Unsupported promise`).
  - **Single-source workspace refresh:** `refreshWorkspace()` and `refreshAndReselect()` automatically refresh the queue, KPIs, outbox, AWB suggestions, and currently open inspector (reopening the explanation panel if active) after `Sync NDRs`, queue-state filter changes, `Take over`, `Hand back to automation`, and `Verify corrected TMS state`.
  - **No silent actions or hidden targets:** Simulator buttons (`Send`, `Check for operator replies`, `Refresh outbox status`) warn when no chat is active; operator reply is wrapped in a `<form>` so `Enter` submits and empty messages are caught locally; clicking `Outbox` or `Policies` in the segmented nav automatically opens its `<details>` panel.
  - **Render free-tier wake hint:** `timedFetch()` displays a calm non-blocking waiting message if any request stays pending past `3.5s` to smooth the ~28s free-instance cold start.
  - **Explicit invalid-pincode capture (`backend/rules.py`):** During real-customer chat QA, `"Update address: ..., pincode: 123"` silently dropped `"123"` and fell back to the generic clarify reply. Capturing explicitly labeled out-of-range pincodes (`pincode`/`pin`/`postal code`/`पिनकोड`/`பின்கோடு` followed by 1–4 or 8+ digits) now triggers `invalid_pincode = True`, emits `policy_outcome("pincode_serviceability", "invalid_format")`, preserves the address draft, and asks for a valid six-digit pincode in the customer's language.

## Conversation memory

A structured application-owned ledger records validated workflow snapshots rather than free-form conversation summaries. The model receives a bounded, untrusted summary. Deterministic confirmation, policy, shipment and time checks remain authoritative. Redaction lowers exposure but does not anonymize conversation identifiers or dates. The default seven-day retention is a demo choice and must be reviewed with the data owner.

## Model extraction audit

The deployed synthetic address check initially exposed a model pincode placeholder longer than the schema's pincode limit. The validator now accepts bounded private placeholders, and restoration rejects tokens absent from the current request's vault. On revision `fb61a81`, Gemini passed the three-turn synthetic address round-trip, the eight-day request did not reach confirmation, and the injection case passed. Each supported language used Gemini in at least one of two additional runs. Some turns fell back to local rules, so provider availability remains a limitation.

The model now classifies and extracts entities without generating customer replies. Customer-facing text remains template based. Instructions and masked customer data use separate provider roles, and the adapter records model and prompt versions. A malformed response falls back for that turn without putting the provider into cooldown. Rate limits, server errors and transport failures retain cooldown behavior. The 1,024-token output cap remains unchanged until live measurements confirm a lower limit accommodates model thinking tokens.

The masking allowlist includes additional delivery vocabulary. Like any word allowlist, it cannot guarantee that an allowed word never coincides with a person's name or address. Synthetic tests do not establish privacy for all real inputs.

Live validation found that Gemini converted “in eight days” into a three-day offset and proposed a date. A proposed model offset now must match a day parsed from the original customer text. Unrecognized date expressions therefore require clarification, including some valid phrases beyond the local parser's vocabulary.

## Audit follow-up

Pincode rejection keeps the encrypted address draft and asks for a replacement in the customer's language. Ops queue reads accept an offset, background job progress is displayed in the console, and reminder timers are cancelled after STOP or a completed write. The Render Blueprint requests a Gemini key and specifies the configured default model. The demo still relies on a single process and local scheduled tasks.

# Live validation update

The approved public demo uses a free Render PostgreSQL database with hosted-mode database validation enabled. Keep the demo isolated and export required data before the free database expires after 30 days. Ops credentials and the disposable TMS key are stored outside Git. The deployed inspector confirmed Gemini for all four language cases.

The first readiness probe after a 16-minute delay took 328 ms, followed by 94 ms warm. Deployments occurred during the delay, so the first measurement cannot establish a cold start. A later 20-minute idle probe on revision `7ade747` measured 28,375 ms first response and 109 ms warm. This is consistent with a free-instance wake-up; platform spin-down was not independently observed.

Gemini 3.5 Flash-Lite was selected for the hosted demo. A paced synthetic run passed English, Hinglish, Hindi and Tamil reattempt classification plus an English prepaid case. Recognized Romanized Hindi and native scripts now retain their deterministic language classification when model output disagrees. A burst run encountered provider failures, so live validation supports request pacing.

The model-only cost sample used standard paid-tier token rates from [Google pricing](https://ai.google.dev/gemini-api/docs/pricing) and ₹92.75 per USD from the [reference rate](https://currencyrate.live/usd-inr) on 25 December 2026. Four synthetic scheduled reattempts cost an estimated ₹0.09090 in model tokens, or ₹0.02273 each. Messaging and fixed allocations were zero for this sample. Configure actual allocations and refresh exchange rates before using this as a business cost estimate.

## Earlier decisions

- Redirect the public root to `/ui/` so the console opens from the service URL. The previous deployment returned 404 at the root and 200 for the console and readiness endpoint.

## Public deployment access review

- Add an explicit live provider smoke command for synthetic English, Hinglish, Hindi and Tamil requests. It checks the actual provider, intent and language and fails when credentials are missing or inference fails.

- Checked process and Windows user and machine environment variables for Render, Koyeb, Neon, PostgreSQL, Gemini and Groq access. None were configured. The repository has no private `.env` file. No secret values were printed.
- Docker is available locally. Hosting CLIs were absent. Retain the Render Blueprint and managed PostgreSQL deployment path until account access is configured.
- Live model quality and public latency remain unverified. Configure provider keys in the host secret store and use synthetic cases for validation.

## Implementation checkpoint, 24 December 2026

- Keep eval hooks anonymous behind the explicit environment flag. Scope Ops access to the configured demo tenant and require Basic authentication.
- Encrypt credentials and pending action payloads. Persist write attempts, reconcile with a shipment GET after ambiguous responses, and reuse the same key. Revalidate dates and brand policy before recovery writes.
- Use a process-local shipment lock and rolling TMS limiter. Bound synchronous rate-limit waits; background sync may wait for quota. Run one worker until shared coordination is implemented.
- Tokenize unrecognized input locally before provider calls. Restore address tokens locally and require extracted address values to appear in the customer text. Use deterministic safe replies and local rules if model capacity is unavailable.
- Select one provider per turn using configurable limits and cooldowns. Record token usage and estimated INR only when pricing is configured. Model quality and pricing remain unverified without account credentials.
- Implement synthetic local TMS mode for repeatable demos. Its state is in memory and resets on restart. The live integration suite requires an explicit flag and creates a disposable tenant.
- Use event-based reminder timers with startup recovery. Local events support the simulator; external messaging and delivery receipts remain future integration work.
- Use static UI, Web Speech and an authenticated inspector. Add brand policy controls, takeover and handback. Real browser and microphone verification remain open.
- Use a fixed IST Monday for repeatable local corpus scoring. The 300/300 deterministic result is a fixture-level check using rules developed with the pilot corpus. It does not establish generalization or live model quality.
- Verify all five write types against a disposable live sandbox. The 20/20 run included an injected dropped response after a successful real write. Keep this evidence separate from local scoring.
- Prepare a single-worker Docker image and CI workflow. Public hosting and cold-start measurements need an authorized hosting account.
- Refresh delivery outcomes on demand in batches of up to 50. Count distinct delivered AWBs after a successful intervention and disclose missing cost components and denominators.
- The requested folder rename was attempted after validating the source and destination. Windows denied access, including on the escalated attempt. Retain the current path until the locking application can be closed.
- Persist page checkpoints with each ingested batch. Resume interrupted syncs at the last uncommitted page. Keep the optional 60-second poller off by default.
- Verify acknowledged write effects and refuse a second reattempt when an active slot differs. Record the discrepancy for human review. A synthetic fault and correction support the Ritu walkthrough.
- Persist STOP suppression before waiting on in-flight work. Recheck suppression before write attempts and reconcile any possibly landed operation without sending a new write.
- Preserve human takeover during recovery. Respect upstream retry delays and keep unresolved operations available for operator review.
- Verify model fallback with mocked HTTP responses. The [Google deprecation notice](https://ai.google.dev/gemini-api/docs/deprecations) identifies the configured replacement for Gemini 2.5 Flash. [Groq lists Llama 3.3 70B](https://console.groq.com/docs/models) as Enterprise, so account access needs verification.
- Add a PostgreSQL integration test to CI using an isolated temporary schema. Local execution skips it unless `TEST_POSTGRES_URL` is configured.

## Earlier decisions

- Refresh inspector outbox status on demand without a background poller. The authenticated view returns only an operation fingerprint, state, attempts and retry time.

- Store full demo messages encrypted to support authorized Ops review. Keep the default timeline masked, require tenant-scoped Ops authentication for transcript reveal, and audit access. Production retention controls remain open.

- A repeated confirmation for the same pending operation returns its reconciliation status without cancelling recovery or issuing another POST.

- Exercise every mutation with timeout and HTTP 500 faults both before and after landing. Assert the same key, a read before retry and one remote timeline event.

- Recheck suppression and takeover before every recovery POST, including retries after a backoff. Preserve the operation for a read-only reconciliation before cancellation.

- Invalidate an outstanding proposal when a new customer turn supersedes it, before contacting TMS. A failed read must not leave the previous action confirmable.

- After an ambiguous reattempt response, send an observed conflicting booking directly to human review. Avoid a second POST when a different slot is already scheduled.

- Mask model-generated entity values and reply text in the authenticated inspector. The validated extraction remains available to local action validation.

- Verify that a policy change blocks a previously proposed action and that model-invented address fields cannot reach TMS.

- Add configurable per-provider rolling token budgets alongside RPM and concurrency limits. Reserve a conservative UTF-8 input estimate plus an output cap, then use reported usage when available. Include Gemini thinking tokens in estimated output cost.

- Validate model extraction with allowed intents, language values, entity types and slot bounds. Constrain Gemini's response schema and reject malformed provider output before it reaches action logic.

- Extend the promise guard and local demand classifier for common Hinglish and Tamil transliterations and free-shipping language. The 300-case local replay still passes its limited checks.

- Run the synthetic browser smoke in GitHub CI using the runner's installed Chrome. Retain Edge as the local default and allow a browser channel override.

- Add a disposable PostgreSQL container smoke for hosted-mode startup and restart persistence. Fix Docker command parsing to separate pull progress on stderr from resource IDs on stdout.

- Normalize Devanagari and Tamil decimal pincode digits to ASCII before TMS lookup. Verify the original value came from the customer and keep the resolved address subject to confirmation.

- Release process-local conversation and shipment locks when no caller holds them. Bound active TMS credential windows to 1,024 and reclaim expired windows without evicting active quota history.

- Apply friendly and formal brand greetings to Hindi, Tamil and Hinglish openings as well as English. Neutral tone preserves the original opening.

- Use the model's language hint for Romanized Hindi when local hints miss it. Preserve native-script detection and constrain the accepted language values.

- Add a deterministic 30-case stratified replay option. Gold labels select coverage across languages, actions and pincode rejections without entering prompts. The pilot slice passed 30 limited checks.

- Expand Hinglish language hints and off-topic detection for common romanized phrases. The pilot replay now matches 279 of 279 final reply language hints. This is a heuristic tuned on the same corpus.

- Capture the TMS `attempted_at` timestamp for first-contact SLA estimates. Exclude missing, naive or negative intervals. Refresh outcomes from successful outbox interventions even after a customer opts out, and calculate scheduled delivery rates from observed terminal outcomes only.

- Default the optional Groq fallback to the requested `llama-3.3-70b-versatile` model. Groq lists it as Enterprise, so verify account access. The eval cost report includes configured chat and fixed allocations alongside model estimates, and leaves totals unavailable when model billing is uncertain.

- Add a Git-history secret and fixture pattern scan to CI. The initial scan found only the explicitly allowed disposable PostgreSQL CI URL. Pattern scanning cannot establish that history contains no sensitive data.

- Prepare a Render Docker Blueprint and an explicit host latency probe. Hosted mode requires PostgreSQL, demo credentials and a valid Fernet key. No hosting service was created without an authorized account.

- Gate browser voice on consent and the current conversation state. Recheck eligibility while listening and before accepting a transcript. Disclose possible browser speech-service processing and omit confirmation details from spoken replies.

- Accept a small allowlist of explicit English, Hinglish, Hindi and Tamil confirmations. Reject responses containing corrections or additional details so they cannot silently authorize a pending write.

- Record proposed actions, customer confirmations and write outcomes in the Ops timeline. Include validated slot dates and action types, while retaining only field-presence indicators for addresses.

- Reserve five of the 25 rolling TMS request slots for interactive traffic. Background sync and outcome refresh wait when the shared per-key window reaches 20 requests. This is process-local coordination.

- Pin the container's uv version and verify the built image with a disposable synthetic container in CI. The local Docker build and readiness/UI/Ops/confirmed-write smoke passed. Use an IST-safe test date to avoid Sunday-dependent failures.

- Recognize common explicit opt-out variants before classification, including “STOP please” and “do not contact me”. Expand the operator promise filter for free shipping and money-back language.

- Add an optional Playwright smoke using the installed Edge channel and a temporary synthetic database. Return 403 for invalid Ops credentials to avoid native browser authentication prompts during fetch. Verify login, sync, chat, correction, policy editing and takeover in the browser. Microphone consent and actual speech remain unverified.

- Retain incomplete delivery and address details as encrypted drafts until the customer supplies the remaining fields. Store delivery dates as absolute IST dates, revalidate before confirmation, and discard drafts when the intent changes. Test the multi-turn paths through the HTTP API.

- Configure pytest's repository root on its import path. The GitHub runner's `pytest` entry point could not import `backend` during collection, although local module invocation worked.

- Use localized opening templates for Hindi, Tamil and Hinglish. Encrypt pending action payloads and recheck the IST date before dispatch.
- Use browser speech recognition and optional speech synthesis for voice. Browser permission and language availability need live verification.

- Work in the existing rescue repository. Preserve the sibling pilot pack as read-only.
- Use FastAPI, SQLAlchemy and PostgreSQL as planned. Use SQLite for isolated local tests when PostgreSQL is unavailable.
- Start with the TMS adapter and persisted action state. Keep the exact eval contract and gate it with ENABLE_EVAL_HOOKS.
- Track verification in handover.md. Use actual elapsed time for the five-hour work window. Account usage pools are controlled by the host.
- Start with a single-process rolling limiter. Shared coordination is still needed before running multiple instances.
- Use Fernet to encrypt the upstream credential stored with each conversation. Require ENCRYPTION_KEY before accepting eval requests.
- Implement the initial conversation path with one model call per non-confirmation turn. Deterministic validation and explicit confirmation control writes.
- Use static HTML, CSS and browser JavaScript served by FastAPI for the first Ops console. This keeps the demo deployable as one service.
- Use a local HTTP mock transport for the 300-case replay. Live model quality needs configured provider credentials.
- Serialize conversation turns with process-local locks. Multi-instance deployment needs database coordination before enabling writes.
- Use an on-demand sync task and explicit reminder check in the initial console. Durable scheduling and restart recovery remain pending.

## Audit follow-up

Preserve the deterministic language hint before masking, persist successful write state atomically, and repair older interrupted state transitions on startup. Public checks select unused NDR shipments and share an IST-safe date helper. Ops validates sync rows and records transcript access without logging customer content.

## Multilingual memory comparison

- Compare ledger context in isolated paired synthetic conversations, with one retry of excluded pairs and explicit provider/context checks. The 61 matched pairs do not establish a reduction in hallucinations.
- Give explicit refund and discount requests deterministic priority over actionable model classifications after the Hindi scenario produced an unexpected proposal. Retain regression tests across all four languages.

## Customer workflow hardening

- Keep explicit instruction overrides local, normalize opt-out variants, bound API mutation bodies and reject cross-origin Ops mutations. Retain deterministic confirmation and TMS reconciliation.

## Policy and reminder follow-up

- Normalize invisible and compatibility characters for rule matching. Discard model entities for discount policy replies.
- Restart inactivity timers after unverified rider claims and handback. Resolve reminder language against the current brand policy.
- Keep the prepaid shipment read for verified payment links. Queue pagination now fetches only the requested page.

## Production implementation planning

- The [production prompt](docs/ProductionImplementationPrompt.md) defines gated phases for identity, distributed coordination, messaging, retention and security. The [readiness assessment](docs/ProductionReadiness.md) records baseline risks and owner decisions. External integrations remain disabled pending approval.

## Production foundation implementation (Phases 1–5)

- **Versioned migrations without Alembic bloat:** Added `backend/migrations.py` (`schema_migrations` table, transaction-safe forward-only migrations `001`–`004`) to keep the dependency footprint minimal while supporting both SQLite unit tests and PostgreSQL rolling upgrades.
- **Strict demo/production auth split:** Added `backend/auth.py` (`AUTH_MODE=demo|production`). Production mode requires hashed bearer principals (`PRODUCTION_PRINCIPALS_JSON`), constant-time digest checks across all entries, role checks (`viewer`, `operator`, `admin`, `service`), tenant scoping on every resource, and refuses `ENABLE_EVAL_HOOKS=true`, `DEMO_LOCAL_TMS=true`, and unrestricted transcript reveal.
- **Zero-downtime crypto rotation & redacted logs:** Centralized `MultiFernet` in `backend/crypto.py` (`ENCRYPTION_PREVIOUS_KEYS`) and structured JSON logging with `X-Correlation-ID` and secret/PII regex redaction in `backend/logging_config.py`.
- **PostgreSQL coordination:** Added `backend/coordination.py` with `FOR UPDATE SKIP LOCKED` claims, fencing tokens, optimistic `conversations.version` CAS, `pg_advisory_xact_lock` rolling 60s TMS rate limiting reserving interactive slots, and fenced HTTP-outside-tx recovery in `backend/recovery.py`.
- **Messaging & retention safety:** Added `backend/messaging.py` (raw-byte HMAC webhook verification, timestamp tolerance, tenant identity mapping, replay dedup, quiet-hours deferral, monotonic receipts, `LocalFakeChannel`) and `backend/retention.py` (data inventory, legal holds, opt-out tombstone preservation, unresolved-outbox protection, dry-run default, deletion audit ledger, paginated key rotation). Outbound flags default to `false`.
- **Ponytail-audit fixes applied:** Validated receipt webhook payloads before persisting `InboundEvent` (avoiding 500s and burned `event_id`s), verified optional webhook `conversation_id` belongs to the webhook tenant, added deterministic ordering + `offset` pagination to `rotate_tenant_ciphertexts` and `run_retention`, offloaded `DatabaseRateLimiter` DB calls via `asyncio.to_thread`, and scoped `worker_health_summary` by `tenant_id`.

# Sprint 1 contact and measurement

Contact provisioning uses an administrator-supplied consent reference and an enabled tenant channel identity. The opening is queued with a conversation-specific key. Operator replies use the same durable outbound queue when messaging is enabled. Provider acceptance and delivery remain separate from generated openings. The configured local fake remains the default adapter pending BSP integration and handset validation.

# Sprint 2 recipient and courier controls

Recipient suppression is stored by tenant, channel and sender identity. STOP cancels queued messages for matching bindings and dispatch checks suppression again. Provisioning rejects suppressed recipients. Provider-accepted messages may already be in flight. Recipient identity normalization and renewed consent require client agreement.

Courier observations record an operator, evidence reference and cutoff timestamps against a successful operation. These records require verification against the courier surface. Multilingual validation continues to use deterministic grounding and existing language tests.

# Sprint 3 queue and release evidence

Queue search, brand, reason and claim filters are applied before pagination within the authorized tenant. Filter options come from the tenant-wide queue. The console displays the contact deadline in IST and the recorded takeover owner where available.

Evaluation summaries include the fixture SHA-256 and reference clock alongside revision, model and policy metadata. Script matching measures template selection. Live model quality and PostgreSQL concurrency require their own evidence.

# Sprint 4 process roles and rollout

The default combined role preserves the demo. Split web and worker roles require PostgreSQL coordination. Workers sweep durable reminder and recovery state to pick up work created by web replicas. A pilot tenant allowlist limits outbound queueing and dispatch when configured. Production outbound is blocked until a live channel adapter is integrated.

The staging compose file uses one image for both roles. PostgreSQL and secrets are supplied externally. Live canary approval depends on a verified provider, recovery rehearsal and client sign-off.

# Audit remediation

Shipment associations now allow a recipient to have multiple active NDRs. Inbound messages require an explicit conversation when routing is ambiguous, except STOP, which suppresses the recipient. Operator submissions carry a stable retry identifier. Indian phone-shaped sender IDs share a tenant-scoped suppression key across channels.

Dispatch reserves a send under the recipient lock before calling the provider. STOP blocks later reservations. A reserved request may already be in flight. Expired sends require review because the provider may have accepted them.

The WhatsApp transport uses approved templates and a single configured pilot tenant. Native Meta webhooks or the optional signed normalization gateway handle inbound events and receipts. The provider does not guarantee application idempotency for a send, so unknown outcomes require review.

The local evaluation now configures simulated pincode serviceability per rejection scenario. The prior mock treated all six-digit codes except 999999 as serviceable. The resulting score measures the corrected simulation and local rules. Live model and provider quality still require separate verification.

The local restore drill and PostgreSQL process-crash tests provide synthetic recovery evidence. An inactive staging blueprint keeps outbound disabled and separates web, worker and database resources. The console supports memory-only bearer token sign-in alongside demo Basic authentication. Cloud provisioning and real canaries require separate authorization.
