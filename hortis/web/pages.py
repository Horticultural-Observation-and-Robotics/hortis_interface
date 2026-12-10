"""HTML pages. Each is a thin shell; static/js/<page>.js draws it from the JSON API."""

from __future__ import annotations

from flask import Blueprint, abort, current_app, render_template

bp = Blueprint("pages", __name__)


def platform():
    return current_app.extensions["hortis"]


@bp.app_context_processor
def common():
    p = platform()
    pages = [{"name": r.name, "title": r.definition.title or r.name}
             for r in p.plugins.running() if r.definition.page]
    return {"site_name": p.system.values["site_name"], "version": p.version, "plugin_pages": pages}


@bp.route("/")
def dashboard():
    return render_template("dashboard.html", page="dashboard")


@bp.route("/switches")
def switches():
    return render_template("switches.html", page="switches")


@bp.route("/data")
def data():
    return render_template("data.html", page="data")


@bp.route("/settings")
def settings():
    return render_template("settings.html", page="settings")


@bp.route("/p/<name>")
def plugin_page(name):
    rec = platform().plugins.records.get(name)
    if rec is None or rec.definition is None or not rec.definition.page:
        abort(404)
    return render_template("plugin_page.html", page=f"p/{name}", plugin=name,
                           title=rec.definition.title or name)


@bp.app_errorhandler(404)
def not_found(e):
    from flask import request
    if request.path.startswith(("/api/", "/plugins/")):
        return {"error": "not found"}, 404
    return render_template("404.html", page=""), 404
