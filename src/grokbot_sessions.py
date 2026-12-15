"""Private, crash-safe CLI conversation bindings; one writer per bot."""

from contextlib import contextmanager
import file_lock as fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

from platform_runtime import state_dir
from grokbot_gateway import GrokError


def directory():
    path = state_dir() / "grokbot" / "sessions"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


def valid_id(ident):
    try:
        return str(uuid.UUID(ident)) == ident
    except (ValueError, TypeError, AttributeError):
        return False


def save(session):
    if not valid_id(session.get("id")):
        raise GrokError("Invalid saved Grok Bot session identifier.")
    session["updated"] = time.time()
    write_json(directory() / (session["id"] + ".json"), session)


def write_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix=".session-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_session(path, cwd):
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(row, dict) and valid_id(row.get("id")) and row.get("id") == path.stem
                and isinstance(row.get("cwd"), str) and (cwd is None or row["cwd"] == str(cwd))):
            return row
    except (OSError, ValueError):
        pass
    return None


def sessions(cwd=None):
    rows = [row for path in directory().glob("*.json") if (row := read_session(path, cwd)) is not None]
    return sorted(rows, key=lambda row: row.get("updated", 0), reverse=True)


def load(ident=None, cwd=None):
    if valid_id(ident):
        row = read_session(directory() / (ident + ".json"), cwd)
        matches = [row] if row else []
    else:
        matches = [row for row in sessions(cwd)
                   if (row["id"].startswith(ident) if ident else not row.get("reuse_name"))]
    if not matches:
        raise GrokError("No matching CLI session. Run grokbot ls, or start a new conversation.")
    if ident and len(matches) > 1:
        raise GrokError("Ambiguous session prefix. Use the full ID from grokbot ls.")
    return matches[0]


def remove(ident):
    """Forget a saved conversation: its file, its lock, and any --reuse name bound to it,
    so that name starts a new bot next time instead of failing on a deleted one."""
    if not valid_id(ident):
        raise GrokError("Invalid saved Grok Bot session identifier.")
    for path in (directory() / (ident + ".json"), directory() / (ident + ".lock")):
        path.unlink(missing_ok=True)
    named = directory().parent / "named"
    for path in named.glob("*.json") if named.is_dir() else []:
        try:
            if json.loads(path.read_text(encoding="utf-8")) == ident:
                path.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


@contextmanager
def lease(session, wait=None):
    """Hold the conversation, one writer at a time. While another CLI holds it,
    wait() is called between tries: it returns True to try again, False to give up."""
    if not valid_id(session.get("id")):
        raise GrokError("Invalid session identifier.")
    path = directory() / (session["id"] + ".lock")
    with lock(path, "This conversation is open in another CLI. Start a new conversation or close that CLI.", wait):
        yield


@contextmanager
def named_lease(name, cwd, mode, machine, bypass, system, integration=None):
    scope = json.dumps([name, cwd, mode, machine, bypass, system, integration])
    key = hashlib.sha256(scope.encode("utf-8")).hexdigest()
    root = directory().parent / "named"
    root.mkdir(mode=0o700, exist_ok=True)
    binding = root / (key + ".json")
    with lock(root / (key + ".lock"), f"Grok Bot conversation {name} is already in use."):
        try:
            ident = json.loads(binding.read_text(encoding="utf-8"))
        except FileNotFoundError:
            # Recover a session if the process stopped between saving it and binding the name.
            session = next((row for row in sessions(cwd) if row.get("reuse_key") == key), None)
            if session:
                write_json(binding, session["id"])
        except ValueError as exc:
            raise GrokError("Invalid named Grok Bot conversation binding.") from exc
        else:
            if not valid_id(ident):
                raise GrokError("Invalid named Grok Bot conversation binding.")
            session = load(ident, cwd)
        yield binding, session


@contextmanager
def lock(path, busy, wait=None):
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a") as handle:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if wait is None or not wait():
                    raise GrokError(busy) from None
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
