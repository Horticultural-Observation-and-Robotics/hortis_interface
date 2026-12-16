"""MQTT sensor plugins with several nodes: discovery, per-node readings, captures, nutrino
commands and tank levels, and upgrading settings from the single-node version."""

import json
import time
from types import SimpleNamespace

import pytest

from conftest import wait_for
from hortis import paths
from hortis.core.platform import Platform


def deliver(platform, topic, payload):
    """A message as the broker would hand it to the hub (no broker needed)."""
    data = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    data = data.encode() if isinstance(data, str) else data
    platform.mqtt._on_message(None, None, SimpleNamespace(topic=topic, payload=data))


def node_ids(platform, plugin):
    return [n["id"] for n in platform.plugins.settings_of(plugin)["nodes"]]


def plugin(platform, name):
    return platform.plugins._record(name).instance


@pytest.fixture(autouse=True)
def broker_up(monkeypatch):
    """Plugins see a connected broker (no real one runs in tests)."""
    from hortis.core.mqtt import MqttHub
    monkeypatch.setattr(MqttHub, "connected", property(lambda self: True))


@pytest.fixture
def sent(platform, monkeypatch):
    """Messages the plugins publish (the hub isn't connected in tests)."""
    out = []
    monkeypatch.setattr(platform.mqtt, "publish", lambda topic, payload, **kw: out.append((topic, payload)) or True)
    return out


def test_atmino_nodes_are_found_and_kept_apart(platform):
    platform.plugins.enable("atmino")
    deliver(platform, "atmino/atmino-room1/sensor_out", {"temperature_c": 21.0, "co2_ppm": 600})
    deliver(platform, "atmino/atmino-room2/sensor_out", {"temperature_c": 25.0, "co2_ppm": 900})
    deliver(platform, "atmino/sensor_out", {"temperature_c": 19.0})            # older firmware
    deliver(platform, "atmino/atmino-room1/sensor_out", {"temperature_c": 21.1})  # within the log interval

    assert wait_for(lambda: len(node_ids(platform, "atmino")) == 3, timeout=6)
    assert set(node_ids(platform, "atmino")) == {"atmino-room1", "atmino-room2", "atmino"}
    # remembered in the settings file
    stored = json.loads((platform.config_dir / "plugins" / "atmino" / "settings.json").read_text())
    assert {n["id"] for n in stored["nodes"]} == {"atmino-room1", "atmino-room2", "atmino"}

    rows = platform.db.readings(kind="environment")
    by_device = {}
    for r in rows:
        by_device.setdefault(r["device_id"], []).append(r["payload"]["temperature_c"])
    assert by_device == {"atmino-room1": [21.0], "atmino-room2": [25.0], "atmino": [19.0]}
    assert all(r["source"] == "atmino" for r in rows)

    st = plugin(platform, "atmino").status()
    assert st["state"] == "receiving" and st["summary"] == "3/3 nodes receiving"
    assert {n["id"]: n["latest"]["values"]["temperature_c"] for n in st["nodes"]}["atmino-room1"] == 21.1


