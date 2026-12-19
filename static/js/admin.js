// Operations are shown in IST, regardless of the operator's time zone.
const staff = (id) => document.getElementById(id);
const sections = {
  schema: "Operations overview",
  pnr: "Bookings",
  manage: "Manage network",
  notices: "Passenger notices",
  sqllab: "Reports",
  diagram: "ER Diagram",
};
const hashes = {
  schema: "",
  pnr: "bookings",
  manage: "network",
  notices: "notices",
  sqllab: "reports",
  diagram: "diagram",
};
let serverOffset = 0;
const deskTime = () => Date.now() + serverOffset;
const clock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
});
const indiaDay = (offset = 0) =>
  new Date(deskTime() + 19800000 + offset * 86400000).toISOString().slice(0, 10);
const dayLabel = (date) =>
  new Date(date.slice(0, 10) + "T12:00:00").toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
const rupees = (value) => "₹" + Number(value).toLocaleString("en-IN", { maximumFractionDigits: 2 });
let workspace = "schema",
  bookingScope = null,
  inspected = null,
  boardTimer,
  refreshId = 0;

function switchView(name) {
  if (!Object.hasOwn(sections, name)) return;
  ++lookupId;
  workspace = name;
  hideAlert();
  staff("workspace-name").textContent = sections[name];
  document.title = sections[name] + " | RailReserve";
  document.querySelector(".stats-grid").hidden = name !== "schema";
  staff("schedule-new").hidden = name !== "schema";
  staff("er-print").hidden = name !== "diagram";
  for (const btn of document.querySelectorAll(".nav-btn")) {
    if (btn.dataset.view === name) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  }
  for (const sec of document.querySelectorAll(".view-section")) sec.hidden = sec.id !== "view-" + name;
  history.replaceState(null, "", location.pathname + (hashes[name] ? "#" + hashes[name] : ""));
  window.scrollTo(0, 0);
  refreshDesk();
}

function updateClock() {
  staff("ops-date").textContent = dayLabel(indiaDay()) + "  ·  " + clock.format(deskTime()) + " IST";
}
async function refreshDesk() {
  const id = ++refreshId,
    section = workspace,
    btn = staff("refresh-desk");
  clearTimeout(boardTimer);
  btn.disabled = true;
  staff("sync-time").textContent = "Loading…";
  try {
    if (section === "schema" || section === "manage") {
      const [stations, trains, schedules, stats, passengers] = await Promise.all([
        apiFetch("/api/stations"),
        apiFetch("/api/trains"),
        apiFetch("/api/schedules"),
        section === "schema" ? apiFetch("/api/stats") : null,
        section === "manage" ? apiFetch("/api/passengers") : [],
      ]);
      if (id !== refreshId) return;
      Object.assign(state, { stations, trains, allSchedules: schedules, passengers });
      watchBoard(schedules);
      if (section === "schema") {
        staff("stat-schedules").textContent = stats.upcoming_schedules;
        staff("stat-delayed").textContent = stats.delayed_runs;
        staff("stat-bookings").textContent = stats.confirmed_bookings;
        staff("stat-holds").textContent = stats.active_holds;
        staff("stat-revenue").textContent = rupees(stats.total_revenue);
        paintBoard();
      } else renderCrudTable();
    } else if (section === "pnr") {
      const rows = await apiFetch("/api/bookings");
      if (id !== refreshId) return;
      state.bookings = rows;
      watchBoard(rows);
      paintBookings();
    } else if (section === "notices") {
      const rows = await apiFetch("/api/admin/notices");
      if (id !== refreshId) return;
      state.notices = rows;
      paintNotices();
    } else if (section === "diagram") await loadDiagram(true);
    else if (section === "sqllab") {
      if (!state.reportQueries.length) await loadReportQueries();
      await runReportQuery(
        document.querySelector(".sql-pick-btn.active")?.dataset.queryKey || state.reportQueries[0].key,
      );
    }
    if (id !== refreshId) return;
    updateClock();
    staff("sync-time").textContent = "Updated " + clock.format(deskTime());
    staff("db-status-pill").textContent = "Service online";
    staff("db-status-pill").className = "status-pill status-ok";
  } catch (err) {
    if (id !== refreshId) return;
    staff("sync-time").textContent = "Refresh failed";
    staff("db-status-pill").textContent = "Check connection";
    staff("db-status-pill").className = "status-pill status-err";
    showAlert(err.message + " Use Refresh to try again.");
  } finally {
    if (id === refreshId) btn.disabled = false;
  }
}
const upcoming = (r) => !r.closed && r.status !== "Cancelled";
const matches = (r, term) =>
  [
    r.train_number,
    r.train_name,
    r.source_city,
    r.destination_city,
    r.source_code,
    r.destination_code,
    r.class_code,
    r.passenger_name,
    r.pnr_number,
    r.passenger_phone,
  ]
    .join(" ")
    .toLowerCase()
    .includes(term);
