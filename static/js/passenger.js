import { booking } from "./reservation.js";

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const screen = $("#screen"),
  progress = $("#progress");
const escape = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (s) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[s],
  );
const icon = (id) => `<svg aria-hidden="true" class="icon"><use href="#i-${id}"/></svg>`;
const money = (value) =>
  Number(value).toLocaleString("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });
const short = (day) =>
  new Date(day + "T12:00:00").toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
const shift = (day, n) => new Date(Date.parse(day + "T12:00Z") + n * 86400000).toISOString().slice(0, 10);
const time = (s) => s.slice(0, 5);
const station = (id) => data.stations.find((s) => s.station_id === id);
const city = (id) => escape(station(id)?.city);
const opt = (value, label, selected) =>
  `<option value="${escape(value)}" ${value === selected ? "selected" : ""}>${escape(label)}</option>`;
const empty = (msg) =>
  `<div class="card"><h3>${escape(msg)}</h3><p class="muted">Try a different date, route or class.</p><button class="link" data-nav="home">Edit search</button></div>`;
const steps = ["Search", "Choose train", "Pick berths", "Review & rules", "Payment", "Ticket"];
const images = {
  BCT: ["mumbai", "Gateway of India"],
  HWH: ["kolkata", "Howrah Bridge at night"],
  JP: ["jaipur", "Hawa Mahal, Jaipur"],
  SBC: ["bengaluru", "Vidhana Soudha, Bengaluru"],
};
let data,
  clockOffset = 0,
  historyRows = [],
  query,
  offers = [],
  revision = 0;
const ui = {
  $,
  $$,
  escape,
  icon,
  money,
  short,
  time,
  city,
  station,
  opt,
  api,
  show,
  error,
  screen,
  home,
  strip,
  results,
  now: () => Date.now() + clockOffset,
  get query() {
    return query;
  },
  get history() {
    return historyRows;
  },
  get today() {
    return data.today;
  },
  get profile() {
    return data.profile;
  },
};
const flow = booking(ui);
async function api(path, body) {
  const res = await fetch(
    "/api/" + path,
    body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {},
  );
  const serverTime = Date.parse(res.headers.get("Date"));
  if (Number.isFinite(serverTime)) clockOffset = serverTime - Date.now();
  if (res.status === 401) {
    location.replace("/login?counter=passenger");
    throw Error("Sign in again.");
  }
  const value = await res.json().catch(() => ({ error: "Couldn’t reach the service. Try again." }));
  if (!res.ok || value.error) throw Error(value.error || "Request failed. Please try again.");
  return value;
}
function error(msg = "") {
  $("#notice").hidden = !msg;
  $("#notice").textContent = msg;
  if (msg) $("#notice").scrollIntoView({ block: "nearest" });
}
function show(n, html, focus = true) {
  revision++;
  document.body.dataset.step = n;
  progress.hidden = n < 0;
  if (!progress.children.length)
    progress.innerHTML =
      steps.map((x) => `<span>${x}</span>`).join("") +
      icon("train").replace('class="icon"', 'class="icon marker"');
  progress.style.setProperty("--step", Math.max(0, n));
  $$("span", progress).forEach((el, i) => {
    el.classList.toggle("done", i < n);
    if (i === n) el.setAttribute("aria-current", "step");
    else el.removeAttribute("aria-current");
  });
  $$("nav button").forEach((btn) => {
    if (btn.dataset.nav === (n < 0 ? "bookings" : "home")) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  error();
  screen.setAttribute("aria-label", steps[n] || "My bookings");
  screen.innerHTML = html;
  if (focus) {
    window.scrollTo({ top: 0, behavior: "instant" });
    $("#main").focus({ preventScroll: true });
  }
}
function stationField(id, name) {
  return `<div class="station"><label>${name}${icon(id === "from" ? "train" : "pin")}<input id="${id}" role="combobox" aria-autocomplete="list" aria-haspopup="listbox" aria-controls="${id}-list" aria-expanded="false" autocomplete="off" placeholder="City or station code" required></label>
  <div class="picker" id="${id}-list" role="listbox" aria-label="${name} stations" hidden></div>
  ${id === "from" ? `<button type="button" class="swap" aria-label="Swap stations">${icon("swap")}</button>` : ""}</div>`;
}
function picker(id, initial) {
  const input = $("#" + id),
    list = $("#" + id + "-list");
  let selected,
    items = [],
    index = -1;
  function close() {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  function set(value) {
    selected = value;
    input.value = value ? value.city + " · " + value.station_code : "";
    input.setCustomValidity("");
    close();
  }
  function draw() {
    index = -1;
    const text = selected ? "" : input.value.trim().toLowerCase();
    items = data.stations.filter((s) =>
      [s.city, s.station_code, s.station_name].some((x) => x.toLowerCase().includes(text)),
    );
    list.innerHTML =
      items
        .map(
          (s, i) =>
            `<button id="${id}-opt-${i}" type="button" role="option" tabindex="-1" data-index="${i}">${escape(s.city)} · ${escape(s.station_code)}<small>${escape(s.station_name)}</small></button>`,
        )
        .join("") || "<p>No matching station</p>";
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }
  input.onfocus = () => {
    input.select();
    draw();
  };
  input.onclick = () => {
    if (list.hidden) draw();
  };
  input.oninput = () => {
    input.setCustomValidity("");
    selected = null;
    draw();
  };
  input.onblur = () => {
    if (!selected) {
      const exact = items.find((s) =>
        [s.city, s.station_code, s.station_name].some(
          (x) => x.toLowerCase() === input.value.trim().toLowerCase(),
        ),
      );
      if (exact || items.length === 1) set(exact || items[0]);
    }
    close();
  };
  list.onmousedown = (e) => e.preventDefault();
  list.onclick = (e) => {
    const b = e.target.closest("button");
    if (b) set(items[b.dataset.index]);
  };
  input.onkeydown = (e) => {
    if (e.key === "Escape") close();
    if (e.key === "Enter" && !list.hidden) {
      e.preventDefault();
      set(items[Math.max(index, 0)]);
    }
    if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
    e.preventDefault();
    if (list.hidden) draw();
    if (!items.length) return;
    index = (index + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    $$("button", list).forEach((b, i) => b.setAttribute("aria-selected", index === i));
    const active = list.children[index];
    input.setAttribute("aria-activedescendant", active.id);
    active.scrollIntoView({ block: "nearest" });
  };
  set(station(initial));
  return {
    set,
    get: () => selected,
    invalid(msg) {
      input.setCustomValidity(msg);
      input.reportValidity();
    },
  };
}
async function home(preset = query) {
  show(0, '<div class="skeleton">Loading journey planner…</div>');
  const id = revision;
  try {
    const loaded = await Promise.all([api("passenger/home"), api("bookings")]);
    if (id !== revision) return;
    [data, historyRows] = loaded;
    dashboard(preset || {});
  } catch (e) {
    if (id === revision) {
      screen.innerHTML = '<button class="secondary" data-nav="home">Try again</button>';
      error(e.message);
    }
  }
}
function dashboard(q) {
  const notices = [
    ...data.notices.map((x) => x.message),
    ...data.disruptions.map(
      (d) => d.train_number + " " + d.train_name + " · " + short(d.journey_date) + " · " + d.status,
    ),
  ];
  const photos = data.popular
    .map((r, i) => {
      const [file, alt] = images[station(r.destination_id).station_code] || [
        "konkan",
        "View from the Konkan Railway",
      ];
      return `<button class="photo" data-route="${i}"><img src="/static/assets/photos/${file}.jpg" alt="${alt}"><span>From ${city(r.source_id)}<span class="big">${city(r.destination_id)}</span></span>${icon("arrow")}</button>`;
    })
    .join("");
  show(
    0,
    `<form id="search" class="card search"><div class="inputs">
    ${stationField("from", "From")}${stationField("to", "To")}
    <label>Journey date<input type="date" required min="${data.today}" id="day" value="${q.journey_date >= data.today ? q.journey_date : data.today}"></label></div>
    <div class="fields"><label>Travel class<select id="class"><option value="">All classes</option>${data.classes.map((c) => opt(c.class_code, { SL: "Sleeper", CC: "Chair Car", "1A": "First AC", "2A": "AC 2 Tier", "3A": "AC 3 Tier" }[c.class_code] + " · " + c.class_code, q.class_code)).join("")}</select></label>
    <label>Quota<select id="quota"><option value="">${data.quotas.length ? "All quotas" : "No quota specified"}</option>${data.quotas.map((v) => opt(v.quota, v.quota, q.quota)).join("")}</select></label>
    <label>Passengers<select id="qty">${[1, 2, 3, 4, 5, 6].map((n) => opt(n, n + " passenger" + (n > 1 ? "s" : ""), q.travellers)).join("")}</select></label>
    <button class="primary">${icon("search")} Search trains</button></div>
    <div class="tags">${icon("clock")}<strong>Recent searches</strong>
    ${data.recent.map((r, i) => `<button type="button" data-recent="${i}">${city(r.source_id)} → ${city(r.destination_id)} · ${short(r.journey_date)}</button>`).join("") || '<span class="muted">Your recent routes will appear here.</span>'}</div></form>
    <div class="columns"><div class="stack">
    <section><div class="between"><h2>${icon("map")} Popular routes</h2><small>Based on confirmed trips</small></div><div class="photos">${photos || "No booked routes yet."}</div></section>
    <section class="card"><div class="between"><h2>${icon("train")} Upcoming trips</h2><button class="link" data-nav="bookings">My bookings →</button></div>
    <div id="trips"></div></section></div>
    <aside class="stack"><form id="pnr" class="card dark"><h2>${icon("ticket")} Check PNR status</h2><p>Find a ticket in your account.</p>
    <div class="row"><input aria-label="PNR number" name="pnr" placeholder="Enter PNR" required pattern="[a-zA-Z0-9]{1,12}" maxlength="12"><button class="primary">Check</button></div></form>
    <section class="card"><h2>${icon("bell")} Announcements</h2>${notices.map((s) => `<div class="item row"><span class="dot"></span>${escape(s)}</div>`).join("") || '<p class="muted">No current service notices.</p>'}</section>
    <section class="card"><h2>${icon("info")} Travel tips</h2><p class="item">Check the station code before booking. Some cities have several stations.</p><p class="item">Save your ticket offline before leaving for the station.</p></section></aside></div>`,
  );
  flow.upcoming();
  const from = picker("from", q.source_id),
    to = picker("to", q.destination_id);
  $(".swap").onclick = () => {
    const a = from.get();
    from.set(to.get());
    to.set(a);
  };
  $$("[data-route]").forEach(
    (btn) =>
      (btn.onclick = () => {
        const r = data.popular[btn.dataset.route];
        from.set(station(r.source_id));
        to.set(station(r.destination_id));
        $("#day").focus();
      }),
  );
  $$("[data-recent]").forEach((btn) => (btn.onclick = () => dashboard(data.recent[btn.dataset.recent])));
  $("#search").onsubmit = (e) => {
    e.preventDefault();
    if (!from.get()) return from.invalid("Choose a departure station.");
    if (!to.get() || to.get() === from.get()) return to.invalid("Choose a different destination.");
    search({
      source_id: from.get().station_id,
      destination_id: to.get().station_id,
      journey_date: $("#day").value,
      class_code: $("#class").value,
      quota: $("#quota").value,
      travellers: Number($("#qty").value),
    });
  };
  $("#pnr").onsubmit = (e) => {
    e.preventDefault();
    flow.ticket(e.target.elements.pnr.value);
  };
}
function matching(rows) {
  return rows.filter((r) => !query.class_code || query.class_code === r.class_code);
}
function bookable(r) {
  return !!r.schedule_id && r.open && r.available >= query.travellers;
}
function strip(selected) {
  return `<div class="days" aria-label="Compare travel dates">${Array.from({ length: 7 }, (_, i) => {
    const day = shift(query.journey_date, i - 3);
    const pool = offers.filter(
      (r) =>
        r.journey_date === day &&
        (!selected ||
          (r.train_id === selected.train_id &&
            r.class_code === selected.class_code &&
            r.quota === selected.quota)),
    );
    const rows = selected ? pool : matching(pool);
    const sorted = rows.filter((r) => r.open).sort((a, b) => a.fare.total - b.fare.total);
    const best = sorted.find(bookable);
    const cheapest = best || sorted[0];
    const state =
      day < data.today
        ? "Past"
        : rows.some((x) => x.open)
          ? "No seats available"
          : rows.length
            ? "Closed"
            : "No service";
    return `<button data-day="${day}" ${i === 3 ? 'aria-current="date"' : ""} ${day < data.today ? "disabled" : ""}>${short(day)}<small>${best ? best.available + " free" : state}</small><b>${cheapest ? money(cheapest.fare.total) : "—"}</b></button>`;
  }).join("")}</div>`;
}
async function search(q, selected = null, move = 0) {
  query = q;
  revision++;
  if (!move) show(1, '<div class="skeleton">Checking available trains…</div>');
  const current = revision;
  try {
    const rows = await api("passenger/search", query);
    if (revision !== current) return;
    offers = rows;
    const chosen =
      selected &&
      offers.find(
        (r) =>
          r.journey_date === q.journey_date &&
          bookable(r) &&
          (selected.schedule_id
            ? r.schedule_id === selected.schedule_id
            : r.train_id === selected.train_id &&
              r.class_code === selected.class_code &&
              r.quota === selected.quota),
      );
    if (chosen) return flow.pick(chosen, move);
    results(move);
    if (selected) error("No seats available in the selected class on this date.");
  } catch (e) {
    if (revision === current) {
      show(1, empty("Couldn’t load trains"));
      error(e.message);
    }
  }
}
function days(move = 0, selected = null) {
  const bar = $(".days");
  const active = $("[aria-current=date]", bar);
  bar.scrollLeft = active.offsetLeft - bar.offsetLeft - (bar.clientWidth - active.offsetWidth) / 2;
  if (move && !matchMedia("(prefers-reduced-motion: reduce)").matches)
    bar.animate([{ transform: "translateX(" + move * 30 + "px)" }, { transform: "none" }], {
      duration: 220,
      easing: "ease-out",
    });
  $$("[data-day]", bar).forEach(
    (btn) =>
      (btn.onclick = () => {
        const day = btn.dataset.day;
        if (day !== query.journey_date)
          search({ ...query, journey_date: day }, selected, day > query.journey_date ? 1 : -1);
      }),
  );
}
ui.days = days;
function journeyTitle() {
  return `<div class="between"><div><h2>${city(query.source_id)} → ${city(query.destination_id)}</h2>
    <p class="muted">${short(query.journey_date)} · ${query.travellers} passenger${query.travellers > 1 ? "s" : ""} · ${escape(query.class_code || "All classes")} · ${escape(query.quota || "All quotas")}</p></div>
    <button class="secondary" data-nav="home">Edit search</button></div>`;
}
function results(move = 0) {
  const rows = offers.filter((r) => r.journey_date === query.journey_date && r.open);
  const options = (values, sel) => [...new Set(values)].map((x) => opt(x, x, sel)).join("");
  show(
    1,
    `<section class="card journey">${journeyTitle()}${strip()}<small>Lowest total for your party · Times in IST</small></section>
    <div class="result-grid"><details class="card filters" ${innerWidth > 800 ? "open" : ""}><summary>Filters</summary>
    <div class="stack"><label>Departure<select id="hour"><option value="">Any time</option><option value="0">Before 06:00</option><option value="1">06:00 – 11:59</option><option value="2">12:00 – 17:59</option><option value="3">18:00 onwards</option></select></label>
    <label>Train type<select id="type"><option value="">All types</option>${options(rows.map((r) => r.train_type))}</select></label>
    <label>Class<select id="category"><option value="">All classes</option>${options(
      data.classes.map((c) => c.class_code),
      query.class_code,
    )}</select></label>
    <label class="check"><input type="checkbox" id="available">Available only</label></div></details>
    <section class="stack"><div class="between"><h2 id="count"></h2><label class="row">Sort<select id="sort"><option>Earliest</option><option>Fastest</option><option>Cheapest</option></select></label></div><div class="stack" id="cards"></div></section></div>`,
  );
  days(move);
  const draw = () => {
    const byTrain = new Map();
    for (const r of rows) {
      if ($("#hour").value !== "" && Math.floor(+r.departure_time.slice(0, 2) / 6) !== +$("#hour").value)
        continue;
      if ($("#type").value && $("#type").value !== r.train_type) continue;
      if (!byTrain.has(r.train_id)) byTrain.set(r.train_id, []);
      byTrain.get(r.train_id).push(r);
    }
    const trains = [];
    for (const classes of byTrain.values()) {
      const eligible = classes.filter((c) => !$("#category").value || c.class_code === $("#category").value);
      const free = eligible.filter(bookable);
      if (!eligible.length || ($("#available").checked && !free.length)) continue;
      trains.push({
        classes,
        r: classes[0],
        duration: classes[0].duration ?? Infinity,
        fare: Math.min(...(free.length ? free : eligible).map((c) => Number(c.fare.total))),
        free: Math.max(0, ...free.map((c) => c.available)),
      });
    }
    const valid = trains.filter((t) => t.free);
    const fastest = Math.min(...valid.map((t) => t.duration)),
      cheapest = Math.min(...valid.map((t) => t.fare)),
      most = Math.max(...valid.map((t) => t.free));
    trains.sort((a, b) =>
      $("#sort").value === "Fastest"
        ? a.duration - b.duration
        : $("#sort").value === "Cheapest"
          ? a.fare - b.fare
          : a.r.departure_time.localeCompare(b.r.departure_time),
    );
    $("#count").textContent = trains.length + " train" + (trains.length === 1 ? "" : "s");
    $("#cards").innerHTML =
      trains
        .map(({ r, classes, duration, fare, free }) => {
          const reason = !free
            ? ""
            : valid.length > 1 && valid.every((t) => t.duration !== Infinity) && duration === fastest
              ? "Fastest"
              : valid.length > 1 && fare === cheapest
                ? "Cheapest"
                : free === most
                  ? "Best availability"
                  : "";
          const running = r.running
            ? r.running
                .split(",")
                .map((n) => ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][n])
                .join(" · ")
            : short(r.journey_date);
          return `<article class="card service"><div class="between"><h3>${escape(r.train_name)} <span class="pill">${escape(r.train_number)}</span></h3>${reason ? `<span class="status">Recommended · ${reason}</span>` : ""}</div>
        <p class="muted">${escape(r.train_type)} · Runs ${running}${r.status === "Delayed" ? " · Delayed" : ""}</p>
        <div class="times"><div><b>${time(r.departure_time)}</b>${escape(station(r.source_id).station_code)}</div>
        <div class="line">${Math.floor(duration / 60)}h ${String(duration % 60).padStart(2, "0")}m<div></div>${r.stops ? `<details><summary>${r.stops.split(" · ").length} stops</summary>${escape(r.stops)}</details>` : "Stops not listed"}</div>
        <div><b>${time(r.arrival_time)}</b>${escape(station(r.destination_id).station_code)}${r.arrival_day ? " +" + r.arrival_day + "d" : r.arrival_time < r.departure_time ? " · overnight" : ""}</div></div>
        <div class="chips">${classes
          .map(
            (
              c,
            ) => `<button data-offer="${offers.indexOf(c)}" ${bookable(c) ? "" : "disabled"}><span class="between"><span>${escape(c.class_code)} ${escape(c.quota)}</span><b>${money(c.fare.total)}</b></span>
        <small>${{ SL: "Sleeper", CC: "AC Chair Car", "1A": "First AC", "2A": "AC 2 Tier", "3A": "AC 3 Tier" }[c.class_code]}</small>
        <span class="${bookable(c) ? "green" : "red-text"}">${c.available ? (bookable(c) ? "AVAILABLE " + c.available : "Only " + c.available + " left") : c.queue_kind ? c.queue_kind + (c.queue_position ? " " + c.queue_position : "") : "No seats available"}</span></button>`,
          )
          .join("")}</div>
        <small>Total for ${query.travellers} · Includes charges · UPI discount at payment</small></article>`;
        })
        .join("") || empty("No matching departures");
    $$("[data-offer]").forEach((b) => (b.onclick = () => flow.pick(offers[b.dataset.offer])));
  };
  $$(".result-grid select,.filters input").forEach((el) => (el.onchange = draw));
  draw();
}
document.addEventListener("click", async (event) => {
  if (!event.target.closest("#profile")) $("#profile").open = false;
  const btn = event.target.closest("[data-nav]");
  if (!btn) return;
  if (!(await flow.leave())) return;
  if (btn.dataset.nav === "bookings") return flow.bookings();
  await home();
  if (btn.dataset.nav === "pnr") $("#pnr input")?.focus();
});
async function start() {
  const intent = new URLSearchParams(location.hash.slice(1));
  if (location.hash) history.replaceState(null, "", location.pathname);
  await home();
  if (!data) return;
  if (intent.has("bookings")) return flow.bookings();
  if (intent.has("pnr")) return flow.ticket(intent.get("pnr"));
  if (intent.has("schedule")) {
    try {
      const id = Number(intent.get("schedule"));
      const trip = await api("passenger/intent/" + id);
      await search({ ...trip, travellers: Number(intent.get("seats")), quota: "" }, { schedule_id: id });
    } catch (e) {
      error(e.message);
    }
  }
}
start();
