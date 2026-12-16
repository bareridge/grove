"""grove remove stops what a closed herdr workspace's agent left behind: a
process whose environment names exactly that workspace (HERDR_WORKSPACE_ID).
Anything else stays the holder check's. /proc is faked with a temp folder and
the processes are stand-ins: no test stops a real process."""
import sys

import psutil
import pytest

from test_board import grove_mod  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")


class FakeProc:
    def __init__(self, ignores_term=False):
        self.calls, self.ignores_term, self.alive = [], ignores_term, True

    def terminate(self):
        self.calls.append("terminate")
        self.alive = self.alive and self.ignores_term

    def kill(self):
        self.calls.append("kill")
        self.alive = False


def holder(pid, proc=None, yours=False, name="python"):
    return {"pid": pid, "name": name, "yours": yours, "proc": proc or FakeProc()}


def environ(root, pid, text):
    d = root / str(pid)
    d.mkdir()
    if text is not None:
        (d / "environ").write_bytes(text.encode())


@pytest.fixture
def proc_root(tmp_path):
    environ(tmp_path, 10, "PATH=/bin\0HERDR_ENV=1\0HERDR_WORKSPACE_ID=w_1\0HERDR_PANE_ID=w_1:p1\0CLAUDECODE=1\0")
    environ(tmp_path, 11, "HERDR_WORKSPACE_ID=w_2\0")           # another workspace's
    environ(tmp_path, 12, "HERDR_WORKSPACE_ID=w_10\0")          # not a prefix match
    environ(tmp_path, 13, "PATH=/bin\0HOME=/home/x\0")          # no marker
    environ(tmp_path, 14, None)                                 # environ unreadable (missing)
    (tmp_path / "15").mkdir()
    (tmp_path / "15" / "environ").mkdir()                       # unreadable (a directory)
    return str(tmp_path)


def test_matching_orphan_is_a_leftover(grove_mod, proc_root):
    rows = [holder(10)]
    assert grove_mod.agent_leftovers(rows, ["w_1"], proc_root) == rows


@pytest.mark.parametrize("pid", [11, 12, 13, 14, 15])
def test_other_processes_are_refused_as_today(grove_mod, proc_root, pid):
    assert grove_mod.agent_leftovers([holder(pid)], ["w_1"], proc_root) == []


def test_this_commands_own_shell_is_never_one(grove_mod, proc_root):
    assert grove_mod.agent_leftovers([holder(10, yours=True)], ["w_1"], proc_root) == []


def test_no_closed_workspace_means_no_leftovers(grove_mod, proc_root):
    assert grove_mod.agent_leftovers([holder(10)], [], proc_root) == []
    assert grove_mod.agent_leftovers([holder(10)], [""], proc_root) == []


def test_stops_with_term_then_kill_and_says_so(grove_mod, proc_root, monkeypatch, capsys):
    polite, stubborn, other = FakeProc(), FakeProc(ignores_term=True), FakeProc()
    monkeypatch.setattr(grove_mod, "holders", lambda path: [holder(10, polite), holder(10, stubborn), holder(11, other)])
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout=None: ([p for p in procs if not p.alive], [p for p in procs if p.alive]))
    grove_mod.stop_agent_leftovers("/wt", ["w_1"], proc_root, wait=0)
    assert polite.calls == ["terminate"]
    assert stubborn.calls == ["terminate", "kill"]
    assert other.calls == []
    assert "left behind by the agent in the closed herdr workspace" in capsys.readouterr().out


def test_unreadable_environ_is_left_alone(grove_mod, proc_root, monkeypatch):
    p = FakeProc()
    monkeypatch.setattr(grove_mod, "holders", lambda path: [holder(14, p), holder(15, p)])
    grove_mod.stop_agent_leftovers("/wt", ["w_1"], proc_root)
    assert p.calls == []


def test_other_platforms_are_unchanged(grove_mod, proc_root, monkeypatch):
    monkeypatch.setattr(grove_mod.sys, "platform", "win32")
    assert grove_mod.agent_leftovers([holder(10)], ["w_1"], proc_root) == []
