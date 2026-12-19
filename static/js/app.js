/* Railway Reservation Management System - Frontend Controller */

const isAdmin = document.body.dataset.role === "admin";
const state = {
  stations: [],
  trains: [],
  passengers: [],
  bookings: [],
  activeEntity: "stations",
  reportQueries: [],
};

// ---------------------------------------------------------------------------
// API & UI Helpers
// ---------------------------------------------------------------------------
async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const timestamp = Date.parse(res.headers.get("Date"));
  if (Number.isFinite(timestamp)) serverOffset = timestamp - Date.now();
  const payload = await res.json().catch(() => ({}));
  if (res.status === 401) location.replace("/login");
  if (!res.ok) {
    throw new Error(payload.error || `Request failed (${res.status})`);
  }
  return payload;
}

function showAlert(message, type = "error") {
  const box = document.getElementById("alert-region");
  const text = document.getElementById("alert-text");
  box.className = `alert-banner ${type === "success" ? "alert-success" : "alert-error"}`;
  text.textContent = message;
  box.hidden = false;
}

function hideAlert() {
  document.getElementById("alert-region").hidden = true;
}

function escapeHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function statusBadge(status) {
  const map = {
    Confirmed: "badge-success",
    Live: "badge-success",
    "Service cancelled": "badge-danger",
    Completed: "badge-neutral",
    Departed: "badge-info",
    Expired: "badge-neutral",
    Scheduled: "badge-success",
    Success: "badge-success",
    Delayed: "badge-warn",
    Waitlisted: "badge-warn",
    Refunded: "badge-info",
    Cancelled: "badge-danger",
    Failed: "badge-danger",
  };
  return `<span class="badge ${map[status] || "badge-neutral"}">${escapeHtml(status)}</span>`;
}

// Safari/legacy fallback for dialog[closedby="any"] light dismiss
function setupDialogLightDismiss() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
    let outsideDown = false;
    const isOutside = (e) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    dlg.addEventListener("pointerdown", (e) => {
      outsideDown = isOutside(e);
    });
    dlg.addEventListener("pointerup", (e) => {
      if (outsideDown && isOutside(e)) dlg.close();
    });
  }
}

function confirmAction(title, message, okLabel = "Confirm") {
  const dlg = document.getElementById("confirm-dialog");
  document.getElementById("confirm-dialog-title").textContent = title;
  document.getElementById("confirm-dialog-message").textContent = message;
  document.getElementById("confirm-dialog-ok").textContent = okLabel;
  dlg.returnValue = "";
  dlg.showModal();
  return new Promise((resolve) => {
    dlg.addEventListener(
      "close",
      () => {
        const accepted = dlg.returnValue === "confirm";
        dlg.returnValue = "";
        resolve(accepted);
      },
      { once: true },
    );
  });
}

