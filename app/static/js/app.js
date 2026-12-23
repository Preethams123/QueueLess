const serviceSelect = document.getElementById("service-select");
const filterSelect = document.getElementById("filter-service");
const joinForm = document.getElementById("join-form");
const joinBtn = document.getElementById("join-btn");
const issuedBanner = document.getElementById("issued-ticket");
const errorBanner = document.getElementById("form-error");
const staffMessage = document.getElementById("staff-message");
const servingList = document.getElementById("serving-list");
const waitingList = document.getElementById("waiting-list");
const servingCountLabel = document.getElementById("serving-count-label");
const waitingCountLabel = document.getElementById("waiting-count-label");
const historyList = document.getElementById("history-list");
const historyCountLabel = document.getElementById("history-count-label");
const historySummaryLine = document.getElementById("history-summary-line");
const clearHistoryBtn = document.getElementById("clear-history-btn");
const historySearch = document.getElementById("history-search");
const historyStatus = document.getElementById("history-status");
const historyScope = document.getElementById("history-scope");
const prioritySelect = document.getElementById("priority-select");
const addServiceForm = document.getElementById("add-service-form");
const serviceFormMsg = document.getElementById("service-form-msg");
const refreshBtn = document.getElementById("refresh-btn");
const callNextBtn = document.getElementById("call-next-btn");
const counterInput = document.getElementById("counter-label");
const healthPill = document.getElementById("health-pill");
const healthText = document.getElementById("health-text");

const myTicketCard = document.getElementById("my-ticket-card");
const stubTokenNumber = document.getElementById("stub-token-number");
const stubStatusBadge = document.getElementById("stub-status-badge");
const stubService = document.getElementById("stub-service");
const stubPositionLabel = document.getElementById("stub-position-label");
const stubPosition = document.getElementById("stub-position");
const stubWaitLabel = document.getElementById("stub-wait-label");
const stubWait = document.getElementById("stub-wait");
const leaveQueueBtn = document.getElementById("leave-queue-btn");
const dismissStubBtn = document.getElementById("dismiss-stub-btn");

const lookupForm = document.getElementById("lookup-form");
const lookupInput = document.getElementById("lookup-input");
const lookupResult = document.getElementById("lookup-result");

const STORAGE_KEY = "queueless_active_ticket_v1";
const isStaff = () => document.body.dataset.staff === "true";
let loadedServices = [];

function showBanner(el, text) {
  if (!el) return;
  el.textContent = text;
  el.classList.remove("hidden");
}

function hideBanner(el) {
  if (!el) return;
  el.classList.add("hidden");
  el.textContent = "";
}

function getSavedTicket() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function saveTicket(id, receiptToken) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ id, receiptToken }));
  } catch {
    // Ignore storage unavailability.
  }
}

function clearSavedTicket() {
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Ignore storage unavailability.
  }
}

function formatStatusLabel(status) {
  const labels = {
    waiting: "Waiting",
    serving: "Now serving",
    completed: "Completed",
    cancelled: "Cancelled",
  };
  return labels[status] || status;
}

