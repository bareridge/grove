"""grove model: config.json's "model", the default every claude grove starts
gets (claude --model), --model on the commands that start one, and switching a
running claude's model through herdr (faked as in test_board)."""
from __future__ import annotations

import argparse
import json

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)


def config(sb) -> dict:
    return json.loads((sb.tool / "config.json").read_text(encoding="utf-8"))


def test_the_default_model_is_set_shown_and_dropped(sb, repo):
    assert "No default model in config.json" in sb.grove("model").out
    sb.grove("model", "--default", "opus")
    assert config(sb) == {"model": "opus"}
    assert "New claudes start on opus" in sb.grove("model").out
    # The file's other keys stay, in their order, and a CRLF file stays CRLF.
    (sb.tool / "config.json").write_bytes(b'{\r\n  "profile": "x",\r\n  "model": "opus",\r\n  "repos": [\r\n    "demo"\r\n  ]\r\n}\r\n')
    sb.grove("model", "--default", " fable ")
    assert list(config(sb).items()) == [("profile", "x"), ("model", "fable"), ("repos", ["demo"])]
    assert b"\r\n" in (sb.tool / "config.json").read_bytes()
    sb.grove("model", "--default", "none")
    assert list(config(sb)) == ["profile", "repos"]
    assert sb.grove("model", "--default", " ", ok=False).text.count("--default <model>|none") == 1
    (sb.tool / "config.json").write_text(json.dumps({"model": 5}), encoding="utf-8")
    assert '"model" is a model Claude Code accepts' in sb.grove("model", ok=False).text


def test_grove_starts_claude_on_the_default_model_or_the_one_asked(sb, repo, grove_mod, fakes):
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"

    def started() -> tuple:
        return [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert grove_mod.herdr_open("demo", path, "1/1")
    assert "--model" not in started()  # no default: Claude Code's own
    fakes.workspaces.clear()  # an existing workspace is left alone, so each open starts afresh
    (sb.tool / "config.json").write_text(json.dumps({"model": "opus"}), encoding="utf-8")
    assert grove_mod.herdr_open("demo", path, "1/1")
    assert started()[-3:] == ("--", "--model", "opus")
    fakes.workspaces.clear()
    assert grove_mod.herdr_open("demo", path, "1/1", model="fable")  # --model on the command wins
    assert started()[-3:] == ("--", "--model", "fable")
    for cmd in ("new-ticket", "new-quick", "new-review", "open"):
        assert "[--model <model>]" in sb.grove(cmd, "--help").out, cmd


def test_grove_model_switches_an_idle_claude_or_opens_one_on_the_model(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")

    def switch(model, repo_, target):
        grove_mod.cmd_model(argparse.Namespace(model=model, repo=repo_, target=target, default=None))

    def typed() -> list:
        return [c[3:] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]
    with pytest.raises(grove_mod.Fail, match="working: let it finish"):
        switch("opus", "demo", "PROJ-9-Feature")
    with pytest.raises(grove_mod.Fail, match="blocked: answer its prompt"):
        switch("opus", "demo", "quick-Plain")
    assert typed() == []
    fakes.panes[0]["agent_status"] = "idle"
    switch("opus", "demo", "PROJ-9")  # by its key
    assert typed() == [("p1", "/model opus")]
    switch("haiku", "demo", "quick-Integration")  # no workspace: one is opened with claude on it
    assert [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1][-3:] == ("--", "--model", "haiku")
    assert fakes.workspaces[-1]["label"] == "quick-Integration (demo)"
    monkeypatch.delenv("HERDR_ENV")
    with pytest.raises(grove_mod.Fail, match="through herdr"):
        switch("opus", "demo", "PROJ-9")
