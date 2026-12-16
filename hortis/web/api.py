"""
JSON API under /api, plus plugin endpoints under /plugins/<name>/. See docs/API.md.

Errors are always JSON: ``{"error": "...", ...}`` with a matching status code
(400 invalid input, 404 unknown thing, 409 not possible right now, 503 device not answering).
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Blueprint, Response, current_app, jsonify, request, send_file
from werkzeug.exceptions import HTTPException, MethodNotAllowed, NotFound

from ..core import system as sysmod
from ..core.experiments import ExperimentError
from ..core.logbook import ALL_CATEGORIES, CATEGORIES, LogbookError
from ..core.plugin_manager import PluginError
from ..core.settings import SettingsError
from ..core.switches import SwitchError

bp = Blueprint("api", __name__)


def platform():
    return current_app.extensions["hortis"]


def body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# =========================================================================== errors
@bp.app_errorhandler(PluginError)
def _plugin_error(e: PluginError):
    return jsonify({"error": str(e), **e.extra}), e.code


@bp.app_errorhandler(SwitchError)
def _switch_error(e):
    return jsonify({"error": str(e)}), 409


@bp.app_errorhandler(ExperimentError)
def _experiment_error(e):
    return jsonify({"error": str(e)}), 400


@bp.app_errorhandler(SettingsError)
def _settings_error(e: SettingsError):
    return jsonify({"error": str(e), "errors": e.errors}), 400


@bp.app_errorhandler(LogbookError)
def _logbook_error(e: LogbookError):
    return jsonify({"error": str(e)}), e.status


@bp.app_errorhandler(413)
def _too_large(e):
    return jsonify({"error": "the upload is too large"}), 413


# =========================================================================== overview
@bp.route("/api/state")
def state():
    p = platform()
    return {
        "site_name": p.system.values["site_name"],
        "version": p.version,
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mqtt": p.mqtt.status(),
        "experiment": p.experiments.active(),
        "plugins": p.plugins.list(),
        "switches": p.switches.all(),
        "capture": {"busy": p.capture.busy, "last": _capture_summary(p.capture.last),
                    "providers": p.capture.providers()},
        "counts": p.db.counts(),
        "health": p.health.snapshot(),
    }


def _capture_summary(c):
    if not c:
        return None
    return {k: c[k] for k in ("capture_id", "time", "trigger", "status", "experiment_id")} | {
        "images": len(c.get("images", [])),
        "providers": {k: v["ok"] for k, v in c.get("items", {}).items()}}


@bp.route("/api/events/last")
def events_last():
    p = platform()
    topic = request.args.get("topic")
    if topic:
        return {"event": p.events.last(topic=topic)}
    return {"events": p.events.last(prefix=request.args.get("prefix"))}


# =========================================================================== plugins
@bp.route("/api/plugins")
def plugins_list():
    return {"plugins": platform().plugins.list()}


@bp.route("/api/plugins/rescan", methods=["POST"])
def plugins_rescan():
    new = platform().plugins.discover()
    return {"new": new, "plugins": platform().plugins.list()}


@bp.route("/api/plugins/<name>")
def plugin_info(name):
    return platform().plugins.info(name)


@bp.route("/api/plugins/<name>", methods=["POST"])
def plugin_update(name):
    b = body()
    return platform().plugins.update(name, b.get("settings"), b.get("secrets"))


@bp.route("/api/plugins/<name>/install", methods=["GET", "POST"])
def plugin_install(name):
    """POST {"action": "Install / update"}: run the plugin's install script (202 with the job).
    GET ?after=N: the install state and the log lines after line N (poll while it runs)."""
    pm = platform().plugins
    rec = pm._record(name)
    if request.method == "POST":
        job = pm.install(name, body().get("action", ""))
        return {"job": job.as_dict()}, 202
    info = pm.install_info(rec)
    job = pm.installer.last.get(name)
    info["job"] = job.as_dict(after=int(request.args.get("after", 0) or 0)) if job else None
    return info


@bp.route("/api/plugins/<name>/<action>", methods=["POST"])
def plugin_action(name, action):
    pm = platform().plugins
    if action == "enable":
        return pm.enable(name)
    if action == "disable":
        return pm.disable(name)
    if action == "restart":
        return pm.restart(name)
    if action == "move":
        try:
            return {"order": pm.move(name, int(body().get("position", 0)))}
        except (TypeError, ValueError):
            return {"error": "position must be a number"}, 400
    return {"error": f"unknown action {action}"}, 404


@bp.route("/plugins/<name>/panel.js")
def plugin_panel(name):
    f = platform().plugins.panel_file(name)
    if f is None:
        return Response("/* no panel */", mimetype="application/javascript", status=404)
    return send_file(f, mimetype="application/javascript", max_age=0)


@bp.route("/plugins/<name>/", defaults={"path": ""}, methods=["GET", "POST", "PUT", "DELETE"])
@bp.route("/plugins/<name>/<path:path>", methods=["GET", "POST", "PUT", "DELETE"])
def plugin_route(name, path):
    rec = platform().plugins.records.get(name)
    if rec is None or rec.routes is None:
        return {"error": f"plugin {name} is not running"}, 404
    try:
        view, kwargs = rec.routes.dispatch(path, request.method)
    except NotFound:
        return {"error": f"/plugins/{name}/{path} not found"}, 404
    except MethodNotAllowed:
        return {"error": f"{request.method} not allowed here"}, 405
    try:
        return view(**kwargs)
    except HTTPException:
        raise
    except Exception as e:
        current_app.logger.exception("plugin %s endpoint /%s failed", name, path)
        return {"error": f"{type(e).__name__}: {e}"}, 500


# =========================================================================== switches
@bp.route("/api/switches")
def switches_list():
    return {"switches": platform().switches.all()}


@bp.route("/api/switches/<sid>", methods=["GET"])
def switch_get(sid):
    return platform().switches.snapshot(sid)


@bp.route("/api/switches/<sid>", methods=["POST"])
def switch_set(sid):
    b = body()
    if "on" not in b:
        return {"error": "give {\"on\": true|false}"}, 400
    return platform().switches.set(sid, bool(b["on"]), source="manual")


@bp.route("/api/switches/<sid>/mode", methods=["POST"])
def switch_mode(sid):
    return platform().switches.set_mode(sid, body().get("mode", ""))


@bp.route("/api/switches/<sid>/schedule", methods=["POST"])
def switch_schedule(sid):
    return platform().switches.set_schedule(sid, body().get("schedule"))


@bp.route("/api/switches/<sid>/override", methods=["DELETE"])
def switch_clear_override(sid):
    return platform().switches.clear_override(sid)


@bp.route("/api/switches/<sid>/history")
def switch_history(sid):
    hours = float(request.args.get("hours", 48))
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    return {"events": platform().db.switch_history(sid, since=since)}


# =========================================================================== experiments
@bp.route("/api/experiments")
def experiments_list():
    p = platform()
    return {"experiments": p.experiments.list(), "active": p.experiments.active_id(),
            "without_experiment": p.db.image_summary(None)}


@bp.route("/api/experiments", methods=["POST"])
def experiments_create():
    b = body()
    exp = platform().experiments.create(b.pop("experiment_id", ""), activate=bool(b.pop("activate", True)), **b)
    return exp, 201


@bp.route("/api/experiments/active", methods=["POST"])
def experiments_set_active():
    return {"active": platform().experiments.set_active(body().get("experiment_id") or None)}


@bp.route("/api/experiments/<eid>", methods=["POST"])
def experiments_update(eid):
    return platform().experiments.update(eid, **body())


@bp.route("/api/experiments/<eid>/end", methods=["POST"])
def experiments_end(eid):
    return platform().experiments.end(eid)


# =========================================================================== captures & images
@bp.route("/api/capture", methods=["POST"])
def capture_now():
    p = platform()
    if p.capture.busy:
        return {"error": "a capture is already running"}, 409
    b = body()
    return p.capture.capture(trigger=b.get("trigger") or "manual", notes=b.get("notes", ""),
                             location=b.get("location"))


@bp.route("/api/captures")
def captures_list():
    return {"captures": platform().db.recent_captures(request.args.get("experiment") or None,
                                                       int(request.args.get("limit", 50)))}


@bp.route("/api/captures/<cid>")
def capture_get(cid):
    c = platform().db.get_capture(cid)
    return c if c else ({"error": "no such capture"}, 404)


@bp.route("/api/images/<int:image_id>")
def image_file(image_id):
    p = platform()
    rows = p.db.query("SELECT file_path, archived_at, s3_key FROM images WHERE id = ?", (image_id,))
    if not rows:
        return {"error": "no such image"}, 404
    if rows[0]["archived_at"]:
        return {"error": "archived: the local file was removed after it was checked on S3",
                "archived_at": rows[0]["archived_at"], "s3_key": rows[0]["s3_key"]}, 410
    path = (p.data_dir / rows[0]["file_path"]).resolve()
    try:
        path.relative_to(p.data_dir.resolve())
    except ValueError:
        return {"error": "invalid path"}, 400
    if not path.exists():
        return {"error": "file missing"}, 404
    return send_file(path, max_age=3600)


# =========================================================================== readings & exports
@bp.route("/api/readings")
def readings():
    a = request.args
    return {"readings": platform().db.readings(
        experiment_id=a.get("experiment") or None, kind=a.get("kind") or None,
        device_id=a.get("device") or None, since=a.get("since") or None, until=a.get("until") or None,
        limit=min(int(a.get("limit", 1000)), 20000))}


@bp.route("/api/readings/kinds")
def reading_kinds():
    exp = request.args.get("experiment")
    where, params = ("WHERE experiment_id = ?", (exp,)) if exp else ("", ())
    return {"kinds": platform().db.query(
        f"SELECT kind, device_id, source, COUNT(*) AS count, MIN(time) AS first, MAX(time) AS last "
        f"FROM readings {where} GROUP BY kind, device_id, source ORDER BY kind", params)}


def flatten(payload, prefix=""):
    out = {}
    if isinstance(payload, dict):
        for k, v in payload.items():
            out.update(flatten(v, f"{prefix}{k}."))
    elif isinstance(payload, list):
        out[prefix[:-1]] = json.dumps(payload)
    else:
        out[prefix[:-1]] = payload
    return out


@bp.route("/api/export/readings.csv")
def export_readings():
    a = request.args
    rows = platform().db.readings(experiment_id=a.get("experiment") or None, kind=a.get("kind") or None,
                                  device_id=a.get("device") or None, since=a.get("since") or None,
                                  until=a.get("until") or None, limit=1_000_000)
    flat = [{"time": r["time"], "experiment_id": r["experiment_id"], "device_id": r["device_id"],
             "kind": r["kind"], **flatten(r["payload"] if isinstance(r["payload"], dict) else {"value": r["payload"]})}
            for r in rows]
    cols = []
    for r in flat:
        for k in r:
            if k not in cols:
                cols.append(k)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols or ["time"])
    w.writeheader()
    w.writerows(flat)
    name = "_".join(x for x in ("readings", a.get("experiment"), a.get("kind")) if x)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}.csv"})


@bp.route("/api/export/database")
def export_database():
    """A consistent copy, made in a temporary file that is deleted once it has been sent."""
    p = platform()
    name = f"hortis-{datetime.now():%Y%m%d-%H%M}.db"
    fd, tmp_name = tempfile.mkstemp(prefix=".export-", suffix=".db", dir=p.data_dir)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        p.db.backup_to(tmp)
        f = open(tmp, "rb")
    finally:
        tmp.unlink(missing_ok=True)          # the open handle keeps the data readable until sent
    return send_file(f, as_attachment=True, download_name=name, mimetype="application/vnd.sqlite3")


@bp.route("/api/export/images.zip")
def export_images():
    p = platform()
    exp = request.args.get("experiment") or None
    rows = p.db.images_for(exp)
    archived = [r for r in rows if r.get("archived_at")]
    rows = [r for r in rows if not r.get("archived_at")]
    if not rows:
        return {"error": ("all images of this experiment are archived to S3" if archived else "no images")
                + (f" ({exp})" if exp else "")}, 404
    spool = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    with zipfile.ZipFile(spool, "w", zipfile.ZIP_STORED) as zf:      # PNGs don't compress further
        seen = set()
        for r in rows:
            path = p.data_dir / r["file_path"]
            if path.exists():
                zf.write(path, arcname=r["file_path"])
                meta = path.parent / f"{r['camera_id']}_metadata.json"
                if meta.exists() and meta not in seen:
                    seen.add(meta)
                    zf.write(meta, arcname=str(Path(r["file_path"]).parent / meta.name))
        keys = ("id", "capture_id", "time", "experiment_id", "camera_id", "stream", "file_path", "s3_key", "archived_at")
        index = [{k: r.get(k) for k in keys} for r in rows + archived]
        zf.writestr("images.json", json.dumps(index, indent=1))
    spool.seek(0)
    return send_file(spool, as_attachment=True, download_name=f"{exp or 'hortis'}_images.zip",
                     mimetype="application/zip")


# =========================================================================== logbook
def _uploaded_photos() -> list:
    return [{"stream": f.stream, "filename": f.filename or "", "content_type": f.mimetype or ""}
            for f in request.files.getlist("photos") if f and (f.filename or f.mimetype)]


def _entry_fields() -> dict:
    """Fields of a new or edited entry, from JSON or a multipart form (with photos)."""
    if request.mimetype == "multipart/form-data":
        src = request.form.to_dict()
    else:
        src = body()
    keys = ("text", "category", "time", "author", "subject", "capture_id", "experiment_id")
    return {k: src[k] for k in keys if k in src}


@bp.route("/api/logbook")
def logbook_list():
    a = request.args
    exp = a.get("experiment") or None
    cats = [c for c in (a.get("category") or "").split(",") if c]
    unknown = [c for c in cats if c not in ALL_CATEGORIES]
    if unknown:
        return {"error": f"unknown category {unknown[0]!r}"}, 400
    entries = platform().logbook.list(
        experiment_id=exp if exp != "none" else None, without_experiment=exp == "none",
        categories=cats or None, source=a.get("source") or None, capture_id=a.get("capture") or None,
        since=a.get("since") or None, until=a.get("until") or None, search=a.get("q") or None,
        include_deleted=a.get("deleted") in ("1", "true"), limit=min(int(a.get("limit", 200)), 5000))
    return {"entries": entries, "categories": ALL_CATEGORIES, "person_categories": list(CATEGORIES)}


@bp.route("/api/logbook", methods=["POST"])
def logbook_add():
    fields = _entry_fields()
    entry = platform().logbook.add(photos=_uploaded_photos(), **fields)
    return entry, 201


@bp.route("/api/logbook/<int:entry_id>")
def logbook_get(entry_id):
    return platform().logbook.get(entry_id)


@bp.route("/api/logbook/<int:entry_id>", methods=["POST"])
def logbook_edit(entry_id):
    return platform().logbook.update(entry_id, **_entry_fields())


@bp.route("/api/logbook/<int:entry_id>", methods=["DELETE"])
def logbook_delete(entry_id):
    return platform().logbook.delete(entry_id)


@bp.route("/api/logbook/<int:entry_id>/restore", methods=["POST"])
def logbook_restore(entry_id):
    return platform().logbook.restore(entry_id)


@bp.route("/api/logbook/<int:entry_id>/photos", methods=["POST"])
def logbook_add_photos(entry_id):
    return platform().logbook.add_photos(entry_id, _uploaded_photos())


@bp.route("/api/logbook/<int:entry_id>/photos/<int:photo_id>", methods=["DELETE"])
def logbook_remove_photo(entry_id, photo_id):
    return platform().logbook.remove_photo(entry_id, photo_id)


@bp.route("/api/logbook/photos/<int:photo_id>")
def logbook_photo(photo_id):
    path = platform().logbook.photo_path(photo_id)
    if path is None:
        return {"error": "no such photo"}, 404
    if not path.exists():
        return {"error": "photo file missing"}, 404
    return send_file(path, max_age=3600)


@bp.route("/api/logbook/subjects")
def logbook_subjects():
    """What an entry can be about: switches, sensor nodes, cameras, the motion platform."""
    p = platform()
    out = [{"value": sw["id"], "label": sw["name"], "kind": "switch"} for sw in p.switches.all()]
    for name, rec in p.plugins.records.items():
        inst = rec.instance
        if inst is None:
            continue
        if hasattr(inst, "node_names"):
            for nid, label in inst.node_names().items():
                out.append({"value": nid, "label": label, "kind": f"{name} node"})
        elif name == "camera":
            for cam in p.plugins.settings_of("camera").get("cameras", []):
                out.append({"value": f"camera.{cam['key']}", "label": cam.get("name") or cam["key"], "kind": "camera"})
        elif name == "motion":
            out.append({"value": "motion", "label": "Motion platform", "kind": "motion"})
    return {"subjects": out}


LOGBOOK_COLUMNS = ("id", "time", "category", "text", "author", "subject", "capture_id", "experiment_id",
                   "source", "created_at", "updated_at", "photos")


def _logbook_rows(exp):
    entries = platform().logbook.list(experiment_id=exp if exp != "none" else None,
                                      without_experiment=exp == "none", limit=1_000_000)
    entries.sort(key=lambda e: (e["time"], e["id"]))
    return entries


def _logbook_csv(entries) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(LOGBOOK_COLUMNS)
    for e in entries:
        w.writerow([e["id"], e["time"], e["category"], e["text"], e["author"], e["subject"], e["capture_id"] or "",
                    e["experiment_id"] or "", e["source"], e["created_at"], e["updated_at"] or "",
                    ";".join(ph["file_path"] for ph in e["photos"])])
    return buf.getvalue()


@bp.route("/api/export/logbook.csv")
def export_logbook_csv():
    exp = request.args.get("experiment") or None
    name = "_".join(x for x in ("logbook", exp) if x)
    return Response(_logbook_csv(_logbook_rows(exp)), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}.csv"})


@bp.route("/api/export/logbook.zip")
def export_logbook_zip():
    """The logbook as CSV plus its photos, in their folders (logbook/<day>/...)."""
    p = platform()
    exp = request.args.get("experiment") or None
    entries = _logbook_rows(exp)
    spool = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    with zipfile.ZipFile(spool, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("logbook.csv", _logbook_csv(entries))
        for e in entries:
            for ph in e["photos"]:
                path = p.data_dir / ph["file_path"]
                if path.exists():
                    zf.write(path, arcname=ph["file_path"])
    spool.seek(0)
    name = "_".join(x for x in ("logbook", exp) if x)
    return send_file(spool, as_attachment=True, download_name=f"{name}.zip", mimetype="application/zip")


# =========================================================================== system
@bp.route("/api/system")
def system_get():
    p = platform()
    from ..core.installer import under_systemd
    return p.system.public() | {"info": sysmod.host_info(p.data_dir), "version": p.version,
                                "config_dir": str(p.config_dir), "data_dir": str(p.data_dir),
                                "can_restart": under_systemd()}


@bp.route("/api/system", methods=["POST"])
def system_update():
    p = platform()
    b = body()
    values = {k: v for k, v in (b.get("settings") or {}).items() if k != "active_experiment"}
    p.system.update(values, b.get("secrets"))
    return p.system.public()


@bp.route("/api/system/serial_ports")
def serial_ports():
    return {"ports": sysmod.serial_ports()}


@bp.route("/api/system/wifi")
def wifi():
    return {"available": sysmod.has_nmcli(), "current": sysmod.wifi_current(),
            "networks": sysmod.wifi_scan() if request.args.get("scan") else []}


@bp.route("/api/system/wifi", methods=["POST"])
def wifi_connect():
    b = body()
    if not b.get("ssid"):
        return {"error": "ssid is required"}, 400
    try:
        out = sysmod.wifi_connect(b["ssid"], b.get("password", ""))
    except Exception as e:
        return {"error": str(e)}, 409
    return {"ok": True, "message": out}


@bp.route("/api/system/reboot", methods=["POST"])
def reboot():
    try:
        sysmod.reboot()
    except Exception as e:
        return {"error": str(e)}, 409
    return {"ok": True}, 202


@bp.route("/api/system/restart", methods=["POST"])
def restart_server():
    """Restart HORTIS (to load plugin code updated by an install). Under systemd this is a clean
    exit; Restart=always starts it again a few seconds later."""
    import os
    import signal
    import threading
    from ..core.installer import under_systemd
    if not under_systemd():
        return {"error": "HORTIS isn't running as a service here: stop it and start it again yourself"}, 409
    threading.Timer(0.5, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
    return {"ok": True, "message": "restarting: the page reconnects in a few seconds"}, 202


@bp.route("/api/health")
def health():
    return platform().health.snapshot()


@bp.route("/api/health/check", methods=["POST"])
def health_check_now():
    p = platform()
    p.health.check()
    return p.health.snapshot()


@bp.route("/api/health/<issue_id>/dismiss", methods=["POST"])
def health_dismiss(issue_id):
    p = platform()
    if not p.health.dismiss(issue_id):
        return {"error": "this warning can't be dismissed: it goes away when the cause is fixed"}, 409
    return p.health.snapshot()


@bp.route("/api/backups")
def backups_list():
    b = platform().backups
    return {"backups": b.list(), "status": b.status()}


@bp.route("/api/backups", methods=["POST"])
def backups_create():
    from ..core.backups import BackupError
    p = platform()
    try:
        result = p.backups.backup_now(reason="manual")
    except BackupError as e:
        return {"error": str(e)}, 409
    p.health.check()
    return result, 201


@bp.route("/api/backups/<name>")
def backups_download(name):
    from ..core.backups import BackupError
    try:
        path = platform().backups.path_of(name)
    except BackupError as e:
        return {"error": str(e)}, 404
    return send_file(path, as_attachment=True, download_name=name, mimetype="application/vnd.sqlite3")


@bp.route("/api/backups/<name>", methods=["DELETE"])
def backups_delete(name):
    from ..core.backups import BackupError
    p = platform()
    try:
        p.backups.delete(name)
    except BackupError as e:
        return {"error": str(e)}, 404
    p.health.check()
    return {"ok": True, "backups": p.backups.list()}


@bp.route("/api/mqtt")
def mqtt_status():
    return platform().mqtt.status()


@bp.route("/api/logs")
def logs():
    p = platform()
    return {"lines": p.log_buffer.lines(after=int(request.args.get("after", 0)),
                                        level=request.args.get("level") or None)}
