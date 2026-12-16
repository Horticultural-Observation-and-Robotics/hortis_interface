"""The logbook: entries, edits with history, soft delete, photos, exports, system entries,
the schema upgrade, and its cloud sync (InfluxDB annotations, S3 photos)."""

import csv
import io
import re
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from conftest import wait_for
from hortis.core import health
from hortis.core.platform import Platform

JPEG = b"\xff\xd8\xff\xe0" + b"jpeg" * 100


def photo(name="IMG_0042.JPG", data=JPEG):
    return (io.BytesIO(data), name, "image/jpeg")


def add(client, **fields):
    files = fields.pop("photos", [])
    data = {k: str(v) for k, v in fields.items()}
    data["photos"] = files
    return client.post("/api/logbook", data=data, content_type="multipart/form-data")


# ============================================================================ entries
def test_add_list_edit_delete(platform, client):
    platform.experiments.create("LETTUCE003")
    r = add(client, text="Topped up tank A with 20 L", category="intervention", author="Mo",
            subject="nutrino-tankA", photos=[photo(), photo("leak.png")])
    assert r.status_code == 201, r.json
    e = r.json
    assert e["category"] == "intervention" and e["experiment_id"] == "LETTUCE003" and e["source"] == "person"
    assert [p["original_name"] for p in e["photos"]] == ["IMG_0042.JPG", "leak.png"]
    assert e["photos"][1]["file_path"].endswith(".png")
    got = client.get(f"/api/logbook/photos/{e['photos'][0]['id']}")
    assert got.status_code == 200 and got.data == JPEG

    # an entry written later, about an earlier time, with no experiment, as JSON
    earlier = (datetime.now(timezone.utc) - timedelta(hours=10)).isoformat()
    r2 = client.post("/api/logbook", json={"text": "Pump stopped around 3 am", "category": "incident",
                                           "time": earlier, "experiment_id": ""})
    assert r2.status_code == 201 and r2.json["experiment_id"] is None

    entries = client.get("/api/logbook").json["entries"]
    assert [x["text"] for x in entries] == ["Topped up tank A with 20 L", "Pump stopped around 3 am"]   # newest first
    assert [x["id"] for x in client.get("/api/logbook?category=incident").json["entries"]] == [r2.json["id"]]
    assert len(client.get("/api/logbook?experiment=LETTUCE003").json["entries"]) == 1
    assert len(client.get("/api/logbook?experiment=none").json["entries"]) == 1
    assert len(client.get("/api/logbook?q=tank%20a").json["entries"]) == 1
    assert len(client.get("/api/logbook?q=100%25").json["entries"]) == 0          # % is a character, not a wildcard

    # editing keeps the earlier version
    r = client.post(f"/api/logbook/{e['id']}", json={"text": "Topped up tank A with 25 L", "category": "intervention"})
    assert r.status_code == 200
    assert r.json["text"] == "Topped up tank A with 25 L" and r.json["updated_at"]
    assert [v["text"] for v in r.json["history"]] == ["Topped up tank A with 20 L"]
    assert client.post(f"/api/logbook/{e['id']}", json={"text": "Topped up tank A with 25 L"}).json["history"].__len__() == 1

    # deleting hides; restoring shows it again
    assert client.delete(f"/api/logbook/{e['id']}").json["deleted_at"]
    assert len(client.get("/api/logbook").json["entries"]) == 1
    assert len(client.get("/api/logbook?deleted=1").json["entries"]) == 2
    assert client.post(f"/api/logbook/{e['id']}/restore").json["deleted_at"] is None

    # photos: add one later, remove one (hidden, file kept)
    r = client.post(f"/api/logbook/{e['id']}/photos", data={"photos": [photo("later.jpg")]},
                    content_type="multipart/form-data")
    assert len(r.json["photos"]) == 3
    first = r.json["photos"][0]
    assert len(client.delete(f"/api/logbook/{e['id']}/photos/{first['id']}").json["photos"]) == 2
    assert (platform.data_dir / first["file_path"]).exists()


def test_input_is_checked(platform, client):
    assert add(client, text="  ").status_code == 400
    assert add(client, text="x", category="party").status_code == 400
    assert add(client, text="x", category="system").status_code == 400               # people can't write system entries
    assert add(client, text="x", time="2030-01-01T00:00:00Z").status_code == 400      # the future
    assert add(client, text="x", time="yesterday").status_code == 400
    assert add(client, text="x", time="2026-01-01T10:00:00").status_code == 400       # no time zone
    assert add(client, text="x", capture_id="nope").status_code == 400
    assert add(client, text="x", experiment_id="NOPE").status_code == 400
    assert add(client, text="x", photos=[(io.BytesIO(b"%PDF"), "report.pdf", "application/pdf")]).status_code == 400
    assert add(client, text="x", photos=[photo("empty.jpg", b"")]).status_code == 400
    assert client.get("/api/logbook/999").status_code == 404
    assert client.get("/api/logbook?category=party").status_code == 400
    # nothing was kept from the refused requests
    assert client.get("/api/logbook?deleted=1").json["entries"] == []
    assert not list((platform.data_dir / "logbook").rglob("*.*")) if (platform.data_dir / "logbook").exists() else True


