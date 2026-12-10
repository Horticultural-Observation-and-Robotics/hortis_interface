"""
TP-Link Kasa / Tapo smart plugs as HORTIS switches (lights, pumps, fans...).

Each plug in the ``plugs`` list becomes a switch with the id ``kasa.<key>``; its mode and
schedule are set on the Switches page. This plugin only talks to the plugs; scheduling, state
sync and logging are done by the switch service (hortis/core/switches.py).

How it talks to the plugs: python-kasa is asyncio-based. The plugin runs **one** event loop in
its own thread for its lifetime and keeps a connection object per plug, reconnecting after an
error. (chip_interface created a new event loop for every request behind a global lock, and the
scheduler reached the plugs through HTTP requests to its own server.)

Newer plugs (Tapo, and Kasa models with the "smart" protocol) need your TP-Link account's
e-mail and password: fill in the two secrets. Older Kasa plugs work without them.

Endpoints
    GET /plugins/kasa/discover      plugs answering on the local network: [{host, alias, model, state}]
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Dict, Optional

from hortis.plugin_api import Plugin, PluginDefinition, PythonPackage, Switch

KINDS = ["light", "pump", "fan", "heater", "valve", "other"]
KEY_PATTERN = r"[a-z][a-z0-9_]*"
KEY_HINT = "lowercase letters, digits and _, starting with a letter"


class KasaSwitch(Switch):
    def __init__(self, plugin: "KasaPlugin", key: str, name: str, kind: str, host: str):
        super().__init__(key, name, kind, description=f"Kasa plug at {host}")
        self.plugin = plugin
        self.host = host

    def read(self) -> Optional[bool]:
        return self.plugin.run(self.plugin.get_state(self.host))

    def write(self, on: bool) -> None:
        self.plugin.run(self.plugin.set_state(self.host, on))


class KasaPlugin(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.devices: Dict[str, Any] = {}
        self.ready = threading.Event()

    # -------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.ctx.spawn(self._run_loop, "asyncio")
        if not self.ready.wait(5):
            raise RuntimeError("asyncio loop did not start")
        for plug in self.ctx.settings["plugs"]:
            self.ctx.register_switch(KasaSwitch(self, plug["key"], plug["name"], plug["kind"], plug["host"]))

    def _run_loop(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ready.set()
        self.loop.run_forever()
        self.loop.run_until_complete(self._close_all())
        self.loop.close()

    def stop(self) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.loop.stop)

    async def _close_all(self) -> None:
        for dev in self.devices.values():
            try:
                await dev.disconnect()
            except Exception:
                pass
        self.devices.clear()

    def run(self, coro, timeout: Optional[float] = None):
        """Run a coroutine on the plugin's loop from any thread and wait for its result."""
        if self.loop is None or self.ctx.stopping.is_set():
            coro.close()
            raise RuntimeError("kasa plugin is stopping")
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout=timeout or self.ctx.settings["timeout_s"] + 2)

    # -------------------------------------------------------------- device access (on the loop)
    async def _device(self, host: str):
        from kasa import Discover
        dev = self.devices.get(host)
        if dev is None:
            secrets = self.ctx.secrets
            dev = await Discover.discover_single(
                host, timeout=self.ctx.settings["timeout_s"],
                username=secrets.get("username") or None, password=secrets.get("password") or None)
            if dev is None:
                raise ConnectionError(f"no Kasa device answered at {host}")
            self.devices[host] = dev
        return dev

    async def _with_device(self, host: str, action):
        try:
            dev = await self._device(host)
            await dev.update()
            return await action(dev)
        except Exception:
            stale = self.devices.pop(host, None)        # reconnect next time
            if stale is not None:
                try:
                    await stale.disconnect()
                except Exception:
                    pass
            raise

    async def get_state(self, host: str) -> bool:
        async def action(dev):
            return bool(dev.is_on)
        return await self._with_device(host, action)

    async def set_state(self, host: str, on: bool) -> None:
        async def action(dev):
            if bool(dev.is_on) != on:
                await (dev.turn_on() if on else dev.turn_off())
        await self._with_device(host, action)

    async def discover(self) -> list:
        from kasa import Discover
        secrets = self.ctx.secrets
        found = await Discover.discover(discovery_timeout=5, username=secrets.get("username") or None,
                                        password=secrets.get("password") or None)
        out = []
        for host, dev in found.items():
            try:
                await dev.update()
                out.append({"host": host, "alias": dev.alias, "model": dev.model, "state": dev.is_on})
            except Exception as e:
                out.append({"host": host, "alias": None, "model": None, "error": str(e)})
            finally:
                try:
                    await dev.disconnect()
                except Exception:
                    pass
        return sorted(out, key=lambda d: d["host"])

    # -------------------------------------------------------------- web
    def register_routes(self, routes) -> None:
        @routes.route("/discover")
        def discover():
            used = {p["host"] for p in self.ctx.settings["plugs"]}
            plugs = self.run(self.discover(), timeout=15)
            for p in plugs:
                p["configured"] = p["host"] in used
            return {"plugs": plugs}

    def status(self) -> dict:
        n = len(self.ctx.settings["plugs"])
        return {"state": "running", "summary": f"{n} plug{'s' if n != 1 else ''}" if n else "no plugs configured",
                "warnings": [] if n else ["add your plugs in this plugin's settings (Discover finds them)"]}


PLUGIN = PluginDefinition(
    name="kasa",
    title="Kasa smart plugs",
    description="TP-Link Kasa/Tapo plugs as switches for lights, pumps and fans.",
    version="1.0",
    category="grow",
    create=KasaPlugin,
    panel="panel.js",
    settings={
        "plugs": {
            "type": "list", "key": "key", "default": [],
            "description": "one row per plug. The key is the switch id (kasa.<key>): keep it once "
                           "schedules are set, they're stored under it.",
            "fields": {
                "key": {"type": "string", "allow_empty": False, "max_length": 24, "label": "Key",
                        "placeholder": "pump", "pattern": KEY_PATTERN, "pattern_hint": KEY_HINT},
                "name": {"type": "string", "default": "", "label": "Name", "placeholder": "Reservoir pump"},
                "host": {"type": "string", "allow_empty": False, "label": "IP address",
                         "placeholder": "192.168.1.215"},
                "kind": {"type": "choice", "choices": KINDS, "default": "other", "label": "Kind"},
            },
        },
        "timeout_s": {"type": "int", "default": 5, "min": 1, "max": 30, "unit": "s",
                      "description": "how long to wait for a plug to answer"},
    },
    secrets={
        "username": {"type": "string", "default": "", "label": "TP-Link account e-mail",
                     "description": "only for plugs that need it (Tapo, newer Kasa)"},
        "password": {"type": "string", "default": "", "label": "TP-Link account password"},
    },
    requirements=[PythonPackage("kasa", pip="python-kasa", description="talks to the plugs")],
    install_script="install.sh",
)
