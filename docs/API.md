# HTTP API

Everything the web pages do is available over HTTP. Bodies and replies are JSON. Errors are
`{"error": "...", ...}` with a status code:

| Status | Meaning |
|---|---|
| 400 | invalid input (`errors: {field: message}` for settings) |
| 404 | unknown plugin, switch, capture, ... |
| 409 | not possible right now (plugin not running, requirement missing, switch not answering, busy) |
| 500 | a plugin endpoint failed (see Settings → Log) |

There is no authentication: keep HORTIS on a trusted network. Examples use
`H=http://hortis.local` (port 80 with the service, 5000 when started by hand).

**Contents:** [Overview](#overview) · [Switches](#switches) · [Experiments](#experiments) ·
[Captures and images](#captures-and-images) · [Readings and exports](#readings-and-exports) ·
[Plugins](#plugins) · [Built-in plugin endpoints](#built-in-plugin-endpoints) ·
[System](#system) · [Live events](#live-events-socketio)

## Overview

| Endpoint | |
|---|---|
| `GET /api/state` | site name, version, MQTT state, active experiment, plugins, switches, last capture, row counts |
| `GET /api/events/last?topic=switches` | the last message on a topic (or `?prefix=plugin.motion.`) |

## Switches

| Endpoint | Body | |
|---|---|---|
| `GET /api/switches` | | every switch, including those whose plugin is off (`available: false`) |
| `GET /api/switches/<id>` | | one switch |
| `POST /api/switches/<id>` | `{"on": true}` | switch now. In auto mode this holds until the schedule's next change (`override`). 409 if the device doesn't answer |
| `POST /api/switches/<id>/mode` | `{"mode": "auto"}` | `manual` or `auto`; clears any override |
| `POST /api/switches/<id>/schedule` | `{"schedule": [blocks]}` | replace the schedule (validated; 409 with the reason) |
| `DELETE /api/switches/<id>/override` | | resume the schedule now |
| `GET /api/switches/<id>/history?hours=48` | | logged changes |

A switch:

```json
{"id": "kasa.pump", "name": "Reservoir pump", "kind": "pump", "owner": "kasa", "available": true,
 "state": false, "online": true, "error": null, "changed_at": "2026-12-09T19:00:00-05:00",
 "mode": "auto", "schedule": [{"days": ["Monday", "..."], "start": "00:00", "end": "24:00", "every_min": 60, "on_min": 15}],
 "override": null, "scheduled_state": false, "next_change": "2026-12-09T20:00:00", "on_minutes_today": 360}
```

Schedule blocks: `days` (English names), `start`/`end` `HH:MM` (end may be `24:00`; an end
before the start runs overnight), optional `every_min` + `on_min` for a cycle inside the window.

```bash
curl -X POST $H/api/switches/kasa.light/schedule -H 'Content-Type: application/json' \
  -d '{"schedule": [{"days": ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"], "start": "06:00", "end": "22:00"}]}'
curl -X POST $H/api/switches/kasa.light/mode -H 'Content-Type: application/json' -d '{"mode": "auto"}'
```

## Experiments

| Endpoint | Body | |
|---|---|---|
| `GET /api/experiments` | | all experiments with capture/image/reading counts, and `active` |
| `POST /api/experiments` | `{"experiment_id": "LETTUCE003", "name": "", "crop": "", "description": "", "activate": true}` | create (201) |
| `POST /api/experiments/<id>` | `{"notes": "..."}` | update name, description, crop, notes, start/end time |
| `POST /api/experiments/active` | `{"experiment_id": "LETTUCE003"}` or `null` | make active (or none) |
| `POST /api/experiments/<id>/end` | | set the end time; deactivates it if active |

## Captures and images

| Endpoint | |
|---|---|
| `POST /api/capture` | run a capture event now (`{"notes": "...", "location": {...}}` optional). Blocks until done; 409 if one is running. Returns `capture_id`, `status`, per-provider `items` and the `images` saved |
| `GET /api/captures?experiment=&limit=50` | recent capture events |
| `GET /api/captures/<capture_id>` | one capture with its items and images |
| `GET /api/images/<image_id>` | the image file |

```python
import requests
r = requests.post("http://hortis.local/api/capture", json={"notes": "after transplant"}).json()
print(r["status"], [i["file_path"] for i in r["images"]])
```

## Readings and exports

| Endpoint | |
|---|---|
| `GET /api/readings?experiment=&kind=&device=&since=&until=&limit=1000` | readings, oldest first (times: ISO, UTC) |
| `GET /api/readings/kinds?experiment=` | which kinds/devices have readings, with counts |
| `GET /api/export/readings.csv?experiment=&kind=&device=` | CSV, one column per payload value (`position.x` for nested values) |
| `GET /api/export/database` | a consistent copy of the SQLite database |
| `GET /api/export/images.zip?experiment=` | the images (and campi metadata) of an experiment, with `images.json` |

```python
import pandas as pd
df = pd.read_csv("http://hortis.local/api/export/readings.csv?experiment=LETTUCE003&kind=environment",
                 parse_dates=["time"])
```

## Plugins

| Endpoint | Body | |
|---|---|---|
| `GET /api/plugins` | | all plugins: name, title, category, source, enabled, state, error, load_error |
| `GET /api/plugins/<name>` | | plus settings, settings spec, which secrets are set, requirements, `install` (see below), status, routes |
| `POST /api/plugins/<name>` | `{"settings": {...}, "secrets": {...}}` | any subset; validated as a whole (400 with `errors`). Live settings apply in place, others restart the plugin. An empty secret keeps the stored one. |
| `POST /api/plugins/<name>/enable` / `disable` / `restart` | | 409 with `requirements` if something required is missing |
| `POST /api/plugins/<name>/move` | `{"position": 0}` | dashboard order |
| `POST /api/plugins/rescan` | | find new plugins, retry failed ones |
| `POST /api/plugins/<name>/install` | `{"action": "Install / update"}` | run the plugin's install script (202 with the job). 409: another install is running, the action uninstalls an enabled plugin, the script needs root without passwordless sudo, or `HORTIS_WEB_INSTALL=0` (the error gives the command to run by hand) |
| `GET /api/plugins/<name>/install?after=N` | | actions, capability, `restart_needed`, and the last job: `state` (running, succeeded, failed), `exit_code`, `log` lines after line N, `line_count`. Poll it while `state` is running |
| `GET /plugins/<name>/panel.js` | | the plugin's panel script |
| `/plugins/<name>/...` | | the plugin's own endpoints |

## Built-in plugin endpoints

**motion**

| Endpoint | Body |
|---|---|
| `GET /plugins/motion/state` | connection, pose, controller info, current job, events, limits, routine |
| `POST /plugins/motion/connect`, `/disconnect` | |
| `POST /plugins/motion/enable` | `{"on": true}` |
| `POST /plugins/motion/home` | `{"joints": ["z"]}` (omit for all) |
| `POST /plugins/motion/move` | `{"x": 100, "y": 50, "z": 0, "speed": 0.5}` any subset; 400 outside the workspace |
| `POST /plugins/motion/jog` | `{"axis": "x", "delta": -10}` |
| `POST /plugins/motion/stop`, `/estop`, `/clear_alarm` | |
| `POST /plugins/motion/set_position` | `{"x": 0}` |
| `POST /plugins/motion/routine/run`, `/routine/abort` | |

Home, move, jog and routines run as a background *job* (one at a time; 409 while busy) and
return `{"ok": true, "job": {...}}` at once. Follow them with `GET /state` or the
`plugin.motion.job` event.

**nutrino**: `POST /plugins/nutrino/command {"command": "calph" | "calec" | "cancel"}`,
`GET /plugins/nutrino/messages`.

**kasa**: `GET /plugins/kasa/discover`.

**camera**: `GET /plugins/camera/cameras`.

**cloud_sync**: `POST /plugins/cloud_sync/sync_now`.

## System

| Endpoint | |
|---|---|
| `GET /api/system` | system settings and spec, which secrets are set, host info, folders |
| `POST /api/system` | `{"settings": {"mqtt_host": "192.168.1.20"}, "secrets": {"mqtt_password": "..."}}` |
| `GET /api/system/serial_ports` | serial ports |
| `GET /api/system/wifi?scan=1` | current network, and nearby ones with `scan` |
| `POST /api/system/wifi` | `{"ssid": "...", "password": "..."}` |
| `POST /api/system/reboot` | 202, or 409 if sudo needs a password |
| `POST /api/system/restart` | restart HORTIS (202). Only when it runs under systemd (409 otherwise): it exits cleanly and systemd starts it again |
| `GET /api/mqtt` | broker connection state and subscriptions |
| `GET /api/logs?after=<seq>&level=WARNING` | recent log lines |

## Live events (Socket.IO)

Connect with any Socket.IO 4 client and listen for the single event `hortis`:
`{"topic": "...", "data": ..., "time": <unix s>}`.

| Topic | Data |
|---|---|
| `switches` | `{"switch": {...}}` (a switch changed) or `{"removed": id}` |
| `capture` | a capture event finished (summary) |
| `experiment` | `{"active": {...} or null}` |
| `mqtt` | broker connection state |
| `plugins` | a plugin's summary after enable/disable/start/failure |
| `plugin.<name>.status` | the plugin's `status()`, when it changes |
| `plugin.<name>.settings` | its new settings after a change |
| `plugin.<name>.install` | an install started or finished (the job, with its log) |
| `plugin.motion.pose` | pose ~5 Hz: state, alarm, position, velocity, homed, switches |
| `plugin.motion.job` / `.routine` / `.event` | motion jobs, routine runs, controller events |
| `plugin.atmino.data`, `plugin.nutrino.data` | each sensor message: `{"values", "time", "topic"}` |
| `plugin.nutrino.message` | calibration status text from the node |

```python
import socketio                                  # pip install "python-socketio[client]"
sio = socketio.Client()
sio.on("hortis", lambda m: print(m["topic"], m["data"]) if m["topic"].startswith("plugin.atmino") else None)
sio.connect("http://hortis.local")
sio.wait()
```
