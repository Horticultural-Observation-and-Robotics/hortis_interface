# Plugins

Everything HORTIS talks to is handled by a **plugin**: the plugs, each kind of sensor node, the
gantry, the cameras, cloud sync. The core (switches, schedules, captures, experiments, the
logbook, storage) is the same whatever plugins run.

## Built-in plugins

| Plugin | For | Hardware |
|---|---|---|
| [Kasa smart plugs](kasa.md) | TP-Link Kasa / Tapo plugs as switches for lights, pumps and fans | [Smart plugs](../hardware/plugs.md) |
| [Virtual switches](virtual_switches.md) | switches that exist only in HORTIS, for trying it out or testing schedules | none |
| [Atmino environment](atmino.md) | air temperature, humidity, CO₂ and light from atmino nodes | [Atmino](../hardware/atmino.md) |
| [Nutrino nutrient tank](nutrino.md) | pH, EC, water temperature and tank level from nutrino nodes, probe calibration | [Nutrino](../hardware/nutrino.md) |
| [Motion platform](motion.md) | the gantry: manual control and scan routines | [Motion platform](../hardware/gantry.md) |
| [Cameras (campi)](camera.md) | images from campi camera servers in every capture, live views | [Cameras](../hardware/cameras.md) |
| [Cloud sync](cloud_sync.md) | copies to InfluxDB 3 and Amazon S3, image archiving | none (cloud services) |

Each plugin's page lists everything in its settings, with defaults, generated from the plugin
itself.

## Managing plugins

In **Settings → Plugins**, each plugin has a card:

- **The switch** on the card: enable or disable it. Enabled plugins run, get a dashboard panel and
  start again after a reboot; a disabled plugin's settings, schedules and data are kept. ▲ ▼ set
  its order on the dashboard.
- **Settings**: its settings form. Some apply at once; others restart the plugin when saved.
- **Install / update** and **Uninstall**: install what the plugin needs (Python packages, the
  kiichigo library), with the output shown on the card. Uninstall needs the plugin disabled.
- Its state, the version of what it needs, and any error, with the details in **Settings → Log**.

## Your own plugins

A plugin is a Python file (or folder) in `custom_plugins/`. Press **Look for new plugins** in
Settings → Plugins and enable it. Plugins can add switches, sensors, data to every capture, their
own settings, dashboard panel and page, and HTTP endpoints. See
[Writing plugins](../PLUGINS.md).
