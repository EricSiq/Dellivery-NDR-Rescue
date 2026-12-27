# Dellivery NDR Rescue — Final Submission

Concise submission sheet linking the live demo, repository, exact audited revisions, verification evidence, and 6-minute walkthrough.

---

## Links and access

| Item | Link / note |
| --- | --- |
| **Live console** | [https://dellivery-ndr-rescue-6lww.onrender.com/ui/](https://dellivery-ndr-rescue-6lww.onrender.com/ui/) |
| **Readiness** | [https://dellivery-ndr-rescue-6lww.onrender.com/health/ready](https://dellivery-ndr-rescue-6lww.onrender.com/health/ready) |
| **Repository** | [https://github.com/EricSiq/Dellivery-NDR-Rescue](https://github.com/EricSiq/Dellivery-NDR-Rescue) (public, HTTP 200 anonymously) |
| **Access** | Zero-click sandbox demo when `DEMO_AUTO_LOGIN=true` is enabled on Render (`AUTH_MODE=demo` only; strictly forbidden in `AUTH_MODE=production`). Credentials, TMS keys, and encryption keys are absent from Git. |

## Exact revision and evidence scope

| Identifier | Exact revision | Meaning |
| --- | --- | --- |
| **Tested application source** | `416b2b1c6321ca2d391200709afe0b5271582f20` | Repository cleanup, bounded metrics aggregation, and integrated frontend polish; clean deterministic replay |
| **Audited deployed release** | `416b2b1c6321ca2d391200709afe0b5271582f20` | Render source used for the current Gemini/TMS/operator/STOP browser acceptance |
| **Latest PG16 voice-hardening run** | `fece44d` | Full disposable PostgreSQL 16 suite (**295 passed**, 0 skipped) closing all 8 outbound voice audit items |

Documentation-only commits remain distinct from the frozen evidence revisions above. Render auto-deploys from its configured branch, so `/health/ready` may report a newer documentation SHA without changing tested application code.

---

## What the demonstration delivers

The sandbox agent supports **English, Hinglish, Devanagari Hindi, and Tamil** through structured extraction and deterministic multilingual templates. It proposes and confirms delivery slots, corrected addresses, prepaid conversion, and returns. Confirmed changes flow through an idempotent TMS outbox with read-before-retry reconciliation. `STOP` takes precedence; operators can take over, reply, and hand back control. The console exposes masked evidence, model provenance, write status, observed outcomes, and cost estimates with explicit denominators.

## Verification results

| Verification | Result and scope |
| --- | --- |
| **Full PostgreSQL 16 suite** | **295 passed, 0 skipped**, 1 Starlette/httpx deprecation warning (`41.76s` at `fece44d`, including worker loop, serialized `STOP` lock, expired `SENDING` lease recovery, retry backoff, persisted consent/DND, metrics separation, and barrier-controlled `STOP`-race tests) |
| **Full local Chrome workflow** | Passed: inspector refresh races, tenant-aware shortcuts, RTO formatting, sign-out cleanup, discrepancy recovery, and injected 503 reconciliation guidance |
| **Clean deterministic pilot replay** | **300/300 verified**, 0 errors (`en` 94/94, `hinglish` 88/88, `hi` 69/69, `ta` 49/49; 21 silence handoffs; 279/279 script match). Local rules + simulated TMS on clean `416b2b1` — **not** live-model accuracy or fluency |
| **Resource & packaging regressions** | Metrics allocation bound, auth-cache revocation, off-loop heartbeats, and UTC timestamp normalization passed; container passed UI/write-back, PG restart, and split-worker recovery |
| **Live browser workflow** | Passed on audited `416b2b1`: Gemini provenance, confirmation, TMS reattempt, takeover silence, operator reply, handback, `STOP`, opt-out verification, and post-`STOP` silence |
| **In-depth live customer audit** | **7/7 journeys passed**, 22 turns (`8` Gemini extractions, `5` local-rules fallbacks after model unavailability, `1` local safety interception). 7 delayed-response checks passed |
| **Client observed-outcome refresh** | 31 shipments checked, 0 errors; 2 observed RTOs, 0 delivered rescues; pending rates and all-in rescue costs remain explicitly unavailable |
| **Dashboard & access** | 12 KPI cards and tenant-aware shortcuts passed; anonymous Ops access rejected; sign-out cleared sensitive views |
| **Repository checks** | Ruff, JavaScript syntax, history secret scan (0 issues), and relative Markdown link check passed |

**Evidence:** [latest_summary.json](evals/results/latest_summary.json) · [CustomerWorkflowValidation.md](docs/CustomerWorkflowValidation.md) · [ModelCard.md](docs/ModelCard.md) · [ProductionReadiness.md](docs/ProductionReadiness.md)

---

## Concise demo walkthrough (~6 minutes)

Use **separate fresh synthetic shipments** from the hosted tenant (local `DEMO...` IDs apply only to the local mock). Scenario shortcuts only select eligible loaded rows; they do not send messages.

1. **Sign in and orient (45s).** Open the queue, select a shipment, and show reason, state, deadline, and masked timeline. Distinguish **Opening generated** from **Receipt-confirmed contact**.
2. **Confirm a rescue (90s).** Start the simulator on an untouched shipment. Request a valid day and slot, inspect the proposal and model provenance, then confirm. Show `SUCCEEDED`, the stable operation key, and the TMS result (IST `today..+3`, excluding Sunday).
3. **Show address validation (60s).** On an address-issue shipment, submit an address/landmark with malformed `pincode: 41102` and verify rejection with no write. Correct to a serviceable pincode, inspect the shipment city fallback, and confirm.
4. **Show desk control (60s).** Take over a conversation, send a customer turn (automation stays silent), send an operator reply (simulator visibility is not handset delivery), then hand back.
5. **Show safety (45s).** On a fresh thread, request a discount/refund and confirm refusal without a write. Send `STOP`, show the single acknowledgment and TMS opt-out, then show silence on a follow-up turn.
6. **Close with evidence and rollout (60s).** Show evaluation scope, scheduled vs. observed delivered outcomes, and unavailable/estimated cost with its reason. Outline Week-1 receipt-based contact and remaining external gates.

For optional extensions (prepaid link, silence handoff, local wrong-slot discrepancy repair), see [docs/JudgeWalkthrough.md](docs/JudgeWalkthrough.md).

## Known limitations and honest claims

- **External delivery pending:** Real WhatsApp handset delivery and courier-app visibility await external acceptance; live messaging and outbound voice remain disabled by default.
- **Language & model caveats:** Qualified bilingual human review is pending. Historical live-model studies include fallbacks and exclusions; memory studies do not establish reliable hallucination reduction. Live Groq access remains unverified.
- **Voice scope:** Browser Web Speech is an inbound demo, not outbound PSTN calling.
- **Unvalidated economics:** Cost figures are configured estimates excluding untracked costs. Neither invoice-backed cost per delivered rescue nor the client's ₹10 threshold / 4-week business targets is validated yet.
- **Operational gates:** Independent hosted worker recovery, production security review, and owner approvals remain open. Free hosting may cold-start (~28s) and free PostgreSQL expires after 30 days.
- **Queue & replay caveats:** Queue prioritization applies by state within loaded rows, not globally by SLA. `evals/results/latest_summary.json` records clean Git provenance and fixture digests, with `image_digest: null`.

## Submission checklist

- [x] Repository is public (verified HTTP 200 anonymously) with zero secrets in history.
- [ ] Paste the live console and repository links into the submission form.
- [ ] Enable `DEMO_AUTO_LOGIN=true` in Render (so `/api/ops/ui-mode` returns `"auto_login": true`) and verify `/ui/` in an incognito window.
- [ ] Confirm `/health/ready` reports the intended deployment revision before presenting.
- [ ] Reserve separate fresh synthetic shipments and choose presentation-day-valid IST dates.
- [ ] Rehearse the 6-minute flow and keep the local discrepancy fallback available.
- [ ] Keep real messaging, outbound voice, and destructive retention disabled pending approvals.
- [ ] Present the evaluation, language, cost, and delivery limitations above explicitly.
