# Installing HORTIS

HORTIS is made to run on a Raspberry Pi next to the grow system, as a service that starts at
boot; you use it from a browser on any computer or phone on the same network. These steps
assume Raspberry Pi OS (64-bit, Bookworm or later) and the repositories in `~/repo`.

**Contents:** [Supported platforms](#supported-platforms) · [Quick install](#quick-install-recommended) · [Plugin dependencies](#plugin-dependencies) ·
[The kiichigo library](#the-kiichigo-library) ·
[Manual install](#manual-install) · [Passwordless sudo](#passwordless-sudo) ·
[Where files go](#where-files-go) · [Storage, backups and archiving](#storage-backups-and-archiving) ·
[Restoring a backup](#restoring-a-backup) · [Connecting the hardware](#connecting-the-hardware) ·
[Updating](#updating) · [Troubleshooting](#troubleshooting)

## Supported platforms

### The computer running HORTIS

| | Supported | Notes |
|---|---|---|
| **Computer** | **Raspberry Pi 5, or Raspberry Pi 4 with 2 GB or more** (recommended) | HORTIS itself uses about 100 MB of memory and little CPU, so the same Pi can also run the MQTT broker |
| | Raspberry Pi 3 B+, Zero 2 W, Compute Module 4 / 5 | should work with a 64-bit OS; not tested |
| | Any 64-bit computer with Debian 12+ or Ubuntu 24.04+ | e.g. for development; works the same |
| **Operating system** | **Raspberry Pi OS (64-bit), Bookworm (Debian 12) or later** | the Lite version (no desktop) is enough |
| | Raspberry Pi OS 32-bit | works, except InfluxDB sync: its client needs pyarrow, which has no 32-bit ARM packages. Not recommended |
| | Bullseye (Debian 11) and older | not supported: Python 3.9 is too old, and the Wi-Fi page needs NetworkManager, which Raspberry Pi OS uses from Bookworm on |
| **Python** | **3.11 or newer** (Bookworm has 3.11) | the Kasa plugin's library (python-kasa) needs 3.11; `install.sh` checks and stops with a message on an older Python |
| **Storage** | microSD card for the system; a **USB SSD for the data folder** for long experiments with images | see [Where files go](#where-files-go) and [Storage, backups and archiving](#storage-backups-and-archiving) |
| **Network** | Ethernet or Wi-Fi, on the same network as the sensor nodes and camera servers | the Wi-Fi page (Settings → System) needs NetworkManager |
| Not supported | Windows or macOS as the HORTIS computer | the installer, the service, serial ports and the Wi-Fi page assume Linux. Using the web page from them is fine |

**Browser:** a current Chrome, Edge, Firefox or Safari (2022 or newer), on a computer, tablet or
phone. Nothing is installed on the browser's side.

**What has been tested:** the automated tests (`pytest`) and the web pages run on 64-bit Linux
with Python 3.13; the motion platform, cameras and sensor nodes are tested against simulated
hardware. Run the tests on your Pi after installing to check it (see the README).

### Devices HORTIS works with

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
[MQTT broker and sensor nodes](#mqtt-broker-and-sensor-nodes)).

## Quick install (recommended)

On the Pi, as the user that should run HORTIS (not root):

```bash
cd ~/repo
git clone <hortis_interface repository URL> hortis_interface      # or copy the folder
cd hortis_interface
sudo bash scripts/install.sh                     # add --with-broker for an MQTT broker on this Pi
```

`scripts/install.sh` does everything, and is safe to run again:

1. **System packages** (apt): Python, venv, git, curl; Mosquitto with `--with-broker`.
2. **Python environment**: `venv/` in this folder, created as your user, with
   `requirements.txt` (and the InfluxDB / S3 packages with `--with-cloud`).
3. **Serial access**: adds the user to the `dialout` group (the motion controller's USB port).
4. **Plugin dependencies**: each plugin's install script, see [below](#plugin-dependencies):
   python-kasa, and kiichigo (the motion platform's library) cloned from its repository.
5. **MQTT broker** (`--with-broker` only): Mosquitto listening on port 1883 for the sensor nodes
   (`/etc/mosquitto/conf.d/hortis.conf`).
6. **Service**: writes `/etc/systemd/system/hortis.service` for this folder, user and port,
   enables and (re)starts it. It runs as your user, not root: it gets permission to use port 80
   (`CAP_NET_BIND_SERVICE`) and the serial port. An old `chip_interface.service` is disabled
   (both would use port 80 and drive the same plugs). `Environment=` lines you added to an
   existing `hortis.service` (e.g. `HORTIS_DATA_DIR`) are kept.
7. **Checks**: the packages import, passwordless sudo (see [below](#passwordless-sudo)), and
   that HORTIS answers. It ends by printing the address to open.

| Option | |
|---|---|
| `--with-broker` | install and configure Mosquitto on this Pi |
| `--with-cloud` | install the cloud sync packages (InfluxDB, S3) |
| `--port N` | serve on port N (default 80, or the port of the existing install) |
| `--user NAME` | run HORTIS as NAME (default: the user who ran sudo) |
| `--no-service` | install the dependencies only |
| `--kiichigo-ref REF`, `--kiichigo-repo URL`, `--kiichigo-src PATH`, `--no-kiichigo` | see below |
| `--uninstall` | remove the service (and the broker settings it wrote); keeps the code, venv, config and data |

```bash
journalctl -u hortis -f                        # the log (Settings → Log shows the last 1000 lines)
sudo systemctl restart hortis                  # restart
git pull && sudo bash scripts/install.sh       # update
```

## Plugin dependencies

Each plugin that needs extra software has an install script, and its card in
**Settings → Plugins** has **Install / update** and **Uninstall** buttons that run it, with the
output shown live. `scripts/install.sh` runs the ones for the built-in plugins you're likely to
use, so after it everything is in place:

| Plugin | Installs | Script |
|---|---|---|
| kasa | python-kasa | `hortis/plugins/kasa/install.sh` |
| motion | kiichigo, from the kiichigoMotion repository (below) | `hortis/plugins/motion/install.sh` |
| cloud_sync | influxdb3-python, boto3 (only with `--with-cloud`) | `hortis/plugins/cloud_sync/install.sh` |

The built-in scripts only install Python packages, so they run as HORTIS's own user and need no
sudo. Press **Install / update** again whenever you want the latest version (e.g. python-kasa
after a plug firmware update, kiichigo after flashing new firmware). If the plugin was running,
the card then offers **Restart HORTIS** to load the new code. Uninstall is only possible while
the plugin is disabled. Every script also runs by hand from the HORTIS folder, e.g.
`bash hortis/plugins/kasa/install.sh --uninstall`.

## The kiichigo library

The motion plugin talks to the gantry through `kiichigo`, the Python host library that lives in
the **kiichigoMotion** repository (`host/python`), next to the firmware it talks to. It isn't
on PyPI, so the motion plugin's install script (run by `scripts/install.sh`, or the Motion
platform card's **Install / update** button) fetches the repository:

- **First run:** clones `https://github.com/mohas95/kiichigoMotion.git` into
  `vendor/kiichigoMotion` (git-ignored) and installs `vendor/kiichigoMotion/host/python` into
  the venv.
- **Later runs:** fetch and fast-forward that checkout, then reinstall the package, so
  `sudo bash scripts/install.sh`, or the button, also updates kiichigo.
- It prints the version it installed (`git describe`, e.g. `v1.0.0-3-gad46bac`) and the
  protocol version. **Flash the firmware from the same version**: `kiichigo.Controller` refuses
  a controller whose protocol version differs, and the motion panel then shows that error.

| Option | |
|---|---|
| `--kiichigo-ref REF` | pin a tag, branch or commit (e.g. the one you flashed). A tag or commit stays fixed on later runs until you pass another `--kiichigo-ref`; a branch is followed. Versions before the Python library existed (e.g. `v1.0.0`) are refused with a message. |
| `--kiichigo-repo URL` | clone from a fork or mirror. For a private repository use the SSH URL (`git@github.com:...`) and give the user a deploy key; git never prompts, it fails with a message instead. |
| `--kiichigo-src PATH` | use a checkout you already have, e.g. `/path/to/kiichigoMotion`. It is installed but not pulled. |
| `--no-kiichigo` | skip it; install it later with the Motion platform card's button. |

The same options work on the plugin's script directly, without the `kiichigo-` prefix:
`bash hortis/plugins/motion/install.sh --ref v1.1.0` (the button always runs it without
options: it follows the branch, or stays on the version you pinned). By hand without the script:
`venv/bin/pip install <kiichigoMotion checkout>/host/python`, or `pip install -e ...` while developing
the library.

## Manual install

What the script does, step by step, for other systems or development:

```bash
sudo apt install python3-venv git
cd ~/repo/hortis_interface
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
bash hortis/plugins/kasa/install.sh                               # Kasa plugs
bash hortis/plugins/motion/install.sh                             # motion: clones kiichigoMotion
bash hortis/plugins/cloud_sync/install.sh                         # optional: cloud sync

python -m hortis --port 5000          # Ctrl-C to stop
```

Options: `--port`, `--host`, `--config-dir`, `--data-dir`, `--log-level DEBUG`, also as
environment variables (`HORTIS_PORT`, ...). To run it at boot without the script, adapt the
reference unit `hortis.service` in this folder (user, paths), copy it to
`/etc/systemd/system/` and `sudo systemctl enable --now hortis`. Stop chip_interface first if it
is installed: `sudo systemctl disable --now chip_interface`.

## Passwordless sudo

Scanning and joining Wi-Fi networks and rebooting from the Settings page run
`sudo -n nmcli ...` and `sudo -n systemctl reboot`. `-n` never asks for a password: if sudo
would ask, the page shows an error instead (the install script's checks tell you which case you
are in). Raspberry Pi OS images before 6.2 allow this by default; on 6.2 and later turn it on in
`sudo raspi-config` (or Control Centre → System), or allow just these commands:

```bash
echo 'pi ALL=(root) NOPASSWD: /usr/bin/nmcli, /usr/bin/systemctl reboot' | sudo tee /etc/sudoers.d/hortis
sudo chmod 440 /etc/sudoers.d/hortis
```

## Where files go

| What | Where | Change with |
|---|---|---|
| System settings, plugin settings, schedules | `config/` | `HORTIS_CONFIG_DIR` |
| Secrets (MQTT password, cloud keys) | `config/system_secrets.json`, `config/plugins/<name>/secrets.json` (mode 600) | |
| Database | `data/hortis.db` | `HORTIS_DATA_DIR` |
| Images | `data/images/<experiment>/<day>/<capture id>/` | `HORTIS_DATA_DIR` |
| Logbook photos | `data/logbook/<day>/` | `HORTIS_DATA_DIR` |
| Database backups | `data/backups/` | Settings → System → Database backups → Folder |
| Plugin files | `data/<plugin>/` | |

Both folders are created on first start and git-ignored. Long experiments with images fill an
SD card quickly; put the data on a USB drive:

```ini
# in /etc/systemd/system/hortis.service, [Service] section
Environment=HORTIS_DATA_DIR=/media/pi/usbdrive/hortis_data
```

HORTIS backs up the database every day by itself (next section). Also keep a copy of `config/`
(settings and schedules) when you change it; it's small and only changes when you do.

## Storage, backups and archiving

The database grows by about 1–2 MB a day at the default logging rates. Images grow by
100–350 MB a day with an hourly scan, and they're what fills the drive. Settings → System →
**Storage** shows what uses the space and how many days are left at the last week's image rate.

For what the data contains and how syncing and archiving work in detail, see [DATA.md](DATA.md).

**Disk warnings.** Below **10 GB** free (Settings → System → Storage → *Warn below*) a yellow
banner appears on every page, red below **2 GB** (*Critical below*). It can't be dismissed: it
goes away when there's enough space again. **Recording never stops because of it**, but when the
drive is completely full, writes fail (the banner then says "Recording is failing"). The banner
tells you what to do:

1. Without cloud sync: **Set up cloud sync** with Amazon S3, so images are uploaded.
2. With cloud sync: **Archive images**. On the Data page, each experiment has an
   **Archive images** button. It shows how many of its images are on this drive and how many are
   already uploaded, offers **Download images first (zip)**, and then deletes the local copies of
   uploaded images. Before deleting each file it asks S3 for it and compares sizes; anything not
   confirmed is kept, and so is the calibration metadata. Archived images stay in their captures
   and open from S3 (through 10-minute links) as long as cloud sync is on.
3. Delete old database backups (Settings → System → Database backups) if they share the drive.

**Database backups.** Every day at 03:15 (Settings → System → Database backups) the database is
copied with SQLite's online backup (consistent while HORTIS writes), checked, and stored as
`hortis-YYYYMMDD-HHMM.db`; the last 7 daily copies are kept. If HORTIS was off at that time, the
backup runs when it starts. **Back up now** makes a manual copy (kept until you delete it), and a
copy is made automatically before any database upgrade (`…-before-v2.db`). Each backup can be
downloaded or deleted from the same panel. The default folder is `data/backups/`, which protects
against a deleted or damaged database but not against a dead drive: set the folder to another
drive for that, and use cloud sync (which also uploads a database copy every day) for an
off-site copy.

**Self-check.** At start-up and once a day HORTIS runs SQLite's integrity check, and every
minute it makes a tiny test write. Problems appear in the same banner:

| Banner | What happened | What HORTIS did |
|---|---|---|
| Recording is failing | the database can't be written (drive full, read-only, unplugged) | nothing it can do: free space or reconnect the drive |
| The database file is damaged | the integrity check found errors | kept running on it; restore a backup |
| The database file was replaced | `hortis.db` was deleted while HORTIS ran | created a new, empty database at once so recording continues |
| The database was damaged and has been replaced | `hortis.db` couldn't be opened at start-up | kept it as `hortis.db.damaged-<time>`, started a new, empty one |
| Database backup failed / No recent database backup | see the message (folder missing, no permission, drive full) | keeps trying every day |

The last two kinds can be dismissed once you've dealt with them.

## Restoring a backup

A restore replaces the database with a backup: everything recorded after that backup is not in
it (the image files stay on disk, but captures after the backup are no longer listed).

```bash
sudo systemctl stop hortis
cd ~/repo/hortis_interface/data                 # or your HORTIS_DATA_DIR
mv hortis.db hortis.db.replaced-$(date +%Y%m%d-%H%M)   # keep the current file, just in case
rm -f hortis.db-wal hortis.db-shm
cp backups/hortis-20261216-0315.db hortis.db     # the backup you chose
sudo systemctl start hortis
```

To use a downloaded backup, copy it to the Pi first (e.g. `scp`). A backup from an older HORTIS
version is upgraded automatically when HORTIS starts. To look inside a backup without
restoring it, open it with DB Browser for SQLite or Python's `sqlite3`.

## Connecting the hardware

### MQTT broker and sensor nodes

The atmino and nutrino nodes publish to an MQTT broker. To run one on the Pi, use
`sudo bash scripts/install.sh --with-broker`, which does the same as:

```bash
sudo apt install mosquitto mosquitto-clients
# allow the nodes on the network to connect (Mosquitto 2 only listens locally by default):
printf 'listener 1883\nallow_anonymous true\n' | sudo tee /etc/mosquitto/conf.d/hortis.conf
sudo systemctl restart mosquitto
```

Then set the broker in **Settings → System** (`127.0.0.1` when it runs on the same Pi), and in
each node's captive portal (see the firmware READMEs).

**Flashing the nodes.** Ready-made firmware is on the releases pages of
[atmino](https://github.com/Horticultural-Observation-and-Robotics/atmino_pico_firmware/releases/latest)
and [nutrino](https://github.com/Horticultural-Observation-and-Robotics/nutrino_pico_firmware/releases/latest):
download the `.uf2` for your board (`-pico2_w` or `-pico_w`), hold BOOTSEL while plugging the Pico
into USB, and copy the file to the drive that appears. HORTIS needs firmware 1.0.0 or later to tell
several nodes apart.

**Several nodes.** From firmware 1.0.0 (atmino and nutrino), each node publishes under its hostname, e.g. `atmino/atmino-room1/sensor_out`
and `nutrino/nutrino-tankA/sensor_out`. Give every node a different hostname that says where it
is, on its configuration page (`http://<node ip>/`). When a node first publishes, HORTIS adds it to
the plugin's **Nodes** list (Settings → Plugins → Atmino or Nutrino → Settings); give it a name
there, and for a nutrino, its tank's empty and full distances. Nodes with firmware before 1.0.0 (topic
`atmino/sensor_out`, `nutrino/sensor_out`) still work, as the node named `atmino` or `nutrino`;
only one node per kind can do that, so update the firmware before adding a second one. Check the traffic with
`mosquitto_sub -h <broker> -t '#' -v`. On a shared network, set up users instead of
`allow_anonymous`; HORTIS takes a username and password.

### Kasa plugs

Enable **Kasa smart plugs**, press **Discover plugs** in its panel and **Add** each plug, then
set its kind (light, pump...) in the plugin's settings. Give the plugs fixed addresses in your
router (DHCP reservation): HORTIS finds them by IP address. Tapo and newer Kasa plugs need your
TP-Link account e-mail and password in the plugin's secrets.

### Motion platform (kiichigo)

1. Flash the kiichigo firmware and go through its *First power-up checklist* (units,
   directions, homing) with its own examples first.
2. Plug the controller in by USB. It appears as `/dev/ttyACM0` (check with
   `ls /dev/ttyACM*`). The install script puts the user in the `dialout` group, which the
   serial port needs (by hand: `sudo usermod -aG dialout pi`, then log in again).
3. Enable **Motion platform**, set the port, and set the workspace limits to your frame.
4. On the Motion platform page: **Motors on**, **Home**, then jog to check directions.

No hardware yet? kiichigo's C++ simulator (`./build-tests/kiichigo_sim`) prints a
`/dev/pts/N` port: put that in the port setting.

### Cameras (campi)

Install campi on the camera's Pi (see campi_server's INSTALL.md), then enable **Cameras** and
set its URL, e.g. `http://192.168.1.241:5000`. `streams` picks what each capture saves, e.g.
`rgb,depth` for an OAK camera's rgbd pipeline (empty: campi's default stream).

## Updating

Each version is a [release](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/releases)
with notes on what changed. Read them before updating; a new **major** version (2.0.0) can need
something else updated too (a plugin, the firmware of a node). To move the Pi to a release:

```bash
cd ~/repo/hortis_interface
git fetch --tags
git checkout v1.0.1                  # the release you want
sudo bash scripts/install.sh         # updates the packages and kiichigo, restarts the service
```

`git describe --tags` shows which release the Pi is on. Going back works the same way: check out
the older tag and run the install script. So far, database upgrades only add tables and columns,
which an older version ignores, so it still opens the database; the release notes will say if a
version ever changes that. The `-before-vN` backup made at each upgrade is the way back to the
database exactly as it was (see [Restoring a backup](#restoring-a-backup)).

To follow the development version instead (the newest changes, before they are released):

```bash
git checkout main && git pull && sudo bash scripts/install.sh
```

Settings and data are kept. A plugin whose settings changed shape keeps working: stored values
that no longer fit are replaced by defaults and a note is shown in Settings → Plugins.

## Troubleshooting

| Symptom | Check |
|---|---|
| Page loads but nothing updates live; "Reconnecting" in the header | The browser lost the Socket.IO connection: network, or the server restarted. It reconnects by itself. |
| MQTT shows "connecting" forever | Broker address and port in Settings → System; `mosquitto_sub -h <broker> -t '#'` from the Pi; Mosquitto's `listener` line. |
| A sensor panel says "stale" | The node stopped publishing: power, Wi-Fi, or its broker address. Its USB console prints the JSON every second. |
| A switch says "not answering" | The plug's IP changed (reserve it in the router), it's unplugged, or it needs TP-Link credentials. |
| Motion: "no INFO reply" | Wrong port, firmware not running, or another program (a kiichigo example, a serial monitor) has the port open. |
| Motion: "not homed" / `NOT_HOMED` | Home first. Disabling the motors forgets homing (the axes can be pushed by hand). |
| Camera: "camera server not reachable" | campi's URL, and that campi is running (`systemctl status campi` on the camera Pi). |
| A plugin shows an error | Settings → Plugins shows it, Settings → Log has the traceback. Fix the setting and press Restart. |
| A yellow or red banner on every page | Read it: it says what's wrong and has buttons for the fix (see [Storage, backups and archiving](#storage-backups-and-archiving)). |
| A plugin can't be enabled: "... is missing" | Press its **Install / update** button and read the output under it. |
| Install buttons are greyed out | Another plugin's install is running, the plugin is enabled (Uninstall), or the script needs root without passwordless sudo (the card says which and shows the command). |
