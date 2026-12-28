"""grove tui's "Send feedback": the questions, the report shown, and `grove feedback` run
only as a dry run until the yes. grove's runs are recorded, so nothing is sent."""
from __future__ import annotations

from conftest import until
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui_actions import drive, pick, write

import grove_feedback as gf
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


def said(sb, grove_mod, fakes, monkeypatch, code, out):
    """What the TUI says when the filing (not the dry run) ends with code and out."""
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    notes = []

    async def go(app, pilot):
        run, notify = app.run_blocking, app.notify
        app.run_blocking = lambda argv, title: (code, out) if "--yes" in argv else run(argv, title)
        app.notify = lambda message, **kw: (notes.append((message, kw.get("severity"))), notify(message, **kw))
        await steps("", "y")(app, pilot)
        await until(pilot, lambda: notes, "the notice")

    drive(grove_mod, [go])
    return notes[-1]


def test_a_partial_upload_is_said_in_the_notice(sb, grove_mod, fakes, monkeypatch):  # noqa: F811
    url = "Filed: https://github.com/bareridge/grove/issues/7"
    message, severity = said(sb, grove_mod, fakes, monkeypatch, 0, f"{gf.PARTIAL} [x] failed\n{url}\n")
    assert message.startswith(gf.PARTIAL) and message.endswith(url) and severity == "warning"


def test_an_unknown_outcome_is_not_called_not_sent(sb, grove_mod, fakes, monkeypatch):  # noqa: F811
    message, _ = said(sb, grove_mod, fakes, monkeypatch, 1, f"gh did not answer in time. {gf.MAYBE}\n")
    assert message.startswith("Maybe sent: ")


def test_the_classic_board_is_as_it_was():
    assert not any(b.action == "feedback" for b in grove_tui.ClassicBoardScreen.BINDINGS)
