"""Codex as an agent grove starts, like OpenCode and Antigravity (herdr's codex
kind, so herdr reports its state), and custom agents defined by their command
line ("customAgents" in pack.json or config.json), for any other agent: with a
"herdrKind" herdr starts it and tracks it, without one the pane's shell runs
it. Nothing changes for a grove that defines none. herdr is faked as in
test_board."""
from __future__ import annotations

import argparse
import json

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)


def started(fakes) -> tuple:
    return [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]


def ran(fakes) -> list[tuple]:
    return [c for c in fakes.calls if c[:3] == ("herdr", "pane", "run")]


def kind(call: tuple) -> str:
    return call[call.index("--kind") + 1]


def quick(g, name, **kw):
    g.cmd_new_quick(argparse.Namespace(repo="demo", shortname=name, base=None, model=kw.get("model"), agent=kw.get("agent")))


def config(sb, data: dict) -> None:
    (sb.tool / "config.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def in_herdr(monkeypatch, fakes):
    monkeypatch.setenv("HERDR_ENV", "1")
    return fakes


# --- Codex -------------------------------------------------------------------------

def test_new_quick_agent_codex_starts_it_with_its_prompt_and_the_board_shows_it(sb, repo, grove_mod, in_herdr, capsys):
    fakes = in_herdr
    quick(grove_mod, "Cx", agent="codex")
    path = sb.dev / "demo" / "quick-Cx"
    call = started(fakes)
    assert kind(call) == "codex"
    # The start message is codex's last argument, as claude's is.
    assert call[-2] == "--" and call[-1].startswith("Start work on this quick change (quick-Cx).")
    assert not (sb.home / ".claude.json").exists()  # nothing pre-trusted for Claude Code
    assert grove_mod.recorded_agent(path) == "codex"

    capsys.readouterr()
    grove_mod.board_json(None, True)
    doc = json.loads(capsys.readouterr().out)
    row = next(r for r in doc["rows"] if r["folder"] == "quick-Cx")
    assert row["agents"] == ["codex"]
    kinds = {k["kind"]: k for k in doc["grove"]["features"]["agents"]["kinds"]}
    assert kinds["codex"] == {"kind": "codex", "name": "Codex", "installed": kinds["codex"]["installed"]}

    # grove open brings Codex back, and --model goes to codex --model.
    fakes.workspaces.clear()
    grove_mod.cmd_open(argparse.Namespace(repo="demo", target="quick-Cx", model="gpt-5-codex", agent=None, no_focus=False))
    call = started(fakes)
    assert kind(call) == "codex" and call[call.index("--") + 1:] == ("--model", "gpt-5-codex")


def test_codex_is_offered_after_the_others_and_never_the_default_by_itself(sb, grove_mod):
    assert grove_mod.offered_agents()[0] == "claude" and grove_mod.default_agent() == "claude"
    assert "codex" in grove_mod.offered_agents()
    assert grove_mod.resume_hint("codex") == "a Codex session resumes with 'codex resume --last'"
    assert "codex" in grove_mod.HOLDER_ALLOWLIST
    config(sb, {"agent": "codex", "model": "gpt-5"})
    assert grove_mod.default_agent() == "codex" and grove_mod.default_model() == "gpt-5"


def test_codex_trust_is_added_once_and_never_overrides(sb, grove_mod, tmp_path, monkeypatch, capsys):
    tree = tmp_path / "quick-X"
    # No Codex folder: Codex has not run here, nothing is written.
    grove_mod.trust_folder(tree, "codex")
    assert not (sb.home / ".codex").exists()

    home = sb.home / ".codex"
    home.mkdir()
    cfg = home / "config.toml"
    cfg.write_text('model = "gpt-5"\n[projects."/other"]\ntrust_level = "untrusted"', encoding="utf-8")
    grove_mod.trust_folder(tree, "codex")
    text = cfg.read_text(encoding="utf-8")
    assert text.startswith('model = "gpt-5"\n[projects."/other"]\ntrust_level = "untrusted"\n')
    assert text.endswith(f'\n[projects.{json.dumps(str(tree))}]\ntrust_level = "trusted"\n')
    try:
        import tomllib
    except ImportError:
        tomllib = None
    if tomllib:
        data = tomllib.loads(text)
        assert data["projects"][str(tree)] == {"trust_level": "trusted"} and data["projects"]["/other"]["trust_level"] == "untrusted"
    grove_mod.trust_folder(tree, "codex")  # once only
    assert cfg.read_text(encoding="utf-8") == text

    # A table the user wrote for the path stands, trusted or not.
    other = tmp_path / "quick-Y"
    cfg.write_text(f'[projects."{other}"]\ntrust_level = "untrusted"\n', encoding="utf-8")
    grove_mod.trust_folder(other, "codex")
    assert cfg.read_text(encoding="utf-8") == f'[projects."{other}"]\ntrust_level = "untrusted"\n'

    # Projects written another way: left alone, with a warning.
    capsys.readouterr()
    cfg.write_text('projects = { "/a" = { trust_level = "trusted" } }\n', encoding="utf-8")
    grove_mod.trust_folder(tree, "codex")
    assert cfg.read_text(encoding="utf-8") == 'projects = { "/a" = { trust_level = "trusted" } }\n'
    assert "could not pre-trust" in capsys.readouterr().err

    # CODEX_HOME wins over ~/.codex.
    elsewhere = tmp_path / "codex-home"
    elsewhere.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(elsewhere))
    grove_mod.trust_folder(tree, "codex")
    assert "trust_level = \"trusted\"" in (elsewhere / "config.toml").read_text(encoding="utf-8")


