"""
HORTIS plugin API (version 1): everything a plugin needs, in one module.

A plugin connects one piece of the platform (a sensor node, a smart plug, the gantry, the
camera server...) to the core services. Minimal example::

    from hortis.plugin_api import Plugin, PluginDefinition

    class Hello(Plugin):
        def start(self):
            self.ctx.every(10, self.tick)          # runs in its own thread, stops with the plugin

        def tick(self):
            self.ctx.log.info("hello, %s", self.ctx.settings["who"])

        def status(self):
            return {"state": "running", "summary": f"greeting {self.ctx.settings['who']}"}

    PLUGIN = PluginDefinition(
        name="hello", title="Hello", create=Hello,
        settings={"who": {"type": "string", "default": "world", "live": True}},
    )

Put it in ``custom_plugins/hello/__init__.py`` (or ``custom_plugins/hello.py``), open
Settings → Plugins, press "Look for new plugins" and enable it. docs/PLUGINS.md is the full
guide; the built-in plugins in ``hortis/plugins/`` are worked examples.

Rules: only use this module and ``self.ctx``. Everything else in the server may change between
versions; this API only changes together with API_VERSION.
"""

from __future__ import annotations

import importlib.util
import logging
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Union

from werkzeug.exceptions import MethodNotAllowed, NotFound
from werkzeug.routing import Map, Rule

API_VERSION = 1

__all__ = [
    "API_VERSION", "PluginDefinition", "Plugin", "Context", "Routes", "Switch",
    "Requirement", "Check", "PythonPackage", "Binary", "MqttSensorPlugin", "mqtt_sensor_settings",
    "CaptureRequest", "schedule",
]


# =========================================================================== definition
@dataclass
class PluginDefinition:
    """
    name          short id: lowercase letters, digits and '_'. Used in URLs (/plugins/<name>/),
                  config folders and as the prefix of the plugin's switch ids.
    create        create(ctx) -> Plugin. Usually the Plugin subclass itself.
    title         panel heading (default: name)
    description   one or two sentences shown under the heading
    version       the plugin's own version (free text)
    category      groups plugins in the Settings page: "grow" (lights, pumps), "sensing",
                  "motion", "imaging", "data", "other"
    api_version   the plugin API it was written for
    settings      {name: spec}. See hortis/core/settings.py for the spec format
                  (int, float, bool, choice, string, text, list...). The page draws the form;
                  the server validates. Specs marked "live": True are applied by
                  settings_changed() without a restart.
    settings_order  display order (default: declaration order)
    secrets       {name: spec} for passwords and keys: stored in a mode-600 file, never sent
                  back to the browser (it only learns whether each one is set)
    requirements  [Requirement]: Python packages or programs the plugin needs. A plugin can't be
                  enabled while a required one is missing; the page says what to install.
    install_script  path (relative to the plugin's folder) of a bash script that installs the
                  requirements. Settings → Plugins shows a button per install action and runs it
                  in the background with its output on the page. Write it so it can run again
                  (an update is another run), never asks questions, and exits non-zero on failure.
                  scripts/plugin_lib.sh has helpers (pip_install, apt_install...). See
                  docs/PLUGINS.md → Install scripts.
    install_actions {button label: [script arguments]}. Default:
                  {"Install / update": [], "Uninstall": ["--uninstall"]}. An action whose
                  arguments include --uninstall is refused while the plugin is enabled.
    install_needs_root  False (default): the script runs as the server's user, which is all a
                  pip install into HORTIS's venv needs. True: it runs with sudo -n (for apt,
                  services...); this needs passwordless sudo, otherwise the page shows the
                  command to run by hand.
    panel         path (relative to the plugin's folder) of a JavaScript file that draws the
                  plugin's live view in its dashboard panel (and on its page, see `page`)
    page          True: the plugin also gets its own page in the navigation bar
                  (/p/<name>), drawn by the same panel script with more room
    default_enabled  enable the plugin the first time it's found (for light plugins that are
                  useful everywhere). Default False: new plugins start disabled.
    docs          link or path to the plugin's documentation
    validate      optional validate(values) -> {setting: error message}: checks across
                  settings that a spec can't express (e.g. min < max). Called with the complete,
                  type-checked values before they're saved; any error rejects the change.
    migrate_settings  optional migrate(stored) -> stored: adapts a settings file written by an
                  older version of the plugin (renamed settings, changed defaults) before it is
                  checked against the spec. Called on every load; return the dict unchanged when
                  there is nothing to do. The result is saved at the next settings change.
    """
    name: str
    create: Callable[["Context"], "Plugin"]
    title: str = ""
    description: str = ""
    version: str = ""
    category: str = "other"
    api_version: int = API_VERSION
    settings: Dict[str, dict] = field(default_factory=dict)
    settings_order: Optional[List[str]] = None
    secrets: Dict[str, dict] = field(default_factory=dict)
    requirements: List["Requirement"] = field(default_factory=list)
    panel: Optional[str] = None
    page: bool = False
    default_enabled: bool = False
    docs: str = ""
    validate: Optional[Callable[[Dict[str, Any]], Dict[str, str]]] = None
    install_script: Optional[str] = None
    install_actions: Optional[Dict[str, List[str]]] = None
    install_needs_root: bool = False
    migrate_settings: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None


