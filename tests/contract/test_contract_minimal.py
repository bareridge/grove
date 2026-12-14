"""No new requirement: with no bridge, no Bun, no psutil, no herdr and no
network, every command that worked before still works. psutil is needed
where it was before (holders, and what stops processes) and herdr inside
herdr only; nothing else may start to need either, nor Bun, a bridge or the
network.

hide() makes shutil.which miss a tool and psutil unimportable; no_network()
refuses every connection off this machine (userspace.py). Jira credentials
are unset here, as on a machine with no network they would be useless; gh is
the sandbox's stub, which answers locally.
"""
from __future__ import annotations

import json

import pytest

from userspace import Contract, cs  # noqa: F401

MINIMAL = ("psutil", "herdr", "bun", "grove-bridge", "node", "npx")


def bare(cs: Contract) -> None:
    cs.hide(*MINIMAL)
    cs.no_network()


def day(cs: Contract, psutil: bool = True) -> None:
    """A day's commands, each asserted to exit 0. Without psutil, remove
    refuses as it always has (its holder check), saying so."""
    cs.add_repo("demo")
    cs.add_repo("tool", tracker={"type": "github", "repo": "acme/tool"}, defaultChange="quick", directPush=True)
    cs.grove("new-ticket", "demo", "PROJ-1", "One")
    cs.grove("new-ticket", "demo", "PROJ-2", "Two", "--no-jira")
    cs.grove("new-quick", "tool", "Typo")
    cs.push_pr("demo", 3, {"p.txt": "p"})
    cs.grove("new-review", "demo", "3")
    for args in (["tickets"], ["policy"], ["policy", "demo"], ["board"], ["board", "--json"], ["board", "--json", "--local"],
                 ["info"], ["info", "--json"], ["deps", "demo", "PROJ-1-One"], ["setup", "status"]):
        cs.grove(*args)
    wt = cs.dev / "tool" / "quick-Typo"
    cs.commit(wt, {"README.md": "# fixed\n"})
    cs.grove("publish", "tool", "quick-Typo")
    removes = (["remove", "tool", "quick-Typo"], ["remove", "demo", "review-PR3"], ["remove", "demo", "PROJ-2-Two", "--no-jira"])
    for args in removes:
        if psutil:
            cs.grove(*args)
        else:
            assert "psutil is missing" in cs.grove(*args, ok=False).err
            assert (cs.dev / args[1] / args[2]).is_dir()


def test_a_day_with_nothing_extra(cs):
    bare(cs)
    day(cs, psutil=False)
    assert not [n for n in cs.hidden_calls() if n in ("bun", "grove-bridge", "npx")], cs.hidden_calls()
    assert cs.network_calls() == []


def test_a_day_with_no_psutil(cs):
    cs.hide("psutil")
    day(cs, psutil=False)


def test_a_day_with_no_herdr_bun_or_network(cs):
    cs.hide(*[n for n in MINIMAL if n != "psutil"])
    cs.no_network()
    day(cs)
    assert cs.network_calls() == []


@pytest.mark.parametrize("args", [["board", "--json"], ["info", "--json"]])
def test_json_says_what_is_missing(cs, args):
    """The JSON a program reads still parses, and says herdr is not there."""
    bare(cs)
    cs.add_repo("demo")
    doc = json.loads(cs.grove(*args).out)
    herdr = doc["herdr"] if "herdr" in doc else doc["features"]["herdr"]
    assert herdr.get("read", herdr.get("available")) is False and herdr["why"] == "herdr not found", herdr  # more keys may come


def test_holders_needs_psutil_as_before(cs):
    """holders always needed psutil: it says so, and how to get it."""
    cs.hide("psutil")
    cs.add_repo("demo")
    r = cs.grove("holders", str(cs.dev / "demo" / "main"), ok=False)
    assert "psutil is missing" in r.err