function formatShortTime(isoString) {
  if (!isoString) return "";
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

async function fetchHealth() {
  try {
    const res = await fetch("/health");
    const data = await res.json();
    healthPill.classList.remove("healthy", "unhealthy");
    if (res.ok && data.status === "healthy") {
      healthPill.classList.add("healthy");
      healthText.textContent = "Connected";
    } else {
      healthPill.classList.add("unhealthy");
      healthText.textContent = "Database unavailable";
    }
  } catch {
    healthPill.classList.remove("healthy");
    healthPill.classList.add("unhealthy");
    healthText.textContent = "Offline";
  }
}

function setServiceFallbackOption(label) {
  serviceSelect.innerHTML = "";
  const opt = document.createElement("option");
  opt.value = "";
  opt.textContent = label;
  opt.defaultSelected = true;
  serviceSelect.appendChild(opt);
  serviceSelect.disabled = true;
  if (joinBtn) joinBtn.disabled = true;
}

async function loadServices() {
  try {
    const res = await fetch("/api/services");
    if (!res.ok) {
      if (loadedServices.length === 0) {
        setServiceFallbackOption("Clinics unavailable");
      }
      return;
    }
    const data = await res.json();
    const services = data.services || [];

    if (services.length === 0) {
      loadedServices = [];
      setServiceFallbackOption("No clinics configured");
      filterSelect.innerHTML = '<option value="">All desks</option>';
      return;
    }

    loadedServices = services;
    serviceSelect.disabled = false;
    if (joinBtn) joinBtn.disabled = false;

    const previousSelected = serviceSelect.value;
    const previousFilter = filterSelect.value;

    serviceSelect.innerHTML = "";
    filterSelect.innerHTML = '<option value="">All desks</option>';

    services.forEach((svc, idx) => {
      const opt = document.createElement("option");
      opt.value = svc.code;
      opt.textContent = `${svc.name} (${svc.waiting_count} waiting)`;
      opt.defaultSelected = idx === 0;
      serviceSelect.appendChild(opt);

      const filterOpt = document.createElement("option");
      filterOpt.value = svc.code;
      filterOpt.textContent = svc.name;
      filterSelect.appendChild(filterOpt);
    });

    if (previousSelected && services.some((s) => s.code === previousSelected)) {
      serviceSelect.value = previousSelected;
    }
    if (previousFilter && services.some((s) => s.code === previousFilter)) {
      filterSelect.value = previousFilter;
    }
  } catch {
    if (loadedServices.length === 0) {
      setServiceFallbackOption("Clinics unavailable");
    }
  }
}

function createPriorityBadge(priority) {
  if (!priority || priority === "routine") return null;
  const badge = document.createElement("span");
  badge.className = `triage-badge ${priority}`;
  badge.textContent = priority === "urgent" ? "Urgent" : "Priority";
  return badge;
}

function renderServingCard(ticket) {
  const li = document.createElement("li");
  li.className = "serving-card";

  const head = document.createElement("div");
  head.className = "serving-card-head";

  const titleRow = document.createElement("div");
  titleRow.className = "serving-title-row";

  const tokenEl = document.createElement("div");
  tokenEl.className = "serving-token mono";
  tokenEl.textContent = ticket.token_number;
  titleRow.appendChild(tokenEl);

  const pBadge = createPriorityBadge(ticket.priority);
  if (pBadge) titleRow.appendChild(pBadge);

  const counterTag = document.createElement("span");
  counterTag.className = "serving-counter-tag";
  counterTag.textContent = ticket.counter_label || "Consultation 1";

  head.append(titleRow, counterTag);
  li.appendChild(head);

  if (ticket.customer_name) {
    const visitor = document.createElement("div");
    visitor.className = "serving-visitor";
    visitor.textContent = ticket.patient_age
      ? `${ticket.customer_name} (${ticket.patient_age})`
      : ticket.customer_name;
    li.appendChild(visitor);
  }

  const meta = document.createElement("div");
  meta.className = "serving-meta";
  meta.textContent = ticket.handled_by
    ? `${ticket.service_name} · ${ticket.handled_by}`
    : ticket.service_name;
  li.appendChild(meta);

  if (ticket.notes) {
    const notes = document.createElement("div");
    notes.className = "serving-notes";
    notes.textContent = ticket.notes;
    li.appendChild(notes);
  }

  if (isStaff()) {
    const actions = document.createElement("div");
    actions.className = "serving-actions";

    const completeBtn = document.createElement("button");
    completeBtn.type = "button";
    completeBtn.className = "btn btn-sm btn-complete";
    completeBtn.textContent = "Complete";
    completeBtn.addEventListener("click", () => updateTicket(ticket.id, "completed"));

    const returnBtn = document.createElement("button");
    returnBtn.type = "button";
    returnBtn.className = "btn btn-sm btn-ghost";
    returnBtn.textContent = "Return";
    returnBtn.addEventListener("click", () => updateTicket(ticket.id, "waiting"));

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-sm btn-cancel";
    cancelBtn.textContent = "Cancel";
    cancelBtn.addEventListener("click", () => updateTicket(ticket.id, "cancelled"));

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn btn-sm btn-cancel";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", () => deleteTicket(ticket.id));

    actions.append(completeBtn, returnBtn, cancelBtn, removeBtn);
    li.appendChild(actions);
  }

  return li;
}

