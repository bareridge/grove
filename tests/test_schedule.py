"""grove schedule: cron, events (a review request, an issue label), recipes with a wait and an approval,
the machine's room, and the record each run leaves. The gh stub answers gh search prs / issue list / pr list
from bin/search.json, issues.json and pr-list.json."""
from __future__ import annotations

import json
import sys
import time

import pytest

from conftest import CHECKOUT

sys.path.insert(0, str(CHECKOUT))
import grove_schedule as gs  # noqa: E402


@pytest.fixture(autouse=True)
def no_runner(sb):
    sb.env["GROVE_SCHEDULE_NO_RUNNER"] = "1"
    sb.env["GROVE_QUEUE_NO_RUNNER"] = "1"


@pytest.fixture
def gh_repo(sb, repo):
    """demo, on GitHub as acme/demo (only its slug: git still uses the local origin)."""
    sb.repos[0]["url"] = "https://github.com/acme/demo.git"
    sb.save_repos()
    return repo


def answer(sb, name: str, data) -> None:
    (sb.bin / name).write_text(json.dumps(data), encoding="utf-8")


def runs(sb) -> list[dict]:
    return json.loads(sb.grove("schedule", "runs", "--json").out)["runs"]


def listed(sb) -> dict:
    return json.loads(sb.grove("schedule", "list", "--json").out)


def rewind(sb, name: str, seconds: int) -> None:
    path = sb.home / ".grove" / "schedule" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["fired"][name] = time.time() - seconds
    path.write_text(json.dumps(state), encoding="utf-8")


def test_cron_lines_parse_and_say_when_they_fired():
    base = time.mktime((2026, 12, 13, 1, 59, 30, 0, 0, -1))  # Sunday
    assert gs.cron_due("0 2 * * *", base, base + 60)
    assert not gs.cron_due("0 2 * * *", base + 60, base + 3600)
    assert gs.cron_due("*/15 * * * *", base, base + 20 * 60)
    assert gs.cron_due("0 2 * * 0", base, base + 60) and not gs.cron_due("0 2 * * 1", base, base + 60)
    assert gs.cron_due("0 2 13 * 1", base, base + 60)  # day of month OR weekday when both are given
    assert gs.cron_due("0 2 * * 7", base, base + 60)  # 7 is Sunday too
    for bad in ("0 2 * *", "61 * * * *", "a b c d e", "*/0 * * * *"):
        with pytest.raises(gs.ScheduleError):
            gs.parse_cron(bad)


def test_a_nightly_prompt_fires_on_its_own_and_shows_its_last_result(sb, gh_repo):
    sb.grove("schedule", "add", "nightly", "--cron", "0 2 * * *", "--repo", "demo", "--action", "quick",
             "--prompt", "Tidy the README for {schedule}")
    assert "never" in sb.grove("schedule", "list").out
    assert "Nothing due" in sb.grove("schedule", "tick").text  # armed at add: no catch-up for the time before
    rewind(sb, "nightly", 2 * 86400)
    assert "nightly: fired (run #1)" in sb.grove("schedule", "tick").out
    assert (sb.dev / "demo" / "quick-Nightly-1").is_dir()
    run = runs(sb)[0]
    assert run["status"] == "done" and run["steps"][0]["status"] == "done" and run["trigger"] == "cron 0 2 * * *"
    assert "#1 done" in sb.grove("schedule", "list").out
    assert "Nothing due" in sb.grove("schedule", "tick").text  # fired once, not again
    sb.grove("schedule", "run", "nightly")  # by hand
    assert (sb.dev / "demo" / "quick-Nightly-2").is_dir()


