let transactions = [];
let activeFilter = "all";
let selectedId = null;

const rows = document.getElementById("transactionRows");
const runButton = document.getElementById("runButton");
const resetButton = document.getElementById("resetButton");
const detailContent = document.getElementById("detailContent");
const emptyState = document.getElementById("emptyState");

function escapeHtml(value) {
  return String(value ?? "—")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function titleStatus(status) {
  return {
    approved: "Approved",
    denied: "Denied",
    under_investigation: "Under investigation",
    not_evaluated: "Not evaluated"
  }[status] || status;
}

function titleSource(source) {
  return {
    deterministic_policy: "Policy",
    ai_model: "AI model",
    human_analyst: "Human analyst",
    none: "—"
  }[source] || source;
}

function money(amount, currency) {
  if (amount == null) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: (currency || "usd").toUpperCase()
  }).format(amount / 100);
}

function updateCounts() {
  const counts = { approved: 0, denied: 0, under_investigation: 0 };
  transactions.forEach(item => {
    if (counts[item.status] !== undefined) counts[item.status] += 1;
  });
  document.getElementById("countTotal").textContent = transactions.length;
  document.getElementById("countApproved").textContent = counts.approved;
  document.getElementById("countDenied").textContent = counts.denied;
  document.getElementById("countReview").textContent = counts.under_investigation;
}

function renderRows() {
  const filtered = activeFilter === "all"
    ? transactions
    : transactions.filter(item => item.status === activeFilter);

  rows.innerHTML = filtered.map(item => `
    <tr data-id="${escapeHtml(item.id)}" class="${item.id === selectedId ? "selected" : ""}">
      <td><span class="linkish">${escapeHtml(item.transaction_id)}</span></td>
      <td>${escapeHtml(item.customer_id)}</td>
      <td>${escapeHtml(item.scenario_label)}</td>
      <td>${escapeHtml(money(item.amount, item.currency))}</td>
      <td><span class="badge ${escapeHtml(item.status)}">${escapeHtml(titleStatus(item.status))}</span></td>
      <td><span class="source-pill">${escapeHtml(titleSource(item.source))}</span></td>
    </tr>
  `).join("");

  rows.querySelectorAll("tr").forEach(row => {
    row.addEventListener("click", () => openTransaction(row.dataset.id));
  });
}

function listItems(items, emptyText) {
  if (!items || items.length === 0) return `<p class="muted">${escapeHtml(emptyText)}</p>`;
  return `<ul class="signal-list">${items.map(item => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`;
}

function infoCard(label, value, source) {
  return `<div class="info-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value ?? "—")}</strong><small class="provenance">${escapeHtml(source)}</small></div>`;
}

function auditList(events) {
  if (!events || events.length === 0) return '<p class="muted">No audit events yet.</p>';
  return `<ul class="signal-list">${events.map(event => `<li><strong>${escapeHtml(event.event_type)}</strong> · ${escapeHtml(event.actor)}</li>`).join("")}</ul>`;
}

async function openTransaction(id) {
  selectedId = id;
  renderRows();
  const response = await fetch(`/api/transactions/${encodeURIComponent(id)}`);
  if (!response.ok) throw new Error("Unable to load transaction");
  const item = await response.json();
  renderDetail(item);
}

function renderReviewControls(item) {
  const review = item.human_review;
  if (!review) return "";
  const resolved = review.state === "resolved";
  return `
    <section class="detail-section">
      <h4>Human review</h4>
      <p class="decision-summary">${escapeHtml(review.reason)}</p>
      ${listItems(review.requested_information, "No additional information requested.")}
      ${resolved ? `
        <p class="confidence">Resolved ${escapeHtml(review.resolution)} by ${escapeHtml(review.resolved_by)}.</p>
      ` : `
        <div class="topbar-actions" style="margin-top:14px">
          <button class="button primary" id="humanApprove">Human approve</button>
          <button class="button secondary" id="humanDeny">Human deny</button>
        </div>
        <p class="confidence">These buttons call the REST API directly. They are not MCP tools available to the AI.</p>
      `}
    </section>
  `;
}