def test_each_node_is_a_capture_provider(platform):
    platform.plugins.enable("atmino")
    platform.plugins.update("atmino", settings={"nodes": [
        {"id": "atmino-room1", "name": "Room 1"}, {"id": "atmino-room2", "name": "Room 2"}, {"id": "atmino", "name": ""}]})
    deliver(platform, "atmino/atmino-room1/sensor_out", {"temperature_c": 21.0})
    deliver(platform, "atmino/sensor_out", {"temperature_c": 19.0})

    names = {p["name"] for p in platform.capture.providers()}
    assert {"atmino.atmino-room1", "atmino.atmino-room2", "atmino"} <= names

    result = platform.capture.capture()
    items = result["items"]
    assert items["atmino.atmino-room1"]["ok"]
    assert items["atmino.atmino-room1"]["payload"]["node"] == "atmino-room1"
    assert items["atmino.atmino-room1"]["payload"]["values"] == {"temperature_c": 21.0}
    assert items["atmino"]["payload"]["values"] == {"temperature_c": 19.0}
    assert not items["atmino.atmino-room2"]["ok"]                 # listed, but never heard from
    assert "no reading" in items["atmino.atmino-room2"]["error"]
    assert result["status"] == "partial"

    st = plugin(platform, "atmino").status()
    assert [n["name"] for n in st["nodes"]] == ["Room 1", "Room 2", "atmino"]

    # a stale node fails its item with how old the reading is
    p = plugin(platform, "atmino")
    p.nodes["atmino-room1"].latest["time"] -= 120
    item = platform.capture.capture()["items"]["atmino.atmino-room1"]
    assert not item["ok"] and "120 s old" in item["error"]
    assert any(w.startswith("Room 1: no data") for w in p.status()["warnings"])

    # removing a node from the list removes its capture provider
    platform.plugins.update("atmino", settings={"nodes": [{"id": "atmino-room1", "name": "Room 1"}]})
    names = {p["name"] for p in platform.capture.providers()}
    assert "atmino.atmino-room1" in names and "atmino.atmino-room2" not in names and "atmino" not in names


def test_auto_add_off_and_bad_names(platform):
    platform.plugins.enable("atmino")
    platform.plugins.update("atmino", settings={"auto_add": False, "nodes": [{"id": "known", "name": ""}]})
    deliver(platform, "atmino/stranger/sensor_out", {"temperature_c": 30.0})
    deliver(platform, "atmino/known/sensor_out", {"temperature_c": 20.0})
    deliver(platform, "atmino/has space/sensor_out", {"temperature_c": 1.0})
    time.sleep(2.5)
    assert node_ids(platform, "atmino") == ["known"]
    assert [r["device_id"] for r in platform.db.readings(kind="environment")] == ["known"]

    platform.plugins.update("atmino", settings={"auto_add": True})
    deliver(platform, "atmino/has space/sensor_out", {"temperature_c": 1.0})    # still not a usable name
    deliver(platform, "atmino/stranger/sensor_out", {"temperature_c": 30.0})
    assert wait_for(lambda: node_ids(platform, "atmino") == ["known", "stranger"], timeout=6)


def test_topic_without_plus_is_one_node(platform):
    platform.plugins.enable("atmino")
    platform.plugins.update("atmino", settings={"topic": "greenhouse/env", "legacy_topic": ""})
    deliver(platform, "greenhouse/env", {"temperature_c": 22.0})
    assert wait_for(lambda: node_ids(platform, "atmino") == ["atmino"], timeout=6)
    assert platform.db.readings(kind="environment")[0]["device_id"] == "atmino"


