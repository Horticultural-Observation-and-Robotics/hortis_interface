"""The JSON API with the virtual switches plugin: what the web pages rely on."""

from conftest import wait_for

ALL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def test_pages_render(client):
    for path in ("/", "/switches", "/data", "/settings"):
        r = client.get(path)
        assert r.status_code == 200 and b"hortis.js" in r.data
    assert client.get("/nope").status_code == 404
    assert client.get("/api/nope").json == {"error": "not found"}


def test_switch_flow(client, platform):
    assert client.post("/api/plugins/virtual_switches/enable").status_code == 200
    assert wait_for(lambda: all(s["online"] for s in client.get("/api/switches").json["switches"]))
    r = client.post("/api/switches/virtual_switches.light", json={"on": True})
    assert r.status_code == 200 and r.json["state"] is True
    r = client.post("/api/switches/virtual_switches.light/schedule",
                    json={"schedule": [{"days": ALL, "start": "00:00", "end": "24:00"}]})
    assert r.json["schedule"][0]["end"] == "24:00"
    assert client.post("/api/switches/virtual_switches.light/mode", json={"mode": "auto"}).json["mode"] == "auto"
    r = client.post("/api/switches/virtual_switches.light/schedule", json={"schedule": [{"days": [], "start": "1", "end": "2"}]})
    assert r.status_code == 409 and "block 1" in r.json["error"]
    assert client.post("/api/switches/nope", json={"on": True}).status_code == 409
    hist = client.get("/api/switches/virtual_switches.light/history").json["events"]
    assert any(e["source"] == "manual" and e["state"] == 1 for e in hist)


def test_experiments_capture_and_exports(client, platform):
    client.post("/api/plugins/virtual_switches/enable")
    assert client.post("/api/experiments", json={"experiment_id": "bad id!"}).status_code == 400
    r = client.post("/api/experiments", json={"experiment_id": "LETTUCE003", "name": "Lettuce", "crop": "lettuce"})
    assert r.status_code == 201
    assert client.get("/api/state").json["experiment"]["experiment_id"] == "LETTUCE003"
    assert client.post("/api/experiments", json={"experiment_id": "LETTUCE003"}).status_code == 400

    cap = client.post("/api/capture", json={"notes": "test"}).json
    assert cap["status"] == "ok" and cap["experiment_id"] == "LETTUCE003" and "switches" in cap["items"]
    assert client.get(f"/api/captures/{cap['capture_id']}").json["notes"] == "test"
    assert client.get("/api/captures?experiment=LETTUCE003").json["captures"][0]["capture_id"] == cap["capture_id"]

    platform.db.insert_reading("atmino", "atmino", "environment", {"co2_ppm": 600, "t": {"air": 21.5}}, "LETTUCE003")
    csv = client.get("/api/export/readings.csv?experiment=LETTUCE003").get_data(as_text=True)
    assert csv.splitlines()[0] == "time,experiment_id,device_id,kind,co2_ppm,t.air"
    db = client.get("/api/export/database")
    assert db.status_code == 200 and db.data[:15] == b"SQLite format 3"
    assert client.get("/api/export/images.zip").status_code == 404

    client.post("/api/experiments/LETTUCE003/end")
    assert client.get("/api/experiments").json["active"] is None


def test_system_settings(client, platform):
    r = client.post("/api/system", json={"settings": {"mqtt_port": "70000"}})
    assert r.status_code == 400 and "mqtt_port" in r.json["errors"]
    r = client.post("/api/system", json={"settings": {"site_name": "HORTIS-2"}, "secrets": {"mqtt_password": "pw"}})
    assert r.json["settings"]["site_name"] == "HORTIS-2" and r.json["secrets_set"]["mqtt_password"] is True
    assert "pw" not in r.get_data(as_text=True)
    assert isinstance(client.get("/api/logs").json["lines"], list)
