"""grove state: the file the agent that has the work keeps, which grove never overwrites; the handoff starts with it."""
from __future__ import annotations

import io
import os
import stat
import sys
import time

import pytest

from test_accounts import configure
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_switch import git_dir_of, run_switch, worktree_env  # noqa: F401 (fixtures)


def state(g, *args, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    g.cmd_state(g.parser().parse_args(["state", *args]))


def test_set_show_and_path_for_a_worktree_and_for_the_desk(sb, grove_mod, worktree_env, monkeypatch, capsys):
    monkeypatch.chdir(worktree_env)
    state(grove_mod, "set", stdin="Goal: ship it\nDecision: no new service\n", monkeypatch=monkeypatch)
    p = git_dir_of(sb, worktree_env) / "state.md"
    assert p.read_text(encoding="utf-8") == "Goal: ship it\nDecision: no new service\n"
    assert "state.md" not in sb.git("status", "--porcelain", cwd=worktree_env)   # in the git dir: never in git status
    capsys.readouterr()
    state(grove_mod, "path")
    assert capsys.readouterr().out.strip() == str(p)
    state(grove_mod, "show")
    assert "Decision: no new service" in capsys.readouterr().out
    state(grove_mod, "--target", "desk", "path")
    assert capsys.readouterr().out.strip() == str(sb.home / ".grove" / "desk" / "state.md")


@pytest.mark.skipif(os.name == "nt", reason="no modes on Windows")
def test_the_state_file_is_readable_by_the_user_only(sb, grove_mod, worktree_env, monkeypatch):
    monkeypatch.chdir(worktree_env)
    state(grove_mod, "set", stdin="x\n", monkeypatch=monkeypatch)
    assert stat.S_IMODE((git_dir_of(sb, worktree_env) / "state.md").stat().st_mode) == 0o600


def test_an_empty_set_does_not_replace_the_state(sb, grove_mod, worktree_env, monkeypatch):
    monkeypatch.chdir(worktree_env)
    state(grove_mod, "set", stdin="keep me\n", monkeypatch=monkeypatch)
    with pytest.raises(grove_mod.Fail):
        state(grove_mod, "set", stdin="  \n", monkeypatch=monkeypatch)
    assert (git_dir_of(sb, worktree_env) / "state.md").read_text(encoding="utf-8") == "keep me\n"


def test_a_crash_while_writing_leaves_the_old_file(sb, grove_mod, worktree_env, monkeypatch):
    monkeypatch.chdir(worktree_env)
    state(grove_mod, "set", stdin="old\n", monkeypatch=monkeypatch)
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("killed")))
    with pytest.raises(OSError):
        state(grove_mod, "set", stdin="new\n", monkeypatch=monkeypatch)
    monkeypatch.undo()
    assert (git_dir_of(sb, worktree_env) / "state.md").read_text(encoding="utf-8") == "old\n"


def test_a_switch_never_overwrites_the_state_and_the_handoff_starts_with_it(sb, grove_mod, fakes, worktree_env, monkeypatch):
    monkeypatch.chdir(worktree_env)
    state(grove_mod, "set", stdin="Goal: the thing\nMust not touch: wip.py\n", monkeypatch=monkeypatch)
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "agy")
    gd = git_dir_of(sb, worktree_env)
    assert (gd / "state.md").read_text(encoding="utf-8") == "Goal: the thing\nMust not touch: wip.py\n"
    text = (gd / "handoff.md").read_text(encoding="utf-8")
    assert text.index("Must not touch: wip.py") < text.index("## Issue & PR state")
    assert "State written" in text


def test_the_desk_state_keeps_everything_the_agent_wrote(sb, grove_mod, fakes, monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "launcher:p1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    grove_mod.DESK_ROOT.mkdir(parents=True, exist_ok=True)
    p = sb.home / ".grove" / "desk" / "state.md"
    p.parent.mkdir(parents=True)
    p.write_text("# mine\n\n## Notes\n\nfree text\n\n## Goal\n\nkeep this too\n", encoding="utf-8")
    fakes.workspaces = [{"workspace_id": "wd", "label": "desk"}]
    fakes.panes = [{"pane_id": "wd:p1", "workspace_id": "wd", "tab_id": "wd:t1", "agent": "claude",
                    "agent_status": "idle", "cwd": str(grove_mod.DESK_ROOT)}]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok")
    run_switch(grove_mod, "desk", "--to", "agy")
    assert p.read_text(encoding="utf-8") == "# mine\n\n## Notes\n\nfree text\n\n## Goal\n\nkeep this too\n"
    assert "keep this too" in (p.parent / "handoff.md").read_text(encoding="utf-8")


def test_a_state_older_than_the_last_commit_or_message_is_said_to_be_stale(sb, grove_mod, worktree_env, tmp_path):
    p = git_dir_of(sb, worktree_env) / "state.md"
    p.write_text("Goal: old plan\n", encoding="utf-8")
    old = time.time() - 3 * 86400
    os.utime(p, (old, old))
    text = grove_mod.state_section("worktree", worktree_env, None)
    assert "State written 3 days ago" in text and "last commit" in text
    assert "check it against git before acting" in text
    fresh = time.time() + 60
    os.utime(p, (fresh, fresh))
    assert "check it against git" not in grove_mod.state_section("worktree", worktree_env, None)
    msg = tmp_path / "t.jsonl"
    msg.write_text("{}", encoding="utf-8")
    os.utime(msg, (fresh + 600, fresh + 600))
    assert "last message" in grove_mod.state_section("worktree", worktree_env, msg)
    assert "check it against git" in grove_mod.state_section("worktree", worktree_env, msg)


def test_no_state_file_is_said_and_nothing_breaks(sb, grove_mod, worktree_env):
    text = grove_mod.state_section("worktree", worktree_env, None)
    assert "kept no state file" in text


def test_agents_are_told_to_keep_the_state_only_when_failover_is_on(sb, grove_mod, worktree_env):
    assert grove_mod.state_prompt() == ""
    assert "state" not in grove_mod.brief_prompt(sb.root / "b.md")
    configure(sb, failover={"rules": [{"from": "claude", "to": "agy"}]})
    assert "grove state set" in grove_mod.state_prompt()
    assert "grove state set" in grove_mod.brief_prompt(sb.root / "b.md")
    assert "secret" in grove_mod.state_prompt()
