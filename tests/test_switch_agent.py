"""grove switch-agent: a change goes on with another agent kind in the same
worktree. The agent in its herdr workspace is stopped (its pane closed, after a
new pane beside it, so the workspace stays), the new kind starts there briefed
with a switch note (the ticket, what was done from git, how the session began,
its last exchanges and what was left open, read from Claude Code's transcript
or, for another agent, the end of its terminal, within a budget), and the
worktree remembers it. grove handoff --agent carries the same conversation to
another machine and another agent. herdr is faked as in test_board."""
from __future__ import annotations

import argparse
import json
import shlex

import pytest

from test_board import fakes, grove_mod  # noqa: F401 (fixtures)

SESSION = "0b5d2c1e-1111-4222-8333-444455556666"


def started(fakes) -> tuple:
    return [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]


def kind(call: tuple) -> str:
    return call[call.index("--kind") + 1]


def transcript(sb, path, turns, session=SESSION, edited=()):
    """A Claude Code transcript for the worktree, in its own projects folder
    (named for the path), as Claude Code writes one: typed messages, harness
    messages, tool calls and results, thinking, a side chain."""
    folder = sb.home / ".claude" / "projects" / "".join(c if c.isalnum() else "-" for c in str(path))
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "mode"}, {"type": "user", "message": {"content": "<command-name>/model</command-name>"}}]
    for role, text in turns:
        if role == "user":
            lines.append({"type": "user", "message": {"role": "user", "content": text}})
        else:
            lines.append({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "secret plan"}]}})
            lines.append({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})
            for f in edited:
                lines.append({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": "Edit", "input": {"file_path": str(path / f), "old_string": "a", "new_string": "b"}}]}})
            lines.append({"type": "user", "message": {"content": [{"type": "tool_result", "content": "TOOL OUTPUT"}]}})
            lines.append({"type": "assistant", "isSidechain": True, "message": {"content": [{"type": "text", "text": "SIDECHAIN"}]}})
    (folder / f"{session}.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines) + "not json\n", encoding="utf-8")
    return folder / f"{session}.jsonl"


def switch(g, agent, *where, **kw):
    pos = list(where) + [agent]
    pos += [None] * (3 - len(pos))
    g.cmd_switch_agent(argparse.Namespace(repo=pos[0], target=pos[1], agent=pos[2], model=kw.get("model"),
                                          budget=kw.get("budget"), force=kw.get("force", False), note_only=kw.get("note_only", False)))


@pytest.fixture
def ticket(sb, repo, grove_mod, fakes, monkeypatch):
    """A Jira ticket's worktree with a commit and an uncommitted file, its claude
    idle in its own herdr workspace (beside a server pane), inside herdr."""
    sb.grove("new-ticket", "demo", "PROJ-5", "Thing", "--no-jira")
    path = sb.dev / "demo" / "PROJ-5-Thing"
    sb.commit(path, {"thing.py": "x = 1\n"}, "The thing, half done")
    (path / "wip.py").write_text("y = 2\n", encoding="utf-8")
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "launcher:p1")
    fakes.workspaces = [{"workspace_id": "w1", "label": "PROJ-5-Thing (demo)"}]
    fakes.panes = [
        {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle",
         "agent_session": {"kind": "id", "value": SESSION}, "cwd": str(path)},
        {"pane_id": "w1:p2", "workspace_id": "w1", "tab_id": "w1:t1", "agent": None, "agent_status": "unknown", "cwd": str(path)},
    ]
    grove_mod.record_agent(path, "claude")
    return path


def note_of(sb, folder="PROJ-5-Thing"):
    return (sb.home / ".grove" / "briefs" / f"demo-{folder}-switch.md").read_text(encoding="utf-8")


def test_a_claude_ticket_switched_to_opencode_carries_on_from_the_note(sb, grove_mod, fakes, ticket):
    transcript(sb, ticket, [("user", "Make the thing; keep the old API working."),
                            ("assistant", "Done half of it. Should the old API log a deprecation warning?")], edited=["thing.py"])
    switch(grove_mod, "opencode", "demo", "PROJ-5", model="opencode/big-pickle")

    # The old claude is stopped (its pane closed), the server pane and the workspace stay.
    assert ("herdr", "pane", "close", "w1:p1") in fakes.calls
    assert [p["pane_id"] for p in fakes.panes] == ["w1:p2", "w1:p3"]
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "close")]
    split = next(c for c in fakes.calls if c[:3] == ("herdr", "pane", "split"))
    assert split[3] == "w1:p1" and split[split.index("--cwd") + 1] == str(ticket)
    assert split[split.index("--env") + 1] == 'OPENCODE_CONFIG_CONTENT={"model": "opencode/big-pickle"}'
    call = started(fakes)
    assert kind(call) == "opencode" and call[call.index("--pane") + 1] == "w1:p3"
    brief = sb.home / ".grove" / "briefs" / "demo-PROJ-5-Thing-switch.md"
    assert call[-3:] == ("--standalone", "--prompt", f"Read your brief at {brief} and follow it.")
    assert grove_mod.recorded_agent(ticket) == "opencode"  # grove open brings OpenCode back

    note = note_of(sb)
    assert note.startswith("# PROJ-5-Thing (demo): switched from Claude Code to OpenCode")
    assert "PROJ-5 is a Jira ticket. Read it and its comments first" in note
    assert "The thing, half done" in note and "?? wip.py" in note and "Files it edited in the session: thing.py." in note
    assert "> Make the thing; keep the old API working." in note  # how it began, word for word
    assert "**Claude Code:** Done half of it." in note
    assert "- Should the old API log a deprecation warning?" in note.split("## Still open")[1]
    for hidden in ("secret plan", "TOOL OUTPUT", "SIDECHAIN", "/model"):
        assert hidden not in note, hidden


