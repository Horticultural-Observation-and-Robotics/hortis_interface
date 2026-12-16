# Motion platform

The **Motion platform** page drives the HORTIS gantry through its kiichigo controller: manual
moves, homing, the waypoints of your trays, and **scan routines** that visit them on a schedule
and take a capture at each one. The same controls are in the dashboard panel. Setting up the
hardware: [Motion platform (kiichigo)](../hardware/gantry.md).

![The Motion platform page](../assets/screenshots/motion.png){ .screenshot }

## Controls

| | |
|---|---|
| **E-STOP** | stops at once and puts the controller in alarm. **Clear alarm** to continue. An E-STOP is written in the [logbook](logbook.md) |
| **Stop** | stops the current move, and a running routine, smoothly |
| **Motors on / Motors off** | energise or release the motors. Off, the axes can be moved by hand, and the position is no longer known: home again |
| **Home** | runs each axis to its limit switch to find zero. Needed after power-up, after Motors off, and recommended before each routine |
| **Jog** | x+, x−, y+, y−, z+, z− by the chosen step (1, 10, 50 or 100 mm) |
| **Go to** | type a position (empty fields keep their axis), or click the workspace map to pick x and y |
| **Connect / Disconnect** | the USB connection; it reconnects by itself if the cable is pulled |

The workspace map is a top view of the frame with the gantry's position and the waypoints in
visiting order. Every target is checked against the **workspace limits** (x, y, z min/max in the
plugin's settings) before the gantry moves.

Moves are smooth (minimum-jerk), at **Speed** × each axis's maximum velocity and acceleration,
which are set in the controller's firmware. Positions are in millimetres.

## Waypoints

A waypoint is a position (x, y, z), a name, how long to **settle** there before capturing, and
optionally its own speed. On the page:

- **Add current position** adds where the gantry is now: jog to a tray, then add it.
- Edit names and coordinates in the table, reorder with ▲, remove with ✕, and **Go** moves there.
- **Save waypoints** keeps the changes.

## Routines

A routine visits the waypoints in order and takes a [capture event](experiments.md) at each one
(images from every camera, every sensor's values, the pose and the switches), all tagged with the
routine's run id and the waypoint. **Run routine** starts one now; **Abort routine** stops it.

To run routines automatically, turn on **Run on schedule** and set the **Times**:

| Times | Runs |
|---|---|
| `12:30` | once a day at 12:30 |
| `06:00-21:00;60` | every 60 minutes from 06:00 to 21:00 |
| `22:00-02:00;30` | every 30 minutes, across midnight |

Several entries can be combined. In the plugin's settings (Routine group):

| Setting | |
|---|---|
| **Home before routine** | home at the start of every routine (recommended: the controller is open loop, homing removes lost steps) |
| **Disable after routine** | release the motors between routines (cooler, quieter) |
| **Park x / y / z** | where the gantry waits after a routine |
| **Imaging switches** | switches turned on during a routine (e.g. lights for imaging), and back off after it if they were off |
| **Lights settle** | how long to wait after turning them on |
| **Capture at waypoints** | off: visit the waypoints without capturing |

A scheduled routine is skipped (and logged) if the controller isn't connected.

## The pose in the data

While the gantry moves, its position is stored as `pose` readings, at most every **Log interval**
(10 s by default). Every capture includes the full pose. See the
[Data reference](../DATA.md#readings-all-time-series-in-one-table).

## Alarms

| Alarm | Meaning | Logbook entry |
|---|---|---|
| E-STOP | the E-STOP button (in HORTIS or on the controller) | *E-STOP pressed in HORTIS...* or *E-STOP: ... emergency stop on the controller* |
| Limit switch | an axis hit a limit switch outside homing | *Motion alarm: limit switch hit on x...* |
| Homing failed | an axis didn't find its switch | *Motion alarm: homing failed on z.* |
| Watchdog stop | the controller stopped a move because HORTIS stopped sending (connection or server stalled) | *The motion controller stopped a move by itself...* |

After an alarm: check the gantry, **Clear alarm**, then **Home**.
