"""
Nutrino: nutrient tank nodes (pico firmware: pico_firmware/nutrino_pico_firmware).

Each node uses three topics, with its hostname (set on its configuration page, e.g.
``nutrino-tankA``) as the middle level, so any number of nutrinos can share the broker:

    nutrino/<hostname>/sensor_out   readings, every second (JSON, below)
    nutrino/<hostname>/status_out   calibration progress and results (text)
    nutrino/<hostname>/cmd          commands: calph, calec, cancel

Readings::

    {"compensation_temp_c": 21.44, "distance_mm": 412.0, "ec_ms_cm": 1.38, "ec_voltage_mv": 226.4,
     "ph": 6.12, "ph_voltage_mv": 1745.2, "temp_fallback": 0, "temperature_c": 21.44}

Nodes are found and listed like atmino's (MqttSensorPlugin): readings are stored as kind
``nutrient_solution`` with ``device_id`` = the hostname, and each node is a capture provider
(``nutrino.<hostname>``).

Calibration: the panel has Calibrate pH / EC and Cancel buttons per node; the command goes to that
node's ``cmd`` topic only, and its status messages are shown under it.

Tank level: per node, give the distance from the ultrasonic sensor to the water when the tank is
empty and when it's full (``empty_distance_mm`` / ``full_distance_mm`` in the Nodes table) and the
plugin adds ``level_pct`` to that node's readings. Leave both at 0 to turn this off.

Older firmware used ``nutrino/sensor_out``, ``nutrino/status_out`` and ``nutrino/cmd``: still read
and commanded, as the node named ``nutrino``.

Endpoints
    POST /plugins/nutrino/command   {"command": "calph" | "calec" | "cancel", "node": "<id>"}
                                    (node may be left out when there is only one)
    GET  /plugins/nutrino/messages?node=<id>   the last status messages (all nodes without node)
"""

from __future__ import annotations

import collections
import time
from typing import Any, Dict, Optional

from flask import request

from hortis.plugin_api import (MqttSensorPlugin, PluginDefinition, migrate_mqtt_sensor_settings,
                               mqtt_sensor_settings)

COMMANDS = {"calph": "Calibrate pH", "calec": "Calibrate EC", "cancel": "Cancel calibration"}


class Nutrino(MqttSensorPlugin):
    kind = "nutrient_solution"
    fields = {
        "ph": {"label": "pH", "short": "pH", "unit": "", "digits": 2},
        "ec_ms_cm": {"label": "EC", "short": "EC", "unit": " mS/cm", "digits": 2},
        "temperature_c": {"label": "Water temperature", "short": "T", "unit": "°C", "digits": 1},
        "level_pct": {"label": "Tank level", "short": "level", "unit": "%", "digits": 0},
        "distance_mm": {"label": "Distance to water", "unit": " mm", "digits": 0},
    }

    def __init__(self, ctx):
        super().__init__(ctx)
        self.messages: Dict[str, collections.deque] = {}

    def start(self) -> None:
        super().start()
        s = self.ctx.settings
        self.ctx.mqtt.subscribe(s["status_topic"], self._on_status)
        if s["legacy_status_topic"]:
            self.ctx.mqtt.subscribe(s["legacy_status_topic"], self._on_status)

    # -------------------------------------------------------------- topics per node
    def _topic_for(self, pattern: str, legacy: str, nid: str) -> Optional[str]:
        if nid == self.ctx.name and legacy:
            return legacy
        if "+" not in pattern.split("/"):
            return pattern if nid == self.ctx.name else None
        return "/".join(nid if level == "+" else level for level in pattern.split("/"))

    def command_topic(self, nid: str) -> Optional[str]:
        s = self.ctx.settings
        return self._topic_for(s["command_topic"], s["legacy_command_topic"], nid)

    def _status_node(self, topic: str) -> Optional[str]:
        s = self.ctx.settings
        if topic == s["legacy_status_topic"]:
            return self.ctx.name
        pattern = s["status_topic"].split("/")
        if "+" not in pattern:
            return self.ctx.name
        levels = topic.split("/")
        i = pattern.index("+")
        return levels[i] if i < len(levels) else None

    # -------------------------------------------------------------- tank level
    def node_settings(self, nid: str) -> dict:
        return next((n for n in self.ctx.settings["nodes"] if n["id"] == nid), {})

    def process(self, nid: str, payload: dict) -> dict:
        level = self.level_pct(payload.get("distance_mm"), self.node_settings(nid))
        if level is not None:
            payload["level_pct"] = level
        return payload

    @staticmethod
    def level_pct(distance, node: dict) -> Optional[float]:
        empty, full = node.get("empty_distance_mm") or 0, node.get("full_distance_mm") or 0
        if not isinstance(distance, (int, float)) or not empty or empty == full:
            return None
        pct = 100.0 * (empty - distance) / (empty - full)
        return round(max(0.0, min(100.0, pct)), 1)

    # -------------------------------------------------------------- calibration messages
    def _on_status(self, topic: str, payload: Any) -> None:
        nid = self._status_node(topic)
        if not nid:
            return
        text = (payload if isinstance(payload, str) else str(payload)).strip()
        entry = {"time": time.time(), "text": text, "node": nid}
        self.messages.setdefault(nid, collections.deque(maxlen=50)).append(entry)
        self.ctx.emit("message", entry, remember=False)
        if "saved" in text or "failed" in text or "cancelled" in text:
            self.ctx.log.info("%s calibration: %s", nid, text)

    def send(self, command: str, nid: Optional[str]) -> dict:
        if command not in COMMANDS:
            return {"error": f"command must be one of {list(COMMANDS)}"}, 400
        known = list(self.node_names())
        if not nid:
            if len(known) != 1:
                return {"error": "say which node: " + (", ".join(known) or "no node yet")}, 400
            nid = known[0]
        if nid not in known:
            return {"error": f"no node {nid!r}"}, 404
        topic = self.command_topic(nid)
        if not topic:
            return {"error": f"no command topic for {nid}"}, 409
        if not self.ctx.mqtt.publish(topic, command):
            return {"error": "MQTT broker not connected"}, 503
        self.ctx.log.info("sent %s to %s (%s)", command, nid, topic)
        return {"ok": True, "sent": command, "node": nid, "topic": topic}

    def register_routes(self, routes) -> None:
        @routes.route("/command", methods=["POST"])
        def command():
            body = request.get_json(silent=True) or {}
            return self.send(body.get("command", ""), (body.get("node") or "").strip() or None)

        @routes.route("/messages")
        def messages():
            nid = request.args.get("node")
            if nid:
                return {"messages": list(self.messages.get(nid, []))}
            return {"messages": sorted((m for q in self.messages.values() for m in q), key=lambda m: m["time"])}

    # -------------------------------------------------------------- status
    def node_status(self, nid: str, name: str) -> dict:
        st = super().node_status(nid, name)
        st["messages"] = list(self.messages.get(nid, []))[-5:]
        values = (st["latest"] or {}).get("values", {})
        st["warnings"] = (["water temperature probe failed: pH/EC are compensated at 25 °C"]
                          if values.get("temp_fallback") else [])
        return st

    def status(self) -> dict:
        st = super().status()
        st["commands"] = COMMANDS
        for n in st["nodes"]:
            st["warnings"] += [f"{n['name']}: {w}" for w in n["warnings"]]
        return st


