"""grove_limits: a real limit message in the pane of a stopped agent, never the same words in code, a diff or a chat."""
from __future__ import annotations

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
    assert gl.limit_hit(screen, "done", None)  # any provider's wording, none named


def test_a_working_agent_is_not_limited_unless_it_waits_out_the_limit_itself():
    assert not gl.limit_hit(fixture("claude"), "working", "claude")
    assert gl.limit_hit(fixture("claude-autoresume"), "working", "claude")


def test_one_providers_wording_does_not_count_for_another():
    assert not gl.limit_hit(fixture("agy"), "idle", "claude")


@pytest.mark.parametrize("line", [ln for ln in fixture("lookalikes").splitlines() if ln.strip()])
def test_lookalikes_in_code_diffs_and_chat_are_not_limits(line):
    assert gl.limit_message(line) is None
    assert not gl.limit_hit("some output\n" + line + "\n> ", "idle")


def test_old_limit_text_scrolled_out_of_the_tail_does_not_count():
    screen = fixture("claude") + "\n".join(f"line {i}" for i in range(30))
    assert not gl.limit_hit(screen, "idle", "claude")


def test_empty_pane():
    assert not gl.limit_hit("", "idle")
