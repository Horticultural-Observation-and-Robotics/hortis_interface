# The dashboard

The dashboard (`/`) shows the whole platform: the switches, the active experiment, and a panel
for every running plugin. Everything on it updates live; there's no need to reload.

![The dashboard](../assets/screenshots/dashboard.png){ .screenshot }

## The header (every page)

| | |
|---|---|
| **Add note** | write in the [logbook](logbook.md): what you did or saw |
| **Experiment** chip | the active experiment, or **No experiment** (records are then stored without one). Opens the Data page |
| **MQTT** chip | the broker connection: *connected*, *connecting*, *error*. Hover for the address and the error |
| **Reconnecting** | only while the page has lost its live connection to HORTIS (network, or a restart); it comes back by itself |

## The warning banner

A yellow or red banner under the header, on every page, means something needs attention: the
data drive is filling up, the database can't be written, a backup failed. It says what happened
and has buttons for the fix. Recording never stops because of it. See
[Storage and backups](storage.md).

## Panels

- **Switches:** each switch with its state, mode, and a 24-hour strip of its schedule (the line is
  now). Press the toggle to switch it; in auto mode that holds the new state until the schedule's
  next change. See [Switches and schedules](switches.md).
- **Experiment:** the active experiment, its last capture, and how many captures, images and
  readings it has. **Providers** lists what a capture records right now (switches, each sensor
  node, each camera, the gantry).
- **One panel per plugin:** sensor values per node, the gantry's position and controls, the
  cameras' live views. The ▼ in a panel's header folds it to one line with its summary. A
  coloured state next to the title (*receiving*, *stale*, *running*, *error*...) and a box of
  warnings show what needs attention.

## Capture now

**Capture now** takes one capture event: every camera's images, every sensor node's latest
values, the gantry's pose and the switch states, all at the same moment, tagged with the active
experiment. It appears on the Data page. Routines take captures automatically; see
[Experiments and captures](experiments.md).
