import copy
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager

try:
    import fcntl
    _WINDOWS = False
except ImportError:
    import msvcrt
    _WINDOWS = True

log = logging.getLogger("json_store")

_registry_lock = threading.Lock()
_thread_locks = {}
_local = threading.local()

LOCK_TIMEOUT = 15.0


def _thread_lock(key):
    with _registry_lock:
        lock = _thread_locks.get(key)
        if lock is None:
            lock = _thread_locks[key] = threading.RLock()
        return lock


def _acquire(handle):
    if not _WINDOWS:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if time.monotonic() > deadline:
                raise TimeoutError("Could not lock " + handle.name)
            time.sleep(0.05)


def _release(handle):
    if not _WINDOWS:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


@contextmanager
def _locked(path):
    key = os.path.abspath(path)
    held = getattr(_local, "held", None)
    if held is None:
        held = _local.held = set()

    with _thread_lock(key):
        if key in held:
            yield
            return

        handle = open(key + ".lock", "a+b")
        try:
            _acquire(handle)
            held.add(key)
            try:
                yield
            finally:
                held.discard(key)
                _release(handle)
        finally:
            handle.close()


def _replace(source, target):
    for attempt in range(40):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.05)


def _write_atomic(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        dir=directory, prefix=os.path.basename(path) + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        _replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _read_raw(path):
    for attempt in range(40):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = handle.read()
            return raw if raw.strip() else None
        except FileNotFoundError:
            return None
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.05)


def _parse(raw):
    try:
        return json.loads(raw), True
    except ValueError:
        pass
    try:
        value, _ = json.JSONDecoder().raw_decode(raw.lstrip())
        return value, False
    except ValueError:
        return None, False


def _repair(path, default):
    with _locked(path):
        raw = _read_raw(path)
        if raw is None:
            return default

        value, clean = _parse(raw)
        if clean:
            return value

        backup = "%s.corrupt-%d" % (path, int(time.time()))
        try:
            shutil.copy2(path, backup)
        except OSError:
            pass

        recovered = value is not None
        if not recovered:
            value = default

        _write_atomic(path, value)
        log.error(
            "%s was corrupted (%s), backup saved to %s",
            path,
            "first valid JSON document kept" if recovered else "reset to empty",
            backup,
        )
        return value


def load_json(filepath, default=None):
    if default is None:
        default = {}

    raw = _read_raw(filepath)
    if raw is None:
        return default

    value, clean = _parse(raw)
    if clean:
        return value

    return _repair(filepath, default)


def save_json(filepath, data):
    with _locked(filepath):
        _write_atomic(filepath, data)


def update_json(filepath, mutate, default=None):
    with _locked(filepath):
        data = load_json(filepath, default)
        before = copy.deepcopy(data)
        result = mutate(data)
        if data != before:
            _write_atomic(filepath, data)
        return result