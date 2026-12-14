"""OpenCode as an agent grove starts, on equal footing with Claude Code: the
kinds a grove offers are pack.json's "agents" (the default first), --agent on
the commands that start one picks it (refused, before anything is made, when
the grove does not offer it), the worktree remembers it for grove open, and
OpenCode gets its start prompt (--prompt) and a model (OPENCODE_CONFIG_CONTENT
on the workspace, with --standalone, as its TUI takes no --model). grove model,
grove info and board --json name the agent. herdr is faked as in test_board."""
from __future__ import annotations

import argparse
import json

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)


def started(fakes) -> tuple:
    return [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]


def created(fakes) -> tuple:
    return [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]


def kind(call: tuple) -> str:
    return call[call.index("--kind") + 1]


def quick(g, name, **kw):
    g.cmd_new_quick(argparse.Namespace(repo="demo", shortname=name, base=None, model=kw.get("model"), agent=kw.get("agent")))


@pytest.fixture
def in_herdr(monkeypatch, fakes):
    monkeypatch.setenv("HERDR_ENV", "1")
    return fakes


def test_new_quick_agent_opencode_starts_it_with_its_prompt_and_open_brings_it_back(sb, repo, grove_mod, in_herdr):
    fakes = in_herdr
    quick(grove_mod, "Oc", agent="opencode")
    path = sb.dev / "demo" / "quick-Oc"
    call = started(fakes)
    assert kind(call) == "opencode"
    assert call[-3:-1] == ("--", "--prompt") and call[-1].startswith("Start work on this quick change (quick-Oc).")
    assert "--env" not in created(fakes)  # no model: OpenCode's own, on its background service
    assert not (sb.home / ".claude.json").exists()  # nothing to pre-trust for OpenCode
    assert grove_mod.recorded_agent(path) == "opencode"
    assert fakes.panes[-1]["agent"] == "opencode"

    # The worktree's agent comes back with grove open, whatever the default.
    fakes.workspaces.clear()
    grove_mod.cmd_open(argparse.Namespace(repo="demo", target="quick-Oc", model=None, agent=None, no_focus=False))
    assert kind(started(fakes)) == "opencode"
    # --agent on open wins, and is remembered.
    fakes.workspaces.clear()
    grove_mod.cmd_open(argparse.Namespace(repo="demo", target="quick-Oc", model=None, agent="claude", no_focus=False))
    assert kind(started(fakes)) == "claude" and grove_mod.recorded_agent(path) == "claude"


def test_opencode_gets_a_model_through_its_config_and_a_private_server(sb, repo, grove_mod, in_herdr):
    fakes = in_herdr
    (sb.tool / "config.json").write_text(json.dumps({"model": "opus"}), encoding="utf-8")
    quick(grove_mod, "Plain", agent="opencode")
    # config.json's "model" is the default agent's (claude): OpenCode starts on its own.
    assert "--standalone" not in started(fakes) and "--env" not in created(fakes)

    path = sb.dev / "demo" / "quick-Plain"
    fakes.workspaces.clear()
    assert grove_mod.herdr_open("demo", path, "1/1", model="opencode/big-pickle", prompt="hello")
    assert started(fakes)[-4:] == ("--", "--standalone", "--prompt", "hello")
    ws = created(fakes)
    env = ws[ws.index("--env") + 1]
    assert env.split("=", 1)[0] == "OPENCODE_CONFIG_CONTENT" and json.loads(env.split("=", 1)[1]) == {"model": "opencode/big-pickle"}

    # OpenCode as the default agent: config.json's "model" is its.
    (sb.tool / "config.json").write_text(json.dumps({"agent": "opencode", "model": "opencode/flint-40b-free"}), encoding="utf-8")
    fakes.workspaces.clear()
    assert grove_mod.herdr_open("demo", path, "1/1")
    assert started(fakes)[-2:] == ("--", "--standalone")
    assert "opencode/flint-40b-free" in created(fakes)[-1]


