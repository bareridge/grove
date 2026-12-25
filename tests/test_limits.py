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


def test_a_limit_message_left_on_screen_after_its_reset_is_not_a_limit():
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
    t = gl.reset_time("⚠ Usage limit reached · will reset at 3pm", time.mktime((2026, 12, 23, 10, 0, 0, 0, 0, -1)), "claude")
    assert time.strftime("%H:%M", time.localtime(t)) == "15:00"


def test_the_reset_time_is_the_one_on_the_limit_line_not_other_text_below_it():
    screen = "  ⚠ Usage limit reached · limit resets 2:50am · clau.de/wrap-up\n● the build finishes at 1am and the cron resets 1am\n"
    now = time.mktime((2026, 12, 23, 23, 40, 0, 0, 0, -1))
    assert time.strftime("%H:%M", time.localtime(gl.reset_time(screen, now, "claude"))) == "02:50"


# Each pattern's own words, one list per provider: every pattern must be matched by at least one, so a new
# pattern needs its words here. Fed in as the CLI's line they match; fed in as prose they never do.
WORDS = {
    "claude": ["⚠ Usage limit reached · limit resets 2:50am", "∷ Usage limit reached · set to continue",
               "∷ Usage limit reached again · continuing automatically at 2:50am",
               "⚠ You've hit your weekly limit · resets Dec 9, 11pm (America/New_York)"],
    "agy": ["Error: You have exhausted your capacity on this model", "Error: You have exhausted your quota", "■ Quota exceeded for metric x",
            "Error: RESOURCE_EXHAUSTED", "■ Rate limit exceeded",
            "Individual quota reached. Please upgrade your subscription."],
    "codex": ["■ You've hit your usage limit.", "■ You have hit your usage limit."],
    "opencode": ["Error: insufficient_quota", "Error: You exceeded your current quota", "Error: rate limit exceeded", "Error: rate limited exceeded",
                 "Error: rate_limit_exceeded"],
}


def as_prose(words: str) -> list[str]:
    bare = words.split(" ", 1)[1] if words.split(" ", 1)[0] in ("⚠", "∷", "■", "Error:") else words
    return [f"● I renamed the {bare} error", f"❯ {bare}", f"  see {words}", f"the {bare}", f"    if code == '{bare}':", f"- {bare}", f"> {bare}"]


@pytest.mark.parametrize("agent", list(WORDS))
def test_every_pattern_needs_the_clis_own_line_shape(agent):
    import re
    patterns = gl.PROVIDER_PATTERNS[agent]
    flags = 0 if agent in gl.CASE_SENSITIVE else re.I
    hit = set()
    for w in WORDS[agent]:
        assert gl.limit_message(w, agent), w
        for i, pat in enumerate(patterns):
            if re.search(pat, w, flags):
                hit.add(i)
        for prose in as_prose(w):
            assert gl.limit_message(prose, agent) is None, prose
            for pat in patterns:
                assert not re.search(pat, prose, flags), (pat, prose)
    assert hit == set(range(len(patterns))), f"patterns without words: {sorted(set(range(len(patterns))) - hit)}"


def at(hour, minute=0, day=24):
    return time.mktime((2026, 12, day, hour, minute, 0, 0, 0, -1))


def test_a_reset_time_that_could_be_old_or_far_ahead_is_unclear_not_guessed():
    screen = fixture("claude-real")             # resets 2:50am
    assert gl.reset_state(screen, at(1), "claude") == "ahead"
    assert gl.reset_state(screen, at(3, 30), "claude") == "passed"      # a 5-hour window is over
    assert gl.reset_state(screen, at(8, 0), "claude") == "passed"       # within the window plus an hour's margin
    assert gl.reset_state(screen, at(11), "claude") == "unclear"        # old, or a limit more than 12 hours long
    assert gl.reset_state(screen, at(14, 40), "claude") == "unclear"
    assert gl.reset_state(screen, at(16), "claude") == "ahead"          # the next 2:50am is under 12 hours away
    assert gl.reset_state("⚠ Usage limit reached · limit resets in 4h", at(11), "claude") is None
    # unclear is never a limit, and not "passed" either: the caller can say so
    assert not gl.limit_hit(screen, "idle", "claude", now=at(11))
    assert gl.limit_state(screen, "idle", "claude", now=at(11)) == "unclear"
    assert gl.limit_state(screen, "idle", "claude", now=at(1)) == "limited"
    assert gl.limit_state(screen, "idle", "claude", now=at(3, 30)) == "not"
    assert gl.limit_state("● hello\n> ", "idle", "claude", now=at(1)) == "not"


# --- the messages seen in real transcripts and logs (GH-212) ---

