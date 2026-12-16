# Roadmap

Ideas that have been thought through but not built yet, with what we already worked out, so
whoever picks one up doesn't start from zero. Nothing here is a commitment; an item moves to
[CHANGES.md](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/blob/main/CHANGES.md) when it is built.

**Contents:** [Several motion platforms](#several-motion-platforms)

## Several motion platforms

*Status: parked (2026-12-16). Too much for now; today's single gantry is enough.*

**Goal.** Run two or more HORTIS gantries, each with its own kiichigo controller, from one HORTIS,
for example one per grow bed.

**Why it isn't just "another USB device and its settings"** (unlike several atmino or nutrino
nodes, which publish under their own names over MQTT):

1. **Telling the boards apart.** A kiichigo controller doesn't name itself: its INFO message has
   the protocol version, timing and joints, but no ID. And `/dev/ttyACM0` / `ttyACM1` are
   assigned in whatever order the boards come up, so after a reboot one gantry's limits, homing
   and waypoints could drive the other. That is a hardware risk.
2. **Each platform is a whole setup**: workspace limits and speed, waypoints, routine schedule,
   imaging lights, E-STOP, jobs, pose, panel and page. A list of platforms in one plugin's settings
   would need a list of waypoint lists, which the settings form can't draw, and one page for all
   gantries would be crowded.
3. **Captures don't know which gantry they belong to.** A capture asks every provider, so a
   routine stop on gantry A would also store gantry B's pose and B's camera images under A's
   waypoint. Only one capture runs at a time, so two routines running together would take turns at
   every stop.
4. **Shared imaging lights.** If two routines turn the same lights on, the first to finish
   must not switch them off while the other is still photographing.

**Design sketched so far**

- **Stable ports.** Configure each platform by its `/dev/serial/by-id/...` path. The kiichigo
  board is a Pico, which reports its unique board ID as its USB serial number, so the path
  (`/dev/serial/by-id/usb-Raspberry_Pi_Pico_E6614C311B7E9A2F-if00`) follows the board, not the
  order it was plugged in. `system.serial_ports()` already returns each port's serial number; the
  settings field should suggest the by-id paths. Boards are not added automatically: assigning
  a board to a gantry is a deliberate step.
- **Plugin instances**, a platform feature: "Add another" on a plugin creates a second instance
  (`motion`, `motion_2`, with names such as "Bed A" and "Bed B"), each with its own settings,
  panel, page, routes (`/plugins/motion_2/...`), capture provider (`motion.bed_a`), pose readings
  (`device_id = bed_a`) and routine. Same code, run twice; useful for any plugin that drives one
  device per instance. Affects the plugin manager (instance records, config folders per
  instance), the Settings page, and switch/provider/event names.
- **Platform-scoped captures.** Cameras (and optionally sensor nodes) get a "belongs to
  platform" setting. A routine capture includes that platform's cameras and pose, plus shared
  providers (switches, sensors). `CaptureService.capture()` already accepts a list of providers;
  `ctx.capture()` would need to pass one. The capture's `location` records the platform, so
  analysis can tell Bed A's waypoint 3 from Bed B's.
- **Lights.** Either run routines one after another (a platform-wide routine queue), or count
  who needs the imaging lights, so they are restored only when the last routine is done.

**Open questions** (decide before building)

- Separate beds with their own cameras, or a shared workspace? Shared would need collision
  avoidance, a much bigger project, and is out of scope for this item.
- Routines at the same time, or one after another? One after another is simpler and avoids the
  lights problem.
- Do the gantries share imaging lights?
- Existing data: today's pose readings have `device_id = motion` and captures name the provider
  `motion`. The first instance should keep those names so older data stays continuous.
