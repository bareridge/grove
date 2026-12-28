"""Usage-limit detection for the agent CLIs grove runs: the one place that says
whether an agent's pane shows a real limit message.

A real one is a line the CLI itself printed, near the bottom of its pane, in the CLI's own
shape: it starts the line, after the CLI's mark. The same words in an agent's reply (● ...),
a prompt (❯ ...), wrapped prose, code, a diff or a quote are not one. grove switch and
grove failover both ask here; tests/fixtures/limits holds a pane per provider."""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# Only Claude Code's wording is checked against a real capture (tests/fixtures/limits/claude-real.txt).
# The others are best guesses at what those CLIs print, UNVERIFIED until a real pane is captured: a
# message that matches none of them does nothing. Add a capture as a fixture before trusting one.
VERIFIED = ("claude",)

# What each CLI prints when its subscription or quota runs out (agent kind -> patterns). The line
# starts with the CLI's mark (∷ ⚠ ■ ✖ or "Error:"): Claude Code's is "⚠ Usage limit reached · limit resets 2:50am · ...".
_MARK = r"^\s*(?:[∷⚠■✖]\s*|error:\s*)"
PROVIDER_PATTERNS: dict[str, list[str]] = {
    "claude": [r"^\s*[∷⚠]\s*Usage limit reached(?: again)?\s*·",   # case-sensitive, as printed ("again": a second limit in one session)
               r"^\s*(?:[∷⚠]\s*)?You've hit your (?:weekly|session|usage) limit\s*·\s*resets\b"],
    # UNVERIFIED guesses, in the same shape:
    "agy": [
        r"^\s*(?:[∷⚠■✖]\s*|error:\s*)?individual quota reached\.",   # from AGY's log; how its pane shows it needs a capture
        _MARK + r"you have exhausted your (?:daily )?(?:capacity|quota)",
        _MARK + r"quota exceeded for",
        _MARK + r"resource_exhausted",
        _MARK + r"rate limit exceeded",
    ],
    "codex": [
        _MARK + r"you'?ve hit your usage limit",
        _MARK + r"you have hit your usage limit",
    ],
    "opencode": [
        _MARK + r".*insufficient_quota",
        _MARK + r"you exceeded your current quota",
        _MARK + r"(?:rate limit(?:ed)? exceeded|rate_limit_exceeded)",
    ],
}
CASE_SENSITIVE = ("claude",)

# The CLI waiting out the limit by itself, as its own line: it will go on unless cancelled.
AUTO_RESUME = re.compile(
    r"^\s*(?:[∷⚠]\s*Usage limit reached(?: again)?\s*·.*continu(?:e|ing) automatically (?:at|in)\b|"
    r"(?:continuing|resuming) automatically (?:at|in)\b|auto-?resume in\b)", re.I)
# "resets 2:50am", "will reset at 3pm", "continue automatically at 2:50am": a clock time with no date
# or zone, the machine's local one.
_CLOCK = re.compile(r"(?:resets?(?:\s+at)?|automatically at|continuing at)\s+(\d{1,2})(?::(\d{2}))?\s*([ap]m)\b", re.I)

