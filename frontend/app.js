/* Dellivery NDR Rescue Console — zero-dependency, XSS-safe (textContent only) UI. */
const AUTO_LOGIN = "__local_auto__";
let authorization = "";

function authHeaders(extra = {}) {
  return authorization && authorization !== AUTO_LOGIN
    ? { ...extra, Authorization: authorization }
    : { ...extra };
}
let authEpoch = 0;
let loadedRows = [];
let lastPageCount = 0;
let selectedConversationId = "";
let conversationId = "";
let simAwb = "";
let seenOperatorReplies = 0;
let lastInspector = {};
const pendingOperatorSubmissions = new Map();
const operatorDrafts = new Map();
const customerRequests = new Map();
let simulatorGeneration = 0;
let startingChat = null;
let operatorPoll = null;

function simulatorIsCurrent(epoch, generation, identifier = conversationId) {
  return epoch === authEpoch && generation === simulatorGeneration && identifier === conversationId;
}

function updateSimulatorControls() {
  const signedOut = !authorization;
  document.getElementById("awb").disabled = signedOut;
  document.getElementById("message").disabled = signedOut;
  document.querySelector('#start button[type="submit"]').disabled = signedOut || Boolean(startingChat);
  document.querySelector('#send button[type="submit"]').disabled = signedOut || Boolean(startingChat || customerRequests.has(conversationId));
  document.getElementById("operator-refresh").disabled = signedOut || Boolean(operatorPoll || startingChat);
}

const statusEl = document.getElementById("status");
const statusStrip = document.getElementById("status-strip");
const connPill = document.getElementById("conn-pill");
const connLabel = document.getElementById("conn-label");
const controlBar = document.getElementById("workspace");
const sessionChip = document.getElementById("session-chip");
const signOutBtn = document.getElementById("sign-out");
const loadQueueBtn = document.getElementById("load-queue-btn");

const EVENT_LABELS = {
  ndr_ingested: "NDR ingested",
  opening: "Opening generated",
  turn: "Customer turn",
  action_proposed: "Action proposed",
  policy_outcome: "Policy check",
  guardrail_override: "Guardrail override",
  customer_confirmation: "Customer confirmed",
  write_result: "TMS write result",
  write_discrepancy: "Write discrepancy",
  correction_verified: "Correction verified",
  recovery: "Outbox recovery",
  recovery_observed: "Recovery observed",
  human_takeover: "Human takeover",
  silence_handoff: "Silence handoff",
  handback: "Handback to automation",
  opt_out_requested: "Opt-out (STOP)",
  unverified_customer_claim: "Unverified rider claim",
  operator_reply: "Operator reply",
  customer_during_takeover: "Message during takeover",
  transcript_viewed: "Transcript viewed",
};

const TOKEN_LABELS = {
  tms_write_discrepancy: "Slot mismatch in TMS",
  operator_takeover: "Operator takeover",
  no_customer_reply_after_reminder: "No reply after reminder",
  customer_opted_out: "Customer opted out (STOP)",
  write_requires_review: "Manual TMS review",
  correct_tms_booking: "Correct booking",
  verify_correction: "Verify correction",
  manual_tms_review: "Review in TMS",
  operator_reply: "Send operator reply",
  handback: "Hand back to automation",
  deterministic_guardrail_applied: "Guardrail applied",
  model_fallback: "Model fallback",
  date_window_constrained: "Date window rule",
  serviceability_rejected: "Pincode rejected",
  instruction_attack: "Instruction attack",
  discount_demand_override: "Discount/refund blocked",
  discount_demand: "Discount/refund blocked",
  language_pin: "Language pinned",
  ungrounded_slot: "Ungrounded slot",
  ungrounded_day_offset: "Ungrounded date",
};

const REASON_LABELS = {
  CUSTOMER_NOT_REACHABLE: "Unreachable",
  ADDRESS_ISSUE: "Address",
  COD_NOT_READY: "COD",
  CUSTOMER_REFUSED: "Refused",
  FUTURE_DELIVERY_REQUESTED: "Reschedule",
};

const STATE_PRIORITY = {
  HUMAN_TAKEOVER: 0,
  AWAITING_CONFIRMATION: 1,
  COLLECTING_DETAILS: 2,
  AWAITING_CUSTOMER: 3,
  QUEUED: 4,
  RESOLVED: 5,
  OPTED_OUT: 6,
};

function humanToken(raw) {
  const s = String(raw || "");
  return TOKEN_LABELS[s] || s.replace(/_/g, " ");
}

function fmtDue(iso) {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return null;
  const diffMin = Math.round((parsed.getTime() - Date.now()) / 60000);
  const abs = Math.abs(diffMin);
  const span = abs >= 120 ? Math.round(abs / 60) + "h" : abs + "m";
  return {
    text: diffMin < 0 ? "Overdue " + span : "Due " + span,
    overdue: diffMin < 0,
    urgent: diffMin >= 0 && diffMin <= 10,
    title: "Contact due " + parsed.toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) + " IST",
  };
}

function formatChatMessage(text) {
  const s = String(text ?? "");
  const split = s.indexOf(": {");
  if (split === -1 || !s.trimEnd().endsWith("}")) return s;
  const prefix = s.slice(0, split);
  try {
    const obj = JSON.parse(s.slice(split + 2));
    if (obj && typeof obj === "object") {
      if (obj.date && obj.slot) {
        return prefix + ": " + obj.date + " · " + obj.slot.charAt(0).toUpperCase() + obj.slot.slice(1);
      }
      if (obj.line1 && obj.pincode) {
        return prefix + ": " + [obj.line1, obj.landmark, obj.city, obj.pincode].filter(Boolean).join(", ");
      }
      if (obj.mode === "prepaid") return prefix + ": Switch COD to Prepaid";
      if (obj.action === "rto" || obj.reason === "Customer confirmed return") return prefix + ": Return to origin (RTO)";
    }
  } catch { /* Keep raw text if suffix is not valid JSON */ }
  return s;
}

let statusSeq = 0;