function byDeparture(a, b) {
  return (
    Number(a.closed) - Number(b.closed) ||
    (a.closed ? -1 : 1) * a.departure_at.localeCompare(b.departure_at)
  );
}
function paintBoard() {
  const filter = staff("board-filter").value,
    term = staff("board-search").value.toLowerCase().trim(),
    day = staff("board-date").value;
  const all = state.allSchedules || [];
  const list = all
    .filter((r) => {
      if ((day && day !== r.journey_date) || !matches(r, term)) return false;
      if (filter === "today") return r.journey_date === indiaDay();
      if (filter === "upcoming") return upcoming(r);
      if (filter === "full") return upcoming(r) && !r.available_seats;
      if (filter === "held") return r.unreserved > r.available_seats;
      return filter === "all" || r.journey_status.toLowerCase() === filter;
    })
    .sort(byDeparture);
  const fallback = filter === "upcoming" && !term && !day && !list.length && all.some((r) => r.closed);
  if (fallback)
    list.push(
      ...all
        .filter((r) => r.closed)
        .sort(byDeparture)
        .slice(0, 6),
    );
  staff("board-summary").hidden = !fallback;
  staff("board-summary").textContent =
    "No upcoming trains. Recent departures are shown below. Choose Repeat to schedule a new date.";
  const runs = new Set(list.map((r) => r.train_id + "-" + r.journey_date)).size;
  staff("board-count").textContent =
    runs +
    " " +
    (fallback ? "recent " : "") +
    (runs === 1 ? "run" : "runs") +
    " · " +
    list.length +
    " " +
    (list.length === 1 ? "class" : "classes");
  staff("ops-list").innerHTML =
    list
      .map((r) => {
        const held = r.unreserved - r.available_seats;
        const action = r.closed ? "repeat" : "amend";
        return `<article class="departure">
      <div class="dep-time"><strong>${escapeHtml(r.departure_time.slice(0, 5))}</strong><span>${dayLabel(r.journey_date).slice(0, -5)}</span></div>
      <div class="dep-info"><strong>${escapeHtml(r.train_name)}</strong>
        <span>${escapeHtml(r.train_number)} · ${escapeHtml(r.source_code)} → ${escapeHtml(r.destination_code)} · ${escapeHtml(r.class_code)}</span></div>
      <div class="dep-cap">${
        upcoming(r)
          ? `<b>${r.available_seats} / ${r.total_seats} free</b>
        <meter min="0" max="${r.total_seats}" value="${r.available_seats}" aria-label="Free seats"></meter>
        ${held ? `<span>${held} held</span>` : ""}`
          : "<b>Sales closed</b>"
      }
        <button class="text-action" data-reservations="${r.schedule_id}">Bookings →</button></div>
      ${statusBadge(r.journey_status)}
      <button class="btn btn-secondary btn-sm" data-${action}="${r.schedule_id}" aria-label="${r.closed ? "Repeat" : "Edit"} ${escapeHtml(r.train_name)} ${escapeHtml(r.class_code)} on ${dayLabel(r.journey_date)}">${r.closed ? "Repeat" : "Edit"}</button>
      </article>`;
      })
      .join("") ||
    '<div class="board-empty"><strong>No matching departures</strong><p>Adjust the filters or add a departure.</p></div>';
}
function resetBoard(key = "upcoming") {
  staff("board-filter").value = key;
  staff("board-search").value = staff("board-date").value = "";
  paintBoard();
}