// ---------------------------------------------------------------------------
// View 3: Master Data CRUD
// ---------------------------------------------------------------------------
function renderCrudTable() {
  const entity = state.activeEntity;
  const titleEl = document.getElementById("crud-section-title");
  const addBtn = document.getElementById("crud-add-btn");
  const secBtn = document.getElementById("crud-secondary-btn");
  const thead = document.getElementById("crud-thead");
  const tbody = document.getElementById("crud-tbody");

  secBtn.hidden = entity !== "trains";
  staff("schedule-filter").hidden = entity !== "schedules";
  addBtn.hidden = entity === "passengers";
  const scheduled = new Set(state.allSchedules?.map((s) => s.train_id));
  const usedStations = new Set(
    state.trains.flatMap((t) => [t.source_station_id, t.destination_station_id]),
  );

  if (entity === "stations") {
    titleEl.textContent = "Stations";
    addBtn.textContent = "+ Add Station";
    thead.innerHTML = `<tr><th>Code</th><th>Station Name</th><th>City</th><th>State</th><th>Actions</th></tr>`;
    tbody.innerHTML = state.stations
      .map(
        (s) => `
        <tr>
          <td><strong>${escapeHtml(s.station_code)}</strong></td>
          <td>${escapeHtml(s.station_name)}</td>
          <td>${escapeHtml(s.city)}</td>
          <td>${escapeHtml(s.state)}</td>
          <td class="actions-cell">
            <button type="button" class="btn btn-secondary btn-sm crud-edit" data-id="${s.station_id}">Edit</button>
            ${usedStations.has(s.station_id) ? "" : `<button type="button" class="btn btn-danger btn-sm crud-del" data-id="${s.station_id}" data-label="${escapeHtml(s.station_code)}">Delete</button>`}
          </td>
        </tr>
      `,
      )
      .join("");
  } else if (entity === "trains") {
    titleEl.textContent = "Trains & Coach Classes";
    addBtn.textContent = "+ Add Train";
    thead.innerHTML = `<tr><th>Number</th><th>Name &amp; Type</th><th>Route</th><th>Timings</th><th>Classes &amp; Fares</th><th>Actions</th></tr>`;
    tbody.innerHTML = state.trains
      .map((t) => {
        const clsText = t.classes.length
          ? t.classes
              .map(
                (c) =>
                  `<div><b>${escapeHtml(c.class_code)}</b> · ${c.total_seats} seats · ${rupees(c.base_fare)}</div>`,
              )
              .join("")
          : `<span class="muted">No classes configured</span>`;
        return `
          <tr>
            <td><strong>${escapeHtml(t.train_number)}</strong></td>
            <td>${escapeHtml(t.train_name)}<br><span class="badge badge-info">${escapeHtml(t.train_type)}</span></td>
            <td>${escapeHtml(t.source_code)} &rarr; ${escapeHtml(t.destination_code)}</td>
            <td>${escapeHtml(t.departure_time.slice(0, 5))} - ${escapeHtml(t.arrival_time.slice(0, 5))}</td>
            <td>${clsText}</td>
            <td class="actions-cell">
              <button type="button" class="btn btn-secondary btn-sm crud-edit" data-id="${t.train_id}">Edit</button>
              ${scheduled.has(t.train_id) ? "" : `<button type="button" class="btn btn-danger btn-sm crud-del" data-id="${t.train_id}" data-label="${escapeHtml(t.train_number)}">Delete</button>`}
            </td>
          </tr>
        `;
      })
      .join("");
  } else if (entity === "schedules") {
    titleEl.textContent = "Train Schedules";
    addBtn.textContent = "+ Add Schedule";
    const filter = staff("schedule-filter").value;
    const rows = (state.allSchedules || [])
      .filter((r) => (filter === "Upcoming" ? upcoming(r) : !filter || filter === r.journey_status))
      .sort(byDeparture);
    thead.innerHTML =
      "<tr><th>Train / route</th><th>Class</th><th>Departure · IST</th><th>Seats free</th><th>Service</th><th>Actions</th></tr>";
    tbody.innerHTML = rows
      .map(
        (r) => `<tr>
      <td><div><strong>${escapeHtml(r.train_number)}</strong> ${escapeHtml(r.train_name)}<br>${escapeHtml(r.source_code)} → ${escapeHtml(r.destination_code)}</div></td>
      <td>${escapeHtml(r.class_code)}</td>
      <td>${dayLabel(r.journey_date)} · ${escapeHtml(r.departure_time.slice(0, 5))}</td>
      <td>${upcoming(r) ? r.available_seats + " / " + r.total_seats : "Closed"}</td>
      <td>${statusBadge(r.journey_status)}</td>
      <td class="actions-cell">
        <button class="btn btn-secondary btn-sm" data-reservations="${r.schedule_id}">Bookings</button>
        ${
          r.closed
            ? `<button class="btn btn-secondary btn-sm" data-repeat="${r.schedule_id}">Repeat</button>`
            : `<button class="btn btn-secondary btn-sm crud-edit" data-id="${r.schedule_id}">Edit</button>
           ${r.linked ? "" : `<button class="btn btn-danger btn-sm crud-del" data-id="${r.schedule_id}" data-label="${escapeHtml(r.train_number)} · ${r.class_code} · ${r.journey_date}">Delete</button>`}`
        }
      </td></tr>`,
      )
      .join("");
  } else if (entity === "passengers") {
    titleEl.textContent = "Passenger directory";

    thead.innerHTML = `<tr><th>ID</th><th>Full Name</th><th>Email</th><th>Phone</th><th>Reservations</th><th>Actions</th></tr>`;
    tbody.innerHTML = state.passengers
      .map(
        (p) => `
        <tr>
          <td>#${p.passenger_id}</td>
          <td><strong>${escapeHtml(p.full_name)}</strong></td>
          <td>${escapeHtml(p.email)}</td>
          <td>${escapeHtml(p.phone)}</td>
          <td>${p.booking_count ? `<button class="text-action" data-passenger="${p.passenger_id}">${p.booking_count} · View →</button>` : "0"}</td>
          <td class="actions-cell">
            <button type="button" class="btn btn-secondary btn-sm crud-edit" data-id="${p.passenger_id}">Edit</button>
            ${!p.registered && !p.booking_count ? `<button type="button" class="btn btn-danger btn-sm crud-del" data-id="${p.passenger_id}" data-label="${escapeHtml(p.full_name)}">Delete</button>` : ""}
          </td>
        </tr>
      `,
      )
      .join("");
  }
  filterTable();
}

