"""
Motion platform: the HORTIS gantry, driven by the kiichigo motion controller
(github.com/mohas95/kiichigoMotion) through its Python host library ``kiichigo``.

What it does
------------
- Connects to the controller over USB serial and reconnects if the cable is pulled or the
  board resets (the controller stops on its own when the host goes quiet: its watchdog).
- Manual control from the panel: enable/disable motors, home, jog, go to a position,
  stop, E-STOP, clear alarm. Targets are checked against the workspace limits first.
- Scan routines: visit a list of waypoints and run a capture event at each one (sensors,
  camera, pose: everything registered with the capture service), on a daily trigger schedule
  and/or on demand. Optionally switches lights on for imaging and restores them afterwards.
- Writes a logbook entry (source "system") for each alarm: an E-STOP (from HORTIS or the
  board), a limit switch, a failed homing, and the controller's watchdog stopping a move.
- Publishes the pose ~5 times a second (``plugin.motion.pose``), logs it as ``pose`` readings
  while it changes, and adds it to every capture event.

The firmware plans nothing: it plays absolute setpoints streamed at 100 Hz and enforces
velocity/acceleration/switch/soft limits itself. This plugin generates the setpoints
(minimum-jerk moves) and can abort a move at any time (the next setpoint is never sent and the
controller decelerates).

Coordinates are the controller's joint units: millimetres, x/y/z, as configured in the
firmware (firmware/main.cpp). Homing sets the switch-side positions defined there.

Endpoints (all POST unless noted; JSON bodies)
    GET  /state                 connection, controller status, job, routine
    POST /connect, /disconnect
    POST /enable    {"on": true}
    POST /home      {"joints": ["z"]}           (omit for all)
    POST /move      {"x": 100, "y": 50, "z": 0, "speed": 0.5}   any subset of axes
    POST /jog       {"axis": "x", "delta": 10}
    POST /stop, /estop, /clear_alarm
    POST /set_position {"x": 0, ...}           declare the current position (marks homed)
    POST /routine/run, /routine/abort
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from flask import request

from hortis.plugin_api import Plugin, PluginDefinition, PythonPackage, schedule as sched

AXES = ("x", "y", "z")
# The kiichigo version this HORTIS release was tested with: install.sh installs tag v<this>, and
# the panel warns when another major version is installed. Change it with the docs' table
# (docs/getting-started/platforms.md, "Compatible versions"): a test checks they agree.
KIICHIGO_TESTED = (Path(__file__).with_name("KIICHIGO_VERSION")).read_text().strip()
KIICHIGO_HINT = f"bash hortis/plugins/motion/install.sh (installs kiichigo {KIICHIGO_TESTED} from kiichigoMotion)"


def kiichigo_installed() -> Optional[str]:
    """The installed kiichigo version, or None if it isn't installed."""
    from importlib import metadata
    try:
        return metadata.version("kiichigo")
    except metadata.PackageNotFoundError:
        return None


def kiichigo_warning(installed: Optional[str]) -> Optional[str]:
    """A warning when the installed kiichigo isn't the major version HORTIS was tested with
    (semantic versioning: the same major version keeps the API). None if it is, or if kiichigo
    isn't installed (the plugin's requirement check says so)."""
    if installed is None:
        return None
    tested = KIICHIGO_TESTED.split(".")[0]
    if installed.split(".")[0] == tested:
        return None
    return (f"kiichigo {installed} is installed, but this HORTIS works with kiichigo {tested}.x "
            f"(tested with {KIICHIGO_TESTED}). Settings → Plugins → Motion platform → Install / update "
            f"installs {KIICHIGO_TESTED}; then flash the controller firmware from the same release.")


class Abort(Exception):
    """Raised inside a running move to stop streaming."""


