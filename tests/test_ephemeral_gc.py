"""Tests for --ephemeral quick worktrees (auto-reap on grove close) and
grove gc (safe bulk worktree cleanup)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

HERDR_STUB = r'''
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
state_file = here / "herdr-state.json"
st = json.loads(state_file.read_text(encoding="utf-8"))
args = sys.argv[1:]
with open(here / "herdr-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\n")

def ok(result):
    print(json.dumps({"result": result}))
    sys.exit(0)

def fail(code, msg):
    print(json.dumps({"error": {"code": code, "message": msg}}), file=sys.stderr)
    sys.exit(1)

if st.get("error"):
    fail(st["error"].get("code", "internal"), st["error"].get("message", "boom"))

def save():
    state_file.write_text(json.dumps(st), encoding="utf-8")

if args[:2] == ["workspace", "list"]:
    ok({"workspaces": st["workspaces"]})
if args[:2] == ["workspace", "create"]:
    cwd = args[args.index("--cwd") + 1]
    label = args[args.index("--label") + 1]
    n = st.get("next_id", 1)
    st["next_id"] = n + 1
    wid = f"w{n}"
    pid = f"{wid}:p1"
    st["workspaces"].append({"workspace_id": wid, "label": label})
    st["panes"].append({"pane_id": pid, "workspace_id": wid, "tab_id": f"{wid}:t1",
                        "agent": None, "agent_status": "idle", "cwd": cwd})
    save()
    ok({"workspace": {"workspace_id": wid, "label": label}, "root_pane": {"pane_id": pid}})
if args[:2] == ["workspace", "close"]:
    wid = args[2]
    st["workspaces"] = [w for w in st["workspaces"] if w["workspace_id"] != wid]
    st["panes"] = [p for p in st["panes"] if p["workspace_id"] != wid]
    save()
    ok({})
if args[:2] == ["agent", "list"]:
    ok({"agents": []})
if args[:2] == ["agent", "start"]:
    pane_id = args[args.index("--pane") + 1]
    kind = args[args.index("--kind") + 1]
    for p in st["panes"]:
        if p["pane_id"] == pane_id:
            p["agent"] = kind
            p["agent_status"] = st.get("default_status", "idle")
    save()
    ok({})
if args[:2] == ["api", "snapshot"]:
    ok({"snapshot": {"workspaces": st["workspaces"], "tabs": [], "agents": [], "panes": st["panes"]}})
if args[:2] == ["pane", "process-info"]:
    pane_id = args[3]
    pane = next((p for p in st["panes"] if p["pane_id"] == pane_id), None)
    if not pane:
        fail("pane_not_found", pane_id)
    ok({"process_info": {"shell_pid": 0, "foreground_processes": [{"pid": 0, "cwd": pane["cwd"]}]}})
fail("unknown", " ".join(args))
'''


def install_herdr(sb, *, inside: bool = True, default_status: str = "idle",
                  workspaces: list[dict] | None = None, panes: list[dict] | None = None,
                  error: dict | None = None) -> Path:
    state_file = sb.bin / "herdr-state.json"
    st = {"workspaces": list(workspaces or []), "panes": list(panes or []),
          "next_id": 1, "default_status": default_status}
    if error is not None:
        st["error"] = error
    state_file.write_text(json.dumps(st), encoding="utf-8")
    sb._stub("herdr", HERDR_STUB)
    stub = sb.bin / ("herdr.bat" if os.name == "nt" else "herdr")
    sb.env["HERDR_BIN_PATH"] = str(stub)
    if inside:
        sb.env["HERDR_ENV"] = "1"
    else:
        sb.env.pop("HERDR_ENV", None)
    sb.env.pop("HERDR_WORKSPACE_ID", None)
    sb.env.pop("HERDR_PANE_ID", None)
    return state_file


def read_herdr(sb) -> dict:
    return json.loads((sb.bin / "herdr-state.json").read_text(encoding="utf-8"))


def write_herdr(sb, st: dict) -> None:
    (sb.bin / "herdr-state.json").write_text(json.dumps(st), encoding="utf-8")


@pytest.fixture
def holder():
    """Start a process with its working directory inside a folder; killed at teardown."""
    procs = []

    def start(cwd: Path) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], cwd=cwd,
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
        raise AssertionError(f"pid {p.pid} never entered {cwd}")

    yield start
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.wait()


def make_origin_branch(sb, base: Path, name: str, files: dict[str, str]) -> str:
    """Create a branch ahead of main on origin without leaving a worktree behind."""
    author = sb.root / f"author-{name}"
    if not author.exists():
        sb.git("clone", "-q", str(sb.origin / f"{base.parent.name}.git"), str(author), cwd=sb.root)
    sb.git("checkout", "-q", "-B", name, "origin/main", cwd=author)
    sha = sb.commit(author, files, f"commit on {name}")
    sb.git("push", "-q", "origin", f"HEAD:refs/heads/{name}", cwd=author)
    sb.git("fetch", "-q", "origin", cwd=base)
    return sha


def merged_quick(sb, name: str, repo_name: str = "demo", *, ephemeral: bool = False) -> tuple[Path, str]:
    args = ["new-quick", repo_name, name] + (["--ephemeral"] if ephemeral else [])
    sb.grove(*args)
    wt = sb.dev / repo_name / f"quick-{name}"
    sha = sb.commit(wt, {f"{name}.txt": f"{name}\n"}, f"add {name}")
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)
    return wt, sha


# --- --ephemeral & grove close ------------------------------------------------

def test_new_quick_ephemeral_persists_branch_config(sb, repo):
    r = sb.grove("new-quick", "demo", "Verify", "--ephemeral")
    assert "branch.quick-Verify.grove-ephemeral = true" in r.out
    assert sb.git("config", "--get", "branch.quick-Verify.grove-ephemeral", cwd=repo) == "true"

    sb.grove("new-quick", "demo", "Normal")
    res = subprocess.run(["git", "-C", str(repo), "config", "--get", "branch.quick-Normal.grove-ephemeral"],
                         capture_output=True, text=True)
    assert res.returncode != 0

    tickets_out = sb.grove("tickets", "demo").out
    assert "quick-Verify: ephemeral" in tickets_out
    assert "quick-Normal: ephemeral" not in tickets_out


def test_close_ephemeral_clean_removes_worktree_and_branch(sb, repo):
    install_herdr(sb, inside=True)
    sb.grove("new-quick", "demo", "Verify", "--ephemeral")
    wt = sb.dev / "demo" / "quick-Verify"
    assert wt.is_dir() and "quick-Verify" in sb.branches(repo)
    assert [w["label"] for w in read_herdr(sb)["workspaces"]] == ["quick-Verify (demo)"]

    r = sb.grove("close", "demo", "quick-Verify")
    assert "Removed ephemeral worktree" in r.out
    assert read_herdr(sb)["workspaces"] == []
    assert not wt.exists()
    assert "quick-Verify" not in sb.branches(repo)
    assert sb.git("worktree", "list", "--porcelain", cwd=repo).count("worktree ") == 1
    # Branch config section is removed along with the branch.
    res = subprocess.run(["git", "-C", str(repo), "config", "--get", "branch.quick-Verify.grove-ephemeral"],
                         capture_output=True, text=True)
    assert res.returncode != 0


def test_close_ephemeral_with_custom_base_removes_when_no_commits_ahead(sb, repo):
    make_origin_branch(sb, repo, "edge", {"edge.txt": "edge\n"})
    install_herdr(sb, inside=True)
    sb.grove("new-quick", "demo", "EdgeCheck", "--base", "edge", "--ephemeral")
    wt = sb.dev / "demo" / "quick-EdgeCheck"
    assert sb.git("config", "--get", "branch.quick-EdgeCheck.grove-base", cwd=repo) == "edge"
    assert sb.git("config", "--get", "branch.quick-EdgeCheck.grove-ephemeral", cwd=repo) == "true"

    r = sb.grove("close", "demo", "quick-EdgeCheck")
    assert "Removed ephemeral worktree" in r.out
    assert not wt.exists() and "quick-EdgeCheck" not in sb.branches(repo)


@pytest.mark.parametrize("kind", ["untracked", "modified", "staged"])
def test_close_ephemeral_dirty_keeps_worktree_and_branch(sb, repo, kind):
    install_herdr(sb, inside=True)
    sb.grove("new-quick", "demo", "Dirty", "--ephemeral")
    wt = sb.dev / "demo" / "quick-Dirty"
    if kind == "untracked":
        (wt / "notes.txt").write_text("keep me\n", encoding="utf-8")
    elif kind == "modified":
        (wt / "README.md").write_text("edited\n", encoding="utf-8")
    else:
        (wt / "staged.txt").write_text("staged\n", encoding="utf-8")
        sb.git("add", "staged.txt", cwd=wt)

    r = sb.grove("close", "demo", "quick-Dirty")
    assert "ephemeral worktree kept (uncommitted changes)" in r.out
    assert read_herdr(sb)["workspaces"] == []
    assert wt.is_dir() and "quick-Dirty" in sb.branches(repo)
    if kind == "untracked":
        assert (wt / "notes.txt").read_text(encoding="utf-8") == "keep me\n"


def test_close_ephemeral_with_unmerged_commits_keeps_worktree_and_branch(sb, repo):
    make_origin_branch(sb, repo, "edge", {"edge.txt": "edge\n"})
    install_herdr(sb, inside=True)
    sb.grove("new-quick", "demo", "WorkMain", "--ephemeral")
    wt_main = sb.dev / "demo" / "quick-WorkMain"
    sb.commit(wt_main, {"work.txt": "important\n"}, "keep work")

    r = sb.grove("close", "demo", "quick-WorkMain")
    assert "ephemeral worktree kept (1 commit ahead of main)" in r.out
    assert wt_main.is_dir() and "quick-WorkMain" in sb.branches(repo)
    assert (wt_main / "work.txt").read_text(encoding="utf-8") == "important\n"

    sb.grove("new-quick", "demo", "WorkEdge", "--base", "edge", "--ephemeral")
    wt_edge = sb.dev / "demo" / "quick-WorkEdge"
    sb.commit(wt_edge, {"edgework.txt": "keep\n"}, "edge commit")

    r2 = sb.grove("close", "demo", "quick-WorkEdge")
    assert "ephemeral worktree kept (1 commit ahead of edge)" in r2.out
    assert wt_edge.is_dir() and "quick-WorkEdge" in sb.branches(repo)


def test_close_ephemeral_with_other_herdr_pane_keeps_worktree(sb, repo):
    install_herdr(sb, inside=True)
    sb.grove("new-quick", "demo", "Shared", "--ephemeral")
    wt = sb.dev / "demo" / "quick-Shared"
    st = read_herdr(sb)
    st["workspaces"].append({"workspace_id": "w99", "label": "scratch"})
    st["panes"].append({"pane_id": "w99:p1", "workspace_id": "w99", "tab_id": "w99:t1",
                        "agent": None, "agent_status": "idle", "cwd": str(wt)})
    write_herdr(sb, st)

    r = sb.grove("close", "demo", "quick-Shared")
    assert "ephemeral worktree kept (open herdr pane" in r.out
    assert wt.is_dir() and "quick-Shared" in sb.branches(repo)
    assert [w["workspace_id"] for w in read_herdr(sb)["workspaces"]] == ["w99"]


def test_close_ephemeral_with_holder_process_keeps_worktree(sb, repo, holder):
    install_herdr(sb, inside=True)
    sb.grove("new-quick", "demo", "Held", "--ephemeral")
    wt = sb.dev / "demo" / "quick-Held"
    p = holder(wt)
    try:
        r = sb.grove("close", "demo", "quick-Held")
        assert "ephemeral worktree kept (held by" in r.out
        assert wt.is_dir() and "quick-Held" in sb.branches(repo)
    finally:
        p.kill()
        p.wait()


def test_close_non_ephemeral_clean_keeps_worktree(sb, repo):
    install_herdr(sb, inside=True)
    sb.grove("new-quick", "demo", "Normal")
    wt = sb.dev / "demo" / "quick-Normal"
    r = sb.grove("close", "demo", "quick-Normal")
    assert "the worktree stays" in r.out
    assert read_herdr(sb)["workspaces"] == []
    assert wt.is_dir() and "quick-Normal" in sb.branches(repo)


def test_close_ephemeral_refuses_while_agent_working(sb, repo):
    install_herdr(sb, inside=True, default_status="working")
    sb.grove("new-quick", "demo", "Busy", "--ephemeral")
    wt = sb.dev / "demo" / "quick-Busy"
    r = sb.grove("close", "demo", "quick-Busy", ok=False)
    assert "is working" in r.err
    assert wt.is_dir() and "quick-Busy" in sb.branches(repo)
    assert [w["label"] for w in read_herdr(sb)["workspaces"]] == ["quick-Busy (demo)"]


# --- grove gc -----------------------------------------------------------------

def test_gc_dry_run_is_default_and_touches_nothing(sb, repo):
    sb.grove("new-quick", "demo", "Eph", "--ephemeral")
    merged_quick(sb, "Merged")
    sb.grove("new-quick", "demo", "Dirty", "--ephemeral")
    (sb.dev / "demo" / "quick-Dirty" / "unsaved.txt").write_text("x\n", encoding="utf-8")
    sb.grove("new-quick", "demo", "Unmerged")
    sb.commit(sb.dev / "demo" / "quick-Unmerged", {"u.txt": "u\n"}, "wip")
    sb.grove("new-quick", "demo", "Fresh")  # non-ephemeral, 0 commits

    for args in (["gc"], ["gc", "--dry-run"], ["gc", "--dry-run", "--yes"]):
        r = sb.grove(*args)
        assert "Would remove 2 worktrees (dry run):" in r.out
        assert "quick-Eph" in r.out and "quick-Merged" in r.out
        assert "Dry run: nothing was removed" in r.out
        assert "quick-Dirty" in r.out and "uncommitted changes" in r.out
        assert "quick-Unmerged" in r.out and "1 commit ahead of main" in r.out
        assert "quick-Fresh" in r.out and "no commits yet" in r.out

    # Nothing was touched.
    for name in ("quick-Eph", "quick-Merged", "quick-Dirty", "quick-Unmerged", "quick-Fresh"):
        assert (sb.dev / "demo" / name).is_dir()
        assert name in sb.branches(repo)


def test_gc_yes_removes_eligible_and_protects_unsafe_worktrees(sb, repo):
    sb.grove("new-quick", "demo", "Eph", "--ephemeral")
    _, merged_sha = merged_quick(sb, "Merged")

    # Merged ticket worktree
    sb.grove("new-ticket", "demo", "PROJ-5", "Done", "--no-jira")
    wt_ticket = sb.dev / "demo" / "PROJ-5-Done"
    ticket_sha = sb.commit(wt_ticket, {"t.txt": "done\n"}, "ticket work")
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt_ticket)
    # Wait: origin/main had merged_sha before, so rebase/push via author or let's make sure fast-forward works!
    # Actually PROJ-5-Done was cut AFTER merged_quick pushed to origin/main, so add_change_worktree pulled merged_sha!
    assert ticket_sha != merged_sha

    # Protected worktrees
    sb.grove("new-quick", "demo", "DirtyEph", "--ephemeral")
    (sb.dev / "demo" / "quick-DirtyEph" / "draft.txt").write_text("keep\n", encoding="utf-8")
    sb.grove("new-quick", "demo", "UnmergedEph", "--ephemeral")
    sb.commit(sb.dev / "demo" / "quick-UnmergedEph", {"e.txt": "unmerged\n"}, "unmerged")
    sb.grove("new-quick", "demo", "Fresh")

    # Review checkout (detached, read-only): must not be removed by gc
    author = sb.root / "author-pr"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)
    pr_sha = sb.commit(author, {"rev.txt": "pr\n"}, "pr commit")
    sb.git("push", "-q", "origin", "HEAD:refs/pull/7/head", cwd=author)
    sb.set_pr(7, title="Review me", headRefOid=pr_sha)
    sb.grove("new-review", "demo", "7")

    r = sb.grove("gc", "--yes")
    assert "Removed 3 worktrees." in r.out

    # Eligible worktrees and branches are gone.
    for gone in ("quick-Eph", "quick-Merged", "PROJ-5-Done"):
        assert not (sb.dev / "demo" / gone).exists()
        assert gone not in sb.branches(repo)
    # main was pulled up to ticket_sha.
    assert sb.git("rev-parse", "HEAD", cwd=repo) == ticket_sha

    # Protected worktrees are untouched.
    assert (sb.dev / "demo" / "quick-DirtyEph" / "draft.txt").read_text(encoding="utf-8") == "keep\n"
    assert (sb.dev / "demo" / "quick-UnmergedEph" / "e.txt").read_text(encoding="utf-8") == "unmerged\n"
    assert (sb.dev / "demo" / "quick-Fresh").is_dir()
    assert (sb.dev / "demo" / "review-PR7").is_dir()
    for kept in ("quick-DirtyEph", "quick-UnmergedEph", "quick-Fresh"):
        assert kept in sb.branches(repo)


def test_gc_ephemeral_only_removes_only_ephemeral(sb, repo):
    sb.grove("new-quick", "demo", "EphClean", "--ephemeral")
    merged_quick(sb, "EphMerged", ephemeral=True)
    sb.grove("new-quick", "demo", "EphUnmerged", "--ephemeral")
    sb.commit(sb.dev / "demo" / "quick-EphUnmerged", {"x.txt": "x\n"}, "keep")
    merged_quick(sb, "NonEphMerged", ephemeral=False)

    r = sb.grove("gc", "--ephemeral-only", "--yes")
    assert "Removed 2 worktrees." in r.out
    assert not (sb.dev / "demo" / "quick-EphClean").exists()
    assert not (sb.dev / "demo" / "quick-EphMerged").exists()
    assert "quick-EphClean" not in sb.branches(repo)
    assert "quick-EphMerged" not in sb.branches(repo)

    # Non-ephemeral merged and ephemeral unmerged are both kept.
    assert (sb.dev / "demo" / "quick-NonEphMerged").is_dir()
    assert "quick-NonEphMerged" in sb.branches(repo)
    assert "not ephemeral" in r.out
    assert (sb.dev / "demo" / "quick-EphUnmerged").is_dir()
    assert "quick-EphUnmerged" in sb.branches(repo)


def test_gc_protects_open_herdr_workspaces_and_panes(sb, repo):
    sb.grove("new-quick", "demo", "EphOpen", "--ephemeral")
    sb.grove("new-quick", "demo", "EphClosed", "--ephemeral")
    wt_merged_pane, _ = merged_quick(sb, "MergedPane")
    merged_quick(sb, "MergedClosed")

    # Running herdr server read from outside herdr (HERDR_ENV unset).
    install_herdr(sb, inside=False, workspaces=[
        {"workspace_id": "w1", "label": "quick-EphOpen (demo)"},
        {"workspace_id": "w2", "label": "scratch"},
    ], panes=[
        {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1",
         "agent": "claude", "agent_status": "idle", "cwd": str(sb.dev / "demo" / "quick-EphOpen")},
        {"pane_id": "w2:p1", "workspace_id": "w2", "tab_id": "w2:t1",
         "agent": None, "agent_status": "idle", "cwd": str(wt_merged_pane)},
    ])

    r = sb.grove("gc", "--yes")
    assert "Removed 2 worktrees." in r.out
    assert not (sb.dev / "demo" / "quick-EphClosed").exists()
    assert not (sb.dev / "demo" / "quick-MergedClosed").exists()
    assert (sb.dev / "demo" / "quick-EphOpen").is_dir() and "open herdr workspace (w1)" in r.out
    assert wt_merged_pane.is_dir() and "open herdr pane" in r.out


def test_gc_refuses_when_herdr_is_unreadable(sb, repo):
    sb.grove("new-quick", "demo", "Eph", "--ephemeral")

    # Error from herdr server (outside HERDR_ENV): fail closed.
    install_herdr(sb, inside=False, error={"code": "timeout", "message": "socket timed out"})
    r = sb.grove("gc", "--yes", ok=False)
    assert "Cannot read herdr" in r.err
    assert (sb.dev / "demo" / "quick-Eph").is_dir()

    # Inside HERDR_ENV=1 with server not running: fail closed too.
    install_herdr(sb, inside=True, error={"code": "server_not_running", "message": "no server"})
    r2 = sb.grove("gc", "--yes", ok=False)
    assert "Cannot read herdr" in r2.err
    assert (sb.dev / "demo" / "quick-Eph").is_dir()


def test_gc_protects_held_process_and_current_working_directory(sb, repo, holder):
    sb.grove("new-quick", "demo", "Held", "--ephemeral")
    sb.grove("new-quick", "demo", "Here", "--ephemeral")
    sb.grove("new-quick", "demo", "Free", "--ephemeral")
    wt_held = sb.dev / "demo" / "quick-Held"
    wt_here = sb.dev / "demo" / "quick-Here"

    p = holder(wt_held)
    try:
        r = sb.grove("gc", "--yes", cwd=wt_here)
        assert "Removed 1 worktree." in r.out
        assert not (sb.dev / "demo" / "quick-Free").exists()
        assert wt_held.is_dir() and "held by" in r.out
        assert wt_here.is_dir() and "current working directory" in r.out
    finally:
        p.kill()
        p.wait()


def test_gc_handles_squash_merged_pr_and_protects_post_merge_commits(sb, repo):
    # Squash-merged PR: commit is not a git ancestor of origin/main, but PR is MERGED at HEAD.
    sb.grove("new-quick", "demo", "Squashed")
    wt_sq = sb.dev / "demo" / "quick-Squashed"
    sq_sha = sb.commit(wt_sq, {"sq.txt": "squashed\n"}, "squashed work")

    # PR merged at sha1, then extra local commit added afterwards -> MUST NOT delete!
    sb.grove("new-quick", "demo", "PostMerge")
    wt_pm = sb.dev / "demo" / "quick-PostMerge"
    pm_sha1 = sb.commit(wt_pm, {"pm1.txt": "v1\n"}, "merged part")
    sb.commit(wt_pm, {"pm2.txt": "v2\n"}, "extra local commit after merge")

    # Open PR -> MUST NOT delete!
    sb.grove("new-quick", "demo", "OpenPr")
    wt_op = sb.dev / "demo" / "quick-OpenPr"
    op_sha = sb.commit(wt_op, {"op.txt": "open\n"}, "open pr")

    # Merged PR missing headRefOid (fail-closed) and PR merged into unrelated base -> MUST NOT delete!
    sb.grove("new-quick", "demo", "NoSha")
    wt_nosha = sb.dev / "demo" / "quick-NoSha"
    sb.commit(wt_nosha, {"ns.txt": "ns\n"}, "no sha")

    sb.grove("new-quick", "demo", "OtherBase")
    wt_ob = sb.dev / "demo" / "quick-OtherBase"
    ob_sha = sb.commit(wt_ob, {"ob.txt": "ob\n"}, "other base")

    (sb.bin / "pr-list.json").write_text(json.dumps([
        {"number": 10, "title": "Squashed", "state": "MERGED", "isDraft": False, "reviewDecision": "",
         "headRefName": "quick-Squashed", "headRefOid": sq_sha, "baseRefName": "main",
         "url": "https://example.invalid/pull/10", "statusCheckRollup": []},
        {"number": 11, "title": "PostMerge", "state": "MERGED", "isDraft": False, "reviewDecision": "",
         "headRefName": "quick-PostMerge", "headRefOid": pm_sha1, "baseRefName": "main",
         "url": "https://example.invalid/pull/11", "statusCheckRollup": []},
        {"number": 12, "title": "OpenPr", "state": "OPEN", "isDraft": False, "reviewDecision": "",
         "headRefName": "quick-OpenPr", "headRefOid": op_sha, "baseRefName": "main",
         "url": "https://example.invalid/pull/12", "statusCheckRollup": []},
        {"number": 13, "title": "NoSha", "state": "MERGED", "isDraft": False, "reviewDecision": "",
         "headRefName": "quick-NoSha", "headRefOid": "", "baseRefName": "main",
         "url": "https://example.invalid/pull/13", "statusCheckRollup": []},
        {"number": 14, "title": "OtherBase", "state": "MERGED", "isDraft": False, "reviewDecision": "",
         "headRefName": "quick-OtherBase", "headRefOid": ob_sha, "baseRefName": "feature-other",
         "url": "https://example.invalid/pull/14", "statusCheckRollup": []},
    ]), encoding="utf-8")

    r = sb.grove("gc", "--yes")
    assert "Removed 1 worktree." in r.out
    assert "merged (PR #10)" in r.out
    assert not wt_sq.exists() and "quick-Squashed" not in sb.branches(repo)
    assert wt_pm.is_dir() and "unmerged commits after PR #11 merged" in r.out
    assert wt_op.is_dir() and "1 commit ahead of main" in r.out
    assert wt_nosha.is_dir() and "PR #13 head commit unknown" in r.out
    assert wt_ob.is_dir() and "PR #14 merged into feature-other, not main" in r.out


def test_gc_repo_filter_custom_base_and_dependent_branch_protection(sb, repo):
    tool = sb.add_repo("tool", tracker=None, defaultChange="quick")
    sb.grove("new-quick", "demo", "DemoEph", "--ephemeral")
    sb.grove("new-quick", "tool", "ToolEph", "--ephemeral")

    # Repo filter only touches demo.
    r = sb.grove("gc", "demo", "--yes")
    assert "Removed 1 worktree." in r.out
    assert not (sb.dev / "demo" / "quick-DemoEph").exists()
    assert (sb.dev / "tool" / "quick-ToolEph").is_dir()

    # Unknown repo fails cleanly.
    assert "Base clone not found" in sb.grove("gc", "nope", ok=False).err

    # Merged into custom base (--base edge) is removed even though edge is ahead of main.
    make_origin_branch(sb, repo, "edge", {"edge.txt": "base\n"})
    sb.grove("new-quick", "demo", "EdgeDone", "--base", "edge")
    wt_edge = sb.dev / "demo" / "quick-EdgeDone"
    sb.commit(wt_edge, {"ed.txt": "done\n"}, "edge fix")
    sb.git("push", "-q", "origin", "HEAD:edge", cwd=wt_edge)

    # Merged base branch is protected while a kept child worktree records it as its base.
    wt_parent, _ = merged_quick(sb, "Parent")
    sb.grove("new-quick", "demo", "Child", "--base", "quick-Parent")
    wt_child = sb.dev / "demo" / "quick-Child"
    sb.commit(wt_child, {"child.txt": "wip\n"}, "child wip")

    r2 = sb.grove("gc", "demo", "--yes")
    assert "Removed 1 worktree." in r2.out
    assert not wt_edge.exists() and "quick-EdgeDone" not in sb.branches(repo)
    assert wt_parent.is_dir() and "base branch of quick-Child" in r2.out
    assert wt_child.is_dir() and "quick-Child" in sb.branches(repo)
    assert (sb.dev / "tool" / "quick-ToolEph").is_dir()


def test_gc_protects_dirty_variants_and_switched_branch(sb, repo):
    # Modified tracked file
    wt_mod, _ = merged_quick(sb, "Mod")
    (wt_mod / "README.md").write_text("changed\n", encoding="utf-8")

    # Staged change
    wt_stage, _ = merged_quick(sb, "Staged")
    (wt_stage / "new.txt").write_text("staged\n", encoding="utf-8")
    sb.git("add", "new.txt", cwd=wt_stage)

    # Worktree checked out on a different branch than its folder name
    sb.grove("new-quick", "demo", "Switched", "--ephemeral")
    wt_sw = sb.dev / "demo" / "quick-Switched"
    sb.git("checkout", "-q", "-b", "other-branch", cwd=wt_sw)

    r = sb.grove("gc", "demo", "--yes")
    assert "No worktrees eligible for cleanup." in r.out
    assert wt_mod.is_dir() and "uncommitted changes" in r.out
    assert wt_stage.is_dir()
    assert wt_sw.is_dir() and "checked out on other-branch, not quick-Switched" in r.out


def test_gc_empty_non_ff_merge_local_base_and_eligible_chain(sb, repo):
    # Empty repo with no worktrees
    assert "No open worktrees." in sb.grove("gc").out
    assert "No open worktrees." in sb.grove("gc", "--yes").out

    # Non-fast-forward merge commit into origin/main
    sb.grove("new-quick", "demo", "NonFf")
    wt_nonff = sb.dev / "demo" / "quick-NonFf"
    sb.commit(wt_nonff, {"nonff.txt": "feature\n"}, "nonff work")
    sb.git("push", "-q", "origin", "quick-NonFf", cwd=wt_nonff)
    author = sb.root / "author-merge"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)
    sb.commit(author, {"other.txt": "main moved\n"}, "other main commit")
    sb.git("merge", "-q", "--no-ff", "origin/quick-NonFf", "-m", "merge quick-NonFf", cwd=author)
    sb.git("push", "-q", "origin", "main", cwd=author)

    # Local-only base branch (not on origin) with an ephemeral child
    sb.git("branch", "local-base", "main", cwd=repo)
    sb.grove("new-quick", "demo", "LocalEph", "--base", "local-base", "--ephemeral")
    wt_local = sb.dev / "demo" / "quick-LocalEph"

    # Multi-level eligible chain: quick-ChainA (ephemeral) -> quick-ChainB (ephemeral, --base quick-ChainA)
    sb.grove("new-quick", "demo", "ChainA", "--ephemeral")
    sb.grove("new-quick", "demo", "ChainB", "--base", "quick-ChainA", "--ephemeral")
    wt_a = sb.dev / "demo" / "quick-ChainA"
    wt_b = sb.dev / "demo" / "quick-ChainB"

    r = sb.grove("gc", "demo", "--yes")
    assert "Removed 4 worktrees." in r.out
    assert r.out.index("demo/quick-ChainB") < r.out.index("demo/quick-ChainA")
    for wt, br in ((wt_nonff, "quick-NonFf"), (wt_local, "quick-LocalEph"), (wt_a, "quick-ChainA"), (wt_b, "quick-ChainB")):
        assert not wt.exists() and br not in sb.branches(repo)

