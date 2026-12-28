"""grove helper (grove_helpers): a task's agent starts helpers in tabs of its own
herdr workspace, within a limit, and merges their work. herdr is a fake that
keeps its workspaces, tabs and panes in a file; nothing real is started."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

import grove_helpers as gh

LEADER = "PROJ-1-Task"
LABEL = f"{LEADER} (demo)"

# A herdr that remembers: state.json beside it holds the snapshot, calls.log what it was asked.
FAKE_HERDR = r'''
import json, os, pathlib, sys, time
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "herdr-calls.log", "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
path = here / "herdr.json"
s = json.loads(path.read_text(encoding="utf-8"))
was = json.dumps(s)
def save():
    # Only when changed: grove asks for every pane's processes at once, and a
    # rewrite under another call's read would fail that one.
    if json.dumps(s) == was:
        return
    tmp = path.with_name(f"herdr.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(s), encoding="utf-8")
    for left in range(50, -1, -1):
        try:
            os.replace(tmp, path)  # whole or not at all, for a call reading it now
            return
        except PermissionError:  # Windows, while another call has it open
            if not left:
                raise
            time.sleep(0.02)
def answer(result):
    save()
    print(json.dumps({"result": result}))
def option(name):
    return args[args.index(name) + 1] if name in args else None
key = " ".join(args[:2])
if key in s.get("fail", []):
    print(json.dumps({"error": {"code": "broken", "message": key}}), file=sys.stderr)
    sys.exit(1)
elif key == "api snapshot" and s.get("down"):
    print(json.dumps({"error": {"code": "server_not_running", "message": "down"}}), file=sys.stderr)
    sys.exit(1)
elif key == "api snapshot":
    answer({"snapshot": s})
elif key == "workspace list":
    answer({"workspaces": s["workspaces"]})
elif key == "workspace close":
    for k in ("panes", "tabs", "workspaces"):
        s[k] = [x for x in s[k] if x["workspace_id"] != args[2]]
    answer({})
elif key == "tab create":
    n = s["n"] = s.get("n", 1) + 1
    wid, tid, pid = option("--workspace"), f"w1:t{n}", f"w1:p{n}"
    s["tabs"].append({"tab_id": tid, "workspace_id": wid, "label": option("--label")})
    term = f"term-{n}"
    s["panes"].append({"pane_id": pid, "tab_id": tid, "workspace_id": wid, "cwd": option("--cwd"),
                       "agent_status": "unknown", "terminal_id": term})
    answer({"root_pane": {"pane_id": pid, "terminal_id": term}, "tab": {"tab_id": tid}})
elif key == "pane process-info":
    answer({"process_info": {"shell_pid": s.get("pids", {}).get(args[3], 0), "foreground_processes": []}})
elif key == "pane close":
    s["panes"] = [p for p in s["panes"] if p["pane_id"] != args[2]]
    used = {p["tab_id"] for p in s["panes"]}
    s["tabs"] = [t for t in s["tabs"] if t["tab_id"] in used]
    answer({})
elif key == "agent list":
    answer({"agents": []})
elif key == "agent start":
    for p in s["panes"]:
        if p["pane_id"] == option("--pane"):
            p["agent"], p["agent_status"] = option("--kind"), "working"
    answer({})
elif key == "pane read":
    sys.stdout.reconfigure(encoding="utf-8")
    print(s.get("screens", {}).get(args[2], "\u276f\u00a0\x1b[2mTry something\x1b[0m"))
elif key == "pane send-keys" and s.get("lost_enter"):
    print("broken", file=sys.stderr)
    sys.exit(1)
elif key in ("pane send-text", "pane send-keys"):
    save()
elif key == "pane run":
    save()
else:
    print(json.dumps({"error": {"code": "unknown", "message": key}}), file=sys.stderr)
    sys.exit(1)
'''


class Fleet:
    """The sandbox with a leader's worktree open in the fake herdr."""

    def __init__(self, sb):
        self.sb = sb
        self.base = sb.add_repo("demo")
        self.lead = sb.dev / "demo" / LEADER
        sb.git("worktree", "add", "-q", str(self.lead), "-b", LEADER, cwd=self.base)
        sb.commit(self.lead, {"a.txt": "leader\n"}, "leader's work")
        self.config(helperLimits={"minFreeMemory": 0, "maxLoad": 0, "maxAgents": 100, "tasksMax": 0, "cpuPercent": 0})
        sb._stub("herdr", FAKE_HERDR)
        self.save({"workspaces": [{"workspace_id": "w1", "label": LABEL}], "tabs": [{"tab_id": "w1:t1", "workspace_id": "w1", "label": "1"}],
                   "panes": [{"pane_id": "w1:p1", "tab_id": "w1:t1", "workspace_id": "w1", "cwd": str(self.lead),
                              "agent": "claude", "agent_status": "working"}]})
        sb.env["HERDR_PANE_ID"] = "w1:p1"
        sb.env["GROVE_QUEUE_NO_RUNNER"] = "1"

    def config(self, **more) -> None:
        path = self.sb.tool / "config.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        path.write_text(json.dumps({**data, **more}), encoding="utf-8")

    def herdr(self) -> dict:
        return json.loads((self.sb.bin / "herdr.json").read_text(encoding="utf-8"))

    def save(self, state: dict) -> None:
        (self.sb.bin / "herdr.json").write_text(json.dumps(state), encoding="utf-8")

    def calls(self, *head: str) -> list[list[str]]:
        log = self.sb.bin / "herdr-calls.log"
        rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        return [r for r in rows if r[:len(head)] == list(head)]

    def set_status(self, name: str, status: str) -> None:
        s = self.herdr()
        tab = next(t["tab_id"] for t in s["tabs"] if t["label"] == f"helper-{LEADER}.{name}")
        for p in s["panes"]:
            if p["tab_id"] == tab:
                p["agent_status"] = status
        self.save(s)

    def helper(self, *args: str, ok: bool = True, cwd: Path | None = None):
        return self.sb.grove("helper", *args, ok=ok, cwd=cwd or self.lead)

    def start(self, name: str, ok: bool = True):
        return self.helper("start", name, "--task", f"do the {name} part\nand say so", ok=ok)

    def tree(self, name: str) -> Path:
        return self.sb.dev / "demo" / f"helper-{LEADER}.{name}"

    def listed(self) -> dict[str, dict]:
        return {h["name"]: h for h in json.loads(self.helper("list", "--json").out)["helpers"]}

    def head(self) -> str:
        return self.sb.git("rev-parse", "HEAD", cwd=self.lead)


