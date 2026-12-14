"""Balancing new work: grove load, config.json's maxAgents / minFreeMemory, the
queue a full machine keeps (grove queue), and --machine auto / <name> starting
on a linked machine with room (a FakeBridge from test_peers answers for it)."""
from __future__ import annotations

import asyncio
import json
import sys

import pytest

from conftest import CHECKOUT
from test_peers import FakeBridge  # noqa: F401

sys.path.insert(0, str(CHECKOUT))
import grove_peers as gp  # noqa: E402


def limits(sb, **kw) -> None:
    (sb.tool / "config.json").write_text(json.dumps(kw), encoding="utf-8")


@pytest.fixture(autouse=True)
def no_runner(sb):
    sb.env["GROVE_QUEUE_NO_RUNNER"] = "1"  # a queued start launches no background runner in a test


def worktree(sb, name: str):
    return sb.dev / "demo" / name


def test_load_reports_memory_agents_cpu_and_whether_there_is_room(sb, repo):
    doc = json.loads(sb.grove("load", "--json").out)
    assert doc["version"] == 1 and doc["room"] is True and doc["why"] == ""
    assert doc["freeMemoryMB"] > 0 and doc["totalMemoryMB"] >= doc["freeMemoryMB"] and doc["cores"] >= 1
    assert doc["agents"] == 0 and doc["maxAgents"] is None and doc["minFreeMemory"] is None
    limits(sb, maxAgents=0)
    doc = json.loads(sb.grove("load", "--json").out)
    assert doc["room"] is False and "maxAgents is 0" in doc["why"]
    limits(sb, minFreeMemory=10 ** 9)
    assert "minFreeMemory is" in json.loads(sb.grove("load", "--json").out)["why"]
    assert "room" in sb.grove("load").out
    assert json.loads(sb.grove("board", "--json", "--local").out)["load"]["version"] == 1


def test_limits_must_be_whole_numbers(sb, repo):
    limits(sb, maxAgents="many")
    assert '"maxAgents" is a whole number' in sb.grove("load", ok=False).text


def test_a_start_on_a_full_machine_waits_and_starts_when_there_is_room(sb, repo):
    limits(sb, maxAgents=0)
    out = sb.grove("new-quick", "demo", "Waits").out
    assert "queued as #1" in out and not worktree(sb, "quick-Waits").exists()
    listed = json.loads(sb.grove("queue", "--json").out)
    assert [i["argv"] for i in listed["items"]] == [["new-quick", "demo", "Waits"]]
    assert "new-quick demo Waits" in sb.grove("queue").out
    assert "No room here" in sb.grove("queue", "run").text and not worktree(sb, "quick-Waits").exists()

    limits(sb, maxAgents=5)
    assert "#1 started" in sb.grove("queue", "run").text
    assert worktree(sb, "quick-Waits").is_dir()
    assert "Nothing is waiting" in sb.grove("queue").out


def test_now_starts_whatever_the_load_and_the_queue_can_be_edited(sb, repo):
    limits(sb, maxAgents=0)
    sb.grove("new-quick", "demo", "Urgent", "--now")
    assert worktree(sb, "quick-Urgent").is_dir() and not json.loads(sb.grove("queue", "--json").out)["items"]
    sb.grove("new-quick", "demo", "One"); sb.grove("new-quick", "demo", "Two", "--base", "main")
    items = json.loads(sb.grove("queue", "--json").out)["items"]
    assert [i["id"] for i in items] == [1, 2] and items[1]["argv"][-2:] == ["--base", "main"]
    sb.grove("queue", "remove", "1")
    assert [i["id"] for i in json.loads(sb.grove("queue", "--json").out)["items"]] == [2]
    assert "Nothing in the queue is #9" in sb.grove("queue", "remove", "9", ok=False).text
    sb.grove("queue", "clear")
    assert json.loads(sb.grove("queue", "--json").out)["items"] == []


def test_a_queued_start_that_fails_stays_listed_with_why(sb, repo):
    limits(sb, maxAgents=0)
    sb.grove("new-quick", "demo", "Dup")
    sb.grove("new-quick", "demo", "Dup", "--now")  # the worktree exists when the queue gets to it
    limits(sb, maxAgents=5)
    assert "could not start" in sb.grove("queue", "run").text
    assert "FAILED" in sb.grove("queue").out


def test_machine_names_this_one_or_a_linked_one(sb, repo):
    limits(sb)
    sb.grove("new-quick", "demo", "Here", "--machine", "here")
    assert worktree(sb, "quick-Here").is_dir()
    assert 'No linked machine is called "Nowhere"' in sb.grove("new-quick", "demo", "X", "--machine", "Nowhere", ok=False).text
    sb.grove("new-quick", "demo", "Auto", "--machine", "auto")  # no linked machine, room here
    assert worktree(sb, "quick-Auto").is_dir()
    limits(sb, maxAgents=0)
    assert "queued" in sb.grove("new-quick", "demo", "Full", "--machine", "auto").out  # nobody has room: it waits here


# --- the linked machines ---------------------------------------------------------------

def load(free: int, room: bool = True, **kw) -> dict:
    return {"version": 1, "machine": "X", "freeMemoryMB": free, "totalMemoryMB": 8000, "agents": 2, "room": room, "why": "" if room else "full", **kw}


def run_start(bridges: list[tuple[str, FakeBridge]], require_room: bool = True):
    async def go():
        for _, b in bridges:
            await b.start()
        try:
            peers = [gp.Peer(name=n, url=b.url) for n, b in bridges]
            return await gp.start_where(peers, "new-quick", {"repo": "app", "name": "Thing"}, require_room=require_room)
        finally:
            for _, b in bridges:
                await b.stop()
    return asyncio.run(go())


