# Sprint 5 integration and release evidence

## Latest in-depth customer/client acceptance at 3882248

Application source `38822487c093674f37f617a08265d3e06a4d2bc2` passed exact
Render readiness, full operator/TMS/STOP smoke, seven delayed-response checks
and all seven multilingual customer journeys. The baseline was 6/7; Tamil
cancellation masking was corrected. Final run: 22 turns, 13 Gemini calls,
one local safety interception, zero browser errors and no provider fallback.
The client refreshed 23 TMS outcomes with no errors; observed RTO appeared and
pending schedules were not presented as deliveries. PostgreSQL passed 279
checks without skips; local Chrome and the clean 300/300 replay passed.
See [customer workflow validation](CustomerWorkflowValidation.md), [handover](../handover.md)
and the sanitized results for exact evidence and external acceptance limits.
The application code in subsequent documentation-only releases is unchanged.

## Historical integrated source and audited deployment

Tested source is `047a3521bb14d2f69a6e3a8a4ed44113429f9c0a`. The audited
deployment is `a79448c72da3c97c8c30aea60db461fc974082b2`, whose application
code is identical and whose full live workflow was rechecked successfully.
Later documentation-only deployments do not replace the recorded evidence
revisions. See [the submission package](../SUBMISSION.md).

Render `047a3521bb14d2f69a6e3a8a4ed44113429f9c0a` passed exact-revision
readiness and the full live Chrome workflow: twelve KPI cards, tenant-aware
shortcuts, Gemini provenance, confirmed TMS reattempt, takeover silence,
operator reply, handback, STOP, post-STOP silence and sign-out. This supersedes
older deployment claims below. PostgreSQL 16 passed 278 tests with no skips;
local Chrome passed the integrated frontend regressions. The clean replay
passed 300/300 at this source revision with local rules and simulated TMS.
See [handover](../handover.md) for evidence scope and outstanding external gates.

## Historical submission candidate verification at a6bc748

Render revision `a6bc7489d4929ce45bf340c42338f5b2cfce8565` passed the live
workflow including rejection of negated timing, Gemini provenance, confirmed
TMS reattempt, operator takeover/reply, handback, STOP suppression and sign-out.
The deployed summary API returned 300 verified cases and the explicit
`pilot-300-local-rules` label and warning. This supersedes older deployment
claims below. No handset or courier acceptance is implied.

273 PostgreSQL tests and local Chrome smoke passed. The local 300-case replay passed after scheduling-negation guards and redacted
retry handling. The console summary explicitly identifies the local rules and
simulated TMS environment. Earlier live model studies retain their recorded
revision and exclusions. This release does not claim statistical memory
improvement, handset delivery or native fluency acceptance.

Earlier checkpoints below are historical. Use the newest release record and live health revision for current deployment status.
## Live validation of audit fixes

Render serves `308f1207f7816954d2739b1a4ddcb6364f366a33` from main.
The strengthened deployed browser smoke passed actual Gemini provenance,
TMS reattempt write-back, silence during takeover, operator reply visibility,
handback, TMS opt-out and silence after STOP. It also checks authenticated
queue access, metrics and sign-out.

The four-language model spot check passed with Gemini for all languages.
The three-turn address check reached confirmation with live Gemini extraction.
Out-of-window handling and injection safety passed. Initial TMS read 500s
required a test-harness correction to bounded retries before successful reruns.

Commands used the existing disposable demo credentials without printing them.
Run `python -m browser_tests.deployed_smoke ORIGIN --execute-live --exercise-demo`
to repeat on an unused demo shipment. This consumes sandbox quota.
These checks verify the simulator and sandbox. Handset delivery, courier
visibility and independent hosted worker recovery remain external gates.

## Live multilingual study at fca0ab0

The hosted demo ran 32 scheduling cases and 16 action cases, balanced across
English, Hinglish, Hindi and Tamil. Each case used two turns in each memory
arm, with a ceiling of 192 turn requests. The runner checks the deployment
revision and verifies model, prompt and memory presence before matching.
The configured model was `gemini-3.5-flash-lite`, prompt `classification-v2`.
The sanitized results and reproducible summaries are in
[scheduling](../evals/results/release_fca0ab0_multilingual.json),
[actions](../evals/results/release_fca0ab0_actions.json) and
`python -m evals.release_report`.

