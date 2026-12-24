# Dellivery NDR Rescue Pilot — FDE Discovery & Scoping Note

- **Prepared for** Ritu Malhotra (Head of Last-Mile Operations, Dellivery)
- **Stakeholders consulted** Karan (TMS Engineering) and Fatima (NDR Desk Lead, Gurugram)
- **Engagement** 5-day Forward Deployed Engineer (FDE) placement

---

## 1. Problem Statement & Today's Process

Dellivery ships for ~2,000 D2C brands (pilot cohort: Wakefit, Plum, boAt, Sugar Cosmetics, Mamaearth, Bewakoof, Lenskart Lite, Bombay Shaving Co, Snitch, The Souled Store). Roughly **18% of Cash-on-Delivery (COD) orders fail on the first attempt**, generating Non-Delivery Reports (NDRs) across five reason codes: `CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `COD_NOT_READY`, `CUSTOMER_REFUSED`, and `FUTURE_DELIVERY_REQUESTED`.

* **Current Workflow:** NDRs land in Dellivery's legacy TMS. A **40-person NDR desk in Gurugram** exports spreadsheets and manually calls customers during business hours.
* **Core Bottlenecks:**
  1. **Low Reach & Missed Window:** Manual calling reaches only **~35%** of customers, typically *after* the courier has already triggered Return-to-Origin (RTO).
  2. **Severe Unit-Economics Bleed:** Every RTO costs the brand **₹150–₹200** in two-way freight, driving active brand churn.
  3. **Language & Script Mismatches:** Customers reply across English, Romanized Hinglish (North India), Devanagari Hindi (UP/Bihar), and Tamil script (Tamil Nadu).
  4. **Fragile Legacy TMS:** 30 req/min rate limit, 50/page pagination, frequent 500s, unreliable webhooks, and courier penalties if a retried write double-books a re-attempt.

---

## 2. Primary Users & Needs

| Persona | Primary Goal | Key Pain Point / Requirement |
| :--- | :--- | :--- |
| **D2C Customer** | Resolve failed delivery in < 2 minutes in their own language | Missed calls, wrong slots, unclear courier remarks |
| **Fatima & Gurugram NDR Desk (40 ops)** | Focus only on escalations, non-responders, and edge cases | Manual spreadsheet calling, abusive customers, no unified chat view |
| **Ritu Malhotra (Ops Head)** | Cut pilot RTO from 31% → < 24% at **< ₹10/rescued shipment** | Brand complaints over unauthorized promises; lack of auditability |
| **Karan (TMS Engineering)** | Protect legacy TMS from rate-limit spikes and duplicate writes | Past vendor retries double-booked couriers; unverified pincodes fail writes |

---

## 3. Success Metrics (4-Week Pilot & Week 1 Rollout)

| Category | Metric | Baseline | Target |
| :--- | :--- | :--- | :--- |
| **Business Impact** | Pilot Brand COD RTO Rate | 31% | **< 24%** (4-week pilot) |
| **Business Impact** | Re-attempt Delivery Success Rate | — | **> 70%** |
| **Operational SLA** | Time to First Customer Contact | Hours (manual) | **< 30 minutes** (automated < 2 min) |
| **Operational SLA** | Median Time to Resolve | > 4 hours | **< 2 hours** |
| **Unit Economics** | **₹ Cost per Rescued Shipment** (LLM + chat/voice) | Manual desk overhead | **< ₹10** (target: ₹1.50–₹3.00 vs. ₹150–₹200 saved) |
| **Reliability & Safety** | Duplicate TMS writes / PII leaks / False promises | Non-zero (historical) | **0.0%** (strictly enforced & audited) |

---

## 4. Scope vs. Non-Scope (5-Day Pilot)

### In Scope (Delivering Friday)
* **Resilient TMS Integration:** Paginated polling (50/page) to compensate for dropped webhooks, 25 RPM priority rate-limiter, exponential backoff, `Idempotency-Key` headers, and **Read-Before-Retry** reconciliation for dropped write responses.
* **Multilingual WhatsApp-Style AI Agent:** Reason-code-specific openings; native English, Hinglish, Hindi (Devanagari), and Tamil script replies; structured extraction for `reattempt` (today to +3 days, **no Sundays**, `morning`/`afternoon`/`evening`), `address_update` (house no., landmark, and **TMS pincode serviceability check**), `prepaid` switch (TMS sends payment link), and `rto` confirmation.
* **Edge-Case & Safety Guardrails:** Mandatory customer confirmation before TMS write-back; pre-LLM PII tokenization vault (zero phone/address exposure in third-party AI logs); immediate `STOP` opt-out calling TMS opt-out endpoint; zero refund/discount/free-delivery promises; polite de-escalation on abuse (no TMS write-back); off-topic redirection; one reminder on non-reply then ops handoff.
* **Live Ops Console & Eval Harness:** Filterable queue, full chat + per-shipment audit timeline, 1-click human takeover, per-brand tone/policy config, live ROI/cost-per-rescue tracker, and automated evaluation across all 300 gold conversations.
* **Bonus Capabilities:** Live pincode serviceability check (TMS endpoint + India Post fallback), native Hindi & Tamil script support, and outbound vernacular voice call fallback for non-responders.

### Explicit Non-Scope (Deferred to Phase 2)
* Direct payment gateway processing or refund issuance (TMS owns payment link dispatch).
* Official Meta WhatsApp Business API (WABA) template approval & BSP billing integration.
* Live courier GPS tracking / dynamic route re-optimization inside the rider app.
* Enterprise SSO / multi-role RBAC for the 40-person desk.

---

## 5. Key Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| **TMS drops HTTP response after executing a write** | Naive retry double-books courier (courier penalty) | Deterministic `Idempotency-Key` + **Read-Before-Retry** (`GET` shipment state before retrying any 5xx/timeout write). |
| **Invalid or unserviceable pincode written to TMS** | TMS rejects address update; delivery fails again | Validate 6-digit format + call TMS pincode endpoint (and India Post sanity check) *in-chat* before confirmation. |
| **LLM promises discount/refund or leaks PII** | Brand bills Dellivery (historical incident); Legal breach | Pre-LLM deterministic PII vault (`<PHONE_1>`, `<ADDR_1>`) + post-LLM promise-guardrail blocking discount/refund phrasing. |
| **Sunday or >3-day slot booked by mistake** | Invalid courier dispatch; wrong reschedule | Deterministic date validator enforcing `today <= date <= today + 3 days` and auto-skipping Sundays before confirmation. |
| **Background polling exhausts 30 RPM TMS quota** | Live customer write-backs & eval hooks stall | Dual-lane token bucket capped at 25 RPM where live writes (`HIGH`) strictly preempt background polling (`LOW`). |
