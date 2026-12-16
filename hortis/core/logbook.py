"""
The logbook: what people did or saw, and notable system events, stored with the data so it can be
read next to it (``logbook`` and ``logbook_photos`` tables, see database.py).

An entry has
    time            when it happened (UTC). Defaults to now; can be earlier, for things written
                    down later ("the pump stopped around 3 am"). At most 10 minutes in the future.
    created_at      when it was written, and updated_at when it was last edited
    category        incident, intervention, maintenance, observation (people), or system
    text            what happened or what was done
    author          optional name (HORTIS has no accounts: the page remembers it per browser)
    subject         optional: what it is about (a switch, a sensor node, a camera, the gantry)
    capture_id      optional: a capture it refers to ("this image shows the tip burn")
    experiment_id   the active experiment when it was written, unless chosen otherwise
    source          "person", or "system" for entries HORTIS writes itself
    photos          attached images, stored under data/logbook/<YYYYMMDD>/

Editing keeps the record honest: the version before each edit is kept in ``history``. Deleting
only hides an entry (``deleted_at``); it can be restored. Removing a photo hides it too.

System entries (source "system", category "system") come from ``system()``: the health monitor
(low disk, database problems), plugins through ``ctx.logbook_entry()`` (the motion platform's
E-STOP and alarms). The same text about the same subject is written at most once per 10 minutes.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .database import iso

log = logging.getLogger(__name__)

CATEGORIES = {
    "observation": "Observation",
    "intervention": "Intervention",
    "maintenance": "Maintenance",
    "incident": "Incident",
}
SYSTEM = "system"
ALL_CATEGORIES = {**CATEGORIES, SYSTEM: "System"}

MAX_TEXT = 10000
MAX_SHORT = 120
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_PHOTOS_PER_REQUEST = 10
PHOTO_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
               ".gif": "image/gif", ".heic": "image/heic", ".heif": "image/heif"}
FUTURE_SLACK = timedelta(minutes=10)
SYSTEM_REPEAT_S = 600


class LogbookError(ValueError):
    """Invalid input; ``status`` is the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def parse_time(value: Any) -> str:
    """An ISO 8601 time with an offset (or Z) -> UTC ISO with milliseconds."""
    if not value:
        return iso()
    try:
        t = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        raise LogbookError("time must be an ISO 8601 date and time, e.g. 2026-12-16T14:30:00-05:00") from None
    if t.tzinfo is None:
        raise LogbookError("time needs a time zone (e.g. ...-05:00 or Z)")
    if t - datetime.now(timezone.utc) > FUTURE_SLACK:
        raise LogbookError("time is in the future: the logbook records what happened")
    return iso(t)


