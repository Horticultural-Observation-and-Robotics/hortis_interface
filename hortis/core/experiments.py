"""
Experiments: every record in the database is tagged with the experiment that was active when it
was made, so one database can hold many grow trials and each can be exported on its own.

The active experiment is stored in ``config/system.json`` (``active_experiment``) so it survives
restarts. "No active experiment" is allowed: records are then stored with an empty experiment.

chip_interface reloaded every plugin when the active experiment changed (each plugin cached it
in a global). Here plugins ask ``ctx.active_experiment()`` when they record, so switching is
instant and nothing restarts.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Dict, List, Optional

from .database import iso

log = logging.getLogger(__name__)

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class ExperimentError(ValueError):
    pass


class ExperimentService:
    def __init__(self, db, events, system):
        self._db = db
        self._events = events
        self._system = system           # SystemSettings
        self._lock = threading.Lock()

    def active_id(self) -> Optional[str]:
        return self._system.values.get("active_experiment") or None

    def active(self) -> Optional[Dict]:
        aid = self.active_id()
        return self._db.get_experiment(aid) if aid else None

    def list(self) -> List[Dict]:
        aid = self.active_id()
        rows = self._db.list_experiments()
        for r in rows:
            r["active"] = r["experiment_id"] == aid
        return rows

    def create(self, experiment_id: str, activate: bool = True, **fields) -> Dict:
        experiment_id = (experiment_id or "").strip()
        if not ID_RE.match(experiment_id):
            raise ExperimentError("the id must be 1-64 letters, digits, '_', '-' or '.', "
                                  "starting with a letter or digit (e.g. LETTUCE003)")
        with self._lock:
            if self._db.get_experiment(experiment_id):
                raise ExperimentError(f"experiment {experiment_id} already exists")
            exp = self._db.create_experiment(experiment_id, **{k: v for k, v in fields.items()
                                                               if k in ("name", "description", "crop",
                                                                        "start_time", "notes")})
        log.info("experiment %s created", experiment_id)
        if activate:
            self.set_active(experiment_id)
        return exp

    def update(self, experiment_id: str, **fields) -> Dict:
        if not self._db.get_experiment(experiment_id):
            raise ExperimentError(f"no experiment {experiment_id}")
        exp = self._db.update_experiment(experiment_id, **fields)
        self._publish()
        return exp

    def set_active(self, experiment_id: Optional[str]) -> Optional[Dict]:
        if experiment_id and not self._db.get_experiment(experiment_id):
            raise ExperimentError(f"no experiment {experiment_id}")
        self._system.update({"active_experiment": experiment_id or ""})
        log.info("active experiment: %s", experiment_id or "none")
        self._publish()
        return self.active()

    def end(self, experiment_id: str) -> Dict:
        exp = self.update(experiment_id, end_time=iso())
        if self.active_id() == experiment_id:
            self.set_active(None)
        return exp

    def _publish(self) -> None:
        self._events.emit("experiment", {"active": self.active()})
