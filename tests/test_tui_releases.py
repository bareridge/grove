"""grove tui's repos screen: R shows each repo's unreleased PRs and a release in progress with its next step. It only reads:
the saved state and the local clones (grove_release.all_status), never grove release itself."""
from __future__ import annotations

import sys

from conftest import CHECKOUT
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui_actions import drive, until  # noqa: F401 (fixture)

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402

ROWS = [{"repo": "demo", "last_tag": "v0.1.0", "unreleased": [{"number": 3, "title": "Add a"}, {"number": 4, "title": "Fix b"}],
         "in_progress": {"tag": "v0.1.1", "pr_url": "https://github.com/acme/demo/pull/99", "next": "merge the release PR (a person's step)"}},
        {"repo": "tool", "last_tag": None, "unreleased": [], "in_progress": None},
        {"repo": "odd", "last_tag": "v1.0.0", "unreleased": [], "why": "origin/edge is not there", "in_progress": None}]


def test_r_shows_releases_and_runs_nothing(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    rel = grove_mod.sibling_module("grove_release")
    monkeypatch.setattr(rel, "all_status", lambda g: ROWS)
    seen = {}

    async def go(app, pilot):
        await until(pilot, lambda: isinstance(app.screen, grove_tui.ReposScreen) and app.screen.rows, "the repos")
        await pilot.press("R")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Releases), "the releases")
        table = app.screen.query_one(grove_tui.DataTable)
        seen["rows"] = [[str(c) for c in table.get_row_at(i)] for i in range(table.row_count)]
        seen["prs"] = str(app.screen.query_one("#release-prs").render())
        await pilot.press("down", "down")
        await pilot.pause(0.2)
        seen["odd"] = str(app.screen.query_one("#release-prs").render())
        await pilot.press("escape")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.ReposScreen), "back")

    ran = drive(grove_mod, [go], start="repos")
    assert seen["rows"][0] == ["demo", "v0.1.0", "2", "v0.1.1", "merge the release PR (a person's step)"]
    assert seen["rows"][1] == ["tool", "none", "0", "", ""]
    assert seen["rows"][2][2] == "could not read" and "could not read" in seen["odd"] and "origin/edge is not there" in seen["odd"]
    assert "#3 Add a" in seen["prs"] and "#4 Fix b" in seen["prs"]
    assert ran.argv == []  # no grove command was run from the tui


def test_the_classic_repos_help_does_not_advertise_r():
    assert "releases:" in grove_tui.repos_help(False)
    assert "releases:" not in grove_tui.repos_help(True) and grove_tui.repos_help(True).count("\n") == grove_tui.repos_help(False).count("\n") - 1
    assert not any(b.key == "R" for b in grove_tui.ClassicReposScreen.BINDINGS)
