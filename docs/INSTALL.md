# Installing HORTIS

HORTIS runs on any Linux computer with Python 3.9 or newer. These steps assume a Raspberry Pi
with Raspberry Pi OS (Bookworm or later) and the repositories in `~/repo`.

**Contents:** [Install](#install) · [Run as a service](#run-as-a-service) ·
[Passwordless sudo](#passwordless-sudo) · [Where files go](#where-files-go) ·
[Connecting the hardware](#connecting-the-hardware) · [Updating](#updating) ·
[Troubleshooting](#troubleshooting)

## Install

```bash
sudo apt install python3-venv git
cd ~/repo/hortis_interface
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# Motion platform: the kiichigo host library, from the firmware repository
pip install -e ~/repo/pico_firmware/kiichigoFirmware/host/python

# Optional: cloud sync
pip install influxdb3-python boto3
```

Try it:

```bash
python -m hortis                    # Ctrl-C to stop
```

Open `http://<pi address>:5000`. Options: `--port`, `--host`, `--config-dir`, `--data-dir`,
`--log-level DEBUG`. The same can be set with environment variables (`HORTIS_PORT`, ...).

## Run as a service

`hortis.service` runs HORTIS at boot on port 80, as the `pi` user (it gets permission for
port 80 and the serial port without being root, unlike chip_interface's service).

```bash
# edit User= and the paths first if your user isn't pi or the repo is elsewhere
sudo cp hortis.service /etc/systemd/system/hortis.service
sudo systemctl daemon-reload
sudo systemctl enable --now hortis

systemctl status hortis
journalctl -u hortis -f            # the log (the Settings → Log tab shows the last 1000 lines)
sudo systemctl restart hortis      # after updating the code
```

Stop the old chip_interface service first if it is installed, as both want port 80:
`sudo systemctl disable --now chip_interface`.

## Passwordless sudo

Scanning and joining Wi-Fi networks and rebooting from the Settings page run
`sudo -n nmcli ...` and `sudo -n systemctl reboot`. `-n` never asks for a password: if sudo
would ask, the page shows an error instead. Raspberry Pi OS images before 6.2 allow this for
`pi` by default. Otherwise allow just these commands:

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

The atmino and nutrino nodes publish to an MQTT broker. Run one on the Pi if you don't have one:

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
   `ls /dev/ttyACM*`); the user running HORTIS must be in the `dialout` group
   (`sudo usermod -aG dialout pi`, then log in again; the service file adds it already).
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
source venv/bin/activate && pip install -r requirements.txt
sudo systemctl restart hortis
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