function clearBookingFilters() {
  bookingScope = null;
  for (const id of ["booking-search", "booking-status-filter", "booking-date", "payment-filter"])
    staff(id).value = "";
}
function paintBookings() {
  const needle = staff("booking-search").value.trim().toLowerCase();
  const filter = staff("booking-status-filter").value,
    payment = staff("payment-filter").value,
    day = staff("booking-date").value;
  const rows = state.bookings
    .filter((b) => {
      if (bookingScope?.schedule_id && b.schedule_id !== bookingScope.schedule_id) return false;
      if (bookingScope?.passenger_id && b.passenger_id !== bookingScope.passenger_id) return false;
      if (day && b.journey_date !== day) return false;
      if (payment && (b.payment_status || "No payment") !== payment) return false;
      if (
        filter === "Upcoming"
          ? !b.can_cancel || b.schedule_status === "Cancelled"
          : filter && b.ticket_status !== filter
      )
        return false;
      return matches(b, needle);
    })
    .sort(byDeparture);
  staff("booking-scope").hidden = !bookingScope;
  if (bookingScope)
    staff("booking-scope").textContent = bookingScope.passenger_id
      ? `${bookingScope.full_name} · Passenger #${bookingScope.passenger_id}`
      : `${bookingScope.train_number} · ${bookingScope.train_name} · ${bookingScope.class_code} · ${dayLabel(bookingScope.journey_date)}`;
  staff("reservation-count").textContent = rows.length + " of " + state.bookings.length + " bookings";
  staff("bookings-tbody").innerHTML =
    rows
      .map(
        (b) => `<tr>
    <td><div><strong>${escapeHtml(b.pnr_number)}</strong><br>${escapeHtml(b.passenger_name)}</div></td>
    <td><div>${escapeHtml(b.train_number)} · ${escapeHtml(b.train_name)}<br><small>${escapeHtml(b.source_code)} → ${escapeHtml(b.destination_code)} · ${escapeHtml(b.class_code)} · ${b.seats_booked} seat${b.seats_booked === 1 ? "" : "s"}</small></div></td>
    <td><div>${dayLabel(b.journey_date)}<br><strong>${escapeHtml(b.departure_time.slice(0, 5))}</strong></div></td>
    <td>${statusBadge(b.ticket_status)}${b.journey_status === "Delayed" && b.can_cancel ? statusBadge("Delayed") : ""}</td>
    <td><div><strong>${rupees(b.total_fare)}</strong><br>${statusBadge(b.payment_status || "No payment")}</div></td>
    <td><button class="btn btn-secondary btn-sm" data-ticket="${escapeHtml(b.pnr_number)}">View</button></td>
    </tr>`,
      )
      .join("") ||
    '<tr><td class="empty-cell" colspan="6">No matching reservations. Try clearing the filters.</td></tr>';
  labelRows("bookings-tbody");
}
function labelRows(id) {
  const body = staff(id);
  const titles = [...body.closest("table").querySelectorAll("th")].map((c) => c.textContent);
  for (const row of body.rows) [...row.cells].forEach((c, i) => (c.dataset.label = titles[i]));
}
function filterTable() {
  const body = staff("crud-tbody"),
    term = staff("manage-search").value.trim().toLowerCase();
  body.querySelector(".filter-empty")?.remove();
  labelRows("crud-tbody");
  let found = 0;
  for (const row of body.rows) {
    const fields = [...row.cells].slice(0, -1).map((cell) => cell.textContent);
    row.hidden = !fields.join(" ").toLowerCase().includes(term);
    if (!row.hidden) found++;
  }
  if (!found)
    body.insertAdjacentHTML(
      "beforeend",
      '<tr class="filter-empty"><td class="empty-cell" colspan="8">No matching records.</td></tr>',
    );
}
let lookupId = 0;
let ticketTimer;
async function lookupPnr(pnr) {
  const id = ++lookupId;
  hideAlert();
  try {
    const t = await apiFetch("/api/bookings/pnr/" + encodeURIComponent(pnr.trim()));
    if (id !== lookupId) return;
    inspected = t;
    const field = (label, value) =>
      `<div class="ticket-kv"><span>${label}</span><strong>${escapeHtml(value)}</strong></div>`;
    staff("ticket-dialog-body").innerHTML = `
      <div class="summary-strip"><strong>${escapeHtml(t.pnr_number)}</strong> ${statusBadge(t.ticket_status)}</div>
      <div class="journey-heading"><b>${escapeHtml(t.train_number)} · ${escapeHtml(t.train_name)}</b>
      <span>${escapeHtml(t.source_code)} → ${escapeHtml(t.destination_code)} · ${Math.floor(t.duration / 60)}h ${String(t.duration % 60).padStart(2, "0")}m</span></div>
      <div class="ticket-grid">${field("Departure · IST", dayLabel(t.journey_date) + " · " + t.departure_time.slice(0, 5))}
      ${field("Arrival · IST", dayLabel(t.arrival_at) + " · " + t.arrival_time.slice(0, 5))}
      ${field("Reserved by", t.passenger_name)}${field("Class · seats", t.class_code + " · " + t.seats_booked)}
      ${field("Payment", (t.payment_status || "No payment") + (t.payment_mode ? " · " + t.payment_mode : ""))}
      ${field("Ticket fare", rupees(t.total_fare))}
      ${field("Transaction", t.transaction_ref || "No reference")}${field("Service", t.journey_status)}</div>
      ${
        t.travellers?.length
          ? `<div class="traveller-list"><strong>Travellers</strong>
        ${t.travellers
          .map(
            (p) =>
              `<div><span>${escapeHtml(p.full_name)}</span><span>${
                p.coach_code ? escapeHtml(p.coach_code) + " · " + p.berth_no : "Seat unassigned"
              }</span></div>`,
          )
          .join("")}</div>`
          : ""
      }
      <p class="muted">${t.closed ? "Departure time has passed. This record is read-only." : t.can_cancel ? "Cancellation closes at the scheduled departure time." : "This reservation is closed."}</p>`;
    staff("void-ticket").hidden = !t.can_cancel;
    if (!staff("ticket-dialog").open) staff("ticket-dialog").showModal();
    clearTimeout(ticketTimer);
    const next = t.closed ? t.arrival_at : t.departure_at;
    const wait = Date.parse(next) - deskTime();
    if (wait > 0 && wait < 2147483000 && (t.can_cancel || t.journey_status === "Departed")) {
      ticketTimer = setTimeout(() => {
        if (id !== lookupId || !staff("ticket-dialog").open) return;
        staff("void-ticket").hidden = true;
        lookupPnr(t.pnr_number);
      }, wait + 100);
    }
  } catch (err) {
    if (id !== lookupId) return;
    staff("ticket-dialog").close();
    showAlert(err.message);
  }
}
async function cancelTicket() {
  const t = inspected;
  if (!t || !t.can_cancel) return;
  const remaining = Date.parse(t.departure_at) - deskTime();
  if (remaining <= 0) {
    staff("void-ticket").hidden = true;
    return lookupPnr(t.pnr_number);
  }
  staff("ticket-dialog").close();
  const refund =
    t.payment_status === "Success"
      ? ` The simulated payment of ${rupees(t.total_fare)} will be refunded.`
      : "";
  const expiry =
    remaining < 2147483000
      ? setTimeout(() => staff("confirm-dialog").close("cancel"), remaining + 100)
      : null;
  const accepted = await confirmAction(
    "Cancel " + t.pnr_number + "?",
    `${t.passenger_name} · ${t.train_name} · ${dayLabel(t.journey_date)}.${refund} This cannot be undone.`,
    "Cancel ticket",
  );
  clearTimeout(expiry);
  if (!accepted) return lookupPnr(t.pnr_number);
  try {
    await apiFetch("/api/bookings/cancel/" + encodeURIComponent(t.pnr_number), {
      method: "POST",
      body: "{}",
    });
    await refreshDesk();
    showAlert("Cancelled " + t.pnr_number + ".", "success");
  } catch (err) {
    await refreshDesk();
    showAlert(err.message);
  }
}
function paintNotices() {
  const filter = staff("notice-filter").value;
  staff("notices-list").innerHTML =
    (state.notices || [])
      .filter((n) => !filter || n.status === filter)
      .map(
        (n) => `
    <article class="notice-entry"><div>${statusBadge(n.status)} <span class="muted">${dayLabel(n.published_at)} · ${n.published_at.slice(11, 16)} IST</span></div>
    <p>${escapeHtml(n.message)}</p>
    <div><small>${n.expires_at ? "Ends " + dayLabel(n.expires_at) + " · " + n.expires_at.slice(11, 16) + " IST" : "No expiry"}</small>
      ${n.status !== "Expired" ? `<button class="btn btn-secondary btn-sm" data-withdraw="${n.announcement_id}">Withdraw</button>` : ""}</div></article>`,
      )
      .join("") ||
    '<div class="board-empty"><strong>No notices here</strong><p>Publish an update for passengers or check another filter.</p></div>';
}
staff("notice-filter").onchange = paintNotices;
staff("notice-message").oninput = (e) =>
  (staff("notice-length").textContent = e.target.value.length + " / 500");