function renderWaitingRow(ticket) {
  const li = document.createElement("li");
  li.className = "ledger-row";

  const main = document.createElement("div");
  main.className = "ledger-main";

  const tokenChip = document.createElement("span");
  tokenChip.className = "token-chip mono";
  tokenChip.textContent = ticket.token_number;

  const info = document.createElement("div");
  info.className = "ledger-info";

  const titleRow = document.createElement("div");
  titleRow.className = "ledger-title-row";

  const primary = document.createElement("span");
  primary.className = "ledger-primary";
  const nameWithAge = ticket.customer_name
    ? ticket.patient_age
      ? `${ticket.customer_name} (${ticket.patient_age})`
      : ticket.customer_name
    : "";
  primary.textContent = nameWithAge ? `${nameWithAge} · ${ticket.service_name}` : ticket.service_name;
  titleRow.appendChild(primary);

  const pBadge = createPriorityBadge(ticket.priority);
  if (pBadge) titleRow.appendChild(pBadge);

  const meta = document.createElement("div");
  meta.className = "ledger-meta";
  meta.textContent = ticket.notes
    ? `Position #${ticket.position} · ${ticket.notes}`
    : `Position #${ticket.position}`;

  info.append(titleRow, meta);
  main.append(tokenChip, info);

  const right = document.createElement("div");
  right.className = "ledger-right";

  const waitEl = document.createElement("span");
  waitEl.className = "muted-label mono";
  waitEl.textContent = `~${ticket.estimated_wait_minutes} min`;
  right.appendChild(waitEl);

  if (isStaff()) {
    const callBtn = document.createElement("button");
    callBtn.type = "button";
    callBtn.className = "btn btn-sm btn-secondary";
    callBtn.textContent = "Call";
    callBtn.addEventListener("click", () =>
      updateTicket(ticket.id, "serving", counterInput?.value.trim() || "Consultation 1")
    );
    right.appendChild(callBtn);

    if (ticket.priority !== "urgent") {
      const urgentBtn = document.createElement("button");
      urgentBtn.type = "button";
      urgentBtn.className = "btn btn-sm btn-ghost";
      urgentBtn.textContent = "Urgent";
      urgentBtn.addEventListener("click", () =>
        updateTicket(ticket.id, "waiting", null, "urgent")
      );
      right.appendChild(urgentBtn);
    }

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-sm btn-cancel";
    cancelBtn.textContent = "Cancel";
    cancelBtn.addEventListener("click", () => updateTicket(ticket.id, "cancelled"));
    right.appendChild(cancelBtn);
  }

  li.append(main, right);
  return li;
}

function renderHistoryRow(ticket) {
  const li = document.createElement("li");
  li.className = "ledger-row";

  const main = document.createElement("div");
  main.className = "ledger-main";

  const tokenChip = document.createElement("span");
  tokenChip.className = "token-chip mono";
  tokenChip.textContent = ticket.token_number;

  const info = document.createElement("div");
  info.className = "ledger-info";

  const primary = document.createElement("div");
  primary.className = "ledger-primary";
  primary.textContent = [ticket.customer_name, ticket.service_name].filter(Boolean).join(" · ");

  const parts = [];
  const checkedIn = formatShortTime(ticket.created_at);
  if (checkedIn) parts.push(`In ${checkedIn}`);
  if (ticket.wait_minutes !== null && ticket.wait_minutes !== undefined) {
    parts.push(`Wait ${ticket.wait_minutes}m`);
  }
  if (ticket.service_minutes !== null && ticket.service_minutes !== undefined) {
    parts.push(`Consult ${ticket.service_minutes}m`);
  }
  if (ticket.counter_label) parts.push(ticket.counter_label);
  if (ticket.handled_by) parts.push(ticket.handled_by);

  const meta = document.createElement("div");
  meta.className = "ledger-meta";
  meta.textContent = parts.join(" · ") || formatStatusLabel(ticket.status);

  info.append(primary, meta);

  if (ticket.notes || ticket.contact) {
    const detail = document.createElement("div");
    detail.className = "ledger-meta";
    detail.textContent = [ticket.notes, ticket.contact].filter(Boolean).join(" · ");
    info.appendChild(detail);
  }

  main.append(tokenChip, info);

  const right = document.createElement("div");
  right.className = "ledger-right";

  const badge = document.createElement("span");
  badge.className = `status-tag ${ticket.status}`;
  badge.textContent = formatStatusLabel(ticket.status);
  right.appendChild(badge);

  if (isStaff()) {
    const restoreBtn = document.createElement("button");
    restoreBtn.type = "button";
    restoreBtn.className = "btn btn-sm btn-secondary";
    restoreBtn.textContent = "Restore";
    restoreBtn.addEventListener("click", () => updateTicket(ticket.id, "waiting"));

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn btn-sm btn-cancel";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", () => deleteTicket(ticket.id));
    right.append(restoreBtn, removeBtn);
  }

  li.append(main, right);
  return li;
}

