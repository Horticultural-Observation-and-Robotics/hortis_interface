# Architecture

How HORTIS is put together, for anyone changing the code. For writing plugins only, read
[PLUGINS.md](PLUGINS.md); for the HTTP API, [API.md](API.md).

**Contents:** [Overview](#overview) · [The platform object](#the-platform-object) ·
[Core services](#core-services) · [Plugins](#plugins) · [Web layer](#web-layer) ·
[Threads](#threads) · [Data model](#data-model) · [Design decisions](#design-decisions) ·
[Invariants](#invariants) · [Cookbook](#cookbook)

## Overview

```
                 browser (dashboard, switches, data, settings, plugin pages)
                    │  HTTP: pages + JSON API            ▲ Socket.IO: one "hortis" event,
                    ▼                                    │ {topic, data, time}
 ┌──────────────── hortis/web ────────────────────────────────────────────────┐
 │  pages.py  api.py  /plugins/<name>/... dispatch        events → socketio    │
 └────────────────────────────┬────────────────────────────────────────────────┘
                              │ platform.<service>
 ┌────────────────────────── hortis/core (Platform) ──────────────────────────┐
 │  plugins      switches      capture      experiments     mqtt      events   │
 │  (manager)    (engine)      (events)     (active id)     (hub)     (bus)    │
 │      │            │             │             │             │               │
 │      │            └─────────────┴──────┬──────┘             │               │
 │      │                             database (SQLite, WAL)    │               │
 └──────┼───────────────────────────────────────────────────────┼──────────────┘
        │ Context (hortis/plugin_api.py)                         │ one broker connection
 ┌──────▼───────────────────────────────────────────────────────▼──────────────┐
 │ kasa      atmino   nutrino    motion             camera        cloud_sync    │
 │ (asyncio) (MQTT)   (MQTT)     (kiichigo serial)  (campi HTTP)  (Influx, S3)  │
 └────┬─────────┬────────┬───────────┬──────────────────┬─────────────┬────────┘
      ▼         ▼        ▼           ▼                  ▼             ▼
   smart     atmino   nutrino    kiichigo board      campi Pi     the cloud
   plugs     Pico W   Pico W     (Pico 2, steppers)  (camera)
```

Three layers, each only calling the one below:

1. **web**: HTTP and Socket.IO. No logic beyond parsing requests and choosing status codes.
2. **core**: the services. No Flask imports except where an API needs the request object
   (plugin routes run inside Flask requests).
3. **plugins**: hardware and integrations. They only see `hortis.plugin_api`.

## The platform object

`core/platform.py` builds every service and wires them together:

```python
platform = Platform(config_dir, data_dir)
platform.start()        # MQTT, switch engine, discover + start enabled plugins
platform.stop()         # plugins (reverse order), switch engine, MQTT
```

There are no module-level globals anywhere: the web layer finds the platform in
`app.extensions["hortis"]`, plugins reach it through their `Context`. Tests create several
platforms in temporary folders.

## Core services

### Settings specs (`core/settings.py`)

A setting is declared once: `{"type": "int", "default": 5, "min": 1, "live": True, ...}`.
From that:

- the server validates and coerces input (`validate`), rejecting the whole change on any error
  (`{field: message}` comes back to the form);
- stored files that no longer match (a plugin update changed a type) fall back to defaults
  with a warning, never a crash (`load_stored`);
- the browser draws the form (`hortis.settingsForm` in `static/js/hortis.js`), including
  tables for `list` settings with `fields`.

Values are stored as plain JSON (`{"port": "/dev/ttyACM0"}`), without the UI metadata that
chip_interface mixed in (`label/type/set_to`).

### Plugin manager (`core/plugin_manager.py`)

Discovery → definition checks → settings load → enable → instance → routes → `start()`.
Disabling calls `stop()`, then `Context._shutdown()`, which stops the plugin's threads and
undoes every registration (switches, capture providers, MQTT subscriptions). Plugins can't leak
resources across restarts, which was the main source of bugs in chip_interface's
`reload_routine` functions.

Settings changes: if every changed setting is `live`, the running instance gets
`settings_changed(names)`; otherwise the plugin is restarted with a fresh instance. A
`plugin.<name>.settings` event tells open pages.

Plugin routes are **dispatched**, not registered as Flask blueprints:
`/plugins/<name>/<path>` looks up the running instance's `Routes` (a werkzeug `Map`). Flask
can't add blueprints after the first request, and this way a plugin's endpoints appear and
disappear with it.

A status thread calls every running plugin's `status()` every 2 s and publishes
`plugin.<name>.status` when it changed.

**Install scripts** (`core/installer.py`): a plugin's `install_script` runs from the Settings
page as a background job: one at a time, output kept (3000 lines) and polled by the page,
30-minute limit. Scripts run as the server's user unless the plugin sets `install_needs_root`
(then `sudo -n`). The environment carries `HORTIS_DIR`, `HORTIS_VENV`, `HORTIS_USER`;
`scripts/plugin_lib.sh` recomputes them when sudo has stripped them and always runs pip/git as
the venv's owner. When a successful install touched packages already in `sys.modules`, the
record gets `restart_needed`; `POST /api/system/restart` then exits under systemd
(`Restart=always` starts it again). `scripts/install.sh` calls the same plugin scripts, so the
command line and the buttons can't drift apart.

### Switch service (`core/switches.py`) and schedules (`core/schedule.py`)

A switch is anything with `read()` and `write(on)`. The service owns everything else:

```
          ┌─────────────── tick() every 1 s ───────────────┐
          │ for each switch (not busy):                     │
          │   want = override.state  if override active     │
          │        = is_on(schedule) if mode == auto        │
          │        = None            if manual              │
          │   want ≠ commanded              → write          │
          │   state ≠ want, retry_s passed  → write again    │
          │   poll due (poll_s)             → read           │
          └────────────── I/O in a 4-thread pool ───────────┘
```

- one I/O call per switch at a time (`busy`), so a dead plug can't pile up calls;
- manual commands go through the same pool and wait for the result (10 s);
- an override is `{state, until}` where `until` is the schedule's next change: the engine
  drops it once passed;
- every observed or commanded change is logged in `switch_events` with its source.

`schedule.py` is pure: `is_on(blocks, datetime)`, `next_change`, `expand_triggers`,
`due_trigger`. Local naive datetimes, minute resolution for `next_change`. The browser has a
mirror of `is_on` in `hortis.js` to draw the strips; keep the two in step.

### Capture service (`core/capture.py`)

`capture(trigger, location, run_id)` creates the `capture_events` row, runs every provider in
a thread pool **in parallel** (each with its own timeout measured from the start), stores each
result in `capture_items`, and sets the status (`ok`, `partial`, `failed`). One capture at a
time (a lock). Providers that save files get `request.image_dir` and record each file with
`request.add_image(...)`.

Built-in providers: `switches` (core), `atmino.<node>`, `nutrino.<node>` (one per sensor node;
just `atmino` / `nutrino` for a node on older firmware), `motion` (pose), `camera.<key>`
per campi server.

### Database (`core/database.py`)

One SQLite file in WAL mode; each call opens its own connection, so any thread may call any
method and readers never block writers. JSON payloads are stored as text; NaN becomes null.
Times are UTC ISO strings. `rows_after(table, id)` + `sync_state` give incremental reads for
cloud sync. Schema: see [Data model](#data-model).

### Health monitor and backups (`core/health.py`, `core/backups.py`)

`HealthMonitor` runs every minute (and at once when plugins or cloud sync settings change):
free space on the data drive against `disk_warn_gb` / `disk_critical_gb`, a heartbeat write,
`PRAGMA quick_check` at start-up and daily, a recreated or moved-aside database, backup
failures. Issues go to the `health` event and `GET /api/health`; `hortis.drawHealth` in
`hortis.js` draws them as the banner on every page. Nothing in the monitor ever stops
recording: low disk only warns, and the advice depends on whether cloud sync with S3 is set up.

`BackupService` copies the database daily (`backup_time`) with SQLite's online backup API into
a `.part` file, renames it when complete, checks it, and keeps the newest `backup_keep` daily
copies. `Database` calls it (`before_migrate`) before upgrading an existing file's schema.

`Database` also heals two failures: a file deleted while running is recreated on the next call
(stale `-wal`/`-shm` files are removed first, they belong to the deleted database), and a file
that can't be opened at start-up is renamed `hortis.db.damaged-<time>` and replaced. Both are
reported by the monitor.

### Experiments (`core/experiments.py`)

The active experiment id lives in system settings. Records are tagged at write time by asking
`experiments.active_id()`, so switching experiments restarts nothing.

### Logbook (`core/logbook.py`)

`LogbookService` validates and stores entries (what people did and saw, and system events), keeps
the version before each edit in the entry's `history`, hides rather than deletes, and stores
photos under `data/logbook/<day>/`. Photo files are written before the entry: if one fails (too
large, empty), nothing is kept. `system(text, subject)` is for HORTIS's own entries: it never
raises (whatever reports to it must keep working) and drops the same text within 10 minutes.
Writers: the health monitor (disk, database issues when they appear or get worse), and plugins
through `ctx.logbook_entry()` (the motion plugin's E-STOP and alarms). Every change bumps the
entry's `seq` (a table-wide change counter), which cloud sync follows to re-send edited
entries.

### MQTT hub (`core/mqtt.py`)

One paho client (callback API v2) with `connect_async` + `loop_start`, automatic reconnects,
resubscription on connect, topic-wildcard dispatch. Payloads are decoded once (JSON, text or
bytes). Configured from system settings; reconfigured when they change.

### Event bus (`core/events.py`)

`emit(topic, data)` calls in-process listeners and sends one Socket.IO message. It keeps the
last message per topic (`remember=True`) for late pages (`GET /api/events/last`). Topic
conventions: `switches`, `capture`, `experiment`, `mqtt`, `plugins`, `system`,
`plugin.<name>.<topic>`.

## Plugins

See [PLUGINS.md](PLUGINS.md) for the API. Built-in plugins worth reading as examples:

| Plugin | Shows how to |
|---|---|
| `virtual_switches` | provide switches (the smallest plugin) |
| `atmino` | build on `MqttSensorPlugin`: any number of sensor nodes in 20 lines |
| `nutrino` | extend `MqttSensorPlugin` with per-node commands, settings, routes and a panel |
| `kasa` | wrap an asyncio library: one event loop thread for the plugin's lifetime |
| `camera` | a capture provider that saves files; several devices from one `list` setting |
| `motion` | a stateful device with a reconnect watchdog, background jobs, a scheduled routine, a full page |
| `cloud_sync` | read the database incrementally, optional requirements, `ctx.every` with a live interval |

### The motion plugin in more detail

```
 connection watch (2 s)    connect when wanted; reconnect if STATUS frames stop for 2 s
 pose publisher (0.2 s)    plugin.motion.pose event; `pose` readings at log_interval_s
 routine scheduler (5 s)   due_trigger(times, last_check, now) → run_job("routine")
 job thread (one at a time)
     home / move / jog / routine
     moves: minimum-jerk setpoints streamed with Controller.stream(); the trajectory
     function raises Abort when stop/abort is requested, then STOP(drain=False)
```

`kiichigo.Controller.move_to()` isn't used because it can't be interrupted from another thread:
a STOP sent while it streams is followed by more setpoints, which restart the motion. Streaming
our own trajectory and raising inside it ends the stream at the next setpoint.

E-STOP and Stop bypass the job queue and go straight to the controller (its `_send` is
locked; ACKs are matched by command id).

## Web layer

- `web/pages.py`: server-rendered shells (`templates/*.html`), one per page. The navigation
  lists running plugins with `page=True`.
- `web/api.py`: the JSON API ([API.md](API.md)), error handlers mapping service exceptions
  to status codes, plugin route dispatch, `panel.js` serving.
- `static/js/hortis.js`: shared browser code: fetch wrapper, Socket.IO topic dispatch,
  DOM builder, settings forms, schedule strips, plugin panel mounting.
- `static/js/<page>.js`: one script per page.
- `static/css/hortis.css`: one stylesheet; plugin panels reuse its classes.
- `static/vendor/`: Socket.IO client and fonts, bundled so the interface works on a LAN without
  internet.

The server runs Flask-SocketIO in `threading` mode on Werkzeug (`socketio.run`, with
`allow_unsafe_werkzeug`). That suits one platform on a LAN with a handful of viewers. eventlet
(used by chip_interface) is no longer needed: nothing monkey-patches the standard library, so
pyserial, paho and asyncio behave normally.

## Threads

| Thread | Owner | Period |
|---|---|---|
| Werkzeug request threads | web | per request |
| `switch-engine` + `switch-io` pool (4) | switches | 1 s |
| `plugin-status` | plugin manager | 2 s |
| `capture` pool (8) | capture | per capture |
| `install-<plugin>` | installer | per install job |
| `health` | health monitor | 60 s |
| `backups` | backup service | 30 s (runs the daily backup at its time) |
| paho network loop | mqtt | continuous |
| `<plugin>:<name>` | each plugin via `ctx.every` / `ctx.spawn` | plugin-defined |
| `kiichigo-reader` | kiichigo.Controller | continuous |

MQTT callbacks run on the paho thread: keep them short (store, emit, maybe insert a row).

## Data model

What each column holds, payload formats, image files and the sync/archive flow, with
analysis examples: [DATA.md](DATA.md).

```
experiments (experiment_id PK, name, description, crop, start_time, end_time, notes, created_at)
readings       (id, time, experiment_id, source, device_id, kind, payload JSON)
switch_events  (id, time, experiment_id, switch_id, state 0/1/NULL, source, detail)
capture_events (id, capture_id UNIQUE, time, experiment_id, trigger, run_id, location JSON, status, notes)
capture_items  (id, capture_id → capture_events, provider, ok, payload JSON, error)
images         (id, capture_id → capture_events, time, experiment_id, camera_id, stream,
                file_path (relative to the data dir), size_bytes, meta JSON,
                s3_key (s3://bucket/key once uploaded), archived_at (local file removed))
logbook        (id, time, created_at, updated_at, experiment_id, category, text, author, subject,
                capture_id, source person/system, deleted_at, history JSON, seq, influx_sent JSON)
logbook_photos (id, entry_id → logbook, time, file_path, size_bytes, content_type, original_name,
                removed_at, s3_key)
sync_state     (target, tbl, last_id, updated_at)
meta           (key, value)       schema_version (3), heartbeat
```

Reading kinds in use: `environment` (atmino), `nutrient_solution` (nutrino), `pose` (motion).
`device_id` tells nodes of one kind apart: the node's hostname for atmino and nutrino.
`switch_events.source`: `startup`, `manual`, `schedule`, `override`, `external`, `mode`,
`plugin:<name>`.

Compared to chip_interface: one `readings` table replaces `sensor_continuous`,
`pose_continuous` and `scheduled_events_continuous`; `capture_items` replaces the per-type
`*_events` tables (the payload is JSON either way), so a new kind of data needs no schema
change.

## Design decisions

| Decision | Why |
|---|---|
| Plugin API modelled on campi's (`PluginDefinition`, `ctx`, specs, `panel.js`) | One mental model across the platform's software; campi's design had already proven itself. |
| Switches as a core service, plugs as plugins | Schedules, overrides and logging are the same for every kind of output; only the I/O differs. |
| Capture providers instead of hard-coded logging in the motion plugin | Any plugin can contribute to captures; manual and scheduled captures use the same path. |
| One MQTT connection | One place to configure the broker; no duplicated connect/reconnect code. |
| One Socket.IO event with topics | Easier to debug (`hortis.debug = true`), no per-device event names to keep in sync. |
| Stored values without UI metadata | Specs live in code; files stay readable and safe to edit by hand. |
| Vanilla JS, no build step | Edit and reload on the Pi; nothing to compile. |

## Invariants

Keep these true when changing the code:

1. Plugins only import `hortis.plugin_api` (and the standard library / their own
   dependencies). Anything they need from the core goes through `Context`.
2. Everything a plugin registers through `ctx` is undone in `Context._shutdown()`.
3. `status()` and plugin routes never block on hardware for long: they read cached state.
4. All hardware I/O for switches goes through the switch service's pool.
5. Times stored in the database are UTC; schedules use local time.
6. `schedule.is_on` (Python) and `hortis.isOn` (JS) give the same answer.
7. A settings change is validated completely before anything is stored or applied.
8. Secrets never leave the server: APIs return only whether each is set.

## Cookbook

**Add a system setting.** Add it to `SYSTEM_SPEC` in `core/system.py`; react to it in
`Platform._system_changed`. The Settings page draws it.

**Add an API endpoint.** Add a route in `web/api.py` calling a service method; raise the
service's error type for expected failures (they're mapped to 400/404/409).

**Add a reading kind or capture data.** Nothing in the core: `ctx.record(kind, payload)` /
`ctx.register_capture_provider(fn)` in the plugin.

**Add a switch type.** A plugin with a `Switch` subclass (see `virtual_switches`).

**Change the database schema.** Change `SCHEMA` (used for new files), bump `SCHEMA_VERSION`,
and add the SQL that upgrades existing files to `MIGRATIONS[new_version]`. Existing files are
backed up (`…-before-vN.db`) before the upgrade runs.
