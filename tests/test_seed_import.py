"""Part 2B: seed schema, idempotent import, automotive gate, hard cap."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))
sys.path.insert(0, str(support.ROOT / "scripts" / "profile"))

import import_companies  # noqa: E402
import jd_scan  # noqa: E402
import jd_score  # noqa: E402

SEED = support.ROOT / "config" / "companies.seed.automotive.json"
CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))
PROFILE = {
    "have": [{"term": "ADAS"}, {"term": "HIL"}],
    "want": {"excluded_roles": [], "target_terms": [{"term": "ADAS", "source": "user"}]},
    "vocabulary": {"themes": [{"name": "ADAS/AV validation",
                               "core": [{"term": "ADAS", "weight": 3}], "supporting": []}],
                   "negative": []},
    "aliases": {},
}


def posting(**overrides):
    row = {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
           "posted": date.today().isoformat(), "url": "https://x/1", "company": "Acme",
           "job_id": "1", "key": "acme|1", "adapter": "fixture", "category": "av_adas"}
    row.update(overrides)
    return row


class FakeProvider:
    def __init__(self, text="Location: Detroit, Michigan. ADAS HIL validation."):
        self.text = text

    def get(self, row):
        return "fetched", self.text


class SeedTests(unittest.TestCase):
    def test_seed_schema_is_valid(self):
        rows = import_companies.load_seed(SEED)
        self.assertTrue(rows)
        self.assertEqual(import_companies.validate_seed(rows), [])

    def test_invalid_category_and_ats_are_reported(self):
        errors = import_companies.validate_seed([
            {"name": "X", "category": "robotics", "careers_url": "https://x",
             "ats": {"type": "greenhouse", "slug": "x"}, "us_presence": True,
             "source_note": "n"}])
        self.assertTrue(any("invalid category" in error for error in errors))

    def test_import_is_idempotent_and_backs_up(self):
        seed = [{"name": "Acme AV", "category": "av_adas",
                 "careers_url": "https://jobs.lever.co/acme",
                 "ats": {"type": "lever", "slug": "acme"}, "us_presence": True,
                 "source_note": "test"}]
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "companies.json"
            path.write_text(json.dumps({"companies": [
                {"index": 1, "name": "Waymo", "key": "waymo", "marker": "keep"}]}),
                encoding="utf-8")
            first = import_companies.merge(seed, path)
            second = import_companies.merge(seed, path)
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(first["added"], ["Acme AV"])
        self.assertEqual(second["added"], [])
        self.assertTrue(first["backup"])
        self.assertEqual(second["already_present"], ["Acme AV"])
        waymo = next(row for row in data["companies"] if row["name"] == "Waymo")
        self.assertEqual(waymo["marker"], "keep")
        acme = next(row for row in data["companies"] if row["name"] == "Acme AV")
        self.assertEqual(acme["status"], "new")
        self.assertEqual(acme["source"], "seed")

    def test_excluded_company_is_never_added(self):
        seed = [{"name": "Ford Motor Company", "category": "oem",
                 "careers_url": "https://x", "ats": {"type": "greenhouse", "slug": "ford"},
                 "us_presence": True, "source_note": "excluded"}]
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "companies.json"
            path.write_text(json.dumps({"companies": []}), encoding="utf-8")
            result = import_companies.merge(seed, path)
        self.assertEqual(result["added"], [])
        self.assertEqual(result["skipped_excluded"][0]["reason"], "excluded")


class AutomotiveGateTests(unittest.TestCase):
    def evaluate(self, category, jd):
        with patch.object(jd_score.discovery, "_duplicate", return_value=(False, False, "")):
            return jd_score.evaluate(posting(category=category), PROFILE, CONFIG,
                                     FakeProvider(jd))

    def test_gate_applies_only_to_the_three_categories(self):
        weak = "We sell lidar and cloud software."
        self.assertEqual(self.evaluate("software_tools", weak)["reason"], "not automotive")
        self.assertEqual(self.evaluate("semiconductor", weak)["reason"], "not automotive")
        self.assertEqual(self.evaluate("engineering_services", weak)["reason"], "not automotive")
        self.assertNotEqual(self.evaluate("av_adas", weak).get("reason"), "not automotive")

    def test_two_terms_pass_the_gate(self):
        # Part 2 (jd-quality): with fewer than three requirement terms overlap is null and the
        # score is alignment only, so this asserts the gate verdict, not the tier.
        result = self.evaluate("software_tools",
                               "Automotive ADAS validation for in-vehicle ECUs.")
        self.assertNotEqual(result.get("reason"), "not automotive")


class HardCapTests(unittest.TestCase):
    def test_scan_selects_the_oldest_cap(self):
        companies = [{"key": f"c{i}", "name": f"C{i}", "last_checked": f"2026-12-0{i}"}
                     for i in range(1, 4)]

        def fake_board(row, *args, **kwargs):
            return {"key": row["key"], "company": row["name"], "status": "ok",
                    "counts": {"found": 0}, "found": 0, "title_pass": 0, "fresh": 0,
                    "candidates": [], "near_misses": [], "ambiguous": [], "rejected": [],
                    "rejection_counts": {}, "scored": [], "blocked": False,
                    "category": "", "ats": "", "adapter": None}

        config = json.loads(json.dumps(CONFIG))
        config["scan"]["max_companies_per_scan"] = 2
        with patch.object(jd_scan, "load_config", return_value=config), \
             patch.object(jd_scan.fresh_scan, "approved_companies", return_value=companies), \
             patch.object(jd_scan.fresh_scan, "coverage_report",
                          return_value={"approved": 3, "scanned": 2}), \
             patch.object(jd_scan, "scan_board", side_effect=fake_board), \
             patch.object(jd_scan.jd_score, "load_profile", return_value=PROFILE), \
             patch.object(jd_scan.discovery, "_state_value", return_value={}):
            report = jd_scan.scan_all("", 7, False, [], progress=None)
        self.assertTrue(report["summary"]["capped"])
        self.assertEqual([row["key"] for row in report["companies"]], ["c1", "c2"])


if __name__ == "__main__":
    unittest.main()
