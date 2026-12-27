# Judge walkthrough

Use the [live console](https://dellivery-ndr-rescue-6lww.onrender.com/ui/) with the
disposable demo login supplied in the submission form. Keep credentials in the
approved submission channel. Use synthetic shipments and the simulator.

1. Load the queue and open a shipment. Show its reason, contact deadline and
   audit timeline.
2. Start a chat for a synthetic AWB. Request a valid delivery day and slot.
   Review the proposed date, then confirm. Show the TMS result and outbox.
3. Take over a conversation in the queue and send an operator reply. Show the
   recorded reply and its actual delivery status. The simulator does not prove
   handset delivery.
4. Send STOP in the simulator. Show suppression and explain the single
   acknowledgment and TMS opt-out.
5. Open metrics. Distinguish scheduled reattempts from observed deliveries,
   and estimated costs from invoices.
6. For the wrong-slot exercise, use the local demo fault control and a fresh
   synthetic shipment. Show the discrepancy and human takeover, correct the
   synthetic booking, then verify the correction. Keep this exercise local
   when the hosted TMS does not support the fault control.

## Questions and rollout

The pilot uses on-demand sync, one reminder, deterministic policy checks and
bounded TMS retries. Real handset delivery and courier display require client
acceptance. The four-week targets require mature outcomes.

For Week 1, agree the pilot COD cohort with Ritu, record first-contact receipt
times, terminal outcomes, channel invoices and model costs. Review daily
exceptions with Fatima. Compare mature cohort RTO against the agreed baseline,
track delivered reattempts among terminal reattempts, and report median
resolution time and cost per observed delivered rescue with denominators.
Pause outreach on suppression or duplicate-write anomalies.

## Acceptance mapping

The supplied pack contains the client brief and kickoff transcript. The
repository discovery note records the delivery milestones. The pack does not
include a separate scored rubric.

| Requirement | Demonstration | Evidence |
| --- | --- | --- |
| Timely contact and queue | Sync NDRs and show deadlines | Receipt metrics require real provider evidence |
| Multilingual rescue | Show a native script and a Hinglish request | Local replay and live model study |
| Address and serviceability | Enter an invalid pin, then correct it | Pincode validation and city fallback |
| Safe write-back | Confirm a proposal and inspect its outbox | TMS timeline and stable operation key |
| STOP and privacy | Show suppression and masked inspector | Automated safety and webhook tests |
| Desk control | Take over, reply and hand back | Operator audit and submission identifier |
| Economics | Show cost and outcome denominators | Estimates and cohort maturity remain explicit |
| Bonus voice | Demonstrate browser consent and speech UI | Real microphone and speech availability depend on browser |
