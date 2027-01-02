"""Antigravity (agy) as the agent grove starts: config.json's "agent": "agy"
gets the worktree pre-trusted in agy's own settings, agy's flags, and (where
agy is installed) grove's skills and CLAUDE.md through agy's global config."""
from __future__ import annotations

import json
import os
import sqlite3

from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_info import with_setup_files


def test_agy_starts_trusted_with_its_flags(sb, repo, grove_mod, fakes):
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    common = os.path.realpath(sb.dev / "demo" / "main" / ".git")
    settings = sb.home / ".gemini" / "antigravity-cli" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"model": "x", "trustedWorkspaces": ["/elsewhere"]}), encoding="utf-8")
    (sb.tool / "config.json").write_text(json.dumps({"agent": "agy", "model": "gemini-4-neon-high"}), encoding="utf-8")

    assert grove_mod.herdr_open("demo", path, "1/1", prompt="hello")
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "--kind" in start and start[start.index("--kind") + 1] == "agy"
    assert start[-7:] == ("--", "--model", "gemini-4-neon-high", "--add-dir", common, "-i", "hello")
    assert json.loads(settings.read_text(encoding="utf-8")) == {"model": "x", "trustedWorkspaces": ["/elsewhere", str(path)]}
    assert not (sb.home / ".claude.json").exists()  # Claude Code's trust is left alone

    fakes.workspaces.clear()
    grove_mod.herdr_open("demo", path, "1/1")
    assert json.loads(settings.read_text(encoding="utf-8"))["trustedWorkspaces"].count(str(path)) == 1


def test_agy_worktree_add_dir_rules_and_deduplication(sb, repo, grove_mod, fakes, monkeypatch, tmp_path):
    sb.grove("new-quick", "demo", "Wt")
    wt = sb.dev / "demo" / "quick-Wt"
    main = sb.dev / "demo" / "main"
    common = os.path.realpath(main / ".git")

    # Git worktree: resolved git common dir is outside the worktree -> added once.
    assert grove_mod.agy_worktree_git_dir(wt) == common
    args, _ = grove_mod.agent_command("agy", None, "go", path=wt)
    assert args == ["--add-dir", common, "-i", "go"]

    # Base main clone, review checkouts, and non-git directories: no --add-dir.
    assert grove_mod.agy_worktree_git_dir(main) is None
    assert grove_mod.agent_command("agy", None, "go", path=main)[0] == ["-i", "go"]
    assert grove_mod.herdr_open("demo", main, "1/1", agent="agy", prompt="go")
    main_start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "--add-dir" not in main_start
    review = sb.dev / "demo" / "review-PR17"
    sb.git("worktree", "add", "--detach", str(review), "HEAD", cwd=main)
    review_sub = review / "sub"
    review_sub.mkdir()
    assert grove_mod.agy_worktree_git_dir(review) is None
    assert grove_mod.agy_worktree_git_dir(review_sub) is None
    assert grove_mod.herdr_open("demo", review, "1/1", agent="agy", prompt="go")
    review_start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "--add-dir" not in review_start
    assert grove_mod.agy_worktree_git_dir(tmp_path) is None
    assert grove_mod.agy_worktree_git_dir(tmp_path / "missing") is None

    # Non-agy agents never receive --add-dir.
    assert "--add-dir" not in grove_mod.agent_command("claude", None, "go", path=wt)[0]

    # Deduplication across two-token, --add-dir=, relative path, and custom herdrKind=agy command args.
    assert grove_mod.agent_command("agy", None, None, resume=["--add-dir", common], path=wt)[0] == ["--add-dir", common]
    assert grove_mod.agent_command("agy", None, None, resume=[f"--add-dir={common}"], path=wt)[0] == [f"--add-dir={common}"]
    rel_common = os.path.relpath(common, wt)
    assert grove_mod.agent_command("agy", None, None, resume=["--add-dir", rel_common], path=wt)[0] == ["--add-dir", rel_common]
    other = str(tmp_path)
    assert grove_mod.agent_command("agy", None, None, resume=["--add-dir", other], path=wt)[0] == [
        "--add-dir", other, "--add-dir", common]

    (sb.tool / "config.json").write_text(json.dumps({"customAgents": {
        "agy-dup": {"command": ["agy", "--add-dir", common], "herdrKind": "agy"},
        "agy-plain": {"command": ["agy", "--effort", "high"], "herdrKind": "agy"},
    }}), encoding="utf-8")
    assert grove_mod.agent_command("agy-dup", None, None, path=wt)[0] == []
    assert grove_mod.agent_command("agy-plain", None, None, path=wt)[0] == ["--add-dir", common]

    # Non-existent resolved git common dir is ignored.
    monkeypatch.setattr(grove_mod, "git_out", lambda *a, **k: str(tmp_path / "does-not-exist"))
    assert grove_mod.agy_worktree_git_dir(wt) is None


