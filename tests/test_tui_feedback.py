"""grove tui's "Send feedback": the questions, the report shown, and `grove feedback` run
only as a dry run until the yes. grove's runs are recorded, so nothing is sent."""
from __future__ import annotations

from conftest import until
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui_actions import drive, pick, write

import grove_tui

TOO_OLD = "This gh is too old to send pictures"


async def answer(app, pilot, value):
    await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), "a picture's path")
    screen = app.screen
    screen.query_one(grove_tui.Input).value = value
    await pilot.press("enter")
    await until(pilot, lambda: app.screen is not screen)


async def report(app, pilot, key):
    await until(pilot, lambda: type(app.screen).__name__ == "Report", "the report to confirm")
    screen = app.screen
    await pilot.press(key)
    await until(pilot, lambda: app.screen is not screen)


def steps(picture, key):
    async def go(app, pilot):
        await pilot.press("F")
        await pick(app, pilot, "app")
        await pick(app, pilot, "bug")
        await write(app, pilot, "--it broke")
        await answer(app, pilot, picture)
        if picture:
            await answer(app, pilot, "")
        await report(app, pilot, key)
    return go


def test_a_no_leaves_it_at_the_dry_run(sb, grove_mod, fakes, monkeypatch, tmp_path):  # noqa: F811
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"x")
    ran = drive(grove_mod, [steps(str(shot), "n")])
    assert ran.argv == [["feedback", "--bug", "--app", f"--screenshot={shot}", "--dry-run", "--", "--it broke"]]


def test_a_yes_files_it(sb, grove_mod, fakes, monkeypatch):  # noqa: F811
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    ran = drive(grove_mod, [steps("", "y")])
    assert ran.argv == [["feedback", "--bug", "--app", "--dry-run", "--", "--it broke"],
                        ["feedback", "--bug", "--app", "--yes", "--", "--it broke"]]


def test_the_classic_board_is_as_it_was():
    assert not any(b.action == "feedback" for b in grove_tui.ClassicBoardScreen.BINDINGS)
