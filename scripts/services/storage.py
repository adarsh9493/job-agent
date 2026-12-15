"""Small file/JSON helpers shared by onboarding services."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import tempfile
import threading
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


@contextmanager
def file_lock(path):
    """Serialize a short read-modify-write operation across threads and processes.

    Uses an in-process lock plus an OS lock on a sidecar `.lock` file. The lock is not reentrant;
    callers must not nest locks for the same path.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_name(target.name + ".lock")
    thread_lock = _thread_lock_for(target)
    with thread_lock:
        handle = open(lock_path, "a+b")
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
            yield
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


def today() -> str:
    return date.today().isoformat()


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (OSError, ValueError):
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
        os.replace(temporary, path)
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
