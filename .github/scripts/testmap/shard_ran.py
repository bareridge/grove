"""A pytest plugin: write the node id of every test that got as far as setup to $SHARD_RAN, for shard_tests.py verify.

Loaded with -p shard_ran and PYTHONPATH naming this folder. Only the xdist controller (or a plain run) writes.
"""
import os

_ids: dict[str, None] = {}


def pytest_runtest_logreport(report):
    if report.when == "setup":
        _ids[report.nodeid] = None


def pytest_sessionfinish(session):
    out = os.environ.get("SHARD_RAN")
    if out and not hasattr(session.config, "workerinput"):
        with open(out, "w", encoding="utf-8") as f:
            f.write("".join(f"{i}\n" for i in _ids))
