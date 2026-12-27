# Dellivery NDR Rescue Pilot — Discovery & Scoping Note

- **Prepared for:** Ritu Malhotra (Head of Last-Mile Operations, Dellivery); stakeholders: Karan (TMS Engineering), Fatima (NDR Desk Lead, Gurugram)
- **Engagement:** 5-day FDE placement (historical scoping baseline; live status lives in the [capability matrix](ProductionReadiness.md#capability-matrix))

## 1. Context & Problem

- **Business context vs. synthetic dataset:** The project overview cites **~2,000 D2C brands** as Dellivery's business context. Separately, the sandbox pilot pack seeds **2,000 synthetic NDR events** (`ndr_events.jsonl`) and **300 sample conversations** (`sample_conversations.jsonl`) across a 10-brand synthetic cohort (Wakefit, Plum, boAt, Sugar Cosmetics, Mamaearth, Bewakoof, Lenskart Lite, Bombay Shaving Co, Snitch, The Souled Store).
- **Failure volume & desk:** ~**18% of COD orders** fail first attempt across five reasons (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `COD_NOT_READY`, `CUSTOMER_REFUSED`, `FUTURE_DELIVERY_REQUESTED`). A **40-person Gurugram desk** calls manually from spreadsheets, reaching **~35%**, often after RTO.
- **Core risks:** RTO freight costs **₹150–₹200** per order; legacy TMS enforces **30 RPM**, **50/page**, intermittent **5xx** errors, and courier penalties on double-booked retries; a prior desk incident offered an unauthorized **10% discount**.
- **Languages:** English, Romanized Hinglish, Devanagari Hindi, and Tamil script.

## 2. Users & 4-Week Pilot Targets

- **Users:** D2C customers (self-serve resolution in their script), Gurugram NDR desk (escalations, takeover, non-responders), Ops leadership (RTO, unit cost, brand trust), TMS engineering (quota protection, zero duplicate writes).

| Metric | Supplied Baseline | Target | Basis |
| :--- | :--- | :--- | :--- |
| Pilot COD RTO rate | 31% | **< 24%** | Client brief |
| Re-attempt delivery success | Not supplied | **> 70%** | Client brief |
| Time to first contact | Manual (~35% reach) | **< 30 min** (chat) | Client brief *(receipt-verified)* |
| Median time to resolve | Unestablished *(no numeric baseline)* | **< 2 hours** | Client brief |
| Cost per rescued shipment | Unquantified | **< ₹10** ceiling | Kickoff transcript *(₹1.50–₹3.00 is an unvalidated internal assumption)* |
| Duplicate writes / unauthorized promises / PII in AI logs | Prior write & discount incidents; PII rate unestablished | **0** | Brief & transcript *(tested protection, not an absolute guarantee)* |

## 3. Scope & Exclusions

- **In scope (5-day demo):** Paginated **Sync NDRs** (50/page, 25 RPM app cap, optional 60s poller off by default); idempotent TMS outbox with GET-before-retry reconciliation; multilingual extraction + deterministic template replies for `reattempt` (`today..+3` IST, Sundays rejected with clarification), `address_update` (6-digit + `valid` + `serviceable` pincode + city fallback/conflict check), `prepaid` link, and `rto`; mandatory confirmation; `STOP` precedence; one reminder then Ops handoff; masked audit console with takeover, per-brand action/language/opening-tone policy, metrics with explicit denominators, and 300-case replay harness. Browser Web Speech is an inbound demo (not outbound PSTN).
- **Out of scope / deferred at kickoff:** Payment processing or refunds (TMS owns payment links), approved Meta WABA templates and live handset delivery, courier GPS/rider-app display, enterprise SSO/IdP, and outbound PSTN calling.

## 4. Key Risks & Mitigations

| Risk | Mitigation |
| :--- | :--- |
| **Lost ACK after TMS write** | Stable `Idempotency-Key` + `GET` state and operation-keyed timeline check before retrying same key/payload (max 4 POSTs). |
| **Invalid/unserviceable pincode** | Require 6 digits + `valid` & `serviceable` flags; confirm shipment `address.city` fallback; clarify city conflicts. |
| **LLM promises or PII leakage** | Pre-LLM `PRIVATE{n}TOKEN` vault, static template replies, injection check, and promise filter (`safe_reply`) — tested protection, not an absolute guarantee. |
| **Invalid/Sunday reschedule** | Deterministic IST validator (`today..+3`, rejects Sundays and asks clarification rather than auto-skipping). |
| **30 RPM quota exhaustion** | Shared rolling-window limiter capped at 25 RPM, reserving 5 slots for interactive writes and reconciliation. |
