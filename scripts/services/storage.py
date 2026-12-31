"""Small file/JSON helpers shared by onboarding services."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

_PATH_THREAD_LOCKS: dict[str, threading.Lock] = {}
_PATH_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _PATH_THREAD_LOCKS_GUARD:
        lock = _PATH_THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PATH_THREAD_LOCKS[key] = lock
        return lock


class LockTimeoutError(TimeoutError):
    """Raised when a file lock cannot be acquired before its timeout."""


@contextmanager
def file_lock(path, timeout: float | None = None):
    """Serialize a short read-modify-write operation across threads and processes.

    Uses an in-process lock plus an OS lock on a sidecar `.lock` file. The lock is not reentrant;
    callers must not nest locks for the same path. Acquisition is bounded so a stuck writer cannot
    block a caller forever.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_name(target.name + ".lock")
    wait_seconds = 15.0 if timeout is None else max(0.0, float(timeout))
    deadline = time.monotonic() + wait_seconds
    thread_lock = _thread_lock_for(target)
    if not thread_lock.acquire(timeout=max(0.01, wait_seconds)):
        raise LockTimeoutError(f"timed out waiting for file lock at {target}")
    handle = None
    locked = False
    try:
        handle = open(lock_path, "a+b")
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError as error:
                if time.monotonic() >= deadline:
                    raise LockTimeoutError(
                        f"timed out waiting for file lock at {target}"
                    ) from error
                time.sleep(0.01)
        yield
    finally:
        try:
            if locked:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            if handle is not None:
                handle.close()
            thread_lock.release()


def today() -> str:
    return date.today().isoformat()


def read_json(path, default=None):
    for attempt in range(4):
        try:
            with open(path, encoding="utf-8-sig") as handle:
                return json.load(handle)
        except PermissionError:
            if attempt < 3:
                time.sleep(0.01)
                continue
            return default
        except (OSError, ValueError):
            return default
    return default


def write_json(path, payload) -> None:
    """Atomic UTF-8 JSON write; creates the parent directory only when writing."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
        for attempt in range(60):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt >= 59:
                    raise
                time.sleep(0.01)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_text(path, text: str) -> None:
    """Atomic UTF-8 text write; creates the parent directory only when writing."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
