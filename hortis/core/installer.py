"""
Plugin install scripts, run from the Settings page (Install / update, Uninstall buttons).

A plugin declares a bash script in its folder (``install_script="install.sh"``) and the buttons
that run it (``install_actions``: ``{label: [script arguments]}``). Pressing a button runs the
script in the background; the page shows its output live and re-checks the plugin's
requirements when it ends.

Who runs the script
    Most plugin dependencies are Python packages in HORTIS's virtual environment, so by default
    scripts run as the **server's own user**: no sudo needed, and the venv never gets files owned
    by root. A plugin that installs system packages (apt) sets ``install_needs_root=True``; its
    script then runs with ``sudo -n`` (never prompts: passwordless sudo is needed, or the page
    shows the command to run by hand), and the helpers in scripts/plugin_lib.sh drop back to the
    server's user for pip.

What the script gets
    Environment: HORTIS_DIR (the repository), HORTIS_VENV (the virtual environment),
    HORTIS_USER (the server's user), DEBIAN_FRONTEND=noninteractive. Through sudo the variables
    are not passed (sudoers usually strips them); plugin_lib.sh works them out again.

Rules (same as campi's)
    - only a script inside the plugin's own folder runs, only with the arguments of its buttons;
    - one install at a time, stopped after INSTALL_TIMEOUT;
    - the last 3000 lines of output are kept until the next run of that plugin;
    - HORTIS_WEB_INSTALL=0 in the service's environment turns this off (the page then shows the
      commands to run yourself).
"""

from __future__ import annotations

import collections
import getpass
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

log = logging.getLogger(__name__)

INSTALL_TIMEOUT = 30 * 60
WEB_INSTALL_ENV = "HORTIS_WEB_INSTALL"
DEFAULT_ACTIONS = {"Install / update": [], "Uninstall": ["--uninstall"]}
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
CAPABILITY_CACHE_S = 30


@dataclass
class InstallJob:
    plugin: str
    action: str
    command: List[str]
    state: str = "running"                 # running | succeeded | failed
    exit_code: Optional[int] = None
    started: float = field(default_factory=time.time)
    finished: Optional[float] = None
    lines: collections.deque = field(default_factory=lambda: collections.deque(maxlen=3000))

    def as_dict(self, after: int = 0) -> dict:
        lines = list(self.lines)
        return {"plugin": self.plugin, "action": self.action, "state": self.state,
                "exit_code": self.exit_code, "started": self.started, "finished": self.finished,
                "command": " ".join(self.command), "line_count": len(lines), "log": lines[after:]}


def current_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return str(os.getuid())


def passwordless_sudo() -> bool:
    if not shutil.which("sudo"):
        return False
    try:
        return subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


def under_systemd() -> bool:
    """True when systemd started this process (it sets INVOCATION_ID): a restart is then
    just an exit, and systemd brings the server back."""
    return bool(os.environ.get("INVOCATION_ID"))


class Installer:
    def __init__(self, repo_dir: Path, on_finish: Optional[Callable[[InstallJob], None]] = None):
        self.repo_dir = Path(repo_dir)
        self.on_finish = on_finish
        self._lock = threading.Lock()
        self.current: Optional[InstallJob] = None
        self.last: dict = {}                       # plugin -> last InstallJob
        self._cap_cache = (None, 0.0)

    # ------------------------------------------------------------------ capability
    def capability(self, needs_root: bool, fresh: bool = False) -> dict:
        """Can the page run a script now? {"allowed", "reason", "how"}."""
        if os.environ.get(WEB_INSTALL_ENV, "1").strip().lower() in ("0", "false", "no", "off"):
            return {"allowed": False, "reason": f"turned off on this server ({WEB_INSTALL_ENV}=0)",
                    "how": "none", "user": current_user()}
        if not needs_root:
            return {"allowed": True, "reason": f"runs as the server's user ({current_user()})",
                    "how": "user", "user": current_user()}
        if os.geteuid() == 0:
            return {"allowed": True, "reason": "the server runs as root", "how": "root", "user": "root"}
        cached, when = self._cap_cache
        if cached is None or fresh or time.monotonic() - when > CAPABILITY_CACHE_S:
            cached = passwordless_sudo()
            self._cap_cache = (cached, time.monotonic())
        if cached:
            return {"allowed": True, "reason": f"via sudo (user {current_user()})", "how": "sudo",
                    "user": current_user()}
        return {"allowed": False, "how": "none", "user": current_user(),
                "reason": f"this script needs root, and the server's user ({current_user()}) can't use "
                          "sudo without a password. Run the command on the Pi, or allow passwordless "
                          "sudo (docs: Install → Passwordless sudo)"}

    def command_for_humans(self, script: Path, needs_root: bool, args: List[str]) -> str:
        try:
            shown = script.resolve().relative_to(self.repo_dir.resolve())
        except ValueError:
            shown = script
        extra = (" " + " ".join(args)) if args else ""
        return f"{'sudo ' if needs_root else ''}bash {shown}{extra}"

    # ------------------------------------------------------------------ running
    def busy(self) -> Optional[InstallJob]:
        job = self.current
        return job if job is not None and job.state == "running" else None

    def start(self, plugin: str, action: str, script: Path, args: List[str], needs_root: bool) -> InstallJob:
        cap = self.capability(needs_root, fresh=True)
        if not cap["allowed"]:
            raise PermissionError(f"can't run the install script from the web page: {cap['reason']}. "
                                  f"Command: {self.command_for_humans(script, needs_root, args)}")
        with self._lock:
            running = self.busy()
            if running is not None:
                raise RuntimeError(f"another install is running ({running.plugin}: {running.action})")
            base = ["/bin/bash", str(script), *args]
            command = (["sudo", "-n"] + base) if cap["how"] == "sudo" else base
            job = InstallJob(plugin, action, command)
            self.current = self.last[plugin] = job
        threading.Thread(target=self._run, args=(job,), daemon=True, name=f"install-{plugin}").start()
        return job

    def _run(self, job: InstallJob) -> None:
        log.info("plugin %s: %s (%s)", job.plugin, job.action, " ".join(job.command))
        env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "HORTIS_DIR": str(self.repo_dir),
               "HORTIS_VENV": sys.prefix, "HORTIS_USER": current_user(), "PYTHONUNBUFFERED": "1",
               "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_PROGRESS_BAR": "off", "GIT_TERMINAL_PROMPT": "0"}
        try:
            proc = subprocess.Popen(job.command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, env=env, cwd=str(self.repo_dir))
        except Exception as e:
            job.lines.append(f"could not run it: {e}")
            job.state, job.finished = "failed", time.time()
            self._finished(job)
            return
        timer = threading.Timer(INSTALL_TIMEOUT, proc.kill)
        timer.start()
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = ANSI_RE.sub("", raw.decode(errors="replace").rstrip("\n")).split("\r")[-1]
                job.lines.append(line)
            job.exit_code = proc.wait()
        finally:
            timer.cancel()
        if job.exit_code == -9:
            job.lines.append(f"stopped: took longer than {INSTALL_TIMEOUT // 60} minutes")
        job.state = "succeeded" if job.exit_code == 0 else "failed"
        job.finished = time.time()
        log.log(logging.INFO if job.exit_code == 0 else logging.WARNING,
                "plugin %s: %s %s (exit code %s)", job.plugin, job.action, job.state, job.exit_code)
        self._finished(job)

    def _finished(self, job: InstallJob) -> None:
        if self.on_finish:
            try:
                self.on_finish(job)
            except Exception:
                log.exception("install finish handler failed")
