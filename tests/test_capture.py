import time

from hortis.core.capture import CaptureService
from hortis.core.database import Database
from hortis.core.events import EventBus


def make(tmp_path):
    db = Database(tmp_path / "d.db")
    db.create_experiment("EXP1")
    return CaptureService(db, EventBus(), tmp_path, experiment=lambda: "EXP1"), db


def test_providers_run_in_parallel_and_failures_are_partial(tmp_path):
    cap, db = make(tmp_path)
    cap.register("slow_a", lambda r: (time.sleep(0.3), {"a": 1})[1], "t")
    cap.register("slow_b", lambda r: (time.sleep(0.3), {"b": 2})[1], "t")
    cap.register("broken", lambda r: 1 / 0, "t")
    t0 = time.monotonic()
    res = cap.capture(trigger="test", location={"x": 1})
    assert time.monotonic() - t0 < 0.55
    assert res["status"] == "partial"
    assert res["items"]["slow_a"] == {"ok": True, "payload": {"a": 1}}
    assert "ZeroDivisionError" in res["items"]["broken"]["error"]
    stored = db.get_capture(res["capture_id"])
    assert stored["experiment_id"] == "EXP1" and stored["location"] == {"x": 1} and len(stored["items"]) == 3


def test_timeout_and_images(tmp_path):
    cap, db = make(tmp_path)

    def camera(req):
        req.image_dir.mkdir(parents=True)
        f = req.image_dir / "top_rgb.png"
        f.write_bytes(b"png")
        req.add_image("top", "rgb", f)
        return {"files": 1}

    cap.register("camera", camera, "t")
    cap.register("stuck", lambda r: time.sleep(2), "t", timeout=0.2)
    res = cap.capture()
    assert res["items"]["stuck"]["error"].startswith("timed out")
    assert res["images"][0]["file_path"].startswith("images/EXP1/")
    assert db.images_for("EXP1")[0]["size_bytes"] == 3