@pytest.fixture
def fleet(sb):
    return Fleet(sb)


@pytest.fixture
def grove_mod(sb, monkeypatch):
    """The sandbox's grove.py as a module, with the sandbox's environment."""
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_helpers_{id(sb)}", sb.tool / "grove.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_two_helpers_start_and_both_merge(fleet):
    sb = fleet.sb
    for name in ("one", "two"):
        fleet.start(name)
    tabs = fleet.calls("tab", "create")
    assert [t[t.index("--label") + 1] for t in tabs] == [f"helper-{LEADER}.one", f"helper-{LEADER}.two"]
    assert all(t[t.index("--workspace") + 1] == "w1" and f"GROVE_HELPER=helper-{LEADER}." in " ".join(t) for t in tabs)
    one, two = fleet.tree("one"), fleet.tree("two")
    assert (one / "a.txt").read_text(encoding="utf-8") == "leader\n"  # cut from the leader's branch, not main
    assert sb.git("config", f"branch.{one.name}.grove-base", cwd=fleet.base) == LEADER
    brief = (sb.home / ".grove" / "briefs" / f"demo-{one.name}.md").read_text(encoding="utf-8")
    assert "do the one part" in brief and LEADER in brief and "Do not start helpers" in brief

    sb.commit(one, {"one.txt": "1\n"})
    sb.commit(two, {"two.txt": "2\n"})
    for name in ("one", "two"):
        fleet.set_status(name, "idle")
        fleet.helper("merge", name)
    assert (fleet.lead / "one.txt").exists() and (fleet.lead / "two.txt").exists()
    assert fleet.listed()["one"]["ahead"] == 0


def test_the_leaders_mode_is_the_ceiling(fleet):
    gitdir = Path(fleet.sb.git("rev-parse", "--absolute-git-dir", cwd=fleet.lead))
    (gitdir / "grove-mode").write_text("edits\n", encoding="utf-8")
    r = fleet.helper("start", "x", "--task", "t", "--mode", "auto", ok=False)
    assert "allows more" in r.text and not fleet.calls("tab", "create")
    fleet.start("y")
    start = fleet.calls("agent", "start")[0]
    assert start[start.index("--permission-mode") + 1] == "acceptEdits"