def test_nutrino_levels_commands_and_messages(platform, client, sent):
    platform.plugins.enable("nutrino")
    platform.plugins.update("nutrino", settings={"nodes": [
        {"id": "tankA", "name": "Tank A", "empty_distance_mm": 500, "full_distance_mm": 100},
        {"id": "tankB", "name": "Tank B", "empty_distance_mm": 0, "full_distance_mm": 0},
        {"id": "nutrino", "name": "Old tank", "empty_distance_mm": 400, "full_distance_mm": 200}]})
    deliver(platform, "nutrino/tankA/sensor_out", {"ph": 6.1, "distance_mm": 300})
    deliver(platform, "nutrino/tankB/sensor_out", {"ph": 5.9, "distance_mm": 300})
    deliver(platform, "nutrino/sensor_out", {"ph": 6.5, "distance_mm": 300})
    levels = {r["device_id"]: r["payload"].get("level_pct") for r in platform.db.readings(kind="nutrient_solution")}
    assert levels == {"tankA": 50.0, "tankB": None, "nutrino": 50.0}

    # commands go to one node's topic only
    r = client.post("/plugins/nutrino/command", json={"command": "calph", "node": "tankB"})
    assert r.status_code == 200, r.json
    r = client.post("/plugins/nutrino/command", json={"command": "cancel", "node": "nutrino"})
    assert r.status_code == 200
    assert sent == [("nutrino/tankB/cmd", "calph"), ("nutrino/cmd", "cancel")]
    assert client.post("/plugins/nutrino/command", json={"command": "calph"}).status_code == 400   # which node?
    assert client.post("/plugins/nutrino/command", json={"command": "calph", "node": "tankZ"}).status_code == 404
    assert client.post("/plugins/nutrino/command", json={"command": "dance", "node": "tankA"}).status_code == 400

    # status messages are kept per node
    deliver(platform, "nutrino/tankB/status_out", "Calibrating PH, PH:6.98, stable: 3/20")
    deliver(platform, "nutrino/status_out", "PH calibration cancelled")
    assert [m["text"] for m in client.get("/plugins/nutrino/messages?node=tankB").json["messages"]] == \
        ["Calibrating PH, PH:6.98, stable: 3/20"]
    assert len(client.get("/plugins/nutrino/messages").json["messages"]) == 2
    nodes = {n["id"]: n for n in plugin(platform, "nutrino").status()["nodes"]}
    assert nodes["nutrino"]["messages"][0]["text"] == "PH calibration cancelled"
    assert nodes["tankA"]["name"] == "Tank A"


def test_nutrino_command_needs_no_node_when_there_is_one(platform, client, sent):
    platform.plugins.enable("nutrino")
    deliver(platform, "nutrino/tankA/sensor_out", {"ph": 6.1})
    assert wait_for(lambda: node_ids(platform, "nutrino") == ["tankA"], timeout=6)
    assert client.post("/plugins/nutrino/command", json={"command": "calec"}).json["node"] == "tankA"
    assert sent == [("nutrino/tankA/cmd", "calec")]


def test_single_node_settings_are_upgraded(tmp_path):
    """Settings saved by the single-node plugins (version 1) keep working."""
    cfg = tmp_path / "config"
    (cfg / "plugins" / "atmino").mkdir(parents=True)
    (cfg / "plugins" / "nutrino").mkdir(parents=True)
    (cfg / "plugins" / "atmino" / "settings.json").write_text(json.dumps(
        {"topic": "atmino/sensor_out", "log_interval_s": 30, "stale_after_s": 30}))
    (cfg / "plugins" / "nutrino" / "settings.json").write_text(json.dumps(
        {"topic": "nutrino/sensor_out", "command_topic": "nutrino/cmd", "status_topic": "nutrino/status_out",
         "empty_distance_mm": 500.0, "full_distance_mm": 100.0, "log_interval_s": 60, "stale_after_s": 30}))
    (cfg / "plugins.json").write_text(json.dumps({"enabled": ["atmino", "nutrino"]}))
    p = Platform(cfg, tmp_path / "data",
                 plugin_dirs=[("built-in", paths.BUILTIN_PLUGINS_DIR, "hortis.plugins")], use_entry_points=False)
    p.start()
    try:
        a, n = p.plugins.settings_of("atmino"), p.plugins.settings_of("nutrino")
        assert a["topic"] == "atmino/+/sensor_out" and a["legacy_topic"] == "atmino/sensor_out"
        assert a["log_interval_s"] == 30
        assert n["topic"] == "nutrino/+/sensor_out" and n["command_topic"] == "nutrino/+/cmd"
        assert n["nodes"] == [{"id": "nutrino", "name": "", "empty_distance_mm": 500.0, "full_distance_mm": 100.0}]
        assert not p.plugins._record("nutrino").settings_warnings
        # the old node keeps its device id and its tank level
        deliver(p, "nutrino/sensor_out", {"distance_mm": 300})
        deliver(p, "atmino/sensor_out", {"temperature_c": 20})
        assert p.db.readings(kind="nutrient_solution")[0]["payload"]["level_pct"] == 50.0
        assert p.db.readings(kind="environment")[0]["device_id"] == "atmino"
    finally:
        p.stop()