function renderDetail(item) {
  const decision = item.decision;
  const stripe = item.stripe_snapshot || {};
  const merchant = item.merchant_context || {};
  emptyState.hidden = true;
  detailContent.hidden = false;

  detailContent.innerHTML = `
    <div class="detail-header">
      <div class="detail-header-row">
        <div>
          <h3>${escapeHtml(item.transaction_id)}</h3>
          <div class="muted">${escapeHtml(item.customer_id)} · ${escapeHtml(item.scenario_label)}</div>
        </div>
        <span class="badge ${escapeHtml(item.status)}">${escapeHtml(titleStatus(item.status))}</span>
      </div>
      ${decision ? `
        <p class="decision-summary">${escapeHtml(decision.summary)}</p>
        <div class="confidence">${Math.round(decision.confidence * 100)}% confidence · ${escapeHtml(titleSource(decision.source))}${decision.model_name ? ` · ${escapeHtml(decision.model_name)}` : ""}</div>
      ` : `<p class="decision-summary muted">Run the demo to retrieve Stripe fields and evaluate this transaction.</p>`}
    </div>

    ${decision ? `
      <section class="detail-section">
        <h4>Mismatches</h4>
        ${listItems(decision.mismatches, "No field mismatches detected.")}
      </section>
      <section class="detail-section">
        <h4>Risk factors</h4>
        ${listItems(decision.risk_factors, "No material risk factors.")}
      </section>
      <section class="detail-section">
        <h4>Mitigating factors</h4>
        ${listItems(decision.mitigating_factors, "No mitigating factors were available.")}
      </section>
      <section class="detail-section">
        <h4>Missing information</h4>
        ${listItems(decision.missing_information, "No additional information required.")}
      </section>
      <section class="detail-section">
        <h4>Recommended action</h4>
        <p class="decision-summary">${escapeHtml(decision.recommended_action)}</p>
      </section>
      <section class="detail-section">
        <h4>MCP tool calls</h4>
        ${listItems(decision.mcp_tool_calls, decision.source === "deterministic_policy" ? "No MCP call: clean payments stay on the policy path." : "No MCP calls recorded.")}
      </section>
    ` : ""}

    ${renderReviewControls(item)}

    <section class="detail-section">
      <h4>Stripe payment context</h4>
      <div class="two-col">
        ${infoCard("Requested PaymentIntent", stripe.requested_payment_intent_id, "Application request")}
        ${infoCard("Mock PaymentIntent", stripe.mock_payment_intent_id, "Stripe Mock via stripe-python")}
        ${infoCard("Amount", money(stripe.amount, stripe.currency), "Stripe Mock via stripe-python")}
        ${infoCard("Payment status", stripe.payment_status, "Stripe Mock via stripe-python")}
        ${infoCard("Card", `${stripe.card_brand || "—"} •••• ${stripe.card_last4 || "—"}`, "Stripe Mock via stripe-python")}
        ${infoCard("Card country", stripe.card_country, "Stripe Mock via stripe-python")}
        ${infoCard("Card fingerprint", stripe.card_fingerprint, "Stripe Mock via stripe-python")}
        ${infoCard("Billing country", stripe.billing_country, "Stripe Mock via stripe-python")}
        ${infoCard("Shipping country", stripe.shipping_country, "Stripe Mock via stripe-python")}
        ${infoCard("Customer email", stripe.customer_email, "Stripe Mock via stripe-python")}
      </div>
    </section>

    <section class="detail-section">
      <h4>Merchant session and account context</h4>
      <div class="two-col">
        ${infoCard("IP country", merchant.ip_country, "Merchant")}
        ${infoCard("Browser", `${merchant.browser || "—"} ${merchant.browser_version || ""}`, "Merchant")}
        ${infoCard("Platform", merchant.platform, "Merchant")}
        ${infoCard("Device", merchant.device_id, "Merchant")}
        ${infoCard("Recognized device", merchant.recognized_device ? "Yes" : "No", "Merchant history")}
        ${infoCard("MFA completed", merchant.mfa_completed ? "Yes" : "No", "Identity system")}
        ${infoCard("Recent password reset", merchant.recent_password_reset ? "Yes" : "No", "Account security")}
        ${infoCard("Known fingerprint", merchant.card_fingerprint_seen_before ? "Yes" : "No", "Merchant history")}
        ${infoCard("Account age", `${merchant.account_age_days ?? "—"} days`, "Merchant database")}
        ${infoCard("Prior successful payments", merchant.previous_successful_payments, "Merchant history")}
        ${infoCard("Travel notice", merchant.travel_notice_country, "Merchant account")}
        ${infoCard("Typical amount", money(merchant.typical_amount, stripe.currency), "Merchant history")}
      </div>
    </section>

    <section class="detail-section">
      <h4>Audit trail</h4>
      ${auditList(item.audit_events)}
    </section>

    <section class="detail-section">
      <button class="raw-toggle" id="rawToggle">Show raw record</button>
      <pre id="rawJson" hidden>${escapeHtml(JSON.stringify(item, null, 2))}</pre>
    </section>
  `;

  const rawToggle = document.getElementById("rawToggle");
  const rawJson = document.getElementById("rawJson");
  rawToggle.addEventListener("click", () => {
    rawJson.hidden = !rawJson.hidden;
    rawToggle.textContent = rawJson.hidden ? "Show raw record" : "Hide raw record";
  });

  const humanApprove = document.getElementById("humanApprove");
  const humanDeny = document.getElementById("humanDeny");
  if (humanApprove) humanApprove.addEventListener("click", () => resolveReview(item.id, "approved"));
  if (humanDeny) humanDeny.addEventListener("click", () => resolveReview(item.id, "denied"));
}

