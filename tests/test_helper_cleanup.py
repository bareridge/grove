"""grove helper (grove_helpers): a merged helper is removed by itself and only
when nothing is lost, leader removal takes merged helpers along, and helpers come
back after a restart of herdr. herdr is test_helpers' fake."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

import grove_helpers as gh
from test_helpers import LEADER, Fleet, grove_mod  # noqa: F401 - grove_mod is a fixture

SESSION = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def fleet(sb):
    sb.env["GROVE_HELPER_SETTLE"] = "0"
    return Fleet(sb)


def tick(fleet):
    fleet.sb.grove("queue", "run", cwd=fleet.lead)


def worked(fleet, name: str = "one"):
    """A helper that committed something and finished its turn."""
    fleet.start(name)
    fleet.sb.commit(fleet.tree(name), {f"{name}.txt": "1\n"})
    fleet.set_status(name, "idle")
    return fleet.tree(name)


def merge_by_hand(fleet, name: str = "one"):
    fleet.sb.git("merge", "-q", "--no-edit", fleet.tree(name).name, cwd=fleet.lead)


def messages(fleet) -> list[dict]:
    return json.loads((fleet.sb.home / ".grove" / "helper-messages.json").read_text(encoding="utf-8"))["messages"]


def messages_or_none(fleet) -> list[dict]:
    return messages(fleet) if (fleet.sb.home / ".grove" / "helper-messages.json").exists() else []


def kept_notes(fleet) -> list[str]:
    return [m["text"] for m in messages_or_none(fleet) if m["text"].startswith("is kept")]


def branches(fleet) -> str:
    return fleet.sb.git("branch", "--list", cwd=fleet.base)


def records(fleet) -> list[dict]:
    return json.loads((fleet.sb.home / ".grove" / "helpers.json").read_text(encoding="utf-8"))["helpers"]


def heads(fleet) -> list[str]:
    return fleet.sb.git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=fleet.base).split()


def wait_until(cond):
    deadline = time.time() + 60
    while not cond() and time.time() < deadline:
        time.sleep(0.2)
    assert cond()


def assert_gone(fleet, name: str = "one"):
    assert not fleet.tree(name).exists() and fleet.tree(name).name not in branches(fleet)
    assert all(t["label"] != fleet.tree(name).name for t in fleet.herdr()["tabs"])
    assert name not in [r["name"] for r in records(fleet)]


# --- cleanup ------------------------------------------------------------------

def test_a_merge_removes_the_helper_and_frees_its_slot(fleet):
    fleet.config(maxHelpers=1)
    worked(fleet)
    assert "waits" in fleet.start("two").text
    assert "removed" in fleet.helper("merge", "one").text
    assert_gone(fleet)
    assert (fleet.lead / "one.txt").exists()
    assert "branch.helper-" not in fleet.sb.git("config", "--list", cwd=fleet.base)
    tick(fleet)
    assert fleet.tree("two").is_dir()


def test_a_merge_by_hand_is_seen_by_the_runner(fleet):
    worked(fleet)
    merge_by_hand(fleet)
    tick(fleet)
    assert_gone(fleet)


def test_the_setting_turns_it_off(fleet):
    fleet.config(helperCleanup=False)
    one = worked(fleet)
    assert "helper stop" in fleet.helper("merge", "one").text
    tick(fleet)
    assert one.is_dir() and not kept_notes(fleet)


def test_a_helper_with_no_work_of_its_own_stays(fleet):
    fleet.start("one")
    fleet.set_status("one", "idle")
    fleet.sb.commit(fleet.lead, {"b.txt": "2\n"})
    fleet.sb.git("merge", "-q", "--ff-only", LEADER, cwd=fleet.tree("one"))  # it only followed its leader
    tick(fleet)
    fleet.helper("merge", "one")
    assert fleet.tree("one").is_dir() and not kept_notes(fleet)


def test_unmerged_work_stays(fleet):
    one = worked(fleet)
    tick(fleet)
    assert one.is_dir() and not kept_notes(fleet)


@pytest.mark.parametrize("spoil, why", [
    ("uncommitted", "uncommitted or untracked"),
    ("untracked", "uncommitted or untracked"),
    ("newer", "1 commit(s) of it are not in"),
    ("other branch", "not on its branch"),
    ("leader detached", "could not read the leader's branch"),
    ("second pane", "other panes"),
])
def test_anything_unsaved_keeps_it_and_the_leader_is_told_once(fleet, spoil, why):
    sb, one = fleet.sb, worked(fleet)
    merge_by_hand(fleet)
    if spoil == "uncommitted":
        (one / "one.txt").write_text("changed\n", encoding="utf-8")
    elif spoil == "untracked":
        (one / "new.txt").write_text("x\n", encoding="utf-8")
        sb.git("config", "status.showUntrackedFiles", "no", cwd=fleet.base)
    elif spoil == "newer":
        records_path = sb.home / ".grove" / "helpers.json"
        data = json.loads(records_path.read_text(encoding="utf-8"))
        data["helpers"][0]["merged"] = True
        records_path.write_text(json.dumps(data), encoding="utf-8")
        sb.commit(one, {"late.txt": "late\n"})
    elif spoil == "other branch":
        sb.git("checkout", "-q", "-b", "elsewhere", cwd=one)
    elif spoil == "leader detached":
        sb.git("checkout", "-q", "--detach", cwd=fleet.lead)
        data = json.loads((sb.home / ".grove" / "helpers.json").read_text(encoding="utf-8"))
        data["helpers"][0]["merged"] = True
        (sb.home / ".grove" / "helpers.json").write_text(json.dumps(data), encoding="utf-8")
    else:
        state = fleet.herdr()
        tab = next(p for p in state["panes"] if p["pane_id"] != "w1:p1")
        state["panes"].append({**tab, "pane_id": "w1:p9", "agent": None, "terminal_id": "term-9"})
        fleet.save(state)
    tick(fleet)
    tick(fleet)
    assert one.is_dir() and one.name in branches(fleet) and records(fleet)
    notes = kept_notes(fleet)
    assert len(notes) == 1 and why in notes[0], notes


@pytest.mark.parametrize("busy", ["working", "blocked", "unknown", "asked", "told"])
def test_a_helper_that_is_not_done_stays(fleet, busy):
    worked(fleet)
    if busy == "asked":
        fleet.sb.env["GROVE_HELPER"] = fleet.tree("one").name
        fleet.helper("ask", "which way?")
        del fleet.sb.env["GROVE_HELPER"]
    elif busy == "told":
        state = fleet.herdr()
        state["screens"] = {p["pane_id"]: "a menu" for p in state["panes"]}  # the message waits
        fleet.save(state)
        fleet.helper("tell", "one", "one more thing")
    else:
        fleet.set_status("one", busy)
    merge_by_hand(fleet)
    tick(fleet)
    assert fleet.tree("one").is_dir()


def test_herdr_away_keeps_everything(fleet):
    worked(fleet)
    merge_by_hand(fleet)
    state = fleet.herdr()
    fleet.save({**state, "down": True})
    fleet.sb.env["GROVE_QUEUE_NO_RUNNER"] = "1"
    fleet.sb.grove("helper", "list", cwd=fleet.lead)
    assert fleet.tree("one").is_dir()


def test_a_process_left_in_the_worktree_keeps_it(fleet):
    one = worked(fleet)
    held = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=one)
    try:
        r = fleet.helper("merge", "one")
        assert "processes still work in it" in r.text and one.is_dir()
    finally:
        held.kill()
        held.wait()
    fleet.helper("merge", "one")  # the next look at it
    assert_gone(fleet)


@pytest.mark.parametrize("when", ["as its tab closes", "as its worktree goes"])
def test_a_commit_made_after_the_check_is_never_lost(fleet, grove_mod, monkeypatch, when):
    one = worked(fleet)
    merge_by_hand(fleet)
    g = grove_mod
    monkeypatch.setattr(gh.msg(g), "UNSEEN", 0)  # this process read the settle time before the sandbox set it

    def commit():
        fleet.sb.commit(one, {"late.txt": "late\n"})

    if when == "as its tab closes":
        real = g.herdr

        def herdr(*args, **kw):
            if args[:2] == ("pane", "close"):
                commit()
            return real(*args, **kw)

        monkeypatch.setattr(g, "herdr", herdr)
    else:
        real = g.remove_worktree

        def remove_worktree(*args):
            commit()
            real(*args)

        monkeypatch.setattr(g, "remove_worktree", remove_worktree)
    data = gh.read(g)
    why = gh.tidy_one(g, data, gh.msg(g).read(g), data["helpers"][0], g.herdr_state()[1])
    assert why and one.name in branches(fleet) and data["helpers"]
    assert "late.txt" in fleet.sb.git("ls-tree", "--name-only", one.name, cwd=fleet.base)


def scratch_merge(fleet):
    fleet.sb.git("checkout", "-q", "-b", "scratch", cwd=fleet.lead)
    merge_by_hand(fleet)


@pytest.mark.parametrize("how", ["by hand", "grove helper merge"])
def test_a_trial_merge_on_a_scratch_branch_removes_nothing(fleet, how):
    one = worked(fleet)
    if how == "by hand":
        scratch_merge(fleet)
        tick(fleet)
    else:
        fleet.sb.git("checkout", "-q", "-b", "scratch", cwd=fleet.lead)
        assert "kept: its work is not in" in fleet.helper("merge", "one").text
    assert one.is_dir() and one.name in branches(fleet)
    fleet.sb.git("checkout", "-q", LEADER, cwd=fleet.lead)
    fleet.sb.git("branch", "-q", "-D", "scratch", cwd=fleet.lead)
    tick(fleet)
    assert one.is_dir() and not kept_notes(fleet)
    fleet.helper("stop", "one")
    assert "not in" in fleet.helper("remove", "one", ok=False).text


def test_nothing_merged_means_no_kept_message(fleet):
    one = worked(fleet)
    fleet.sb.git("checkout", "-q", "--detach", cwd=fleet.lead)
    tick(fleet)
    assert one.is_dir() and not kept_notes(fleet)


# --- removing the leader --------------------------------------------------------

def publish_leader(fleet):
    fleet.sb.git("push", "-q", "origin", f"{LEADER}:main", cwd=fleet.lead)


def remove_leader(fleet, *args: str, ok: bool = True):
    del fleet.sb.env["HERDR_PANE_ID"]
    state = fleet.herdr()
    for p in state["panes"]:
        if p["pane_id"] == "w1:p1":
            p["agent_status"] = "idle"
    fleet.save(state)
    return fleet.sb.grove("remove", "demo", LEADER, *args, ok=ok, cwd=fleet.base)


def test_removing_a_leader_takes_its_merged_helpers(fleet):
    worked(fleet)
    fleet.start("two")
    fleet.set_status("two", "idle")
    fleet.helper("limit", "0")
    merge_by_hand(fleet)
    publish_leader(fleet)
    r = remove_leader(fleet)
    assert not fleet.tree("one").exists() and not fleet.tree("two").exists() and not fleet.lead.exists(), r.text
    assert records(fleet) == [] and "helper-" not in branches(fleet)


@pytest.mark.parametrize("spoil", ["unmerged", "untracked", "working"])
def test_removing_a_leader_refuses_over_a_helpers_work(fleet, spoil):
    worked(fleet, "done")
    merge_by_hand(fleet, "done")
    one = worked(fleet)
    publish_leader(fleet)
    if spoil != "unmerged":
        merge_by_hand(fleet)
        publish_leader(fleet)
    if spoil == "untracked":
        (one / "new.txt").write_text("x\n", encoding="utf-8")
    if spoil == "working":
        fleet.set_status("one", "working")
    r = remove_leader(fleet, ok=False)
    assert "one (" in r.text and fleet.lead.is_dir() and one.is_dir() and fleet.tree("done").is_dir(), r.text


def test_a_refused_removal_of_the_leader_takes_no_helper(fleet, procs):
    worked(fleet)
    merge_by_hand(fleet)
    publish_leader(fleet)
    held = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=fleet.lead)
    procs.append(held)
    r = remove_leader(fleet, ok=False)
    assert "Close those tabs" in r.text, r.text
    assert fleet.lead.is_dir() and fleet.tree("one").is_dir() and fleet.tree("one").name in branches(fleet)


def test_force_removes_the_leader_and_keeps_that_helper(fleet):
    one = worked(fleet)
    publish_leader(fleet)
    r = remove_leader(fleet, "--force")
    assert not fleet.lead.exists() and one.is_dir() and one.name in branches(fleet), r.text


def ignored_file(fleet, name: str):
    """A file git ignores in the helper's worktree: it goes if the worktree does."""
    with open(fleet.base / ".git" / "info" / "exclude", "a", encoding="utf-8") as f:
        f.write("local.secret\n")
    path = fleet.tree(name) / "local.secret"
    path.write_text("keep me\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("where", ["from outside", "from the leader's tab"])
def test_force_closing_the_workspace_takes_no_helper_that_was_working(fleet, where):
    """Its tab closes with the leader's workspace: it looks stopped afterwards,
    but it was working when the removal was checked."""
    fleet.start("busy")  # working, clean, nothing of its own: it would look safe once stopped
    kept = ignored_file(fleet, "busy")
    worked(fleet, "done")
    merge_by_hand(fleet, "done")
    publish_leader(fleet)
    fleet.sb.env.update(HERDR_ENV="1", GROVE_REAP_SETTLE="0")
    args = ("--force", "--close-holders")
    if where == "from outside":
        r = remove_leader(fleet, *args)
    else:
        state = fleet.herdr()
        state["panes"][0]["agent_status"] = "idle"
        fleet.save(state)
        fleet.sb.env["HERDR_WORKSPACE_ID"] = "w1"
        r = fleet.sb.grove("remove", "demo", LEADER, *args, cwd=fleet.lead)
        assert "once this tab closes" in r.text, r.text
        wait_until(lambda: not fleet.lead.exists() and LEADER not in heads(fleet))
    assert fleet.calls("workspace", "close") and not fleet.lead.exists(), r.text
    assert kept.read_text(encoding="utf-8") == "keep me\n" and fleet.tree("busy").name in heads(fleet), r.text
    assert not fleet.tree("done").exists(), r.text


def test_a_removal_job_from_an_older_grove_keeps_every_helper(fleet, grove_mod):
    worked(fleet)
    merge_by_hand(fleet)
    publish_leader(fleet)
    grove_mod.reap({"repo": "demo", "base": str(fleet.base), "path": str(fleet.lead), "branch": LEADER, "herdr": None,
                    "head": fleet.head(), "force": True, "again": "grove remove"})
    assert not fleet.lead.exists() and fleet.tree("one").is_dir() and fleet.tree("one").name in heads(fleet)


def test_removing_from_the_leaders_own_tab_takes_its_merged_helpers_later(fleet):
    worked(fleet)
    merge_by_hand(fleet)
    publish_leader(fleet)
    state = fleet.herdr()
    state["panes"][0]["agent_status"] = "idle"
    fleet.save(state)
    fleet.sb.env.update(HERDR_ENV="1", HERDR_WORKSPACE_ID="w1", GROVE_REAP_SETTLE="0")
    r = fleet.sb.grove("remove", "demo", LEADER, cwd=fleet.lead)
    assert "once this tab closes" in r.text, r.text
    wait_until(lambda: not fleet.lead.exists() and LEADER not in heads(fleet))
    assert not fleet.lead.exists() and not fleet.tree("one").exists() and "helper-" not in branches(fleet)


# --- restarts -------------------------------------------------------------------

@pytest.fixture
def procs():
    out = []
    yield out
    for p in out:
        p.kill()
        p.wait()


def restart(fleet, procs, *, marked: bool = False, session: str | None = SESSION):
    """herdr came back: every pane has a new terminal and a bare agent, idle."""
    env = {k: v for k, v in fleet.sb.env.items() if k != "GROVE_HELPER"}
    state = fleet.herdr()
    state["pids"] = {}
    for p in state["panes"]:
        if p["pane_id"] == "w1:p1":
            p["terminal_id"] = "new-leader"
            continue
        tab = next(t["label"] for t in state["tabs"] if t["tab_id"] == p["tab_id"])
        p.update(terminal_id="new-" + p["pane_id"], agent_status="idle")
        if session:
            p["agent_session"] = {"kind": "id", "value": session}
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                env={**env, "GROVE_HELPER": tab} if marked else env)
        procs.append(proc)
        state["pids"][p["pane_id"]] = proc.pid
    fleet.save(state)
    (fleet.sb.bin / "herdr-calls.log").unlink()


