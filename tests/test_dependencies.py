"""
The versions of the other projects HORTIS works with (kiichigo, campi): the pinned kiichigo
version, the docs' "Compatible versions" table, and the warnings the plugins show when another
major version is installed or answers. See RELEASING.md, "Versions of the other projects".
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hortis.plugins import camera, motion

ROOT = Path(__file__).resolve().parent.parent
TESTED = motion.KIICHIGO_TESTED
MAJOR = TESTED.split(".")[0]


def compatible_versions_section() -> str:
    text = (ROOT / "docs/getting-started/platforms.md").read_text()
    return text.split("## Compatible versions", 1)[1].split("\n## ", 1)[0]


def table_row(project: str) -> str:
    rows = [line for line in compatible_versions_section().splitlines()
            if line.startswith(f"| **{project}**")]
    assert len(rows) == 1, f"no single row for {project} in the Compatible versions table"
    return rows[0]


# ------------------------------------------------------------------------------------ kiichigo

def test_kiichigo_pin_is_a_release_version():
    assert re.fullmatch(r"\d+\.\d+\.\d+", TESTED), "KIICHIGO_VERSION must hold e.g. 2.0.0"


def test_install_script_installs_the_pinned_version_by_default():
    script = (ROOT / "hortis/plugins/motion/install.sh").read_text()
    assert 'REF="v$TESTED"' in script
    assert "KIICHIGO_VERSION" in script


def test_docs_table_names_the_pinned_kiichigo():
    row = table_row("kiichigo")
    assert f"**{TESTED}**" in row, f"the docs table should say kiichigo {TESTED} is installed"
    assert f"v{TESTED}" in row and f"kiichigoMotion-{TESTED}-" in row
    assert f"| {MAJOR}.x |" in row


def test_kiichigo_warning():
    assert motion.kiichigo_warning(None) is None                 # not installed: the requirement says so
    assert motion.kiichigo_warning(TESTED) is None
    assert motion.kiichigo_warning(f"{MAJOR}.99.0") is None       # same major version: compatible
    old = motion.kiichigo_warning("0.2.0")                        # installed from main before the pin
    assert old and "0.2.0" in old and TESTED in old and "Install / update" in old
    assert motion.kiichigo_warning(f"{int(MAJOR) + 1}.0.0")


def test_installed_kiichigo_is_compatible():
    # In CI, kiichigo comes from the motion plugin's install script: the pinned version.
    installed = motion.kiichigo_installed()
    if installed is None:
        pytest.skip("kiichigo isn't installed")
    assert motion.kiichigo_warning(installed) is None, installed


# ------------------------------------------------------------------------------------ campi

def test_docs_table_names_the_campi_major_version():
    assert f"| {camera.CAMPI_MAJOR}.x |" in table_row("campi")


def test_campi_warning():
    assert camera.campi_warning("top", None) is None              # older campi: no /server version
    assert camera.campi_warning("top", "1.0.3") is None
    assert camera.campi_warning("top", "1.7.0") is None
    w = camera.campi_warning("top", "2.0.0")
    assert w and w.startswith("top: campi 2.0.0")


class FakeResponse:
    def __init__(self, status: int, body: dict):
        self.status_code, self._body = status, body
        self.ok = status < 400

    def json(self):
        return self._body

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")


def camera_plugin(responses: dict):
    """The camera plugin with one camera, whose campi answers from `responses` (path -> response)."""
    ctx = SimpleNamespace(settings={"cameras": [{"key": "top", "url": "http://cam:5000"}], "timeout_s": 1},
                          emit=lambda *a, **k: None)
    plugin = camera.CameraPlugin(ctx)
    plugin._get = lambda url, **params: responses[url.split("http://cam:5000", 1)[1]]
    return plugin


STREAMS = FakeResponse(200, {"camera": {"type": "v4l2"}, "streams": {"image": {}},
                             "default_stream": "image", "health": {"status": "ok"}})


@pytest.mark.parametrize("server, warned", [
    (FakeResponse(200, {"version": "1.0.3"}), False),
    (FakeResponse(200, {"version": "2.0.0"}), True),
    (FakeResponse(404, {}), False),                               # a campi without /server
])
def test_health_check_reads_the_campi_version(server, warned):
    plugin = camera_plugin({"/streams": STREAMS, "/server": server})
    plugin.poll_health()
    status = plugin.status()
    assert status["state"] == "running"
    assert any("campi 2.0.0" in w for w in status["warnings"]) == warned
