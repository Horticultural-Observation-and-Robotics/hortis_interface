# HORTIS

**HORTIS** (Horticulture Observation and Robotics Testbed for Intelligent Systems) is a
controlled-environment growing platform: grow lights and pumps, environment and nutrient sensors,
a camera gantry that scans the crop, and the software that runs it all. This site documents
**hortis_interface**, that software: a web interface that runs on a Raspberry Pi next to the
grow system, controls it, and records everything into one dataset per experiment.

![The HORTIS dashboard](assets/screenshots/dashboard.png){ .screenshot }

<div class="grid cards" markdown>

-   :material-lightbulb-on-outline: **Switches and schedules**

    ---

    Lights, pumps and fans on weekly schedules, with pump cycles ("15 minutes every hour") and
    manual overrides that hand back to the schedule by themselves.

    [:octicons-arrow-right-24: Switches and schedules](guide/switches.md)

-   :material-thermometer-water: **Sensor nodes**

    ---

    Air temperature, humidity, CO₂ and light from atmino nodes; pH, EC, water temperature and tank
    level from nutrino nodes. Any number of each, found by themselves.

    [:octicons-arrow-right-24: Sensor nodes](guide/sensors.md)

-   :material-axis-arrow: **Motion platform and cameras**

    ---

    A gantry that visits waypoints on a schedule and takes a synchronised capture at each one:
    images from every camera, every sensor value, the pose and the switch states.

    [:octicons-arrow-right-24: Motion platform](guide/motion.md)

-   :material-database-outline: **Experiments, data and logbook**

    ---

    Everything is tagged with the active experiment. A logbook records what people did and saw.
    Exports, InfluxDB and S3 sync, daily backups, and archiving when the drive fills up.

    [:octicons-arrow-right-24: Experiments and captures](guide/experiments.md)

</div>

## How it fits together

```mermaid
flowchart LR
    subgraph grow["Grow system"]
        plugs["Smart plugs<br/>lights, pumps, fans"]
        atmino["atmino nodes<br/>air"]
        nutrino["nutrino nodes<br/>nutrient tank"]
        gantry["Gantry<br/>kiichigo controller"]
        campi["Camera Pi<br/>campi"]
    end
    broker(("MQTT<br/>broker"))
    hortis["<b>HORTIS</b><br/>Raspberry Pi"]
    browser["Browser<br/>computer, tablet, phone"]
    cloud["InfluxDB 3 · Amazon S3<br/>(optional)"]
    atmino -- Wi-Fi --> broker
    nutrino -- Wi-Fi --> broker
    broker --> hortis
    plugs <-- network --> hortis
    gantry <-- USB --> hortis
    campi <-- network --> hortis
    hortis <-- web page --> browser
    hortis -- cloud sync --> cloud
```

Each kind of device is handled by a **plugin**, so HORTIS can grow with the platform: a new sensor
or actuator is a new plugin, not a change to the core. See [Plugins](plugins/index.md).

## Where to start

- **Setting up a new platform:** [Supported platforms](getting-started/platforms.md), then
  [Install](getting-started/install.md) and [First setup](getting-started/first-setup.md).
- **Building or wiring the hardware:** [Hardware](hardware/index.md).
- **Using HORTIS day to day:** the [User guide](guide/index.md).
- **Analysing the data:** [Experiments and captures](guide/experiments.md) and the
  [Data reference](DATA.md).
- **Extending HORTIS:** [Developers](developers/index.md).

These pages describe the version picked at the top of the page: **latest** is the newest
release, the one to run on a platform; **dev** is the development version, with changes not
released yet.
