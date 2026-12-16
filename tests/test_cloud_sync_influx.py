"""Cloud sync to InfluxDB: capture events as points that link InfluxDB data to the images."""

import re

import pytest

pytest.importorskip("influxdb_client_3")


class FakeInflux:
    def __init__(self):
        self.lines = []

    def write(self, record):
        self.lines += [p.to_line_protocol() for p in record]

    def close(self):
        pass


@pytest.fixture
def sync(platform, monkeypatch):
    """The running cloud_sync plugin with InfluxDB on, writing to a fake client."""
    platform.plugins.enable("cloud_sync")
    platform.plugins.update("cloud_sync", settings={"influx_enabled": True})
    plugin = platform.plugins._record("cloud_sync").instance
    fake = FakeInflux()
    monkeypatch.setattr(plugin, "_influx", lambda: fake)
    plugin.fake = fake
    return plugin


def capture_lines(fake):
    return [line for line in fake.lines if line.startswith("capture,")]


def add_providers(platform):
    def sensor(req):
        return {"kind": "environment", "node": "room1", "values": {"temperature_c": 21.5, "co2_ppm": 610}, "age_s": 0.4}

    def camera(req):
        req.image_dir.mkdir(parents=True, exist_ok=True)
        rows = []
        for stream in ("rgb", "depth"):
            f = req.image_dir / f"top_{stream}.png"
            f.write_bytes(b"png")
            rows.append(req.add_image("top", stream, f)["file_path"])
        return {"camera": "top", "streams": ["rgb", "depth"], "files": rows}

    def broken(req):
        raise RuntimeError("not connected")

    platform.capture.register("atmino.room1", sensor, owner="test")
    platform.capture.register("camera.top", camera, owner="test")
    platform.capture.register("motion", broken, owner="test")


def test_a_capture_becomes_one_point(platform, sync):
    platform.experiments.create("LETTUCE003")
    add_providers(platform)
    cap = platform.capture.capture(trigger="routine", run_id="20261216-1400-9f3e",
                                   location={"x": 250.0, "y": 120.5, "z": 30.0, "waypoint": 3, "name": "tray B"})

    sent = sync.sync_influx()
    assert sent["capture_events"] == 1
    [line] = capture_lines(sync.fake)
    tags, fields, _ = re.split(r"(?<!\\) ", line)      # spaces in tag values are escaped
    assert "experiment_id=LETTUCE003" in tags and "trigger=routine" in tags and "status=partial" in tags
    assert "run_id=20261216-1400-9f3e" in tags and "waypoint=3" in tags and "waypoint_name=tray\\ B" in tags
    cid = cap["capture_id"]
    images = {r["stream"]: r for r in platform.db.get_capture(cid)["images"]}
    for expected in (f'capture_id="{cid}"', "image_count=2i",
                     "location.x=250", "location.y=120.5", "location.z=30",
                     "atmino.room1.ok=1i", "atmino.room1.temperature_c=21.5", "atmino.room1.co2_ppm=610",
                     "motion.ok=0i", "camera.top.ok=1i", "switches.ok=1i",
                     f'image.top_rgb="{images["rgb"]["file_path"]}"', f'image.top_rgb.id={images["rgb"]["id"]}i',
                     f'image.top_depth="{images["depth"]["file_path"]}"'):
        assert expected in fields, expected
    assert images["rgb"]["file_path"] == f"images/LETTUCE003/{cid[:8]}/{cid}/top_rgb.png"
    assert "location.waypoint" not in fields                  # the waypoint is a tag
    assert "atmino.room1.age_s" not in fields and "atmino.room1.kind" not in fields   # only the values

    # sent once: the next round has nothing new
    assert sync.sync_influx()["capture_events"] == 0
    assert len(capture_lines(sync.fake)) == 1


def test_running_captures_wait_unless_interrupted(platform, sync):
    db = platform.db
    db.create_capture("A-running", "manual", None)                       # still running
    db.create_capture("B-done", "manual", None)
    db.finish_capture("B-done", "ok")
    assert sync.sync_influx()["capture_events"] == 0                       # B waits behind A
    assert db.get_sync_position("influxdb", "capture_events") == 0
    assert sync.status()["backlog"]["influxdb"] >= 2

    db.finish_capture("A-running", "ok")
    assert sync.sync_influx()["capture_events"] == 2

    # a capture left "running" by a stopped HORTIS is sent after an hour, as it is
    db.create_capture("C-interrupted", "manual", None)
    with db.connect() as conn:
        conn.execute("UPDATE capture_events SET time = '2026-01-01T00:00:00.000+00:00' WHERE capture_id = 'C-interrupted'")
    assert sync.sync_influx()["capture_events"] == 1
    assert "status=running" in capture_lines(sync.fake)[-1]


def test_capture_events_can_be_turned_off(platform, sync):
    platform.db.insert_reading("atmino", "room1", "environment", {"temperature_c": 20.0}, None)
    platform.capture.capture()
    platform.plugins.update("cloud_sync", settings={"influx_captures": False})
    sent = sync.sync_influx()
    assert "capture_events" not in sent and sent["readings"] == 1
    assert capture_lines(sync.fake) == []
    assert platform.db.get_sync_position("influxdb", "capture_events") == 0

    # turned on later: the captures made meanwhile are sent then
    platform.plugins.update("cloud_sync", settings={"influx_captures": True})
    assert sync.sync_influx()["capture_events"] == 1