# =========================================================================== plugin base
class Plugin:
    """
    Base class. The server calls:

        __init__(ctx)            when the plugin is enabled (at startup if it was enabled).
                                 Don't start work here.
        start()                  right after. Return quickly: start threads with ctx.every()
                                 or ctx.spawn(). An exception is shown as the plugin's error.
        stop()                   when disabled, before a restart (settings change) and at
                                 shutdown. ctx.stopping is already set and threads started with
                                 ctx.every/spawn are joined for you after stop() returns, and
                                 everything registered through ctx (switches, capture
                                 providers, MQTT subscriptions) is removed. Override it only to
                                 close your own resources (a serial port...).
        status()                 every 2 s: a JSON-able dict, keep it cheap. Conventional keys:
                                   state      one word: "running", "connecting", "error"...
                                   summary    one line, shown in the folded panel
                                   warnings   [short texts] shown in the panel's heads-up box
                                   last_error text or None
                                 Everything is passed to the panel script as `info.status`.
        settings_changed(names)  after settings marked "live" changed. Any other change
                                 restarts the plugin (stop, then a new instance).
        register_routes(routes)  add HTTP endpoints, served at /plugins/<name>/...:
                                     @routes.route("/move", methods=["POST"])
                                     def move(): ...
                                 Views run in a normal Flask request (request, jsonify, abort).
    """

    def __init__(self, ctx: "Context"):
        self.ctx = ctx

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def status(self) -> dict:
        return {"state": "running"}

    def settings_changed(self, names: List[str]) -> None:
        pass

    def register_routes(self, routes: "Routes") -> None:
        pass


# =========================================================================== routes
class Routes:
    """A plugin's HTTP endpoints. The server dispatches /plugins/<name>/<path> here, so
    endpoints appear and disappear with the plugin (no server restart)."""

    RESERVED = {"panel.js", "static"}

    def __init__(self) -> None:
        self._map = Map(strict_slashes=False)
        self._views: Dict[str, Callable] = {}

    def route(self, rule: str, methods: Optional[List[str]] = None):
        if not rule.startswith("/"):
            rule = "/" + rule
        first = rule.strip("/").split("/")[0]
        if first in self.RESERVED:
            raise ValueError(f"/{first} is reserved")

        def decorator(fn: Callable) -> Callable:
            endpoint = f"{fn.__name__}_{len(self._views)}"
            self._map.add(Rule(rule, endpoint=endpoint, methods=methods or ["GET"]))
            self._views[endpoint] = fn
            return fn
        return decorator

    def dispatch(self, path: str, method: str):
        """-> (view, kwargs). Raises werkzeug NotFound / MethodNotAllowed."""
        adapter = self._map.bind("plugin")
        endpoint, kwargs = adapter.match("/" + path.lstrip("/"), method=method)
        return self._views[endpoint], kwargs

    def rules(self) -> List[dict]:
        return [{"rule": r.rule, "methods": sorted(r.methods - {"HEAD", "OPTIONS"})}
                for r in self._map.iter_rules()]