def test_an_unknown_leader_mode_allows_no_looser_one(fleet):
    assert "not known" in fleet.helper("start", "x", "--task", "t", "--mode", "auto", ok=False).text
    fleet.start("y")
    assert "--permission-mode" not in fleet.calls("agent", "start")[0]


def test_merge_refusals_lose_nothing(fleet):
    sb = fleet.sb
    fleet.start("one")
    one = fleet.tree("one")
    sb.commit(one, {"a.txt": "helper\n"})
    before = fleet.head()

    assert "working" in fleet.helper("merge", "one", ok=False).text
    fleet.set_status("one", "blocked")
    assert "waiting at a prompt" in fleet.helper("merge", "one", ok=False).text

    fleet.set_status("one", "idle")
    (one / "new.txt").write_text("unsaved\n", encoding="utf-8")
    assert "uncommitted" in fleet.helper("merge", "one", ok=False).text
    assert (one / "new.txt").exists()
    (one / "new.txt").unlink()

    sb.commit(fleet.lead, {"a.txt": "leader, again\n"})
    before = fleet.head()
    r = fleet.helper("merge", "one", ok=False)
    assert "conflicts" in r.text and "a.txt" in r.text
    assert fleet.head() == before and sb.git("status", "--porcelain", cwd=fleet.lead) == ""
    assert (one / "a.txt").read_text(encoding="utf-8") == "helper\n"

    (fleet.lead / "a.txt").write_text("half done\n", encoding="utf-8")
    assert "uncommitted changes" in fleet.helper("merge", "one", ok=False).text
    assert (fleet.lead / "a.txt").read_text(encoding="utf-8") == "half done\n"


def test_over_the_limit_waits_and_then_starts(fleet):
    sb = fleet.sb
    fleet.helper("limit", "1")
    fleet.start("one")
    r = fleet.start("two")
    assert "queued" in r.text and not fleet.tree("two").exists()
    assert fleet.listed()["two"]["state"] == "queued"
    assert "No room" in sb.grove("queue", "run").text
    fleet.helper("stop", "one")
    assert "started" in sb.grove("queue", "run").text
    assert fleet.tree("two").is_dir() and fleet.listed()["two"]["state"] == "working"
    assert json.loads(sb.grove("queue", "list", "--json").out)["items"] == []


def test_a_waiting_helper_does_not_hold_up_the_queue(fleet):
    sb = fleet.sb
    fleet.helper("limit", "1")
    fleet.start("one")
    fleet.start("two")
    q = sb.home / ".grove" / "queue.json"
    data = json.loads(q.read_text(encoding="utf-8"))
    data["items"].append({"id": 99, "argv": ["new-quick", "demo", "Later"], "at": 0})
    q.write_text(json.dumps(data), encoding="utf-8")
    assert "#99 started" in sb.grove("queue", "run").text
    assert (sb.dev / "demo" / "quick-Later").is_dir()


def test_the_limit_comes_from_the_task_the_repo_or_the_machine(fleet):
    assert "at most 3" in fleet.helper("limit").text
    fleet.config(maxHelpers=7)
    assert "at most 7" in fleet.helper("limit").text
    fleet.sb.repos[0]["maxHelpers"] = 5
    fleet.sb.save_repos()
    assert "at most 5" in fleet.helper("limit").text
    fleet.helper("limit", "40")
    assert "at most 40" in fleet.helper("limit").text
    fleet.helper("limit", "default")
    assert "at most 5" in fleet.helper("limit").text
    fleet.helper("limit", "0")
    assert "limit is 0" in fleet.start("one", ok=False).text


def test_a_full_machine_queues_a_helper(fleet):
    fleet.config(maxAgents=1)  # the leader's own agent
    assert "maxAgents is 1" in fleet.start("one").text
    fleet.helper("stop", "one")
    assert fleet.listed() == {}


def test_helpers_cannot_start_helpers(fleet):
    fleet.start("one")
    r = fleet.helper("start", "two", "--task", "t", cwd=fleet.tree("one"), ok=False)
    assert "A helper cannot" in r.text
    fleet.sb.env["GROVE_HELPER"] = "x"
    assert "A helper cannot" in fleet.start("three", ok=False).text