async function resolveReview(id, resolution) {
  const response = await fetch(`/api/reviews/${encodeURIComponent(id)}/resolve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      resolution,
      analyst: "beste.demo",
      note: `Resolved from the analyst dashboard as ${resolution}.`
    })
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || "Unable to resolve review");
  }
  await loadTransactions();
  await openTransaction(id);
}

async function loadTransactions() {
  const response = await fetch("/api/transactions");
  if (!response.ok) throw new Error("Unable to load transactions");
  transactions = await response.json();
  updateCounts();
  renderRows();
  if (selectedId && transactions.some(item => item.id === selectedId)) {
    await openTransaction(selectedId);
  }
}

async function runDemo() {
  document.body.classList.add("loading");
  runButton.disabled = true;
  runButton.textContent = "Running…";
  try {
    const response = await fetch("/api/demo/run", { method: "POST" });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "Demo run failed");
    }
    await loadTransactions();
    if (!selectedId && transactions[0]) await openTransaction(transactions[0].id);
  } catch (error) {
    alert(error.message);
  } finally {
    document.body.classList.remove("loading");
    runButton.disabled = false;
    runButton.textContent = "Run decisioning flow";
  }
}

async function resetDemo() {
  const response = await fetch("/api/demo/reset", { method: "POST" });
  if (!response.ok) throw new Error("Unable to reset demo");
  selectedId = null;
  emptyState.hidden = false;
  detailContent.hidden = true;
  await loadTransactions();
}

document.getElementById("filters").querySelectorAll("button").forEach(button => {
  button.addEventListener("click", () => {
    activeFilter = button.dataset.filter;
    document.querySelectorAll(".filter").forEach(item => item.classList.toggle("active", item === button));
    renderRows();
  });
});

runButton.addEventListener("click", runDemo);
resetButton.addEventListener("click", () => resetDemo().catch(error => alert(error.message)));

loadTransactions().catch(error => alert(error.message));
