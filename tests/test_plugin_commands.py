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

from pathlib import Path

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)

HELLO = """#!/bin/sh
# grove-hello grove-plugin run hello [args...]
[ "$1" = grove-plugin ] && [ "$2" = run ] || exit 64
shift 2
[ "$2" = fail ] && { echo "hello: refused" >&2; exit 3; }
echo "hello $* dev=$GROVE_DEV pack=$GROVE_PACK plugin=$GROVE_PLUGIN"
"""


def install_plugin(sb, pid: str, commands: dict[str, str] | None = None, *, append: bool = False) -> None:
    prog = f"grove-{pid}"
    exe = sb.bin / prog
    exe.write_text(HELLO, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    pack = json.loads((sb.tool / "pack.json").read_text(encoding="utf-8"))
    entry = {"id": pid, "name": pid.capitalize(), "command": [prog], "contract": 1}
    if commands is not None:
        entry["commands"] = commands
    pack["plugins"] = [*(pack.get("plugins", []) if append else []), entry]
    (sb.tool / "pack.json").write_text(json.dumps(pack), encoding="utf-8")


def install_hello(sb, commands=None) -> None:
    install_plugin(sb, "hello", commands or {"hello": "say hello"})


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


def test_plugin_command_resolution_and_warnings(sb, repo, grove_mod, monkeypatch):
    # Without plugins, even qualified names return None and there are no warnings.
    assert grove_mod.plugin_command("aurora:boot") is None
    assert grove_mod.plugin_command_warnings() == []

    aurora = {"id": "aurora", "name": "Aurora", "command": ["a"], "contract": 1,
              "commands": {"boot": "boot a", "ping": "ping a", "tickets": "shadow"}}
    lichen = {"id": "lichen", "name": "Lichen", "command": ["l"], "contract": 1,
              "commands": {"boot": "boot l"}}
    quiet = {"id": "quiet", "name": "Quiet", "command": ["q"], "contract": 1}
    monkeypatch.setitem(grove_mod.PACK, "plugins", [aurora, lichen, quiet])

    assert grove_mod.pack_plugins() == [aurora, lichen, quiet]

    # Unique unqualified & qualified resolution.
    p, cmd = grove_mod.plugin_command("ping")
    assert p["id"] == "aurora" and cmd == "ping"
    p, cmd = grove_mod.plugin_command("aurora:ping")
    assert p["id"] == "aurora" and cmd == "ping"

    # Conflicting command across two plugins: unqualified fails naming both, qualified resolves each.
    with pytest.raises(grove_mod.Fail, match=r'"aurora".*"lichen".*grove aurora:boot.*grove lichen:boot'):
        grove_mod.plugin_command("boot")
    assert grove_mod.plugin_command("aurora:boot") == (aurora, "boot")
    assert grove_mod.plugin_command("lichen:boot") == (lichen, "boot")

    # Built-in shadow can still be resolved when qualified.
    assert grove_mod.plugin_command("aurora:tickets") == (aurora, "tickets")

    # Bad qualifications report clear errors.
    with pytest.raises(grove_mod.Fail, match=r'no plugin "nope" is declared'):
        grove_mod.plugin_command("nope:boot")
    with pytest.raises(grove_mod.Fail, match=r'plugin "aurora" has no command "nope"'):
        grove_mod.plugin_command("aurora:nope")
    with pytest.raises(grove_mod.Fail, match=r'plugin "quiet" provides no subcommands'):
        grove_mod.plugin_command("quiet:boot")

    # Warnings for built-in shadows and multi-plugin conflicts.
    warnings = grove_mod.plugin_command_warnings({"tickets"})
    assert len(warnings) == 2
    assert any('"aurora"' in w and '"tickets"' in w and "grove aurora:tickets" in w for w in warnings)
    assert any('"boot"' in w and '"aurora"' in w and '"lichen"' in w
               and "grove aurora:boot" in w and "grove lichen:boot" in w for w in warnings)


def test_plugin_command_warnings_empty_when_clean(sb, repo, grove_mod, monkeypatch):
    monkeypatch.setitem(grove_mod.PACK, "plugins", [
        {"id": "aurora", "name": "Aurora", "command": ["a"], "contract": 1, "commands": {"boot": "boot a"}},
    ])
    assert grove_mod.plugin_command_warnings({"tickets"}) == []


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
                              no_focus=kw.get("no_focus", False), model=None, mode=None, agent=kw.get("agent"),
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


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_qualified_plugin_command_runs_and_forwards_exit_code(sb, repo):
    install_hello(sb)
    run = sb.grove("hello:hello", "world", "--loud")
    assert run.out.startswith("hello hello world --loud dev=")
    assert f"dev={sb.dev}" in run.out and "plugin=hello" in run.out
    refused = sb.grove("hello:hello", "fail", ok=None)
    assert refused.code == 3 and "hello: refused" in refused.err


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_builtin_wins_top_level_but_qualified_reaches_plugin_and_info_warns(sb, repo):
    install_hello(sb, {"tickets": "plugin tickets", "hello": "say hello"})
    assert "hello" not in sb.grove("tickets").out  # grove's own built-in wins
    run = sb.grove("hello:tickets", "--mine")
    assert run.out.startswith("hello tickets --mine dev=") and "plugin=hello" in run.out
    info = sb.grove("info")
    assert 'plugin "hello" declares command "tickets"' in info.err
    assert "grove hello:tickets" in info.err
    rows = json.loads(sb.grove("info", "--json").out)["features"]["plugins"]
    assert rows[0]["available"] and rows[0]["commands"]["tickets"] == "plugin tickets"


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_two_plugins_same_command_conflict_handled_cleanly(sb, repo):
    install_plugin(sb, "aurora", {"boot": "aurora boot", "ping": "aurora ping"})
    install_plugin(sb, "lichen", {"boot": "lichen boot"}, append=True)

    # Pack loads cleanly and grove info --json publishes both plugins.
    rows = json.loads(sb.grove("info", "--json").out)["features"]["plugins"]
    assert [(r["id"], r["available"]) for r in rows] == [("aurora", True), ("lichen", True)]

    # Unqualified conflicting command fails cleanly naming both plugins and qualified forms.
    conflict = sb.grove("boot", ok=None)
    assert conflict.code == 1
    assert "Traceback" not in conflict.err
    assert '"aurora"' in conflict.err and '"lichen"' in conflict.err
    assert "grove aurora:boot" in conflict.err and "grove lichen:boot" in conflict.err

    # Both qualified forms route directly to their respective plugin.
    a_run = sb.grove("aurora:boot", "--fast")
    assert a_run.out.startswith("hello boot --fast dev=") and "plugin=aurora" in a_run.out
    l_run = sb.grove("lichen:boot", "--slow")
    assert l_run.out.startswith("hello boot --slow dev=") and "plugin=lichen" in l_run.out

    # Non-conflicting command still works unqualified.
    assert sb.grove("ping").out.startswith("hello ping dev=")

    # grove info warns about the conflict, and grove --help qualifies the conflicting commands.
    info = sb.grove("info")
    assert 'plugin command "boot" is declared by multiple plugins' in info.err
    assert "grove aurora:boot" in info.err and "grove lichen:boot" in info.err
    help_out = sb.grove("--help").out
    assert "aurora:boot" in help_out and "lichen:boot" in help_out and "ping" in help_out


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_two_plugins_shadowing_builtin_both_work_qualified(sb, repo):
    install_plugin(sb, "aurora", {"tickets": "aurora tickets"})
    install_plugin(sb, "lichen", {"tickets": "lichen tickets"}, append=True)
    assert "hello" not in sb.grove("tickets").out
    assert "plugin=aurora" in sb.grove("aurora:tickets").out
    assert "plugin=lichen" in sb.grove("lichen:tickets").out


@pytest.mark.skipif(os.name == "nt", reason="the fake plugin is a shell script")
def test_unknown_qualified_plugin_command_fails_without_traceback(sb, repo):
    install_plugin(sb, "aurora", {"boot": "aurora boot"})
    bad_plugin = sb.grove("nope:boot", ok=None)
    assert bad_plugin.code == 1 and "Traceback" not in bad_plugin.err and 'no plugin "nope"' in bad_plugin.err
    bad_cmd = sb.grove("aurora:nope", ok=None)
    assert bad_cmd.code == 1 and "Traceback" not in bad_cmd.err and 'has no command "nope"' in bad_cmd.err


def test_without_plugins_qualified_name_is_unknown_command(sb, repo):
    assert sb.grove("foo:bar", ok=None).code == 2


# --- grove open with a prompt herdr cannot pass as an argument (GH-211) -------

def herdr_with(fakes, grove_mod, refuse=None, after=None):
    """The fake herdr, but `agent start` first runs refuse(args) (it may raise); after(args) runs once the start is done."""
    real = fakes.herdr

    def herdr(*args, timeout=15):
        if args[:2] == ("agent", "start") and refuse:
            refuse(args)
        out = real(*args, timeout=timeout)
        if args[:2] == ("agent", "start") and after:
            after(args)
        return out
    return herdr


def refuse_multiline(grove_mod):
    def refuse(args):
        if any("\n" in x for x in args):
            raise grove_mod.HerdrError("invalid_agent_args", "agent arguments cannot be encoded safely for the target shell")
    return refuse


def test_a_multiline_prompt_starts_the_agent_with_a_private_file(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "herdr", herdr_with(fakes, grove_mod, refuse=refuse_multiline(grove_mod)))
    text = "first line\nsecond line"
    grove_mod.cmd_open(open_args("demo", "quick-Integration", prompt=text))
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    assert len(start) == 1 and not any("\n" in x for x in start[0])
    path = Path(start[0][-1].split("prompt at ")[1].split(" and follow")[0])
    assert path.read_text(encoding="utf-8").strip() == text
    if os.name != "nt":  # Windows has no POSIX modes
        assert path.stat().st_mode & 0o777 == 0o600


def test_a_one_line_prompt_is_still_passed_as_it_was(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    grove_mod.cmd_open(open_args("demo", "quick-Integration", prompt="just one line"))
    assert [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1][-1] == "just one line"


def test_a_refused_start_closes_the_workspace_it_opened_and_says_nothing_was_sent(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")

    def refuse(args):
        raise grove_mod.HerdrError("invalid_agent_args", "agent arguments cannot be encoded safely for the target shell")
    monkeypatch.setattr(grove_mod, "herdr", herdr_with(fakes, grove_mod, refuse=refuse))
    with pytest.raises(grove_mod.Fail, match="would not open a workspace"):
        grove_mod.cmd_open(open_args("demo", "quick-Integration", prompt="x"))
    assert "quick-Integration (demo)" not in [w["label"] for w in fakes.workspaces]
    assert "prompt was not sent" in capsys.readouterr().err


def test_a_start_that_timed_out_but_began_is_not_a_failure(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")

    def late(args):
        raise grove_mod.HerdrError("timeout", "timed out waiting for agent startup")
    monkeypatch.setattr(grove_mod, "herdr", herdr_with(fakes, grove_mod, after=late))
    grove_mod.cmd_open(open_args("demo", "quick-Integration", prompt="do the thing"))  # no Fail: the agent runs, prompt in hand
    assert "quick-Integration (demo)" in [w["label"] for w in fakes.workspaces]


def test_a_start_whose_outcome_is_unknown_leaves_the_workspace_and_says_so(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    real = fakes.herdr

    def herdr(*args, timeout=15):
        if args[:2] == ("agent", "start"):
            raise grove_mod.HerdrError("timeout", "timed out waiting for agent startup")
        if args[:2] == ("api", "snapshot") and any(c[:2] == ("herdr", "agent") for c in fakes.calls):
            raise grove_mod.HerdrError("cli", "herdr is restoring")
        return real(*args, timeout=timeout)
    monkeypatch.setattr(grove_mod, "herdr", herdr)
    with pytest.raises(grove_mod.Fail, match="would not open a workspace"):
        grove_mod.cmd_open(open_args("demo", "quick-Integration", prompt="x"))
    assert "quick-Integration (demo)" in [w["label"] for w in fakes.workspaces]
    assert "unknown whether the prompt was sent" in capsys.readouterr().err


def test_a_herdr_error_while_typing_says_whether_the_prompt_was_sent(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    fakes.panes[0]["agent_status"] = "idle"
    real = fakes.herdr

    def failing(which):
        def herdr(*args, timeout=15):
            if args[:2] == which:
                raise grove_mod.HerdrError("pane_not_found", "pane p1 not found")
            return real(*args, timeout=timeout)
        return herdr
    monkeypatch.setattr(grove_mod, "herdr", failing(("pane", "send-text")))
    with pytest.raises(grove_mod.Fail, match="pane p1 not found.*nothing was sent"):
        grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="resume"))
    monkeypatch.setattr(grove_mod, "herdr", failing(("pane", "send-keys")))
    with pytest.raises(grove_mod.Fail, match="unknown whether the prompt was sent"):
        grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="resume"))


def test_a_failure_before_the_agent_is_launched_closes_the_workspace(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    real = fakes.herdr

    def herdr(*args, timeout=15):
        if args[:2] == ("agent", "list"):
            raise grove_mod.HerdrError("server_busy", "busy")
        return real(*args, timeout=timeout)
    monkeypatch.setattr(grove_mod, "herdr", herdr)
    with pytest.raises(grove_mod.Fail, match="would not open a workspace"):
        grove_mod.cmd_open(open_args("demo", "quick-Integration", prompt="x"))
    assert "quick-Integration (demo)" not in [w["label"] for w in fakes.workspaces]
    assert "workspace was closed" in capsys.readouterr().err


def test_a_timed_out_pane_run_keeps_the_workspace_and_the_prompt_file(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    (sb.tool / "config.json").write_text(json.dumps({"customAgents": {"kiro": {
        "name": "Kiro", "command": ["kiro-cli", "chat"], "herdrKind": None, "prompt": []}}}), encoding="utf-8")
    real = fakes.herdr

    def herdr(*args, timeout=15):
        if args[:2] == ("pane", "run"):
            raise grove_mod.HerdrError("cli", "timed out")
        return real(*args, timeout=timeout)
    monkeypatch.setattr(grove_mod, "herdr", herdr)
    with pytest.raises(grove_mod.Fail, match="would not open a workspace"):
        grove_mod.cmd_open(open_args("demo", "quick-Integration", prompt="a\nb", agent="kiro"))
    assert "quick-Integration (demo)" in [w["label"] for w in fakes.workspaces]
    assert "unknown whether the prompt was sent" in capsys.readouterr().err
    assert (grove_mod.STATE_DIR / "briefs" / "open-demo-quick-Integration.md").exists()


def test_a_send_text_timeout_is_unknown_not_unsent(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    fakes.panes[0]["agent_status"] = "idle"
    real = fakes.herdr

    def herdr(*args, timeout=15):
        if args[:2] == ("pane", "send-text"):
            raise grove_mod.HerdrError("cli", "timed out")
        return real(*args, timeout=timeout)
    monkeypatch.setattr(grove_mod, "herdr", herdr)
    with pytest.raises(grove_mod.Fail, match="unknown whether the prompt was sent"):
        grove_mod.cmd_open(open_args("demo", "PROJ-9", prompt="resume"))
