# Experiments and captures

## Experiments

An **experiment** is one grow trial, e.g. `LETTUCE003`. Everything HORTIS records is tagged with
the experiment that was **active** at that moment: sensor readings, switch changes, captures,
images, logbook entries. One database holds all experiments, and each can be exported or archived
on its own.

On the **Data** page:

| | |
|---|---|
| **New experiment** | an id (letters, digits, `_ - .`, e.g. `LETTUCE003`; it can't be changed later), a name, the crop, a description. It can become the active one at once |
| **Make active** | switch to another experiment; recording continues, tagged with it from now on |
| **End** | sets its end time and leaves no experiment active; recording continues untagged |
| **Show** | shows that experiment's readings, logbook and captures on the page |
| **Images (zip)** | that experiment's images, with their calibration metadata |
| **Archive images** | free space once its images are on S3; see [Cloud sync and archiving](cloud-sync.md) |

![The Data page](../assets/screenshots/data.png){ .screenshot }

With no active experiment, HORTIS keeps recording, without a tag; the Data page lists those
records separately. Switching experiments restarts nothing, and records already stored keep their
experiment.

## What is recorded

| | When | Where on the Data page |
|---|---|---|
| **Readings** | continuously: each sensor node at its log interval, the gantry's pose while it moves | **Readings**: per kind and node, with **Chart** and **CSV** |
| **Switch changes** | every change, with its cause | each switch's history on the Switches page |
| **Capture events** | **Capture now**, every routine waypoint | **Capture events** |
| **Logbook entries** | when people write them, and for notable events | **Logbook** ([guide](logbook.md)) |

## Capture events

A capture event is one synchronised snapshot of the whole platform: every camera's images, every
sensor node's latest values, the gantry's pose and the switch states, taken **at the same
moment** and stored together. Open one on the Data page to see its images, what each provider
returned (or why it failed), and notes about it in the logbook (**Add note about this capture**).

A capture's status is **ok** (everything answered), **partial** (some providers failed: the rest
is kept) or **failed**. Routine captures also record the run and the waypoint.

## Getting the data out

| From the Data page | You get |
|---|---|
| Readings → **CSV** | one row per reading, per kind and node |
| Experiment → **Images (zip)** | the images and their metadata, in their folders, plus `images.json` |
| Logbook → **CSV** / **CSV + photos (zip)** | the logbook entries, with or without their photos |
| **Download database** | a consistent copy of the whole SQLite database: every table, every experiment. The best export for analysis |

The same exports are available over HTTP for scripts. The [Data reference](../DATA.md) describes
every table and file format, and has Python recipes: readings as a table, every capture with
its sensor values and images, a growth series of one waypoint, daily light hours.