def test_an_agent_the_grove_does_not_offer_is_refused_before_anything_is_made(sb, repo, grove_mod, in_herdr, monkeypatch):
    with pytest.raises(grove_mod.Fail, match='--agent is "codez": grove knows no agent "codez"'):
        quick(grove_mod, "Nope", agent="codez")
    assert not (sb.dev / "demo" / "quick-Nope").exists()

    monkeypatch.setitem(grove_mod.PACK, "agents", ["claude"])  # this pack offers Claude Code only
    with pytest.raises(grove_mod.Fail, match=r'--agent is "opencode": this grove starts claude \(pack.json\'s "agents"\)'):
        quick(grove_mod, "Nope", agent="opencode")
    assert not (sb.dev / "demo" / "quick-Nope").exists()
    for cmd in (grove_mod.cmd_new_ticket, grove_mod.cmd_new_review):
        with pytest.raises(grove_mod.Fail, match="--agent"):
            cmd(argparse.Namespace(repo="demo", ticket="PROJ-1", shortname="X", pr="7", agent="opencode"))

    (sb.tool / "config.json").write_text(json.dumps({"agent": "opencode"}), encoding="utf-8")
    with pytest.raises(grove_mod.Fail, match='config.json: "agent" is "opencode"'):
        grove_mod.default_agent()

    monkeypatch.setitem(grove_mod.PACK, "agents", ["opencode", "codex-ish"])
    with pytest.raises(grove_mod.Fail, match='"agents" names codex-ish, which grove cannot start'):
        grove_mod.offered_agents()
    monkeypatch.setitem(grove_mod.PACK, "agents", "opencode")
    with pytest.raises(grove_mod.Fail, match='"agents" is a list of agent kinds'):
        grove_mod.offered_agents()


def test_the_pack_picks_the_kinds_and_the_default(sb, repo, grove_mod, monkeypatch):
    assert grove_mod.offered_agents() == ["claude", "opencode", "agy", "codex"] and grove_mod.default_agent() == "claude"
    monkeypatch.setitem(grove_mod.PACK, "agents", ["opencode", "claude", "opencode"])
    assert grove_mod.offered_agents() == ["opencode", "claude"] and grove_mod.default_agent() == "opencode"
    (sb.tool / "config.json").write_text(json.dumps({"agent": "claude"}), encoding="utf-8")
    assert grove_mod.default_agent() == "claude"  # config.json's choice, among the pack's
    feature = grove_mod.agents_feature()
    assert feature["default"] == "claude" and [k["kind"] for k in feature["kinds"]] == ["opencode", "claude"]
    assert feature["kinds"][0]["name"] == "OpenCode"
    assert grove_mod.resume_hint("opencode") == "an OpenCode session resumes with 'opencode --continue'"
    assert "opencode" in grove_mod.HOLDER_ALLOWLIST


def test_grove_model_will_not_type_a_model_into_opencode(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    fakes.panes[0].update(agent="opencode", agent_status="idle")
    with pytest.raises(grove_mod.Fail, match=r"OpenCode takes no model by name.*grove open demo PROJ-9-Feature --model x/y"):
        grove_mod.cmd_model(argparse.Namespace(model="x/y", repo="demo", target="PROJ-9", default=None))
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]


def test_board_json_and_info_name_the_agent(sb, repo, grove_mod, fakes, capsys):
    board_world(sb, repo, fakes)
    fakes.panes[0]["agent"] = "opencode"
    grove_mod.board_json(None, True)
    doc = json.loads(capsys.readouterr().out)
    rows = {r["folder"]: r for r in doc["rows"]}
    assert rows["PROJ-9-Feature"]["agents"] == ["opencode"]
    assert rows["quick-Plain"]["agents"] == ["claude"]
    assert rows["review-PR7"]["agents"] == []
    agents = doc["grove"]["features"]["agents"]
    assert agents["available"] and agents["default"] == "claude"
    assert [k["kind"] for k in agents["kinds"]] == ["claude", "opencode", "agy", "codex"]


def test_help_lists_agent(sb, repo):
    for cmd in ("new-ticket", "new-quick", "new-review", "open", "epic"):
        assert "--agent <agent>" in sb.grove(cmd, "--help").out, cmd
    assert "agents" in sb.grove("info").out
