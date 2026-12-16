# Data: experiments, records, files and syncing

What HORTIS records, where it keeps it, what each record looks like, how to get it out, and how
it reaches the cloud. For installing and the backup/restore steps, read
[Install](getting-started/install.md); for the HTTP endpoints in full, [API.md](API.md); for how the code is
organised, [ARCHITECTURE.md](ARCHITECTURE.md).

**Contents:** [The short version](#the-short-version) · [Where data lives](#where-data-lives) ·
[Experiments](#experiments) · [What gets recorded](#what-gets-recorded) ·
[Times and ids](#times-and-ids) · [Database tables](#database-tables) ·
[Capture events](#capture-events) · [Image files](#image-files) · [The logbook](#the-logbook) ·
[Getting data out](#getting-data-out) · [Analysis recipes](#analysis-recipes) ·
[Cloud sync](#cloud-sync) · [Archiving images](#archiving-images) ·
[Backups and safety](#backups-and-safety) · [How much space it takes](#how-much-space-it-takes) ·
[Life of a record](#life-of-a-record) · [Questions](#questions)

## The short version

- Everything HORTIS records goes into **one SQLite file**, `data/hortis.db`, except image files,
  which go under `data/images/`. The database stores each image's path.
- Every record is tagged with the **experiment** that was active when it was made. One database
  holds all experiments, and you can export or archive each one on its own.
- There are two kinds of recording:
  - **Continuous** data: sensor readings and the motion platform's pose, at each plugin's log
    interval, plus every switch change.
  - **Capture events**: one synchronised snapshot of the whole platform (switch states, the
    latest sensor values, the pose, camera images), taken by the Capture button or a motion
    routine.
- The **logbook** holds what people did and saw (dosing, repairs, plant health, failures), with
  photos, plus notable system events (E-STOP, low disk). It sits next to the data, so a jump in a
  graph can be read with its cause.
- **Cloud sync** (optional plugin) copies readings, switch events, capture events and logbook
  entries to InfluxDB, and images and logbook photos to Amazon S3. It works incrementally and picks up where it stopped after an outage.
- The local copy remains the source of truth. Local files are only removed by **Archive images**
  (after the S3 copy is checked), by deleting a backup, or by you.

```
 sensor nodes ──MQTT──▶ readings ─────────┐
 motion pose ─────────▶ readings ─────────┤
 switches ────────────▶ switch_events ────┤              ┌──▶ InfluxDB (readings, switches, captures)
                                          ├─▶ hortis.db ─┤
 Capture button ─┐                        │              └──▶ S3: database copies
 motion routine ─┴──▶ capture_events ─────┤
                      capture_items  ─────┤
                      images (rows) ──────┘
                      image files ──────────▶ data/images/ ───▶ S3: images (then Archive)
 daily ─────────────────────────────────────▶ data/backups/ (local database copies)
```

## Where data lives

The data folder is `data/` in the repository by default. Set `HORTIS_DATA_DIR` to move it,
for example to a USB drive on a Pi with a small SD card. Settings live separately in `config/`
(`HORTIS_CONFIG_DIR`); see [Install → Where files go](getting-started/install.md#where-files-go).

```
data/
├── hortis.db                    the database: every record of every experiment
├── hortis.db-wal, hortis.db-shm SQLite's write-ahead log; part of the database, never delete
│                                them on their own while HORTIS runs
├── images/
│   ├── <experiment>/            one folder per experiment ("no_experiment" when none was active)
│   │   └── <YYYYMMDD>/          the day of the capture (local time)
│   │       └── <capture_id>/    one folder per capture event
│   │           ├── top_rgb.png
│   │           ├── top_depth.png
│   │           └── top_metadata.json
│   └── ...
├── logbook/
│   └── <YYYYMMDD>/              photos attached to logbook entries (the entry's local date)
├── backups/                     daily database copies (see Backups); folder set in Settings
│   ├── hortis-20261216-0315.db
│   └── hortis-20261216-1531-before-v2.db
├── <plugin name>/               files a plugin keeps for itself, if any
└── hortis.db.damaged-<time>     only if a database couldn't be opened at start-up (kept for you)
```

Image paths in the database are **relative to the data folder**
(`images/LETTUCE003/20261216/20261216-140002-a1b2c3/top_rgb.png`). You can move or copy the
whole data folder and nothing breaks.

## Experiments

An experiment is one grow trial. It has:

| Field | Meaning |
|---|---|
| `experiment_id` | Short id you choose, e.g. `LETTUCE003`: 1–64 letters, digits, `_`, `-`, `.`, starting with a letter or digit. It is also a folder name, and it can't be changed later |
| `name`, `crop`, `description`, `notes` | Free text for you |
| `start_time` | When it started (defaults to when you created it) |
| `end_time` | Set when you press **End**; empty while it runs |

**The active experiment.** At most one experiment is active at a time. The header shows it on
every page. It is kept in `config/system.json`, so it survives restarts. Each record is tagged
with the experiment that was active *at the moment it was recorded*: a reading, a switch
change, a capture event, an image. Switching takes effect immediately, and nothing restarts.

- **New experiment** (Data page) creates one and can make it active.
- **Make active** switches to an existing one. Use this to go back to an older experiment.
- **End** sets its `end_time` and leaves no experiment active.
- With **no active experiment**, HORTIS keeps recording. Records get no experiment
  (`experiment_id` is `NULL`) and images go to `images/no_experiment/`. The Data page lists
  these separately ("recorded without an experiment").

Ending an experiment doesn't stop sensors, switches or routines. It only changes the tag on
new records. Records already stored keep their experiment; nothing moves them later.

Some things don't belong to an experiment: plugin settings, switch schedules and waypoints
live in `config/` and apply whatever experiment is active. If you want a record of the
settings an experiment ran with, write it in the experiment's notes.

## What gets recorded

### Continuously

| Source | Table | `kind` | `device_id` | How often |
|---|---|---|---|---|
| atmino nodes (MQTT `atmino/<hostname>/sensor_out`) | `readings` | `environment` | the node's hostname, e.g. `atmino-room1` | per node, at most every **Log interval** (default 60 s; 0 = every message, about 1 per second) |
| nutrino nodes (MQTT `nutrino/<hostname>/sensor_out`) | `readings` | `nutrient_solution` | the node's hostname, e.g. `nutrino-tankA` | same, default 60 s |
| motion platform | `readings` | `pose` | `motion` | at most every **Log interval** (default 10 s), and only when the position changed; 0 = not logged |
| any switch (light, pump, ...) | `switch_events` | | | on every change, with why it changed |
| a node on older firmware (`atmino/sensor_out`, `nutrino/sensor_out`) | `readings` | as above | `atmino` / `nutrino` | as above |
| your own sensor plugin | `readings` | what the plugin sets | the node, or the plugin name | its own setting |

**Several nodes of one kind.** Readings of all atminos share the kind `environment`; `device_id`
says which node each came from. It is the node's **hostname**, set on the node's configuration
page, so choose hostnames that say where the node is (`atmino-room1`, `nutrino-tankA`): that
name is what the database, the CSV files and InfluxDB carry. The display name you give a node in
the plugin's settings is only shown on the page. Renaming a node's hostname later starts a new
device id; older rows keep the old one.

The page shows live values all the time. The log interval only controls how often a value is
*stored*. A sensor node that stops sending produces no rows (the plugin shows a "stale"
warning); HORTIS never fills gaps with repeated values.

### At capture events

A capture event asks every **capture provider** for its data at the same moment, in parallel,
and stores the answers together:

| Provider | What it stores |
|---|---|
| `switches` (always there) | the state of every switch: `{"grow_light": true, "pump": false, "fan": null}` (`null` = not reachable) |
| `atmino.<node>`, `nutrino.<node>` | one per node in the plugin's Nodes list (just `atmino` / `nutrino` for a node on older firmware): its latest values and their age, `{"kind": "environment", "node": "atmino-room1", "values": {...}, "age_s": 0.42}`. Fails if the node hasn't published yet, or its latest message is older than **Stale after** |
| `motion` | the full pose (below). Fails if the controller isn't connected |
| `camera.<key>` | one per camera: which streams were saved, and their files (the images themselves go in `images`) |

Capture events start from:

- the **Capture** button or `POST /api/capture` (trigger `manual`);
- a **motion routine**, which captures at each waypoint (trigger `routine`, with the run id and
  the waypoint as the location);
- a plugin calling `ctx.capture(...)` (any trigger it chooses).

## Times and ids

| What | Format | Example |
|---|---|---|
| Every `time` column, `start_time`, `end_time`, `archived_at` | UTC, ISO 8601, milliseconds | `2026-12-16T19:00:02.153+00:00` |
| `capture_id` | **local** date-time + 6 random hex characters | `20261216-140002-a1b2c3` |
| `run_id` (motion routine) | local date-time + 4 hex characters | `20261216-1400-9f3e` |
| Day folder in `images/` | local date of the capture | `20261216` |
| Backup file names | local date-time | `hortis-20261216-0315.db` |

Timestamps in the database are UTC, so they sort and compare correctly across daylight-saving
changes; the web page converts them to the browser's time zone. Names that people read (capture
ids, folders, backup files) use the Pi's local time. Convert UTC in analysis with, for example,
`pd.to_datetime(df.time, utc=True).dt.tz_convert("America/Toronto")`.

Every table also has an integer `id` that only increases. Cloud sync uses it to know what it has
already sent.

## Database tables

The schema is version 2 (stored in `meta.schema_version`). Columns holding JSON are stored as
text; decode them with `json.loads`.

### `experiments`

```
experiment_id  name                      crop     start_time                     end_time  notes  created_at
LETTUCE003     Lettuce under 16 h light  Lettuce  2026-12-01T14:00:00.000+00:00  NULL      ...    2026-12-01T14:00:00.000+00:00
```

### `readings`: all time series in one table

| Column | Meaning |
|---|---|
| `id`, `time`, `experiment_id` | |
| `source` | the plugin that stored it (`atmino`, `nutrino`, `motion`, ...) |
| `device_id` | which device: the node's hostname for atmino and nutrino (`atmino-room1`), the plugin name for single-device plugins (`motion`) |
| `kind` | what the payload is: `environment`, `nutrient_solution`, `pose`, ... |
| `payload` | JSON object of values |

Payloads are stored exactly as the node sent them. Values a sensor couldn't read arrive as
`null` (or `NaN`, which is stored as `null` because JSON has no NaN).

`environment` (atmino):

```json
{"co2_ppm": 612.0, "humidity_pct": 48.21, "par": 812.4, "temperature_c": 21.37}
```

| Key | Unit |
|---|---|
| `temperature_c` | °C, air |
| `humidity_pct` | % relative humidity |
| `co2_ppm` | ppm |
| `par` | mV from the PAR sensor (raw voltage, not µmol m⁻² s⁻¹) |

`nutrient_solution` (nutrino):

```json
{"compensation_temp_c": 21.44, "distance_mm": 412.0, "ec_ms_cm": 1.38, "ec_voltage_mv": 226.4,
 "ph": 6.12, "ph_voltage_mv": 1745.2, "temp_fallback": 0, "temperature_c": 21.44, "level_pct": 63.5}
```

| Key | Meaning |
|---|---|
| `ph`, `ec_ms_cm` | pH, and EC in mS/cm, temperature-compensated |
| `temperature_c` | water temperature |
| `compensation_temp_c` | temperature used for compensation (25 °C if the probe failed) |
| `temp_fallback` | 1 if the water probe failed and 25 °C was used |
| `ph_voltage_mv`, `ec_voltage_mv` | raw probe voltages (useful to recompute after a calibration) |
| `distance_mm` | ultrasonic sensor to water surface |
| `level_pct` | tank level, added by HORTIS only if that node's empty/full distances are set in the Nodes list |

`pose` (motion), in mm and mm/s:

```json
{"state": "IDLE", "alarm": "NONE", "enabled": true,
 "position": {"x": 250.0, "y": 120.5, "z": 30.0},
 "velocity": {"x": 0.0, "y": 0.0, "z": 0.0},
 "homed": {"x": true, "y": true, "z": true},
 "min_switch": {"x": false, "y": false, "z": false},
 "max_switch": {"x": false, "y": false, "z": false},
 "queue": 0}
```

There is one table for every time series, so a new sensor needs no schema change. Its plugin
picks a `kind`, and its payload keys become columns in CSV exports and fields in InfluxDB.

### `switch_events`

| Column | Meaning |
|---|---|
| `switch_id` | the switch's id from Settings → Switches |
| `state` | 1 on, 0 off, NULL unknown |
| `source` | why it changed: `startup` (first state seen), `manual` (button or API), `schedule`, `override` (a manual change in auto mode, held until the next scheduled change), `mode`, `external` (someone used the Kasa app or the plug's button), `plugin:<name>` |
| `detail` | extra text, e.g. `changed outside HORTIS` |

A row is written only when the state *changes*, not at every poll. To find a light's state at
any moment, take the last event before that moment (see the recipes).

### `capture_events`, `capture_items`, `images`

Described in [Capture events](#capture-events).

### `logbook`, `logbook_photos`

Described in [The logbook](#the-logbook).

### `sync_state` and `meta`

`sync_state` has one row per cloud target and table, holding the last `id` sent (see
[Cloud sync](#cloud-sync); for the logbook, the last change number `seq`). `meta` holds the schema version and the health monitor's heartbeat
(a timestamp written every minute to check the file can still be written).

## Capture events

```
capture_events  1 ── n  capture_items     what each provider returned
       │
       └──────── 1 ── n  images            one row per saved image file
```

All three tables share **`capture_id`**. `capture_events` carries the experiment; `images`
repeats `experiment_id` and `time` so you can list an experiment's images without a join.
`capture_items` has no experiment column: join it to `capture_events` on `capture_id`.

`capture_events`:

| Column | Meaning |
|---|---|
| `capture_id` | e.g. `20261216-140002-a1b2c3` |
| `time` | when the capture started (UTC) |
| `trigger` | `manual`, `routine`, or what a plugin passed |
| `run_id` | the motion routine run it belongs to (NULL for manual captures) |
| `location` | JSON: for routines, where the gantry was: `{"x": 250.0, "y": 120.5, "z": 30.0, "waypoint": 3, "name": "tray B"}` |
| `status` | `ok` (every provider answered), `partial` (some failed), `failed` (all failed), `running` (still going, or HORTIS stopped mid-capture) |
| `notes` | free text passed with the request |

`capture_items` has one row per provider: `provider`, `ok` (1/0), and either `payload` (JSON) or
`error` (text). A failed provider never fails the whole capture: for example, if the camera
server is reconnecting, the sensor values and pose are still stored, the camera row says why
it failed, and the status is `partial`.

`images`:

| Column | Meaning |
|---|---|
| `id` | image id (used by `/api/images/<id>`) |
| `capture_id`, `time`, `experiment_id` | |
| `camera_id`, `stream` | the camera's key in the camera plugin settings, and campi's stream name (`rgb`, `depth`, `left`, ...) |
| `file_path` | relative to the data folder |
| `size_bytes` | file size when saved |
| `meta` | JSON: `kind` (`color`, `depth`, ...), `dtype`, `units`, `timestamp` (campi's frame time), `camera` |
| `s3_key` | `s3://bucket/key` once cloud sync uploaded it |
| `archived_at` | set once Archive images removed the local file; the image is then only on S3 |

The whole capture as the API returns it (`GET /api/captures/<capture_id>`):

```json
{
  "capture_id": "20261216-140002-a1b2c3",
  "time": "2026-12-16T19:00:02.153+00:00",
  "experiment_id": "LETTUCE003",
  "trigger": "routine",
  "run_id": "20261216-1400-9f3e",
  "location": {"x": 250.0, "y": 120.5, "z": 30.0, "waypoint": 3, "name": "tray B"},
  "status": "ok",
  "notes": "",
  "items": [
    {"provider": "switches", "ok": 1, "payload": {"grow_light": true, "pump": false}, "error": null},
    {"provider": "atmino.atmino-room1", "ok": 1, "payload": {"kind": "environment", "node": "atmino-room1", "age_s": 0.42,
       "values": {"co2_ppm": 612.0, "humidity_pct": 48.2, "par": 812.4, "temperature_c": 21.4}}, "error": null},
    {"provider": "nutrino.nutrino-tankA", "ok": 1, "payload": {"kind": "nutrient_solution", "node": "nutrino-tankA", "age_s": 0.8,
       "values": {"ph": 6.12, "ec_ms_cm": 1.38, "temperature_c": 21.4}}, "error": null},
    {"provider": "motion", "ok": 1, "payload": {"state": "IDLE", "position": {"x": 250.0, "y": 120.5, "z": 30.0}}, "error": null},
    {"provider": "camera.top", "ok": 1, "payload": {"camera": "top", "url": "http://campi.local:5000",
       "synchronized": true, "capture_time": 1797456002.11, "streams": ["rgb", "depth"],
       "files": ["images/LETTUCE003/20261216/20261216-140002-a1b2c3/top_rgb.png",
                 "images/LETTUCE003/20261216/20261216-140002-a1b2c3/top_depth.png"]}, "error": null}
  ],
  "images": [
    {"id": 41, "camera_id": "top", "stream": "rgb", "file_path": "images/LETTUCE003/.../top_rgb.png",
     "size_bytes": 2873114, "archived_at": null, "s3_key": "s3://my-bucket/hortis/images/LETTUCE003/.../top_rgb.png"},
    {"id": 42, "camera_id": "top", "stream": "depth", "file_path": "images/LETTUCE003/.../top_depth.png",
     "size_bytes": 1210554, "archived_at": null, "s3_key": null}
  ]
}
```

(The motion payload is shortened here; it is the full pose shown above.)

## Image files

For each camera in a capture, the camera plugin asks campi for `GET /capture?format=zip` (with
the streams set in the plugin, or campi's default sync group) and saves what comes back into
the capture's folder:

| File | Content |
|---|---|
| `<camera>_<stream>.png` | one per stream. Colour/mono: 8-bit PNG. **Depth: 16-bit single-channel PNG, values in millimetres, 0 = no data** |
| `<camera>_metadata.json` | campi's capture metadata, saved as received |

Streams from one sync group (e.g. `rgb` + `depth` on an OAK camera) come from the same moment;
`synchronized` in the metadata and in the capture item says so. If you need pixel-aligned depth,
check `aligned_to` in the stream metadata.

The metadata file holds what you need to turn pixels into measurements:

| Key | Meaning |
|---|---|
| `capture_time`, `capture_seq` | campi's time (Unix seconds) and frame counter |
| `synchronized`, `sync_group` | whether all streams are from one moment |
| `camera` | camera type, device, pipeline |
| `streams.<name>` | per stream: `kind`, `dtype`, `channels`, `width`, `height`, `shape`, `units`, `range`, `aligned_to`, `undistorted`, `timestamp`, `device_timestamp`, `calibration` (which camera socket's calibration applies) |
| `calibration` | the lens calibration (intrinsics, distortion, and extrinsics between sockets where the camera provides them) |

Calibration is stored **with every capture**, not once per experiment, so each image carries
the calibration that was true when it was taken, even if the camera was swapped or
recalibrated. The metadata JSON is small, and it is never removed by archiving.

Read the images without losing the 16 bits:

```python
import cv2, json
rgb = cv2.imread(".../top_rgb.png", cv2.IMREAD_COLOR)            # BGR, uint8
depth = cv2.imread(".../top_depth.png", cv2.IMREAD_UNCHANGED)    # uint16, mm
meta = json.load(open(".../top_metadata.json"))
```

Don't open depth PNGs with a viewer or library that converts to 8 bits; it will look black or
banded, and the millimetre values will be lost.

## The logbook

The logbook records what the sensors can't: what people did and saw. Write an entry with
**Add note** in the header of every page, or **Add note about this capture** in a capture's
details. The Data page lists the entries of the experiment shown, with filters by category, a
search, and the deleted ones on request.

| Category | For |
|---|---|
| Observation | something noticed: plant health, a reading that looks off |
| Intervention | something done to the crop: dosing, topping up, harvest, pruning |
| Maintenance | work on the platform: replacing or calibrating a probe, cleaning a lens |
| Incident | something went wrong: a failure, a leak, a node offline |
| System | written by HORTIS itself (below) |

Each entry has:

| Column | Meaning |
|---|---|
| `id` | the entry's number |
| `time` | **when it happened** (UTC). Defaults to the moment you save; set it earlier for things written down later ("the pump stopped around 3 am"). Up to 10 minutes in the future |
| `created_at`, `updated_at` | when it was written, and last edited |
| `category` | as above |
| `text` | what happened or what was done, in your words |
| `author` | optional name. HORTIS has no accounts; the page remembers the name per browser |
| `subject` | optional: what it is about, a switch id (`kasa.light`), a sensor node (`nutrino-tankA`), a camera (`camera.top`) or `motion`; the page suggests them, and free text works too |
| `capture_id` | optional: the capture it refers to |
| `experiment_id` | the active experiment when written, unless another (or none) is chosen |
| `source` | `person` or `system` |
| `deleted_at` | set when deleted: deleting hides an entry, **Show deleted** and **Restore** bring it back |
| `history` | JSON list of earlier versions: every edit keeps the version before it (`time`, `category`, `text`, `author`, `subject`, `capture_id`, `experiment_id`, and `until`: when it was replaced) |
| `seq`, `influx_sent` | for cloud sync: a change number, and where the entry was last sent in InfluxDB |

`logbook_photos` has one row per photo: `entry_id`, `time` (added), `file_path` (under the data
folder: `logbook/<YYYYMMDD>/<random>.jpg`), `size_bytes`, `content_type`, `original_name`,
`removed_at` (removing a photo hides it; the file stays), `s3_key` once uploaded. Photos are JPEG,
PNG, WebP, GIF or HEIC, up to 25 MB each and 10 at a time, stored as uploaded. A phone photo
can carry its GPS position in its metadata.

**System entries.** HORTIS writes an entry by itself (category and source `system`, author
`HORTIS`) for events worth seeing next to the data:

- an E-STOP, pressed in HORTIS or on the controller, and the motion controller's alarms (limit
  switch, failed homing) or its watchdog stopping a move, with the routine run if one was going;
- the data drive getting full (warning, then critical);
- the database failing a write or its integrity check, disappearing while HORTIS ran, or being
  replaced at start-up because it couldn't be opened.

The same text is written at most once per 10 minutes. A plugin can write its own with
`ctx.logbook_entry(text)`; see [PLUGINS.md](PLUGINS.md).

**Reading it with the data:**

```python
log = pd.read_sql("SELECT time, category, text, author, subject, capture_id FROM logbook "
                  "WHERE experiment_id = ? AND deleted_at IS NULL ORDER BY time", con, params=("LETTUCE003",))
log["time"] = pd.to_datetime(log.time, utc=True)
```

The Data page exports the logbook as CSV (**CSV**), or as a zip with the CSV and the photos in
their folders (**CSV + photos (zip)**). With cloud sync, entries become InfluxDB points for
annotations on Grafana graphs (see [Logbook in InfluxDB](#logbook-in-influxdb)), and photos are
uploaded to S3.

## Getting data out

### From the Data page

| Button | What you get |
|---|---|
| Experiment row → **Show** | the captures and readings of that experiment on the page |
| Readings → **CSV** (per kind and device) | `readings_<experiment>_<kind>.csv`: one row per reading, payload keys flattened into columns (`position.x`) |
| Readings → **Chart** | a quick plot of any numeric field |
| Experiment row → **Images (zip)** | that experiment's local images with their metadata JSON, in the same folder layout, plus `images.json` |
| **Download all images** | the same for every experiment |
| **Download database** | a consistent copy of `hortis.db` with every experiment, made while recording continues |
| A capture → thumbnails | each image; archived ones open from S3 |
| Logbook → **CSV** / **CSV + photos (zip)** | `logbook_<experiment>.csv` (one row per entry, photos as paths), or a zip with it and the photos |

`images.json` in the zip lists **every** image of the experiment, including archived ones that
aren't in the zip, with `id`, `capture_id`, `time`, `camera_id`, `stream`, `file_path`, `s3_key`
and `archived_at`. Use it to find the S3 copies of archived images.

The database download is the most complete export: it has every table, so it is what to use for
analysis that joins images to sensor values. Open it with Python's `sqlite3`, pandas, DB Browser
for SQLite or the `sqlite3` command.

### Over HTTP

The same exports, for scripts: `GET /api/export/readings.csv?experiment=&kind=&device=&since=&until=`,
`GET /api/export/images.zip?experiment=`, `GET /api/export/database`, plus
`GET /api/readings`, `GET /api/captures?experiment=`, `GET /api/captures/<id>` and
`GET /api/images/<id>` (410 Gone for archived images), `GET /api/logbook?experiment=`,
`GET /api/export/logbook.csv` and `.zip`. See [API.md](API.md).

```bash
curl -o lettuce003.db       http://hortis.local:8000/api/export/database
curl -o lettuce003_env.csv "http://hortis.local:8000/api/export/readings.csv?experiment=LETTUCE003&kind=environment"
```

### Reading the live file directly

You can open `data/hortis.db` read-only while HORTIS runs (WAL mode lets readers and the writer
work together). Don't copy the `.db` file with `cp` while HORTIS runs: recent writes may still
be in the `-wal` file, and the copy can be incomplete. Use **Download database**, a backup, or
`sqlite3 data/hortis.db ".backup copy.db"`.

## Analysis recipes

All of these work on a downloaded database or a backup.

**Readings of one experiment as a table**, one column per node and value:

```python
import json, sqlite3
import pandas as pd

con = sqlite3.connect("hortis.db")
df = pd.read_sql("SELECT time, device_id, payload FROM readings WHERE experiment_id = ? AND kind = ?",
                 con, params=("LETTUCE003", "environment"))
env = pd.json_normalize(df.payload.map(json.loads))
env.insert(0, "node", df.device_id)
env.insert(0, "time", pd.to_datetime(df.time, utc=True))
wide = env.pivot_table(index="time", columns="node", values="temperature_c")   # one column per room
```

Add `AND device_id = 'atmino-room1'` to the query for one node only. Nodes publish at slightly
different moments, so to line them up, resample first: `wide.resample("5min").mean()`.

**Every capture with its sensor values, pose and images:**

```python
caps = pd.read_sql("SELECT capture_id, time, trigger, run_id, location, status FROM capture_events "
                   "WHERE experiment_id = ? ORDER BY time", con, params=("LETTUCE003",))
items = pd.read_sql("SELECT capture_id, provider, payload FROM capture_items WHERE ok = 1", con)
items["payload"] = items.payload.map(json.loads)
env = items[items.provider == "atmino.atmino-room1"].set_index("capture_id").payload.map(lambda p: p["values"])
imgs = pd.read_sql("SELECT capture_id, camera_id, stream, file_path, s3_key, archived_at "
                   "FROM images WHERE experiment_id = ?", con, params=("LETTUCE003",))

for cap in caps.itertuples():
    loc = json.loads(cap.location) if cap.location else {}
    files = imgs[imgs.capture_id == cap.capture_id]
    print(cap.capture_id, loc.get("waypoint"), env.get(cap.capture_id), list(files.file_path))
```

**Was the light on at a given time?** The state at time *t* is the last event at or before *t*:

```python
row = con.execute("SELECT state FROM switch_events WHERE switch_id = ? AND time <= ? "
                  "ORDER BY time DESC LIMIT 1", ("grow_light", "2026-12-16T19:00:00+00:00")).fetchone()
```

ISO times in UTC compare correctly as text, so `time <= ?` works without converting, as long
as the value you pass is also UTC (`+00:00`).

**Daily light hours of a switch:**

```python
ev = pd.read_sql("SELECT time, state FROM switch_events WHERE switch_id = 'grow_light' ORDER BY time", con)
ev["time"] = pd.to_datetime(ev.time, utc=True)
ev["until"] = ev.time.shift(-1).fillna(pd.Timestamp.now(tz="UTC"))
on = ev[ev.state == 1]
hours = ((on.until - on.time).dt.total_seconds() / 3600).groupby(on.time.dt.date).sum()
```

(An on-period that crosses midnight is counted on the day it started.)

**Images of a waypoint over time (growth series):**

```python
q = """SELECT i.time, i.file_path, i.s3_key, i.archived_at FROM images i
       JOIN capture_events c ON c.capture_id = i.capture_id
       WHERE i.experiment_id = ? AND i.camera_id = 'top' AND i.stream = 'rgb'
         AND json_extract(c.location, '$.waypoint') = ? ORDER BY i.time"""
series = pd.read_sql(q, con, params=("LETTUCE003", 3))
```

For archived images, `file_path` no longer exists locally; fetch them from `s3_key` (e.g.
`aws s3 cp s3://... .`), or download the experiment's images before archiving.

## Cloud sync

The **cloud_sync** plugin is optional. It sends copies to two targets, each turned on separately
in its settings:

| Target | What | Use it for |
|---|---|---|
| **InfluxDB 3** | readings and switch events, as time series; one point per capture event and per logbook entry | Grafana dashboards, watching the farm remotely, finding the capture (and images) behind a moment in the data |
| **Amazon S3** | image files and their metadata JSON; logbook photos; a copy of the database every **Database backup** hours (default 24) | off-site copies, freeing space on the Pi (archiving), sharing images |

### How it works

Every **Interval** (default 60 s) the plugin runs one round. For each target and table, it
reads the rows with an `id` greater than the last one sent (`sync_state`), sends up to **Batch
size** (default 200) of them, and records the new position. As a result:

- **Nothing is sent twice**, and nothing is missed. After a network outage, a reboot or a week
  offline, it continues from where it stopped.
- **Catching up is gradual**: at most one batch per table per round, so a long backlog doesn't
  saturate the network or the Pi. The plugin card shows how many rows are waiting.
- **Errors don't lose data.** A failed round doesn't move the position, so it is retried next
  round. The error is shown on the plugin card and in its log.
- Records stay in the local database whether or not they were sent.

Changing an experiment's name or notes after the fact is not re-sent. Sync copies new rows; it
doesn't follow edits.

### InfluxDB mapping

| HORTIS | InfluxDB |
|---|---|
| `readings` row | measurement = `kind` (`environment`, `nutrient_solution`, `pose`); tags `device_id`, `source`, `experiment_id`; fields = the numeric values of the payload, nested keys joined with `.` (`position.x`). `true`/`false` become 1/0; text values are skipped |
| `switch_events` row | measurement `switch`; tags `switch_id`, `source`, `experiment_id`; field `state` (1/0). Unknown states are skipped |
| capture event | measurement `capture`, one point per finished capture (below). Turn off with **Send capture events** |
| logbook entry | measurement `logbook`, one point per entry ([below](#logbook-in-influxdb)). Turn off with **Send logbook entries** |
| time | the row's `time` (UTC); for a capture, when it started |

Example query (InfluxDB 3 SQL):

```sql
SELECT time, temperature_c, humidity_pct FROM environment
WHERE experiment_id = 'LETTUCE003' AND time > now() - INTERVAL '7 days'
```

### Capture events in InfluxDB

Each finished capture becomes one point in the measurement `capture`, so InfluxDB and Grafana
know when captures happened and can lead you to their images:

| | Name | Content |
|---|---|---|
| tag | `experiment_id`, `trigger`, `status` | as in `capture_events`; `status=running` marks a capture interrupted by a restart |
| tag | `run_id`, `waypoint`, `waypoint_name` | routine captures only |
| field | `capture_id` | `"20261216-140002-a1b2c3"`: the key that links to everything else (below) |
| field | `image_count` | integer |
| field | `location.x`, `location.y`, `location.z` | gantry position of a routine capture |
| field | `<provider>.ok` | 1 if that provider answered, 0 if it failed (`camera.top.ok=0`: no image from that camera) |
| field | `<provider>.<key>` | the numeric values each provider returned at that moment: `atmino.atmino-room1.temperature_c`, `nutrino.nutrino-tankA.ph`, `motion.position.x`, `switches.kasa.light` (1/0) |
| field | `image.<camera>_<stream>` | the image's path, `"images/LETTUCE003/20261216/20261216-140002-a1b2c3/top_rgb.png"` |
| field | `image.<camera>_<stream>.id` | the image's id in the database |

The sensor values in a capture point were taken at the same moment as its images, unlike the
`environment` / `nutrient_solution` readings, which are logged every **Log interval**.

A capture is sent once it has finished (its images and values are stored), so a running capture
holds back those after it for a few seconds. One left `running` by a restart is sent after an
hour. When this is first turned on, captures recorded before are sent too, a batch per round.

**Finding the images behind a moment in the data.** In Grafana, show the `capture` points as
annotations on a graph, or list them in a table. In InfluxDB 3 SQL (names with dots need double
quotes):

```sql
SELECT time, waypoint, capture_id, "image.top_rgb", "atmino.atmino-room1.temperature_c"
FROM capture
WHERE experiment_id = 'LETTUCE003' AND time BETWEEN '2026-12-16T14:00:00Z' AND '2026-12-16T15:00:00Z'
ORDER BY time
```

From a capture id or image path:

- **On S3**: the image's key is the path under the S3 prefix:
  `s3://<bucket>/<prefix>/images/LETTUCE003/20261216/20261216-140002-a1b2c3/top_rgb.png`
  (`aws s3 cp` it, or `aws s3 ls` the capture's folder). The metadata with the calibration is next to
  it.
- **On the Pi**: the same path under the data folder, unless the image was archived.
- **In the database**: `capture_id` finds the capture, its provider results and its images
  (`SELECT * FROM images WHERE capture_id = '20261216-140002-a1b2c3'`).

Match the two datasets on `capture_id` + camera + stream, or on the path: they are the same
everywhere. The image id is only meaningful within the database that assigned it.

Grafana gets no clickable image links: the bucket is private, so a link would need HORTIS
reachable, or a link service.

### Logbook in InfluxDB

Each logbook entry becomes a point in the measurement `logbook`, at the time it happened, for
annotations on Grafana graphs ("Replaced the EC probe" right where the EC line jumps):

| | Name | Content |
|---|---|---|
| tag | `entry_id` | the entry's id (keeps two entries at the same moment apart) |
| tag | `category`, `source`, `experiment_id` | |
| field | `text`, `author`, `subject`, `capture_id` | text (empty when not set) |
| field | `photo_count` | integer |
| field | `edited` | 1 if the entry was edited |
| field | `deleted` | 1 for a deleted entry: show only `deleted = 0` |

Entries are sent when written, and again whenever they change (edited, deleted, restored, a photo
added), replacing their point. If an edit moved an entry (another time, category or
experiment), its point at the old place is sent again with `deleted = 1`, so a filter on
`deleted = 0` never shows it twice. For a Grafana annotation query (InfluxDB 3 SQL):

```sql
SELECT time, category, text FROM logbook
WHERE deleted = 0 AND experiment_id = 'LETTUCE003' AND $__timeFilter(time)
```

### S3 layout

```
s3://<bucket>/<prefix>/images/<experiment>/<YYYYMMDD>/<capture_id>/<camera>_<stream>.png
s3://<bucket>/<prefix>/images/<experiment>/<YYYYMMDD>/<capture_id>/<camera>_metadata.json
s3://<bucket>/<prefix>/logbook/<YYYYMMDD>/<file>.jpg
s3://<bucket>/<prefix>/database/hortis-<YYYYMMDD-HHMM>.db
```

Logbook photos are uploaded like images, under the same path as on the Pi, and their
`s3_key` is recorded. A photo removed before it was uploaded stays local only; one removed after
stays on S3. Logbook photos aren't archived.

The image keys are the local `file_path` under the prefix (default `hortis`), so the bucket
mirrors `data/images/`. After uploading an image, the plugin records the full location in the
image's `s3_key` (`s3://my-bucket/hortis/images/...`). The database copies on S3 are
consistent snapshots (like **Download database**) and include `s3_key` for every image sent so
far, so a database copy plus the bucket is a complete off-site record.

S3 database copies are never deleted by HORTIS. Set a lifecycle rule on the `database/` prefix
in S3 if you want old ones removed.

### Credentials

Keys are entered in the plugin's settings and stored as secrets (`config/plugins/cloud_sync/secrets.json`,
mode 600; the page never shows them again). Leave the AWS keys empty to use the Pi's own AWS
configuration (`~/.aws/credentials`). A dedicated IAM user needs only:

- `s3:PutObject` on the bucket's objects, for uploads;
- `s3:GetObject` on the bucket's objects, for viewing archived images through short-lived links
  and for the size check before archiving (the HEAD request is covered by `GetObject`);
- optionally `s3:ListBucket` on the bucket: without it, S3 answers 403 instead of 404 for a
  missing object, so archiving reports "errors" instead of "not uploaded yet".

## Archiving images

Images are what fills the drive. Archiving removes local image files **that are safely on S3**,
one experiment at a time, and keeps everything else.

On the Data page, choose **Archive images** on an experiment's row (or "Archive them" for images
recorded without an experiment). The dialog shows:

- how many images are on this drive and their size;
- how many of those are already uploaded (only these can be archived);
- uploads still waiting, if cloud sync hasn't caught up;
- **Download images first (zip)**, if you want a copy outside S3;
- **Delete N local copies**, which asks for confirmation and then shows progress, with **Stop**.

For each image, before deleting the local file, HORTIS asks S3 for the object at the image's
key (a HEAD request) and compares its size with the local file. It only deletes when the
object exists and the sizes match. Otherwise the image is kept and counted:

| Result | Meaning | What to do |
|---|---|---|
| archived | local file removed, `archived_at` set | nothing |
| not uploaded yet | no S3 copy (or sync hasn't reached it) | wait for cloud sync, then archive again |
| mismatched | S3 copy has a different size | check that object in S3; the local file is kept |
| errors | S3 couldn't be asked (network, permissions) | see the message, fix, run again |

Running it again is always safe; it only looks at images that are still local.

**After archiving:**

- The rows in `images` stay, with `s3_key` and `archived_at`, so captures still list their
  images and analysis queries still find them.
- On the Data page, archived thumbnails load from S3 through a link that is valid for 10
  minutes (`/plugins/cloud_sync/image/<id>`). `/api/images/<id>` answers 410 Gone.
- The `<camera>_metadata.json` files (calibration) stay on the drive.
- **Images (zip)** contains only local images. Its `images.json` still lists the archived ones
  with their S3 keys.

There is no "un-archive" button. To bring images back, copy them from S3 into the same paths
(`aws s3 sync s3://<bucket>/<prefix>/images/LETTUCE003 data/images/LETTUCE003`); they will
show locally again only after their `archived_at` is cleared in the database, which is usually
unnecessary for analysis.

Archiving needs the S3 target turned on with a bucket set; without it the button explains what
to set up.

## Backups and safety

| What | Where | When | Removed |
|---|---|---|---|
| Local database backups | `data/backups/` (or the **Backup folder** in Settings → System) | daily at **Backup time** (03:15); at start-up if the last one is older than 26 h; **Back up now**; before every schema upgrade (`-before-v2`) | daily ones beyond **Keep** (7) are rotated out; the others only when you delete them |
| S3 database copies | `s3://<bucket>/<prefix>/database/` | every **Database backup** hours, with S3 on | never by HORTIS |
| S3 image copies | the bucket | as cloud sync catches up | never by HORTIS |

Backups are made with SQLite's online backup, so they are consistent while HORTIS records,
and each one is checked after it is written. Settings → System → **Database backups** lists them
with Download and Delete. Delete them there to free space; HORTIS keeps working without them,
but the banner reports when no recent daily backup exists. For protection against the data drive
failing, set the backup folder to a different drive.

The health monitor checks the data every minute and shows a banner on every page when:

- free space is low (below **Warn** 10 GB / **Critical** 2 GB). **Recording never stops**; the
  banner suggests setting up cloud sync, or archiving once S3 is ready;
- the database can't be written, or fails its integrity check (at start-up and daily);
- the database file disappeared while HORTIS ran (a new empty one is created at once so
  recording continues), or couldn't be opened at start-up (it is renamed
  `hortis.db.damaged-<time>` and a new one is started);
- the last backup failed, or there has been no daily backup for two days.

Restoring a backup: [Storage and backups → Restoring a backup](guide/storage.md#restoring-a-backup).

## How much space it takes

Rough sizes, so you can plan:

- **Database**: about 1–2 MB a day at the default logging rates, all tables together. A reading
  row is a few hundred bytes; one node at the default 60 s interval stores 1,440 a day. Setting a
  node's interval to 0 (every message, about one per second) stores 86,400 a day, tens of MB.
  Switch events are a handful of rows per switch per day; the motion pose only logs while the
  gantry moves.
- **Images**: by far the largest. Multiply waypoints × captures per day × size per capture. One
  RGB-D capture (an RGB PNG of a few MB plus a 16-bit depth PNG of one or two MB) is roughly
  2–5 MB, so 3 waypoints every hour is about 150–350 MB a day, 1–2.5 GB a week.

The Storage panel in Settings → System shows the current split (images, database, backups,
other) and the free space. The banner estimates how many days are left at the last week's image
rate.

## Life of a record

An image, from capture to cloud:

1. A routine reaches waypoint 3 and starts capture `20261216-140002-a1b2c3`, tagged with the
   active experiment `LETTUCE003`.
2. The camera plugin gets the synchronised streams from campi and writes
   `images/LETTUCE003/20261216/20261216-140002-a1b2c3/top_rgb.png`, `top_depth.png` and
   `top_metadata.json`. It adds two rows to `images`; at the same moment the other providers
   store switch states, sensor values and the pose in `capture_items`.
3. Within a minute or so, cloud sync sends the capture to InfluxDB as a `capture` point (with its
   capture id, the image paths and the values taken with it), and uploads both PNGs and the metadata to
   `s3://<bucket>/hortis/images/LETTUCE003/...` and sets each image's `s3_key`.
4. At 03:15 the night's backup includes those rows. With S3 on, the next database copy to S3 does
   too.
5. Weeks later, the drive fills up and the banner suggests archiving. **Archive images** on
   LETTUCE003 checks each PNG on S3, deletes the local file, and sets `archived_at`. The rows,
   the metadata JSON and the sensor values stay on the Pi.
6. For analysis, you download the database and fetch the images from S3 with their `s3_key`.

A reading follows a shorter path: stored in `readings` → sent to InfluxDB on the next round →
included in backups. It is never removed automatically.

## Questions

**Can I delete an experiment?** Not from the page. Records are tagged, not owned, and deleting
them is rarely what you want on a research platform. To remove data, archive its images, or
delete rows yourself with `sqlite3` while HORTIS is stopped (back up first).

**I forgot to start an experiment. Can I re-tag records?** Yes, with SQL, while HORTIS is
stopped. For example, to move everything recorded without an experiment since a date:

```sql
UPDATE readings       SET experiment_id = 'LETTUCE003' WHERE experiment_id IS NULL AND time >= '2026-12-01';
UPDATE switch_events  SET experiment_id = 'LETTUCE003' WHERE experiment_id IS NULL AND time >= '2026-12-01';
UPDATE capture_events SET experiment_id = 'LETTUCE003' WHERE experiment_id IS NULL AND time >= '2026-12-01';
UPDATE images         SET experiment_id = 'LETTUCE003' WHERE experiment_id IS NULL AND time >= '2026-12-01';
```

The image files stay in `images/no_experiment/...`; their `file_path` still points there, which
is fine. Rows already sent to InfluxDB keep their old tag there.

**My single atmino's old readings say `atmino`. Can they carry its new hostname?** Yes, with
SQL while HORTIS is stopped (back up first), once the node runs the new firmware:

```sql
UPDATE readings SET device_id = 'atmino-room1' WHERE kind = 'environment' AND device_id = 'atmino';
```

Then remove the `atmino` row from the plugin's Nodes list. Capture items keep the provider
name `atmino`; InfluxDB keeps the old tag on points already sent.

**Two experiments at once?** One is active at a time. If two trials share the platform, use one
experiment and describe the treatments in its description, or tell them apart by waypoint
(`location`) or switch in analysis.

**Is the MQTT data stored if HORTIS is off?** No. The nodes publish live and HORTIS stores what
it receives. Readings resume when it starts again; there will be a gap.

**Is the database ever sent anywhere I didn't set up?** No. Data leaves the Pi only through the
targets you turn on in cloud_sync, and through downloads you make.
