# Supported platforms

HORTIS is made to run on a Raspberry Pi next to the grow system, as a service that starts at
boot. You use it from a browser on any computer, tablet or phone on the same network.

## The computer running HORTIS

| | Supported | Notes |
|---|---|---|
| **Computer** | **Raspberry Pi 5, or Raspberry Pi 4 with 2 GB or more** (recommended) | HORTIS itself uses about 100 MB of memory and little CPU, so the same Pi can also run the MQTT broker |
| | Raspberry Pi 3 B+, Zero 2 W, Compute Module 4 / 5 | should work with a 64-bit OS; not tested |
| | Any 64-bit computer with Debian 12+ or Ubuntu 24.04+ | e.g. for development; works the same |
| **Operating system** | **Raspberry Pi OS (64-bit), Bookworm (Debian 12) or later** | the Lite version (no desktop) is enough |
| | Raspberry Pi OS 32-bit | works, except InfluxDB sync: its client needs pyarrow, which has no 32-bit ARM packages. Not recommended |
| | Bullseye (Debian 11) and older | not supported: Python 3.9 is too old, and the Wi-Fi page needs NetworkManager, which Raspberry Pi OS uses from Bookworm on |
| **Python** | **3.11 or newer** (Bookworm has 3.11) | the Kasa plugin's library (python-kasa) needs 3.11; `install.sh` checks and stops with a message on an older Python |
| **Storage** | microSD card for the system; a **USB SSD for the data folder** for long experiments with images | see [Where files go](install.md#where-files-go) and [Storage and backups](../guide/storage.md) |
| **Network** | Ethernet or Wi-Fi, on the same network as the sensor nodes and camera servers | the Wi-Fi page (Settings → System) needs NetworkManager |
| Not supported | Windows or macOS as the HORTIS computer | the installer, the service, serial ports and the Wi-Fi page assume Linux. Using the web page from them is fine |

**Browser:** a current Chrome, Edge, Firefox or Safari (2022 or newer), on a computer, tablet or
phone. Nothing is installed on the browser's side.

**What has been tested:** the automated tests (`pytest`) and the web pages run on 64-bit Linux
with Python 3.13; the motion platform, cameras and sensor nodes are tested against simulated
hardware. Run the tests on your Pi after installing to check it ([Developers](../developers/index.md#running-the-tests)).

## Devices HORTIS works with

| Device | What's needed | Plugin |
|---|---|---|
| Motion platform | the kiichigo controller ([kiichigoMotion](https://github.com/mohas95/kiichigoMotion) firmware) on a Raspberry Pi Pico or Pico 2 (RP2040 / RP2350), connected by USB | `motion` |
| Environment sensor nodes | [atmino firmware](https://github.com/Horticultural-Observation-and-Robotics/atmino_pico_firmware) **1.0.0 or later** on a Pico W or Pico 2 W; any number of nodes | `atmino` |
| Nutrient tank nodes | [nutrino firmware](https://github.com/Horticultural-Observation-and-Robotics/nutrino_pico_firmware) **1.0.0 or later** on a Pico W or Pico 2 W; any number of nodes | `nutrino` |
| Cameras | [campi_server](https://github.com/mohas95/campi_server) on its own Raspberry Pi, with a USB webcam or a Luxonis OAK camera | `camera` |
| Smart plugs (lights, pumps, fans) | TP-Link Kasa or Tapo plugs that python-kasa supports; newer models need your TP-Link account | `kasa` |
| MQTT broker | Mosquitto 2 (`install.sh --with-broker` installs it on the same Pi), or any MQTT 3.1.1 / 5 broker | (system) |
| Cloud (optional) | InfluxDB 3 (a database and a token) and Amazon S3 (a bucket and an access key) | `cloud_sync` |

Sensor firmware older than 1.0.0 still works, but only one node of each kind (see
[Sensor nodes](../guide/sensors.md)).

## Compatible versions

The other projects HORTIS works with have their own versions. This table is for the HORTIS
version these docs belong to (the menu next to the title switches version). All four projects
use [semantic versioning](https://semver.org/): within one major version (2.x, 1.x), a newer
release keeps working with the same HORTIS.

| Project | Works with | Installed / recommended | How HORTIS gets it |
|---|---|---|---|
| **kiichigo** (motion library and controller firmware) | 2.x | **2.0.0** | HORTIS installs the library itself: the tag `v2.0.0` of [kiichigoMotion](https://github.com/mohas95/kiichigoMotion/releases). Flash the controller with the firmware of **the same release** (`kiichigoMotion-2.0.0-<board>.uf2`). |
| **atmino** firmware | 1.0.0 or later; 0.2.0 with one node only | 1.0.1 | flashed on each node ([releases](https://github.com/Horticultural-Observation-and-Robotics/atmino_pico_firmware/releases)); HORTIS reads its MQTT messages |
| **nutrino** firmware | 1.0.0 or later; 0.2.0 with one node only | 1.0.1 | flashed on each node ([releases](https://github.com/Horticultural-Observation-and-Robotics/nutrino_pico_firmware/releases)); HORTIS reads its MQTT messages and sends commands |
| **campi** | 1.x | the latest 1.x | runs on each camera's Pi ([releases](https://github.com/mohas95/campi_server/releases)); HORTIS uses its HTTP API |

What HORTIS checks, so a mismatch shows up as a clear message instead of odd behaviour:

- **kiichigo:** the Motion platform panel warns when the installed library isn't 2.x. The
  library itself refuses a controller whose protocol version differs from its own, and the panel
  shows that error: flash the firmware from the same kiichigoMotion release as the library.
- **campi:** the Cameras panel warns when a camera server isn't campi 1.x (it reads the version
  from campi's `/server`).
- **atmino and nutrino:** not checked: the firmware doesn't report its version over MQTT. The
  plugins read both message layouts (0.2.0's and 1.0.0's).

To try another kiichigo version, for example its development branch:
`bash hortis/plugins/motion/install.sh --ref main`. The **Install / update** button always goes
back to the version in this table.
