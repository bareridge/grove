"""A process with its working directory in a worktree holds it: grove holders
lists it, remove refuses, and --close-holders stops it only when it is on the
allowlist. Stand-ins: this Python (not on the allowlist), and cmd on Windows or
sh elsewhere (on it), each waiting on a stdin that never sends anything."""
import os
import re
import subprocess
import sys
import threading
import time

import psutil
import pytest

ALLOWLISTED = ["cmd", "/q", "/k"] if os.name == "nt" else ["sh", "-c", "read line"]


@pytest.fixture
def held(sb, repo):
    """A quick worktree, and a way to start processes inside it; each is killed after the test."""
    sb.grove("new-quick", "demo", "Held")
    wt = sb.dev / "demo" / "quick-Held"
    procs = []

    def start(cmd: list[str]) -> subprocess.Popen:
        p = subprocess.Popen(cmd, cwd=wt, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Reap it as soon as it exits, so a stopped one is not left as a
        # zombie that still looks alive.
        threading.Thread(target=p.wait, daemon=True).start()
        procs.append(p)
        wait_until_in(wt, p.pid)
        return p

    yield wt, start
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.wait()


def wait_until_in(wt, pid: int) -> None:
    """Until the new process's working directory reads as the worktree."""
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            if os.path.samefile(psutil.Process(pid).cwd(), wt):
                return
        except (psutil.Error, OSError):
            pass
        time.sleep(0.05)
    raise AssertionError(f"pid {pid} never had its working directory in {wt}")


def test_holders_lists_a_process_in_the_worktree(sb, held):
    wt, start = held
    assert "Nothing holds" in sb.grove("holders", str(wt)).out
    p = start([sys.executable, "-c", "import sys; sys.stdin.read()"])
    out = sb.grove("holders", str(wt)).out
    assert str(p.pid) in out and "python" in out.lower()


def test_remove_refuses_while_held(sb, held):
    wt, start = held
    p = start([sys.executable, "-c", "import sys; sys.stdin.read()"])
    r = sb.grove("remove-quick", "demo", "Held", ok=False)
    assert str(p.pid) in r.out and "--close-holders" in r.err
    assert wt.is_dir() and p.poll() is None


def test_close_holders_refuses_a_process_off_the_allowlist(sb, held):
    wt, start = held
    p = start([sys.executable, "-c", "import sys; sys.stdin.read()"])
    r = sb.grove("remove-quick", "demo", "Held", "--close-holders", ok=False)
    assert "not on the allowlist" in r.err
    assert wt.is_dir() and p.poll() is None  # nothing was stopped


def test_close_holders_stops_an_allowlisted_process(sb, held, repo):
    wt, start = held
    p = start(ALLOWLISTED)
    r = sb.grove("remove-quick", "demo", "Held", "--close-holders")
    # "stopped sh (<pid>)", or bash where /bin/sh is bash (macOS).
    assert re.search(rf"stopped (cmd|sh|bash|dash) \({p.pid}\)", r.out), r
    assert p.wait(10) is not None
    assert not wt.exists()
    assert "quick-Held" not in sb.branches(repo)
