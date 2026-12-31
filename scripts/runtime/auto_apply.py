#!/usr/bin/env python
"""Fast-track automatic application submission (standing authorization).

    python scripts/runtime/auto_apply.py auth-status
    python scripts/runtime/auto_apply.py auth-enable
    python scripts/runtime/auto_apply.py auth-pause
    python scripts/runtime/auto_apply.py auth-revoke
    python scripts/runtime/auto_apply.py run --key <workflow-key>            # fill + verify only
    python scripts/runtime/auto_apply.py run --key <workflow-key> --submit   # submit when authorized
    python scripts/runtime/auto_apply.py run --url <posting-url> --submit    # caller answers via --answers

Standing authorization is disabled by default, is separate from Answer Bank
approval, and is checked before any Submit click. Without --submit the run
only fills and verifies. Prints one JSON line.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _RUNTIME_DIR.parent
for _entry in (str(_RUNTIME_DIR), str(_SCRIPTS_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from services import browser_application_service, preferences_service, privacy  # noqa: E402
import cli_privacy  # noqa: E402


def _terminal_asker():
    """Supervised terminal prompt for genuinely new required questions."""
    def _ask(label):
        print(f"\nNew application question: {label}", file=sys.stderr, flush=True)
        print("Answer exactly as it should appear on the form "
              "(for dropdowns, the option text, e.g. Yes/No). "
              "The answer is saved to the Answer Bank for reuse.",
              file=sys.stderr, flush=True)
        try:
            answer = input("Your answer (leave empty to skip): ")
        except EOFError:
            return None
        return answer.strip() or None
    return _ask


def _emit(payload) -> None:
    print(json.dumps(privacy.redact_sensitive(payload), ensure_ascii=False,
                     separators=(",", ":")))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Automatic Job Agent applications")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("auth-status")
    sub.add_parser("auth-enable")
    sub.add_parser("auth-pause")
    sub.add_parser("auth-revoke")
    run = sub.add_parser("run")
    run.add_argument("--url", default="")
    run.add_argument("--key", default="")
    run.add_argument("--answers", default="", help="JSON object of question -> answer (URL mode)")
    run.add_argument("--submit", action="store_true",
                     help="click Submit when standing authorization is enabled and verification passes")
    run.add_argument("--headless", action="store_true")
    run.add_argument("--resume", default="")
    run.add_argument("--cover", default="")
    run.add_argument("--screenshot", default="")
    run.add_argument("--timeout", type=int, default=20)
    run.add_argument("--no-ask", action="store_true",
                     help="never prompt for new questions (default: prompt in the terminal)")
    run.add_argument("--keep-open", action="store_true",
                     help="leave the browser open after a non-submitted run for supervised review")
    args = parser.parse_args(argv)

    def _auth_payload(result):
        auth = result.get("authorization") or preferences_service.standing_authorization()
        return {"ok": bool(result.get("ok", True)), "enabled": bool(auth.get("enabled")),
                "status": auth.get("status")}

    if args.command == "auth-status":
        _emit({"ok": True, **_auth_payload({"ok": True})})
        return 0
    if args.command == "auth-enable":
        _emit(_auth_payload(preferences_service.enable_standing_authorization()))
        return 0
    if args.command == "auth-pause":
        _emit(_auth_payload(preferences_service.pause_standing_authorization()))
        return 0
    if args.command == "auth-revoke":
        _emit(_auth_payload(preferences_service.revoke_standing_authorization()))
        return 0

    answers = {}
    if args.answers:
        try:
            answers = json.loads(args.answers)
        except ValueError as error:
            _emit({"ok": False, "status": "error", "reasons": [f"invalid --answers JSON: {error}"]})
            return 1
    url = args.url
    if args.key and not url:
        from services import workflow_service as wf
        state = wf.load_workflow_state()
        entry = state["opportunities"].get(args.key) or {}
        url = str((entry.get("job") or {}).get("url") or "")
    if not url:
        _emit({"ok": False, "status": "error", "reasons": ["--url or a workflow --key with a URL is required"]})
        return 1

    result = browser_application_service.run_application(
        url, answers, key=args.key or None, submit=args.submit,
        headless=args.headless, resume_path=args.resume or None,
        cover_path=args.cover or None,
        screenshot_path=args.screenshot or None,
        confirm_timeout=args.timeout,
        asker=None if (args.no_ask or args.headless) else _terminal_asker(),
        keep_open=args.keep_open,
    )
    _emit(result)
    if args.keep_open and result.get("browser_open"):
        print("\nBrowser left open for supervised review. If you complete or "
              "submit manually in the browser, record a confirmed submission "
              "afterwards with workflow.py record-submission --confirm.",
              file=sys.stderr, flush=True)
        try:
            input("Press Enter to close the browser and finish: ")
        except EOFError:
            pass
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
