from datetime import datetime

import pytest

from hortis.core import schedule as s

ALL = s.DAYS
MON = datetime(2026, 12, 7)          # a Monday


def at(day_offset, hh, mm=0):
    return MON.replace(day=MON.day + day_offset, hour=hh, minute=mm)


def test_daytime_block_is_half_open():
    b = s.validate_blocks([{"days": ALL, "start": "06:00", "end": "22:00"}])
    assert not s.is_on(b, at(0, 5, 59))
    assert s.is_on(b, at(0, 6, 0))
    assert s.is_on(b, at(0, 21, 59))
    assert not s.is_on(b, at(0, 22, 0))


def test_overnight_block_belongs_to_its_start_day():
    b = s.validate_blocks([{"days": ["Monday"], "start": "22:00", "end": "06:00"}])
    assert s.is_on(b, at(0, 23))
    assert s.is_on(b, at(1, 5, 59))          # Tuesday morning, started Monday
    assert not s.is_on(b, at(1, 23))         # Tuesday night: not listed
    assert not s.is_on(b, at(0, 3))          # Monday early morning belongs to Sunday


def test_cycle_block_replaces_many_blocks():
    b = s.validate_blocks([{"days": ALL, "start": "00:00", "end": "24:00", "every_min": 60, "on_min": 15}])
    assert s.is_on(b, at(0, 3, 0)) and s.is_on(b, at(0, 3, 14))
    assert not s.is_on(b, at(0, 3, 15)) and not s.is_on(b, at(0, 3, 59))
    assert s.on_minutes_per_day(b, MON) == 24 * 15


def test_start_equals_end_is_24h_and_end_2400():
    full = s.validate_blocks([{"days": ["Monday"], "start": "08:00", "end": "08:00"}])
    assert s.is_on(full, at(1, 7, 59)) and not s.is_on(full, at(1, 8, 0))
    allday = s.validate_blocks([{"days": ["Mon"], "start": "00:00", "end": "24:00"}])
    assert allday[0]["days"] == ["Monday"] and allday[0]["end"] == "24:00"
    assert s.is_on(allday, at(0, 23, 59)) and not s.is_on(allday, at(1, 0, 0))


@pytest.mark.parametrize("bad, msg", [
    ([{"days": [], "start": "06:00", "end": "07:00"}], "at least one day"),
    ([{"days": ["Funday"], "start": "06:00", "end": "07:00"}], "unknown day"),
    ([{"days": ALL, "start": "6", "end": "07:00"}], "HH:MM"),
    ([{"days": ALL, "start": "06:00", "end": "25:00"}], "out of range"),
    ([{"days": ALL, "start": "06:00", "end": "07:00", "every_min": 10, "on_min": 20}], "longer"),
    ("nope", "list"),
])
def test_validation_messages(bad, msg):
    with pytest.raises(ValueError, match=msg):
        s.validate_blocks(bad)


def test_next_change():
    b = s.validate_blocks([{"days": ALL, "start": "06:00", "end": "22:00"}])
    assert s.next_change(b, at(0, 12)) == at(0, 22)
    assert s.next_change(b, at(0, 23)) == at(1, 6)
    assert s.next_change([], at(0, 12)) is None
    always = s.validate_blocks([{"days": ALL, "start": "00:00", "end": "24:00"}])
    assert s.next_change(always, at(0, 12)) is None


def test_trigger_expansion_and_due():
    times = s.expand_triggers(["06:00-08:00;60", "12:30", "23:30-00:30;30"])
    assert times == ["00:00", "00:30", "06:00", "07:00", "08:00", "12:30", "23:30"]
    assert s.due_trigger(times, at(0, 6, 59), at(0, 7, 0)) == at(0, 7)
    assert s.due_trigger(times, at(0, 7, 0), at(0, 7, 30)) is None
    # after a long pause only the latest missed trigger fires
    assert s.due_trigger(times, at(0, 5), at(0, 9)) == at(0, 8)
    assert s.next_trigger(times, at(0, 23, 45)) == at(1, 0, 0)
    with pytest.raises(ValueError):
        s.expand_triggers(["06:00-07:00;0"])
