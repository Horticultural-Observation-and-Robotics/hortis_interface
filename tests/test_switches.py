"""Switch service: modes, schedules, overrides, retries, logging. Driven by tick() with a fake clock."""

from datetime import datetime

import pytest

from hortis.core.database import Database
from hortis.core.events import EventBus
from hortis.core.switches import SwitchError, SwitchService
from hortis.plugin_api import Switch

ALL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class FakeSwitch(Switch):
    def __init__(self, key="light"):
        super().__init__(key, "Light", "light")
        self.id = f"test.{key}"
        self.state = False
        self.fail = False
        self.writes = []

    def read(self):
        if self.fail:
            raise ConnectionError("no answer")
        return self.state

    def write(self, on):
        if self.fail:
            raise ConnectionError("no answer")
        self.writes.append(on)
        self.state = on


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def svc(tmp_path):
    clock = Clock(datetime(2026, 12, 7, 12, 0))          # Monday noon
    db = Database(tmp_path / "db.sqlite")
    s = SwitchService(tmp_path / "switches.json", EventBus(), db, poll_s=0, retry_s=0, clock=clock)
    s.clock, s.db = clock, db
    yield s
    s._pool.shutdown(wait=True)


def settle(svc, n=3):
    """Run n engine ticks, each time waiting until every switch's I/O has finished."""
    import time
    for _ in range(n):
        svc.tick()
        deadline = time.monotonic() + 5
        while any(e.busy for e in svc._entries.values()) and time.monotonic() < deadline:
            time.sleep(0.005)


def test_manual_mode_only_changes_on_command(svc):
    sw = FakeSwitch()
    svc.register(sw, "test")
    settle(svc)
    assert svc.snapshot(sw.id)["state"] is False and sw.writes == []
    svc.set(sw.id, True)
    assert sw.state is True and svc.snapshot(sw.id)["state"] is True
    events = svc.db.switch_history(sw.id)
    assert [e["source"] for e in events][-1] == "manual"


def test_auto_follows_schedule_and_override_expires(svc):
    sw = FakeSwitch()
    svc.register(sw, "test")
    svc.set_schedule(sw.id, [{"days": ALL, "start": "06:00", "end": "22:00"}])
    svc.set_mode(sw.id, "auto")
    settle(svc)
    assert sw.state is True                              # noon: inside the block

    snap = svc.set(sw.id, False)                         # by hand: held until 22:00
    assert snap["override"]["state"] is False
    assert snap["override"]["until"].startswith("2026-12-07T22:00")
    settle(svc)
    assert sw.state is False

    svc.clock.t = datetime(2026, 12, 8, 6, 30)           # next morning: override expired
    settle(svc)
    assert sw.state is True and svc.snapshot(sw.id)["override"] is None


def test_drift_is_corrected_in_auto(svc):
    sw = FakeSwitch()
    svc.register(sw, "test")
    svc.set_schedule(sw.id, [{"days": ALL, "start": "06:00", "end": "22:00"}])
    svc.set_mode(sw.id, "auto")
    settle(svc)
    sw.state = False                                     # someone pressed the plug's button
    settle(svc, 4)
    assert sw.state is True


def test_failure_marks_offline_and_recovers(svc):
    sw = FakeSwitch()
    svc.register(sw, "test")
    sw.fail = True
    settle(svc)
    snap = svc.snapshot(sw.id)
    assert snap["online"] is False and "no answer" in snap["error"]
    with pytest.raises(SwitchError):
        svc.set(sw.id, True)
    sw.fail = False
    settle(svc)
    assert svc.snapshot(sw.id)["online"] is True


def test_config_survives_restart_and_unavailable_switches_are_listed(tmp_path, svc):
    sw = FakeSwitch()
    svc.register(sw, "test")
    svc.set_schedule(sw.id, [{"days": ["Mon"], "start": "06:00", "end": "07:00"}])
    svc.set_mode(sw.id, "auto")
    again = SwitchService(tmp_path / "switches.json", EventBus())
    snap = again.snapshot(sw.id)
    assert snap["mode"] == "auto" and snap["available"] is False and snap["schedule"][0]["days"] == ["Monday"]
    assert [s["id"] for s in again.all()] == [sw.id]


def test_duplicate_ids_rejected(svc):
    svc.register(FakeSwitch(), "a")
    with pytest.raises(SwitchError):
        svc.register(FakeSwitch(), "b")
