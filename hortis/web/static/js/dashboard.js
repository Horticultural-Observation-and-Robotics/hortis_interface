/* Dashboard: switches, the active experiment and one panel per running plugin. */
(function () {
  "use strict";
  const { h, fmt } = hortis;
  const switches = new Map();

  // ------------------------------------------------------------------ clock
  function clock() {
    const el = document.getElementById("clock");
    if (el) el.textContent = new Date().toLocaleString([], { weekday: "long", hour: "2-digit", minute: "2-digit" });
  }

  // ------------------------------------------------------------------ switches
  function switchMeta(s) {
    if (!s.available) return h("span", { class: "offline" }, "plugin off");
    if (!s.online) return h("span", { class: "offline" }, s.error ? `not answering: ${s.error}` : "checking…");
    if (s.mode === "manual") return "manual";
    if (s.override) return `held ${s.override.state ? "on" : "off"}${s.override.until ? " until " + fmt.time(s.override.until) : ""}`;
    if (!s.schedule.length) return "auto, no schedule";
    return s.next_change ? `auto, ${s.state ? "off" : "on"} at ${fmt.time(s.next_change)}` : "auto";
  }

  function drawSwitches() {
    const el = document.getElementById("switch-list");
    el.innerHTML = "";
    const list = [...switches.values()].filter((s) => s.available);
    if (!list.length) {
      el.append(h("div", { class: "empty" }, "No switches yet. Enable the Kasa plugin (or Virtual switches to try things out).",
        h("div", {}, h("a", { class: "btn", href: "/settings#plugins" }, "Open plugins"))));
      return;
    }
    for (const s of list) {
      el.append(h("div", { class: "switch-row" },
        hortis.icon(s.kind, s.state),
        h("div", {}, h("div", { class: "name" }, s.name), h("div", { class: "meta" }, switchMeta(s))),
        hortis.toggle(s.state, async (on) => {
          const out = await hortis.post(`/api/switches/${encodeURIComponent(s.id)}`, { on });
          switches.set(s.id, out);
          drawSwitches();
        }, `${s.name} on/off`),
        s.schedule.length ? hortis.strip(s.schedule, s.kind, { scale: false, manual: s.mode !== "auto" }) : null));
    }
  }

  // ------------------------------------------------------------------ experiment + capture
  async function drawExperiment() {
    const el = document.getElementById("exp-body");
    const st = hortis.state || (await hortis.get("/api/state"));
    el.innerHTML = "";
    const e = st.experiment;
    if (e) {
      el.append(h("h3", {}, e.name || e.experiment_id),
        h("p", { class: "muted" }, `${e.experiment_id}${e.crop ? ", " + e.crop : ""}, started ${fmt.dateTime(e.start_time)}`));
    } else {
      el.append(h("p", {}, "No experiment is active, so new records aren't tagged with one."),
        h("a", { class: "btn", href: "/data" }, "Start an experiment"));
    }
    const c = st.capture && st.capture.last;
    const counts = st.counts || {};
    el.append(h("dl", { class: "kv", style: { marginTop: "12px" } },
      h("dt", {}, "Last capture"), h("dd", {}, c ? `${fmt.ago(c.time)}, ${c.status}, ${c.images} image${c.images === 1 ? "" : "s"}` : "none since start"),
      h("dt", {}, "Captures"), h("dd", { class: "num" }, counts.capture_events ?? 0),
      h("dt", {}, "Images"), h("dd", { class: "num" }, counts.images ?? 0),
      h("dt", {}, "Readings"), h("dd", { class: "num" }, counts.readings ?? 0),
      h("dt", {}, "Providers"), h("dd", {}, (st.capture.providers || []).map((p) => p.name).join(", ") || "none")));
  }

  // ------------------------------------------------------------------ plugin panels
  const folded = (() => { try { return JSON.parse(localStorage.getItem("hortis.folded") || "{}"); } catch (e) { return {}; } })();
  const saveFolded = () => { try { localStorage.setItem("hortis.folded", JSON.stringify(folded)); } catch (e) { /* private mode */ } };
  let mounted = "";
  let mounts = [];
  let drawing = Promise.resolve();

  function drawPlugins(plugins) {
    drawing = drawing.then(() => drawPluginsNow(plugins)).catch((e) => console.error(e));
    return drawing;
  }

  async function drawPluginsNow(plugins) {
    const active = plugins.filter((p) => p.enabled);
    const key = active.map((p) => `${p.name}:${p.state}`).join(",");
    if (key === mounted) return;
    mounted = key;
    const board = document.getElementById("board");
    mounts.splice(0).forEach((u) => u());
    board.querySelectorAll(".panel[data-plugin]").forEach((p) => p.remove());
    for (const p of active) {
      const info = await hortis.get(`/api/plugins/${p.name}`).catch(() => null);
      if (!info) continue;
      const stateEl = h("span", { class: "state" });
      const summary = h("span", { class: "summary" });
      const notes = h("div");
      const body = h("div", { class: "body" }, notes);
      const view = h("div");
      body.append(view);
      const foldBtn = h("button", { class: "fold", type: "button", "aria-label": "Fold panel" }, "▾");
      const panel = h("section", { class: "panel" + (info.has_page ? " wide" : ""), "data-plugin": p.name, "data-category": info.category },
        h("header", {}, foldBtn, h("h2", {}, info.has_page ? h("a", { href: `/p/${p.name}`, style: { color: "inherit" } }, info.title) : info.title), stateEl, summary), body);
      const setFold = (f) => { panel.classList.toggle("folded", f); foldBtn.textContent = f ? "▸" : "▾"; foldBtn.setAttribute("aria-expanded", String(!f)); };
      setFold(!!folded[p.name]);
      foldBtn.addEventListener("click", () => { folded[p.name] = !panel.classList.contains("folded"); saveFolded(); setFold(folded[p.name]); });
      const head = (st) => {
        st = st || {};
        const state = info.state === "running" ? st.state || "running" : info.state;
        stateEl.textContent = state;
        stateEl.className = "state " + state;
        summary.textContent = st.summary || "";
        notes.innerHTML = "";
        if (info.error) notes.append(h("div", { class: "notes error" }, info.error, " ", h("a", { href: "/settings#plugins" }, "Settings")));
        if ((st.warnings || []).length) notes.append(h("div", { class: "notes" }, h("ul", {}, st.warnings.map((w) => h("li", {}, w)))));
      };
      head(info.status);
      mounts.push(hortis.on(`plugin.${p.name}.status`, head));
      board.append(panel);
      if (info.state === "running") {
        const ctx = await hortis.mountPlugin(info, view, "panel");
        mounts.push(() => ctx.unmount());
      }
    }
  }

  // ------------------------------------------------------------------ start
  document.addEventListener("DOMContentLoaded", () => {
    clock();
    setInterval(clock, 15000);
    setInterval(drawSwitches, 60000);         // keeps the now-marker and "next change" current
    const capBtn = document.getElementById("capture-btn");
    capBtn.addEventListener("click", () => hortis.action(capBtn, async () => {
      const r = await hortis.post("/api/capture", {});
      hortis.toast(`Capture ${r.status}: ${r.images.length} image${r.images.length === 1 ? "" : "s"}, ${Object.keys(r.items).length} sources`);
    }));
    hortis.on("_state", (st) => {
      st.switches.forEach((s) => switches.set(s.id, s));
      drawSwitches();
      drawExperiment();
      drawPlugins(st.plugins);
    });
    hortis.on("switches", (d) => {
      if (d.switch) switches.set(d.switch.id, d.switch);
      if (d.removed) switches.delete(d.removed);
      drawSwitches();
    });
    const refresh = async () => { hortis.state = await hortis.get("/api/state"); drawExperiment(); drawPlugins(hortis.state.plugins); };
    hortis.on("capture", refresh);
    hortis.on("experiment", refresh);
    hortis.on("plugins", refresh);
  });
})();