staff("notice-form").onsubmit = async (e) => {
  e.preventDefault();
  const message = staff("notice-message").value.trim();
  if (!message) return showAlert("Enter a message for passengers.");
  const btn = e.target.querySelector("button");
  btn.disabled = true;
  try {
    await apiFetch("/api/admin/notices", {
      method: "POST",
      body: JSON.stringify({ message, expires_at: staff("notice-expiry").value }),
    });
    e.target.reset();
    staff("notice-length").textContent = "0 / 500";
    staff("notice-filter").value = "";
    await refreshDesk();
    showAlert("Notice published.", "success");
  } catch (err) {
    showAlert(err.message);
  } finally {
    btn.disabled = false;
  }
};
staff("notices-list").onclick = async (e) => {
  const button = e.target.closest("[data-withdraw]");
  if (
    !button ||
    !(await confirmAction(
      "Withdraw notice?",
      "This update will disappear from the passenger home page.",
      "Withdraw",
    ))
  )
    return;
  try {
    await apiFetch("/api/admin/notices/" + button.dataset.withdraw + "/withdraw", {
      method: "POST",
      body: "{}",
    });
    await refreshDesk();
  } catch (err) {
    showAlert(err.message);
  }
};

function selectEntity(entity) {
  state.activeEntity = entity;
  staff("manage-search").value = staff("schedule-filter").value = "";
  for (const b of document.querySelectorAll(".subnav-btn"))
    b.setAttribute("aria-pressed", String(b.dataset.entity === entity));
  if (workspace === "manage") renderCrudTable();
}
staff("refresh-desk").onclick = () => {
  hideAlert();
  refreshDesk();
};
staff("quick-pnr").onsubmit = (event) => {
  event.preventDefault();
  lookupPnr(event.target.elements.pnr.value);
};
staff("board-search").oninput = paintBoard;
staff("board-filter").onchange = staff("board-date").onchange = paintBoard;
staff("board-reset").onclick = () => resetBoard();
staff("manage-search").oninput = filterTable;
staff("schedule-filter").onchange = renderCrudTable;
staff("booking-search").oninput = paintBookings;
for (const key of ["booking-status-filter", "booking-date", "payment-filter"])
  staff(key).onchange = paintBookings;
