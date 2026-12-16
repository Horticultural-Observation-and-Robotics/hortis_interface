/* Nutrino panel: each tank's readings, plus pH / EC probe calibration of one node at a time. */
hortis.registerPanel("nutrino", {
  mount(el, ctx) {
    const { h, fmt } = hortis;
    const tiles = h("div");
    const log = h("div", { class: "stack", style: { fontSize: "13px" } });

    // Messages per node, newest last.
    const messages = {};
    for (const n of ctx.status.nodes || []) messages[n.id] = (n.messages || []).slice();

    // Which node the calibration buttons talk to (a choice appears with two or more nodes).
    let nodes = ctx.status.nodes || [];
    let selected = nodes.length ? nodes[0].id : "";
    const picker = h("select", { "aria-label": "Node to calibrate", onchange: () => { selected = picker.value; drawLog(); } });
    const pickerRow = h("label", { class: "row", style: { gap: "8px", alignItems: "center" } }, "Node", picker);
    const drawPicker = () => {
      if (!nodes.some((n) => n.id === selected)) selected = nodes.length ? nodes[0].id : "";
      const key = nodes.map((n) => `${n.id}:${n.name}`).join("|");
      if (picker.dataset.key !== key) {
        picker.dataset.key = key;
        picker.innerHTML = "";
        nodes.forEach((n) => picker.append(h("option", { value: n.id }, n.name && n.name !== n.id ? `${n.name} (${n.id})` : n.id)));
      }
      picker.value = selected;
      pickerRow.hidden = nodes.length < 2;
    };

    const drawLog = () => {
      log.innerHTML = "";
      (messages[selected] || []).slice(-5).forEach((m) => log.append(h("div", {}, h("span", { class: "faint" }, fmt.time(m.time) + " "), m.text)));
      if (!log.childElementCount) log.append(h("p", { class: "faint" }, "Messages from the node appear here during calibration."));
    };

    const send = (cmd) => {
      if (!selected) throw new Error("no nutrino node has published yet");
      return ctx.post("command", { command: cmd, node: selected });
    };
    const calib = h("details", {}, h("summary", {}, "Calibrate probes"),
      h("div", { class: "stack", style: { paddingTop: "8px" } },
        h("p", { class: "muted" }, "Rinse the probe and put it, with the temperature probe, in a buffer: pH 7 or 4, or EC 1.413 or 12.88 mS/cm. Start, then wait for “saved” (about 10 s). Repeat with the second buffer."),
        pickerRow,
        h("div", { class: "row" },
          hortis.button("Calibrate pH", "", () => send("calph"), "Calibration started"),
          hortis.button("Calibrate EC", "", () => send("calec"), "Calibration started"),
          hortis.button("Cancel", "danger", () => send("cancel"), "Cancel sent")),
        log));
    el.append(tiles, calib);

    const draw = (st) => {
      if (!st || !st.fields) return;
      nodes = st.nodes || [];
      hortis.readouts(tiles, st);
      drawPicker();
    };
    draw(ctx.status);
    drawLog();
    ctx.on("status", draw);
    ctx.on("message", (m) => {
      messages[m.node] = [...(messages[m.node] || []), m].slice(-20);
      if (m.node === selected) drawLog();
    });
  },
});
