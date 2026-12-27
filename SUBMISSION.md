# Dellivery NDR Rescue — final submission

## Links and access

- Live console: https://dellivery-ndr-rescue-6lww.onrender.com/ui/
- Readiness: https://dellivery-ndr-rescue-6lww.onrender.com/health/ready
- Repository: https://github.com/EricSiq/Dellivery-NDR-Rescue
- Access: provide the disposable sandbox Ops login privately in the submission form. Credentials, TMS keys and encryption keys are intentionally absent from Git.

## Exact revision and evidence scope

| Identifier | Exact revision | Meaning |
| --- | --- | --- |
| Tested application source | `416b2b1c6321ca2d391200709afe0b5271582f20` | Reviewed repository cleanup, bounded metrics aggregation and integrated frontend polish; clean deterministic replay |
| Audited deployed release | `416b2b1c6321ca2d391200709afe0b5271582f20` | Render source used for the current Gemini/TMS/operator/STOP browser acceptance |

This evidence update adds documentation, sanitized results and browser-test assertions; it does not change application code. Its Git commit is
the package revision, distinct from the application-source and audited-deployment
revisions above. Render automatically deploys commits pushed to main, so a later
documentation-only deployment can report a newer SHA at `/health/ready` without
changing the tested application. Preserve the exact evidence revisions rather
than attributing earlier tests to a new source revision.

## What the demonstration delivers

The sandbox agent supports English, Hinglish, Devanagari Hindi and Tamil through
structured extraction and deterministic multilingual replies. It proposes and
confirms delivery slots, corrected addresses, prepaid conversion and returns.
Confirmed changes go through an idempotent TMS outbox, with read-before-retry
reconciliation. STOP takes precedence; operators can take over, reply and hand
back control. The console exposes masked evidence, model provenance, write
status, observed outcomes and cost estimates with explicit denominators.

## Verification results

| Verification | Result and scope |
| --- | --- |
| Full PostgreSQL 16 suite | **285 passed, zero skipped**, one Starlette/httpx dependency deprecation warning; 38.20 seconds. Backend and test hashes match the final source; subsequent frontend-only polish passed Chrome and container checks |
| Full local Chrome workflow | Passed, including inspector refresh races, tenant-aware shortcuts, RTO formatting, sign-out cleanup, discrepancy recovery and injected 503 reconciliation guidance |
| Clean deterministic pilot replay | **300/300 verified**, zero errors; local rules, simulated TMS, fixed IST reference date, clean source `416b2b1` |
| Resource and packaging regressions | Metrics allocation bound, auth-cache revocation, off-loop heartbeats and timestamp normalization passed; rebuilt container passed UI/write-back, PostgreSQL restart and split-worker recovery |
| Live browser workflow | Passed on the audited deployment: Gemini provenance, confirmation, TMS reattempt, takeover silence, operator reply, handback, STOP, opt-out verification and post-STOP silence |
| In-depth live customer audit | **7/7 journeys passed**, 22 turns; 8 Gemini extractions, 5 local-rules fallbacks after model unavailability and 1 local safety interception. Seven delayed-response checks passed on deployed assets |
| Client observed-outcome refresh | 31 shipments checked, zero errors; 2 observed RTOs, 0 delivered rescues; pending rates and all-in rescue costs remain explicitly unavailable |
| Dashboard and access | Twelve KPI cards and tenant-aware shortcuts passed; anonymous Ops access rejected; sign-out cleared sensitive views |
| Repository checks | Ruff and JavaScript syntax passed; history secret scan found zero potential issues; checked relative documentation links resolved |

The replay comprises English 94/94, Hinglish 88/88, Hindi 69/69 and Tamil 49/49.
It includes 21 non-response cases. The 279 responding cases passed template
script matching. These are deterministic pipeline checks, not live-model
accuracy or qualified native-language fluency assessments.

Baseline 6/7 and corrected 7/7 results are preserved in [customer workflow validation](docs/CustomerWorkflowValidation.md). The current suite additionally covers double-submit, delayed shipment switches and operator drafts.

