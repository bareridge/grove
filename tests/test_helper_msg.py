"""Messages between a leader and its helpers (grove_helper_msg), over the fake
herdr of test_helpers. The user's phone is a fake too: a socket that keeps what
grove notify would have sent."""
from __future__ import annotations

import json
import os
import socket
import tempfile
import threading

import pytest

import grove_helper_msg as mm
from test_helpers import LEADER, Fleet, grove_mod  # noqa: F401 - grove_mod is a fixture

HELPER = f"helper-{LEADER}"


def seen(text: str) -> str:
    """What the fake herdr records of a typed message. On Windows it is a .bat,
    and cmd.exe cuts an argument at its first newline; herdr.exe does not."""
    return text.split("\n")[0] if os.name == "nt" else text


class Msgs(Fleet):
    def __init__(self, sb):
        super().__init__(sb)
        sb.env["GROVE_HELPER_SETTLE"] = "0"

    def status(self, pane: str, status: str) -> None:
        s = self.herdr()
        next(p for p in s["panes"] if p["pane_id"] == pane)["agent_status"] = status
        self.save(s)

    def pane_of(self, name: str) -> str:
        s = self.herdr()
        tab = next(t["tab_id"] for t in s["tabs"] if t["label"] == f"{HELPER}.{name}")
        return next(p["pane_id"] for p in s["panes"] if p["tab_id"] == tab)

    def screen(self, pane: str, text: str | None) -> None:
        s = self.herdr()
        s.setdefault("screens", {}).pop(pane, None)
        if text is not None:
            s["screens"][pane] = text
        self.save(s)

    def typed(self, pane: str) -> list[str]:
        return [c[3] for c in self.calls("pane", "send-text") if c[2] == pane]

    def run(self) -> None:
        """The runner's look: from no pane of its own."""
        pane = self.sb.env.pop("HERDR_PANE_ID", None)
        try:
            self.sb.grove("queue", "run")
        finally:
            if pane:
                self.sb.env["HERDR_PANE_ID"] = pane

    def as_helper(self, name: str, *args: str, ok: bool = True):
        lead = self.sb.env["HERDR_PANE_ID"]
        self.sb.env.update(HERDR_PANE_ID=self.pane_of(name), GROVE_HELPER=f"{HELPER}.{name}")
        try:
            return self.helper(*args, ok=ok, cwd=self.tree(name))
        finally:
            self.sb.env["HERDR_PANE_ID"] = lead
            del self.sb.env["GROVE_HELPER"]

    def messages(self) -> list[dict]:
        return json.loads(self.helper("messages", "--json").out)["messages"]


@pytest.fixture
def team(sb):
    return Msgs(sb)


class Phone:
    def __init__(self, path: str):
        self.got: list[dict] = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while True:
            try:
                c, _ = self.server.accept()
            except OSError:
                return
            with c:
                self.got.append(json.loads(c.makefile("rb").readline()))
                c.sendall(b'{"ok": true, "id": "msg:1", "devices": 1}\n')


@pytest.fixture
def phone(team):
    if not hasattr(socket, "AF_UNIX") or os.name == "nt":
        pytest.skip("the fake phone is a Unix socket")
    with tempfile.TemporaryDirectory() as d:
        p = Phone(f"{d}/n.sock")
        team.sb.env["GROVE_NOTIFY_SOCKET"] = f"{d}/n.sock"
        yield p
        p.server.close()


def test_a_question_and_its_answer_wait_for_idle_and_are_typed_once(team):
    team.start("one")
    team.status("w1:p1", "working")  # the leader is busy: nothing is typed
    team.as_helper("one", "ask", "Which port?")
    one = team.pane_of("one")
    team.run()
    assert not team.typed("w1:p1") and team.messages()[0]["state"] == "waiting"

    team.status("w1:p1", "idle")
    team.run()
    team.run()
    [got] = team.typed("w1:p1")
    assert got.startswith(seen("[grove] Helper one asks:\nWhich port?")) and seen(mm.typed(team.messages()[0])) == got
    assert "grove helper answer one" in mm.typed(team.messages()[0])
    assert team.calls("pane", "send-keys")[-1][2:] == ["w1:p1", "Enter"]

    team.helper("answer", "one", "Port 80.")  # the helper is working: kept
    assert not team.typed(one)
    team.set_status("one", "idle")
    team.run()
    team.run()
    assert team.typed(one) == [seen("[grove] Your leader answers:\nPort 80.")]
    states = {m["kind"]: m["state"] for m in team.messages()}
    assert states["ask"] == "answered" and states["answer"] == "delivered"