async function loadQueue() {
  try {
    const service = filterSelect.value;
    const query = service ? `?service=${encodeURIComponent(service)}` : "";
    const res = await fetch(`/api/queue${query}`);
    if (!res.ok) return;
    const data = await res.json();

    const stats = data.stats || {};
    document.getElementById("stat-waiting").textContent = stats.total_waiting ?? 0;
    document.getElementById("stat-serving").textContent = stats.total_serving ?? 0;
    document.getElementById("stat-completed").textContent = stats.completed_today ?? 0;

    const tickets = data.tickets || [];
    const serving = tickets.filter((t) => t.status === "serving");
    const waiting = tickets.filter((t) => t.status === "waiting");

    servingCountLabel.textContent = `${serving.length} active`;
    waitingCountLabel.textContent = `${waiting.length} waiting`;

    servingList.innerHTML = "";
    waitingList.innerHTML = "";

    if (serving.length === 0) {
      servingList.innerHTML = '<li class="empty-state">No patient currently in consultation</li>';
    } else {
      serving.forEach((t) => servingList.appendChild(renderServingCard(t)));
    }

    if (waiting.length === 0) {
      waitingList.innerHTML = '<li class="empty-state">No patients waiting</li>';
    } else {
      waiting.forEach((t) => waitingList.appendChild(renderWaitingRow(t)));
    }
  } catch {
    // Keep existing board state on transient errors.
  }
}

async function loadHistory() {
  if (!isStaff() || !historyList) return;
  try {
    const params = new URLSearchParams({ limit: "25" });
    if (filterSelect.value) params.set("service", filterSelect.value);
    if (historyStatus?.value && historyStatus.value !== "all") params.set("status", historyStatus.value);
    if (historyScope?.value) params.set("scope", historyScope.value);
    if (historySearch?.value.trim()) params.set("q", historySearch.value.trim());

    const res = await fetch(`/api/queue/history?${params.toString()}`);
    if (!res.ok) return;
    const data = await res.json();
    const tickets = data.tickets || [];
    const summary = data.summary || {};

    historyCountLabel.textContent = `${tickets.length} ${tickets.length === 1 ? "visit" : "visits"}`;
    if (historySummaryLine) {
      historySummaryLine.textContent =
        `${summary.total_completed ?? 0} completed · ${summary.total_cancelled ?? 0} cancelled · ` +
        `Avg wait ${summary.avg_wait_minutes ?? 0}m · Avg consult ${summary.avg_service_minutes ?? 0}m`;
    }

    if (clearHistoryBtn) {
      clearHistoryBtn.classList.toggle("hidden", tickets.length === 0);
    }
    historyList.innerHTML = "";
    if (tickets.length === 0) {
      historyList.innerHTML = '<li class="empty-state">No matching patient visits</li>';
    } else {
      tickets.forEach((t) => historyList.appendChild(renderHistoryRow(t)));
    }
  } catch {
    // Keep existing history state on transient errors.
  }
}