def transcript(fleet):
    path = fleet.sb.home / ".claude" / "projects" / "x" / f"{SESSION}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n", encoding="utf-8")


def leader_mode(fleet, mode: str):
    gitdir = fleet.sb.git("rev-parse", "--absolute-git-dir", cwd=fleet.lead)
    with open(f"{gitdir}/grove-mode", "w", encoding="utf-8") as f:
        f.write(mode + "\n")


def test_a_restart_brings_helpers_back_in_their_tabs(fleet, procs):
    leader_mode(fleet, "auto")
    fleet.config(maxHelpers=2)
    fleet.start("one")
    fleet.start("two")
    fleet.set_status("two", "idle")
    assert "waits" in fleet.start("three").text
    state = fleet.herdr()
    state["screens"] = {p["pane_id"]: "a menu" for p in state["panes"]}
    fleet.save(state)
    fleet.helper("tell", "two", "after the restart")
    state = fleet.herdr()
    del state["screens"]
    fleet.save(state)
    transcript(fleet)
    restart(fleet, procs)
    leader_mode(fleet, "edits")  # turned down meanwhile
    tick(fleet)

    starts = fleet.calls("agent", "start")
    assert len(starts) == 2
    for s in starts:
        assert s[s.index("--resume") + 1] == SESSION and s[s.index("--permission-mode") + 1] == "acceptEdits"
        assert "helper" not in " ".join(s[s.index("--"):])  # no new task: its own conversation
    tabs = fleet.calls("tab", "create")
    assert sorted(t[t.index("--label") + 1] for t in tabs) == [fleet.tree("one").name, fleet.tree("two").name]
    assert all(f"GROVE_HELPER={fleet.tree('one').name[:-3]}" in " ".join(t) for t in tabs)
    assert len(fleet.calls("pane", "close")) == 2
    assert [fleet.listed()[n]["state"] for n in ("one", "two", "three")] == ["working", "working", "queued"]

    for name in ("one", "two"):
        fleet.set_status(name, "idle")
    tick(fleet)
    tick(fleet)
    sent = [c for c in fleet.calls("pane", "send-text") if "Your leader says" in c[-1]]  # the Windows fake records a first line only
    assert len(sent) == 1 and len(fleet.calls("agent", "start")) == 2


