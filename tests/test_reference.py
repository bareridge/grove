"""The README's Command reference against the parser, and dev/CLAUDE.md as the
launcher contract: no command syntax, short enough to read in every session.

These read the checkout's files and import its grove.py for parser() and
repo_content() (the contract as installed, its parts included); no command
runs, so they need no sandbox.
"""
from __future__ import annotations

import argparse
import os
import importlib.util
import re

import pytest

from conftest import CHECKOUT, PACK

README = (CHECKOUT / "README.md").read_text(encoding="utf-8")
_spec = importlib.util.spec_from_file_location("grove_reference", CHECKOUT / "grove.py")
GROVE = importlib.util.module_from_spec(_spec)
# This checkout's grove with the fixture pack (its conventions are the part dev/CLAUDE.md includes).
_was = os.environ.get("GROVE_PACK")
os.environ["GROVE_PACK"] = str(PACK)
try:
    _spec.loader.exec_module(GROVE)
finally:
    if _was is None:
        del os.environ["GROVE_PACK"]
    else:
        os.environ["GROVE_PACK"] = _was
# The launcher contract as installed: dev/CLAUDE.md with the parts it includes (dev/conventions.md).
CONTRACT = GROVE.repo_content("dev/CLAUDE.md")


def _subcommands() -> dict[str, argparse.ArgumentParser]:
    action = next(a for a in GROVE.parser()._actions if isinstance(a, argparse._SubParsersAction))
    return {name: sp for name, sp in action.choices.items() if not name.startswith("_")}  # _reap is internal


SUBCOMMANDS = _subcommands()


def _section(name: str) -> str:
    """The README's entry for one subcommand: its ### heading up to the next heading."""
    m = re.search(rf"^### `grove {re.escape(name)}`\n(.*?)(?=^##)", README, re.M | re.S)
    assert m, f"README's Command reference has no entry '### `grove {name}`'"
    return m.group(1)


@pytest.mark.parametrize("name", sorted(SUBCOMMANDS))
def test_every_subcommand_and_flag_is_in_the_readme(name):
    text = _section(name)
    for act in SUBCOMMANDS[name]._actions:
        if isinstance(act, argparse._HelpAction):
            continue
        if act.option_strings:
            flag = max(act.option_strings, key=len)
            assert flag in text, f"grove {name}: {flag} is not in its README entry"
        elif act.choices:
            for choice in act.choices:
                assert f"`{choice}`" in text or f"{choice}|" in text or f"|{choice}" in text, \
                    f"grove {name}: {act.dest} choice {choice} is not in its README entry"
        else:
            arg = f"<{act.metavar or act.dest}>"
            assert arg in text, f"grove {name}: {arg} is not in its README entry"
        if act.help is None and not act.choices:
            pytest.fail(f"grove {name}: {max(act.option_strings, key=len) if act.option_strings else act.dest} has no --help text")


def test_the_readme_lists_no_subcommand_the_parser_lacks():
    listed = set(re.findall(r"^### `grove ([a-z-]+)`", README, re.M))
    assert listed == set(SUBCOMMANDS)


def test_the_launcher_contract_has_no_command_syntax():
    # Only the sentence that says how this file is installed and edited names grove setup.
    lines = [ln for ln in CONTRACT.splitlines() if not ln.startswith("This file is installed by")]
    for name in SUBCOMMANDS:
        for ln in lines:
            assert not re.search(rf"\bgrove {re.escape(name)}\b", ln), f"dev/CLAUDE.md has command syntax: {ln}"
    for ln in lines:
        assert not re.search(r"(?<![\w-])--(base|no-jira|force|close-holders|share|init-local|direct-push)\b", ln), \
            f"dev/CLAUDE.md has a flag: {ln}"


def test_the_launcher_contract_is_under_2350_words():
    # 2300 until the team's repo details moved out of the practice text into
    # their own section of the pack's conventions (a heading, and the repos
    # named once there rather than inline).
    assert len(CONTRACT.split()) < 2350
