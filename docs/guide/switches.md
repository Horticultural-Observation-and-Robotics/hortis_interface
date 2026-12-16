# Switches and schedules

Every light, pump, fan or heater is a **switch** in HORTIS, whatever drives it: a Kasa plug, or a
virtual switch for testing. They all work the same way, on the **Switches** page.

![The Switches page](../assets/screenshots/switches.png){ .screenshot }

## Modes

| Mode | The switch... |
|---|---|
| **Manual** | only changes when someone presses it |
| **Auto (schedule)** | follows its weekly schedule |

**Pressing a switch in auto mode** holds the new state until the schedule's next change, then the
schedule takes over again. The switch shows *Held on by hand until Dec 16, 10:00 PM*. To run a pump
for a few minutes by hand, press it on, then off: the schedule continues as before. **Resume
schedule** ends a hold early. Without a hold, the card says when the schedule switches it next
(*Turns off at 10:00 PM*).

HORTIS reads every switch every 15 seconds (Settings → System → *Read switch states every*), so the
page shows the real state, including changes made with the plug's own button or app (marked
*changed outside HORTIS*). In auto mode, a switch that drifts from its schedule is put back.

## Schedules

A schedule is a list of **blocks**. The switch is on while any block is active. **Edit schedule**
opens them:

![Editing a schedule](../assets/screenshots/schedule.png){ .screenshot }

| Block | Means |
|---|---|
| days Mon–Sun, 06:00 → 22:00 | on from 06:00 until 22:00 (a 16-hour photoperiod) |
| 22:00 → 06:00 | overnight: starts on the chosen days, ends the next morning |
| 00:00 → 24:00, **Cycle** on for 15 min every 60 min | on 00:00–00:15, 01:00–01:15, ... (an ebb-and-flow pump) |
| start = end | the whole 24 hours from that time |

Schedules follow the Pi's local time. Several blocks can be combined, e.g. weekdays and weekends
with different hours. The strip under each switch shows today's schedule.

Modes and schedules are kept by switch id (`kasa.pump`), so they survive restarts and a plugin
being switched off and on. Don't change a Kasa plug's *key* once it has a schedule.

## History

Every change of every switch is recorded with its time, the active experiment and **why** it
changed:

| Source | |
|---|---|
| `schedule` | the schedule switched it |
| `manual` | someone pressed it (in manual mode) |
| `override` | someone pressed it in auto mode (held until the next change) |
| `external` | it changed outside HORTIS (the plug's button or app) |
| `startup` | the first state HORTIS read after starting |
| `plugin:<name>` | a plugin switched it, e.g. the motion routine turning on lights for imaging |

Each switch's card has **History, last 48 h**. For analysis (for example the daily light hours of an
experiment), see the [Data reference](../DATA.md#analysis-recipes).

## Adding switches

Switches come from plugins: [Kasa smart plugs](../hardware/plugs.md) for real plugs,
[Virtual switches](../plugins/virtual_switches.md) to try HORTIS without hardware. A plugin for
other hardware (a relay board, an MQTT relay) can add its own; see
[Writing plugins](../PLUGINS.md).
