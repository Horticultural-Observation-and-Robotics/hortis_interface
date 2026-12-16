# First setup

After [installing](install.md), the install script prints the address to open, e.g.
`http://hortis.local`. Everything below is done from that page. The order is a suggestion: each
step works on its own.

## 1. Set the time zone and the system settings

Schedules and routines follow the **Pi's local time**, so set its time zone first if you haven't
(`sudo raspi-config` → *Localisation Options* → *Timezone*). Then restart HORTIS
(`sudo systemctl restart hortis`).

In **Settings → System**:

| Setting | What to put |
|---|---|
| **Site name** | shown in the page title; useful with several platforms |
| **MQTT broker → Broker address** | `127.0.0.1` if the broker runs on this Pi (`install.sh --with-broker`), otherwise its address. See [MQTT broker](../hardware/mqtt-broker.md) |
| **Storage → Warn below / Critical below** | when the warning banner appears (10 GB and 2 GB by default) |
| **Database backups** | the daily backup time and folder; the defaults are fine to start |

The header shows **MQTT connected** once the broker answers.

![Settings, System](../assets/screenshots/settings-system.png){ .screenshot }

## 2. Enable the plugins you need

**Settings → Plugins** lists the built-in plugins. Enable the ones for the hardware you have:

| You have | Enable |
|---|---|
| TP-Link Kasa or Tapo plugs | Kasa smart plugs |
| atmino environment nodes | Atmino environment |
| nutrino nutrient tank nodes | Nutrino nutrient tank |
| the gantry with its kiichigo controller | Motion platform |
| campi camera servers | Cameras (campi) |
| InfluxDB or Amazon S3 | Cloud sync |
| nothing yet, but want to try | Virtual switches (switches that only exist in HORTIS) |

A plugin that needs software shows what is missing and an **Install / update** button; the install
script has already installed the usual ones. Each plugin's **Settings** are on its card. See
[Plugins](../plugins/index.md).

![Settings, Plugins](../assets/screenshots/settings-plugins.png){ .screenshot }

## 3. Add the switches

**Kasa plugs:** give each plug a fixed address in your router, press **Discover plugs** in the
plugin's panel and **Add** each one, then set its name and kind (light, pump, fan...) in the
plugin's settings. Details: [Smart plugs](../hardware/plugs.md).

Then on the **Switches** page, give each switch a schedule (**Add a schedule**) and put it in
**auto**. See [Switches and schedules](../guide/switches.md).

## 4. Connect the sensor nodes

For each atmino or nutrino node: flash the firmware (1.0.0 or later), connect it to Wi-Fi, and on
its configuration page set the broker address and a **hostname** that says where it is
(`atmino-room1`, `nutrino-tankA`). As soon as it publishes, it appears in the plugin's panel and in
its **Nodes** setting, where you can give it a display name. For a nutrino, enter the tank's empty
and full distances there to get the tank level.

Details: [Atmino](../hardware/atmino.md), [Nutrino](../hardware/nutrino.md),
[Sensor nodes](../guide/sensors.md).

## 5. Connect the gantry

Plug the kiichigo controller in by USB, set the **port** (usually `/dev/ttyACM0`) and the
workspace limits in the Motion platform settings, then on the **Motion platform** page: **Motors
on**, **Home**, and jog to check each direction. Add the waypoints of your trays and a routine
schedule. Details: [Motion platform (hardware)](../hardware/gantry.md) and
[Motion platform (guide)](../guide/motion.md).

## 6. Connect the cameras

In the Cameras plugin's settings, add a row per camera server with its URL
(`http://192.168.1.241:5000`) and, for an OAK camera, the streams to save (`rgb,depth`). The live
view appears on the dashboard. Details: [Cameras](../hardware/cameras.md).

## 7. Start an experiment

On the **Data** page, **New experiment**: an id (`LETTUCE003`), a name, the crop. From then on,
every reading, switch change, capture and logbook entry is tagged with it. See
[Experiments and captures](../guide/experiments.md).

## 8. Check it all works

On the dashboard, press **Capture now**. Open the capture on the Data page: it should list an
image per camera stream and a result for every sensor node, the gantry and the switches. A
provider that failed says why.

## Optional: cloud sync

To copy the data off the Pi (InfluxDB for dashboards, S3 for images and database copies), enable
**Cloud sync** and fill in its settings. See [Cloud sync and archiving](../guide/cloud-sync.md).
