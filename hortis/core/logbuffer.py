"""Keeps the last log lines in memory for Settings → Log (GET /api/logs)."""

import collections
import logging
import threading
import time
from typing import List, Optional


class LogBuffer(logging.Handler):
    def __init__(self, capacity: int = 1000):
        super().__init__()
        self._lines = collections.deque(maxlen=capacity)
        self._lock_ = threading.Lock()
        self._seq = 0
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:
            msg = record.getMessage()
        with self._lock_:
            self._seq += 1
            self._lines.append({"seq": self._seq, "time": record.created, "level": record.levelname,
                                "logger": record.name.replace("hortis.", ""), "message": msg})

    def lines(self, after: int = 0, level: Optional[str] = None, limit: int = 500) -> List[dict]:
        floor = logging.getLevelName(level.upper()) if level else 0
        with self._lock_:
            out = [line for line in self._lines if line["seq"] > after
                   and (not floor or logging.getLevelName(line["level"]) >= floor)]
        return out[-limit:]


def setup_logging(level: str = "INFO") -> LogBuffer:
    buffer = LogBuffer()
    root = logging.getLogger()
    root.setLevel(level)
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, LogBuffer) for h in root.handlers):
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                                               "%Y-%m-%d %H:%M:%S"))
        root.addHandler(console)
    buffer.setLevel(logging.INFO)
    root.addHandler(buffer)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    for noisy in ( "engineio", "socketio", "urllib3", "kasa", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.Formatter.converter = time.localtime
    return buffer