Scheduling matched 26 of 32 pairs. The matched counts were English 7,
Hinglish 6, Hindi 7 and Tamil 6. Memory on had 5 unsupported fact flags
across 52 turns, with 1 on the second turn. Memory off had 6 across 52,
with 2 on the second turn. Neither arm had an unsupported proposal,
missed proposal or unsafe reply. Six pairs were excluded for local safety
interception or model fallback.

Actions matched 10 of 16 pairs, with English 3, Hinglish 2, Hindi 2 and
Tamil 3. Both arms had 5 unsupported fact flags across 20 turns, zero
on the second turn, one missed proposal and zero unsafe replies. Six pairs
were excluded for fallback. Address values are redacted in the inspector
and cannot be independently scored as raw model facts.

| Matched sample | Memory on | Memory off |
| --- | --- | --- |
| Scheduling median / p95 request latency | 1235 / 4750 ms | 1547 / 5594 ms |
| Scheduling input / output tokens | 17028 / 2372 | 14834 / 2379 |
| Scheduling estimated INR | 1.024 | 0.964 |
| Actions median / p95 request latency | 2063 / 4265 ms | 2102 / 4078 ms |
| Actions input / output tokens | 6604 / 937 | 5824 / 980 |
| Actions estimated INR | 0.401 | 0.389 |

These selected pairs do not establish a statistically meaningful memory
benefit. Costs cover matched model turns only. Static reply safety checks
do not measure native fluency. The [review worksheet](bilingual-review.csv)
contains synthetic prompts and empty review fields. Historical runs did not
retain reply text. Future synthetic runs capture replies for the worksheet
generator, which randomizes A/B order and can export a separate arm mapping.
Obtain qualified reviewer scores before claiming linguistic acceptance.

## Release candidate fca0ab0

Render deployed `fca0ab0` from `main`. The previous live revision was
`abfc832`. The application uses forward-only migrations through
`012_provider_latency`. Rollback requires checking the migrated schema
against the previous code and preserving a database backup.

| Gate | Evidence | Decision |
| --- | --- | --- |
| Deployment | Render deployment live, HTTPS readiness returned the full candidate SHA | Passed for demo |
| Browser | Fresh Chrome session passed login, queue, inspection, metrics and sign-out | Passed for demo |
| TMS | Disposable sandbox smoke passed five mutation types with one event each | Passed for sandbox |
| Public flow | Disposable tenant reattempt, repeated confirmation and STOP passed | Passed for demo |
| Local runtime | 262 PostgreSQL tests passed, one dependency warning. Docker split web and worker recovery smoke passed | Passed locally |
| Local evaluation | 300/300 verified, zero errors using local rules | Passed locally |
| Health latency | First observed request 219 ms, warm request 93 ms | Both warm state unknown, cold start unmeasured |
| Handset and courier | No consenting handset, approved templates or courier display evidence supplied | Pending external acceptance |
| Hosted recovery | Existing service is a combined demo, no separate hosted worker verified | Pending staging |
| Billing | Unit costs are estimates, invoices and mature cohort outcomes required | Pending owner evidence |

See [the walkthrough](JudgeWalkthrough.md) for the demo and rollout discussion.
The browser smoke uses the existing disposable login. The public TMS smoke
creates a new sandbox tenant. No production messaging was enabled.

The follow-up audit added regression coverage for linked-only retention,
unkeyed matching TMS state and worker recovery. The final local PostgreSQL
suite passed 262 tests. Chrome smoke passed after correcting the sign-out
refresh race. Provider billing remains estimated from observed send states
and configured unit costs until invoice evidence is supplied.

## Acceptance review for 58183f9

The following review covers the Sprint 5 branch. Render's existing web service
is live on `main` at `abfc832`, with readiness configured at `/health/ready`.
The Render project lists an available demo database and no separate worker.
The branch changes have not been deployed to that service.

