"""
The platform's database: one SQLite file (``<data dir>/hortis.db``) for everything recorded.

Tables
------
    experiments      one row per experiment (grow trial). Every other row carries the
                     experiment that was active when it was recorded.
    readings         time series from any source: sensor nodes, the motion platform's pose,
                     ... ``kind`` says what it is, ``payload`` holds the values as JSON.
    switch_events    every change of a switch (light, pump, ...), and why it changed
                     (schedule, manual, override, external).
    capture_events   one row per data capture: when, why (``trigger``), where (``location``,
                     e.g. the gantry pose or waypoint), and which routine run it belongs to.
    capture_items    what each provider returned for a capture (sensor snapshot, image set,
                     pose, or the error if it failed).
    images           one row per image file saved during a capture (path relative to the
                     data dir). ``s3_key`` once cloud sync uploaded it; ``archived_at`` once its
                     local file was deleted after checking the S3 copy (see cloud_sync).
    sync_state       how far each cloud-sync target has got, per table.
    logbook          what people did or saw, and notable system events (see core/logbook.py):
                     when it happened, category, text, author, subject, optional capture link,
                     earlier versions in ``history``; deleting only sets ``deleted_at``.
    logbook_photos   photos attached to logbook entries (path relative to the data dir).

All times are UTC ISO-8601 strings (``2026-12-09T23:50:00.123+00:00``); the web page shows
them in the browser's local time.

Safety: the schema is versioned; an existing file is copied (``before_migrate``) before its
schema is upgraded. If the file disappears while HORTIS runs, the next call recreates an empty
database at once (so recording continues) and reports it through ``on_recreated``; the health
monitor turns that into a warning pointing at the latest backup. ``quick_check()`` and
``heartbeat()`` let the health monitor detect a damaged or unwritable file.

Threading: each call opens its own short-lived connection. The database runs in WAL mode, so
readers (the web page, exports) never block writers (sensor logging), and any thread may call
any method.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

log = logging.getLogger(__name__)

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS experiments (
    experiment_id TEXT PRIMARY KEY,
    name          TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL DEFAULT '',
    crop          TEXT NOT NULL DEFAULT '',
    start_time    TEXT NOT NULL,
    end_time      TEXT,
    notes         TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS readings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    time          TEXT NOT NULL,
    experiment_id TEXT,
    source        TEXT NOT NULL,
    device_id     TEXT NOT NULL,
    kind          TEXT NOT NULL,
    payload       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS readings_time ON readings(time);
CREATE INDEX IF NOT EXISTS readings_exp_kind ON readings(experiment_id, kind, time);
CREATE TABLE IF NOT EXISTS switch_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    time          TEXT NOT NULL,
    experiment_id TEXT,
    switch_id     TEXT NOT NULL,
    state         INTEGER,
    source        TEXT NOT NULL,
    detail        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS switch_events_time ON switch_events(switch_id, time);
CREATE TABLE IF NOT EXISTS capture_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id    TEXT NOT NULL UNIQUE,
    time          TEXT NOT NULL,
    experiment_id TEXT,
    trigger       TEXT NOT NULL,
    run_id        TEXT,
    location      TEXT,
    status        TEXT NOT NULL DEFAULT 'running',
    notes         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS capture_events_exp ON capture_events(experiment_id, time);
CREATE TABLE IF NOT EXISTS capture_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id    TEXT NOT NULL REFERENCES capture_events(capture_id),
    provider      TEXT NOT NULL,
    ok            INTEGER NOT NULL,
    payload       TEXT,
    error         TEXT
);
CREATE INDEX IF NOT EXISTS capture_items_capture ON capture_items(capture_id);
CREATE TABLE IF NOT EXISTS images (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id    TEXT REFERENCES capture_events(capture_id),
    time          TEXT NOT NULL,
    experiment_id TEXT,
    camera_id     TEXT NOT NULL,
    stream        TEXT NOT NULL,
    file_path     TEXT NOT NULL,
    size_bytes    INTEGER,
    meta          TEXT,
    s3_key        TEXT,
    archived_at   TEXT
);
CREATE INDEX IF NOT EXISTS images_exp ON images(experiment_id, time);
CREATE TABLE IF NOT EXISTS logbook (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    time          TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT,
    experiment_id TEXT,
    category      TEXT NOT NULL,
    text          TEXT NOT NULL,
    author        TEXT NOT NULL DEFAULT '',
    subject       TEXT NOT NULL DEFAULT '',
    capture_id    TEXT,
    source        TEXT NOT NULL DEFAULT 'person',
    deleted_at    TEXT,
    history       TEXT,
    seq           INTEGER NOT NULL DEFAULT 0,
    influx_sent   TEXT
);
CREATE INDEX IF NOT EXISTS logbook_time ON logbook(experiment_id, time);
CREATE INDEX IF NOT EXISTS logbook_seq ON logbook(seq);
CREATE INDEX IF NOT EXISTS logbook_capture ON logbook(capture_id);
CREATE TABLE IF NOT EXISTS logbook_photos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id      INTEGER NOT NULL REFERENCES logbook(id),
    time          TEXT NOT NULL,
    file_path     TEXT NOT NULL,
    size_bytes    INTEGER,
    content_type  TEXT,
    original_name TEXT NOT NULL DEFAULT '',
    removed_at    TEXT,
    s3_key        TEXT
);
CREATE INDEX IF NOT EXISTS logbook_photos_entry ON logbook_photos(entry_id);
CREATE TABLE IF NOT EXISTS sync_state (
    target        TEXT NOT NULL,
    tbl           TEXT NOT NULL,
    last_id       INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT,
    PRIMARY KEY (target, tbl)
);
"""