staff("booking-reset").onclick = () => {
  clearBookingFilters();
  paintBookings();
};
staff("void-ticket").onclick = cancelTicket;
staff("print-ticket-btn").onclick = () => window.print();
staff("ticket-dialog").onclose = () => {
  clearTimeout(ticketTimer);
  ++lookupId;
  inspected = null;
  staff("void-ticket").hidden = true;
};
document.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const { view, open, manage, create, amend, repeat, metric, reservations, ticket, passenger } =
    button.dataset;
  if (view || open) {
    if (view === "pnr") clearBookingFilters();
    return switchView(view || open);
  }
  if (ticket) return lookupPnr(ticket);
  if (manage) {
    selectEntity(manage);
    switchView("manage");
    staff("manage-search").focus();
    return;
  }
  if (reservations || passenger || ["tickets", "revenue"].includes(metric)) {
    clearBookingFilters();
    if (metric === "tickets") staff("booking-status-filter").value = "Confirmed";
    if (metric === "revenue") staff("payment-filter").value = "Success";
    if (reservations)
      bookingScope = state.allSchedules.find((r) => r.schedule_id === Number(reservations));
    if (passenger) bookingScope = state.passengers.find((p) => p.passenger_id === Number(passenger));
    return switchView("pnr");
  }
  if (metric) {
    resetBoard(metric === "holds" ? "held" : metric);
    staff("board-filter").focus();
    return;
  }
  if (create || amend || repeat) {
    if (!state.allSchedules) return showAlert("Please wait for network records to load.");
    const entity = create === "class" ? "trains" : create || "schedules";
    selectEntity(entity);
    if (amend) openCrudModal("edit", Number(amend));
    else if (repeat) {
      const item = state.allSchedules.find((s) => s.schedule_id === Number(repeat));
      openCrudModal("create", null, item);
    } else openCrudModal(create === "class" ? "add-class" : "create");
  }
});
document.addEventListener("keydown", (event) => {
  if (
    event.key !== "/" ||
    event.defaultPrevented ||
    event.ctrlKey ||
    event.metaKey ||
    event.altKey ||
    document.querySelector("dialog[open]") ||
    event.target.closest("input,textarea,select,[contenteditable]")
  )
    return;
  const input = {
    schema: "board-search",
    manage: "manage-search",
    pnr: "booking-search",
    notices: "notice-message",
  }[workspace];
  if (input) {
    event.preventDefault();
    staff(input).focus();
  }
});

