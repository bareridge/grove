"""pytest plugin: the test running now, for the recorder (recorder.py).

A test is recorded by its node id, unless it could need more than its own trace: when it uses a fixture of
the repo that is shared (scope class, module, package or session), what the fixture ran was run for the first
test only, so the test stands for its whole file.

    TESTMAP_DIR=/tmp/map TESTMAP_ROOT=$PWD PYTHONPATH=.github/scripts/testmap pytest -p pytest_testmap

xdist workers start with that environment, so each records for itself. Without TESTMAP_DIR it does nothing.
"""
import os

import pytest

import recorder

ACTIVE = bool(os.environ.get("TESTMAP_DIR"))


def pytest_configure(config):
    if ACTIVE and not recorder.SUPPORTED:
        raise pytest.UsageError("the execution map needs Python 3.12+ (sys.monitoring)")
    if ACTIVE and not recorder._fd >= 0:  # sitecustomize starts it in every process that has this folder on PYTHONPATH
        recorder.start()


def shared_state(item) -> bool:
    info = getattr(item, "_fixtureinfo", None)
    for defs in (getattr(info, "name2fixturedefs", None) or {}).values():
        for d in defs:
            if d.scope != "function" and not getattr(d.func, "__module__", "").startswith(("_pytest", "xdist", "pytest_")):
                return True
    return False


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if not ACTIVE:
        yield
        return
    recorder.set_test(item.path.relative_to(item.config.rootpath).as_posix() if shared_state(item) else item.nodeid)
    try:
        yield
    finally:
        recorder.set_test(None)