let activeCrudMode = null; // { entity, mode: 'create'|'edit'|'add-class', id }

function openCrudModal(mode, id = null, seed = null) {
  const entity = state.activeEntity;
  if (mode === "add-class" && !state.trains.length)
    return showAlert("Add a train before adding a class.");
  if (mode === "create" && entity === "trains" && state.stations.length < 2)
    return showAlert("Add at least two stations first.");
  activeCrudMode = { entity, mode, id };
  const dlg = document.getElementById("crud-dialog");
  const title = document.getElementById("crud-dialog-title");
  const fields = document.getElementById("crud-fields");
  document.getElementById("crud-form-error").hidden = true;

  const stationOpts = (selectedId) =>
    state.stations
      .map(
        (s) =>
          `<option value="${s.station_id}" ${Number(selectedId) === s.station_id ? "selected" : ""}>${escapeHtml(s.station_code)} - ${escapeHtml(s.station_name)}</option>`,
      )
      .join("");

  if (mode === "add-class") {
    title.textContent = "Add Coach Class to Train";
    const trainOpts = state.trains
      .map(
        (t) =>
          `<option value="${t.train_id}">${escapeHtml(t.train_number)} - ${escapeHtml(t.train_name)}</option>`,
      )
      .join("");
    fields.innerHTML = `
      <div class="field"><label for="cf-train-id">Train</label><select id="cf-train-id" required>${trainOpts}</select></div>
      <div class="field"><label for="cf-class-code">Class Code</label>
        <select id="cf-class-code" required>
          <option value="SL">SL</option><option value="3A">3A</option><option value="2A">2A</option><option value="1A">1A</option><option value="CC">CC</option>
        </select>
      </div>
      <div class="two-col">
        <div class="field"><label for="cf-total-seats">Total Seats</label><input type="number" id="cf-total-seats" min="1" required></div>
        <div class="field"><label for="cf-base-fare">Base Fare (Rs)</label><input type="number" id="cf-base-fare" min="1" step="0.01" required></div>
      </div>
    `;
  } else if (entity === "stations") {
    const item = id ? state.stations.find((s) => s.station_id === id) : {};
    title.textContent = id ? "Edit Station" : "Add Station";
    fields.innerHTML = `
      <div class="field"><label for="cf-code">Station Code (e.g. LKO)</label><input type="text" id="cf-code" maxlength="10" value="${escapeHtml(item?.station_code || "")}" required></div>
      <div class="field"><label for="cf-name">Station Name</label><input type="text" id="cf-name" value="${escapeHtml(item?.station_name || "")}" required></div>
      <div class="two-col">
        <div class="field"><label for="cf-city">City</label><input type="text" id="cf-city" value="${escapeHtml(item?.city || "")}" required></div>
        <div class="field"><label for="cf-state">State</label><input type="text" id="cf-state" value="${escapeHtml(item?.state || "")}" required></div>
      </div>
    `;
  } else if (entity === "trains") {
    const item = id ? state.trains.find((t) => t.train_id === id) : {};
    title.textContent = id ? "Edit Train" : "Add Train";
    fields.innerHTML = `
      <div class="two-col">
        <div class="field"><label for="cf-tnum">Train Number</label><input type="text" id="cf-tnum" maxlength="10" value="${escapeHtml(item?.train_number || "")}" required></div>
        <div class="field"><label for="cf-ttype">Train Type</label>
          <select id="cf-ttype" required>
            ${["Rajdhani", "Shatabdi", "Express", "Superfast", "Local"]
              .map(
                (tp) =>
                  `<option value="${tp}" ${item?.train_type === tp ? "selected" : ""}>${tp}</option>`,
              )
              .join("")}
          </select>
        </div>
      </div>
      <div class="field"><label for="cf-tname">Train Name</label><input type="text" id="cf-tname" value="${escapeHtml(item?.train_name || "")}" required></div>
      <div class="two-col">
        <div class="field"><label for="cf-src">Source Station</label><select id="cf-src" required>${stationOpts(item?.source_station_id)}</select></div>
        <div class="field"><label for="cf-dst">Destination Station</label><select id="cf-dst" required>${stationOpts(item?.destination_station_id || state.stations[1]?.station_id)}</select></div>
      </div>
      <div class="two-col">
        <div class="field"><label for="cf-dep">Departure Time</label><input type="time" id="cf-dep" value="${escapeHtml((item?.departure_time || "08:00:00").slice(0, 5))}" required></div>
        <div class="field"><label for="cf-arr">Arrival Time</label><input type="time" id="cf-arr" value="${escapeHtml((item?.arrival_time || "14:00:00").slice(0, 5))}" required></div>
      </div>
    `;
  } else if (entity === "schedules") {
    if (id) {
      const item = state.allSchedules.find((s) => s.schedule_id === id);
      if (item.closed) return showAlert("Past departures are read-only.");
      activeCrudMode.original = item;
      title.textContent = `Edit Schedule (${item.train_number} - ${item.class_code})`;
      const held = item.unreserved - item.available_seats;
      fields.innerHTML = `
        <p class="scope-note">${dayLabel(item.journey_date)} · ${item.departure_time.slice(0, 5)} IST · ${item.booked} booked · ${held} held for payment</p>
        <div class="field"><label for="cf-avail">${item.managed ? "Seats managed by coach or quota chart" : "Seats before temporary holds"}</label><input type="number" id="cf-avail" min="${held}" max="${item.total_seats - item.booked}" value="${item.unreserved}" ${item.managed ? "readonly" : "required"}></div>
        <div class="field"><label for="cf-status">Schedule Status</label>
          <select id="cf-status" required>
            ${["Scheduled", "Delayed", "Cancelled"]
              .map(
                (st) =>
                  `<option value="${st}" ${item.status === st ? "selected" : ""} ${st === "Cancelled" && (item.has_tickets || held) ? "disabled" : ""}>${st}</option>`,
              )
              .join("")}
          </select>
        </div>
        <p class="muted">Changes apply to this class only.${item.has_tickets || held ? " Resolve active tickets and payment holds before cancelling this service." : ""}</p>
      `;
    } else {
      title.textContent = "Add Train Schedule";
      const trainsWithClasses = state.trains.filter((t) => t.classes.length > 0);
      if (!trainsWithClasses.length) {
        showAlert("Configure at least one class for a train before adding a schedule.");
        return;
      }
      const trainOpts = trainsWithClasses
        .map(
          (t) =>
            `<option value="${t.train_id}">${escapeHtml(t.train_number)} - ${escapeHtml(t.train_name)}</option>`,
        )
        .join("");
      const tomorrow = indiaDay(1);
      if (seed) title.textContent = "Repeat departure · " + seed.train_number;
      fields.innerHTML = `
        <div class="field"><label for="cf-sch-train">Train</label><select id="cf-sch-train" required>${trainOpts}</select></div>
        <div class="field"><label for="cf-sch-class">Coach Class</label><select id="cf-sch-class" required></select></div>
        <div class="field"><label for="cf-sch-date">Journey Date</label><input type="date" id="cf-sch-date" min="${indiaDay()}" value="${tomorrow}" required></div>
        <p class="scope-note" id="schedule-note" role="status"></p>
      `;
      const preview = () => {
        const train = trainsWithClasses.find((t) => t.train_id === Number(staff("cf-sch-train").value));
        const day = staff("cf-sch-date").value;
        const duplicate = state.allSchedules.some(
          (row) => row.class_id === Number(staff("cf-sch-class").value) && row.journey_date === day,
        );
        staff("schedule-note").textContent =
          `${train.source_code} ${train.departure_time.slice(0, 5)} → ${train.destination_code} ${train.arrival_time.slice(0, 5)} IST. ` +
          (duplicate
            ? "This class is already scheduled for that date. Choose another date or class."
            : "This adds a new departure for the selected class at full capacity.");
        staff("cf-sch-date").setCustomValidity(
          duplicate ? "This departure already exists. Choose another date or class." : "",
        );
      };
      const syncClasses = () => {
        const tid = Number(document.getElementById("cf-sch-train").value);
        const tr = state.trains.find((t) => t.train_id === tid);
        document.getElementById("cf-sch-class").innerHTML = (tr?.classes || [])
          .map(
            (c) =>
              `<option value="${c.class_id}">${escapeHtml(c.class_code)} (${c.total_seats} seats, ${rupees(c.base_fare)})</option>`,
          )
          .join("");
      };
      if (seed) staff("cf-sch-train").value = seed.train_id;
      syncClasses();
      if (seed) staff("cf-sch-class").value = seed.class_id;
      preview();
      staff("cf-sch-train").onchange = () => {
        syncClasses();
        preview();
      };
      staff("cf-sch-class").onchange = staff("cf-sch-date").oninput = preview;
    }
  } else if (entity === "passengers") {
    const item = id ? state.passengers.find((p) => p.passenger_id === id) : {};
    title.textContent = id ? "Edit Passenger" : "Add Passenger";
    fields.innerHTML = `
      <div class="field"><label for="cf-pname">Full Name</label><input type="text" id="cf-pname" value="${escapeHtml(item?.full_name || "")}" required></div>
      <div class="two-col">
        <div class="field"><label for="cf-pemail">Email</label><input type="email" id="cf-pemail" value="${escapeHtml(item?.email || "")}" required></div>
        <div class="field"><label for="cf-pphone">Phone</label><input type="tel" id="cf-pphone" value="${escapeHtml(item?.phone || "")}" required></div>
      </div>
      <div class="two-col">
        <div class="field"><label for="cf-page">Age</label><input type="number" id="cf-page" min="1" max="120" value="${escapeHtml(item?.age || 25)}" required></div>
        <div class="field"><label for="cf-pgender">Gender</label>
          <select id="cf-pgender" required>
            ${["Male", "Female", "Other"]
              .map((g) => `<option value="${g}" ${item?.gender === g ? "selected" : ""}>${g}</option>`)
              .join("")}
          </select>
        </div>
      </div>
    `;
  }

  if (entity === "trains" && id && state.allSchedules.some((r) => r.train_id === id)) {
    for (const key of ["cf-src", "cf-dst", "cf-dep", "cf-arr"]) staff(key).disabled = true;
    fields.insertAdjacentHTML(
      "beforeend",
      '<p class="muted">Route and times are locked to preserve existing departures.</p>',
    );
  }
  if (entity === "passengers" && state.passengers.find((p) => p.passenger_id === id)?.registered) {
    staff("cf-pemail").readOnly = true;
    staff("cf-pemail").closest(".field").querySelector("label").textContent = "Sign-in email · locked";
  }
  dlg.showModal();
}

