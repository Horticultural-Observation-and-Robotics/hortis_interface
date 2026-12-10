/*
 * Motion panel.
 *   Dashboard ("panel" mode): state, position, stop / E-STOP, home, routine run/abort, map.
 *   Own page  ("page" mode):  adds jog, go-to, the waypoint editor and routine settings.
 * The pose arrives ~5x/s on plugin.motion.pose; everything else on plugin.motion.status (2 s),
 * .job and .routine.
 */
hortis.registerPanel("motion", {
  mount(el, ctx) {
    const { h, fmt } = hortis;
    const AXES = ["x", "y", "z"];
    const page = ctx.mode === "page";
    let state = ctx.status || {};
    let pose = state.pose || null;
    let target = null;              // {x, y} picked on the map
    let waypoints = (ctx.settings.waypoints || []).map((w) => ({ ...w }));
    let wpDirty = false;

    // ---------------------------------------------------------------- building blocks
    const call = (path, body, ok) => ctx.post(path, body).then((r) => { if (ok) hortis.toast(ok); return r; });
    const btn = (label, cls, path, body, ok) => hortis.button(label, cls, () => call(path, typeof body === "function" ? body() : body, ok));

    const readout = {};
    const posBox = h("div", { class: "readouts" }, AXES.map((a) => {
      readout[a] = h("div", { class: "value" }, "–");
      return h("div", { class: "readout" }, h("div", { class: "label" }, `${a} (mm)`), readout[a]);
    }));
    const flags = h("p", { class: "muted", style: { fontSize: "13px", margin: "6px 0 0" } });
    const jobLine = h("div");

    // ---------------------------------------------------------------- map (top view, y up)
    const NS = "http://www.w3.org/2000/svg";
    const svg = (tag, attrs) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v); return e; };
    const W = 600;
    const map = svg("svg", { class: "map", role: "img", "aria-label": "Workspace, top view" });
    const layer = { grid: svg("g"), path: svg("path", { class: "path" }), wps: svg("g"), target: svg("circle", { class: "target", r: 9, visibility: "hidden" }), head: svg("circle", { class: "head-dot", r: 9, visibility: "hidden" }) };
    map.append(layer.grid, layer.path, layer.wps, layer.target, layer.head);
    const geom = () => {
      const L = state.limits || { x: [0, 1200], y: [0, 600] };
      const [x0, x1] = L.x, [y0, y1] = L.y;
      const pad = 20, H = Math.max(120, Math.round((W - 2 * pad) * (y1 - y0) / Math.max(1, x1 - x0)) + 2 * pad);
      const sx = (W - 2 * pad) / Math.max(1, x1 - x0);
      return { x0, x1, y0, y1, pad, H, X: (x) => pad + (x - x0) * sx, Y: (y) => H - pad - (y - y0) * sx, inv: (px, py) => [x0 + (px - pad) / sx, y0 + (H - pad - py) / sx] };
    };
    const drawMap = () => {
      const g = geom();
      map.setAttribute("viewBox", `0 0 ${W} ${g.H}`);
      layer.grid.innerHTML = "";
      layer.grid.append(svg("rect", { class: "frame", x: g.X(g.x0), y: g.Y(g.y1), width: g.X(g.x1) - g.X(g.x0), height: g.Y(g.y0) - g.Y(g.y1) }));
      for (let x = Math.ceil(g.x0 / 100) * 100; x < g.x1; x += 100) layer.grid.append(svg("line", { class: "grid", x1: g.X(x), x2: g.X(x), y1: g.Y(g.y0), y2: g.Y(g.y1) }));
      for (let y = Math.ceil(g.y0 / 100) * 100; y < g.y1; y += 100) layer.grid.append(svg("line", { class: "grid", y1: g.Y(y), y2: g.Y(y), x1: g.X(g.x0), x2: g.X(g.x1) }));
      layer.wps.innerHTML = "";
      layer.path.setAttribute("d", waypoints.map((w, i) => `${i ? "L" : "M"}${g.X(w.x)},${g.Y(w.y)}`).join(""));
      waypoints.forEach((w, i) => {
        layer.wps.append(svg("circle", { class: "wp", cx: g.X(w.x), cy: g.Y(w.y), r: 7 }));
        const t = svg("text", { class: "wp-label", x: g.X(w.x) + 10, y: g.Y(w.y) - 8 });
        t.textContent = w.name || String(i + 1);
        layer.wps.append(t);
      });
      drawHead();
      drawTarget();
    };
    const drawHead = () => {
      const p = pose && pose.position;
      if (!p || p.x === undefined) { layer.head.setAttribute("visibility", "hidden"); return; }
      const g = geom();
      layer.head.setAttribute("cx", g.X(p.x));
      layer.head.setAttribute("cy", g.Y(p.y ?? 0));
      layer.head.setAttribute("visibility", "visible");
    };
    const drawTarget = () => {
      if (!target) { layer.target.setAttribute("visibility", "hidden"); return; }
      const g = geom();
      layer.target.setAttribute("cx", g.X(target.x));
      layer.target.setAttribute("cy", g.Y(target.y));
      layer.target.setAttribute("visibility", "visible");
    };

    // ---------------------------------------------------------------- go-to and jog (page)
    const goto = {};
    AXES.forEach((a) => { goto[a] = h("input", { type: "number", step: "any", "aria-label": `${a} target (mm)`, placeholder: a }); });
    if (page) {
      map.addEventListener("click", (ev) => {
        const r = map.getBoundingClientRect(), g = geom();
        const [x, y] = g.inv((ev.clientX - r.left) * (W / r.width), (ev.clientY - r.top) * (g.H / r.height));
        target = { x: Math.round(Math.min(g.x1, Math.max(g.x0, x))), y: Math.round(Math.min(g.y1, Math.max(g.y0, y))) };
        goto.x.value = target.x;
        goto.y.value = target.y;
        drawTarget();
      });
    }
    const step = h("select", { style: { width: "auto" }, "aria-label": "Jog step" }, [1, 10, 50, 100].map((s) => h("option", { value: s, selected: s === 10 || null }, `${s} mm`)));
    const jog = (axis, sign) => hortis.button(`${axis}${sign > 0 ? "+" : "−"}`, "", () => call("jog", { axis, delta: sign * Number(step.value) }));
    const blank = () => h("span");
    const jogPad = h("div", { class: "row", style: { alignItems: "flex-start", gap: "16px" } },
      h("div", { class: "jog", "aria-label": "Jog x and y" }, blank(), jog("y", 1), blank(), jog("x", -1), blank(), jog("x", 1), blank(), jog("y", -1), blank()),
      h("div", { class: "jog", style: { gridTemplateColumns: "52px" }, "aria-label": "Jog z" }, jog("z", 1), jog("z", -1)),
      h("div", { class: "stack" }, h("label", {}, "Step ", step)));

    // ---------------------------------------------------------------- waypoints (page)
    const wpTable = h("div");
    const wpSave = h("button", { class: "btn primary", type: "button", disabled: true }, "Save waypoints");
    const drawWaypoints = () => {
      wpTable.innerHTML = "";
      const num = (w, k, step) => {
        const i = h("input", { type: "number", step: step || "any", value: w[k], "aria-label": k, style: { width: "84px" } });
        i.addEventListener("input", () => { w[k] = i.value === "" ? 0 : Number(i.value); dirty(); });
        return i;
      };
      wpTable.append(h("div", { class: "scroll-x" }, h("table", { class: "table" },
        h("thead", {}, h("tr", {}, ["", "Name", "x", "y", "z", "Settle (s)", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, waypoints.map((w, i) => {
          const name = h("input", { value: w.name || "", "aria-label": "name", style: { width: "90px" } });
          name.addEventListener("input", () => { w.name = name.value; dirty(); });
          return h("tr", {}, h("td", { class: "num narrow" }, i + 1), h("td", {}, name), h("td", {}, num(w, "x")), h("td", {}, num(w, "y")), h("td", {}, num(w, "z")), h("td", {}, num(w, "settle_s", "0.5")),
            h("td", { class: "narrow" }, h("div", { class: "row" },
              hortis.button("Go", "small", () => call("move", { x: w.x, y: w.y, z: w.z })),
              h("button", { class: "btn small", type: "button", disabled: i === 0 || null, "aria-label": "Move up", onclick: () => { [waypoints[i - 1], waypoints[i]] = [waypoints[i], waypoints[i - 1]]; dirty(); drawWaypoints(); } }, "▲"),
              h("button", { class: "btn small danger", type: "button", "aria-label": "Remove", onclick: () => { waypoints.splice(i, 1); dirty(); drawWaypoints(); } }, "✕"))));
        })))));
      drawMap();
    };
    const dirty = () => { wpDirty = true; wpSave.disabled = false; drawMap(); };
    wpSave.addEventListener("click", () => hortis.action(wpSave, async () => {
      await ctx.saveSettings({ waypoints });
      wpDirty = false;
      wpSave.disabled = true;
    }, "Waypoints saved"));
    const addHere = hortis.button("Add current position", "", async () => {
      const p = pose && pose.position;
      if (!p) throw new Error("Connect to the controller first");
      waypoints.push({ name: `P${waypoints.length + 1}`, x: Math.round(p.x * 10) / 10, y: Math.round((p.y ?? 0) * 10) / 10, z: Math.round((p.z ?? 0) * 10) / 10, settle_s: 1, speed: 0 });
      dirty();
      drawWaypoints();
    });

    // ---------------------------------------------------------------- routine
    const routineBox = h("div", { class: "stack" });
    const schedInput = h("input", { "aria-label": "Routine times", placeholder: "06:00-21:00;60, 23:30" });
    const drawRoutine = () => {
      const r = state.routine || {};
      const last = r.last_run;
      routineBox.innerHTML = "";
      routineBox.append(...[
        h("p", { style: { margin: 0 } }, r.enabled
          ? (r.next ? `Runs on schedule. Next: ${fmt.dateTime(r.next)}.` : "Runs on schedule, but the schedule has no times.")
          : "Runs only when you press Run routine.",
        ` ${(ctx.settings.waypoints || []).length} waypoints.`),
        last ? h("p", { class: "muted", style: { margin: 0 } }, `Last run ${fmt.ago(last.started)} (${last.trigger}): ${last.state}`,
          last.captures ? `, ${last.captures.length} capture${last.captures.length === 1 ? "" : "s"}` : "", last.error && last.state !== "aborted" ? `: ${last.error}` : "") : null].filter(Boolean));
    };
    const routineSettings = () => {
      const enabled = hortis.toggle(ctx.settings.routine_enabled, async (on) => { await ctx.saveSettings({ routine_enabled: on }); ctx.settings.routine_enabled = on; }, "Run on schedule");
      schedInput.value = (ctx.settings.routine_schedule || []).join(", ");
      return h("div", { class: "stack" },
        h("div", { class: "row" }, enabled, h("span", {}, "Run on schedule")),
        h("div", { class: "row" }, h("label", {}, "Times"), h("div", { style: { flex: "1", minWidth: "200px" } }, schedInput),
          hortis.button("Save times", "", async () => {
            const list = schedInput.value.split(",").map((s) => s.trim()).filter(Boolean);
            await ctx.saveSettings({ routine_schedule: list });
            ctx.settings.routine_schedule = list;
          }, "Times saved")),
        h("p", { class: "muted", style: { fontSize: "13px", margin: 0 } }, "A time (12:30) or a range with a step in minutes (06:00-21:00;60 means every hour from 6 to 21). More options in Settings, Plugins, Motion platform."));
    };

    // ---------------------------------------------------------------- updates
    const drawPose = () => {
      const p = pose;
      AXES.forEach((a) => { readout[a].textContent = p && p.position && p.position[a] !== undefined ? fmt.num(p.position[a], 1) : "–"; });
      if (p) {
        const homed = Object.entries(p.homed || {}).filter(([, v]) => !v).map(([k]) => k);
        const sw = Object.entries({ ...p.min_switch }).filter(([, v]) => v).map(([k]) => `${k} min`)
          .concat(Object.entries({ ...p.max_switch }).filter(([, v]) => v).map(([k]) => `${k} max`));
        flags.textContent = `${p.state.toLowerCase()}${p.alarm !== "NONE" ? ", alarm " + p.alarm : ""}, motors ${p.enabled ? "on" : "off"}, ${homed.length ? "not homed: " + homed.join(", ") : "homed"}${sw.length ? ", switch pressed: " + sw.join(", ") : ""}`;
      } else {
        const c = state.connection || {};
        flags.textContent = c.state === "connected" ? "" : `Controller ${c.state || "disconnected"}${c.error ? ": " + c.error : ""}${c.port ? ` (${c.port})` : ""}`;
      }
      drawHead();
    };
    const drawJob = () => {
      const j = state.job;
      jobLine.innerHTML = "";
      if (j && j.state === "running") jobLine.append(h("div", { class: "notes" }, `${j.name}: ${j.progress || "running"}`));
      else if (j && (j.state === "failed") && Date.now() / 1000 - (j.finished || 0) < 120) jobLine.append(h("div", { class: "notes error" }, `${j.name} failed: ${j.error}`));
    };
    const connected = () => (state.connection || {}).state === "connected";
    const controls = h("div", { class: "row" });
    const drawControls = () => {
      controls.innerHTML = "";
      const p = pose || {};
      const running = state.job && state.job.state === "running";
      controls.append(h("button", { class: "btn estop", type: "button", onclick: (ev) => hortis.action(ev.target, () => call("estop"), "E-STOP sent") }, "E-STOP"),
        btn("Stop", "", "stop"));
      if (!connected()) controls.append(btn("Connect", "go", "connect", undefined, "Connected"));
      else {
        if (p.state === "ALARM") controls.append(btn("Clear alarm", "", "clear_alarm"));
        controls.append(p.enabled ? btn("Motors off", "", "enable", { on: false }) : btn("Motors on", "", "enable", { on: true }), btn("Home", "", "home", {}));
        controls.append(running && state.job.name === "routine" ? btn("Abort routine", "danger", "routine/abort", {}) : btn("Run routine", "primary", "routine/run", {}, "Routine started"));
        if (page) controls.append(btn("Disconnect", "", "disconnect"));
      }
    };
    const fullRedraw = () => { drawPose(); drawJob(); drawControls(); drawRoutine(); drawMap(); };

    // ---------------------------------------------------------------- layout
    if (!page) {
      el.append(controls, h("div", { style: { marginTop: "12px" } }, posBox), flags, jobLine,
        h("div", { style: { marginTop: "10px" } }, map), h("div", { style: { marginTop: "10px" } }, routineBox));
    } else {
      el.append(h("div", { class: "split" },
        h("div", { class: "stack" },
          h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Position")), h("div", { class: "body stack" }, controls, posBox, flags, jobLine)),
          h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Move")), h("div", { class: "body stack" }, jogPad,
            h("div", { class: "row" }, AXES.map((a) => h("div", { style: { width: "96px" } }, goto[a])),
              hortis.button("Go to", "primary", () => {
                const body = {};
                AXES.forEach((a) => { if (goto[a].value !== "") body[a] = Number(goto[a].value); });
                return call("move", body);
              })),
            h("p", { class: "muted", style: { fontSize: "13px", margin: 0 } }, "Click the map to pick x and y. Empty fields keep their axis where it is."))),
          h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Routine")), h("div", { class: "body stack" }, routineBox, routineSettings()))),
        h("div", { class: "stack" },
          h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Workspace"), h("span", { class: "summary" }, "Top view, waypoints in visiting order")), h("div", { class: "body" }, map)),
          h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Waypoints")), h("div", { class: "body stack" }, wpTable, h("div", { class: "row" }, addHere, h("span", { style: { marginLeft: "auto" } }), wpSave))))));
      drawWaypoints();
    }
    fullRedraw();

    ctx.on("pose", (p) => { pose = p; drawPose(); });
    ctx.on("status", (st) => {
      const wasConnected = connected();
      state = st;
      if (st.pose) pose = st.pose;
      drawJob(); drawControls(); drawRoutine();
      if (wasConnected !== connected()) drawPose();
    });
    ctx.on("settings", (s) => {
      ctx.settings = s;
      if (!wpDirty) { waypoints = (s.waypoints || []).map((w) => ({ ...w })); if (page) drawWaypoints(); else drawMap(); }
      drawRoutine();
    });
    ctx.on("job", (j) => { state.job = j; drawJob(); drawControls(); });
    ctx.on("routine", (r) => { state.routine = { ...(state.routine || {}), last_run: r }; drawRoutine(); });
    ctx.on("event", (e) => { if (["ALARM_RAISED", "WATCHDOG_STOP", "SETPOINT_REJECTED"].includes(e.code)) hortis.toast(`Controller: ${e.text}`, "error"); });
  },
});