def test_an_idle_receiver_gets_it_at_once(team):
    team.start("one")
    team.status("w1:p1", "idle")
    team.sb.env["HERDR_PANE_ID"] = "w1:p1"
    team.as_helper("one", "report", "Done: added the route.")
    assert team.typed("w1:p1") == [seen("[grove] Helper one reports:\nDone: added the route.")]


def test_never_into_a_prompt_or_a_draft(team):
    team.start("one")
    team.status("w1:p1", "blocked")
    team.as_helper("one", "report", "hello")
    team.run()
    assert not team.typed("w1:p1")
    team.status("w1:p1", "idle")
    team.screen("w1:p1", "❯\u00a0half a sentence of the user's")
    team.run()
    assert not team.typed("w1:p1")
    team.screen("w1:p1", None)
    team.run()
    assert len(team.typed("w1:p1")) == 1


def test_messages_survive_a_herdr_restart_and_a_renamed_workspace(team):
    team.start("one")
    team.status("w1:p1", "idle")
    team.screen("w1:p1", "❯ a draft")
    team.as_helper("one", "report", "after the restart")
    s = team.herdr()  # new ids, and the workspace has another name: only the folders tell
    s["workspaces"][0]["label"] = "renamed"
    s["screens"] = {}
    for p in s["panes"]:
        if p["pane_id"] == "w1:p1":
            p["pane_id"] = "w1:p9"
    team.save(s)
    team.run()
    team.run()
    assert len(team.typed("w1:p9")) == 1
    assert team.listed()["one"]["state"] == "working"  # found by its worktree
    team.helper("tell", "one", "carry on")
    team.set_status("one", "idle")
    team.run()
    assert team.typed(team.pane_of("one")) == [seen("[grove] Your leader says:\ncarry on")]


def test_one_receiver_that_cannot_take_its_message_holds_up_no_other(team):
    team.start("one")
    team.start("two")
    team.helper("tell", "one", "for one")
    team.helper("tell", "two", "for two")
    team.set_status("one", "blocked")
    team.set_status("two", "idle")
    team.run()
    assert not team.typed(team.pane_of("one")) and len(team.typed(team.pane_of("two"))) == 1


def test_an_unsure_send_is_said_as_such(team):
    team.start("one")
    team.status("w1:p1", "idle")
    s = team.herdr()
    s["lost_enter"] = True
    team.save(s)
    said = team.as_helper("one", "report", "x").text
    assert "may or may not have been typed" in said and "typed when" not in said


def test_a_grove_that_died_while_typing_does_not_type_again(team, phone):
    team.start("one")
    team.status("w1:p1", "working")
    team.as_helper("one", "report", "once only")
    path = team.sb.home / ".grove" / "helper-messages.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["messages"][0]["state"] = "sending"
    path.write_text(json.dumps(data), encoding="utf-8")
    team.status("w1:p1", "idle")
    team.run()
    team.run()
    assert not team.typed("w1:p1") and team.messages()[0]["state"] == "unsure"
    assert len([m for m in phone.got if "check a helper message" in m["title"]]) == 1


def test_a_helper_that_finishes_is_reported_once(team):
    team.start("one")
    team.sb.commit(team.tree("one"), {"one.txt": "1\n"})
    team.status("w1:p1", "idle")
    team.run()
    assert not team.typed("w1:p1")  # it is working
    team.set_status("one", "done")
    team.run()
    team.run()
    [got] = team.typed("w1:p1")
    assert "finished its turn without reporting" in got and "1 commit(s)" in got


def test_a_helper_that_reported_is_not_reported_again(team):
    team.start("one")
    team.status("w1:p1", "idle")
    team.as_helper("one", "report", "all done")
    team.set_status("one", "idle")
    team.run()
    assert len(team.typed("w1:p1")) == 1