def test_agy_restart_and_switch_agent_add_git_common_dir(sb, repo, grove_mod, fakes, monkeypatch):
    sb.grove("new-quick", "demo", "Resume")
    wt = sb.dev / "demo" / "quick-Resume"
    main = sb.dev / "demo" / "main"
    common = os.path.realpath(main / ".git")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    monkeypatch.setattr(grove_mod, "pane_runs_agent", lambda pid, kind: False)
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)
    fakes.workspaces = [{"workspace_id": "w1", "label": "quick-Resume (demo)"}]
    fakes.panes = [{"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "agy",
                    "agent_status": "idle", "cwd": str(wt)}]

    # restart_agent (grove mode resume path) adds --add-dir for worktrees, not main clones.
    grove_mod.restart_agent(wt, {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}, "auto")
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert start[start.index("--") + 1:] == ("--continue", "--mode", "auto", "--add-dir", common)

    grove_mod.restart_agent(main, {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}, "auto")
    main_start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "--add-dir" not in main_start

    # grove switch-agent to agy in an open worktree workspace passes --add-dir.
    import argparse
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "launcher:p1")
    fakes.panes = [{"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude",
                    "agent_status": "idle", "cwd": str(wt)}]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "")
    grove_mod.cmd_switch_agent(argparse.Namespace(repo="demo", target="quick-Resume", agent="agy",
                                                  model=None, budget=None, force=False, note_only=False))
    sw = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "--add-dir" in sw and sw[sw.index("--add-dir") + 1] == common and sw[-2] == "-i"


def test_messages_name_the_agent(sb, repo):
    (sb.tool / "config.json").write_text(json.dumps({"agent": "agy", "model": 5}), encoding="utf-8")
    assert "a model id Antigravity accepts" in sb.grove("model", ok=False).text
    (sb.tool / "config.json").write_text(json.dumps({"agent": "agy"}), encoding="utf-8")
    assert "Antigravity's own default" in sb.grove("model").out
    sb.grove("model", "--default", "gemini-4-neon-high")
    assert "New agys start on gemini-4-neon-high" in sb.grove("model").out


def test_setup_install_gives_agy_the_skills_and_claude_md(sb, repo):
    with_setup_files(sb)
    (sb.tool / "config.json").write_text(json.dumps({"agent": "agy"}), encoding="utf-8")
    skills_json = sb.home / ".gemini" / "config" / "skills.json"
    skills_json.parent.mkdir(parents=True)
    skills_json.write_text(json.dumps({"entries": [{"path": "~/mine"}]}), encoding="utf-8")
    sb.grove("setup", "install")

    rule = (sb.home / ".gemini" / "config" / "rules" / "grove.md").read_text(encoding="utf-8")
    assert rule.startswith("---\ntrigger: always_on\n---\n")
    for f in (sb.dev / "CLAUDE.md", sb.root / "desk" / "CLAUDE.md"):
        assert f"]({f.as_posix()})" in rule and f.is_file()
    entries = json.loads(skills_json.read_text(encoding="utf-8"))["entries"]
    assert entries[0] == {"path": "~/mine"}
    assert entries[1]["path"] == (sb.home / ".claude" / "skills").as_posix()
    assert "start-ticket" in entries[1]["include_only"]

    out = sb.grove("setup", "status").out
    assert "Antigravity (agy)" in out and "outdated" not in out and "missing on machine" not in out
    again = sb.grove("setup", "install").out
    assert f"unchanged  {skills_json}" in again
    assert len(json.loads(skills_json.read_text(encoding="utf-8"))["entries"]) == 2


def test_no_agy_no_agy_config(grove_mod, monkeypatch):
    monkeypatch.setattr(grove_mod.shutil, "which", lambda name, *a, **k: None)
    assert not grove_mod.agy_in_use()


def agy_summaries(folder, rows):
    """A state folder whose conversation_summaries.db has these (conversation, parent) rows."""
    folder.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(folder / "conversation_summaries.db")
    con.execute("CREATE TABLE IF NOT EXISTS conversation_summaries "
                "(conversation_id text PRIMARY KEY, parent_conversation_id text NOT NULL DEFAULT '')")
    con.executemany("INSERT INTO conversation_summaries VALUES (?, ?)", rows)
    con.commit()
    con.close()


TOP, SUB, NESTED = ("top-00000000-0000", "sub-00000000-0000", "nested-000000-0000")


def test_a_subagents_conversation_is_followed_to_the_top(grove_mod, tmp_path):
    agy_summaries(tmp_path / "account", [(TOP, ""), (SUB, TOP), (NESTED, SUB)])
    roots = [tmp_path / "none", tmp_path / "account"]
    for conversation in (TOP, SUB, NESTED):
        assert grove_mod.agy_top_conversation(conversation, roots) == TOP


def test_an_unknown_conversation_stays_as_reported(grove_mod, tmp_path):
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "conversation_summaries.db").write_text("not a database", encoding="utf-8")
    agy_summaries(tmp_path / "loop", [(SUB, NESTED), (NESTED, SUB)])
    for root in ("none", "broken", "loop"):
        assert grove_mod.agy_top_conversation(SUB, [tmp_path / root]) == SUB
    assert grove_mod.agy_top_conversation(TOP, [tmp_path / "loop"]) == TOP


def test_an_agy_panes_session_is_the_top_level_one(grove_mod, fakes, sb, monkeypatch):
    agy_summaries(sb.home / "state", [(TOP, ""), (SUB, TOP)])
    monkeypatch.setattr(grove_mod, "agy_state_roots", lambda: [sb.home / "state"])
    session = {"kind": "id", "value": SUB}
    snap = {"panes": [{"pane_id": "p1", "agent": "agy", "agent_session": session},
                      {"pane_id": "p2", "agent": "claude", "agent_session": session}]}
    assert [p["session"] for p in grove_mod.snapshot_panes(snap)] == [TOP, SUB]