def test_auto_picks_the_linked_machine_with_room_and_most_memory():
    small, big, full = FakeBridge(load=load(2000)), FakeBridge(load=load(5000)), FakeBridge(load=load(7000, room=False))
    where, out = run_start([("Small", small), ("Big", big), ("Full", full)])
    assert where == "Big" and out == "did new-quick"
    assert big.sent("grove.do")[0]["action"] == "new-quick" and big.sent("grove.do")[0]["name"] == "Thing"
    assert not small.sent("grove.do") and not full.sent("grove.do")


def test_auto_says_when_no_machine_has_room_and_a_named_one_queues_there():
    where, why = run_start([("Full", FakeBridge(load=load(7000, room=False)))])
    assert where is None and "Full is full" in why
    full = FakeBridge(load=load(7000, room=False))
    assert run_start([("Full", full)], require_room=False)[0] == "Full" and full.sent("grove.do")


def test_a_machine_that_reports_no_load_counts_as_having_room_and_a_refusal_is_said():
    assert run_start([("Old", FakeBridge())])[0] == "Old"
    where, why = run_start([("Lab", FakeBridge(load=load(3000), results={"new-quick": (False, "no such repo")}))])
    assert where is None and "Lab: no such repo" in why


# --- opt-in and fail-safe (GH-47) ---------------------------------------------
# A start with no --machine and neither limit set is the start grove always made:
# it measures nothing, so it needs neither psutil nor herdr. With a limit set, a
# load that cannot be measured starts here as before, and a malformed limit is a
# warning, ignored: nothing the balancing adds can stop a start.

NO_PSUTIL = """
import sys
sys.modules["psutil"] = None  # import psutil fails, and importlib.util.find_spec("psutil") is None
"""

HERDR_LOGS = r'''
import pathlib, sys
here = pathlib.Path(__file__).resolve().parent
with open(here / "herdr-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
print("this is not JSON")
'''


def hide_psutil(sb) -> None:
    """grove in this sandbox runs as on a machine without psutil."""
    site = sb.root / "nopsutil"
    site.mkdir(exist_ok=True)
    (site / "sitecustomize.py").write_text(NO_PSUTIL, encoding="utf-8")
    sb.env["PYTHONPATH"] = str(site)


def broken_herdr(sb) -> None:
    """A herdr on PATH that logs each call and answers garbage."""
    sb._stub("herdr", HERDR_LOGS)


def test_psutil_really_is_hidden(sb, repo):
    hide_psutil(sb)
    assert "needs psutil" in sb.grove("load", ok=False).text


def test_a_plain_start_measures_nothing(sb, repo):
    broken_herdr(sb)
    out = sb.grove("new-quick", "demo", "Plain").text
    assert worktree(sb, "quick-Plain").exists() and "queued" not in out and "Load not measured" not in out
    assert sb.calls("herdr") == []  # not even one herdr read for the load


def test_a_plain_start_works_without_psutil(sb, repo):
    hide_psutil(sb)
    out = sb.grove("new-quick", "demo", "NoPsutil").text
    assert worktree(sb, "quick-NoPsutil").exists() and "psutil" not in out


def test_with_limits_and_no_psutil_it_starts_here_with_a_note(sb, repo):
    hide_psutil(sb)
    limits(sb, maxAgents=0)
    out = sb.grove("new-quick", "demo", "Unmeasured").text
    assert worktree(sb, "quick-Unmeasured").exists() and "Load not measured" in out and "queued" not in out


def test_with_machine_auto_and_no_psutil_it_starts_here(sb, repo):
    hide_psutil(sb)
    out = sb.grove("new-quick", "demo", "AutoHere", "--machine", "auto").text
    assert worktree(sb, "quick-AutoHere").exists() and "queued" not in out


def test_with_limits_and_herdr_unreadable_it_still_measures_memory(sb, repo):
    broken_herdr(sb)
    limits(sb, maxAgents=5)
    sb.grove("new-quick", "demo", "BadHerdr")
    assert worktree(sb, "quick-BadHerdr").exists()


def test_a_malformed_limit_is_a_warning_and_the_start_goes_on(sb, repo):
    limits(sb, maxAgents="many", minFreeMemory=-1)
    r = sb.grove("new-quick", "demo", "Typo")
    assert worktree(sb, "quick-Typo").exists() and "queued" not in r.out
    assert '"maxAgents" is a whole number' in r.text and "ignored" in r.text


def test_board_json_without_psutil_has_no_load_and_parses(sb, repo):
    hide_psutil(sb)
    r = sb.grove("board", "--json", "--local")
    doc = json.loads(r.out)
    assert doc["load"] is None and "grove" in doc
    assert "psutil" not in r.err and "load" not in r.err.lower()  # nothing new said: stderr as before "load" existed


HERDR_EMPTY = r'''
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
with open(here / "herdr-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
print(json.dumps({"result": {"snapshot": {"workspaces": [], "tabs": [], "panes": []}}}))
'''


def test_board_json_reads_herdr_once_for_the_board_and_its_load(sb, repo):
    sb._stub("herdr", HERDR_EMPTY)
    doc = json.loads(sb.grove("board", "--json", "--local").out)
    assert doc["load"]["agentsRead"] is True
    assert [c for c in sb.calls("herdr") if "snapshot" in c] == ["api snapshot"]


def test_an_unreadable_config_fails_a_start_as_it_always_did(sb, repo):
    (sb.tool / "config.json").write_text("{not json", encoding="utf-8")
    r = sb.grove("new-quick", "demo", "Broken", ok=False)
    assert r.code == 1 and "config.json could not be read" in r.text
    assert "queued" not in r.text and "Load not measured" not in r.text and "WARNING" not in r.text