_settings = mqtt_sensor_settings("nutrino/+/sensor_out", legacy_topic="nutrino/sensor_out", node_fields={
    "empty_distance_mm": {"type": "float", "default": 0, "min": 0, "max": 5000, "unit": "mm",
                          "label": "Empty at",
                          "description": "sensor-to-water distance when the tank is empty (0 = no level)"},
    "full_distance_mm": {"type": "float", "default": 0, "min": 0, "max": 5000, "unit": "mm",
                         "label": "Full at",
                         "description": "sensor-to-water distance when the tank is full"},
})
_settings.update({
    "command_topic": {"type": "string", "default": "nutrino/+/cmd", "allow_empty": False, "group": "MQTT",
                      "description": "where commands go; '+' is replaced with the node's name"},
    "status_topic": {"type": "string", "default": "nutrino/+/status_out", "allow_empty": False, "group": "MQTT",
                     "description": "calibration messages; '+' is the node's name"},
    "legacy_command_topic": {"type": "string", "default": "nutrino/cmd", "group": "MQTT",
                             "label": "Command topic of older firmware",
                             "description": "used for the node named 'nutrino' (empty: none)"},
    "legacy_status_topic": {"type": "string", "default": "nutrino/status_out", "group": "MQTT",
                            "label": "Status topic of older firmware"},
})


def _migrate(stored: dict) -> dict:
    """Version 1 had one node: its topics were the defaults now used for older firmware, and
    the tank distances were plugin settings. They move to the node named 'nutrino'."""
    stored = migrate_mqtt_sensor_settings(stored, _settings)
    if stored.get("command_topic") == "nutrino/cmd":
        stored.pop("command_topic")
    if stored.get("status_topic") == "nutrino/status_out":
        stored.pop("status_topic")
    empty, full = stored.pop("empty_distance_mm", 0), stored.pop("full_distance_mm", 0)
    if (empty or full) and "nodes" not in stored:
        stored["nodes"] = [{"id": "nutrino", "name": "", "empty_distance_mm": empty, "full_distance_mm": full}]
    return stored


PLUGIN = PluginDefinition(
    name="nutrino",
    title="Nutrino nutrient tank",
    description="pH, EC, water temperature and tank level from one or more nutrino nodes, with remote probe calibration.",
    version="2.0",
    category="sensing",
    create=Nutrino,
    panel="panel.js",
    settings=_settings,
    migrate_settings=_migrate,
)