function setStatus(message, tone = "info") {
  statusSeq += 1;
  statusEl.textContent = message;
  statusStrip.dataset.tone = tone;
  return statusSeq;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function badgeTone(value) {
  const s = String(value || "").toUpperCase();
  if (s.includes("RESOLVED") || s.includes("SUCCEEDED") || s === "DELIVERED") return "badge-ok";
  if (s.includes("NEEDS_REVIEW") || s.includes("DEAD_LETTER") || s.includes("WRONG") || s.includes("DISCREPANCY")) return "badge-warn";
  if (s.includes("TAKEOVER") || s.includes("CONFIRMATION") || s === "IN_FLIGHT") return "badge-info";
  if (s.includes("OPTED_OUT") || s.includes("CANCELLED") || s.includes("FAILED") || s.includes("BLOCKED")) return "badge-bad";
  if (s.includes("QUEUED") || s.includes("AWAITING") || s.includes("COLLECTING")) return "badge-accent";
  return "";
}

function makeBadge(text, extraTone) {
  return el("span", "badge " + (extraTone || badgeTone(text)), text || "UNKNOWN");
}

function fmtTime(iso) {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return String(iso);
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function fmtNumber(value, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toFixed(digits);
}

/* Render free-tier friendly fetch helper: surfaces a calm waking hint after 3.5s. */
async function timedFetch(path, options = {}) {
  const epoch = authEpoch;
  const previousText = statusEl.textContent;
  const previousTone = statusStrip.dataset.tone || "info";
  let showedWakeHint = false;
  const timer = setTimeout(() => {
    if (epoch !== authEpoch) return;
    showedWakeHint = true;
    setStatus("Waiting for sandbox server (Render free tier may take ~30s to wake)…", "busy");
  }, 3500);
  try {
    return await fetch(path, options);
  } finally {
    clearTimeout(timer);
    if (epoch === authEpoch && showedWakeHint && statusEl.textContent.startsWith("Waiting for sandbox server")) {
      setStatus(previousText, previousTone);
    }
  }
}

async function formatHttpError(response) {
  let detail = "";
  try {
    const body = await response.json();
    if (body && typeof body.detail === "string") detail = body.detail;
  } catch { /* Non-JSON error body */ }
  return "Request failed: " + response.status + (detail ? " — " + detail : "");
}

function requireAuth() {
  if (!authorization) throw new Error("Sign in with Demo username and password first.");
}

async function load(path) {
  requireAuth();
  const epoch = authEpoch;
  const response = await timedFetch(path, { headers: authHeaders() });
  if (!response.ok) throw new Error(await formatHttpError(response));
  const data = await response.json();
  if (epoch !== authEpoch) throw new Error("Session changed.");
  return data;
}

async function post(path, body) {
  requireAuth();
  const epoch = authEpoch;
  const response = await timedFetch(path, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = new Error(await formatHttpError(response));
    error.status = response.status;
    throw error;
  }
  const data = await response.json();
  if (epoch !== authEpoch) throw new Error("Session changed.");
  return data;
}

let workspaceGeneration = 0;

async function refreshWorkspace(append = false) {
  const generation = ++workspaceGeneration;
  const epoch = authEpoch;
  const filter = document.getElementById("queue-state").value;
  const offset = append ? loadedRows.length : 0;
  const params = new URLSearchParams();
  if (filter) params.set("state", filter);
  const brand = document.getElementById("queue-brand").value;
  const reason = document.getElementById("queue-reason").value;
  const search = document.getElementById("queue-search").value.trim();
  if (brand) params.set("brand", brand);
  if (reason) params.set("reason", reason);
  if (search) params.set("search", search);
  if (document.getElementById("queue-claim-only").checked) params.set("claim_only", "true");
  if (offset) params.set("offset", String(offset));
  const query = params.toString() ? "?" + params.toString() : "";
  const results = await Promise.all([
    load("/api/ops/conversations" + query),
    ...(append ? [] : [
      load("/api/ops/poller"),
      load("/api/ops/metrics"),
      load("/api/ops/outbox"),
      load("/api/ops/eval-summary"),
    ]),
  ]).catch(error => {
    if (epoch !== authEpoch) return null;
    throw error;
  });
  if (!results || epoch !== authEpoch) return loadedRows;
  const [rows, ...workspace] = results;
  if (generation !== workspaceGeneration) return loadedRows;
  lastPageCount = rows.length;
  loadedRows = append ? [...loadedRows, ...rows.filter(r => !loadedRows.some(e => e.id === r.id))] : rows;
  document.getElementById("load-more").hidden = lastPageCount < 200;
  if (!append) {
    const [poller, metricsData, outboxRows, evalSummary] = workspace;
    document.getElementById("poller").checked = poller.enabled;
    renderMetrics(metricsData);
    renderEvalSummary(evalSummary, metricsData);
    renderOutbox(outboxRows);
  }
  await populateQueueFilters(generation);
  if (generation !== workspaceGeneration) return loadedRows;
  renderQueue();
  renderAwbSuggestions();
  return loadedRows;
}

async function refreshAndReselect(id, reopenExplain = false) {
  const generation = workspaceGeneration + 1;
  const epoch = authEpoch;
  const rows = await refreshWorkspace();
  if (!id || epoch !== authEpoch || generation !== workspaceGeneration
      || selectedConversationId !== id) return rows;
  const fresh = rows.find(r => r.id === id);
  if (fresh) {
    renderInspector(fresh);
    if (reopenExplain) {
      const btn = Array.from(document.querySelectorAll("#detail button"))
        .find(b => b.textContent === "Explain decision");
      if (btn) btn.click();
    }
  } else if (selectedConversationId === id) {
    selectedConversationId = "";
    const detail = document.getElementById("detail");
    const box = el("div", "empty-state");
    box.append(
      el("p", "empty-title", "Conversation moved out of filter"),
      el("p", "empty-copy", "Its state changed and no longer matches the active Queue state filter. Choose All states to keep viewing it.")
    );
    detail.replaceChildren(box);
  }
}

/* --- Metrics Rendering --- */
function renderMetrics(data) {
  const grid = document.getElementById("kpi-grid");
  const rate = data.observed_scheduled_delivery_rate === null || data.observed_scheduled_delivery_rate === undefined
    ? "—" : (data.observed_scheduled_delivery_rate * 100).toFixed(0) + "%";
  const contactHint = data.first_contact_samples
    ? `Simulator/queue only · ${data.first_contact_under_2min} <2m · ${data.first_contact_under_30min} <30m`
    : "Simulator/queue only · no samples";
  const receiptHint = data.receipt_contacted_shipments
    ? `${data.receipt_contact_under_30min ?? 0} <30m · median ${data.receipt_contact_median_minutes === null || data.receipt_contact_median_minutes === undefined ? "—" : fmtNumber(data.receipt_contact_median_minutes, 1) + "m"}`
    : "No provider delivery receipts";
  const costVal = data.estimated_model_inr === null || data.estimated_model_inr === undefined
    ? "unpriced" : "₹" + fmtNumber(data.estimated_model_inr, 2);
  const rescueCostMissing = data.estimated_inr_per_delivered_rescue === null || data.estimated_inr_per_delivered_rescue === undefined;
  const rescueCostVal = rescueCostMissing ? "unavailable" : "₹" + fmtNumber(data.estimated_inr_per_delivered_rescue, 2);
  const rescueCostHint = rescueCostMissing
    ? (data.delivered_rescue_cost_reason || "Missing outcome or cost inputs")
    : "Observed delivered rescues (excl. voice)";

  const cards = [
    ["Opening generated", fmtNumber(data.contacted), "Distinct AWBs · not receipt"],
    ["Receipt-confirmed contact", fmtNumber(data.receipt_contacted_shipments ?? 0), receiptHint],
    ["Resolved", fmtNumber(data.resolved), "Workflow closed"],
    ["Scheduled", fmtNumber(data.scheduled), "Reattempt verified"],
    ["Observed delivered", fmtNumber(data.observed_delivered_rescues), "TMS DELIVERED"],
    ["RTO confirmed", fmtNumber(data.observed_rto_confirmed), "TMS RTO_CONFIRMED"],
    ["Delivery rate", rate, `Of ${data.scheduled_with_terminal_outcome ?? 0} terminal scheduled (not all NDRs)`],
    ["Median opening time", data.median_first_contact_minutes === null ? "—" : fmtNumber(data.median_first_contact_minutes, 1) + "m", contactHint],
    ["Median resolve time", data.median_resolution_minutes === null ? "—" : fmtNumber(data.median_resolution_minutes, 1) + "m", "Minutes to RESOLVED"],
    ["Opted out", fmtNumber(data.opted_out), "STOP suppressed"],
    ["Est. model cost", costVal, "Model tokens only (excl. chat/voice)"],
    ["Est. ₹ / delivered rescue", rescueCostVal, rescueCostHint],
  ];

  grid.replaceChildren(...cards.map(([label, value, hint]) => {
    const card = el("div", "kpi-card");
    card.append(el("span", "kpi-label", label), el("strong", "kpi-value", value), el("span", "kpi-hint", hint));
    return card;
  }));

  const basis = document.getElementById("metrics-basis");
  basis.replaceChildren(...["scope", "sla_basis", "delivery_rate_basis", "cost_basis"]
    .filter(k => data[k]).map(k => el("li", "", data[k])));
  document.getElementById("metrics-updated").textContent = "UPDATED " + fmtTime(new Date().toISOString());
  document.getElementById("metrics").textContent = JSON.stringify(data, null, 2);
}

function renderEvalSummary(summary, liveMetrics) {
  const wrap = document.getElementById("eval-summary-wrap");
  if (!wrap) return;
  const items = [];
  const fb = liveMetrics && liveMetrics.fallback_rate !== null && liveMetrics.fallback_rate !== undefined
    ? (liveMetrics.fallback_rate * 100).toFixed(0) + "%" : "—";
  const liveHead = el("div", "eval-strip");
  liveHead.append(
    el("span", "eval-stat", "Live fallback: " + fb),
    el("span", "eval-stat", "Guardrail overrides: " + (liveMetrics ? (liveMetrics.guardrail_override_total ?? 0) : 0)),
    el("span", "eval-stat", "Discrepancies: " + (liveMetrics ? (liveMetrics.discrepancy_count ?? 0) : 0)),
  );
  if (liveMetrics && liveMetrics.provider_breakdown) {
    Object.entries(liveMetrics.provider_breakdown).forEach(([k, v]) => {
      liveHead.append(el("span", "tl-chip", k + ": " + v));
    });
  }
  items.push(
    el("p", "muted-note", "Live tenant AI telemetry (NLU turns only; deterministic confirmations excluded)."),
    liveHead,
  );

  if (!summary || !summary.available) {
    items.push(el("p", "muted-note", "No checked-in evaluation snapshot available."));
    wrap.replaceChildren(...items);
    return;
  }

  const snapFb = summary.fallback_rate !== null && summary.fallback_rate !== undefined
    ? (summary.fallback_rate * 100).toFixed(0) + "%" : "—";
  const snapHead = el("div", "eval-strip");
  const verTone = (summary.verified ?? 0) === (summary.cases ?? 0) && (summary.cases ?? 0) > 0 ? "badge-ok" : "badge-warn";
  snapHead.append(
    makeBadge((summary.verified ?? 0) + "/" + (summary.cases ?? 0) + " verified", verTone),
    el("span", "eval-stat", "Model: " + (summary.model || "—")),
    el("span", "eval-stat", "Fallback: " + snapFb),
    el("span", "eval-stat", "Errors: " + Object.values(summary.error_taxonomy || {}).reduce((a, b) => a + b, 0)),
    el("span", "eval-stat", "Exclusions: " + ((summary.exclusions || []).length)),
  );
  items.push(el("p", "muted-note", (summary.suite ? summary.suite + ". " : "")
    + (summary.warning || "Checked-in evaluation slice. Small slices carry uncertainty.")), snapHead);

  const metaLine = el("div", "muted-note mono-label",
    [summary.eval_version, "rev " + (summary.revision || "—"), summary.policy_version, summary.prompt_version]
      .filter(Boolean).join(" · "));
  items.push(metaLine);

  const overrides = Object.entries(summary.guardrail_overrides || {});
  const taxEntries = Object.entries(summary.error_taxonomy || {});
  if (overrides.length || taxEntries.length) {
    const tagRow = el("div", "tl-meta");
    overrides.forEach(([k, v]) => tagRow.append(makeBadge("override · " + k + " (" + v + ")", "badge-warn")));
    taxEntries.forEach(([k, v]) => tagRow.append(makeBadge("error · " + k + " (" + v + ")", "badge-bad")));
    items.push(tagRow);
  }

  const tableWrap = el("div", "table-wrap");
  const table = el("table", "data-table");
  const thead = el("thead");
  const hr = el("tr");
  ["Slice", "Group", "Verified", "Rate"].forEach(label => hr.append(el("th", "", label)));
  thead.append(hr);
  const tbody = el("tbody");
  for (const [label, bucketObj] of [["language", summary.by_language], ["reason", summary.by_reason], ["brand", summary.by_brand]]) {
    if (!bucketObj) continue;
    for (const [name, stats] of Object.entries(bucketObj)) {
      const tr = el("tr");
      const pct = stats.cases ? Math.round((stats.verified / stats.cases) * 100) : 0;
      const rateCell = el("td", "eval-rate-cell");
      const bar = el("span", "eval-bar");
      const fill = el("span", "eval-bar-fill");
      fill.style.width = pct + "%";
      bar.append(fill);
      rateCell.append(bar, el("span", "mono-label", pct + "%"));
      tr.append(
        el("td", "", label),
        el("td", "", name),
        el("td", "", stats.verified + "/" + stats.cases),
        rateCell,
      );
      tbody.append(tr);
    }
  }
  table.append(thead, tbody);
  tableWrap.append(table);
  items.push(tableWrap);
  wrap.replaceChildren(...items);
}

/* --- Outbox Rendering --- */
function renderOutbox(rows) {
  document.getElementById("outbox-count").textContent = rows.length + " OPS";
  document.getElementById("outbox").textContent = JSON.stringify(rows, null, 2);
  const wrap = document.getElementById("outbox-table-wrap");
  if (!rows.length) {
    wrap.replaceChildren(el("p", "muted-note", "No outbox write operations recorded yet."));
    return;
  }
  const table = el("table", "data-table");
  const thead = el("thead");
  const hr = el("tr");
  ["Operation", "Conversation", "Action", "Status"].forEach(label => hr.append(el("th", "", label)));
  thead.append(hr);
  const tbody = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    const opCell = el("td");
    opCell.append(el("code", "", row.operation));
    const convCell = el("td");
    convCell.append(el("code", "", String(row.conversation_id || "").slice(0, 10)));
    const actionCell = el("td", "", row.action);
    const statusCell = el("td");
    statusCell.append(makeBadge(row.status));
    tr.append(opCell, convCell, actionCell, statusCell);
    tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.replaceChildren(table);
}

/* --- Inspector Timeline & Explanation --- */
function fmtSlot(value) {
  if (value && typeof value === "object" && value.date && value.slot) {
    return value.date + " · " + value.slot;
  }
  return typeof value === "object" ? JSON.stringify(value) : String(value ?? "—");
}

function renderExplainPanel(data, target) {
  target.replaceChildren();
  const handoff = data.handoff || {};
  const prov = data.outcome_provenance || {};

  // Handoff / pause banner
  if (handoff.paused) {
    const isOptOut = handoff.reason === "customer_opted_out";
    const card = el("div", "insp-card " + (isOptOut ? "insp-card-bad" : "insp-card-warn"));
    const head = el("div", "pane-head-row");
    head.append(el("h3", "", "Automation paused"), makeBadge(humanToken(handoff.reason || "paused"), isOptOut ? "badge-bad" : "badge-warn"));
    card.append(head);
    if (handoff.evidence && (handoff.evidence.expected || handoff.evidence.observed)) {
      const cmp = el("div", "compare-grid");
      const exp = el("div", "compare-box");
      exp.append(el("div", "mono-label", "EXPECTED SLOT"), el("div", "", fmtSlot(handoff.evidence.expected)));
      const obs = el("div", "compare-box");
      obs.append(el("div", "mono-label", "OBSERVED IN TMS"), el("div", "", fmtSlot(handoff.evidence.observed)));
      cmp.append(exp, obs);
      card.append(cmp);
    }
    if (Array.isArray(handoff.next_permitted_actions) && handoff.next_permitted_actions.length) {
      const acts = el("div", "tl-meta");
      acts.append(el("span", "mono-label", "NEXT ACTIONS:"));
      handoff.next_permitted_actions.forEach(a => acts.append(el("span", "tl-chip", humanToken(a))));
      card.append(acts);
    }
    target.append(card);
  }

  // 5-Step Outcome Provenance Bar (docs/Explainability.md)
  const provCard = el("div", "insp-card");
  const provHead = el("div", "pane-head-row");
  provHead.append(el("h3", "", "Outcome provenance"), makeBadge(data.policy_version || "policy-v1", "badge-accent"));
  const steps = el("div", "prov-steps");
  for (const [key, label] of [
    ["requested", "Requested"],
    ["confirmed", "Confirmed"],
    ["submitted", "Submitted"],
    ["verified", "Verified"],
    ["delivered", "Delivered"],
  ]) {
    const done = Boolean(prov[key]);
    const step = el("div", "prov-step");
    step.dataset.done = done ? "true" : "false";
    step.append(el("span", "prov-step-label", label), el("span", "prov-step-state", done ? "YES" : "NO"));
    steps.append(step);
  }
  provCard.append(provHead, steps);
  if (prov.observed_tms_status) {
    const obsNote = prov.observed_at
      ? "Observed TMS status: " + prov.observed_tms_status + " (" + fmtTime(prov.observed_at) + ")"
      : "Observed TMS status: " + prov.observed_tms_status;
    provCard.append(el("div", "muted-note", obsNote));
  }
  if (prov.unverified_rider_claim) {
    const warn = el("div", "status-strip");
    warn.dataset.tone = "warn";
    warn.append(el("span", "status-dot"), el("span", "", "Unverified rider claim flagged for investigation — never treated as courier misconduct."));
    provCard.append(warn);
  }
  const snap = data.policy_snapshot;
  if (snap) {
    const pMeta = el("div", "tl-meta");
    if (snap.tone) pMeta.append(el("span", "tl-chip", "Tone: " + snap.tone));
    if (Array.isArray(snap.allowed_actions)) pMeta.append(el("span", "tl-chip", "Actions: " + snap.allowed_actions.length + " allowed"));
    if (Array.isArray(snap.allowed_languages)) pMeta.append(el("span", "tl-chip", "Languages: " + snap.allowed_languages.join(", ")));
    provCard.append(pMeta);
  }
  if (Array.isArray(handoff.uncertainty_notes) && handoff.uncertainty_notes.length) {
    const uMeta = el("div", "tl-meta");
    uMeta.append(el("span", "mono-label", "UNCERTAINTY:"));
    handoff.uncertainty_notes.forEach(note => uMeta.append(el("span", "tl-chip", humanToken(note))));
    provCard.append(uMeta);
  }
  target.append(provCard);

  if (Array.isArray(data.guardrail_overrides) && data.guardrail_overrides.length) {
    const grCard = el("div", "insp-card");
    grCard.append(el("h3", "", "Guardrail overrides (" + data.guardrail_overrides.length + ")"));
    const list = el("div", "override-list");
    for (const ov of data.guardrail_overrides) {
      const row = el("div", "override-row");
      row.append(
        makeBadge(humanToken(ov.rule || "override"), "badge-warn"),
        el("span", "tl-chip", String(ov.model_value ?? "—")),
        el("span", "override-arrow", "→"),
        makeBadge(humanToken(ov.enforced ?? "—"), "badge-ok"),
      );
      list.append(row);
    }
    grCard.append(list);
    target.append(grCard);
  }

  // Structured Decision Timeline
  const timeline = Array.isArray(data.decision_timeline) ? data.decision_timeline : [];
  if (timeline.length) {
    const tlCard = el("div", "insp-card");
    const tlCountLabel = timeline.length === 1 ? "1 event" : timeline.length + " events";
    tlCard.append(el("h3", "", "Decision timeline (" + tlCountLabel + ")"));
    const list = el("ol", "timeline");
    for (const item of timeline) {
      const li = el("li", "tl-item");
      li.dataset.event = item.event_type || "";
      li.dataset.category = item.category || "";
      const dot = el("span", "tl-dot");
      dot.dataset.actor = item.actor || "system";
      dot.dataset.category = item.category || "";
      dot.dataset.event = item.event_type || "";
      const body = el("div");
      const head = el("div", "tl-head");
      const label = EVENT_LABELS[item.event_type] || item.event_type;
      head.append(el("span", "tl-title", label), el("span", "tl-time", fmtTime(item.at)));
      const meta = el("div", "tl-meta");
      meta.append(el("span", "tl-chip", item.actor || "system"));
      for (const [k, v] of Object.entries(item)) {
        if (["event_type", "actor", "category", "at"].includes(k)) continue;
        const formatted = (k === "expected" || k === "observed") ? fmtSlot(v)
          : Array.isArray(v) ? v.join(", ")
          : typeof v === "object" ? JSON.stringify(v) : String(v);
        meta.append(el("span", "tl-chip", k + ": " + formatted));
      }
      body.append(head, meta);
      li.append(dot, body);
      list.append(li);
    }
    tlCard.append(list);
    target.append(tlCard);
  }

  // Raw JSON disclosure (preserves machine-readable payload inspection)
  const rawDetails = el("details", "subtle-details");
  rawDetails.append(el("summary", "", "Raw explanation JSON"), el("pre", "code-well", JSON.stringify(data, null, 2)));
  target.append(rawDetails);
}

function renderInspector(row) {
  const activeReply = document.querySelector('#detail input[placeholder="Operator reply"]');
  const restoreReplyFocus = selectedConversationId === row.id && document.activeElement === activeReply;
  const replySelection = restoreReplyFocus ? [activeReply.selectionStart, activeReply.selectionEnd] : null;
  selectedConversationId = row.id;
  document.querySelectorAll("#queue button").forEach(btn => {
    btn.setAttribute("aria-pressed", btn.dataset.id === row.id ? "true" : "false");
  });

  const detail = document.getElementById("detail");
  detail.replaceChildren();

  // Header summary
  const summary = el("div", "insp-summary");
  const left = el("div");
  left.append(el("div", "insp-awb", row.awb));
  const meta = el("div", "insp-meta");
  meta.append(makeBadge(row.state));
  if (row.brand) meta.append(el("span", "tl-chip", row.brand));
  if (row.suppressed) meta.append(makeBadge("OPTED_OUT", "badge-bad"));
  if (row.suspected_fake_attempt) meta.append(makeBadge("UNVERIFIED CLAIM", "badge-warn"));
  meta.append(el("span", "mono-label", "ID " + String(row.id).slice(0, 8)));
  left.append(meta);
  summary.append(left);
  const simLink = el("button", "btn btn-ghost btn-sm", simAwb === row.awb ? "Active in simulator" : "Load in simulator");
  simLink.type = "button";
  simLink.disabled = simAwb === row.awb;
  simLink.onclick = () => {
    const awbInput = document.getElementById("awb");
    awbInput.value = row.awb;
    awbInput.focus();
  };
  summary.append(simLink);
  detail.append(summary);

  // Evidence & privacy controls
  const auditCard = el("div", "insp-card");
  auditCard.append(el("h3", "", "Explainability, transcript & memory"));
  const auditRow = el("div", "insp-btn-row");
  const explainBtn = el("button", "btn btn-primary btn-sm", "Explain decision");
  explainBtn.type = "button";
  const reveal = el("button", "btn btn-secondary btn-sm", "Reveal transcript");
  reveal.type = "button";
  const memoryBtn = el("button", "btn btn-secondary btn-sm", "View memory");
  memoryBtn.type = "button";
  const forgetBtn = el("button", "btn btn-danger btn-sm", "Forget memory");
  forgetBtn.type = "button";
  auditRow.append(explainBtn, reveal, memoryBtn, forgetBtn);

  const explanationWrap = el("div", "explain-wrap");
  const transcript = el("div", "transcript-stream");
  const memoryWell = el("pre", "code-well");

  explainBtn.onclick = async () => {
    if (explanationWrap.childNodes.length) {
      explanationWrap.replaceChildren();
      explainBtn.textContent = "Explain decision";
      return;
    }
    try {
      const result = await load("/api/ops/conversations/" + row.id + "/explain");
      renderExplainPanel(result, explanationWrap);
      explainBtn.textContent = "Hide explanation";
    } catch (error) { setStatus(error.message, "error"); }
  };

  reveal.onclick = async () => {
    if (transcript.childNodes.length) {
      transcript.replaceChildren();
      reveal.textContent = "Reveal transcript";
      return;
    }
    try {
      const result = await load("/api/ops/conversations/" + row.id + "/transcript");
      if (!result.messages.length) {
        transcript.replaceChildren(el("span", "muted-note", "(no messages)"));
      } else {
        transcript.replaceChildren(...result.messages.map(m => {
          const p = el("p", "tx-bubble tx-" + (m.role || "agent"));
          p.append(el("span", "tx-role", m.role || "agent"), document.createTextNode(m.text));
          return p;
        }));
      }
      reveal.textContent = "Hide transcript";
    } catch (error) { setStatus(error.message, "error"); }
  };

  memoryBtn.onclick = async () => {
    if (memoryWell.textContent) {
      memoryWell.textContent = "";
      memoryBtn.textContent = "View memory";
      return;
    }
    try {
      const result = await load("/api/ops/conversations/" + row.id + "/memory");
      memoryWell.textContent = JSON.stringify(result, null, 2);
      memoryBtn.textContent = "Hide memory";
    } catch (error) { setStatus(error.message, "error"); }
  };

  forgetBtn.onclick = async () => {
    try {
      requireAuth();
      const response = await timedFetch("/api/ops/conversations/" + row.id + "/memory", {
        method: "DELETE", headers: authHeaders(),
      });
      if (!response.ok) throw new Error(await formatHttpError(response));
      const result = await response.json();
      memoryWell.textContent = "";
      memoryBtn.textContent = "View memory";
      setStatus("Deleted " + result.deleted + " memory entries.", "ok");
    } catch (error) { setStatus(error.message, "error"); }
  };

  auditCard.append(auditRow, explanationWrap, transcript, memoryWell);
  detail.append(auditCard);

  // Human takeover & operator reply controls (form enables Enter to send)
  const takeoverCard = el("div", "insp-card");
  takeoverCard.append(el("h3", "", "Human takeover & handback"));
  const reply = el("input");
  reply.placeholder = "Operator reply";
  reply.value = operatorDrafts.get(row.id) ?? pendingOperatorSubmissions.get(row.id)?.text ?? "";
  reply.oninput = () => operatorDrafts.set(row.id, reply.value);
  reply.setAttribute("aria-label", "Operator reply");
  const takeoverRow = el("div", "insp-btn-row");
  const takeover = el("button", "btn btn-secondary btn-sm", "Take over");
  takeover.type = "button";
  takeover.onclick = async () => {
    try {
      requireAuth();
      const wasExplained = Boolean(explanationWrap.childNodes.length);
      const response = await timedFetch("/api/ops/conversations/" + row.id + "/takeover", {
        method: "POST", headers: authHeaders(),
      });
      if (!response.ok) throw new Error(await formatHttpError(response));
      await refreshAndReselect(row.id, wasExplained);
      setStatus("Takeover active", "info");
    } catch (error) { setStatus(error.message, "error"); }
  };
  const handback = el("button", "btn btn-secondary btn-sm", "Hand back to automation");
  handback.type = "button";
  handback.onclick = async () => {
    try {
      const wasExplained = Boolean(explanationWrap.childNodes.length);
      await post("/api/ops/conversations/" + row.id + "/handback", {});
      await refreshAndReselect(row.id, wasExplained);
      setStatus("Handback complete", "ok");
    } catch (error) { setStatus(error.message, "error"); }
  };
  takeoverRow.append(takeover, handback);

  const replyForm = el("form", "reply-row");
  const deliveryStatus = el("p", "muted-note", "Delivery status unavailable.");
  const refreshDelivery = el("button", "btn btn-secondary btn-sm", "Refresh delivery status");
  refreshDelivery.type = "button";
  async function loadDeliveryStatus() {
    try {
      const messages = await load("/api/ops/conversations/" + row.id + "/message-status");
      deliveryStatus.textContent = messages.length
        ? messages.map(m => m.kind + ": " + m.status + (m.error_class ? " (" + m.error_class + ")" : "")
          + (m.next_attempt_at ? " · retry " + fmtTime(m.next_attempt_at) : "")).join(" · ") : "No provider messages queued.";
    } catch { deliveryStatus.textContent = "Delivery status unavailable."; }
  }
  refreshDelivery.onclick = loadDeliveryStatus;
  const sendReply = el("button", "btn btn-primary btn-sm", "Send as operator");
  sendReply.type = "submit";
  replyForm.onsubmit = async (event) => {
    event.preventDefault();
    if (!reply.value.trim()) {
      setStatus("Enter an operator reply first.", "warn");
      reply.focus();
      return;
    }
    try {
      let pendingSubmission = pendingOperatorSubmissions.get(row.id);
      if (pendingSubmission && pendingSubmission.text !== reply.value) {
        reply.value = pendingSubmission.text;
        setStatus("Resolve the previous submission first. Retry it with the original text.", "warn");
        return;
      }
      if (!pendingSubmission) {
        pendingSubmission = { text: reply.value, submission_id: crypto.randomUUID() };
        pendingOperatorSubmissions.set(row.id, pendingSubmission);
      }
      sendReply.disabled = true;
      await post("/api/ops/conversations/" + row.id + "/reply", pendingSubmission);
      setStatus("Operator reply recorded or queued. Check delivery status.", "info");
      await loadDeliveryStatus();
      if (reply.value === pendingSubmission.text) reply.value = "";
      if (operatorDrafts.get(row.id) === pendingSubmission.text) operatorDrafts.delete(row.id);
      const liveReply = document.querySelector('#detail input[placeholder="Operator reply"]');
      if (selectedConversationId === row.id && liveReply?.value === pendingSubmission.text) liveReply.value = "";
      pendingOperatorSubmissions.delete(row.id);
    } catch (error) {
      if ([400, 401, 403, 404, 422].includes(error.status)) pendingOperatorSubmissions.delete(row.id);
      setStatus(error.message, "error");
    }
    finally { sendReply.disabled = false; }
  };
  replyForm.append(reply, sendReply);
  takeoverCard.append(takeoverRow, replyForm, deliveryStatus, refreshDelivery);
  if (authorization) loadDeliveryStatus();
  detail.append(takeoverCard);

  // TMS Discrepancy Recovery controls
  const repairCard = el("div", "insp-card");
  repairCard.append(el("h3", "", "Discrepancy recovery"));
  const repairRow = el("div", "insp-btn-row");
  const repair = el("button", "btn btn-warn btn-sm", "Correct local synthetic booking");
  repair.type = "button";
  repair.onclick = async () => {
    try {
      setStatus((await post("/api/ops/conversations/" + row.id + "/repair-demo", {})).state, "warn");
    } catch (error) { setStatus(error.message, "error"); }
  };
  const verify = el("button", "btn btn-secondary btn-sm", "Verify corrected TMS state");
  verify.type = "button";
  verify.onclick = async () => {
    try {
      const wasExplained = Boolean(explanationWrap.childNodes.length);
      const res = await post("/api/ops/conversations/" + row.id + "/verify-correction", {});
      await refreshAndReselect(row.id, wasExplained);
      setStatus("Correction verified: " + res.state, "ok");
    } catch (error) { setStatus(error.message, "error"); }
  };
  repairRow.append(repair, verify);
  repairCard.append(repairRow);
  detail.append(repairCard);

  // Compact raw events disclosure
  const eventsDetails = el("details", "subtle-details");
  eventsDetails.append(el("summary", "", "Masked events JSON (" + (row.events?.length || 0) + ")"),
    el("pre", "code-well", JSON.stringify(row.events, null, 2)));
  detail.append(eventsDetails);
  if (restoreReplyFocus) {
    reply.focus({preventScroll: true});
    reply.setSelectionRange(...replySelection);
  }
}

async function populateQueueFilters(generation = workspaceGeneration) {
  const facets = await load("/api/ops/queue-filters");
  if (generation !== workspaceGeneration) return;
  const brandSel = document.getElementById("queue-brand");
  const reasonSel = document.getElementById("queue-reason");
  const prevBrand = brandSel.value;
  const prevReason = reasonSel.value;
  const brands = facets.brands;
  const reasons = facets.reasons;
  const allBrandsOpt = el("option", "", "All brands");
  allBrandsOpt.value = "";
  brandSel.replaceChildren(allBrandsOpt, ...brands.map(b => {
    const o = el("option", "", b); o.value = b; return o;
  }));
  brandSel.value = brands.includes(prevBrand) ? prevBrand : "";
  const allReasonsOpt = el("option", "", "All reasons");
  allReasonsOpt.value = "";
  reasonSel.replaceChildren(allReasonsOpt, ...reasons.map(r => {
    const o = el("option", "", r); o.value = r; return o;
  }));
  reasonSel.value = reasons.includes(prevReason) ? prevReason : "";
}

/* --- Queue Rendering & Client Search --- */
function renderQueue() {
  const queue = document.getElementById("queue");
  const query = document.getElementById("queue-search").value.trim().toLowerCase();
  const brandFilter = document.getElementById("queue-brand").value;
  const reasonFilter = document.getElementById("queue-reason").value;
  const claimOnly = document.getElementById("queue-claim-only").checked;
  const visible = loadedRows.filter(row => {
    if (brandFilter && row.brand !== brandFilter) return false;
    if (reasonFilter && row.reason_code !== reasonFilter) return false;
    if (claimOnly && !row.suspected_fake_attempt) return false;
    if (query && !(row.awb + " " + (row.brand || "") + " " + (row.reason_code || "") + " " + row.state).toLowerCase().includes(query)) return false;
    return true;
  }).sort((a, b) => {
    const pa = STATE_PRIORITY[a.state] ?? 4;
    const pb = STATE_PRIORITY[b.state] ?? 4;
    return pa !== pb ? pa - pb : 0;
  });

  document.getElementById("queue-count").textContent = String(visible.length);
  queue.replaceChildren();

  if (!visible.length) {
    const empty = el("div", "empty-state");
    empty.append(
      el("p", "empty-title", loadedRows.length ? "No matching rows" : "Queue is empty"),
      el("p", "empty-copy", loadedRows.length ? "Clear the search filter to see all loaded conversations." : "Click Sync NDRs to ingest open exceptions.")
    );
    queue.append(empty);
    return;
  }

  for (const row of visible) {
    const button = el("button", "queue-item");
    button.type = "button";
    button.dataset.id = row.id;
    button.dataset.state = row.state || "";
    button.setAttribute("aria-pressed", row.id === selectedConversationId ? "true" : "false");

    const top = el("div", "queue-item-top");
    top.append(el("span", "queue-awb", row.awb), makeBadge(row.state));

    const eventCount = row.events?.length || 0;
    const meta = el("div", "queue-item-meta");
    if (row.reason_code) meta.append(el("span", "tl-chip", REASON_LABELS[row.reason_code] || row.reason_code));
    if (row.brand) meta.append(el("span", "", row.brand), el("span", "", "·"));
    meta.append(el("span", "", eventCount === 1 ? "1 event" : eventCount + " events"));
    if (row.suspected_fake_attempt) meta.append(makeBadge("CLAIM", "badge-warn"));
    if (row.suppressed) meta.append(makeBadge("STOP", "badge-bad"));

    if (row.owner) meta.append(el("span", "", "Owner: " + row.owner));
    const due = row.state === "RESOLVED" || row.suppressed ? null : fmtDue(row.contact_due_at);
    if (due) {
      const pill = el("span", "sla-pill", due.text);
      pill.dataset.overdue = due.overdue ? "true" : "false";
      pill.dataset.urgent = due.urgent ? "true" : "false";
      pill.title = due.title;
      meta.append(pill);
    }
    button.append(top, meta);
    button.onclick = () => renderInspector(row);
    queue.append(button);
  }
}

function renderAwbSuggestions() {
  const host = document.getElementById("awb-suggestions");
  const picks = loadedRows.filter(r => r.state === "QUEUED" && !r.suppressed).slice(0, 3);
  host.replaceChildren(...picks.map(row => {
    const btn = el("button", "chip-btn", row.awb);
    btn.type = "button";
    btn.title = "Fill sandbox AWB " + row.awb;
    btn.onclick = () => {
      document.getElementById("awb").value = row.awb;
      document.querySelector('#start button[type="submit"]').focus();
      setStatus("Selected " + row.awb + " — click Start chat.", "info");
    };
    return btn;
  }));
}

/* --- Login / Load Queue --- */
let queueSearchTimer;
async function reloadFilteredQueue() {
  if (!authorization) return;
  try { await refreshWorkspace(); }
  catch (error) { setStatus(error.message, "error"); }
}
document.getElementById("queue-search").addEventListener("input", () => {
  clearTimeout(queueSearchTimer);
  queueSearchTimer = setTimeout(reloadFilteredQueue, 300);
});
for (const id of ["queue-brand", "queue-reason", "queue-claim-only"]) {
  document.getElementById(id).addEventListener("change", reloadFilteredQueue);
}
document.getElementById("load-more").onclick = async () => {
  try {
    const rows = await refreshWorkspace(true);
    setStatus(rows.length + " conversations loaded", "ok");
  } catch (error) { setStatus(error.message, "error"); }
};
document.getElementById("queue-state").addEventListener("change", async () => {
  if (!authorization) return;
  try {
    const rows = await refreshWorkspace();
    setStatus(rows.length + " conversations loaded", "ok");
  } catch (error) { setStatus(error.message, "error"); }
});

function setConnectedUi(connected, username = "") {
  connPill.dataset.connected = connected ? "true" : "false";
  controlBar.dataset.connected = connected ? "true" : "false";
  connLabel.textContent = connected ? "Connected · " + username : "Signed out";
  sessionChip.hidden = !connected;
  sessionChip.textContent = connected ? "Signed in as " + username : "";
  signOutBtn.hidden = !connected;
  loadQueueBtn.className = connected ? "btn btn-secondary btn-sm" : "btn btn-primary";
  const syncBtn = document.getElementById("sync");
  if (syncBtn) syncBtn.className = connected ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
  for (const id of ["sync", "refresh-outcomes", "recover", "reminders", "poller"]) {
    const node = document.getElementById(id);
    if (node) node.disabled = !connected;
  }
  for (const id of ["metrics-raw-empty", "outbox-raw-empty"]) {
    const node = document.getElementById(id);
    if (node) node.hidden = connected;
  }
  updateSimulatorControls();
}

signOutBtn.onclick = () => {
  ++authEpoch;
  ++workspaceGeneration;
  ++simulatorGeneration;
  startingChat = null;
  operatorPoll = null;
  customerRequests.clear();
  clearTimeout(queueSearchTimer);
  authorization = "";
  pendingOperatorSubmissions.clear();
  operatorDrafts.clear();
  loadedRows = [];
  selectedConversationId = "";
  conversationId = "";
  simAwb = "";
  seenOperatorReplies = 0;
  lastInspector = {};
  for (const id of ["detail", "metrics", "metrics-basis", "kpi-grid", "eval-summary-wrap",
    "outbox", "outbox-table-wrap", "chat", "inspector", "inspector-cards", "awb-suggestions", "brands"]) {
    document.getElementById(id)?.replaceChildren();
  }
  const chatEl = document.getElementById("chat");
  if (chatEl) {
    chatEl.append(el("div", "chat-empty",
      "1. Pick a sandbox AWB and click Start chat. 2. Try EN, Hinglish, HI, TA, or STOP."));
  }
  document.getElementById("sim-session-badge").textContent = "Idle";
  const evalDetails = document.getElementById("eval-summary-details");
  if (evalDetails) evalDetails.open = false;
  document.getElementById("metrics-updated").textContent = "Awaiting load";
  document.getElementById("outbox-count").textContent = "0 ops";
  for (const id of ["awb", "message", "queue-search"]) document.getElementById(id).value = "";
  document.getElementById("queue-state").selectedIndex = 0;
  document.getElementById("queue-claim-only").checked = false;
  for (const id of ["queue-brand", "queue-reason"]) {
    const select = document.getElementById(id);
    while (select && select.options.length > 1) select.remove(1);
    if (select) select.selectedIndex = 0;
  }
  document.getElementById("load-more").hidden = true;
  document.getElementById("password").value = "";
  setConnectedUi(false);
  updateSimulatorControls();
  renderQueue();
  setStatus("Signed out. Credentials cleared from browser memory.", "info");
};

document.getElementById("auth-method").addEventListener("change", (event) => {
  const bearer = event.target.value === "bearer";
  document.getElementById("username-field").hidden = bearer;
  document.getElementById("username").disabled = bearer;
  document.getElementById("credential-label").textContent = bearer ? "Access token" : "Demo password";
  const pw = document.getElementById("password");
  pw.placeholder = bearer ? "Enter bearer token" : "Enter password";
  pw.value = "";
  if (!authorization) {
    setStatus(
      bearer
        ? "Enter your production bearer token to load the NDR queue. Tokens stay in browser memory only."
        : "Enter demo Ops credentials to load the NDR queue. Credentials stay in browser memory only.",
      "info",
    );
  }
});

document.getElementById("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const epoch = ++authEpoch;
  const username = document.getElementById("username").value;
  const password = document.getElementById("password").value;
  const bearer = document.getElementById("auth-method").value === "bearer";
  authorization = bearer ? "Bearer " + password.trim() : "Basic " + btoa(Array.from(new TextEncoder().encode(username + ":" + password), b => String.fromCharCode(b)).join(""));
  try {
    const rows = await refreshWorkspace();
    if (epoch !== authEpoch) return;
    setConnectedUi(true, bearer ? "token user" : username);
    document.getElementById("password").value = "";
    setStatus(rows.length + " conversations loaded", "ok");
  } catch (error) {
    if (epoch !== authEpoch) return;
    authorization = "";
    setConnectedUi(false);
    setStatus(error.message, "error");
  }
});

/* --- Simulator Diagnostics --- */
function renderInspectorTrace(data) {
  const host = document.getElementById("inspector-cards");
  const stats = [];
  if (data.state) stats.push(["State", data.state]);
  if (data.provider) stats.push(["Provider", data.provider]);
  if (data.model) stats.push(["Model", data.model]);
  if (data.prompt_version) stats.push(["Prompt", data.prompt_version]);
  if (data.latency_ms !== undefined) stats.push(["Latency", fmtNumber(data.latency_ms) + " ms"]);
  if (data.estimated_inr !== undefined && data.estimated_inr !== null) stats.push(["Est. Cost", "₹" + fmtNumber(data.estimated_inr, 4)]);
  if (Array.isArray(data.outbox) && data.outbox.length) stats.push(["Outbox", data.outbox[0].status]);
  host.replaceChildren(...stats.map(([label, val]) => {
    const box = el("div", "trace-stat");
    box.append(el("span", "", label), el("strong", "", val));
    return box;
  }));
  document.getElementById("inspector").textContent = JSON.stringify(data, null, 2);
}

document.getElementById("refresh-inspector").onclick = async () => {
  if (!conversationId) {
    setStatus("Start a chat with a sandbox AWB first.", "warn");
    return;
  }
  try {
    const current = await load("/api/ops/simulator/" + conversationId + "/inspector-status");
    lastInspector = { ...lastInspector, ...current };
    renderInspectorTrace(lastInspector);
  } catch (error) { setStatus(error.message, "error"); }
};

/* --- Local Fault Demonstration --- */
for (const [id, fault] of [["wrong-slot", "wrong_slot"], ["lost-ack", "lost_ack"], ["clear-fault", "none"]]) {
  document.getElementById(id).onclick = async () => {
    try {
      await post("/api/ops/demo/fault", { fault });
      setStatus("Local fault: " + fault, fault === "none" ? "ok" : "warn");
    } catch (error) { setStatus(error.message, "error"); }
  };
}

/* --- Poller & Maintenance Controls --- */
document.getElementById("poller").onchange = async event => {
  try {
    const result = await post("/api/ops/poller", { enabled: event.target.checked });
    event.target.checked = result.enabled;
    setStatus(result.enabled ? "60-second polling enabled" : "Polling disabled", "info");
  } catch (error) {
    event.target.checked = !event.target.checked;
    setStatus(error.message, "error");
  }
};

document.getElementById("recover").onclick = async () => {
  try {
    const res = await post("/api/ops/recover", {});
    const parts = [
      (res.recovered ?? 0) + " recovered",
      (res.failed ?? 0) + " failed",
    ];
    if (res.stale_lease) parts.push(res.stale_lease + " stale leases");
    setStatus("Recovery complete: " + parts.join(", ") + ".", res.failed ? "warn" : "ok");
  } catch (error) { setStatus(error.message, "error"); }
};

document.getElementById("reminders").onclick = async () => {
  try {
    const res = await post("/api/ops/check-reminders", {});
    setStatus("Reminders checked: " + (res.reminded ?? 0) + " reminder events generated, " + (res.handed_off ?? 0) + " handoffs.", "ok");
  } catch (error) { setStatus(error.message, "error"); }
};

document.getElementById("refresh-outcomes").onclick = async () => {
  const btn = document.getElementById("refresh-outcomes");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    let result = await post("/api/ops/refresh-outcomes", {});
    let seq = statusSeq;
    while (result.state === "running") {
      seq = setStatus("Outcome refresh running. Checked " + result.checked + ", errors " + result.errors + ".", "busy");
      await new Promise(resolve => setTimeout(resolve, 600));
      result = await load("/api/ops/refresh-outcomes");
    }
    if (statusSeq === seq) {
      setStatus("Outcome refresh " + result.state + ". Checked " + result.checked + ", errors " + result.errors + ".",
        result.state === "complete" ? "ok" : "warn");
    }
    if (result.state === "complete") renderMetrics(await load("/api/ops/metrics"));
  } catch (error) { setStatus(error.message, "error"); }
  finally { btn.disabled = false; }
};

