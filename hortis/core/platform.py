"""
The Platform object: builds the core services and wires them together.

    platform = Platform(config_dir, data_dir)
    platform.start()          # switch engine, MQTT, enabled plugins
    ...
    platform.stop()

Every service is an attribute (platform.events, .db, .switches, .capture, .mqtt,
.experiments, .system, .plugins). The web layer (hortis/web) and plugin contexts
(hortis/plugin_api.Context) reach the services through it; nothing in HORTIS is a module-level
global, so tests can build as many platforms as they like.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

from .. import __version__, paths
from .backups import BackupError, BackupService
from .capture import CaptureService
from .database import Database
from .health import HealthMonitor
from .events import EventBus
from .experiments import ExperimentService
from .logbook import LogbookService
from .logbuffer import LogBuffer
from .mqtt import MqttHub
from .plugin_manager import PluginManager
from .switches import SwitchService
from .system import SystemSettings

log = logging.getLogger(__name__)


class Platform:
    def __init__(self, config_dir: Optional[Path] = None, data_dir: Optional[Path] = None,
                 plugin_dirs: Optional[list] = None, use_entry_points: bool = True,
                 log_buffer: Optional[LogBuffer] = None):
        self.version = __version__
        self.config_dir = Path(config_dir or paths.config_dir())
        self.data_dir = Path(data_dir or paths.data_dir())
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_buffer = log_buffer or LogBuffer()

        self.events = EventBus()
        self.system = SystemSettings(self.config_dir, on_change=self._system_changed)
        self.backups = BackupService(self.data_dir / "hortis.db", lambda: self.system.values,
                                     default_dir=self.data_dir / "backups", events=self.events)
        self.db = Database(self.data_dir / "hortis.db", before_migrate=self._backup_before_migrate,
                           on_recreated=self._database_recreated)
        self.health = HealthMonitor(self)
        self.experiments = ExperimentService(self.db, self.events, self.system)
        self.logbook = LogbookService(self.db, self.events, self.data_dir, self.experiments)
        self.mqtt = MqttHub(self.events)
        self.switches = SwitchService(self.config_dir / "switches.json", self.events, self.db,
                                      experiment=self.experiments.active_id,
                                      poll_s=self.system.values["switch_poll_s"])
        self.capture = CaptureService(self.db, self.events, self.data_dir,
                                      experiment=self.experiments.active_id)
        self.capture.register("switches", lambda req: self.switches.states(), owner="core", timeout=5)
        self.plugins = PluginManager(self, self.config_dir, self.data_dir,
                                     search_dirs=plugin_dirs, use_entry_points=use_entry_points)
        self.started = False

    def start(self) -> None:
        log.info("HORTIS %s starting (config: %s, data: %s)", self.version, self.config_dir, self.data_dir)
        self._clear_old_exports()
        self._configure_mqtt()
        self.backups.start()
        self.switches.start()
        self.plugins.discover()
        self.plugins.start_enabled()
        self.health.start()              # after the plugins: the disk advice depends on cloud sync
        self.started = True

    def stop(self) -> None:
        log.info("HORTIS stopping")
        self.plugins.stop_all()
        self.switches.stop()
        self.backups.stop()
        self.health.stop()
        self.mqtt.stop()
        self.started = False

    # ------------------------------------------------------------------ storage safety
    def _backup_before_migrate(self, path, old: int, new: int) -> None:
        try:
            self.backups.backup_now(reason=f"before-v{new}")
        except BackupError as e:
            log.error("no backup before upgrading the database from version %d to %d: %s", old, new, e)

    def _database_recreated(self, when: str) -> None:
        import threading
        threading.Thread(target=self.health.check, name="health-now", daemon=True).start()

    def _clear_old_exports(self) -> None:
        """Older versions kept the last 'Download database' copy in data/exports: remove it."""
        exports = self.data_dir / "exports"
        if exports.is_dir():
            for f in exports.glob("hortis-*.db"):
                f.unlink(missing_ok=True)
            try:
                exports.rmdir()
            except OSError:
                pass

    def _configure_mqtt(self) -> None:
        v, s = self.system.values, self.system.secrets
        self.mqtt.configure(v["mqtt_host"], v["mqtt_port"], v["mqtt_username"], s["mqtt_password"],
                            tls=v["mqtt_tls"])

    def _system_changed(self, changed: List[str]) -> None:
        if any(c.startswith(("mqtt_", "secrets.mqtt")) for c in changed):
            self._configure_mqtt()
        if "switch_poll_s" in changed:
            self.switches.poll_s = self.system.values["switch_poll_s"]
        if "site_name" in changed:
            self.events.emit("system", {"site_name": self.system.values["site_name"]})