def test_a_review_request_starts_a_review_once(sb, gh_repo):
    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)
    sha = sb.commit(author, {"feature.txt": "one\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/12/head", cwd=author)
    sb.set_pr(12, title="Add a feature", headRefOid=sha)
    pr = {"repository": {"nameWithOwner": "acme/demo"}, "number": 12, "title": "Add a feature", "isDraft": False,
          "url": "https://github.com/acme/demo/pull/12", "updatedAt": "2026-12-13T10:00:00Z", "author": {"login": "someone"}}
    answer(sb, "search.json", [{**pr, "number": 5, "url": "https://github.com/acme/demo/pull/5"}])  # asking before it was added
    sb.grove("schedule", "add", "reviews", "--on", "review-requested", "--action", "review")
    assert "Nothing due" in sb.grove("schedule", "tick").text and not runs(sb)  # the first look only records
    answer(sb, "search.json", [{**pr, "number": 5, "url": "https://github.com/acme/demo/pull/5"}, pr,
                              {**pr, "number": 7, "isDraft": True, "url": "https://github.com/acme/demo/pull/7"},
                              {**pr, "number": 8, "repository": {"nameWithOwner": "acme/other"}, "url": "https://github.com/acme/other/pull/8"}])
    assert "review of acme/demo#12 requested (run #1)" in sb.grove("schedule", "tick").out
    assert (sb.dev / "demo" / "review-PR12").is_dir()
    assert "Nothing due" in sb.grove("schedule", "tick").text and len(runs(sb)) == 1
    row = listed(sb)["schedules"][0]
    assert row["trigger"] == "on review-requested" and row["lastRun"]["status"] == "done"


def test_an_issue_label_starts_a_run_with_the_issue_in_its_prompt(sb, gh_repo):
    answer(sb, "issues.json", [{"number": 3, "title": "Old", "url": "https://github.com/acme/demo/issues/3"}])
    sb.grove("schedule", "add", "triage", "--on", "issue-labeled:agent", "--repo", "demo", "--action", "quick",
             "--prompt", "Look at #{number}: {title}")
    sb.grove("schedule", "tick")
    answer(sb, "issues.json", [{"number": 3, "title": "Old", "url": "u3"}, {"number": 9, "title": "Slow board", "url": "u9"}])
    assert "issue #9 labeled agent" in sb.grove("schedule", "tick").out
    assert "label agent" in " ".join(sb.gh_calls()) or "--label agent" in " ".join(sb.gh_calls())
    assert runs(sb)[0]["ctx"]["title"] == "Slow board" and (sb.dev / "demo" / "quick-Triage-1").is_dir()


def test_a_recipe_waits_for_the_pr_then_for_the_users_answer(sb, gh_repo):
    sb.grove("schedule", "add", "fix", "--repo", "demo", "--step", "quick=Fix the typo", "--step", "wait-pr",
             "--step", "ask=Finish {branch}?", "--step", "nudge=Please look")
    sb.grove("schedule", "run", "fix")
    assert (sb.dev / "demo" / "quick-Fix-1").is_dir()
    run = runs(sb)[0]
    assert run["status"] == "running" and [s["status"] for s in run["steps"]] == ["done", "waiting", "pending", "pending"]
    sb.grove("schedule", "tick")
    assert runs(sb)[0]["note"] == "waiting for the change's PR"
    answer(sb, "pr-list.json", [{"number": 21, "url": "https://github.com/acme/demo/pull/21", "state": "OPEN"}])
    sb.grove("schedule", "tick")
    run = runs(sb)[0]
    assert run["status"] == "waiting" and run["ctx"]["pr"] == 21
    asks = listed(sb)["approvals"]
    assert asks[0]["run"] == 1 and asks[0]["question"] == "Finish quick-Fix-1?"
    assert "Waiting for you" in sb.grove("schedule", "list").out
    assert "not waiting" in sb.grove("schedule", "approve", "9", ok=False).text
    sb.grove("schedule", "approve", "1")  # the nudge comment is gh's, which the stub refuses: the run says so
    run = runs(sb)[0]
    assert [s["status"] for s in run["steps"]] == ["done", "done", "done", "failed"] and run["status"] == "failed"
    assert any("--head quick-Fix-1" in c for c in sb.gh_calls())


def test_denying_ends_the_run(sb, gh_repo):
    sb.grove("schedule", "add", "ask", "--repo", "demo", "--step", "ask=Go?", "--step", "quick")
    sb.grove("schedule", "run", "ask")
    assert runs(sb)[0]["status"] == "waiting"
    sb.grove("schedule", "deny", "1")
    run = runs(sb)[0]
    assert run["status"] == "declined" and not (sb.dev / "demo" / "quick-Ask-1").exists()
    assert "declined" in sb.grove("schedule", "list").out


def test_a_full_machine_holds_the_start_until_there_is_room(sb, gh_repo):
    (sb.tool / "config.json").write_text(json.dumps({"maxAgents": 0}), encoding="utf-8")
    sb.grove("schedule", "add", "busy", "--repo", "demo", "--cron", "0 2 * * *", "--action", "quick")
    sb.grove("schedule", "run", "busy")
    run = runs(sb)[0]
    assert run["status"] == "running" and "waiting for room" in run["note"] and not (sb.dev / "demo" / "quick-Busy-1").exists()
    (sb.tool / "config.json").write_text(json.dumps({"maxAgents": 5}), encoding="utf-8")
    sb.grove("schedule", "tick")
    assert runs(sb)[0]["status"] == "done" and (sb.dev / "demo" / "quick-Busy-1").is_dir()


def test_pause_resume_remove_and_the_shared_file(sb, gh_repo):
    sb.grove("schedule", "add", "a", "--cron", "0 2 * * *", "--repo", "demo", "--action", "quick")
    sb.grove("schedule", "add", "b", "--cron", "0 3 * * *", "--repo", "demo", "--action", "quick", "--share")
    assert (sb.tool / "schedules.json").is_file() and (sb.home.parent / "tool" / "schedules.local.json").is_file()
    rewind(sb, "a", 2 * 86400)
    sb.grove("schedule", "pause", "a")
    assert "paused" in sb.grove("schedule", "list").out and "Nothing due" in sb.grove("schedule", "tick").text
    sb.grove("schedule", "resume", "a")
    assert "exists" in sb.grove("schedule", "add", "a", "--cron", "* * * * *", "--repo", "demo", "--action", "quick", ok=False).text
    assert "--share" in sb.grove("schedule", "remove", "b", ok=False).text
    sb.grove("schedule", "remove", "b", "--share")
    sb.grove("schedule", "remove", "a")
    assert listed(sb)["schedules"] == []
    assert "No schedule is called" in sb.grove("schedule", "remove", "a", ok=False).text


def test_a_bad_definition_is_refused(sb, gh_repo):
    for args in (["x", "--cron", "0 2 * * *", "--on", "review-requested", "--action", "review"],
                 ["x", "--repo", "demo"],
                 ["x", "--cron", "0 2 * * *", "--action", "quick"], ["x", "--on", "issue-labeled", "--repo", "demo", "--action", "quick"],
                 ["x", "--on", "pr-checks-failed", "--action", "nudge"], ["bad name", "--cron", "0 2 * * *", "--repo", "demo", "--action", "quick"],
                 ["x", "--cron", "0 2 * * *", "--repo", "nope", "--action", "quick"]):
        assert sb.grove("schedule", "add", *args, ok=False).code == 1, args
    assert listed(sb)["schedules"] == []


# --- fail-safe (GH-47): a schedule never stalls on psutil or a typo'd limit -----------------

def test_a_schedule_starts_without_psutil_with_and_without_limits(sb, gh_repo):
    from test_balance import hide_psutil
    hide_psutil(sb)
    sb.grove("schedule", "add", "plain", "--repo", "demo", "--cron", "0 2 * * *", "--action", "quick")
    sb.grove("schedule", "run", "plain")
    assert runs(sb)[0]["status"] == "done" and (sb.dev / "demo" / "quick-Plain-1").is_dir()
    (sb.tool / "config.json").write_text(json.dumps({"maxAgents": 0}), encoding="utf-8")
    sb.grove("schedule", "run", "plain")  # not measured: starts, as grove's own start does
    assert (sb.dev / "demo" / "quick-Plain-2").is_dir()


def test_a_malformed_limit_does_not_hold_a_schedule(sb, gh_repo):
    (sb.tool / "config.json").write_text(json.dumps({"maxAgents": "many"}), encoding="utf-8")
    sb.grove("schedule", "add", "typo", "--repo", "demo", "--cron", "0 2 * * *", "--action", "quick")
    sb.grove("schedule", "run", "typo")
    assert runs(sb)[0]["status"] == "done" and (sb.dev / "demo" / "quick-Typo-1").is_dir()


# --- console watchers (GH-52): a log stream notifies on a pattern or on silence ------------

def wait_for(cond, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def sent(monkeypatch):
    got = []
    monkeypatch.setattr(gs, "console_notify", lambda title, body: got.append((title, body)) or "")
    return got


def watched(tmp_path, **cfg):
    log = tmp_path / "console.log"
    log.write_text("old line: a panic before the watch began\n", encoding="utf-8")
    s = {"name": "bench", "on": "console", "steps": [], "console": {"source": {"file": str(log)}, **cfg}}
    gs.validate(s, "test")
    return log, s, gs.Console(s["console"]["source"]), {"fired": {}, "quiet": False}


def append(log, text):
    with open(log, "a", encoding="utf-8") as f:
        f.write(text)


def test_a_pattern_sends_the_lines_before_it_and_only_what_comes_from_now(tmp_path, sent):
    log, s, c, st = watched(tmp_path, patterns=[{"match": "Kernel panic", "title": "Board panicked"}], lines=3)
    try:
        append(log, "boot 1\nboot 2\nboot 3\nKernel panic - not syncing\nlater line\n")
        assert wait_for(lambda: len(c.tail) >= 5)
        out = gs.console_look(None, s, c, st, time.time())
        assert out == ["bench: Board panicked"]
        assert sent == [("Board panicked", "boot 2\nboot 3\nKernel panic - not syncing")]  # the last 3 up to the match, not the old line
        assert gs.console_look(None, s, c, st, time.time()) == []                     # nothing new
        append(log, "Kernel panic again\n")
        assert wait_for(lambda: len(c.tail) >= 6)
        assert gs.console_look(None, s, c, st, time.time()) == []                     # the same pattern waits out its cooldown
        assert gs.console_look(None, s, c, st, time.time() + 1000) == [] and len(sent) == 1
        append(log, "Kernel panic once more\n")
        assert wait_for(lambda: len(c.tail) >= 7)
        assert len(gs.console_look(None, s, c, st, time.time() + 1000)) == 1 and len(sent) == 2
    finally:
        c.close()


def test_secrets_are_redacted_and_the_body_is_capped(tmp_path, sent):
    log, s, c, st = watched(tmp_path, patterns=[{"match": "FAIL"}], redact=[r"hunter\d"], lines=50)
    try:
        append(log, "login password=swordfish ok\nuser typed hunter2\n" + "x" * 80 + "\n" * 0 + "".join(f"pad {i} " + "y" * 40 + "\n" for i in range(40)) + "FAIL\n")
        assert wait_for(lambda: len(c.tail) >= 43)
        gs.console_look(None, s, c, st, time.time())
        title, body = sent[0]
        assert title.startswith("bench") and body.endswith("FAIL") and len(body) <= gs.BODY_MAX
        whole = gs.console_body(["login password=swordfish ok", "token: abc123", "user typed hunter2"], s["console"])
        assert "swordfish" not in whole and "abc123" not in whole and "hunter2" not in whole and whole.count("[redacted]") == 3
    finally:
        c.close()


def test_silence_notifies_once_until_the_log_speaks_again(tmp_path, sent):
    log, s, c, st = watched(tmp_path, silence=5)
    try:
        now = time.time()
        assert gs.console_look(None, s, c, st, now + 60) == []
        out = gs.console_look(None, s, c, st, now + 301)
        assert len(out) == 1 and "silent for 5 min" in out[0] and sent[0][0] == "bench: no output for 5 min"
        assert gs.console_look(None, s, c, st, now + 900) == [] and len(sent) == 1
        append(log, "alive\n")
        assert wait_for(lambda: c.tail)
        assert gs.console_look(None, s, c, st, time.time()) == []                     # speaks: armed again
        assert len(gs.console_look(None, s, c, st, time.time() + 301)) == 1 and len(sent) == 2
    finally:
        c.close()


def test_a_command_is_read_and_a_truncated_file_is_followed(tmp_path, sent):
    s = {"name": "cmd", "on": "console", "console": {"source": {"cmd": f"{sys.executable} -c \"print('hello'); print('PANIC now')\""},
                                                    "patterns": [{"match": "PANIC"}]}}
    gs.validate(s, "test")
    c, st = gs.Console(s["console"]["source"]), {"fired": {}, "quiet": False}
    assert wait_for(lambda: len(c.tail) == 2 and not c.alive())
    assert gs.console_look(None, s, c, st, time.time()) and sent[0][1] == "hello\nPANIC now" and "ended" in c.error
    log, s2, c2, _ = watched(tmp_path, silence=1)
    try:
        append(log, "a long first line of an old log\n")
        assert wait_for(lambda: len(c2.tail) == 1)
        log.write_text("new\n", encoding="utf-8")                                      # rotated: shorter than before
        assert wait_for(lambda: list(c2.tail)[-1:] == ["new"])
    finally:
        c2.close()


def test_a_console_is_added_listed_and_refused_when_wrong(sb, tmp_path):
    log = tmp_path / "bench.log"
    log.write_text("", encoding="utf-8")
    sb.grove("schedule", "add", "bench", "--on", "console", "--file", str(log), "--pattern", "Kernel panic=Board panicked",
             "--pattern", "BUG:", "--silence", "10", "--redact", r"key=\S+")
    row = listed(sb)["schedules"][0]
    assert row["trigger"] == "on console" and row["steps"] == ["notify"]
    saved = json.loads((sb.tool / "schedules.local.json").read_text(encoding="utf-8"))["schedules"][0]["console"]
    assert saved["source"] == {"file": str(log)} and saved["silence"] == 10 and saved["patterns"][0] == {"match": "Kernel panic", "title": "Board panicked"}
    assert "Nothing due" in sb.grove("schedule", "tick").text                          # the one-shot tick leaves a console to the watcher
    assert "not run" in sb.grove("schedule", "run", "bench", ok=False).text
    for args in (["x", "--on", "console", "--pattern", "a"],                           # no source
                 ["x", "--on", "console", "--file", "f", "--cmd", "c", "--pattern", "a"],  # two
                 ["x", "--on", "console", "--file", "f"],                             # says nothing ever
                 ["x", "--on", "console", "--file", "f", "--pattern", "("],           # not a regex
                 ["x", "--on", "console", "--file", "f", "--silence", "0"],
                 ["x", "--on", "console", "--file", "f", "--pattern", "a", "--lines", "0"]):
        assert sb.grove("schedule", "add", *args, ok=False).code == 1, args
    assert len(listed(sb)["schedules"]) == 1


def test_console_tick_starts_stops_and_restarts_readers(sb, tmp_path, sent):
    sys.path.insert(0, str(CHECKOUT))
    import grove as g
    log = tmp_path / "bench.log"
    log.write_text("", encoding="utf-8")
    sb.grove("schedule", "add", "bench", "--on", "console", "--file", str(log), "--pattern", "BOOM")
    # the sandbox's pack and state, as the grove process sees them
    g.PACK_HOME, g.PACK_DIR, g.STATE_DIR = sb.tool, sb.tool, sb.home / ".grove"
    consoles, marks = {}, {}
    try:
        assert gs.console_tick(g, consoles, marks) == [] and "bench" in consoles
        append(log, "BOOM\n")
        assert wait_for(lambda: consoles["bench"][0].tail)
        assert gs.console_tick(g, consoles, marks) == ["bench: bench: BOOM"]
        sb.grove("schedule", "pause", "bench")
        gs.console_tick(g, consoles, marks)
        assert consoles == {}
    finally:
        for c, _ in consoles.values():
            c.close()
