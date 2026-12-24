"""Usage-limit detection for the agent CLIs grove runs: the one place that says
whether an agent's pane shows a real limit message.

A real one is a line the CLI itself printed, near the bottom of its pane. The same
words in code, a diff, a quoted chat line or a list item are not one. grove switch
and grove failover both ask here; tests/fixtures/limits holds a pane per provider."""
from __future__ import annotations

import re
import time

# Only Claude Code's wording is checked against a real capture (tests/fixtures/limits/claude-real.txt).
# The others are best guesses at what those CLIs print, UNVERIFIED until a real pane is captured: a
# message that matches none of them does nothing. Add a capture as a fixture before trusting one.
VERIFIED = ("claude",)

# What each CLI prints when its subscription or quota runs out (agent kind -> patterns).
PROVIDER_PATTERNS: dict[str, list[str]] = {
    "claude": [
        r"claude (?:ai )?usage limit reached",
        r"(?:you'?ve|you have) hit your (?:\w+ )?limit",
        r"(?:you'?ve|you have) hit your (?:session|weekly|usage|opus|sonnet)\b",
        r"\b(?:5-hour|weekly|session) limit reached",
        r"you'?re out of extra usage",
        r"credit balance is too low",
        r"\busage limit reached\b",
    ],
    "agy": [
        r"you have exhausted your (?:daily )?(?:capacity|quota)",
        r"quota exceeded for",
        r"\bresource_exhausted\b",
        r"rate limit exceeded",
        r"your quota will reset",
    ],
    "codex": [
        r"you'?ve hit your usage limit",
        r"you have hit your usage limit",
        r"usage limit reached",
        r"rate limit reached",
    ],
    "opencode": [
        r"insufficient_quota",
        r"you exceeded your current quota",
        r"rate limit(?:ed)? exceeded|rate_limit_exceeded",
        r"too many requests",
    ],
}

# The CLI waiting out the limit by itself ("Auto-resume in 4m"): it will go on unless cancelled.
AUTO_RESUME = re.compile(
    r"auto-?resume in\b|will (?:automatically )?(?:resume|continue) (?:at|in)\b|"
    r"(?:continu(?:e|ing)|resum(?:e|ing)) automatically (?:at|in)\b|\besc to cancel\b", re.I)
# "resets 2:50am", "continue automatically at 2:50am": a clock time with no date or zone, the machine's local one.
_CLOCK = re.compile(r"(?:resets?|automatically at|continuing at)\s+(\d{1,2})(?::(\d{2}))?\s*([ap]m)\b", re.I)

TAIL_LINES = 12   # non-empty lines from the bottom of the pane that count
STOPPED = ("idle", "done", "blocked", "unknown", "")

# A line that is code, a diff, a quote or a list item, not the CLI speaking.
_NOT_THE_CLI = re.compile(
    r"""^\s*(?:[+\-*>#|]|//|/\*|```|\d+[.)]\s|(?:def|class|import|from|return|raise|if|elif|for|while|assert|print|let|const|var)\b)"""
    r"""|[={};]|\w\(|\)\s*[:,]|["'`]\s*[,)\]|]""",
)


def _lines(screen: str) -> list[str]:
    return [ln for ln in screen.splitlines() if ln.strip()][-TAIL_LINES:]


def _compiled(agent: str | None) -> re.Pattern:
    kinds = [agent] if agent in PROVIDER_PATTERNS else list(PROVIDER_PATTERNS)
    return re.compile("|".join(p for k in kinds for p in PROVIDER_PATTERNS[k]), re.I)


def limit_message(screen: str, agent: str | None = None) -> str | None:
    """The limit line the CLI printed in the pane's tail, or None. With agent, only that
    provider's wording counts; without, any provider's."""
    if not screen:
        return None
    pat = _compiled(agent)
    for ln in reversed(_lines(screen)):
        if _NOT_THE_CLI.search(ln):
            continue
        if pat.search(ln):
            return ln.strip()
    return None


def auto_resume_pending(screen: str) -> bool:
    """True while the CLI shows its own countdown to continue (so it is not stopped)."""
    return any(AUTO_RESUME.search(ln) for ln in _lines(screen) if not _NOT_THE_CLI.search(ln.replace("(", " ").replace(")", " ")))


def limit_hit(screen: str, status: str = "", agent: str | None = None) -> bool:
    """A real limit message in the pane of an agent that is not working on: stopped
    (idle, done, waiting) or waiting out the limit itself (an auto-resume countdown)."""
    if limit_message(screen, agent) is None:
        return False
    return status in STOPPED or auto_resume_pending(screen)


def reset_time(screen: str, now: float | None = None) -> float | None:
    """When the limit resets or the CLI continues by itself, as an epoch time: the next
    occurrence, after now, of the clock time the message names, read as the machine's local time
    (the CLI prints no zone). None when the pane names none."""
    now = time.time() if now is None else now
    for ln in reversed(_lines(screen)):
        if _NOT_THE_CLI.search(ln.replace("(", " ").replace(")", " ")):
            continue
        m = _CLOCK.search(ln)
        if not m:
            continue
        hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
        if not 1 <= hour <= 12 or minute > 59:
            continue
        hour = hour % 12 + (12 if ampm == "pm" else 0)
        base = time.localtime(now)
        for day in (0, 1):
            t = time.mktime((base.tm_year, base.tm_mon, base.tm_mday + day, hour, minute, 0, 0, 0, -1))
            if t > now:
                return t
    return None