NotFoundError = NotFound
MethodNotAllowedError = MethodNotAllowed


# =========================================================================== switches
class Switch:
    """
    An on/off output: a light, a pump, a fan... Subclass it, implement read() and write(),
    and register it with ``ctx.register_switch(MySwitch(...))``. The switch service handles
    modes, schedules, overrides, polling and logging (see hortis/core/switches.py).

        key          id within the plugin, e.g. "pump". The full id is "<plugin>.<key>",
                     e.g. "kasa.pump"; schedules are stored under the full id.
        name         shown on the page, e.g. "Reservoir pump"
        kind         light | pump | fan | heater | valve | other (picks the icon)

    read() and write() may block on I/O (they run in the switch service's thread pool), and
    should raise an exception with a short message when the device doesn't answer.
    """

    def __init__(self, key: str, name: str = "", kind: str = "other", description: str = ""):
        self.key = key
        self.id = key                       # set to "<plugin>.<key>" by ctx.register_switch
        self.name = name or key
        self.kind = kind
        self.description = description

    def read(self) -> Optional[bool]:
        """Current state: True (on), False (off), or None if the device can't tell."""
        raise NotImplementedError

    def write(self, on: bool) -> None:
        raise NotImplementedError


# =========================================================================== requirements
@dataclass
class Check:
    ok: bool
    detail: str = ""
    hint: str = ""
    required: bool = True


class Requirement:
    """Something outside Python's standard library the plugin needs. Subclass and implement
    check(settings) -> Check, or use PythonPackage / Binary."""
    name: str = ""
    description: str = ""
    required: bool = True

    def check(self, settings: dict) -> Check:            # pragma: no cover
        raise NotImplementedError


class PythonPackage(Requirement):
    def __init__(self, module: str, pip: Optional[str] = None, description: str = "",
                 required: bool = True, hint: str = ""):
        self.name = module
        self.pip = pip or module
        self.description = description
        self.required = required
        self.hint = hint or f"pip install {self.pip}"

    def check(self, settings: dict) -> Check:
        found = installed(self.name)
        version = _dist_version(self.pip) if found else None
        detail = (f"installed {version}" if version else "installed") if found else "not installed"
        return Check(found, detail, "" if found else self.hint, self.required)


def installed(module: str) -> bool:
    """Is the module importable *now*? Unlike importlib.util.find_spec alone, this notices a
    package uninstalled while the server runs (its module stays in sys.modules)."""
    import sys
    importlib.invalidate_caches()
    loaded = sys.modules.get(module.split(".")[0])
    if loaded is not None:
        origin = getattr(loaded, "__file__", None)
        if origin and not __import__("os").path.exists(origin):
            return False
        if origin:
            return True
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _dist_version(dist: str) -> Optional[str]:
    from importlib import metadata
    try:
        return metadata.version(dist)
    except Exception:
        return None


class Binary(Requirement):
    def __init__(self, program: str, description: str = "", required: bool = True, hint: str = ""):
        self.name = program
        self.description = description
        self.required = required
        self.hint = hint or f"sudo apt install {program}"

    def check(self, settings: dict) -> Check:
        path = shutil.which(self.name)
        return Check(bool(path), path or "not found", "" if path else self.hint, self.required)


