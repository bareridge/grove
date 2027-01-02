"""Helpers with Antigravity (GH-266): the cap from inside a user namespace, what
agy's sandbox prompts for, a permission prompt herdr reads as idle, and its last message."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

import grove_helper_msg as mm
import grove_helpers as gh
from test_helper_msg import HELPER, Msgs
from test_helpers import FAKE_HERDR, grove_mod  # noqa: F401 - grove_mod is a fixture

# The bottom of agy 1.6.4's screens with a status line under its footer.
RULE = "─" * 60
STATUS = "Model · 5h 3% · weekly 1%"
DIALOG = ("Command\n" + RULE + "\nRequesting permission for:\n   date\n\nRun this command?\n> 1. Yes, run command\n  2. No, cancel\n\n"
          "  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command\n"
          "esc to cancel                    auto · Gemini · high\n" + STATUS)
QUESTION = "Which one?\n> 1. Left\n  2. Right\n  ↑/↓ Navigate · enter Select · esc Skip\nesc to cancel\n" + STATUS
WORKING = f"some streamed text\n{RULE}\n>\n{RULE}\nesc to cancel            auto · Gemini · high\n{STATUS}"
AT_REST = f"done\n{RULE}\n>\n{RULE}\n? for shortcuts          auto · Gemini · high\n{STATUS}"
SESSION = "11111111-2222-3333-4444-555555555555"


@pytest.mark.parametrize("screen,shows", [(DIALOG, "blocked"), (QUESTION, "blocked"), (WORKING, "working"), (AT_REST, ""),
                                          ("", ""), (DIALOG + "\n" + "later output\n" * 3 + AT_REST, "")])
def test_what_an_agy_screen_shows(screen, shows):
    assert mm.agy_shows(screen) == shows


@pytest.fixture
def team(sb):
    return Msgs(sb)


def led_by(team, kind: str) -> None:
    s = team.herdr()
    s["panes"][0]["agent"] = kind
    team.save(s)


def at(team, name: str, status: str, screen: str | None) -> str:
    pane = team.pane_of(name)
    team.status(pane, status)
    team.screen(pane, screen)
    return pane


def of_kind(team, kind: str) -> list[dict]:
    return [m for m in team.messages() if m["kind"] == kind]


@pytest.mark.parametrize("kind,status,screen", [("agy", "idle", DIALOG), ("agy", "done", QUESTION), ("claude", "blocked", None),
                                                ("codex", "blocked", None), ("opencode", "blocked", None)])
def test_a_helper_at_a_prompt_is_named_once_and_not_as_finished(team, kind, status, screen):
    led_by(team, kind)
    team.start("one")
    one = at(team, "one", status, screen)
    for _ in range(3):
        team.run()
    assert len(of_kind(team, "permission")) == 1 and not of_kind(team, "done")
    assert team.listed()["one"]["state"] == "blocked" and not team.typed(one)


def test_an_agy_turn_behind_a_status_line_is_not_over(team):
    led_by(team, "agy")
    team.start("one")
    team.status("w1:p1", "working")
    one = at(team, "one", "idle", WORKING)
    team.run()
    team.run()
    assert not of_kind(team, "done") and team.listed()["one"]["state"] == "working"
    team.helper("tell", "one", "also the docs")
    assert not team.typed(one)


def test_an_agy_helpers_last_message_is_passed_on(team):
    led_by(team, "agy")
    team.start("one")
    team.status("w1:p1", "working")
    logs = team.sb.home / ".gemini" / "antigravity-cli" / "brain" / SESSION / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    rows = [{"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "the brief"},
            {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Added the route; tests pass."},
            {"source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": []},
            {"source": "MODEL", "type": "GENERIC", "content": "a command's output"}]
    (logs / "transcript.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    pane = at(team, "one", "idle", AT_REST)
    s = team.herdr()
    next(p for p in s["panes"] if p["pane_id"] == pane)["agent_session"] = {"kind": "id", "value": SESSION}
    team.save(s)
    team.run()
    team.run()
    [done] = of_kind(team, "done")
    assert "Its last message:\nAdded the route; tests pass." in done["text"]


@pytest.mark.parametrize("kind,says,never", [
    ("claude", "say the same in your last message and stop: your leader gets it", "Antigravity"),
    ("agy", "grove passes your last message to your leader", "grove helper report \""),
    ("codex", "looks in your tab", "your leader gets it")])
def test_the_brief_promises_only_what_grove_can_do(team, kind, says, never):
    led_by(team, kind)
    team.start("one")
    brief = (team.sb.home / ".grove" / "briefs" / f"demo-{HELPER}.one.md").read_text(encoding="utf-8")
    assert says in brief and never not in brief
    assert ("sandbox" in mm.leader_text({"leader": "x", "agent": kind})) is (kind == "agy")


linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux's /proc")


def test_the_sandbox_is_given_nothing_and_the_brief_says_what_prompts(team):
    led_by(team, "agy")
    team.start("one")
    [call] = team.calls("agent", "start")
    assert not {"--add-dir", "--settings", "--dangerously-skip-permissions"} & set(call)
    brief = (team.sb.home / ".grove" / "briefs" / f"demo-{HELPER}.one.md").read_text(encoding="utf-8")
    assert "cannot run git or grove" in brief


def test_helper_worktrees_stay_fenced_from_add_dir_on_every_launch_path(team, grove_mod):
    """Per PR #267 / GH-266, helper worktrees never receive --add-dir for shared .git data,
    even if passed directly to agy_worktree_git_dir or agent_command (including subdirs/symlinks)
    or when relaunched with --continue."""
    led_by(team, "agy")
    team.start("one")
    helper_wt = team.tree("one")
    sub = helper_wt / "nested"
    sub.mkdir()
    assert grove_mod.agy_worktree_git_dir(helper_wt) is None
    assert grove_mod.agy_worktree_git_dir(sub) is None
    assert "--add-dir" not in grove_mod.agent_command("agy", None, "go", path=helper_wt)[0]
    assert "--add-dir" not in grove_mod.agent_command("agy", None, None, "auto", ["--continue"], path=helper_wt)[0]
    if hasattr(Path, "symlink_to"):
        link = team.sb.root / "alias-to-helper"
        try:
            link.symlink_to(helper_wt)
        except OSError:
            pass
        else:
            assert grove_mod.agy_worktree_git_dir(link) is None


def test_review_checkouts_stay_fenced_from_add_dir_on_every_launch_path(sb, repo, grove_mod):
    """Review checkouts (review-PR<N>) are read-only and untrusted, so they never receive
    --add-dir for shared .git data (including subdirectories, symlinks, or --continue)."""
    review_wt = sb.dev / "demo" / "review-PR42"
    sb.git("worktree", "add", "--detach", str(review_wt), "HEAD", cwd=sb.dev / "demo" / "main")
    sub = review_wt / "nested"
    sub.mkdir()
    assert grove_mod.agy_worktree_git_dir(review_wt) is None
    assert grove_mod.agy_worktree_git_dir(sub) is None
    assert "--add-dir" not in grove_mod.agent_command("agy", None, "go", path=review_wt)[0]
    assert "--add-dir" not in grove_mod.agent_command("agy", None, "go", path=sub)[0]
    assert "--add-dir" not in grove_mod.agent_command("agy", None, None, "auto", ["--continue"], path=review_wt)[0]
    if hasattr(Path, "symlink_to"):
        link = sb.root / "alias-to-review"
        try:
            link.symlink_to(review_wt)
        except OSError:
            pass
        else:
            assert grove_mod.agy_worktree_git_dir(link) is None


@linux
@pytest.mark.parametrize("program,why", [("bash", "did not move into the scope"), ("sleep", "not one grove moves")])
def test_the_cap_reads_a_shell_whose_exe_link_is_hidden(grove_mod, monkeypatch, program, why):
    """As inside a user namespace, where the link of a process outside it cannot be read."""
    shell = subprocess.Popen([program, "-c", "read x"] if program == "bash" else [program, "30"], stdin=subprocess.PIPE)
    try:
        def hidden(path, *a, **k):
            raise PermissionError(13, "Permission denied", str(path))

        ran = []

        def herdr(*args, **k):
            ran.append(args)
            return {"process_info": {"shell_pid": shell.pid}}

        monkeypatch.setattr(gh.os, "readlink", hidden)
        monkeypatch.setattr(gh, "CAP_WAIT", 0.0)
        monkeypatch.setattr(gh.shutil, "which", lambda name: name)
        monkeypatch.setattr(gh.subprocess, "run", lambda *a, **k: gh.subprocess.CompletedProcess(a, 0, "", ""))
        monkeypatch.setattr(grove_mod, "herdr", herdr)
        assert why in gh.cap_pane(grove_mod, "p", "f", {"tasksMax": 10, "cpuPercent": 0})
        moved = [a[3] for a in ran if a[:2] == ("pane", "run")]
        assert bool(moved) is (program == "bash") and all(m.endswith("-- bash -i") for m in moved)
    finally:
        shell.kill()
        shell.wait()


# --- GH-268 ---------------------------------------------------------------------

PICK = "> 1. Left\n  2. Right\n  ↑/↓ Navigate · enter Select\nesc to cancel\n" + STATUS
SLASH = f"{RULE}\n> /mo\n{RULE}\n  /model\n  ↑/↓ Navigate · enter Select · tab Complete\n{STATUS}"


def test_a_pick_dialog_is_a_prompt_and_the_slash_menu_is_not():
    assert mm.agy_shows(PICK) == "blocked" and mm.agy_shows(SLASH) == ""


@pytest.mark.parametrize("agent,shows", [("agy", "blocked"), ("claude", "idle")])
def test_an_ordinary_tasks_pane_at_a_hidden_dialog_needs_the_user(team, agent, shows):
    led_by(team, agent)
    team.status("w1:p1", "idle")
    team.screen("w1:p1", DIALOG)
    [row] = json.loads(team.sb.grove("board", "--json", "--local").out)["rows"]
    assert row["agent_top"] == shows


def finish_with(team, said: str) -> None:
    """The helper's turn ends on these words."""
    logs = team.sb.home / ".gemini" / "antigravity-cli" / "brain" / SESSION / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "transcript.jsonl").write_text(json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": said}), encoding="utf-8")
    pane = at(team, "one", "idle", AT_REST)
    s = team.herdr()
    next(p for p in s["panes"] if p["pane_id"] == pane)["agent_session"] = {"kind": "id", "value": SESSION}
    team.save(s)
    team.run()
    team.run()


@pytest.mark.parametrize("said", ["QUESTION: tabs or spaces", "**Question:** which port\n\nBoth work.", "Done half.\nShall I go on?"])
def test_an_agy_helper_that_asked_is_kept_until_it_is_answered(team, said):
    led_by(team, "agy")
    team.start("one")
    team.status("w1:p1", "working")
    team.sb.commit(team.tree("one"), {"one.txt": "1\n"})
    finish_with(team, said)
    [ask] = of_kind(team, "ask")
    assert ask["text"].startswith(said) and not of_kind(team, "done")
    team.helper("merge", "one")
    team.run()
    assert team.tree("one").is_dir()
    [row] = json.loads(team.sb.grove("board", "--json", "--local").out)["rows"]
    assert row["helpers"][0]["stage"] == "waiting_leader"
    team.helper("answer", "one", "spaces")
    assert of_kind(team, "ask")[0]["state"] == "answered"


def test_an_agy_report_is_not_called_a_missing_one(team):
    led_by(team, "agy")
    team.start("one")
    team.status("w1:p1", "working")
    finish_with(team, "Added the route. Tests pass.")
    [done] = of_kind(team, "done")
    assert done["text"].startswith("has finished its turn. ") and "without reporting" not in done["text"]
    assert not of_kind(team, "ask")
    brief = (team.sb.home / ".grove" / "briefs" / f"demo-{HELPER}.one.md").read_text(encoding="utf-8")
    assert "QUESTION:" in brief and "before you merge" in mm.leader_text({"leader": "x", "agent": "agy"})


def test_an_agy_helper_that_shows_no_start_is_typed_its_brief_once(team):
    led_by(team, "agy")
    stub = FAKE_HERDR.replace('option("--kind"), "working"', 'option("--kind"), "idle"').replace('"\\u276f\\u00a0\\x1b[2mTry something\\x1b[0m"', '">"')
    assert stub.count('"idle"') and '">"' in stub
    team.sb._stub("herdr", stub)
    team.start("one")
    [typed] = team.typed(team.pane_of("one"))
    assert typed.startswith("Read your brief at ")


LOST = {"pane_id": "p", "agent": "agy", "agent_status": "idle"}


@pytest.mark.parametrize("pane,box,transcript,typed", [
    (LOST, ">", "", 1),
    (LOST, ">", "another prompt", 1),
    (LOST, ">", "Read your brief.", 0),
    ({**LOST, "agent_session": {"kind": "id", "value": SESSION}}, ">", "", 0),
    ({**LOST, "agent_status": "blocked"}, ">", "", 0),
    ({**LOST, "agent_status": "working"}, ">", "", 0),
    (LOST, "> half a sentence of the user's", "", 0),
    (LOST, DIALOG, "", 0)])
def test_the_prompt_is_typed_only_when_nothing_shows_it_arrived(grove_mod, monkeypatch, tmp_path, pane, box, transcript, typed):
    sent = []
    h = grove_mod.sibling_module("grove_helper_msg")
    monkeypatch.setattr(grove_mod, "sibling_module", lambda name: h)
    monkeypatch.setattr(h, "screen_of", lambda g, p: box)
    monkeypatch.setattr(h, "send", lambda g, p, text: sent.append(text) or "delivered")
    monkeypatch.setattr(grove_mod, "herdr_snapshot", lambda: {"panes": [pane]})
    monkeypatch.setattr(grove_mod, "agy_state_roots", lambda: [tmp_path])
    since = time.time()
    if transcript:
        logs = tmp_path / "brain" / SESSION / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        (logs / "transcript.jsonl").write_text(json.dumps({"type": "USER_INPUT", "content": f"<USER_REQUEST>\n{transcript}\n"}), encoding="utf-8")
    grove_mod.agy_begin("p", ["-i", "Read your brief."], since)
    assert sent == ["Read your brief."] * typed


def test_a_prompt_of_several_lines_is_typed_as_a_file_to_read(grove_mod, monkeypatch, tmp_path):
    sent = []
    h = grove_mod.sibling_module("grove_helper_msg")
    monkeypatch.setattr(grove_mod, "sibling_module", lambda name: h)
    monkeypatch.setattr(h, "screen_of", lambda g, p: ">")
    monkeypatch.setattr(h, "send", lambda g, p, text: sent.append(text) or "delivered")
    monkeypatch.setattr(grove_mod, "herdr_snapshot", lambda: {"panes": [LOST]})
    monkeypatch.setattr(grove_mod, "agy_state_roots", lambda: [tmp_path])
    grove_mod.agy_begin("p", ["-i", "one\ntwo"], time.time())
    [text] = sent
    assert "\n" not in text and "one\ntwo" in Path(text.split(" at ")[1].rsplit(" and ", 1)[0]).read_text(encoding="utf-8")


def ended(team, kind: str = "agy") -> None:
    """A helper's turn ended without a report or anything that reads as a question."""
    led_by(team, kind)
    team.start("one")
    team.status("w1:p1", "working")
    if kind == "agy":
        finish_with(team, "I need the port number.")
    else:
        at(team, "one", "idle", None)
        team.run()
        team.run()


def leader_hears(team, kind: str = "agy") -> None:
    team.status("w1:p1", "idle")
    team.screen("w1:p1", ">" if kind == "agy" else None)
    team.run()
    assert of_kind(team, "done")[0]["state"] == "delivered"
    team.status("w1:p1", "working")


def test_an_agy_helpers_turn_end_can_be_answered_once(team):
    ended(team)
    leader_hears(team)
    team.helper("answer", "one", "Port 80.")
    assert "helper answer one" in of_kind(team, "done")[0]["text"]
    assert [m["text"] for m in of_kind(team, "answer")] == ["Port 80."]
    assert "no open question" in team.helper("answer", "one", "again", ok=False).text


@pytest.mark.parametrize("case", ["claude", "not delivered", "told since", "a later message", "agent gone"])
def test_answer_stays_refused_otherwise(team, case):
    kind = "claude" if case == "claude" else "agy"
    ended(team, kind)
    if case != "not delivered":
        leader_hears(team, kind)
    if case == "told since":
        team.helper("tell", "one", "carry on")
    elif case == "a later message":
        team.status(team.pane_of("one"), "blocked")
        team.run()
    elif case == "agent gone":
        s = team.herdr()
        next(p for p in s["panes"] if p["pane_id"] == team.pane_of("one")).pop("agent")
        team.save(s)
    assert "no open question" in team.helper("answer", "one", "Port 80.", ok=False).text
    assert not of_kind(team, "answer")
