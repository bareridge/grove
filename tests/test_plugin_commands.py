"""A plugin's own subcommands (grove plugin contract 1): pack.json's "plugins"
entry lists "commands" ({name: help}), and `grove <name> ...` runs
`<command> grove-plugin run <name> ...`. A fake `hello` plugin proves it, and
grove open --prompt is how a plugin delivers a message to a worktree's agent."""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)

HELLO = """#!/bin/sh
# grove-hello grove-plugin run hello [args...]
[ "$1" = grove-plugin ] && [ "$2" = run ] || exit 64
shift 2
[ "$2" = fail ] && { echo "hello: refused" >&2; exit 3; }
echo "hello $* dev=$GROVE_DEV pack=$GROVE_PACK plugin=$GROVE_PLUGIN"
"""


def install_hello(sb, commands=None) -> None:
    exe = sb.bin / "grove-hello"
    exe.write_text(HELLO, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    pack = json.loads((sb.tool / "pack.json").read_text(encoding="utf-8"))
    pack["plugins"] = [{"id": "hello", "name": "Hello", "command": ["grove-hello"], "contract": 1,
                        "commands": commands or {"hello": "say hello"}}]
    (sb.tool / "pack.json").write_text(json.dumps(pack), encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_a_plugin_provides_a_subcommand(sb, repo):
    install_hello(sb)
    run = sb.grove("hello", "world", "--loud")
    assert run.out.startswith("hello hello world --loud dev=")
    assert f"dev={sb.dev}" in run.out and "plugin=hello" in run.out and "pack=" in run.out
    refused = sb.grove("hello", "fail", ok=None)
    assert refused.code == 3 and "hello: refused" in refused.err  # its exit code and stderr are grove's


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_a_plugin_command_is_listed_in_help_and_info(sb, repo):
    install_hello(sb)
    assert "hello" in sb.grove("--help").out and "say hello" in sb.grove("--help").out
    row = json.loads(sb.grove("info", "--json").out)["features"]["plugins"][0]
    assert row["commands"] == {"hello": "say hello"} and row["available"]


def test_without_plugins_nothing_changes(sb, repo):
    assert "plugin commands" not in sb.grove("--help").out
    assert sb.grove("hello", ok=None).code == 2  # an unknown command, as ever


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_a_plugin_cannot_replace_a_grove_command(sb, repo):
    install_hello(sb, {"tickets": "mine now"})
    assert "hello" not in sb.grove("tickets").out  # grove's own tickets ran


def test_a_plugin_whose_program_is_missing_is_refused_plainly(sb, repo):
    install_hello(sb)
    (sb.bin / "grove-hello").unlink()
    run = sb.grove("hello", ok=None)
    assert run.code == 1 and "is not on PATH" in run.err


@pytest.mark.parametrize("commands, message", [
    (["hello"], '"commands" is the grove subcommands'),
    ({"Hello": "x"}, '"commands" is the grove subcommands'),
    ({"hello": ""}, '"commands" is the grove subcommands'),
])
def test_wrong_commands_are_refused_naming_the_key(sb, repo, grove_mod, monkeypatch, commands, message):
    monkeypatch.setitem(grove_mod.PACK, "plugins", [{"id": "hello", "name": "Hello", "command": ["x"], "contract": 1, "commands": commands}])
    with pytest.raises(grove_mod.Fail, match=message):
        grove_mod.pack_plugins()


def test_two_plugins_cannot_provide_one_command(sb, repo, grove_mod, monkeypatch):
    one = {"id": "a", "name": "A", "command": ["a"], "contract": 1, "commands": {"boot": "x"}}
    monkeypatch.setitem(grove_mod.PACK, "plugins", [one, {**one, "id": "b"}])
    with pytest.raises(grove_mod.Fail, match='"boot" is already provided by plugin "a"'):
        grove_mod.pack_plugins()


def test_open_prompt_goes_to_an_idle_agent_or_starts_one(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")

    def opened(repo_, target, **kw):
        grove_mod.cmd_open(argparse.Namespace(repo=repo_, target=target, prompt=kw.get("prompt"), prompt_file=kw.get("prompt_file"),
                                              wait=kw.get("wait", 0), no_focus=False, model=None, mode=None, agent=None))

    def typed() -> list:
        return [c[3:] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]
    with pytest.raises(grove_mod.Fail, match="working: nothing was sent"):
        opened("demo", "PROJ-9-Feature", prompt="resume")
    assert typed() == []
    fakes.panes[0]["agent_status"] = "idle"
    opened("demo", "PROJ-9", prompt="resume")
    assert typed() == [("p1", "resume")]
    opened("demo", "quick-Integration", prompt="resume there")  # no workspace: opened with it as the first message
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "resume there" in start
    with pytest.raises(grove_mod.Fail, match="not both"):
        opened("demo", "PROJ-9", prompt="a", prompt_file="b")