class LogbookService:
    def __init__(self, db, events, data_dir: Path, experiments):
        self._db = db
        self._events = events
        self._data_dir = Path(data_dir)
        self._experiments = experiments
        self._recent_system: Dict[tuple, float] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ reading
    def list(self, **filters) -> List[dict]:
        return self._db.list_log_entries(**filters)

    def get(self, entry_id: int) -> dict:
        entry = self._db.get_log_entry(entry_id)
        if entry is None:
            raise LogbookError(f"no logbook entry {entry_id}", 404)
        return entry

    # ------------------------------------------------------------------ writing
    def add(self, text: str, category: str = "observation", time: Any = None, author: str = "",
            subject: str = "", capture_id: Optional[str] = None, experiment_id: Any = "active",
            photos: Optional[List[dict]] = None) -> dict:
        """Add a person's entry. ``experiment_id``: "active" (default), an id, or None/"" for
        none. ``photos``: [{"stream": file-like, "filename": "IMG_1.jpg", "content_type": ...}]."""
        values = self._clean({"text": text, "category": category, "time": time, "author": author,
                              "subject": subject, "capture_id": capture_id,
                              "experiment_id": experiment_id}, new=True)
        self._check_photos(photos or [])
        stored = self._store_files(photos or [], values["time"])     # all files first: all or nothing
        try:
            entry_id = self._db.insert_log_entry(values["time"], values["category"], values["text"],
                                                 values["experiment_id"], values["author"], values["subject"],
                                                 values["capture_id"], source="person")
            self._record_photos(entry_id, stored)
        except BaseException:
            self._discard(stored)
            raise
        entry = self.get(entry_id)
        log.info("logbook: %s entry %d added", entry["category"], entry_id)
        self._emit("added", entry)
        return entry

    def update(self, entry_id: int, **changes) -> dict:
        current = self.get(entry_id)
        values = self._clean({k: v for k, v in changes.items() if k in
                              ("text", "category", "time", "author", "subject", "capture_id", "experiment_id")},
                             new=False, source=current["source"])
        entry = self._db.update_log_entry(entry_id, values)
        self._emit("updated", entry)
        return entry

    def delete(self, entry_id: int) -> dict:
        self.get(entry_id)
        entry = self._db.set_log_entry_deleted(entry_id, True)
        self._emit("deleted", entry)
        return entry

    def restore(self, entry_id: int) -> dict:
        self.get(entry_id)
        entry = self._db.set_log_entry_deleted(entry_id, False)
        self._emit("restored", entry)
        return entry

    def add_photos(self, entry_id: int, photos: List[dict]) -> dict:
        entry = self.get(entry_id)
        if not photos:
            raise LogbookError("no photo given")
        self._check_photos(photos)
        stored = self._store_files(photos, entry["time"])
        try:
            self._record_photos(entry_id, stored)
        except BaseException:
            self._discard(stored)
            raise
        self._db.touch_log_entry(entry_id)
        entry = self.get(entry_id)
        self._emit("updated", entry)
        return entry

    def remove_photo(self, entry_id: int, photo_id: int) -> dict:
        photo = self._db.get_log_photo(photo_id)
        if photo is None or photo["entry_id"] != int(entry_id):
            raise LogbookError(f"entry {entry_id} has no photo {photo_id}", 404)
        self._db.set_log_photo_removed(photo_id, True)
        self._db.touch_log_entry(entry_id)
        entry = self.get(entry_id)
        self._emit("updated", entry)
        return entry

    def photo_path(self, photo_id: int) -> Optional[Path]:
        photo = self._db.get_log_photo(photo_id)
        if photo is None:
            return None
        path = (self._data_dir / photo["file_path"]).resolve()
        try:
            path.relative_to(self._data_dir.resolve())
        except ValueError:
            return None
        return path

    def system(self, text: str, subject: str = "", author: str = "HORTIS") -> Optional[dict]:
        """An entry HORTIS writes itself. Never raises: the logbook must not break what reports
        to it. The same text about the same subject is written at most every 10 minutes."""
        key = (text, subject)
        now = time.monotonic()
        with self._lock:
            last = self._recent_system.get(key)
            if last is not None and now - last < SYSTEM_REPEAT_S:
                return None
            self._recent_system[key] = now
            for k in [k for k, t in self._recent_system.items() if now - t > SYSTEM_REPEAT_S]:
                del self._recent_system[k]
        try:
            entry_id = self._db.insert_log_entry(iso(), SYSTEM, text[:MAX_TEXT], self._experiments.active_id(),
                                                 author[:MAX_SHORT], subject[:MAX_SHORT], None, source="system")
            entry = self.get(entry_id)
        except Exception:
            log.exception("could not write the logbook entry %r", text)
            return None
        self._emit("added", entry)
        return entry

    # ------------------------------------------------------------------ helpers
    def _clean(self, values: Dict[str, Any], new: bool, source: str = "person") -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if "text" in values or new:
            text = str(values.get("text") or "").strip()
            if not text:
                raise LogbookError("write what happened or what you did")
            if len(text) > MAX_TEXT:
                raise LogbookError(f"the text is too long (at most {MAX_TEXT} characters)")
            out["text"] = text
        if "category" in values or new:
            cat = str(values.get("category") or "observation").strip().lower()
            allowed = ALL_CATEGORIES if source == SYSTEM else CATEGORIES
            if cat not in allowed:
                raise LogbookError(f"category must be one of: {', '.join(allowed)}")
            out["category"] = cat
        if "time" in values or new:
            out["time"] = parse_time(values.get("time"))
        for key in ("author", "subject"):
            if key in values or new:
                v = str(values.get(key) or "").strip()
                if len(v) > MAX_SHORT:
                    raise LogbookError(f"{key} is too long (at most {MAX_SHORT} characters)")
                out[key] = v
        if "capture_id" in values or new:
            cid = str(values.get("capture_id") or "").strip() or None
            if cid and self._db.get_capture(cid) is None:
                raise LogbookError(f"no capture {cid}")
            out["capture_id"] = cid
        if "experiment_id" in values or new:
            exp = values.get("experiment_id", "active")
            if exp == "active":
                exp = self._experiments.active_id()
            exp = (str(exp).strip() or None) if exp else None
            if exp and self._db.get_experiment(exp) is None:
                raise LogbookError(f"no experiment {exp}")
            out["experiment_id"] = exp
        return out

    @staticmethod
    def _check_photos(photos: List[dict]) -> None:
        if len(photos) > MAX_PHOTOS_PER_REQUEST:
            raise LogbookError(f"at most {MAX_PHOTOS_PER_REQUEST} photos at a time")
        for p in photos:
            ext = Path(p.get("filename") or "").suffix.lower()
            ctype = (p.get("content_type") or "").split(";")[0].strip().lower()
            if ext not in PHOTO_TYPES and not ctype.startswith("image/"):
                raise LogbookError(f"{p.get('filename') or 'a file'} isn't a photo (JPEG, PNG, WebP, GIF or HEIC)")

    def _store_files(self, photos: List[dict], entry_time: str) -> List[dict]:
        """Write the uploads under data/logbook/<day>/. Either all are written, or none is left."""
        day = datetime.fromisoformat(entry_time).astimezone().strftime("%Y%m%d")    # local, like images/
        folder = self._data_dir / "logbook" / day
        stored: List[dict] = []
        try:
            for p in photos:
                name = Path(p.get("filename") or "photo").name
                ext = Path(name).suffix.lower()
                if ext not in PHOTO_TYPES:
                    ext = {v: k for k, v in PHOTO_TYPES.items()}.get((p.get("content_type") or "").lower(), ".jpg")
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"{uuid.uuid4().hex[:12]}{ext}"
                stored.append({"path": path, "name": _safe_name(name), "content_type": PHOTO_TYPES[ext], "size": 0})
                size = 0
                with open(path, "wb") as f:
                    while True:
                        chunk = p["stream"].read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_PHOTO_BYTES:
                            raise LogbookError(f"{name} is larger than {MAX_PHOTO_BYTES // (1024 * 1024)} MB", 413)
                        f.write(chunk)
                if size == 0:
                    raise LogbookError(f"{name} is empty")
                stored[-1]["size"] = size
        except BaseException:
            self._discard(stored)
            raise
        return stored

    def _record_photos(self, entry_id: int, stored: List[dict]) -> None:
        for st in stored:
            self._db.add_log_photo(entry_id, str(st["path"].relative_to(self._data_dir)), st["size"],
                                   st["content_type"], st["name"])

    @staticmethod
    def _discard(stored: List[dict]) -> None:
        for st in stored:
            st["path"].unlink(missing_ok=True)

    def _emit(self, action: str, entry: dict) -> None:
        self._events.emit("logbook", {"action": action, "entry": entry}, remember=False)


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w.\- ]", "_", name)[:MAX_SHORT]
