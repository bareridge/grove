"""grove pins (grove_pins): pins, names and use of agents kept by grove, and the order by use."""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

import grove_fs
import grove_pins as gp
from conftest import CHECKOUT  # noqa: F401 - puts the checkout on the path

DAY = 86400.0
T0 = 1_800_000_000.0


class Fail(Exception):
    pass


@pytest.fixture
def g(tmp_path):
    state = tmp_path / ".grove"
    state.mkdir()

    def newer(path, data=None):
        return isinstance(data, dict) and data.get("format", 1) > 1 if data is not None else (
            path.is_file() and '"format": 9' in path.read_text(encoding="utf-8"))
    return SimpleNamespace(STATE_DIR=state, Fail=Fail, read_json=lambda p: json.loads(grove_fs.read_text(p, "utf-8-sig")),
                           stamped=lambda d: {"format": 1, **d}, state_newer=newer)


def tree(tmp_path, name="quick-Example"):
    path = tmp_path / name
    path.mkdir(exist_ok=True)
    return path


def put(g, keys, action, now, **kw):
    fns = {"pin": lambda e, t: gp.set_entry(e, keys, t, pin=kw.get("on", True)),
           "name": lambda e, t: gp.set_entry(e, keys, t, name=kw["name"]),
           "open": lambda e, t: gp.open_entry(e, keys, t),
           "import": lambda e, t: gp.import_entry(e, keys, t, pin=kw.get("pin", False), name=kw.get("name", ""))}
    return gp.update(g, fns[action], now)


def test_a_pin_and_name_survive_a_new_session_and_a_new_pane(g, tmp_path):
    wt = tree(tmp_path)
    old = gp.keys_for("s1", "w1:p1", wt)
    put(g, old, "pin", T0)
    put(g, old, "name", T0, name="  Login page  ")
    for keys in (gp.keys_for("s2", "w1:p1", wt), gp.keys_for("s1", "w9:p3", wt), gp.keys_for(None, None, wt)):
        assert gp.look(gp.load(g), keys, T0) == {"name": "Login page", "pinned": True, "use": 0.0}
    # a resumed conversation is found wherever it runs
    assert gp.look(gp.load(g), ["s:s1"], T0)["pinned"]


def test_a_pane_in_no_worktree_is_known_by_its_pane_one_in_a_worktree_never_is(g, tmp_path):
    put(g, gp.keys_for("s1", "w1:p1"), "pin", T0)
    assert gp.look(gp.load(g), gp.keys_for("s2", "w1:p1"), T0)["pinned"]
    # herdr hands the pane id to another worktree's agent: it does not inherit the pin
    assert not gp.look(gp.load(g), gp.keys_for("s3", "w1:p1", tree(tmp_path)), T0)["pinned"]


def test_unpinning_is_not_undone_by_an_earlier_session(g, tmp_path):
    wt = tree(tmp_path)
    put(g, gp.keys_for("s1", "p", wt), "pin", T0)
    put(g, gp.keys_for("s2", "p", wt), "pin", T0, on=False)
    assert not gp.look(gp.load(g), gp.keys_for("s1", "p", wt), T0)["pinned"]
    put(g, gp.keys_for("s2", "p", wt), "name", T0, name="")
    assert gp.look(gp.load(g), gp.keys_for("s1", "p", wt), T0)["name"] == ""


def test_opens_close_together_are_one_and_a_count_halves_every_three_days(g, tmp_path):
    keys = gp.keys_for("s1", "p", tree(tmp_path))
    for i in range(5):
        entries = put(g, keys, "open", T0 + i * 60)
    assert entries["s:s1"]["count"] == 1
    entries = put(g, keys, "open", T0 + gp.OPEN_WINDOW)
    assert entries["s:s1"]["count"] == pytest.approx(2, abs=0.01)
    assert gp.score(entries["s:s1"], entries["s:s1"]["at"] + 3 * DAY) == pytest.approx(1, abs=0.01)


def test_use_orders_by_recent_use_and_does_not_change_as_time_passes(g, tmp_path):
    often, once = gp.keys_for("a", "p", tree(tmp_path, "a")), gp.keys_for("b", "p", tree(tmp_path, "b"))
    for i in range(3):
        put(g, often, "open", T0 + i * gp.OPEN_WINDOW)
    put(g, once, "open", T0 + 7 * DAY)
    entries = gp.load(g)
    a, b = gp.look(entries, often, T0 + 7 * DAY)["use"], gp.look(entries, once, T0 + 7 * DAY)["use"]
    assert b > a > 0  # one open today beats three a week ago
    assert gp.look(entries, once, T0 + 9 * DAY)["use"] == b


def test_faded_use_is_forgotten_and_a_gone_pin_is_dropped(g, tmp_path):
    wt = tree(tmp_path)
    keys = gp.keys_for("s1", "p", wt)
    put(g, keys, "open", T0)
    put(g, keys, "pin", T0)
    entries = put(g, gp.keys_for("x", "q"), "pin", T0 + 30 * DAY)
    assert "count" not in entries["s:s1"] and entries["s:s1"]["pin"]
    wt.rmdir()
    entries = put(g, gp.keys_for("x", "q"), "pin", T0 + 30 * DAY + gp.GONE_AFTER + 1)
    assert not [k for k in entries if k.startswith("w:")] and "s:s1" not in entries