#: upgrades of existing files: {new version: [SQL]}
MIGRATIONS = {
    2: ["ALTER TABLE images ADD COLUMN s3_key TEXT",
        "ALTER TABLE images ADD COLUMN archived_at TEXT"],
    3: [],                            # new tables only (logbook, logbook_photos): created by SCHEMA
}

#: tables that can be read incrementally (by id) for exports and cloud sync
SYNC_TABLES = ("readings", "switch_events", "capture_events", "capture_items", "images", "logbook_photos")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: Optional[datetime] = None) -> str:
    """UTC ISO-8601 with milliseconds."""
    return (dt or utcnow()).astimezone(timezone.utc).isoformat(timespec="milliseconds")


def _dumps(value: Any) -> Optional[str]:
    if value is None:
        return None
    return json.dumps(value, default=str, allow_nan=False) if not isinstance(value, str) else value


def _clean_nan(value: Any) -> Any:
    """JSON has no NaN; sensor nodes sometimes send it. Store it as null."""
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, dict):
        return {k: _clean_nan(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_nan(v) for v in value]
    return value


class Database:
    def __init__(self, path: Path,
                 before_migrate: Optional[Callable[[Path, int, int], None]] = None,
                 on_recreated: Optional[Callable[[str], None]] = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.before_migrate = before_migrate
        self.on_recreated = on_recreated
        self._create_lock = threading.Lock()
        self.recreated_at: Optional[str] = None
        self.moved_aside: Optional[str] = None
        try:
            self._initialize()
        except sqlite3.DatabaseError as e:
            # Not openable at all ("file is not a database", "malformed"): keep it for recovery,
            # start a fresh one so the platform can run, and let the health monitor say so.
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            aside = self.path.with_name(f"{self.path.name}.damaged-{stamp}")
            for suffix in ("", "-wal", "-shm"):
                src = Path(str(self.path) + suffix)
                if src.exists():
                    src.replace(Path(str(aside) + suffix))
            self.moved_aside = str(aside)
            log.critical("the database %s could not be opened (%s): moved to %s, starting a new one",
                         self.path, e, aside)
            self._initialize()

    def _initialize(self) -> None:
        existed = self.path.exists() and self.path.stat().st_size > 0
        conn = sqlite3.connect(self.path, timeout=30)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            has_meta = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
            version = 0
            if has_meta:
                row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                version = int(row[0]) if row else 1
            pending = [v for v in sorted(MIGRATIONS) if v > version] if (existed and has_meta) else []
            if pending and self.before_migrate is not None:
                conn.close()
                self.before_migrate(self.path, version, SCHEMA_VERSION)
                conn = sqlite3.connect(self.path, timeout=30)
            for v in pending:
                for sql in MIGRATIONS[v]:
                    try:
                        conn.execute(sql)
                    except sqlite3.OperationalError as e:
                        if "duplicate column" not in str(e):
                            raise
                log.info("database upgraded to schema version %d", v)
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                         (str(SCHEMA_VERSION),))
            conn.commit()
        finally:
            conn.close()

    def _recreate_if_missing(self) -> None:
        if self.path.exists():
            return
        with self._create_lock:
            if self.path.exists():
                return
            # The WAL files belonged to the deleted database: never apply them to a new one.
            for suffix in ("-wal", "-shm"):
                Path(str(self.path) + suffix).unlink(missing_ok=True)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._initialize()
            self.recreated_at = iso()
            log.critical("the database file %s was missing: a new, empty one was created", self.path)
        if self.on_recreated is not None:
            try:
                self.on_recreated(self.recreated_at)
            except Exception:
                log.exception("on_recreated handler failed")

    # ------------------------------------------------------------------ plumbing
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self._recreate_if_missing()
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def query(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def backup_to(self, dest: Path) -> Path:
        """A consistent copy of the database (safe while it's being written)."""
        return backup_file(self.path, dest)

    # ------------------------------------------------------------------ health
    def quick_check(self) -> str:
        """SQLite's integrity check (fast variant): "ok", or what is damaged."""
        try:
            conn = sqlite3.connect(self.path, timeout=30)
            try:
                rows = conn.execute("PRAGMA quick_check").fetchall()
            finally:
                conn.close()
        except sqlite3.DatabaseError as e:
            return str(e)
        text = "; ".join(r[0] for r in rows[:5])
        return "ok" if text == "ok" else text

    def heartbeat(self) -> None:
        """A tiny write: raises if the database can't be written (disk full, read-only...)."""
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('heartbeat', ?)", (iso(),))

    def file_size(self) -> int:
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.path) + suffix)
            if p.exists():
                total += p.stat().st_size
        return total

    # ------------------------------------------------------------------ experiments
    def create_experiment(self, experiment_id: str, name: str = "", description: str = "",
                          crop: str = "", start_time: Optional[str] = None, notes: str = "") -> Dict:
        now = iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO experiments(experiment_id, name, description, crop, start_time, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (experiment_id, name, description, crop, start_time or now, notes, now))
        return self.get_experiment(experiment_id)

    def update_experiment(self, experiment_id: str, **fields) -> Optional[Dict]:
        allowed = {"name", "description", "crop", "start_time", "end_time", "notes"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            cols = ", ".join(f"{k} = ?" for k in sets)
            with self.connect() as conn:
                conn.execute(f"UPDATE experiments SET {cols} WHERE experiment_id = ?",
                             (*sets.values(), experiment_id))
        return self.get_experiment(experiment_id)

    def get_experiment(self, experiment_id: str) -> Optional[Dict]:
        rows = self.query("SELECT * FROM experiments WHERE experiment_id = ?", (experiment_id,))
        return rows[0] if rows else None

    def list_experiments(self) -> List[Dict]:
        return self.query("""
            SELECT e.*,
                   (SELECT COUNT(*) FROM capture_events c WHERE c.experiment_id = e.experiment_id) AS captures,
                   (SELECT COUNT(*) FROM images i WHERE i.experiment_id = e.experiment_id) AS images,
                   (SELECT COUNT(*) FROM images i WHERE i.experiment_id = e.experiment_id
                        AND i.archived_at IS NOT NULL) AS images_archived,
                   (SELECT COALESCE(SUM(size_bytes), 0) FROM images i WHERE i.experiment_id = e.experiment_id
                        AND i.archived_at IS NULL) AS images_local_bytes,
                   (SELECT COUNT(*) FROM readings r WHERE r.experiment_id = e.experiment_id) AS readings
            FROM experiments e ORDER BY e.start_time DESC""")

    # ------------------------------------------------------------------ records
    def insert_reading(self, source: str, device_id: str, kind: str, payload: Any,
                       experiment_id: Optional[str], time: Optional[str] = None) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO readings(time, experiment_id, source, device_id, kind, payload)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (time or iso(), experiment_id, source, device_id, kind,
                 _dumps(_clean_nan(payload))))
            return cur.lastrowid

    def insert_switch_event(self, switch_id: str, state: Optional[bool], source: str,
                            experiment_id: Optional[str], detail: str = "") -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO switch_events(time, experiment_id, switch_id, state, source, detail)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (iso(), experiment_id, switch_id, None if state is None else int(bool(state)),
                 source, detail))
            return cur.lastrowid

    def create_capture(self, capture_id: str, trigger: str, experiment_id: Optional[str],
                       location: Any = None, run_id: Optional[str] = None, notes: str = "") -> str:
        t = iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO capture_events(capture_id, time, experiment_id, trigger, run_id, location, notes)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (capture_id, t, experiment_id, trigger, run_id, _dumps(location), notes))
        return t

    def add_capture_item(self, capture_id: str, provider: str, ok: bool, payload: Any = None,
                         error: Optional[str] = None) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO capture_items(capture_id, provider, ok, payload, error) VALUES (?, ?, ?, ?, ?)",
                (capture_id, provider, int(ok), _dumps(_clean_nan(payload)), error))

    def finish_capture(self, capture_id: str, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE capture_events SET status = ? WHERE capture_id = ?", (status, capture_id))

    def insert_image(self, capture_id: Optional[str], camera_id: str, stream: str, file_path: str,
                     size_bytes: Optional[int], experiment_id: Optional[str], meta: Any = None,
                     time: Optional[str] = None) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO images(capture_id, time, experiment_id, camera_id, stream, file_path, size_bytes, meta)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (capture_id, time or iso(), experiment_id, camera_id, stream, file_path, size_bytes,
                 _dumps(meta)))
            return cur.lastrowid

    # ------------------------------------------------------------------ queries
    def get_capture(self, capture_id: str) -> Optional[Dict]:
        rows = self.query("SELECT * FROM capture_events WHERE capture_id = ?", (capture_id,))
        if not rows:
            return None
        cap = _decode(rows[0], ("location",))
        cap["items"] = [_decode(r, ("payload",)) for r in
                        self.query("SELECT provider, ok, payload, error FROM capture_items WHERE capture_id = ?",
                                   (capture_id,))]
        cap["images"] = self.query("SELECT id, camera_id, stream, file_path, size_bytes, archived_at, s3_key"
                                   " FROM images WHERE capture_id = ?", (capture_id,))
        return cap

    def recent_captures(self, experiment_id: Optional[str] = None, limit: int = 50) -> List[Dict]:
        where, params = ("WHERE experiment_id = ?", (experiment_id,)) if experiment_id else ("", ())
        rows = self.query(f"""
            SELECT c.*, (SELECT COUNT(*) FROM images i WHERE i.capture_id = c.capture_id) AS image_count
            FROM capture_events c {where} ORDER BY c.id DESC LIMIT ?""", (*params, int(limit)))
        return [_decode(r, ("location",)) for r in rows]

    def readings(self, experiment_id: Optional[str] = None, kind: Optional[str] = None,
                 device_id: Optional[str] = None, since: Optional[str] = None,
                 until: Optional[str] = None, limit: int = 1000) -> List[Dict]:
        clauses, params = [], []
        for col, val, op in (("experiment_id", experiment_id, "="), ("kind", kind, "="),
                             ("device_id", device_id, "="), ("time", since, ">="), ("time", until, "<=")):
            if val:
                clauses.append(f"{col} {op} ?")
                params.append(val)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.query(f"SELECT * FROM readings {where} ORDER BY time DESC LIMIT ?",
                          (*params, int(limit)))
        return [_decode(r, ("payload",)) for r in reversed(rows)]

    def switch_history(self, switch_id: Optional[str] = None, since: Optional[str] = None,
                       limit: int = 500) -> List[Dict]:
        clauses, params = [], []
        if switch_id:
            clauses.append("switch_id = ?")
            params.append(switch_id)
        if since:
            clauses.append("time >= ?")
            params.append(since)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.query(f"SELECT * FROM switch_events {where} ORDER BY id DESC LIMIT ?",
                          (*params, int(limit)))
        return list(reversed(rows))

    def images_for(self, experiment_id: Optional[str] = None, local_only: bool = False) -> List[Dict]:
        cond = " AND archived_at IS NULL" if local_only else ""
        if experiment_id:
            return self.query(f"SELECT * FROM images WHERE experiment_id = ?{cond} ORDER BY id", (experiment_id,))
        return self.query(f"SELECT * FROM images WHERE 1=1{cond} ORDER BY id")

    def image_summary(self, experiment_id: Optional[str]) -> Dict[str, int]:
        """Counts and sizes of an experiment's images (None: images without an experiment)."""
        where, params = ("experiment_id = ?", (experiment_id,)) if experiment_id else ("experiment_id IS NULL", ())
        row = self.query(f"""
            SELECT COUNT(*) AS total,
                   SUM(archived_at IS NULL) AS local,
                   SUM(archived_at IS NOT NULL) AS archived,
                   SUM(CASE WHEN archived_at IS NULL THEN COALESCE(size_bytes, 0) ELSE 0 END) AS local_bytes,
                   SUM(s3_key IS NOT NULL AND archived_at IS NULL) AS uploaded_local
            FROM images WHERE {where}""", params)[0]
        return {k: int(v or 0) for k, v in row.items()}

    def image_summary_all(self) -> Dict[str, int]:
        row = self.query("""SELECT COUNT(*) AS total, SUM(archived_at IS NULL) AS local,
                                   SUM(CASE WHEN archived_at IS NULL THEN COALESCE(size_bytes, 0) ELSE 0 END) AS local_bytes
                            FROM images""")[0]
        return {k: int(v or 0) for k, v in row.items()}

    def set_image_s3_key(self, image_id: int, key: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE images SET s3_key = ? WHERE id = ?", (key, image_id))

    def mark_image_archived(self, image_id: int, key: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE images SET s3_key = ?, archived_at = ? WHERE id = ?", (key, iso(), image_id))

    def image_bytes_since(self, since_iso: str) -> int:
        row = self.query("SELECT COALESCE(SUM(size_bytes), 0) AS b FROM images WHERE time >= ?", (since_iso,))
        return int(row[0]["b"])

    def counts(self) -> Dict[str, int]:
        out = {}
        with self.connect() as conn:
            for t in ("experiments",) + SYNC_TABLES:
                out[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        return out

    # ------------------------------------------------------------------ logbook
    LOGBOOK_FIELDS = ("time", "experiment_id", "category", "text", "author", "subject", "capture_id")

    def insert_log_entry(self, time: str, category: str, text: str, experiment_id: Optional[str],
                         author: str = "", subject: str = "", capture_id: Optional[str] = None,
                         source: str = "person") -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO logbook(time, created_at, experiment_id, category, text, author, subject,"
                " capture_id, source, seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " (SELECT COALESCE(MAX(seq), 0) + 1 FROM logbook))",
                (time, iso(), experiment_id, category, text, author, subject, capture_id, source))
            return cur.lastrowid

    def get_log_entry(self, entry_id: int) -> Optional[Dict]:
        rows = self.query("SELECT * FROM logbook WHERE id = ?", (int(entry_id),))
        if not rows:
            return None
        return self._log_entry_out(rows[0], self._photos_by_entry([rows[0]["id"]]))

    def update_log_entry(self, entry_id: int, changes: Dict[str, Any]) -> Optional[Dict]:
        """Apply changes; the version before them goes to ``history``."""
        changes = {k: v for k, v in changes.items() if k in self.LOGBOOK_FIELDS}
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM logbook WHERE id = ?", (int(entry_id),)).fetchone()
            if row is None:
                return None
            row = dict(row)
            changes = {k: v for k, v in changes.items() if row.get(k) != v}
            if changes:
                history = json.loads(row["history"]) if row["history"] else []
                history.append({**{k: row[k] for k in self.LOGBOOK_FIELDS},
                                "until": iso(), "version_from": row["updated_at"] or row["created_at"]})
                cols = ", ".join(f"{k} = ?" for k in changes)
                conn.execute(f"UPDATE logbook SET {cols}, history = ?, updated_at = ?,"
                             " seq = (SELECT COALESCE(MAX(seq), 0) + 1 FROM logbook) WHERE id = ?",
                             (*changes.values(), json.dumps(history), iso(), int(entry_id)))
        return self.get_log_entry(entry_id)

    def set_log_entry_deleted(self, entry_id: int, deleted: bool) -> Optional[Dict]:
        with self.connect() as conn:
            conn.execute("UPDATE logbook SET deleted_at = ?, seq = (SELECT COALESCE(MAX(seq), 0) + 1"
                         " FROM logbook) WHERE id = ?", (iso() if deleted else None, int(entry_id)))
        return self.get_log_entry(entry_id)

    def touch_log_entry(self, entry_id: int) -> None:
        """Mark an entry changed for sync (e.g. a photo was added) without a new version."""
        with self.connect() as conn:
            conn.execute("UPDATE logbook SET seq = (SELECT COALESCE(MAX(seq), 0) + 1 FROM logbook)"
                         " WHERE id = ?", (int(entry_id),))

    def list_log_entries(self, experiment_id: Optional[str] = None, without_experiment: bool = False,
                         categories: Optional[List[str]] = None, source: Optional[str] = None,
                         capture_id: Optional[str] = None, since: Optional[str] = None,
                         until: Optional[str] = None, search: Optional[str] = None,
                         include_deleted: bool = False, limit: int = 200) -> List[Dict]:
        clauses, params = [], []
        if experiment_id:
            clauses.append("experiment_id = ?")
            params.append(experiment_id)
        elif without_experiment:
            clauses.append("experiment_id IS NULL")
        if categories:
            clauses.append(f"category IN ({', '.join('?' * len(categories))})")
            params += list(categories)
        for col, val, op in (("source", source, "="), ("capture_id", capture_id, "="),
                             ("time", since, ">="), ("time", until, "<=")):
            if val:
                clauses.append(f"{col} {op} ?")
                params.append(val)
        if search:
            clauses.append("(text LIKE ? ESCAPE '\\' OR subject LIKE ? ESCAPE '\\' OR author LIKE ? ESCAPE '\\')")
            like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            params += [like, like, like]
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.query(f"SELECT * FROM logbook {where} ORDER BY time DESC, id DESC LIMIT ?",
                          (*params, int(limit)))
        photos = self._photos_by_entry([r["id"] for r in rows])
        return [self._log_entry_out(r, photos) for r in rows]

    def log_entries_changed_after(self, seq: int, limit: int = 500) -> List[Dict]:
        rows = self.query("SELECT * FROM logbook WHERE seq > ? ORDER BY seq LIMIT ?", (int(seq), int(limit)))
        photos = self._photos_by_entry([r["id"] for r in rows])
        return [self._log_entry_out(r, photos) for r in rows]

    def set_log_entry_influx_sent(self, entry_id: int, sent: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE logbook SET influx_sent = ? WHERE id = ?", (json.dumps(sent), int(entry_id)))

    def add_log_photo(self, entry_id: int, file_path: str, size_bytes: int, content_type: str,
                      original_name: str = "") -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO logbook_photos(entry_id, time, file_path, size_bytes, content_type, original_name)"
                " VALUES (?, ?, ?, ?, ?, ?)", (int(entry_id), iso(), file_path, size_bytes, content_type, original_name))
            return cur.lastrowid

    def get_log_photo(self, photo_id: int) -> Optional[Dict]:
        rows = self.query("SELECT * FROM logbook_photos WHERE id = ?", (int(photo_id),))
        return rows[0] if rows else None

    def set_log_photo_removed(self, photo_id: int, removed: bool) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE logbook_photos SET removed_at = ? WHERE id = ?",
                         (iso() if removed else None, int(photo_id)))

    def set_log_photo_s3_key(self, photo_id: int, key: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE logbook_photos SET s3_key = ? WHERE id = ?", (key, int(photo_id)))

    def _photos_by_entry(self, ids: List[int]) -> Dict[int, List[Dict]]:
        out: Dict[int, List[Dict]] = {}
        if not ids:
            return out
        rows = self.query(f"SELECT * FROM logbook_photos WHERE entry_id IN ({', '.join('?' * len(ids))})"
                          " AND removed_at IS NULL ORDER BY id", tuple(ids))
        for r in rows:
            out.setdefault(r["entry_id"], []).append(r)
        return out

    @staticmethod
    def _log_entry_out(row: Dict, photos: Dict[int, List[Dict]]) -> Dict:
        row = dict(row)
        row["history"] = json.loads(row["history"]) if row.get("history") else []
        row["influx_sent"] = json.loads(row["influx_sent"]) if row.get("influx_sent") else None
        row["photos"] = photos.get(row["id"], [])
        return row

    # ------------------------------------------------------------------ incremental reads (sync)
    def rows_after(self, table: str, last_id: int, limit: int = 500) -> List[Dict]:
        if table not in SYNC_TABLES:
            raise ValueError(f"not a syncable table: {table}")
        return self.query(f"SELECT * FROM {table} WHERE id > ? ORDER BY id LIMIT ?",
                          (int(last_id), int(limit)))

    def get_sync_position(self, target: str, table: str) -> int:
        rows = self.query("SELECT last_id FROM sync_state WHERE target = ? AND tbl = ?", (target, table))
        return rows[0]["last_id"] if rows else 0

    def set_sync_position(self, target: str, table: str, last_id: int) -> None:
        with self.connect() as conn:
            conn.execute("""INSERT INTO sync_state(target, tbl, last_id, updated_at) VALUES (?, ?, ?, ?)
                            ON CONFLICT(target, tbl) DO UPDATE SET last_id = excluded.last_id,
                            updated_at = excluded.updated_at""", (target, table, int(last_id), iso()))

    def sync_backlog(self, target: str) -> Dict[str, int]:
        out = {}
        with self.connect() as conn:
            for t in SYNC_TABLES:
                row = conn.execute("SELECT last_id FROM sync_state WHERE target = ? AND tbl = ?",
                                   (target, t)).fetchone()
                last = row[0] if row else 0
                out[t] = conn.execute(f"SELECT COUNT(*) FROM {t} WHERE id > ?", (last,)).fetchone()[0]
        return out


def backup_file(src: Path, dest: Path) -> Path:
    """Consistent copy of a SQLite file with the online backup API (safe while it's written)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.unlink(missing_ok=True)
    s = sqlite3.connect(Path(src), timeout=30)
    try:
        out = sqlite3.connect(tmp)
        try:
            s.backup(out)
        finally:
            out.close()
    finally:
        s.close()
    tmp.replace(dest)                 # a half-written copy never looks like a finished backup
    return dest


def _decode(row: Dict, json_cols: tuple) -> Dict:
    for c in json_cols:
        if row.get(c):
            try:
                row[c] = json.loads(row[c])
            except (TypeError, ValueError):
                pass
    return row
