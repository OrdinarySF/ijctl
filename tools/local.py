"""Shared build/test paths and safety checks. Not imported by the installed executable."""
import contextlib
import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path

from . import ROOT, WORK

os.umask(0o077)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    st = path.stat()
    require(path.resolve() == path and path.is_dir() and st.st_uid == os.getuid()
            and not st.st_mode & 0o077, f"Expected a private, unlinked directory (0700): {path}")


private_dir(WORK)
private_dir(WORK / "tmp")
os.environ["TMPDIR"] = str(WORK / "tmp")


def configured(name, default=None):
    value = os.environ.get(name, default)
    require(value, f"Set {name} to a local directory")
    path = Path(value).expanduser().resolve()
    require(path.is_dir(), f"{name} is not a directory: {path}")
    return path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        json.dump(data, out, indent=2, ensure_ascii=False)
        out.write("\n")
    Path(out.name).replace(path)


@contextlib.contextmanager
def exclusive():
    # A build publishes one JAR, one lock and one executable at a time.
    with (WORK / "build.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        yield