document.getElementById("sync").onclick = async () => {
  const btn = document.getElementById("sync");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    let result = await post("/api/ops/sync", {});
    let seq = statusSeq;
    while (result.state === "running") {
      seq = setStatus("Sync running. Processed " + result.processed + ".", "busy");
      await new Promise(resolve => setTimeout(resolve, 600));
      result = await load("/api/ops/sync");
    }
    if (result.state === "complete") await refreshWorkspace();
    if (statusSeq === seq) {
      setStatus("Sync " + result.state + ". Processed " + result.processed + ".",
        result.state === "complete" ? "ok" : "warn");
    }
  } catch (error) { setStatus(error.message, "error"); }
  finally { btn.disabled = false; }
};

/* --- Brand Policies --- */
document.getElementById("load-brands").onclick = async () => {
  try {
    const policies = await load("/api/ops/brands");
    const container = document.getElementById("brands");
    container.replaceChildren();
    for (const policy of policies) {
      const form = el("form", "brand-card");
      form.append(el("strong", "brand-card-title", policy.brand));
      const tone = el("select");
      tone.setAttribute("aria-label", "Tone for " + policy.brand);
      for (const name of ["neutral", "formal", "friendly"]) {
        const option = el("option", "", name);
        option.selected = name === policy.tone;
        tone.append(option);
      }
      form.append(tone);
      const actionsWrap = el("div", "brand-actions");
      const checks = [];
      for (const action of ["reattempt", "address_update", "prepaid", "rto"]) {
        const label = el("label", "brand-check");
        const check = el("input");
        check.type = "checkbox";
        check.checked = policy.allowed_actions.includes(action);
        label.append(check, document.createTextNode(action));
        checks.push([action, check]);
        actionsWrap.append(label);
      }
      form.append(el("span", "brand-sub-label", "Allowed actions"), actionsWrap);
      const langsWrap = el("div", "brand-actions");
      const langChecks = [];
      const currentLangs = Array.isArray(policy.allowed_languages) ? policy.allowed_languages : ["en", "hinglish", "hi", "ta"];
      for (const [code, labelText] of [["en", "EN"], ["hinglish", "Hinglish"], ["hi", "HI (हिंदी)"], ["ta", "TA (தமிழ்)"]]) {
        const label = el("label", "brand-check");
        const check = el("input");
        check.type = "checkbox";
        check.checked = currentLangs.includes(code);
        label.append(check, document.createTextNode(labelText));
        langChecks.push([code, check]);
        langsWrap.append(label);
      }
      form.append(el("span", "brand-sub-label", "Allowed languages"), langsWrap);
      const save = el("button", "btn btn-primary btn-sm", "Save");
      save.type = "submit";
      form.append(save);
      form.onsubmit = async event => {
        event.preventDefault();
        const selectedLangs = langChecks.filter(([, c]) => c.checked).map(([l]) => l);
        if (!selectedLangs.length) {
          setStatus("Select at least one allowed language for " + policy.brand + ".", "warn");
          return;
        }
        try {
          requireAuth();
          const response = await timedFetch("/api/ops/brands/" + encodeURIComponent(policy.brand), {
            method: "PUT",
            headers: authHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({
              tone: tone.value,
              allowed_actions: checks.filter(([, c]) => c.checked).map(([a]) => a),
              allowed_languages: selectedLangs,
            }),
          });
          if (!response.ok) throw new Error(await formatHttpError(response));
          setStatus("Brand policy saved", "ok");
        } catch (error) { setStatus(error.message, "error"); }
      };
      container.append(form);
    }
  } catch (error) { setStatus(error.message, "error"); }
};

