"""pytest plugin: the test file each test belongs to, for the recorder (recorder.py).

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


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if not ACTIVE:
        yield
        return
    recorder.set_test(item.path.relative_to(item.config.rootpath).as_posix())
    try:
        yield
    finally:
        recorder.set_test(None)
