"""Helpers with Antigravity (GH-266): the cap from inside a user namespace, what
agy's sandbox prompts for, a permission prompt herdr reads as idle, and its last message."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

import grove_helper_msg as mm
import grove_helpers as gh
from test_helper_msg import HELPER, Msgs
from test_helpers import grove_mod  # noqa: F401 - grove_mod is a fixture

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
