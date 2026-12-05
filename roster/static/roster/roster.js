/* Roster grid: colouring, selection, keyboard entry, copy/paste and saving. No libraries. */
(function () {
  "use strict";
  const table = document.getElementById("roster");
  if (!table) return;
  const CODES = {};
  JSON.parse(document.getElementById("codes-data").textContent).forEach(c => { CODES[c.code] = c; });
  const editable = table.dataset.editable === "1";
  const api = table.dataset.api;
  const csrf = (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || "";
  const state = document.getElementById("save-state");

  const rows = Array.from(table.querySelectorAll("tr[data-line]"));
  const grid = rows.map(r => Array.from(r.querySelectorAll("td.cell")));

  function paint(td) {
    const c = CODES[td.textContent.trim()];
    td.style.backgroundColor = c && c.color.toLowerCase() !== "#ffffff" ? c.color : "";
    td.classList.toggle("split", !!(c && c.day && c.night));  // 24 h shift: day corner on night
  }
  grid.flat().forEach(paint);
  table.querySelectorAll('td[data-k="balance"], td[data-k="balance_shifts"]').forEach(signColor);
  function signColor(td) {
    const v = parseFloat(td.textContent);
    td.classList.toggle("neg", v < 0);
    td.classList.toggle("pos", v > 0);
  }
  if (!editable) return;

  // ------------------------------------------------------------------ selection
  let anchor = null, focus = null, dragging = false;
  const pos = td => [grid.findIndex(r => r.includes(td)), td.cellIndex];
  function cellAt(r, c) {
    const row = grid[r];
    if (!row) return null;
    return row.find(td => td.cellIndex === c) || null;
  }
  function selected() {
    if (!anchor) return [];
    const [r1, c1] = anchor, [r2, c2] = focus || anchor;
    const out = [];
    for (let r = Math.min(r1, r2); r <= Math.max(r1, r2); r++)
      for (let c = Math.min(c1, c2); c <= Math.max(c1, c2); c++) {
        const td = cellAt(r, c);
        if (td) out.push(td);
      }
    return out;
  }
  function render() {
    table.querySelectorAll("td.cell.sel").forEach(td => td.classList.remove("sel"));
    selected().forEach(td => td.classList.add("sel"));
  }
  table.addEventListener("mousedown", e => {
    const td = e.target.closest("td.cell");
    if (!td) return;
    e.preventDefault();
    if (e.shiftKey && anchor) focus = pos(td);
    else { anchor = pos(td); focus = anchor; }
    dragging = true;
    buffer = "";
    render();
  });
  table.addEventListener("mouseover", e => {
    if (!dragging) return;
    const td = e.target.closest("td.cell");
    if (td) { focus = pos(td); render(); }
  });
  document.addEventListener("mouseup", () => { dragging = false; });

  // ------------------------------------------------------------------ keyboard
  let buffer = "", bufferTimer = null;
  const codeList = Object.keys(CODES);
  document.addEventListener("keydown", e => {
    if (!anchor || document.querySelector("dialog[open]") || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
    const k = e.key;
    if (e.ctrlKey || e.metaKey) return;  // copy/paste handled by their own events
    const moves = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1], Tab: [0, 1] };
    if (moves[k]) {
      e.preventDefault();
      const [dr, dc] = moves[k];
      const base = e.shiftKey ? (focus || anchor) : anchor;
      const next = [base[0] + dr, base[1] + dc];
      if (cellAt(next[0], next[1])) {
        if (e.shiftKey && k !== "Tab") focus = next; else { anchor = next; focus = next; }
        render();
        cellAt(next[0], next[1]).scrollIntoView({ block: "nearest", inline: "nearest" });
      }
      return;
    }
    if (k === "Delete" || k === "Backspace") { e.preventDefault(); apply(""); return; }
    if (k === "Escape") { buffer = ""; showBuffer(); return; }
    if (k === "Enter") {
      e.preventDefault();
      if (buffer && CODES[buffer]) { apply(buffer); advance(); }
      buffer = ""; showBuffer();
      return;
    }
    if (/^[a-z0-9]$/i.test(k)) {
      e.preventDefault();
      buffer += k.toUpperCase();
      clearTimeout(bufferTimer);
      const longer = codeList.some(c => c !== buffer && c.startsWith(buffer));
      if (CODES[buffer] && !longer) { apply(buffer); advance(); buffer = ""; }
      else if (!codeList.some(c => c.startsWith(buffer))) { buffer = ""; flash("Unknown code", true); }
      else bufferTimer = setTimeout(() => { if (CODES[buffer]) { apply(buffer); advance(); } buffer = ""; showBuffer(); }, 900);
      showBuffer();
    }
  });
  function advance() {
    if (selected().length !== 1) return;
    const next = [anchor[0], anchor[1] + 1];
    if (cellAt(...next)) { anchor = next; focus = next; render(); }
  }
  function showBuffer() { if (buffer) flash("Typing: " + buffer); }

  document.getElementById("palette").addEventListener("click", e => {
    const op = e.target.closest("[data-op]");
    if (op) {
      if (!anchor) return flash("Select cells first", true);
      return lockCells(selected(), op.dataset.op);
    }
    const b = e.target.closest("[data-code]");
    if (b && anchor) apply(b.dataset.code);
    else if (b) flash("Select cells first", true);
  });

  function lockCells(tds, op) {
    tds = tds.filter(td => td.textContent.trim());
    if (!tds.length) return flash("Only filled cells can be locked", true);
    fetch(api, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify({ op, cells: tds.map(td => ({ line: td.parentElement.dataset.line, date: td.dataset.date })) }),
    }).then(r => r.json()).then(j => {
      tds.forEach(td => td.classList.toggle("lk", op === "lock"));
      flash(`${j.updated} cell(s) ${op}ed`);
    }).catch(() => flash("Could not change lock", true));
  }

  // ------------------------------------------------------------------ copy / paste (TSV, works with Excel)
  document.addEventListener("copy", e => {
    if (!anchor || /INPUT|TEXTAREA/.test(document.activeElement.tagName)) return;
    const [r1, c1] = anchor, [r2, c2] = focus;
    const lines = [];
    for (let r = Math.min(r1, r2); r <= Math.max(r1, r2); r++) {
      const vals = [];
      for (let c = Math.min(c1, c2); c <= Math.max(c1, c2); c++) vals.push((cellAt(r, c) || {}).textContent || "");
      lines.push(vals.join("\t"));
    }
    e.clipboardData.setData("text/plain", lines.join("\n"));
    e.preventDefault();
    flash("Copied");
  });
  document.addEventListener("paste", e => {
    if (!anchor || /INPUT|TEXTAREA/.test(document.activeElement.tagName)) return;
    e.preventDefault();
    const text = e.clipboardData.getData("text/plain").replace(/\r/g, "").replace(/\n$/, "");
    const r0 = Math.min(anchor[0], focus[0]), c0 = Math.min(anchor[1], focus[1]);
    const changes = [];
    let bad = 0;
    text.split("\n").forEach((line, i) => line.split("\t").forEach((v, j) => {
      const td = cellAt(r0 + i, c0 + j);
      const code = v.trim().toUpperCase();
      if (!td) return;
      if (code && !CODES[code]) { bad++; return; }
      changes.push([td, code]);
    }));
    save(changes);
    if (bad) flash(`${bad} value(s) skipped: not a shift code`, true);
  });

  // ------------------------------------------------------------------ saving
  function apply(code) { save(selected().map(td => [td, code])); }

  function save(changes) {
    changes = changes.filter(([td, code]) => td.textContent.trim() !== code);
    if (!changes.length) return;
    const before = changes.map(([td]) => [td, td.textContent]);
    changes.forEach(([td, code]) => { td.textContent = code; paint(td); td.classList.add("saving"); td.classList.remove("err"); td.classList.toggle("lk", !!code); });
    recount(changes.map(([td]) => td));
    flash("Saving…");
    fetch(api, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify({ cells: changes.map(([td, code]) => ({ line: td.parentElement.dataset.line, date: td.dataset.date, code })) }),
    }).then(r => r.json().then(j => [r.ok, j])).then(([ok, j]) => {
      if (!ok) throw new Error(j.error || "Save failed");
      Object.entries(j.stats).forEach(([lid, st]) => updateStats(lid, st));
      changes.forEach(([td]) => td.classList.remove("saving"));
      flash("All changes saved");
    }).catch(err => {
      before.forEach(([td, old]) => { td.textContent = old; paint(td); td.classList.remove("saving"); td.classList.add("err"); });
      recount(before.map(([td]) => td));
      flash(err.message + " — not saved", true);
    });
  }

  function updateStats(lineId, st) {
    const tr = table.querySelector(`tr[data-line="${lineId}"]`);
    if (!tr) return;
    const fmt = v => (Math.round(v * 100) / 100).toString();
    tr.querySelector('[data-k="shifts"]').textContent = fmt(st.shifts);
    tr.querySelector('[data-k="hours"]').textContent = fmt(st.hours);
    const b = tr.querySelector('[data-k="balance"]'); b.textContent = fmt(st.balance); signColor(b);
    const bs = tr.querySelector('[data-k="balance_shifts"]'); bs.textContent = fmt(st.balance_shifts); signColor(bs);
    tr.querySelectorAll("[data-c]").forEach(td => { td.textContent = st.counts[td.dataset.c] || ""; });
  }

  function recount(tds) {
    const pairs = new Set(tds.map(td => td.closest("tbody").dataset.section + "|" + td.dataset.date));
    pairs.forEach(p => {
      const [sec, date] = p.split("|");
      const body = table.querySelector(`tbody[data-section="${sec}"]`);
      let d = 0, n = 0;
      body.querySelectorAll(`tr[data-line] td.cell[data-date="${date}"]`).forEach(td => {
        const c = CODES[td.textContent.trim()];
        if (c && c.day) d++;
        if (c && c.night) n++;
      });
      const dayCell = body.querySelector(`tr.total.day td[data-date="${date}"]`);
      const nightCell = body.querySelector(`tr.total.night td[data-date="${date}"]`);
      if (dayCell) dayCell.textContent = d || "";
      if (nightCell) nightCell.textContent = n || "";
      body.querySelectorAll("tr.total").forEach(tr =>  // an all-empty totals row is left out of the print
        tr.classList.toggle("empty", !Array.from(tr.querySelectorAll("td[data-date]")).some(td => td.textContent.trim())));
    });
  }

  let flashTimer;
  function flash(msg, isErr) {
    if (!state) return;
    state.textContent = msg;
    state.classList.toggle("err", !!isErr);
    clearTimeout(flashTimer);
    if (!isErr && msg !== "Saving…") flashTimer = setTimeout(() => { state.textContent = ""; }, 2500);
  }
  window.addEventListener("beforeunload", e => {
    if (table.querySelector("td.saving")) { e.preventDefault(); e.returnValue = ""; }
  });

  // ------------------------------------------------------------------ row dialog & employee search
  const dlgRow = document.getElementById("dlg-row");
  table.addEventListener("click", e => {
    const b = e.target.closest(".row-menu");
    if (!b) return;
    document.getElementById("row-form").action = window.LINE_URL + b.dataset.line;
    document.getElementById("row-title").textContent = b.dataset.name;
    document.getElementById("row-sec").value = b.dataset.section;
    document.getElementById("row-target").value = b.dataset.target;
    dlgRow.showModal();
  });

  const search = document.getElementById("emp-search");
  const sugg = document.getElementById("emp-suggest");
  let t;
  search && search.addEventListener("input", () => {
    clearTimeout(t);
    t = setTimeout(() => {
      if (search.value.trim().length < 2) { sugg.style.display = "none"; return; }
      fetch(window.EMP_URL + "?q=" + encodeURIComponent(search.value.trim())).then(r => r.json()).then(j => {
        sugg.innerHTML = "";
        j.results.forEach(r => {
          const div = document.createElement("div");
          div.textContent = `${r.staff_no ?? ""} · ${r.name}${r.name_ar && r.name_ar !== r.name ? " · " + r.name_ar : ""}${r.job ? " — " + r.job : ""}`;
          div.onclick = () => {
            document.getElementById("f-staff").value = r.staff_no ?? "";
            document.getElementById("f-name").value = r.name;
            sugg.style.display = "none";
          };
          sugg.appendChild(div);
        });
        sugg.style.display = j.results.length ? "block" : "none";
      });
    }, 250);
  });
})();