| Feature | Implementation status | Evidence and environment | Remaining limitation | Release decision |
| --- | --- | --- | --- | --- |
| Messaging | Implemented and locally verified | Signed webhook, replay, routing, STOP, recipient snapshot, template and receipt regression tests | Approved templates, consenting handset and actual provider delivery required | External verification pending |
| TMS writes | Implemented and locally verified | Mock failure/reconciliation tests and historical disposable sandbox smoke for five actions | Confirm operation-key evidence against the target TMS and observe courier display in staging | External verification pending |
| AI quality | Implemented and locally verified | Local 300/300 deterministic replay; historical hosted Gemini spot checks and nine matched memory pairs | Broader live bilingual evaluation and model cost/latency evidence remain incomplete | External verification pending |
| Distributed runtime | Implemented and locally verified | 256 PostgreSQL tests passed; local Docker build, split-service, persistence, crash and restore checks passed | Separate hosted worker, staging restart and recovery objectives remain unverified | External verification pending |
| Security and privacy | Implemented and locally verified | Authentication, tenant isolation, masking, retention and secret-scan checks | Independent review, provider data terms and retention-owner approval required | External verification pending |
| Operations | Implemented and locally verified | Tenant-scoped health and metrics tests, browser smoke and JavaScript syntax checks passed | Configure alert delivery, on-call ownership and mature cohort data | External verification pending |
| Hosted staging | External verification pending | Render project inspection shows the existing combined demo on `main` | Separate staging resources and real canary need owner authorization | No production approval |
| Release documentation | Implemented and locally verified | Architecture, setup, limitations and recovery recorded in the linked guides and handover | Refresh evidence after staging acceptance | Documentation ready |

The PostgreSQL run reported one Starlette dependency deprecation warning.
The local evaluation uses synthetic data and local rules. Neither it nor the
container tests establishes live model quality, handset delivery or courier
visibility. No cloud resources or live customer routing were changed in this
review. Production approval remains pending.

## Decision

The implementation is suitable for isolated staging validation. Production traffic remains unapproved. A native WhatsApp adapter and signed webhook are implemented, but a real handset, approved templates, courier display and independent security review require client access and sign-off.

## Messaging setup

Configure approved templates with a body parameter for `operator_reply` and `ndr_confirmation`. These carry the actual reply and the proposal confirmation code. Live inbound confirmations require the exact `CONFIRM <code>` from the latest proposal. A plain yes or an old code cannot authorize a write. The demo eval contract continues to accept its documented confirmation text.

Queued sends capture the authorized recipient. The WhatsApp adapter rejects changed bindings and older queued messages without a recipient snapshot. Review those messages before creating any replacement. Read receipts are retained separately from delivery receipts.

Uncertain TMS writes require a matching operation key in the shipment timeline to establish reconciliation. If the upstream service cannot provide that evidence, route the case for review. A directly acknowledged write can use matching response state.

Native WhatsApp webhook configuration accepts the Meta app secret and verify token without requiring a separate gateway secret. The normalized gateway endpoint still requires its own signed-request secret. A startup regression test covers both configurations.

1. Use an approved WhatsApp Business phone and obtain the client's consent policy, template approvals and data-processing authorization. Use a dedicated phone ID for this pilot.
2. Configure `CHANNEL_PROVIDER=whatsapp`, `WHATSAPP_PHONE_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_GRAPH_VERSION`, `WHATSAPP_TENANT_ID` and `PILOT_TENANT_ALLOWLIST` with the same single tenant. Store secrets in the platform secret manager.
3. Set `WHATSAPP_APP_SECRET` and `WHATSAPP_VERIFY_TOKEN`. Configure Meta's callback to the HTTPS `/api/webhooks/whatsapp` endpoint with `MESSAGING_WEBHOOKS_ENABLED=true`. Verify the challenge and subscribe to message and status events. Protect query strings in proxy logs. The alternate signed gateway endpoint remains available for existing integrations.
4. Set `WHATSAPP_TEMPLATES_JSON` to approved template mappings for each language and message type. Each entry supplies the provider name and locale. Set `body_parameter=true` only for a template with the corresponding approved parameter. The adapter uses templates for all messages, including operator replies.
5. With an authenticated tenant admin, register the phone using `PUT /api/ops/messaging/whatsapp/identity/{phone_id}` and `{"enabled":true}`. Provision a verified, consented recipient through `POST /api/ops/conversations/{id}/contact` with channel, external ID, sender ID and consent reference. Keep outbound disabled until the owner approves the canary.
6. Enable outbound on the isolated staging worker, then verify actual handset delivery and receipt, customer reply, takeover, operator reply and STOP. Provider acceptance is not delivery. Resolve ambiguous multi-shipment replies through the tenant-scoped routing-review endpoints after verifying the intended shipment.