function renderStub(ticket) {
  if (!myTicketCard) return;
  myTicketCard.classList.remove("hidden");
  stubTokenNumber.textContent = ticket.token_number;
  stubStatusBadge.textContent = formatStatusLabel(ticket.status);
  stubStatusBadge.className = `status-tag ${ticket.status}`;
  stubService.textContent = ticket.service_name;

  if (ticket.status === "waiting") {
    stubPositionLabel.textContent = "Position";
    stubPosition.textContent = `#${ticket.position}`;
    stubWaitLabel.textContent = "Est. wait";
    stubWait.textContent = `~${ticket.estimated_wait_minutes} min`;
    leaveQueueBtn.classList.remove("hidden");
  } else if (ticket.status === "serving") {
    stubPositionLabel.textContent = "Room";
    stubPosition.textContent = ticket.counter_label || "Consultation 1";
    stubWaitLabel.textContent = "Status";
    stubWait.textContent = "Proceed now";
    leaveQueueBtn.classList.add("hidden");
  } else {
    stubPositionLabel.textContent = "Room";
    stubPosition.textContent = ticket.counter_label || "—";
    stubWaitLabel.textContent = "Status";
    stubWait.textContent = formatStatusLabel(ticket.status);
    leaveQueueBtn.classList.add("hidden");
  }
}

async function syncSavedTicket() {
  const saved = getSavedTicket();
  if (!saved || !saved.id) {
    myTicketCard?.classList.add("hidden");
    return;
  }

  try {
    const query = saved.receiptToken
      ? `?receipt_token=${encodeURIComponent(saved.receiptToken)}`
      : "";
    const res = await fetch(`/api/tickets/${saved.id}${query}`);
    if (res.status === 404) {
      clearSavedTicket();
      myTicketCard?.classList.add("hidden");
      return;
    }
    if (!res.ok) return;
    const data = await res.json();
    if (data.ticket) renderStub(data.ticket);
  } catch {
    // Keep last visible stub state.
  }
}

async function refreshAll() {
  await Promise.allSettled([
    fetchHealth(),
    loadServices(),
    loadQueue(),
    loadHistory(),
    syncSavedTicket(),
  ]);
}

async function updateTicket(ticketId, status, counterLabel, priority) {
  hideBanner(staffMessage);
  const body = { status };
  if (counterLabel) body.counter_label = counterLabel;
  if (priority) body.priority = priority;

  const res = await fetch(`/api/queue/${ticketId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (res.ok) {
    const note = priority ? `priority ${priority}` : status;
    showBanner(staffMessage, `Token ${data.ticket.token_number} updated (${note})`);
    await refreshAll();
  } else {
    showBanner(staffMessage, data.error || "Unable to update token");
  }
}

async function deleteTicket(ticketId) {
  hideBanner(staffMessage);
  try {
    const res = await fetch(`/api/queue/${ticketId}`, { method: "DELETE" });
    const data = await res.json();
    if (res.ok) {
      showBanner(staffMessage, `Token ${data.ticket.token_number} removed`);
      await refreshAll();
    } else {
      showBanner(staffMessage, data.error || "Unable to remove token");
    }
  } catch {
    showBanner(staffMessage, "Network error while removing token");
  }
}

async function clearHistory() {
  hideBanner(staffMessage);
  const service = filterSelect.value;
  const query = service ? `?service=${encodeURIComponent(service)}` : "";
  try {
    const res = await fetch(`/api/queue/history${query}`, { method: "DELETE" });
    const data = await res.json();
    if (res.ok) {
      const count = data.deleted_count ?? 0;
      showBanner(staffMessage, `Cleared ${count} closed ${count === 1 ? "visit" : "visits"}`);
      await refreshAll();
    } else {
      showBanner(staffMessage, data.error || "Unable to clear history");
    }
  } catch {
    showBanner(staffMessage, "Network error while clearing history");
  }
}

joinForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  hideBanner(issuedBanner);
  hideBanner(errorBanner);

  const payload = {
    service_code: serviceSelect.value,
    customer_name: document.getElementById("customer-name").value.trim(),
    priority: prioritySelect ? prioritySelect.value : "routine",
    contact: document.getElementById("contact").value.trim(),
    notes: document.getElementById("notes").value.trim(),
  };

  joinBtn.disabled = true;
  try {
    const res = await fetch("/api/queue", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showBanner(errorBanner, data.error || "Could not join queue");
      return;
    }

    const t = data.ticket;
    if (data.receipt_token) saveTicket(t.id, data.receipt_token);
    showBanner(
      issuedBanner,
      `Token ${t.token_number} issued for ${t.customer_name} — Position #${t.position} (~${t.estimated_wait_minutes} min)`
    );
    joinForm.reset();
    renderStub(t);
    await refreshAll();
  } catch {
    showBanner(errorBanner, "Network error while checking in");
  } finally {
    joinBtn.disabled = false;
  }
});

