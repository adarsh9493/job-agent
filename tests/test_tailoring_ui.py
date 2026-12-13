"""Regression tests for the UI tailoring start path, stale rows and the JD cache."""
import hashlib
import json
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "ui"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))
sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "tailoring"))

import server as ui_server  # noqa: E402

PAYLOAD = {"company": "Acme Robotics", "title": "ADAS Validation Engineer",
           "url": "https://careers.example.com/jobs/1", "job_id": "1",
           "location": "Detroit, MI", "key": "acme|1",
           "description": "Requirements\n- HIL\n- Python\n- CAN\n"}


def stamp(days: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def seed_rows(rows):
    ui_server.save_state({"tailoring_jobs": rows})


class TailoringStartTests(unittest.TestCase):
    def test_start_returns_without_deadlocking_and_queues_folder(self):
        result = {}
        done = threading.Event()

        def call():
            with patch.object(ui_server, "_run_tailoring", lambda folder, data: None):
                result["value"] = ui_server.start_tailoring(dict(PAYLOAD))
            done.set()

        worker = threading.Thread(target=call, daemon=True)
        worker.start()
        self.assertTrue(done.wait(5), "start_tailoring blocked on its own lock")
        self.assertTrue(result["value"]["ok"])
        self.assertEqual(result["value"]["status"], "queued")
        folder = result["value"]["key"]
        stage = ui_server.job_stages()["acme|1"]
        self.assertEqual(stage["stage"], "candidate")
        self.assertEqual(stage["folder"], folder)

    def test_stage_record_keeps_the_job_folder(self):
        ui_server._set_stage(candidate_key="acme|2", folder="Acme_2", stage="tailored",
                             company="Acme", title="Test Engineer", url="https://x/2")
        row = ui_server.job_stages()["acme|2"]
        self.assertEqual(row["folder"], "Acme_2")
        key, found = ui_server._stage_record("Acme_2", "Acme_2")
        self.assertEqual(found.get("stage"), "tailored")


class StaleTailoringTests(unittest.TestCase):
    def test_stale_queued_row_is_requeued(self):
        folder = ui_server.prepare_job.folder_name("Acme Robotics", "1", PAYLOAD["url"])
        seed_rows({folder: {"status": "queued", "stage": "Queued", "queued_at": stamp(1),
                            "started_at": "", "company": "Acme Robotics",
                            "title": "ADAS Validation Engineer", "url": PAYLOAD["url"],
                            "candidate_key": "acme|1"}})
        ui_server._TAILOR_BATCH["running"] = False
        with patch.object(ui_server, "_run_tailoring", lambda folder, data: None):
            result = ui_server.start_tailoring(dict(PAYLOAD))
        self.assertFalse(result.get("already_running"))
        self.assertEqual(result["status"], "queued")

    def test_fresh_queued_row_is_still_treated_as_running(self):
        folder = ui_server.prepare_job.folder_name("Acme Robotics", "1", PAYLOAD["url"])
        seed_rows({folder: {"status": "queued", "stage": "Queued", "queued_at": stamp(0),
                            "started_at": "", "company": "Acme Robotics",
                            "title": "ADAS Validation Engineer", "url": PAYLOAD["url"],
                            "candidate_key": "acme|1"}})
        result = ui_server.start_tailoring(dict(PAYLOAD))
        self.assertTrue(result.get("already_running"))

    def test_recovery_marks_interrupted_rows_as_retryable_errors(self):
        rows = {
            "A_1": {"status": "queued", "stage": "Queued", "queued_at": stamp(1)},
            "A_2": {"status": "tailoring", "stage": "Tailoring", "started_at": stamp(1)},
            "A_3": {"status": "ready", "stage": "Ready", "score": 50},
        }
        saved = {}

        def fake_save(payload):
            saved.update(payload)
            return {"ok": True}

        with patch.object(ui_server, "tailoring_state", return_value=dict(rows)), \
             patch.object(ui_server, "save_state", side_effect=fake_save):
            result = ui_server.recover_tailoring()
        self.assertEqual(result["recovered"], 2)
        stored = saved["tailoring_jobs"]
        self.assertEqual(stored["A_1"]["status"], "error")
        self.assertEqual(stored["A_1"]["stage"], "Error")
        self.assertEqual(stored["A_2"]["status"], "error")
        self.assertEqual(stored["A_3"]["status"], "ready")


class CachedJdTests(unittest.TestCase):
    def test_cached_jd_is_returned_and_missing_url_is_empty(self):
        url = "https://example.test/jobs/cache-1"
        text = "Responsibilities\n" + ("Build HIL benches and run regression tests. " * 20)
        cache = ui_server.DATA / "discovery" / "jd-cache"
        cache.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        (cache / f"{digest}.json").write_text(
            json.dumps({"url": url, "chars": len(text), "text": text}),
            encoding="utf-8")
        self.assertEqual(ui_server._cached_jd(url), text)
        self.assertEqual(ui_server._cached_jd("https://example.test/jobs/other"), "")


if __name__ == "__main__":
    unittest.main()
