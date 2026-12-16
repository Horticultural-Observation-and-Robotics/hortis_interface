"""
The web layer: Flask app, Socket.IO, pages and the JSON API.

    create_app(platform) -> (app, socketio)

Pages (server-rendered shells; the content is drawn by static/js/*.js from the JSON API):
    /               dashboard: switches, active experiment, a panel per enabled plugin
    /switches       switches with modes, schedules (with a 24 h timeline) and history
    /data           experiments, capture events with images, readings, exports
    /p/<plugin>     a plugin's own page (plugins with page=True, e.g. motion)
    /settings       plugins, system (MQTT broker, Wi-Fi, reboot), log

The API is documented in docs/API.md. Plugin endpoints are served at /plugins/<name>/...
"""

from __future__ import annotations

from flask import Flask
from flask_socketio import SocketIO

from .api import bp as api_bp
from .pages import bp as pages_bp


def create_app(platform, secret_key: str = "hortis") -> tuple:
    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config["SECRET_KEY"] = secret_key
    app.json.sort_keys = False            # keep settings and specs in their declared order
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024    # logbook photos: up to 10 x 25 MB at once
    app.extensions["hortis"] = platform
    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp)
    socketio = SocketIO(app, async_mode="threading", cors_allowed_origins="*",
                        ping_interval=20, ping_timeout=20)
    platform.events.attach_socketio(socketio)
    return app, socketio
