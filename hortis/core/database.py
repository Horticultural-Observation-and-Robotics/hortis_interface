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
                     data dir).
    sync_state       how far each cloud-sync target has got, per table.

All times are UTC ISO-8601 strings (``2026-12-09T23:50:00.123+00:00``); the web page shows
them in the browser's local time.

Threading: each call opens its own short-lived connection. The database runs in WAL mode, so
readers (the web page, exports) never block writers (sensor logging), and any thread may call
any method.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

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
    meta          TEXT
);
CREATE INDEX IF NOT EXISTS images_exp ON images(experiment_id, time);
CREATE TABLE IF NOT EXISTS sync_state (
    target        TEXT NOT NULL,
    tbl           TEXT NOT NULL,
    last_id       INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT,
    PRIMARY KEY (target, tbl)
);
"""

#: tables that can be read incrementally (by id) for exports and cloud sync
SYNC_TABLES = ("readings", "switch_events", "capture_events", "capture_items", "images")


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
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                         (str(SCHEMA_VERSION),))

    # ------------------------------------------------------------------ plumbing
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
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
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as src:
            out = sqlite3.connect(dest)
            try:
                src.backup(out)
            finally:
                out.close()
        return dest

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
        cap["images"] = self.query("SELECT id, camera_id, stream, file_path, size_bytes FROM images"
                                   " WHERE capture_id = ?", (capture_id,))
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

    def images_for(self, experiment_id: Optional[str] = None) -> List[Dict]:
        if experiment_id:
            return self.query("SELECT * FROM images WHERE experiment_id = ? ORDER BY id", (experiment_id,))
        return self.query("SELECT * FROM images ORDER BY id")

    def counts(self) -> Dict[str, int]:
        out = {}
        with self.connect() as conn:
            for t in ("experiments",) + SYNC_TABLES:
                out[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        return out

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


def _decode(row: Dict, json_cols: tuple) -> Dict:
    for c in json_cols:
        if row.get(c):
            try:
                row[c] = json.loads(row[c])
            except (TypeError, ValueError):
                pass
    return row
