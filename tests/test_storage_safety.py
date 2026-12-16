"""Storage safety: schema upgrade with backup, missing/damaged database, disk guard, backups,
database export, and archiving images to S3 (with a fake S3)."""

import os
import shutil
import sqlite3
import sys
import types
from collections import namedtuple
from datetime import datetime

import pytest

from conftest import wait_for
from hortis import paths
from hortis.core.platform import Platform

Usage = namedtuple("Usage", "total used free")
GB = 10 ** 9


def make_platform(tmp_path, **kw):
    p = Platform(tmp_path / "config", tmp_path / "data",
                 plugin_dirs=[("built-in", paths.BUILTIN_PLUGINS_DIR, "hortis.plugins")], use_entry_points=False, **kw)
    return p


def client_for(p):
    from hortis.web import create_app
    app, _ = create_app(p)
    app.testing = True
    return app.test_client()


# ============================================================================ database
def test_v1_database_is_upgraded_after_a_backup(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    conn = sqlite3.connect(data / "hortis.db")
    conn.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO meta VALUES ('schema_version', '1');
        CREATE TABLE images (id INTEGER PRIMARY KEY AUTOINCREMENT, capture_id TEXT, time TEXT NOT NULL,
            experiment_id TEXT, camera_id TEXT NOT NULL, stream TEXT NOT NULL, file_path TEXT NOT NULL,
            size_bytes INTEGER, meta TEXT);
        INSERT INTO images (time, camera_id, stream, file_path) VALUES ('t', 'top', 'rgb', 'a.png');""")
    conn.commit()
    conn.close()
    p = make_platform(tmp_path)
    backups = [b["name"] for b in p.backups.list()]
    assert len(backups) == 1 and backups[0].endswith("-before-v3.db")     # one backup, before all upgrades
    assert p.db.query("SELECT file_path, s3_key, archived_at FROM images") == [
        {"file_path": "a.png", "s3_key": None, "archived_at": None}]
    old = sqlite3.connect(p.backups.folder / backups[0])
    assert old.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "1"
    old.close()


def test_deleted_database_is_recreated_and_reported(tmp_path):
    p = make_platform(tmp_path)
    c = client_for(p)
    p.db.insert_reading("a", "a", "k", {"v": 1}, None)
    os.remove(p.db.path)
    p.db.insert_reading("a", "a", "k", {"v": 2}, None)          # recording continues
    assert p.db.counts()["readings"] == 1
    issues = {i["id"]: i for i in p.health.check()}
    assert issues["database_missing"]["level"] == "critical" and issues["database_missing"]["dismissible"]
    assert c.post("/api/health/database_missing/dismiss").status_code == 200
    assert "database_missing" not in {i["id"] for i in p.health.check()}


def test_unopenable_database_is_moved_aside(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "hortis.db").write_bytes(b"this is not a database at all" * 100)
    p = make_platform(tmp_path)
    assert p.db.moved_aside and os.path.exists(p.db.moved_aside)
    assert p.db.quick_check() == "ok"
    assert "database_moved" in {i["id"] for i in p.health.check()}


def test_write_failure_is_critical(tmp_path, monkeypatch):
    p = make_platform(tmp_path)

    def full():
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(p.db, "heartbeat", full)
    issue = {i["id"]: i for i in p.health.check()}["database_write"]
    assert issue["level"] == "critical" and "drive is full" in issue["message"]


# ============================================================================ disk guard
def test_disk_guard_warns_and_never_blocks(tmp_path, monkeypatch):
    from hortis.core import health
    p = make_platform(tmp_path)
    c = client_for(p)
    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Usage(100 * GB, 92 * GB, 8 * GB))
    issue = {i["id"]: i for i in p.health.check()}["disk"]
    assert issue["level"] == "warning" and not issue["dismissible"]
    assert issue["actions"][0]["label"] == "Set up cloud sync"
    assert c.post("/api/health/disk/dismiss").status_code == 409

    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Usage(100 * GB, 99 * GB, 1 * GB))
    issue = {i["id"]: i for i in p.health.check()}["disk"]
    assert issue["level"] == "critical"

    # recording (and images) still work
    p.capture.register("cam", lambda req: (req.image_dir.mkdir(parents=True, exist_ok=True),
                                           (req.image_dir / "x.png").write_bytes(b"png"),
                                           req.add_image("cam", "rgb", req.image_dir / "x.png"))[2], "t")
    assert p.capture.capture()["status"] == "ok"

    # with cloud sync + S3 set up, it points to archiving instead
    p.plugins.discover()
    p.plugins.update("cloud_sync", {"s3_enabled": True, "s3_bucket": "b"})
    p.plugins._state["enabled"].append("cloud_sync")
    issue = {i["id"]: i for i in p.health.check()}["disk"]
    assert issue["actions"][0]["label"] == "Archive images"

    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Usage(100 * GB, 50 * GB, 50 * GB))
    assert "disk" not in {i["id"] for i in p.health.check()}
    assert c.get("/api/state").json["health"]["storage"]["free_bytes"] == 50 * GB


# ============================================================================ backups
def test_backups_rotate_list_download_delete(tmp_path):
    p = make_platform(tmp_path)
    c = client_for(p)
    p.system.update({"backup_keep": 2})
    folder = p.backups.folder
    folder.mkdir(parents=True, exist_ok=True)
    for day in ("20261201", "20261202", "20261203"):
        shutil.copy(p.db.path, folder / f"hortis-{day}-0315.db")
    r = c.post("/api/backups")
    assert r.status_code == 201
    names = [b["name"] for b in c.get("/api/backups").json["backups"]]
    daily = sorted(n for n in names if n.count("-") == 2)
    assert daily == ["hortis-20261202-0315.db", "hortis-20261203-0315.db"]   # kept the newest 2
    assert r.json["name"] in names and r.json["name"].endswith("-manual.db")  # manual ones stay

    d = c.get(f"/api/backups/{r.json['name']}")
    assert d.status_code == 200 and d.data[:15] == b"SQLite format 3"
    assert c.get("/api/backups/..%2F..%2Fconfig%2Fsystem.json").status_code == 404
    assert c.delete(f"/api/backups/{r.json['name']}").status_code == 200
    assert r.json["name"] not in [b["name"] for b in p.backups.list()]


def test_daily_backup_at_its_time_and_catch_up(tmp_path):
    p = make_platform(tmp_path)
    p.system.update({"backup_time": "03:15"})
    p.backups._last_check = datetime(2026, 12, 16, 3, 14)
    p.backups.tick(datetime(2026, 12, 16, 3, 15, 30))
    assert len([b for b in p.backups.list() if b["kind"] == "daily"]) == 1
    p.backups.tick(datetime(2026, 12, 16, 3, 16))                         # not twice
    assert len(p.backups.list()) == 1
    q = make_platform(tmp_path / "other")
    q.backups.catch_up()                                                  # never backed up: do it now
    assert len(q.backups.list()) == 1


def test_backup_failure_is_reported(tmp_path):
    p = make_platform(tmp_path)
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x")
    p.system.update({"backup_dir": str(blocker / "sub")})
    from hortis.core.backups import BackupError
    with pytest.raises(BackupError):
        p.backups.backup_now()
    assert {i["id"]: i for i in p.health.check()}["backups"]["title"] == "Database backup failed"


def test_database_export_leaves_nothing_behind(tmp_path):
    data = tmp_path / "data"
    (data / "exports").mkdir(parents=True)
    (data / "exports" / "hortis-20261209-2145.db").write_bytes(b"old")
    p = make_platform(tmp_path)
    p.start()
    try:
        assert not (data / "exports").exists()                           # old leftover cleared
        c = client_for(p)
        r = c.get("/api/export/database")
        assert r.status_code == 200 and r.data[:15] == b"SQLite format 3"
        r.close()
        assert not [f for f in os.listdir(data) if f.startswith(".export-")]
    finally:
        p.stop()


# ============================================================================ archiving (fake S3)
class FakeS3:
    def __init__(self):
        self.objects = {}

    def upload_file(self, path, bucket, key):
        self.objects[(bucket, key)] = os.path.getsize(path)

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            err = Exception("Not Found")
            err.response = {"Error": {"Code": "404"}}
            raise err
        return {"ContentLength": self.objects[(Bucket, Key)]}

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://s3.example/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"


@pytest.fixture
def fake_s3(monkeypatch):
    s3 = FakeS3()
    mod = types.ModuleType("boto3")
    mod.client = lambda *a, **k: s3
    monkeypatch.setitem(sys.modules, "boto3", mod)
    return s3


def test_archive_deletes_only_confirmed_images(tmp_path, fake_s3):
    p = make_platform(tmp_path)
    p.start()
    try:
        c = client_for(p)
        p.experiments.create("EXP1")

        def camera(req):
            req.image_dir.mkdir(parents=True, exist_ok=True)
            f = req.image_dir / "top_rgb.png"
            f.write_bytes(os.urandom(5000))
            req.add_image("top", "rgb", f)
            (req.image_dir / "top_metadata.json").write_text("{}")
            return {}
        p.capture.register("camera.top", camera, "test")
        caps = [p.capture.capture() for _ in range(4)]

        p.plugins.update("cloud_sync", {"s3_enabled": True, "s3_bucket": "bkt", "s3_prefix": "hortis"})
        assert c.post("/api/plugins/cloud_sync/enable").status_code == 200
        plugin = p.plugins.records["cloud_sync"].instance
        assert plugin.sync_images()["uploaded"] == 4
        assert p.db.query("SELECT s3_key FROM images WHERE id = 1")[0]["s3_key"] == \
            f"s3://bkt/hortis/{caps[0]['images'][0]['file_path']}"

        # a 5th image not uploaded yet, and one whose S3 copy differs
        p.capture.capture()
        key2 = p.db.query("SELECT s3_key FROM images WHERE id = 2")[0]["s3_key"][len("s3://bkt/"):]
        fake_s3.objects[("bkt", key2)] = 1

        info = c.get("/plugins/cloud_sync/archive?experiment=EXP1").json
        assert info["local"] == 5 and info["uploaded_local"] == 4 and info["s3_ready"]
        assert c.post("/plugins/cloud_sync/archive", json={"experiment": "EXP1"}).status_code == 202
        assert wait_for(lambda: plugin.archive_job["state"] != "running", 10)
        job = plugin.archive_job
        assert (job["state"], job["archived"], job["mismatched"], job["not_uploaded"]) == ("done", 3, 1, 1)
        assert job["freed_bytes"] == 3 * 5000

        rows = {r["id"]: r for r in p.db.images_for("EXP1")}
        assert [i for i, r in rows.items() if r["archived_at"]] == [1, 3, 4]
        for i in (1, 3, 4):
            assert not (p.data_dir / rows[i]["file_path"]).exists()
            assert (p.data_dir / rows[i]["file_path"]).parent.joinpath("top_metadata.json").exists()
        for i in (2, 5):
            assert (p.data_dir / rows[i]["file_path"]).exists()

        assert c.get("/api/images/1").status_code == 410
        r = c.get("/plugins/cloud_sync/image/1")
        assert r.status_code == 302 and r.headers["Location"].startswith("https://s3.example/bkt/hortis/images/EXP1/")
        assert c.get("/api/images/2").status_code == 200

        import io
        import json
        import zipfile
        z = zipfile.ZipFile(io.BytesIO(c.get("/api/export/images.zip?experiment=EXP1").data))
        pngs = [n for n in z.namelist() if n.endswith(".png")]
        assert len(pngs) == 2
        index = json.loads(z.read("images.json"))
        assert len(index) == 5 and sum(1 for x in index if x["archived_at"]) == 3

        exp = {e["experiment_id"]: e for e in c.get("/api/experiments").json["experiments"]}["EXP1"]
        assert exp["images"] == 5 and exp["images_archived"] == 3 and exp["images_local_bytes"] == 2 * 5000
        cap = c.get(f"/api/captures/{caps[0]['capture_id']}").json
        assert cap["images"][0]["archived_at"]
    finally:
        p.stop()


def test_archive_needs_s3(tmp_path, fake_s3):
    p = make_platform(tmp_path)
    p.start()
    try:
        c = client_for(p)
        c.post("/api/plugins/cloud_sync/enable")
        r = c.post("/plugins/cloud_sync/archive", json={"experiment": "X"})
        assert r.status_code == 409 and "S3" in r.json["error"]
    finally:
        p.stop()


def test_backups_and_health_ui_render(tmp_path):
    p = make_platform(tmp_path)
    c = client_for(p)
    html = c.get("/settings").get_data(as_text=True)
    assert 'id="health-banner"' in html
