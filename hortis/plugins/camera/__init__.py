"""
Cameras: images from one or more campi camera servers (campi_server) in every capture event.

For each camera in the ``cameras`` list, a capture event calls campi's data API::

    GET <url>/capture?format=zip&streams=<streams>

which returns the requested streams **from the same moment** (synchronised when they share a
sync group, e.g. rgb + depth on an OAK camera) plus metadata with lens calibration. The plugin
saves them into the capture's folder::

    data/images/<experiment>/<YYYYMMDD>/<capture_id>/
        <camera>_<stream>.png        16-bit PNG for depth (millimetres)
        <camera>_metadata.json       campi's capture metadata (times, camera, calibration)

and records one row per image in the ``images`` table. campi answers 503 while the camera is
reconnecting: the plugin retries a few times, then reports the error for that capture (the
rest of the capture event is still stored).

chip_interface fetched a single ``/lossless_frame`` PNG; the data API gives synchronised
multi-stream captures with calibration, which is what downstream analysis needs.

The panel shows each camera's live view (straight from campi, so it doesn't load this server)
and its health. The health check also reads each server's version (``GET <url>/server``) and
warns when it isn't campi 1.x, the major version this plugin uses (campi changes its major
version before it changes its API in a way that breaks clients).

Endpoints
    GET /plugins/camera/cameras     each camera's url, health and streams
"""

from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path
from typing import Dict, Optional

from hortis.plugin_api import Plugin, PluginDefinition, PythonPackage

CAMPI_MAJOR = 1     # the campi major version whose API this plugin uses


def campi_warning(key: str, version: Optional[str]) -> Optional[str]:
    """A warning when a campi server isn't the major version this plugin uses. None when it is,
    or when its version is unknown (an older campi, or the server didn't answer /server)."""
    if not version:
        return None
    if version.split(".")[0] == str(CAMPI_MAJOR):
        return None
    return (f"{key}: campi {version}, but this HORTIS works with campi {CAMPI_MAJOR}.x: "
            f"update HORTIS, or install campi {CAMPI_MAJOR}.x on that camera")


