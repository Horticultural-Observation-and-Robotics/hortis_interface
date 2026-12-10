"""
Cloud sync: copies what HORTIS records to the cloud, incrementally.

    InfluxDB 3      readings and switch events, as time series (for Grafana dashboards)
    Amazon S3       image files (and their campi metadata), plus an optional daily copy of
                    the whole SQLite database

Nothing is ever deleted locally: the SQLite database and the image folder stay the source of
truth. The plugin remembers how far it got per table (``sync_state`` table: the last row id
sent), so it resumes after a network outage or reboot where it stopped, without duplicates.
Each round sends at most ``batch_size`` rows / files per table, so catching up after a long
outage doesn't saturate the network.

InfluxDB mapping
    readings        measurement = the reading kind (environment, nutrient_solution, pose...)
                    tags = device_id, source, experiment_id; fields = the numeric values of the
                    payload, nested keys joined with "." (pose: position.x, ...). Text values
                    are skipped; true/false become 1/0.
    switch_events   measurement "switch"; tags switch_id, source, experiment_id; field state

S3 layout
    s3://<bucket>/<prefix>/images/<experiment>/<day>/<capture_id>/<camera>_<stream>.png
    s3://<bucket>/<prefix>/database/hortis-<YYYYMMDD-HHMM>.db

Credentials are secrets (stored mode 600, never shown again). Use an IAM user that can only
PutObject into the bucket, and an InfluxDB token that can only write to the database.

Endpoints
    POST /plugins/cloud_sync/sync_now      run a round now
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from hortis.plugin_api import Plugin, PluginDefinition, PythonPackage

INFLUX_TARGET = "influxdb"
S3_TARGET = "s3"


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
        finally:
            try:
                client.close()
            except Exception:
                pass
        return sent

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
                s3.upload_file(str(path), bucket, self._key(r["file_path"]))
                meta = path.parent / f"{r['camera_id']}_metadata.json"
                if meta.exists():
                    s3.upload_file(str(meta), bucket, self._key(str(Path(r["file_path"]).parent / meta.name)))
                uploaded += 1
            else:
                missing += 1
            self._db.set_sync_position(S3_TARGET, "images", r["id"])
        return {"uploaded": uploaded, "missing_files": missing}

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

    # -------------------------------------------------------------- web
    def register_routes(self, routes) -> None:
        @routes.route("/sync_now", methods=["POST"])
        def sync_now():
            return self.sync_round()

    def status(self) -> dict:
        s = self.ctx.settings
        targets = [n for n, on in (("InfluxDB", s["influx_enabled"]), ("S3", s["s3_enabled"])) if on]
        backlog = {}
        if s["influx_enabled"]:
            b = self._db.sync_backlog(INFLUX_TARGET)
            backlog["influxdb"] = b["readings"] + b["switch_events"]
        if s["s3_enabled"]:
            backlog["s3_images"] = self._db.sync_backlog(S3_TARGET)["images"]
        if not targets:
            summary, state = "no target enabled", "idle"
        else:
            waiting = sum(backlog.values())
            summary = f"to {' and '.join(targets)}, {waiting} waiting"
            state = "error" if self.errors else "running"
        return {"state": state, "summary": summary, "backlog": backlog, "errors": self.errors,
                "warnings": [f"{k}: {v}" for k, v in self.errors.items()], "last_round": self.last_round}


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
