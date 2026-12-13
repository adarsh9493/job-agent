"""Regression tests for the UI tailoring start path and job-stage records."""
import sys
import threading
import unittest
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


if __name__ == "__main__":
    unittest.main()
