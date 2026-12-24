"""Usage-limit detection for the agent CLIs grove runs: the one place that says
whether an agent's pane shows a real limit message.

A real one is a line the CLI itself printed, near the bottom of its pane. The same
words in code, a diff, a quoted chat line or a list item are not one. grove switch
and grove failover both ask here; tests/fixtures/limits holds a pane per provider."""
from __future__ import annotations

import re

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
AUTO_RESUME = re.compile(r"auto-?resume in\b|will (?:automatically )?(?:resume|continue) (?:at|in)\b|press esc to cancel", re.I)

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
