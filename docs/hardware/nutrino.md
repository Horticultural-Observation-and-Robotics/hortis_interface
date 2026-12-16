# Nutrino nutrient tank node

The nutrino node monitors a nutrient tank: pH, EC (electrical conductivity), water temperature
and the water level, and publishes them over Wi-Fi (MQTT) every second. pH and EC are
temperature-compensated, and both probes can be calibrated from HORTIS. Any number of nodes can
report to one HORTIS, one per tank.

| | |
|---|---|
| Board | Raspberry Pi **Pico W** or **Pico 2 W**, on the nutrino PCB |
| Firmware | [nutrino_pico_firmware](https://github.com/Horticultural-Observation-and-Robotics/nutrino_pico_firmware), **1.0.0 or later** |
| Talks to HORTIS | MQTT topics `nutrino/<hostname>/sensor_out`, `/status_out`, `/cmd` |
| HORTIS plugin | [Nutrino nutrient tank](../plugins/nutrino.md) |
| Circuit | circuit diagram, PCB design and CAD files in the firmware repository's [`assets` folder](https://github.com/Horticultural-Observation-and-Robotics/nutrino_pico_firmware/tree/main/assets) |

!!! photo "Photo to add: an assembled nutrino node"
    The node on its PCB with the probes connected, and installed on a tank (probes in the
    solution, the level sensor above it). Save as `docs/assets/photos/nutrino-node.jpg` and
    `docs/assets/photos/nutrino-tank.jpg`.

## Sensors and wiring

| Sensor | Measures | Interface | Pico pin |
|---|---|---|---|
| DFRobot Gravity pH (v2) | pH | ADC1 | GP27 |
| DFRobot Gravity EC | EC | ADC2 | GP28 |
| DS18B20 | water temperature | 1-Wire (4.7 kΩ pull-up on the board) | GP1 |
| DFRobot A02YYUW | distance to the water surface | UART1, 9600 baud | GP4 (TX), GP5 (RX) |

The firmware repository is the reference for the wiring; this table is copied from firmware 1.0.0.

## Readings

```json
{"compensation_temp_c": 21.44, "distance_mm": 412.0, "ec_ms_cm": 1.38, "ec_voltage_mv": 226.4,
 "ph": 6.12, "ph_voltage_mv": 1745.2, "temp_fallback": 0, "temperature_c": 21.44}
```

| Key | Meaning |
|---|---|
| `ph`, `ec_ms_cm` | pH, and EC in mS/cm, temperature-compensated |
| `temperature_c` | water temperature, °C |
| `distance_mm` | from the ultrasonic sensor down to the water |
| `level_pct` | tank level, added by HORTIS once the tank's empty and full distances are set |
| `ph_voltage_mv`, `ec_voltage_mv` | raw probe voltages |
| `compensation_temp_c`, `temp_fallback` | the temperature used for compensation; `temp_fallback = 1` when the DS18B20 failed and 25 °C was used |

## Tank level

HORTIS turns the distance into a level. In the plugin's **Nodes** setting, give each tank:

- **Empty at**: the sensor-to-water distance with the tank empty;
- **Full at**: the distance with the tank full.

Measure both with the node itself (the *Distance to water* tile). Leave both at 0 for no level.

## Flashing and setting up

1. **Flash:** download `nutrino-<version>-pico2_w.uf2` or `...-pico_w.uf2` from the
   [latest release](https://github.com/Horticultural-Observation-and-Robotics/nutrino_pico_firmware/releases/latest),
   hold **BOOTSEL** while plugging the Pico into USB, and copy the file to the drive that appears.
2. **Wi-Fi:** join the node's setup network **PicoSetup** (password `pico1234`), open
   `http://192.168.4.1/` and enter your Wi-Fi.
3. **Broker and hostname:** open `http://<node address>/` and set the MQTT broker and a hostname
   that names the tank, e.g. `nutrino-tankA`.
4. **In HORTIS:** the node appears in the Nutrino plugin's **Nodes**. Name it, enter its tank's
   distances, then [calibrate the probes](../guide/sensors.md#calibrating-the-nutrinos-probes).

Full details, including the calibration procedure and building the firmware: the
[firmware README](https://github.com/Horticultural-Observation-and-Robotics/nutrino_pico_firmware#readme).