/* --- Chat Simulator --- */
function bubble(text, sender) {
  const chat = document.getElementById("chat");
  const display = sender === "agent" ? formatChatMessage(text) : text;
  const line = el("p", sender, display);
  chat.append(line);
  chat.scrollTop = chat.scrollHeight;
  if (sender === "agent" && document.getElementById("read-aloud").checked && "speechSynthesis" in window) {
    const spoken = text.includes(": {") ? text.split(": {", 1)[0] : text;
    const utterance = new SpeechSynthesisUtterance(spoken);
    utterance.lang = document.getElementById("speech-language").value;
    window.speechSynthesis.speak(utterance);
  }
}

document.querySelectorAll(".chip-btn[data-sample]").forEach(btn => {
  btn.onclick = () => {
    const input = document.getElementById("message");
    input.value = btn.dataset.sample;
    input.focus();
  };
});

document.getElementById("operator-refresh").onclick = async () => {
  if (!conversationId) {
    setStatus("Start a chat with a sandbox AWB first.", "warn");
    return;
  }
  if (operatorPoll || startingChat) return;
  const token = {epoch: authEpoch, generation: simulatorGeneration, identifier: conversationId};
  operatorPoll = token;
  updateSimulatorControls();
  try {
    const result = await load("/api/ops/simulator/" + token.identifier + "/operator-messages");
    if (!simulatorIsCurrent(token.epoch, token.generation, token.identifier)) return;
    const fresh = result.messages.slice(seenOperatorReplies);
    fresh.forEach(message => bubble(message.text, "agent"));
    seenOperatorReplies = result.messages.length;
    setStatus(fresh.length ? fresh.length + " operator reply received" : "No new operator replies", "info");
  } catch (error) {
    if (simulatorIsCurrent(token.epoch, token.generation, token.identifier)) setStatus(error.message, "error");
  } finally {
    if (operatorPoll === token) operatorPoll = null;
    updateSimulatorControls();
  }
};

