const codes = {
  Lower: "LB",
  Middle: "MB",
  Upper: "UB",
  "Side Lower": "SL",
  "Side Upper": "SU",
  Window: "W",
  Centre: "C",
  Aisle: "A",
};
const idTypes = ["Aadhaar", "Passport", "Voter ID", "Driving licence", "PAN card"];
const duration = (r) =>
  Math.floor(r.duration / 60) + "h " + String(r.duration % 60).padStart(2, "0") + "m";
const proofFields = {
  Aadhaar: [
    "Last 4 Aadhaar digits",
    "[0-9]{4}",
    4,
    "Use only the final four digits. Never enter your full Aadhaar number.",
  ],
  Passport: ["Passport number", "[a-zA-Z0-9]{6,12}", 12, "Enter 6–12 letters or digits."],
  "Voter ID": ["Voter ID (EPIC)", "[a-zA-Z]{3}[0-9]{7}", 10, "Enter 3 letters followed by 7 digits."],
  "PAN card": [
    "PAN number",
    "[a-zA-Z]{5}[0-9]{4}[a-zA-Z]",
    10,
    "Enter 5 letters, 4 digits and a final letter.",
  ],
  "Driving licence": [
    "Driving licence number",
    "[a-zA-Z]{2}[0-9]{13,14}",
    16,
    "Enter the state code and 13–14 digits, without spaces.",
  ],
};
const preferences = {
  SL: ["Lower", "Middle", "Upper", "Side Lower", "Side Upper"],
  "1A": ["Lower", "Upper"],
  "2A": ["Lower", "Upper", "Side Lower", "Side Upper"],
  CC: ["Window", "Centre", "Aisle"],
};

