"""trust_folder: a new worktree is pre-trusted for Claude Code, so its agent
starts without the folder trust prompt."""
from __future__ import annotations

import json

from test_board import grove_mod  # noqa: F401 (fixture)


def test_trusts_a_folder_and_keeps_the_rest(sb, grove_mod, tmp_path):
    cfg = sb.home / ".claude.json"
    cfg.write_text(json.dumps({"theme": "dark", "projects": {"/other": {"hasTrustDialogAccepted": False}}}))
    tree = tmp_path / "quick-X"
    grove_mod.trust_folder(tree)
    data = json.loads(cfg.read_text())
    assert data["theme"] == "dark"
    assert data["projects"]["/other"] == {"hasTrustDialogAccepted": False}
    assert data["projects"][str(tree)]["hasTrustDialogAccepted"] is True
    mtime = cfg.stat().st_mtime_ns
    grove_mod.trust_folder(tree)  # already trusted: the file is not rewritten
    assert cfg.stat().st_mtime_ns == mtime


def test_makes_the_file_when_there_is_none(sb, grove_mod, tmp_path):
    grove_mod.trust_folder(tmp_path / "quick-X")
    data = json.loads((sb.home / ".claude.json").read_text())
    assert data["projects"][str(tmp_path / "quick-X")]["hasTrustDialogAccepted"] is True


def test_uses_claude_config_dir(sb, grove_mod, tmp_path, monkeypatch):
    conf = tmp_path / "conf"
    conf.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf))
    grove_mod.trust_folder(tmp_path / "quick-X")
    assert (conf / ".claude.json").exists()
    assert not (sb.home / ".claude.json").exists()


def test_leaves_an_unreadable_file_alone(sb, grove_mod, tmp_path, capsys):
    cfg = sb.home / ".claude.json"
    cfg.write_text("{not json")
    grove_mod.trust_folder(tmp_path / "quick-X")
    assert cfg.read_text() == "{not json"
    assert "could not pre-trust" in capsys.readouterr().err
