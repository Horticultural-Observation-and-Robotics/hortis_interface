"""
Nutrino: the nutrient tank node (pico firmware: pico_firmware/nutrino_pico_firmware).

Readings, published on ``nutrino/sensor_out`` every second::

    {"compensation_temp_c": 21.44, "distance_mm": 412.0, "ec_ms_cm": 1.38, "ec_voltage_mv": 226.4,
     "ph": 6.12, "ph_voltage_mv": 1745.2, "temp_fallback": 0, "temperature_c": 21.44}

Calibration: commands ``calph``, ``calec`` and ``cancel`` go to ``nutrino/cmd``; progress and
results come back as text on ``nutrino/status_out``. The panel has buttons for the three
commands and shows the last status lines, so probes can be calibrated without mosquitto_pub.

Tank level: the node measures the distance from the ultrasonic sensor down to the water. Give
the distance when the tank is empty and when it's full (``empty_distance_mm`` /
``full_distance_mm``) and the plugin adds ``level_pct`` to every reading. Leave both at 0 to
turn this off.

Endpoints
    POST /plugins/nutrino/command   {"command": "calph" | "calec" | "cancel"}
    GET  /plugins/nutrino/messages  the last status messages from the node
"""

from __future__ import annotations

import collections
import time
from typing import Any

from flask import request

from hortis.plugin_api import MqttSensorPlugin, PluginDefinition, mqtt_sensor_settings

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
        self.messages = collections.deque(maxlen=50)

    def start(self) -> None:
        super().start()
        self.ctx.mqtt.subscribe(self.ctx.settings["status_topic"], self._on_status)

    def _on_message(self, topic: str, payload: Any) -> None:
        if isinstance(payload, dict):
            level = self.level_pct(payload.get("distance_mm"))
            if level is not None:
                payload["level_pct"] = level
        super()._on_message(topic, payload)

    def level_pct(self, distance):
        s = self.ctx.settings
        empty, full = s["empty_distance_mm"], s["full_distance_mm"]
        if not isinstance(distance, (int, float)) or not empty or empty == full:
            return None
        pct = 100.0 * (empty - distance) / (empty - full)
        return round(max(0.0, min(100.0, pct)), 1)

    def _on_status(self, topic: str, payload: Any) -> None:
        text = payload if isinstance(payload, str) else str(payload)
        entry = {"time": time.time(), "text": text.strip()}
        self.messages.append(entry)
        self.ctx.emit("message", entry, remember=False)
        if "saved" in text or "failed" in text or "cancelled" in text:
            self.ctx.log.info("calibration: %s", text.strip())

    def register_routes(self, routes) -> None:
        @routes.route("/command", methods=["POST"])
        def command():
            cmd = (request.get_json(silent=True) or {}).get("command", "")
            if cmd not in COMMANDS:
                return {"error": f"command must be one of {list(COMMANDS)}"}, 400
            if not self.ctx.mqtt.publish(self.ctx.settings["command_topic"], cmd):
                return {"error": "MQTT broker not connected"}, 503
            self.ctx.log.info("sent %s to %s", cmd, self.ctx.settings["command_topic"])
            return {"ok": True, "sent": cmd}

        @routes.route("/messages")
        def messages():
            return {"messages": list(self.messages)}

    def status(self) -> dict:
        st = super().status()
        st["messages"] = list(self.messages)[-5:]
        st["commands"] = COMMANDS
        values = (self.latest or {}).get("values", {})
        if values.get("temp_fallback"):
            st["warnings"].append("water temperature probe failed: pH/EC are compensated at 25 °C")
        return st


_settings = mqtt_sensor_settings("nutrino/sensor_out")
_settings.update({
    "command_topic": {"type": "string", "default": "nutrino/cmd", "allow_empty": False, "group": "MQTT"},
    "status_topic": {"type": "string", "default": "nutrino/status_out", "allow_empty": False, "group": "MQTT"},
    "empty_distance_mm": {"type": "float", "default": 0, "min": 0, "max": 5000, "unit": "mm",
                          "live": True, "group": "Tank level",
                          "description": "sensor-to-water distance when the tank is empty (0 = no level)"},
    "full_distance_mm": {"type": "float", "default": 0, "min": 0, "max": 5000, "unit": "mm",
                         "live": True, "group": "Tank level",
                         "description": "sensor-to-water distance when the tank is full"},
})

PLUGIN = PluginDefinition(
    name="nutrino",
    title="Nutrino nutrient tank",
    description="pH, EC, water temperature and tank level from the nutrino node, with remote probe calibration.",
    version="1.0",
    category="sensing",
    create=Nutrino,
    panel="panel.js",
    settings=_settings,
)