def test_a_helpers_prompt_is_named_to_the_leader_and_nothing_is_typed_into_it(team):
    team.start("one")
    one = team.pane_of("one")
    team.status("w1:p1", "idle")
    team.set_status("one", "blocked")
    team.helper("tell", "one", "hurry")
    team.run()
    team.run()
    [got] = team.typed("w1:p1")
    assert "Helper one is waiting at a prompt" in got and "do not try" in got
    assert not team.typed(one) and not [c for c in team.calls("pane", "send-keys") if c[2] == one]
    assert "one waiting at a prompt" in team.sb.grove("board").out


def test_a_stopped_leader_and_an_unanswered_question_tell_the_user_once(team, phone):
    team.config(helperAnswerMinutes=1)
    team.start("one")
    team.status("w1:p1", "working")
    team.as_helper("one", "ask", "Which port?")
    path = team.sb.home / ".grove" / "helper-messages.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["messages"][0]["at"] -= 120
    path.write_text(json.dumps(data), encoding="utf-8")
    team.run()
    team.run()
    assert [m["title"] for m in phone.got] == [f"{LEADER}: a helper's question is unanswered"]
    assert "Which port?" in phone.got[0]["body"]

    s = team.herdr()
    s["panes"] = [p for p in s["panes"] if p["pane_id"] != "w1:p1"]
    team.save(s)
    team.run()
    team.run()
    assert [m["title"] for m in phone.got[1:]] == [f"{LEADER}: its agent has stopped"]


def die(team, name: str) -> None:
    s = team.herdr()
    gone = team.pane_of(name)
    s["panes"] = [p for p in s["panes"] if p["pane_id"] != gone]
    team.save(s)


@pytest.mark.parametrize("kind", ["ask", "report"])
def test_a_helper_that_dies_after_writing_is_reported_with_no_turn_open(team, kind):
    team.start("one")
    team.status("w1:p1", "idle")
    team.as_helper("one", kind, "so far")
    team.set_status("one", "idle")
    team.run()  # its turn ends: it said its piece, nothing more to tell
    assert len(team.typed("w1:p1")) == 1
    die(team, "one")
    team.run()
    team.run()
    [_, got] = team.typed("w1:p1")
    assert got.startswith("[grove] Helper one has stopped running")
    if kind == "ask":
        assert "Its unanswered question: so far" in team.messages()[-1]["text"]


@pytest.mark.parametrize("action", ["tell", "answer"])
def test_nothing_is_kept_for_a_helper_with_no_agent_unless_herdr_is_away(team, action):
    team.start("one")
    team.as_helper("one", "ask", "Which port?")
    die(team, "one")
    assert "no agent running" in team.helper(action, "one", "80", ok=False).text
    assert [m["kind"] for m in team.messages()] == ["ask"]
    s = team.herdr()
    s["down"] = True
    team.save(s)
    assert "kept" in team.helper(action, "one", "80").text


def test_a_leader_whose_first_helper_is_queued_is_briefed(team):
    team.config(helperLimits={"minFreeMemory": 0, "maxLoad": 0, "maxAgents": 1, "tasksMax": 0, "cpuPercent": 0})
    said = team.start("one").text
    assert "queued" in said and "# Leading helpers" in said
    assert "# Leading helpers" not in team.start("two").text


def test_a_tell_closes_a_question_the_leader_was_given(team):
    team.start("one")
    team.status("w1:p1", "working")
    team.as_helper("one", "ask", "Which port?")
    team.helper("tell", "one", "an aside")  # the question has not reached the leader: still open
    assert team.messages()[0]["state"] == "waiting"
    team.status("w1:p1", "idle")
    team.run()
    team.helper("tell", "one", "80")
    assert team.messages()[0]["state"] == "answered"