def test_an_agent_grove_started_is_left_alone(fleet, procs):
    fleet.start("one")
    transcript(fleet)
    restart(fleet, procs, marked=True)  # herdr handed its panes over: the processes are the same
    tick(fleet)
    assert not fleet.calls("tab", "create") and not fleet.calls("pane", "close")


def test_one_that_cannot_be_resumed_is_reported_not_started(fleet, procs):
    fleet.start("one")
    restart(fleet, procs, session=None)
    tick(fleet)
    assert not fleet.calls("agent", "start") and fleet.calls("pane", "close")
    assert fleet.listed()["one"]["state"] == "stopped"
    assert any("could not be resumed" in m["text"] for m in messages(fleet))


def broken(fleet, *keys: str):
    fleet.save({**fleet.herdr(), "fail": list(keys)})


def assert_resumed(fleet):
    assert fleet.listed()["one"]["state"] == "working" and "retry" not in records(fleet)[0]
    start = fleet.calls("agent", "start")[-1]
    assert start[start.index("--resume") + 1] == SESSION and "--permission-mode" in start


@pytest.mark.parametrize("fails", ["tab create", "agent start"])
def test_a_passing_herdr_error_while_resuming_is_tried_again(fleet, procs, fails):
    leader_mode(fleet, "auto")
    fleet.start("one")
    transcript(fleet)
    restart(fleet, procs)
    broken(fleet, fails)
    tick(fleet)
    assert records(fleet)[0]["state"] == "running"
    assert not any("could not be resumed" in m["text"] for m in messages_or_none(fleet))
    broken(fleet)
    tick(fleet)
    assert_resumed(fleet)


