# Moving from chip_interface

HORTIS keeps chip_interface's idea (a Flask interface with plugins for each part of the
platform) and rebuilds the structure. This page lists what changed, how the old pieces map to
the new ones, and how to move a running platform across.

## Moving a platform across

1. Install HORTIS next to chip_interface ([Install](getting-started/install.md)).
2. Stop chip_interface: `sudo systemctl disable --now chip_interface`.
3. Preview, then import the old settings:
   ```bash
   cd ~/repo/hortis_interface
   python scripts/migrate_chip_config.py ~/repo/chip_interface/config           # preview
   python scripts/migrate_chip_config.py ~/repo/chip_interface/config --write   # apply
   ```
   This brings across the MQTT broker and topics, every Kasa plug with its schedule and auto
   mode, the motion port, workspace, waypoints and routine schedule, and the camera server.
4. Start HORTIS and check each page. In particular:
   - **Switches**: a pump with 24+ hourly blocks can become one *cycle* block
     ("start 00:00, end 24:00, 15 min every 60 min"): Edit schedule → Start from a preset.
   - **Motion platform**: the old firmware's text protocol (`move x,...`) is replaced by the
     kiichigo firmware. Flash it and go through its power-up checklist (units, directions,
     homing) before running routines. Speeds now come from the firmware's joint limits; the
     panel's Speed setting is a fraction of them.
   - **Data**: create the experiment you were running (the script prints its id).
5. Keep the old database (`data/*.db` in chip_interface) for the data recorded before the
   move; its tables differ from HORTIS's and it isn't converted.

## What maps to what

| chip_interface | HORTIS |
|---|---|
| `panels.json` + one config JSON per panel with `label/type/value_type/set_to` | `PluginDefinition.settings` specs in code; values only in `config/plugins/<name>/settings.json` |
| `plugins/__init__.py` hooks: `register_serial_sockets`, `register_mqtt_sockets`, `register_control_scheduler_sockets`, `load_routine`, `reload_routine` | one `Plugin` class: `start`, `stop`, `status`, `settings_changed`, `register_routes`, with `self.ctx` |
| module globals in each plugin | instance attributes; nothing global |
| `reload_plugins()` reloading every plugin on any change | only the changed plugin restarts, and only for non-live settings |
| `/configuration/<panel>` form with per-type parsing in `app.py` | forms generated from specs; validated in one place |
| `kasa_plug.py` + `platform_control.py` (scheduler calling the kasa plugin over HTTP) | `kasa` plugin provides switches; the core switch service does schedules, overrides, polling, logging |
| `ControlScheduler` (per-plug threads, 30 s loop) | `SwitchService` engine (1 s tick, shared I/O pool) |
| one `mqttBridge` per device, broker settings repeated per plugin | one `MqttHub`; broker in Settings → System |
| `atmino.py`, `nutrino.py` (copy-paste of each other), one node each | `MqttSensorPlugin` base, any number of nodes per plugin (topic `atmino/<hostname>/sensor_out`); `atmino` is 20 lines, `nutrino` adds calibration |
| `spatial.py` + `gantry_planner.py` + text serial protocol | `motion` plugin on `kiichigo.Controller` (binary protocol, firmware-side limits and homing) |
| `routine_coordinator.RoutineHandler` | `schedule.expand_triggers` / `due_trigger` + the motion plugin's scheduler (same `"06:00-21:00;60"` format) |
| `capture_registry` (global dict of callbacks) + capture logging inside `spatial.py` | `CaptureService`: parallel providers with timeouts, stored as capture events + items + images |
| `request_frame(/lossless_frame)` | campi's `/capture` data API: synchronised streams + calibration metadata |
| `experiments.py` (experiments, downloads, cloud sync) | experiments in the core (Data page); cloud sync is its own optional plugin |
| `pi_data_storage_handler` submodule, several tables per data type | `core/database.py`: `readings`, `switch_events`, `capture_events`, `capture_items`, `images` |
| per-device Socket.IO events (`atmino_mqtt_update`, `pump_control_update`) | one `hortis` event with topics |
| eventlet + monkey patching, gunicorn as root on port 80 | threading mode, no monkey patching; systemd service as `pi` with `CAP_NET_BIND_SERVICE` |
| Wi-Fi/reboot via `sudo` (can hang waiting for a password) | `sudo -n` (fails fast with a clear message) |
| jQuery-style scripts per panel | `hortis.js` + one `panel.js` per plugin, `hortis.registerPanel` |

## Behaviour changes to know about

- **Manual switching in auto mode** used to be undone within 30 s by the scheduler. Now it's
  an override held until the schedule's next change, shown on the page with a "Resume
  schedule" button.
- **Changing the active experiment** no longer restarts plugins.
- **Data logging** of sensors is throttled per plugin (`log_interval_s`, default 60 s) instead
  of logging every changed message; capture events always take the latest value.
- **Routine captures** record the gantry's actual position and the waypoint number in the
  capture's `location`, and all captures of one run share a `run_id`.
- **New plugins start disabled.** Enable them in Settings → Plugins.
