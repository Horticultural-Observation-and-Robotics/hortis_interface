"""
Atmino: environment sensing nodes (pico firmware: pico_firmware/atmino_pico_firmware).

Each node publishes JSON every second on ``atmino/<hostname>/sensor_out``::

    {"co2_ppm": 612.0, "humidity_pct": 48.21, "par": 812.4, "temperature_c": 21.37}

``<hostname>`` is the node's hostname, set on its configuration page (e.g. ``atmino-room1``), so
any number of atminos can share the broker. A failed sensor is published as null.

This plugin finds each node the first time it publishes and adds it to the **Nodes** list in its
settings (give it a name there), shows each node's latest values, stores them as readings of kind
``environment`` with ``device_id`` = the node's hostname (at most every ``log_interval_s``), warns
when a node goes quiet, and adds each node's latest values to every capture event (provider
``atmino.<hostname>``). All of that comes from MqttSensorPlugin in hortis/plugin_api.py; this file
only describes the fields.

Older firmware published on ``atmino/sensor_out``; that topic is still read, as the node named
``atmino`` (the device id its readings always had).

Set the MQTT broker once in Settings → System. The node's own Wi-Fi, broker address and hostname
are set from its captive portal (see the firmware README).
"""

from hortis.plugin_api import (MqttSensorPlugin, PluginDefinition, migrate_mqtt_sensor_settings,
                               mqtt_sensor_settings)


class Atmino(MqttSensorPlugin):
    kind = "environment"
    fields = {
        "temperature_c": {"label": "Air temperature", "short": "T", "unit": "°C", "digits": 1},
        "humidity_pct": {"label": "Relative humidity", "short": "RH", "unit": "%", "digits": 0},
        "co2_ppm": {"label": "CO₂", "short": "CO₂", "unit": " ppm", "digits": 0},
        "par": {"label": "PAR sensor", "short": "PAR", "unit": " mV", "digits": 0},
    }


_settings = mqtt_sensor_settings("atmino/+/sensor_out", legacy_topic="atmino/sensor_out")

PLUGIN = PluginDefinition(
    name="atmino",
    title="Atmino environment",
    description="Air temperature, humidity, CO₂ and light (PAR) from one or more atmino nodes over MQTT.",
    version="2.0",
    category="sensing",
    create=Atmino,                      # no panel script: the page draws sensor tiles from status()
    settings=_settings,
    migrate_settings=lambda stored: migrate_mqtt_sensor_settings(stored, _settings),
)
