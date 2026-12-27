# UI/UX Design & Architecture Plan — Dellivery NDR Rescue Console

> **Version:** 2.0 (Operational Paper-Technical Overhaul)  
> **Scope:** `frontend/index.html`, `frontend/style.css`, `frontend/app.js` (zero build step, served statically by FastAPI at `/ui/`)  
> **Target Environment:** Free Render Docker web service (`--workers 1`), Chromium/Edge/mobile browsers, offline-safe tests

---

## 1. Design Research & Selected `mengto/skills` Principles

The public repository [`github.com/mengto/skills`](https://github.com/mengto/skills) was analyzed to ground this console overhaul in explicit, product-specific design specifications rather than generic styling defaults. *(Note: the browser subagent's Chrome DevTools session timed out awaiting the local remote-debugging approval dialog, so the repository README, directory tree, and `SKILL.md` files were read directly from `api.github.com` / `raw.githubusercontent.com`.)*

| Skill from `mengto/skills` | Applied to Dellivery NDR Rescue |
| --- | --- |
| [`operational-enterprise-ai`](https://github.com/mengto/skills/blob/main/agent-skills/web-design/operational-enterprise-ai/SKILL.md) | Lead with system boundaries, approvals, exceptions, and rollback. Pair verified metrics (with explicit scope/denominators) with deterministic state changes. Show honest discrepancy and unverified-claim banners. No glowing AI orbs, particle backgrounds, or fake compliance badges. |
| [`light-mode-paper-technical`](https://github.com/mengto/skills/blob/main/agent-skills/web-design/light-mode-paper-technical/SKILL.md) | Warm off-white paper canvas (`#f3f2ed`) framed by a deep spruce-slate top rail (`#0f2b28`), subtle diagonal architectural texture, hairline rules (`1px solid`), crisp inner white cards, and one restrained accent color (forest teal `#136f63`). |
| [`split-layout-technical`](https://github.com/mengto/skills/blob/main/agent-skills/web-design/split-layout-technical/SKILL.md) | Dual/triple-pane operational split workspace (`Queue` · `Conversation Inspector` · `Chat Simulator`) with hairline separation, monospace technical metadata, and calm inset surfaces so operators never hunt across stacked forms. |
| [`container-lines`](https://github.com/mengto/skills/blob/main/agent-skills/web-design/container-lines/SKILL.md) | Subtle `1px` vertical guide rails at the master container edges with tiny `6px` corner registration squares (`pointer-events: none`) on the primary operational shell for measured technical precision. |
| [`number-details`](https://github.com/mengto/skills/blob/main/agent-skills/web-design/number-details/SKILL.md) | `font-variant-numeric: tabular-nums` across KPI figures, timestamps, outbox attempt counts, latencies, costs, and AWBs. Separate primary value from compact unit/basis caption; render `—` when data is unavailable (`null`). |
| [`beautiful-shadows`](https://github.com/mengto/skills/blob/main/agent-skills/web-design/beautiful-shadows/SKILL.md) | Layered neutral shadow tokens (`--shadow-sm`, `--shadow-md`) combined with `1px` crisp borders—no muddy drop shadows, colored glows, or competing elevation scales. |
| [`segmented-field-menu`](https://github.com/mengto/skills/blob/main/agent-skills/ui/segmented-field-menu/SKILL.md) | Compact dark-housing segmented navigation dock in the top bar with a pale ivory active segment, shared height, small radius, and accessible focus rings for jumping between Workspace, Metrics, Policies, and Outbox. |
| [`no-ai-design-slop`](https://github.com/mengto/skills/blob/main/agent-skills/ui/no-ai-design-slop/SKILL.md) | Reject generic purple/neon gradients, decorative SVG blobs, redundant pill clouds, or marketing hero filler. Every element serves an operational task, state, or evidence check. |
| [`animation-systems`](https://github.com/mengto/skills/blob/main/agent-skills/web-design/animation-systems/SKILL.md) | Only `transform` and `opacity` transitions (150–240ms `cubic-bezier(0.22, 1, 0.36, 1)`), subtle message entrance, calm status pulse while syncing/listening, and immediate settled state under `@media (prefers-reduced-motion: reduce)`. |

---

## 2. Current Pain Points (Baseline Audit)

Before this overhaul, `frontend/` consisted of 84 lines of HTML, 15 lines of CSS, and 331 lines of imperative JS:
1. **Unstructured JSON dumps:** Metrics, conversation events, explainability payloads, outbox rows, and AI inspector diagnostics were rendered solely as raw `<pre>` blocks.
2. **Flat visual hierarchy:** Login, sync, poller, recovery, reminders, metrics, and queue buttons sat in one vertical stack with identical teal button styling.
3. **Hidden explainability:** `/api/ops/conversations/{id}/explain` returned rich structured fields (`decision_timeline`, `policy_outcomes`, `handoff`, `outcome_provenance`) and `/api/ops/conversations/{id}/memory` existed, but the UI either dumped raw JSON or didn't expose memory inspection/deletion.
4. **No cold-start or empty-state UX:** Render free-tier wakeups (~28s) gave no calm waiting feedback; empty queue/chat/inspector showed bare text.
5. **Multilingual & mobile ergonomics:** No Devanagari/Tamil script font fallbacks, no quick-fill multilingual test chips in the simulator, and a 2-column grid forced the Inspector beneath the Queue and Simulator with awkward vertical scrolling.
6. **High-risk actions undifferentiated:** `Take over`, `Correct local synthetic booking`, `Verify corrected TMS state`, and `Simulate wrong slot` looked identical to harmless read actions.

---

## 3. Visual System & Design Tokens

### 3.1 Color Palette (Warm Paper-Technical, Single Accent)

| Token | Value | Purpose |
| --- | --- | --- |
| `--bg-paper` | `#f3f2ed` | Primary warm off-white page ground with subtle diagonal rule pattern |
| `--surface` | `#ffffff` | Crisp card and pane interior |
| `--surface-subtle` | `#faf9f5` | Inset toolbars, timeline tracks, muted wells |
| `--surface-sunken` | `#eceae3` | Inactive pills, code chips, subtle hover fills |
| `--ink` | `#162321` | Primary body copy (WCAG AAA on white) |
| `--ink-secondary` | `#475855` | Supporting metadata and captions (WCAG AA+) |
| `--ink-muted` | `#667572` | Timestamps and micro-labels |
| `--chrome` | `#0f2b28` | Deep spruce header rail & segmented nav housing |
| `--chrome-ink` | `#f4f3ef` | Text on dark chrome |
| `--line` | `rgba(22, 35, 33, 0.11)` | Default hairline border & container rails |
| `--line-strong` | `rgba(22, 35, 33, 0.22)` | Focused borders, corner squares, active dividers |
| `--accent` | `#136f63` | Primary action, active selection rail, focus ring |
| `--accent-hover` | `#0f5a50` | Primary hover state |
| `--accent-soft` | `#e4f2ef` | Selected queue item / subtle accent wash |

Semantic state tones (strictly bound to backend workflow states):
- **Resolved / Verified (`RESOLVED`, `SUCCEEDED`, `DELIVERED`):** `#116144` text on `#e6f4ee` fill
- **Review / Warning (`NEEDS_REVIEW`, `DEAD_LETTER`, `wrong_slot`, `unverified_rider_claim`):** `#92400e` text on `#fef3c7` fill
- **Takeover / Active Handoff (`HUMAN_TAKEOVER`, `AWAITING_CONFIRMATION`):** `#1e40af` text on `#e8f0fe` fill
- **Opt-Out / Error (`OPTED_OUT`, `suppressed`, `403`, failed):** `#991b1b` text on `#fee8e6` fill
- **Neutral / In Progress (`QUEUED`, `AWAITING_CUSTOMER`, `COLLECTING_DETAILS`):** `#3f504d` text on `#ecebe5` fill

### 3.2 Typography & Multilingual Script Support
- **Zero external font CDN calls:** Protects user privacy, avoids CSP/offline failures, ensures instant first paint on Render free tier, and works seamlessly in headless Playwright (`--disable-background-networking`).
- **UI Sans:** `"Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, BlinkMacSystemFont, "Nirmala UI", "Noto Sans Devanagari", "Noto Sans Tamil", sans-serif` (handles English, Hinglish, Hindi Devanagari, and Tamil cleanly).
- **Mono:** `"Cascadia Mono", "SFMono-Regular", ui-monospace, Menlo, Consolas, monospace` for AWBs, operation IDs, policy versions, timestamps, and structured JSON.
- **Scale:** Compact operational density — `11px` uppercase tracked micro-labels (`0.06em`), `12px` metadata, `13.5px` body/controls, `15px` pane titles, `22–26px` tabular KPI figures.

### 3.3 Radii, Spacing & Elevation
- **Spacing rhythm:** `4px` base grid (`4 / 8 / 12 / 16 / 20 / 24px`).
- **Radii:** Sharp-technical (`4px` badges/corners, `6px` inputs/buttons, `10px` inner cards, `12px` major workspace panes).
- **Shadows:** Neutral multi-layer `Beautiful sm` (`0 1px 1px rgba(0,0,0,0.04), 0 3px 6px -2px rgba(0,0,0,0.05)`) on panes/buttons and `Beautiful md` on elevated focus containers.

---

## 4. Information Architecture & User Flow Overhaul

### 4.1 Top Operational Shell (`<header>`)
- **Left:** Compact inline brand mark (minimal geometric parcel-check glyph, `aria-hidden`), `Dellivery` wordmark, hairline divider, and mono badge `NDR RESCUE · SANDBOX`.
- **Center/Right:** Segmented field navigation dock (`Workspace`, `Policies`, `Outbox`, `Simulator`) with active pale-ivory pill highlighting and smooth hash scrolling.
- **Far Right:** Live session badge (`Signed out` / `Connected · <user>`).

### 4.2 Operator Access & Action Strip (`#workspace`)
- Compact horizontal operator bar containing:
  - `#login` form (`Demo username`, `Demo password`, primary `Load queue` button). Credentials remain in JS memory only (never stored in `localStorage`/`sessionStorage`).
  - Honest `#status` live bar (`role="status"`, semantic tone styling for info/ok/warn/error) plus automatic **Render cold-start hint** if any API request stays pending beyond `3.5s`.
  - Grouped **Action Toolbar**:
    - Primary: `Sync NDRs` (with inline running pulse indicator)
    - Secondary: `Refresh delivery outcomes`, `Recover pending writes`, `Check reminders`
    - Toggle: `Poll every 60 seconds` (accessible checkbox styled as a clean inline toggle)
    - Filter controls: `Queue state` select (`#queue-state`) + instant client-side AWB/brand search input.

### 4.3 Verified Metrics Band
- 6–8 crisp tabular KPI cards generated directly from `/api/ops/metrics`:
  - `Contacted`, `Resolved`, `Scheduled`, `Observed Delivered`, `Delivery Rate` (terminal outcomes only), `Median 1st Contact` (`<2m` / `<30m` hint), `Opted Out`, `Est. Model Cost`.
- Every card shows explicit unit/basis text; `null` renders honestly as `—`.
- Collapsible `<details>` (`Metric basis & raw JSON`) preserves exact backend `scope`, `sla_basis`, `delivery_rate_basis`, `cost_basis`, and `<pre id="metrics">`.

### 4.4 3-Column Technical Split Workspace (`>= 1180px`)
Responsive grid: `300px` (Queue) · `minmax(0, 1.35fr)` (Inspector) · `minmax(340px, 0.95fr)` (Chat Simulator). Stacks gracefully to 2 columns (`<= 1180px`) and 1 column (`<= 860px`), cleanly readable down to `320px`.

1. **Left Pane — NDR Queue**
   - Header showing total loaded count and filter context.
   - Scrollable list of `<button>` queue rows (preserving `#queue button` exact count for tests!) showing: AWB (mono), state pill, brand, subtle chips (`Opted out`, `Unverified claim`), and event count.
   - Active selection highlighted with `--accent` left bar and `--accent-soft` fill (`aria-pressed="true"`).
   - Clean empty state guiding operator to sign in / `Load queue` / `Sync NDRs`.

2. **Center Pane — Conversation Inspector & Explainability**
   - **Summary Strip:** AWB, state badge, brand, short conversation ID, policy version badge.
   - **Structured Handoff / Discrepancy Banner** (shown when paused/needs review/opted out after `Explain decision`): plain-language reason + exact machine code (e.g. `tms_write_discrepancy`), side-by-side `Expected` vs `Observed` table, and next permitted actions.
   - **Outcome Provenance Stepper** (5 distinct steps from `docs/Explainability.md`): `Requested` → `Confirmed` → `Submitted` → `Verified` → `Delivered`, plus honest `Unverified rider claim` callout whenever `suspected_fake_attempt` is true.
   - **Grouped Action Controls:**
     - Evidence & Privacy: `Explain decision` / `Hide explanation`, `Reveal transcript` / `Hide transcript`, `View memory` / `Forget memory` (calls real `/api/ops/conversations/{id}/memory` GET/DELETE endpoints, masked workflow facts only).
     - Human Takeover: `Take over`, `Operator reply` input, `Send as operator`, `Hand back to automation`.
     - Discrepancy Recovery: `Correct local synthetic booking`, `Verify corrected TMS state`.
   - **Decision Timeline:** Visually ordered sequence with actor color dots (`tms`, `customer`, `model`, `policy`, `operator`, `system`), event label, allow-listed safe metadata pills (`date`, `slot`, `rule`, `result`, `policy_version`, `language`), and localized timestamp.
   - **Raw Event & Transcript `<details>`:** Keeps raw allow-listed JSON inspectable without crowding the main view, and keeps decrypted transcript explicitly gated behind `Reveal transcript` (`Cache-Control: no-store`).

3. **Right Pane — Live Customer Chat Simulator**
   - Start bar (`#awb` + `Start chat`, plus subtle hint when queue is loaded to pick an AWB quickly).
   - Live message stream (`#chat`, `aria-live="polite"`) styled with crisp sender labels and calm paper/teal bubbles. **Every message inside `#chat` is a `<p class="agent|customer">`** to stay aligned with automated UI checks; the empty state uses a `<div>` cleared on start.
   - Composer (`#message` + `Send` button) + `Check for operator replies` utility button.
   - Quick-insert **multilingual demo chips** (`EN Slot`, `Hinglish`, `हिंदी`, `தமிழ்`, `STOP`) that populate `#message` only—never auto-send—making live multilingual evaluation effortless.
   - Clean nested `<details>` utilities:
     - **Local fault demonstration** (`Simulate wrong slot on next reattempt`, `Simulate lost acknowledgment`, `Clear fault`)
     - **Browser voice demo** (`#consent`, `#speech-language`, `#read-aloud`, `Speak`, `#voice-status`)
     - **Behind the Scenes** (`Refresh outbox status` + structured AI call cards showing provider, model, prompt version, latency, token usage, outbox status + `<pre id="inspector">`).

### 4.5 Secondary Operational Bands (`#outbox-section` & `#policies-section`)
- **Outbox Status:** Clean structured table (`Operation`, `Conversation`, `Action`, `Status` badge) plus collapsible raw `<pre id="outbox">`.
- **Brand Policy Manager:** Grid of compact policy cards (`<form>` per brand inside `#brands`) with brand header, tone selector (`neutral`, `formal`, `friendly`), checkbox chips for allowed actions (`reattempt`, `address_update`, `prepaid`, `rto`), and `Save` button.

---

## 5. Integration with Deployment, Render Free Tier & AIML Pipeline

| Boundary | Requirement & How the UI Honors It |
| --- | --- |
| **FastAPI Static Hosting (`Dockerfile`, `backend/main.py`)** | Pure HTML/CSS/JS inside `frontend/`, mounted at `/ui/`. Zero Node/npm/bundler build stage, keeping Docker image builds fast and small on Render free tier. |
| **Render Free-Tier Cold Starts** | In-flight fetch timer shows a calm non-blocking waking message after `3.5s` so the ~28s spin-up feels intentional instead of broken. Zero background auto-polling on page load. |
| **AIML Pipeline & Diagnostics** | Surfaces real `trace_context` fields (`provider`, `model`, `prompt_version`, `latency_ms`, `tokens`, `estimated_inr`, `fallback`, `outbox`) inside **Behind the Scenes** without exposing prompts, raw PII, or fabricated confidence scores. |
| **Explainability & Memory (`docs/Explainability.md`, `docs/conversation-memory.md`)** | Renders `/explain` deterministically from recorded audit events, keeps `unverified_customer_claim` strictly labeled as unverified, and exposes `/memory` read & delete actions under Ops auth. |
| **Security & Privacy (`docs/Security.md`)** | Zero `innerHTML` with API or user strings (100% DOM APIs + `textContent`). Zero `localStorage`/`sessionStorage` credential storage. Zero external font/analytics CDNs. Transcripts fetched only on explicit click. |
| **Automated Test Compatibility** | Preserves all existing DOM IDs, button labels, `#queue button` count contract, `#chat p` bubble count contract, `#brands form` count contract, `#detail` explain/transcript text assertions, and `#inspector` status checks used by `browser_tests/smoke.py` and `browser_tests/public_voice.py`. |

---

## 6. Verification Checklist

1. `node --check frontend/app.js` passes with zero syntax errors.
2. `uv run pytest -q` passes all unit/integration tests.
3. `uv run --group browser python -m browser_tests.smoke` passes end-to-end against a live local FastAPI server with zero JS `pageerror`s.
4. `uv run python -m scripts.check_secrets` reports 0 potential issues.
5. Visual screenshot inspection via Playwright at desktop (`1440×900`), tablet (`900×900`), and mobile (`390×844`) — checking signed-out, signed-in with loaded queue, active chat + Explain decision + discrepancy banner, and Brand Policies — confirming crisp alignment, contrast, no horizontal overflow, and clean multilingual glyph rendering.

---

## 7. v2.1 Polish Pass — 26 December 2026

Following a visual and `/ponytail-audit` review of live desktop (`1440×900`) and mobile (`390×844`/`320×700`) screenshots, the layout and explainability presentation were tightened without adding dependencies or changing backend contracts:

- **Workspace-first hierarchy:** Moved the 3-column Queue / Inspector / Simulator grid above `Pilot outcomes` (`workspaceTop` dropped from `1256px` with Eval expanded to **`257px`** on `1440×900`).
- **Collapsed signed-in access bar:** Once authenticated, `#login` hides the username/password fields and shows a compact `Signed in as <user>` chip, secondary `Load queue` refresh button, and `Sign out` action (leaving `Sync NDRs` as the sole primary CTA).
- **Co-located Queue filters & sticky side panes:** Moved `#queue-state` from the top bar into the Queue pane header, added semantic left-border state accents (`HUMAN_TAKEOVER`, `OPTED_OUT`, `RESOLVED`, `AWAITING_CONFIRMATION`), fixed `1 event` pluralization, and made `.queue-pane` and `.simulator-pane` sticky (`>= 1201px`) so long timelines leave no dead whitespace.
- **Linked simulator context:** Shows `ACTIVE · <AWB>` in the simulator badge and a `Load in simulator` / `Active in simulator` button inside the inspector summary.
- **Semantic timeline & readable Eval breakdown:** Fixed misleading green dot on `write_discrepancy` (now red dot + rose card; `guardrail_override` amber), mapped raw event types to human labels (`EVENT_LABELS`), formatted `expected`/`observed` slots via `fmtSlot()`, and replaced the chip soup in **AI evaluation breakdown & guardrails** with summary badges, wrapped metadata, and inline CSS progress bars inside `.table-wrap`.
- **Live navigation & accessibility floor:** Added `IntersectionObserver` scroll-spy for `.seg-nav`, raised all CSS font sizes to **`>= 11px`** (`smallFontLeaves: 122 → 0`), increased `.chip-btn` height (`30px` desktop / `36px` mobile; `tinyBtnCount: 8 → 0`), and achieved **`0px` horizontal overflow** at `1440px`, `390px`, and `320px`.

## 8. v2.2 Audit Fixes & Executive UX Pass — 27 December 2026

Following a headless Chromium `/ponytail-audit` of commit `03c3090`:

- **Bug fixes:** Preserved UTC timezone offset on `contact_due_at` (`backend/ops.py` via `aware()` — fixes the 5.5-hour-early local SQLite deadline); added global `[hidden] { display: none !important; }` (hides `#sign-out` while signed out); auto-refreshed Queue, Inspector header, KPIs, and expanded explanations after simulator `#start`/`#send` (guarded against empty selection); completed `signOutBtn` cleanup (`seenOperatorReplies = 0`, `#sim-session-badge` → `IDLE`, `#eval-summary-details.open = false`, restored `.chat-empty`); fixed scroll-spy by observing `#workspace-grid` mapped to `workspace`; promoted `#sync` to primary only after login.
- **Clarity & hierarchy:** Allowed full wrapping on `.kpi-label`/`.kpi-hint` (zero truncated `Est. ₹ / delivered rescue` reasons on desktop or mobile); formatted confirmation JSON suffixes cleanly inside simulator `agent` bubbles (without changing backend templates/contracts); humanized `snake_case` tokens in Explainability; added **Guardrail overrides** diff rows, connected 5-step provenance checkmarks, continuous vertical timeline rail, state-prioritized loaded Queue with reason chips + relative SLA pills (`Due` / `Overdue` with IST tooltips), 2-tier KPI accenting, `32px` `.seg-link` targets, **Ready to triage** clickable empty-inspector guide, and a sticky mobile `Queue / Inspector / Chat` jump bar (`<= 820px`).
