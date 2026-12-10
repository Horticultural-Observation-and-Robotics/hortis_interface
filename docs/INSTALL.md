# Installing HORTIS

HORTIS runs on any Linux computer with Python 3.9 or newer. These steps assume a Raspberry Pi
with Raspberry Pi OS (Bookworm or later) and the repositories in `~/repo`.

**Contents:** [Quick install](#quick-install-recommended) · [Plugin dependencies](#plugin-dependencies) ·
[The kiichigo library](#the-kiichigo-library) ·
[Manual install](#manual-install) · [Passwordless sudo](#passwordless-sudo) ·
[Where files go](#where-files-go) · [Connecting the hardware](#connecting-the-hardware) ·
[Updating](#updating) · [Troubleshooting](#troubleshooting)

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
| motion | kiichigo, from the kiichigoFirmware repository (below) | `hortis/plugins/motion/install.sh` |
| cloud_sync | influxdb3-python, boto3 (only with `--with-cloud`) | `hortis/plugins/cloud_sync/install.sh` |

The built-in scripts only install Python packages, so they run as HORTIS's own user and need no
sudo. Press **Install / update** again whenever you want the latest version (e.g. python-kasa
after a plug firmware update, kiichigo after flashing new firmware). If the plugin was running,
the card then offers **Restart HORTIS** to load the new code. Uninstall is only possible while
the plugin is disabled. Every script also runs by hand from the HORTIS folder, e.g.
`bash hortis/plugins/kasa/install.sh --uninstall`.

## The kiichigo library

The motion plugin talks to the gantry through `kiichigo`, the Python host library that lives in
the **kiichigoFirmware** repository (`host/python`), next to the firmware it talks to. It isn't
on PyPI, so the motion plugin's install script (run by `scripts/install.sh`, or the Motion
platform card's **Install / update** button) fetches the repository:

- **First run:** clones `https://github.com/mohas95/kiichigoFirmware.git` into
  `vendor/kiichigoFirmware` (git-ignored) and installs `vendor/kiichigoFirmware/host/python` into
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
| `--kiichigo-src PATH` | use a checkout you already have, e.g. `~/repo/pico_firmware/kiichigoFirmware`. It is installed but not pulled. |
| `--no-kiichigo` | skip it; install it later with the Motion platform card's button. |

The same options work on the plugin's script directly, without the `kiichigo-` prefix:
`bash hortis/plugins/motion/install.sh --ref v1.1.0` (the button always runs it without
options: it follows the branch, or stays on the version you pinned). By hand without the script:
`venv/bin/pip install <kiichigoFirmware>/host/python`, or `pip install -e ...` while developing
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
bash hortis/plugins/motion/install.sh                             # motion: clones kiichigoFirmware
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
| Plugin files | `data/<plugin>/` | |

Both folders are created on first start and git-ignored. Long experiments with images fill an
SD card quickly; put the data on a USB drive:

```ini
# in /etc/systemd/system/hortis.service, [Service] section
Environment=HORTIS_DATA_DIR=/media/pi/usbdrive/hortis_data
```

Back up `config/` (settings) and `data/hortis.db` (records). The Data page's
**Download database** gives a consistent copy while HORTIS is running.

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
each node's captive portal (see the firmware READMEs). Check the traffic with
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

```bash
cd ~/repo/hortis_interface
git pull
sudo bash scripts/install.sh        # updates the packages and kiichigo, restarts the service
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
| A plugin can't be enabled: "... is missing" | Press its **Install / update** button and read the output under it. |
| Install buttons are greyed out | Another plugin's install is running, the plugin is enabled (Uninstall), or the script needs root without passwordless sudo (the card says which and shows the command). |
