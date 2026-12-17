"""State files carry a format: what grove writes under ~/.grove says "format": 1, a file with none
is format 1 (every file written before the key), and a file that says a newer format than this
grove knows is reported in one line and left alone: read as absent, never rewritten.

In-process (test_board's grove_mod), against the sandbox's HOME."""
from __future__ import annotations

import importlib.util
import json
from argparse import Namespace

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)


def write(path, doc) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path.read_bytes()


def test_what_grove_writes_says_its_format_first_and_keeps_the_rest(grove_mod):
    g = grove_mod
    g.write_my_prs({"https://x/1": {"n": 1}}, {"https://x/1": "2026-11-21"})
    doc = json.loads(g.MY_PRS_PATH.read_text(encoding="utf-8"))
    assert list(doc)[0] == "format" and doc["format"] == 1
    assert doc["prs"] == {"https://x/1": {"n": 1}} and doc["nudged"] == {"https://x/1": "2026-11-21"}
    g.queue_write({"next": 3, "items": [{"id": 2}]})
    q = json.loads(g.QUEUE_FILE.read_text(encoding="utf-8"))
    assert q["format"] == 1 and q["next"] == 3 and q["items"] == [{"id": 2}]
    assert g.queue_read()["items"] == [{"id": 2}]  # read back as ever


def test_a_file_with_no_format_is_read_as_it_always_was(grove_mod):
    g = grove_mod
    write(g.MY_PRS_PATH, {"prs": {"u": {"n": 1}}, "nudged": {"u": "t"}})
    assert g.read_my_prs() == ({"u": {"n": 1}}, {"u": "t"})
    write(g.QUEUE_FILE, {"next": 5, "items": [{"id": 4}]})
    assert g.queue_read() == {"next": 5, "items": [{"id": 4}]}
    assert g.state_newer(g.QUEUE_FILE) is False


def test_the_same_format_and_a_missing_or_odd_one_are_not_newer(grove_mod):
    g = grove_mod
    for doc in ({"format": 1}, {"format": 0}, {"format": "2"}, {"format": True}, {"format": None}, [], "x"):
        assert g.state_newer(g.STATE_DIR / "x.json", doc) is False
    assert g.state_newer(g.STATE_DIR / "absent.json") is False
    (g.STATE_DIR / "bad.json").parent.mkdir(parents=True, exist_ok=True)
    (g.STATE_DIR / "bad.json").write_text("{not json", encoding="utf-8")
    assert g.state_newer(g.STATE_DIR / "bad.json") is False


def test_a_newer_my_prs_is_said_once_read_as_absent_and_never_rewritten(grove_mod, capsys):
    g = grove_mod
    before = write(g.MY_PRS_PATH, {"format": 2, "prs": {"u": {"n": 1}}, "nudged": {"u": "t"}, "more": [1]})
    assert g.read_my_prs() == (None, {})
    g.write_my_prs({"v": {}}, {})
    assert g.read_my_prs() == (None, {})
    assert g.MY_PRS_PATH.read_bytes() == before
    err = capsys.readouterr().err
    assert err.count("state format 2") == 1 and str(g.MY_PRS_PATH) in err and "left alone" in err


def test_a_newer_review_record_starts_nothing_and_stays(grove_mod):
    g = grove_mod
    before = write(g.REVIEW_SEEN_PATH, {"format": 3, "asking": ["https://x/pull/1"]})
    assert g.auto_review_due([{"url": "https://x/pull/2", "isDraft": False}]) == []
    assert g.REVIEW_SEEN_PATH.read_bytes() == before


def test_a_newer_queue_refuses_to_add_and_is_not_touched(grove_mod, capsys):
    g = grove_mod
    before = write(g.QUEUE_FILE, {"format": 2, "next": 9, "items": [{"id": 8}], "shape": "new"})
    assert g.queue_read() == {"next": 1, "items": []}
    g.queue_write({"next": 1, "items": []})
    assert g.QUEUE_FILE.read_bytes() == before
    with pytest.raises(g.Fail, match="newer grove: nothing was queued"):
        g.queue_add(Namespace(cmd="new-quick"))
    assert g.QUEUE_FILE.read_bytes() == before
    assert capsys.readouterr().err.count("state format 2") == 1


