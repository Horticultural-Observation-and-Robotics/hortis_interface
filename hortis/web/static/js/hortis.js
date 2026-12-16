/*
 * hortis.js: the browser side shared by every page and plugin panel.
 *
 *   hortis.api(method, url, body)       fetch JSON; throws Error(message) on failure
 *   hortis.on(topic, fn)                live events ("switches", "plugin.motion.pose", or a
 *                                       prefix ending in "*": "plugin.motion.*")
 *   hortis.h(tag, attrs, ...children)   tiny DOM builder (strings are escaped)
 *   hortis.toast(text, "error"?)        short message, bottom right
 *   hortis.action(button, async fn)     run fn with the button busy; errors become toasts
 *   hortis.fmt.*                        time, ago, num
 *   hortis.strip(blocks, kind, opts)    the 24 h photoperiod strip of an on/off schedule
 *   hortis.settingsForm(el, opts)       a form drawn from a settings spec (see core/settings.py)
 *   hortis.readouts(el, status, opts)   value tiles for MQTT sensor plugins (one block per node)
 *   hortis.registerPanel(name, {mount}) used by plugin panel scripts (docs/PLUGINS.md)
 *
 * Set hortis.debug = true in the browser console to log every live event.
 */
(function () {
  "use strict";
  const hortis = (window.hortis = window.hortis || {});
  hortis.debug = false;

  // ------------------------------------------------------------------ HTTP
  hortis.api = async function (method, url, body) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(url, opts);
    } catch (e) {
      throw new Error("The HORTIS server can't be reached. Check the network, then try again.");
    }
    let data = null;
    const type = res.headers.get("Content-Type") || "";
    if (type.includes("json")) data = await res.json();
    if (!res.ok) {
      const err = new Error((data && data.error) || `${res.status} ${res.statusText}`);
      err.data = data;
      err.status = res.status;
      throw err;
    }
    return data;
  };
  hortis.get = (url) => hortis.api("GET", url);
  hortis.post = (url, body) => hortis.api("POST", url, body === undefined ? {} : body);

  // ------------------------------------------------------------------ live events
  const listeners = [];
  hortis.on = function (pattern, fn) {
    const entry = { pattern, fn };
    listeners.push(entry);
    return () => listeners.splice(listeners.indexOf(entry), 1);
  };
  function dispatch(msg) {
    if (hortis.debug) console.log("[hortis]", msg.topic, msg.data);
    for (const { pattern, fn } of listeners.slice()) {
      const match = pattern.endsWith("*") ? msg.topic.startsWith(pattern.slice(0, -1)) : msg.topic === pattern;
      if (match) {
        try { fn(msg.data, msg.topic); } catch (e) { console.error(e); }
      }
    }
  }
  hortis.connected = false;
  if (window.io) {
    const socket = window.io({ transports: ["websocket", "polling"] });
    socket.on("hortis", dispatch);
    socket.on("connect", () => { hortis.connected = true; dispatch({ topic: "_socket", data: true }); });
    socket.on("disconnect", () => { hortis.connected = false; dispatch({ topic: "_socket", data: false }); });
    hortis.socket = socket;
  }

  // ------------------------------------------------------------------ DOM
  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  hortis.escape = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ESC[c]);

  hortis.h = function (tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "html") el.innerHTML = v;
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, v);
    }
    for (const c of children.flat(Infinity)) {
      if (c === null || c === undefined || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  };
  const h = hortis.h;

  hortis.toast = function (text, kind) {
    let box = document.querySelector(".toasts");
    if (!box) { box = h("div", { class: "toasts", role: "status", "aria-live": "polite" }); document.body.append(box); }
    const t = h("div", { class: "toast " + (kind || "") }, text);
    box.append(t);
    setTimeout(() => t.remove(), kind === "error" ? 8000 : 3500);
  };

  hortis.action = async function (button, fn, okText) {
    if (button) button.classList.add("busy");
    try {
      const out = await fn();
      if (okText) hortis.toast(okText);
      return out;
    } catch (e) {
      hortis.toast(e.message, "error");
      return undefined;
    } finally {
      if (button) button.classList.remove("busy");
    }
  };

  hortis.button = (label, cls, fn, okText) => {
    const b = h("button", { class: "btn " + (cls || ""), type: "button" }, label);
    b.addEventListener("click", () => hortis.action(b, fn, okText));
    return b;
  };

  // ------------------------------------------------------------------ formatting
  hortis.fmt = {
    time(v) {
      if (!v) return "";
      const d = typeof v === "number" ? new Date(v * 1000) : new Date(v);
      return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    },
    dateTime(v) {
      if (!v) return "";
      const d = typeof v === "number" ? new Date(v * 1000) : new Date(v);
      return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    },
    ago(v) {
      if (!v) return "never";
      const t = typeof v === "number" ? v * 1000 : Date.parse(v);
      const s = Math.max(0, (Date.now() - t) / 1000);
      if (s < 5) return "just now";
      if (s < 60) return `${Math.round(s)} s ago`;
      if (s < 3600) return `${Math.round(s / 60)} min ago`;
      if (s < 86400) return `${Math.round(s / 3600)} h ago`;
      return `${Math.round(s / 86400)} d ago`;
    },
    num(v, digits) {
      if (v === null || v === undefined || Number.isNaN(v)) return "–";
      return Number(v).toFixed(digits === undefined ? 1 : digits);
    },
    bytes(b) {
      if (b === null || b === undefined) return "–";
      if (b >= 1e9) return `${(b / 1e9).toFixed(1)} GB`;
      if (b >= 1e6) return `${(b / 1e6).toFixed(1)} MB`;
      return `${Math.max(0, Math.round(b / 1e3))} kB`;
    },
    minutes(m) {
      const hh = Math.floor(m / 60), mm = m % 60;
      return hh && mm ? `${hh} h ${mm} min` : hh ? `${hh} h` : `${mm} min`;
    },
  };

  // ------------------------------------------------------------------ schedules (mirror of core/schedule.py)
  const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  hortis.DAYS = DAYS;
  const hm = (t) => { const [a, b] = String(t).split(":").map(Number); return a * 60 + b; };
  function blockActive(b, date) {
    const nowMin = date.getHours() * 60 + date.getMinutes();
    const today = DAYS[(date.getDay() + 6) % 7], yesterday = DAYS[(date.getDay() + 5) % 7];
    const s = hm(b.start), e = hm(b.end);
    const span = e > s ? e - s : 1440 - s + e;
    for (const [day, offset] of [[today, 0], [yesterday, 1440]]) {
      if (!b.days.includes(day)) continue;
      const into = nowMin + offset - s;
      if (into >= 0 && into < span) {
        if (b.every_min) return into % b.every_min < b.on_min;
        return true;
      }
    }
    return false;
  }
  hortis.isOn = (blocks, date) => (blocks || []).some((b) => blockActive(b, date));

  /* Segments [startMin, endMin) where the schedule is on during `date`'s day. */
  hortis.daySegments = function (blocks, date) {
    const segs = [];
    const d = new Date(date);
    d.setHours(0, 0, 0, 0);
    let start = null;
    for (let m = 0; m <= 1440; m++) {
      const on = m < 1440 && hortis.isOn(blocks, new Date(d.getTime() + m * 60000));
      if (on && start === null) start = m;
      if (!on && start !== null) { segs.push([start, m]); start = null; }
    }
    return segs;
  };

  hortis.strip = function (blocks, kind, opts) {
    opts = opts || {};
    const date = opts.date || new Date();
    const strip = h("div", { class: `strip ${kind || ""} ${opts.big ? "big" : ""} ${opts.manual ? "manual" : ""}`,
      role: "img", "aria-label": "schedule for the day" });
    const segs = hortis.daySegments(blocks, date);
    for (const [a, b] of segs) {
      strip.append(h("div", { class: "blk", style: { left: `${(a / 14.4).toFixed(3)}%`, width: `${((b - a) / 14.4).toFixed(3)}%` },
        title: `${String(Math.floor(a / 60)).padStart(2, "0")}:${String(a % 60).padStart(2, "0")} to ${String(Math.floor(b / 60) % 24).padStart(2, "0")}:${String(b % 60).padStart(2, "0")}` }));
    }
    if (opts.now !== false) {
      const now = new Date();
      if (now.toDateString() === date.toDateString()) {
        const m = now.getHours() * 60 + now.getMinutes();
        strip.append(h("div", { class: "now", style: { left: `calc(${(m / 14.4).toFixed(3)}% - 1px)` } }));
      }
    }
    if (!opts.scale) return strip;
    return h("div", { class: "strip-wrap" }, strip,
      h("div", { class: "strip-scale", "aria-hidden": "true" }, ["00", "06", "12", "18", "24"].map((x) => h("span", {}, x))));
  };

  // ------------------------------------------------------------------ icons
  const ICON = {
    light: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.4 1 2.5h6c0-1.1.3-1.8 1-2.5A6 6 0 0 0 12 3z"/></svg>',
    pump: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/></svg>',
    fan: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="2"/><path d="M12 10c0-4 1-7 4-7 2 0 2 4-4 7zM14 12c4 0 7 1 7 4 0 2-4 2-7-4zM12 14c0 4-1 7-4 7-2 0-2-4 4-7zM10 12c-4 0-7-1-7-4 0-2 4-2 7 4z"/></svg>',
    heater: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M8 4c-2 3 2 5 0 8s2 5 0 8M12 4c-2 3 2 5 0 8s2 5 0 8M16 4c-2 3 2 5 0 8s2 5 0 8"/></svg>',
    valve: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M3 12h4l5-4v8l-5-4M21 12h-4l-5-4v8l5-4M12 8V4M9 4h6"/></svg>',
    other: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 3v9M6.3 7.3a8 8 0 1 0 11.4 0"/></svg>',
  };
  hortis.icon = (kind, on) => h("span", { class: `kind-icon ${kind} ${on ? "on" : ""}`, html: ICON[kind] || ICON.other, "aria-hidden": "true" });

  hortis.toggle = function (checked, onChange, label) {
    const input = h("input", { type: "checkbox", role: "switch", "aria-label": label || "on/off" });
    input.checked = !!checked;
    const wrap = h("label", { class: "toggle" + (checked === null || checked === undefined ? " unknown" : "") }, input, h("span"));
    input.addEventListener("change", async () => {
      const want = input.checked;
      input.disabled = true;
      try { await onChange(want); } catch (e) { input.checked = !want; hortis.toast(e.message, "error"); }
      finally { input.disabled = false; }
    });
    return wrap;
  };

  // ------------------------------------------------------------------ settings forms
  const pretty = (name) => name.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  let suggestCache = {};
  async function suggestions(kind) {
    if (Array.isArray(kind)) return kind;
    if (suggestCache[kind]) return suggestCache[kind];
    try {
      if (kind === "serial_ports") suggestCache[kind] = (await hortis.get("/api/system/serial_ports")).ports.map((p) => p.device);
      else if (kind === "switches") suggestCache[kind] = (await hortis.get("/api/switches")).switches.map((s) => s.id);
      else suggestCache[kind] = [];
    } catch (e) { suggestCache[kind] = []; }
    setTimeout(() => { delete suggestCache[kind]; }, 15000);
    return suggestCache[kind];
  }
  let listId = 0;

  function scalarInput(spec, value, name) {
    const t = spec.type;
    let input;
    if (t === "bool") {
      input = h("input", { type: "checkbox", name });
      input.checked = !!value;
      input.read = () => input.checked;
    } else if (t === "choice") {
      input = h("select", { name }, (spec.choices || []).map((c) => {
        const [v, label] = Array.isArray(c) ? c : [c, c];
        const o = h("option", { value: String(v) }, label);
        if (String(v) === String(value)) o.selected = true;
        return o;
      }));
      input.read = () => { const c = (spec.choices || []).map((c) => (Array.isArray(c) ? c[0] : c)); return c.find((v) => String(v) === input.value); };
    } else if (t === "text") {
      input = h("textarea", { name }, value || "");
      input.read = () => input.value;
    } else {
      const numeric = t === "int" || t === "float";
      input = h("input", {
        name, type: numeric ? "number" : spec.secret ? "password" : "text",
        step: numeric ? spec.step || (t === "int" ? 1 : "any") : null,
        min: spec.min, max: spec.max, placeholder: spec.placeholder || "",
        autocomplete: spec.secret ? "new-password" : "off",
      });
      input.value = value === null || value === undefined ? "" : value;
      if (spec.suggest) {
        const id = `sugg-${++listId}`;
        const dl = h("datalist", { id });
        input.setAttribute("list", id);
        suggestions(spec.suggest).then((items) => items.forEach((v) => dl.append(h("option", { value: v }))));
        input.after(dl);
        input._datalist = dl;
      }
      input.read = () => (numeric ? (input.value === "" ? null : Number(input.value)) : input.value);
    }
    return input;
  }

  function listEditor(spec, value, name) {
    const wrap = h("div", { class: "list-editor" });
    let rows = (value || []).map((x) => (typeof x === "object" ? { ...x } : x));
    const fields = spec.fields;
    const table = h("table", { class: "table" });
    const draw = () => {
      table.innerHTML = "";
      if (fields) {
        table.append(h("thead", {}, h("tr", {}, Object.entries(fields).map(([k, f]) => h("th", {}, (f.label || pretty(k)) + (f.unit ? ` (${f.unit})` : ""))), h("th", { class: "narrow" }))));
      }
      const tbody = h("tbody");
      rows.forEach((row, i) => {
        const tr = h("tr");
        if (fields) {
          for (const [k, f] of Object.entries(fields)) {
            const inp = scalarInput(f, row[k] ?? f.default ?? "", `${name}.${i}.${k}`);
            inp.addEventListener("input", () => { row[k] = inp.read(); });
            inp.addEventListener("change", () => { row[k] = inp.read(); });
            tr.append(h("td", {}, inp, inp._datalist || null));
          }
        } else {
          const inp = scalarInput(spec.item, row, `${name}.${i}`);
          inp.addEventListener("input", () => { rows[i] = inp.read(); });
          tr.append(h("td", {}, inp, inp._datalist || null));
        }
        tr.append(h("td", { class: "narrow" },
          h("button", { class: "btn small", type: "button", title: "Move up", "aria-label": "Move up", disabled: i === 0 ? true : null,
            onclick: () => { [rows[i - 1], rows[i]] = [rows[i], rows[i - 1]]; draw(); } }, "▲"), " ",
          h("button", { class: "btn small danger", type: "button", title: "Remove", "aria-label": "Remove",
            onclick: () => { rows.splice(i, 1); draw(); } }, "✕")));
        tbody.append(tr);
      });
      table.append(tbody);
    };
    draw();
    const add = h("button", { class: "btn small", type: "button", onclick: () => {
      if (fields) {
        const r = {};
        for (const [k, f] of Object.entries(fields)) r[k] = f.default ?? (f.type === "int" || f.type === "float" ? 0 : "");
        rows.push(r);
      } else rows.push(spec.item.default ?? "");
      draw();
    } }, fields ? "Add row" : "Add");
    wrap.append(h("div", { class: "scroll-x" }, table), h("div", { class: "row", style: { marginTop: "6px" } }, add));
    wrap.read = () => rows.map((r) => (typeof r === "object" ? { ...r } : r));
    wrap.set = (v) => { rows = (v || []).map((x) => (typeof x === "object" ? { ...x } : x)); draw(); };
    return wrap;
  }

  /*
   * hortis.settingsForm(el, {spec, order, values, secretsSpec, secretsSet, onSave, saveLabel})
   * onSave({settings, secrets}) -> Promise. Field errors from a 400 ({errors: {name: msg}})
   * are shown next to the fields.
   */
  hortis.settingsForm = function (el, o) {
    el.innerHTML = "";
    const form = h("form", { class: "settings-form", novalidate: true });
    const inputs = {}, secretInputs = {}, errs = {};
    const groups = new Map();
    const addField = (name, spec, value, isSecret) => {
      if (spec.hidden) return;
      const g = spec.group || "";
      if (!groups.has(g)) groups.set(g, []);
      const id = `f-${++listId}`;
      const input = spec.type === "list" ? listEditor(spec, value, name) : scalarInput({ ...spec, secret: isSecret }, value, name);
      input.id = id;
      if (isSecret) {
        input.value = "";
        input.placeholder = o.secretsSet && o.secretsSet[name] ? "set (leave empty to keep)" : "not set";
        secretInputs[name] = input;
      } else inputs[name] = input;
      const err = h("div", { class: "err", hidden: true });
      errs[isSecret ? `secrets.${name}` : name] = err;
      const control = spec.unit && spec.type !== "list" ? h("div", { class: "with-unit" }, input, input._datalist || null, h("span", {}, spec.unit)) : h("div", {}, input, input._datalist || null);
      groups.get(g).push(h("div", { class: "field" },
        h("label", { for: id }, spec.label || pretty(name)), control,
        spec.description ? h("div", { class: "help" }, spec.description) : null, err));
    };
    for (const name of o.order || Object.keys(o.spec || {})) if (o.spec[name]) addField(name, o.spec[name], (o.values || {})[name], false);
    for (const [name, spec] of Object.entries(o.secretsSpec || {})) addField(name, spec, "", true);
    for (const [g, fields] of groups) {
      if (!g) form.append(...fields);
      else form.append(h("fieldset", {}, h("legend", {}, g), ...fields));
    }
    const save = h("button", { class: "btn primary", type: "submit" }, o.saveLabel || "Save settings");
    form.append(h("div", { class: "row end", style: { marginTop: "12px" } }, ...(o.extraButtons || []), save));
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      Object.values(errs).forEach((e) => { e.hidden = true; });
      const settings = {}, secrets = {};
      for (const [k, inp] of Object.entries(inputs)) settings[k] = inp.read();
      for (const [k, inp] of Object.entries(secretInputs)) if (inp.value) secrets[k] = inp.value;
      save.classList.add("busy");
      try {
        await o.onSave({ settings, secrets });
        hortis.toast("Settings saved");
        Object.values(secretInputs).forEach((i) => { i.value = ""; });
      } catch (e) {
        const fieldErrors = (e.data && e.data.errors) || {};
        let shown = false;
        for (const [k, msg] of Object.entries(fieldErrors)) {
          if (errs[k]) { errs[k].textContent = msg; errs[k].hidden = false; shown = true; }
        }
        hortis.toast(shown ? "Some settings are invalid: see the messages under them" : e.message, "error");
      } finally { save.classList.remove("busy"); }
    });
    el.append(form);
    return form;
  };

  // ------------------------------------------------------------------ sensor readouts
  /* Value tiles for an MQTT sensor plugin's status. With several nodes (status.nodes), one block
     per node with its name; opts.extra(node) may return more elements for a node's block. */
  hortis.readouts = function (el, status, opts = {}) {
    const fields = status.fields || {};
    const tiles = (values) => {
      const grid = h("div", { class: "readouts" });
      for (const [key, f] of Object.entries(fields)) {
        if (!(key in values) && key === "level_pct") continue;
        const v = values[key];
        const ok = typeof v === "number";
        grid.append(h("div", { class: "readout" + (ok ? "" : " missing") },
          h("div", { class: "label" }, f.label || key),
          h("div", { class: "value" }, ok ? hortis.fmt.num(v, f.digits) : "–", ok && f.unit ? h("small", {}, f.unit.trim()) : null)));
      }
      return grid;
    };
    const updated = (n) => h("p", { class: "faint", style: { margin: "8px 0 0", fontSize: "13px" } },
      n.latest ? `Updated ${hortis.fmt.ago(n.latest.time)}, ${n.received} messages since start` : "Waiting for the first message");
    el.innerHTML = "";
    const nodes = status.nodes || (status.latest !== undefined ? [{ id: "", name: "", latest: status.latest, received: status.received }] : []);
    if (!nodes.length) {
      el.append(h("p", { class: "muted", style: { margin: 0 } }, status.summary || "Waiting for the first node"));
      return;
    }
    const several = nodes.length > 1;
    const box = h("div", { class: "stack" });
    for (const n of nodes) {
      const block = h("div", { class: "node" });
      if (several || (n.name && n.name !== n.id)) {
        block.append(h("div", { class: "node-head" },
          h("strong", {}, n.name || n.id),
          n.name && n.name !== n.id ? h("span", { class: "faint" }, n.id) : null,
          n.state && n.state !== "receiving" ? h("span", { class: `state ${n.state}` }, n.state) : null));
      }
      block.append(tiles((n.latest && n.latest.values) || {}), updated(n));
      if (opts.extra) block.append(...[].concat(opts.extra(n) || []).filter(Boolean));
      box.append(block);
    }
    el.append(box);
  };

  // ------------------------------------------------------------------ plugin panels
  const panelDefs = {};
  const panelLoads = {};
  hortis.registerPanel = function (name, def) { panelDefs[name] = def; };

  function loadPanelScript(name) {
    if (!panelLoads[name]) {
      panelLoads[name] = new Promise((resolve) => {
        const s = document.createElement("script");
        s.src = `/plugins/${encodeURIComponent(name)}/panel.js`;
        s.onload = () => resolve(panelDefs[name]);
        s.onerror = () => resolve(null);
        document.head.append(s);
      });
    }
    return panelLoads[name];
  }

  /* Mount a plugin's view into el. mode: "panel" (dashboard) or "page". */
  hortis.mountPlugin = async function (info, el, mode) {
    const name = info.name;
    const unsubs = [];
    const ctx = {
      name, mode, info,
      api: (method, path, body) => hortis.api(method, `/plugins/${name}/${path.replace(/^\//, "")}`, body),
      get: (path) => ctx.api("GET", path),
      post: (path, body) => ctx.api("POST", path, body === undefined ? {} : body),
      on: (topic, fn) => { const u = hortis.on(`plugin.${name}.${topic}`, fn); unsubs.push(u); return u; },
      onAny: (topic, fn) => { const u = hortis.on(topic, fn); unsubs.push(u); return u; },
      every: (ms, fn) => { const t = setInterval(fn, ms); unsubs.push(() => clearInterval(t)); return t; },
      unmount: () => { unsubs.splice(0).forEach((u) => u()); if (def && def.unmount) { try { def.unmount(el, ctx); } catch (e) { console.error(e); } } },
      status: info.status || {},
      settings: info.settings || {},
      saveSettings: async (settings) => { const i = await hortis.post(`/api/plugins/${name}`, { settings }); ctx.settings = i.settings; return i; },
      refresh: async () => { const i = await hortis.get(`/api/plugins/${name}`); ctx.info = i; ctx.settings = i.settings; ctx.status = i.status || {}; return i; },
    };
    let def = null;
    if (info.has_panel) def = await loadPanelScript(name);
    ctx.def = def;
    if (def && def.mount) {
      try { def.mount(el, ctx); } catch (e) { console.error(e); el.textContent = `This panel failed to draw: ${e.message}`; }
      return ctx;
    }
    // Generic view: sensor tiles if the status has fields, else nothing (the header shows the summary).
    const draw = (st) => {
      if (st && st.fields) hortis.readouts(el, st);
      else { el.innerHTML = ""; if (st && st.summary) el.append(h("p", { class: "muted", style: { margin: 0 } }, st.summary)); }
    };
    draw(info.status);
    ctx.on("status", draw);
    return ctx;
  };

  // ------------------------------------------------------------------ health banner (every page)
  /* Storage and database warnings from the health monitor. Persistent: they stay until the cause
     is fixed; only notices about something that already happened can be dismissed. */
  hortis.drawHealth = function (health) {
    const box = document.getElementById("health-banner");
    if (!box || !health) return;
    hortis.health = health;
    box.innerHTML = "";
    for (const i of health.issues || []) {
      const row = h("div", { class: `banner ${i.level}` },
        h("div", { class: "banner-text" }, h("strong", {}, i.title), " ", i.message),
        h("div", { class: "row" },
          (i.actions || []).map((a) => h("a", { class: "btn small", href: a.href }, a.label)),
          i.dismissible ? hortis.button("Dismiss", "small", async () => {
            hortis.drawHealth(await hortis.post(`/api/health/${i.id}/dismiss`));
          }) : null));
      box.append(row);
    }
  };

  // ------------------------------------------------------------------ logbook (every page)
  /* The logbook: the Add note dialog and how an entry is drawn. Used by the header button, the
     Data page and capture details. */
  const LOG_CATS = { observation: "Observation", intervention: "Intervention", maintenance: "Maintenance",
    incident: "Incident", system: "System" };
  const PERSON_CATS = ["observation", "intervention", "maintenance", "incident"];
  const CAT_HELP = {
    observation: "Something you noticed: plant health, a reading that looks off",
    intervention: "Something done to the crop: dosing, topping up, harvest, pruning",
    maintenance: "Work on the platform: replacing or calibrating a probe, cleaning",
    incident: "Something went wrong: a failure, a leak, a node offline",
  };
  const store = {
    get(k) { try { return window.localStorage.getItem(k) || ""; } catch (e) { return ""; } },
    set(k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* private mode */ } },
  };
  let subjectsCache = null;
  hortis.logbookSubjects = async function () {
    if (!subjectsCache) {
      subjectsCache = hortis.get("/api/logbook/subjects").then((d) => d.subjects).catch(() => []);
      setTimeout(() => { subjectsCache = null; }, 60000);
    }
    return subjectsCache;
  };
  hortis.logCategory = (c) => LOG_CATS[c] || c;

  const pad = (n) => String(n).padStart(2, "0");
  const toLocalInput = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

  async function sendForm(method, url, form) {
    let res;
    try { res = await fetch(url, { method, body: form }); } catch (e) {
      throw new Error("The HORTIS server can't be reached. Check the network, then try again.");
    }
    const data = (res.headers.get("Content-Type") || "").includes("json") ? await res.json() : null;
    if (!res.ok) throw new Error((data && data.error) || `${res.status} ${res.statusText}`);
    return data;
  }

  /* Open the Add note dialog. opts: {capture_id, subject, entry (edit an existing one)}.
     Resolves with the saved entry, or null when cancelled. */
  hortis.noteDialog = async function (opts = {}) {
    const edit = opts.entry || null;
    let dlg = document.getElementById("note-dialog");
    if (!dlg) { dlg = h("dialog", { id: "note-dialog", class: "note-dialog", "aria-labelledby": "note-title" }); document.body.append(dlg); }
    dlg.innerHTML = "";
    const [subjects, exps] = await Promise.all([hortis.logbookSubjects(),
      hortis.get("/api/experiments").catch(() => ({ experiments: [], active: null }))]);

    const isSystem = edit && edit.source === "system";
    const cats = isSystem ? ["system", ...PERSON_CATS] : PERSON_CATS;
    let category = edit ? edit.category : "observation";
    const catHelp = h("p", { class: "help", style: { margin: "6px 0 0" } }, CAT_HELP[category] || "");
    const catRow = h("div", { class: "cat-pick", role: "radiogroup", "aria-label": "Category" }, cats.map((c) => {
      const id = `note-cat-${c}`;
      const input = h("input", { type: "radio", name: "note-cat", id, value: c, checked: c === category,
        onchange: () => { category = c; catHelp.textContent = CAT_HELP[c] || ""; } });
      return [input, h("label", { for: id, class: `cat-opt cat-${c}` }, LOG_CATS[c])];
    }));

    const text = h("textarea", { id: "note-text", rows: 5, maxlength: 10000, required: true,
      placeholder: "What happened, or what you did. E.g. Topped up tank A with 20 L; EC 1.2 → 1.4." }, edit ? edit.text : "");
    const when = h("input", { type: "datetime-local", id: "note-when", max: toLocalInput(new Date()),
      value: toLocalInput(edit ? new Date(edit.time) : new Date()) });
    // the field has minutes only: left as it was, an entry gets the exact time of saving (new) or
    // keeps its own (edit), so entries written within the same minute stay in order
    const shownTime = when.value;
    const nowBtn = h("button", { type: "button", class: "btn small", onclick: () => { when.value = toLocalInput(new Date()); } }, "Now");

    const listId = "note-subjects";
    const subject = h("input", { id: "note-subject", list: listId, maxlength: 120, value: edit ? edit.subject : (opts.subject || ""),
      placeholder: "Optional: a switch, sensor node, camera…" });
    const datalist = h("datalist", { id: listId }, subjects.map((sj) => h("option", { value: sj.value }, `${sj.label} (${sj.kind})`)));

    const expSel = h("select", { id: "note-exp" },
      h("option", { value: "" }, "No experiment"),
      exps.experiments.map((e) => h("option", { value: e.experiment_id }, e.experiment_id + (e.active ? " (active)" : ""))));
    expSel.value = edit ? (edit.experiment_id || "") : (exps.active || "");

    const author = h("input", { id: "note-author", maxlength: 120, autocomplete: "name",
      value: edit ? edit.author : store.get("hortis.author"), placeholder: "Optional: your name" });

    let captureId = edit ? edit.capture_id : (opts.capture_id || null);
    const captureRow = h("div", { class: "row" });
    const drawCapture = () => {
      captureRow.innerHTML = "";
      if (!captureId) { captureRow.hidden = true; return; }
      captureRow.hidden = false;
      captureRow.append(h("span", {}, "About capture ", h("strong", {}, captureId)),
        h("button", { type: "button", class: "btn small", onclick: () => { captureId = null; drawCapture(); } }, "Unlink"));
    };
    drawCapture();

    // photos: existing ones (edit) can be removed, new ones are added on save
    const removed = new Set();
    const existing = h("div", { class: "photo-picks" }, (edit ? edit.photos : []).map((ph) => {
      const fig = h("figure", {}, h("img", { src: `/api/logbook/photos/${ph.id}`, alt: ph.original_name || "photo" }),
        h("button", { type: "button", class: "btn small", "aria-label": "Remove this photo", onclick: () => {
          if (removed.has(ph.id)) { removed.delete(ph.id); fig.classList.remove("removing"); }
          else { removed.add(ph.id); fig.classList.add("removing"); }
        } }, "Remove"));
      return fig;
    }));
    let files = [];
    const previews = h("div", { class: "photo-picks" });
    const fileInput = h("input", { type: "file", accept: "image/*", multiple: true, id: "note-photos", class: "visually-hidden",
      onchange: () => {
        files = files.concat(Array.from(fileInput.files)).slice(0, 10);
        fileInput.value = "";
        drawPreviews();
      } });
    const drawPreviews = () => {
      previews.innerHTML = "";
      files.forEach((f, i) => {
        const url = URL.createObjectURL(f);
        previews.append(h("figure", {}, h("img", { src: url, alt: f.name, onload: () => URL.revokeObjectURL(url) }),
          h("button", { type: "button", class: "btn small", onclick: () => { files.splice(i, 1); drawPreviews(); } }, "Remove")));
      });
    };
    const addPhotos = h("label", { for: "note-photos", class: "btn small" }, "Add photos");

    const err = h("p", { class: "err", role: "alert", hidden: true });
    const field = (label, forId, ...input) => h("div", { class: "note-field" }, h("label", { for: forId }, label), ...input);

    const save = h("button", { type: "submit", class: "btn primary" }, edit ? "Save changes" : "Add to logbook");
    const form = h("form", { method: "dialog", class: "stack" },
      h("h2", { id: "note-title" }, edit ? "Edit logbook entry" : "Add to the logbook"),
      h("div", {}, catRow, catHelp),
      field("What happened", "note-text", text),
      h("div", { class: "note-grid" },
        field("When", "note-when", h("div", { class: "row", style: { flexWrap: "nowrap" } }, when, nowBtn)),
        field("Experiment", "note-exp", expSel),
        field("About", "note-subject", subject, datalist),
        field("By", "note-author", author)),
      captureRow,
      h("div", { class: "note-field" }, h("span", { class: "label" }, "Photos"), existing, previews, h("div", {}, fileInput, addPhotos)),
      err,
      h("div", { class: "row end" },
        h("button", { type: "button", class: "btn", onclick: () => { dlg.close(); } }, "Cancel"), save));
    dlg.append(form);

    return new Promise((resolve) => {
      let result = null;
      dlg.addEventListener("close", () => resolve(result), { once: true });
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        err.hidden = true;
        if (!text.value.trim()) { err.textContent = "Write what happened or what you did."; err.hidden = false; text.focus(); return; }
        if (!when.value) { err.textContent = "Set when it happened."; err.hidden = false; when.focus(); return; }
        const fields = {
          text: text.value.trim(), category,
          time: when.value !== shownTime ? new Date(when.value).toISOString() : (edit ? edit.time : new Date().toISOString()),
          subject: subject.value.trim(), author: author.value.trim(),
          experiment_id: expSel.value, capture_id: captureId || "",
        };
        save.classList.add("busy");
        try {
          if (fields.author) store.set("hortis.author", fields.author);
          let entry;
          if (edit) {
            entry = await hortis.post(`/api/logbook/${edit.id}`, fields);
            for (const pid of removed) entry = await hortis.api("DELETE", `/api/logbook/${edit.id}/photos/${pid}`);
            if (files.length) {
              const fd = new FormData();
              files.forEach((f) => fd.append("photos", f, f.name));
              entry = await sendForm("POST", `/api/logbook/${edit.id}/photos`, fd);
            }
          } else {
            const fd = new FormData();
            Object.entries(fields).forEach(([k, v]) => fd.append(k, v));
            files.forEach((f) => fd.append("photos", f, f.name));
            entry = await sendForm("POST", "/api/logbook", fd);
          }
          result = entry;
          hortis.toast(edit ? "Entry saved" : "Added to the logbook");
          dlg.close();
        } catch (e) {
          err.textContent = e.message;
          err.hidden = false;
        } finally { save.classList.remove("busy"); }
      });
      dlg.showModal();
      text.focus();
    });
  };

  /* One entry, as an element. opts: {subjects: [..], showExperiment, inCapture, onChange} */
  hortis.logEntry = function (e, opts = {}) {
    const subjects = opts.subjects || [];
    const sj = subjects.find((x) => x.value === e.subject);
    const meta = [
      e.author ? `by ${e.author}` : null,
      e.subject ? `about ${sj ? sj.label : e.subject}` : null,
      e.capture_id && !opts.inCapture ? `capture ${e.capture_id}` : null,
      opts.showExperiment ? (e.experiment_id || "no experiment") : null,
    ].filter(Boolean).join(", ");
    const written = Math.abs(Date.parse(e.created_at) - Date.parse(e.time)) > 5 * 60 * 1000
      ? `written ${hortis.fmt.dateTime(e.created_at)}` : null;
    const history = e.history && e.history.length ? h("details", { class: "history" },
      h("summary", {}, `Edited ${e.history.length === 1 ? "once" : `${e.history.length} times`}, last ${hortis.fmt.dateTime(e.updated_at)}`),
      h("ol", {}, e.history.slice().reverse().map((v) => h("li", {},
        h("span", { class: "faint" }, `until ${hortis.fmt.dateTime(v.until)}: `),
        `${hortis.logCategory(v.category)}, ${hortis.fmt.dateTime(v.time)}${v.subject ? `, about ${v.subject}` : ""}${v.author ? `, by ${v.author}` : ""}. `,
        h("span", { class: "old-text" }, v.text))))) : null;
    const actions = h("div", { class: "row entry-actions" },
      e.deleted_at
        ? hortis.button("Restore", "small", async () => { await hortis.post(`/api/logbook/${e.id}/restore`); opts.onChange && opts.onChange(); }, "Entry restored")
        : [h("button", { type: "button", class: "btn small", onclick: async () => {
              const saved = await hortis.noteDialog({ entry: e });
              if (saved && opts.onChange) opts.onChange();
            } }, "Edit"),
           hortis.button("Delete", "small danger", async () => {
             if (!confirm("Delete this entry? It is hidden, not erased: Show deleted brings it back.")) return;
             await hortis.api("DELETE", `/api/logbook/${e.id}`);
             opts.onChange && opts.onChange();
           })]);
    return h("article", { class: `entry cat-${e.category}${e.deleted_at ? " deleted" : ""}` },
      h("div", { class: "entry-head" },
        h("span", { class: `cat cat-${e.category}` }, hortis.logCategory(e.category)),
        h("time", { datetime: e.time }, hortis.fmt.dateTime(e.time)),
        meta ? h("span", { class: "faint" }, meta) : null,
        e.deleted_at ? h("span", { class: "state failed" }, "deleted") : null),
      h("p", { class: "entry-text" }, e.text),
      e.photos && e.photos.length ? h("div", { class: "thumbs small" }, e.photos.map((ph) => h("figure", {},
        h("a", { href: `/api/logbook/photos/${ph.id}`, target: "_blank" },
          h("img", { src: `/api/logbook/photos/${ph.id}`, alt: ph.original_name || "photo", loading: "lazy" }))))) : null,
      h("div", { class: "entry-foot" }, written ? h("span", { class: "faint" }, written) : null, history, actions));
  };

  // ------------------------------------------------------------------ header (every page)
  async function header() {
    const mqttChip = document.getElementById("chip-mqtt");
    const expChip = document.getElementById("chip-exp");
    const sockChip = document.getElementById("chip-socket");
    const drawMqtt = (m) => {
      if (!mqttChip || !m) return;
      const cls = { connected: "ok", connecting: "warn", error: "bad" }[m.state] || "";
      mqttChip.innerHTML = "";
      mqttChip.append(h("span", { class: `dot ${cls}` }), m.state === "disabled" ? "MQTT off" : `MQTT ${m.state}`);
      mqttChip.title = m.broker ? `${m.broker}${m.error ? ": " + m.error : ""}` : "Set the broker in Settings, System";
    };
    const drawExp = (e) => {
      if (!expChip) return;
      expChip.innerHTML = "";
      expChip.append(h("span", { class: `dot ${e ? "ok" : "warn"}` }), e ? e.experiment_id : "No experiment");
      expChip.title = e ? (e.name || e.experiment_id) : "Records are stored without an experiment. Start one on the Data page.";
    };
    const noteBtn = document.getElementById("note-btn");
    if (noteBtn) noteBtn.addEventListener("click", () => hortis.noteDialog().catch((e) => hortis.toast(e.message, "error")));
    hortis.on("mqtt", drawMqtt);
    hortis.on("health", hortis.drawHealth);
    hortis.on("experiment", (d) => drawExp(d.active));
    hortis.on("_socket", (up) => {
      if (!sockChip) return;
      sockChip.hidden = up;
    });
    try {
      const st = await hortis.get("/api/state");
      hortis.state = st;
      drawMqtt(st.mqtt);
      drawExp(st.experiment);
      hortis.drawHealth(st.health);
      dispatch({ topic: "_state", data: st });
    } catch (e) { hortis.toast(e.message, "error"); }
  }
  document.addEventListener("DOMContentLoaded", header);
})();