def test_too_large_photo_keeps_nothing(platform, client, monkeypatch):
    from hortis.core import logbook
    monkeypatch.setattr(logbook, "MAX_PHOTO_BYTES", 1000)
    r = add(client, text="with photos", photos=[photo("ok.jpg", b"x" * 500), photo("big.jpg", b"x" * 2000)])
    assert r.status_code == 413 and "big.jpg" in r.json["error"]
    assert client.get("/api/logbook").json["entries"] == []
    assert [f for f in (platform.data_dir / "logbook").rglob("*") if f.is_file()] == []


def test_note_about_a_capture(platform, client):
    cap = platform.capture.capture()
    e = add(client, text="Tip burn on row 3", capture_id=cap["capture_id"]).json
    assert e["capture_id"] == cap["capture_id"]
    assert [x["id"] for x in client.get(f"/api/logbook?capture={cap['capture_id']}").json["entries"]] == [e["id"]]


def test_exports(platform, client):
    platform.experiments.create("EXP1")
    add(client, text='Dosed "Part A", 10 mL\nthen mixed', category="intervention", photos=[photo()])
    rows = list(csv.DictReader(io.StringIO(client.get("/api/export/logbook.csv?experiment=EXP1").data.decode())))
    assert rows[0]["text"] == 'Dosed "Part A", 10 mL\nthen mixed' and rows[0]["photos"].startswith("logbook/")
    z = zipfile.ZipFile(io.BytesIO(client.get("/api/export/logbook.zip").data))
    assert "logbook.csv" in z.namelist() and rows[0]["photos"] in z.namelist()


def test_subjects(platform, client):
    platform.plugins.enable("virtual_switches")
    platform.plugins.update("virtual_switches", settings={"switches": [{"key": "leds", "name": "LED lights", "kind": "light"}]})
    subjects = client.get("/api/logbook/subjects").json["subjects"]
    assert {"value": "virtual_switches.leds", "label": "LED lights", "kind": "switch"} in subjects


# ============================================================================ system entries
def test_system_entries_are_kept_once(platform):
    first = platform.logbook.system("Something happened", subject="motion")
    assert first["source"] == "system" and first["category"] == "system" and first["author"] == "HORTIS"
    assert platform.logbook.system("Something happened", subject="motion") is None          # within 10 min
    assert platform.logbook.system("Something else", subject="motion") is not None


def test_low_disk_and_database_problems_are_logged(tmp_path, monkeypatch):
    from collections import namedtuple
    Usage = namedtuple("Usage", "total used free")
    GB = 1024 ** 3
    p = Platform(tmp_path / "config", tmp_path / "data", plugin_dirs=[], use_entry_points=False)
    p.start()
    try:
        monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Usage(100 * GB, 92 * GB, 8 * GB))
        p.health.check()
        p.health.check()                                          # still a warning: no second entry
        monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Usage(100 * GB, 99 * GB, 1 * GB))
        p.health.check()                                          # worse: critical
        monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Usage(100 * GB, 50 * GB, 50 * GB))
        p.health.check()                                          # fixed: nothing
        texts = [e["text"] for e in p.logbook.list(source="system")]
        assert len(texts) == 2
        assert texts[0].startswith("Data drive almost full") and texts[1].startswith("Data drive getting full")

        (p.data_dir / "hortis.db").unlink()                       # deleted while running
        p.capture.capture()
        p.health.check()
        assert any(e["text"].startswith("The database file was replaced") for e in p.logbook.list(source="system"))
    finally:
        p.stop()


def test_estop_is_logged(platform, client, monkeypatch):
    kiichigo = pytest.importorskip("kiichigo")
    from fake_kiichigo import FakeController
    real = kiichigo.Controller
    monkeypatch.setattr(kiichigo, "Controller", lambda port, **kw: real(transport=FakeController(), **kw))
    assert client.post("/api/plugins/motion/enable").status_code == 200
    plugin = platform.plugins.records["motion"].instance
    assert wait_for(lambda: plugin.conn_state == "connected")
    assert client.post("/plugins/motion/estop").status_code == 200
    assert wait_for(lambda: platform.logbook.list(source="system"))
    [e] = platform.logbook.list(source="system")
    assert e["text"].startswith("E-STOP pressed in HORTIS") and e["subject"] == "motion"
    assert e["author"] == "HORTIS"