class CameraPlugin(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.health: Dict[str, dict] = {}

    def start(self) -> None:
        for cam in self.ctx.settings["cameras"]:
            self.ctx.register_capture_provider(lambda req, cam=cam: self.capture(cam, req),
                                               name=f"camera.{cam['key']}",
                                               timeout=self.ctx.settings["timeout_s"] * (self.ctx.settings["retries"] + 1) + 5)
        self.ctx.every(15, self.poll_health, "health")

    # -------------------------------------------------------------- campi calls
    def _get(self, url: str, **params):
        import requests
        return requests.get(url, params=params or None, timeout=self.ctx.settings["timeout_s"])

    def poll_health(self) -> None:
        for cam in self.ctx.settings["cameras"]:
            base = cam["url"].rstrip("/")
            entry = {"url": base, "checked": time.time()}
            try:
                r = self._get(f"{base}/streams")
                r.raise_for_status()
                info = r.json()
                entry.update({"ok": True, "camera": info.get("camera"),
                              "streams": sorted((info.get("streams") or {}).keys()),
                              "default_stream": info.get("default_stream"),
                              "health": info.get("health"), "sync_groups": info.get("sync_groups")})
            except Exception as e:
                entry.update({"ok": False, "error": _short(e)})
            else:
                entry["campi_version"] = self._campi_version(base)
            self.health[cam["key"]] = entry
        self.ctx.emit("health", self.health)

    def _campi_version(self, base: str) -> Optional[str]:
        try:
            r = self._get(f"{base}/server")
            if not r.ok:
                return None
            return str(r.json().get("version") or "") or None
        except Exception:
            return None

    def capture(self, cam: dict, req) -> dict:
        base = cam["url"].rstrip("/")
        params = {"format": "zip"}
        if cam.get("streams"):
            params["streams"] = cam["streams"]
        retries = self.ctx.settings["retries"]
        last_error = None
        for attempt in range(retries + 1):
            try:
                r = self._get(f"{base}/capture", **params)
            except Exception as e:
                raise RuntimeError(f"{base}: {_short(e)}") from None
            if r.status_code == 200:
                break
            try:
                last_error = r.json().get("error")
            except ValueError:
                last_error = r.text[:200]
            if r.status_code != 503 or attempt == retries:
                raise RuntimeError(f"campi answered {r.status_code}: {last_error}")
            time.sleep(self.ctx.settings["retry_delay_s"])

        out_dir: Path = req.image_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        key = cam["key"]
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        meta = json.loads(zf.read("metadata.json")) if "metadata.json" in zf.namelist() else {}
        (out_dir / f"{key}_metadata.json").write_text(json.dumps(meta, indent=2))
        images, streams = [], []
        streams_meta = meta.get("streams", {}) if isinstance(meta.get("streams"), dict) else {}
        for name in zf.namelist():
            if not name.endswith(".png"):
                continue
            stream = Path(name).stem
            path = out_dir / f"{key}_{stream}.png"
            path.write_bytes(zf.read(name))
            smeta = streams_meta.get(stream, {})
            row = req.add_image(camera_id=key, stream=stream, path=path,
                                meta={"kind": smeta.get("kind"), "dtype": smeta.get("dtype"),
                                      "units": smeta.get("units"), "timestamp": smeta.get("timestamp"),
                                      "camera": meta.get("camera")})
            images.append(row["file_path"])
            streams.append(stream)
        return {"camera": key, "url": base, "synchronized": meta.get("synchronized"),
                "capture_time": meta.get("capture_time"), "streams": streams, "files": images}

    # -------------------------------------------------------------- web
    def register_routes(self, routes) -> None:
        @routes.route("/cameras")
        def cameras():
            return {"cameras": self.cameras_view()}

    def cameras_view(self) -> list:
        out = []
        for cam in self.ctx.settings["cameras"]:
            base = cam["url"].rstrip("/")
            view = cam.get("view_stream") or ""
            out.append({"key": cam["key"], "name": cam.get("name") or cam["key"], "url": base,
                        "streams": cam.get("streams", ""),
                        "live_url": f"{base}/streams/{view}/video" if view else f"{base}/video_feed",
                        "health": self.health.get(cam["key"])})
        return out

    def status(self) -> dict:
        cams = self.ctx.settings["cameras"]
        if not cams:
            return {"state": "idle", "summary": "no cameras configured",
                    "warnings": ["add your campi server(s) in this plugin's settings"], "cameras": []}
        bad = [k for k, h in self.health.items() if not h.get("ok")]
        warnings = [f"{k}: {self.health[k].get('error')}" for k in bad]
        for k, h in self.health.items():
            hs = (h.get("health") or {}).get("status")
            if h.get("ok") and hs and hs != "ok":
                warnings.append(f"{k}: camera {hs}")
            version_warning = campi_warning(k, h.get("campi_version"))
            if version_warning:
                warnings.append(version_warning)
        ok = len(cams) - len(bad)
        return {"state": "running" if not bad else "degraded",
                "summary": f"{ok}/{len(cams)} camera{'s' if len(cams) != 1 else ''} reachable",
                "warnings": warnings, "cameras": self.cameras_view()}


def _short(e: Exception) -> str:
    text = str(e)
    if "Connection aborted" in text or "Connection reset" in text:
        return "camera server closed the connection"
    if "Max retries exceeded" in text or "Connection refused" in text or "NewConnectionError" in text:
        return "camera server not reachable"
    if "timed out" in text.lower():
        return "camera server timed out"
    return text[:200] or type(e).__name__


def _validate(values: dict) -> Dict[str, str]:
    for i, cam in enumerate(values["cameras"], 1):
        if not cam["url"].startswith(("http://", "https://")):
            return {"cameras": f"camera {i}: the URL must start with http:// or https://"}
    return {}


PLUGIN = PluginDefinition(
    name="camera",
    title="Cameras (campi)",
    description="Synchronised images from campi camera servers in every capture event, and their live views.",
    version="1.0",
    category="imaging",
    create=CameraPlugin,
    panel="panel.js",
    validate=_validate,
    settings={
        "cameras": {
            "type": "list", "key": "key",
            "default": [{"key": "top", "name": "Top camera", "url": "http://campi.local:5000",
                         "streams": "", "view_stream": ""}],
            "description": "one row per campi server",
            "fields": {
                "key": {"type": "string", "allow_empty": False, "max_length": 24, "label": "Key",
                        "pattern": r"[a-z][a-z0-9_]*",
                        "pattern_hint": "lowercase letters, digits and _, starting with a letter"},
                "name": {"type": "string", "default": "", "label": "Name"},
                "url": {"type": "string", "allow_empty": False, "label": "campi URL",
                        "placeholder": "http://192.168.1.241:5000"},
                "streams": {"type": "string", "default": "", "label": "Streams",
                            "placeholder": "rgb,depth (empty: campi's default)"},
                "view_stream": {"type": "string", "default": "", "label": "Live view stream",
                                "placeholder": "empty: the default stream"},
            },
        },
        "timeout_s": {"type": "int", "default": 20, "min": 2, "max": 120, "unit": "s"},
        "retries": {"type": "int", "default": 3, "min": 0, "max": 10,
                    "description": "retries while campi answers 503 (camera reconnecting)"},
        "retry_delay_s": {"type": "float", "default": 2.0, "min": 0.1, "max": 30, "unit": "s"},
    },
    requirements=[PythonPackage("requests", description="HTTP client")],
)
