"""Plugin discovery (grove plugin contract 1): a pack declares plugins in
pack.json's "plugins" and grove info publishes them, text and --json
(features.plugins), each with whether its program is on PATH here. grove never
runs a plugin: a client (Grove Mobile's bridge) does."""
from __future__ import annotations

import json
import os
import stat

import pytest

from test_board import fakes, grove_mod  # noqa: F401 (fixtures)

LICHEN = {"id": "lichen", "name": "Lichen", "command": ["grove-lichen"], "contract": 1}


def on_path(tmp_path, monkeypatch, name: str) -> None:
    """A program called name on PATH (and only that folder), never run."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / (name + (".cmd" if os.name == "nt" else ""))
    exe.write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\nexit 1\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(bin_dir))


def test_a_pack_without_plugins_has_none(sb, repo, grove_mod):
    assert grove_mod.pack_plugins() == [] and grove_mod.plugins_feature() == []
    assert grove_mod.CONTRACTS["plugins"] == 1


def test_plugins_are_published_with_whether_their_program_is_here(sb, repo, grove_mod, tmp_path, monkeypatch):
    monkeypatch.setitem(grove_mod.PACK, "plugins", [
        LICHEN,
        {"id": "moss", "name": "Moss", "command": ["grove-moss", "--quiet"], "contract": 1},
        {"id": "fern", "name": "Fern", "command": ["grove-lichen"], "contract": 2}])
    on_path(tmp_path, monkeypatch, "grove-lichen")
    rows = {p["id"]: p for p in grove_mod.plugins_feature()}
    assert rows["lichen"] == {**LICHEN, "available": True, "why": ""}
    assert rows["moss"]["command"] == ["grove-moss", "--quiet"]
    assert not rows["moss"]["available"] and rows["moss"]["why"] == "grove-moss is not on PATH"
    assert not rows["fern"]["available"] and "plugin contract 2; this grove knows 1" in rows["fern"]["why"]
    assert list(rows) == ["lichen", "moss", "fern"]  # the pack's order


@pytest.mark.parametrize("plugins, message", [
    ("lichen", '"plugins" is a list of plugins'),
    (["lichen"], r'"plugins"\[0\] is a plugin'),
    ([{**LICHEN, "id": "Lichen Chat"}], r'"plugins"\[0\]: "id" is the plugin\'s id'),
    ([LICHEN, LICHEN], r'"plugins"\[1\]: "id" "lichen" is declared twice'),
    ([{**LICHEN, "name": ""}], r'"plugins"\[0\]: "name"'),
    ([{**LICHEN, "command": "grove-lichen"}], r'"plugins"\[0\]: "command" is the plugin\'s program'),
    ([{**LICHEN, "command": []}], r'"plugins"\[0\]: "command"'),
    ([{**LICHEN, "contract": "1"}], r'"plugins"\[0\]: "contract"'),
    ([{**LICHEN, "contract": True}], r'"plugins"\[0\]: "contract"'),
])
def test_a_wrong_declaration_is_refused_naming_the_file_and_key(sb, repo, grove_mod, monkeypatch, plugins, message):
    monkeypatch.setitem(grove_mod.PACK, "plugins", plugins)
    with pytest.raises(grove_mod.Fail, match="pack.json: " + message):
        grove_mod.pack_plugins()
    assert grove_mod.plugins_feature() == []  # --json still answers, with none


def test_grove_info_lists_them(sb, repo, grove_mod, tmp_path, monkeypatch, capsys):
    import argparse
    monkeypatch.setitem(grove_mod.PACK, "plugins", [LICHEN, {**LICHEN, "id": "moss", "command": ["grove-moss"]}])
    on_path(tmp_path, monkeypatch, "grove-lichen")
    grove_mod.cmd_info(argparse.Namespace(name=None, json=True))
    doc = json.loads(capsys.readouterr().out)
    assert doc["contracts"]["plugins"] == 1
    assert [(p["id"], p["available"]) for p in doc["features"]["plugins"]] == [("lichen", True), ("moss", False)]
    grove_mod.cmd_info(argparse.Namespace(name=None, json=False))
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("plugins"))
    assert "lichen, moss (no: grove-moss is not on PATH)" in line

    monkeypatch.setitem(grove_mod.PACK, "plugins", "lichen")
    grove_mod.cmd_info(argparse.Namespace(name=None, json=False))
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("plugins"))
    assert 'no: ' in line and '"plugins" is a list of plugins' in line


def test_grove_info_without_plugins_says_so(sb, repo):
    out = sb.grove("info").out
    assert any(x.split() == ["plugins", "-"] for x in out.splitlines())
    assert json.loads(sb.grove("info", "--json").out)["features"]["plugins"] == []


def test_release_steps_are_checked_and_published(sb, repo):
    import json as _json
    pack = _json.loads((sb.tool / "pack.json").read_text(encoding="utf-8"))
    pack["plugins"] = [{"id": "steps", "name": "Steps", "command": ["grove-steps"], "contract": 1,
                        "releaseSteps": {"before-tag": "check", "after-publish": "tell"}}]
    (sb.tool / "pack.json").write_text(_json.dumps(pack), encoding="utf-8")
    row = _json.loads(sb.grove("info", "--json").out)["features"]["plugins"][0]
    assert row["releaseSteps"] == {"before-tag": "check", "after-publish": "tell"}
    pack["plugins"][0]["releaseSteps"] = {"during": "no"}
    (sb.tool / "pack.json").write_text(_json.dumps(pack), encoding="utf-8")
    assert _json.loads(sb.grove("info", "--json").out)["features"]["plugins"] == []