def test_stop_never_closes_the_leaders_pane(fleet):
    fleet.start("one")
    s = fleet.herdr()
    tab = s["tabs"][-1]["tab_id"]
    s["panes"].append({"pane_id": "w1:p9", "tab_id": tab, "workspace_id": "w1", "cwd": str(fleet.lead), "agent_status": "unknown"})
    fleet.save(s)
    fleet.helper("stop", "one")
    assert {p["pane_id"] for p in fleet.herdr()["panes"]} == {"w1:p1", "w1:p9"}
    assert fleet.tree("one").is_dir()


def test_same_named_helpers_in_two_repos_stay_apart(fleet):
    sb = fleet.sb
    other = sb.add_repo("other")
    lead = sb.dev / "other" / LEADER
    sb.git("worktree", "add", "-q", str(lead), "-b", LEADER, cwd=other)
    s = fleet.herdr()
    s["workspaces"].append({"workspace_id": "w2", "label": f"{LEADER} (other)"})
    s["panes"].append({"pane_id": "w2:p1", "tab_id": "w2:t1", "workspace_id": "w2", "cwd": str(lead),
                       "agent": "claude", "agent_status": "idle"})
    fleet.save(s)
    fleet.start("one")
    fleet.helper("start", "one", "--task", "t", cwd=lead)
    theirs = next(p["pane_id"] for p in fleet.herdr()["panes"] if p["workspace_id"] == "w2" and p["pane_id"] != "w2:p1")

    fleet.helper("stop", "one")
    assert theirs in {p["pane_id"] for p in fleet.herdr()["panes"]}
    assert fleet.listed()["one"]["state"] == "stopped"  # not the other repo's "working"
    fleet.helper("remove", "one")  # nor its open tab
    assert (sb.dev / "other" / f"helper-{LEADER}.one").is_dir()


def test_remove_checks_the_branch_when_the_worktree_is_already_gone(fleet):
    fleet.start("one")
    one = fleet.tree("one")
    fleet.sb.commit(one, {"one.txt": "1\n"})
    fleet.helper("stop", "one")
    fleet.sb.git("worktree", "remove", str(one), cwd=fleet.base)
    assert "not in" in fleet.helper("remove", "one", ok=False).text
    assert one.name in fleet.sb.git("branch", "--list", cwd=fleet.base)
    fleet.helper("remove", "one", "--force")
    assert one.name not in fleet.sb.git("branch", "--list", cwd=fleet.base)


def test_remove_needs_herdr_or_force(fleet):
    fleet.start("one")
    fleet.helper("stop", "one")
    fleet.sb._stub("herdr", "import sys\nsys.exit(1)\n")
    assert "cannot be read" in fleet.helper("remove", "one", ok=False).text and fleet.tree("one").is_dir()
    fleet.helper("remove", "one", "--force")
    assert not fleet.tree("one").exists()


def test_a_busy_lock_leaves_a_helper_waiting(grove_mod, monkeypatch):
    monkeypatch.setattr(gh, "LOCK_WAIT", 0.2)
    with gh.locked(grove_mod):
        assert gh.start_queued(grove_mod, {"id": 1, "helper": 1}) is False
        with pytest.raises(grove_mod.Fail):
            with gh.locked(grove_mod):
                pass


def test_systemd_runs_error_is_said_as_it_is(grove_mod, monkeypatch):
    monkeypatch.setattr(gh.sys, "platform", "linux")
    monkeypatch.setattr(gh.shutil, "which", lambda name: name)
    monkeypatch.setattr(gh.subprocess, "run", lambda *a, **k: gh.subprocess.CompletedProcess(a, 1, "", "first\nFailed to connect to bus\n"))
    assert gh.cap_pane(grove_mod, "p", "f", {"tasksMax": 10, "cpuPercent": 50}) == "systemd-run failed: Failed to connect to bus"


def test_remove_keeps_unmerged_work(fleet):
    fleet.config(helperCleanup=False)  # else the merge of a stopped helper removes it itself
    fleet.start("one")
    one = fleet.tree("one")
    fleet.sb.commit(one, {"one.txt": "1\n"})
    assert "helper stop" in fleet.helper("remove", "one", ok=False).text
    fleet.helper("stop", "one")
    assert "not in" in fleet.helper("remove", "one", ok=False).text and one.is_dir()
    fleet.helper("merge", "one")
    fleet.helper("remove", "one")
    assert not one.exists() and fleet.listed() == {}
    assert one.name not in fleet.sb.git("branch", "--list", cwd=fleet.base)


