# Writing HORTIS plugins

A plugin connects one piece of hardware or one integration to the platform. It declares its
settings, starts its work in threads, and uses the platform's services through `self.ctx`:
switches, capture events, readings, MQTT, live updates. Everything it registers is removed
automatically when it stops.

**Contents:** [A complete example](#a-complete-example) · [Load and enable](#load-and-enable) ·
[PluginDefinition](#plugindefinition) · [Plugin methods](#plugin-methods) ·
[The context](#the-context-selfctx) · [Settings](#settings) · [Switches](#switches) ·
[Capture providers](#capture-providers) · [MQTT sensor nodes](#mqtt-sensor-nodes) ·
[Endpoints](#endpoints) · [Panels and pages](#panels-and-pages) ·
[Requirements](#requirements) · [Install scripts](#install-scripts) ·
[Sharing with pip](#sharing-with-pip) · [Rules](#rules)

The authoritative reference is the docstrings in [`hortis/plugin_api.py`](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/blob/main/hortis/plugin_api.py).
The built-in plugins in `hortis/plugins/` are worked examples (see the table in
[ARCHITECTURE.md](ARCHITECTURE.md#plugins)).

## A complete example

A relay board on a serial port that switches a dehumidifier, plus a humidity reading it
reports. `custom_plugins/relay_board/__init__.py`:

```python
import threading

from flask import request

from hortis.plugin_api import Plugin, PluginDefinition, PythonPackage, Switch


class Relay(Switch):
    """One relay channel. read()/write() run in the switch service's thread pool."""

    def __init__(self, board, channel, name, kind):
        super().__init__(f"ch{channel}", name, kind)       # switch id: relay_board.ch1
        self.board, self.channel = board, channel

    def read(self):
        return self.board.command(f"get {self.channel}") == "1"

    def write(self, on):
        self.board.command(f"set {self.channel} {int(on)}")


class RelayBoard(Plugin):
    def start(self):
        import serial
        s = self.ctx.settings
        self.port = serial.Serial(s["port"], 115200, timeout=1)
        self.lock = threading.Lock()
        self.humidity = None
        for ch in s["channels"]:
            self.ctx.register_switch(Relay(self, ch["channel"], ch["name"], ch["kind"]))
        self.ctx.every(lambda: self.ctx.settings["read_every_s"], self.read_humidity)
        self.ctx.register_capture_provider(lambda req: {"humidity_pct": self.humidity})

    def stop(self):
        self.port.close()                        # threads and registrations are cleaned up for you

    def command(self, text):
        with self.lock:
            self.port.write((text + "\n").encode())
            reply = self.port.readline().decode().strip()
        if not reply:
            raise TimeoutError("relay board did not answer")
        return reply

    def read_humidity(self):
        self.humidity = float(self.command("hum"))
        self.ctx.record("relay_board", {"humidity_pct": self.humidity})
        self.ctx.emit("humidity", self.humidity)

    def status(self):
        return {"state": "running",
                "summary": f"humidity {self.humidity:.0f}%" if self.humidity is not None else "no reading yet"}

    def register_routes(self, routes):
        @routes.route("/raw", methods=["POST"])
        def raw():
            return {"reply": self.command(request.get_json()["command"])}


PLUGIN = PluginDefinition(
    name="relay_board",
    title="Relay board",
    description="Dehumidifier relay and humidity sensor on a serial port.",
    version="0.1",
    category="grow",
    create=RelayBoard,
    settings={
        "port": {"type": "string", "default": "/dev/ttyUSB0", "suggest": "serial_ports"},
        "read_every_s": {"type": "int", "default": 30, "min": 5, "unit": "s", "live": True},
        "channels": {"type": "list", "key": "channel", "default": [
            {"channel": 1, "name": "Dehumidifier", "kind": "fan"}],
            "fields": {
                "channel": {"type": "int", "min": 1, "max": 8, "default": 1},
                "name": {"type": "string", "default": ""},
                "kind": {"type": "choice", "choices": ["light", "pump", "fan", "heater", "valve", "other"],
                         "default": "other"},
            }},
    },
    requirements=[PythonPackage("serial", pip="pyserial")],
)
```

What you get without writing it: a settings form with a table for the channels, validation,
the relays on the Switches page with schedules and overrides, humidity in every capture event
and in the readings export, a dashboard panel with state and summary, and clean restarts when a
setting changes.

## Load and enable

1. Put the plugin in `custom_plugins/<name>/__init__.py` (or `custom_plugins/<name>.py`).
2. Settings → Plugins → **Look for new plugins**. It appears disabled. If it fails to import,
   the error is shown on its card; fix it and look again.
3. Fill in its settings, then switch it on.

Changing a loaded plugin's **code** needs a server restart (`sudo systemctl restart hortis`):
Python doesn't re-import modules.

## PluginDefinition

| Field | |
|---|---|
| `name` | id: lowercase letters, digits, `_`. Must match the folder/file name. Prefix of the plugin's switch ids and URL (`/plugins/<name>/`). |
| `create` | `create(ctx) -> Plugin`, usually the class |
| `title`, `description`, `version`, `docs` | shown in Settings and on the panel |
| `category` | `grow`, `sensing`, `motion`, `imaging`, `data`, `other`: the panel's colour tag |
| `settings`, `settings_order` | see [Settings](#settings) |
| `secrets` | same format; stored mode 600, never sent to the browser |
| `validate` | `validate(values) -> {setting: message}` for checks across settings |
| `migrate_settings` | `migrate(stored) -> stored`: adapt a settings file saved by an older version of the plugin (renamed settings, changed defaults) before it is checked |
| `requirements` | `[Requirement]`, see [Requirements](#requirements) |
| `install_script`, `install_actions`, `install_needs_root` | buttons that install the requirements, see [Install scripts](#install-scripts) |
| `panel` | JavaScript file (relative to the plugin folder) drawing the panel |
| `page` | `True`: also a full page in the navigation bar (`/p/<name>`) |
| `default_enabled` | enable it the first time it's found |
| `api_version` | defaults to the current API version |

## Plugin methods

| Method | Called | Notes |
|---|---|---|
| `__init__(ctx)` | when enabled | store state; don't start work |
| `start()` | right after | return quickly; use `ctx.every` / `ctx.spawn`. An exception is shown as the plugin's error. |
| `stop()` | disable, restart, shutdown | close your own resources. `ctx.stopping` is already set; your threads are joined and registrations removed after it returns. |
| `status()` | every 2 s | cheap dict: `state`, `summary`, `warnings`, `last_error`, plus anything your panel needs |
| `settings_changed(names)` | after `live` settings changed | otherwise the plugin is restarted |
| `register_routes(routes)` | when enabled | endpoints under `/plugins/<name>/` |

## The context (`self.ctx`)

| | |
|---|---|
| `ctx.name`, `ctx.settings`, `ctx.secrets` | settings are validated, a fresh dict each time: read them where you use them |
| `ctx.config_dir`, `ctx.data_dir` | your folders (create them when needed) |
| `ctx.log` | a `logging.Logger`; INFO and above also appear in Settings → Log |
| `ctx.every(seconds, fn)` | periodic call in its own thread; `seconds` may be a callable (live interval) |
| `ctx.spawn(fn, name)` | a thread; loop with `while ctx.sleep(1): ...` to stop in time |
| `ctx.stopping`, `ctx.sleep(s)` | stop signal; `sleep` returns False when stopping |
| `ctx.emit(topic, data)` | live event `plugin.<name>.<topic>` |
| `ctx.register_switch(sw)` | add a `Switch` |
| `ctx.set_switch(id, on)`, `ctx.switch_states()` | control any switch (e.g. lights for imaging) |
| `ctx.register_capture_provider(fn, name=None, timeout=60)` | contribute to capture events |
| `ctx.unregister_capture_provider(name=None)` | remove one early (a device was removed) |
| `ctx.update_settings(values)` | change some of your own settings, validated and saved like the form (e.g. remember a device found on the network) |
| `ctx.capture(trigger, location, run_id)` | run a capture event now |
| `ctx.record(kind, payload, device_id=None)` | store a reading under the active experiment |
| `ctx.active_experiment()` | its id or `None` |
| `ctx.logbook_entry(text, subject="")` | write a system entry in the logbook, for events people should see next to the data (an E-STOP, a device failure); not for routine status. The same text is kept at most every 10 minutes |
| `ctx.mqtt.subscribe(topic, fn)`, `ctx.mqtt.publish(topic, payload)`, `ctx.mqtt.connected` | the shared broker connection |
| `ctx.database`, `ctx.platform_data_dir` | read what was recorded (exports, sync) |

## Settings

```python
settings={
    "interval_s": {"type": "int", "default": 60, "min": 1, "max": 3600, "unit": "s", "live": True,
                   "group": "Logging", "description": "how often to read"},
}
```

| Type | Extra keys |
|---|---|
| `int`, `float` | `min`, `max`, `step` |
| `bool` | |
| `choice` | `choices`: values, or `[value, label]` pairs |
| `string` | `allow_empty`, `max_length`, `placeholder`, `pattern` + `pattern_hint` |
| `text` | multi-line string |
| `list` | `item: {spec}` for a list of values, or `fields: {name: spec}` (+ `key` for a unique field) for a table |

Common keys: `default`, `label`, `description`, `group`, `unit`, `live`,
`suggest` (`"serial_ports"`, `"switches"`, or a list). Full reference:
[`hortis/core/settings.py`](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/blob/main/hortis/core/settings.py).

## Switches

Subclass `Switch`, implement `read()` (True/False/None) and `write(on)`, register it. Raise an
exception with a short message when the device doesn't answer; the page shows it. Keys must be
stable: schedules are stored under `<plugin>.<key>`.

## Capture providers

```python
def capture(request):                       # hortis.plugin_api.CaptureRequest
    path = request.image_dir / "thermal.png"
    request.image_dir.mkdir(parents=True, exist_ok=True)
    save_thermal_image(path)
    request.add_image(camera_id="thermal", stream="thermal", path=path)
    return {"max_temp_c": 31.2}

self.ctx.register_capture_provider(capture, timeout=20)
```

`request` carries `capture_id`, `time`, `experiment_id`, `trigger`, `location` (the pose and
waypoint during routines) and `run_id`. Raise to report a failure; the capture is stored as
`partial`, the others' data is kept.

## MQTT sensor nodes

For nodes that publish JSON on a topic, subclass `MqttSensorPlugin`. One plugin serves any
number of nodes of its kind, told apart by a `+` level of the topic: the node's hostname, as the
atmino and nutrino firmware publish it.

```python
from hortis.plugin_api import MqttSensorPlugin, PluginDefinition, mqtt_sensor_settings

class SoilNode(MqttSensorPlugin):
    kind = "soil"
    fields = {"moisture_pct": {"label": "Soil moisture", "unit": "%", "digits": 0}}

PLUGIN = PluginDefinition(name="soil", title="Soil nodes", create=SoilNode, category="sensing",
                          settings=mqtt_sensor_settings("soil/+/sensor_out"))
```

Per node, that gives: discovery (a node that publishes is added to the **Nodes** setting, where
you give it a name), value tiles on the dashboard under its name, readings stored every
`log_interval_s` with `device_id` = the node, a stale warning, and a capture provider named
`soil.<node>`. A topic without `+` means a single node, named after the plugin.

`mqtt_sensor_settings(topic, log_interval_s=60, legacy_topic="", node_fields=None)`:

- `legacy_topic`: a topic without the node's name, from older firmware. Its messages count as
  the node named after the plugin, so that node's capture provider is just `soil`, and its readings
  keep the device id they had.
- `node_fields`: extra columns of the Nodes table, i.e. per-node settings (nutrino's tank
  distances). Read them with `self.ctx.settings["nodes"]`.

Override `process(node_id, payload) -> payload` to add derived values before a message is shown
and stored, and `node_status(node_id, name) -> dict` to add to a node's part of `status()`. See
`atmino` (the whole plugin is a field list) and `nutrino` (per-node commands, messages and tank
level).

## Endpoints

```python
def register_routes(self, routes):
    @routes.route("/files/<day>/<name>")
    def file(day, name): ...
    @routes.route("/run", methods=["POST"])
    def run(): ...
```

Views run in a Flask request (`request`, `jsonify`, `send_file`, `abort`); return a dict for
JSON. Uncaught exceptions become `500 {"error": ...}`. `/panel.js` and `/static` are reserved.

## Panels and pages

Without a `panel`, the dashboard shows the plugin's state, summary, warnings, and value tiles
if `status()` has `fields` and either `nodes` (one block of tiles per node, as
`MqttSensorPlugin` does) or `latest`. A panel script can draw the same tiles with
`hortis.readouts(el, status)`.

With `panel="panel.js"`:

```javascript
hortis.registerPanel("relay_board", {
  mount(el, ctx) {
    const { h } = hortis;
    const value = h("div", { class: "readout" }, h("div", { class: "label" }, "Humidity"), h("div", { class: "value" }, "–"));
    el.append(h("div", { class: "readouts" }, value),
      hortis.button("Read now", "", () => ctx.post("raw", { command: "hum" }), "Done"));
    ctx.on("humidity", (v) => { value.lastChild.textContent = v.toFixed(0); });
  },
  unmount(el, ctx) {},                     // optional: stop video streams etc.
});
```

`ctx` in the browser: `name`, `mode` (`"panel"` or `"page"`), `info` (GET
`/api/plugins/<name>`), `status`, `settings`, `get(path)`, `post(path, body)` (your
endpoints), `on(topic, fn)` (your events, plus `status` and `settings`), `onAny(topic, fn)`,
`every(ms, fn)`, `saveSettings({...})`. Subscriptions made through `ctx` are removed when the
panel is redrawn. Use the shared CSS classes (`btn`, `readouts`, `readout`, `table`, `row`,
`stack`, `notes`) and `hortis.h` (which escapes text) so panels look native and stay safe.

With `page=True`, the same script is mounted on `/p/<name>` with `mode: "page"`; draw more there
(the motion plugin's map and waypoint editor only appear on its page).

## Requirements

```python
from hortis.plugin_api import PythonPackage, Binary, Requirement, Check

requirements=[
    PythonPackage("serial", pip="pyserial"),
    Binary("ffmpeg", required=False, hint="sudo apt install ffmpeg"),
]
```

A missing required one blocks enabling (409, shown with the install hint); an optional one is
shown as a heads-up. Write your own by subclassing `Requirement` with `check(settings) -> Check`.
The list is re-checked every time the page asks, so it updates as soon as something is installed
(or uninstalled: a package removed while HORTIS runs is noticed even though Python still has it
in memory).

## Install scripts

Give the plugin a script that installs its requirements, and Settings → Plugins shows a button
per action on its card. Pressing one runs the script in the background; the output appears live
under the buttons, and the requirements are checked again when it ends.

```python
PLUGIN = PluginDefinition(
    ...,
    requirements=[PythonPackage("serial", pip="pyserial")],
    install_script="install.sh",
    # default actions: {"Install / update": [], "Uninstall": ["--uninstall"]}
    install_actions={"Install / update": [], "Only the driver": ["--driver-only"], "Uninstall": ["--uninstall"]},
    install_needs_root=False,          # default
)
```

`custom_plugins/relay_board/install.sh`:

```bash
#!/usr/bin/env bash
# Installs / updates / removes pyserial for the relay board plugin.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/../../scripts/plugin_lib.sh"      # built-in plugins: ../../../scripts
hortis_init "$@"                       # sets HORTIS_DIR, HORTIS_VENV, HORTIS_USER, UNINSTALL, ARGS

if [ "$UNINSTALL" = 1 ]; then
    pip_uninstall pyserial
    exit 0
fi
pip_install "pyserial>=3.5"
check_import serial
echo "Done: pyserial $(pip_version pyserial)"
```

**Who runs it.** By default the script runs as the server's own user, which is all a
`pip install` into HORTIS's venv needs; no sudo is involved, so the buttons work on any Pi. If
the plugin needs system packages or services, set `install_needs_root=True`: the script then runs
with `sudo -n`, which needs [passwordless sudo](getting-started/install.md#passwordless-sudo) (otherwise the
card says so and shows the command to run by hand). Either way, the helpers run pip and git as
the server's user, so the venv never gets files owned by root.

**Helpers** in [`scripts/plugin_lib.sh`](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/blob/main/scripts/plugin_lib.sh):

| | |
|---|---|
| `hortis_init "$@"` | finds the venv and user, parses `--uninstall` (→ `UNINSTALL=1`); other arguments are in `ARGS` |
| `pip_install ARGS...` | `pip install --upgrade` into HORTIS's venv, as its user |
| `pip_uninstall PKG...` | `pip uninstall -y`, skipping packages that aren't installed |
| `pip_version DIST` | the installed version (empty if none) |
| `check_import MODULE` | fail with the error if it doesn't import |
| `as_hortis_user CMD...` | any command as the server's user (git clone, ...) |
| `apt_install PKG...` | `apt-get install -y` (needs `install_needs_root=True`) |
| `say`, `warn`, `die` | output |

**Write scripts that**

- can run again: an update is just another run (use `pip install --upgrade`, pull rather than
  re-clone, never overwrite the user's config files);
- never ask questions (no prompts: `apt-get -y`, `GIT_TERMINAL_PROMPT=0` is set for you);
- print what they do (people read the output) and exit non-zero on failure (`set -euo pipefail`);
- treat `--uninstall` as "remove what this script installed", and keep the user's data.

**Rules** (same as campi's): only a script inside the plugin's own folder runs, only with the
arguments of its actions; one install at a time; 30-minute limit; the output of the last run is
kept until the next one. An action with `--uninstall` is refused while the plugin is enabled.
`HORTIS_WEB_INSTALL=0` in the service's environment turns the buttons off.

**After an update** of code HORTIS has already imported (the plugin was running), Python keeps
the old version in memory: the card shows **Restart HORTIS** (when it runs as a service), which
stops the plugins cleanly and lets systemd start the server again.

Every script can also be run by hand from the HORTIS folder, e.g.
`bash hortis/plugins/motion/install.sh --ref v1.1.0` (built-in plugins accept extra options there;
see the comment at the top of each script).

## Sharing with pip

Publish a package with an entry point in the group `hortis.plugins` (include `install.sh` in its
package data if it has one; it then needs `HORTIS_DIR` set when run by hand, to find
`scripts/plugin_lib.sh`):

```toml
[project.entry-points."hortis.plugins"]
relay_board = "hortis_relay_board:PLUGIN"

[tool.setuptools.package-data]
hortis_relay_board = ["panel.js", "install.sh"]
```

Install it into HORTIS's venv (`venv/bin/pip install ...`), restart, and enable it.

## Rules

- Use only `hortis.plugin_api` and `self.ctx`. Server internals may change.
- Never block in `status()` or in endpoints for long; cache the device state in a thread.
- Do slow I/O in your threads, and stop promptly when `ctx.stopping` is set.
- Keep files in `ctx.data_dir` (or the capture's `image_dir`).
- Plugins are trusted code: they run with the server's permissions. HORTIS has no login, so
  keep the platform on a trusted network.