leaveQueueBtn?.addEventListener("click", async () => {
  const saved = getSavedTicket();
  if (!saved || !saved.id) return;

  leaveQueueBtn.disabled = true;
  try {
    const res = await fetch(`/api/tickets/${saved.id}/cancel`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ receipt_token: saved.receiptToken || "" }),
    });
    const data = await res.json();
    if (res.ok && data.ticket) {
      renderStub(data.ticket);
      await refreshAll();
    } else {
      showBanner(errorBanner, data.error || "Unable to leave queue");
    }
  } catch {
    showBanner(errorBanner, "Network error while cancelling token");
  } finally {
    leaveQueueBtn.disabled = false;
  }
});

dismissStubBtn?.addEventListener("click", () => {
  clearSavedTicket();
  myTicketCard?.classList.add("hidden");
});

lookupForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const token = lookupInput.value.trim().toUpperCase();
  if (!token) {
    lookupResult.classList.add("hidden");
    return;
  }

  lookupResult.classList.remove("hidden", "is-error");
  lookupResult.textContent = "Checking…";

  try {
    const res = await fetch(`/api/tickets/by-token/${encodeURIComponent(token)}`);
    const data = await res.json();
    if (!res.ok || !data.ticket) {
      lookupResult.classList.add("is-error");
      lookupResult.textContent = data.error || `Token ${token} not found`;
      return;
    }

    const t = data.ticket;
    if (t.status === "waiting") {
      lookupResult.textContent = `${t.token_number} (${t.service_name}) · Position #${t.position} (~${t.estimated_wait_minutes} min)`;
    } else if (t.status === "serving") {
      lookupResult.textContent = `${t.token_number} (${t.service_name}) · Now at ${t.counter_label || "Consultation 1"}`;
    } else {
      lookupResult.textContent = `${t.token_number} (${t.service_name}) · ${formatStatusLabel(t.status)}`;
    }
  } catch {
    lookupResult.classList.add("is-error");
    lookupResult.textContent = "Unable to look up token";
  }
});

callNextBtn?.addEventListener("click", async () => {
  hideBanner(staffMessage);
  callNextBtn.disabled = true;
  try {
    const res = await fetch("/api/queue/call-next", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        service_code: filterSelect.value || null,
        counter_label: counterInput.value.trim() || "Consultation 1",
      }),
    });
    const data = await res.json();
    if (data.ticket) {
      showBanner(
        staffMessage,
        `Serving ${data.ticket.token_number} (${data.ticket.customer_name}) at ${data.ticket.counter_label}`
      );
    } else {
      showBanner(staffMessage, data.error || data.message || "No waiting patients");
    }
    await refreshAll();
  } finally {
    callNextBtn.disabled = false;
  }
});

addServiceForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!serviceFormMsg) return;
  serviceFormMsg.classList.add("hidden");

  const payload = {
    code: document.getElementById("new-svc-code").value.trim().toUpperCase(),
    prefix: document.getElementById("new-svc-prefix").value.trim().toUpperCase(),
    name: document.getElementById("new-svc-name").value.trim(),
    avg_service_minutes: Number(document.getElementById("new-svc-avg").value || 10),
  };

  try {
    const res = await fetch("/api/services", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    serviceFormMsg.classList.remove("hidden");
    if (!res.ok) {
      serviceFormMsg.textContent = data.error || "Unable to add clinic department";
      return;
    }
    serviceFormMsg.textContent = `Added ${data.service.name}`;
    addServiceForm.reset();
    await loadServices();
  } catch {
    serviceFormMsg.classList.remove("hidden");
    serviceFormMsg.textContent = "Network error while saving department";
  }
});

filterSelect.addEventListener("change", () => {
  loadQueue();
  loadHistory();
});
historyStatus?.addEventListener("change", loadHistory);
historyScope?.addEventListener("change", loadHistory);
historySearch?.addEventListener("input", loadHistory);
clearHistoryBtn?.addEventListener("click", clearHistory);
refreshBtn.addEventListener("click", refreshAll);

refreshAll();
setInterval(refreshAll, 5000);