def test_grove_model_will_not_type_a_model_into_codex(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    fakes.panes[0].update(agent="codex", agent_status="idle")
    with pytest.raises(grove_mod.Fail, match=r"Codex takes no model by name.*\(/model\).*--model gpt-5"):
        grove_mod.cmd_model(argparse.Namespace(model="gpt-5", repo="demo", target="PROJ-9", default=None))
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]


def test_codex_model_is_read_from_its_session_transcript(sb, grove_mod, tmp_path):
    tree = tmp_path / "quick-X"
    tree.mkdir()
    assert grove_mod.codex_model(tree) is None  # no sessions at all
    day = sb.home / ".codex" / "sessions" / "2026" / "12" / "13"
    day.mkdir(parents=True)

    def session(name, cwd, models):
        lines = [{"type": "session_meta", "payload": {"id": name, "cwd": str(cwd)}}]
        lines += [{"type": "turn_context", "payload": {"cwd": str(cwd), "model": m}} for m in models]
        lines.append({"type": "response_item", "payload": {}})
        (day / f"rollout-2026-12-13T{name}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    session("10-00-00-a", tree, ["gpt-5", "gpt-5-codex"])
    session("11-00-00-b", tmp_path / "elsewhere", ["o9"])
    (day / "rollout-2026-12-13T12-00-00-c.jsonl").write_text("not json\n", encoding="utf-8")
    assert grove_mod.codex_transcript(tree).name == "rollout-2026-12-13T10-00-00-a.jsonl"
    assert grove_mod.codex_model(tree) == "gpt-5-codex"
    session("13-00-00-d", tree, [])  # a newer session with no turn yet
    assert grove_mod.codex_model(tree) is None


# --- custom agents -------------------------------------------------------------------

KIRO = {"name": "Kiro", "command": ["kiro-cli", "chat"], "model": ["--model"], "herdrKind": "kiro", "acp": ["kiro-cli", "acp"]}
TOY = {"command": ["toy-agent", "--tui"], "prompt": ["--ask"]}


def test_a_custom_agent_with_a_herdr_kind_is_started_by_herdr(sb, repo, grove_mod, in_herdr):
    fakes = in_herdr
    config(sb, {"customAgents": {"kiro": KIRO}})
    assert grove_mod.offered_agents() == ["claude", "opencode", "agy", "codex", "kiro"]
    assert grove_mod.default_agent() == "claude"
    quick(grove_mod, "Ki", agent="kiro", model="claude-sonnet-5")
    call = started(fakes)
    assert kind(call) == "kiro"
    # herdr starts its kind's program: the command's own arguments, the model, then the start message.
    assert call[call.index("--") + 1:-1] == ("chat", "--model", "claude-sonnet-5")
    assert call[-1].startswith("Start work on this quick change (quick-Ki).")
    assert grove_mod.recorded_agent(sb.dev / "demo" / "quick-Ki") == "kiro"
    assert not ran(fakes)

    row = next(k for k in grove_mod.agents_feature()["kinds"] if k["kind"] == "kiro")
    assert row == {"kind": "kiro", "name": "Kiro", "installed": False, "custom": True,
                   "command": ["kiro-cli", "chat"], "herdrKind": "kiro", "acp": ["kiro-cli", "acp"]}


def test_a_custom_agent_without_a_herdr_kind_runs_in_the_pane(sb, repo, grove_mod, in_herdr, monkeypatch, capsys):
    fakes = in_herdr
    monkeypatch.setitem(grove_mod.PACK, "customAgents", {"toy": TOY})
    quick(grove_mod, "Toy", agent="toy", model="m1")
    out = capsys.readouterr().out
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    (call,) = ran(fakes)
    line = call[-1]
    assert line.startswith("toy-agent --tui --ask ") and "Start work on this quick change (quick-Toy)." in line
    assert "m1" not in line and "takes no model from grove" in out  # it takes none: grove says so
    assert grove_mod.recorded_agent(sb.dev / "demo" / "quick-Toy") == "toy"


def test_config_json_wins_over_the_pack_and_the_pack_list_still_leads(sb, grove_mod, monkeypatch):
    monkeypatch.setitem(grove_mod.PACK, "customAgents", {"toy": TOY})
    config(sb, {"customAgents": {"toy": {**TOY, "name": "My Toy"}}})
    assert grove_mod.agent_name_of("toy") == "My Toy"
    monkeypatch.setitem(grove_mod.PACK, "agents", ["opencode", "claude"])
    assert grove_mod.offered_agents() == ["opencode", "claude", "toy"] and grove_mod.default_agent() == "opencode"
    monkeypatch.setitem(grove_mod.PACK, "agents", ["toy", "claude"])  # the pack may name a custom kind, even first
    assert grove_mod.offered_agents() == ["toy", "claude"] and grove_mod.default_agent() == "toy"


def test_a_broken_custom_agent_is_left_out_and_nothing_else_changes(sb, repo, grove_mod, in_herdr):
    config(sb, {"customAgents": {"bad": {"command": "not-a-list"}, "claude": {"command": ["x"]}, "Up": {"command": ["y"]},
                                 "kiro": KIRO}})
    assert grove_mod.offered_agents() == ["claude", "opencode", "agy", "codex", "kiro"]
    problems = grove_mod.custom_agent_problems()
    assert set(problems) == {"bad", "claude", "Up"}
    assert '"command" is its program and arguments' in problems["bad"]
    assert "an agent grove knows already" in problems["claude"]
    feature = grove_mod.agents_feature()
    assert feature["available"] and set(feature["problems"]) == {"bad", "claude", "Up"}
    with pytest.raises(grove_mod.Fail, match='"bad", a custom agent grove cannot start: .*"command" is its program'):
        quick(grove_mod, "Bad", agent="bad")
    assert not (sb.dev / "demo" / "quick-Bad").exists()  # refused before anything is made
    quick(grove_mod, "Fine")  # the default agent starts as before
    assert kind(started(in_herdr)) == "claude"

    config(sb, {"customAgents": ["kiro"]})
    assert grove_mod.offered_agents() == ["claude", "opencode", "agy", "codex"]
    assert "customAgents" in grove_mod.custom_agent_problems()


def test_without_custom_agents_info_is_as_it_was(sb, grove_mod):
    feature = grove_mod.agents_feature()
    assert "problems" not in feature
    assert all(set(k) == {"kind", "name", "installed"} for k in feature["kinds"])
    # A config.json that cannot be read fails where it did, not in the agent list.
    (sb.tool / "config.json").write_text("{not json", encoding="utf-8")
    assert grove_mod.offered_agents() == ["claude", "opencode", "agy", "codex"]
    with pytest.raises(grove_mod.Fail, match="could not be read"):
        grove_mod.default_agent()


def test_info_text_names_a_left_out_custom_agent(sb):
    (sb.tool / "config.json").write_text(json.dumps({"customAgents": {"kiro": KIRO, "bad": {}}}), encoding="utf-8")
    out = sb.grove("info").out
    assert "kiro (not installed)" in out
    assert 'left out:' in out and '"customAgents"."bad"' in out


# --- Windows paths, forced on any OS ----------------------------------------------

def test_a_custom_agent_command_line_is_quoted_for_windows_there(grove_mod, monkeypatch):
    argv = ["toy agent.exe", "--ask", 'say "hi"\nthen go']
    if grove_mod.os.name != "nt":
        assert grove_mod.shell_line(argv) == "'toy agent.exe' --ask 'say \"hi\"\nthen go'"
    with monkeypatch.context() as m:
        m.setattr(grove_mod.os, "name", "nt")
        line = grove_mod.shell_line(argv)
    assert line == '"toy agent.exe" --ask "say \\"hi\\"\nthen go"'  # subprocess.list2cmdline: Windows' own quoting


def test_codex_trust_quotes_a_windows_path(sb, grove_mod, tmp_path):
    (sb.home / ".codex").mkdir()
    cfg = sb.home / ".codex" / "config.toml"
    win = grove_mod.Path(r"C:\dev\demo\quick-X")  # a Windows path's text, backslashes and all
    grove_mod.codex_trust(win)
    text = cfg.read_text(encoding="utf-8")
    assert '[projects."C:\\\\dev\\\\demo\\\\quick-X"]' in text  # TOML basic string: each \ escaped
    try:
        import tomllib
    except ImportError:
        tomllib = None
    if tomllib:
        assert tomllib.loads(text)["projects"][str(win)] == {"trust_level": "trusted"}
    grove_mod.codex_trust(win)  # found again: once only
    assert cfg.read_text(encoding="utf-8") == text
    cfg.write_text("[projects.'C:\\dev\\demo\\quick-X']\ntrust_level = \"untrusted\"\n", encoding="utf-8")
    grove_mod.codex_trust(win)  # a literal-string key the user wrote stands
    assert "untrusted" in cfg.read_text(encoding="utf-8") and "\"trusted\"" not in cfg.read_text(encoding="utf-8")


def test_a_permission_mode_does_not_stop_a_custom_agent_starting(sb, repo, grove_mod, in_herdr, monkeypatch, capsys):
    fakes = in_herdr
    config(sb, {"customAgents": {"kiro": KIRO}})
    args, env = grove_mod.agent_command("kiro", None, "hello", "auto")
    assert args == ["hello"] and env == []  # no mode flags: it has none for grove to set
    assert "has no permission mode grove can set" in capsys.readouterr().out
    assert grove_mod.herdr_open("demo", sb.dev / "demo" / "main", "1/1", agent="kiro", mode="auto")
    assert kind(started(fakes)) == "kiro"


# --- permission modes ---------------------------------------------------------------

def test_each_mode_maps_to_codexs_sandbox_and_approval_flags(grove_mod):
    g = grove_mod
    assert [g.mode_settings("codex", m)[0] for m in g.MODES] == [
        ["-s", "read-only", "-a", "on-request"], ["-s", "workspace-write", "-a", "on-request"],
        ["--approve-for-me"], ["--dangerously-bypass-approvals-and-sandbox"]]
    assert all(g.mode_settings("codex", m)[1:] == ({}, {}) for m in g.MODES)  # flags only: no JSON config, no environment
    assert g.native_mode("codex", "auto") == ("approve-for-me", "auto")  # every mode is Codex's own: none falls back
    args, env = g.agent_command("codex", "gpt-5-codex", "go", "edits")
    assert args == ["--model", "gpt-5-codex", "-s", "workspace-write", "-a", "on-request", "go"] and env == []


def test_a_repos_agent_mode_starts_codex_in_it(sb, repo, grove_mod, in_herdr):
    fakes = in_herdr
    sb.grove("policy", "demo", "--set", "agentMode=auto")
    quick(grove_mod, "Cm", agent="codex")
    path = sb.dev / "demo" / "quick-Cm"
    call = started(fakes)
    assert kind(call) == "codex" and call[call.index("--") + 1:-1] == ("--approve-for-me",)
    assert call[-1].startswith("Start work on this quick change (quick-Cm).")
    assert grove_mod.recorded_mode(path) == "auto"
    fakes.workspaces.clear()  # --mode wins, and grove open remembers it
    assert grove_mod.herdr_open("demo", path, "1/1", mode="ask")
    assert started(fakes)[-4:] == ("-s", "read-only", "-a", "on-request")
    fakes.workspaces.clear()
    assert grove_mod.herdr_open("demo", path, "1/1")
    assert started(fakes)[-4:] == ("-s", "read-only", "-a", "on-request")  # the one set there last


def test_without_a_mode_codex_starts_as_before(sb, repo, grove_mod, in_herdr):
    quick(grove_mod, "Plain", agent="codex")
    call = started(in_herdr)
    assert call[call.index("--") + 1:-1] == ()  # no flags: Codex's own default
    assert grove_mod.recorded_mode(sb.dev / "demo" / "quick-Plain") is None


def test_grove_mode_starts_a_running_codex_again_continuing_its_folders_session(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(grove_mod, "pane_runs_agent", lambda pane_id, kind: False)
    fakes.panes[0].update(agent="codex", agent_status="idle", name="proj-9-feature")
    from test_mode import mode
    mode(grove_mod, "demo", "PROJ-9", "edits")
    typed = [c[4] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]
    assert typed == ["/exit"]  # Codex takes its flags, no environment to export
    start = next(c for c in fakes.calls if c[:3] == ("herdr", "agent", "start"))
    assert start[start.index("--") + 1:] == ("resume", "--last", "-s", "workspace-write", "-a", "on-request")
    assert grove_mod.recorded_mode(sb.dev / "demo" / "PROJ-9-Feature") == "edits"