document.getElementById("start").onsubmit = async (event) => {
  event.preventDefault();
  if (startingChat) return;
  const requestedAwb = document.getElementById("awb").value.trim();
  const token = {epoch: authEpoch, generation: ++simulatorGeneration};
  startingChat = token;
  operatorPoll = null;
  updateSimulatorControls();
  try {
    const result = await post("/api/ops/simulator/start", { awb: requestedAwb });
    if (token.epoch !== authEpoch || token.generation !== simulatorGeneration) return;
    conversationId = result.conversation_id;
    simAwb = requestedAwb;
    seenOperatorReplies = 0;
    lastInspector = {};
    document.getElementById("chat").replaceChildren();
    result.messages.forEach(message => bubble(message.text, "agent"));
    document.getElementById("sim-session-badge").textContent = "ACTIVE · " + simAwb;
    document.getElementById("inspector-cards").replaceChildren();
    document.getElementById("inspector").textContent = "Conversation " + conversationId;
    if (authorization) {
      const wasExplained = Boolean(document.querySelector("#detail .explain-wrap")?.childNodes.length);
      refreshAndReselect(selectedConversationId, wasExplained).catch(() => {});
    }
  } catch (error) {
    if (token.epoch === authEpoch && token.generation === simulatorGeneration) setStatus(error.message, "error");
  } finally {
    if (startingChat === token) startingChat = null;
    updateSimulatorControls();
  }
};

