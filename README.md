# hortis_interface

The control and data hub of **HORTIS**, the Horticulture Observation and Robotics Testbed for
Intelligent Systems. A Flask web application with a plugin system that ties the platform's
hardware together:

| Part of the platform | Talks over | Plugin |
|---|---|---|
| Grow systems: lights, pumps, fans (Kasa / Tapo smart plugs) | Wi-Fi, python-kasa | `kasa` |
| Environment node: air temperature, humidity, CO₂, PAR ([atmino firmware](../pico_firmware/atmino_pico_firmware)) | MQTT | `atmino` |
| Nutrient tank node: pH, EC, water temperature, level ([nutrino firmware](../pico_firmware/nutrino_pico_firmware)) | MQTT | `nutrino` |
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
- **Experiments**: everything recorded is tagged with the active experiment. Export the
  database, a CSV of readings, or a zip of an experiment's images from the Data page.
- **Plugins** for anything else, with settings forms generated from a declaration, live
  updates over Socket.IO, their own dashboard panel, and **Install / update / Uninstall**
  buttons for their dependencies. See [docs/PLUGINS.md](docs/PLUGINS.md).

## Quick start

On the Raspberry Pi (Raspberry Pi OS), from this folder:

```bash
sudo bash scripts/install.sh                  # add --with-broker to run the MQTT broker on this Pi
```

This installs everything (including the kiichigo motion library, cloned from the
kiichigoMotion repository), sets HORTIS up as a service that starts on boot, and prints the
address to open. Run it again after a `git pull` to update. Options: `--help`, and
[docs/INSTALL.md](docs/INSTALL.md).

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
piece of hardware: [docs/INSTALL.md](docs/INSTALL.md).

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
│   │   ├── mqtt.py              the shared broker connection
│   │   ├── events.py            live updates (Socket.IO bridge)
│   │   ├── system.py            system settings, Wi-Fi, reboot, serial ports
│   │   ├── installer.py         runs plugin install scripts from the Settings page
│   │   └── logbuffer.py         recent log lines for the Settings page
│   ├── web/                   Flask app: pages, JSON API, templates, CSS, JS
│   └── plugins/               built-in plugins (kasa, atmino, nutrino, motion, camera, ...)
├── custom_plugins/            your own plugins (git-ignored)
├── scripts/
│   ├── install.sh             install / update on the Pi, as a service
│   ├── plugin_lib.sh          helpers for plugin install scripts
│   └── migrate_chip_config.py import chip_interface settings
├── tests/                     pytest suite (includes a fake kiichigo controller)
├── docs/                      ARCHITECTURE, PLUGINS, API, INSTALL, MIGRATION
├── config/                    created at runtime: settings and secrets (git-ignored)
├── data/                      created at runtime: hortis.db, images, exports (git-ignored)
└── vendor/kiichigoMotion/     cloned by install.sh for the kiichigo library (git-ignored)
```

## Documentation

| Document | Read it to |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | install on a Raspberry Pi, run as a service, configure the hardware |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | understand how the parts fit together before changing the code |
| [docs/PLUGINS.md](docs/PLUGINS.md) | write a plugin (with a complete example) |
| [docs/API.md](docs/API.md) | script the platform over HTTP, or build another client |
| [docs/MIGRATION.md](docs/MIGRATION.md) | move from chip_interface |
| [CHANGES.md](CHANGES.md) | see what changed between versions |

## Tests

```bash
pip install pytest
pytest                      # the motion tests are skipped unless kiichigo is installed
```

The suite runs the real plugin manager, switch engine, capture service and web API in
temporary folders. The motion plugin is tested through the real `kiichigo.Controller`
against a fake controller that speaks the kiichigo wire protocol (`tests/fake_kiichigo.py`).

## Licence

GNU GPL v3, see [LICENSE](LICENSE). The bundled Socket.IO client (MIT) and the Atkinson
Hyperlegible and Barlow fonts (SIL Open Font License) keep their own licences; see
`hortis/web/static/vendor/`.