def test_a_pin_of_a_worktree_still_there_is_kept(g, tmp_path):
    keys = gp.keys_for(None, None, tree(tmp_path))
    put(g, keys, "pin", T0)
    entries = put(g, gp.keys_for("x", "q"), "pin", T0 + 2 * gp.GONE_AFTER)
    assert gp.look(entries, keys, T0 + 2 * gp.GONE_AFTER)["pinned"]


def test_an_import_never_overwrites_what_grove_has(g, tmp_path):
    keys = gp.keys_for("s1", "p", tree(tmp_path))
    put(g, keys, "name", T0, name="Mine")
    put(g, keys, "pin", T0, on=False)
    put(g, keys, "import", T0, pin=True, name="Phone's")
    assert gp.look(gp.load(g), keys, T0) == {"name": "Mine", "pinned": False, "use": 0.0}
    other = gp.keys_for("s2", "p2")
    put(g, other, "import", T0, pin=True, name="Phone's")
    assert gp.look(gp.load(g), other, T0) == {"name": "Phone's", "pinned": True, "use": 0.0}


@pytest.mark.parametrize("text", ["", "{not json", "[1]", '{"entries": 3}', '{"entries": {"s:a": 5, "s:b": {"pin": "yes", "count": "x"}}}'])
def test_a_damaged_file_is_an_empty_one(g, text):
    gp.pins_path(g).write_text(text, encoding="utf-8")
    assert gp.load(g) == {}
    assert "s:a" in put(g, ["s:a"], "pin", T0)


def test_a_newer_file_is_left_alone(g):
    text = '{"format": 9, "entries": {}}'
    gp.pins_path(g).write_text(text, encoding="utf-8")
    assert gp.load(g) == {}
    with pytest.raises(Fail):
        put(g, ["s:a"], "pin", T0)
    assert gp.pins_path(g).read_text(encoding="utf-8") == text


