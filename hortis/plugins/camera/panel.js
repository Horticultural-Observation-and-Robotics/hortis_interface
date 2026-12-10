/* Camera panel: live view and health of each campi server. The live view loads straight from
   campi, so viewers don't load the HORTIS server. On the dashboard only the first camera is live;
   press another camera's name to switch. */
hortis.registerPanel("camera", {
  mount(el, ctx) {
    const { h, fmt } = hortis;
    let cams = ctx.status.cameras || [];
    let selected = cams.length ? cams[0].key : null;
    const view = h("div");
    const tabs = h("div", { class: "row", style: { marginBottom: "8px" } });
    const info = h("p", { class: "muted", style: { fontSize: "13px", marginTop: "6px" } });
    el.append(tabs, view, info);
    const drawTabs = () => {
      tabs.innerHTML = "";
      if (cams.length > 1) cams.forEach((c) => tabs.append(h("button", { type: "button", class: "btn small" + (c.key === selected ? " primary" : ""),
        onclick: () => { selected = c.key; drawTabs(); drawView(); } }, c.name)));
    };
    const drawView = () => {
      view.innerHTML = "";
      const c = cams.find((x) => x.key === selected);
      if (!c) { view.append(h("p", { class: "muted" }, "No cameras configured. Add your campi server in Settings, Plugins, Cameras.")); return; }
      const img = h("img", { class: "live", src: c.live_url, alt: `Live view of ${c.name}` });
      img.addEventListener("error", () => { view.innerHTML = ""; view.append(h("div", { class: "live empty" }, `Live view unavailable: ${c.url} isn't answering.`)); });
      view.append(img);
      drawInfo();
    };
    const drawInfo = () => {
      const c = cams.find((x) => x.key === selected);
      const hl = c && c.health;
      info.innerHTML = "";
      if (!c) return;
      info.append(h("a", { href: c.url, target: "_blank", rel: "noopener" }, c.url), hl ? (hl.ok
        ? `, ${hl.camera && hl.camera.type ? hl.camera.type + " camera, " : ""}streams ${(hl.streams || []).join(", ") || "?"}, checked ${fmt.ago(hl.checked)}`
        : `, ${hl.error}`) : ", checking…");
    };
    drawTabs();
    drawView();
    ctx.on("status", (st) => { cams = st.cameras || []; if (!cams.find((c) => c.key === selected)) { selected = cams.length ? cams[0].key : null; drawTabs(); drawView(); } else drawInfo(); });
  },
  unmount(el) { el.querySelectorAll("img.live").forEach((img) => { img.src = ""; }); },
});
