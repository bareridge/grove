"""grove remove of a worktree with a submodule (a pack's grove/, the engine):
git refuses `git worktree remove` for one with an initialised submodule unless
given its --force, so grove checks the worktree and the submodule's own tree
itself (no uncommitted changes, no commit its remote lacks) and then passes
git's --force; from outside (now), from inside (the reaper) and for a review
checkout. It never runs git submodule deinit, whose registration lives in the
config every worktree shares: main's grove/ stays registered and checked out.
"""
import json
import subprocess
import sys
import time

import psutil
import pytest

from test_pack import submodule_world


def wait_for(cond, what: str, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while not cond():
        if time.time() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.2)


@pytest.fixture
def pack(sb):
    """The pack's base clone, <dev>/team-pack/main, its grove/ the engine."""
    pack, _ = submodule_world(sb)
    sb.env["GROVE_DEV_ROOT"] = str(sb.dev)
    yield pack
    for m in (sb.home / ".grove" / "pending").glob("*.json"):  # no reaper outlives a test
        try:
            p = psutil.Process(json.loads(m.read_text(encoding="utf-8"))["pid"])
            for q in [*p.children(recursive=True), p]:
                q.kill()
        except (psutil.Error, ValueError, KeyError):
            pass


def merged_quick(sb, name: str):
    """A quick worktree of the pack, its grove/ checked out, its one commit on origin/main already."""
    sb.grove("new-quick", "team-pack", name)
    wt = sb.dev / "team-pack" / f"quick-{name}"
    assert (wt / "grove" / "grove.py").is_file()
    sb.commit(wt, {f"{name}.txt": "x\n"})
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)
    return wt


def assert_main_keeps_its_submodule(sb, pack):
    """main's grove/ is still registered (the shared config's submodule.grove.url) and checked out."""
    assert sb.git("config", "--get", "submodule.grove.url", cwd=pack)
    status = sb.git("submodule", "status", cwd=pack)  # stripped: "<sha> grove (...)", not "-<sha>" (not initialised) or "+<sha>"
    assert status.endswith(")") and status[0] not in "-+U", status
    assert (pack / "grove" / "grove.py").is_file()


def worktrees(sb, pack) -> int:
    return sb.git("worktree", "list", "--porcelain", cwd=pack).count("worktree ")


def test_remove_from_outside_takes_a_worktree_with_its_submodule(sb, pack):
    wt = merged_quick(sb, "Sub")
    sb.grove("remove", "team-pack", "quick-Sub")
    assert not wt.exists() and "quick-Sub" not in sb.branches(pack)
    assert worktrees(sb, pack) == 1
    assert_main_keeps_its_submodule(sb, pack)


def test_remove_from_inside_the_reaper_takes_it(sb, pack):
    wt = merged_quick(sb, "Inside")
    assert "once this tab closes" in sb.grove("remove", cwd=wt).out
    log = sb.home / ".grove" / "logs" / "team-pack-quick-Inside.log"
    wait_for(lambda: f"removed {wt}" in log.read_text(encoding="utf-8"), what="the reaper")
    assert not wt.exists() and "quick-Inside" not in sb.branches(pack)
    assert worktrees(sb, pack) == 1
    assert_main_keeps_its_submodule(sb, pack)


def test_a_worktree_whose_submodule_was_never_initialised(sb, pack):
    wt = sb.dev / "team-pack" / "quick-Bare"
    sb.git("worktree", "add", "-q", "-b", "quick-Bare", str(wt), "main", cwd=pack)  # grove/ left an empty folder
    assert not (wt / "grove" / "grove.py").exists()
    sb.grove("remove", "team-pack", "quick-Bare")
    assert not wt.exists() and worktrees(sb, pack) == 1
    assert_main_keeps_its_submodule(sb, pack)


@pytest.mark.parametrize("change", ["edit", "commit"])
def test_changes_in_the_submodule_are_refused_without_force(sb, pack, change):
    wt = merged_quick(sb, "Dirty")
    sub = wt / "grove"
    if change == "edit":
        (sub / "grove.py").write_text("# an edit\n", encoding="utf-8")
        what = "grove/: uncommitted changes"
    else:
        # A commit on a branch, the submodule back at its pin: the pack's own git status is clean.
        pin = sb.git("rev-parse", "HEAD", cwd=sub)
        sb.git("switch", "-q", "-c", "fix", cwd=sub)
        sb.commit(sub, {"fix.txt": "x\n"}, "an engine fix")
        sb.git("checkout", "-q", "--detach", pin, cwd=sub)
        assert sb.git("status", "--porcelain", cwd=wt) == ""
        what = "grove/: 1 commit not on its remote"
    r = sb.grove("remove", "team-pack", "quick-Dirty", ok=False)
    assert what in r.err and "belongs in a worktree of that submodule's own repo" in r.err, r
    assert (sub / "grove.py").is_file() and "quick-Dirty" in sb.branches(pack)
    sb.grove("remove", "team-pack", "quick-Dirty", "--force")
    assert not wt.exists()
    assert_main_keeps_its_submodule(sb, pack)


def test_the_reaper_leaves_it_when_the_submodule_changed_meanwhile(sb, pack):
    """Clean when grove remove checked it; grove/ edited while a tab still held the folder: left in place."""
    wt = merged_quick(sb, "Late")
    tab = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], cwd=wt, stdin=subprocess.PIPE)
    try:
        sb.grove("remove", cwd=wt)
        (wt / "grove" / "late.txt").write_text("x\n", encoding="utf-8")
        tab.stdin.close()
        tab.wait()
        log = sb.home / ".grove" / "logs" / "team-pack-quick-Late.log"
        wait_for(lambda: log.exists() and "nothing is removed" in log.read_text(encoding="utf-8"), what="the reaper's refusal")
    finally:
        if tab.poll() is None:
            tab.kill()
    assert "its submodule has changes (grove/: uncommitted changes)" in log.read_text(encoding="utf-8")
    assert (wt / "grove" / "late.txt").is_file() and "quick-Late" in sb.branches(pack)


def test_remove_a_review_checkout_with_its_submodule(sb, pack):
    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "team-pack.git"), str(author), cwd=sb.root)
    sha = sb.commit(author, {"feature.txt": "one\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/12/head", cwd=author)
    sb.set_pr(12, title="Add a feature", headRefOid=sha)
    sb.grove("new-review", "team-pack", "12")
    review = sb.dev / "team-pack" / "review-PR12"
    assert (review / "grove" / "grove.py").is_file()
    sb.grove("remove", "team-pack", "review-PR12")
    assert not review.exists() and worktrees(sb, pack) == 1
    assert_main_keeps_its_submodule(sb, pack)
