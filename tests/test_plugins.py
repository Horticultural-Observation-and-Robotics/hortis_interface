"""Plugin manager: discovery, enable/disable, routes, settings (live vs restart), cleanup."""

import textwrap

from conftest import wait_for

PLUGIN_SRC = textwrap.dedent('''
    from flask import request
    from hortis.plugin_api import Plugin, PluginDefinition, Switch, PythonPackage

    STARTS = []

    class S(Switch):
        def __init__(self):
            super().__init__("lamp", "Lamp", "light")
            self.on = False
        def read(self):
            return self.on
        def write(self, on):
            self.on = on

    class Demo(Plugin):
        def start(self):
            STARTS.append(self.ctx.settings["greeting"])
            self.ticks = 0
            self.ctx.register_switch(S())
            self.ctx.register_capture_provider(lambda req: {"greeting": self.ctx.settings["greeting"]})
            self.ctx.every(0.05, self.tick)
        def tick(self):
            self.ticks += 1
        def settings_changed(self, names):
            self.changed = names
        def status(self):
            return {"state": "running", "summary": f"{self.ticks} ticks"}
        def register_routes(self, routes):
            @routes.route("/echo/<word>", methods=["GET", "POST"])
            def echo(word):
                return {"word": word, "method": request.method}

    def check(values):
        return {"greeting": "no shouting"} if values["greeting"].isupper() else {}

    PLUGIN = PluginDefinition(
        name="demo", title="Demo", create=Demo, validate=check,
        settings={"greeting": {"type": "string", "default": "hi"},
                  "speed": {"type": "int", "default": 1, "live": True}},
        secrets={"token": {"type": "string", "default": ""}},
    )
''')


def add_demo(custom_dir, platform):
    (custom_dir / "demo").mkdir()
    (custom_dir / "demo" / "__init__.py").write_text(PLUGIN_SRC)
    assert "demo" in platform.plugins.discover()


def test_builtin_plugins_load(platform):
    names = {p["name"]: p for p in platform.plugins.list()}
    for n in ("kasa", "virtual_switches", "atmino", "nutrino", "motion", "camera", "cloud_sync"):
        assert names[n]["load_error"] is None, names[n]
        assert names[n]["enabled"] is False


def test_enable_routes_settings_and_cleanup(platform, client, custom_dir):
    add_demo(custom_dir, platform)
    r = client.post("/api/plugins/demo/enable")
    assert r.status_code == 200 and r.json["state"] == "running"
    assert "demo.lamp" in platform.switches.ids()
    assert any(p["name"] == "demo" for p in platform.capture.providers())

    assert client.get("/plugins/demo/echo/hello").json == {"word": "hello", "method": "GET"}
    assert client.post("/plugins/demo/echo/x").json["method"] == "POST"
    assert client.get("/plugins/demo/nothing").status_code == 404

    rec = platform.plugins.records["demo"]
    first = rec.instance
    assert wait_for(lambda: first.ticks > 2)

    # live setting: same instance, settings_changed called
    client.post("/api/plugins/demo", json={"settings": {"speed": 3}})
    assert rec.instance is first and first.changed == ["speed"]

    # non-live setting: restarted with a new instance
    r = client.post("/api/plugins/demo", json={"settings": {"greeting": "hello"}})
    assert r.status_code == 200 and rec.instance is not first
    assert platform.plugins.settings_of("demo")["greeting"] == "hello"

    # invalid: rejected, nothing changes
    r = client.post("/api/plugins/demo", json={"settings": {"greeting": "HELLO", "speed": "x"}})
    assert r.status_code == 400 and set(r.json["errors"]) == {"speed"}
    r = client.post("/api/plugins/demo", json={"settings": {"greeting": "HELLO"}})
    assert r.status_code == 400 and r.json["errors"] == {"greeting": "no shouting"}
    assert platform.plugins.settings_of("demo")["greeting"] == "hello"

    # secrets: stored privately, only "set" is reported
    r = client.post("/api/plugins/demo", json={"secrets": {"token": "abc"}})
    assert r.json["secrets_set"] == {"token": True} and "abc" not in r.get_data(as_text=True)
    f = platform.config_dir / "plugins" / "demo" / "secrets.json"
    assert oct(f.stat().st_mode)[-3:] == "600"

    # disable: threads stopped, switch and provider removed, routes gone
    second = rec.instance
    client.post("/api/plugins/demo/disable")
    ticks = second.ticks
    assert "demo.lamp" not in platform.switches.ids()
    assert not any(p["name"] == "demo" for p in platform.capture.providers())
    assert client.get("/plugins/demo/echo/x").status_code == 404
    import time
    time.sleep(0.2)
    assert second.ticks == ticks


def test_enabled_plugins_start_again(platform, custom_dir, tmp_path):
    add_demo(custom_dir, platform)
    platform.plugins.enable("demo")
    platform.stop()
    from hortis import paths
    from hortis.core.platform import Platform
    again = Platform(tmp_path / "config", tmp_path / "data",
                     plugin_dirs=[("built-in", paths.BUILTIN_PLUGINS_DIR, "hortis.plugins"), ("custom", custom_dir, None)],
                     use_entry_points=False)
    again.start()
    try:
        assert again.plugins.records["demo"].state == "running"
    finally:
        again.stop()


def test_broken_plugins_are_listed_not_fatal(platform, custom_dir, client):
    (custom_dir / "broken.py").write_text("import does_not_exist\n")
    (custom_dir / "wrongname.py").write_text(
        "from hortis.plugin_api import Plugin, PluginDefinition\nPLUGIN = PluginDefinition(name='other', create=Plugin)\n")
    platform.plugins.discover()
    info = {p["name"]: p for p in client.get("/api/plugins").json["plugins"]}
    assert "ModuleNotFoundError" in info["broken"]["load_error"]
    assert "folder" in info["wrongname"]["load_error"]
    assert client.post("/api/plugins/broken/enable").status_code == 409


def test_start_failure_is_reported(platform, custom_dir, client):
    (custom_dir / "boom.py").write_text(
        "from hortis.plugin_api import Plugin, PluginDefinition\n"
        "class B(Plugin):\n    def start(self):\n        raise RuntimeError('no hardware')\n"
        "PLUGIN = PluginDefinition(name='boom', create=B)\n")
    platform.plugins.discover()
    r = client.post("/api/plugins/boom/enable")
    assert r.json["state"] == "error" and "no hardware" in r.json["error"]


def test_missing_requirement_blocks_enable(client):
    import importlib.util
    if importlib.util.find_spec("kiichigo") is not None:
        return
    r = client.post("/api/plugins/motion/enable")
    assert r.status_code == 409 and r.json["requirements"][0]["name"] == "kiichigo"
