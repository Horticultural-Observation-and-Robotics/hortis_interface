"""
Schedules, as pure functions of the local time (no threads, no I/O: easy to test).

Two kinds:

On/off schedules (switches: lights, pumps, fans)
------------------------------------------------
A list of *blocks*. The switch is on while any block is active.

    {"days": ["Monday", ...], "start": "06:00", "end": "22:00"}
        on from 06:00 up to (not including) 22:00 on the listed days.

    {"days": [...], "start": "22:00", "end": "06:00"}
        overnight: starts on a listed day, ends the next morning.

    {"days": [...], "start": "00:00", "end": "24:00", "every_min": 60, "on_min": 15}
        a cycle inside the window: on for 15 minutes at the start of every 60 minutes
        (00:00-00:15, 01:00-01:15, ...). One block replaces the 24 hand-written blocks
        chip_interface needed for an ebb-and-flow pump.

``start == end`` means the whole 24 hours from start. ``end`` may be "24:00". Days are English
day names; "Mon" style abbreviations are accepted and stored in full.

Trigger schedules (routines: gantry scans)
------------------------------------------
A list of strings, each a time or a range with a step in minutes (same format as
chip_interface's ``routine_schedule``):

    "12:30"               once a day at 12:30
    "06:00-21:00;60"      06:00, 07:00, ..., 21:00
    "22:00-02:00;30"      ranges may cross midnight
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, List, Optional, Tuple

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_DAY_LOOKUP = {d.lower(): d for d in DAYS}
_DAY_LOOKUP.update({d[:3].lower(): d for d in DAYS})


# =========================================================================== parsing helpers
def parse_hhmm(text: str, allow_24: bool = False) -> int:
    """'06:30' -> minutes since midnight. allow_24: accept '24:00' (= 1440)."""
    try:
        h, m = str(text).strip().split(":")
        h, m = int(h), int(m)
    except (ValueError, AttributeError):
        raise ValueError(f"time {text!r} must look like HH:MM") from None
    if allow_24 and h == 24 and m == 0:
        return 1440
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"time {text!r} is out of range")
    return h * 60 + m


def fmt_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def normalize_days(days: Iterable[str]) -> List[str]:
    out = []
    for d in days or []:
        name = _DAY_LOOKUP.get(str(d).strip().lower())
        if name is None:
            raise ValueError(f"unknown day {d!r}")
        if name not in out:
            out.append(name)
    return sorted(out, key=DAYS.index)


# =========================================================================== on/off schedules
def validate_blocks(blocks) -> List[dict]:
    """Check and normalise a list of on/off blocks. Raises ValueError with a readable message."""
    if not isinstance(blocks, list):
        raise ValueError("a schedule is a list of blocks")
    clean = []
    for i, b in enumerate(blocks, 1):
        if not isinstance(b, dict):
            raise ValueError(f"block {i}: must be an object")
        try:
            days = normalize_days(b.get("days", []))
            if not days:
                raise ValueError("pick at least one day")
            start = parse_hhmm(b.get("start", ""))
            end = parse_hhmm(b.get("end", ""), allow_24=True)
            block = {"days": days, "start": fmt_hhmm(start), "end": "24:00" if end == 1440 else fmt_hhmm(end)}
            every, on = b.get("every_min"), b.get("on_min")
            if every not in (None, "", 0) or on not in (None, "", 0):
                every, on = int(every or 0), int(on or 0)
                if every <= 0 or on <= 0:
                    raise ValueError("a cycle needs both every_min and on_min above 0")
                if on > every:
                    raise ValueError("on_min can't be longer than every_min")
                block["every_min"], block["on_min"] = every, on
        except ValueError as e:
            raise ValueError(f"block {i}: {e}") from None
        clean.append(block)
    return clean


def _window(block: dict, day_start: datetime) -> Tuple[datetime, datetime]:
    """The [start, end) datetimes of a block's window that begins on day_start's date."""
    s = parse_hhmm(block["start"])
    e = parse_hhmm(block["end"], allow_24=True)
    start = day_start + timedelta(minutes=s)
    if e > s:
        end = day_start + timedelta(minutes=e)
    else:                                   # overnight, or start == end (24 h)
        end = day_start + timedelta(days=1, minutes=e)
    return start, end


def block_active(block: dict, now: datetime) -> bool:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for offset in (0, -1):                  # a window starting today, or an overnight one from yesterday
        day = midnight + timedelta(days=offset)
        if DAYS[day.weekday()] not in block["days"]:
            continue
        start, end = _window(block, day)
        if start <= now < end:
            if "every_min" in block:
                into = (now - start).total_seconds()
                return into % (block["every_min"] * 60) < block["on_min"] * 60
            return True
    return False


def is_on(blocks: List[dict], now: datetime) -> bool:
    """True if any block is active at `now` (a naive local datetime)."""
    return any(block_active(b, now) for b in blocks)


def next_change(blocks: List[dict], now: datetime, horizon_days: int = 8) -> Optional[datetime]:
    """The next moment the schedule's on/off state changes after `now` (minute resolution),
    or None if it never changes within the horizon (empty, or always on)."""
    if not blocks:
        return None
    current = is_on(blocks, now)
    t = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = now + timedelta(days=horizon_days)
    while t <= end:
        if is_on(blocks, t) != current:
            return t
        t += timedelta(minutes=1)
    return None


def on_minutes_per_day(blocks: List[dict], day: datetime) -> int:
    """How many minutes the schedule is on during the given day (for the page's summary)."""
    midnight = day.replace(hour=0, minute=0, second=0, microsecond=0)
    return sum(1 for m in range(1440) if is_on(blocks, midnight + timedelta(minutes=m)))


# =========================================================================== trigger schedules
def expand_triggers(entries: Iterable[str], default_step: int = 60) -> List[str]:
    """['06:00-08:00;60', '12:30'] -> ['06:00', '07:00', '08:00', '12:30'] (sorted, unique)."""
    times = set()
    for entry in entries or []:
        entry = str(entry).strip()
        if not entry:
            continue
        try:
            if "-" in entry:
                rng, _, step = entry.partition(";")
                step = int(step) if step.strip() else default_step
                if step <= 0:
                    raise ValueError("the step must be above 0 minutes")
                a, b = (parse_hhmm(x) for x in rng.split("-", 1))
                if b < a:
                    b += 1440
                m = a
                while m <= b:
                    times.add(fmt_hhmm(m % 1440))
                    m += step
            else:
                times.add(fmt_hhmm(parse_hhmm(entry)))
        except ValueError as e:
            raise ValueError(f"schedule entry {entry!r}: {e}") from None
    return sorted(times)


def _candidates(times: List[str], around: datetime) -> Iterable[datetime]:
    base = around.replace(hour=0, minute=0, second=0, microsecond=0)
    for day in (-1, 0, 1):
        for t in times:
            yield base + timedelta(days=day, minutes=parse_hhmm(t))


def due_trigger(times: List[str], last_check: datetime, now: datetime) -> Optional[datetime]:
    """The latest trigger time in (last_check, now], or None. Missed triggers are not
    replayed one by one: after a long pause only the most recent one fires."""
    hits = [c for c in _candidates(times, now) if last_check < c <= now]
    return max(hits) if hits else None


def next_trigger(times: List[str], now: datetime) -> Optional[datetime]:
    future = [c for c in _candidates(times, now) if c > now]
    return min(future) if future else None

