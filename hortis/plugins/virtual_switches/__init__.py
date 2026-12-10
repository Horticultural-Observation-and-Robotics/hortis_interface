"""
Virtual switches: switches that only exist in memory.

For trying HORTIS without hardware, developing the UI, testing schedules, or as placeholders
while the real plug isn't installed yet. They behave exactly like real switches on the Switches
page (modes, schedules, overrides, logging). Their state resets to off when the plugin restarts.
"""

from __future__ import annotations

import threading
from typing import Optional

from hortis.plugin_api import Plugin, PluginDefinition, Switch

KINDS = ["light", "pump", "fan", "heater", "valve", "other"]


class VirtualSwitch(Switch):
    def __init__(self, key: str, name: str, kind: str):
        super().__init__(key, name, kind, description="virtual (no hardware)")
        self._state = False
        self._lock = threading.Lock()

    def read(self) -> Optional[bool]:
        with self._lock:
            return self._state

    def write(self, on: bool) -> None:
        with self._lock:
            self._state = bool(on)


class VirtualSwitches(Plugin):
    def start(self) -> None:
        for s in self.ctx.settings["switches"]:
            self.ctx.register_switch(VirtualSwitch(s["key"], s["name"], s["kind"]))

    def status(self) -> dict:
        n = len(self.ctx.settings["switches"])
        return {"state": "running", "summary": f"{n} virtual switch{'es' if n != 1 else ''}"}


PLUGIN = PluginDefinition(
    name="virtual_switches",
    title="Virtual switches",
    description="Switches without hardware, for testing schedules and the interface.",
    version="1.0",
    category="grow",
    create=VirtualSwitches,
    settings={
        "switches": {
            "type": "list", "key": "key",
            "default": [{"key": "light", "name": "Test light", "kind": "light"},
                        {"key": "pump", "name": "Test pump", "kind": "pump"}],
            "fields": {
                "key": {"type": "string", "allow_empty": False, "max_length": 24, "label": "Key",
                        "pattern": r"[a-z][a-z0-9_]*",
                        "pattern_hint": "lowercase letters, digits and _, starting with a letter"},
                "name": {"type": "string", "default": "", "label": "Name"},
                "kind": {"type": "choice", "choices": KINDS, "default": "other", "label": "Kind"},
            },
        },
    },
)