document.getElementById("send").onsubmit = async (event) => {
  event.preventDefault();
  if (!conversationId) {
    setStatus("Start a chat with a sandbox AWB first.", "warn");
    return;
  }
  const input = document.getElementById("message");
  const text = input.value;
  if (startingChat || customerRequests.has(conversationId)) return;
  if (!text.trim()) {
    setStatus("Enter a customer message first.", "warn");
    return;
  }
  const token = {epoch: authEpoch, generation: simulatorGeneration, identifier: conversationId};
  customerRequests.set(token.identifier, token);
  updateSimulatorControls();
  try {
    const result = await post("/api/ops/simulator/" + token.identifier + "/messages", { text });
    if (!simulatorIsCurrent(token.epoch, token.generation, token.identifier)) return;
    bubble(text, "customer");
    result.messages.forEach(message => bubble(message.text, "agent"));
    if (input.value === text) input.value = "";
    lastInspector = result.inspector || {};
    renderInspectorTrace(lastInspector);
    if (authorization) {
      const wasExplained = Boolean(document.querySelector("#detail .explain-wrap")?.childNodes.length);
      refreshAndReselect(selectedConversationId, wasExplained).catch(() => {});
    }
  } catch (error) {
    if (!simulatorIsCurrent(token.epoch, token.generation, token.identifier)) return;
    if (error.status === 503 && String(error.message).includes("reconciliation")) {
      setStatus(error.message + " Click Recover pending writes to reconcile.", "warn");
      if (authorization) {
        const wasExplained = Boolean(document.querySelector("#detail .explain-wrap")?.childNodes.length);
        refreshAndReselect(selectedConversationId, wasExplained).catch(() => {});
      }
      return;
    }
    setStatus(error.message, "error");
  } finally {
    if (customerRequests.get(token.identifier) === token) customerRequests.delete(token.identifier);
    updateSimulatorControls();
  }
};

