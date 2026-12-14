"""grove policy's changes (--set, --reset, --share, --here), grove open, and
grove ui with piped input (the line-by-line menu, not the TUI)."""
from __future__ import annotations

import argparse
import json

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)


def local_json(sb) -> list[dict]:
    path = sb.tool / "repos.local.json"
    return json.loads(path.read_text(encoding="utf-8"))["repos"] if path.exists() else None


def config(sb) -> dict:
    return json.loads((sb.tool / "config.json").read_text(encoding="utf-8"))


def test_set_overrides_this_environment_only_and_reset_undoes_it(sb, repo):
    sb.grove("policy", "demo", "--set", "directPush=true", "--set", "scope=personal")
    assert local_json(sb) == [{"name": "demo", "directPush": True, "scope": "personal"}]
    assert json.loads((sb.tool / "repos.json").read_text(encoding="utf-8"))["repos"][0]["directPush"] is False
    out = sb.grove("policy", "demo").out
    assert "directPush true (repos.json: false)" in out

    # Setting a value back to repos.json's drops it from the override; nothing left drops the entry.
    sb.grove("policy", "demo", "--set", "scope=work")
    assert local_json(sb) == [{"name": "demo", "directPush": True}]
    r = sb.grove("policy", "demo", "--reset")
    assert "is as repos.json has it" in r.out and local_json(sb) == []
    assert "nothing to override" in sb.grove("policy", "demo", "--set", "directPush=false").out


def test_set_no_tracker_makes_every_change_quick(sb, repo):
    sb.grove("policy", "demo", "--set", "tracker=none")
    assert local_json(sb) == [{"name": "demo", "tracker": None, "defaultChange": "quick"}]
    assert "cannot apply" in sb.grove("policy", "demo", "--set", "tracker=none", "--set", "defaultChange=ticket", ok=False).err


@pytest.mark.parametrize("args, says", [
    (["--set", "nope=1"], "the key one of"),
    (["--set", "scope=everyone"], "scope is one of work, personal"),
    (["--set", "tracker=jira:it"], "is not a tracker"),
    (["--share"], "--share proposes --set's values"),
    (["--share", "--reset", "--set", "scope=work"], "--share proposes --set's values"),
])
def test_set_refuses_what_it_cannot_write(sb, repo, args, says):
    assert says in sb.grove("policy", "demo", *args, ok=False).err
    assert local_json(sb) is None


def test_set_needs_a_repo_and_a_known_one(sb, repo):
    assert "change one repo" in sb.grove("policy", "--set", "scope=work", ok=False).err
    assert "add-repo nope adds it" in sb.grove("policy", "nope", "--set", "scope=work", ok=False).err


def test_an_old_config_json_entry_moves_to_repos_local_json_when_set(sb, repo):
    (sb.tool / "config.json").write_text(json.dumps({"repos": [
        "demo", {"name": "mine", "url": "https://example.invalid/mine.git", "tracker": None, "defaultChange": "quick"}]}), encoding="utf-8")
    sb.grove("policy", "mine", "--set", "tracker=github:me/mine", "--set", "defaultChange=ticket", "--set", "directPush=true")
    assert config(sb)["repos"] == ["demo", "mine"]
    assert local_json(sb) == [{"name": "mine", "url": "https://example.invalid/mine.git", "tracker": {"type": "github", "repo": "me/mine"},
                               "defaultChange": "ticket", "directPush": True}]
    assert "add-repo mine --share" in sb.grove("policy", "mine", "--reset", ok=False).err


def test_a_repo_of_your_own_is_edited_in_place(sb, repo):
    (sb.tool / "repos.local.json").write_text(json.dumps({"repos": [
        {"name": "mine", "url": "https://example.invalid/mine.git", "tracker": None, "defaultChange": "quick"}]}), encoding="utf-8")
    sb.grove("policy", "mine", "--set", "directPush=true", "--set", "scope=personal")
    assert local_json(sb) == [{"name": "mine", "url": "https://example.invalid/mine.git", "tracker": None, "defaultChange": "quick",
                               "directPush": True, "scope": "personal"}]
    assert "add-repo mine --share" in sb.grove("policy", "mine", "--reset", ok=False).err
    assert "add-repo mine --share" in sb.grove("policy", "mine", "--share", "--set", "scope=work", ok=False).err
    assert not (sb.tool / "config.json").exists()


