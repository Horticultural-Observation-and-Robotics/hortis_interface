# MQTT broker

The sensor nodes don't talk to HORTIS directly: they publish to an **MQTT broker**, a small
message server, and HORTIS subscribes to it. The broker can run on the HORTIS Pi itself (the usual
setup) or anywhere on the network.

| | |
|---|---|
| Software | Mosquitto 2, or any MQTT 3.1.1 / 5 broker |
| Port | 1883 (MQTT), or TLS |
| Set in HORTIS | Settings → System → MQTT broker |
| Set on each node | its configuration page (`http://<node address>/`) |

## On the HORTIS Pi

`sudo bash scripts/install.sh --with-broker` installs and configures Mosquitto. It does the same
as:

```bash
sudo apt install mosquitto mosquitto-clients
# allow the nodes on the network to connect (Mosquitto 2 only listens locally by default):
printf 'listener 1883\nallow_anonymous true\n' | sudo tee /etc/mosquitto/conf.d/hortis.conf
sudo systemctl restart mosquitto
```

Then in **Settings → System → MQTT broker**, set the address to `127.0.0.1`. On each node's
configuration page, set the broker to the HORTIS Pi's address. The header shows *MQTT connected*
once HORTIS is connected.

On a shared network, set up Mosquitto users instead of `allow_anonymous`; HORTIS and the nodes both
take a username and password.

## Topics

| Topic | From | Content |
|---|---|---|
| `atmino/<hostname>/sensor_out` | atmino nodes | readings (JSON), every second |
| `nutrino/<hostname>/sensor_out` | nutrino nodes | readings (JSON), every second |
| `nutrino/<hostname>/status_out` | nutrino nodes | calibration progress and results (text) |
| `nutrino/<hostname>/cmd` | HORTIS | calibration commands: `calph`, `calec`, `cancel` |

Nodes with firmware before 1.0.0 use the same topics without `<hostname>`. To watch the traffic:

```bash
mosquitto_sub -h <broker> -t '#' -v
```
