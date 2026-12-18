"""
Health monitor: storage and database checks, shown as a banner on every page.

Every minute it checks:

    disk            free space on the data drive. Below ``disk_warn_gb``: a warning; below
                    ``disk_critical_gb``: critical. Recording **never** stops because of it;
                    the banner asks to set up cloud sync (S3), then to archive the images that
                    are safely uploaded (Data page). It also estimates the days left at the last
                    week's image rate.
    database_write  a tiny write to the database (``heartbeat``): fails when the drive is full,
                    read-only, or the file is locked.
    database_missing  the file disappeared while HORTIS ran: a new empty one was created (so
                    recording continues), and the banner points at the latest backup.
    database_damaged  ``PRAGMA quick_check`` at start-up and once a day.
    backups         the last backup failed, or the newest daily backup is more than two days old.

Issues are dicts ``{id, level: warning|critical, title, message, actions: [{label, href}],
dismissible}``, published on the ``health`` event topic and in ``GET /api/health``. Only issues
about something that already happened (a recreated database) can be dismissed; conditions that
are still true (low disk) stay until they're fixed.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

log = logging.getLogger(__name__)

GB = 1e9
INTEGRITY_EVERY_S = 24 * 3600

#: issues that also go into the logbook (as system entries) when they appear or get worse
LOGBOOK_ISSUES = ("disk", "database_write", "database_damaged", "database_missing", "database_moved")
_RANK = {None: 0, "warning": 1, "critical": 2}


class HealthMonitor:
    def __init__(self, platform, period_s: float = 60.0):
        self.p = platform
        self.period_s = period_s
        self._issues: Dict[str, dict] = {}
        self._dismissed: set = set()
        self._lock = threading.Lock()
        # One check at a time (the background thread, start-up and the web API all run them): a
        # check's consequences, such as its logbook entry, are done when it returns. Re-entrant,
        # in case something a check calls triggers another.
        self._check_lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_integrity = 0.0
        self._integrity: str = "ok"
        self.storage: dict = {}
        self.started = time.time()
        self._unsubs: list = []

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.check(integrity=True)
        # cloud sync switched on/off or reconfigured: update the advice now, not in a minute
        for prefix in ("plugins", "plugin.cloud_sync.settings", "backups"):
            self._unsubs.append(self.p.events.subscribe(prefix, lambda topic, data: self._soon()))
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="health", daemon=True)
        self._thread.start()

    def _soon(self) -> None:
        threading.Thread(target=self._safe_check, name="health-now", daemon=True).start()

    def _safe_check(self) -> None:
        try:
            self.check()
        except Exception:
            log.exception("health check failed")

    def stop(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs.clear()
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.period_s):
            try:
                self.check(integrity=time.time() - self._last_integrity > INTEGRITY_EVERY_S)
            except Exception:
                log.exception("health check failed")

    # ------------------------------------------------------------------ checks
    def check(self, integrity: bool = False) -> List[dict]:
        with self._check_lock:
            return self._check(integrity)

    def _check(self, integrity: bool) -> List[dict]:
        issues: Dict[str, dict] = {}
        self._check_disk(issues)
        self._check_database(issues, integrity)
        self._check_backups(issues)
        with self._lock:
            before = {k: (v["level"], v["message"]) for k, v in self._issues.items()}
            self._issues = issues
            self._dismissed &= set(issues)          # a fixed issue may come back later: show it again
            after = {k: (v["level"], v["message"]) for k, v in issues.items()}
        for k, (level, msg) in after.items():
            old = before.get(k, (None,))[0]
            if old != level:
                log.log(logging.CRITICAL if level == "critical" else logging.WARNING, "%s: %s", k, msg)
            if k in LOGBOOK_ISSUES and _RANK[level] > _RANK[old]:
                logbook = getattr(self.p, "logbook", None)
                if logbook is not None:
                    logbook.system(f"{issues[k]['title']}. {msg}", subject="HORTIS")
        for k in set(before) - set(after):
            log.info("%s: resolved", k)
        if before != after or not self.storage.get("published"):
            self.storage["published"] = True
            self.p.events.emit("health", self.snapshot())
        return self.issues()

    def _check_disk(self, issues: Dict[str, dict]) -> None:
        v = self.p.system.values
        data_dir = self.p.data_dir
        try:
            usage = shutil.disk_usage(data_dir)
        except OSError as e:
            issues["disk"] = _issue("disk", "critical", "The data folder can't be read",
                                    f"{data_dir}: {e}. Is the drive connected?")
            return
        week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        try:
            img = self.p.db.image_summary_all()
            rate = self.p.db.image_bytes_since(week_ago) / 7
        except Exception:
            img, rate = {"local_bytes": 0}, 0.0
        days_left = (usage.free / rate) if rate > 0 else None
        backups = self.p.backups.total_bytes() if self.p.backups.folder.resolve().is_relative_to(data_dir.resolve()) else 0
        self.storage = {"free_bytes": usage.free, "total_bytes": usage.total, "used_bytes": usage.used,
                        "images_local_bytes": img.get("local_bytes", 0), "db_bytes": self.p.db.file_size(),
                        "backups_bytes": backups, "image_bytes_per_day": rate, "days_left": days_left,
                        "warn_gb": v["disk_warn_gb"], "critical_gb": v["disk_critical_gb"],
                        "published": self.storage.get("published", False)}
        free_gb = usage.free / GB
        if free_gb >= v["disk_warn_gb"]:
            return
        level = "critical" if free_gb < v["disk_critical_gb"] else "warning"
        cloud = self.cloud_s3_ready()
        if days_left is None or days_left > 730:
            left = ""
        else:
            left = f" About {days_left:.0f} days left at the last week's image rate."
        parts = [f"{free_gb:.1f} GB free on the data drive ({data_dir}).{left}",
                 f"Local images use {fmt_bytes(img.get('local_bytes', 0))}."]
        if cloud:
            parts.append("Images uploaded to S3 can be removed from this drive: Data → Archive images "
                         "(each one is checked on S3 first).")
            actions = [{"label": "Archive images", "href": "/data"}]
        else:
            parts.append("Turn on cloud sync with Amazon S3 so images are uploaded, then archive them "
                         "from the Data page to free space.")
            actions = [{"label": "Set up cloud sync", "href": "/settings#plugins"},
                       {"label": "Data page", "href": "/data"}]
        if backups > 0.2 * GB:
            parts.append(f"Database backups use {fmt_bytes(backups)} (Settings → System).")
        if level == "critical":
            parts.append("Recording continues, but will fail when the drive is full.")
        issues["disk"] = _issue("disk", level,
                                "Data drive almost full" if level == "critical" else "Data drive getting full",
                                " ".join(parts), actions)

    def cloud_s3_ready(self) -> bool:
        pm = self.p.plugins
        if "cloud_sync" not in pm.records or not pm.enabled("cloud_sync"):
            return False
        s = pm.settings_of("cloud_sync")
        return bool(s.get("s3_enabled") and s.get("s3_bucket"))

    def _check_database(self, issues: Dict[str, dict], integrity: bool) -> None:
        db = self.p.db
        latest = self.p.backups.latest()
        restore = (f" The latest backup is {latest['name']} (Settings → System); restoring it is described "
                   f"in the docs, Storage and backups → Restoring a backup.") if latest else " There is no local backup yet."
        if db.moved_aside and "database_moved" not in self._dismissed:
            issues["database_moved"] = _issue(
                "database_moved", "critical", "The database was damaged and has been replaced",
                f"hortis.db couldn't be opened at start-up. It was kept as {db.moved_aside} and a new, empty "
                f"database was created so recording continues.{restore}",
                [{"label": "Backups", "href": "/settings#system"}], dismissible=True)
        if db.recreated_at and "database_missing" not in self._dismissed:
            issues["database_missing"] = _issue(
                "database_missing", "critical", "The database file was replaced",
                f"hortis.db disappeared at {_local(db.recreated_at)}. A new, empty database was created so "
                f"recording continues; everything recorded before is not in it.{restore}",
                [{"label": "Backups", "href": "/settings#system"}], dismissible=True)
        try:
            db.heartbeat()
        except Exception as e:
            full = "full" in str(e).lower()
            issues["database_write"] = _issue(
                "database_write", "critical", "Recording is failing",
                f"The database can't be written: {e}." + (" The drive is full: free space now." if full else ""),
                [{"label": "Settings", "href": "/settings#system"}])
        if integrity:
            self._last_integrity = time.time()
            self._integrity = db.quick_check()
            if self._integrity != "ok":
                log.critical("database integrity check failed: %s", self._integrity)
        if self._integrity != "ok":
            issues["database_damaged"] = _issue(
                "database_damaged", "critical", "The database file is damaged",
                f"SQLite's integrity check reports: {self._integrity[:300]}. Some records may be unreadable.{restore}",
                [{"label": "Backups", "href": "/settings#system"}])

    def _check_backups(self, issues: Dict[str, dict]) -> None:
        b = self.p.backups
        if not b.enabled:
            return
        if b.last_error:
            issues["backups"] = _issue("backups", "warning", "Database backup failed", b.last_error,
                                       [{"label": "Backups", "href": "/settings#system"}])
            return
        daily = [x for x in b.list() if x["kind"] == "daily"]
        if time.time() - self.started > 26 * 3600 and (not daily or time.time() - daily[0]["created"] > 2 * 86400):
            issues["backups"] = _issue("backups", "warning", "No recent database backup",
                                       "The newest daily backup is more than two days old." if daily
                                       else "No daily backup has been made yet.",
                                       [{"label": "Backups", "href": "/settings#system"}])

    # ------------------------------------------------------------------ views
    def issues(self) -> List[dict]:
        with self._lock:
            out = [i for k, i in self._issues.items() if k not in self._dismissed]
        return sorted(out, key=lambda i: (i["level"] != "critical", i["id"]))

    def dismiss(self, issue_id: str) -> bool:
        with self._lock:
            issue = self._issues.get(issue_id)
            if issue is None or not issue.get("dismissible"):
                return False
            self._dismissed.add(issue_id)
        if issue_id == "database_missing":
            self.p.db.recreated_at = None
        if issue_id == "database_moved":
            self.p.db.moved_aside = None
        self.p.events.emit("health", self.snapshot())
        return True

    def snapshot(self) -> dict:
        st = {k: v for k, v in self.storage.items() if k != "published"}
        return {"issues": self.issues(), "storage": st, "backups": self.p.backups.status()}


def _issue(iid: str, level: str, title: str, message: str, actions: Optional[list] = None,
           dismissible: bool = False) -> dict:
    return {"id": iid, "level": level, "title": title, "message": message, "actions": actions or [],
            "dismissible": dismissible}


def fmt_bytes(b: float) -> str:
    if b >= GB:
        return f"{b / GB:.1f} GB"
    if b >= 1e6:
        return f"{b / 1e6:.0f} MB"
    return f"{b / 1e3:.0f} kB"


def _local(iso_utc: str) -> str:
    try:
        return datetime.fromisoformat(iso_utc).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso_utc
