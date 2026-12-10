/* Nutrino panel: tank readings, plus pH / EC probe calibration over MQTT. */
hortis.registerPanel("nutrino", {
  mount(el, ctx) {
    const { h, fmt } = hortis;
    const tiles = h("div");
    const log = h("div", { class: "stack", style: { fontSize: "13px" } });
    const drawLog = (messages) => {
      log.innerHTML = "";
      (messages || []).slice(-5).forEach((m) => log.append(h("div", {}, h("span", { class: "faint" }, fmt.time(m.time) + " "), m.text)));
      if (!log.childElementCount) log.append(h("p", { class: "faint" }, "Messages from the node appear here during calibration."));
    };
    let messages = (ctx.status.messages || []).slice();
    const send = (cmd) => ctx.post("command", { command: cmd });
    const calib = h("details", {}, h("summary", {}, "Calibrate probes"),
      h("div", { class: "stack", style: { paddingTop: "8px" } },
        h("p", { class: "muted" }, "Rinse the probe and put it, with the temperature probe, in a buffer: pH 7 or 4, or EC 1.413 or 12.88 mS/cm. Start, then wait for “saved” (about 10 s). Repeat with the second buffer."),
        h("div", { class: "row" },
          hortis.button("Calibrate pH", "", () => send("calph"), "Calibration started"),
          hortis.button("Calibrate EC", "", () => send("calec"), "Calibration started"),
          hortis.button("Cancel", "danger", () => send("cancel"), "Cancel sent")),
        log));
    el.append(tiles, calib);
    const draw = (st) => { if (st && st.fields) hortis.readouts(tiles, st); };
    draw(ctx.status);
    drawLog(messages);
    ctx.on("status", draw);
    ctx.on("message", (m) => { messages = [...messages, m].slice(-20); drawLog(messages); });
  },
});
