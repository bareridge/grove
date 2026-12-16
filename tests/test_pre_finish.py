"""preFinish: a repo's policy command that must pass before anything is pushed
(grove pre-finish for /finish-ticket, grove publish itself)."""
from __future__ import annotations

from test_repos_local import make_local, read


def quick_with_commit(sb, **policy):
    base = sb.add_repo("ws", directPush=True, **policy)
    sb.grove("new-quick", "ws", "Tiny")
    wt = sb.dev / "ws" / "quick-Tiny"
    sha = sb.commit(wt, {"t.txt": "x\n"})
    return base, wt, sha


def test_no_pre_finish_means_nothing_runs(sb):
    base, wt, sha = quick_with_commit(sb)
    assert "nothing to run" in sb.grove("pre-finish", str(wt)).out
    sb.grove("publish", "ws", "quick-Tiny")
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha


def test_a_passing_check_runs_in_the_worktree_and_publish_pushes(sb):
    base, wt, sha = quick_with_commit(sb, preFinish="echo ran-in-$(basename $PWD) > ../check.out")
    r = sb.grove("publish", "ws", "quick-Tiny")
    assert "preFinish passed" in r.out
    assert (sb.dev / "ws" / "check.out").read_text().strip() == "ran-in-quick-Tiny"
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha


def test_a_failing_check_stops_the_push_and_shows_its_output(sb):
    base, wt, sha = quick_with_commit(sb, preFinish="echo style error on line 3; exit 3")
    r = sb.grove("publish", "ws", "quick-Tiny", ok=False)
    assert "style error on line 3" in r.text and "preFinish failed (exit 3)" in r.err and "Nothing was pushed" in r.err
    assert sb.git("rev-parse", "main", cwd=sb.origin / "ws.git") != sha
    assert sb.grove("pre-finish", str(wt), ok=False).code == 1


def test_a_missing_command_is_a_failure_that_says_so(sb):
    _, wt, sha = quick_with_commit(sb, preFinish="no-such-precheck-xyz --all")
    r = sb.grove("publish", "ws", "quick-Tiny", ok=False)
    assert "not found" in r.err and "Nothing was pushed" in r.err
    assert sb.git("rev-parse", "main", cwd=sb.origin / "ws.git") != sha


def test_skip_runs_nothing_and_gives_the_pr_body_line(sb):
    base, wt, sha = quick_with_commit(sb, preFinish="exit 1")
    r = sb.grove("pre-finish", str(wt), "--skip-pre-finish")
    assert "PR body line: preFinish check skipped (`exit 1` was not run" in r.out
    sb.grove("publish", "ws", "quick-Tiny", "--skip-pre-finish")
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha


def test_quoting_survives_the_shell(sb):
    _, wt, _ = quick_with_commit(sb, preFinish='python3 -c "import sys; print(\'a b\'); sys.exit(0)"')
    assert "a b" in sb.grove("pre-finish", str(wt)).out


def test_windows_runs_it_through_cmd(sb, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("grove_mod", sb.tool / "grove.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    monkeypatch.setattr(g.os, "name", "nt")
    assert g.pre_finish_shell_argv('npm run "lint all"') == ["cmd.exe", "/c", 'npm run "lint all"']
    monkeypatch.setattr(g.os, "name", "posix")
    assert g.pre_finish_shell_argv("make check") == ["sh", "-c", "make check"]


def test_policy_sets_shows_and_drops_it(sb):
    sb.add_repo("mine", clone=False)
    make_local(sb)
    sb.grove("policy", "mine", "--set", "preFinish=scripts/precheck.sh --strict")
    assert read(sb.tool / "repos.local.json")["repos"][0]["preFinish"] == "scripts/precheck.sh --strict"
    assert "scripts/precheck.sh --strict" in sb.grove("policy").out
    sb.grove("policy", "mine", "--set", "preFinish=none")
    assert read(sb.tool / "repos.local.json")["repos"][0]["preFinish"] is None
    assert "PREFINISH" not in sb.grove("policy").out
