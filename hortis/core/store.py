"""Small helpers for the JSON files in the config folder.

Writes are atomic (write to a temporary file, then rename), so a power cut while saving can't
leave a half-written settings file behind. Reads of a missing or corrupt file return the default
and log a warning instead of crashing the server.
"""

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_lock = threading.Lock()


def read_json(path: Path, default: Any = None) -> Any:
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, OSError) as e:
        log.warning("could not read %s (%s); using defaults", path, e)
        return default


def write_json(path: Path, data: Any, private: bool = False) -> None:
    """Atomically write `data` as pretty JSON. private=True: file mode 600 (for secrets)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=False)
                f.write("\n")
            if private:
                os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
