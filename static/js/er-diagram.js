// Group the server's schema metadata into readable diagrams. No row data is requested.
const loadDiagram = (() => {
  const area = staff("er-area"),
    canvas = staff("er-canvas"),
    status = staff("er-status");
  const xml = escapeHtml;
  const width = 264,
    gap = 100,
    pad = 22,
    rowGap = 56;
  const colors = { PK: ["#ffedb0", "#764600"], FK: ["#d6f4e4", "#14653f"], UK: ["#e0edff", "#204e88"] };
  let data,
    loading = false;

  function entity(box) {
    const { name, cols, x, y, height } = box;
    const rows = cols
      .map(({ name, type, keys }, i) => {
        const badges = keys
          .map((tag, j) => {
            const [bg, fg] = colors[tag];
            return `<g transform="translate(${width - 38 - j * 31} -13)">
          <rect width="27" height="17" rx="4" fill="${bg}"/>
          <text x="13.5" y="12.5" text-anchor="middle" fill="${fg}" font-weight="700" font-size="12">${tag}</text>
        </g>`;
          })
          .join("");
        return `<g transform="translate(0 ${54 + 21 * i})">
        <text x="12" fill="#14284b" font-size="15">${xml(name)}</text>
        <text x="${width - 12 - keys.length * 31}" text-anchor="end" fill="#53697e" font-size="13">${xml(type)}</text>
        ${badges}</g>`;
      })
      .join("");
    return `<g class="er-entity" transform="translate(${x} ${y})" data-entity-name="${xml(name)}"
      tabindex="0" role="button" aria-pressed="false" aria-label="Highlight relationships for ${xml(name)}"
      aria-description="${xml(cols.map((c) => [c.name, c.type, ...c.keys].join(" ")).join(", "))}">
      <rect class="er-border" width="${width}" height="${height}" rx="9" fill="white" stroke="#aabed2" stroke-width="1.5"/>
      <path class="er-heading-bar" d="M9 0H${width - 9}q9 0 9 9v26H0V9Q0 0 9 0Z" fill="#14284b"/>
      <rect x="12" y="11" width="4" height="14" rx="2" fill="#f2c230"/>
      <text x="25" y="23" fill="white" font-weight="700" font-size="17">${xml(name)}</text>
      ${rows}</g>`;
  }

  function relation(link, boxes, links) {
    const a = boxes.get(link.parent),
      b = boxes.get(link.child);
    const pair = links.filter((l) => l.parent === link.parent && l.child === link.child);
    const shift = (pair.indexOf(link) - (pair.length - 1) / 2) * 56;
    const dx = Math.sign(b.x - a.x),
      dy = Math.sign(b.top - a.top);
    let x1, x2, y1, y2, path, labelY;
    if (!dy) {
      // Separate source and destination links between the same two tables.
      x1 = a.x + (dx > 0 ? width : 0);
      x2 = b.x + (dx > 0 ? 0 : width);
      y1 = y2 = labelY = a.center + shift;
      path = `M${x1} ${y1}H${x2}`;
    } else {
      x1 = a.x + width / 2 + dx * 68;
      x2 = b.x + width / 2 - dx * 68;
      y1 = a.y + (dy > 0 ? a.height : 0);
      y2 = b.y + (dy > 0 ? 0 : b.height);
      labelY = Math.max(a.top, b.top) - rowGap / 2;
      path = `M${x1} ${y1}V${labelY}H${x2}V${y2}`;
    }
    const caption = pair.length > 1 ? link.fields[0].split("_")[0] : "";
    return `<g class="er-link" color="#365b83" data-parent="${xml(link.parent)}" data-child="${xml(link.child)}">
      <title>${xml(link.child)}.${xml(link.fields.join(", "))} → ${xml(link.parent)}.${xml(link.references.join(", "))}</title>
      <path d="${path}" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" marker-end="url(#er-tip)"/>
      <circle cx="${x1}" cy="${y1}" r="3.5" fill="currentColor"/>
      <g transform="translate(${(x1 + x2) / 2} ${labelY})" text-anchor="middle">
        <rect x="-19" y="-11" width="38" height="22" rx="6" fill="#fff" stroke="#b9ccdb"/>
        <text y="5" font-size="13" font-weight="700" fill="currentColor">1 : ${link.many ? "N" : "1"}</text>
        ${caption ? `<text y="-16" fill="currentColor" font-size="13">${xml(caption)}</text>` : ""}
      </g></g>`;
  }

  function draw() {
    const group = data.groups[area.selectedIndex];
    const boxes = new Map(),
      missing = [];
    let top = pad;
    for (const row of group.grid) {
      const heights = row.map((name) =>
        name && data.tables[name] ? 46 + 21 * data.tables[name].columns.length : 0,
      );
      const height = Math.max(...heights);
      row.forEach((name, i) => {
        if (!name) return;
        if (!heights[i]) return missing.push(name);
        boxes.set(name, {
          name,
          cols: data.tables[name].columns,
          x: pad + i * (width + gap),
          y: top + (height - heights[i]) / 2,
          height: heights[i],
          center: top + height / 2,
          top,
        });
      });
      top += height + rowGap;
    }
    const links = data.links.filter((l) => boxes.has(l.parent) && boxes.has(l.child));
    status.hidden = !missing.length;
    status.textContent = missing.length
      ? "Missing tables in this installation — " + missing.join(", ")
      : "";
    staff("er-count").textContent =
      `${boxes.size} table${boxes.size === 1 ? "" : "s"} · ${links.length} relationship${links.length === 1 ? "" : "s"}`;
    staff("er-paper-title").textContent = "RailReserve · " + group.name + " · ER Diagram";
    canvas.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" role="group" aria-label="${xml(group.name)} relationships"
      viewBox="0 0 ${pad * 2 + width * 3 + gap * 2} ${top - rowGap + pad}">
      <defs><marker id="er-tip" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto">
        <path d="M0 0L6 3L0 6Z" fill="#365b83"/></marker></defs>
      ${links.map((l) => relation(l, boxes, links)).join("")}
      ${[...boxes.values()].map(entity).join("")}</svg>`;
    canvas.scrollLeft = 0;
    const refs = links.map(
      (l) => `<li><strong>${xml(l.child)}</strong> (${xml(l.fields.join(", "))})
      references <strong>${xml(l.parent)}</strong> (${xml(l.references.join(", "))}) · ${l.many ? "Many to one" : "One to one"}</li>`,
    );
    const keys = [...boxes.keys()].map((name) => {
      const groups = data.tables[name].unique.map((k) => `${k.kind} (${xml(k.fields.join(", "))})`);
      return `<li><strong>${xml(name)}</strong> · ${groups.join(" · ")}</li>`;
    });
    staff("er-list").innerHTML = `<h3>Foreign keys in this diagram</h3><ul>${refs.join("")}</ul>
      <h3>Primary and unique keys</h3><ul>${keys.join("")}</ul>`;
    staff("er-print").disabled = !boxes.size;
    staff("er-out").disabled = staff("er-in").disabled = false;
  }

  function highlight(target) {
    const name = target.getAttribute("aria-pressed") === "true" ? null : target.dataset.entityName;
    const related = new Set([name]);
    for (const line of canvas.querySelectorAll(".er-link")) {
      const { parent, child } = line.dataset;
      const active = name === parent || name === child;
      if (active) {
        related.add(parent);
        related.add(child);
      }
      line.classList.toggle("lit", active);
      line.classList.toggle("dim", !!name && !active);
    }
    for (const box of canvas.querySelectorAll(".er-entity")) {
      box.setAttribute("aria-pressed", String(box.dataset.entityName === name));
      box.classList.toggle("dim", !!name && !related.has(box.dataset.entityName));
    }
  }

  function zoom(delta) {
    const svg = canvas.querySelector("svg");
    const viewport = canvas.clientWidth;
    const min = Math.min(viewport, 710),
      max = Math.max(viewport, 2000);
    const current = svg.getBoundingClientRect().width;
    const next = delta ? Math.min(max, Math.max(min, current * delta)) : viewport;
    const center = current <= viewport ? 0.5 : (canvas.scrollLeft + viewport / 2) / current;
    svg.style.minWidth = "0";
    svg.style.width = delta ? next + "px" : "100%";
    canvas.scrollLeft = center * next - viewport / 2;
    staff("er-out").disabled = next <= min;
    staff("er-in").disabled = next >= max;
  }

  area.onchange = draw;
  staff("er-print").onclick = () => window.print();
  staff("er-out").onclick = () => zoom(0.8);
  staff("er-in").onclick = () => zoom(1.25);
  staff("er-fit").onclick = () => zoom(0);
  canvas.onclick = (event) => {
    const target = event.target.closest(".er-entity");
    if (target) highlight(target);
  };
  canvas.onkeydown = (event) => {
    if (event.target.matches(".er-entity") && ["Enter", " "].includes(event.key)) {
      event.preventDefault();
      highlight(event.target);
    }
  };

  return async function load(refresh = false) {
    if (loading || (data && !refresh)) return;
    loading = true;
    status.hidden = false;
    status.textContent = "Loading table definitions…";
    try {
      const selected = area.value;
      data = await apiFetch("/api/admin/er-diagram");
      if (!Object.keys(data.tables).length) throw Error("No RailReserve table definitions were found.");
      area.replaceChildren(...data.groups.map((g) => new Option(g.name, g.name)));
      if (selected) area.value = selected;
      staff("er-content").hidden = false;
      draw();
    } catch (error) {
      data = null;
      staff("er-content").hidden = true;
      staff("er-print").disabled = true;
      status.textContent = error.message + " Use Refresh to try again.";
      throw error;
    } finally {
      loading = false;
    }
  };
})();
