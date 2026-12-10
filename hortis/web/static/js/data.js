/* Data page: experiments, readings (with a quick chart) and capture events. */
(function () {
  "use strict";
  const { h, fmt } = hortis;
  let experiments = [];
  let active = null;
  let filterExp = null;       // experiment shown in readings and captures

  // ------------------------------------------------------------------ experiments
  async function loadExperiments() {
    const d = await hortis.get("/api/experiments");
    experiments = d.experiments;
    active = d.active;
    if (filterExp === null) filterExp = active || "";
    drawExperiments();
  }

  function drawExperiments() {
    const el = document.getElementById("experiments");
    el.innerHTML = "";
    if (!experiments.length) {
      el.append(h("div", { class: "empty" }, "No experiments yet. Start one so readings, captures and images are grouped by trial.",
        h("div", {}, h("button", { class: "btn primary", type: "button", onclick: newExperiment }, "New experiment"))));
    } else {
      el.append(h("div", { class: "scroll-x" }, h("table", { class: "table" },
        h("thead", {}, h("tr", {}, h("th", {}, "Experiment"), h("th", {}, "Started"), h("th", {}, "Captures"), h("th", {}, "Images"), h("th", {}))),
        h("tbody", {}, experiments.map((e) => h("tr", {},
          h("td", {}, h("strong", {}, e.experiment_id), e.active ? h("span", { class: "state running", style: { marginLeft: "6px" } }, "active") : null,
            h("div", { class: "muted", style: { fontSize: "13px" } }, [e.name, e.crop].filter(Boolean).join(", "), e.end_time ? ` (ended ${fmt.dateTime(e.end_time)})` : "")),
          h("td", { class: "narrow" }, fmt.dateTime(e.start_time)),
          h("td", { class: "num" }, e.captures), h("td", { class: "num" }, e.images),
          h("td", { class: "narrow" }, h("div", { class: "row" },
            e.active ? h("button", { class: "btn small", type: "button", onclick: (ev) => hortis.action(ev.target, async () => {
              if (!confirm(`End ${e.experiment_id}? New records will not be tagged with an experiment until you start another.`)) return;
              await hortis.post(`/api/experiments/${encodeURIComponent(e.experiment_id)}/end`); await loadExperiments();
            }) }, "End") : h("button", { class: "btn small", type: "button", onclick: (ev) => hortis.action(ev.target, async () => {
              await hortis.post("/api/experiments/active", { experiment_id: e.experiment_id }); filterExp = e.experiment_id; await reloadAll();
            }) }, "Make active"),
            h("button", { class: "btn small", type: "button", onclick: () => { filterExp = e.experiment_id; reloadData(); } }, "Show"),
            e.images ? h("a", { class: "btn small", href: `/api/export/images.zip?experiment=${encodeURIComponent(e.experiment_id)}` }, "Images (zip)") : null))))))));
    }
    el.append(h("div", { class: "row", style: { marginTop: "12px" } },
      h("a", { class: "btn", href: "/api/export/database" }, "Download database"),
      h("span", { class: "muted", style: { fontSize: "13px" } }, "A consistent copy of the SQLite file with every experiment.")));
  }

  function newExperiment() {
    const dlg = document.getElementById("dialog");
    const today = new Date().toISOString().slice(0, 10).replace(/-/g, "");
    const f = {
      experiment_id: h("input", { required: true, placeholder: `LETTUCE${today}`, pattern: "[A-Za-z0-9][A-Za-z0-9_.-]{0,63}" }),
      name: h("input", { placeholder: "Lettuce under 16 h light" }),
      crop: h("input", { placeholder: "Lettuce, Lactuca sativa 'Rex'" }),
      description: h("textarea", { placeholder: "Treatments, layout, anything you'll want to know later" }),
    };
    const activate = h("input", { type: "checkbox" });
    activate.checked = true;
    const err = h("div", { class: "notes error", hidden: true });
    const field = (label, input, help) => h("div", { class: "field" }, h("label", {}, label), input, help ? h("div", { class: "help" }, help) : null);
    dlg.innerHTML = "";
    dlg.append(h("form", { method: "dialog" },
      h("h2", {}, "New experiment"),
      field("Id", f.experiment_id, "Short and unique: letters, digits, _ - . It names the image folders."),
      field("Name", f.name), field("Crop", f.crop), field("Description", f.description),
      h("label", { class: "row", style: { margin: "8px 0" } }, activate, "Make it the active experiment now"),
      err,
      h("div", { class: "row end" },
        h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Cancel"),
        h("button", { class: "btn primary", type: "button", onclick: (ev) => hortis.action(ev.target, async () => {
          err.hidden = true;
          try {
            const body = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v.value.trim()]));
            body.activate = activate.checked;
            await hortis.post("/api/experiments", body);
            dlg.close();
            hortis.toast(`Experiment ${body.experiment_id} created`);
            filterExp = activate.checked ? body.experiment_id : filterExp;
            await reloadAll();
          } catch (e) { err.textContent = e.message; err.hidden = false; }
        }) }, "Create experiment"))));
    dlg.showModal();
    f.experiment_id.focus();
  }

  // ------------------------------------------------------------------ readings
  async function drawReadings() {
    const el = document.getElementById("readings");
    const q = filterExp ? `?experiment=${encodeURIComponent(filterExp)}` : "";
    document.getElementById("readings-summary").textContent = filterExp ? `in ${filterExp}` : "all experiments";
    const { kinds } = await hortis.get(`/api/readings/kinds${q}`);
    el.innerHTML = "";
    if (!kinds.length) {
      el.append(h("p", { class: "muted" }, "No readings stored yet. Sensor plugins store them as messages arrive (see each plugin's log interval)."));
      return;
    }
    const chart = h("div", { style: { marginTop: "12px" } });
    el.append(h("div", { class: "scroll-x" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Kind"), h("th", {}, "Device"), h("th", {}, "Count"), h("th", {}, "Latest"), h("th", {}))),
      h("tbody", {}, kinds.map((k) => h("tr", {},
        h("td", {}, k.kind), h("td", {}, k.device_id), h("td", { class: "num" }, k.count), h("td", { class: "narrow" }, fmt.ago(k.last)),
        h("td", { class: "narrow" }, h("div", { class: "row" },
          h("button", { class: "btn small", type: "button", onclick: () => plot(chart, k) }, "Chart"),
          h("a", { class: "btn small", href: `/api/export/readings.csv?kind=${encodeURIComponent(k.kind)}&device=${encodeURIComponent(k.device_id)}${filterExp ? "&experiment=" + encodeURIComponent(filterExp) : ""}` }, "CSV")))))))),
      chart);
  }

  function numericKeys(obj, prefix) {
    const out = [];
    for (const [k, v] of Object.entries(obj || {})) {
      if (typeof v === "number") out.push(prefix + k);
      else if (v && typeof v === "object" && !Array.isArray(v)) out.push(...numericKeys(v, prefix + k + "."));
    }
    return out;
  }
  const pick = (obj, path) => path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);

  async function plot(el, k) {
    const params = new URLSearchParams({ kind: k.kind, device: k.device_id, limit: "2000" });
    if (filterExp) params.set("experiment", filterExp);
    params.set("since", new Date(Date.now() - 2 * 86400000).toISOString());
    const { readings } = await hortis.get(`/api/readings?${params}`);
    el.innerHTML = "";
    if (!readings.length) { el.append(h("p", { class: "muted" }, "No readings in the last 48 hours.")); return; }
    const keys = [...new Set(readings.flatMap((r) => numericKeys(r.payload, "")))];
    const select = h("select", { style: { width: "auto" }, "aria-label": "Value to chart" }, keys.map((x) => h("option", { value: x }, x)));
    const svgBox = h("div");
    const draw = () => {
      const key = select.value;
      const pts = readings.map((r) => [Date.parse(r.time), pick(r.payload, key)]).filter((p) => typeof p[1] === "number");
      svgBox.innerHTML = pts.length < 2 ? "<p class='muted'>Not enough values to draw.</p>" : lineChart(pts);
    };
    select.addEventListener("change", draw);
    el.append(h("div", { class: "row" }, h("strong", {}, `${k.kind}, ${k.device_id}`), select, h("span", { class: "muted" }, "last 48 h")), svgBox);
    draw();
  }

  function lineChart(pts) {
    const W = 640, H = 200, P = { l: 48, r: 10, t: 10, b: 24 };
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    let y0 = Math.min(...ys), y1 = Math.max(...ys);
    if (y0 === y1) { y0 -= 1; y1 += 1; }
    const pad = (y1 - y0) * 0.08; y0 -= pad; y1 += pad;
    const X = (x) => P.l + ((x - x0) / Math.max(1, x1 - x0)) * (W - P.l - P.r);
    const Y = (y) => H - P.b - ((y - y0) / (y1 - y0)) * (H - P.t - P.b);
    const d = pts.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
    const ticks = [y0 + pad, (y0 + y1) / 2, y1 - pad];
    const fmtY = (v) => (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2));
    const tTicks = [x0, (x0 + x1) / 2, x1];
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto" role="img" aria-label="line chart">
      ${ticks.map((t) => `<line x1="${P.l}" x2="${W - P.r}" y1="${Y(t)}" y2="${Y(t)}" stroke="var(--line)"/><text x="${P.l - 6}" y="${Y(t) + 4}" text-anchor="end" font-size="11" fill="var(--ink-2)">${fmtY(t)}</text>`).join("")}
      ${tTicks.map((t, i) => `<text x="${X(t)}" y="${H - 6}" text-anchor="${["start", "middle", "end"][i]}" font-size="11" fill="var(--ink-2)">${hortis.escape(fmt.dateTime(t / 1000))}</text>`).join("")}
      <path d="${d}" fill="none" stroke="var(--water)" stroke-width="2" stroke-linejoin="round"/></svg>`;
  }

  // ------------------------------------------------------------------ captures
  async function drawCaptures() {
    const el = document.getElementById("captures");
    const q = new URLSearchParams({ limit: "40" });
    if (filterExp) q.set("experiment", filterExp);
    const { captures } = await hortis.get(`/api/captures?${q}`);
    document.getElementById("captures-summary").textContent = filterExp ? `in ${filterExp}, latest ${captures.length}` : `latest ${captures.length}`;
    el.innerHTML = "";
    if (!captures.length) {
      el.append(h("div", { class: "empty" }, "No capture events yet. Use Capture now on the dashboard, or run a scan routine on the motion platform."));
      return;
    }
    for (const c of captures) {
      const loc = c.location && typeof c.location === "object"
        ? [c.location.name || (c.location.waypoint ? `waypoint ${c.location.waypoint}` : ""), ["x", "y", "z"].filter((a) => a in c.location).map((a) => `${a} ${fmt.num(c.location[a], 0)}`).join(" ")].filter(Boolean).join(", ")
        : "";
      const det = h("details", {}, h("summary", {},
        h("span", { class: `state ${c.status}`, style: { marginRight: "8px" } }, c.status),
        `${fmt.dateTime(c.time)}, ${c.trigger}`, loc ? `, ${loc}` : "", `, ${c.image_count} image${c.image_count === 1 ? "" : "s"}`));
      det.addEventListener("toggle", async () => {
        if (!det.open || det.dataset.loaded) return;
        det.dataset.loaded = "1";
        const full = await hortis.get(`/api/captures/${encodeURIComponent(c.capture_id)}`);
        det.append(h("div", { class: "stack", style: { padding: "8px 0 16px" } },
          full.images.length ? h("div", { class: "thumbs" }, full.images.map((im) => h("figure", {},
            h("a", { href: `/api/images/${im.id}`, target: "_blank" }, h("img", { src: `/api/images/${im.id}`, alt: `${im.camera_id} ${im.stream}`, loading: "lazy" })),
            h("figcaption", {}, `${im.camera_id}, ${im.stream}`)))) : null,
          h("div", { class: "scroll-x" }, h("table", { class: "table" }, h("tbody", {}, full.items.map((it) => h("tr", {},
            h("td", { class: "narrow" }, h("strong", {}, it.provider)),
            h("td", {}, it.ok ? summarize(it.payload) : h("span", { class: "offline" }, it.error))))))),
          h("p", { class: "faint" }, `Capture ${c.capture_id}${c.run_id ? `, routine run ${c.run_id}` : ""}`)));
      });
      el.append(det);
    }
  }

  function summarize(payload) {
    if (payload === null || payload === undefined) return "";
    if (typeof payload !== "object") return String(payload);
    const v = payload.values || payload.position || payload;
    const parts = Object.entries(v).filter(([, x]) => typeof x === "number" || typeof x === "boolean" || x === null)
      .slice(0, 8).map(([k, x]) => `${k} ${typeof x === "number" ? fmt.num(x, 2) : x === null ? "–" : x}`);
    if (payload.files) parts.push(`${payload.files.length} file${payload.files.length === 1 ? "" : "s"}${payload.synchronized ? ", synchronised" : ""}`);
    return parts.join(", ") || JSON.stringify(payload).slice(0, 160);
  }

  // ------------------------------------------------------------------ start
  const reloadData = () => Promise.all([drawReadings(), drawCaptures()]).catch((e) => hortis.toast(e.message, "error"));
  const reloadAll = async () => { await loadExperiments(); await reloadData(); };

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("new-exp").addEventListener("click", newExperiment);
    reloadAll().catch((e) => hortis.toast(e.message, "error"));
    hortis.on("capture", () => { drawCaptures(); loadExperiments(); });
    hortis.on("experiment", loadExperiments);
  });
})();
