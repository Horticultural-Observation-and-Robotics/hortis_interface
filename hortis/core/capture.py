"""
Capture service: take one synchronised snapshot of the whole platform.

A *capture event* is the unit of data collection: "at 14:00, at waypoint 3 of the morning
scan, this is what every sensor read, this is where the gantry was, these are the images".

Plugins contribute by registering a *capture provider*: a function that receives a
``CaptureRequest`` and returns a JSON-able dict (a sensor snapshot, the pose...). Providers
that produce files (the camera) save them under ``request.image_dir`` and record each one with
``request.add_image(...)``.

``capture()`` runs every provider **in parallel** (so a slow camera doesn't skew the sensor
timestamps), with a timeout, and stores the result:

    capture_events   one row: id, time, experiment, trigger, location, run id, status
    capture_items    one row per provider: ok/failed, payload or error
    images           one row per saved image

A failing provider never fails the capture: its error is stored and the status becomes
``partial``. Only one capture runs at a time; a second caller waits.

Triggers in use: ``manual`` (Capture button / API), ``routine`` (the motion plugin's scans),
``schedule`` and anything a plugin passes.
"""

from __future__ import annotations

import logging
import threading
import uuid
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger(__name__)


@dataclass
class CaptureRequest:
    """What a capture provider receives."""
    capture_id: str
    time: str                         # UTC ISO time the capture started
    experiment_id: Optional[str]
    trigger: str
    location: Any                     # e.g. {"x": .., "y": .., "z": .., "waypoint": 3}
    run_id: Optional[str]
    image_dir: Path                   # where to save files (created on first use)
    data_dir: Path
    _db: Any = field(repr=False, default=None)
    _images: List[dict] = field(default_factory=list, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add_image(self, camera_id: str, stream: str, path: Path, meta: Any = None,
                  time: Optional[str] = None) -> dict:
        """Record a file saved under image_dir. Returns the stored row (path relative to the
        data dir, so the data folder can be moved)."""
        path = Path(path)
        try:
            rel = str(path.resolve().relative_to(self.data_dir.resolve()))
        except ValueError:
            rel = str(path)
        size = path.stat().st_size if path.exists() else None
        row = {"camera_id": camera_id, "stream": stream, "file_path": rel, "size_bytes": size}
        if self._db is not None:
            row["id"] = self._db.insert_image(self.capture_id, camera_id, stream, rel, size,
                                              self.experiment_id, meta, time)
        with self._lock:
            self._images.append(row)
        return row


@dataclass
class _Provider:
    name: str
    fn: Callable[[CaptureRequest], Any]
    owner: str
    timeout: float


class CaptureService:
    def __init__(self, db, events, data_dir: Path, experiment: Callable[[], Optional[str]]):
        self._db = db
        self._events = events
        self._data_dir = Path(data_dir)
        self._experiment = experiment
        self._providers: Dict[str, _Provider] = {}
        self._lock = threading.Lock()
        self._capture_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="capture")
        self.last: Optional[dict] = None

    def register(self, name: str, fn: Callable[[CaptureRequest], Any], owner: str,
                 timeout: float = 60.0) -> None:
        with self._lock:
            if name in self._providers:
                raise ValueError(f"capture provider {name!r} already registered by "
                                 f"{self._providers[name].owner}")
            self._providers[name] = _Provider(name, fn, owner, timeout)

    def unregister(self, name: str) -> None:
        with self._lock:
            self._providers.pop(name, None)

    def providers(self) -> List[dict]:
        with self._lock:
            return [{"name": p.name, "owner": p.owner, "timeout": p.timeout}
                    for p in self._providers.values()]

    @property
    def busy(self) -> bool:
        return self._capture_lock.locked()

    def capture(self, trigger: str = "manual", location: Any = None, run_id: Optional[str] = None,
                providers: Optional[List[str]] = None, notes: str = "") -> dict:
        with self._capture_lock:
            return self._capture(trigger, location, run_id, providers, notes)

    def _capture(self, trigger, location, run_id, only, notes) -> dict:
        capture_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        experiment_id = self._experiment()
        t = self._db.create_capture(capture_id, trigger, experiment_id, location, run_id, notes)
        day = capture_id[:8]
        request = CaptureRequest(
            capture_id=capture_id, time=t, experiment_id=experiment_id, trigger=trigger,
            location=location, run_id=run_id,
            image_dir=self._data_dir / "images" / (experiment_id or "no_experiment") / day / capture_id,
            data_dir=self._data_dir, _db=self._db)

        with self._lock:
            providers = [p for p in self._providers.values() if not only or p.name in only]
        started = time.monotonic()
        futures = {p.name: (p, self._pool.submit(p.fn, request)) for p in providers}

        items: Dict[str, dict] = {}
        for name, (p, fut) in futures.items():
            remaining = p.timeout - (time.monotonic() - started)
            try:
                items[name] = {"ok": True, "payload": fut.result(timeout=max(0.0, remaining))}
            except FutureTimeout:
                items[name] = {"ok": False, "error": f"timed out after {p.timeout:g} s"}
                fut.cancel()
            except Exception as e:
                log.warning("capture provider %s failed: %s", name, e)
                items[name] = {"ok": False, "error": f"{type(e).__name__}: {e}" if str(e) else type(e).__name__}
            it = items[name]
            self._db.add_capture_item(capture_id, name, it["ok"], it.get("payload"), it.get("error"))

        ok = [it["ok"] for it in items.values()]
        status = "ok" if ok and all(ok) else ("failed" if not any(ok) else "partial")
        self._db.finish_capture(capture_id, status)
        result = {"capture_id": capture_id, "time": t, "experiment_id": experiment_id,
                  "trigger": trigger, "location": location, "run_id": run_id, "status": status,
                  "items": items, "images": list(request._images)}
        self.last = result
        log.info("capture %s (%s): %s, %d image(s)", capture_id, trigger, status, len(request._images))
        self._events.emit("capture", {k: v for k, v in result.items() if k != "items"} |
                          {"providers": {k: v["ok"] for k, v in items.items()}})
        return result