/* --- Voice Demo (consent & continuous eligibility gated) --- */
document.getElementById("listen").onclick = async () => {
  const voiceStatus = document.getElementById("voice-status");
  if (!document.getElementById("consent").checked || !conversationId) {
    voiceStatus.textContent = "Start a conversation and consent first.";
    return;
  }
  const voiceConversation = conversationId;
  try {
    const eligibility = await load("/api/ops/simulator/" + voiceConversation + "/voice-eligibility");
    if (!eligibility.eligible) {
      voiceStatus.textContent = "Voice is unavailable for this conversation.";
      return;
    }
  } catch (error) {
    voiceStatus.textContent = "Could not verify voice eligibility.";
    return;
  }
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    voiceStatus.textContent = "Speech recognition is unavailable in this browser.";
    return;
  }
  const recognition = new SpeechRecognition();
  recognition.lang = document.getElementById("speech-language").value;
  recognition.interimResults = false;
  recognition.onstart = () => { voiceStatus.textContent = "Listening…"; };
  let eligibilityTimer;
  const cleanup = () => clearInterval(eligibilityTimer);
  recognition.onend = cleanup;
  recognition.onerror = () => {
    cleanup();
    voiceStatus.textContent = "Microphone or speech service unavailable.";
  };
  recognition.onresult = async () => {
    cleanup();
    try {
      const eligibility = await load("/api/ops/simulator/" + voiceConversation + "/voice-eligibility");
      if (!eligibility.eligible || voiceConversation !== conversationId) {
        voiceStatus.textContent = "Voice is unavailable for this conversation.";
        return;
      }
      document.getElementById("message").value = recognition.results[0][0].transcript;
      voiceStatus.textContent = "Review the transcript and send it through the chat.";
    } catch (error) {
      voiceStatus.textContent = "Could not verify voice eligibility.";
    }
  };
  try {
    recognition.start();
    eligibilityTimer = setInterval(async () => {
      try {
        const state = await load("/api/ops/simulator/" + voiceConversation + "/voice-eligibility");
        if (state.eligible && voiceConversation === conversationId && document.getElementById("consent").checked) return;
      } catch (error) { /* Stop listening if eligibility cannot be verified. */ }
      cleanup();
      recognition.abort();
      voiceStatus.textContent = "Voice is unavailable for this conversation.";
    }, 3000);
  } catch (error) {
    voiceStatus.textContent = "Microphone or speech service unavailable.";
  }
};

