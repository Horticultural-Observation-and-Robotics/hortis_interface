/* Data page: experiments, readings (with a quick chart), the logbook and capture events. */
(function () {
  "use strict";
  const { h, fmt } = hortis;
  let experiments = [];
  let active = null;
  let filterExp = null;       // experiment shown in readings and captures

  // ------------------------------------------------------------------ experiments
  let loose = null;              // images recorded without an experiment

  async function loadExperiments() {
    const d = await hortis.get("/api/experiments");
    loose = d.without_experiment;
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
          h("td", { class: "num" }, e.captures),
          h("td", { class: "narrow" }, h("span", { class: "num" }, e.images),
            e.images ? h("div", { class: "faint", style: { fontSize: "12px" } },
              e.images_archived ? `${e.images - e.images_archived} local (${fmt.bytes(e.images_local_bytes)}), ${e.images_archived} archived`
                : `${fmt.bytes(e.images_local_bytes)} on this drive`) : null),
          h("td", { class: "narrow" }, h("div", { class: "row" },
            e.active ? h("button", { class: "btn small", type: "button", onclick: (ev) => hortis.action(ev.target, async () => {
              if (!confirm(`End ${e.experiment_id}? New records will not be tagged with an experiment until you start another.`)) return;
              await hortis.post(`/api/experiments/${encodeURIComponent(e.experiment_id)}/end`); await loadExperiments();
            }) }, "End") : h("button", { class: "btn small", type: "button", onclick: (ev) => hortis.action(ev.target, async () => {
              await hortis.post("/api/experiments/active", { experiment_id: e.experiment_id }); filterExp = e.experiment_id; await reloadAll();
            }) }, "Make active"),
            h("button", { class: "btn small", type: "button", onclick: () => { filterExp = e.experiment_id; reloadData(); } }, "Show"),
            e.images > e.images_archived ? h("a", { class: "btn small", href: `/api/export/images.zip?experiment=${encodeURIComponent(e.experiment_id)}` }, "Images (zip)") : null,
            e.images > e.images_archived ? h("button", { class: "btn small", type: "button", onclick: () => archiveDialog(e.experiment_id) }, "Archive images") : null))))))));
    }
    if (loose && loose.local) {
      el.append(h("p", { class: "muted", style: { marginTop: "10px" } },
        `${loose.local} image${loose.local === 1 ? "" : "s"} recorded without an experiment (${fmt.bytes(loose.local_bytes)}). `,
        h("a", { href: "/api/export/images.zip" }, "Download all images"), " ",
        h("button", { class: "btn small", type: "button", onclick: () => archiveDialog(null) }, "Archive them")));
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

  // ------------------------------------------------------------------ archiving
  /* Remove an experiment's local image files once each one is confirmed on S3 (cloud_sync). */
  async function archiveDialog(experimentId) {
    const dlg = document.getElementById("dialog");
    const label = experimentId || "images without an experiment";
    const q = encodeURIComponent(experimentId || "");
    const body = h("div", { class: "stack" });
    dlg.innerHTML = "";
    dlg.append(h("div", { class: "stack" }, h("h2", {}, `Archive images: ${label}`), body,
      h("div", { class: "row end" }, h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Close"))));
    dlg.showModal();

    let info;
    try {
      info = await hortis.get(`/plugins/cloud_sync/archive?experiment=${q}`);
    } catch (e) {
      body.append(h("p", {}, "Archiving needs the Cloud sync plugin with Amazon S3: images are deleted here only after each one is confirmed on S3."),
        h("div", { class: "row" }, h("a", { class: "btn primary", href: "/settings#plugins" }, "Set up cloud sync")));
      return;
    }
    const zip = experimentId ? `/api/export/images.zip?experiment=${q}` : "/api/export/images.zip";
    const drawInfo = (i) => {
      body.innerHTML = "";
      body.append(h("dl", { class: "kv" },
        h("dt", {}, "On this drive"), h("dd", {}, `${i.local} image${i.local === 1 ? "" : "s"}, ${fmt.bytes(i.local_bytes)}`),
        h("dt", {}, "Uploaded to S3"), h("dd", {}, `${i.uploaded_local} of them (${fmt.bytes(i.uploaded_local_bytes)})`),
        h("dt", {}, "Already archived"), h("dd", {}, String(i.archived))));
      if (!i.s3_ready) {
        body.append(h("div", { class: "notes" }, "S3 is off in the Cloud sync settings: turn it on (bucket and keys) so images are uploaded first."),
          h("a", { class: "btn", href: "/settings#plugins" }, "Cloud sync settings"));
        return;
      }
      if (i.local > i.uploaded_local) {
        body.append(h("p", { class: "muted" }, `${i.local - i.uploaded_local} image${i.local - i.uploaded_local === 1 ? " isn't" : "s aren't"} uploaded yet${i.upload_backlog ? ` (${i.upload_backlog} waiting in the upload queue)` : ""}: they stay on this drive. Archive again later to remove them too.`));
      }
      body.append(
        h("p", {}, "Before deleting each local file, HORTIS asks S3 for it and compares the size. Anything that doesn't match is kept. The images stay listed in their captures and open from S3; their calibration metadata stays on this drive."),
        h("div", { class: "row" },
          i.local ? h("a", { class: "btn", href: zip }, "Download images first (zip)") : null,
          i.uploaded_local ? h("button", { class: "btn danger", type: "button", onclick: (ev) => start(ev.target, i) },
            `Delete ${i.uploaded_local} local cop${i.uploaded_local === 1 ? "y" : "ies"} (${fmt.bytes(i.uploaded_local_bytes)})`) : null));
      if (i.job && i.job.experiment === experimentId) drawJob(i.job);
    };
    const jobBox = h("div", { class: "stack" });
    const drawJob = (j) => {
      jobBox.innerHTML = "";
      const pct = j.total ? Math.round((100 * j.checked) / j.total) : 100;
      jobBox.append(...[
        h("div", { class: "progress", role: "progressbar", "aria-valuenow": pct }, h("span", { style: { width: `${pct}%` } })),
        h("p", { style: { margin: 0 } }, j.state === "running" ? `Checking ${j.checked} of ${j.total}…` : `Archiving ${j.state}.`,
          ` ${j.archived} archived, ${fmt.bytes(j.freed_bytes)} freed.`,
          j.not_uploaded ? ` ${j.not_uploaded} not on S3 yet (kept).` : "",
          j.mismatched ? ` ${j.mismatched} differ from the S3 copy (kept).` : "",
          j.errors ? ` ${j.errors} couldn't be checked (kept): ${j.last_error}` : ""),
        j.state === "running" ? hortis.button("Stop", "small", () => hortis.post("/plugins/cloud_sync/archive/cancel")) : null].filter(Boolean));
      if (!jobBox.isConnected) body.append(jobBox);
    };
    const start = (btn, i) => {
      if (!confirm(`Delete the local copies of ${i.uploaded_local} image${i.uploaded_local === 1 ? "" : "s"} of ${label}?\n\nEach one is checked on S3 first; anything not confirmed is kept. This can't be undone on this drive.`)) return;
      hortis.action(btn, async () => {
        const r = await hortis.post("/plugins/cloud_sync/archive", { experiment: experimentId });
        btn.disabled = true;
        drawJob(r.job);
      });
    };
    const off = hortis.on("plugin.cloud_sync.archive", (j) => {
      if (j.experiment !== experimentId) return;
      drawJob(j);
      if (j.state !== "running") {
        reloadAll();
        hortis.get(`/plugins/cloud_sync/archive?experiment=${q}`).then(drawInfo).catch(() => {});
      }
    });
    dlg.addEventListener("close", off, { once: true });
    drawInfo(info);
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

  // ------------------------------------------------------------------ logbook
  const logFilter = { cats: new Set(), q: "", deleted: false, limit: 50 };

  async function drawLogbook() {
    const el = document.getElementById("logbook");
    const q = new URLSearchParams({ limit: String(logFilter.limit) });
    if (filterExp) q.set("experiment", filterExp);
    if (logFilter.cats.size) q.set("category", [...logFilter.cats].join(","));
    if (logFilter.q) q.set("q", logFilter.q);
    if (logFilter.deleted) q.set("deleted", "1");
    const [{ entries }, subjects] = await Promise.all([hortis.get(`/api/logbook?${q}`), hortis.logbookSubjects()]);
    document.getElementById("logbook-summary").textContent =
      `${entries.length >= logFilter.limit ? `latest ${entries.length}` : entries.length} entr${entries.length === 1 ? "y" : "ies"}${filterExp ? ` in ${filterExp}` : ""}`;
    if (!el.dataset.ready) {
      el.dataset.ready = "1";
      const chips = h("div", { class: "filter-chips", role: "group", "aria-label": "Show categories" });
      const drawChips = () => {
        chips.innerHTML = "";
        const all = !logFilter.cats.size;
        chips.append(h("button", { type: "button", class: "btn small", "aria-pressed": String(all),
          onclick: () => { logFilter.cats.clear(); drawChips(); drawLogbook(); } }, "All"));
        for (const c of ["incident", "intervention", "maintenance", "observation", "system"]) {
          chips.append(h("button", { type: "button", class: "btn small", "aria-pressed": String(logFilter.cats.has(c)),
            onclick: () => { logFilter.cats.has(c) ? logFilter.cats.delete(c) : logFilter.cats.add(c); drawChips(); drawLogbook(); } },
            hortis.logCategory(c)));
        }
      };
      drawChips();
      let timer = null;
      const search = h("input", { type: "search", placeholder: "Search the logbook", "aria-label": "Search the logbook",
        oninput: () => { clearTimeout(timer); timer = setTimeout(() => { logFilter.q = search.value.trim(); drawLogbook(); }, 300); } });
      const deleted = h("input", { type: "checkbox", id: "log-deleted", onchange: () => { logFilter.deleted = deleted.checked; drawLogbook(); } });
      const exp = () => (filterExp ? `?experiment=${encodeURIComponent(filterExp)}` : "");
      const exports = h("span", { class: "row" },
        h("a", { class: "btn small", href: "#", onclick: (ev) => { ev.currentTarget.href = `/api/export/logbook.csv${exp()}`; } }, "CSV"),
        h("a", { class: "btn small", href: "#", onclick: (ev) => { ev.currentTarget.href = `/api/export/logbook.zip${exp()}`; } }, "CSV + photos (zip)"));
      el.append(h("div", { class: "logbook-tools" },
        h("button", { type: "button", class: "btn primary small", onclick: async () => { if (await hortis.noteDialog()) drawLogbook(); } }, "Add note"),
        chips, search,
        h("label", { class: "row", style: { gap: "6px" } }, deleted, "Show deleted"),
        exports));
      el.append(h("div", { id: "logbook-list" }));
    }
    const list = document.getElementById("logbook-list");
    list.innerHTML = "";
    if (!entries.length) {
      const filtered = logFilter.cats.size || logFilter.q;
      list.append(h("div", { class: "empty" }, filtered ? "No entries match these filters."
        : "Nothing logged yet. Write down what you do and what you notice (dosing, repairs, plant health): it ends up next to the data."));
      return;
    }
    for (const e of entries) list.append(hortis.logEntry(e, { subjects, showExperiment: !filterExp, onChange: drawLogbook }));
    if (entries.length >= logFilter.limit) {
      list.append(h("div", { class: "row", style: { marginTop: "12px" } },
        h("button", { type: "button", class: "btn small", onclick: () => { logFilter.limit += 100; drawLogbook(); } }, "Show older entries")));
    }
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
        const [full, notes, subjects] = await Promise.all([hortis.get(`/api/captures/${encodeURIComponent(c.capture_id)}`),
          hortis.get(`/api/logbook?capture=${encodeURIComponent(c.capture_id)}`), hortis.logbookSubjects()]);
        const notesBox = h("div", { class: "stack" },
          notes.entries.map((e) => hortis.logEntry(e, { subjects, inCapture: true, onChange: () => { det.dataset.loaded = ""; det.open = false; drawLogbook(); } })),
          h("div", {}, h("button", { type: "button", class: "btn small", onclick: async () => {
            const saved = await hortis.noteDialog({ capture_id: c.capture_id });
            if (saved) { notesBox.prepend(hortis.logEntry(saved, { subjects, inCapture: true })); drawLogbook(); }
          } }, "Add note about this capture")));
        det.append(h("div", { class: "stack", style: { padding: "8px 0 16px" } },
          full.images.length ? h("div", { class: "thumbs" }, full.images.map((im) => {
            const src = im.archived_at ? `/plugins/cloud_sync/image/${im.id}` : `/api/images/${im.id}`;
            const img = h("img", { src, alt: `${im.camera_id} ${im.stream}`, loading: "lazy" });
            if (im.archived_at) {
              img.addEventListener("error", () => img.parentElement.replaceWith(h("div", { class: "archived" },
                "Archived to S3. Turn on cloud sync to view it here.")));
            }
            return h("figure", {}, h("a", { href: src, target: "_blank" }, img),
              h("figcaption", {}, `${im.camera_id}, ${im.stream}${im.archived_at ? " (on S3)" : ""}`));
          })) : null,
          h("div", { class: "scroll-x" }, h("table", { class: "table" }, h("tbody", {}, full.items.map((it) => h("tr", {},
            h("td", { class: "narrow" }, h("strong", {}, it.provider)),
            h("td", {}, it.ok ? summarize(it.payload) : h("span", { class: "offline" }, it.error))))))),
          notesBox,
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
  const reloadData = () => Promise.all([drawReadings(), drawLogbook(), drawCaptures()]).catch((e) => hortis.toast(e.message, "error"));
  const reloadAll = async () => { await loadExperiments(); await reloadData(); };

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("new-exp").addEventListener("click", newExperiment);
    reloadAll().catch((e) => hortis.toast(e.message, "error"));
    hortis.on("capture", () => { drawCaptures(); loadExperiments(); });
    hortis.on("experiment", loadExperiments);
    let logTimer = null;
    hortis.on("logbook", () => { clearTimeout(logTimer); logTimer = setTimeout(() => drawLogbook().catch(() => {}), 300); });
  });
})();
