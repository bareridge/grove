"""grove remove (and its older names remove-quick / remove-ticket /
remove-review) run from inside the worktree: the checks now, the removal by a
detached reaper once nothing holds the folder, and only if nothing changed in
it meanwhile. Also which worktree grove remove takes from its arguments. The
reaper's marker and log are
under the sandbox's HOME (~/.grove/pending, ~/.grove/logs)."""
import json
import os
import subprocess
import sys
import threading
import time

import psutil
import pytest

ALLOWLISTED = ["cmd", "/q", "/k"] if os.name == "nt" else ["sh", "-c", "read line"]


def wait_for(cond, timeout: float = 60, what: str = "") -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what or cond}")


def marker(sb, folder: str):
    return sb.home / ".grove" / "pending" / f"demo-{folder}.json"


def log_text(sb, folder: str) -> str:
    log = sb.home / ".grove" / "logs" / f"demo-{folder}.log"
    return log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""


@pytest.fixture(autouse=True)
def no_reaper_left(sb):
    """Whatever a test leaves waiting is stopped, so no reaper outlives it."""
    yield
    for m in (sb.home / ".grove" / "pending").glob("*.json"):
        try:
            p = psutil.Process(json.loads(m.read_text(encoding="utf-8"))["pid"])
            for q in [*p.children(recursive=True), p]:
                q.kill()
        except (psutil.Error, ValueError, KeyError):
            pass


@pytest.fixture
def holder():
    """Start a process with its working directory in a folder; it ends when told."""
    procs = []

    def start(cwd, cmd=None) -> subprocess.Popen:
        p = subprocess.Popen(cmd or [sys.executable, "-c", "import sys; sys.stdin.read()"], cwd=cwd,
                             stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=p.wait, daemon=True).start()
        procs.append(p)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                if os.path.samefile(psutil.Process(p.pid).cwd(), cwd):
                    return p
            except (psutil.Error, OSError):
                pass
            time.sleep(0.05)
        raise AssertionError(f"pid {p.pid} never had its working directory in {cwd}")

    yield start
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.wait()


def merged_quick(sb, name: str):
    """A quick worktree whose one commit is on origin/main already."""
    sb.grove("new-quick", "demo", name)
    wt = sb.dev / "demo" / f"quick-{name}"
    sha = sb.commit(wt, {f"{name}.txt": "x\n"})
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)
    return wt, sha


def test_remove_quick_from_inside_removes_it_once_free(sb, repo):
    wt, sha = merged_quick(sb, "Inside")
    r = sb.grove("remove", cwd=wt)  # no arguments: the worktree it runs in
    assert "once this tab closes" in r.out
    # grove itself was the only holder; it has exited, so the reaper goes ahead.
    wait_for(lambda: not wt.exists() and not marker(sb, "quick-Inside").exists(), what="the reaper")
    assert "quick-Inside" not in sb.branches(repo)
    assert sb.git("worktree", "list", "--porcelain", cwd=repo).count("worktree ") == 1
    assert sb.git("rev-parse", "HEAD", cwd=repo) == sha  # main pulled
    assert "removed" in log_text(sb, "quick-Inside")


def test_remove_ticket_from_inside_moves_the_tracker_now(sb, repo):
    sb.grove("new-ticket", "demo", "PROJ-8", "Here", "--no-jira")
    wt = sb.dev / "demo" / "PROJ-8-Here"
    sb.commit(wt, {"here.txt": "x\n"})
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)
    (wt / "sub").mkdir()
    r = sb.grove("remove", "--no-jira", cwd=wt / "sub")  # anywhere in it
    assert "Jira -> Done" in r.out and "skipped (--no-jira)" in r.out
    wait_for(lambda: not wt.exists() and "PROJ-8-Here" not in sb.branches(repo), what="the reaper")