def test_switching_refuses_a_busy_agent_unless_forced(sb, grove_mod, fakes, ticket):
    fakes.panes[0]["agent_status"] = "working"
    with pytest.raises(grove_mod.Fail, match="is working: let it finish its turn"):
        switch(grove_mod, "opencode", "demo", "PROJ-5")
    assert not [c for c in fakes.calls if c[:3] in (("herdr", "pane", "split"), ("herdr", "pane", "close"))]
    assert grove_mod.recorded_agent(ticket) == "claude"
    switch(grove_mod, "opencode", "demo", "PROJ-5", force=True)
    assert kind(started(fakes)) == "opencode"


def test_an_agent_not_offered_is_refused_before_anything(sb, grove_mod, fakes, ticket, monkeypatch):
    monkeypatch.setitem(grove_mod.PACK, "agents", ["claude", "opencode"])
    with pytest.raises(grove_mod.Fail, match='the agent is "agy": this grove starts claude, opencode'):
        switch(grove_mod, "agy", "demo", "PROJ-5")
    with pytest.raises(grove_mod.Fail, match='grove knows no agent "nope"'):
        switch(grove_mod, "nope", "demo", "PROJ-5")
    assert not [c for c in fakes.calls if c[1] == "pane"]


def test_from_an_agent_without_a_transcript_the_note_has_its_terminal(sb, grove_mod, fakes, ticket, monkeypatch):
    fakes.panes[0].update(agent="opencode", agent_session=None)
    grove_mod.record_agent(ticket, "opencode")
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: f"screen of {pane}\n> what next?")
    switch(grove_mod, "codex", "demo", "PROJ-5")
    call = started(fakes)
    assert kind(call) == "codex" and call[-1].startswith("Read your brief at ")  # Codex takes the prompt as its last argument
    note = note_of(sb)
    assert "switched from OpenCode to Codex" in note
    assert "## The end of OpenCode's session" in note and "screen of w1:p1\n> what next?" in note


def test_the_budget_keeps_the_newest_exchanges(sb, grove_mod, fakes, ticket):
    turns = [("user", "the first ask")]
    for i in range(40):
        turns += [("assistant", f"reply {i} " + "r" * 300), ("user", f"ask {i} " + "u" * 300)]
    transcript(sb, ticket, turns)
    switch(grove_mod, "claude", "demo", "PROJ-5", budget=3000)
    note = note_of(sb)
    talk = note.split("## The last exchanges")[1].split("## Still open")[0]
    assert len(talk) < 3600 and "ask 39 " in talk and "reply 0 " not in talk
    assert "earlier message(s) left out; the whole transcript is" in talk
    assert "> the first ask" in note  # how it began stays, however long the session
    assert "The user's last message, above, has no reply yet: start there." in note
    assert "from an earlier Claude Code session" in note  # the same kind: a fresh session


def test_a_worktree_with_no_workspace_gets_one_with_the_new_agent(sb, grove_mod, fakes, ticket):
    fakes.workspaces, fakes.panes = [], []
    transcript(sb, ticket, [("user", "go"), ("assistant", "went")])  # the folder's newest transcript
    switch(grove_mod, "opencode", "demo", "PROJ-5")
    assert [w["label"] for w in fakes.workspaces] == ["PROJ-5-Thing (demo)"]
    assert kind(started(fakes)) == "opencode"
    assert "**Claude Code:** went" in note_of(sb)


def test_run_from_the_old_agents_own_pane_it_closes_that_pane_last(sb, grove_mod, fakes, ticket, monkeypatch):
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    fakes.panes[0]["agent_status"] = "working"  # its own turn, running this: not refused
    monkeypatch.chdir(ticket)
    switch(grove_mod, "opencode")  # inside the worktree: no repo or folder
    herdr_calls = [c[1:3] for c in fakes.calls if c[0] == "herdr"]
    assert herdr_calls.index(("agent", "start")) < herdr_calls.index(("pane", "close"))
    assert fakes.calls[-1] == ("herdr", "pane", "close", "w1:p1")


