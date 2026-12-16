"""A repo's policy "commitRules": a required human sign-off, no AI trailers.
Off unless set; checked by grove check-identity and grove publish."""
from __future__ import annotations

import json

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)

BOTH = {"signoff": "required", "aiTrailers": "forbid"}
SIGN = "Signed-off-by: A Developer <dev@example.invalid>"


def started(sb, rules=BOTH, **policy):
    sb.add_repo("p", scope="personal", tracker=None, commitRules=rules, **policy)
    sb.grove("new-quick", "p", "Fix")
    return sb.dev / "p" / "quick-Fix"


def commit(sb, wt, msg, name="a.txt"):
    return sb.commit(wt, {name: msg + "\n"}, msg)


def test_a_repo_without_the_key_is_not_checked(sb):
    wt = started(sb, rules=None)
    commit(sb, wt, "plain\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    assert "nothing to check" in sb.grove("check-identity", "p", "quick-Fix").out
    assert "COMMITRULES" not in sb.grove("policy").out


def test_a_commit_without_a_signoff_is_named_with_its_fix(sb):
    wt = started(sb, rules={"signoff": "required"})
    commit(sb, wt, "no signoff here")
    commit(sb, wt, f"good one\n\n{SIGN}", "b.txt")
    r = sb.grove("check-identity", "p", "quick-Fix", ok=False)
    assert "no signoff here" in r.err and "no Signed-off-by from a person" in r.err
    assert "good one" not in r.err and "git commit --amend -s" in r.err and "Nothing was pushed" in r.err
    assert "Going on" in sb.grove("check-identity", "p", "quick-Fix", "--anyway").err


@pytest.mark.parametrize("trailer", [
    "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>",
    "Claude-Session: https://claude.ai/code/session_x",
    "🤖 Generated with [Claude Code](https://claude.com/claude-code)",
])
def test_each_ai_trailer_is_refused(sb, trailer):
    wt = started(sb, rules={"aiTrailers": "forbid"})
    commit(sb, wt, f"subject here\n\n{trailer}")
    r = sb.grove("check-identity", "p", "quick-Fix", ok=False)
    assert "subject here" in r.err and "AI attribution" in r.err and trailer in r.err and "rebase -i" in r.err


def test_a_human_co_author_is_fine_and_an_ai_signoff_is_not_one(sb):
    wt = started(sb)
    commit(sb, wt, f"ok\n\nCo-Authored-By: Pat Person <pat@example.invalid>\n{SIGN}")
    assert "Every commit" in sb.grove("check-identity", "p", "quick-Fix").out
    commit(sb, wt, "bot signed\n\nSigned-off-by: Claude <noreply@anthropic.com>", "b.txt")
    assert "bot signed" in sb.grove("check-identity", "p", "quick-Fix", ok=False).err


def test_publish_refuses_and_pushes_nothing(sb):
    wt = started(sb, directPush=True)
    commit(sb, wt, "unsigned")
    main = sb.git("rev-parse", "main", cwd=sb.origin / "p.git")
    r = sb.grove("publish-quick", "p", "Fix", ok=False)
    assert "unsigned" in r.err and sb.git("rev-parse", "main", cwd=sb.origin / "p.git") == main
    sb.grove("publish-quick", "p", "Fix", "--anyway")
    assert sb.git("rev-parse", "main", cwd=sb.origin / "p.git") != main


def test_set_shows_and_clears_the_rules(sb):
    sb.add_repo("p", scope="personal", tracker=None)
    sb.grove("policy", "p", "--set", "commitRules=signoff=required,aiTrailers=forbid")
    out = sb.grove("policy", "p").out
    assert "COMMITRULES" in out and "signoff=required,aiTrailers=forbid" in out
    sb.grove("policy", "p", "--set", "commitRules=none")
    assert "COMMITRULES" not in sb.grove("policy", "p").out
    assert "commitRules takes" in sb.grove("policy", "p", "--set", "commitRules=signoff=maybe", ok=False).err


def test_a_bad_value_in_the_file_is_reported(sb):
    from test_triage import triage, write
    write(sb.tool / "repos.local.json", {"repos": [
        {"name": "broken", "url": "https://example.invalid/broken.git", "tracker": None,
         "commitRules": {"signoff": "sometimes"}}]})
    problems = "\n".join(triage(sb, "new-ticket", "refuses", "broken")["problems"])
    assert 'commitRules "signoff": "sometimes" is not a rule grove knows' in problems