# "resets Dec 9, 11pm (America/New_York)", "resets 5am (UTC)": the line names a zone, sometimes a date.
_ZONED = re.compile(r"\bresets?\s+(?:([A-Z][a-z]{2})[a-z]*\s+(\d{1,2}),\s*)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)\s*\(([A-Za-z0-9_+\-/]+)\)")
# "Resets in 2h13m5s": counted from when it is read, which for a failover is the sweep that first moves the session.
_RELATIVE = re.compile(r"\bresets in\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?(?!\w)", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")

TAIL_LINES = 12   # non-empty lines from the bottom of the pane that count
STOPPED = ("idle", "done", "blocked", "unknown", "")
PASSED_WITHIN = 6 * 3600   # a reset time passed this long ago or less: the message is old news

def _lines(screen: str) -> list[str]:
    return [ln for ln in screen.splitlines() if ln.strip()][-TAIL_LINES:]


def _compiled(agent: str | None) -> re.Pattern | None:
    """The patterns of one known agent; None for any other name (an unknown agent matches nothing)."""
    if not isinstance(agent, str) or agent not in PROVIDER_PATTERNS:
        return None
    return re.compile("|".join(PROVIDER_PATTERNS[agent]), 0 if agent in CASE_SENSITIVE else re.I)


def limit_message(screen: str, agent: str | None = None) -> str | None:
    """The limit line the CLI printed in the pane's tail, in agent's own wording, or None.
    An agent grove has no wording for (None, a custom one) matches nothing."""
    pat = _compiled(agent)
    if not screen or pat is None:
        return None
    for ln in reversed(_lines(screen)):
        if pat.search(ln):
            return ln.strip()
    return None


def auto_resume_pending(screen: str) -> bool:
    """True while the CLI shows its own countdown to continue (so it is not stopped)."""
    return any(AUTO_RESUME.search(ln) for ln in _lines(screen))


def limit_state(screen: str, status: str = "", agent: str | None = None, now: float | None = None) -> str:
    """"limited": a real, current limit message in the pane of an agent that is not working on (stopped, or
    waiting out the limit itself with a countdown). "unclear": it is one, but the reset time it names could be
    old news or far ahead: not guessed. "not": anything else."""
    if limit_message(screen, agent) is None:
        return "not"
    when = reset_state(screen, now, agent)
    if when == "passed":
        return "not"
    if not (status in STOPPED or auto_resume_pending(screen)):
        return "not"
    return "unclear" if when == "unclear" else "limited"


def limit_hit(screen: str, status: str = "", agent: str | None = None, now: float | None = None) -> bool:
    """limit_state is "limited": an unclear one is not a limit (and never moves anything)."""
    return limit_state(screen, status, agent, now) == "limited"


def _spec(screen: str, agent: str | None = None):
    """The reset time the limit line itself names (else the CLI's own countdown line: never other text near it) as
    (hour, minute, zone, (month, day) | None): zone None is the machine's, as the CLI prints no zone then. None when it
    names none; "bad" when it names one that cannot be read (an unknown zone, a date that is not one): not guessed."""
    lines = [limit_message(screen, agent)] if agent else []
    lines += [ln for ln in reversed(_lines(screen)) if AUTO_RESUME.search(ln)]
    return _line_spec(lines)


def _line_spec(lines):
    """_spec's reading of these lines themselves."""
    for ln in lines:
        z = _ZONED.search(ln or "")
        if z:
            mon, day, hour, minute, ampm, zone = z.groups()
            hour, minute = int(hour), int(minute or 0)
            if not (1 <= hour <= 12 and minute <= 59):
                return "bad"
            date = None
            if mon:
                if mon.lower() not in _MONTHS or not 1 <= int(day) <= 31:
                    return "bad"
                date = (_MONTHS.index(mon.lower()) + 1, int(day))
            try:
                tz = timezone.utc if zone.upper() in ("UTC", "GMT") else ZoneInfo(zone)
            except Exception:  # noqa: BLE001 - no such zone, or no zone database here (Windows without tzdata)
                return "bad"
            return hour % 12 + (12 if ampm.lower() == "pm" else 0), minute, tz, date
        m = _CLOCK.search(ln or "")
        if not m:
            continue
        hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
        if 1 <= hour <= 12 and minute <= 59:
            return hour % 12 + (12 if ampm == "pm" else 0), minute, None, None
    return None


def _at(now: float, day: int, spec) -> float:
    """The spec's clock time on the day `day` from today (in its zone, else the machine's), as an epoch time."""
    hour, minute, tz, _ = spec
    if tz is None:
        base = time.localtime(now)
        return time.mktime((base.tm_year, base.tm_mon, base.tm_mday + day, hour, minute, 0, 0, 0, -1))
    d = datetime.fromtimestamp(now, tz).date() + timedelta(days=day)
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=tz).timestamp()


