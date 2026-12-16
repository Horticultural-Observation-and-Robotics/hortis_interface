"""scripts/migrate_chip_config.py against a chip_interface-style config folder."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_migration(tmp_path):
    old = tmp_path / "chip"
    old.mkdir()
    (old / "atmino.json").write_text(json.dumps({
        "mqtt_broker_address": {"set_to": "10.0.0.5"}, "mqtt_broker_port": {"set_to": "1883"},
        "mqtt_user": {"set_to": "u"}, "mqtt_pwd": {"set_to": "p"}, "mqtt_sub_topic": {"set_to": "atmino/sensor_out"}}))
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    (old / "platform_control.json").write_text(json.dumps({
        "Light": {"label": "LED Light", "type": "kasa_plug", "set_to": "10.0.0.9", "auto_enabled": True,
                  "schedule": [{"days": days, "start": "06:00", "end": "22:00"}]}}))
    (old / "spatial.json").write_text(json.dumps({
        "motor_driver": {"type": "serial_port", "set_to": "/dev/ttyACM1"},
        "cfg": {"type": "linear_gantry_config", "frame_limits_mm": {"x": 1000, "y": 500, "z": 300},
                "default_home_pose": {"x": 0, "y": 0, "z": 0}, "max_linear_vel": 50,
                "motion_routine": [{"x": 10, "y": 20, "z": 0, "v": 50}], "routine_schedule": ["08:00"]}}))
    cfg = tmp_path / "config"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "migrate_chip_config.py"), str(old),
                    "--config-dir", str(cfg), "--write"], check=True, capture_output=True)

    from hortis.core.platform import Platform
    p = Platform(cfg, tmp_path / "data", use_entry_points=False)
    p.plugins.discover()
    assert p.system.values["mqtt_host"] == "10.0.0.5" and p.system.secrets["mqtt_password"] == "p"
    assert p.plugins.settings_of("kasa")["plugs"] == [{"key": "light", "name": "LED Light", "host": "10.0.0.9", "kind": "light"}]
    a = p.plugins.settings_of("atmino")           # chip's topic is the older-firmware topic
    assert a["legacy_topic"] == "atmino/sensor_out" and a["topic"] == "atmino/+/sensor_out"
    m = p.plugins.settings_of("motion")
    assert m["port"] == "/dev/ttyACM1" and m["x_max"] == 1000 and m["waypoints"][0]["y"] == 20
    sw = p.switches.snapshot("kasa.light")
    assert sw["mode"] == "auto" and sw["schedule"][0]["start"] == "06:00"
    assert {"kasa", "motion", "atmino"} <= set(json.loads((cfg / "plugins.json").read_text())["enabled"])