def test_a_renamed_leader_workspace_does_not_end_a_helper(fleet, procs):
    leader_mode(fleet, "auto")
    fleet.start("one")
    transcript(fleet)
    restart(fleet, procs)
    state = fleet.herdr()
    state["workspaces"][0]["label"] = "my own name"
    fleet.save(state)
    tick(fleet)
    assert_resumed(fleet)


def test_a_pane_that_will_not_close_gets_no_second_agent(fleet, procs):
    leader_mode(fleet, "auto")
    fleet.start("one")
    transcript(fleet)
    restart(fleet, procs)
    broken(fleet, "pane close")
    tick(fleet)
    assert not fleet.calls("agent", "start") and records(fleet)[0]["state"] == "running"
    broken(fleet)
    tick(fleet)
    assert len(fleet.calls("agent", "start")) == 1
    assert_resumed(fleet)


def test_a_resume_is_given_up_in_the_end_but_never_leaves_a_bare_pane(fleet, procs):
    fleet.start("one")
    transcript(fleet)
    restart(fleet, procs)
    broken(fleet, "tab create", "pane close")
    tick(fleet)
    path = fleet.sb.home / ".grove" / "helpers.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["helpers"][0]["retry"]["since"] = 0
    path.write_text(json.dumps(data), encoding="utf-8")
    tick(fleet)
    assert records(fleet)[0]["state"] == "running"  # its bare pane is still open
    assert any("could not be closed" in m["text"] for m in messages(fleet))
    broken(fleet, "tab create")
    tick(fleet)
    assert records(fleet)[0]["state"] == "stopped" and len(fleet.herdr()["panes"]) == 1
    assert any("It was not started again" in m["text"] for m in messages(fleet))


