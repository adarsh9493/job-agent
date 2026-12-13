"""Part 6 item 5: decode HTML entities in ATS titles without changing any key."""
import sys
import unittest

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import discovery  # noqa: E402
import fresh_scan  # noqa: E402


def posting(title, url="https://x/jobs/1", job_id="1"):
    return fresh_scan.normalize_posting({"title": title, "url": url, "location": "Detroit, MI",
                                         "posted": "2026-12-12", "job_id": job_id},
                                        "Acme", "acme", "greenhouse")


class TitleEntityTests(unittest.TestCase):
    def test_amp_is_decoded(self):
        row = posting("Senior System &amp; Subsystem HIL Simulation Integration Engineer")
        self.assertEqual(row["title"],
                         "Senior System & Subsystem HIL Simulation Integration Engineer")

    def test_rd_title_is_decoded(self):
        self.assertEqual(posting("R&amp;D Test Engineer")["title"], "R&D Test Engineer")

    def test_plain_title_is_unchanged(self):
        self.assertEqual(posting("ADAS Validation Engineer")["title"], "ADAS Validation Engineer")

    def test_double_encoded_title_is_decoded_once_more(self):
        self.assertEqual(posting("R&amp;amp;D Test Engineer")["title"], "R&D Test Engineer")

    def test_job_key_and_job_id_are_identical(self):
        raw = {"title": "Senior System &amp; Subsystem HIL Simulation Integration Engineer",
               "url": "https://x/jobs/1", "location": "Detroit, MI",
               "posted": "2026-12-12", "job_id": "1"}
        row = fresh_scan.normalize_posting(raw, "Acme", "acme", "greenhouse")
        original_id = fresh_scan.job_id_from(raw["url"], raw)
        self.assertEqual(row["job_id"], original_id)
        self.assertEqual(discovery._job_key("acme", row["job_id"], raw["url"]),
                         discovery._job_key("acme", original_id, raw["url"]))


if __name__ == "__main__":
    unittest.main()