def test_note_only_works_outside_herdr_and_switching_does_not(sb, grove_mod, fakes, ticket, monkeypatch, capsys):
    monkeypatch.delenv("HERDR_ENV")
    transcript(sb, ticket, [("user", "go"), ("assistant", "went")])
    with pytest.raises(grove_mod.Fail, match="through herdr: run it in a herdr pane"):
        switch(grove_mod, "opencode", "demo", "PROJ-5")
    switch(grove_mod, "opencode", "demo", "PROJ-5", note_only=True)
    out = capsys.readouterr().out
    assert "nothing stopped or started (--note-only)" in out and "Start OpenCode in" in out
    assert "**Claude Code:** went" in note_of(sb)
    assert not [c for c in fakes.calls if c[0] == "herdr"]
    assert grove_mod.recorded_agent(ticket) == "claude"


def test_handoff_agent_carries_the_conversation_to_the_other_machine(sb, repo, grove_mod):
    sb.grove("new-quick", "demo", "Feat")
    wt = sb.dev / "demo" / "quick-Feat"
    sb.commit(wt, {"feat.txt": "half\n"}, "Half of the feature")
    sb.git("push", "-q", "-u", "origin", "quick-Feat", cwd=wt)
    transcript(sb, wt, [("user", "Add the feature flag."), ("assistant", "Flag added. Which default, on or off?")])
    doc = json.loads(sb.grove("handoff", "demo", "quick-Feat", "--agent", "opencode", "--note", "Tests left", "--json").out)
    cmd = doc["command"]
    assert cmd[:cmd.index("--note")] == ["grove", "new-quick", "demo", "Feat", "--from-branch", "--agent", "opencode"]
    note = cmd[cmd.index("--note") + 1]
    assert note.startswith("Tests left\n\nUntil now Claude Code worked on this on the other machine")
    assert "> Add the feature flag." in note and "- Which default, on or off?" in note
    assert "the whole transcript is" not in note  # a path on this machine is no use there
    assert len(note) < grove_mod.HANDOFF_BUDGET + 1000
    r = sb.grove("handoff", "demo", "quick-Feat", "--agent", "opencode")
    assert shlex.join(cmd[:7]) in r.out
    r = sb.grove("handoff", "demo", "quick-Feat", "--agent", "nope", ok=False)
    assert 'grove knows claude, opencode, agy, codex' in r.out + r.err


# --- Windows, on any machine: the Windows code paths forced (ntpath, CRLF) ----------

def test_the_transcript_folder_of_a_windows_path(grove_mod):
    assert grove_mod.claude_project_folder(r"C:\dev\demo\PROJ-5-Thing") == "C--dev-demo-PROJ-5-Thing"
    assert grove_mod.claude_project_folder("/home/me/dev/demo/quick-X") == "-home-me-dev-demo-quick-X"


def test_a_windows_session_finds_its_transcript_by_folder(sb, grove_mod, monkeypatch, tmp_path):
    # Claude Code on Windows names the folder for C:\dev\...; grove looks it up by the same name.
    win = r"C:\dev\demo\PROJ-5-Thing"
    folder = sb.home / ".claude" / "projects" / "C--dev-demo-PROJ-5-Thing"
    folder.mkdir(parents=True)
    (folder / f"{SESSION}.jsonl").write_text("", encoding="utf-8")
    assert grove_mod.claude_transcript(grove_mod.Path(win), None) == folder / f"{SESSION}.jsonl"
    # CLAUDE_CONFIG_DIR wins over the home folder, as Claude Code's own.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert grove_mod.claude_transcript(grove_mod.Path(win), None) is None


def test_edited_files_from_windows_paths_are_relative_case_and_slash_insensitive(grove_mod):
    import ntpath
    root = r"C:\dev\demo\PROJ-5-Thing"
    files = [r"C:\dev\demo\PROJ-5-Thing\src\thing.py", r"c:/DEV/demo/proj-5-thing/README.md",
             r"C:\Users\me\notes.txt", r"C:\dev\demo\PROJ-5-Thing\src\thing.py"]
    assert grove_mod.edited_relative(files, root, ntpath) == ["src/thing.py", "README.md", r"C:\Users\me\notes.txt"]
    # A sibling worktree whose name starts the same is not inside.
    assert grove_mod.edited_relative([r"C:\dev\demo\PROJ-5-Thing2\x.py"], root, ntpath) == [r"C:\dev\demo\PROJ-5-Thing2\x.py"]


def test_a_crlf_transcript_reads_the_same(sb, grove_mod, tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_bytes(b'{"type": "user", "message": {"content": "go"}}\r\n'
                  b'{"type": "assistant", "message": {"content": [{"type": "text", "text": "went. Which one is next?"}]}}\r\n')
    conv = grove_mod.read_claude_conversation(t)
    assert conv["turns"] == [("user", "go"), ("assistant", "went. Which one is next?")]
    assert grove_mod.open_questions(conv["turns"]) == ["Which one is next?"]
