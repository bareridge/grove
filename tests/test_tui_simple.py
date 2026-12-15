"""GH-24: the short footer, the actions menu, the view switcher, help generated from
the bindings, and the old keys still working."""
from __future__ import annotations

import sys

import pytest

from conftest import CHECKOUT, until  # noqa: F401
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui_actions import drive, pick, select  # noqa: F401

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402

SHOWN = {"board": ["enter", "n", "space", "slash", "question_mark", "q"]}


def footer_keys(cls) -> list[str]:
    return [b.key for b in cls.BINDINGS if b.show]


def test_footers_are_short():
    assert footer_keys(grove_tui.BoardScreen) == SHOWN["board"]
    assert len(footer_keys(grove_tui.EpicScreen)) <= 6
    assert len(footer_keys(grove_tui.ReposScreen)) <= 7
    for cls in (grove_tui.BoardScreen, grove_tui.EpicScreen, grove_tui.ReposScreen):
        assert {"enter", "n", "question_mark", "q"} <= set(footer_keys(cls))


# every letter the screens bound before this change: still bound, to the same action
OLD_BOARD = {"q": "app.quit", "n": "app.new_work", "enter": "open", "o": "open_pr", "t": "open_ticket", "f": "finish",
             "m": "model", "x": "remove", "X": "prune", "c": "park", "u": "nudge", "v": "serve", "w": "web", "p": "app.repos",
             "slash": "filter", "a": "needs_you", "R": "reviews", "P": "mine", "e": "epic", "E": "app.epics", "M": "machine",
             "question_mark": "help", "escape": "clear", "g": "group", "s": "sort", "r": "app.refresh", "l": "app.toggle_log",
             "j": "down", "k": "up"}
OLD_EPIC = {"q": "app.quit", "b": "back", "escape": "back", "enter": "work", "a": "add", "m": "merge", "d": "done", "s": "sort",
            "o": "open_pr", "t": "open_ticket", "u": "nudge", "E": "app.epics", "r": "reload", "question_mark": "help",
            "l": "app.toggle_log", "j": "down", "k": "up"}
OLD_REPOS = {"q": "app.quit", "b": "back", "escape": "back", "space": "toggle", "e": "edit", "u": "undo", "a": "add", "c": "clone",
             "p": "pull", "f": "fetch", "i": "install", "E": "app.epics", "question_mark": "help", "l": "app.toggle_log",
             "r": "reload"}


@pytest.mark.parametrize("cls, old", [(grove_tui.BoardScreen, OLD_BOARD), (grove_tui.EpicScreen, OLD_EPIC),
                                      (grove_tui.ReposScreen, OLD_REPOS)])
def test_every_old_key_still_does_what_it_did(cls, old):
    bound = {b.key: b.action for b in cls.BINDINGS}
    for key, action in old.items():
        assert bound.get(key) == action, f"{cls.__name__}: {key} was {action}, is {bound.get(key)}"


def test_help_lists_every_binding():
    for cls in (grove_tui.BoardScreen, grove_tui.EpicScreen, grove_tui.ReposScreen):
        text = grove_tui.keys_help(cls)
        for b in cls.BINDINGS:
            assert b.description in text, f"{cls.__name__}: {b.key} ({b.description}) missing from ?"


def test_space_lists_only_what_applies_to_the_row(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        screen = app.board_screen
        for folder in [k.split("\0")[-1] for k, _ in app.shown]:
            select(app, folder)
            await pilot.pause(0.1)
            seen[folder] = [a for a, _, _ in screen.menu_items()]
        await pilot.press("space")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "the actions menu")
        seen["labels"] = [o[1] for o in app.screen.options]
        await pilot.press("escape")

    drive(grove_mod, [go])
    rows = {k: v for k, v in seen.items() if k != "labels" and "open" in v}   # a repo's header line is no row
    assert rows and all("remove" in v and "prune" in v for v in rows.values())
    assert any("open_pr" in v for v in rows.values()) and any("open_pr" not in v for v in rows.values())
    assert seen["labels"] and "Remove" in seen["labels"]


def test_tab_switches_the_view(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await pilot.press("tab")
        await pick(app, pilot, "needs")
        assert app.only_needs
        await pilot.press("tab")
        await pick(app, pilot, "all")
        assert not app.only_needs

    drive(grove_mod, [go])


def test_old_key_a_still_toggles_needs_you(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await pilot.press("a")
        assert app.only_needs
        await pilot.press("a")
        assert not app.only_needs

    drive(grove_mod, [go])


def test_grove_ui_is_grove_tui_on_its_repos_screen(grove_mod, monkeypatch):
    calls = []
    monkeypatch.setattr(grove_tui, "run", lambda g, repo, start="board": calls.append((repo, start)))
    monkeypatch.setattr(grove_mod.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(grove_mod.sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setitem(sys.modules, "grove_tui", grove_tui)
    monkeypatch.setitem(sys.modules, grove_mod.__name__, grove_mod)
    grove_mod.cmd_ui(None)
    assert calls == [(None, "repos")]


def test_grove_ui_piped_keeps_the_line_menu(grove_mod, monkeypatch):
    ran = []
    monkeypatch.setattr(grove_mod.sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(grove_mod, "ui_home", lambda: ran.append("menu"))
    grove_mod.cmd_ui(None)
    assert ran == ["menu"]