def test_remove_review_from_inside(sb, repo):
    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)
    sha = sb.commit(author, {"feature.txt": "one\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/12/head", cwd=author)
    sb.set_pr(12, title="Add a feature", headRefOid=sha)
    sb.grove("new-review", "demo", "12")
    review = sb.dev / "demo" / "review-PR12"
    sb.git("branch", "pr12", sha, cwd=repo)  # one left over from a hand-made checkout
    r = sb.grove("remove-review", "demo", "12", cwd=review)  # the older name works the same
    assert "once this tab closes" in r.out and "Add a feature" in r.out
    wait_for(lambda: not review.exists() and sb.branches(repo) == ["main"], what="the reaper")
    assert sb.git("worktree", "list", "--porcelain", cwd=repo).count("worktree ") == 1


@pytest.mark.parametrize("change", ["commit", "edit"])
def test_reaper_leaves_a_changed_worktree_in_place(sb, repo, holder, change):
    wt, _ = merged_quick(sb, "Changed")
    tab = holder(wt)  # the agent tab, still open
    sb.grove("remove", cwd=wt)
    assert marker(sb, "quick-Changed").exists()
    assert "quick-Changed: removal pending" in sb.grove("tickets", "demo").out
    # Run again from inside: it says so, and starts no second reaper.
    pid = json.loads(marker(sb, "quick-Changed").read_text(encoding="utf-8"))["pid"]
    assert "did not start a second" in sb.grove("remove", cwd=wt).out
    assert json.loads(marker(sb, "quick-Changed").read_text(encoding="utf-8"))["pid"] == pid

    if change == "commit":
        sb.commit(wt, {"late.txt": "more work\n"}, "after the checks")
    else:
        (wt / "late.txt").write_text("unsaved\n", encoding="utf-8")
    tab.stdin.close()  # the tab closes
    wait_for(lambda: not marker(sb, "quick-Changed").exists(), what="the reaper to finish")
    assert wt.is_dir() and (wt / "late.txt").is_file()
    assert "quick-Changed" in sb.branches(repo)
    assert ("HEAD moved" if change == "commit" else "uncommitted changes") in log_text(sb, "quick-Changed")
    assert "removal pending" not in sb.grove("tickets", "demo").out
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


@pytest.mark.parametrize("why", ["unmerged", "dirty"])
def test_refusals_from_inside_touch_nothing(sb, repo, why):
    sb.grove("new-quick", "demo", "No")
    wt = sb.dev / "demo" / "quick-No"
    if why == "unmerged":
        sb.commit(wt, {"draft.txt": "x\n"})
    else:
        (wt / "notes.txt").write_text("unsaved\n", encoding="utf-8")
    r = sb.grove("remove", ok=False, cwd=wt)
    assert ("does not look merged" if why == "unmerged" else "uncommitted changes") in r.err
    assert wt.is_dir() and "quick-No" in sb.branches(repo)
    assert not (sb.home / ".grove").exists()  # no marker, no log: no reaper


def test_from_outside_takes_over_a_pending_removal(sb, repo, holder):
    wt, _ = merged_quick(sb, "Over")
    tab = holder(wt, ALLOWLISTED)
    sb.grove("remove-quick", "demo", "Over", cwd=wt)
    pid = json.loads(marker(sb, "quick-Over").read_text(encoding="utf-8"))["pid"]
    # From outside, today's behaviour: refused while held, done with --close-holders.
    assert "--close-holders" in sb.grove("remove-quick", "demo", "Over", ok=False).err
    r = sb.grove("remove-quick", "demo", "Over", "--close-holders")
    assert "stopped the reaper" in r.out, f"{r}\n--- reaper log\n{log_text(sb, 'quick-Over')}"
    assert tab.wait(10) is not None
    assert not wt.exists() and "quick-Over" not in sb.branches(repo)
    assert not marker(sb, "quick-Over").exists()
    wait_for(lambda: not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE,
             timeout=10, what="the reaper to stop")


HERDR_STUB = r'''
import json, os, pathlib, signal, sys
state_file = pathlib.Path(__file__).resolve().parent / "herdr-state.json"
st = json.loads(state_file.read_text(encoding="utf-8"))
args = sys.argv[1:]
with open(state_file.parent / "herdr-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\n")
def out(result):
    print(json.dumps({"result": result}))
    sys.exit(0)
if args[:2] == ["workspace", "list"]:
    out({"workspaces": st["workspaces"]})
if args[:2] == ["api", "snapshot"]:
    out({"snapshot": {"workspaces": st["workspaces"], "tabs": [], "agents": [], "panes": st["panes"]}})
if args[:2] == ["pane", "process-info"]:
    pane = next(p for p in st["panes"] if p["pane_id"] == args[3])
    out({"process_info": {"shell_pid": pane["pid"], "foreground_processes": [{"pid": pane["pid"], "cwd": pane["cwd"]}]}})
if args[:2] == ["workspace", "close"]:
    for p in st["panes"]:
        if p["workspace_id"] == args[2]:
            os.kill(p["pid"], signal.SIGTERM)  # the pane's processes end with it
    st["workspaces"] = [w for w in st["workspaces"] if w["workspace_id"] != args[2]]
    st["panes"] = [p for p in st["panes"] if p["workspace_id"] != args[2]]
    state_file.write_text(json.dumps(st), encoding="utf-8")
    out({})
print(json.dumps({"error": {"code": "unknown", "message": " ".join(args)}}), file=sys.stderr)
sys.exit(1)
'''


def replaced(src, dst) -> bool:
    try:
        os.replace(src, dst)  # on Windows it fails while the stub has dst open
        return True
    except PermissionError:
        return False


def test_inside_herdr_the_workspace_closes_once_the_agent_is_idle(sb, repo, holder):
    """A fake herdr: workspace w1 for the worktree, its pane w1:p1 running the
    agent (a process in the worktree) that runs the command."""
    wt, _ = merged_quick(sb, "Herdr")
    agent = holder(wt)
    state = sb.bin / "herdr-state.json"

    def save(status: str) -> None:
        # Whole, never half-written: the reaper may be reading it through the stub.
        tmp = sb.bin / "herdr-state.tmp"
        tmp.write_text(json.dumps({
            "workspaces": [{"workspace_id": "w1", "label": "quick-Herdr (demo)"}],
            "panes": [{"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude",
                       "agent_status": status, "cwd": str(wt), "pid": agent.pid}]}), encoding="utf-8")
        wait_for(lambda: replaced(tmp, state), timeout=10, what="the herdr state written")

    save("working")
    (sb.bin / "herdr_stub.py").write_text(HERDR_STUB, encoding="utf-8")
    if os.name == "nt":
        stub = sb.bin / "herdr.bat"
        stub.write_text(f'@"{sys.executable}" "%~dp0herdr_stub.py" %*\r\n', encoding="utf-8")
    else:
        stub = sb.bin / "herdr"
        stub.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/herdr_stub.py" "$@"\n', encoding="utf-8")
        stub.chmod(0o755)
    sb.env.update({"HERDR_ENV": "1", "HERDR_BIN_PATH": str(stub), "HERDR_WORKSPACE_ID": "w1", "HERDR_PANE_ID": "w1:p1"})

    r = sb.grove("remove", cwd=wt)
    assert 'herdr closes workspace "quick-Herdr (demo)" once this session is idle' in r.out
    # The agent is still mid-turn: the reaper reads herdr again and again, and closes nothing.
    log = sb.bin / "herdr-calls.log"
    reads = lambda: log.read_text(encoding="utf-8").count("api snapshot") if log.exists() else 0  # noqa: E731
    seen = reads()
    wait_for(lambda: reads() >= seen + 5, timeout=30, what="the reaper to read herdr five more times")
    calls = log.read_text(encoding="utf-8")
    assert "workspace close" not in calls and wt.is_dir() and agent.poll() is None
    save("done")  # its turn ends
    wait_for(lambda: not wt.exists() and not marker(sb, "quick-Herdr").exists(), what="the reaper")
    assert "workspace close w1" in (sb.bin / "herdr-calls.log").read_text(encoding="utf-8")
    assert "quick-Herdr" not in sb.branches(repo)
    assert agent.wait(10) is not None


def test_remove_by_folder_from_outside(sb, repo):
    """Any of a folder's names: the whole folder, a ticket's key, a review's PR."""
    sb.grove("new-ticket", "demo", "PROJ-9", "Whole", "--no-jira")
    wt = sb.dev / "demo" / "PROJ-9-Whole"
    sb.commit(wt, {"w.txt": "x\n"})
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)
    sb.grove("new-ticket", "demo", "PROJ-9", "Second", "--no-jira")  # a second worktree for the same key
    assert "give the whole folder name" in sb.grove("remove", "demo", "PROJ-9", "--no-jira", ok=False).err
    sb.grove("remove", "demo", "PROJ-9-Whole", "--no-jira")
    assert not wt.exists() and (sb.dev / "demo" / "PROJ-9-Second").is_dir()
    assert "PROJ-9-Whole" not in sb.branches(repo)

    sb.set_pr(5, headRefOid=sb.git("rev-parse", "HEAD", cwd=repo))
    sb.git("branch", "pr5", cwd=repo)
    r = sb.grove("remove", "demo", "PR5")  # no checkout, a leftover branch: deleted alone
    assert "pr5" not in sb.branches(repo) and "no folder" in r.out


def test_remove_takes_the_repo_from_where_it_runs(sb, repo):
    wt, _ = merged_quick(sb, "FromMain")
    sb.grove("remove", "quick-FromMain", cwd=repo)  # in the base clone: outside the worktree, so removed now
    assert not wt.exists() and "quick-FromMain" not in sb.branches(repo)


def test_remove_refuses_what_it_cannot_tell(sb, repo):
    assert "could be issue #12 or PR #12" in sb.grove("remove", "demo", "12", ok=False).err
    assert "not a folder grove makes" in sb.grove("remove", "demo", "stuff", ok=False).err
    assert "Not inside" in sb.grove("remove", ok=False).err  # the sandbox root is outside <dev>
    assert "main is the base clone" in sb.grove("remove", ok=False, cwd=repo).err