class MotionPlugin(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.ctl = None
        self.conn_state = "disconnected"
        self.conn_error: Optional[str] = None
        self.want_connected = ctx.settings["auto_connect"]
        self._conn_lock = threading.RLock()
        self._last_status_time = None
        self._last_status_seen = 0.0
        self.job: Optional[dict] = None
        self._job_lock = threading.Lock()
        self._abort = threading.Event()
        self.events: List[dict] = []
        self.last_run: Optional[dict] = None
        self._routine_check = datetime.now()
        self._last_logged_pose = None
        self._last_logged_time = 0.0
        self._estop_pressed = 0.0         # when the E-STOP button in HORTIS was last pressed

    # ================================================================== lifecycle
    def start(self) -> None:
        self.ctx.register_capture_provider(self._capture, timeout=5)
        self.ctx.every(2.0, self._connection_watch, "connection")
        self.ctx.every(0.2, self._publish_pose, "pose")
        self.ctx.every(5.0, self._routine_scheduler, "routine-scheduler")

    def stop(self) -> None:
        self._abort.set()
        ctl = self.ctl
        if ctl is not None:
            try:
                st = ctl.status
                if st.state.name in ("RUNNING", "HOMING"):
                    ctl.stop(drain=False)
            except Exception:
                pass
        self._disconnect()

    # ================================================================== connection
    def _connect(self) -> None:
        from kiichigo import Controller
        port = self.ctx.settings["port"]
        if not port:
            raise RuntimeError("no serial port set (Settings → Plugins → Motion platform)")
        with self._conn_lock:
            self._disconnect()
            self.conn_state, self.conn_error = "connecting", None
            try:
                self.ctl = Controller(port, on_event=self._on_controller_event, timeout=3.0)
                self.conn_state = "connected"
                self._last_status_seen = time.monotonic()
                self.ctx.log.info("connected to %s: joints %s", port, ", ".join(self.ctl.joint_names))
            except Exception as e:
                self.ctl = None
                self.conn_state, self.conn_error = "error", f"{type(e).__name__}: {e}"
                raise

    def _disconnect(self) -> None:
        with self._conn_lock:
            ctl, self.ctl = self.ctl, None
            if ctl is not None:
                try:
                    ctl.close()
                except Exception:
                    pass
            if self.conn_state == "connected":
                self.conn_state = "disconnected"

    def _connection_watch(self) -> None:
        if self.ctl is not None:
            # The controller sends STATUS every 20 ms; if it stops, the link is gone.
            try:
                t = self.ctl.status.time_us
            except Exception:
                t = None
            now = time.monotonic()
            if t != self._last_status_time:
                self._last_status_time, self._last_status_seen = t, now
            elif now - self._last_status_seen > 2.0:
                self.ctx.log.warning("controller stopped answering; reconnecting")
                self._abort.set()
                self._disconnect()
                self.conn_state, self.conn_error = "error", "connection lost"
        if self.ctl is None and self.want_connected and self.ctx.settings["port"]:
            try:
                self._connect()
            except Exception as e:
                self.ctx.log.debug("connect failed: %s", e)

    def _on_controller_event(self, event) -> None:
        entry = {"time": time.time(), "code": event.code.name, "text": event.describe()}
        self.events = (self.events + [entry])[-30:]
        self.ctx.emit("event", entry, remember=False)
        if event.code.name in ("ALARM_RAISED", "WATCHDOG_STOP", "SETPOINT_REJECTED"):
            self.ctx.log.warning("controller: %s", event.describe())
        text = self.alarm_text(event)
        if text:
            run = self.last_run
            if run and run.get("state") == "running" and run.get("run_id"):
                text += f" During routine run {run['run_id']}."
            self.ctx.logbook_entry(text, subject="motion")

    def alarm_text(self, event) -> Optional[str]:
        """A logbook sentence for a controller event worth recording, else None."""
        code = event.code.name
        joint = None
        if event.joint is not None:
            try:
                joint = self.ctl.joint_names[event.joint]
            except Exception:
                joint = f"joint {event.joint}"
        if code == "ALARM_RAISED":
            try:
                from kiichigo.protocol import AlarmCode
                alarm = AlarmCode(int(event.value)).name
            except Exception:
                alarm = str(event.value)
            if alarm == "ESTOP":
                if time.time() - self._estop_pressed < 5:
                    return "E-STOP pressed in HORTIS: the motion platform stopped and is in alarm."
                return "E-STOP: the motion platform stopped and is in alarm (emergency stop on the controller)."
            if alarm == "LIMIT_SWITCH":
                return f"Motion alarm: limit switch hit{f' on {joint}' if joint else ''}; the platform stopped."
            if alarm == "HOMING_FAILED":
                return f"Motion alarm: homing failed{f' on {joint}' if joint else ''}."
            return f"Motion alarm: {alarm}."
        if code == "WATCHDOG_STOP":
            return ("The motion controller stopped a move by itself: HORTIS stopped sending setpoints "
                    "(the connection or the server stalled).")
        return None

    def require(self):
        ctl = self.ctl
        if ctl is None:
            raise RuntimeError("not connected to the motion controller")
        return ctl

    # ================================================================== pose
    def pose(self) -> Optional[dict]:
        ctl = self.ctl
        if ctl is None:
            return None
        try:
            st = ctl.status
            names = ctl.joint_names
        except Exception:
            return None
        return {
            "state": st.state.name, "alarm": st.alarm.name, "enabled": bool(st.enabled),
            "position": {n: round(p, 3) for n, p in zip(names, st.position)},
            "velocity": {n: round(v, 3) for n, v in zip(names, st.velocity)},
            "homed": {n: bool(st.homed_mask >> i & 1) for i, n in enumerate(names)},
            "min_switch": {n: bool(st.min_switch_mask >> i & 1) for i, n in enumerate(names)},
            "max_switch": {n: bool(st.max_switch_mask >> i & 1) for i, n in enumerate(names)},
            "queue": st.queue_level,
        }

    def _publish_pose(self) -> None:
        p = self.pose()
        if p is None:
            return
        self.ctx.emit("pose", p)
        interval = self.ctx.settings["log_interval_s"]
        if interval > 0 and p["position"] != self._last_logged_pose and \
                time.time() - self._last_logged_time >= interval:
            self._last_logged_pose, self._last_logged_time = p["position"], time.time()
            self.ctx.record("pose", p)

    def _capture(self, req) -> dict:
        p = self.pose()
        if p is None:
            raise RuntimeError("motion controller not connected")
        return p

    # ================================================================== limits and moves
    def limits(self) -> Dict[str, tuple]:
        s = self.ctx.settings
        return {a: (s[f"{a}_min"], s[f"{a}_max"]) for a in AXES}

    def check_target(self, target: Dict[str, float]) -> None:
        for axis, value in target.items():
            lo, hi = self.limits().get(axis, (-math.inf, math.inf))
            if not lo <= value <= hi:
                raise ValueError(f"{axis} = {value:g} mm is outside the workspace ({lo:g} to {hi:g} mm)")

    def _move(self, target: Dict[str, float], speed: Optional[float] = None) -> None:
        """Minimum-jerk move from the current position to target (a {axis: mm} subset).
        Abortable: self._abort stops it between two setpoints."""
        ctl = self.require()
        self.check_target(target)
        names = ctl.joint_names
        start = list(ctl.status.position)
        goal = list(start)
        for axis, v in target.items():
            if axis not in names:
                raise ValueError(f"unknown axis {axis!r} (controller has {names})")
            goal[names.index(axis)] = float(v)
        frac = max(0.05, min(1.0, speed or self.ctx.settings["speed_fraction"]))
        duration = 0.0
        for j, a, b in zip(ctl.info.joints, start, goal):
            d = abs(b - a)
            if d:
                duration = max(duration, 1.875 * d / (frac * j.max_velocity),
                               math.sqrt(5.774 * d / (frac * j.max_acceleration)))
        if duration == 0.0:
            return
        duration = max(duration, 2 * ctl.info.stream_period_us * 1e-6)

        def trajectory(t: float) -> List[float]:
            if self._abort.is_set() or self.ctx.stopping.is_set():
                raise Abort()
            s = min(max(t / duration, 0.0), 1.0)
            blend = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
            return [a + (b - a) * blend for a, b in zip(start, goal)]

        try:
            ctl.stream(trajectory, duration)
        except Abort:
            try:
                ctl.stop(drain=False)
                ctl.wait_for_state(_state("IDLE"), timeout=10)
            except Exception:
                pass
            raise

    # ================================================================== jobs
    def run_job(self, name: str, fn, *args) -> dict:
        """Run fn(*args) in the background as the one current motion job."""
        with self._job_lock:
            if self.job and self.job["state"] == "running":
                raise RuntimeError(f"busy: {self.job['name']} is running (stop it first)")
            self._abort.clear()
            job = {"id": uuid.uuid4().hex[:8], "name": name, "state": "running", "started": time.time(),
                   "progress": "", "error": None}
            self.job = job

        def run():
            try:
                fn(*args)
                job["state"] = "done"
            except Abort:
                job["state"], job["error"] = "aborted", "aborted"
            except Exception as e:
                job["state"], job["error"] = "failed", f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                self.ctx.log.warning("%s failed: %s", name, job["error"])
            finally:
                job["finished"] = time.time()
                self.ctx.emit("job", job)

        self.ctx.spawn(run, f"job-{name}")
        self.ctx.emit("job", job)
        return job

    def _progress(self, text: str) -> None:
        if self.job:
            self.job["progress"] = text
            self.ctx.emit("job", self.job)

    # ================================================================== routine
    def routine_times(self) -> List[str]:
        return sched.expand_triggers(self.ctx.settings["routine_schedule"])

    def _routine_scheduler(self) -> None:
        now = datetime.now()
        last, self._routine_check = self._routine_check, now
        if not self.ctx.settings["routine_enabled"]:
            return
        try:
            due = sched.due_trigger(self.routine_times(), last, now)
        except ValueError:
            return
        if due is None:
            return
        if self.job and self.job["state"] == "running":
            self.ctx.log.warning("scheduled routine at %s skipped: %s is still running", due.strftime("%H:%M"),
                                 self.job["name"])
            return
        if self.ctl is None:
            self.ctx.log.warning("scheduled routine at %s skipped: controller not connected", due.strftime("%H:%M"))
            self.last_run = {"run_id": None, "trigger": "schedule", "started": time.time(),
                             "state": "skipped", "error": "controller not connected"}
            return
        self.run_job("routine", self._routine, "schedule")

    def _routine(self, trigger: str = "manual") -> None:
        s = self.ctx.settings
        waypoints = s["waypoints"]
        if not waypoints:
            raise RuntimeError("no waypoints defined")
        ctl = self.require()
        run_id = datetime.now().strftime("%Y%m%d-%H%M-") + uuid.uuid4().hex[:4]
        run = {"run_id": run_id, "trigger": trigger, "started": time.time(), "state": "running",
               "waypoints": len(waypoints), "captures": [], "error": None}
        self.last_run = run
        restore: Dict[str, Optional[bool]] = {}
        self.ctx.log.info("routine %s started (%s, %d waypoints)", run_id, trigger, len(waypoints))
        try:
            if ctl.status.state.name == "ALARM":
                raise RuntimeError(f"controller in ALARM ({ctl.status.alarm.name}): clear it first")
            if not ctl.status.enabled:
                self._progress("enabling motors")
                ctl.enable()
            homed_all = all(self.pose()["homed"].values())
            if s["home_before_routine"] or not homed_all:
                self._progress("homing")
                ctl.home()
            states = self.ctx.switch_states()
            for sid in s["imaging_switches"]:
                if sid in states:
                    restore[sid] = states[sid]
                    if states[sid] is not True:
                        self.ctx.set_switch(sid, True)
            if restore and s["lights_settle_s"]:
                self.ctx.sleep(s["lights_settle_s"])
            for i, wp in enumerate(waypoints, 1):
                if self._abort.is_set():
                    raise Abort()
                label = wp.get("name") or f"waypoint {i}"
                self._progress(f"{i}/{len(waypoints)}: moving to {label}")
                self._move({"x": wp["x"], "y": wp["y"], "z": wp["z"]}, wp.get("speed") or None)
                if wp.get("settle_s"):
                    self.ctx.sleep(wp["settle_s"])
                if s["capture_at_waypoints"]:
                    self._progress(f"{i}/{len(waypoints)}: capturing at {label}")
                    pose = self.pose() or {}
                    loc = dict(pose.get("position", {}), waypoint=i, name=wp.get("name", ""))
                    result = self.ctx.capture(trigger="routine", location=loc, run_id=run_id)
                    run["captures"].append({"capture_id": result["capture_id"], "status": result["status"]})
            self._progress("returning to park position")
            self._move({"x": s["park_x"], "y": s["park_y"], "z": s["park_z"]})
            run["state"] = "done"
        except Abort:
            run["state"], run["error"] = "aborted", "aborted"
            raise
        except Exception as e:
            run["state"], run["error"] = "failed", str(e)
            raise
        finally:
            run["finished"] = time.time()
            for sid, prev in restore.items():
                if prev is False:
                    try:
                        self.ctx.set_switch(sid, False)
                    except Exception as e:
                        self.ctx.log.warning("could not switch %s back off: %s", sid, e)
            if s["disable_after_routine"] and self.ctl is not None:
                try:
                    if self.ctl.status.state.name == "IDLE":
                        self.ctl.disable()
                except Exception:
                    pass
            self.ctx.log.info("routine %s %s (%d captures)", run_id, run["state"], len(run["captures"]))
            self.ctx.emit("routine", run)

    # ================================================================== web
    def register_routes(self, routes) -> None:
        def body() -> dict:
            return request.get_json(silent=True) or {}

        def act(fn):
            try:
                out = fn()
                return {"ok": True, **(out or {})}
            except ValueError as e:
                return {"error": str(e)}, 400
            except Exception as e:
                return {"error": str(e) or type(e).__name__}, 409

        @routes.route("/state")
        def state():
            return self.full_state()

        @routes.route("/connect", methods=["POST"])
        def connect():
            self.want_connected = True
            return act(lambda: self._connect())

        @routes.route("/disconnect", methods=["POST"])
        def disconnect():
            self.want_connected = False
            self._abort.set()
            self._disconnect()
            return {"ok": True}

        @routes.route("/enable", methods=["POST"])
        def enable():
            return act(lambda: self.require().enable(bool(body().get("on", True))))

        @routes.route("/home", methods=["POST"])
        def home():
            joints = body().get("joints") or None
            return act(lambda: {"job": self.run_job("home", lambda: self._home(joints))})

        @routes.route("/move", methods=["POST"])
        def move():
            b = body()
            target = {a: float(b[a]) for a in AXES if b.get(a) not in (None, "")}
            if not target:
                return {"error": "give at least one of x, y, z"}, 400
            speed = float(b["speed"]) if b.get("speed") else None
            return act(lambda: (self.check_target(target), {"job": self.run_job("move", self._move, target, speed)})[1])

        @routes.route("/jog", methods=["POST"])
        def jog():
            b = body()
            axis = b.get("axis")
            if axis not in AXES:
                return {"error": "axis must be x, y or z"}, 400

            def do():
                pos = (self.pose() or {}).get("position", {})
                if axis not in pos:
                    raise RuntimeError("not connected")
                target = {axis: pos[axis] + float(b.get("delta", 0))}
                self.check_target(target)
                return {"job": self.run_job("jog", self._move, target, b.get("speed"))}
            return act(do)

        @routes.route("/stop", methods=["POST"])
        def stop():
            self._abort.set()
            return act(lambda: self.require().stop(drain=False) if self._idle_or_moving() else None)

        @routes.route("/estop", methods=["POST"])
        def estop():
            self._abort.set()
            self._estop_pressed = time.time()
            return act(lambda: self.require().estop())

        @routes.route("/clear_alarm", methods=["POST"])
        def clear_alarm():
            return act(lambda: self.require().clear_alarm())

        @routes.route("/set_position", methods=["POST"])
        def set_position():
            b = body()
            pos = {a: float(b[a]) for a in AXES if b.get(a) not in (None, "")}
            return act(lambda: self.require().set_position(pos))

        @routes.route("/routine/run", methods=["POST"])
        def routine_run():
            return act(lambda: {"job": self.run_job("routine", self._routine, "manual")})

        @routes.route("/routine/abort", methods=["POST"])
        def routine_abort():
            self._abort.set()
            return {"ok": True}

    def _idle_or_moving(self) -> bool:
        st = self.require().status.state.name
        return st in ("RUNNING", "HOMING", "STOPPING")

    def _home(self, joints) -> None:
        ctl = self.require()
        if not ctl.status.enabled:
            ctl.enable()
        self._progress("homing " + (", ".join(joints) if joints else "all axes"))
        ctl.home(joints)

    def full_state(self) -> dict:
        times = []
        try:
            times = self.routine_times()
            nxt = sched.next_trigger(times, datetime.now()) if self.ctx.settings["routine_enabled"] else None
        except ValueError:
            nxt = None
        info = None
        if self.ctl is not None:
            info = {"joints": [{"name": j.name, "max_velocity": j.max_velocity,
                                "max_acceleration": j.max_acceleration, "can_home": j.can_home,
                                "soft_limits": j.soft_limits, "min": j.min_position, "max": j.max_position}
                               for j in self.ctl.info.joints],
                    "stream_period_ms": self.ctl.info.stream_period_us / 1000,
                    "protocol_version": self.ctl.info.protocol_version}
        return {"connection": {"state": self.conn_state, "error": self.conn_error,
                               "port": self.ctx.settings["port"], "auto": self.want_connected},
                "pose": self.pose(), "controller": info, "job": self.job, "events": self.events[-10:],
                "limits": self.limits(),
                "kiichigo": {"installed": kiichigo_installed(), "tested": KIICHIGO_TESTED},
                "routine": {"enabled": self.ctx.settings["routine_enabled"], "times": times,
                            "next": nxt.isoformat() if nxt else None, "last_run": self.last_run}}

    def status(self) -> dict:
        p = self.pose()
        warnings = []
        if self.conn_state == "connected" and p:
            state = {"DISABLED": "motors off", "IDLE": "idle", "RUNNING": "moving", "HOMING": "homing",
                     "STOPPING": "stopping", "ALARM": "alarm"}.get(p["state"], p["state"].lower())
            pos = p["position"]
            summary = f"{p['state'].lower()}, " + " ".join(f"{a} {pos.get(a, 0):.0f}" for a in AXES if a in pos)
            if p["state"] == "ALARM":
                warnings.append(f"alarm: {p['alarm']}. Fix the cause, then Clear alarm.")
            elif not all(p["homed"].values()):
                warnings.append("not homed: home before running routines")
        else:
            state = self.conn_state
            summary = self.conn_error or ("not connected" if self.ctx.settings["port"] else "no serial port set")
        if self.job and self.job["state"] == "running":
            summary += f", {self.job['name']}: {self.job['progress']}"
        st = self.full_state()
        version_warning = kiichigo_warning(st["kiichigo"]["installed"])
        if version_warning:
            warnings.append(version_warning)
        st.update({"state": state, "summary": summary, "warnings": warnings})
        return st


def _state(name: str):
    from kiichigo import State
    return State[name]


def _axis_limits(axis: str, hi: float) -> Dict[str, dict]:
    return {
        f"{axis}_min": {"type": "float", "default": 0.0, "min": -10000, "max": 10000, "unit": "mm",
                        "live": True, "group": "Workspace", "label": f"{axis} min"},
        f"{axis}_max": {"type": "float", "default": hi, "min": -10000, "max": 10000, "unit": "mm",
                        "live": True, "group": "Workspace", "label": f"{axis} max"},
    }


SETTINGS: Dict[str, dict] = {
    "port": {"type": "string", "default": "/dev/ttyACM0", "suggest": "serial_ports", "group": "Connection",
             "description": "the controller's USB serial port (or the simulator's /dev/pts/N)"},
    "auto_connect": {"type": "bool", "default": True, "group": "Connection",
                     "description": "connect at start and reconnect after a lost connection"},
    "speed_fraction": {"type": "float", "default": 0.5, "min": 0.05, "max": 1.0, "step": 0.05, "live": True,
                       "group": "Motion", "label": "Speed",
                       "description": "fraction of each axis's max velocity/acceleration (set in the firmware)"},
    "log_interval_s": {"type": "int", "default": 10, "min": 0, "max": 3600, "unit": "s", "live": True,
                       "group": "Motion", "description": "store the pose at most this often while it changes "
                                                         "(0 = never)"},
}
for _axis, _hi in (("x", 1200.0), ("y", 600.0), ("z", 320.0)):
    SETTINGS.update(_axis_limits(_axis, _hi))
SETTINGS.update({
    "waypoints": {
        "type": "list", "live": True, "group": "Routine", "default": [
            {"name": "A1", "x": 350, "y": 100, "z": 0, "settle_s": 1.0, "speed": 0},
            {"name": "A2", "x": 370, "y": 420, "z": 0, "settle_s": 1.0, "speed": 0},
            {"name": "B1", "x": 710, "y": 100, "z": 0, "settle_s": 1.0, "speed": 0},
            {"name": "B2", "x": 720, "y": 430, "z": 0, "settle_s": 1.0, "speed": 0},
            {"name": "C1", "x": 1080, "y": 100, "z": 0, "settle_s": 1.0, "speed": 0},
            {"name": "C2", "x": 1080, "y": 430, "z": 0, "settle_s": 1.0, "speed": 0},
        ],
        "description": "visited in order by the scan routine; a capture event is taken at each",
        "fields": {
            "name": {"type": "string", "default": "", "label": "Name", "max_length": 32},
            "x": {"type": "float", "default": 0, "label": "x", "unit": "mm"},
            "y": {"type": "float", "default": 0, "label": "y", "unit": "mm"},
            "z": {"type": "float", "default": 0, "label": "z", "unit": "mm"},
            "settle_s": {"type": "float", "default": 1.0, "min": 0, "max": 60, "label": "Settle", "unit": "s"},
            "speed": {"type": "float", "default": 0, "min": 0, "max": 1, "label": "Speed",
                      "description": "0 = the default speed"},
        },
    },
    "routine_enabled": {"type": "bool", "default": False, "live": True, "group": "Routine",
                        "label": "Run on schedule"},
    "routine_schedule": {"type": "list", "item": {"type": "string", "allow_empty": False},
                         "default": ["06:00-21:00;60"], "live": True, "group": "Routine",
                         "description": "times ('12:30') or ranges with a step in minutes ('06:00-21:00;60')"},
    "capture_at_waypoints": {"type": "bool", "default": True, "live": True, "group": "Routine"},
    "home_before_routine": {"type": "bool", "default": True, "live": True, "group": "Routine",
                            "description": "home at the start of every routine (recommended: the "
                                           "controller is open loop, homing removes lost steps)"},
    "disable_after_routine": {"type": "bool", "default": True, "live": True, "group": "Routine",
                              "description": "de-energise the motors between routines (cooler, quieter; "
                                             "the axes may then be moved by hand)"},
    "park_x": {"type": "float", "default": 0.0, "live": True, "group": "Routine", "unit": "mm"},
    "park_y": {"type": "float", "default": 0.0, "live": True, "group": "Routine", "unit": "mm"},
    "park_z": {"type": "float", "default": 0.0, "live": True, "group": "Routine", "unit": "mm"},
    "imaging_switches": {"type": "list", "item": {"type": "string", "allow_empty": False}, "default": [],
                         "suggest": "switches", "live": True, "group": "Routine",
                         "description": "switches turned on during a routine (e.g. lights for imaging) "
                                        "and turned back off after it if they were off"},
    "lights_settle_s": {"type": "float", "default": 2.0, "min": 0, "max": 60, "unit": "s", "live": True,
                        "group": "Routine", "description": "wait after switching them on"},
})


def validate_settings(values: dict) -> Dict[str, str]:
    """Checks the spec can't express, run before settings are saved."""
    errors = {}
    try:
        sched.expand_triggers(values["routine_schedule"])
    except ValueError as e:
        errors["routine_schedule"] = str(e)
    for a in AXES:
        if values[f"{a}_min"] >= values[f"{a}_max"]:
            errors[f"{a}_max"] = f"must be above {a} min"
    return errors


PLUGIN = PluginDefinition(
    name="motion",
    title="Motion platform",
    description="The HORTIS gantry (kiichigo controller): manual control and scan routines with data capture.",
    version="1.0",
    category="motion",
    create=MotionPlugin,
    validate=validate_settings,
    panel="panel.js",
    page=True,
    settings=SETTINGS,
    install_script="install.sh",
    requirements=[PythonPackage("kiichigo", pip="kiichigo", description="kiichigo host library",
                                hint=KIICHIGO_HINT),
                  PythonPackage("serial", pip="pyserial", description="serial port access")],
)
