"""
MQTT hub: one broker connection shared by every plugin.

chip_interface opened a separate MQTT client (and thread) per device plugin, each with its own
copy of the broker settings. Here the broker is configured once (Settings page, "MQTT broker")
and plugins just subscribe:

    ctx.mqtt.subscribe("atmino/sensor_out", on_message)     # on_message(topic, payload)
    ctx.mqtt.publish("nutrino/cmd", "calph")

- Subscriptions survive reconnects (re-subscribed automatically) and are removed when the
  plugin stops.
- Payloads are decoded for you: JSON objects/arrays become Python objects (``NaN``/``nan`` from
  sensor nodes become ``None``), other UTF-8 text stays a string, anything else stays bytes.
- Callbacks run on the MQTT network thread: keep them short (store the value, emit an event).
- The connection state is published on the ``mqtt`` event topic and shown in the page header.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger(__name__)

Callback = Callable[[str, Any], None]

_NAN = re.compile(r"(?<![\w\"])-?(?:NaN|nan|Infinity|inf)(?![\w\"])")


def decode_payload(raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    stripped = text.strip()
    if stripped[:1] in ("{", "["):
        try:
            return json.loads(_NAN.sub("null", stripped))
        except ValueError:
            pass
    return text


@dataclass
class _Sub:
    topic: str
    callback: Callback
    owner: str
    qos: int


class MqttHub:
    def __init__(self, events):
        self._events = events
        self._lock = threading.RLock()
        self._subs: List[_Sub] = []
        self._client = None
        self._settings: Dict[str, Any] = {}
        self.state = "disabled"
        self.error: Optional[str] = None
        self.connected_since: Optional[float] = None
        self.messages = 0

    # ------------------------------------------------------------------ connection
    def configure(self, host: str, port: int = 1883, username: str = "", password: str = "",
                  client_id: str = "", keepalive: int = 60, tls: bool = False) -> None:
        """(Re)connect with new settings. An empty host disables MQTT."""
        self.stop()
        self._settings = dict(host=host, port=int(port), username=username, password=password,
                              client_id=client_id or f"hortis-{uuid.uuid4().hex[:6]}",
                              keepalive=keepalive, tls=tls)
        if not host:
            self._set_state("disabled")
            return
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            self._set_state("error", "paho-mqtt is not installed (pip install paho-mqtt)")
            return
        client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                             client_id=self._settings["client_id"], clean_session=True)
        if username:
            client.username_pw_set(username, password or None)
        if tls:
            client.tls_set()
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        with self._lock:
            self._client = client
        self._set_state("connecting")
        try:
            client.connect_async(host, int(port), keepalive)
            client.loop_start()
        except Exception as e:
            self._set_state("error", str(e))

    def stop(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            try:
                client.disconnect()
                client.loop_stop()
            except Exception:
                pass
        self.connected_since = None

    @property
    def connected(self) -> bool:
        return self.state == "connected"

    def status(self) -> dict:
        s = self._settings
        return {"state": self.state, "error": self.error,
                "broker": f"{s.get('host')}:{s.get('port')}" if s.get("host") else None,
                "connected_since": self.connected_since, "messages": self.messages,
                "subscriptions": sorted({x.topic for x in self._subs})}

    def _set_state(self, state: str, error: Optional[str] = None) -> None:
        changed = (state, error) != (self.state, self.error)
        self.state, self.error = state, error
        if changed:
            if error:
                log.warning("MQTT %s: %s", state, error)
            else:
                log.info("MQTT %s", state)
            self._events.emit("mqtt", self.status())

    # ------------------------------------------------------------------ paho callbacks
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if getattr(reason_code, "is_failure", False):
            self._set_state("error", f"broker refused the connection: {reason_code}")
            return
        self.connected_since = time.time()
        with self._lock:
            topics = {(s.topic, s.qos) for s in self._subs}
        for topic, qos in topics:
            client.subscribe(topic, qos)
        self._set_state("connected")

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected_since = None
        with self._lock:
            ours = client is self._client
        if ours:
            self._set_state("connecting", None if str(reason_code) in ("Success", "0")
                            else f"disconnected ({reason_code}), reconnecting")

    def _on_message(self, client, userdata, msg):
        self.messages += 1
        payload = decode_payload(msg.payload)
        with self._lock:
            targets = [s for s in self._subs if _matches(s.topic, msg.topic)]
        for s in targets:
            try:
                s.callback(msg.topic, payload)
            except Exception:
                log.exception("MQTT callback of %s failed for %s", s.owner, msg.topic)

    # ------------------------------------------------------------------ plugin API
    def subscribe(self, topic: str, callback: Callback, owner: str = "", qos: int = 0) -> Callable[[], None]:
        sub = _Sub(topic, callback, owner, qos)
        with self._lock:
            self._subs.append(sub)
            client = self._client
        if client is not None and self.connected:
            client.subscribe(topic, qos)
        self._events.emit("mqtt", self.status())

        def unsubscribe() -> None:
            with self._lock:
                if sub in self._subs:
                    self._subs.remove(sub)
                still_used = any(s.topic == topic for s in self._subs)
                client = self._client
            if client is not None and not still_used and self.connected:
                client.unsubscribe(topic)
        return unsubscribe

    def publish(self, topic: str, payload: Any, qos: int = 0, retain: bool = False) -> bool:
        """Publish now. Returns False if not connected (nothing is queued)."""
        with self._lock:
            client = self._client
        if client is None or not self.connected:
            return False
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload)
        info = client.publish(topic, payload, qos=qos, retain=retain)
        return info.rc == 0

    def remove_owner(self, owner: str) -> None:
        with self._lock:
            subs = [s for s in self._subs if s.owner == owner]
        for s in subs:
            with self._lock:
                if s in self._subs:
                    self._subs.remove(s)
            with self._lock:
                client = self._client
                still = any(x.topic == s.topic for x in self._subs)
            if client is not None and self.connected and not still:
                client.unsubscribe(s.topic)


def _matches(pattern: str, topic: str) -> bool:
    try:
        from paho.mqtt.client import topic_matches_sub
        return topic_matches_sub(pattern, topic)
    except ImportError:                       # pragma: no cover
        return pattern == topic