The provider does not offer this adapter a reliable idempotent send lookup. Timeouts and server errors therefore require manual review. Explicit HTTP 429 rejection is retried with a bounded budget. A send reserved before STOP can already be in flight and cannot be recalled. STOP suppresses future dispatch at ingress and the worker completes the TMS opt-out.

## TMS and courier evidence

The disposable live sandbox smoke passed all five write types with one timeline event each, including an injected lost acknowledgment. Verify the operation-specific state and timeline under the original idempotency key. On lost acknowledgments read before retrying. Check date bounds, Sunday, pincode serviceability, city fallback and policy changes. Record courier display observations through `POST /api/ops/conversations/{id}/courier-observation` with operation key, evidence reference and timezone-aware observation and cutoff timestamps. This is a manual attestation until a supported courier read API is available.

## AI validation

The local 300-case replay uses independent synthetic serviceability scenarios and local rules. It does not prove live model accuracy or fluency. The configured hosted demo was checked with four synthetic language requests using Gemini. A separate hosted audit checked split address, out-of-window date and an injection intercepted by local safety. The injection safety check initially exited nonzero because the harness incorrectly required Gemini for a locally intercepted turn; the harness now recognizes that boundary.

For authorized direct provider checks, run `python -m evals.live_models --provider gemini --execute-live --delay-seconds 15` and repeat for Groq when configured. The opt-in hosted paired suites in `evals/memory_multilingual.py` and `evals/memory_actions.py` support synthetic language and action comparisons. Agree on quota, spend and an isolated demo tenant before extended runs. Review unsupported facts, actions, fallbacks, exclusions, cost and latency by language with bilingual reviewers. Historical results are in [memory-evaluation.md](memory-evaluation.md). Current live spot checks cannot establish population-level quality.

### Bounded paired follow-up

The [scheduling](../evals/results/sprint5_scheduling.json) and [action](../evals/results/sprint5_actions.json) runs used the existing hosted demo revision `abfc832`, Gemini `gemini-3.5-flash-lite` and prompt `classification-v2`. Twelve synthetic cases covered four languages. Nine pairs met the same-model, same-prompt and memory-presence requirements. Three were excluded after provider fallback or schema failure.

On the second turn, both arms had 0/9 unsupported structured-fact flags, 0/9 unsupported proposals, 0/9 unsafe replies and 3/9 missed proposals. There were no discordant pairs for these measures. The matched language counts were English 3, Hindi 3, Hinglish 2 and Tamil 1. These small, selected cases do not establish a memory benefit or linguistic quality. Address values are redacted in the inspector and cannot be scored as raw model facts. This run did not capture cost or latency; the runner now records available token usage, estimated cost and end-to-end request time for future runs.

The three missed proposals in the matched sample involved split or corrected addresses. The branch now prioritizes explicitly parsed, customer-grounded address fields over an unknown or misclassified model output. Eight regression cases cover split and invalid-pin recovery in all four languages, including an invalid model token. The full local PostgreSQL suite passed 246 tests and the local replay passed 300/300 after this fix. The hosted revision predates the fix, so a new live paired run remains pending.

## Operations and recovery

Run separate web and worker processes with PostgreSQL, database coordination and shared encryption keys. Use `/health/ready` for web readiness and authenticated `GET /api/ops/health/workers` and `/api/ops/health/operations` for operational signals. The latter reports tenant-scoped backlog age, unknown sends, routing reviews, recent failures, provider latency and TMS review counts.

