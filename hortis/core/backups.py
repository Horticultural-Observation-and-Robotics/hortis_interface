"""
Local database backups.

Once a day (``backup_time``, default 03:15) the database is copied into the backup folder with
SQLite's online backup API, which gives a consistent copy while HORTIS keeps writing. Each copy
is checked (``PRAGMA quick_check``) and the newest ``backup_keep`` are kept; older ones are
deleted. If HORTIS was off at backup time, the backup runs as soon as it starts and finds the
latest one more than a day old.

    <backup folder>/hortis-20261216-0315.db               daily
    <backup folder>/hortis-20261216-1502-manual.db        Back up now (Settings → System)
    <backup folder>/hortis-20261216-1503-before-v2.db     before a database upgrade

The folder defaults to ``<data dir>/backups``. That protects against a deleted or damaged
database file, but not against a dead drive: set ``backup_dir`` to another drive (a second USB
stick) for that, and use cloud sync for an off-site copy. Backups are only images of the
database (no photos), about the size of hortis.db, so a week of them is small.

Backups can be downloaded and deleted from Settings → System (to free space, or before taking
the drive away). Restoring is a manual step on purpose (docs/guide/storage.md → Restoring a backup).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import schedule as sched
from .database import backup_file

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"^hortis-\d{8}-\d{4}(-[a-z0-9-]+)?\.db$")
DAILY_RE = re.compile(r"^hortis-\d{8}-\d{4}\.db$")


class BackupError(RuntimeError):
    pass


class BackupService:
    def __init__(self, db_path: Path, settings: Callable[[], dict], default_dir: Path, events=None):
        self.db_path = Path(db_path)
        self._settings = settings
        self.default_dir = Path(default_dir)
        self._events = events
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_error: Optional[str] = None
        self.last_result: Optional[dict] = None
        self._last_check = datetime.now()

    # ------------------------------------------------------------------ settings
    @property
    def folder(self) -> Path:
        custom = (self._settings().get("backup_dir") or "").strip()
        return Path(custom).expanduser() if custom else self.default_dir

    @property
    def enabled(self) -> bool:
        return bool(self._settings().get("backup_enabled", True))

    # ------------------------------------------------------------------ backups
    def backup_now(self, reason: str = "manual") -> dict:
        """Copy the database now. reason: "" for the daily backup, else a short tag."""
        with self._lock:
            folder = self.folder
            stamp = datetime.now().strftime("%Y%m%d-%H%M")
            tag = re.sub(r"[^a-z0-9-]+", "-", reason.lower()).strip("-")
            name = f"hortis-{stamp}{'-' + tag if tag else ''}.db"
            dest = folder / name
            started = time.time()
            try:
                if not self.db_path.exists():
                    raise BackupError("there is no database file to back up")
                folder.mkdir(parents=True, exist_ok=True)
                backup_file(self.db_path, dest)
                check = _quick_check(dest)
                if check != "ok":
                    dest.unlink(missing_ok=True)
                    raise BackupError(f"the copy failed its integrity check ({check}); the database itself may be damaged")
            except BackupError as e:
                self._failed(str(e))
                raise
            except Exception as e:
                self._failed(f"{type(e).__name__}: {e}")
                raise BackupError(f"backup into {folder} failed: {e}") from None
            self.last_error = None
            removed = self.rotate()
            result = {"name": name, "size_bytes": dest.stat().st_size, "seconds": round(time.time() - started, 2),
                      "folder": str(folder), "removed": removed}
            self.last_result = result
            log.info("database backed up to %s (%.1f MB)", dest, result["size_bytes"] / 1e6)
            if self._events is not None:
                self._events.emit("backups", {"created": result})
            return result

    def _failed(self, msg: str) -> None:
        self.last_error = msg
        log.error("database backup failed: %s", msg)
        if self._events is not None:
            self._events.emit("backups", {"error": msg})

    def rotate(self) -> List[str]:
        """Keep the newest backup_keep daily backups (manual and pre-upgrade copies are kept
        until you delete them)."""
        keep = max(1, int(self._settings().get("backup_keep", 7)))
        daily = sorted((p for p in self.folder.glob("hortis-*.db") if DAILY_RE.match(p.name)),
                       key=lambda p: p.name, reverse=True)
        removed = []
        for old in daily[keep:]:
            try:
                old.unlink()
                removed.append(old.name)
            except OSError as e:
                log.warning("could not delete old backup %s: %s", old, e)
        return removed

    def list(self) -> List[dict]:
        folder = self.folder
        if not folder.is_dir():
            return []
        out = []
        for p in sorted(folder.glob("hortis-*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
            if not NAME_RE.match(p.name):
                continue
            st = p.stat()
            kind = "daily" if DAILY_RE.match(p.name) else p.stem.split("-", 3)[-1]
            out.append({"name": p.name, "size_bytes": st.st_size, "created": st.st_mtime, "kind": kind})
        return out

    def latest(self) -> Optional[dict]:
        items = self.list()
        return items[0] if items else None

    def path_of(self, name: str) -> Path:
        if not NAME_RE.match(name or ""):
            raise BackupError("not a backup name")
        p = self.folder / name
        if not p.is_file():
            raise BackupError(f"no backup called {name}")
        return p

    def delete(self, name: str) -> None:
        p = self.path_of(name)
        p.unlink()
        log.info("backup %s deleted", name)
        if self._events is not None:
            self._events.emit("backups", {"deleted": name})

    def total_bytes(self) -> int:
        return sum(b["size_bytes"] for b in self.list())

    # ------------------------------------------------------------------ schedule
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="backups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        if self._stop.wait(30):              # let the server finish starting
            return
        self.catch_up()
        while not self._stop.wait(30):
            try:
                self.tick()
            except Exception:
                log.exception("backup scheduler failed")

    def catch_up(self) -> None:
        """Back up now if the latest daily backup is more than a day old (HORTIS was off)."""
        if not self.enabled or not self.db_path.exists():
            return
        daily = [b for b in self.list() if b["kind"] == "daily"]
        if not daily or time.time() - daily[0]["created"] > 26 * 3600:
            try:
                self.backup_now(reason="")
            except BackupError:
                pass

    def tick(self, now: Optional[datetime] = None) -> None:
        now = now or datetime.now()
        last, self._last_check = self._last_check, now
        if not self.enabled:
            return
        try:
            times = sched.expand_triggers([self._settings().get("backup_time", "03:15")])
        except ValueError:
            return
        if sched.due_trigger(times, last, now):
            try:
                self.backup_now(reason="")
            except BackupError:
                pass

    def status(self) -> Dict:
        latest = self.latest()
        return {"enabled": self.enabled, "folder": str(self.folder), "last_error": self.last_error,
                "latest": latest, "count": len(self.list()), "total_bytes": self.total_bytes(),
                "keep": self._settings().get("backup_keep", 7), "time": self._settings().get("backup_time")}


def _quick_check(path: Path) -> str:
    import sqlite3
    try:
        conn = sqlite3.connect(path)
        try:
            rows = conn.execute("PRAGMA quick_check").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        return str(e)
    text = "; ".join(r[0] for r in rows[:5])
    return "ok" if text == "ok" else text
