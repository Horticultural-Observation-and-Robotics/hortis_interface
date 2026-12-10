/* Switches page: one card per switch with mode, live state, schedule editor and history. */
(function () {
  "use strict";
  const { h, fmt } = hortis;
  const switches = new Map();
  const DAYS = hortis.DAYS;
  const PRESETS = [
    { label: "Lights 16 h (06:00 to 22:00)", blocks: [{ days: DAYS, start: "06:00", end: "22:00" }] },
    { label: "Lights 12 h (07:00 to 19:00)", blocks: [{ days: DAYS, start: "07:00", end: "19:00" }] },
    { label: "Pump 15 min every hour", blocks: [{ days: DAYS, start: "00:00", end: "24:00", every_min: 60, on_min: 15 }] },
    { label: "Pump 15 min every 2 h, daytime", blocks: [{ days: DAYS, start: "06:00", end: "22:00", every_min: 120, on_min: 15 }] },
  ];

  function statusLine(s) {
    if (!s.available) return [h("span", { class: "offline" }, "The plugin providing this switch is off. Its schedule is kept.")];
    const out = [];
    if (!s.online) out.push(h("span", { class: "offline" }, s.error ? `Not answering: ${s.error}` : "Checking…"));
    else out.push(`${s.state ? "On" : "Off"}${s.changed_at ? " since " + fmt.dateTime(s.changed_at) : ""}`);
    if (s.mode === "auto") {
      if (s.override) {
        out.push(h("span", {}, `. Held ${s.override.state ? "on" : "off"} by hand${s.override.until ? " until " + fmt.dateTime(s.override.until) : ""}. `),
          h("button", { class: "btn small", type: "button", onclick: (ev) => hortis.action(ev.target, async () => {
            update(await hortis.api("DELETE", `/api/switches/${encodeURIComponent(s.id)}/override`));
          }) }, "Resume schedule"));
      } else if (!s.schedule.length) out.push(". Auto mode, but there is no schedule yet: it stays as it is.");
      else if (s.next_change) out.push(`. Turns ${s.scheduled_state ? "off" : "on"} at ${fmt.dateTime(s.next_change)}.`);
    }
    return out;
  }

  function card(s) {
    const mode = h("div", { class: "seg", role: "group", "aria-label": "Mode" },
      ["manual", "auto"].map((m) => h("button", { type: "button", class: s.mode === m ? "active" : "", "aria-pressed": String(s.mode === m),
        onclick: (ev) => hortis.action(ev.target, async () => update(await hortis.post(`/api/switches/${encodeURIComponent(s.id)}/mode`, { mode: m }))) },
      m === "auto" ? "Auto (schedule)" : "Manual")));
    const onMin = s.on_minutes_today;
    const history = h("details", {}, h("summary", {}, "History, last 48 h"));
    history.addEventListener("toggle", async () => {
      if (!history.open || history.dataset.loaded) return;
      history.dataset.loaded = "1";
      const { events } = await hortis.get(`/api/switches/${encodeURIComponent(s.id)}/history?hours=48`);
      history.append(events.length ? h("table", { class: "table" }, h("tbody", {}, events.reverse().map((e) =>
        h("tr", {}, h("td", { class: "narrow" }, fmt.dateTime(e.time)),
          h("td", { class: "narrow" }, e.state === null ? e.detail : e.state ? "on" : "off"),
          h("td", {}, e.source + (e.detail && e.state !== null ? `: ${e.detail}` : "")))))) : h("p", { class: "muted" }, "No changes recorded."));
    });
    return h("section", { class: "panel switch-card", "data-category": "grow", id: `sw-${s.id}` },
      h("div", { class: "head" },
        hortis.icon(s.kind, s.state),
        h("h2", {}, s.name, " ", h("small", { class: "faint" }, s.id)),
        mode,
        s.available ? hortis.toggle(s.state, async (on) => update(await hortis.post(`/api/switches/${encodeURIComponent(s.id)}`, { on })), `${s.name} on/off`) : null),
      h("p", { class: "muted", style: { margin: "8px 0 12px" } }, ...statusLine(s)),
      hortis.strip(s.schedule, s.kind, { big: true, scale: true, manual: s.mode !== "auto" }),
      h("div", { class: "row", style: { marginTop: "10px" } },
        h("span", { class: "muted" }, s.schedule.length ? `On ${fmt.minutes(onMin)} today, ${s.schedule.length} block${s.schedule.length === 1 ? "" : "s"}` : "No schedule"),
        h("span", { style: { marginLeft: "auto" } }),
        h("button", { class: "btn", type: "button", onclick: () => editSchedule(s) }, s.schedule.length ? "Edit schedule" : "Add a schedule")),
      weekView(s), history);
  }

  function weekView(s) {
    if (!s.schedule.length) return null;
    const d = h("details", {}, h("summary", {}, "This week"));
    const grid = h("div", { class: "week" });
    const today = new Date();
    const monday = new Date(today);
    monday.setDate(today.getDate() - ((today.getDay() + 6) % 7));
    DAYS.forEach((day, i) => {
      const date = new Date(monday);
      date.setDate(monday.getDate() + i);
      grid.append(h("span", {}, day.slice(0, 3)), hortis.strip(s.schedule, s.kind, { date, manual: s.mode !== "auto" }));
    });
    d.append(grid);
    return d;
  }

  // ------------------------------------------------------------------ schedule editor
  function editSchedule(s) {
    const dlg = document.getElementById("schedule-dialog");
    let blocks = JSON.parse(JSON.stringify(s.schedule));
    const preview = h("div");
    const list = h("div", { class: "stack" });
    const err = h("div", { class: "notes error", hidden: true });

    const redraw = () => {
      list.innerHTML = "";
      blocks.forEach((b, i) => {
        const days = h("div", { class: "row" }, DAYS.map((d) => {
          const cb = h("input", { type: "checkbox", "aria-label": d });
          cb.checked = b.days.includes(d);
          cb.addEventListener("change", () => { b.days = DAYS.filter((x) => x === d ? cb.checked : b.days.includes(x)); drawPreview(); });
          return h("label", { class: "row", style: { gap: "4px" } }, cb, d.slice(0, 3));
        }));
        const time = (key) => {
          const inp = h("input", { type: "time", value: b[key] === "24:00" ? "23:59" : b[key], style: { width: "auto" }, "aria-label": key });
          inp.addEventListener("change", () => { b[key] = key === "end" && inp.value === "23:59" ? "24:00" : inp.value; drawPreview(); });
          return inp;
        };
        const cycle = h("input", { type: "checkbox" });
        cycle.checked = !!b.every_min;
        const every = h("input", { type: "number", min: 1, value: b.every_min || 60, style: { width: "80px" }, "aria-label": "every minutes" });
        const onm = h("input", { type: "number", min: 1, value: b.on_min || 15, style: { width: "80px" }, "aria-label": "on minutes" });
        const cycleRow = h("div", { class: "row", hidden: !b.every_min }, "On for", onm, "min every", every, "min inside this window");
        const syncCycle = () => {
          if (cycle.checked) { b.every_min = Number(every.value); b.on_min = Number(onm.value); } else { delete b.every_min; delete b.on_min; }
          cycleRow.hidden = !cycle.checked;
          drawPreview();
        };
        [cycle, every, onm].forEach((x) => x.addEventListener("change", syncCycle));
        list.append(h("div", { class: "panel", style: { padding: "12px" } },
          h("div", { class: "row" }, h("strong", {}, `Block ${i + 1}`), h("span", { style: { marginLeft: "auto" } }),
            h("button", { class: "btn small danger", type: "button", onclick: () => { blocks.splice(i, 1); redraw(); } }, "Remove")),
          days,
          h("div", { class: "row", style: { marginTop: "8px" } }, "From", time("start"), "to", time("end"),
            h("label", { class: "row", style: { gap: "4px", marginLeft: "12px" } }, cycle, "Cycle")),
          cycleRow));
      });
      drawPreview();
    };
    const drawPreview = () => {
      preview.innerHTML = "";
      preview.append(hortis.strip(blocks.filter((b) => b.days.length), s.kind, { big: true, scale: true, now: true }));
    };
    const presets = h("select", { "aria-label": "Start from a preset", style: { width: "auto" } },
      h("option", { value: "" }, "Start from a preset…"), PRESETS.map((p, i) => h("option", { value: i }, p.label)));
    presets.addEventListener("change", () => {
      if (presets.value === "") return;
      blocks = JSON.parse(JSON.stringify(PRESETS[presets.value].blocks));
      presets.value = "";
      redraw();
    });

    dlg.innerHTML = "";
    dlg.append(h("form", { method: "dialog", class: "stack" },
      h("h2", {}, `Schedule for ${s.name}`),
      h("p", { class: "muted" }, "On while any block is active. End times past midnight run overnight. Cycle: short on-periods inside the window, e.g. an ebb-and-flow pump."),
      preview, presets, list,
      h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: () => { blocks.push({ days: [...DAYS], start: "06:00", end: "22:00" }); redraw(); } }, "Add block")),
      err,
      h("div", { class: "row end" },
        h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Cancel"),
        h("button", { class: "btn primary", type: "button", onclick: (ev) => hortis.action(ev.target, async () => {
          err.hidden = true;
          try {
            const out = await hortis.post(`/api/switches/${encodeURIComponent(s.id)}/schedule`, { schedule: blocks });
            update(out);
            dlg.close();
            hortis.toast(out.mode === "auto" ? "Schedule saved" : "Schedule saved. Switch to Auto to follow it.");
          } catch (e) { err.textContent = e.message; err.hidden = false; }
        }) }, "Save schedule"))));
    redraw();
    dlg.showModal();
  }

  // ------------------------------------------------------------------ drawing
  function draw() {
    const el = document.getElementById("switches");
    el.innerHTML = "";
    if (!switches.size) {
      el.append(h("div", { class: "empty panel" }, "No switches yet. Enable the Kasa plugin and add your plugs, or enable Virtual switches to try schedules.",
        h("div", {}, h("a", { class: "btn", href: "/settings#plugins" }, "Open plugins"))));
      return;
    }
    const sorted = [...switches.values()].sort((a, b) => (b.available - a.available) || a.name.localeCompare(b.name));
    sorted.forEach((s) => el.append(card(s)));
  }
  function update(s) {
    const isNew = !switches.has(s.id);
    switches.set(s.id, s);
    const old = document.getElementById(`sw-${s.id}`);
    if (old && !isNew) {
      const fresh = card(s);
      old.querySelectorAll("details[open]").forEach((d, i) => { const f = fresh.querySelectorAll("details")[i]; if (f) f.open = true; });
      old.replaceWith(fresh);
    } else draw();
  }

  document.addEventListener("DOMContentLoaded", async () => {
    const { switches: list } = await hortis.get("/api/switches");
    list.forEach((s) => switches.set(s.id, s));
    draw();
    hortis.on("switches", (d) => {
      if (document.getElementById("schedule-dialog").open) { if (d.switch) switches.set(d.switch.id, d.switch); return; }
      if (d.switch) update(d.switch);
      if (d.removed) { const s = switches.get(d.removed); if (s) { s.available = false; draw(); } }
    });
    setInterval(() => { if (!document.getElementById("schedule-dialog").open) draw(); }, 60000);
  });
})();