def test_a_newer_running_record_is_not_listed_and_not_swept(grove_mod):
    g = grove_mod
    d = g.running_dir()
    newer = d / "r--c--serve--1.json"
    before = write(newer, {"format": 2, "pid": 99999999, "created": 0, "repo": "r", "checkout": "c", "task": "serve"})
    stale = d / "r--c--serve--2.json"
    write(stale, {"pid": 99999999, "created": 0, "repo": "r", "checkout": "c", "task": "serve"})  # no format: swept as ever
    path = g.write_running({"repo": "r", "checkout": "/c", "task": "serve"}, child=1)
    assert newer.read_bytes() == before and not stale.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == 1
    assert [t["path"] for t in g.running_tasks()] == [path]


def schedule_mod(sb, g):
    spec = importlib.util.spec_from_file_location(f"grove_schedule_sb_{id(sb)}", sb.tool / "grove_schedule.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_schedule_state_says_its_format_and_a_newer_one_is_left_alone(sb, grove_mod):
    g, s = grove_mod, schedule_mod(sb, grove_mod)
    s.state_write(g, {"fired": {"a": 1}})
    s.runs_write(g, {"next": 2, "runs": []})
    state, runs = s.state_dir(g) / "state.json", s.state_dir(g) / "runs.json"
    assert json.loads(state.read_text(encoding="utf-8"))["format"] == 1 and s.state_read(g)["fired"] == {"a": 1}
    assert json.loads(runs.read_text(encoding="utf-8"))["format"] == 1 and s.runs_read(g)["next"] == 2
    before = write(runs, {"format": 2, "next": 7, "runs": [{"id": 6}]})
    assert s.runs_read(g) == {"next": 1, "runs": []}
    s.runs_write(g, {"next": 1, "runs": []})
    assert runs.read_bytes() == before
    before = write(state, {"format": 2, "fired": {"z": 1}})
    assert s.state_read(g)["fired"] == {}
    s.state_write(g, {"fired": {}})
    assert state.read_bytes() == before


# --- review of #69 ------------------------------------------------------------------------------

def test_a_newer_pending_record_is_neither_found_nor_cancelled_nor_replaced(grove_mod, tmp_path):
    g = grove_mod
    wt = tmp_path / "wt"
    wt.mkdir()
    marker, _ = g.pending_files("demo", "wt")
    before = write(marker, {"format": 2, "path": str(wt), "pid": 99999999, "started": 0, "token": "t"})
    assert g.pending_marker("demo", wt) is None and g.pending_job("demo", wt) is None
    g.cancel_pending("demo", wt)
    assert marker.read_bytes() == before
    with pytest.raises(g.Fail, match="newer grove"):  # before any reaper is started
        g.remove_on_close("demo", tmp_path, wt, {"herdr": None}, "x", "again")
    assert marker.read_bytes() == before


def test_the_tui_rechecks_the_unmoved_record_before_every_write(grove_mod):
    import threading
    import types
    sys_path = str(grove_mod.HERE)
    import sys
    sys.path.insert(0, sys_path)
    try:
        import grove_tui
    finally:
        sys.path.remove(sys_path)
    g = grove_mod
    path = g.STATE_DIR / grove_tui.UNMOVED_FILE
    board = types.SimpleNamespace(g=g, unmoved_lock=threading.Lock(), unmoved_read=False, unmoved={})
    pr = {"repo": "a/b", "number": 1, "title": "t", "url": "u", "branch": "b"}
    grove_tui.Board.keep_unmoved(board, add={"PROJ-1": pr})  # read when it was not newer: written, format 1
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == 1
    before = write(path, {"format": 2, "tickets": {"X": 1}})  # a newer engine writes while the TUI is open
    grove_tui.Board.keep_unmoved(board, add={"PROJ-2": pr})
    assert path.read_bytes() == before and set(board.unmoved) == {"PROJ-1", "PROJ-2"}  # kept for this run


def test_a_schedule_run_is_refused_when_its_record_cannot_be_saved(sb, grove_mod):
    g, s = grove_mod, schedule_mod(sb, grove_mod)
    runs = s.state_dir(g) / "runs.json"
    before = write(runs, {"format": 2, "next": 7, "runs": []})
    sched = {"name": "n", "steps": [{"do": "x"}]}
    with pytest.raises(s.ScheduleError, match="newer"):
        s.start_run(g, sched, "by hand", {})
    assert runs.read_bytes() == before
    assert "newer grove" in " ".join(s.tick(g, now=1.0))  # tick does not raise either
