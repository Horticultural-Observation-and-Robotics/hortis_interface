# Motion platform (kiichigo)

The HORTIS gantry moves the cameras over the crop. Its stepper motors are driven by the
**kiichigo** motion controller: a Raspberry Pi Pico 2 W on the kiichigo motherboard, running the
[kiichigoMotion](https://github.com/mohas95/kiichigoMotion) firmware. HORTIS plans every move and
streams the positions to the controller over USB; the controller turns them into step pulses and
handles everything that has to be real-time or safe: step timing, velocity and acceleration
limits, limit switches, homing, soft limits, and stopping by itself if HORTIS goes quiet.

| | |
|---|---|
| Controller | kiichigo motherboard rev 2.0 with a Raspberry Pi Pico 2 W |
| Drivers | Toshiba TB67S128FTG stepper drivers (two motors on x, one each on y and z) |
| Limit switches | one per axis, read through an MCP23S17 GPIO expander |
| Power | 24 V supply for the motors |
| Connects to HORTIS | USB (`/dev/ttyACM0`) |
| Version | **kiichigo 2.x** (HORTIS installs the library 2.0.0): see [Compatible versions](../getting-started/platforms.md#compatible-versions) |
| Documentation | [kiichigo motion docs](https://mohas95.github.io/kiichigoMotion/): board reference, schematic, first power-up, tuning |
| HORTIS plugin | [Motion platform](../plugins/motion.md) |

!!! photo "Photo to add: the gantry"
    The gantry over the grow area, with the axes (x, y, z) marked, and the controller board with
    its motor, switch and power connectors. Save as `docs/assets/photos/gantry.jpg` and
    `docs/assets/photos/kiichigo-board.jpg`.

## Axes and units

Positions are in **millimetres**, on three axes: `x`, `y`, `z`. On every axis, 0 is at the limit
switch and positive points away from it; homing finds the switch. Steps per millimetre, pulleys,
directions and the maximum speed and acceleration of each axis are set in the firmware
(`firmware/main.cpp`), not in HORTIS. HORTIS's own settings are the workspace limits (where the
gantry may go) and a speed fraction of those maxima.

## Setting it up

1. **Firmware:** flash the controller with the firmware of the kiichigo release HORTIS uses,
   [v2.0.0](https://github.com/mohas95/kiichigoMotion/releases/tag/v2.0.0): the
   `kiichigoMotion-2.0.0-<board>.uf2` for your Pico (hold BOOTSEL while plugging it in, then copy
   the file to the drive that appears). Then go through its
   [first power-up checklist](https://mohas95.github.io/kiichigoMotion/) (units, directions,
   homing) with its own examples, before HORTIS drives it.
2. **Python library:** HORTIS's install script installs the `kiichigo` library from the same
   release (see [Install → The kiichigo library](../getting-started/install.md#the-kiichigo-library)).
   Firmware and library must come from the **same release**: the library refuses a controller
   whose protocol version differs.
3. **Connect:** plug the controller in by USB; it appears as `/dev/ttyACM0` (`ls /dev/ttyACM*`).
   HORTIS's user must be in the `dialout` group (the install script does it).
4. **In HORTIS:** enable **Motion platform**, set the **port** and the **workspace limits** of your
   frame, then on the Motion platform page: **Motors on**, **Home**, and jog each axis to check its
   direction. See [Motion platform (guide)](../guide/motion.md).

No hardware yet? kiichigoMotion's simulator prints a `/dev/pts/N` port: put that in the port
setting, and HORTIS drives the simulated gantry.

## Safety

- The **E-STOP** button in HORTIS stops at once; the controller also stops by itself if HORTIS
  stops sending setpoints (its watchdog). Both are written in the [logbook](../guide/logbook.md).
- The controller enforces the soft limits and the limit switches itself, whatever it is sent.
- **Motors off** releases the axes, which can then be pushed by hand, and forgets homing.
