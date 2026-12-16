"""
System settings and helpers for the computer HORTIS runs on (usually a Raspberry Pi).

System settings (Settings → System) are declared with the same spec format as plugin settings,
so the page draws them the same way. They live in ``config/system.json``; the MQTT password in
``config/system_secrets.json`` (mode 600).

Helpers: serial port list (for settings with ``"suggest": "serial_ports"``), Wi-Fi scan and
join through NetworkManager (``nmcli``), reboot. Commands that need root use ``sudo -n`` (never
prompts): see docs/getting-started/install.md → Passwordless sudo.
"""

from __future__ import annotations

import logging
import platform
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import settings as spec_mod
from .store import read_json, write_json

log = logging.getLogger(__name__)

SYSTEM_SPEC: Dict[str, dict] = {
    "site_name": {"type": "string", "default": "HORTIS", "max_length": 40, "group": "General",
                  "description": "shown in the page title, useful with several platforms"},
    "active_experiment": {"type": "string", "default": "", "group": "General", "hidden": True,
                          "description": "set from the Data page"},
    "mqtt_host": {"type": "string", "default": "", "group": "MQTT broker", "label": "Broker address",
                  "placeholder": "192.168.1.20 (empty = MQTT off)",
                  "description": "the broker the sensor nodes publish to"},
    "mqtt_port": {"type": "int", "default": 1883, "min": 1, "max": 65535, "group": "MQTT broker", "label": "Port"},
    "mqtt_username": {"type": "string", "default": "", "group": "MQTT broker", "label": "Username"},
    "mqtt_tls": {"type": "bool", "default": False, "group": "MQTT broker", "label": "Use TLS"},
    "switch_poll_s": {"type": "int", "default": 15, "min": 2, "max": 600, "unit": "s",
                      "group": "Switches", "label": "Read switch states every",
                      "description": "how often the real state of each switch is checked"},
    "disk_warn_gb": {"type": "float", "default": 10.0, "min": 0.5, "max": 10000, "unit": "GB",
                     "group": "Storage", "label": "Warn below",
                     "description": "show a warning on every page when the data drive has less free space "
                                    "than this. Recording never stops because of it."},
    "disk_critical_gb": {"type": "float", "default": 2.0, "min": 0.1, "max": 10000, "unit": "GB",
                         "group": "Storage", "label": "Critical below",
                         "description": "the warning turns red: free space now, or recording will fail when "
                                        "the drive is full"},
    "backup_enabled": {"type": "bool", "default": True, "group": "Database backups",
                       "label": "Back up the database every day"},
    "backup_time": {"type": "string", "default": "03:15", "group": "Database backups", "label": "At",
                    "pattern": r"([01]\d|2[0-3]):[0-5]\d", "pattern_hint": "a time like 03:15"},
    "backup_keep": {"type": "int", "default": 7, "min": 1, "max": 365, "group": "Database backups",
                    "label": "Keep", "unit": "daily backups",
                    "description": "older daily backups are deleted; manual ones stay until you delete them"},
    "backup_dir": {"type": "string", "default": "", "group": "Database backups", "label": "Folder",
                   "placeholder": "empty: <data folder>/backups",
                   "description": "another drive (e.g. /media/pi/backup) also protects against a dead "
                                  "data drive"},
}
SYSTEM_SECRETS: Dict[str, dict] = {
    "mqtt_password": {"type": "string", "default": "", "group": "MQTT broker", "label": "Password"},
}


