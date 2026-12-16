/* Settings page: plugins, system (MQTT broker, Wi-Fi, reboot) and the server log. */
(function () {
  "use strict";
  const { h, fmt } = hortis;
  const CATEGORY = { grow: "Grow systems", sensing: "Sensing", motion: "Motion", imaging: "Imaging", data: "Data", other: "Other" };

  // ------------------------------------------------------------------ tabs
  function showTab() {
    const tab = (location.hash || "#plugins").slice(1);
    document.querySelectorAll("[data-tab]").forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
    document.querySelectorAll("[data-tab-body]").forEach((s) => { s.hidden = s.dataset.tabBody !== tab; });
    if (tab === "plugins") drawPlugins();
    if (tab === "system") drawSystem();
    if (tab === "log") startLog();
  }

  // ------------------------------------------------------------------ plugins
  const openForms = new Set();
  const openLogs = new Set();          // plugins whose install output was followed on this page

  async function drawPlugins() {
    const el = document.getElementById("tab-plugins");
    const { plugins } = await hortis.get("/api/plugins");
    el.innerHTML = "";
    el.append(h("div", { class: "row", style: { marginBottom: "16px" } },
      h("p", { class: "muted", style: { margin: 0 } }, "Enabled plugins run, get a dashboard panel and start again after a reboot. New plugins start disabled."),
      h("span", { style: { marginLeft: "auto" } }),
      hortis.button("Look for new plugins", "", async () => {
        const r = await hortis.post("/api/plugins/rescan");
        hortis.toast(r.new.length ? `Found ${r.new.join(", ")}` : "No new plugins found");
        drawPlugins();
      })));
    const list = h("div", { class: "plugin-list" });
    el.append(list);
    for (let i = 0; i < plugins.length; i++) list.append(await pluginCard(plugins[i], i, plugins.length));
  }

  async function pluginCard(p, index, count) {
    const info = p.load_error ? p : await hortis.get(`/api/plugins/${p.name}`);
    const body = h("div", { class: "body stack" });
    const toggle = p.load_error ? null : hortis.toggle(p.enabled, async (on) => {
      await hortis.post(`/api/plugins/${p.name}/${on ? "enable" : "disable"}`);
      hortis.toast(`${info.title} ${on ? "enabled" : "disabled"}`);
      drawPlugins();
    }, `Enable ${info.title}`);
    const move = (delta) => h("button", { class: "btn small", type: "button", disabled: (delta < 0 ? index === 0 : index === count - 1) || null,
      "aria-label": delta < 0 ? "Move up" : "Move down", title: "Order on the dashboard",
      onclick: (ev) => hortis.action(ev.target, async () => { await hortis.post(`/api/plugins/${p.name}/move`, { position: index + delta }); drawPlugins(); }) }, delta < 0 ? "▲" : "▼");
    const card = h("section", { class: "panel", "data-category": info.category || "other" },
      h("header", {}, h("h2", {}, info.title), h("span", { class: `state ${info.state}` }, info.state),
        h("span", { class: "summary" }, `${CATEGORY[info.category] || ""}${info.version ? ", v" + info.version : ""}, ${info.source}`),
        move(-1), move(1), toggle),
      body);

    if (info.description) body.append(h("p", {}, info.description));
    if (info.load_error) {
      body.append(h("div", { class: "notes error" }, `This plugin failed to load: ${info.load_error}. Fix it, then press Look for new plugins.`));
      return card;
    }
    if (info.error) body.append(h("div", { class: "notes error" }, info.error, " ",
      hortis.button("Restart", "small", async () => { await hortis.post(`/api/plugins/${p.name}/restart`); drawPlugins(); })));
    for (const w of info.settings_warnings || []) body.append(h("div", { class: "notes" }, w));

    if ((info.requirements || []).length) {
      body.append(h("div", { class: "req" }, h("strong", {}, "Needs: "),
        h("ul", { style: { margin: "4px 0 0", paddingLeft: "18px" } }, info.requirements.map((r) => h("li", {},
          h("span", { class: r.ok ? "ok" : r.required ? "missing" : "optional" }, r.ok ? "✓ " : r.required ? "✗ " : "○ "), r.name, r.description ? `, ${r.description}` : "",
          h("span", { class: "faint" }, ` (${r.detail}${r.required ? "" : ", optional"})`),
          !r.ok && r.hint && !(info.install && info.install.available) ? h("div", { class: "muted" }, "Install with: ", h("code", {}, r.hint)) : null)))));
    }

    if (info.install && info.install.available) body.append(installSection(info));

    const hasSettings = Object.keys(info.settings_spec || {}).length || Object.keys(info.secrets_spec || {}).length;
    if (hasSettings) {
      const det = h("details", {}, h("summary", {}, h("strong", {}, "Settings")));
      det.open = openForms.has(p.name);
      det.addEventListener("toggle", () => { if (det.open) openForms.add(p.name); else openForms.delete(p.name); });
      const formBox = h("div", { style: { marginTop: "8px" } });
      det.append(formBox);
      hortis.settingsForm(formBox, {
        spec: info.settings_spec, order: info.settings_order, values: info.settings,
        secretsSpec: info.secrets_spec, secretsSet: info.secrets_set,
        saveLabel: info.state === "running" ? "Save and apply" : "Save settings",
        onSave: async (data) => { await hortis.post(`/api/plugins/${p.name}`, data); },
      });
      body.append(det);
    }
    if (info.docs) body.append(h("p", {}, h("a", { href: info.docs, target: "_blank", rel: "noopener" }, "Documentation")));
    return card;
  }

  // ------------------------------------------------------------------ install scripts
  /* Buttons for the plugin's install actions, the output of the last run, and live output while
     a run is going (polled every second). */
  function installSection(info) {
    const inst = info.install;
    const name = info.name;
    const box = h("div", { class: "stack install" });
    const out = h("pre", { class: "install-log", hidden: true, "aria-live": "polite" });
    const line = h("p", { class: "muted", style: { margin: 0, fontSize: "13px" } });
    const buttons = h("div", { class: "row" });
    let poll = null, after = 0;

    const drawLine = (job) => {
      line.innerHTML = "";
      if (!job) return;
      const when = job.finished ? fmt.dateTime(job.finished) : fmt.dateTime(job.started);
      if (job.state === "running") line.append(h("span", { class: "state waiting" }, "running"), ` ${job.action}, started ${when}`);
      else line.append(...[h("span", { class: `state ${job.state === "succeeded" ? "ok" : "failed"}` }, job.state),
        ` ${job.action}, ${when}${job.exit_code !== null && job.exit_code !== 0 ? `, exit code ${job.exit_code}` : ""}`,
        out.hidden ? h("button", { class: "btn small", type: "button", style: { marginLeft: "8px" },
          onclick: (ev) => { out.hidden = false; openLogs.add(name); ev.target.remove(); out.scrollTop = out.scrollHeight; } }, "Show output") : null]
        .filter(Boolean));
    };
    const append = (lines) => {
      if (!lines.length) return;
      const stick = out.scrollTop + out.clientHeight >= out.scrollHeight - 20;
      out.textContent += (out.textContent ? "\n" : "") + lines.join("\n");
      if (stick) out.scrollTop = out.scrollHeight;
    };
    const follow = () => {
      clearInterval(poll);
      openLogs.add(name);
      out.hidden = false;
      poll = setInterval(async () => {
        if (!document.body.contains(box)) { clearInterval(poll); return; }
        let st;
        try { st = await hortis.get(`/api/plugins/${name}/install?after=${after}`); } catch (e) { return; }
        const job = st.job;
        if (!job) return;
        append(job.log);
        after = job.line_count;
        drawLine(job);
        if (job.state !== "running") {
          clearInterval(poll);
          hortis.toast(`${info.title}: ${job.action} ${job.state}`, job.state === "succeeded" ? "" : "error");
          setTimeout(drawPlugins, 600);           // requirements, restart note, buttons
        }
      }, 1000);
    };

    const cap = inst.capability || {};
    const busyOther = inst.busy && inst.busy !== name;
    for (const a of inst.actions) {
      const blockedUninstall = a.uninstall && info.enabled;
      const b = h("button", {
        class: "btn small" + (a.uninstall ? " danger" : ""), type: "button",
        disabled: !cap.allowed || busyOther || inst.busy === name || blockedUninstall || null,
        title: blockedUninstall ? "Disable the plugin first" : busyOther ? `Waiting for the ${inst.busy} install to finish` : a.command,
      }, a.label);
      b.addEventListener("click", () => {
        if (!confirm(`${a.label}: ${info.title}\n\nThis runs:\n  ${a.command}\n\nOutput appears below. Continue?`)) return;
        hortis.action(b, async () => {
          out.textContent = "";
          after = 0;
          await hortis.post(`/api/plugins/${name}/install`, { action: a.label });
          buttons.querySelectorAll("button").forEach((x) => { x.disabled = true; });
          follow();
        });
      });
      buttons.append(b);
    }
    box.append(h("div", { class: "row" }, h("strong", {}, "Dependencies:"), buttons));
    if (!cap.allowed) {
      box.append(h("div", { class: "notes" }, `These buttons are off: ${cap.reason}. Run on the Pi instead: `,
        h("code", {}, inst.actions.length ? inst.actions[0].command : "")));
    } else if (inst.needs_root) {
      box.append(h("p", { class: "faint", style: { margin: 0, fontSize: "13px" } }, "This script runs as root (sudo)."));
    }
    if (inst.restart_needed) {
      box.append(h("div", { class: "notes" }, "Updated code is used after HORTIS restarts. ",
        inst.restart_possible ? hortis.button("Restart HORTIS", "small", restartServer)
          : "Stop the server and start it again."));
    }
    box.append(line, out);
    const job = inst.job;
    if (job) {
      out.textContent = (job.log || []).join("\n");
      after = job.line_count;
      if (openLogs.has(name)) { out.hidden = false; requestAnimationFrame(() => { out.scrollTop = out.scrollHeight; }); }
      drawLine(job);
      if (job.state === "running") follow();
    }
    return box;
  }

  async function restartServer() {
    if (!confirm("Restart HORTIS? Plugins stop for a few seconds (the motors are stopped first).")) return;
    await hortis.post("/api/system/restart");
    hortis.toast("Restarting…");
    const t0 = Date.now();
    await new Promise((r) => setTimeout(r, 3000));
    while (Date.now() - t0 < 60000) {
      try { await hortis.get("/api/state"); location.reload(); return; } catch (e) { await new Promise((r) => setTimeout(r, 1500)); }
    }
    hortis.toast("HORTIS hasn't come back after a minute: check journalctl -u hortis", "error");
  }

  // ------------------------------------------------------------------ system
  async function drawSystem() {
    const el = document.getElementById("tab-system");
    const sys = await hortis.get("/api/system");
    el.innerHTML = "";
    const formBox = h("div");
    const info = sys.info || {};
    el.append(h("div", { class: "split" },
      h("section", { class: "panel" }, h("header", {}, h("h2", {}, "System settings")), h("div", { class: "body" }, formBox)),
      h("div", { class: "stack" },
        h("section", { class: "panel" }, h("header", {}, h("h2", {}, "This computer")), h("div", { class: "body" },
          h("dl", { class: "kv" },
            h("dt", {}, "Host"), h("dd", {}, info.hostname || ""),
            h("dt", {}, "HORTIS"), h("dd", {}, sys.version),
            h("dt", {}, "Python"), h("dd", {}, info.python || ""),
            info.uptime_s ? [h("dt", {}, "Up"), h("dd", {}, fmt.minutes(Math.round(info.uptime_s / 60)))] : null,
            info.cpu_temp_c ? [h("dt", {}, "CPU"), h("dd", {}, `${fmt.num(info.cpu_temp_c, 0)} °C`)] : null,
            info.disk_free_gb !== undefined ? [h("dt", {}, "Free space"), h("dd", {}, `${info.disk_free_gb} GB (data folder)`)] : null,
            h("dt", {}, "Config"), h("dd", {}, h("code", {}, sys.config_dir)),
            h("dt", {}, "Data"), h("dd", {}, h("code", {}, sys.data_dir))),
          h("div", { class: "row", style: { marginTop: "12px" } },
            sys.can_restart ? hortis.button("Restart HORTIS", "", restartServer) : null,
            hortis.button("Reboot", "danger", async () => {
              if (!confirm("Reboot this computer? Every plugin stops until it's back (about a minute).")) return;
              await hortis.post("/api/system/reboot");
              hortis.toast("Rebooting");
            })))),
        storagePanel(),
        backupsPanel(),
        wifiPanel())));
    hortis.settingsForm(formBox, {
      spec: sys.settings_spec, order: sys.settings_order, values: sys.settings, secretsSpec: sys.secrets_spec, secretsSet: sys.secrets_set,
      onSave: async (data) => { await hortis.post("/api/system", data); },
    });
  }

  /* What uses the data drive, from the health monitor (refreshed every minute). */
  function storagePanel() {
    const body = h("div", { class: "body stack" });
    const draw = (health) => {
      const s = (health || {}).storage || {};
      body.innerHTML = "";
      if (!s.total_bytes) { body.append(h("p", { class: "muted" }, "Checking…")); return; }
      const pct = (b) => `${Math.max(0, (100 * b) / s.total_bytes).toFixed(2)}%`;
      const other = Math.max(0, s.used_bytes - s.images_local_bytes - s.db_bytes - s.backups_bytes);
      body.append(
        h("p", { style: { margin: 0 } }, h("strong", {}, `${fmt.bytes(s.free_bytes)} free`), ` of ${fmt.bytes(s.total_bytes)}`,
          s.days_left !== null && s.days_left !== undefined
            ? (s.days_left > 730 ? `, more than two years at the last week's image rate`
              : `, about ${Math.round(s.days_left)} days at the last week's image rate (${fmt.bytes(s.image_bytes_per_day)} a day)`) : ""),
        h("div", { class: "meter", "aria-hidden": "true" },
          h("span", { class: "m-images", style: { width: pct(s.images_local_bytes) } }),
          h("span", { class: "m-db", style: { width: pct(s.db_bytes) } }),
          h("span", { class: "m-backups", style: { width: pct(s.backups_bytes) } }),
          h("span", { class: "m-other", style: { width: pct(other) } })),
        h("div", { class: "legend" },
          h("span", {}, h("i", { style: { background: "var(--light)" } }), `Images ${fmt.bytes(s.images_local_bytes)}`),
          h("span", {}, h("i", { style: { background: "var(--water)" } }), `Database ${fmt.bytes(s.db_bytes)}`),
          h("span", {}, h("i", { style: { background: "var(--ink-3)" } }), `Backups ${fmt.bytes(s.backups_bytes)}`),
          h("span", {}, h("i", { style: { background: "var(--line)" } }), `Everything else ${fmt.bytes(other)}`)),
        h("p", { class: "muted", style: { margin: 0, fontSize: "13px" } },
          `Warnings appear below ${s.warn_gb} GB free (red below ${s.critical_gb} GB); recording never stops. Free space by archiving uploaded images (Data page) or deleting old backups below.`));
    };
    draw(hortis.health);
    hortis.get("/api/health").then(draw).catch(() => {});
    hortis.on("health", draw);
    return h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Storage")), body);
  }

  function backupsPanel() {
    const body = h("div", { class: "body stack" });
    const draw = async () => {
      const { backups, status } = await hortis.get("/api/backups");
      body.innerHTML = "";
      body.append(h("p", { style: { margin: 0 } },
        status.enabled ? `Every day at ${status.time}, keeping the last ${status.keep}. ` : "Daily backups are off. ",
        h("span", { class: "muted" }, "Folder: "), h("code", {}, status.folder)));
      if (status.last_error) body.append(h("div", { class: "notes error" }, `The last backup failed: ${status.last_error}`));
      if (backups.length) {
        body.append(h("div", { class: "scroll-x" }, h("table", { class: "table" }, h("tbody", {}, backups.map((b) => h("tr", {},
          h("td", {}, b.name, b.kind !== "daily" ? h("span", { class: "faint" }, ` (${b.kind})`) : null),
          h("td", { class: "narrow num" }, fmt.bytes(b.size_bytes)),
          h("td", { class: "narrow" }, fmt.dateTime(b.created)),
          h("td", { class: "narrow" }, h("div", { class: "row" },
            h("a", { class: "btn small", href: `/api/backups/${encodeURIComponent(b.name)}` }, "Download"),
            hortis.button("Delete", "small danger", async () => {
              if (!confirm(`Delete the backup ${b.name}?`)) return;
              await hortis.api("DELETE", `/api/backups/${encodeURIComponent(b.name)}`);
              draw();
            })))))))));
      } else {
        body.append(h("p", { class: "muted" }, "No backups yet."));
      }
      body.append(h("div", { class: "row" },
        hortis.button("Back up now", "", async () => { const r = await hortis.post("/api/backups"); hortis.toast(`Backed up: ${r.name} (${fmt.bytes(r.size_bytes)})`); draw(); }),
        h("span", { class: "muted", style: { fontSize: "13px" } }, "Schedule, number kept and folder: System settings, Database backups. To restore one, see the docs: Storage and backups → Restoring a backup.")));
    };
    draw().catch((e) => body.append(h("p", { class: "muted" }, e.message)));
    return h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Database backups")), body);
  }

  function wifiPanel() {
    const body = h("div", { class: "body stack" });
    const list = h("div");
    const draw = async (scan) => {
      const w = await hortis.get(`/api/system/wifi${scan ? "?scan=1" : ""}`);
      list.innerHTML = "";
      if (!w.available) { list.append(h("p", { class: "muted" }, "Wi-Fi is managed outside HORTIS on this computer (NetworkManager's nmcli isn't installed).")); return; }
      list.append(h("p", {}, w.current ? `Connected to ${w.current}` : "Not connected to Wi-Fi"));
      if (w.networks.length) {
        list.append(h("table", { class: "table" }, h("tbody", {}, w.networks.map((n) => h("tr", {},
          h("td", {}, n.ssid, n.active ? h("span", { class: "state running", style: { marginLeft: "6px" } }, "connected") : null),
          h("td", { class: "num narrow" }, `${n.signal}%`),
          h("td", { class: "narrow" }, n.active ? null : h("button", { class: "btn small", type: "button", onclick: () => join(n) }, "Join")))))));
      }
    };
    const join = (n) => {
      const pw = n.secure ? prompt(`Password for ${n.ssid}`) : "";
      if (pw === null) return;
      hortis.action(null, async () => {
        hortis.toast(`Joining ${n.ssid}. If this page stops responding, open it at the computer's new address.`);
        await hortis.post("/api/system/wifi", { ssid: n.ssid, password: pw });
        hortis.toast(`Connected to ${n.ssid}`);
        draw(false);
      });
    };
    body.append(list, h("div", { class: "row" }, hortis.button("Scan for networks", "", () => draw(true))));
    draw(false).catch(() => list.append(h("p", { class: "muted" }, "Wi-Fi status unavailable.")));
    return h("section", { class: "panel" }, h("header", {}, h("h2", {}, "Wi-Fi")), body);
  }

  // ------------------------------------------------------------------ log
  let logTimer = null, logAfter = 0;
  function startLog() {
    const el = document.getElementById("tab-log");
    if (logTimer) return;
    el.innerHTML = "";
    const level = h("select", { style: { width: "auto" }, "aria-label": "Minimum level" },
      ["INFO", "WARNING", "ERROR"].map((l) => h("option", { value: l }, l === "INFO" ? "Everything" : l === "WARNING" ? "Warnings and errors" : "Errors only")));
    const box = h("div", { class: "log", role: "log" });
    level.addEventListener("change", () => { logAfter = 0; box.innerHTML = ""; poll(); });
    el.append(h("div", { class: "row", style: { marginBottom: "8px" } }, level,
      h("span", { class: "muted" }, "The last 1000 lines since the server started. The full log: journalctl -u hortis")), box);
    const poll = async () => {
      if (location.hash !== "#log") { clearInterval(logTimer); logTimer = null; return; }
      const { lines } = await hortis.get(`/api/logs?after=${logAfter}&level=${level.value}`).catch(() => ({ lines: [] }));
      const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 20;
      for (const l of lines) {
        logAfter = l.seq;
        box.append(h("div", { class: l.level }, h("span", { class: "num" }, new Date(l.time * 1000).toLocaleTimeString()),
          h("span", {}, l.level.toLowerCase()), h("span", { class: "muted" }, l.logger), h("span", {}, l.message)));
      }
      if (stick) box.scrollTop = box.scrollHeight;
    };
    poll();
    logTimer = setInterval(poll, 3000);
  }

  document.addEventListener("DOMContentLoaded", () => {
    window.addEventListener("hashchange", showTab);
    showTab();
  });
})();