export function booking(ui) {
  const {
    $,
    $$,
    escape: e,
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
  } = ui;
  let offer,
    berths = [],
    chosen = [],
    people = [],
    activeCoach,
    requestId = 0;
  function context() {
    return { schedule_id: offer.schedule_id, quota: offer.quota, travellers: ui.query.travellers };
  }
  function summary(r = offer) {
    return `<div class="between"><div><h2>${e(r.train_name)} <span class="pill">${e(r.train_number)}</span></h2>
      <p>${city(r.source_id)} ${time(r.departure_time)} → ${city(r.destination_id)} ${time(r.arrival_time)}${r.arrival_day ? " (+" + r.arrival_day + "d)" : ""} · ${duration(r)}</p></div>
      <div><strong>${short(r.journey_date)} · ${e(r.class_code)} ${e(r.quota)}</strong><p class="muted">${ui.query.travellers} passenger${ui.query.travellers > 1 ? "s" : ""}</p></div></div>`;
  }
  function next(text, disabled = false, total = offer.fare.total) {
    return `<div class="next"><div><small>Journey total</small><strong>${money(total)}</strong></div>
      <button id="continue" class="primary" ${disabled ? "disabled" : ""}>${text} ${icon("arrow")}</button></div>`;
  }
  function traveller(i) {
    const prior = people[i] || {};
    const options = (list, key) => list.map((x) => opt(x, x, prior[key])).join("");
    return `<fieldset class="person"><legend>Passenger ${i + 1}</legend>
      <div class="between"><strong id="assignment-${i}"></strong>${i === 0 ? '<button type="button" class="link" id="my-profile">Use my details</button>' : ""}</div>
      <div class="person-fields"><label>Full name<input required name="full_name" autocomplete="off" minlength="2" maxlength="100" value="${e(prior.full_name)}"></label>
      <label>Age<input name="age" type="number" inputmode="numeric" min="1" max="120" required value="${e(prior.age)}"></label>
      <label>Gender<select required name="gender"><option value="">Select</option>${options(["Female", "Male", "Other"], "gender")}</select></label>
      <label>Preference<select name="preference">${options(["No preference", ...(preferences[offer.class_code] || preferences.SL)], "preference")}</select></label>
      <label>ID type<select name="id_type" required><option value="">Select ID</option>${options(idTypes, "id_type")}</select></label></div>
      <div class="proof" hidden><label><span></span><input name="id_number" type="text" required disabled autocomplete="off" spellcheck="false" aria-describedby="proof-${i}"></label><small id="proof-${i}"></small></div>
      <small class="field-error red-text" role="alert"></small></fieldset>`;
  }
  function seatName(id) {
    const seat = berths.find((b) => b.inventory_id === id);
    return seat ? e(seat.coach_code) + " · " + seat.berth_no + " " + e(seat.kind) : "";
  }
  function updateAssignments() {
    for (let i = 0; i < ui.query.travellers; i++) {
      $("#assignment-" + i).innerHTML =
        seatName(chosen[i]) ||
        (berths.length ? "Select a place on the coach" : "Seat number unassigned");
    }
    $("#continue").disabled = !!berths.length && chosen.length !== ui.query.travellers;
  }
  function coach() {
    const seats = berths.filter((s) => s.coach_code === activeCoach);
    const types = [...new Set(seats.map((s) => s.kind))];
    const w = (Math.max(...seats.map((b) => b.grid_x)) + 1) * 64 + 28;
    const h = (Math.max(...seats.map((b) => b.grid_y)) + 1) * 56 + 28;
    $("#chart").innerHTML = `<div class="between"><h2>${icon("train")} Coach map</h2>
      <label class="row">Coach<select id="coach">${[...new Set(berths.map((b) => b.coach_code))].map((x) => opt(x, x, activeCoach)).join("")}</select></label></div>
      <div class="legend">${["Available", "Booked", "Held", "Blocked", "Selected"].map((x) => `<span class="${x}">${x}</span>`).join("")}</div>
      <div class="coach-scroll" tabindex="0" aria-label="Scrollable coach"><svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="group" aria-label="Coach ${e(activeCoach)}">
      <rect x="2" y="2" width="${w - 4}" height="${h - 4}" rx="19" fill="#eef3f8" stroke="#546a83" stroke-width="3"/>
      ${seats
        .map((b) => {
          const on = chosen.includes(b.inventory_id);
          const state = on ? "Selected" : b.state;
          return `<g transform="translate(${21 + b.grid_x * 64} ${21 + b.grid_y * 56})">
         <g class="berth ${state}" role="button" tabindex="${b.state === "Available" ? 0 : -1}" data-seat="${b.inventory_id}" aria-label="${seatName(b.inventory_id)}, ${state}" aria-pressed="${on}" aria-disabled="${b.state !== "Available"}">
         <rect y="4" width="50" height="42" rx="8" class="base"/><rect width="50" height="41" rx="8" class="cushion"/>
         <path d="M7 7h36" stroke="white" stroke-width="3" opacity=".55"/>
         <text x="25" y="24">${b.berth_no}</text><text x="25" y="36" font-size="11">${codes[b.kind]}</text></g></g>`;
        })
        .join("")}</svg></div>
      <div class="tags">${types.map((k) => `<span>${e(k)} <b>${seats.filter((s) => s.kind === k && s.state === "Available" && !chosen.includes(s.inventory_id)).length}</b></span>`).join("")}</div>
      <p class="muted">${chosen.length} of ${ui.query.travellers} selected across coaches</p>`;
    $("#coach").onchange = (event) => {
      activeCoach = event.target.value;
      coach();
      $("#coach").focus();
    };
    $$('.berth[aria-disabled="false"]').forEach((node) => {
      node.onclick = () => {
        const id = Number(node.dataset.seat);
        if (chosen.includes(id)) chosen = chosen.filter((v) => v !== id);
        else if (chosen.length < ui.query.travellers) chosen.push(id);
        else return error("Deselect a berth before choosing a different one.");
        const left = $(".coach-scroll").scrollLeft,
          top = $(".coach-scroll").scrollTop;
        error();
        coach();
        updateAssignments();
        $(".coach-scroll").scrollTo(left, top);
        const selected = $('[data-seat="' + id + '"]');
        selected.focus({ preventScroll: true });
        if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
          selected.animate(
            [
              { transform: "translateY(2px)" },
              { transform: "translateY(-5px)" },
              { transform: "translateY(0)" },
            ],
            { duration: 230 },
          );
      };
      node.onkeydown = (event) => {
        if (event.key === " " || event.key === "Enter") {
          event.preventDefault();
          node.onclick();
        }
      };
    });
  }
  function automatic() {
    return `<div class="row"><div class="carriage" aria-hidden="true">${icon("train")}</div><div>
      <h3>${offer.available} seats available · ${e(offer.class_code)}</h3>
      <p class="muted">This service has no published coach chart. You can reserve seats by count. Berth numbers and preferences are not guaranteed.</p></div></div>`;
  }
  function collectPeople() {
    return $$(".person").map((group) =>
      Object.fromEntries(
        $$("input,select", group).map((el) => [
          el.name,
          el.name === "age" && el.value ? Number(el.value) : el.value.trim(),
        ]),
      ),
    );
  }
  async function pick(row, move = 0, back = false) {
    const id = ++requestId;
    if (!back) {
      chosen = [];
      people = move && $("#people") ? collectPeople() : [];
    }
    offer = row;
    show(2, '<div class="skeleton">Checking the coach chart…</div>');
    try {
      const result = await api("passenger/coaches", context());
      if (id !== requestId) return;
      offer = result.offer;
      berths = result.berths;
      chosen = chosen.filter((id) =>
        berths.some((b) => b.inventory_id === id && b.state === "Available"),
      );
      activeCoach = berths[0]?.coach_code;
      show(
        2,
        `<div class="stack"><section class="card journey">${summary()}${ui.strip(offer)}
        <button class="link" id="other" type="button">← Other trains</button></section>
        <section class="card" id="chart">${berths.length ? "" : automatic()}</section>
        <form class="card" id="people"><h2>Passenger details</h2><p class="muted">Enter names as they appear on each traveller’s ID.</p>
        ${Array.from({ length: ui.query.travellers }, (_, i) => traveller(i)).join("")}${next("Continue")}</form></div>`,
      );
      ui.days(move, offer);
      $("#other").onclick = () => ui.results();
      if (berths.length) coach();
      updateAssignments();
      $$(".person").forEach((group, i) => {
        const select = group.elements.id_type,
          input = group.elements.id_number,
          box = $(".proof", group);
        function update(restore = false) {
          const type = select.value;
          input.value = "";
          input.disabled = box.hidden = !type;
          if (!type) return;
          const [label, pattern, max, hint] = proofFields[type];
          $("span", box).textContent = label;
          $("small", box).textContent =
            hint +
            (type === "Aadhaar"
              ? ""
              : " Stored encrypted. Only the last four characters appear on your ticket.");
          input.pattern = pattern;
          input.title = hint;
          input.maxLength = max;
          input.inputMode = type === "Aadhaar" ? "numeric" : "text";
          if (restore) input.value = people[i]?.id_number || "";
        }
        select.onchange = () => update();
        update(true);
      });
      $("#my-profile").onclick = () => {
        const group = $(".person");
        for (const key of ["full_name", "age", "gender"]) group.elements[key].value = ui.profile[key];
        $(".field-error", group).textContent = "";
      };
      $("#people").oninput = (event) => {
        const group = event.target.closest(".person");
        if (group) $(".field-error", group).textContent = "";
      };
      $("#people").onsubmit = (event) => {
        event.preventDefault();
        people = collectPeople();
        const invalid = people.findIndex((p) => p.full_name.length < 2 || !/\p{L}/u.test(p.full_name));
        if (invalid >= 0) {
          const group = $$(".person")[invalid];
          $(".field-error", group).textContent = "Enter the traveller’s full name.";
          group.elements.full_name.focus();
          return;
        }
        review();
      };
    } catch (err) {
      ui.results();
      error(err.message);
    }
  }
  let quote;
  const details = () => ({ ...context(), ids: chosen, people });
  function breakdown(fare) {
    const labels = {
      base_fare: "Base fare",
      reservation: "Reservation charge",
      superfast: "Superfast charge",
      gst: "GST",
      convenience: "Convenience fee",
    };
    return `<h2>Fare breakdown</h2>
      ${Object.entries(labels)
        .map(
          ([key, title]) =>
            `<div class="between fare"><span>${title}</span><strong>${money(fare[key])}</strong></div>`,
        )
        .join("")}
      <div class="between item"><strong>Total</strong><span class="big">${money(fare.total)}</span></div>
      <small class="fare-note">GST applies to AC travel. The convenience fee includes its own GST and is charged once per booking.</small>`;
  }
  async function review() {
    const id = ++requestId;
    show(3, '<div class="skeleton">Rechecking your fare and availability…</div>');
    try {
      const result = await api("passenger/review", details());
      if (id !== requestId) return;
      quote = result;
      offer = quote.offer;
      show(
        3,
        `<section class="card">${summary()}<button class="link" id="edit">← Edit passengers and berths</button>
        ${people
          .map(
            (
              p,
              i,
            ) => `<div class="item between"><div><strong>${i + 1}. ${e(p.full_name)}</strong><p class="muted">${p.age} · ${e(p.gender)} · ${e(p.id_type)} •••• ${e(p.id_number.slice(-4).toUpperCase())}</p></div>
        <div>${seatName(chosen[i]) || "Unassigned"}<p class="muted">${e(p.preference)}</p></div></div>`,
          )
          .join("")}</section>
        <div class="columns review"><article class="card"><h2>${icon("info")} Booking rules</h2>
        <p class="muted">Indian Railways &amp; IRCTC · Open each source for the full terms.</p>
        ${quote.rules
          .map(
            (r) => `<section class="item"><strong>${e(r.topic)}</strong><p>${e(r.summary)}
        ${/^https:\/\//.test(r.source_url) ? `<a class="source" target="_blank" rel="noopener noreferrer" href="${e(r.source_url)}">Source ↗</a>` : "[VERIFY]"}</p></section>`,
          )
          .join("")}
        <label class="item check"><input id="read" type="checkbox"> I have read the rules</label></article>
        <aside class="card totals">${breakdown(offer.fare)}${next("Continue to payment", true)}</aside></div>`,
      );
      $("#edit").onclick = () => pick(offer, 0, true);
      $("#read").onchange = () => {
        $("#continue").disabled = !$("#read").checked;
      };
      $("#continue").onclick = () => payment();
    } catch (err) {
      show(3, '<div class="card"><button class="secondary" id="edit">Return to berths</button></div>');
      $("#edit").onclick = () => pick(offer, 0, true);
      error(err.message);
    }
  }
  let hold = null,
    timer = null,
    busy = false;
  const methods = ["UPI", "Credit / debit card", "Net Banking", "Wallet", "Pay Later"];
  const descriptions = [
    "Approve a simulated UPI request. No UPI ID or PIN is needed.",
    "Choose a card type for the simulation. Never enter a card number or CVV.",
    "Simulate authorisation at your bank without signing in.",
    "Simulate a wallet debit. No wallet is connected.",
    "Simulate paying later. No credit account or loan is created.",
  ];
  async function leave() {
    if (busy) {
      error("Please wait while your request is processed.");
      return false;
    }
    requestId++;
    clearInterval(timer);
    if (hold) {
      const token = hold.token;
      hold = null;
      try {
        await api("passenger/release", { token });
      } catch (err) {
        error(err.message);
      }
    }
    return true;
  }
  async function payment() {
    if (busy) return;
    busy = true;
    const button = $("#continue");
    if (button) {
      button.disabled = true;
      button.textContent = "Reserving…";
    }
    try {
      const start = performance.now();
      hold = await api("passenger/hold", {
        ...details(),
        version: quote.version,
        total: offer.fare.total,
        accepted: true,
      });
      hold.until = start + hold.remaining_ms;
      renderPayment();
    } catch (err) {
      show(
        3,
        '<section class="card"><h2>Reservation could not be held</h2><button class="link" id="edit">Recheck your selection</button></section>',
      );
      $("#edit").onclick = () => pick(offer, 0, true);
      error(err.message);
    } finally {
      busy = false;
    }
  }
  function renderPayment() {
    show(
      4,
      `<section class="card">${summary()}</section><div class="columns"><section class="card">
      <div class="between"><h2>Payment method</h2><span class="pill">Simulation only</span></div>
      <div class="pay-tabs" role="tablist" aria-label="Payment method">${methods.map((name, i) => `<button role="tab" aria-controls="method" id="tab${i}">${name}</button>`).join("")}</div>
      <div role="tabpanel" tabindex="0" id="method"></div>
      <label class="check item"><input type="checkbox" id="decline"> Simulate a declined payment</label>
      <button class="link" id="return">← Release seats and return to review</button></section>
      <aside class="card totals"><div class="timer">${icon("clock")} Seats held for <strong role="timer" id="time"></strong></div>
        <div id="payment-fare" aria-live="polite">${breakdown(hold.fare)}</div>${next("Pay " + money(hold.fare.total))}</aside></div>`,
    );
    let current = 0;
    const tabs = $$("[role=tab]");
    function activate(i) {
      current = i;
      const fare = i === 0 ? hold.upi : hold.fare;
      $("#payment-fare").innerHTML = breakdown(fare);
      $(".next strong").textContent = money(fare.total);
      $("#continue").innerHTML = "Pay " + money(fare.total) + " " + icon("arrow");
      tabs.forEach((tab, n) => {
        tab.setAttribute("aria-selected", n === i);
        tab.tabIndex = n === i ? 0 : -1;
      });
      $("#method").setAttribute("aria-labelledby", "tab" + i);
      $("#method").innerHTML =
        `<h3>${methods[i]}</h3><p>${descriptions[i]}</p>${i === 1 ? '<label>Card type<select id="card-type"><option>Credit Card</option><option>Debit Card</option></select></label>' : ""}`;
    }
    activate(0);
    tabs.forEach((tab, i) => {
      tab.onclick = () => activate(i);
      tab.onkeydown = (event) => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        activate(
          event.key === "Home"
            ? 0
            : event.key === "End"
              ? tabs.length - 1
              : (i + tabs.length + (event.key === "ArrowLeft" ? -1 : 1)) % tabs.length,
        );
        tabs[current].focus();
      };
    });
    $("#return").onclick = async () => {
      if (await leave()) review();
    };
    $("#continue").onclick = () =>
      submitPayment(current === 1 ? $("#card-type").value : methods[current], $("#decline").checked);
    const mobileClock = document.createElement("small");
    mobileClock.className = "mobile-countdown";
    $(".next>div").append(mobileClock);
    const tick = () => {
      if (!hold || !$("#time")) return;
      const left = Math.ceil((hold.until - performance.now()) / 1000);
      $("#time").textContent =
        Math.floor(Math.max(0, left) / 60) + ":" + String(Math.max(0, left) % 60).padStart(2, "0");
      mobileClock.textContent = "Time left " + $("#time").textContent;
      if (left <= 0) {
        clearInterval(timer);
        const token = hold.token;
        hold = null;
        api("passenger/release", { token }).catch(() => {});
        failure("Your reservation expired. The seats have been released.");
      }
    };
    timer = setInterval(tick, 500);
    tick();
  }
  function failure(message, action = payment) {
    show(
      4,
      `<div class="card outcome"><h2>Payment incomplete</h2><p>${e(message)}</p>
      <div class="row"><button class="primary" id="continue">Retry</button><button class="secondary" id="return">Review journey</button></div></div>`,
    );
    $("#continue").onclick = action;
    $("#return").onclick = async () => {
      if (await leave()) review();
    };
  }
  async function submitPayment(method, declined) {
    if (busy || !hold) return;
    busy = true;
    clearInterval(timer);
    show(
      4,
      `<section class="card outcome" role="status"><div class="processing">${icon("train")}</div><h2>Processing ${money((method === "UPI" ? hold.upi : hold.fare).total)}</h2>
      <p>Simulating ${e(method)} payment. Please keep this page open.</p></section>`,
    );
    try {
      const [result] = await Promise.all([
        api("passenger/payment", { token: hold.token, method, declined }),
        new Promise((resolve) => setTimeout(resolve, 1100)),
      ]);
      hold = null;
      if (result.failure) failure(result.failure);
      else {
        people = [];
        await ticket(result.pnr, true);
      }
    } catch (err) {
      failure(err.message + " Retry checks the same payment before creating a ticket.", () =>
        submitPayment(method, declined),
      );
    } finally {
      busy = false;
    }
  }
  // Recheck open ticket and history views when a timetable boundary passes.
  // The server remains authoritative even if the browser was asleep.
  let journeyTimer;
  function watchJourneys(rows, current, refresh) {
    clearTimeout(journeyTimer);
    let next = Infinity;
    for (const t of rows) {
      if (t.booking_status === "Cancelled") continue;
      if (!t.closed) next = Math.min(next, Date.parse(t.departure_at));
      else if (t.journey_status === "Departed") next = Math.min(next, Date.parse(t.arrival_at));
    }
    if (!Number.isFinite(next)) return;
    journeyTimer = setTimeout(
      () => {
        if (current.isConnected) refresh();
      },
      Math.min(2147483000, Math.max(500, next - ui.now() + 150)),
    );
  }
  function group(t) {
    if (t.booking_status === "Cancelled" || t.schedule_status === "Cancelled") return "Cancelled";
    return t.closed ? "Past" : "Upcoming";
  }
  function trip(b) {
    return `<div class="item between"><div><h3>${e(b.source_code)} → ${e(b.destination_code)}</h3>
      <p>${e(b.train_name)} · ${e(b.class_code)}</p><p class="muted">${short(b.journey_date)} · ${time(b.departure_time)} IST · ${duration(b)} · ${money(b.total_fare)} · ${e(b.ticket_status)}</p></div>
      <button class="secondary" data-ticket="${e(b.pnr_number)}">View ${e(b.pnr_number)} ${icon("arrow")}</button></div>`;
  }
  function upcoming() {
    const trips = $("#trips");
    const future = ui.history.filter(
      (b) => group(b) === "Upcoming" && Date.parse(b.departure_at) > ui.now(),
    );
    watchJourneys(future, trips, upcoming);
    trips.innerHTML =
      future
        .sort((a, b) =>
          (a.journey_date + a.departure_time).localeCompare(b.journey_date + b.departure_time),
        )
        .slice(0, 3)
        .map(trip)
        .join("") ||
      '<p class="muted">No upcoming journeys. Your next reservation will appear here.</p>';
  }
  screen.addEventListener("click", (event) => {
    const button = event.target.closest("[data-ticket]");
    if (button) ticket(button.dataset.ticket);
  });
  async function bookings(selected = "Upcoming") {
    const id = ++requestId;
    show(-1, '<div class="skeleton">Loading your bookings…</div>');
    try {
      const list = await api("bookings");
      if (id !== requestId) return;
      show(
        -1,
        `<section class="card"><div class="between"><h2>${icon("ticket")} My bookings</h2>
        <button class="primary" data-nav="home">Book a ticket</button></div>
        <div class="pay-tabs">${["Upcoming", "Past", "Cancelled"].map((x) => `<button data-list="${x}">${x} (${list.filter((t) => group(t) === x).length})</button>`).join("")}</div>
        <div id="tickets"></div></section>`,
      );
      function filter(value) {
        $$("[data-list]").forEach((btn) => btn.setAttribute("aria-pressed", btn.dataset.list === value));
        $("#tickets").innerHTML =
          list
            .filter((t) => group(t) === value)
            .map(trip)
            .join("") || `<p class="muted">No ${value.toLowerCase()} bookings.</p>`;
      }
      $$("[data-list]").forEach((btn) => (btn.onclick = () => filter(btn.dataset.list)));
      filter(selected);
      watchJourneys(list, $("#tickets"), () =>
        bookings($('[data-list][aria-pressed="true"]').dataset.list),
      );
    } catch (err) {
      error(err.message);
      screen.innerHTML = '<button class="secondary" data-nav="bookings">Retry</button>';
    }
  }
  async function ticket(pnr, justPaid = false) {
    if (!/^[a-zA-Z0-9]{1,12}$/.test(pnr)) return error("Enter a valid PNR.");
    const id = ++requestId;
    show(justPaid ? 5 : -1, '<div class="skeleton">Fetching your ticket…</div>');
    try {
      const t = await api("passenger/ticket/" + encodeURIComponent(pnr));
      if (id !== requestId) return;
      const code = e(t.pnr_number);
      show(
        justPaid ? 5 : -1,
        `<div class="ticket-wrap ${justPaid ? "issued" : ""}">
        <div class="between"><h2>${justPaid ? "Booking confirmed" : "E-ticket"}</h2><button class="link" id="my-tickets">My bookings →</button></div>
        <article class="paper">
        <div class="dark between ticket-top"><div class="brand"><img alt="" width="34" height="32" src="/static/assets/mark.svg">RailReserve</div>
          <span class="smallcap">E-ticket · ${e(t.class_code)}</span></div>
        <div class="ticket-body">
          <div class="between"><div><span class="smallcap">PNR</span><h2>${code}</h2></div>
          <strong class="stamp ${t.ticket_status.includes("ancelled") ? "cancelled" : t.closed ? "past" : ""}">${e(t.ticket_status)}</strong></div>
          <h3 class="item">${e(t.train_number)} · ${e(t.train_name)}</h3>
          <p class="muted">${short(t.journey_date)} ${t.journey_date.slice(0, 4)} · ${e(t.journey_status)} · ${t.seats_booked} traveller${t.seats_booked === 1 ? "" : "s"}</p>
          <div class="times"><div><b>${time(t.departure_time)}</b>${e(t.source_code)}</div>
          <div class="line">${icon("train")}<div></div>${duration(t)} · IST</div><div><b>${time(t.arrival_time)}</b>${e(t.destination_code)}${t.arrival_day ? " (+" + t.arrival_day + "d)" : ""}</div></div>
          <div class="between muted"><span>${e(t.source_name)}</span><span>${e(t.destination_name)}</span></div>
          ${
            t.people
              .map(
                (p) =>
                  `<div class="between item"><div><strong>${e(p.full_name)}</strong><p>${p.age} · ${e(p.gender)}${p.suffix ? " · " + e(p.id_type) + " •••• " + e(p.suffix) : ""}</p></div><b>${p.coach_code ? e(p.coach_code) + " / " + p.berth_no + " · " + e(p.kind) : "Seat number unassigned"}</b></div>`,
              )
              .join("") || `<p class="item">Booked by ${e(t.passenger_name)}. </p>`
          }
        </div>
        <div class="stub">${t.fare?.reservation != null ? `<details class="paid-fare"><summary>Fare details</summary>${breakdown(t.fare)}</details>` : ""}<div class="between"><span>${e(t.payment_mode || "Payment")} · ${e(t.payment_status || "No payment recorded")}</span><strong class="big">${money(t.total_fare)}</strong></div>
        <small>Simulated reservation. Not valid for railway travel.</small></div></article>
        <div class="between"><a class="primary" href="/api/passenger/ticket/${encodeURIComponent(t.pnr_number)}.pdf" download>Download PDF ↓</a>
        ${t.can_cancel ? '<button class="secondary red-text" id="cancel">Cancel ticket</button>' : ""}</div></div>`,
      );
      $("#my-tickets").onclick = () => bookings(group(t));
      if (t.can_cancel) $("#cancel").onclick = () => cancel(t);
      watchJourneys([t], $(".ticket-wrap"), () => {
        if (id !== requestId) return;
        if ($("#confirm-cancel")) $("#modal").close();
        ticket(t.pnr_number);
      });
    } catch (err) {
      show(
        -1,
        `<div class="card"><h2>${justPaid ? "Payment confirmed · " + e(pnr) : "PNR lookup"}</h2><p>${e(err.message)}</p>
        <div class="between"><button data-ticket="${e(pnr)}" class="link">Retry</button><button class="link" data-nav="pnr">Check PNR</button>
        <button class="secondary" data-nav="bookings">My bookings</button></div></div>`,
      );
    }
  }
  function cancel(t) {
    const modal = $("#modal");
    $("#content").innerHTML = `<h2 id="cancel-title">Cancel ${e(t.pnr_number)}?</h2>
      <p>All ${t.seats_booked} reserved place(s) will be released. The simulated payment will be marked refunded. This cannot be undone.</p>
      <div class="row item"><button class="secondary" id="keep">Keep ticket</button><button class="primary danger" id="confirm-cancel">Cancel ticket</button></div>`;
    modal.setAttribute("aria-labelledby", "cancel-title");
    modal.showModal();
    $("#keep").onclick = () => modal.close();
    $("#confirm-cancel").onclick = async (event) => {
      event.currentTarget.disabled = true;
      try {
        await api("bookings/cancel/" + encodeURIComponent(t.pnr_number), {});
        modal.close();
        await ticket(t.pnr_number);
      } catch (err) {
        modal.close();
        error(err.message);
      }
    };
  }
  return {
    pick,
    upcoming,
    leave: async () => {
      const ok = await leave();
      if (ok) people = [];
      return ok;
    },
    ticket,
    bookings,
  };
}
