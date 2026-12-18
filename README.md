# hortis_interface

The control and data hub of **HORTIS**, the Horticulture Observation and Robotics Testbed for
Intelligent Systems. A Flask web application with a plugin system that ties the platform's
hardware together:

| Part of the platform | Talks over | Plugin |
|---|---|---|
| Grow systems: lights, pumps, fans (Kasa / Tapo smart plugs) | Wi-Fi, python-kasa | `kasa` |
| Environment nodes, any number: air temperature, humidity, CO₂, PAR ([atmino firmware](../pico_firmware/atmino_pico_firmware)) | MQTT | `atmino` |
| Nutrient tank nodes, any number: pH, EC, water temperature, level ([nutrino firmware](../pico_firmware/nutrino_pico_firmware)) | MQTT | `nutrino` |
| Gantry motion platform ([kiichigo firmware](https://github.com/mohas95/kiichigoMotion)) | USB serial, kiichigo protocol | `motion` |
| Cameras ([campi_server](../campi_server)) | HTTP data API | `camera` |
| Cloud copies of the data (InfluxDB, Amazon S3) | HTTPS | `cloud_sync` |
| Switches with no hardware, for testing | | `virtual_switches` |

It replaces `chip_interface`. Same idea, rebuilt: see [docs/MIGRATION.md](docs/MIGRATION.md)
for what changed and how to bring your settings across.

## What it does

- **Switches with schedules.** Every light, pump and fan is a switch, whatever drives it. In
  *auto* mode it follows a weekly schedule; a 24-hour strip shows when it is on. Cycle blocks
  handle ebb-and-flow pumps ("15 minutes every hour") in one line. Switching by hand in auto
  mode holds the new state until the schedule's next change, then the schedule takes over.
  Real states are read back every few seconds, and every change is logged with its cause.
- **Live sensor readings** from the MQTT nodes, logged at an interval you choose, with a
  warning when a node goes quiet. pH and EC probes can be calibrated from the page.
- **Motion platform control**: jog, go to, home, stop, E-STOP, and *scan routines* that visit
  a list of waypoints on a schedule and take a capture event at each one, optionally turning
  on lights for imaging.
- **Capture events**: one synchronised snapshot of the whole platform (every sensor, the
  pose, the switch states, every camera's images) stored together under the active
  experiment.
- **Logbook**: write down what you did and saw (dosing, repairs, plant health, failures), with
  photos, from any page; HORTIS adds its own entries for E-STOPs, alarms and storage problems.
  Entries sit next to the data, appear as annotations in Grafana, and keep their edit history.
- **Experiments**: everything recorded is tagged with the active experiment. Export the
  database, a CSV of readings, or a zip of an experiment's images from the Data page.
- **Storage safety**: a warning on every page when the data drive gets full (recording never
  stops), daily database backups you can download or delete, a self-check that recovers from a
  deleted or damaged database, and per-experiment archiving of images that are confirmed on S3.
- **Plugins** for anything else, with settings forms generated from a declaration, live
  updates over Socket.IO, their own dashboard panel, and **Install / update / Uninstall**
  buttons for their dependencies. See [docs/PLUGINS.md](docs/PLUGINS.md).

## Supported platforms

HORTIS runs on a **Raspberry Pi 5 or Pi 4 (2 GB or more)** with **Raspberry Pi OS 64-bit, Bookworm
or later** (Python 3.11+), as a service next to the grow system. Use it from a browser on any
computer, tablet or phone on the same network. Any 64-bit Debian 12+ / Ubuntu 24.04+ computer
works too, for example for development.

It works with the kiichigo motion controller (Pico / Pico 2), atmino and nutrino sensor nodes
(firmware 1.0.0+, Pico W / Pico 2 W), campi camera servers (USB webcam or Luxonis OAK), TP-Link
Kasa / Tapo plugs, any MQTT broker, and optionally InfluxDB 3 and Amazon S3. Details, including
what isn't supported: [Supported platforms](docs/getting-started/platforms.md).

## Quick start

On the Raspberry Pi (Raspberry Pi OS), from this folder:

```bash
sudo bash scripts/install.sh                  # add --with-broker to run the MQTT broker on this Pi
```

This installs everything (including the kiichigo motion library, version 2.0.0 from the
kiichigoMotion repository), sets HORTIS up as a service that starts on boot, and prints the
address to open. Which versions of kiichigo, campi and the sensor firmware go with this HORTIS:
[Compatible versions](docs/getting-started/platforms.md#compatible-versions). To update, see [Updating](docs/getting-started/updating.md). Options: `--help`, and
[Install](docs/getting-started/install.md).

For development on any computer:

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
git clone https://github.com/mohas95/kiichigoMotion.git ../kiichigoMotion  # the motion library
pip install -e ../kiichigoMotion/host/python                          # (any location works)
pip install python-kasa                                              # for the Kasa plugs
python -m hortis --port 5000         # http://localhost:5000
```

Then, in the browser:

1. **Settings → System**: set the MQTT broker the sensor nodes publish to.
2. **Settings → Plugins**: enable the plugins for the hardware you have and fill in their
   settings (the Kasa panel can discover plugs for you). To try things without hardware,
   enable **Virtual switches**.
3. **Switches**: give each light and pump a schedule and switch it to *Auto*.
4. **Data**: start an experiment.
5. **Motion platform**: home the gantry, edit the waypoints, run a routine.

Coming from chip_interface? `python scripts/migrate_chip_config.py ~/repo/chip_interface/config`
previews the import of your plugs, schedules, waypoints and broker; add `--write` to apply it.

Passwordless sudo for Wi-Fi and reboot, putting the data on a USB drive, and connecting each
piece of hardware: [Install](docs/getting-started/install.md) and [Hardware](docs/hardware/index.md).

## Layout

```
hortis_interface/
├── hortis/
│   ├── app.py                 entry point: python -m hortis
│   ├── plugin_api.py          everything a plugin may use (the public API)
│   ├── paths.py               config and data folders
│   ├── core/                  the services, no web code
│   │   ├── platform.py          builds and wires the services
│   │   ├── plugin_manager.py    finds, configures, starts and stops plugins
│   │   ├── settings.py          settings specs: validation + forms
│   │   ├── switches.py          switch modes, schedules, overrides, polling, logging
│   │   ├── schedule.py          schedule maths (pure functions)
│   │   ├── capture.py           capture events
│   │   ├── database.py          the SQLite store
│   │   ├── experiments.py       the active experiment
│   │   ├── logbook.py           logbook entries, photos, edit history, system entries
│   │   ├── mqtt.py              the shared broker connection
│   │   ├── events.py            live updates (Socket.IO bridge)
│   │   ├── system.py            system settings, Wi-Fi, reboot, serial ports
│   │   ├── installer.py         runs plugin install scripts from the Settings page
│   │   ├── health.py            disk guard and database self-check (the warning banner)
│   │   ├── backups.py           daily database backups
│   │   └── logbuffer.py         recent log lines for the Settings page
│   ├── web/                   Flask app: pages, JSON API, templates, CSS, JS
│   └── plugins/               built-in plugins (kasa, atmino, nutrino, motion, camera, ...)
├── custom_plugins/            your own plugins (git-ignored)
├── scripts/
│   ├── install.sh             install / update on the Pi, as a service
│   ├── plugin_lib.sh          helpers for plugin install scripts
│   └── migrate_chip_config.py import chip_interface settings
├── tests/                     pytest suite (includes a fake kiichigo controller)
├── docs/                      ARCHITECTURE, PLUGINS, API, INSTALL, DATA, MIGRATION, ROADMAP
├── config/                    created at runtime: settings and secrets (git-ignored)
├── data/                      created at runtime: hortis.db, images, logbook photos, backups (git-ignored)
└── vendor/kiichigoMotion/     cloned by install.sh for the kiichigo library (git-ignored)
```

## Documentation

The full documentation, with user guides, hardware pages and one page per plugin, is at
**<https://horticultural-observation-and-robotics.github.io/hortis_interface/latest/>** (built from the `docs/` folder; the docs of each release are kept).
The main files, if you are reading on GitHub:

| Document | Read it to |
|---|---|
| [docs/getting-started/](docs/getting-started/install.md) | install on a Raspberry Pi, run as a service, update |
| [docs/guide/](docs/guide/index.md) | use each part of the interface |
| [docs/hardware/](docs/hardware/index.md) | set up the sensor nodes, gantry, cameras and plugs |
| [docs/DATA.md](docs/DATA.md) | understand experiments, what is recorded and in what format, exports, cloud sync and archiving |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | understand how the parts fit together before changing the code |
| [docs/PLUGINS.md](docs/PLUGINS.md) | write a plugin (with a complete example) |
| [docs/API.md](docs/API.md) | script the platform over HTTP, or build another client |
| [docs/MIGRATION.md](docs/MIGRATION.md) | move from chip_interface |
| [docs/ROADMAP.md](docs/ROADMAP.md) | see what's planned but not built yet, and what was already worked out for it |
| [CHANGES.md](CHANGES.md) | see what changed between versions |
| [RELEASING.md](RELEASING.md) | release a new version (maintainers) |

## Tests

```bash
venv/bin/pip install pytest
venv/bin/python -m pytest   # the motion and cloud sync tests are skipped unless their plugins are installed
```

The suite runs the real plugin manager, switch engine, capture service and web API in
temporary folders. The motion plugin is tested through the real `kiichigo.Controller`
against a fake controller that speaks the kiichigo wire protocol (`tests/fake_kiichigo.py`).

GitHub Actions runs the checks and the tests on every push to `main` and every pull request, on
64-bit ARM (like a Raspberry Pi 4 / 5) and x86, with Python 3.11 and 3.13
([`.github/workflows/tests.yml`](.github/workflows/tests.yml)). Releases: see
[RELEASING.md](RELEASING.md).

## Licence

GNU GPL v3, see [LICENSE](LICENSE). The bundled Socket.IO client (MIT) and the Atkinson
Hyperlegible and Barlow fonts (SIL Open Font License) keep their own licences; see
`hortis/web/static/vendor/`.
