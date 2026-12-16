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


# --- only after a close that worked, and with the ids from before it ---------------

def spaces(*ids):
    return [{"workspace_id": i} for i in ids]


@pytest.fixture
def closing(grove_mod, monkeypatch, tmp_path):
    """herdr's close faked: ids in `fails` raise HerdrError. Returns (closed ids, stopped ids)."""
    closed, stopped, fails = [], [], set()

    def fake_herdr(*args, **kw):
        if args[:2] == ("workspace", "close"):
            if args[2] in fails:
                raise grove_mod.HerdrError("timeout", "timed out")
            closed.append(args[2])

    monkeypatch.setattr(grove_mod, "herdr", fake_herdr)
    monkeypatch.setattr(grove_mod, "holders", lambda path: [])
    monkeypatch.setattr(grove_mod, "stop_agent_leftovers", lambda path, ids, *a, **k: stopped.append(sorted(ids)))
    return closed, stopped, fails


def test_herdr_close_returns_the_workspaces_it_closed(grove_mod, closing, tmp_path):
    closed, _, fails = closing
    assert grove_mod.herdr_close("demo", tmp_path / "quick-X", spaces("w_1", "w_2"), [], "0/1") == ["w_1", "w_2"]
    fails.add("w_2")
    assert grove_mod.herdr_close("demo", tmp_path / "quick-X", spaces("w_1", "w_2"), [], "0/1") == ["w_1"]
    fails.update({"w_1"})
    assert grove_mod.herdr_close("demo", tmp_path / "quick-X", spaces("w_1"), [], "0/1") == []


def test_a_failed_close_stops_nothing(grove_mod, closing, tmp_path):
    _, stopped, fails = closing
    fails.add("w_1")
    grove_mod.close_workspaces("demo", tmp_path / "quick-X", spaces("w_1"), [], "0/1")
    assert stopped == []


def test_a_good_close_stops_for_the_closed_ids_only(grove_mod, closing, tmp_path):
    _, stopped, fails = closing
    fails.add("w_2")
    grove_mod.close_workspaces("demo", tmp_path / "quick-X", spaces("w_1", "w_2"), [], "0/1")
    assert stopped == [["w_1"]]


def test_a_workspace_the_user_closed_first_still_counts(grove_mod, closing, tmp_path):
    """The reaper's saved id (from when removal was scheduled) is no longer in its fresh scan:
    the workspace is gone, so what it left behind is stopped."""
    _, stopped, _ = closing
    grove_mod.close_workspaces("demo", tmp_path / "quick-X", [], [], "herdr:", saved_ids=["w_1"])
    assert stopped == [["w_1"]]


def test_a_saved_workspace_still_open_and_not_closed_counts_for_nothing(grove_mod, closing, tmp_path):
    _, stopped, fails = closing
    fails.add("w_1")
    grove_mod.close_workspaces("demo", tmp_path / "quick-X", spaces("w_1"), [], "herdr:", saved_ids=["w_1"])
    assert stopped == []


def test_the_plan_saves_the_workspace_ids_before_anything_is_closed(grove_mod, monkeypatch, tmp_path):
    monkeypatch.setattr(grove_mod, "pending_job", lambda *a: None)
    monkeypatch.setattr(grove_mod, "herdr_check", lambda *a: [])
    monkeypatch.setattr(grove_mod, "herdr_label", lambda *a: "lbl")
    monkeypatch.setattr(grove_mod, "_inside", lambda *a: False)
    plan = grove_mod.on_close_plan("demo", tmp_path / "quick-X", [], (spaces("w_1"), [{"pane_id": "p"}]), False)
    assert plan["herdr"]["workspace_ids"] == ["w_1"]
