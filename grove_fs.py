"""One place for the file races Windows has and POSIX does not.

On Windows, replacing a file another process has open, or opening one that is being
replaced, can fail with a sharing violation (PermissionError). It is a moment, not a
refusal: these helpers retry a few times with a short wait and only then raise.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

TRIES = 300
WAIT = 0.01


def retry_sharing(fn, *args, **kwargs):
    """fn(*args, **kwargs), retried while it raises PermissionError (about three seconds: a slow one-core runner and a virus scanner can hold a file that long)."""
    for i in range(TRIES):
        try:
            return fn(*args, **kwargs)
        except PermissionError:
            if i == TRIES - 1:
                raise
            time.sleep(WAIT)


def replace(src, dst) -> None:
    """os.replace(src, dst), retried through a sharing violation."""
    retry_sharing(os.replace, src, dst)


def read_text(path, encoding: str = "utf-8") -> str:
    """Path(path).read_text(), retried through a sharing violation."""
    return retry_sharing(Path(path).read_text, encoding=encoding)