# ============================================================================ schema upgrade
def test_v2_database_gets_the_logbook_after_a_backup(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    conn = sqlite3.connect(data / "hortis.db")
    conn.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO meta VALUES ('schema_version', '2');
        CREATE TABLE readings (id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, experiment_id TEXT,
            source TEXT NOT NULL, device_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);
        INSERT INTO readings (time, source, device_id, kind, payload) VALUES ('t', 'a', 'a', 'environment', '{}');""")
    conn.commit()
    conn.close()
    p = Platform(tmp_path / "config", data, plugin_dirs=[], use_entry_points=False)
    assert [b["name"] for b in p.backups.list()][0].endswith("-before-v3.db")
    assert p.db.query("SELECT value FROM meta WHERE key = 'schema_version'")[0]["value"] == "3"
    assert len(p.db.query("SELECT * FROM readings")) == 1
    assert p.logbook.system("works") is not None


# ============================================================================ cloud sync
class FakeInflux:
    def __init__(self):
        self.lines = []

    def write(self, record):
        self.lines += [pt.to_line_protocol() for pt in record]

    def close(self):
        pass


def fields_of(line):
    """(tags, fields, timestamp) of a line: spaces in tags are escaped, text fields may have spaces."""
    tags, rest = re.split(r"(?<!\\) ", line, maxsplit=1)
    fields, ts = rest.rsplit(" ", 1)
    assert not re.search(r"(^|,)entry_id=", fields)          # a tag can't also be a field (InfluxDB 3)
    return tags, fields, ts


def test_logbook_to_influxdb(platform, client, monkeypatch):
    pytest.importorskip("influxdb_client_3")
    platform.plugins.enable("cloud_sync")
    platform.plugins.update("cloud_sync", settings={"influx_enabled": True})
    plugin = platform.plugins.records["cloud_sync"].instance
    fake = FakeInflux()
    monkeypatch.setattr(plugin, "_influx", lambda: fake)
    platform.experiments.create("EXP1")

    e = add(client, text="Replaced the EC probe", category="maintenance", author="Mo", photos=[photo()]).json
    assert plugin.sync_influx()["logbook"] == 1
    [line] = [x for x in fake.lines if x.startswith("logbook,")]
    tags, fields, _ = fields_of(line)
    assert f"entry_id={e['id']}" in tags and "category=maintenance" in tags and "experiment_id=EXP1" in tags
    assert 'text="Replaced the EC probe"' in fields and "photo_count=1i" in fields and "deleted=0i" in fields
    assert plugin.sync_influx()["logbook"] == 0                                      # nothing new

    # an edit of the text is sent again at the same place (replaces the point)
    client.post(f"/api/logbook/{e['id']}", json={"text": "Replaced and calibrated the EC probe"})
    assert plugin.sync_influx()["logbook"] == 1
    tags2, fields2, ts2 = fields_of([x for x in fake.lines if x.startswith("logbook,")][-1])
    assert tags2 == tags and "calibrated" in fields2 and "edited=1i" in fields2

    # moved to another time and category: the old place is marked deleted, the new one written
    earlier = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    client.post(f"/api/logbook/{e['id']}", json={"time": earlier, "category": "incident"})
    n = len(fake.lines)
    assert plugin.sync_influx()["logbook"] == 1
    old, new = [fields_of(x) for x in fake.lines[n:]]
    assert old[0] == tags and "deleted=1i" in old[1] and old[2] == ts2
    assert "category=incident" in new[0] and "deleted=0i" in new[1] and new[2] != ts2

    # deleted: sent with deleted=1
    client.delete(f"/api/logbook/{e['id']}")
    assert plugin.sync_influx()["logbook"] == 1
    assert "deleted=1i" in fake.lines[-1]

    platform.plugins.update("cloud_sync", settings={"influx_logbook": False})
    add(client, text="not sent")
    assert "logbook" not in plugin.sync_influx()


def test_logbook_photos_to_s3(platform, client, monkeypatch):
    uploads = []

    class S3:
        def upload_file(self, path, bucket, key):
            uploads.append((bucket, key))

    platform.plugins.enable("cloud_sync")
    platform.plugins.update("cloud_sync", settings={"s3_enabled": True, "s3_bucket": "bkt", "s3_prefix": "hortis"})
    plugin = platform.plugins.records["cloud_sync"].instance
    monkeypatch.setattr(plugin, "_s3", lambda: S3())
    e = add(client, text="leak", photos=[photo("a.jpg"), photo("b.jpg")]).json
    client.delete(f"/api/logbook/{e['id']}/photos/{e['photos'][1]['id']}")     # removed before upload: stays local
    assert plugin.sync_logbook_photos() == {"uploaded": 1}
    assert uploads == [("bkt", "hortis/" + e["photos"][0]["file_path"])]
    row = platform.db.get_log_photo(e["photos"][0]["id"])
    assert row["s3_key"] == f"s3://bkt/hortis/{e['photos'][0]['file_path']}"
    assert plugin.sync_logbook_photos() == {"uploaded": 0}
