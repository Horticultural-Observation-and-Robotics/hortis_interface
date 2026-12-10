/* Kasa panel: the configured plugs, and a Discover button that finds plugs on the network and
   adds them to the settings in one click. Switching and schedules live on the Switches page. */
hortis.registerPanel("kasa", {
  mount(el, ctx) {
    const { h } = hortis;
    const found = h("div");
    const draw = () => {
      el.innerHTML = "";
      const plugs = ctx.settings.plugs || [];
      el.append(plugs.length
        ? h("table", { class: "table" }, h("tbody", {}, plugs.map((p) => h("tr", {},
            h("td", {}, h("strong", {}, p.name || p.key), h("div", { class: "faint" }, `kasa.${p.key}, ${p.kind}`)),
            h("td", { class: "narrow" }, p.host)))))
        : h("p", { class: "muted" }, "No plugs yet. Press Discover to find the plugs on your network."),
        h("div", { class: "row", style: { marginTop: "10px" } },
          hortis.button("Discover plugs", "", discover), h("a", { class: "btn", href: "/switches" }, "Switches and schedules")),
        found);
    };
    const discover = async () => {
      found.innerHTML = "";
      found.append(h("p", { class: "muted" }, "Looking for plugs (about 5 s)…"));
      const { plugs } = await ctx.get("discover");
      found.innerHTML = "";
      if (!plugs.length) { found.append(h("p", { class: "muted" }, "No plugs answered. Check they're on the same network as this computer.")); return; }
      found.append(h("table", { class: "table", style: { marginTop: "10px" } }, h("tbody", {}, plugs.map((p) => h("tr", {},
        h("td", {}, h("strong", {}, p.alias || "(unnamed)"), h("div", { class: "faint" }, `${p.host}${p.model ? ", " + p.model : ""}`)),
        h("td", { class: "narrow" }, p.configured ? h("span", { class: "muted" }, "added") : hortis.button("Add", "small", async () => {
          const key = (p.alias || p.host).toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^(\d)/, "p$1") || "plug";
          const plugs = [...(ctx.settings.plugs || []), { key, name: p.alias || p.host, host: p.host, kind: "other" }];
          await ctx.saveSettings({ plugs });
          hortis.toast(`Added ${p.alias || p.host} as kasa.${key}. Set its kind in Settings.`);
        })))))));
    };
    draw();
    ctx.on("settings", (s) => { ctx.settings = s; draw(); discover().catch(() => {}); });
  },
});
