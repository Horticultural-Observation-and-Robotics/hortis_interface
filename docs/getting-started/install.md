# Install

These steps assume a Raspberry Pi with Raspberry Pi OS (64-bit, Bookworm or later; see
[Supported platforms](platforms.md)) and the repositories in `~/repo`. After installing, go
through the [first setup](first-setup.md).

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
```

To update later, see [Updating](updating.md).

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

- **Which version:** the one this HORTIS release was tested with, written in
  `hortis/plugins/motion/KIICHIGO_VERSION` (now **2.0.0**, the tag `v2.0.0`). See
  [Compatible versions](platforms.md#compatible-versions).
- **First run:** clones `https://github.com/mohas95/kiichigoMotion.git` into
  `vendor/kiichigoMotion` (git-ignored), checks out that tag, and installs
  `vendor/kiichigoMotion/host/python` into the venv.
- **Later runs:** fetch, check out the tested version again (a new HORTIS release may move it),
  and reinstall the package. So updating HORTIS also updates kiichigo when needed.
- It prints the version it installed (`git describe`, e.g. `v2.0.0`) and the protocol version.
  **Flash the firmware from the same release** (`kiichigoMotion-2.0.0-<board>.uf2` on its
  [releases page](https://github.com/mohas95/kiichigoMotion/releases)): `kiichigo.Controller`
  refuses a controller whose protocol version differs, and the motion panel then shows that
  error.

| Option | |
|---|---|
| `--kiichigo-ref REF` | install another tag, branch or commit instead, e.g. `main` to follow kiichigo's development. A branch is pulled on each run that passes it. Runs without the option (and the button) go back to the tested version. Versions before the Python library existed (e.g. `v1.0.0`) are refused with a message. |
| `--kiichigo-repo URL` | clone from a fork or mirror. For a private repository use the SSH URL (`git@github.com:...`) and give the user a deploy key; git never prompts, it fails with a message instead. |
| `--kiichigo-src PATH` | use a checkout you already have, e.g. `/path/to/kiichigoMotion`. It is installed but not pulled. |
| `--no-kiichigo` | skip it; install it later with the Motion platform card's button. |

The same options work on the plugin's script directly, without the `kiichigo-` prefix:
`bash hortis/plugins/motion/install.sh --ref main` (the button always runs it without
options, so it installs the tested version). By hand without the script:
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

HORTIS backs up the database every day by itself (see [Storage and backups](../guide/storage.md)). Also keep a copy of `config/`
(settings and schedules) when you change it; it's small and only changes when you do.
