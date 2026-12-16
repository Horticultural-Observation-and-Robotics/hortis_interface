# Atmino environment node

The atmino node measures the air around the crop: temperature, relative humidity, CO₂ and light,
and publishes the readings over Wi-Fi (MQTT) every second. Any number of nodes can report to
one HORTIS, e.g. one per room or shelf.

| | |
|---|---|
| Board | Raspberry Pi **Pico W** or **Pico 2 W** |
| Firmware | [atmino_pico_firmware](https://github.com/Horticultural-Observation-and-Robotics/atmino_pico_firmware), **1.0.0 or later** |
| Talks to HORTIS | MQTT topic `atmino/<hostname>/sensor_out` |
| HORTIS plugin | [Atmino environment](../plugins/atmino.md) |

!!! photo "Photo to add: an assembled atmino node"
    The node with its sensors connected, and one mounted in the grow area. Save as
    `docs/assets/photos/atmino-node.jpg` and `docs/assets/photos/atmino-mounted.jpg`.

## Sensors and wiring

| Sensor | Measures | Interface | Pico pins |
|---|---|---|---|
| Sensirion SHT35 | air temperature, relative humidity | I²C0, 100 kHz, address 0x44 | SDA GPIO 4, SCL GPIO 5 |
| SenseAir K30 | CO₂ | I²C1, 100 kHz, address 0x68 | SDA GPIO 6, SCL GPIO 7 |
| PAR sensor (analog) | light, as a voltage | ADC0 | GPIO 26 |

The K30 draws peaks of 300 mA or more while it samples: power the node from a supply that can
deliver that. The firmware repository is the reference for the wiring; this table is copied from
firmware 1.0.0.

!!! photo "Photo to add: the wiring"
    A close-up of the sensor connections to the Pico, matching the table. Save as
    `docs/assets/photos/atmino-wiring.jpg`.

## Readings

```json
{"co2_ppm": 612.0, "humidity_pct": 48.21, "par": 812.4, "temperature_c": 21.37}
```

| Key | Unit |
|---|---|
| `temperature_c` | °C |
| `humidity_pct` | % relative humidity |
| `co2_ppm` | ppm |
| `par` | mV from the PAR sensor (not yet µmol m⁻² s⁻¹: apply your sensor's factor) |

A sensor that fails is sent as `null`, and comes back by itself when it answers again.

## Flashing and setting up

1. **Flash:** download `atmino-<version>-pico2_w.uf2` (Pico 2 W) or `...-pico_w.uf2` (Pico W)
   from the [latest release](https://github.com/Horticultural-Observation-and-Robotics/atmino_pico_firmware/releases/latest).
   Hold **BOOTSEL** while plugging the Pico into USB, and copy the file to the drive that appears.
2. **Wi-Fi:** with no saved network, the node opens a setup network **PicoSetup** (password
   `pico1234`). Join it with a phone, open `http://192.168.4.1/` and enter your Wi-Fi.
3. **Broker and hostname:** find the node's address in your router, open `http://<address>/`, and
   set the MQTT broker (the HORTIS Pi's address if the broker runs there) and a **hostname** that
   says where it is, e.g. `atmino-room1`. The node reboots.
4. **In HORTIS:** with the Atmino plugin enabled, the node appears by itself. Name it in the
   plugin's **Nodes** setting. See [Sensor nodes](../guide/sensors.md).

The USB serial console prints the firmware version and the topic at start-up, and the readings
every second: handy for checking the sensors without MQTT. Building the firmware yourself, and
the full details: the [firmware README](https://github.com/Horticultural-Observation-and-Robotics/atmino_pico_firmware#readme).
