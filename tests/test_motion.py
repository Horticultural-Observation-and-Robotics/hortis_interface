"""Motion plugin through the real kiichigo.Controller, talking to a fake controller."""

import pytest

kiichigo = pytest.importorskip("kiichigo")

from conftest import wait_for  # noqa: E402
from fake_kiichigo import FakeController  # noqa: E402


@pytest.fixture
def motion(platform, client, monkeypatch):
    fakes = []
    real = kiichigo.Controller

    def make(port, **kw):
        fakes.append(FakeController())
        return real(transport=fakes[-1], **kw)
    monkeypatch.setattr(kiichigo, "Controller", make)
    platform.plugins.update("motion", {"waypoints": [
        {"name": "A", "x": 100, "y": 100, "z": 0, "settle_s": 0, "speed": 1},
        {"name": "B", "x": 300, "y": 200, "z": 0, "settle_s": 0, "speed": 1}],
        "speed_fraction": 1.0, "park_x": 0, "park_y": 0, "park_z": 0, "log_interval_s": 0})
    r = client.post("/api/plugins/motion/enable")
    assert r.status_code == 200, r.json
    plugin = platform.plugins.records["motion"].instance
    assert wait_for(lambda: plugin.conn_state == "connected")
    plugin.fakes = fakes
    return plugin


def job_done(client):
    j = client.get("/plugins/motion/state").json["job"]
    return j and j["state"] != "running"


def test_manual_control(motion, client):
    assert client.post("/plugins/motion/enable", json={"on": True}).json["ok"]
    assert client.post("/plugins/motion/home", json={}).status_code == 200
    assert wait_for(lambda: job_done(client), 10)
    st = client.get("/plugins/motion/state").json
    assert st["job"]["state"] == "done" and all(st["pose"]["homed"].values())

    r = client.post("/plugins/motion/move", json={"x": 5000})
    assert r.status_code == 400 and "outside the workspace" in r.json["error"]
    assert client.post("/plugins/motion/move", json={"x": 20, "y": 10}).status_code == 200
    assert wait_for(lambda: job_done(client), 10)
    pos = client.get("/plugins/motion/state").json["pose"]["position"]
    assert pos["x"] == pytest.approx(20, abs=0.01) and pos["y"] == pytest.approx(10, abs=0.01)

    client.post("/plugins/motion/estop")
    assert wait_for(lambda: client.get("/plugins/motion/state").json["pose"]["state"] == "ALARM")
    assert client.post("/plugins/motion/move", json={"x": 30}).status_code in (200, 409)
    assert wait_for(lambda: job_done(client), 10)
    client.post("/plugins/motion/clear_alarm")
    assert wait_for(lambda: client.get("/plugins/motion/state").json["pose"]["state"] == "IDLE")


def test_routine_captures_at_each_waypoint(motion, client, platform):
    platform.experiments.create("EXP1")
    assert client.post("/plugins/motion/routine/run").status_code == 200
    assert wait_for(lambda: job_done(client), 20)
    run = client.get("/plugins/motion/state").json["routine"]["last_run"]
    assert run["state"] == "done", run
    assert len(run["captures"]) == 2
    caps = platform.db.recent_captures("EXP1")
    assert {c["run_id"] for c in caps} == {run["run_id"]}
    locs = sorted((c["location"]["waypoint"], round(c["location"]["x"])) for c in caps)
    assert locs == [(1, 100), (2, 300)]
    full = platform.db.get_capture(caps[0]["capture_id"])
    assert any(i["provider"] == "motion" and i["ok"] for i in full["items"])
    pose = client.get("/plugins/motion/state").json["pose"]
    assert pose["enabled"] is False                       # disable_after_routine
    assert pose["position"]["x"] == pytest.approx(0, abs=0.01)


def test_lost_connection_reconnects(motion, client):
    first = motion.fakes[0]
    first.close()
    assert wait_for(lambda: len(motion.fakes) > 1 and motion.conn_state == "connected", 10)


def test_kiichigo_version_in_the_state_and_warnings(motion, client, monkeypatch):
    import hortis.plugins.motion as m
    state = client.get("/plugins/motion/state").json
    assert state["kiichigo"] == {"installed": m.kiichigo_installed(), "tested": m.KIICHIGO_TESTED}
    assert state["controller"]["protocol_version"] == kiichigo.protocol.PROTOCOL_VERSION
    assert not any("kiichigo" in w for w in motion.status()["warnings"])

    # a Pi that installed kiichigo from its development branch before HORTIS pinned a version
    monkeypatch.setattr(m, "kiichigo_installed", lambda: "0.2.0")
    warnings = motion.status()["warnings"]
    assert any("kiichigo 0.2.0 is installed" in w for w in warnings), warnings
