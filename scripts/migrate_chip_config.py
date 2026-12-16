#!/usr/bin/env python3
"""
Import settings from a chip_interface installation into HORTIS.

    python scripts/migrate_chip_config.py ~/repo/chip_interface/config            # preview
    python scripts/migrate_chip_config.py ~/repo/chip_interface/config --write    # apply

What is imported (into HORTIS's config folder, default ./config or $HORTIS_CONFIG_DIR):

    atmino.json / nutrino.json   MQTT broker host, port, user and password -> system settings
                                 sensor topics -> atmino / nutrino plugin settings
    platform_control.json        every "kasa_plug" entry -> a plug in the kasa plugin, and its
                                 schedule and auto mode -> the switch kasa.<key>. Lights are
                                 recognised by "light" in the key or label, pumps by "pump".
    spatial.json                 serial port -> motion plugin; workspace limits; waypoints;
                                 routine schedule. camera_server -> the camera plugin.
    experiments.json             the active experiment id is created and made active on the
                                 next start (see the note printed at the end).

Nothing is changed without --write, and existing HORTIS files are backed up as *.bak first.
Run it while HORTIS is stopped. The old schedules are copied block by block; a pump with one
block per hour can be replaced by a single cycle block on the Switches page afterwards.

The old SQLite database is not converted: its tables differ. Keep it (or export it) for the
data recorded before the move.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hortis import paths  # noqa: E402
from hortis.core.schedule import validate_blocks  # noqa: E402


def load(folder: Path, name: str) -> dict:
    p = folder / name
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except ValueError as e:
        print(f"  ! {name}: not valid JSON ({e}), skipped")
        return {}


def val(entry, default=None):
    return entry.get("set_to", default) if isinstance(entry, dict) else default


def key_of(text: str) -> str:
    k = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "switch"
    return k if k[0].isalpha() else f"s_{k}"


def kind_of(text: str) -> str:
    t = text.lower()
    for word, kind in (("light", "light"), ("led", "light"), ("lamp", "light"), ("pump", "pump"),
                       ("fan", "fan"), ("heat", "heater"), ("valve", "valve")):
        if word in t:
            return kind
    return "other"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("chip_config", type=Path, help="chip_interface's config folder")
    ap.add_argument("--config-dir", type=Path, default=None, help="HORTIS config folder (default: ./config)")
    ap.add_argument("--write", action="store_true", help="write the files (default: preview only)")
    args = ap.parse_args()
    src = args.chip_config.expanduser()
    dest = (args.config_dir or paths.config_dir()).expanduser()
    if not src.is_dir():
        sys.exit(f"{src} is not a folder")

    files: dict = {}          # relative path -> data
    notes = []

    def merge(rel: str, data: dict) -> None:
        current = files.get(rel)
        if current is None:
            p = dest / rel
            current = json.loads(p.read_text()) if p.exists() else {}
        current.update(data)
        files[rel] = current

    # ---- MQTT broker and sensor topics
    for name, plugin in (("atmino.json", "atmino"), ("nutrino.json", "nutrino")):
        c = load(src, name)
        if not c:
            continue
        if val(c.get("mqtt_broker_address")):
            merge("system.json", {"mqtt_host": val(c["mqtt_broker_address"]),
                                  "mqtt_port": int(val(c.get("mqtt_broker_port"), 1883) or 1883),
                                  "mqtt_username": val(c.get("mqtt_user"), "") or ""})
            if val(c.get("mqtt_pwd")):
                merge("system_secrets.json", {"mqtt_password": val(c["mqtt_pwd"])})
        if val(c.get("mqtt_sub_topic")):
            # chip_interface's nodes published without their hostname in the topic: that is the
            # "older firmware" topic now, read as the node named after the plugin.
            topic = val(c["mqtt_sub_topic"])
            key = "topic" if "+" in topic.split("/") else "legacy_topic"
            merge(f"plugins/{plugin}/settings.json", {key: topic})
        print(f"  {name}: broker and topic")

    # ---- Kasa plugs and schedules
    pc = load(src, "platform_control.json")
    plugs, switch_cfg = [], {}
    for k, entry in pc.items():
        if not isinstance(entry, dict) or entry.get("type") != "kasa_plug" or not val(entry):
            continue
        label = entry.get("label") or k
        key = key_of(k)
        kind = kind_of(f"{k} {label}")
        plugs.append({"key": key, "name": label, "host": val(entry), "kind": kind})
        try:
            blocks = validate_blocks(entry.get("schedule") or [])
        except ValueError as e:
            notes.append(f"{label}: schedule not imported ({e})")
            blocks = []
        switch_cfg[f"kasa.{key}"] = {"mode": "auto" if entry.get("auto_enabled") and blocks else "manual",
                                     "schedule": blocks, "override": None}
        print(f"  platform_control.json: {label} -> kasa.{key} ({kind}, {len(blocks)} schedule blocks)")
        if len(blocks) > 6:
            notes.append(f"kasa.{key} has {len(blocks)} blocks: consider one cycle block instead (Switches page)")
    if plugs:
        merge("plugins/kasa/settings.json", {"plugs": plugs})
        merge("switches.json", switch_cfg)

    # ---- motion platform and camera
    sp = load(src, "spatial.json")
    motion = {}
    for k, entry in sp.items():
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "serial_port" and val(entry):
            motion["port"] = val(entry)
        elif entry.get("type") == "linear_gantry_config":
            lim = entry.get("frame_limits_mm", {})
            for a in ("x", "y", "z"):
                if a in lim:
                    motion[f"{a}_min"], motion[f"{a}_max"] = 0.0, float(lim[a])
            home = entry.get("default_home_pose", {})
            motion.update({f"park_{a}": float(home.get(a, 0)) for a in ("x", "y", "z")})
            vmax = float(entry.get("max_linear_vel") or 0)
            motion["waypoints"] = [{"name": f"P{i}", "x": float(p.get("x", 0)), "y": float(p.get("y", 0)),
                                    "z": float(p.get("z", 0)), "settle_s": 1.0, "speed": 0}
                                   for i, p in enumerate(entry.get("motion_routine", []), 1)]
            if entry.get("routine_schedule"):
                motion["routine_schedule"] = list(entry["routine_schedule"])
            notes.append("motion: velocities now come from the kiichigo firmware's joint limits; "
                         f"the old max_linear_vel ({vmax:g} mm/s) is not used. Check mm-per-rev and home "
                         "directions in kiichigoFirmware/firmware/main.cpp instead.")
        elif k == "camera_server" and val(entry):
            merge("plugins/camera/settings.json", {"cameras": [
                {"key": "top", "name": "Camera", "url": val(entry), "streams": "", "view_stream": ""}]})
            print(f"  spatial.json: camera server {val(entry)}")
    if motion:
        merge("plugins/motion/settings.json", motion)
        print(f"  spatial.json: motion port {motion.get('port')}, {len(motion.get('waypoints', []))} waypoints")

    # ---- plugins to enable
    enable = [n for n, cond in (("atmino", (src / "atmino.json").exists()), ("nutrino", (src / "nutrino.json").exists()),
                                ("kasa", bool(plugs)), ("motion", bool(motion)),
                                ("camera", "plugins/camera/settings.json" in files)) if cond]
    state = json.loads((dest / "plugins.json").read_text()) if (dest / "plugins.json").exists() else {}
    state.setdefault("enabled", [])
    state["enabled"] += [n for n in enable if n not in state["enabled"]]
    files["plugins.json"] = state

    exp = load(src, "experiments.json")
    if val(exp.get("active_experiment")):
        notes.append(f"create the experiment {val(exp['active_experiment'])} on the Data page to continue it")

    print(f"\n{'Writing' if args.write else 'Would write'} into {dest}:")
    for rel, data in files.items():
        print(f"  {rel}")
        if args.write:
            p = dest / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists():
                shutil.copy2(p, p.with_suffix(p.suffix + ".bak"))
            p.write_text(json.dumps(data, indent=2) + "\n")
            if "secrets" in rel:
                p.chmod(0o600)
    for n in notes:
        print(f"note: {n}")
    if not args.write:
        print("\nPreview only. Add --write to apply.")


if __name__ == "__main__":
    main()