async function submitCrudForm(e) {
  e.preventDefault();
  const errBox = document.getElementById("crud-form-error");
  errBox.hidden = true;
  const { entity, mode, id, original } = activeCrudMode;
  const submitter = staff("crud-form").querySelector('[type="submit"]');
  if (submitter.disabled) return;
  submitter.disabled = true;

  try {
    if (mode === "add-class") {
      await apiFetch("/api/train-classes", {
        method: "POST",
        body: JSON.stringify({
          train_id: document.getElementById("cf-train-id").value,
          class_code: document.getElementById("cf-class-code").value,
          total_seats: document.getElementById("cf-total-seats").value,
          base_fare: document.getElementById("cf-base-fare").value,
        }),
      });
    } else if (entity === "stations") {
      const payload = {
        station_code: document.getElementById("cf-code").value,
        station_name: document.getElementById("cf-name").value,
        city: document.getElementById("cf-city").value,
        state: document.getElementById("cf-state").value,
      };
      await apiFetch(id ? `/api/stations/${id}` : "/api/stations", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
    } else if (entity === "trains") {
      const payload = {
        train_number: document.getElementById("cf-tnum").value,
        train_name: document.getElementById("cf-tname").value,
        train_type: document.getElementById("cf-ttype").value,
        source_station_id: document.getElementById("cf-src").value,
        destination_station_id: document.getElementById("cf-dst").value,
        departure_time: document.getElementById("cf-dep").value,
        arrival_time: document.getElementById("cf-arr").value,
      };
      await apiFetch(id ? `/api/trains/${id}` : "/api/trains", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
    } else if (entity === "schedules") {
      if (id) {
        await apiFetch(`/api/schedules/${id}`, {
          method: "PUT",
          body: JSON.stringify({
            available_seats: document.getElementById("cf-avail").value,
            previous_seats: original.unreserved,
            previous_status: original.status,
            status: document.getElementById("cf-status").value,
          }),
        });
      } else {
        await apiFetch("/api/schedules", {
          method: "POST",
          body: JSON.stringify({
            train_id: document.getElementById("cf-sch-train").value,
            class_id: document.getElementById("cf-sch-class").value,
            journey_date: document.getElementById("cf-sch-date").value,
          }),
        });
      }
    } else if (entity === "passengers") {
      const payload = {
        full_name: document.getElementById("cf-pname").value,
        email: document.getElementById("cf-pemail").value,
        phone: document.getElementById("cf-pphone").value,
        age: document.getElementById("cf-page").value,
        gender: document.getElementById("cf-pgender").value,
      };
      await apiFetch(id ? `/api/passengers/${id}` : "/api/passengers", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
    }

    document.getElementById("crud-dialog").close();
    showAlert("Record saved successfully.", "success");
    if (entity === "schedules" && workspace === "schema" && !id) resetBoard();
    await refreshDesk();
  } catch (err) {
    errBox.textContent = err.message;
    errBox.hidden = false;
  } finally {
    submitter.disabled = false;
  }
}

async function handleCrudDelete(id, label) {
  const entity = state.activeEntity;
  const ok = await confirmAction(
    `Delete ${entity.slice(0, -1)}?`,
    `Delete "${label}"${entity === "trains" ? " and its travel classes" : ""}? This cannot be undone.`,
    "Delete",
  );
  if (!ok) return;

  try {
    await apiFetch(`/api/${entity}/${id}`, { method: "DELETE" });
    showAlert(`Deleted "${label}".`, "success");
    await refreshDesk();
  } catch (err) {
    showAlert(err.message);
  }
}

// ---------------------------------------------------------------------------
// View 5: Live SQL Reports
// ---------------------------------------------------------------------------
async function loadReportQueries() {
  const list = await apiFetch("/api/reports/queries");
  state.reportQueries = list.filter((q) => q.key !== "explain_index");
  const wrap = document.getElementById("sql-query-buttons");
  wrap.innerHTML = state.reportQueries
    .map(
      (q) => `
      <button type="button" class="sql-pick-btn" data-query-key="${escapeHtml(q.key)}">
        ${escapeHtml(q.title)}
      </button>
    `,
    )
    .join("");
}

let reportId = 0;
async function runReportQuery(key) {
  const id = ++reportId;
  for (const btn of document.querySelectorAll(".sql-pick-btn")) {
    btn.classList.toggle("active", btn.dataset.queryKey === key);
    btn.setAttribute("aria-pressed", String(btn.dataset.queryKey === key));
  }
  try {
    const res = await apiFetch(`/api/reports/queries/${encodeURIComponent(key)}`);
    if (id !== reportId) return;
    document.getElementById("sql-lab-output").hidden = false;
    document.getElementById("sql-lab-title").textContent = res.title;
    document.getElementById("sql-report-desc").textContent = res.description;
    document.getElementById("sql-lab-code").textContent = res.sql;

    const thead = document.getElementById("sql-lab-thead");
    const tbody = document.getElementById("sql-lab-tbody");
    function cell(c, v) {
      if (["total_revenue", "train_revenue", "base_fare"].includes(c)) return rupees(v);
      if (c === "occupancy_pct") return Number(v) + "%";
      if (c === "journey_date") return dayLabel(v);
      if (c === "departure_time") return escapeHtml(v.slice(0, 5));
      return escapeHtml(v);
    }
    thead.innerHTML = `<tr>${res.columns.map((c) => `<th>${escapeHtml(c.replaceAll("_", " ").replace(" pct", " %"))}</th>`).join("")}</tr>`;
    tbody.innerHTML = res.rows.length
      ? res.rows
          .map((row) => `<tr>${res.columns.map((c) => `<td>${cell(c, row[c])}</td>`).join("")}</tr>`)
          .join("")
      : `<tr><td colspan="${res.columns.length || 1}" class="empty-cell">No matching records.</td></tr>`;
    labelRows("sql-lab-tbody");
  } catch (err) {
    if (id !== reportId) return;
    staff("sql-lab-output").hidden = true;
    throw err;
  }
}

// ---------------------------------------------------------------------------
// Navigation & Event Wiring
// ---------------------------------------------------------------------------
document.addEventListener("DOMContentLoaded", async () => {
  setupDialogLightDismiss();

  // Close buttons on dialogs
  for (const btn of document.querySelectorAll("[data-close-dialog]")) {
    btn.addEventListener("click", () => {
      document.getElementById(btn.dataset.closeDialog).close();
    });
  }

  document.getElementById("alert-close").addEventListener("click", hideAlert);

  if (isAdmin) {
    // CRUD events
    for (const btn of document.querySelectorAll(".subnav-btn")) {
      btn.addEventListener("click", () => {
        selectEntity(btn.dataset.entity);
      });
    }

    document.getElementById("crud-add-btn").addEventListener("click", () => openCrudModal("create"));
    document
      .getElementById("crud-secondary-btn")
      .addEventListener("click", () => openCrudModal("add-class"));
    document.getElementById("crud-form").addEventListener("submit", submitCrudForm);

    document.getElementById("crud-tbody").addEventListener("click", (e) => {
      const editBtn = e.target.closest(".crud-edit");
      const delBtn = e.target.closest(".crud-del");
      if (editBtn) openCrudModal("edit", Number(editBtn.dataset.id));
      if (delBtn) handleCrudDelete(Number(delBtn.dataset.id), delBtn.dataset.label);
    });

    // SQL Lab events
    document.getElementById("sql-query-buttons").addEventListener("click", (e) => {
      const btn = e.target.closest(".sql-pick-btn");
      if (btn) {
        hideAlert();
        runReportQuery(btn.dataset.queryKey).catch((err) => showAlert(err.message));
      }
    });
  }
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
