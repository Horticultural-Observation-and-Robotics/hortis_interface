"""Shared fixtures. Every test gets its own config and data folders; nothing touches ./config."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from hortis import paths  # noqa: E402
from hortis.core.platform import Platform  # noqa: E402


@pytest.fixture
def custom_dir(tmp_path):
    d = tmp_path / "custom_plugins"
    d.mkdir()
    return d


@pytest.fixture
def platform(tmp_path, custom_dir):
    p = Platform(tmp_path / "config", tmp_path / "data",
                 plugin_dirs=[("built-in", paths.BUILTIN_PLUGINS_DIR, "hortis.plugins"), ("custom", custom_dir, None)],
                 use_entry_points=False)
    p.switches.poll_s = 0.2
    p.switches.tick_s = 0.05
    p.start()
    yield p
    p.stop()


@pytest.fixture
def client(platform):
    from hortis.web import create_app
    app, _ = create_app(platform)
    app.testing = True
    return app.test_client()


def wait_for(predicate, timeout=5.0, interval=0.05):
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False