# =========================================================================== context
class Context:
    """
    Everything a plugin can use from the server. One per plugin instance (a restart gets a
    fresh one). Anything registered through it is removed automatically when the plugin stops.

    Identity and files
        ctx.name                  the plugin's name
        ctx.settings              current settings (validated), a fresh dict each time
        ctx.secrets               current secrets
        ctx.update_settings(values)  change some of the plugin's own settings, as the settings
                                  form would (validated and saved; a non-live setting restarts
                                  the plugin). E.g. remembering a newly found device
        ctx.config_dir            the plugin's config folder (small files of your own)
        ctx.data_dir              the plugin's data folder (files it produces; create as needed)
        ctx.log                   a logging.Logger ("hortis.plugin.<name>"); also shown on the
                                  Settings → Log tab

    Threads
        ctx.every(seconds, fn)    call fn() every `seconds` (a number or a callable returning
                                  one, read each time) in its own thread, until the plugin stops.
                                  Exceptions are logged and the loop continues.
        ctx.spawn(fn, name)       run fn() once in a thread (a long job, a reader loop). Check
                                  ctx.stopping / ctx.sleep() to exit in time.
        ctx.stopping              threading.Event set when the plugin is stopping
        ctx.sleep(seconds)        sleep, but wake up early when stopping. Returns False if
                                  stopping (so loops read: `while ctx.sleep(1): ...`)

    Live updates
        ctx.emit(topic, data)     publish on "plugin.<name>.<topic>" (web pages, other code)

    Platform services
        ctx.register_switch(sw)   add a Switch (light, pump...) to the switch service
        ctx.set_switch(id, on)    turn any switch on/off (e.g. lights on for imaging)
        ctx.switch_states()       {switch_id: True/False/None}
        ctx.register_capture_provider(fn, name=None, timeout=60)
                                  fn(request) -> dict, called in every capture event
        ctx.unregister_capture_provider(name=None)
                                  remove one before the plugin stops (a device was removed)
        ctx.capture(trigger, location=None, run_id=None)
                                  run a capture event now (blocks until done) -> result dict
        ctx.record(kind, payload, device_id=None)
                                  store a reading (time series) under the active experiment
        ctx.active_experiment()   the active experiment id, or None
        ctx.logbook_entry(text, subject="")
                                  write a system entry in the logbook, for notable events people
                                  should see next to the data (an E-STOP, a device failure). Not
                                  for routine status: the same text is kept at most every 10 min
        ctx.database              the platform database (hortis/core/database.py), for plugins
                                  that read what was recorded (exports, cloud sync). Write
                                  through ctx.record / captures, not directly.
        ctx.platform_data_dir     the platform's data folder (image paths in the database are
                                  relative to it)
        ctx.mqtt.subscribe(topic, fn) / ctx.mqtt.publish(topic, payload) / ctx.mqtt.connected
                                  the shared MQTT broker connection
    """

    def __init__(self, platform, definition: PluginDefinition, config_dir, data_dir):
        self._platform = platform
        self._definition = definition
        self.name = definition.name
        self.config_dir = config_dir
        self.data_dir = data_dir
        self.log = logging.getLogger(f"hortis.plugin.{self.name}")
        self.stopping = threading.Event()
        self._threads: List[threading.Thread] = []
        self._cleanups: List[Callable[[], None]] = []
        self.mqtt = _MqttForPlugin(platform.mqtt, self)

    # -------------------------------------------------------------- settings
    @property
    def settings(self) -> Dict[str, Any]:
        return self._platform.plugins.settings_of(self.name)

    @property
    def secrets(self) -> Dict[str, Any]:
        return self._platform.plugins.secrets_of(self.name)

    def update_settings(self, values: Dict[str, Any]) -> None:
        """Validate and save some of this plugin's settings. Raises PluginError if invalid.
        Don't call it from stop(), and keep in mind that a non-live setting restarts the plugin."""
        self._platform.plugins.update(self.name, settings=values)

    # -------------------------------------------------------------- threads
    def sleep(self, seconds: float) -> bool:
        return not self.stopping.wait(max(0.0, seconds))

    def spawn(self, fn: Callable[[], Any], name: str = "worker") -> threading.Thread:
        def run():
            try:
                fn()
            except Exception:
                self.log.exception("thread %s crashed", name)
        t = threading.Thread(target=run, name=f"{self.name}:{name}", daemon=True)
        self._threads.append(t)
        t.start()
        return t

    def every(self, seconds: Union[float, Callable[[], float]], fn: Callable[[], Any],
              name: str = "", run_now: bool = True) -> threading.Thread:
        def loop():
            if not run_now and not self.sleep(_value(seconds)):
                return
            while not self.stopping.is_set():
                started = time.monotonic()
                try:
                    fn()
                except Exception:
                    self.log.exception("periodic task %s failed", name or getattr(fn, "__name__", "?"))
                if not self.sleep(_value(seconds) - (time.monotonic() - started)):
                    return
        return self.spawn(loop, name or getattr(fn, "__name__", "every"))

    # -------------------------------------------------------------- events
    def emit(self, topic: str, data: Any = None, remember: bool = True) -> None:
        self._platform.events.emit(f"plugin.{self.name}.{topic}", data, remember=remember)

    # -------------------------------------------------------------- switches
    def register_switch(self, switch: Switch) -> Switch:
        switch.id = f"{self.name}.{switch.key}"
        self._platform.switches.register(switch, owner=self.name)
        self._cleanups.append(lambda: self._platform.switches.unregister(switch.id))
        return switch

    def set_switch(self, switch_id: str, on: bool) -> dict:
        return self._platform.switches.set(switch_id, on, source=f"plugin:{self.name}")

    def switch_states(self) -> Dict[str, Optional[bool]]:
        return self._platform.switches.states()

    # -------------------------------------------------------------- data
    def register_capture_provider(self, fn: Callable[["CaptureRequest"], Any],
                                  name: Optional[str] = None, timeout: float = 60.0) -> None:
        pname = name or self.name
        self._platform.capture.register(pname, fn, owner=self.name, timeout=timeout)
        self._cleanups.append(lambda: self._platform.capture.unregister(pname))

    def unregister_capture_provider(self, name: Optional[str] = None) -> None:
        self._platform.capture.unregister(name or self.name)

    def capture(self, trigger: str = "manual", location: Any = None,
                run_id: Optional[str] = None) -> dict:
        return self._platform.capture.capture(trigger=trigger, location=location, run_id=run_id)

    def record(self, kind: str, payload: Any, device_id: Optional[str] = None,
               time: Optional[str] = None) -> int:
        return self._platform.db.insert_reading(self.name, device_id or self.name, kind, payload,
                                                self.active_experiment(), time)

    def active_experiment(self) -> Optional[str]:
        return self._platform.experiments.active_id()

    def logbook_entry(self, text: str, subject: str = "") -> Optional[dict]:
        return self._platform.logbook.system(text, subject=subject or self.name)

    @property
    def database(self):
        return self._platform.db

    @property
    def platform_data_dir(self):
        return self._platform.data_dir

    # -------------------------------------------------------------- lifecycle (server use)
    def _add_cleanup(self, fn: Callable[[], None]) -> None:
        self._cleanups.append(fn)

    def _shutdown(self, timeout: float = 5.0) -> List[str]:
        """Stop threads and undo registrations. Returns the names of threads that didn't stop."""
        self.stopping.set()
        for fn in reversed(self._cleanups):
            try:
                fn()
            except Exception:
                self.log.exception("cleanup failed")
        self._cleanups.clear()
        deadline = time.monotonic() + timeout
        stuck = []
        for t in self._threads:
            if t is threading.current_thread():
                continue
            t.join(timeout=max(0.0, deadline - time.monotonic()))
            if t.is_alive():
                stuck.append(t.name)
        self._threads.clear()
        return stuck


