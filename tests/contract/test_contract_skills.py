"""The skills' calls, and the paths they hand around, on every OS.

A user's installed skills are copies from the grove they installed, which may
be older than the grove they run: every `grove ...` call today's skills (and
dev/CLAUDE.md) make is pinned in pinned/skill-calls.txt, and each pinned call
must still be taken, its command and every flag, whatever today's skills say.

Paths: the user runs grove on Windows (C:\\dev) and in WSL (~/dev). What grove
prints for a skill to report or pass back (a worktree's path, board --json's
"path") is the native path, the one the shell there takes, and <dev> given
with either separator or a trailing one works the same.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys

import pytest

from userspace import CHECKOUT, PINNED, check_lines, check_pinned, cs  # noqa: F401

WINDOWS = os.name == "nt"


def skill_calls() -> list[str]:
    """Each `grove <command> [--flag ...]` in the skills' code spans and blocks, as "<command> <flags sorted>"."""
    calls = set()
    files = sorted(glob.glob(str(CHECKOUT / "claude" / "skills" / "*" / "SKILL.md"))) + [str(CHECKOUT / "dev" / "CLAUDE.md")]
    for f in files:
        text = open(f, encoding="utf-8").read()
        spans = re.findall(r"`([^`\n]+)`", text) + [line for block in re.findall(r"```[a-z]*\n(.*?)```", text, re.S)
                                                    for line in block.splitlines()]
        for span in spans:
            for m in re.finditer(r"(?:^|[;&|(]\s*)grove ([a-z][a-z-]*)((?: [^;&|`]*)?)", span.strip()):
                flags = sorted(set(re.findall(r"(--[a-z][a-z-]*)", m.group(2))))
                calls.add(" ".join([m.group(1), *flags]))
    return sorted(calls)


def test_skill_calls_are_pinned():
    """Every call today's skills make is pinned (GROVE_CONTRACT_WRITE=1 adds
    new ones; a pinned call stays pinned when a skill stops making it)."""
    path = PINNED / "skill-calls.txt"
    pinned = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    if os.environ.get("GROVE_CONTRACT_WRITE") == "1":
        check_lines("skill-calls", sorted(set(pinned) | set(skill_calls())))
        return
    new = sorted(set(skill_calls()) - set(pinned))
    assert not new, f"skill calls not pinned yet (GROVE_CONTRACT_WRITE=1, tests/contract/README.md): {new}"


def test_every_pinned_skill_call_is_taken(cs):
    """Each pinned call's command and flags are still grove's (its --help)."""
    calls = (PINNED / "skill-calls.txt").read_text(encoding="utf-8").split("\n")
    helps: dict[str, str] = {}
    for call in filter(None, set(calls) | set(skill_calls())):
        cmd, *flags = call.split()
        if cmd not in helps:
            r = cs.grove(cmd, "--help", ok=None)
            assert r.code == 0, (call, r)
            helps[cmd] = r.out
        for flag in flags:
            assert re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", helps[cmd]), (call, flag)


# --- paths ------------------------------------------------------------------------

def test_printed_paths_are_native(cs):
    """The worktree path new-ticket prints on its own line, holders and board
    --json name, is the native path: what the skill cds to, or passes back."""
    cs.add_repo("demo")
    r = cs.grove("new-ticket", "demo", "PROJ-1", "Path", "--no-jira")
    wt = cs.dev / "demo" / "PROJ-1-Path"
    assert f"  {wt}" in r.out.splitlines()
    if WINDOWS:
        assert "\\" in str(wt) and "/" not in str(wt)[2:]
    row = next(x for x in json.loads(cs.grove("board", "--json", "--local").out)["rows"] if x["folder"] == "PROJ-1-Path")
    assert row["path"] == str(wt)
    assert cs.grove("holders", row["path"]).out.strip() == f"Nothing holds {wt}."


@pytest.mark.parametrize("form", ["slashes", "trailing"])
def test_dev_root_spelled_another_way(cs, form):
    """<dev> as C:/dev (forward slashes, as a WSL or Git Bash user writes it on
    Windows) or with a trailing separator: the same <dev>."""
    cs.add_repo("demo")
    root = str(cs.dev)
    cs.env["GROVE_DEV_ROOT"] = root.replace("\\", "/") if form == "slashes" else root + os.sep
    cs.grove("new-quick", "demo", "Sep")
    assert (cs.dev / "demo" / "quick-Sep").is_dir()
    assert "== demo" in cs.grove("tickets").out
    cs.grove("remove", "demo", "quick-Sep")
    assert not (cs.dev / "demo" / "quick-Sep").exists()


def test_inside_the_worktree_with_no_arguments(cs):
    """The skills' calls from inside a worktree: grove deps and handoff with no
    repo or folder find both from the working directory, a subfolder too."""
    cs.add_repo("demo")
    cs.grove("new-quick", "demo", "Here")
    wt = cs.dev / "demo" / "quick-Here"
    cs.grove("deps", cwd=wt)
    sub = wt / "a" / "b"
    sub.mkdir(parents=True)
    cs.grove("deps", cwd=sub)
    doc = json.loads(cs.grove("handoff", "--json", cwd=sub, ok=False).out)
    assert doc["version"] == 1 and doc["ok"] is False and "git push -u origin quick-Here" in doc["why"], doc
    cs.git("push", "-q", "-u", "origin", "quick-Here", cwd=wt)
    doc = json.loads(cs.grove("handoff", "--json", cwd=sub).out)
    assert doc["ok"] is True, doc
    check_pinned("handoff", doc)


@pytest.mark.skipif(sys.platform != "linux", reason="WSL is Linux")
def test_wsl_is_its_own_environment(cs):
    cs.add_repo("demo")
    cs.env["WSL_DISTRO_NAME"] = "Ubuntu"
    doc = json.loads(cs.grove("info", "--json").out)
    assert doc["environment"] == "wsl" and doc["name"].endswith("(WSL)"), doc["name"]


def test_environment_names(cs):
    doc = json.loads(cs.grove("info", "--json").out)
    want = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    if sys.platform == "linux" and os.environ.get("WSL_DISTRO_NAME"):
        want = "wsl"
    assert doc["environment"] == want
