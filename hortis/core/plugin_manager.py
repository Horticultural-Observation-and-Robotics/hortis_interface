"""
Plugin manager: finds plugins, stores their settings, starts and stops them.

Where plugins come from (first one with a given name wins)
    hortis/plugins/<name>/        built in
    custom_plugins/<name>/        your own (git-ignored), or custom_plugins/<name>.py
    pip packages                  an entry point in the group "hortis.plugins"

Each must define ``PLUGIN = PluginDefinition(...)`` (see hortis/plugin_api.py).

Life of a plugin
    found     imported and listed in Settings → Plugins, with its requirements. A plugin that
              fails to import is listed with the error; nothing else is affected.
    enabled   an instance is created with a fresh Context, its routes are mounted at
              /plugins/<name>/, start() is called. Enabled plugins start again after a reboot.
    disabled  stop() is called, then everything it registered through ctx (threads, switches,
              capture providers, MQTT subscriptions) is removed. Its settings are kept.

Settings changes: only "live" settings changed → settings_changed(names); otherwise the plugin
is restarted (stop, new instance, start). Invalid values are rejected and nothing changes.

Files (in the config folder)
    plugins.json                    which plugins are enabled, display order
    plugins/<name>/settings.json    settings
    plugins/<name>/secrets.json     secrets (mode 600; never sent to the browser)
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import paths
from ..plugin_api import API_VERSION, Context, PluginDefinition, Routes
from . import settings as spec_mod
from .installer import DEFAULT_ACTIONS, Installer, InstallJob
from .store import read_json, write_json

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
STATUS_PERIOD_S = 2.0


class PluginError(RuntimeError):
    def __init__(self, message: str, code: int = 400, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


@dataclass
class PluginRecord:
    name: str
    source: str
    path: Optional[Path]
    definition: Optional[PluginDefinition] = None
    load_error: Optional[str] = None
    instance: Any = None
    ctx: Optional[Context] = None
    routes: Optional[Routes] = None
    state: str = "disabled"            # disabled | starting | running | stopping | error
    error: Optional[str] = None
    started_at: Optional[float] = None
    settings_warnings: List[str] = field(default_factory=list)
    last_status: Optional[dict] = None
    restart_needed: bool = False       # an install changed code this process has already loaded


class PluginManager:
    def __init__(self, platform, config_dir: Path, data_dir: Path,
                 search_dirs: Optional[List[tuple]] = None, use_entry_points: bool = True):
        self._platform = platform
        self._config_dir = Path(config_dir)
        self._data_dir = Path(data_dir)
        self._search = search_dirs if search_dirs is not None else [
            ("built-in", paths.BUILTIN_PLUGINS_DIR, "hortis.plugins"),
            ("custom", paths.CUSTOM_PLUGINS_DIR, None),
        ]
        self._use_entry_points = use_entry_points
        self._lock = threading.RLock()
        self.records: Dict[str, PluginRecord] = {}
        self._state_path = self._config_dir / "plugins.json"
        self._state = read_json(self._state_path, {}) or {}
        self._state.setdefault("enabled", [])
        self._state.setdefault("order", [])
        self._state.setdefault("seen", [])
        self._settings: Dict[str, dict] = {}
        self._secrets: Dict[str, dict] = {}
        self._stop = threading.Event()
        self._status_thread: Optional[threading.Thread] = None
        self.installer = Installer(paths.REPO_DIR, on_finish=self._install_finished)

    # ================================================================== discovery
    def discover(self) -> List[str]:
        """Find plugins not seen yet (and retry ones that failed to load). Returns new names."""
        new = []
        for source, folder, package in self._search:
            folder = Path(folder)
            if not folder.is_dir():
                continue
            for entry in sorted(folder.iterdir()):
                name = entry.stem if entry.suffix == ".py" else entry.name
                if name.startswith(("_", ".")) or not (
                        (entry.is_dir() and (entry / "__init__.py").exists()) or entry.suffix == ".py"):
                    continue
                if self._known(name):
                    continue
                rec = self._load_from_path(name, entry, source, package)
                new.append(rec.name)
        if self._use_entry_points:
            new += self._discover_entry_points()
        with self._lock:
            for name in new:
                rec = self.records[name]
                if rec.definition and name not in self._state["seen"]:
                    self._state["seen"].append(name)
                    if rec.definition.default_enabled and name not in self._state["enabled"]:
                        self._state["enabled"].append(name)
                if name not in self._state["order"]:
                    self._state["order"].append(name)
            self._save_state()
        return new

    def _known(self, name: str) -> bool:
        rec = self.records.get(name)
        return rec is not None and rec.load_error is None

    def _load_from_path(self, name: str, path: Path, source: str, package: Optional[str]) -> PluginRecord:
        rec = PluginRecord(name=name, source=source, path=path if path.is_dir() else path.parent)
        try:
            if package:
                module = importlib.import_module(f"{package}.{name}")
            else:
                mod_name = f"hortis_custom_plugins.{name}"
                file = path / "__init__.py" if path.is_dir() else path
                spec = importlib.util.spec_from_file_location(
                    mod_name, file, submodule_search_locations=[str(path)] if path.is_dir() else None)
                module = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = module
                spec.loader.exec_module(module)
            self._accept(rec, getattr(module, "PLUGIN", None), expected_name=name)
        except Exception as e:
            rec.load_error = f"{type(e).__name__}: {e}"
            log.error("plugin %s (%s) failed to load: %s", name, source, rec.load_error)
        self.records[rec.name] = rec
        return rec

    def _discover_entry_points(self) -> List[str]:
        new = []
        try:
            from importlib.metadata import entry_points
            eps = entry_points(group="hortis.plugins")
        except Exception:
            return new
        for ep in eps:
            if self._known(ep.name):
                continue
            dist = getattr(ep, "dist", None)
            rec = PluginRecord(name=ep.name, source=f"pip: {dist.name if dist else ep.value}", path=None)
            try:
                definition = ep.load()
                module = sys.modules.get(definition.create.__module__)
                if module is not None and getattr(module, "__file__", None):
                    rec.path = Path(module.__file__).parent
                self._accept(rec, definition, expected_name=ep.name)
            except Exception as e:
                rec.load_error = f"{type(e).__name__}: {e}"
            self.records[rec.name] = rec
            new.append(rec.name)
        return new

    def _accept(self, rec: PluginRecord, definition, expected_name: str) -> None:
        if not isinstance(definition, PluginDefinition):
            raise TypeError("the module has no PLUGIN = PluginDefinition(...)")
        if not NAME_RE.match(definition.name):
            raise ValueError(f"invalid plugin name {definition.name!r}: lowercase letters, digits and _")
        if definition.name != expected_name:
            raise ValueError(f"PLUGIN.name is {definition.name!r} but the folder is {expected_name!r}")
        if definition.api_version > API_VERSION:
            raise ValueError(f"needs plugin API {definition.api_version}, this HORTIS has {API_VERSION}: "
                             "update HORTIS")
        spec_mod.check_spec(definition.settings, f"{definition.name}.settings")
        spec_mod.check_spec(definition.secrets, f"{definition.name}.secrets")
        rec.definition = definition
        rec.load_error = None
        stored = read_json(self._plugin_dir(definition.name) / "settings.json", {})
        if definition.migrate_settings is not None and stored:
            try:
                stored = definition.migrate_settings(dict(stored)) or stored
            except Exception:
                log.exception("plugin %s: migrating its stored settings failed; using them as they are",
                              definition.name)
        self._settings[definition.name], rec.settings_warnings = spec_mod.load_stored(definition.settings, stored)
        stored_secrets = read_json(self._plugin_dir(definition.name) / "secrets.json", {})
        self._secrets[definition.name], _ = spec_mod.load_stored(definition.secrets, stored_secrets)
        for w in rec.settings_warnings:
            log.warning("plugin %s: %s", definition.name, w)

    # ================================================================== files
    def _plugin_dir(self, name: str) -> Path:
        return self._config_dir / "plugins" / name

    def _save_state(self) -> None:
        write_json(self._state_path, self._state)

    def settings_of(self, name: str) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._settings.get(name, {})))

    def secrets_of(self, name: str) -> Dict[str, Any]:
        with self._lock:
            return dict(self._secrets.get(name, {}))

    # ================================================================== lifecycle
    def start_enabled(self) -> None:
        for name in self.ordered_names():
            if name in self._state["enabled"]:
                try:
                    self._start(name)
                except PluginError as e:
                    log.error("plugin %s not started: %s", name, e)
        self._stop.clear()
        self._status_thread = threading.Thread(target=self._status_loop, name="plugin-status", daemon=True)
        self._status_thread.start()

    def stop_all(self) -> None:
        self._stop.set()
        for name in reversed(self.ordered_names()):
            rec = self.records.get(name)
            if rec and rec.instance is not None:
                self._stop_instance(rec)

    def enable(self, name: str) -> dict:
        rec = self._record(name)
        problems = self.requirement_problems(name)
        if problems:
            raise PluginError(f"{rec.definition.title or name} can't be enabled: " + "; ".join(problems),
                              409, requirements=self.requirements(name))
        with self._lock:
            if name not in self._state["enabled"]:
                self._state["enabled"].append(name)
                self._save_state()
        self._start(name)
        return self.info(name)

    def disable(self, name: str) -> dict:
        rec = self._record(name)
        with self._lock:
            if name in self._state["enabled"]:
                self._state["enabled"].remove(name)
                self._save_state()
        if rec.instance is not None:
            self._stop_instance(rec)
        rec.state, rec.error = "disabled", None
        self._announce(rec)
        return self.info(name)

    def restart(self, name: str) -> dict:
        rec = self._record(name)
        if rec.instance is not None:
            self._stop_instance(rec)
        self._start(name)
        return self.info(name)

    def _start(self, name: str) -> None:
        rec = self._record(name)
        with self._lock:
            if rec.instance is not None:
                return
            d = rec.definition
            rec.state, rec.error = "starting", None
            ctx = Context(self._platform, d, self._plugin_dir(name), self._data_dir / name)
            try:
                instance = d.create(ctx)
                routes = Routes()
                instance.register_routes(routes)
                rec.ctx, rec.instance, rec.routes = ctx, instance, routes
                instance.start()
                rec.state, rec.started_at = "running", time.time()
                log.info("plugin %s started", name)
            except Exception as e:
                rec.error = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                log.exception("plugin %s failed to start", name)
                if rec.instance is not None:
                    self._stop_instance(rec, keep_error=True)
                else:
                    ctx._shutdown()
                rec.state = "error"
        self._announce(rec)

    def _stop_instance(self, rec: PluginRecord, keep_error: bool = False) -> None:
        with self._lock:
            instance, ctx = rec.instance, rec.ctx
            rec.state = "stopping"
            try:
                if ctx is not None:
                    ctx.stopping.set()
                if instance is not None:
                    instance.stop()
            except Exception:
                log.exception("plugin %s: stop() failed", rec.name)
            stuck = ctx._shutdown() if ctx is not None else []
            if stuck:
                log.warning("plugin %s: threads still running after stop: %s", rec.name, ", ".join(stuck))
            self._platform.events.forget(f"plugin.{rec.name}.")
            rec.instance = rec.ctx = rec.routes = None
            rec.started_at = None
            rec.last_status = None
            rec.state = "error" if keep_error else "disabled"
            log.info("plugin %s stopped", rec.name)

    def _record(self, name: str) -> PluginRecord:
        rec = self.records.get(name)
        if rec is None:
            raise PluginError(f"no plugin called {name!r}", 404)
        if rec.definition is None:
            raise PluginError(f"plugin {name} failed to load: {rec.load_error}", 409)
        return rec

    # ================================================================== settings
    def update(self, name: str, settings: Optional[dict] = None, secrets: Optional[dict] = None) -> dict:
        """Validate and store new settings/secrets (any subset). Applies them to a running
        plugin: live settings in place, anything else by restarting it."""
        rec = self._record(name)
        d = rec.definition
        with self._lock:
            old = self._settings[name]
            new, errors = spec_mod.validate(d.settings, settings or {}, partial=True, base=old)
            # Secrets: an empty value means "keep the stored one" (the form never shows them).
            given = {k: v for k, v in (secrets or {}).items() if v not in (None, "")}
            cleared = [k for k, v in (secrets or {}).items() if v is None]
            new_secrets, s_errors = spec_mod.validate(d.secrets, given, partial=True, base=self._secrets[name])
            for k in cleared:
                if k in d.secrets:
                    new_secrets[k] = ""
            errors.update({f"secrets.{k}": v for k, v in s_errors.items()})
            if not errors and d.validate is not None:
                try:
                    errors.update(d.validate(new) or {})
                except Exception as e:
                    errors["_"] = f"validation failed: {e}"
            if errors:
                raise PluginError("invalid settings: " + "; ".join(f"{k}: {v}" for k, v in errors.items()),
                                  400, errors=errors)
            changed = [k for k in d.settings if new.get(k) != old.get(k)]
            secrets_changed = new_secrets != self._secrets[name]
            self._settings[name] = new
            self._secrets[name] = new_secrets
            write_json(self._plugin_dir(name) / "settings.json", new)
            if secrets_changed:
                write_json(self._plugin_dir(name) / "secrets.json", new_secrets, private=True)
            rec.settings_warnings = []
        if changed:
            self._platform.events.emit(f"plugin.{name}.settings", self.settings_of(name), remember=False)
        if rec.instance is not None and (changed or secrets_changed):
            live = all(d.settings[k].get("live") for k in changed) and not secrets_changed
            if live:
                try:
                    rec.instance.settings_changed(changed)
                except Exception:
                    log.exception("plugin %s: settings_changed failed; restarting it", name)
                    self.restart(name)
            else:
                log.info("plugin %s: settings changed (%s), restarting", name, ", ".join(changed) or "secrets")
                self.restart(name)
        self._announce(rec)
        return self.info(name)

    # ================================================================== requirements
    def requirements(self, name: str) -> List[dict]:
        rec = self._record(name)
        out = []
        for r in rec.definition.requirements:
            try:
                c = r.check(self.settings_of(name))
            except Exception as e:
                from ..plugin_api import Check
                c = Check(False, f"check failed: {e}", "", r.required)
            out.append({"name": r.name, "description": r.description, "ok": c.ok, "detail": c.detail,
                        "hint": c.hint, "required": c.required})
        return out

    def requirement_problems(self, name: str) -> List[str]:
        rec = self._record(name)
        has_script = self.install_script(rec) is not None
        return [f"{r['name']} is missing (" + ("press Install / update" if has_script else r["hint"]) + ")"
                for r in self.requirements(name) if r["required"] and not r["ok"]]

    # ================================================================== install scripts
    def install_script(self, rec: PluginRecord) -> Optional[Path]:
        d = rec.definition
        if d is None or not d.install_script or rec.path is None:
            return None
        script = (rec.path / d.install_script).resolve()
        try:
            script.relative_to(rec.path.resolve())        # only scripts inside the plugin's folder
        except ValueError:
            return None
        return script if script.is_file() else None

    def install_actions(self, rec: PluginRecord) -> Dict[str, List[str]]:
        if self.install_script(rec) is None:
            return {}
        return dict(rec.definition.install_actions or DEFAULT_ACTIONS)

    def install_info(self, rec: PluginRecord) -> dict:
        script = self.install_script(rec)
        if script is None:
            return {"available": False}
        needs_root = rec.definition.install_needs_root
        actions = self.install_actions(rec)
        job = self.installer.last.get(rec.name)
        return {
            "available": True,
            "actions": [{"label": label, "uninstall": "--uninstall" in args,
                         "command": self.installer.command_for_humans(script, needs_root, args)}
                        for label, args in actions.items()],
            "needs_root": needs_root,
            "capability": self.installer.capability(needs_root),
            "job": job.as_dict() if job else None,
            "busy": self.installer.busy().plugin if self.installer.busy() else None,
            "restart_needed": rec.restart_needed,
            "restart_possible": _under_systemd(),
        }

    def install(self, name: str, action: str) -> InstallJob:
        rec = self._record(name)
        script = self.install_script(rec)
        if script is None:
            raise PluginError(f"{name} has no install script", 404)
        actions = self.install_actions(rec)
        if action not in actions:
            raise PluginError(f"unknown action {action!r} (available: {', '.join(actions)})", 400)
        if "--uninstall" in actions[action] and self.enabled(name):
            raise PluginError(f"disable {rec.definition.title or name} before uninstalling what it needs", 409)
        try:
            job = self.installer.start(name, action, script, actions[action], rec.definition.install_needs_root)
        except PermissionError as e:
            raise PluginError(str(e), 409) from None
        except RuntimeError as e:
            raise PluginError(str(e), 409) from None
        self._platform.events.emit(f"plugin.{name}.install", job.as_dict(), remember=False)
        return job

    def _install_finished(self, job: InstallJob) -> None:
        rec = self.records.get(job.plugin)
        if rec is not None and rec.definition is not None and job.state == "succeeded":
            # Python doesn't reload modules: if the plugin's packages were already imported,
            # the new version is only used after a restart of HORTIS.
            mods = [getattr(r, "name", "") for r in rec.definition.requirements if hasattr(r, "pip")]
            if any(m.split(".")[0] in sys.modules for m in mods) and "--uninstall" not in job.command:
                rec.restart_needed = True
        self._platform.events.emit(f"plugin.{job.plugin}.install", job.as_dict(), remember=False)
        if rec is not None:
            self._announce(rec)

    # ================================================================== views
    def ordered_names(self) -> List[str]:
        order = [n for n in self._state["order"] if n in self.records]
        return order + sorted(n for n in self.records if n not in order)

    def move(self, name: str, position: int) -> List[str]:
        self._record(name)
        with self._lock:
            order = self.ordered_names()
            order.remove(name)
            order.insert(max(0, min(int(position), len(order))), name)
            self._state["order"] = order
            self._save_state()
        return order

    def enabled(self, name: str) -> bool:
        return name in self._state["enabled"]

    def running(self) -> List[PluginRecord]:
        return [self.records[n] for n in self.ordered_names()
                if self.records[n].instance is not None]

    def summary(self, rec: PluginRecord) -> dict:
        d = rec.definition
        return {
            "name": rec.name,
            "title": (d.title if d else "") or rec.name,
            "description": d.description if d else "",
            "version": d.version if d else "",
            "category": d.category if d else "other",
            "source": rec.source,
            "enabled": self.enabled(rec.name),
            "state": rec.state if rec.definition else "failed",
            "error": rec.error,
            "load_error": rec.load_error,
            "has_panel": bool(d and d.panel),
            "has_page": bool(d and d.page),
            "started_at": rec.started_at,
            "summary": (rec.last_status or {}).get("summary") if rec.instance else None,
        }

    def list(self) -> List[dict]:
        return [self.summary(self.records[n]) for n in self.ordered_names()]

    def info(self, name: str) -> dict:
        rec = self.records.get(name)
        if rec is None:
            raise PluginError(f"no plugin called {name!r}", 404)
        out = self.summary(rec)
        if rec.definition is None:
            return out
        d = rec.definition
        out.update({
            "docs": d.docs,
            "settings": self.settings_of(name),
            "settings_spec": spec_mod.public_spec(d.settings),
            "settings_order": d.settings_order or list(d.settings),
            "secrets_spec": spec_mod.public_spec(d.secrets),
            "secrets_set": {k: bool(v) for k, v in self._secrets.get(name, {}).items()},
            "settings_warnings": rec.settings_warnings,
            "requirements": self.requirements(name),
            "install": self.install_info(rec),
            "status": self.status_of(rec) if rec.instance is not None else None,
            "routes": rec.routes.rules() if rec.routes else [],
        })
        return out

    def status_of(self, rec: PluginRecord) -> dict:
        try:
            st = rec.instance.status() or {}
        except Exception as e:
            st = {"state": "error", "last_error": f"status() failed: {e}"}
        rec.last_status = st
        return st

    def panel_file(self, name: str) -> Optional[Path]:
        rec = self.records.get(name)
        if rec is None or rec.definition is None or not rec.definition.panel or rec.path is None:
            return None
        f = (rec.path / rec.definition.panel).resolve()
        try:
            f.relative_to(rec.path.resolve())
        except ValueError:
            return None
        return f if f.is_file() else None

    # ================================================================== live status
    def _announce(self, rec: PluginRecord) -> None:
        self._platform.events.emit("plugins", self.summary(rec), remember=False)

    def _status_loop(self) -> None:
        while not self._stop.wait(STATUS_PERIOD_S):
            for rec in self.running():
                prev = rec.last_status
                st = self.status_of(rec)
                try:
                    if json.dumps(st, sort_keys=True, default=str) != json.dumps(prev, sort_keys=True, default=str):
                        self._platform.events.emit(f"plugin.{rec.name}.status", st)
                except Exception:
                    log.exception("plugin %s: status could not be published", rec.name)


def _under_systemd() -> bool:
    from .installer import under_systemd
    return under_systemd()
