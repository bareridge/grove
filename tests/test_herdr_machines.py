"""Linked machines in herdr's sidebar: grove machine list says whether each is
saved in herdr (herdr machine list --json), grove open --machine focuses the
worktree's workspace there, and a herdr without `machine` changes nothing.
The herdr is a stub; nothing reaches another machine, and herdr machine add is
never run (it may ask for an SSH login)."""
from __future__ import annotations

import json

from test_board import grove_mod  # noqa: F401 (fixture)

FAKE = r'''
import json, os, sys
a = sys.argv[1:]
here = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(here, "herdr-calls.log"), "a").write(" ".join(a) + "\n")
if a[:2] == ["machine", "list"]:
    if os.path.exists(os.path.join(here, "no-machine")):
        print("error: unrecognized subcommand 'machine'", file=sys.stderr); sys.exit(2)
    print(json.dumps([{"id": "m1", "label": "Lab"}]))
elif a[:3] == ["--machine", "Lab", "workspace"] and a[3] == "list":
    print(json.dumps({"result": {"workspaces": [{"workspace_id": "w7", "label": "GH-12-Widget (app)"}]}}))
elif a[:4] == ["--machine", "Lab", "workspace", "focus"]:
    print(json.dumps({"result": {}}))
else:
    print(json.dumps({"error": {"code": "x", "message": " ".join(a)}}), file=sys.stderr); sys.exit(1)
'''


def setup(sb, peers=("Lab", "Desk")):
    sb._stub("herdr", FAKE)
    f = sb.root / "peers.json"
    f.write_text(json.dumps({"peers": [{"name": n, "url": f"wss://{n.lower()}.invalid/ws", "enabled": False} for n in peers]}))
    sb.env.update({"GROVE_PEERS": str(f), "HERDR_ENV": "1"})


def test_machine_list_says_which_are_in_herdrs_sidebar(sb):
    setup(sb)
    out = sb.grove("machine", "list").out
    lab = next(l for l in out.splitlines() if l.startswith("Lab"))
    desk = next(l for l in out.splitlines() if l.startswith("Desk"))
    assert lab.endswith("in herdr's sidebar") and desk.endswith("not in herdr's sidebar")


def test_machine_list_is_as_before_without_herdr_machine(sb):
    setup(sb)
    (sb.bin / "no-machine").write_text("")
    out = sb.grove("machine", "list").out
    assert "herdr" not in out


def test_open_machine_focuses_the_workspace_there(sb):
    setup(sb)
    r = sb.grove("open", "--machine", "lab", "app", "GH-12-Widget")
    assert 'Focused "GH-12-Widget (app)" on Lab' in r.out
    assert "--machine Lab workspace focus w7" in (sb.bin / "herdr-calls.log").read_text()


def test_open_machine_says_what_is_missing(sb):
    setup(sb)
    r = sb.grove("open", "--machine", "Desk", "app", "GH-12-Widget", ok=False)
    assert "not in herdr's sidebar" in r.text
    r = sb.grove("open", "--machine", "Lab", "app", "GH-99-Other", ok=False)
    assert "No workspace" in r.text


def test_open_machine_no_focus_leaves_the_workspace_as_it_is(sb):
    setup(sb)
    r = sb.grove("open", "--machine", "Lab", "app", "GH-12-Widget", "--no-focus")
    assert "left as it is" in r.out
    assert "focus" not in (sb.bin / "herdr-calls.log").read_text().replace("--no-focus", "")


def test_machine_list_asks_herdr_for_its_machines_once(sb):
    setup(sb)
    sb.grove("machine", "list")
    assert (sb.bin / "herdr-calls.log").read_text().count("machine list") == 1


def test_closing_the_sidebar_prompt_is_a_no(grove_mod, monkeypatch):
    class Tty:
        def isatty(self):
            return True

    def eof(prompt=""):
        raise EOFError

    monkeypatch.setattr(grove_mod, "herdr_machines", lambda: [])
    monkeypatch.setattr(grove_mod.sys, "stdin", Tty())
    monkeypatch.setattr(grove_mod.sys, "stdout", Tty())
    monkeypatch.setattr("builtins.input", eof)
    grove_mod.offer_herdr_machine("Lab", "lab.example.invalid")  # returns, no traceback
