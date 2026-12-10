"""
Where HORTIS keeps its files.

    config dir   small JSON files: system settings, plugin settings and secrets, schedules
                 default: <repo>/config, override with $HORTIS_CONFIG_DIR
    data dir     everything the platform records: the SQLite database, images, exports
                 default: <repo>/data,   override with $HORTIS_DATA_DIR

On a Raspberry Pi with an SD card, point HORTIS_DATA_DIR at a USB drive for long experiments.
Both folders are git-ignored and created on first use.
"""

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent

BUILTIN_PLUGINS_DIR = PACKAGE_DIR / "plugins"
CUSTOM_PLUGINS_DIR = Path(os.environ.get("HORTIS_CUSTOM_PLUGINS_DIR", REPO_DIR / "custom_plugins"))


def config_dir() -> Path:
    return Path(os.environ.get("HORTIS_CONFIG_DIR", REPO_DIR / "config"))


def data_dir() -> Path:
    return Path(os.environ.get("HORTIS_DATA_DIR", REPO_DIR / "data"))
