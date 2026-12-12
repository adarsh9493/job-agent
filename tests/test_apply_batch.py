"""Part G worker tests: ordering, failures, CAPTCHA, answers, stop."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import apply_batch  # noqa: E402


class FakeContext:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakePage:
    pass


def make_folders(root: Path, keys):
    for key in keys:
        folder = root / "applications" / "current" / key
        folder.mkdir(parents=True)
        (folder / "Test_Resume.pdf").write_bytes(b"%PDF")
        (folder / "Test_CoverLetter.pdf").write_bytes(b"%PDF")
    return root


class ApplyBatchWorkerTests(unittest.TestCase):
    def _run(self, keys, submissions, answers=None, stop_after=None, captcha=False,
             dry_run=False):
        events, order = [], []
        context = FakeContext()

        def fake_submit(page, folder, meta, resume, cover, dry_run=False):
            order.append(folder.name)
            return submissions.pop(0)

        def fake_stop():
            return bool(stop_after is not None and len(order) >= stop_after)

        def fake_wait(job, questions, timeout, stop_requested):
            return bool(answers)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_folders(Path(temp_dir), keys)
            with patch.object(apply_batch, "DATA", root), \
                 patch.object(apply_batch, "load_config",
                              return_value={"delay": 0, "captcha": 0, "answer": 1}), \
                 patch.object(apply_batch, "_open_browser", return_value=(context, FakePage())), \
                 patch.object(apply_batch, "finalize") as finalize, \
                 patch.object(apply_batch.apply_flow, "describe",
                              side_effect=lambda folder: {"company": "C", "title": "T",
                                                          "url": "https://x/1", "job_id": "1",
                                                          "match": 70}), \
                 patch.object(apply_batch.apply_flow, "write_review"), \
                 patch.object(apply_batch.apply_flow, "_browser_submit",
                              side_effect=fake_submit), \
                 patch.object(apply_batch.apply_flow, "_captcha_present",
                              side_effect=lambda page: captcha), \
                 patch.object(apply_batch.presubmit, "evaluate",
                              return_value={"submit": True}):
                finalize.return_value = {"ok": True}
                result = apply_batch.run(keys, dry_run=dry_run,
                                         on_event=lambda kind, payload: events.append(kind),
                                         stop_requested=fake_stop,
                                         wait_for_answer=fake_wait)

        return result, order, events, context

    def test_one_at_a_time_and_a_failure_continues(self):
        result, order, events, context = self._run(
            ["A", "B", "C"],
            [{"submitted": True}, {"needs_attention": True, "reason": "no submit button"},
             {"submitted": True}])
        self.assertEqual(order, ["A", "B", "C"])
        self.assertEqual(result["done"], ["A", "C"])
        self.assertEqual(result["failed"], ["B"])
        self.assertEqual(events.count("submitted"), 2)
        self.assertIn("needs_attention", events)
        self.assertTrue(context.closed)

    def test_captcha_then_timeout_marks_needs_attention(self):
        result, order, events, _context = self._run(
            ["A"], [{"needs_attention": True, "reason": "CAPTCHA or human-verification"}],
            captcha=True)
        self.assertEqual(result["failed"], ["A"])
        self.assertEqual(events[:2], ["start", "captcha"])
        self.assertIn("needs_attention", events)

    def test_needs_answer_pauses_then_resumes(self):
        result, order, events, _context = self._run(
            ["A"],
            [{"needs_attention": True, "questions": ["Do you require sponsorship?"]},
             {"submitted": True}], answers=True)
        self.assertEqual(order, ["A", "A"])
        self.assertEqual(result["done"], ["A"])
        self.assertIn("needs_answer", events)

    def test_stop_after_the_current_job_ends_the_batch(self):
        result, order, events, _context = self._run(
            ["A", "B"], [{"submitted": True}], stop_after=1)
        self.assertEqual(order, ["A"])
        self.assertEqual(result["done"], ["A"])
        self.assertEqual(events[-1], "finished")

    def test_dry_run_never_finalizes(self):
        result, order, events, _context = self._run(
            ["A"], [{"ok": True, "dry_run": True, "submitted": False}], dry_run=True)
        self.assertEqual(events, ["start", "dry_run", "finished"])
        self.assertEqual(result["done"], ["A"])


if __name__ == "__main__":
    unittest.main()
