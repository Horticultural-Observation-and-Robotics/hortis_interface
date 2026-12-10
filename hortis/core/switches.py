"""
Switch service: every on/off output of the platform (lights, pumps, fans, heaters...) in one
place, whatever hardware drives it.

Plugins only *provide* switches (a Kasa plug, a relay on an MQTT node, a virtual switch for
testing): an object with ``read()`` and ``write(on)``, registered with
``ctx.register_switch(...)``. This service does the rest, the same way for all of them:

- **Modes.** ``manual``: the switch only changes when someone presses it.
  ``auto``: it follows its weekly schedule (see core/schedule.py).
- **Overrides.** Pressing a switch that is in auto mode holds the new state until the
  schedule's next change, then the schedule takes over again (shown on the page as
  "held until 22:00"). No more fighting the scheduler to run a pump by hand.
- **State sync.** Every switch is read every ``poll_s`` seconds, so the page shows the real
  state, including changes made outside HORTIS (the button on the plug). In auto mode the
  schedule is re-applied if the real state drifts from it.
- **Logging.** Every change goes into ``switch_events`` with its source (schedule, manual,
  override, external, startup) and the active experiment.
- **Persistence.** Modes and schedules are kept in ``config/switches.json`` by switch id, even
  while the plugin providing the switch is off.

All hardware I/O runs in a small thread pool, one call per switch at a time, so a plug that
doesn't answer can't stall the others (or the web page).
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import schedule as sched
from .store import read_json, write_json

log = logging.getLogger(__name__)

MODES = ("manual", "auto")
KINDS = ("light", "pump", "fan", "heater", "valve", "other")


@dataclass
class _Entry:
    switch: Any                    # hortis.plugin_api.Switch
    owner: str                     # plugin name
    state: Optional[bool] = None   # last known real state (None = unknown)
    online: bool = False
    error: Optional[str] = None
    last_read: float = 0.0
    last_write: float = 0.0
    commanded: Optional[bool] = None
    busy: bool = False
    next_poll: float = 0.0
    changed_at: Optional[str] = None


@dataclass
class _Config:
    mode: str = "manual"
    schedule: List[dict] = field(default_factory=list)
    override: Optional[dict] = None    # {"state": bool, "until": iso local or None}

    def to_json(self) -> dict:
        return {"mode": self.mode, "schedule": self.schedule, "override": self.override}


class SwitchError(RuntimeError):
    pass


class SwitchService:
    def __init__(self, config_path: Path, events, db=None,
                 experiment: Callable[[], Optional[str]] = lambda: None,
                 poll_s: float = 15.0, retry_s: float = 30.0, tick_s: float = 1.0,
                 clock: Callable[[], datetime] = datetime.now):
        self._path = Path(config_path)
        self._events = events
        self._db = db
        self._experiment = experiment
        self.poll_s = poll_s
        self.retry_s = retry_s
        self.tick_s = tick_s
        self._now = clock
        self._lock = threading.RLock()
        self._entries: Dict[str, _Entry] = {}
        self._configs: Dict[str, _Config] = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="switch-io")
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._load()

    # ------------------------------------------------------------------ persistence
    def _load(self) -> None:
        raw = read_json(self._path, {}) or {}
        for sid, c in raw.items():
            try:
                blocks = sched.validate_blocks(c.get("schedule", []))
            except ValueError as e:
                log.warning("switch %s: stored schedule ignored (%s)", sid, e)
                blocks = []
            mode = c.get("mode") if c.get("mode") in MODES else "manual"
            self._configs[sid] = _Config(mode=mode, schedule=blocks, override=c.get("override"))

    def _save(self) -> None:
        with self._lock:
            data = {sid: c.to_json() for sid, c in self._configs.items()}
        write_json(self._path, data)

    def _config(self, sid: str) -> _Config:
        if sid not in self._configs:
            self._configs[sid] = _Config()
        return self._configs[sid]

    # ------------------------------------------------------------------ registry
    def register(self, switch, owner: str) -> None:
        if switch.kind not in KINDS:
            switch.kind = "other"
        with self._lock:
            if switch.id in self._entries:
                raise SwitchError(f"switch id {switch.id!r} is already registered "
                                  f"by {self._entries[switch.id].owner}")
            self._entries[switch.id] = _Entry(switch=switch, owner=owner)
            self._config(switch.id)
        log.info("switch registered: %s (%s, from %s)", switch.id, switch.name, owner)
        self._publish(switch.id)

    def unregister(self, switch_id: str) -> None:
        with self._lock:
            self._entries.pop(switch_id, None)
        self._events.emit("switches", {"removed": switch_id})

    def ids(self) -> List[str]:
        with self._lock:
            return list(self._entries)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="switch-engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("switch engine tick failed")
            self._stop.wait(self.tick_s)

    # ------------------------------------------------------------------ engine
    def desired_state(self, sid: str, now: Optional[datetime] = None) -> Optional[bool]:
        """What the switch should be in auto mode right now (None in manual mode)."""
        now = now or self._now()
        with self._lock:
            cfg = self._config(sid)
            if cfg.mode != "auto":
                return None
            ov = cfg.override
            if ov is not None:
                until = ov.get("until")
                if until is None or now < datetime.fromisoformat(until):
                    return bool(ov["state"])
                cfg.override = None            # expired: back to the schedule
                expired = True
            else:
                expired = False
            want = sched.is_on(cfg.schedule, now)
        if expired:
            self._save()
            self._publish(sid)
        return want

    def tick(self) -> None:
        """One pass of the engine: poll states that are due, apply schedules. Called every
        tick_s by the engine thread (and directly by tests)."""
        mono = time.monotonic()
        now = self._now()
        with self._lock:
            sids = list(self._entries)
        for sid in sids:
            with self._lock:
                e = self._entries.get(sid)
                if e is None or e.busy:
                    continue
            want = self.desired_state(sid, now)
            with self._lock:
                needs_write = False
                if want is not None:
                    since_write = mono - e.last_write
                    if e.commanded != want:
                        # The schedule wants a change. After a failed write, wait retry_s.
                        needs_write = e.error is None or since_write >= self.retry_s
                    elif e.state != want and since_write >= self.retry_s:
                        # Already commanded but the real state differs (write failed, state
                        # unknown, or someone pressed the plug's button): apply it again.
                        needs_write = True
                needs_poll = mono >= e.next_poll
                if needs_write or needs_poll:
                    e.busy = True
            if needs_write:
                source = "override" if self._config(sid).override else "schedule"
                self._pool.submit(self._do_write, sid, want, source)
            elif needs_poll:
                self._pool.submit(self._do_read, sid)

    def _do_read(self, sid: str) -> None:
        with self._lock:
            e = self._entries.get(sid)
        if e is None:
            return
        try:
            state = e.switch.read()
            self._observe(sid, state, None)
        except Exception as ex:
            self._observe(sid, None, f"{type(ex).__name__}: {ex}" if str(ex) else type(ex).__name__)
        finally:
            with self._lock:
                e.busy = False
                e.next_poll = time.monotonic() + self.poll_s

    def _do_write(self, sid: str, on: bool, source: str, detail: str = "") -> Optional[str]:
        with self._lock:
            e = self._entries.get(sid)
        if e is None:
            return "switch not available"
        e.last_write = time.monotonic()
        e.commanded = on
        try:
            e.switch.write(on)
            try:
                state = e.switch.read()
            except Exception:
                state = on
            self._observe(sid, state, None, source=source, detail=detail)
            return None
        except Exception as ex:
            msg = f"{type(ex).__name__}: {ex}" if str(ex) else type(ex).__name__
            log.warning("switch %s: could not turn %s (%s)", sid, "on" if on else "off", msg)
            self._observe(sid, None, msg)
            return msg
        finally:
            with self._lock:
                e.busy = False
                e.next_poll = time.monotonic() + self.poll_s

    def _observe(self, sid: str, state: Optional[bool], error: Optional[str],
                 source: str = "external", detail: str = "") -> None:
        with self._lock:
            e = self._entries.get(sid)
            if e is None:
                return
            changed = False
            if error is not None:
                changed = e.online or e.error != error
                e.online, e.error = False, error
            else:
                e.last_read = time.time()
                if not e.online or e.error:
                    changed = True
                e.online, e.error = True, None
                if state is not None and state != e.state:
                    first = e.state is None
                    e.state = bool(state)
                    e.changed_at = datetime.now().astimezone().isoformat(timespec="seconds")
                    if e.commanded is None:
                        e.commanded = e.state
                    changed = True
                    src = "startup" if first and source == "external" else source
                    if src == "external" and e.commanded is not None and e.commanded != e.state:
                        detail = detail or "changed outside HORTIS"
                        e.commanded = e.state if self._config(sid).mode == "manual" else e.commanded
                    self._log_event(sid, e.state, src, detail)
        if changed:
            self._publish(sid)

    def _log_event(self, sid: str, state: Optional[bool], source: str, detail: str) -> None:
        if self._db is None:
            return
        try:
            self._db.insert_switch_event(sid, state, source, self._experiment(), detail)
        except Exception:
            log.exception("could not log switch event")

    # ------------------------------------------------------------------ commands (API)
    def set(self, sid: str, on: bool, source: str = "manual", wait: float = 10.0) -> dict:
        """Turn a switch on or off now. In auto mode this becomes an override that holds until
        the schedule's next change. Returns the switch's snapshot; raises SwitchError on
        failure."""
        with self._lock:
            if sid not in self._entries:
                raise SwitchError(f"unknown or unavailable switch {sid!r}")
            cfg = self._config(sid)
            detail = ""
            if cfg.mode == "auto":
                now = self._now()
                if bool(on) == sched.is_on(cfg.schedule, now):
                    cfg.override = None        # matches the schedule: nothing to hold
                else:
                    nxt = sched.next_change(cfg.schedule, now)
                    cfg.override = {"state": bool(on), "until": nxt.isoformat() if nxt else None}
                    detail = f"held until {nxt:%a %H:%M}" if nxt else "held"
                    source = "override"
        self._save()
        fut: Future = self._pool.submit(self._wait_and_write, sid, bool(on), source, detail)
        try:
            err = fut.result(timeout=wait)
        except Exception:
            err = "the switch did not answer in time"
        if err:
            raise SwitchError(err)
        return self.snapshot(sid)

    def _wait_and_write(self, sid: str, on: bool, source: str, detail: str) -> Optional[str]:
        deadline = time.monotonic() + 10
        while True:
            with self._lock:
                e = self._entries.get(sid)
                if e is None:
                    return "switch not available"
                if not e.busy:
                    e.busy = True
                    break
            if time.monotonic() > deadline:
                return "switch busy"
            time.sleep(0.05)
        return self._do_write(sid, on, source, detail)

    def set_mode(self, sid: str, mode: str) -> dict:
        if mode not in MODES:
            raise SwitchError(f"mode must be one of {MODES}")
        with self._lock:
            cfg = self._config(sid)
            cfg.mode = mode
            cfg.override = None
            if sid in self._entries:
                self._entries[sid].commanded = None if mode == "auto" else self._entries[sid].state
        self._save()
        self._log_event(sid, None, "mode", mode)
        self._publish(sid)
        return self.snapshot(sid)

    def set_schedule(self, sid: str, blocks: list) -> dict:
        try:
            clean = sched.validate_blocks(blocks)
        except ValueError as e:
            raise SwitchError(str(e)) from None
        with self._lock:
            cfg = self._config(sid)
            cfg.schedule = clean
            cfg.override = None
            if sid in self._entries:
                self._entries[sid].commanded = None
        self._save()
        self._publish(sid)
        return self.snapshot(sid)

    def clear_override(self, sid: str) -> dict:
        with self._lock:
            self._config(sid).override = None
            if sid in self._entries:
                self._entries[sid].commanded = None
        self._save()
        self._publish(sid)
        return self.snapshot(sid)

    def refresh(self, sid: str) -> None:
        with self._lock:
            if sid in self._entries:
                self._entries[sid].next_poll = 0

    # ------------------------------------------------------------------ views
    def snapshot(self, sid: str) -> dict:
        now = self._now()
        with self._lock:
            cfg = self._config(sid)
            e = self._entries.get(sid)
            out = {
                "id": sid,
                "available": e is not None,
                "name": e.switch.name if e else sid,
                "kind": e.switch.kind if e else "other",
                "owner": e.owner if e else None,
                "description": getattr(e.switch, "description", "") if e else "",
                "state": e.state if e else None,
                "online": e.online if e else False,
                "error": e.error if e else None,
                "changed_at": e.changed_at if e else None,
                "mode": cfg.mode,
                "schedule": cfg.schedule,
                "override": cfg.override,
            }
            blocks = list(cfg.schedule)
        out["scheduled_state"] = sched.is_on(blocks, now) if blocks else None
        nxt = sched.next_change(blocks, now) if (blocks and cfg.mode == "auto") else None
        out["next_change"] = nxt.isoformat() if nxt else None
        out["on_minutes_today"] = sched.on_minutes_per_day(blocks, now) if blocks else 0
        return out

    def all(self, include_unavailable: bool = True) -> List[dict]:
        with self._lock:
            sids = list(self._entries) + ([s for s in self._configs if s not in self._entries]
                                          if include_unavailable else [])
        return [self.snapshot(s) for s in sids]

    def states(self) -> Dict[str, Optional[bool]]:
        """{switch_id: state} for every available switch (used in capture events)."""
        with self._lock:
            return {sid: e.state for sid, e in self._entries.items()}

    def _publish(self, sid: str) -> None:
        try:
            self._events.emit("switches", {"switch": self.snapshot(sid)}, remember=False)
        except Exception:
            log.exception("could not publish switch %s", sid)
