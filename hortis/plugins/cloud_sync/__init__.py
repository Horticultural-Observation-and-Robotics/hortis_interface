"""
Cloud sync: copies what HORTIS records to the cloud, incrementally.

    InfluxDB 3      readings, switch events, capture events and logbook entries (for Grafana)
    Amazon S3       image files (and their campi metadata), logbook photos, plus an optional
                    daily copy of the whole SQLite database

The SQLite database and the image folder stay the source of truth: nothing is deleted locally,
except image files you archive (below) after their S3 copy is checked. docs/DATA.md describes
the whole data flow. The plugin remembers how far it got per table (``sync_state`` table: the last row id
sent), so it resumes after a network outage or reboot where it stopped, without duplicates.
Each round sends at most ``batch_size`` rows / files per table, so catching up after a long
outage doesn't saturate the network.

InfluxDB mapping
    readings        measurement = the reading kind (environment, nutrient_solution, pose...)
                    tags = device_id, source, experiment_id; fields = the numeric values of the
                    payload, nested keys joined with "." (pose: position.x, ...). Text values
                    are skipped; true/false become 1/0.
    switch_events   measurement "switch"; tags switch_id, source, experiment_id; field state
    capture_events  measurement "capture", one point per finished capture, at its start time
                    (with "Send capture events"; see capture_point() for the fields). It marks when
                    each capture happened and links InfluxDB data to the images: the field
                    capture_id is the key of the capture in the database and the folder of its
                    images; image.<camera>_<stream> is each image's path, which is also its S3 key
                    under the prefix (s3://<bucket>/<prefix>/<path>).
    logbook         measurement "logbook", one point per entry at the time it happened (with
                    "Send logbook entries"): for Grafana annotations. Tags entry_id, category, source,
                    experiment_id; fields text, author, subject, capture_id, photo_count, edited,
                    deleted (1 for a deleted entry: filter on deleted = 0). An edited entry is sent
                    again and replaces its point; if its time or tags changed, the point at the old
                    place is sent again with deleted = 1.

S3 layout
    s3://<bucket>/<prefix>/images/<experiment>/<day>/<capture_id>/<camera>_<stream>.png
    s3://<bucket>/<prefix>/logbook/<YYYYMMDD>/<file>      logbook photos (not removed ones)
    s3://<bucket>/<prefix>/database/hortis-<YYYYMMDD-HHMM>.db

Archiving images (free space on the Pi)
    The Data page's **Archive images** button, per experiment, removes local image files that
    are safely on S3. Each image is checked first: S3 must have the object at the key it was
    uploaded to, with the same size as the local file (a HEAD request). Images not uploaded yet,
    or that don't match, are kept and counted. Archived images stay in the database (with
    ``archived_at`` and ``s3_key``), so captures still list them, and the Data page shows them
    through short-lived S3 links. The campi metadata JSON next to them (with the calibration) is
    kept locally; it is small. Download the images first (the dialog offers the zip) if you also
    want a copy off S3.

Credentials are secrets (stored mode 600, never shown again). Use an IAM user that can only
s3:PutObject and s3:GetObject on the bucket (GetObject also covers the HEAD checks before
archiving; add s3:ListBucket so a missing object reads as 404 rather than 403), and an InfluxDB token
that can only write to the database.

Endpoints
    POST /plugins/cloud_sync/sync_now             run a round now
    GET  /plugins/cloud_sync/archive?experiment=  what archiving that experiment would do
                                                  (experiment empty: images without one)
    POST /plugins/cloud_sync/archive              {"experiment": "..."}: start archiving
    POST /plugins/cloud_sync/archive/cancel       stop after the current image
    GET  /plugins/cloud_sync/image/<id>           redirect to a 10-minute S3 link for an image
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from flask import redirect, request

from hortis.plugin_api import Plugin, PluginDefinition, PythonPackage

INFLUX_TARGET = "influxdb"
S3_TARGET = "s3"

#: a capture still marked "running" after this long was interrupted (HORTIS stopped mid-capture):
#: it is sent as it is, so it doesn't hold up the captures after it
CAPTURE_STALE_S = 3600


def flatten(payload: Any, prefix: str = "") -> Dict[str, float]:
    """Numeric leaves of a JSON payload: {"position": {"x": 1}} -> {"position.x": 1.0}."""
    out: Dict[str, float] = {}
    if isinstance(payload, dict):
        for k, v in payload.items():
            out.update(flatten(v, f"{prefix}{k}."))
    elif isinstance(payload, bool):
        out[prefix[:-1]] = 1.0 if payload else 0.0
    elif isinstance(payload, (int, float)) and payload == payload:
        out[prefix[:-1]] = float(payload)
    return out


class CloudSync(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.last_round: Optional[dict] = None
        self.errors: Dict[str, str] = {}
        self._round_lock = threading.Lock()
        self._db = ctx.database
        self._data_dir = ctx.platform_data_dir
        self._last_backup = 0.0
        self.archive_job: Optional[dict] = None
        self._archive_cancel = threading.Event()

    def start(self) -> None:
        self.ctx.every(lambda: self.ctx.settings["interval_s"], self.sync_round, "sync", run_now=False)

    # -------------------------------------------------------------- one round
    def sync_round(self) -> dict:
        if not self._round_lock.acquire(blocking=False):
            return {"skipped": "a sync round is already running"}
        try:
            s = self.ctx.settings
            result: Dict[str, Any] = {"started": time.time()}
            if s["influx_enabled"]:
                result["influxdb"] = self._guard("influxdb", self.sync_influx)
            if s["s3_enabled"]:
                result["s3_images"] = self._guard("s3_images", self.sync_images)
                result["s3_logbook"] = self._guard("s3_logbook", self.sync_logbook_photos)
                hours = s["db_backup_hours"]
                if hours and time.time() - self._last_backup >= hours * 3600:
                    result["s3_database"] = self._guard("s3_database", self.backup_database)
            result["finished"] = time.time()
            self.last_round = result
            self.ctx.emit("round", result)
            return result
        finally:
            self._round_lock.release()

    def _guard(self, name: str, fn) -> Any:
        try:
            out = fn()
            self.errors.pop(name, None)
            return out
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:300]
            if self.errors.get(name) != msg:
                self.ctx.log.warning("%s sync failed: %s", name, msg)
            self.errors[name] = msg
            return {"error": msg}

    # -------------------------------------------------------------- InfluxDB
    def _influx(self):
        from influxdb_client_3 import InfluxDBClient3
        sec = self.ctx.secrets
        if not sec["influx_host"] or not sec["influx_token"]:
            raise RuntimeError("InfluxDB host and token are not set")
        return InfluxDBClient3(host=sec["influx_host"], token=sec["influx_token"],
                               database=self.ctx.settings["influx_database"])

    def sync_influx(self) -> dict:
        from influxdb_client_3 import Point
        batch = self.ctx.settings["batch_size"]
        sent = {}
        client = self._influx()
        try:
            for table in ("readings", "switch_events"):
                last = self._db.get_sync_position(INFLUX_TARGET, table)
                rows = self._db.rows_after(table, last, batch)
                if not rows:
                    sent[table] = 0
                    continue
                points: List[Any] = []
                for r in rows:
                    p = self._point(Point, table, r)
                    if p is not None:
                        points.append(p)
                if points:
                    client.write(record=points)
                self._db.set_sync_position(INFLUX_TARGET, table, rows[-1]["id"])
                sent[table] = len(rows)
            if self.ctx.settings["influx_captures"]:
                sent["capture_events"] = self._sync_captures(client, Point, batch)
            if self.ctx.settings["influx_logbook"]:
                sent["logbook"] = self._sync_logbook(client, Point, batch)
        finally:
            try:
                client.close()
            except Exception:
                pass
        return sent

    def _sync_captures(self, client, Point, batch: int) -> int:
        """Send finished captures in order. A capture still running stops the round there, so
        nothing is sent before its items and images are stored."""
        last = self._db.get_sync_position(INFLUX_TARGET, "capture_events")
        rows = self._db.rows_after("capture_events", last, batch)
        points, upto = [], last
        for r in rows:
            if r["status"] == "running":
                age = time.time() - datetime.fromisoformat(r["time"]).timestamp()
                if age < CAPTURE_STALE_S:
                    break
            cap = self._db.get_capture(r["capture_id"])
            if cap is not None:
                points.append(self.capture_point(Point, cap))
            upto = r["id"]
        if points:
            client.write(record=points)
        if upto != last:
            self._db.set_sync_position(INFLUX_TARGET, "capture_events", upto)
        return len(points)

    def _sync_logbook(self, client, Point, batch: int) -> int:
        """Entries added or changed since the last round (``seq``, a change counter)."""
        last = self._db.get_sync_position(INFLUX_TARGET, "logbook")
        entries = self._db.log_entries_changed_after(last, batch)
        if not entries:
            return 0
        points, sent = [], []
        for e in entries:
            here = {"time": e["time"], "tags": self.logbook_tags(e)}
            before = e.get("influx_sent")
            if before and before != here:
                # moved (time, category or experiment edited): hide the point at the old place
                points.append(self.logbook_point(Point, e, before, deleted=True))
            points.append(self.logbook_point(Point, e, here, deleted=bool(e["deleted_at"])))
            sent.append((e["id"], here))
        client.write(record=points)
        for entry_id, here in sent:
            self._db.set_log_entry_influx_sent(entry_id, here)
        self._db.set_sync_position(INFLUX_TARGET, "logbook", entries[-1]["seq"])
        return len(entries)

    @staticmethod
    def logbook_tags(e: dict) -> Dict[str, str]:
        tags = {"entry_id": str(e["id"]), "category": e["category"], "source": e["source"]}
        if e.get("experiment_id"):
            tags["experiment_id"] = e["experiment_id"]
        return tags

    @staticmethod
    def logbook_point(Point, e: dict, where: dict, deleted: bool):
        p = Point("logbook")
        for k, v in where["tags"].items():
            p = p.tag(k, v)
        # entry_id is a tag (it keeps two entries at the same time apart), so it can't also be a field
        p = (p.field("text", e["text"]).field("author", e["author"] or "")
             .field("subject", e["subject"] or "").field("capture_id", e["capture_id"] or "")
             .field("photo_count", len(e.get("photos") or [])).field("edited", 1 if e.get("updated_at") else 0)
             .field("deleted", 1 if deleted else 0))
        return p.time(datetime.fromisoformat(where["time"]))

    @staticmethod
    def capture_point(Point, cap: dict):
        """One capture as an InfluxDB point.

        tags    experiment_id, trigger, status (ok / partial / failed; running = interrupted),
                run_id and waypoint (routine captures), waypoint_name (if the waypoint has one)
        fields  capture_id                         "20261216-140002-a1b2c3"
                image_count                        integer
                location.<key>                     the gantry position (x, y, z) of a routine capture
                <provider>.ok                      1 if the provider answered, 0 if it failed
                <provider>.<key>                   its numeric values: a sensor's "values" (e.g.
                                                   atmino.atmino-room1.temperature_c), the pose
                                                   (motion.position.x), switch states
                                                   (switches.grow_light, 1/0); true/false as 1/0
                image.<camera>_<stream>            path of the image, relative to the data folder
                                                   (also its S3 key under the prefix)
                image.<camera>_<stream>.id         the image's id in the database
        """
        p = Point("capture")
        if cap.get("experiment_id"):
            p = p.tag("experiment_id", cap["experiment_id"])
        p = p.tag("trigger", cap["trigger"]).tag("status", cap["status"])
        if cap.get("run_id"):
            p = p.tag("run_id", cap["run_id"])
        loc = cap.get("location") if isinstance(cap.get("location"), dict) else {}
        if loc.get("waypoint") is not None:
            p = p.tag("waypoint", str(loc["waypoint"]))
        if loc.get("name"):
            p = p.tag("waypoint_name", str(loc["name"]))
        p = p.field("capture_id", cap["capture_id"]).field("image_count", len(cap.get("images") or []))
        for k, v in flatten({k: v for k, v in loc.items() if k != "waypoint"}).items():
            p = p.field(f"location.{k}", v)
        for item in cap.get("items") or []:
            name = item["provider"]
            p = p.field(f"{name}.ok", 1 if item["ok"] else 0)
            payload = item.get("payload")
            if not item["ok"] or not isinstance(payload, dict):
                continue
            values = payload["values"] if isinstance(payload.get("values"), dict) else payload
            for k, v in flatten(values).items():
                p = p.field(f"{name}.{k}", v)
        for img in cap.get("images") or []:
            key = f"image.{img['camera_id']}_{img['stream']}"
            p = p.field(key, img["file_path"]).field(f"{key}.id", int(img["id"]))
        return p.time(datetime.fromisoformat(cap["time"]))

    @staticmethod
    def _point(Point, table: str, r: dict):
        ts = datetime.fromisoformat(r["time"])
        if table == "readings":
            try:
                payload = json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"]
            except ValueError:
                return None
            fields = flatten(payload)
            if not fields:
                return None
            p = Point(r["kind"]).tag("device_id", r["device_id"]).tag("source", r["source"])
            for k, v in fields.items():
                p = p.field(k, v)
        else:
            if r["state"] is None:
                return None
            p = Point("switch").tag("switch_id", r["switch_id"]).tag("source", r["source"]).field("state", int(r["state"]))
        if r.get("experiment_id"):
            p = p.tag("experiment_id", r["experiment_id"])
        return p.time(ts)

    # -------------------------------------------------------------- S3
    def _s3(self):
        import boto3
        sec = self.ctx.secrets
        kwargs = {"region_name": self.ctx.settings["s3_region"] or None}
        if sec["aws_access_key_id"]:
            kwargs.update(aws_access_key_id=sec["aws_access_key_id"],
                          aws_secret_access_key=sec["aws_secret_access_key"])
        return boto3.client("s3", **kwargs)

    def _key(self, *parts: str) -> str:
        prefix = self.ctx.settings["s3_prefix"].strip("/")
        return "/".join(p for p in (prefix, *parts) if p)

    def sync_images(self) -> dict:
        bucket = self.ctx.settings["s3_bucket"]
        if not bucket:
            raise RuntimeError("no S3 bucket set")
        s3 = self._s3()
        last = self._db.get_sync_position(S3_TARGET, "images")
        rows = self._db.rows_after("images", last, self.ctx.settings["batch_size"])
        uploaded, missing = 0, 0
        for r in rows:
            path = self._data_dir / r["file_path"]
            if path.exists():
                key = self._key(r["file_path"])
                s3.upload_file(str(path), bucket, key)
                self._db.set_image_s3_key(r["id"], f"s3://{bucket}/{key}")
                meta = path.parent / f"{r['camera_id']}_metadata.json"
                if meta.exists():
                    s3.upload_file(str(meta), bucket, self._key(str(Path(r["file_path"]).parent / meta.name)))
                uploaded += 1
            else:
                missing += 1
            self._db.set_sync_position(S3_TARGET, "images", r["id"])
        return {"uploaded": uploaded, "missing_files": missing}

    def sync_logbook_photos(self) -> dict:
        bucket = self.ctx.settings["s3_bucket"]
        if not bucket:
            raise RuntimeError("no S3 bucket set")
        last = self._db.get_sync_position(S3_TARGET, "logbook_photos")
        rows = self._db.rows_after("logbook_photos", last, self.ctx.settings["batch_size"])
        if not rows:
            return {"uploaded": 0}
        s3 = self._s3()
        uploaded = 0
        for r in rows:
            path = self._data_dir / r["file_path"]
            if not r["removed_at"] and path.exists():          # a photo removed before upload stays local
                key = self._key(r["file_path"])
                s3.upload_file(str(path), bucket, key)
                self._db.set_log_photo_s3_key(r["id"], f"s3://{bucket}/{key}")
                uploaded += 1
            self._db.set_sync_position(S3_TARGET, "logbook_photos", r["id"])
        return {"uploaded": uploaded}

    def backup_database(self) -> dict:
        bucket = self.ctx.settings["s3_bucket"]
        if not bucket:
            raise RuntimeError("no S3 bucket set")
        tmp = self.ctx.data_dir / "hortis-backup.db"
        self._db.backup_to(tmp)
        key = self._key("database", f"hortis-{datetime.now():%Y%m%d-%H%M}.db")
        try:
            self._s3().upload_file(str(tmp), bucket, key)
        finally:
            tmp.unlink(missing_ok=True)
        self._last_backup = time.time()
        return {"key": key}

    # -------------------------------------------------------------- archiving
    def archive_summary(self, experiment: Optional[str]) -> dict:
        s = self._db.image_summary(experiment)
        ready = bool(self.ctx.settings["s3_enabled"] and self.ctx.settings["s3_bucket"])
        backlog = self._db.sync_backlog(S3_TARGET)["images"] if ready else None
        # uploaded = has a recorded S3 key, or cloud sync's position already passed it (older uploads)
        upto = self._db.get_sync_position(S3_TARGET, "images")
        where, params = ("experiment_id = ?", (experiment,)) if experiment else ("experiment_id IS NULL", ())
        row = self._db.query(f"""SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS b FROM images
                                 WHERE {where} AND archived_at IS NULL AND (s3_key IS NOT NULL OR id <= ?)""",
                             (*params, upto))[0]
        s["uploaded_local"], s["uploaded_local_bytes"] = int(row["n"]), int(row["b"])
        return {"experiment": experiment, **s, "s3_ready": ready, "upload_backlog": backlog,
                "job": self.archive_job}

    def start_archive(self, experiment: Optional[str]) -> dict:
        if not (self.ctx.settings["s3_enabled"] and self.ctx.settings["s3_bucket"]):
            raise RuntimeError("turn on S3 in this plugin's settings first")
        if self.archive_job and self.archive_job["state"] == "running":
            raise RuntimeError(f"already archiving {self.archive_job['experiment'] or 'images without an experiment'}")
        rows = [r for r in self._db.images_for(experiment, local_only=True)]
        if experiment is None:
            rows = [r for r in self._db.images_for(None, local_only=True) if r["experiment_id"] is None]
        job = {"experiment": experiment, "state": "running", "started": time.time(), "finished": None,
               "total": len(rows), "checked": 0, "archived": 0, "freed_bytes": 0, "not_uploaded": 0,
               "mismatched": 0, "errors": 0, "last_error": None}
        self.archive_job = job
        self._archive_cancel.clear()
        self.ctx.spawn(lambda: self._archive(job, rows), "archive")
        self.ctx.emit("archive", job, remember=False)
        return job

    def _archive(self, job: dict, rows: list) -> None:
        bucket = self.ctx.settings["s3_bucket"]
        try:
            s3 = self._s3()
            uploaded_upto = self._db.get_sync_position(S3_TARGET, "images")
            for i, r in enumerate(rows, 1):
                if self._archive_cancel.is_set() or self.ctx.stopping.is_set():
                    job["state"] = "cancelled"
                    break
                job["checked"] = i
                key_uri = r.get("s3_key") or (f"s3://{bucket}/{self._key(r['file_path'])}"
                                              if r["id"] <= uploaded_upto else None)
                if key_uri is None:
                    job["not_uploaded"] += 1
                    continue
                b, _, key = key_uri[len("s3://"):].partition("/")
                path = self._data_dir / r["file_path"]
                try:
                    head = s3.head_object(Bucket=b, Key=key)
                except Exception as e:
                    code = getattr(e, "response", {}).get("Error", {}).get("Code", "")
                    if code in ("404", "NoSuchKey", "NotFound"):
                        job["not_uploaded"] += 1
                    else:
                        job["errors"] += 1
                        job["last_error"] = f"{type(e).__name__}: {e}"[:300]
                    continue
                remote_size = int(head.get("ContentLength", -1))
                if path.exists():
                    local_size = path.stat().st_size
                    if remote_size != local_size:
                        job["mismatched"] += 1
                        continue
                    path.unlink()
                    job["freed_bytes"] += local_size
                self._db.mark_image_archived(r["id"], key_uri)
                job["archived"] += 1
                if i % 20 == 0:
                    self.ctx.emit("archive", job, remember=False)
            else:
                job["state"] = "done"
        except Exception as e:
            job["state"], job["last_error"] = "failed", f"{type(e).__name__}: {e}"[:300]
        job["finished"] = time.time()
        self.ctx.log.info("archive of %s: %s, %d archived (%.1f GB freed), %d not uploaded yet, %d mismatched, %d errors",
                          job["experiment"] or "images without an experiment", job["state"], job["archived"],
                          job["freed_bytes"] / 1e9, job["not_uploaded"], job["mismatched"], job["errors"])
        self.ctx.emit("archive", job, remember=False)

    def image_url(self, image_id: int, expires_s: int = 600) -> Optional[str]:
        rows = self._db.query("SELECT s3_key FROM images WHERE id = ?", (int(image_id),))
        if not rows or not rows[0]["s3_key"]:
            return None
        b, _, key = rows[0]["s3_key"][len("s3://"):].partition("/")
        return self._s3().generate_presigned_url("get_object", Params={"Bucket": b, "Key": key}, ExpiresIn=expires_s)

    # -------------------------------------------------------------- web
    def register_routes(self, routes) -> None:
        @routes.route("/sync_now", methods=["POST"])
        def sync_now():
            return self.sync_round()

        def exp_arg(value):
            return (value or "").strip() or None

        @routes.route("/archive", methods=["GET"])
        def archive_info():
            return self.archive_summary(exp_arg(request.args.get("experiment")))

        @routes.route("/archive", methods=["POST"])
        def archive_start():
            body = request.get_json(silent=True) or {}
            try:
                return {"job": self.start_archive(exp_arg(body.get("experiment")))}, 202
            except RuntimeError as e:
                return {"error": str(e)}, 409

        @routes.route("/archive/cancel", methods=["POST"])
        def archive_cancel():
            self._archive_cancel.set()
            return {"ok": True}

        @routes.route("/image/<int:image_id>")
        def image(image_id):
            try:
                url = self.image_url(image_id)
            except Exception as e:
                return {"error": f"can't make an S3 link: {e}"}, 502
            if url is None:
                return {"error": "this image isn't on S3"}, 404
            return redirect(url, code=302)

    def status(self) -> dict:
        s = self.ctx.settings
        targets = [n for n, on in (("InfluxDB", s["influx_enabled"]), ("S3", s["s3_enabled"])) if on]
        backlog = {}
        if s["influx_enabled"]:
            b = self._db.sync_backlog(INFLUX_TARGET)
            backlog["influxdb"] = b["readings"] + b["switch_events"] + \
                (b["capture_events"] if s["influx_captures"] else 0)
            if s["influx_logbook"]:
                seq = self._db.get_sync_position(INFLUX_TARGET, "logbook")
                backlog["influxdb"] += self._db.query("SELECT COUNT(*) AS n FROM logbook WHERE seq > ?", (seq,))[0]["n"]
        if s["s3_enabled"]:
            b = self._db.sync_backlog(S3_TARGET)
            backlog["s3_images"] = b["images"] + b["logbook_photos"]
        if not targets:
            summary, state = "no target enabled", "idle"
        else:
            waiting = sum(backlog.values())
            summary = f"to {' and '.join(targets)}, {waiting} waiting"
            state = "error" if self.errors else "running"
        return {"state": state, "summary": summary, "backlog": backlog, "errors": self.errors,
                "warnings": [f"{k}: {v}" for k, v in self.errors.items()], "last_round": self.last_round,
                "s3_ready": bool(s["s3_enabled"] and s["s3_bucket"]), "archive_job": self.archive_job}


PLUGIN = PluginDefinition(
    name="cloud_sync",
    title="Cloud sync",
    description="Copies readings to InfluxDB and images (and database backups) to Amazon S3, incrementally.",
    version="1.0",
    category="data",
    create=CloudSync,
    settings={
        "interval_s": {"type": "int", "default": 60, "min": 10, "max": 86400, "unit": "s", "live": True},
        "batch_size": {"type": "int", "default": 200, "min": 10, "max": 5000, "live": True,
                       "description": "rows / files per table per round"},
        "influx_enabled": {"type": "bool", "default": False, "group": "InfluxDB", "live": True,
                           "label": "Send readings to InfluxDB"},
        "influx_database": {"type": "string", "default": "hortis", "group": "InfluxDB", "live": True,
                            "label": "Database (bucket)"},
        "influx_logbook": {"type": "bool", "default": True, "group": "InfluxDB", "live": True,
                           "label": "Send logbook entries",
                           "description": "one point per logbook entry (measurement \"logbook\"), "
                                          "for annotations on Grafana graphs"},
        "influx_captures": {"type": "bool", "default": True, "group": "InfluxDB", "live": True,
                            "label": "Send capture events",
                            "description": "one point per capture (measurement \"capture\"): when it "
                                           "happened, its capture id, image paths and the values "
                                           "taken with it, to match InfluxDB data with images"},
        "s3_enabled": {"type": "bool", "default": False, "group": "Amazon S3", "live": True,
                       "label": "Upload images to S3"},
        "s3_bucket": {"type": "string", "default": "", "group": "Amazon S3", "live": True},
        "s3_prefix": {"type": "string", "default": "hortis", "group": "Amazon S3", "live": True,
                      "description": "folder inside the bucket"},
        "s3_region": {"type": "string", "default": "", "group": "Amazon S3", "placeholder": "us-east-2"},
        "db_backup_hours": {"type": "int", "default": 24, "min": 0, "max": 720, "unit": "h", "live": True,
                            "group": "Amazon S3", "description": "upload a copy of the database this often (0 = never)"},
    },
    secrets={
        "influx_host": {"type": "string", "default": "", "group": "InfluxDB", "label": "InfluxDB URL",
                        "placeholder": "https://us-east-1-1.aws.cloud2.influxdata.com"},
        "influx_token": {"type": "string", "default": "", "group": "InfluxDB", "label": "InfluxDB token"},
        "aws_access_key_id": {"type": "string", "default": "", "group": "Amazon S3",
                              "description": "empty: use the computer's AWS configuration"},
        "aws_secret_access_key": {"type": "string", "default": "", "group": "Amazon S3"},
    },
    install_script="install.sh",
    install_actions={"Install / update": [], "InfluxDB only": ["--influxdb-only"], "S3 only": ["--s3-only"],
                     "Uninstall": ["--uninstall"]},
    requirements=[
        PythonPackage("influxdb_client_3", pip="influxdb3-python", required=False,
                      description="for InfluxDB (only if enabled)"),
        PythonPackage("boto3", required=False, description="for S3 (only if enabled)"),
    ],
)
