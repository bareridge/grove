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


# every letter the screens bound before this change: still bound, to the same action (X: prune, which the wrap-up replaced, GH-34)
OLD_BOARD = {"q": "app.quit", "n": "app.new_work", "enter": "open", "o": "open_pr", "t": "open_ticket", "f": "finish",
             "m": "model", "x": "remove", "X": "wrap_up", "c": "park", "u": "nudge", "v": "serve", "w": "web", "p": "app.repos",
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
    assert rows and all("remove" in v and "wrap_up" in v for v in rows.values())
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
    monkeypatch.setattr(grove_tui, "run", lambda g, repo, start="board", classic=False: calls.append((repo, start)))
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


# --- --classic: today's tui, its own screens with the bindings as they were on edge --------

def rendered_footer(app) -> list[str]:
    """The keys the footer draws on the current screen."""
    return [w.key for w in app.screen.query(grove_tui.Footer).first().query("FooterKey")]


def test_classic_keeps_the_old_footer_and_the_default_has_the_new(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    def run(classic):
        async def go(app, pilot):
            seen[classic] = (type(app.screen).__name__, rendered_footer(app))
        ran = grove_tui.GroveTui(grove_mod, None, "board", classic)
        return ran, go

    import asyncio

    async def both():
        for classic in (False, True):
            app, step = run(classic)
            async with app.run_test(size=(140, 50)) as pilot:
                await until(pilot, lambda: bool(app.shown), "the board", seconds=120)
                # the footer draws its keys a moment after the board: on a slow runner (Windows) 0.2 s was not enough
                await until(pilot, lambda: bool(rendered_footer(app)), "the footer's keys", seconds=30)
                await step(app, pilot)
    asyncio.run(both())
    new, old = seen[False][1], seen[True][1]
    assert seen[False][0] == "BoardScreen" and seen[True][0] == "ClassicBoardScreen"
    assert new == ["enter", "n", "space", "slash", "question_mark", "q"] or len(new) <= 7
    assert len(old) > 12 and {"f", "x", "m", "c", "v", "w"} <= set(old)   # today's eighteen
    assert new != old and "space" in new and "space" not in old and "tab" not in old
    assert old[:3] == ["q", "n", "o"]   # edge's footer, in edge's order


def test_classic_bindings_are_edges_own():
    import subprocess
    # The tui as it was before the simple one (#25), pinned: origin/edge has the simple one now.
    src = subprocess.run(["git", "show", "472d10daa9178604ee932abd25da5f6085b5e9ae:grove_tui.py"], cwd=CHECKOUT, capture_output=True, text=True).stdout
    if not src:
        pytest.skip("the commit before #25 is not in this clone (a shallow checkout)")
    for cls, new in (("BoardScreen", grove_tui.ClassicBoardScreen), ("EpicScreen", grove_tui.ClassicEpicScreen),
                     ("ReposScreen", grove_tui.ClassicReposScreen)):
        body = src[src.index(f"class {cls}(Screen):"):]
        body = body[body.index("BINDINGS = ["):body.index("\n    ]\n")]
        old = [(k, a, d) for k, a, d in __import__("re").findall(r'Binding\("([^"]+)", "([^"]+)", "([^"]*)"', body)]
        mine = [(b.key, b.action, b.description) for b in new.BINDINGS if b.key not in ("tab", "shift+tab")]
        old = [("X", "wrap_up", "wrap up") if b == ("X", "prune", "prune") else b for b in old]  # GH-34: in --classic too
        assert mine == old   # Screen's own tab keys were inherited before; spelled out now


def test_classic_flag_reaches_the_tui(grove_mod, monkeypatch):
    calls = []
    monkeypatch.setattr(grove_tui, "run", lambda g, repo, start="board", classic=False: calls.append((repo, start, classic)))
    monkeypatch.setitem(sys.modules, grove_mod.__name__, grove_mod)
    monkeypatch.setattr(grove_mod, "tui_module", lambda name: grove_tui)
    monkeypatch.setattr(grove_mod.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(grove_mod.sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setitem(sys.modules, "grove_tui", grove_tui)
    p = grove_mod.parser()
    for argv in (["tui"], ["tui", "--classic"]):
        a = p.parse_args(argv)
        a.fn(a)
    a = p.parse_args(["ui", "--classic"])
    a.fn(a)
    a = p.parse_args(["ui"])
    a.fn(a)
    # GH-39: without the simpleTui flag the default is the classic tui; --simple forces the new one
    assert calls == [(None, "board", True), (None, "board", True), (None, "repos", True), (None, "repos", True)]


def test_add_a_machine_is_in_the_menu_not_the_footer():
    assert "A" not in footer_keys(grove_tui.BoardScreen)
    assert {b.key: b.action for b in grove_tui.BoardScreen.BINDINGS}["A"] == "add_machine"   # the key still works
    assert {b.key: b.action for b in grove_tui.ClassicBoardScreen.BINDINGS}["A"] == "add_machine"
    screen = grove_tui.BoardScreen.__new__(grove_tui.BoardScreen)
    screen.current = lambda: None
    class T: links = {}
    grove_tui.BoardScreen.tui = property(lambda self: T())
    try:
        assert "add_machine" in [a for a, _, _ in grove_tui.BoardScreen.menu_items(screen)]
    finally:
        del grove_tui.BoardScreen.tui
        grove_tui.BoardScreen.tui = property(lambda self: self.app)


def test_the_classic_boards_help_does_not_advertise_the_simple_boards_switch_keys():
    for key in ("S", "L", "T"):
        assert any(l.startswith(f"{key} ") for l in grove_tui.board_help(False).splitlines())
        assert not any(l.startswith(f"{key} ") for l in grove_tui.board_help(True).splitlines())
    assert grove_tui.board_help(True).count("\n") < grove_tui.board_help(False).count("\n")