def test_writers_at_once_lose_nothing(g):
    def write(i):
        put(g, [f"s:{i}"], "pin", T0)
    threads = [threading.Thread(target=write, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(gp.load(g)) == 20


def test_the_order():
    rows = {"stale-pinned": (True, False, "stale", 0), "needs": (False, True, "parked", 1), "used": (False, False, "in review", 9),
            "active": (False, False, "active", 2), "parked": (False, False, "parked", 50), "stale": (False, False, "stale", 50),
            "done": (False, False, "done", 50), "reviewed": (False, False, "reviewed", 50), "removing": (False, False, "removing", 50)}
    order = sorted(reversed(list(rows)), key=lambda k: gp.order_key(*rows[k]))
    assert order == ["stale-pinned", "needs", "used", "active", "parked", "stale", "done", "reviewed", "removing"]


# --- grove pins and the board over a fake world -----------------------------------

import grove_tui  # noqa: E402
from fake_board import fake_board_world  # noqa: E402
from test_board import fakes, grove_mod  # noqa: E402,F401 (fixtures)
from test_tui import drive, folders  # noqa: E402


def test_pins_by_pane_and_by_worktree_and_the_board_carries_them(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    g = grove_mod
    mod = g.sibling_module("grove_pins")
    panes = mod.list_doc(g)["agents"]
    pane = next(a for a in panes if a["folder"] == "PROJ-9-Feature")
    done = mod.change(g, "pin", pane=pane["pane"])["agent"]
    assert done["pinned"] and done["folder"] == "PROJ-9-Feature"
    mod.change(g, "name", repo="demo", folder="PROJ-9-Feature", name="The feature")
    mod.change(g, "open", repo="demo", folder="PROJ-9-Feature")
    doc = grove_tui.board_doc(g, None, local=True)
    row = next(r for r in doc["rows"] if r["folder"] == "PROJ-9-Feature")
    assert row["pinned"] and row["name"] == "The feature" and row["use"] > 0
    other = next(r for r in doc["rows"] if r["folder"] != "PROJ-9-Feature")
    assert (other["pinned"], other["name"], other["use"]) == (False, "", 0.0)
    with pytest.raises(g.Fail):
        mod.change(g, "pin", repo="demo", folder="nope")
    with pytest.raises(g.Fail):
        mod.change(g, "pin", pane="nope")


def test_an_import_goes_to_the_pane_and_worktree(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    g = grove_mod
    mod = g.sibling_module("grove_pins")
    pane = next(a for a in mod.list_doc(g)["agents"] if a["folder"] == "PROJ-9-Feature")
    items = json.dumps([{"pane": pane["pane"], "name": "From the phone", "pinned": True}, {"session": "gone", "pinned": True}, {}, 5])
    assert mod.import_items(g, items)["imported"] == 2
    row = next(t for t in mod.list_doc(g)["worktrees"] if t["folder"] == "PROJ-9-Feature")
    assert row["pinned"] and row["name"] == "From the phone"


def test_the_command_reads_an_empty_machine(sb):
    out = json.loads(sb.grove("pins", "--json").out)
    assert out["version"] == 1 and out["agents"] == [] and out["worktrees"] == []
    assert sb.grove("pins", "pin", "demo", ok=False)


def test_tui_pins_names_and_sorts_by_use_without_rows_moving(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        table = app.query_one(grove_tui.DataTable)

        def on(folder):
            key = next(k for k, r in app.row_by_key.items() if r["folder"] == folder)
            table.move_cursor(row=table.get_row_index(key))

        on("quick-Plain")
        await pilot.press("asterisk")
        await pilot.press("N")
        await pilot.pause(0.1)
        app.screen.query_one(grove_tui.Input).value = "Mine"
        await pilot.press("enter")
        await pilot.pause(0.3)
        seen["default"] = app.sort
        for _ in range(3):
            await pilot.press("s")
        await pilot.pause(0.1)
        seen["sort"], seen["before"] = app.sort, folders(app)
        # An open elsewhere (the phone) moves nothing until r or the sort is chosen again.
        for _ in range(1):
            app.g.sibling_module("grove_pins").change(app.g, "open", repo="demo", folder="quick-Integration")
        app.show()
        await pilot.pause(0.1)
        seen["after"] = folders(app)
        app.used.clear()
        app.show()
        await pilot.pause(0.1)
        seen["refreshed"] = folders(app)

    drive(grove_mod, [go])
    assert seen["default"] == "repo" and seen["sort"] == "used"
    rows = [f for f in seen["before"] if not f.startswith("▾")]
    assert rows[0].startswith("★ Mine  quick-Plain")
    assert seen["after"] == seen["before"]
    assert seen["refreshed"] != seen["before"]


def test_a_linked_machines_answer_to_a_pins_ask_reaches_the_asker():
    import asyncio

    import grove_peers

    async def go():
        link = grove_peers.PeerLink(grove_peers.Peer(name="Lab", url="ws://127.0.0.1:1/ws"))
        sent = []

        async def send(msg):
            sent.append(msg)
            link.take({"t": "pins.result", "id": msg["id"], "ok": True})
        link.send = send
        return await link.request({"t": "pins.open", "repo": "demo", "folder": "quick-Example"}, 5), sent
    answer, sent = asyncio.run(go())
    assert answer["ok"] and sent[0]["t"] == "pins.open"
    row = grove_peers.peer_row(grove_peers.PeerLink(grove_peers.Peer(name="Lab", url="ws://127.0.0.1:1/ws")),
                               {"id": "r", "pinned": True, "name": "Mine", "use": 2.5})
    assert (row["pinned"], row["name"], row["use"]) == (True, "Mine", 2.5)


def test_a_file_that_cannot_be_read_is_never_written_over(g, monkeypatch):
    put(g, ["s:a"], "pin", T0)
    kept = gp.pins_path(g).read_bytes()

    def broken(path):
        raise OSError("I/O error")
    monkeypatch.setattr(g, "read_json", broken)
    assert gp.load(g) == {}
    with pytest.raises(Fail):
        put(g, ["s:b"], "pin", T0)
    assert gp.pins_path(g).read_bytes() == kept


def test_an_ended_sessions_import_does_not_follow_a_reused_pane(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    mod = grove_mod.sibling_module("grove_pins")
    pane = mod.list_doc(grove_mod)["agents"][0]["pane"]
    mod.import_items(grove_mod, json.dumps([{"session": "ended", "pane": pane, "pinned": True}]))
    assert not any(a["pinned"] for a in mod.list_doc(grove_mod)["agents"])
    assert list(mod.load(grove_mod)) == ["s:ended"]


def test_each_pane_is_placed_in_one_worktree_its_workspaces_first(tmp_path):
    a, b = ("demo", tree(tmp_path, "a")), ("demo", tree(tmp_path, "b"))
    g = SimpleNamespace(herdr_label=lambda repo, folder: f"{folder} ({repo})",
                        panes_in=lambda panes, path, spaces: [q for q in panes if str(path) in q["cwds"]])
    panes = [{"pane_id": "p1", "workspace_id": "w1", "cwds": [str(b[1])]}]
    assert gp.place(g, [{"workspace_id": "w1", "label": "a (demo)"}], panes, [a, b]) == {"p1": a}


def test_after_r_a_linked_machines_rows_take_the_order_of_its_next_board():
    state = SimpleNamespace(boards=1)
    app = SimpleNamespace(g=SimpleNamespace(sibling_module=lambda name: gp), used={}, links={"Lab": SimpleNamespace(state=state)},
                          retake={"Lab": (1, float("inf"))})

    def order(a, b):
        rows = [{"id": i, "peer": "Lab", "state": "active", "use": use} for i, use in (("a", a), ("b", b))]
        return [r["id"] for r in grove_tui.GroveTui.by_use(app, rows)]
    assert order(2, 1) == ["a", "b"]  # the redraw at r: what it had
    state.boards = 2
    assert order(1, 2) == ["b", "a"]  # the refreshed board
    state.boards = 3
    assert order(2, 1) == ["b", "a"]  # and nothing moves after it
