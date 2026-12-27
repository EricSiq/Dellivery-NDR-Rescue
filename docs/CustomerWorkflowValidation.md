# Customer Workflow Validation

Release acceptance evidence, bounded-memory cleanup measurements, and the 27 Dec 2026 real-browser console audit. For open external gates, see [ProductionReadiness.md](ProductionReadiness.md#capability-matrix).

---

## Current release acceptance

- **Live Render source:** `416b2b1c6321ca2d391200709afe0b5271582f20` (clean detached checkout passed **300/300** local-rules pilot cases with `working_tree_dirty: false`).
- **Strict live smoke:** Verified real Gemini provenance, confirmation, TMS reattempt, takeover silence, operator reply, handback, `STOP`/TMS opt-out, and post-`STOP` silence. **7/7** controlled delayed-response checks passed on deployed assets.
- **Broader live audit (`7/7` journeys, 22 turns):** `8` Gemini extractions, `5` local-rules fallbacks after model unavailability, `1` local safety interception; zero browser errors or horizontal overflow at `1440px` / `390px` / `320px`.
- **Outcome refresh:** `31` shipments checked, `0` errors; `2` observed RTOs, `0` delivered rescues. Correctly leaves receipt-confirmed contact at `0` and delivered-rescue cost `unavailable` where rates or deliveries are absent.
- **Sanitized artifacts (`evals/results/`):** [`customer_journeys_latest.json`](../evals/results/customer_journeys_latest.json) · [`client_metrics_latest.json`](../evals/results/client_metrics_latest.json) · [`latest_summary.json`](../evals/results/latest_summary.json) · [`resource_cleanup.json`](../evals/results/resource_cleanup.json).

> **Model availability caveat:** An earlier strict run hit model unavailability before confirmation (later rerun passed), and the broader run exercised fallback. A passing customer workflow is not a claim of uninterrupted provider access or live-model accuracy. No blind mutation or model retries were added.

> **Open external gates:** Consenting-handset/provider delivery, courier display, qualified bilingual review, invoice-backed all-in costs, and hosted multi-worker recovery remain pending. No real messaging, microphone capture, or destructive retention was enabled.

---

## Repository and memory-footprint cleanup

- **Published docs allowlist:** Maintained via `.gitignore`. Eight internal notes and fifteen superseded evaluation dumps were archived locally under ignored `.local-archive/` (Git history unchanged).
- **Cache & image hygiene:** Removed `76.62 MiB` of apparent generated cache files (physical reclamation differs due to `uv` hard links). Production Docker installs without cache and removes `uv` before finalizing the runtime image.
- **Bounded metrics aggregation (`backend/metrics.py`):** Selects only required columns, counts accepted sends in SQL, and scans event histories in batches of 64. On a synthetic 40-conversation fixture (256 KiB private payloads each), peak traced Python allocations dropped from **40.51 MiB → 0.31 MiB (99.24% reduction)** with identical counts and costs (controlled allocation benchmark, not production RSS).
- **Regression snapshot:** Prior to the voice-pipeline additions, `285` PostgreSQL tests passed with zero skips, plus Chrome workflow, 7 interaction checks, 24/24 unseen synthetic cases, Ruff, JS syntax, link check, history secret scan, auth-cache revocation, off-loop heartbeats, UTC resolution-time normalization, and Docker/PG/split-worker smokes. (Subsequent `2685ea3` passed **292** PostgreSQL 16 tests; see [ProductionReadiness.md](ProductionReadiness.md#verification-snapshot).)

---

## In-depth console audit (27 December 2026)

Covers the public synthetic demo and current application assets — not handset delivery or real customer data.

| Boundary | Reproduction and correction |
| --- | --- |
| **Repeated submit** | Rapid double-clicks sent duplicate HTTP requests. In-flight UI guards now allow one request per active action/conversation (server TMS idempotency remains a separate safeguard). |
| **Shipment switch during latency** | Late replies could appear in the next chat or erase its draft; late operator polls could cross threads. Responses now check captured auth, view generation, and conversation ID before rendering. |
| **Opening identity** | Editing the AWB during a pending start relabelled its result. The request's AWB is now captured before sending and used for its badge. |
| **Operator continuity** | Refresh cleared unfinished reply text. In-memory per-thread drafts preserve text, focus, and caret; acknowledgments cannot erase newer drafts; sign-out clears all drafts. |
| **Native Tamil cancellation** | Baseline live Gemini saw an all-placeholder message and missed return intent. Narrow non-PII cancellation vocabulary now survives masking while private values stay vaulted and regression-tested. |
| **Duplicate backend work** | Removed duplicate queued-outbound cancellation during takeover without changing suppression behavior. |

### Reproducing the audits

```bash
python -m browser_tests.live_customer_audit https://dellivery-ndr-rescue-6lww.onrender.com --execute-live --output evals/results/customer_journeys_latest.json
python -m browser_tests.client_metrics_audit https://dellivery-ndr-rescue-6lww.onrender.com --execute-live --output evals/results/client_metrics_latest.json
```

- `browser_tests/interaction_checks.py` reproduces delayed-response boundaries without external writes; `browser_tests/smoke.py` and the deployed smoke run them against real assets.
- The 7 live journeys cover English confirmation/dedup, Hinglish split slots, Hindi prepaid, Tamil return, address/pincode/city recovery, Hindi `STOP`, and malicious/refund/PII/XSS input (workflow/script checks, not human fluency assessments).
- Baseline failures remain preserved in [`customer_journeys_baseline.json`](../evals/results/customer_journeys_baseline.json) and [`customer_interactions_before.json`](../evals/results/customer_interactions_before.json). Historical source `3882248` passed 7/7 journeys (13 Gemini calls) and 279 PG tests.
- Repeated tests leave synthetic state and aged SLA timestamps in the demo; reserve fresh AWBs for presentation.
