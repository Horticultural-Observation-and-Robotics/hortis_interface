"""
Atmino: the environment sensing node (pico firmware: pico_firmware/atmino_pico_firmware).

The node publishes JSON on ``atmino/sensor_out`` every second::

    {"co2_ppm": 612.0, "humidity_pct": 48.21, "par": 812.4, "temperature_c": 21.37}

A failed sensor is published as null. This plugin shows the latest values, stores them as
readings of kind ``environment`` (at most every ``log_interval_s``), warns when the node goes
quiet, and adds the latest values to every capture event. All of that comes from
MqttSensorPlugin in hortis/plugin_api.py; this file only describes the fields.

Set the MQTT broker once in Settings → System. The node's own Wi-Fi and broker address are set
from its captive portal (see the firmware README).
"""

from hortis.plugin_api import MqttSensorPlugin, PluginDefinition, mqtt_sensor_settings


class Atmino(MqttSensorPlugin):
    kind = "environment"
    fields = {
        "temperature_c": {"label": "Air temperature", "short": "T", "unit": "°C", "digits": 1},
        "humidity_pct": {"label": "Relative humidity", "short": "RH", "unit": "%", "digits": 0},
        "co2_ppm": {"label": "CO₂", "short": "CO₂", "unit": " ppm", "digits": 0},
        "par": {"label": "PAR sensor", "short": "PAR", "unit": " mV", "digits": 0},
    }


PLUGIN = PluginDefinition(
    name="atmino",
    title="Atmino environment",
    description="Air temperature, humidity, CO₂ and light (PAR) from the atmino node over MQTT.",
    version="1.0",
    category="sensing",
    create=Atmino,                      # no panel script: the page draws sensor tiles from status()
    settings=mqtt_sensor_settings("atmino/sensor_out"),
)
