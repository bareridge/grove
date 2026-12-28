"""Antigravity (agy) as the agent grove starts: config.json's "agent": "agy"
gets the worktree pre-trusted in agy's own settings, agy's flags, and (where
agy is installed) grove's skills and CLAUDE.md through agy's global config."""
from __future__ import annotations

import json
import sqlite3

from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_info import with_setup_files


def test_agy_starts_trusted_with_its_flags(sb, repo, grove_mod, fakes):
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    settings = sb.home / ".gemini" / "antigravity-cli" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"model": "x", "trustedWorkspaces": ["/elsewhere"]}), encoding="utf-8")
    (sb.tool / "config.json").write_text(json.dumps({"agent": "agy", "model": "gemini-4-neon-high"}), encoding="utf-8")

    assert grove_mod.herdr_open("demo", path, "1/1", prompt="hello")
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "--kind" in start and start[start.index("--kind") + 1] == "agy"
    assert start[-5:] == ("--", "--model", "gemini-4-neon-high", "-i", "hello")
    assert json.loads(settings.read_text(encoding="utf-8")) == {"model": "x", "trustedWorkspaces": ["/elsewhere", str(path)]}
    assert not (sb.home / ".claude.json").exists()  # Claude Code's trust is left alone

    fakes.workspaces.clear()
    grove_mod.herdr_open("demo", path, "1/1")
    assert json.loads(settings.read_text(encoding="utf-8"))["trustedWorkspaces"].count(str(path)) == 1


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
