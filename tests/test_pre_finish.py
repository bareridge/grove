"""preFinish: a repo's policy command that must pass before anything is pushed
(grove pre-finish for /finish-ticket, grove publish itself)."""
from __future__ import annotations

import os
import sys

import pytest

PY = f'"{sys.executable}"'  # the same on every shell: sh and cmd both run a quoted path

from test_board import grove_mod  # noqa: F401 (fixture)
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
    base, wt, sha = quick_with_commit(sb, preFinish=PY + " -c \"import os; open('../check.out', 'w').write(os.path.basename(os.getcwd()))\"")
    r = sb.grove("publish", "ws", "quick-Tiny")
    assert "preFinish passed" in r.out
    assert (sb.dev / "ws" / "check.out").read_text().strip() == "quick-Tiny"
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha


def test_a_failing_check_stops_the_push_and_shows_its_output(sb):
    base, wt, sha = quick_with_commit(sb, preFinish=PY + " -c \"import sys; print('style error on line 3'); sys.exit(3)\"")
    r = sb.grove("publish", "ws", "quick-Tiny", ok=False)
    assert "style error on line 3" in r.text and "preFinish failed (exit 3)" in r.err and "Nothing was pushed" in r.err
    assert sb.git("rev-parse", "main", cwd=sb.origin / "ws.git") != sha
    assert sb.grove("pre-finish", str(wt), ok=False).code == 1


def test_a_missing_command_is_a_failure_that_says_so(sb):
    _, wt, sha = quick_with_commit(sb, preFinish="no-such-precheck-xyz --all")
    r = sb.grove("publish", "ws", "quick-Tiny", ok=False)
    assert "preFinish" in r.err and "Nothing was pushed" in r.err  # 127 says "not found", cmd's 1 says failed
    assert sb.git("rev-parse", "main", cwd=sb.origin / "ws.git") != sha


def test_skip_runs_nothing_and_gives_the_pr_body_line(sb):
    base, wt, sha = quick_with_commit(sb, preFinish="exit 1")
    r = sb.grove("pre-finish", str(wt), "--skip-pre-finish")
    assert "PR body line: preFinish check skipped (`exit 1` was not run" in r.out
    sb.grove("publish", "ws", "quick-Tiny", "--skip-pre-finish")
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha


def test_quoting_survives_the_shell(sb):
    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"print('a b')\"")
    assert "a b" in sb.grove("pre-finish", str(wt)).out


def test_the_command_goes_to_the_platforms_shell_whole(grove_mod, tmp_path, monkeypatch):
    """shell=True is what gets cmd's quoting right on Windows (a command that starts with a quote)."""
    g, seen = grove_mod, {}
    monkeypatch.setattr(g, "git_bytes", lambda *a, **kw: b"")
    monkeypatch.setattr(g, "find_repo", lambda name: {"name": name, "preFinish": 'npm run "lint all"'})
    monkeypatch.setattr(g.subprocess, "run", lambda *a, **kw: seen.update(args=a, kw=kw) or type("R", (), {"returncode": 0})())
    g.run_pre_finish("ws", tmp_path)
    assert seen["args"] == ('npm run "lint all"',) and seen["kw"] == {"shell": True, "cwd": tmp_path}


def test_policy_sets_shows_and_drops_it(sb):
    sb.add_repo("mine", clone=False)
    make_local(sb)
    sb.grove("policy", "mine", "--set", "preFinish=scripts/precheck.sh --strict")
    assert read(sb.tool / "repos.local.json")["repos"][0]["preFinish"] == "scripts/precheck.sh --strict"
    assert "scripts/precheck.sh --strict" in sb.grove("policy").out
    sb.grove("policy", "mine", "--set", "preFinish=none")
    assert read(sb.tool / "repos.local.json")["repos"][0]["preFinish"] is None
    assert "PREFINISH" not in sb.grove("policy").out


def test_a_check_that_edits_files_stops_the_push(sb):
    """ruff --fix and the like: the fix would stay behind, so the old commit must not go out."""
    base, wt, sha = quick_with_commit(sb, preFinish=PY + " -c \"open('t.txt', 'w').write('fixed')\"")
    r = sb.grove("publish", "ws", "quick-Tiny", ok=False)
    assert "changed the worktree" in r.err and "Nothing was pushed" in r.err
    assert sb.git("rev-parse", "main", cwd=sb.origin / "ws.git") != sha
    sb.git("checkout", "--", "t.txt", cwd=wt)  # the check's edit is there now: back to the commit
    assert "changed the worktree" in sb.grove("pre-finish", str(wt), ok=False).err