function watchBoard(rows) {
  let next = Infinity;
  for (const r of rows) {
    if (!r.closed) next = Math.min(next, Date.parse(r.departure_at));
    else if (r.journey_status === "Departed") next = Math.min(next, Date.parse(r.arrival_at));
  }
  const wait = next - deskTime();
  if (wait < 2147483000) boardTimer = setTimeout(checkClock, Math.max(500, wait + 150));
}
function checkClock() {
  updateClock();
  if (document.hidden) return;
  const changed = (r) =>
    (!r.closed && Date.parse(r.departure_at) <= deskTime()) ||
    (r.journey_status === "Departed" && Date.parse(r.arrival_at) <= deskTime());
  if (inspected && staff("ticket-dialog").open && changed(inspected)) {
    staff("void-ticket").hidden = true;
    lookupPnr(inspected.pnr_number);
  }
  const rows =
    workspace === "pnr"
      ? state.bookings
      : workspace === "manage" || workspace === "schema"
        ? state.allSchedules
        : [];
  const noticesChanged =
    workspace === "notices" &&
    state.notices?.some(
      (n) =>
        (n.status !== "Expired" &&
          n.expires_at &&
          Date.parse(n.expires_at.replace(" ", "T") + "+05:30") <= deskTime()) ||
        (n.status === "Scheduled" &&
          Date.parse(n.published_at.replace(" ", "T") + "+05:30") <= deskTime()),
    );
  if (!staff("refresh-desk").disabled && (rows?.some(changed) || noticesChanged)) refreshDesk();
}
setInterval(checkClock, 10000);
document.addEventListener("visibilitychange", checkClock);
updateClock();
function openAdminLocation() {
  const hash = location.hash.slice(1);
  if (document.querySelector("dialog[open]")) return;
  if (hash === "bookings") clearBookingFilters();
  switchView(Object.keys(hashes).find((k) => hashes[k] === hash) || "schema");
  if (hash === "email") staff("open-mail").click();
  if (/^pnr=[A-Za-z0-9]{1,12}$/.test(hash)) lookupPnr(hash.slice(4));
}
window.addEventListener("DOMContentLoaded", openAdminLocation);
window.addEventListener("hashchange", openAdminLocation);

const mailDialog = staff("mail-settings");
const mailForm = staff("mail-form");
mailDialog.addEventListener("close", () => mailForm.reset());
async function mailSettings(body) {
  const connect = staff("connect"),
    remove = staff("disconnect"),
    status = staff("mail-state"),
    error = staff("mail-error");
  if (connect.disabled) return;
  connect.disabled = remove.disabled = true;
  error.hidden = true;
  status.textContent = body ? "Updating connection…" : "Checking connection…";
  try {
    const response = await fetch(
      "/api/admin/email",
      body
        ? {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Admin-Token": document.querySelector(".rail [name=token]").value,
            },
            body: JSON.stringify(body),
          }
        : {},
    );
    const data = await response.json();
    if (!response.ok) throw Error(data.error || "Unable to check the connection.");
    if (data.managed) {
      connect.hidden = remove.hidden = staff("mail-fields").hidden = true;
      status.textContent = "Email is managed through the server settings.";
      return;
    }
    status.textContent =
      data.message ||
      (data.address ? "Connected to " + data.address : "Connect Gmail to enable passenger signup.");
    staff("mail-fields").hidden = connect.hidden = false;
    remove.hidden = !data.address;
    connect.textContent = data.address ? "Update & send test" : "Connect & send test";
    staff("sender-address").value = data.address || "";
  } catch (err) {
    error.hidden = false;
    error.textContent = err.message;
    status.textContent = "Settings unchanged.";
  } finally {
    staff("sender-secret").value = "";
    connect.disabled = remove.disabled = false;
  }
}
staff("open-mail").onclick = () => {
  mailDialog.showModal();
  mailSettings();
};
mailForm.onsubmit = (event) => {
  event.preventDefault();
  const body = Object.fromEntries(new FormData(mailForm));
  staff("sender-secret").value = "";
  mailSettings(body);
};
staff("disconnect").onclick = () => {
  if (window.confirm("Disconnect Gmail? New signups and recovery emails will pause."))
    mailSettings({ disconnect: true });
};