def _value(v: Union[float, Callable[[], float]]) -> float:
    return float(v() if callable(v) else v)


class _MqttForPlugin:
    """ctx.mqtt: the shared MQTT hub, with subscriptions owned by (and removed with) the plugin."""

    def __init__(self, hub, ctx: Context):
        self._hub = hub
        self._ctx = ctx

    @property
    def connected(self) -> bool:
        return self._hub.connected

    def subscribe(self, topic: str, callback: Callable[[str, Any], None], qos: int = 0) -> Callable[[], None]:
        unsub = self._hub.subscribe(topic, callback, owner=self._ctx.name, qos=qos)
        self._ctx._add_cleanup(unsub)
        return unsub

    def publish(self, topic: str, payload: Any, qos: int = 0, retain: bool = False) -> bool:
        return self._hub.publish(topic, payload, qos=qos, retain=retain)


# =========================================================================== MQTT sensor nodes
NODE_ID_PATTERN = r"[A-Za-z0-9_.-]{1,64}"


def mqtt_sensor_settings(topic: str, log_interval_s: int = 60, legacy_topic: str = "",
                         node_fields: Optional[Dict[str, dict]] = None) -> Dict[str, dict]:
    """
    The standard settings of an MQTT sensor node plugin (see MqttSensorPlugin).

    topic         where the nodes publish. A '+' level is the node's name, e.g.
                  "atmino/+/sensor_out": every node is found on its own. Without '+', the
                  plugin has a single node named after the plugin.
    legacy_topic  topic of older firmware without the node's name (e.g. "atmino/sensor_out"):
                  read as the node named after the plugin, so its data continues under the same
                  device id. Empty: not used.
    node_fields   extra per-node settings (e.g. a tank's dimensions), shown as columns of the
                  Nodes table next to the id and name.
    """
    fields = {
        "id": {"type": "string", "allow_empty": False, "label": "Node", "pattern": NODE_ID_PATTERN,
               "pattern_hint": "the node's hostname: letters, digits, '-', '_' and '.'"},
        "name": {"type": "string", "default": "", "label": "Name", "placeholder": "e.g. Room 1"},
    }
    fields.update(node_fields or {})
    return {
        "nodes": {"type": "list", "key": "id", "default": [], "live": True, "group": "Nodes",
                  "fields": fields,
                  "description": "one row per node. A node is added by itself when it first "
                                 "publishes (see below); the name is shown on the page. Remove a "
                                 "row to forget a node (it is added again if it publishes again)"},
        "auto_add": {"type": "bool", "default": True, "live": True, "group": "Nodes",
                     "label": "Add new nodes automatically",
                     "description": "off: messages from nodes not in the list are ignored"},
        "topic": {"type": "string", "default": topic, "allow_empty": False, "group": "MQTT",
                  "description": "topic the nodes publish their JSON readings on; '+' stands "
                                 "for the node's name (its hostname)"},
        "legacy_topic": {"type": "string", "default": legacy_topic, "group": "MQTT",
                         "label": "Topic of older firmware",
                         "description": "firmware that doesn't put its hostname in the topic "
                                        "publishes here; read as one node named after this plugin "
                                        "(empty: not used)"},
        "log_interval_s": {"type": "int", "default": log_interval_s, "min": 0, "max": 86400,
                           "unit": "s", "live": True, "group": "Logging",
                           "description": "store a reading of each node in the database at most "
                                          "this often (0 = every message)"},
        "stale_after_s": {"type": "int", "default": 30, "min": 2, "max": 3600, "unit": "s",
                          "live": True, "group": "Logging",
                          "description": "warn when a node has sent nothing for this long"},
    }


