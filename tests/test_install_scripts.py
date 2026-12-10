"""Plugin install scripts run from the page: actions, output, failures, guards, capability."""

import os
import sys
import textwrap


from conftest import wait_for

SCRIPT = textwrap.dedent('''\
    #!/usr/bin/env bash
    set -euo pipefail
    echo "dir=$HORTIS_DIR user=$HORTIS_USER"
    case "${1:-}" in
        --fail) echo "something broke"; exit 3 ;;
        --slow) sleep 2 ;;
        --uninstall) echo "removed" ;;
        *) for i in 1 2 3; do echo "step $i"; done ;;
    esac
''')

PLUGIN = textwrap.dedent('''\
    from hortis.plugin_api import Plugin, PluginDefinition
    PLUGIN = PluginDefinition(
        name="deps", title="Deps", create=Plugin, install_script="install.sh",
        install_actions={"Install": [], "Fail": ["--fail"], "Slow": ["--slow"], "Uninstall": ["--uninstall"]},
        install_needs_root=NEEDS_ROOT)
''')


def add(custom_dir, platform, needs_root=False, script="install.sh"):
    d = custom_dir / "deps"
    d.mkdir()
    (d / "__init__.py").write_text(PLUGIN.replace("NEEDS_ROOT", str(needs_root)).replace('"install.sh"', repr(script)))
    (d / "install.sh").write_text(SCRIPT)
    platform.plugins.discover()


def run(client, action):
    r = client.post("/api/plugins/deps/install", json={"action": action})
    assert r.status_code == 202, r.json
    assert wait_for(lambda: client.get("/api/plugins/deps/install").json["job"]["state"] != "running", 10)
    return client.get("/api/plugins/deps/install").json


def test_actions_output_and_failure(platform, client, custom_dir):
    add(custom_dir, platform)
    info = client.get("/api/plugins/deps").json["install"]
    assert [a["label"] for a in info["actions"]] == ["Install", "Fail", "Slow", "Uninstall"]
    assert info["actions"][1]["command"].endswith("install.sh --fail")
    assert info["capability"]["allowed"] and not info["needs_root"]

    st = run(client, "Install")
    assert st["job"]["state"] == "succeeded" and st["job"]["exit_code"] == 0
    assert st["job"]["log"][1:] == ["step 1", "step 2", "step 3"]
    assert st["job"]["log"][0].startswith("dir=")
    # incremental reads
    assert client.get("/api/plugins/deps/install?after=3").json["job"]["log"] == ["step 3"]

    st = run(client, "Fail")
    assert st["job"]["state"] == "failed" and st["job"]["exit_code"] == 3
    assert client.post("/api/plugins/deps/install", json={"action": "Nope"}).status_code == 400


def test_one_at_a_time_and_uninstall_guard(platform, client, custom_dir):
    add(custom_dir, platform)
    assert client.post("/api/plugins/deps/install", json={"action": "Slow"}).status_code == 202
    r = client.post("/api/plugins/deps/install", json={"action": "Install"})
    assert r.status_code == 409 and "another install" in r.json["error"]
    assert wait_for(lambda: client.get("/api/plugins/deps/install").json["job"]["state"] != "running", 10)

    client.post("/api/plugins/deps/enable")
    r = client.post("/api/plugins/deps/install", json={"action": "Uninstall"})
    assert r.status_code == 409 and "disable" in r.json["error"].lower()
    client.post("/api/plugins/deps/disable")
    assert run(client, "Uninstall")["job"]["log"][-1] == "removed"


def test_root_scripts_need_passwordless_sudo(platform, client, custom_dir, monkeypatch):
    from hortis.core import installer
    add(custom_dir, platform, needs_root=True)
    monkeypatch.setattr(installer.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(installer, "passwordless_sudo", lambda: False)
    info = client.get("/api/plugins/deps").json["install"]
    assert info["capability"]["allowed"] is False and info["actions"][0]["command"].startswith("sudo bash ")
    r = client.post("/api/plugins/deps/install", json={"action": "Install"})
    assert r.status_code == 409 and "sudo bash" in r.json["error"]


def test_web_install_can_be_turned_off(platform, client, custom_dir, monkeypatch):
    add(custom_dir, platform)
    monkeypatch.setenv("HORTIS_WEB_INSTALL", "0")
    r = client.post("/api/plugins/deps/install", json={"action": "Install"})
    assert r.status_code == 409 and "HORTIS_WEB_INSTALL" in r.json["error"]


def test_scripts_outside_the_plugin_folder_are_ignored(platform, client, custom_dir):
    add(custom_dir, platform, script="../../escape.sh")
    assert client.get("/api/plugins/deps").json["install"] == {"available": False}


def test_uninstalled_package_is_noticed(tmp_path, monkeypatch):
    from hortis.plugin_api import PythonPackage
    (tmp_path / "gone_pkg.py").write_text("X = 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    __import__("gone_pkg")
    req = PythonPackage("gone_pkg")
    assert req.check({}).ok
    os.remove(tmp_path / "gone_pkg.py")
    assert not req.check({}).ok
    sys.modules.pop("gone_pkg", None)


def test_builtin_plugins_offer_install_buttons(client):
    for name in ("kasa", "motion", "cloud_sync"):
        info = client.get(f"/api/plugins/{name}").json["install"]
        assert info["available"] and not info["needs_root"], name
        labels = [a["label"] for a in info["actions"]]
        assert labels[0] == "Install / update" and labels[-1] == "Uninstall"
    assert client.get("/api/plugins/atmino").json["install"] == {"available": False}