def test_here_lists_a_repo_in_config_json_or_not(sb, repo):
    sb.add_repo("tool", clone=False)
    r = sb.grove("policy", "demo", "--here", "off")
    assert "creating" in r.out and "base clone stays" in r.out
    assert config(sb)["repos"] == ["tool"]
    r = sb.grove("policy", "demo", "--here", "on")
    assert config(sb)["repos"] == ["tool", "demo"]
    assert "grove add-repo clones it" in sb.grove("policy", "tool", "--here", "on").out
    (sb.tool / "config.json").write_text(json.dumps({"repos": [{"name": "mine", "url": "u"}]}), encoding="utf-8")
    sb.grove("policy", "mine", "--here", "off")
    assert config(sb)["repos"] == [{"name": "mine", "url": "u", "off": True}]
    sb.grove("policy", "mine", "--here", "on")
    assert config(sb)["repos"] == [{"name": "mine", "url": "u"}]


def test_share_opens_a_repos_json_pr(sb, repo):
    """--share commits the change in team-pack's quick-Policy-<repo> worktree,
    pushes it and opens the PR (the gh stub refuses pr create: grove says so)."""
    ds = sb.add_repo("team-pack", files={"repos.json": json.dumps({"repos": sb.repos}, indent=2) + "\n"})
    r = sb.grove("policy", "demo", "--set", "directPush=true", "--share")
    wt = sb.dev / "team-pack" / "quick-Policy-demo"
    assert wt.is_dir() and "committed on quick-Policy-demo" in r.out
    assert next(e for e in json.loads((wt / "repos.json").read_text(encoding="utf-8"))["repos"] if e["name"] == "demo")["directPush"] is True
    assert sb.git("log", "-1", "--format=%s", cwd=wt) == "repos.json: demo directPush true"
    assert local_json(sb) is None  # shared, not overridden here
    assert ds.is_dir()


def test_open_needs_herdr(sb, repo):
    sb.grove("new-quick", "demo", "Thing")
    assert "inside herdr only" in sb.grove("open", "demo", "quick-Thing", ok=False).err


def test_open_switches_to_the_workspace_or_opens_one(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setattr(grove_mod, "herdr_bin", lambda: "herdr")
    grove_mod.cmd_open(argparse.Namespace(repo="demo", target="PROJ-9"))  # a key naming one folder
    assert ("herdr", "workspace", "focus", "w1") in fakes.calls
    grove_mod.cmd_open(argparse.Namespace(repo="demo", target="quick-Plain"))
    made = next(w for w in fakes.workspaces if w["label"] == "quick-Plain (demo)")
    create = next(c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create"))
    assert "--no-focus" not in create  # opened and switched to
    assert any(p["workspace_id"] == made["workspace_id"] and p["agent"] == "claude" for p in fakes.panes)
    with pytest.raises(grove_mod.Fail, match="No worktree 'nope'"):
        grove_mod.cmd_open(argparse.Namespace(repo="demo", target="nope"))
    with pytest.raises(grove_mod.Fail, match="is ambiguous"):
        grove_mod.cmd_open(argparse.Namespace(repo="demo", target="quick"))


def test_ui_with_piped_input_is_still_the_line_menu(sb, repo):
    r = sb.grove("ui")  # stdin is not a terminal: no TUI; end of input quits the menu
    assert "grove ui - repos" in r.out and "[u] up to date?" in r.out


def test_set_auto_review(sb, repo):
    sb.grove("policy", "demo", "--set", "autoReview=true")
    assert local_json(sb) == [{"name": "demo", "autoReview": True}]
    out = sb.grove("policy", "demo").out
    assert "AUTOREVIEW" in out and "autoReview true (repos.json: false)" in out
    assert "autoReview is one of true, false" in sb.grove("policy", "demo", "--set", "autoReview=yes", ok=False).err
