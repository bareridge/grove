"""Repos worked through a fork: the places beyond the epic plan that must read
and write PRs on the fork, not on the upstream a bare `gh` or `origin` names."""
from __future__ import annotations

from test_epic import grove_mod  # noqa: F401  (a fixture)

FORK = "me/demo"


def add_fork(sb, base, bare_name="fork.git"):
    """A second bare repo as the remote `fork`, on GitHub as me/demo (its URL rewritten to the bare repo)."""
    bare = sb.root / bare_name
    sb.git("init", "-q", "--bare", str(bare), cwd=sb.root)
    url = f"https://github.com/{FORK}"
    sb.git("remote", "add", "fork", url, cwd=base)
    sb.git("config", f"url.{bare}.insteadOf", url, cwd=base)
    sb.git("config", "remote.fork.gh-resolved", "base", cwd=base)
    return bare


def test_a_review_of_a_fork_pr_fetches_it_from_the_fork(sb):
    base = sb.add_repo("demo", tracker={"type": "github", "repo": FORK})
    bare = add_fork(sb, base)
    # upstream (origin) has an unrelated PR #7; the fork's PR #7 is the one asked for
    sb.git("push", "-q", "origin", "HEAD:refs/pull/7/head", cwd=base)
    mine = sb.commit(base, {"fork.txt": "x\n"}, "fork change")
    sb.git("push", "-q", "fork", "HEAD:refs/pull/7/head", cwd=base)
    sb.git("reset", "-q", "--hard", "origin/main", cwd=base)
    sb.set_pr(7, headRefOid=mine)
    sb.grove("new-review", "demo", "7")
    assert sb.git("rev-parse", "HEAD", cwd=sb.dev / "demo" / "review-PR7") == mine
    assert any("pr view 7 -R " + FORK in c for c in sb.gh_calls())


def test_a_review_names_the_repo_it_was_requested_on(sb):
    base = sb.add_repo("demo", tracker={"type": "github", "repo": FORK})
    add_fork(sb, base)
    sb.git("remote", "set-url", "origin", "https://github.com/up/demo.git", cwd=base)
    sb.git("config", f"url.{sb.origin / 'demo.git'}.insteadOf", "https://github.com/up/demo.git", cwd=base)
    upstream = sb.commit(base, {"up.txt": "x\n"}, "upstream change")
    sb.git("push", "-q", "origin", "HEAD:refs/pull/9/head", cwd=base)
    sb.git("reset", "-q", "--hard", "origin/main", cwd=base)
    sb.set_pr(9, headRefOid=upstream)
    sb.grove("new-review", "demo", "9", "--pr-repo", "up/demo")   # a request on the upstream, not the fork
    assert sb.git("rev-parse", "HEAD", cwd=sb.dev / "demo" / "review-PR9") == upstream
    assert any("pr view 9 -R up/demo" in c for c in sb.gh_calls())


def test_the_cross_repo_plan_is_written_through_each_repos_fork(sb, grove_mod, monkeypatch):
    g = grove_mod
    base = sb.add_repo("demo", tracker={"type": "github", "repo": FORK})
    add_fork(sb, base)
    calls = []
    monkeypatch.setattr(g, "gh_json", lambda args, cwd=None: (calls.append(args) or {"body": "old"}, ""))
    monkeypatch.setattr(g, "gh_run", lambda args, cwd=None, input=None: (calls.append(args) or 0, ""))
    monkeypatch.setattr(g, "plan_section", lambda plan, repo=None: "## Plan\nnew")
    pr = {"number": 5, "gh_state": "OPEN", "state": "open", "url": "u"}
    plan = {"repos": [{"repo": "demo", "branch": "b", "pr": pr, "pr_why": ""}], "done": 0, "steps": 1}
    g.sync_prs_across("GH-1", plan)
    assert [c[:5] for c in calls] == [["pr", "view", "5", "-R", FORK], ["pr", "edit", "5", "-R", FORK]]


def test_a_step_is_cut_from_the_integration_branch_on_the_fork(sb, grove_mod):
    g = grove_mod
    base = sb.add_repo("demo", tracker={"type": "github", "repo": FORK})
    add_fork(sb, base)
    sb.git("push", "-q", "origin", "HEAD:refs/heads/integ", cwd=base)   # a stale copy upstream
    fresh = sb.commit(base, {"merged.txt": "x\n"}, "an earlier step, merged on the fork")
    sb.git("push", "-q", "fork", "HEAD:refs/heads/integ", cwd=base)
    sb.git("reset", "-q", "--hard", "origin/main", cwd=base)
    sb.git("fetch", "-q", "--all", cwd=base)
    start = g.resolve_base(base, "integ", "GH-4-Step", "fork")
    assert start == "fork/integ" and sb.git("rev-parse", start, cwd=base) == fresh
    assert g.resolve_base(base, "integ", "GH-4-Step") == "origin/integ"   # no fork: as before
