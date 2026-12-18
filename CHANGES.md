# Changes

## 1.1.1 (2026-12-17)

A bug fix. Nothing to do when updating.

- **Fixed:** two health checks running at the same time (the background one and one from the web
  page) could return before the logbook entry about a problem was written, so it appeared a
  moment later. Checks now run one at a time. This also made one of the automatic tests fail
  now and then.

## 1.1.0 (2026-12-17)

**Explicit versions of the projects HORTIS works with.** HORTIS now installs a fixed, tested
version of the motion library (kiichigo 2.0.0), the docs list which kiichigo, campi and sensor
firmware versions go with each HORTIS, and the panels warn about a mismatch. A new icon.

**When updating:** `sudo bash scripts/install.sh` installs kiichigo 2.0.0. Then flash the motion
controller with `kiichigoMotion-2.0.0-<board>.uf2` from the
[kiichigoMotion v2.0.0 release](https://github.com/mohas95/kiichigoMotion/releases/tag/v2.0.0), and
check the motion positions (below).

- **Pinned kiichigo version.** The installer, the Motion platform's **Install / update** button
  and the automatic tests now install **kiichigo 2.0.0** (its first release, tag `v2.0.0`)
  instead of whatever kiichigoMotion's development branch held at the time. The version is set in
  `hortis/plugins/motion/KIICHIGO_VERSION`; `--kiichigo-ref` (or `--ref` on the plugin's script)
  still installs another one, such as `main`.
- **Check your motion positions after flashing the 2.0.0 firmware.** HORTIS converts nothing;
  this is about the controller firmware. Firmware built before kiichigo's drive-train fix used
  the wrong pulley and lead-screw sizes, so every x/y move went 1.2 times as far as asked, and
  every z move 4 times. With 2.0.0, positions are true millimetres. So:
  - waypoints and workspace limits you found by **jogging the gantry with the old firmware**
    now stop short of the same spots: multiply x and y by 1.2 and z by 4 (a waypoint saved at
    x = 100 becomes 120);
  - values you **measured on the frame**, or set up with the 2.0.0 firmware, are right as they are.

  To check: home, jog x by 100 and measure that the gantry moved 100 mm.
- **Compatible versions** table in the docs (Getting started → Supported platforms): which
  kiichigo, campi, atmino and nutrino versions go with this HORTIS. The release notes repeat it.
- **Version warnings:** the Motion platform panel warns when the installed kiichigo isn't 2.x (a Pi
  that installed it before this change reports 0.2.0), and the Cameras panel warns when a campi
  server isn't 1.x (read from its `/server`). The motion state also reports the installed kiichigo
  version and the controller's protocol version.
- **A new icon** (the leaf in braces) in the browser tab, for the web page and the documentation
  site: `hortis/web/static/img/` (`favicon.ico` with 16, 32 and 48 px, `icon-192.png`, and
  `apple-touch-icon.png` for a phone's home screen).

## 1.0.0 (2026-12-16)

First stable release. Supported platforms: Raspberry Pi OS Bookworm or later, 64-bit, Python 3.11+
(see Getting started → Supported platforms in the docs). Changes since 0.1.0:

- **Logbook**: record what people did and saw, next to the data. **Add note** in the header of
  every page (or on a capture): category (observation, intervention, maintenance, incident),
  when it happened (can be earlier than when it's written), text, optional author (remembered per
  browser), subject (a switch, node, camera, the gantry), capture link, experiment, photos. The
  Data page lists, filters and searches entries; edits keep the earlier versions; deleting hides
  (restorable). HORTIS writes system entries for an E-STOP, motion alarms, low disk and database
  problems. Exports as CSV or zip with photos. Cloud sync sends entries to InfluxDB (measurement
  `logbook`, for Grafana annotations; edits replace their point) and photos to S3.
- Database schema version 3 (`logbook`, `logbook_photos`); existing databases are upgraded
  automatically after a backup.
- Plugin API: `ctx.logbook_entry(text, subject)`.
- **GitHub Actions**: the checks and tests run on every push and pull request (64-bit ARM and x86,
  Python 3.11 and 3.13), and pushing a version tag publishes a release with its notes
  (`RELEASING.md`). Updating a Pi to a release: Getting started → Updating in the docs.
- **Capture events in InfluxDB** (cloud_sync, on by default with InfluxDB, setting **Send capture
  events**): one `capture` point per finished capture, with its `capture_id`, each image's path and
  id (`image.<camera>_<stream>`), the waypoint and position, and the values every provider took at
  that moment. Grafana can show when captures happened, and the capture id or path leads to the
  images on S3, on the Pi or in the database. Captures recorded before are sent too, a batch per round.
- **Several atmino and nutrino nodes.** Firmware 1.0.0 (both) publishes under its hostname
  (`atmino/<hostname>/sensor_out`, `nutrino/<hostname>/{sensor_out,status_out,cmd}`), and each
  plugin serves any number of nodes: they are added to its **Nodes** setting when they first
  publish (with a name, and per nutrino its tank distances), stored with `device_id` = the
  hostname, shown in their own block of tiles, and captured by their own provider
  (`atmino.<hostname>`). Nutrino calibration goes to the chosen node only. Nodes with older firmware
  keep working as the node `atmino` / `nutrino`, with the same device id as before; stored
  single-node settings are upgraded on start (the tank distances move to that node).
- Plugin API: `MqttSensorPlugin` handles several nodes (`mqtt_sensor_settings(...,
  legacy_topic, node_fields)`, `process()`, `node_status()`); `PluginDefinition.migrate_settings`;
  `ctx.update_settings()`, `ctx.unregister_capture_provider()`.
- **docs/DATA.md**: experiments, what is recorded and its formats, image files and calibration,
  exports, analysis recipes, cloud sync (InfluxDB mapping, S3 layout), archiving and backups.
- **Disk guard**: a banner on every page when the data drive has less than 10 GB free (red below
  2 GB; both in Settings → System), with the days left at the last week's image rate. Recording
  never stops; the banner asks to set up cloud sync (S3), then to archive uploaded images.
- **Image archiving** (Data page, per experiment, with cloud sync + S3): offers the images zip,
  then deletes local image files whose S3 copy is confirmed (exists, same size). Archived images
  stay listed and open from S3; their calibration metadata stays local.
- **Database backups**: daily at 03:15 into `data/backups/` (or another folder), last 7 kept,
  checked after copying; **Back up now**, download and delete in Settings → System; a backup
  before every database upgrade, and a catch-up backup when HORTIS was off at backup time.
- **Self-check**: integrity check at start-up and daily, a test write every minute; a database
  deleted while running is recreated at once, one that can't be opened is kept aside and
  replaced; all reported in the banner with the latest backup to restore.
- Database schema version 2 (`images.s3_key`, `images.archived_at`); existing databases are
  upgraded automatically after a backup.
- **Download database** no longer leaves a copy in `data/exports` (removed at start-up).
- Settings → System keeps its declared order (Flask 3 sorted JSON keys); clearer MQTT labels.

- The motion library's repository was renamed **kiichigoFirmware → kiichigoMotion**
  (`https://github.com/mohas95/kiichigoMotion.git`). The install scripts and docs use the new
  name; the checkout is now `vendor/kiichigoMotion`, and an existing `vendor/kiichigoFirmware`
  is moved there and pointed at the new URL on the next install / update.
- `scripts/install.sh`: one-command install and update on the Pi, modelled on campi's: apt
  packages, venv, the kiichigo library cloned from kiichigoMotion (pinnable with
  `--kiichigo-ref`, or from a local checkout with `--kiichigo-src`), the `dialout` group, the
  systemd service (keeps your `Environment=` lines, replaces chip_interface's), optional
  Mosquitto broker (`--with-broker`) and cloud packages (`--with-cloud`), and checks.
- Plugin install scripts with **Install / update** and **Uninstall** buttons in Settings →
  Plugins (as in campi): background jobs with live output, one at a time, uninstall refused
  while the plugin is enabled. Scripts run as the server's user (no sudo needed for pip);
  `install_needs_root=True` runs them with `sudo -n`. `scripts/plugin_lib.sh` helpers.
- Built-in install scripts: `kasa` (python-kasa), `motion` (kiichigo, cloned from
  kiichigoMotion; moved out of `scripts/install.sh`, which now calls it), `cloud_sync`
  (influxdb3-python, boto3, or one of them). python-kasa is no longer in requirements.txt.
- **Restart HORTIS** (Settings → System, and on a plugin card after an update that needs it):
  `POST /api/system/restart`, under systemd.
- Requirements notice a package uninstalled while HORTIS runs, and show installed versions.
- Tests: a switch test no longer races the switch service's thread pool.

## 0.1.0 (2026-12-09)

First version of hortis_interface, the successor of chip_interface (see
[docs/MIGRATION.md](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/blob/main/docs/MIGRATION.md)).

- Core: platform object without globals; plugin manager with discovery from built-in,
  `custom_plugins/` and pip entry points; settings specs with validation and generated forms;
  secrets stored mode 600; live settings vs restart.
- Switch service: manual/auto modes, weekly schedules with overnight and cycle blocks,
  overrides held until the next scheduled change, state polling and drift correction, logging
  of every change with its source.
- Capture service: parallel providers with per-provider timeouts; capture events, items and
  images in SQLite; experiments tagging every record.
- Shared MQTT hub with automatic reconnects and NaN-safe JSON decoding.
- Built-in plugins: `kasa`, `virtual_switches`, `atmino`, `nutrino` (with remote probe
  calibration and tank level), `motion` (kiichigo controller: manual control, abortable
  moves, scheduled scan routines with captures, imaging lights), `camera` (campi data API,
  several cameras), `cloud_sync` (InfluxDB 3 and S3, incremental).
- Web interface: dashboard, switches with 24-hour schedule strips and editor, data page with
  experiments, captures, readings charts and exports, settings with plugins, system and log;
  works offline (bundled Socket.IO client and fonts), light and dark themes, phone layout.
- `scripts/migrate_chip_config.py` to import chip_interface settings.
- Tests: 41 tests, including the motion plugin through the real kiichigo client against a fake
  controller.
