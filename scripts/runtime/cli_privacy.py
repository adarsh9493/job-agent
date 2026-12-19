"""Shared CLI output/exception privacy boundary.

Every runtime adapter entry point routes stdout, stderr, argparse messages, and unhandled
exception tracebacks through this module. Normal adapters still redact their structured payloads
before serialization (with the known profile root); this wrapper is the final defense for output
that never reaches the normal emitter, such as parser errors, startup failures, and tracebacks.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
import traceback
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _RUNTIME_DIR.parent
for _entry in (str(_RUNTIME_DIR), str(_SCRIPTS_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import profile_paths  # noqa: E402
from services import privacy  # noqa: E402


def _argv_root(argv) -> str | None:
    args = list(sys.argv[1:] if argv is None else argv)
    for index, item in enumerate(args):
        for flag in ("--root", "--profile-dir"):
            if item == flag and index + 1 < len(args):
                return str(args[index + 1])
            if item.startswith(flag + "="):
                return str(item.split("=", 1)[1])
    override = os.environ.get(profile_paths.ENV_VAR, "").strip()
    if override:
        return override
    return None


def redaction_root(root=None) -> str | None:
    """Resolve a root string for redaction without creating or reading profile data."""
    try:
        if root is not None and str(root).strip():
            return str(profile_paths.profile_root(root))
        override = os.environ.get(profile_paths.ENV_VAR, "").strip()
        if override:
            return str(profile_paths.profile_root(override))
        return str(profile_paths.profile_root())
    except Exception:  # noqa: BLE001 - redaction must never crash the caller
        return str(root) if root is not None else None


class RedactingArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that redacts usage/error messages before writing them."""

    def _print_message(self, message, file=None):
        if message:
            message = privacy.redact_text(
                str(message), root=redaction_root(_argv_root(None))
            )
        super()._print_message(message, file)


class _RedactingTextStream:
    def __init__(self, stream, root, dynamic_root=None):
        self._stream = stream
        self._root_provider = dynamic_root or (lambda: root)

    def _root(self):
        try:
            return self._root_provider()
        except Exception:  # noqa: BLE001
            return None

    def write(self, text):
        if not isinstance(text, str):
            text = str(text)
        try:
            safe = privacy.redact_text(text, root=self._root())
        except Exception:  # noqa: BLE001 - never break CLI output on redactor edge
            safe = text
        return self._stream.write(safe)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        return self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def redact_io(func):
    """Decorator: wrap the current stdout/stderr in redacting streams for one call.

    Exceptions (including ``SystemExit`` from argparse) propagate unchanged so direct callers
    and tests see normal behavior; only output bytes are redacted. The entry-point wrapper
    uses the same redacting streams plus traceback/exit handling.
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        root = redaction_root(_argv_root(None))
        original_stdout, original_stderr = sys.stdout, sys.stderr
        stdout = _RedactingTextStream(original_stdout, root)
        stderr = _RedactingTextStream(original_stderr, root)
        sys.stdout, sys.stderr = stdout, stderr
        try:
            return func(*args, **kwargs)
        finally:
            try:
                stdout.flush()
            except Exception:  # noqa: BLE001
                pass
            try:
                stderr.flush()
            except Exception:  # noqa: BLE001
                pass
            sys.stdout, sys.stderr = original_stdout, original_stderr

    return wrapper


def run_safely(main_func) -> int:
    """Run a CLI main() with redacted stdout/stderr and redacted exception tracebacks."""
    root = redaction_root(_argv_root(None))
    original_stdout, original_stderr = sys.stdout, sys.stderr
    stdout = _RedactingTextStream(original_stdout, root)
    stderr = _RedactingTextStream(original_stderr, root)
    sys.stdout, sys.stderr = stdout, stderr
    exit_code = 0
    try:
        try:
            result = main_func()
            exit_code = result if isinstance(result, int) else 0
        except SystemExit as error:
            code = error.code
            if code is None:
                exit_code = 0
            elif isinstance(code, int):
                exit_code = code
            else:
                print(str(code), file=sys.stderr)
                exit_code = 1
        except KeyboardInterrupt:
            print("Interrupted.", file=sys.stderr)
            exit_code = 130
        except Exception:  # noqa: BLE001 - redact any unhandled CLI exception
            print(traceback.format_exc().rstrip(), file=sys.stderr)
            exit_code = 1
    finally:
        try:
            stdout.flush()
        except Exception:  # noqa: BLE001
            pass
        try:
            stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        sys.stdout, sys.stderr = original_stdout, original_stderr
    return exit_code