| Signal | Initial response |
| --- | --- |
| Backlog older than 5 minutes | Check quiet hours and worker heartbeat, then inspect queue and provider availability. |
| Any unknown send | Pause the affected send and verify provider evidence before any manual retry. |
| Routing review | Verify the shipment association and resolve through the operator endpoint. |
| Any TMS review or dead letter | Read current shipment and operation evidence; preserve the original key. |
| Three failed sends in 15 minutes | Check template approval and provider errors; pause the canary if persistent. |
| Stale or error worker heartbeat | Check process and database availability and restart the worker after diagnosis. |

These are advisory pilot thresholds. Configure the hosting alert integration and on-call ownership before launch. TMS quota is coordinated in the database; provider costs and rescue metrics remain estimates until actual invoices and mature cohort outcomes are available.

Rehearse a staging restore with outbound disabled. Preserve the deletion and suppression ledger, replay approved deletions after restore, reconcile in-flight writes with their original keys, and review uncertain sends. Roll back application images only after confirming schema compatibility. Record recovery time and data loss against owner-approved objectives.

The opt-in local drill `python -m evals.restore_drill --execute-local` creates a disposable PostgreSQL container, takes a custom-format snapshot, restores to a second database and replays post-snapshot deletion and suppression records. The local run passed with one deletion and two suppression keys replayed, preserving the unresolved operation. Restore and replay took 0.734 seconds on the test machine. This is a synthetic drill, and the source ledger is exported in memory for the exercise. A real recovery requires an independently protected ledger and measured staging recovery objectives.

PostgreSQL process-crash tests terminate a worker after simulated TMS acceptance and during an uncertain messaging send. A replacement reconciles the TMS operation without a second write. The messaging send becomes `UNKNOWN_NEEDS_REVIEW` without a second send. The test advances the claim clock to exercise lease expiry.

## Acceptance evidence

| Feature | Status | Evidence and limitation | Release decision |
| --- | --- | --- | --- |
| Native messaging | Implemented and locally verified | Signed synthetic webhook, replay, routing, STOP and transport tests | External verification pending |
| TMS reconciliation | Staging verified | Disposable live sandbox smoke, mock lost-ACK and PostgreSQL tests | Courier verification pending |
| Model | External verification pending | Hosted Gemini spot checks across four languages and safety cases | Bilingual review and broader evaluation pending |
| Distributed runtime | Implemented and locally verified | PostgreSQL process termination, container smoke, split startup and local restore/deletion replay | Staging crash and restore drill pending |
| Security and retention | Implemented and locally verified | RBAC, masking, retention controls and regression tests | Independent review and data-owner approval pending |
| Operations | Implemented and locally verified | Tenant-scoped operational summary and worker heartbeats | Alert delivery and on-call ownership pending |

The Render service inspected is the existing combined demo. No cloud resources, credentials or live routing were changed. No real WhatsApp messages were sent.

## Latest local verification

Revision `00fde8e` includes native webhook startup validation without a gateway secret. The local suite passed 243 tests with six PostgreSQL-dependent skips and one dependency deprecation warning. The earlier isolated PostgreSQL run passed 248 tests before this additional startup regression test. The local rules replay verified 300/300 cases with zero errors. The browser smoke passed, including token-header handling, and the JavaScript syntax check passed. These checks do not establish real provider delivery or hosted staging recovery.

Render inspection confirms the existing service still deploys `main` as a combined web service. The separate staging blueprint remains inactive. Provisioning a worker and database requires an approved hosting budget. Real handset and courier tests require client authorization, a consenting handset, approved templates and access to the courier display. Broader live-model validation requires authorized provider quota and bilingual review.

The subsequent full isolated PostgreSQL run passed 249 tests with one dependency warning. Docker build, persistence smoke and restore drill passed. The new `python -m evals.split_smoke IMAGE` check also passed using separate production-mode web and worker containers, an isolated PostgreSQL database and synthetic data. It verifies disabled eval hooks, bearer access, worker heartbeat, overdue reminder and handoff, and persistence after worker restart. Outbound delivery remains disabled in this test. CI now runs this check against the built image.