def _dated(now: float, spec) -> float | None:
    """A reset with a date: the one within half a year of now (the line prints no year); None when the date is no date."""
    hour, minute, tz, (mon, day) = spec
    year = datetime.fromtimestamp(now, tz).year
    best = None
    for y in (year - 1, year, year + 1):
        try:
            t = datetime(y, mon, day, hour, minute, tzinfo=tz or datetime.fromtimestamp(now).astimezone().tzinfo).timestamp()
        except ValueError:
            return None
        if best is None or abs(t - now) < abs(best - now):
            best = t
    return best


def relative_seconds(screen: str, agent: str | None = None) -> float | None:
    """AGY's "Resets in 2h13m5s" on its limit line: the seconds it names, else None. (Claude Code's own "resets in 4h" is not
    read: grove has never counted it, and hand-back keeps its own window.)"""
    if agent != "agy":
        return None
    m = _RELATIVE.search(limit_message(screen, agent) or "")
    if not m or not any(m.groups()):
        return None
    h, mi, sec = (int(g or 0) for g in m.groups())
    return float(h * 3600 + mi * 60 + sec)


def reset_time(screen: str, now: float | None = None, agent: str | None = None) -> float | None:
    """When the limit resets or the CLI continues by itself, as an epoch time. A dated one (weekly) is that date; a clock
    time is the next occurrence after now, in the zone it names, else the machine's; "Resets in 2h13m" counts from now.
    None when it names none (or cannot be read)."""
    now = time.time() if now is None else now
    spec = _spec(screen, agent)
    if spec is None:
        rel = relative_seconds(screen, agent)
        return None if rel is None else now + rel
    return _next_reset(spec, now)


def _next_reset(spec, now: float) -> float | None:
    """A read spec as an epoch time: its date, else the next time its clock time comes round."""
    if spec == "bad":
        return None
    if spec[3]:
        return _dated(now, spec)
    for day in (0, 1):
        t = _at(now, day, spec)
        if t > now:
            return t
    return None


def reset_state(screen: str, now: float | None = None, agent: str | None = None) -> str | None:
    """Where the reset time the limit line names is, against now. A date with a zone is exact: "passed" or "ahead", however
    far. A bare clock time has no date, so: "passed" when it passed within 6 hours (a 5-hour window plus a margin: the
    message is old news), "ahead" when it is under 12 hours away, "unclear" in between (an old message, or a limit longer
    than 12 hours: it cannot be told, so it is not guessed). "unclear" too when the line names a zone or date that cannot
    be read. None when the line names no time (a relative one is counted by whoever moves the session)."""
    now = time.time() if now is None else now
    spec = _spec(screen, agent)
    if spec is None:
        return None
    if spec == "bad":
        return "unclear"
    if spec[3]:
        t = _dated(now, spec)
        return "unclear" if t is None else "passed" if t <= now else "ahead"
    prev = next(_at(now, d, spec) for d in (0, -1) if _at(now, d, spec) <= now)
    elapsed = now - prev
    if elapsed <= PASSED_WITHIN:
        return "passed"
    return "unclear" if elapsed <= 12 * 3600 else "ahead"


# --- a headless run that cannot work at all (grove review, GH-247) --------------------------
# What a CLI in print mode answers when it is at its usage limit or signed out. Not a pane: the reply of a run that
# failed, so these start a line of it, and the pane patterns above (which move sessions) are left as they are.
_DOWN_MARK = r"^\W*(?:error:\s*)?"
# The wordings are the CLIs' own: Claude Code's error reference and program, and agy's program (GH-247's follow-up).
_DOWN_LIMIT = (
    r"(?:you(?:'ve| have) hit your (?:[\w'’-]+ ){0,3}(?:limit|budget)\b|"   # session, weekly, Opus, monthly spend, shared budget
    r"you(?:'re| are) out of (?:extra usage|usage credits)|credit balance (?:is )?too low|spend limit reached|"
    r"claude ai usage limit reached|(?:5-hour )?(?:third-party )?usage limit reached|"
    r"(?:individual |model |third-party )?quota reached|quota limit reached|your organization's prepaid balance is insufficient|"
    r"you have exhausted your (?:daily )?(?:capacity|quota)|quota exceeded for|resource_exhausted|rate limit exceeded)")
