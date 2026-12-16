# Sensor nodes

Two kinds of sensor node report over MQTT (Wi-Fi):

| Node | Measures | Plugin |
|---|---|---|
| [atmino](../hardware/atmino.md) | air temperature, relative humidity, CO₂, light (PAR sensor voltage) | Atmino environment |
| [nutrino](../hardware/nutrino.md) | pH, EC, water temperature, distance to the water (tank level) | Nutrino nutrient tank |

You can have **any number of each**: one per room, one per tank. Each node is told apart by its
**hostname**, set on its own configuration page (firmware 1.0.0 or later).

![Sensor nodes on the dashboard](../assets/screenshots/sensors.png){ .screenshot }

## Adding a node

1. Flash the firmware and connect the node to Wi-Fi (see its hardware page).
2. On the node's configuration page (`http://<node address>/`), set the **broker address** (the
   HORTIS Pi's address if the broker runs there) and a **hostname** that says where it is:
   `atmino-room1`, `nutrino-tankA`. Every node needs a different one.
3. With the plugin enabled, the node appears by itself within a few seconds of its first message.
   It is added to the plugin's **Nodes** setting (Settings → Plugins → the plugin → Settings).
4. Give it a **name** there ("Room 1", "Tank A"): the dashboard shows it. For a nutrino, also enter
   the tank's **Empty at** and **Full at** distances to get the tank level.

The hostname is what the data carries (the readings' `device_id`, CSV files, InfluxDB), so pick
one you'll understand later; the display name is only for the page. A node with firmware older
than 1.0.0 still works, as the node named `atmino` or `nutrino`, but only one of each can.

To stop listening to a node, remove its row from **Nodes**. It comes back if it publishes again,
unless **Add new nodes automatically** is off.

## What the dashboard shows

Each node gets its own block of tiles with its latest values. A node that has sent nothing for
**Stale after** seconds (30 by default) is marked *stale*, with a warning: check its power and
Wi-Fi. A sensor that failed on the node shows `–`; the node reports it as missing and recovers by
itself.

## What is recorded

- **Readings:** each node's values are stored at most every **Log interval** (60 s by default; 0
  stores every message, about one a second), tagged with the active experiment. The Data page
  charts them and exports them as CSV, per node.
- **Captures:** every capture event includes each node's latest values, taken at the moment of
  the capture (provider `atmino.<hostname>`). A node that hasn't published, or is stale, is listed
  as failed in the capture, with the reason.

See [Experiments and captures](experiments.md) and the [Data reference](../DATA.md).

## Calibrating the nutrino's probes

The **Nutrino** panel's **Calibrate probes** section sends calibration commands to one node at a
time (choose the node when there are several):

1. Rinse the pH (or EC) probe and put it, together with the temperature probe, in a buffer:
   pH 7 or pH 4; EC 1.413 or 12.88 mS/cm.
2. Press **Calibrate pH** (or **Calibrate EC**). The node's messages appear under the buttons.
3. Wait for *saved* (about 10 seconds, once the voltage is stable), then repeat with the second
   buffer. **Cancel** stops a calibration.

The calibration is stored on the node.

## Notes

- *water temperature probe failed: pH/EC are compensated at 25 °C*: the nutrino's DS18B20 isn't
  answering; pH and EC are still reported, compensated at 25 °C (`temp_fallback = 1`).
- The PAR value is the sensor's voltage in mV, not µmol m⁻² s⁻¹; convert it with your sensor's
  calibration factor.
