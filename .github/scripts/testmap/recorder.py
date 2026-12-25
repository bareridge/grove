"""Which repo functions run, per test file: the recording half of CI's execution map (select_tests.py reads it).

Runs inside every Python process a test run starts (the pytest process, its xdist workers, and the `grove`
subprocesses the tests launch), through sys.monitoring's PY_START event (Python 3.12+): each repo function
reports itself the first time it starts, and the hook returns DISABLE for everything else (the standard
library, pytest, site-packages), so those cost one callback each, ever. A repo function that has already been
seen costs a dict lookup and a set test on each later call.

Settings come from the environment, which the sandbox the tests build for grove keeps:
    TESTMAP_DIR    where each process appends its lines (one file per process; absent: nothing is recorded)
    TESTMAP_ROOT   the checkout; its top-level *.py are the modules whose functions are recorded
    TESTMAP_TEST   the test the process is working for: a node id (`tests/test_x.py::test_y[a]`), or just the
                   file (`tests/test_x.py`) when a whole file stands for it (set by the pytest plugin around
                   each test and handed on to subprocesses, which read it once at start)

A line is `<test>\t<module file>\t<qualname>` (tabs and newlines in a test id escaped). A sandbox runs a copy of the modules (tests/conftest.py,
`tool/grove.py`), so a module is matched by its file name, wherever the copy lies.
"""
from __future__ import annotations

import contextlib
import os
import sys

MON = getattr(sys, "monitoring", None)
SUPPORTED = MON is not None

_dir = os.environ.get("TESTMAP_DIR")
_modules: set[str] = set()
_cache: dict = {}  # code object -> (module file, qualname) or None
_seen: set = set()
test: str | None = os.environ.get("TESTMAP_TEST")
_fd = -1


def escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def unescape(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append({"t": "\t", "n": "\n"}.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _classify(code):
    path = code.co_filename
    base = os.path.basename(path)
    if base not in _modules or "site-packages" in path or os.sep + ".venv" + os.sep in path:
        return None
    return base, getattr(code, "co_qualname", code.co_name)


def _on_start(code, offset):
    key = _cache.get(code, 0)
    if key == 0:
        key = _cache[code] = _classify(code)
    if key is None:
        return MON.DISABLE
    if test is not None and (test, key) not in _seen:
        _seen.add((test, key))
        os.write(_fd, f"{escape(test)}\t{key[0]}\t{key[1]}\n".encode())
    return None


def start() -> bool:
    """Begin recording in this process; False when there is nowhere to record or the Python is too old."""
    global _fd
    if not (_dir and SUPPORTED):
        return False
    root = os.environ.get("TESTMAP_ROOT") or os.getcwd()
    _modules.update(n for n in os.listdir(root) if n.endswith(".py"))
    os.makedirs(_dir, exist_ok=True)
    _fd = os.open(os.path.join(_dir, f"p{os.getpid()}.tsv"), os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    MON.use_tool_id(MON.PROFILER_ID, "testmap")
    MON.register_callback(MON.PROFILER_ID, MON.events.PY_START, _on_start)
    MON.set_events(MON.PROFILER_ID, MON.events.PY_START)
    return True


def set_test(name: str | None) -> None:
    """The pytest plugin: the test running now; subprocesses started meanwhile inherit it."""
    global test
    test = name
    if name is None:
        os.environ.pop("TESTMAP_TEST", None)
    else:
        os.environ["TESTMAP_TEST"] = name


def use_template(name: str) -> None:
    """This test uses the template `name` (built once per process, copied into every sandbox that asks): it gets
    whatever functions the build ran, recorded once under template_build, whichever test happened to build it."""
    if _fd >= 0 and test is not None and (test, "@template", name) not in _seen:
        _seen.add((test, "@template", name))
        os.write(_fd, f"{escape(test)}\t@template\t{name}\n".encode())


@contextlib.contextmanager
def template_build(name: str):
    """Around the build of template `name`: what runs, in this process and in the subprocesses it starts, is
    recorded for the template, not for the test that is building it."""
    saved = test
    set_test(f"template:{name}")
    try:
        yield
    finally:
        set_test(saved)