class SystemSettings:
    def __init__(self, config_dir: Path, on_change: Optional[Callable[[List[str]], None]] = None):
        self._path = Path(config_dir) / "system.json"
        self._secrets_path = Path(config_dir) / "system_secrets.json"
        self._lock = threading.Lock()
        self.values, warnings = spec_mod.load_stored(SYSTEM_SPEC, read_json(self._path, {}))
        self.secrets, _ = spec_mod.load_stored(SYSTEM_SECRETS, read_json(self._secrets_path, {}))
        for w in warnings:
            log.warning("system settings: %s", w)
        self.on_change = on_change

    def update(self, values: Optional[dict] = None, secrets: Optional[dict] = None) -> List[str]:
        with self._lock:
            new, errors = spec_mod.validate(SYSTEM_SPEC, values or {}, partial=True, base=self.values)
            given = {k: v for k, v in (secrets or {}).items() if v not in (None, "")}
            new_s, s_err = spec_mod.validate(SYSTEM_SECRETS, given, partial=True, base=self.secrets)
            errors.update({f"secrets.{k}": v for k, v in s_err.items()})
            if errors:
                raise spec_mod.SettingsError(errors)
            changed = [k for k in SYSTEM_SPEC if new[k] != self.values.get(k)]
            changed += [f"secrets.{k}" for k in SYSTEM_SECRETS if new_s[k] != self.secrets.get(k)]
            self.values, self.secrets = new, new_s
            write_json(self._path, new)
            if any(c.startswith("secrets.") for c in changed):
                write_json(self._secrets_path, new_s, private=True)
        if changed and self.on_change:
            self.on_change(changed)
        return changed

    def public(self) -> dict:
        return {"settings": dict(self.values),
                "settings_spec": {k: v for k, v in SYSTEM_SPEC.items() if not v.get("hidden")},
                "settings_order": [k for k, v in SYSTEM_SPEC.items() if not v.get("hidden")],
                "secrets_spec": SYSTEM_SECRETS,
                "secrets_set": {k: bool(v) for k, v in self.secrets.items()}}


# =========================================================================== helpers
def serial_ports() -> List[dict]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return [{"device": p.device, "description": p.description or "", "serial": p.serial_number or ""}
            for p in sorted(list_ports.comports(), key=lambda p: p.device)]


def _run(cmd: List[str], timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def has_nmcli() -> bool:
    return shutil.which("nmcli") is not None


def wifi_scan() -> List[dict]:
    if not has_nmcli():
        return []
    _run(["sudo", "-n", "nmcli", "dev", "wifi", "rescan"])
    time.sleep(2)
    res = _run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi"])
    best: Dict[str, dict] = {}
    for line in res.stdout.splitlines():
        parts = line.replace("\\:", "\0").split(":")
        if len(parts) < 4:
            continue
        in_use, ssid, signal, security = (p.replace("\0", ":") for p in parts[:4])
        if not ssid:
            continue
        net = {"ssid": ssid, "signal": int(signal or 0), "secure": bool(security.strip()),
               "active": in_use.strip() == "*"}
        if ssid not in best or net["signal"] > best[ssid]["signal"] or net["active"]:
            best[ssid] = net
    return sorted(best.values(), key=lambda n: (-n["active"], -n["signal"]))


def wifi_current() -> Optional[str]:
    if not has_nmcli():
        return None
    res = _run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"])
    for line in res.stdout.splitlines():
        active, _, ssid = line.partition(":")
        if active == "yes":
            return ssid
    return None


def wifi_connect(ssid: str, password: str = "") -> str:
    if not has_nmcli():
        raise RuntimeError("nmcli (NetworkManager) is not available on this computer")
    cmd = ["sudo", "-n", "nmcli", "dev", "wifi", "connect", ssid]
    if password:
        cmd += ["password", password]
    res = _run(cmd, timeout=60)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip() or "nmcli failed")
    return res.stdout.strip()


def reboot() -> None:
    res = _run(["sudo", "-n", "systemctl", "reboot"])
    if res.returncode != 0:
        raise RuntimeError((res.stderr or "reboot refused").strip() +
                           " (passwordless sudo needed: see the docs, Install → Passwordless sudo)")


def host_info(data_dir: Optional[Path] = None) -> dict:
    info = {"hostname": platform.node(), "python": platform.python_version(),
            "platform": platform.platform(terse=True)}
    try:
        info["uptime_s"] = float(Path("/proc/uptime").read_text().split()[0])
    except OSError:
        pass
    try:
        info["cpu_temp_c"] = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        pass
    try:
        usage = shutil.disk_usage(data_dir if data_dir and Path(data_dir).exists() else "/")
        info["disk_free_gb"] = round(usage.free / 1e9, 1)
    except OSError:
        pass
    return info