def utc(*a):
    from datetime import datetime, timezone
    return datetime(*a, tzinfo=timezone.utc).timestamp()


def zone(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - Windows without tzdata
        pytest.skip(f"no zone database for {name}")


def test_a_second_limit_in_one_session_is_a_limit_and_continues_automatically():
    screen = fixture("claude-again")
    assert gl.limit_message(screen, "claude").startswith("∷ Usage limit reached again")
    assert gl.auto_resume_pending(screen)
    assert gl.limit_hit(screen, "working", "claude", now=at(1))
    assert time.strftime("%H:%M", time.localtime(gl.reset_time(screen, at(1), "claude"))) == "02:50"


def test_the_weekly_limit_names_a_date_and_a_zone_so_it_is_limited_not_unclear():
    ny = zone("America/New_York")
    screen = fixture("claude-weekly")
    now = utc(2026, 12, 5, 12)   # four days before
    t = gl.reset_time(screen, now, "claude")
    from datetime import datetime
    assert datetime.fromtimestamp(t, ny).strftime("%Y-%m-%d %H:%M") == "2026-12-09 23:00"
    assert gl.reset_state(screen, now, "claude") == "ahead"
    assert gl.limit_state(screen, "idle", "claude", now=now) == "limited"
    assert gl.limit_state(screen, "idle", "claude", now=t + 60) == "not"     # its reset has passed: old news
    assert gl.limit_state(screen, "idle", "claude", now=utc(2027, 1, 20)) == "not"
    # the year is not printed: a date in January seen in December is next year's
    jan = "⚠ You've hit your weekly limit · resets Jan 3, 9am (America/New_York)"
    assert datetime.fromtimestamp(gl.reset_time(jan, now, "claude"), ny).strftime("%Y-%m-%d") == "2027-01-03"


def test_the_weekly_limit_with_only_a_clock_time_and_a_zone():
    zone("America/New_York")
    ny = "You've hit your weekly limit · resets 11pm (America/New_York)"
    now = utc(2026, 12, 5, 17)   # noon in New York: 11pm is 11 hours away, last night's was 13 hours ago
    assert gl.reset_state(ny, now, "claude") == "ahead"
    assert gl.reset_time(ny, now, "claude") == utc(2026, 12, 6, 4)
    assert gl.limit_state(ny, "idle", "claude", now=now) == "limited"
    assert gl.reset_state(ny, utc(2026, 12, 5, 12), "claude") == "unclear"   # 7am: 8 hours since 11pm, a bare time cannot say
    utc5 = "⚠ You've hit your weekly limit · resets 5am (UTC)"
    assert gl.reset_time(utc5, utc(2026, 12, 5, 12), "claude") == utc(2026, 12, 6, 5)
    assert gl.reset_state(utc5, utc(2026, 12, 5, 7), "claude") == "passed"     # two hours ago: old news
    assert gl.reset_state(utc5, utc(2026, 12, 5, 13), "claude") == "unclear"   # eight hours ago, or sixteen ahead: not guessed


def test_a_zone_or_date_that_cannot_be_read_is_unclear_and_never_moves_anything():
    for line in ("⚠ You've hit your weekly limit · resets Dec 9, 11pm (Mars/Olympus)",
                 "⚠ You've hit your weekly limit · resets Foo 9, 11pm (UTC)",
                 "⚠ You've hit your weekly limit · resets Feb 31, 11pm (UTC)"):
        assert gl.limit_state(line, "idle", "claude", now=utc(2026, 12, 5)) == "unclear", line
        assert gl.reset_time(line, utc(2026, 12, 5), "claude") is None


def test_agy_quota_reset_is_relative_and_counted_from_when_it_is_read():
    screen = fixture("agy-quota")
    assert gl.limit_hit(screen, "idle", "agy")
    assert gl.relative_seconds(screen, "agy") == 7985
    assert gl.reset_time(screen, 1000.0, "agy") == 1000.0 + 7985
    assert gl.reset_time(screen, 5000.0, "agy") == 5000.0 + 7985      # counted from the caller's now: the sweep that first moves it
    assert gl.limit_state(screen, "idle", "agy", now=1000.0) == "limited"   # no clock to be old: a stopped agent with the line
    assert gl.relative_seconds("Error: Individual quota reached. Resets in 45s.", "agy") == 45
    assert gl.relative_seconds("Error: Individual quota reached. Resets in.", "agy") is None


def test_the_new_messages_are_not_matched_as_prose_or_by_another_agent():
    assert not gl.limit_hit(fixture("claude-weekly"), "idle", "codex")
    assert not gl.limit_hit(fixture("agy-quota"), "idle", "claude")