# --- a leader switched to another agent -----------------------------------------

def test_helpers_are_never_taken_for_the_leader(fleet, grove_mod):
    fleet.start("one")
    g = grove_mod
    spaces, panes, _ = g.herdr_state()
    assert g.failover_out_panes(spaces, panes, "demo", fleet.lead, "claude") == ["w1:p1"]
    assert [p["pane_id"] for p in g._failover_panes({"kind": "worktree", "repo": "demo", "path": str(fleet.lead)})] == ["w1:p1"]
    note = gh.lead_note(g, "demo", LEADER)
    assert "one" in note and "-helpers.md" in note
    assert gh.lead_note(g, "demo", "PROJ-2-None") == ""


def test_switching_a_leader_whose_tab_is_gone_leaves_the_helpers_alone(fleet):
    fleet.start("one")
    state = fleet.herdr()
    state["panes"] = [p for p in state["panes"] if p["pane_id"] != "w1:p1"]
    fleet.save(state)
    del fleet.sb.env["HERDR_PANE_ID"]
    fleet.sb.grove("switch", f"demo/{LEADER}", "--to", "claude", cwd=fleet.base)
    assert not fleet.calls("pane", "split") and not fleet.calls("pane", "close")
    start = fleet.calls("agent", "start")[-1]
    assert "leads helper agents (one)" in " ".join(start)
    assert fleet.listed()["one"]["state"] == "working"