def test_a_start_that_fails_leaves_nothing(fleet):
    fleet.sb._stub("herdr", FAKE_HERDR.replace('elif key == "agent start":', 'elif key == "agent never":'))
    r = fleet.start("one", ok=False)
    assert "did not start" in r.text and not fleet.tree("one").exists()
    assert fleet.listed() == {} and len(fleet.herdr()["panes"]) == 1
    assert "helper-" not in fleet.sb.git("branch", "--list", cwd=fleet.base)
    fleet.sb._stub("herdr", FAKE_HERDR)
    fleet.start("one")  # the same name again


def test_the_board_counts_them_on_the_leader(fleet):
    sb = fleet.sb
    plain = json.loads(sb.grove("board", "--json", "--local").out)
    assert "helpers" not in plain["rows"][0]
    fleet.start("one")
    fleet.start("two")
    fleet.set_status("two", "idle")
    rows = json.loads(sb.grove("board", "--json", "--local").out)["rows"]
    assert [r["folder"] for r in rows] == [LEADER]
    assert rows[0]["helper_count"] == 2 and [h["name"] for h in rows[0]["helpers"]] == ["one", "two"]
    assert rows[0]["agent"] == "working" and rows[0]["agents"] == ["claude"]  # the leader's own, not three
    fleet.set_status("two", "blocked")  # a helper at a prompt needs the user, through the task
    assert json.loads(sb.grove("board", "--json", "--local").out)["rows"][0]["agent_top"] == "blocked"
    assert "+2 helpers" in sb.grove("board").text


def test_the_leaders_row_says_each_helpers_part_stage_and_merge(fleet):
    sb = fleet.sb
    sb.env["GROVE_HELPER_SETTLE"] = "0"

    def helpers() -> dict:
        rows = json.loads(sb.grove("board", "--json", "--local").out)["rows"]
        return {h["name"]: h for h in rows[0]["helpers"]}

    fleet.helper("limit", "1")
    fleet.start("one")
    fleet.start("two")
    one = helpers()["one"]
    assert one["task"] == "do the one part\nand say so" and one["stage"] == "working" and one["merged"] is False
    assert helpers()["two"]["stage"] == "queued" and helpers()["two"]["merged"] is False
    fleet.set_status("one", "blocked")
    assert helpers()["one"]["stage"] == "waiting_user"
    fleet.set_status("one", "working")
    fleet.helper("ask", "which way?", cwd=fleet.tree("one"))
    fleet.set_status("one", "idle")
    assert helpers()["one"]["stage"] == "waiting_leader"
    fleet.helper("answer", "one", "left")
    fleet.set_status("one", "idle")
    sb.commit(fleet.tree("one"), {"one.txt": "1\n"})
    assert helpers()["one"]["merged"] is False
    sb.git("merge", "-q", "--no-edit", fleet.tree("one").name, cwd=fleet.lead)
    assert helpers()["one"]["merged"] is True
    fleet.helper("stop", "two")
    fleet.config(helperCleanup=False)
    fleet.helper("stop", "one")
    assert helpers()["one"]["stage"] == "stopped"


def test_a_prompt_for_the_leader_never_goes_to_a_helper(grove_mod):
    panes = [{"pane_id": "a", "tab": "1"}, {"pane_id": "b", "tab": "helper-PROJ-1-Task.one"}]
    assert [p["pane_id"] for p in grove_mod.task_panes(panes, Path("/d/PROJ-1-Task"))] == ["a"]
    assert [p["pane_id"] for p in grove_mod.task_panes(panes, Path("/d/helper-PROJ-1-Task.one"))] == ["a", "b"]
    assert not grove_mod.switch_from_matches({"agent": "claude", "tab": "helper-PROJ-1-Task.one"}, "claude", None)


def test_the_cap_is_said_when_there_is_none(grove_mod, monkeypatch):
    monkeypatch.setattr(gh.sys, "platform", "darwin")
    assert "Linux" in gh.cap_pane(grove_mod, "p", "f", {"tasksMax": 10, "cpuPercent": 50})
    monkeypatch.setattr(gh.sys, "platform", "linux")
    monkeypatch.setattr(gh.shutil, "which", lambda name: None)
    assert "systemd-run" in gh.cap_pane(grove_mod, "p", "f", {"tasksMax": 10, "cpuPercent": 50})
