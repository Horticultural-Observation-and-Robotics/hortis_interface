# Changes

## Unreleased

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
[docs/MIGRATION.md](docs/MIGRATION.md)).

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
