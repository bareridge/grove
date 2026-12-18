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


# --- review answers ----------------------------------------------------------

def open_args(repo_, target, **kw):
    return argparse.Namespace(repo=repo_, target=target, prompt=kw.get("prompt"), prompt_file=None, wait=0,
                              no_focus=kw.get("no_focus", False), model=None, mode=None, agent=None,
                              machine=kw.get("machine"))


def test_a_prompt_never_goes_to_an_agent_of_another_workspace(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    # PROJ-9's own agent is working; an idle one in another workspace happens to sit in its folder.
    fakes.panes.append({"pane_id": "p3", "workspace_id": "w2", "tab_id": "t2", "tab": "2", "agent": "claude",
                        "agent_status": "idle", "cwd": str(sb.dev / "demo" / "PROJ-9-Feature")})
    with pytest.raises(grove_mod.Fail, match="working: nothing was sent"):
        grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="resume"))
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]


def test_a_custom_herdr_agent_receives_a_prompt(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    (sb.tool / "config.json").write_text(json.dumps({"customAgents": {"kiro": {
        "name": "Kiro", "command": ["kiro-cli", "chat"], "herdrKind": "kiro"}}}), encoding="utf-8")
    fakes.panes[0].update(agent="kiro", agent_status="idle")
    grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="resume"))
    assert [c[3:] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")] == [("p1", "resume")]


def test_a_prompt_to_an_open_workspace_still_switches_to_it_unless_no_focus(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    fakes.panes[0]["agent_status"] = "idle"

    def focused() -> list:
        return [c[3:] for c in fakes.calls if c[:3] == ("herdr", "workspace", "focus")]
    grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="a", no_focus=True))
    assert focused() == []
    grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="b"))
    assert focused() == [("w1",)]


def test_a_prompt_with_machine_is_refused_before_anything_happens(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    with pytest.raises(grove_mod.Fail, match="--prompt works on this machine only"):
        grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="resume", machine="laptop"))


@pytest.mark.skipif(os.name == "nt", reason="signals and shell scripts")
def test_a_plugin_killed_by_a_signal_exits_as_a_shell_would(sb, repo):
    install_hello(sb)
    (sb.bin / "grove-hello").write_text("#!/bin/sh\nkill -TERM $$\n", encoding="utf-8")
    assert sb.grove("hello", ok=None).code == 143


@pytest.mark.skipif(os.name == "nt", reason="shell scripts")
def test_a_plugin_that_cannot_start_is_reported_not_a_traceback(sb, repo):
    install_hello(sb)
    (sb.bin / "grove-hello").write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
    run = sb.grove("hello", ok=None)
    assert run.code == 1 and "could not start" in run.err and "Traceback" not in run.err


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_help_does_not_list_a_plugin_command_grove_already_has(sb, repo):
    install_hello(sb, {"tickets": "mine now", "hello": "say hello"})
    out = sb.grove("--help").out
    assert "say hello" in out and "mine now" not in out
