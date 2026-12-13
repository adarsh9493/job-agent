"""Task 1: whole-scan deadline, per-company timeout and per-request timeout."""
import json
import socket
import sys
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import fresh_scan  # noqa: E402
import jd_scan  # noqa: E402

CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))


def entry_for(row):
    return {"key": row["key"], "company": row["name"], "status": "ok",
            "adapter": {"type": "fixture"}, "counts": {"found": 0}, "found": 0,
            "title_pass": 0, "fresh": 0, "candidates": [], "near_misses": [],
            "ambiguous": [], "rejected": [], "rejection_counts": {}, "scored": [],
            "blocked": False, "category": "", "ats": "fixture"}


class ScanTimeoutTests(unittest.TestCase):
    def run_scan(self, companies, timeout_s, board, workers=1, company_timeout=5.0):
        config = json.loads(json.dumps(CONFIG))
        config["scan"]["scan_timeout_seconds"] = timeout_s
        with patch.object(jd_scan, "load_config", return_value=config), \
             patch.object(jd_scan.fresh_scan, "approved_companies", return_value=companies), \
             patch.object(jd_scan.fresh_scan, "coverage_report",
                          return_value={"approved": len(companies)}), \
             patch.object(jd_scan.fresh_scan, "MAX_WORKERS", workers), \
             patch.object(jd_scan, "COMPANY_TIMEOUT", company_timeout), \
             patch.object(jd_scan, "scan_board", side_effect=board), \
             patch.object(jd_scan.discovery, "_state_value", return_value={}), \
             patch.object(jd_scan.discovery, "_read_json", return_value={"jobs": {}}):
            return jd_scan.scan_all("", 7, False, [], progress=None)

    def test_deadline_marks_the_rest_not_reached(self):
        companies = [{"key": f"c{i}", "name": f"C{i}"} for i in range(3)]

        def slow(row, *args, **kwargs):
            time.sleep(0.2)
            return entry_for(row)

        report = self.run_scan(companies, 0.05, slow, workers=1, company_timeout=5)
        statuses = [row["status"] for row in report["companies"]]
        self.assertTrue(report["summary"]["timed_out"])
        self.assertEqual(report["summary"]["not_reached"], 2)
        self.assertEqual(statuses.count("not_reached"), 2)
        self.assertEqual(statuses.count("ok"), 1)
        not_reached = [row for row in report["companies"] if row["status"] == "not_reached"]
        self.assertTrue(all(row["reason"] == "scan timeout" for row in not_reached))

    def test_normal_run_is_not_timed_out(self):
        companies = [{"key": "c0", "name": "C0"}]

        def fast(row, *args, **kwargs):
            return entry_for(row)

        report = self.run_scan(companies, 30, fast)
        self.assertFalse(report["summary"]["timed_out"])
        self.assertEqual(report["summary"]["not_reached"], 0)
        self.assertEqual(report["companies"][0]["status"], "ok")

    def test_per_company_timeout_marks_unreachable(self):
        companies = [{"key": "c0", "name": "C0"}]

        def hang(row, *args, **kwargs):
            time.sleep(0.6)
            return entry_for(row)

        started = time.monotonic()
        report = self.run_scan(companies, 60, hang, workers=1, company_timeout=0.1)
        elapsed = time.monotonic() - started
        self.assertEqual(report["companies"][0]["status"], "unreachable")
        self.assertEqual(report["companies"][0]["reason"], "company timeout")
        self.assertFalse(report["summary"]["timed_out"])
        self.assertLess(elapsed, 0.5)


class RequestTimeoutTests(unittest.TestCase):
    def test_request_uses_the_configured_timeout(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"{}"

        def fake_urlopen(request, timeout=None):
            captured["timeout"] = timeout
            return FakeResponse()

        with patch.object(fresh_scan.urllib.request, "urlopen", fake_urlopen):
            fresh_scan._request("https://example.test/jobs")
        self.assertEqual(captured["timeout"], fresh_scan.REQUEST_TIMEOUT)
        self.assertEqual(fresh_scan.REQUEST_TIMEOUT, 20)

    def test_request_returns_none_on_timeout(self):
        def fake_urlopen(request, timeout=None):
            raise socket.timeout("timed out")

        with patch.object(fresh_scan.urllib.request, "urlopen", fake_urlopen), \
             patch.object(fresh_scan, "RETRY_DELAY", 0):
            self.assertIsNone(fresh_scan._request("https://example.test/jobs"))


class ConfigTests(unittest.TestCase):
    def test_whole_scan_timeout_key_exists(self):
        self.assertEqual(CONFIG["scan"]["scan_timeout_seconds"], 1500)


if __name__ == "__main__":
    unittest.main()
