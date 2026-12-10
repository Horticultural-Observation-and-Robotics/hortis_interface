"""
Event bus: how the server pushes live updates to web pages (and to other server code).

Everything that changes publishes on a *topic*:

    switches                    a switch changed state, mode or schedule
    capture                     a capture event finished
    experiment                  the active experiment changed
    mqtt                        the shared MQTT connection changed state
    plugins                     a plugin was enabled, disabled, started, stopped or failed
    plugin.<name>.<topic>       anything a plugin publishes with ctx.emit(topic, data)

Web pages receive every event as one Socket.IO message, ``"hortis"``, carrying
``{"topic": ..., "data": ..., "time": ...}``, and filter on the topic in JavaScript
(``hortis.on("plugin.motion.status", fn)``). chip_interface used one Socket.IO event name
per device (``atmino_mqtt_update``, ``pump_control_update``...); one channel with topics is
easier to follow and to debug (open the browser console and run ``hortis.debug = true``).

The bus remembers the last value of each topic, so a page that opens late can ask for it
(``GET /api/events/last?topic=...``) instead of waiting for the next update.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger(__name__)

Listener = Callable[[str, Any], None]


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: List[tuple] = []          # (prefix, callback)
        self._last: Dict[str, dict] = {}
        self._socketio = None

    def attach_socketio(self, socketio) -> None:
        self._socketio = socketio

    def subscribe(self, prefix: str, callback: Listener) -> Callable[[], None]:
        """Call callback(topic, data) for every topic starting with prefix ("" = all).
        Returns a function that unsubscribes."""
        entry = (prefix, callback)
        with self._lock:
            self._listeners.append(entry)

        def unsubscribe() -> None:
            with self._lock:
                if entry in self._listeners:
                    self._listeners.remove(entry)
        return unsubscribe

    def emit(self, topic: str, data: Any = None, remember: bool = True) -> None:
        message = {"topic": topic, "data": data, "time": time.time()}
        with self._lock:
            if remember:
                self._last[topic] = message
            listeners = [cb for prefix, cb in self._listeners if topic.startswith(prefix)]
        for cb in listeners:
            try:
                cb(topic, data)
            except Exception:
                log.exception("event listener failed for %s", topic)
        if self._socketio is not None:
            try:
                self._socketio.emit("hortis", message)
            except Exception as e:                      # never let the UI break the caller
                log.debug("socket emit failed for %s: %s", topic, e)

    def last(self, topic: Optional[str] = None, prefix: Optional[str] = None) -> Any:
        with self._lock:
            if topic is not None:
                return self._last.get(topic)
            return {t: m for t, m in self._last.items() if prefix is None or t.startswith(prefix)}

    def forget(self, prefix: str) -> None:
        with self._lock:
            for t in [t for t in self._last if t.startswith(prefix)]:
                del self._last[t]
