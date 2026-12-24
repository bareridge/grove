"""grove_limits: a real limit message in the pane of a stopped agent, never the same words in code, a diff or a chat."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

import grove_limits as gl

FIX = Path(__file__).parent / "fixtures" / "limits"


def fixture(name: str) -> str:
    return (FIX / f"{name}.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("name,agent", [("claude", "claude"), ("claude-autoresume", "claude"), ("agy", "agy"),
                                        ("codex", "codex"), ("opencode", "opencode")])
def test_each_provider_pane_is_a_limit_when_the_agent_stopped(name, agent):
    screen = fixture(name)
    assert gl.limit_hit(screen, "idle", agent)
    assert not gl.limit_hit(screen, "done", None)  # no agent named: nothing matches


def test_a_working_agent_is_not_limited_unless_it_waits_out_the_limit_itself():
    assert not gl.limit_hit(fixture("claude"), "working", "claude")
    assert gl.limit_hit(fixture("claude-autoresume"), "working", "claude")


def test_one_providers_wording_does_not_count_for_another():
    assert not gl.limit_hit(fixture("agy"), "idle", "claude")


@pytest.mark.parametrize("line", [ln for ln in fixture("lookalikes").splitlines() if ln.strip()])
def test_lookalikes_in_code_diffs_and_chat_are_not_limits(line):
    for agent in gl.PROVIDER_PATTERNS:
        assert gl.limit_message(line, agent) is None
        assert not gl.limit_hit("some output\n" + line + "\n> ", "idle", agent)
        assert not gl.limit_hit("some output\n" + line + "\n> ", "working", agent)  # nor a countdown


def test_a_healthy_agent_that_writes_about_limits_is_never_limited():
    pane = "● I reworded the usage limit reached message and the 5-hour limit reached text.\n\n❯ \n"
    for agent in gl.PROVIDER_PATTERNS:
        assert not gl.limit_hit(pane, "idle", agent)


def test_old_limit_text_scrolled_out_of_the_tail_does_not_count():
    screen = fixture("claude") + "\n".join(f"line {i}" for i in range(30))
    assert not gl.limit_hit(screen, "idle", "claude")


def test_empty_pane():
    assert not gl.limit_hit("", "idle")


def evening() -> float:
    """11:40 PM local, as in the capture: its 2:50am reset is still ahead. (Never the wall clock: a test run
    just after 2:50am would see the message as old.)"""
    return time.mktime((2026, 12, 23, 23, 40, 0, 0, 0, -1))


def test_a_real_claude_capture_is_taken_as_it_is():
    screen = fixture("claude-real")
    assert gl.limit_message(screen, "claude") == "⚠ Usage limit reached · limit resets 2:50am · clau.de/wrap-up"
    assert gl.limit_hit(screen, "idle", "claude", now=evening())
    # waiting out the limit by itself ("Continuing automatically ... esc to cancel"): not working on, even if herdr says working
    assert gl.auto_resume_pending(screen)
    assert gl.limit_hit(screen, "working", "claude", now=evening())


def test_the_cancel_of_the_automatic_continue_is_recognised_and_its_absence_too():
    screen = fixture("claude-real")
    cancelled = "\n".join(ln for ln in screen.splitlines() if "automatically" not in ln)  # both countdown lines go once cancelled
    assert not gl.auto_resume_pending(cancelled)
    assert not gl.limit_hit(cancelled, "working", "claude", now=evening())  # still shown as working, nothing counting down: not stopped
    assert gl.limit_hit(cancelled, "idle", "claude", now=evening())


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")
def test_the_reset_time_is_local_time_and_the_next_one(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        screen = fixture("claude-real")
        evening = time.mktime((2026, 12, 23, 23, 40, 0, 0, 0, -1))   # 11:40 PM local, as in the capture
        t = gl.reset_time(screen, evening)
        assert time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) == "2026-12-24 02:50"
        after_midnight = time.mktime((2026, 12, 24, 1, 0, 0, 0, 0, -1))
        assert time.strftime("%H:%M", time.localtime(gl.reset_time(screen, after_midnight))) == "02:50"
        assert gl.reset_time(screen, after_midnight) - after_midnight == 110 * 60
        monkeypatch.setenv("TZ", "Europe/Berlin")
        time.tzset()
        assert time.strftime("%H:%M", time.localtime(gl.reset_time(screen, evening))) == "02:50"  # the machine's zone, whatever it is
    finally:
        monkeypatch.undo()
        time.tzset()


def test_no_clock_time_none():
    assert gl.reset_time(fixture("agy")) is None
    assert gl.reset_time("") is None


@pytest.mark.parametrize("agent", ["claude", "agy", "codex", "opencode"])
@pytest.mark.parametrize("msg", ["Something went wrong, please try again later.", "Error: network unreachable", "Your plan renews on the 3rd"])
def test_an_unrecognised_message_does_nothing(agent, msg):
    assert not gl.limit_hit(f"working...\n{msg}\n> ", "idle", agent)


def test_only_claudes_wording_is_marked_verified():
    assert gl.VERIFIED == ("claude",)


@pytest.mark.parametrize("agent", [None, "", "nope", "customThing"])
def test_an_unknown_agent_name_matches_nothing(agent):
    for name in ("claude-real", "agy", "codex", "opencode"):
        assert gl.limit_message(fixture(name), agent) is None
        assert not gl.limit_hit(fixture(name), "idle", agent)


def test_a_limit_message_left_on_screen_after_its_reset_is_not_a_limit(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    screen = fixture("claude-real")
    before = time.mktime((2026, 12, 24, 1, 0, 0, 0, 0, -1))   # 1:00 am: resets 2:50am is ahead
    after = time.mktime((2026, 12, 24, 3, 30, 0, 0, 0, -1))   # 3:30 am: it passed 40 minutes ago
    later = time.mktime((2026, 12, 24, 11, 0, 0, 0, 0, -1))
    assert gl.limit_hit(screen, "idle", "claude", now=before)
    assert not gl.limit_hit(screen, "idle", "claude", now=after)
    assert not gl.limit_hit(screen, "idle", "claude", now=later)
    evening = time.mktime((2026, 12, 23, 23, 40, 0, 0, 0, -1))
    assert gl.limit_hit(screen, "idle", "claude", now=evening)


def test_will_reset_at_is_read_too():
    t = gl.reset_time("⚠ Usage limit reached · will reset at 3pm", time.mktime((2026, 12, 23, 10, 0, 0, 0, 0, -1)))
    assert time.strftime("%H:%M", time.localtime(t)) == "15:00"
