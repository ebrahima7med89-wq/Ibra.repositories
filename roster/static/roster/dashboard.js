/* Executive dashboard: stacked day/night gap columns, day drill-down, sortable table, absence ranking. */
(function () {
  "use strict";
  const data = JSON.parse(document.getElementById("exec-data").textContent);
  const DAY = "#d4900f", NIGHT = "#3d55a8", GRID = "#e6e9ee", INK = "#5d6b7c";
  const SVG = "http://www.w3.org/2000/svg";
  const el = (tag, attrs, parent) => {
    const n = document.createElementNS(SVG, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, v));
    if (parent) parent.appendChild(n);
    return n;
  };
  const days = data.days;
  let selected = null;

  // ------------------------------------------------------------ chart
  const box = document.getElementById("ex-chart");
  const tip = document.getElementById("ex-tip");
  function draw() {
    box.textContent = "";
    const W = Math.max(box.clientWidth, 320), H = 220, L = 28, B = 26, T = 8;
    const max = Math.max(1, ...days.map(d => d.day + d.night));
    const step = max <= 5 ? 1 : max <= 10 ? 2 : max <= 25 ? 5 : 10;
    const top = Math.ceil(max / step) * step;
    const y = v => T + (H - T - B) * (1 - v / top);
    const band = (W - L) / days.length, bw = Math.min(24, band * 0.6);
    const svg = el("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}` }, box);
    for (let v = 0; v <= top; v += step) {
      el("line", { x1: L, x2: W, y1: y(v), y2: y(v), stroke: GRID, "stroke-width": 1 }, svg);
      const t = el("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: INK }, svg);
      t.textContent = v;
    }
    days.forEach((d, i) => {
      const x = L + i * band + (band - bw) / 2;
      const g = el("g", { tabindex: 0, role: "button", "aria-label": `${d.label}: ${d.day} missing day, ${d.night} missing night` }, svg);
      const hit = el("rect", { x: L + i * band, y: T, width: band, height: H - T - B, fill: d.date === selected ? "#eef1f6" : "transparent" }, g);
      // night at the base, day on top; 2px surface gap between them; rounded data end only
      const segs = [[d.night, NIGHT], [d.day, DAY]].filter(s => s[0] > 0);
      let base = 0;
      segs.forEach(([v, color], si) => {
        const y0 = y(base), y1 = y(base + v) + (si > 0 ? 0 : 0);
        const gap = si > 0 ? 2 : 0;
        const h = y0 - y1 - gap;
        const isTop = si === segs.length - 1, r = Math.min(4, h, bw / 2);
        const path = isTop
          ? `M${x},${y0 - gap} V${y1 + r} Q${x},${y1} ${x + r},${y1} H${x + bw - r} Q${x + bw},${y1} ${x + bw},${y1 + r} V${y0 - gap} Z`
          : `M${x},${y0} V${y1} H${x + bw} V${y0} Z`;
        if (h > 0) el("path", { d: path, fill: color }, g);
        base += v;
      });
      const show = ev => {
        tip.hidden = false;
        tip.textContent = "";
        const strong = document.createElement("strong"); strong.textContent = d.label; tip.appendChild(strong);
        [["Day", d.day, DAY], ["Night", d.night, NIGHT]].forEach(([n, v, c]) => {
          const row = document.createElement("div");
          const sw = document.createElement("i"); sw.style.background = c; row.appendChild(sw);
          const b = document.createElement("b"); b.textContent = v; row.appendChild(b);
          row.appendChild(document.createTextNode(` missing · ${n.toLowerCase()}`));
          tip.appendChild(row);
        });
        const rb = box.getBoundingClientRect(), gx = L + i * band + band / 2;
        tip.style.left = Math.min(Math.max(gx - 70, 0), W - 150) + "px";
        tip.style.top = (y(d.day + d.night) - 64 + box.offsetTop) + "px";
      };
      g.addEventListener("pointerenter", show);
      g.addEventListener("focus", show);
      g.addEventListener("pointerleave", () => { tip.hidden = true; });
      g.addEventListener("blur", () => { tip.hidden = true; });
      g.addEventListener("click", () => select(d.date));
      g.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(d.date); } });
      if (i % Math.ceil(days.length / 16) === 0 || i === days.length - 1) {
        const t = el("text", { x: L + i * band + band / 2, y: H - 8, "text-anchor": "middle", "font-size": 11, fill: INK }, svg);
        t.textContent = d.label.split(" ")[1];
      }
    });
  }

  // ------------------------------------------------------------ day detail
  const panel = document.getElementById("ex-day");
  function select(iso) {
    selected = iso;
    draw();
    document.querySelectorAll("td[data-day]").forEach(td => td.classList.toggle("sel-day", td.dataset.day === iso));
    const d = days.find(x => x.date === iso);
    panel.textContent = "";
    if (!d) return;
    const h = document.createElement("h3"); h.textContent = `${d.label} · ${d.day + d.night} missing`; panel.appendChild(h);
    if (!d.gaps.length) {
      const p = document.createElement("p"); p.className = "pos small"; p.textContent = "Every unit meets its minimums on this day."; panel.appendChild(p);
      return;
    }
    const t = document.createElement("table"); t.className = "list small";
    t.innerHTML = "<thead><tr><th>Unit</th><th>Shift</th><th>Role</th><th class='num'>On duty</th><th class='num'>Minimum</th></tr></thead>";
    const tb = document.createElement("tbody");
    d.gaps.sort((a, b) => (b.min - b.count) - (a.min - a.count)).forEach(g => {
      const tr = document.createElement("tr");
      const a = document.createElement("a"); a.href = `/roster/${g.roster}/`; a.textContent = g.unit;
      const c0 = document.createElement("td"); c0.appendChild(a); tr.appendChild(c0);
      [g.shift, g.role].forEach(v => { const td = document.createElement("td"); td.textContent = v; tr.appendChild(td); });
      [g.count, g.min].forEach((v, k) => { const td = document.createElement("td"); td.className = "num" + (k === 0 ? " neg" : ""); td.textContent = v; tr.appendChild(td); });
      tb.appendChild(tr);
    });
    t.appendChild(tb);
    panel.appendChild(t);
    const link = document.createElement("a"); link.href = `/allocation/?date=${iso}`; link.className = "small"; link.textContent = "Open the allocation for this day →";
    panel.appendChild(link);
  }
  document.querySelectorAll("td[data-day]").forEach(td => {
    td.style.cursor = "pointer";
    td.addEventListener("click", () => { select(td.dataset.day); panel.scrollIntoView({ block: "nearest", behavior: "smooth" }); });
  });

  // ------------------------------------------------------------ table view toggle
  const toggle = document.getElementById("ex-table-toggle"), table = document.getElementById("ex-table");
  toggle.addEventListener("click", () => {
    const show = table.hidden;
    table.hidden = !show; box.hidden = show;
    toggle.textContent = show ? "Show as chart" : "Show as table";
    toggle.setAttribute("aria-expanded", String(show));
  });

  // ------------------------------------------------------------ sortable staffing table
  const staff = document.getElementById("ex-staff");
  staff.querySelectorAll("th[data-k]").forEach((th, col) => {
    th.style.cursor = "pointer";
    th.tabIndex = 0;
    let asc = th.hasAttribute("data-num");  // numbers sort largest first on the first click
    const sort = () => {
      asc = !asc;
      const rows = Array.from(staff.tBodies[0].rows);
      const num = th.hasAttribute("data-num");
      rows.sort((a, b) => {
        const x = a.cells[col].dataset.v, y = b.cells[col].dataset.v;
        const r = num ? Number(x) - Number(y) : x.localeCompare(y);
        return asc ? r : -r;
      });
      rows.forEach(r => staff.tBodies[0].appendChild(r));
      staff.querySelectorAll("th").forEach(h => h.removeAttribute("aria-sort"));
      th.setAttribute("aria-sort", asc ? "ascending" : "descending");
    };
    th.addEventListener("click", sort);
    th.addEventListener("keydown", e => { if (e.key === "Enter") sort(); });
  });

  // ------------------------------------------------------------ absence ranking (one series: thin bars)
  const rank = document.getElementById("ex-absence");
  const units = data.units.slice().sort((a, b) => b.absence_rate - a.absence_rate || b.unplanned - a.unplanned);
  const peak = Math.max(1, ...units.map(u => u.absence_rate));
  units.forEach(u => {
    const row = document.createElement("div"); row.className = "rank-row";
    row.title = `${u.name}: ${u.unplanned} unplanned absences, ${u.planned} planned leave days`;
    const n = document.createElement("span"); n.className = "rank-name"; n.textContent = u.name;
    const track = document.createElement("span"); track.className = "rank-track";
    const bar = document.createElement("span"); bar.className = "rank-bar"; bar.style.width = (100 * u.absence_rate / peak) + "%";
    track.appendChild(bar);
    const v = document.createElement("span"); v.className = "rank-val"; v.textContent = u.absence_rate + "%";
    row.append(n, track, v);
    rank.appendChild(row);
  });

  draw();
  let rt; window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(draw, 120); });
  const worst = days.slice().sort((a, b) => (b.day + b.night) - (a.day + a.night))[0];
  if (worst && worst.day + worst.night > 0) select(worst.date);
})();