_DOWN_SIGNED_OUT = (
    r"(?:not logged in\b|you are not logged into antigravity|invalid api key\b|invalid auth token ·|"
    r"oauth token (?:has expired|(?:has been )?revoked)|(?:your )?login expired\b|your (?:claude )?session has expired|"
    r"claude login not accepted|please run /login ·|failed to authenticate[:.]|"   # not "... through the broker", a tool's own
    r"authentication required(?:\. run\b| · sign in)|authentication failed or timed out)")
_REPLY_LIMIT = re.compile(_DOWN_MARK + _DOWN_LIMIT, re.I)
_REPLY_SIGNED_OUT = re.compile(_DOWN_MARK + _DOWN_SIGNED_OUT + r"|(?:·|session expired\.)\s*please run /login", re.I)
# agy wraps its reason in its own error text, so there the words may sit anywhere in the line.
_AGY_LIMIT = re.compile(r"(?:individual|model|third-party) quota reached|quota limit reached|usage limit reached|resource_exhausted|"
                        r"you have exhausted your|quota exceeded for|prepaid balance is insufficient", re.I)
# Claude Code's weekly limit names a day: "resets Mon 12:00am".
_WEEKDAY = re.compile(r"\bresets\s+(mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+(\d{1,2})(?::(\d{2}))?\s*([ap]m)\b(?:\s*\(([A-Za-z0-9_+\-/]+)\))?", re.I)
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _weekday_reset(line: str, now: float) -> float | None:
    """The next time the day and clock time the line names come round, in its zone else the machine's."""
    m = _WEEKDAY.search(line)
    if not m:
        return None
    day, hour, minute, ampm, zone = m.groups()
    hour, minute = int(hour), int(minute or 0)
    if not (1 <= hour <= 12 and minute <= 59):
        return None
    try:
        tz = None if not zone else timezone.utc if zone.upper() in ("UTC", "GMT") else ZoneInfo(zone)
    except Exception:  # noqa: BLE001 - as in _line_spec
        return None
    spec = hour % 12 + (12 if ampm.lower() == "pm" else 0), minute, tz, None
    for ahead in range(8):
        t = _at(now, ahead, spec)
        if t > now and datetime.fromtimestamp(t, tz).weekday() == _DAYS.index(day.lower()):
            return t
    return None


def reply_unavailable(text: str, agent: str | None = None, now: float | None = None) -> tuple[str, float | None, str] | None:
    """("limited" | "signed out", when the limit resets as an epoch time or None, the line that said so) when a failed
    headless run's output says its agent cannot work; None for any other failure."""
    now = time.time() if now is None else now
    for ln in reversed(_lines(text or "")):
        if _REPLY_LIMIT.search(ln) or (agent == "agy" and _AGY_LIMIT.search(ln)):
            spec = _line_spec([ln])
            weekly = _weekday_reset(ln, now)
            if weekly is not None:
                reset = weekly
            elif spec is not None:
                reset = _next_reset(spec, now)
            else:
                m = _RELATIVE.search(ln)
                h, mi, sec = (int(g or 0) for g in m.groups()) if m else (0, 0, 0)
                reset = now + h * 3600 + mi * 60 + sec if h or mi or sec else None
            return "limited", reset, ln.strip()
        if _REPLY_SIGNED_OUT.search(ln):
            return "signed out", None, ln.strip()
    return None