# --- the runner ------------------------------------------------------------------

def test_a_helper_restarted_by_hand_is_watched_again(fleet):
    fleet.start("one")
    state = fleet.herdr()
    pane = next(p for p in state["panes"] if p["pane_id"] != "w1:p1")
    pane["agent"] = None
    fleet.save(state)
    tick(fleet)
    tick(fleet)
    assert records(fleet)[0]["gone"] and not records(fleet)[0].get("closed")
    pane["agent"], pane["agent_status"] = "claude", "working"
    fleet.save(state)
    tick(fleet)  # the runner still looks: its tab is there
    assert "gone" not in records(fleet)[0] and records(fleet)[0]["turn"]["worked"]


def test_the_runner_looks_less_often_when_there_is_little_to_see(fleet, grove_mod, monkeypatch):
    fleet.start("one")
    g, mm = grove_mod, gh.msg(grove_mod)
    monkeypatch.setattr(mm, "POLL", 10)  # whatever settle time this process read
    monkeypatch.setattr(mm, "SLOW", 60)
    assert mm.pause(g) == mm.POLL
    fleet.save({**fleet.herdr(), "down": True})
    mm.tick(g, gh)
    assert mm.pause(g) == mm.SLOW > mm.POLL


def test_a_restart_before_any_look_finds_the_session_in_the_helpers_folder(fleet, procs, grove_mod):
    fleet.start("one")
    folder = fleet.sb.home / ".claude" / "projects" / grove_mod.claude_project_folder(str(fleet.tree("one")))
    folder.mkdir(parents=True)
    (folder / f"{SESSION}.jsonl").write_text("{}\n", encoding="utf-8")
    restart(fleet, procs, session=None)
    tick(fleet)
    start = fleet.calls("agent", "start")[0]
    assert start[start.index("--resume") + 1] == SESSION


def test_a_resumed_helper_gets_the_safest_mode_while_the_leaders_is_unknown(fleet, procs):
    leader_mode(fleet, "auto")
    fleet.start("one")
    transcript(fleet)
    restart(fleet, procs)
    gitdir = fleet.sb.git("rev-parse", "--absolute-git-dir", cwd=fleet.lead)
    os.remove(f"{gitdir}/grove-mode")
    state = fleet.herdr()
    next(p for p in state["panes"] if p["pane_id"] == "w1:p1")["agent"] = None  # not back yet
    fleet.save(state)
    tick(fleet)
    start = fleet.calls("agent", "start")[0]
    assert start[start.index("--permission-mode") + 1] in ("default", "manual")  # Claude Code's names for ask, by its version


def test_a_half_made_record_does_not_block_removing_the_leader(fleet):
    path = fleet.sb.home / ".grove" / "helpers.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"next": 2, "helpers": [{"id": 1, "repo": "demo", "leader": LEADER, "name": "one",
                    "folder": f"helper-{LEADER}.one", "state": "starting", "at": 0}]}), encoding="utf-8")
    publish_leader(fleet)
    remove_leader(fleet)
    assert not fleet.lead.exists() and records(fleet) == []
