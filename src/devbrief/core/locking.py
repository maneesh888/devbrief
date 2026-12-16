import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

from devbrief.core import config


@contextmanager
def state_lock():
    """Exclusive inter-process lock around read-modify-write of devbrief state.
    Not re-entrant: take it only in public entry points, never nested."""
    lock_path = config.LOCK_PATH
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        tmp_path.write_text(text)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)