def test_a_check_leaving_the_tree_as_it_was_is_fine(sb):
    base, wt, sha = quick_with_commit(sb, preFinish=PY + " -c \"print('ok')\"")
    sb.grove("publish", "ws", "quick-Tiny")
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha


def test_a_check_that_re_edits_an_already_modified_tracked_file_fails(sb):
    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"open('t.txt', 'w').write('second edit\\n')\"")
    (wt / "t.txt").write_text("first edit\n", encoding="utf-8")
    r = sb.grove("pre-finish", str(wt), ok=False)
    assert "changed the worktree" in r.err


def test_a_check_that_edits_an_already_untracked_file_fails(sb):
    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"open('notes.txt', 'w').write('edited\\n')\"")
    (wt / "notes.txt").write_text("initial\n", encoding="utf-8")
    r = sb.grove("pre-finish", str(wt), ok=False)
    assert "changed the worktree" in r.err


def test_a_check_that_adds_a_file_in_an_already_untracked_directory_fails(sb):
    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"open('extra/two.txt', 'w').write('2\\n')\"")
    (wt / "extra").mkdir()
    (wt / "extra" / "one.txt").write_text("1\n", encoding="utf-8")
    r = sb.grove("pre-finish", str(wt), ok=False)
    assert "changed the worktree" in r.err


def test_a_check_that_edits_and_restages_an_already_staged_file_fails(sb):
    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"import subprocess; open('t.txt', 'w').write('second\\n'); subprocess.check_call(['git', 'add', 't.txt'])\"")
    (wt / "t.txt").write_text("first\n", encoding="utf-8")
    sb.git("add", "t.txt", cwd=wt)
    r = sb.grove("pre-finish", str(wt), ok=False)
    assert "changed the worktree" in r.err


def test_a_check_leaving_existing_dirty_and_untracked_files_untouched_passes(sb):
    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"print('ok')\"")
    (wt / "t.txt").write_text("already dirty\n", encoding="utf-8")
    (wt / "notes.txt").write_text("already untracked\n", encoding="utf-8")
    r = sb.grove("pre-finish", str(wt))
    assert "preFinish passed" in r.out


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="non-UTF-8 POSIX filenames need Linux/POSIX bytes paths")
def test_a_non_utf8_filename_is_snapshotted_without_unicode_error(sb):
    bad = os.fsdecode(b"bad\xffname.txt")
    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"print('ok')\"")
    try:
        (wt / bad).write_text("initial\n", encoding="utf-8")
    except OSError:
        pytest.skip("filesystem refuses non-UTF-8 filenames")
    r = sb.grove("pre-finish", str(wt))
    assert "preFinish passed" in r.out

    sb.grove("policy", "ws", "--set", "preFinish=" + PY + " -c \"import os; open(os.fsdecode(b'bad\\xffname.txt'), 'w').write('changed\\n')\"")
    r = sb.grove("pre-finish", str(wt), ok=False)
    assert "changed the worktree" in r.err


def test_a_check_that_re_edits_a_dirty_submodule_fails(sb):
    sub_origin = sb.root / "sub-origin"
    sub_origin.mkdir()
    sb.git("init", "-q", cwd=sub_origin)
    sb.git("config", "user.name", "Test", cwd=sub_origin)
    sb.git("config", "user.email", "test@example.com", cwd=sub_origin)
    sb.commit(sub_origin, {"s.txt": "initial\n"})

    _, wt, _ = quick_with_commit(sb, preFinish=PY + " -c \"open('sub/s.txt', 'w').write('second edit\\n')\"")
    sb.git("-c", "protocol.file.allow=always", "submodule", "add", str(sub_origin), "sub", cwd=wt)
    sb.git("commit", "-q", "-m", "add submodule", cwd=wt)
    (wt / "sub" / "s.txt").write_text("first edit\n", encoding="utf-8")

    r = sb.grove("pre-finish", str(wt), ok=False)
    assert "changed the worktree" in r.err

    sb.grove("policy", "ws", "--set", "preFinish=" + PY + " -c \"print('ok')\"")
    r = sb.grove("pre-finish", str(wt))
    assert "preFinish passed" in r.out
