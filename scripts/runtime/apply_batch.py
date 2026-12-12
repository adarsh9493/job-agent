#!/usr/bin/env python
"""Batch agent-apply worker: one visible browser, one job at a time.

    python scripts/runtime/apply_batch.py --keys job1 job2 [--dry-run]

Reuses the existing single-job flow (`apply._browser_submit`, which runs the two-pass review,
guard and presubmit) but keeps one persistent Chrome context for the whole batch. The worker
reports progress through `on_event`, waits for an answer through `wait_for_answer`, and honours
`stop_requested` between jobs and during waits.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for helper in (ROOT / "scripts" / "runtime",):
    if str(helper) not in sys.path:
        sys.path.insert(0, str(helper))

from paths import DATA  # noqa: E402

import apply as apply_flow  # noqa: E402
import finalize  # noqa: E402
import presubmit  # noqa: E402

CONFIG_PATH = ROOT / "config" / "search-profile.json"
CAPTCHA_MARKERS = ("captcha", "human-verification", "human verification")


def load_config() -> dict:
    try:
        payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    values = payload.get("apply") if isinstance(payload, dict) else {}
    values = values if isinstance(values, dict) else {}
    return {"delay": int(values.get("delay_between_jobs_seconds", 30)),
            "captcha": int(values.get("captcha_wait_seconds", 600)),
            "answer": int(values.get("answer_wait_seconds", 1800))}


def _open_browser(runtime):
    profile = DATA / "state" / "browser-profile"
    profile.mkdir(parents=True, exist_ok=True)
    try:
        context = runtime.chromium.launch_persistent_context(
            str(profile), headless=False, channel="chrome")
    except Exception:
        context = runtime.chromium.launch_persistent_context(str(profile), headless=False)
    page = context.pages[0] if context.pages else context.new_page()
    for extra in context.pages[1:]:
        try:
            extra.close()
        except Exception:
            pass
    return context, page


def _sleep(seconds: float, stop_requested) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        if stop_requested and stop_requested():
            return
        time.sleep(min(1.0, deadline - time.monotonic()))


def _captcha_reason(reason: str) -> bool:
    lowered = str(reason or "").lower()
    return any(marker in lowered for marker in CAPTCHA_MARKERS)


def run(keys, dry_run: bool = False, on_event=None, stop_requested=None,
        wait_for_answer=None) -> dict:
    """Process `keys` in order. Returns a summary; never submits when dry_run is true."""
    emit = on_event or (lambda kind, payload: None)
    config = load_config()
    folder_root = DATA / "applications" / "current"
    jobs = [str(key) for key in keys if str(key).strip()]
    done, failed = [], []

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"ok": False, "error": "Playwright is not installed", "done": [],
                "failed": jobs}

    runtime = sync_playwright().start()
    try:
        context, page = _open_browser(runtime)
    except Exception as error:
        try:
            runtime.stop()
        except Exception:
            pass
        return {"ok": False, "error": f"could not open the browser: {error}",
                "done": [], "failed": jobs}

    try:
        for index, key in enumerate(jobs, 1):
            if stop_requested and stop_requested():
                break
            folder = folder_root / key
            meta = apply_flow.describe(folder)
            company, title = meta.get("company", ""), meta.get("title", "")
            emit("start", {"index": index, "total": len(jobs), "key": key,
                           "company": company, "title": title})
            if index > 1:
                _sleep(config["delay"], stop_requested)
                if stop_requested and stop_requested():
                    break
            resumes = sorted(folder.glob("*_Resume.pdf"))
            covers = sorted(folder.glob("*_CoverLetter.pdf"))
            if not resumes or not covers:
                failed.append(key)
                emit("needs_attention", {"key": key,
                                         "reason": "tailored resume and cover letter are required"})
                continue
            apply_flow.write_review(folder, meta, resumes[0], covers[0])
            gate = presubmit.evaluate(meta.get("company"), meta.get("title"),
                                      meta.get("job_id"), meta.get("url"), folder,
                                      meta.get("match"))
            if not gate.get("submit"):
                failed.append(key)
                emit("needs_attention", {"key": key,
                                         "reason": f"presubmit failed: {gate.get('reason', 'unknown')}"})
                continue

            attempts = 0
            while attempts < 3:
                result = apply_flow._browser_submit(page, folder, meta, resumes[0],
                                                    covers[0], dry_run=dry_run)
                if result.get("submitted"):
                    recorded = finalize.finalize(folder, "Agent")
                    done.append(key)
                    emit("submitted", {"key": key, "tracking_ok": bool(recorded.get("ok")),
                                       "tracking_error": recorded.get("error", "")})
                    break
                if result.get("dry_run"):
                    done.append(key)
                    emit("dry_run", {"key": key})
                    break
                reason = str(result.get("reason") or "")
                questions = [str(question) for question in result.get("questions") or []]
                if _captcha_reason(reason):
                    emit("captcha", {"key": key, "reason": reason})
                    deadline = time.monotonic() + config["captcha"]
                    while time.monotonic() < deadline:
                        try:
                            if not apply_flow._captcha_present(page):
                                break
                        except Exception:
                            break
                        if stop_requested and stop_requested():
                            break
                        time.sleep(2)
                    still = False
                    try:
                        still = apply_flow._captcha_present(page)
                    except Exception:
                        still = False
                    if still:
                        failed.append(key)
                        emit("needs_attention", {"key": key,
                                                 "reason": "CAPTCHA not solved in time"})
                        break
                    attempts += 1
                    continue
                if questions and wait_for_answer is not None:
                    emit("needs_answer", {"key": key, "questions": questions})
                    answered = wait_for_answer(key, questions, config["answer"],
                                               stop_requested)
                    if answered:
                        attempts += 1
                        continue
                    failed.append(key)
                    emit("needs_attention", {"key": key,
                                             "reason": "no answer within the wait window"})
                    break
                failed.append(key)
                emit("needs_attention", {"key": key, "reason": reason or "apply needs attention"})
                break
    finally:
        try:
            context.close()
        except Exception:
            pass
        try:
            runtime.stop()
        except Exception:
            pass
        emit("finished", {"done": done, "failed": failed})

    return {"ok": not failed, "done": done, "failed": failed, "dry_run": dry_run}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keys", nargs="+", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    def on_event(kind, payload):
        print(json.dumps({"event": kind, **payload}, ensure_ascii=False), flush=True)

    result = run(args.keys, dry_run=args.dry_run, on_event=on_event)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