def test_the_runner_waits_to_send_a_notice_only_where_it_can(team, grove_mod, monkeypatch):
    team.start("one")
    team.status("w1:p1", "idle")
    team.as_helper("one", "report", "x")
    records = team.sb.home / ".grove" / "helpers.json"
    data = json.loads(records.read_text(encoding="utf-8"))
    data["helpers"][0].update(gone=True, closed=True)  # stopped, and no tab left to watch
    records.write_text(json.dumps(data), encoding="utf-8")
    path = team.sb.home / ".grove" / "helper-messages.json"
    msgs = json.loads(path.read_text(encoding="utf-8"))
    msgs["messages"][0]["state"] = "unsure"
    path.write_text(json.dumps(msgs), encoding="utf-8")
    notify = grove_mod.notify_module()
    monkeypatch.setattr(notify, "reachable", lambda path=None: False)
    assert not mm.waiting(grove_mod)
    monkeypatch.setattr(notify, "reachable", lambda path=None: True)
    assert mm.waiting(grove_mod)


def test_who_may_say_what(team):
    team.start("one")
    assert "Only a helper" in team.helper("ask", "hello", ok=False).text
    assert "cannot" in team.as_helper("one", "tell", "one", "x", ok=False).text
    assert "no open question" in team.helper("answer", "one", "x", ok=False).text
    assert "empty" in team.helper("tell", "one", "\x1b\x07", ok=False).text
    team.helper("stop", "one")
    assert "stopped" in team.helper("tell", "one", "x", ok=False).text


def test_the_record_stays_while_the_branch_does(team):
    team.start("one")
    team.helper("stop", "one")
    team.sb.git("worktree", "remove", "--force", str(team.tree("one")), cwd=team.base)
    assert team.listed()["one"]["state"] == "stopped"
    team.helper("remove", "one")
    assert team.listed() == {}


def test_without_helpers_nothing_is_written(team):
    team.sb.grove("queue", "run")
    team.sb.grove("board")
    assert not (team.sb.home / ".grove" / "helper-messages.json").exists() and not team.calls("pane", "read")


ESC = "\x1b["
RULE = "─" * 20


@pytest.mark.parametrize("agent,screen,empty", [
    ("claude", f"{RULE}\n❯\u00a0{ESC}0m{ESC}2mTry \"fix lint errors\"{ESC}0m\n{RULE}\n  auto mode on", True),
    ("claude", f"{RULE}\n❯\u00a0\n{RULE}", True),
    ("claude", f"{RULE}\n❯\u00a0half a draft\n{RULE}", False),
    ("claude", f"{RULE}\n❯\u00a0\n  second line\n{RULE}", False),
    ("claude", f"{ESC}38;2;177;185;249m❯ No, exit{ESC}0m\n   Yes, I trust this folder", False),
    ("claude", "a screen with no input box", False),
    ("claude", f"❯\u00a0{ESC}4:2munderlined draft{ESC}0m", False),
    ("claude", f"❯\u00a0{ESC}38:2::10:20:2mcoloured draft{ESC}0m", False),
    ("agy", f"> {ESC}38:5:8mplaceholder{ESC}0m", True),
    ("codex", f"› {ESC}2m{ESC}38;5;6mdim and coloured{ESC}0m\n\n", True),
    ("agy", f"{ESC}38;5;12m>{ESC}0m {ESC}38;5;8mAuto mode: edits{ESC}0m\n{RULE}\n? for shortcuts", True),
    ("agy", f"{ESC}38;5;12m>{ESC}0m half a draft\n{RULE}", False),
    ("codex", f"› {ESC}2mAsk Codex to do anything{ESC}0m\n\n  100% context left", True),
    ("codex", "› fix the\n\n  100% context left", False),
    ("codex", f"{ESC}2m> 1. Sign in with ChatGPT{ESC}0m", False),
    ("opencode", " ┃\n ┃  Ask anything… \"Fix a TODO\"\n ┃\n ┃  Build auto · Big Pickle\n ╹▀▀▀", True),
    ("opencode", " ┃\n ┃  \n ┃\n ┃  Build · Big Pickle\n ╹▀▀▀", True),
    ("opencode", " ┃\n ┃  half a draft\n ┃\n ┃  Build · Big Pickle\n ╹▀▀▀", False),
    ("pi", "> ", False),
])
def test_the_input_box(agent, screen, empty):
    assert mm.box_empty(agent, screen) is empty