def migrate_mqtt_sensor_settings(stored: Dict[str, Any], spec: Dict[str, dict]) -> Dict[str, Any]:
    """For plugins written before nodes had names in their topics: a stored ``topic`` equal to
    the legacy topic (the old default) is dropped, so the new pattern applies and the old topic
    is still read as the legacy node."""
    legacy = spec.get("legacy_topic", {}).get("default")
    if legacy and stored.get("topic") == legacy:
        stored.pop("topic")
    return stored


@dataclass
class _Node:
    id: str
    latest: Optional[dict] = None           # {"values": {...}, "time": unix, "topic": ...}
    received: int = 0
    last_logged: float = 0.0


class MqttSensorPlugin(Plugin):
    """
    Base for sensor nodes that publish JSON readings over MQTT (atmino, nutrino, or your own
    pico_captive_connect firmware). One plugin serves any number of nodes of its kind; each node
    is told apart by a level of its topic (``atmino/<hostname>/sensor_out``). Subclasses set:

        kind     the reading kind stored in the database, e.g. "environment"
        fields   {json_key: {"label": "CO2", "unit": "ppm", "digits": 0}} for display
                 (keys not listed are still stored)

    and use mqtt_sensor_settings() in their definition. You get, per node: the latest values on
    the page (event "plugin.<name>.data", with "node"), throttled logging into the database
    (device_id = the node's id), a stale-data warning, and a capture provider with the latest
    values (named "<plugin>.<node>", or "<plugin>" for the node named after the plugin).
    New nodes are added to the ``nodes`` setting the first time they publish.

    Override ``process(node_id, payload)`` to add derived values to a message before it is shown
    and stored (nutrino adds the tank level).
    """

    kind = "sensor"
    fields: Dict[str, dict] = {}

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.nodes: Dict[str, _Node] = {}
        self._lock = threading.Lock()
        self._providers: Dict[str, str] = {}       # node id -> capture provider name
        self._to_add: List[str] = []
        self._ignored: set = set()

    # -------------------------------------------------------------- lifecycle
    def start(self) -> None:
        s = self.ctx.settings
        self.ctx.mqtt.subscribe(s["topic"], self._on_message)
        if s.get("legacy_topic") and s["legacy_topic"] != s["topic"]:
            self.ctx.mqtt.subscribe(s["legacy_topic"], self._on_message)
        self._sync_nodes()
        self.ctx.every(2, self._add_new_nodes, "nodes")

    def settings_changed(self, names: List[str]) -> None:
        if "nodes" in names or "auto_add" in names:
            self._ignored.clear()
            self._sync_nodes()

    def _sync_nodes(self) -> None:
        """Make the node table and capture providers match the ``nodes`` setting."""
        wanted = [n["id"] for n in self.ctx.settings["nodes"]]
        with self._lock:
            for nid in wanted:
                self.nodes.setdefault(nid, _Node(nid))
            for nid in [n for n in self.nodes if n not in wanted]:
                del self.nodes[nid]
        for nid in [n for n in self._providers if n not in wanted]:
            self.ctx.unregister_capture_provider(self._providers.pop(nid))
        for nid in wanted:
            if nid not in self._providers:
                name = self.ctx.name if nid == self.ctx.name else f"{self.ctx.name}.{nid}"
                self.ctx.register_capture_provider(lambda req, nid=nid: self._capture(nid, req),
                                                   name=name, timeout=5)
                self._providers[nid] = name

    def _add_new_nodes(self) -> None:
        with self._lock:
            new, self._to_add = self._to_add, []
        if not new:
            return
        nodes = self.ctx.settings["nodes"]
        known = {n["id"] for n in nodes}
        add = [nid for nid in dict.fromkeys(new) if nid not in known]
        if add:
            self.ctx.log.info("new node%s: %s", "s" if len(add) > 1 else "", ", ".join(add))
            self.ctx.update_settings({"nodes": nodes + [{"id": nid} for nid in add]})

    # -------------------------------------------------------------- messages
    def node_id(self, topic: str) -> Optional[str]:
        """The node a message came from: the topic level at the setting's '+', or the plugin's
        name for the legacy topic / a topic without '+'."""
        s = self.ctx.settings
        pattern = s["topic"]
        if topic == s.get("legacy_topic") or "+" not in pattern.split("/"):
            return self.ctx.name
        levels, plevels = topic.split("/"), pattern.split("/")
        i = plevels.index("+")
        return levels[i] if i < len(levels) else None

    def process(self, node_id: str, payload: dict) -> dict:
        """Add derived values to a message (override). Return the payload."""
        return payload

    def _on_message(self, topic: str, payload: Any) -> None:
        if not isinstance(payload, dict):
            self.ctx.log.debug("ignored non-JSON message on %s: %r", topic, payload)
            return
        nid = self.node_id(topic)
        if not nid or not re.fullmatch(NODE_ID_PATTERN, nid):
            if nid not in self._ignored:
                self._ignored.add(nid)
                self.ctx.log.warning("ignored messages on %s: %r is not a usable node name", topic, nid)
            return
        now = time.time()
        with self._lock:
            node = self.nodes.get(nid)
            if node is None:
                if not self.ctx.settings["auto_add"]:
                    if nid not in self._ignored:
                        self._ignored.add(nid)
                        self.ctx.log.info("ignored node %s (not in the list, and new nodes aren't added)", nid)
                    return
                node = self.nodes[nid] = _Node(nid)
                self._to_add.append(nid)
            payload = self.process(nid, payload)
            node.received += 1
            node.latest = {"values": payload, "time": now, "topic": topic}
            log_it = now - node.last_logged >= self.ctx.settings["log_interval_s"]
            if log_it:
                node.last_logged = now
        self.ctx.emit("data", {"node": nid, **node.latest})
        if log_it:
            try:
                self.ctx.record(self.kind, payload, device_id=nid)
            except Exception:
                self.ctx.log.exception("could not store reading of %s", nid)

    # -------------------------------------------------------------- reading state
    def node_age(self, nid: str) -> Optional[float]:
        node = self.nodes.get(nid)
        return None if node is None or node.latest is None else time.time() - node.latest["time"]

    @property
    def latest(self) -> Optional[dict]:
        """The newest message of any node (for single-node code)."""
        msgs = [n.latest for n in list(self.nodes.values()) if n.latest]
        return max(msgs, key=lambda m: m["time"]) if msgs else None

    def node_names(self) -> Dict[str, str]:
        return {n["id"]: n.get("name") or n["id"] for n in self.ctx.settings["nodes"]}

    def _capture(self, nid: str, request) -> dict:
        node = self.nodes.get(nid)
        if node is None or node.latest is None:
            raise RuntimeError("no reading received yet")
        age = time.time() - node.latest["time"]
        if age > self.ctx.settings["stale_after_s"]:
            raise RuntimeError(f"latest reading is {age:.0f} s old")
        return {"kind": self.kind, "node": nid, "values": node.latest["values"], "age_s": round(age, 2)}

    # -------------------------------------------------------------- status
    def node_status(self, nid: str, name: str) -> dict:
        """One node's part of status(); subclasses may add keys."""
        node = self.nodes.get(nid) or _Node(nid)
        age = self.node_age(nid)
        if node.latest is None:
            state = "waiting"
        else:
            state = "stale" if age > self.ctx.settings["stale_after_s"] else "receiving"
        return {"id": nid, "name": name, "state": state, "latest": node.latest,
                "received": node.received, "age_s": age}

    def status(self) -> dict:
        s = self.ctx.settings
        names = self.node_names()
        nodes = [self.node_status(nid, name) for nid, name in names.items()]
        warnings = [f"{n['name']}: no data for {n['age_s']:.0f} s: is the node powered and on Wi-Fi?"
                    for n in nodes if n["state"] == "stale"]
        receiving = [n for n in nodes if n["state"] == "receiving"]
        if not self.ctx.mqtt.connected:
            state, summary = "waiting", "MQTT broker not connected"
        elif not nodes:
            state, summary = "waiting", f"no node yet on {s['topic']}"
        elif len(nodes) == 1:
            n = nodes[0]
            state = n["state"]
            summary = (self.summary(n["latest"]["values"]) if n["state"] == "receiving"
                       else f"{n['name']}: no message yet" if n["latest"] is None else f"{n['name']}: stale")
        else:
            if len(receiving) == len(nodes):
                state = "receiving"
            elif all(n["latest"] is None for n in nodes):
                state = "waiting"
            else:
                state = "stale"
            summary = f"{len(receiving)}/{len(nodes)} nodes receiving"
        first = nodes[0] if nodes else None
        return {"state": state, "summary": summary, "warnings": warnings, "fields": self.fields,
                "nodes": nodes,
                # single-node view (older panels): the first node
                "latest": first["latest"] if first else None,
                "received": first["received"] if first else 0,
                "age_s": first["age_s"] if first else None}

    def summary(self, values: dict) -> str:
        parts = []
        for key, f in self.fields.items():
            v = values.get(key)
            if isinstance(v, (int, float)):
                parts.append(f"{f.get('short', f.get('label', key))} {v:.{f.get('digits', 1)}f}{f.get('unit', '')}")
        return ", ".join(parts[:4]) or "receiving"


# re-exported for plugins: the capture request type, and the schedule helpers
# (schedule.validate_blocks, is_on, next_change, expand_triggers, due_trigger, next_trigger)
from .core import schedule  # noqa: E402
from .core.capture import CaptureRequest  # noqa: E402