function demoShipment(rows, reason) {
  return rows.find(row => row.reason_code === reason && !row.suppressed
    && ["QUEUED", "AWAITING_CUSTOMER"].includes(row.state));
}

document.querySelectorAll(".guide-card[data-demo-reason]").forEach(btn => {
  btn.onclick = () => {
    if (!authorization) {
      document.getElementById("password").focus();
      setStatus("Sign in and sync NDRs with Load queue first to load scenarios.", "info");
      return;
    }
    const row = demoShipment(loadedRows, btn.dataset.demoReason);
    if (!row) {
      setStatus("Sync NDRs, clear filters, or load more to find an untouched shipment for this scenario.", "info");
      return;
    }
    const input = document.getElementById("awb");
    input.value = row.awb;
    renderInspector(row);
    document.querySelector('#start button[type="submit"]').focus();
    setStatus("Selected " + row.awb + " — click Start chat.", "info");
  };
});

document.querySelectorAll(".mobile-pane-tab[data-target]").forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll(".mobile-pane-tab[data-target]").forEach(other => {
      other.setAttribute("aria-pressed", other === btn ? "true" : "false");
    });
    document.getElementById(btn.dataset.target)?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
});

/* --- Segmented Navigation Active State + Scroll Spy + Auto-Open Details --- */
const segLinks = Array.from(document.querySelectorAll(".seg-link"));
function setActiveNav(targetId) {
  const mapped = targetId === "workspace-grid" ? "workspace" : targetId;
  segLinks.forEach(other => {
    if ((other.getAttribute("href") || "") === "#" + mapped) other.setAttribute("aria-current", "location");
    else other.removeAttribute("aria-current");
  });
}
segLinks.forEach(link => {
  link.addEventListener("click", () => {
    const targetId = (link.getAttribute("href") || "").replace(/^#/, "");
    setActiveNav(targetId);
    const section = targetId ? document.getElementById(targetId) : null;
    const details = section ? section.querySelector("details.section-details") : null;
    if (details) details.open = true;
  });
});
if ("IntersectionObserver" in window) {
  const observer = new IntersectionObserver(entries => {
    const visible = entries.filter(e => e.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio);
    if (visible.length) setActiveNav(visible[0].target.id);
  }, { rootMargin: "-15% 0px -55% 0px", threshold: [0.05, 0.25, 0.5] });
  ["workspace", "workspace-grid", "metrics-section", "outbox-section", "policies-section"].forEach(id => {
    const node = document.getElementById(id);
    if (node) observer.observe(node);
  });
}

(async function initUiMode() {
  try {
    const response = await fetch("/api/ops/ui-mode");
    if (!response.ok) return;
    const mode = await response.json();
    if (!mode || !mode.auto_login || authorization) return;
    const epoch = ++authEpoch;
    authorization = AUTO_LOGIN;
    const rows = await refreshWorkspace();
    if (epoch !== authEpoch) return;
    setConnectedUi(true, "sandbox demo");
    setStatus(rows.length + " conversations loaded", "ok");
  } catch (error) {
    if (authorization === AUTO_LOGIN) {
      authorization = "";
      setConnectedUi(false);
    }
  }
})();
