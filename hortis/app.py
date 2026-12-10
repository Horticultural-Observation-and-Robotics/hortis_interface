"""
Start the HORTIS interface.

    python -m hortis                       # http://0.0.0.0:5000
    python -m hortis --port 80 --debug

Options can also come from the environment (handy in the systemd unit):
    HORTIS_HOST, HORTIS_PORT, HORTIS_LOG_LEVEL, HORTIS_CONFIG_DIR, HORTIS_DATA_DIR,
    HORTIS_SECRET_KEY
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import signal
import sys

from .core.logbuffer import setup_logging
from .core.platform import Platform
from .web import create_app

log = logging.getLogger("hortis")


def build(config_dir=None, data_dir=None, start: bool = True, log_buffer=None):
    """Create the platform and the web app. Returns (platform, app, socketio)."""
    platform = Platform(config_dir, data_dir, log_buffer=log_buffer)
    app, socketio = create_app(platform, secret_key=_secret_key(platform))
    if start:
        platform.start()
    return platform, app, socketio


def _secret_key(platform) -> str:
    key = os.environ.get("HORTIS_SECRET_KEY")
    if key:
        return key
    path = platform.config_dir / ".secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="hortis", description="HORTIS platform interface")
    ap.add_argument("--host", default=os.environ.get("HORTIS_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("HORTIS_PORT", 5000)))
    ap.add_argument("--config-dir", default=None, help="default: ./config or $HORTIS_CONFIG_DIR")
    ap.add_argument("--data-dir", default=None, help="default: ./data or $HORTIS_DATA_DIR")
    ap.add_argument("--log-level", default=os.environ.get("HORTIS_LOG_LEVEL", "INFO"))
    ap.add_argument("--debug", action="store_true", help="Flask debug mode (never on a shared network)")
    args = ap.parse_args(argv)

    buffer = setup_logging(args.log_level.upper())
    platform, app, socketio = build(args.config_dir, args.data_dir, log_buffer=buffer)

    def shutdown(signum, frame):
        log.info("signal %s: shutting down", signum)
        platform.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    log.info("web interface on http://%s:%d", args.host, args.port)
    try:
        socketio.run(app, host=args.host, port=args.port, debug=args.debug, use_reloader=False,
                     allow_unsafe_werkzeug=True, log_output=args.debug)
    finally:
        if platform.started:
            platform.stop()


if __name__ == "__main__":
    main()
