#!/usr/bin/env python
"""Validate and safely update the persisted application-session checkpoint."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import events
from _common import replace_with_retry

from paths import DATA, ROOT as REPO_ROOT  # noqa: E402

DEFAULT_STATE = DATA / "state" / "state.json"
LOCK_MAX_AGE_HOURS = 12
SCHEMA_VERSION = 1
SESSION_COUNTERS = (
    "applied",
    "failed",
    "manual_needed",
    "queued",
    "skipped",
    "submitted",
)
APPLY_CHOICES = ("manual", "agent")
SEARCH_FOCI = ("all", "adas", "autonomy", "hil", "integration", "automation",
               "second_tier", "ivi", "test")


def _is_nonnegative_integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_state(state, expected_mode=None):
    """Return checkpoint errors; an empty list means the state is structurally valid."""
    if not isinstance(state, dict):
        return ["checkpoint root must be a JSON object"]

    errors = []
    schema_version = state.get("schema_version")
    if not _is_nonnegative_integer(schema_version):
        errors.append("schema_version must be a non-negative integer; run migrate_state.py --apply")
    elif schema_version != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version {schema_version}; expected {SCHEMA_VERSION}")

    mode = state.get("mode")
    if mode not in ("running", "stopped"):
        errors.append("mode must be 'running' or 'stopped'")
    elif expected_mode is not None and mode != expected_mode:
        errors.append(f"mode is {mode!r}; expected {expected_mode!r}")

    if not isinstance(state.get("queue"), list):
        errors.append("queue must be a list")
    if not isinstance(state.get("current"), dict):
        errors.append("current must be an object")

    choices = state.get("apply_choices", {})
    if not isinstance(choices, dict):
        errors.append("apply_choices must be an object")
    else:
        for job_key, choice in choices.items():
            if not isinstance(job_key, str) or choice not in APPLY_CHOICES:
                errors.append(f"apply_choices.{job_key} must be 'manual' or 'agent'")

    cursor = state.get("search_cursor")
    if not isinstance(cursor, dict):
        errors.append("search_cursor must be an object")
    else:
        company = cursor.get("company")
        if not isinstance(company, str):
            errors.append("search_cursor.company must be a string")
        if not _is_nonnegative_integer(cursor.get("index")):
            errors.append("search_cursor.index must be a non-negative integer")

    sweep = state.get("sweep")
    if not isinstance(sweep, dict):
        errors.append("sweep must be an object")
    else:
        sweep_cursor = sweep.get("cursor")
        if not isinstance(sweep_cursor, str):
            errors.append("sweep.cursor must be a string")
        elif isinstance(cursor, dict) and isinstance(cursor.get("company"), str):
            company = cursor["company"]
            if bool(company.strip()) != bool(sweep_cursor.strip()):
                errors.append("search_cursor.company and sweep.cursor must both be set or empty")
            elif company and company != sweep_cursor:
                errors.append("search_cursor.company and sweep.cursor must match")
            elif not company and cursor.get("index") != 0:
                errors.append("an empty cursor requires search_cursor.index to be zero")
            elif mode == "running" and not company:
                errors.append("a running checkpoint requires an initialized company cursor")

    focus = state.get("search_focus")
    if focus is not None and focus not in SEARCH_FOCI:
        errors.append(f"search_focus must be one of {', '.join(SEARCH_FOCI)}")

    held = state.get("held_roles")
    if held is not None:
        if not isinstance(held, list):
            errors.append("held_roles must be a list")
        else:
            for row in held:
                if not isinstance(row, dict) or not str(row.get("key") or "").strip():
                    errors.append("held_roles rows require a key")
                elif row.get("status") not in ("held", "promoted", "skipped"):
                    errors.append("held_roles.status must be held, promoted, or skipped")

    last_search = state.get("last_search")
    if last_search is not None and not isinstance(last_search, dict):
        errors.append("last_search must be an object")

    preparation = state.get("preparation_requests")
    if preparation is not None:
        if not isinstance(preparation, list):
            errors.append("preparation_requests must be a list")
        else:
            for row in preparation:
                if not isinstance(row, dict) or not str(row.get("key") or "").strip():
                    errors.append("preparation_requests rows require a key")
                elif row.get("status") not in ("pending", "done"):
                    errors.append("preparation_requests.status must be pending or done")

    requests = state.get("regenerate_requests")
    if requests is not None:
        if not isinstance(requests, list):
            errors.append("regenerate_requests must be a list")
        else:
            for row in requests:
                if not isinstance(row, dict) or not str(row.get("key") or "").strip():
                    errors.append("regenerate_requests rows require a key")
                elif row.get("status") not in ("pending", "done"):
                    errors.append("regenerate_requests.status must be pending or done")

    for name in ("tailoring_jobs", "apply_jobs", "application_records",
                 "job_stages", "batch_apply"):
        value = state.get(name)
        if value is not None and not isinstance(value, dict):
            errors.append(f"{name} must be an object")
    stages = state.get("job_stages")
    if isinstance(stages, dict):
        allowed = {"candidate", "tailored", "applied_agent", "applied_manual"}
        for key, row in stages.items():
            if not isinstance(row, dict) or row.get("stage") not in allowed:
                errors.append(f"job_stages.{key}.stage must be one of {', '.join(sorted(allowed))}")

    mail_checks = state.get("mail_check_requests")
    if mail_checks is not None:
        if not isinstance(mail_checks, list):
            errors.append("mail_check_requests must be a list")
        else:
            for row in mail_checks:
                if not isinstance(row, dict) or not str(row.get("company") or "").strip():
                    errors.append("mail_check_requests rows require a company")

    if not _is_nonnegative_integer(state.get("applications_this_session")):
        errors.append("applications_this_session must be a non-negative integer")

    stats = state.get("session_stats")
    if not isinstance(stats, dict):
        errors.append("session_stats must be an object")
    else:
        for key in SESSION_COUNTERS:
            if not _is_nonnegative_integer(stats.get(key)):
                errors.append(f"session_stats.{key} must be a non-negative integer")

    return errors


def read_state(path):
    """Read the UTF-8 (optionally BOM-prefixed) checkpoint JSON."""
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_state_atomically(path, state):
    """Replace the checkpoint only after the complete JSON has been written."""
    path = Path(path)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(state, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        replace_with_retry(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _sidecar(state_path, name):
    return Path(state_path).parent / name


@contextmanager
def _locked_file(path, create=False):
    """Serialize lock-file reads/writes across short-lived CLI processes."""
    path = Path(path)
    if not create and not path.is_file():
        yield None
        return
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            locked = True
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            locked = True
        yield handle
    finally:
        if locked:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _read_lock(handle):
    if handle is None:
        return None
    handle.seek(0)
    raw = handle.read().strip(b"\x00\r\n")
    if not raw:
        return {}
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_lock(handle, info):
    handle.seek(0)
    handle.truncate()
    handle.write(json.dumps(info, ensure_ascii=False).encode("utf-8") + b"\n")
    handle.flush()
    os.fsync(handle.fileno())


def _lock_state(info):
    if not info:
        return {"held": False, "stale": True}
    since = info.get("heartbeat_at") or info.get("since")
    age_hours = None
    try:
        started = datetime.fromisoformat(str(since))
        age_hours = (datetime.now().astimezone() - started).total_seconds() / 3600
    except (ValueError, TypeError):
        pass
    stale = age_hours is None or age_hours < 0 or age_hours > LOCK_MAX_AGE_HOURS
    held = not stale and not info.get("released")
    return {
        "held": held,
        "pid": info.get("pid"),
        "since": info.get("since"),
        "stale": stale,
        "age_hours": None if age_hours is None else round(age_hours, 1),
    }


def lock_status(path=None):
    """Describe the 12-hour run lease; CLI process exit does not release the session."""
    path = Path(DEFAULT_STATE.parent / "run.lock" if path is None else path)
    try:
        with _locked_file(path) as handle:
            if handle is None:
                return {"held": False}
            info = _read_lock(handle)
    except OSError as error:
        return {"held": False}
    return _lock_state(info)


def acquire_lock(path=None):
    """Take a single-run lease, atomically replacing only an expired/released lease."""
    path = Path(DEFAULT_STATE.parent / "run.lock" if path is None else path)
    with _locked_file(path, create=True) as handle:
        previous = _read_lock(handle)
        status = _lock_state(previous)
        if status.get("held"):
            if status.get("pid") == os.getpid():
                return {"ok": True, "pid": os.getpid(), "since": status.get("since"),
                        "reused": True}
            return {"ok": False, "reason": "another run holds the lock", **status}
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        info = {"pid": os.getpid(), "since": now, "heartbeat_at": now, "released": False}
        _write_lock(handle, info)
        return {"ok": True, "pid": os.getpid(), "since": now,
                "stale_replaced": bool(status.get("stale"))}


def release_lock(path=None):
    """Mark the lease released; keep the file so updates stay serialized across processes."""
    path = Path(DEFAULT_STATE.parent / "run.lock" if path is None else path)
    if not path.is_file():
        return {"ok": True, "released": False}
    with _locked_file(path) as handle:
        info = _read_lock(handle)
        if not info or info.get("released"):
            return {"ok": True, "released": False}
        info["released"] = True
        info["released_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        _write_lock(handle, info)
    return {"ok": True, "released": True}


def _pid_alive(pid) -> bool:
    """True when the process exists. On Windows the PID must also be a Python process."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            if code.value != 259:  # STILL_ACTIVE
                return False
        finally:
            kernel32.CloseHandle(handle)
        name = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(name))
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            if not kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
                return True  # alive, image unknown: assume it is ours
        finally:
            kernel32.CloseHandle(handle)
        return "python" in name.value.lower()
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _reset_running_mode(state_path) -> tuple[bool, str]:
    """Turn a stale "running" mode into "stopped".

    Returns (changed, mode). `changed` is True only when this call wrote the state.
    """
    try:
        payload = read_state(state_path)
    except (OSError, ValueError):
        return False, ""
    if not isinstance(payload, dict):
        return False, ""
    mode = str(payload.get("mode") or "")
    if mode != "running":
        return False, mode
    payload["mode"] = "stopped"
    payload["last_stop_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    payload["last_updated"] = payload["last_stop_at"]
    write_state_atomically(state_path, payload)
    return True, "stopped"


def reap_stale_lock(state_path=None, path=None) -> dict:
    """Release an expired lease whose owner is gone and reset a stale "running" mode.

    `reaped` is True only when this call actually released a lease or reset the mode,
    so callers can log exactly what happened.
    """
    path = Path(DEFAULT_STATE.parent / "run.lock" if path is None else path)
    state_path = Path(DEFAULT_STATE if state_path is None else state_path)
    if not path.is_file():
        # No lease at all: a "running" mode cannot be real.
        changed, mode = _reset_running_mode(state_path)
        return {"reaped": changed, "reason": "no lock", "mode": mode}
    pid = None
    with _locked_file(path) as handle:
        info = _read_lock(handle)
        if not info or info.get("released"):
            changed, mode = _reset_running_mode(state_path)
            return {"reaped": changed, "reason": "free", "mode": mode}
        status = _lock_state(info)
        pid = info.get("pid")
        if _pid_alive(pid):
            return {"reaped": False, "reason": "live", "pid": pid}
        if status.get("held"):
            # A fresh lease belongs to the run the session just started: `checkpoint.py
            # set-mode` takes the lease and exits immediately. Only an expired lease
            # whose owner is gone is a crashed run.
            return {"reaped": False, "reason": "fresh", "pid": pid}
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        info["released"] = True
        info["released_at"] = now
        info["reaped_pid"] = pid
        info["pid"] = None
        _write_lock(handle, info)
    if path.is_file():
        path.unlink(missing_ok=True)

    _changed, mode = _reset_running_mode(state_path)
    return {"reaped": True, "pid": pid, "mode": mode}


def refresh_lock(path=None):
    """Extend a current lease at a durable running-session checkpoint."""
    path = Path(DEFAULT_STATE.parent / "run.lock" if path is None else path)
    with _locked_file(path) as handle:
        if handle is None:
            return {"ok": False, "reason": "run lock is missing"}
        info = _read_lock(handle)
        status = _lock_state(info)
        if not status.get("held"):
            return {"ok": False, "reason": "run lock lease is not active", **status}
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        info["heartbeat_at"] = now
        _write_lock(handle, info)
    return {"ok": True, "heartbeat_at": now}


def _merge(base, patch):
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def set_mode(path, mode):
    """Atomically set the lifecycle mode; repeating the same mode is a no-op."""
    state = read_state(path)
    errors = validate_state(state)
    if errors:
        raise ValueError("; ".join(errors))

    lock_path = _sidecar(path, "run.lock")
    if state.get("mode") == mode:
        if mode == "running":
            lock = acquire_lock(lock_path)
            if not lock.get("ok"):
                raise ValueError(lock["reason"])
        return state

    if mode == "running":
        lock = acquire_lock(lock_path)
        if not lock.get("ok"):
            raise ValueError(lock["reason"])

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    state["mode"] = mode
    state["last_updated"] = now
    if mode == "running":
        state["started_at"] = now
    else:
        state["last_stop_at"] = now

    errors = validate_state(state, expected_mode=mode)
    if errors:
        raise ValueError("; ".join(errors))
    write_state_atomically(path, state)
    events.append(
        "mode",
        key=f"mode:{mode}:{now}",
        path=_sidecar(path, "events.jsonl"),
        mode=mode,
        cursor=state["search_cursor"]["company"],
        queued=len(state["queue"]),
    )
    if mode == "stopped":
        release_lock(lock_path)
    return state


def save(path, payload, replace=()):
    """Merge a partial checkpoint and validate it; repeating the same payload is safe.

    `replace` names top-level keys whose supplied value replaces the stored value
    instead of being recursively merged (used when a map entry must be removed).
    """
    if not isinstance(payload, dict):
        raise ValueError("checkpoint payload must be a JSON object")
    state = read_state(path)
    merged = _merge(state, json.loads(json.dumps(payload)))
    for key in replace or ():
        if key in payload:
            merged[key] = json.loads(json.dumps(payload[key]))
    errors = validate_state(merged)
    if errors:
        raise ValueError("; ".join(errors))
    merged["last_updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
    write_state_atomically(path, merged)
    if merged.get("mode") == "running":
        refresh_lock(_sidecar(path, "run.lock"))
    digest = hashlib.sha1(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    events.append(
        "checkpoint",
        key=f"save:{digest}",
        path=_sidecar(path, "events.jsonl"),
        fields=sorted(payload),
        mode=merged.get("mode"),
    )
    return merged


def initialize_state(path):
    """Create a valid empty checkpoint for a first-time user."""
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"checkpoint already exists: {path}")

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    state = {
        "version": 1,
        "schema_version": SCHEMA_VERSION,
        "mode": "stopped",
        "started_at": "",
        "last_stop_at": "",
        "last_updated": now,
        "applications_this_session": 0,
        "current": {},
        "queue": [],
        "apply_choices": {},
        "job_stages": {},
        "search_cursor": {"tier": "approved", "index": 0, "company": ""},
        "sweep": {"cursor": ""},
        "session_stats": {key: 0 for key in SESSION_COUNTERS},
    }
    errors = validate_state(state, expected_mode="stopped")
    if errors:
        raise ValueError("; ".join(errors))
    path.parent.mkdir(parents=True, exist_ok=True)
    write_state_atomically(path, state)
    release_lock(_sidecar(path, "run.lock"))
    return state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state",
        type=Path,
        default=DEFAULT_STATE,
        help="checkpoint JSON path (default: data/state/state.json)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    validate_command = commands.add_parser("validate", help="validate checkpoint structure")
    validate_command.add_argument(
        "--expected-mode",
        choices=("running", "stopped"),
        help="also require the checkpoint to be in this lifecycle mode",
    )
    commands.add_parser("init", help="create an empty checkpoint for a first-time setup")
    mode_command = commands.add_parser(
        "set-mode", help="atomically set mode and update its lifecycle timestamp"
    )
    mode_command.add_argument("mode", choices=("running", "stopped"))
    save_command = commands.add_parser(
        "save", help="merge and validate a partial checkpoint (idempotent)"
    )
    save_command.add_argument(
        "--file", type=Path, help="JSON file to merge (default: stdin)"
    )
    commands.add_parser("release", help="mark the run lease released")
    commands.add_parser("lock-status", help="report whether a run lock is held")
    args = parser.parse_args(argv)

    try:
        if args.command == "validate":
            state = read_state(args.state)
            errors = validate_state(state, expected_mode=args.expected_mode)
            if errors:
                for error in errors:
                    print(f"ERROR: {error}")
                return 1
        elif args.command == "init":
            state = initialize_state(args.state)
        elif args.command == "save":
            if args.file:
                payload = json.loads(args.file.read_text(encoding="utf-8-sig"))
            else:
                payload = json.load(sys.stdin)
            state = save(args.state, payload)
        elif args.command == "release":
            result = release_lock(_sidecar(args.state, "run.lock"))
            print(f"Run lease released: {result['released']}")
            return 0
        elif args.command == "lock-status":
            status = lock_status(_sidecar(args.state, "run.lock"))
            print(json.dumps(status, separators=(",", ":")))
            return 0
        else:
            state = set_mode(args.state, args.mode)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"ERROR: {error}")
        return 1

    cursor = state["search_cursor"]["company"]
    label = "Checkpoint saved" if args.command == "save" else "Checkpoint valid"
    print(
        f"{label}: mode={state['mode']}, cursor={cursor}, "
        f"queued={len(state['queue'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