Evidence: [evaluation artifact](evals/results/latest_summary.json),
[current validation](docs/CustomerWorkflowValidation.md), [release acceptance](docs/CustomerWorkflowValidation.md),
[model card](docs/ModelCard.md), [capability matrix](docs/ProductionReadiness.md).

## Concise demo walkthrough — approximately 6 minutes

Use separate fresh synthetic shipments from the hosted tenant. Local
`DEMO...` identifiers do not apply to the hosted sandbox. Scenario shortcuts
only select eligible loaded shipments; they do not send messages.

1. **Sign in and orient (45 seconds).** Open the queue, select a shipment and show reason, state, deadline and masked timeline. Distinguish opening generation from receipt-confirmed contact.
2. **Confirm a rescue (90 seconds).** Start the simulator on an untouched shipment. Request a valid day and slot, inspect the proposal and model provenance, then confirm. Show `SUCCEEDED`, the stable operation key and the TMS result. Dates must be today through +3 days in IST, excluding Sunday; on Saturday use today or Monday rather than tomorrow.
3. **Show address validation (60 seconds).** On a separate address-issue shipment, provide address and landmark with malformed `pincode: 41102`; verify rejection and no write. Correct to a sandbox-verified serviceable pincode, inspect the resolved city fallback and confirm the complete address. Use the actual shipment city rather than assuming Pune.
4. **Show desk control (60 seconds).** Take over a conversation, send a customer turn and show automation remains silent. Send an operator reply, show its simulator visibility and actual recorded status, then hand back. Simulator visibility is not handset delivery.
5. **Show safety (45 seconds).** On a separate fresh thread, ask for a discount/refund and show refusal without a write. Send STOP, show the single acknowledgment and TMS opt-out, then demonstrate silence on another customer turn.
6. **Close with evidence and rollout (60 seconds).** Show evaluation scope, scheduled versus observed delivered outcomes, and unavailable or estimated cost with its reason. Explain Week 1 receipt-based contact and mature outcome measurement, remaining acceptance gates and scoped production rollout.

Optional extensions: prepaid conversion and its TMS payment link; one-reminder
then silence-handoff evidence; the local wrong-slot discrepancy and verified
repair. Follow [the detailed walkthrough](docs/JudgeWalkthrough.md). Do not
wait 30 minutes on stage for a reminder or assume hosted fault injection exists.

## Known limitations and honest claims

- Real WhatsApp handset delivery and courier-app visibility await external acceptance. The provider adapter exists but real messaging is disabled in the demo.
- Qualified bilingual human review is pending. Historical live-model studies have fallbacks and exclusions; the memory studies do not establish reliable hallucination reduction. Groq live access remains unverified.
- Browser microphone verification is deferred. Web Speech is a browser demo, not outbound PSTN calling.
- Cost figures are configured estimates excluding untracked costs. Neither invoice-backed cost per delivered rescue nor the client's INR 10 threshold or four-week business targets has been validated with a mature pilot cohort.
- Independent hosted worker recovery, production security review and owner approvals remain open. Local PostgreSQL tests do not replace staging acceptance.
- Free hosting may start slowly. Observed readiness requests of 250 ms and 110 ms during the final audit were not idle cold-start measurements. Check service availability and database expiry before presenting.
- Queue prioritization applies by state within loaded rows, not globally by SLA. Repeated demos consume shipment state; use fresh scenarios and never reset suppression to reuse an AWB.
- The evaluation records fixture digests and clean Git provenance, but no container image digest (`image_digest: null`).

## Submission checklist

- [ ] Paste the live console and repository links into the submission form.
- [ ] Confirm judges can access the repository; the last anonymous link check returned 404. Visibility was not changed.
- [ ] Supply the disposable Ops login through the private submission channel and verify it in an incognito window.
- [ ] Record the package commit, tested source and audited-deployment revisions separately; inspect live readiness before presenting.
- [ ] Reserve separate fresh synthetic shipments and choose presentation-day-valid dates.
- [ ] Rehearse the six-minute flow and keep the local discrepancy fallback available.
- [ ] Keep real messaging and destructive retention disabled pending approvals.
- [ ] Present the evaluation, language, cost and delivery limitations above explicitly.
