# Dellivery NDR Rescue Pilot — Discovery & Scoping Note (Historical Baseline)

- **Prepared for:** Ritu Malhotra (Head of Last-Mile Operations, Dellivery)
- **Stakeholders cited in client pack:** Karan (TMS Engineering) and Fatima (NDR Desk Lead, Gurugram)
- **Engagement:** 5-day Forward Deployed Engineer (FDE) placement
- **Evidence note:** Statements below distinguish **client-supplied facts** (from `client_brief.md`, `kickoff_transcript.md`, and pack `README.md`) from **internal scoping assumptions** or **unestablished baselines**. Do not cite assumptions as client-reported facts. For current implementation status, see the [canonical capability matrix](ProductionReadiness.md#capability-matrix).

---

## 1. Problem Statement & Client-Supplied Context

* **Pilot Pack Volume (client pack README):** The sandbox seeds **2,000 synthetic NDR events** (`ndr_events.jsonl`) and **300 sample conversations** (`sample_conversations.jsonl`). *Correction:* the supplied brief does **not** state that Dellivery ships for "~2,000 D2C brands"; the 10-brand list (Wakefit, Plum, boAt, Sugar Cosmetics, Mamaearth, Bewakoof, Lenskart Lite, Bombay Shaving Co, Snitch, The Souled Store) is the synthetic pack cohort.
* **First-Attempt Failure Rate (client brief):** Roughly **18% of Cash-on-Delivery (COD) orders fail on the first attempt**, generating Non-Delivery Reports (NDRs) across five reason codes: `CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `COD_NOT_READY`, `CUSTOMER_REFUSED`, and `FUTURE_DELIVERY_REQUESTED`.
* **Current Workflow (client brief & transcript):** NDRs land in Dellivery's legacy TMS. A **40-person NDR desk in Gurugram** works from spreadsheets and manually calls customers.
* **Reported Bottlenecks (client brief & transcript):**
  1. **Low Reach & Missed Window:** Manual calling reaches **~35%** of customers, usually *after* the courier has already marked the shipment for Return-to-Origin (RTO).
  2. **RTO Freight Cost:** Each RTO costs the brand **₹150–₹200** in two-way freight, and brands are churning over RTO rates.
  3. **Language & Script Diversity:** Customers reply across English, Romanized Hinglish (North India), Devanagari Hindi (UP/Bihar), and Tamil script (Tamil Nadu).
  4. **Fragile Legacy TMS:** 30 req/min rate limit per key, 50/page pagination, intermittent HTTP 500s, unreliable webhooks, and courier penalties if a retried write double-books a re-attempt (reported historical incident).
  5. **Unauthorized Discount Risk:** A reported historical incident where a desk agent offered 10% off and the brand billed Dellivery.

---

## 2. Primary Users & Needs

| Persona | Primary Goal | Key Pain Point / Requirement |
| :--- | :--- | :--- |
| **D2C Customer** | Resolve failed delivery in their own language | Missed calls, wrong slots, unclear courier remarks (*"< 2 min" resolution is an internal UX aspiration, not a client-supplied metric*) |
| **Fatima & Gurugram NDR Desk (40 ops)** | Focus on escalations, non-responders, and edge cases | Spreadsheet calling, abusive customers, no unified chat view |
| **Ritu Malhotra (Ops Head)** | Cut pilot RTO from **31% → < 24%** and keep cost **< ₹10 / rescued shipment** | Brand complaints over unauthorized promises; lack of visibility and economics |
| **Karan (TMS Engineering)** | Protect legacy TMS from rate-limit spikes and duplicate writes | Past vendor retry double-booked couriers; invalid/unserviceable pincodes fail writes |

---

## 3. Success Metrics (4-Week Pilot Targets vs. Assumptions)

| Category | Metric | Supplied Baseline | Target | Source / Basis |
| :--- | :--- | :--- | :--- | :--- |
| **Business Impact** | Pilot Brand COD RTO Rate | 31% | **< 24%** (4-week pilot) | **Client brief** |
| **Business Impact** | Re-attempt Delivery Success Rate | Not supplied | **> 70%** | **Client brief** |
| **Operational SLA** | Time to First Customer Contact | Manual calling (no numeric baseline supplied) | **< 30 minutes** on chat | **Client brief** (*"< 2 min automated" is an internal design aspiration; real attainment requires provider delivery receipts*) |
| **Operational SLA** | Median Time to Resolve | **Unestablished** in supplied brief/transcript *(earlier "> 4 hours" note removed)* | **< 2 hours** | **Client brief** |
| **Unit Economics** | **₹ Cost per Rescued Shipment** | Manual desk overhead (unquantified) | **< ₹10** escalation threshold | **Kickoff transcript** (*earlier "₹1.50–₹3.00" figure is an internal scoping assumption, not a client-provided target or validated cost*) |
| **Reliability & Safety** | Duplicate TMS writes | Prior incident reported | **0** (strictly enforced via idempotency) | **Kickoff transcript & brief** |
| **Reliability & Safety** | Unauthorized discount/refund promises | Prior 10% discount incident reported | **0** | **Kickoff transcript & brief** |
| **Reliability & Safety** | PII in third-party AI logs | **Unestablished** historical rate *(no historical leak rate supplied)* | **0** (legal constraint) | **Client brief & transcript** |

---

## 4. Original 5-Day Scoping Plan (Historical)

The items below preserve the original 5-day scoping decisions. Current built status and external acceptance gaps live exclusively in the [canonical capability matrix](ProductionReadiness.md#capability-matrix).

### Originally In Scope
* **Resilient TMS Integration:** On-demand **Sync NDRs** at 50 records per page (optional 60-second poller off by default). Budget 25 RPM and reconcile timeouts or 5xx before same-key retries.
* **Multilingual Chat AI Agent:** Reason-code-specific openings; native English, Hinglish, Hindi (Devanagari), and Tamil script replies; structured extraction for `reattempt` (today to +3 days IST, **Sundays excluded**, `morning`/`afternoon`/`evening`), `address_update` (house no., landmark, and **TMS pincode serviceability check**), `prepaid` switch (TMS sends payment link), and `rto` confirmation.
* **Edge-Case & Safety Guardrails:** Mandatory customer confirmation before TMS write-back; pre-LLM PII tokenization vault (zero phone/address exposure in third-party AI logs); immediate `STOP` opt-out calling TMS opt-out endpoint; zero refund/discount/free-delivery promises; polite de-escalation on abuse (no TMS write-back); off-topic redirection; one reminder on non-reply then ops handoff.
* **Ops Console & Eval Harness:** Filterable queue, masked audit timeline, 1-click human takeover, per-brand tone/policy config, outcome/cost tracker with explicit denominators, and evaluation replay against the 300 sample conversations.
* **Day-by-day historical notes:** Day 2 included TMS pincode serviceability and native Devanagari Hindi and Tamil. Day 4 added a browser-callable voice fallback demo for inbound speech (not outbound PSTN calling).

### Originally Deferred at Kickoff
* Direct payment gateway processing or refund issuance (TMS owns payment link dispatch).
* Approved Meta WhatsApp Business API (WABA) templates, BSP billing, and live handset onboarding.
* Live courier GPS tracking / dynamic route re-optimization inside the rider app.
* Enterprise SSO / external IdP provisioning and outbound PSTN calling for non-responders.

---

## 5. Key Risks & Implemented Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| **TMS drops HTTP response after executing a write** | Naive retry double-books courier (courier penalty) | Deterministic `Idempotency-Key` + **Read-Before-Retry** (`GET` shipment state and timeline corroboration before retrying any 5xx/timeout write). |
| **Invalid or unserviceable pincode written to TMS** | Address rejected or delivery fails again | Require six digits and both TMS flags (`valid`, `serviceable`). For omitted city, use shipment `address.city` fallback and confirm it before write-back; clarify known city conflicts. |
| **LLM promises discount/refund or leaks PII** | Brand bills Dellivery; legal breach | Pre-LLM deterministic PII vault (`PRIVATE{n}TOKEN` placeholders) + deterministic template replies and promise guardrail (`safe_reply`). |
| **Sunday or >3-day slot booked by mistake** | Invalid courier dispatch; wrong reschedule | Deterministic date validator enforcing `today <= date <= today + 3 days` (IST) and **rejecting Sundays with a clarification request** (*does not auto-skip Sundays*). |
| **Background polling exhausts 30 RPM TMS quota** | Live customer write-backs & eval hooks stall | Rolling 60-second window capped at 25 RPM with 5 slots reserved for interactive customer requests and write reconciliation. |
