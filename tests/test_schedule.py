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

def wait_for(cond, seconds=60.0):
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
        assert wait_for(lambda: c.count >= 5)
        out = gs.console_look(None, s, c, st, time.time())
        assert out == ["bench: Board panicked"]
        assert sent == [("Board panicked", "boot 2\nboot 3\nKernel panic - not syncing")]  # the last 3 up to the match, not the old line
        assert gs.console_look(None, s, c, st, time.time()) == []                     # nothing new
        append(log, "Kernel panic again\n")
        assert wait_for(lambda: c.count >= 6)
        assert gs.console_look(None, s, c, st, time.time()) == []                     # the same pattern waits out its cooldown
        assert gs.console_look(None, s, c, st, time.time() + 1000) == [] and len(sent) == 1
        append(log, "Kernel panic once more\n")
        assert wait_for(lambda: c.count >= 7)
        assert len(gs.console_look(None, s, c, st, time.time() + 1000)) == 1 and len(sent) == 2
    finally:
        c.close()


def test_secrets_are_redacted_and_the_body_is_capped(tmp_path, sent):
    log, s, c, st = watched(tmp_path, patterns=[{"match": "FAIL"}], redact=[r"hunter\d"], lines=50)
    try:
        append(log, "login password=swordfish ok\nuser typed hunter2\n" + "x" * 80 + "\n" * 0 + "".join(f"pad {i} " + "y" * 40 + "\n" for i in range(40)) + "FAIL\n")
        assert wait_for(lambda: c.count >= 43)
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
        c.last -= 10   # the watch began before `now`: new output must be later than that on any clock, even one that has not ticked
        now = time.time()
        assert gs.console_look(None, s, c, st, now + 60) == []
        out = gs.console_look(None, s, c, st, now + 301)
        assert len(out) == 1 and "silent for 5 min" in out[0] and sent[0][0] == "bench: no output for 5 min"
        assert gs.console_look(None, s, c, st, now + 900) == [] and len(sent) == 1
        append(log, "alive\n")
        assert wait_for(lambda: c.count)
        assert gs.console_look(None, s, c, st, time.time()) == []                     # speaks: armed again
        assert len(gs.console_look(None, s, c, st, time.time() + 301)) == 1 and len(sent) == 2
    finally:
        c.close()


def test_a_command_is_read_and_a_truncated_file_is_followed(tmp_path, sent):
    s = {"name": "cmd", "on": "console", "console": {"source": {"cmd": f"{sys.executable} -c \"print('hello'); print('PANIC now')\""},
                                                    "patterns": [{"match": "PANIC"}]}}
    gs.validate(s, "test")
    c, st = gs.Console(s["console"]["source"]), {"fired": {}, "quiet": False}
    assert wait_for(lambda: c.count == 2 and not c.alive())
    assert gs.console_look(None, s, c, st, time.time()) and sent[0][1] == "hello\nPANIC now" and "ended" in c.error
    log, s2, c2, _ = watched(tmp_path, silence=1)
    try:
        append(log, "a long first line of an old log\n")
        assert wait_for(lambda: c2.count == 1)
        log.write_text("new\n", encoding="utf-8")                                      # rotated: shorter than before
        assert wait_for(lambda: c2.count == 2)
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
        assert wait_for(lambda: consoles["bench"][0].count)
        assert gs.console_tick(g, consoles, marks) == ["bench: bench: BOOM"]
        sb.grove("schedule", "pause", "bench")
        gs.console_tick(g, consoles, marks)
        assert consoles == {}
    finally:
        for c, _ in consoles.values():
            c.close()


# --- Greptile's review of the first version ----------------------------------------------------

def test_quoted_secrets_are_blanked_whole():
    cfg = {}
    for line, gone in (('password="first second" next', "second"), ('{"token": "abc 123", "n": 1}', "abc"), ("api_key='k 1' x", "k 1"),
                       ("access_token=zzz9", "zzz9"), ("Password: hunter2", "hunter2")):
        out = gs.console_body([line], cfg)
        assert gone not in out and "[redacted]" in out, (line, out)
    assert gs.console_body(['password="first second" next'], cfg) == 'password="first second" next'.replace('"first second"', "[redacted]")


def test_context_is_right_when_a_burst_outgrows_the_ring(tmp_path, sent):
    log, s, c, st = watched(tmp_path, patterns=[{"match": "^MATCH"}], lines=2)
    try:
        append(log, "MATCH first\n" + "".join(f"later {i}\n" for i in range(250)))
        assert wait_for(lambda: c.count >= 251)
        gs.console_look(None, s, c, st, time.time())
        assert sent == [(f"bench: ^MATCH", "MATCH first")]
    finally:
        c.close()


def test_pending_lines_are_bounded(tmp_path):
    log, s, c, st = watched(tmp_path, silence=1)
    try:
        append(log, "".join(f"n{i}\n" for i in range(gs.CONSOLE_PENDING + 500)))
        assert wait_for(lambda: c.count >= gs.CONSOLE_PENDING + 500)
        assert len(c.fresh) == gs.CONSOLE_PENDING and c.fresh[-1] == f"n{gs.CONSOLE_PENDING + 499}"
    finally:
        c.close()


def test_a_log_renamed_and_made_again_is_followed(tmp_path, sent):
    log, s, c, st = watched(tmp_path, patterns=[{"match": "PANIC"}])
    try:
        append(log, "one\n")
        assert wait_for(lambda: c.count == 1)
        for _ in range(50):                                        # Windows: the reader has the file open for a moment
            try:
                log.rename(tmp_path / "console.log.1")
                break
            except PermissionError:
                time.sleep(0.05)
        log.write_text("fresh log\nPANIC in the new one\n", encoding="utf-8")
        assert wait_for(lambda: c.count == 3)
        assert gs.console_look(None, s, c, st, time.time()) and sent[0][1].endswith("PANIC in the new one")
    finally:
        c.close()


def test_the_stream_is_open_before_the_first_look(tmp_path, sent):
    log = tmp_path / "early.log"
    log.write_text("before\n", encoding="utf-8")
    c = gs.Console({"file": str(log)})
    try:
        append(log, "straight after\n")                           # no wait: the reader has not necessarily started
        assert wait_for(lambda: c.count == 1) and list(c.fresh) == ["straight after"]
    finally:
        c.close()


def test_progress_without_a_newline_is_not_silence(tmp_path, sent):
    log, s, c, st = watched(tmp_path, silence=5)
    try:
        now = time.time()
        gs.console_look(None, s, c, st, now)
        # Start both clocks at 0.0, not at `now`: where the clock ticks coarsely (Windows) the progress can be stamped
        # with the very same time as `now`, and "later than now" would then never hold.
        c.last = st["last"] = 0.0
        append(log, "....")
        assert wait_for(lambda: c.last > 0.0)
        assert gs.console_look(None, s, c, st, c.last + 200) == []
        assert len(gs.console_look(None, s, c, st, c.last + 400)) == 1
    finally:
        c.close()


@pytest.mark.skipif(sys.platform == "win32", reason="a FIFO stands in for a quiet serial device")
def test_a_quiet_device_reader_lets_go_when_closed(tmp_path):
    import os
    fifo = tmp_path / "tty"
    os.mkfifo(fifo)
    keep = os.open(fifo, os.O_RDWR)                                # a writer that says nothing
    try:
        c = gs.Console({"device": str(fifo)})
        assert c.alive()
        t = time.time()
        c.close()
        assert not c.alive() and time.time() - t < 2
    finally:
        os.close(keep)


def test_a_command_that_ends_between_looks_is_still_read_and_a_missing_file_recovers(sb, tmp_path, sent):
    sys.path.insert(0, str(CHECKOUT))
    import grove as g
    g.PACK_HOME, g.PACK_DIR, g.STATE_DIR = sb.tool, sb.tool, sb.home / ".grove"
    code = tmp_path / "boom.py"
    code.write_text("print('PANIC and out')\n", encoding="utf-8")
    sb.grove("schedule", "add", "once", "--on", "console", "--cmd", f'"{sys.executable}" "{code}"', "--pattern", "PANIC")
    later = tmp_path / "later.log"
    sb.grove("schedule", "add", "late", "--on", "console", "--file", str(later), "--silence", "30")
    consoles, marks = {}, {}
    try:
        gs.console_tick(g, consoles, marks)
        assert wait_for(lambda: not consoles["once"][0].alive())      # it wrote and ended before the next look
        out = gs.console_tick(g, consoles, marks)
        assert "once: once: PANIC" in out and sent[0][1] == "PANIC and out"
        errs = json.loads((sb.home / ".grove" / "schedule" / "state.json").read_text(encoding="utf-8"))["errors"]
        assert "late" in errs
        later.write_text("", encoding="utf-8")
        gs.console_tick(g, consoles, marks)
        assert wait_for(lambda: consoles["late"][0].alive()) and not consoles["late"][0].error
        errs = json.loads((sb.home / ".grove" / "schedule" / "state.json").read_text(encoding="utf-8"))["errors"]
        assert "late" not in errs
    finally:
        for c, _ in consoles.values():
            c.close()


def test_a_class_with_an_equals_sign_in_a_pattern_and_a_hand_written_definition(sb, tmp_path):
    assert gs.split_title("status[=]ok=Ready") == ("status[=]ok", "Ready")
    assert gs.split_title(r"a\=b=T") == (r"a\=b", "T") and gs.split_title("plain") == ("plain", "")
    sb.grove("schedule", "add", "eq", "--on", "console", "--file", str(tmp_path / "x"), "--pattern", "status[=]ok=Ready")
    (sb.tool / "schedules.local.json").write_text(json.dumps({"schedules": [
        {"name": "hand", "on": "console", "console": {"source": {"file": "x"}, "patterns": [{"match": "a"}]}}]}), encoding="utf-8")
    assert sb.grove("schedule", "list").code == 0 and listed(sb)["schedules"][0]["steps"] == ["notify"]


# --- the review bot's watcher: --on pr-head, step review-bot (GH-93) -------------------------

def head_pr(number, sha, base="main", checks=("SUCCESS",), draft=False, labels=()):
    return {"number": number, "title": f"PR {number}", "url": f"https://github.com/acme/demo/pull/{number}", "headRefOid": sha,
            "baseRefName": base, "isDraft": draft, "author": {"login": "sam"},
            "labels": [{"name": l} for l in labels],
            "statusCheckRollup": [{"__typename": "CheckRun", "conclusion": c} for c in checks]}


def watcher(sb):
    sb.grove("policy", "demo", "--set", "autoReview=true")
    sb.grove("schedule", "add", "bot", "--on", "pr-head", "--repo", "demo", "--action", "review-bot")


def test_pr_head_fires_once_per_head_after_ci_finished_into_main_or_edge(sb, gh_repo):
    watcher(sb)
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40)])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")  # the first look only records
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40), head_pr(2, "b" * 40, checks=("SUCCESS", "")),  # CI still running
                                head_pr(3, "c" * 40, base="feature"), head_pr(4, "d" * 40, draft=True),
                                head_pr(5, "e" * 40, base="edge", checks=("FAILURE",)),               # a failed CI is finished too
                                head_pr(6, "f" * 40, base="edge", checks=())])
    out = sb.grove("schedule", "tick").out
    assert "new head eeeeeeee on PR #5" in out and "new head ffffffff on PR #6" in out
    assert not any(f"PR #{n}" in out for n in (1, 2, 3, 4))
    assert [r["ctx"]["number"] for r in runs(sb)] == [5, 6]
    # CI of #2 finishes: it fires; the same heads never again, not even when a rerun made #5's checks pending for a look
    answer(sb, "pr-list.json", [head_pr(2, "b" * 40), head_pr(5, "e" * 40, base="edge", checks=("")), head_pr(6, "f" * 40, base="edge", checks=())])
    assert "new head bbbbbbbb on PR #2" in sb.grove("schedule", "tick").out
    answer(sb, "pr-list.json", [head_pr(5, "e" * 40, base="edge", checks=("FAILURE",)), head_pr(2, "b" * 40)])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")
    # a push is a new head of the same PR
    answer(sb, "pr-list.json", [head_pr(2, "9" * 40)])
    assert "new head 99999999 on PR #2" in sb.grove("schedule", "tick").out


def test_pr_head_requeues_once_when_full_review_label_is_added(sb, gh_repo):
    watcher(sb)
    answer(sb, "pr-list.json", [])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")

    # PR #10 appears with red CI (skipped by bot) and no full-review label: fires once.
    sha1 = "a" * 40
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("FAILURE",))])
    out = sb.grove("schedule", "tick").out
    assert f"new head {sha1[:8]} on PR #10" in out
    assert any("pr list" in c and "labels" in c for c in sb.gh_calls())
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")

    # Adding full-review re-queues the same head once.
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("FAILURE",), labels=("full-review",))])
    out = sb.grove("schedule", "tick").out
    assert f"full-review requested for {sha1[:8]} on PR #10" in out
    assert len(runs(sb)) == 2

    # Subsequent ticks (and CI reruns) do not loop.
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("",), labels=("full-review",))])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("FAILURE",), labels=("full-review",))])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")

    # Removing full-review on that same head does not re-queue.
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("FAILURE",))])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")

    # A PR that arrives already carrying full-review fires once, stays quiet if label is kept or removed,
    # and fires again on a new commit.
    sha2 = "b" * 40
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("FAILURE",)), head_pr(11, sha2, labels=("full-review",))])
    out = sb.grove("schedule", "tick").out
    assert f"full-review requested for {sha2[:8]} on PR #11" in out
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("FAILURE",)), head_pr(11, sha2)])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")
    sha3 = "c" * 40
    answer(sb, "pr-list.json", [head_pr(10, sha1, checks=("FAILURE",)), head_pr(11, sha3, labels=("full-review",))])
    out = sb.grove("schedule", "tick").out
    assert f"full-review requested for {sha3[:8]} on PR #11" in out


def test_pr_head_protects_full_review_marker_from_trimming_while_open(sb, gh_repo):
    """After full-review is removed, `<num>@<sha>:full` stays protected from SEEN_KEEP trimming while the head is open."""
    watcher(sb)
    answer(sb, "pr-list.json", [])
    sb.grove("schedule", "tick")

    sha1 = "a" * 40
    answer(sb, "pr-list.json", [head_pr(1, sha1, labels=("full-review",))])
    assert f"full-review requested for {sha1[:8]} on PR #1" in sb.grove("schedule", "tick").out

    path = sb.home / ".grove" / "schedule" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    assert f"1@{sha1}" in state["seen"]["bot"] and f"1@{sha1}:full" in state["seen"]["bot"]

    # Remove full-review while PR #1 stays open at sha1, and push both markers to the oldest end past SEEN_KEEP.
    answer(sb, "pr-list.json", [head_pr(1, sha1)])
    closed = [f"{n}@{'0' * 40}" for n in range(900, 900 + gs.SEEN_KEEP + 20)]
    state["seen"]["bot"] = [f"1@{sha1}", f"1@{sha1}:full", *closed]
    path.write_text(json.dumps(state), encoding="utf-8")

    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")
    seen = json.loads(path.read_text(encoding="utf-8"))["seen"]["bot"]
    assert len(seen) == gs.SEEN_KEEP and f"1@{sha1}" in seen and f"1@{sha1}:full" in seen

    # Re-adding full-review on the same open head does not queue a duplicate full review.
    answer(sb, "pr-list.json", [head_pr(1, sha1, labels=("full-review",))])
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")

    # Once PR #1 is no longer open, both markers can be trimmed away past SEEN_KEEP.
    answer(sb, "pr-list.json", [])
    state = json.loads(path.read_text(encoding="utf-8"))
    state["seen"]["bot"] = [f"1@{sha1}", f"1@{sha1}:full", *closed]
    path.write_text(json.dumps(state), encoding="utf-8")
    assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")
    seen = json.loads(path.read_text(encoding="utf-8"))["seen"]["bot"]
    assert len(seen) == gs.SEEN_KEEP and f"1@{sha1}" not in seen and f"1@{sha1}:full" not in seen


def test_pr_head_needs_autoreview_in_the_policy(sb, gh_repo):
    sb.grove("schedule", "add", "bot", "--on", "pr-head", "--repo", "demo", "--action", "review-bot")
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40)])
    sb.grove("schedule", "tick")
    assert "no autoReview" in listed(sb)["schedules"][0]["error"]
    assert not runs(sb)


def test_review_bot_step_is_shadow_until_the_policy_posts():
    class G:
        def __init__(self, post):
            self.post = post

        def find_repo(self, name):
            return {"name": name}

        def policy(self, entry):
            return {"autoReviewPost": self.post}
    run = {"ctx": {"repo": "demo", "number": 7}, "schedule": "bot", "id": 1}
    assert gs.step_argv(run, {"do": "review-bot"}, G(False)) == ["review", "demo", "7"]
    assert gs.step_argv(run, {"do": "review-bot"}, G(True)) == ["review", "demo", "7", "--post"]
    assert gs.verdict_line("x\n\x1b[1m**grove review: changes requested** \u00b7 `abc`\x1b[0m\ny") == "grove review: changes requested \u00b7 `abc`"
    assert gs.verdict_line("x\n**grove review: approved** \u00b7 `abc`\ny") == "grove review: approved \u00b7 `abc`"
    assert gs.verdict_line("nothing") == ""


def test_pr_head_and_review_bot_are_validated(sb, gh_repo):
    assert "needs a repo" in sb.grove("schedule", "add", "x", "--on", "pr-head", "--action", "review-bot", ok=False).text
    assert "needs a repo" in sb.grove("schedule", "add", "y", "--step", "review-bot", ok=False).text


def test_autoreviewpost_is_a_policy_key(sb, gh_repo):
    sb.grove("policy", "demo", "--set", "autoReviewPost=true")
    assert "AUTOREVIEWPOST" in sb.grove("policy").out
    assert "one of true, false" in sb.grove("policy", "demo", "--set", "autoReviewPost=yes", ok=False).text


def test_the_seen_heads_are_trimmed_by_age_and_a_current_head_is_never_dropped(sb, gh_repo):
    """GH-93 review: past the limit the oldest heads go, not the ones that sort first; an open PR's head stays seen."""
    watcher(sb)
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40)])
    sb.grove("schedule", "tick")
    path = sb.home / ".grove" / "schedule" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["seen"]["bot"] = [f"{n}@{'0' * 40}" for n in range(900, 1500)] + [f"1@{'a' * 40}"]  # 1@... sorts before all the others
    path.write_text(json.dumps(state), encoding="utf-8")
    for _ in range(3):
        assert sb.grove("schedule", "tick").text.strip().endswith("Nothing due.")  # PR 1's head is not new, on any look
    seen = json.loads(path.read_text(encoding="utf-8"))["seen"]["bot"]
    assert f"1@{'a' * 40}" in seen and len(seen) == gs.SEEN_KEEP
    assert f"900@{'0' * 40}" not in seen and f"1499@{'0' * 40}" in seen  # the oldest went


def test_a_run_that_waited_reviews_only_the_head_it_was_queued_for_once_its_ci_is_done(sb, repo):
    """GH-93 review: a push while a run waited is not reviewed under the old run, nor before its CI is finished."""
    from test_review_bot import AGENT  # the fake agent
    sb.env["GROVE_SCHEDULE_NO_RUNNER"] = "1"
    sb.repos[0]["url"] = "https://github.com/acme/demo.git"
    sb.repos[0]["autoReview"] = True
    sb.save_repos()
    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)
    old = sb.commit(author, {"f.py": "x = 1\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/12/head", cwd=author)
    new = sb.commit(author, {"f.py": "x = 2\n"})
    sb.git("push", "-q", "origin", "+HEAD:refs/pull/12/head", cwd=author)
    agent = sb.root / "agent.py"
    agent.write_text(AGENT, encoding="utf-8")
    sb.env["GROVE_REVIEW_AGENT"] = f"{sys.executable} {agent} {sb.root / 'brief.txt'}"
    done, running = [{"__typename": "CheckRun", "conclusion": "SUCCESS"}], [{"__typename": "CheckRun", "conclusion": ""}]

    def view(head, checks):
        sb.set_pr(12, title="t", headRefOid=head, body="b", baseRefName="main", author={"login": "sam"}, isCrossRepository=False, labels=[],
                  files=[{"path": "f.py"}], additions=1, deletions=1, statusCheckRollup=checks, state="OPEN")
    sb.grove("schedule", "add", "bot", "--on", "pr-head", "--repo", "demo", "--action", "review-bot")
    answer(sb, "pr-list.json", [])
    sb.grove("schedule", "tick")
    # the watcher saw `old` with CI done; by the time the run starts, the author pushed `new`, whose CI is running
    answer(sb, "pr-list.json", [head_pr(12, old)])
    view(new, running)
    sb.grove("schedule", "tick")
    run = runs(sb)[0]
    assert run["steps"][0]["status"] == "skipped" and "newer head" in run["steps"][0]["result"] and run["status"] == "done"
    assert not (sb.root / "brief.txt").exists()  # nothing reviewed the unfinished head
    # the same head, its CI still running (a rerun): the run waits, then reviews it when the CI is done
    answer(sb, "pr-list.json", [head_pr(12, new)])
    sb.grove("schedule", "tick")
    run = runs(sb)[-1]
    assert run["steps"][0]["status"] == "waiting" and not (sb.root / "brief.txt").exists()
    view(new, done)
    sb.grove("schedule", "tick")
    assert runs(sb)[-1]["status"] == "done" and f"head {new}" in (sb.root / "brief.txt").read_text(encoding="utf-8")


def test_pr_head_and_bot_head_use_the_fork_repo_from_pr_home(sb, repo):
    """When gh-resolved or the tracker picks a fork, pr-head and bot_head query that fork, not the repo URL."""
    base = sb.dev / "demo" / "main"
    sb.repos[0]["url"] = "https://github.com/upstream/demo.git"
    sb.repos[0]["autoReview"] = True
    sb.save_repos()
    sb.git("remote", "add", "fork", "https://github.com/fork/demo.git", cwd=base)
    sb.git("config", "remote.fork.gh-resolved", "base", cwd=base)

    sha = "a" * 40
    sb.grove("schedule", "add", "bot", "--on", "pr-head", "--repo", "demo", "--action", "review-bot")
    answer(sb, "pr-list.json", [])
    sb.grove("schedule", "tick")

    answer(sb, "pr-list.json", [{**head_pr(42, sha), "url": "https://github.com/fork/demo/pull/42"}])
    sb.set_pr(42, title="Fork PR", headRefOid=sha, state="OPEN",
              statusCheckRollup=[{"__typename": "CheckRun", "conclusion": ""}])
    sb.grove("schedule", "tick")

    calls = sb.gh_calls()
    list_calls = [c for c in calls if "pr list" in c]
    view_calls = [c for c in calls if "pr view 42" in c]
    assert list_calls and all("-R fork/demo" in c and "upstream/demo" not in c for c in list_calls)
    assert view_calls and all("-R fork/demo" in c and "upstream/demo" not in c for c in view_calls)

    # Also verify tracker=github:fork/demo without gh-resolved selects fork/demo.
    sb.git("config", "--unset", "remote.fork.gh-resolved", cwd=base)
    sb.repos[0]["tracker"] = {"type": "github", "repo": "fork/demo"}
    sb.save_repos()
    sb.set_pr(42, title="Fork PR", headRefOid=sha, state="OPEN",
              statusCheckRollup=[{"__typename": "CheckRun", "conclusion": "SUCCESS"}])
    answer(sb, "pr-list.json", [{**head_pr(43, "b" * 40), "url": "https://github.com/fork/demo/pull/43"}])
    before = len(sb.gh_calls())
    sb.grove("schedule", "tick")
    after_calls = sb.gh_calls()[before:]
    assert any("pr list" in c and "-R fork/demo" in c for c in after_calls)
    assert any("pr view 42" in c and "-R fork/demo" in c for c in after_calls)
    assert all("upstream/demo" not in c for c in after_calls)


def test_pr_head_waits_for_a_job_no_runner_picked_up_and_queues_the_head_once_it_ran(sb, gh_repo):
    """GH-187: a job cancelled with no step run is not a finished CI: the head is not queued (and so not marked seen) until it ran."""
    watcher(sb)
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40)])
    sb.grove("schedule", "tick")  # the first look only records
    stuck = head_pr(2, "b" * 40, checks=("SUCCESS", "CANCELLED"))
    stuck["statusCheckRollup"][1]["detailsUrl"] = "https://github.com/acme/demo/actions/runs/5/job/777"
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40), stuck])
    (sb.bin / "jobs.json").write_text(json.dumps({"777": {"steps": []}}), encoding="utf-8")
    assert "PR #2" not in sb.grove("schedule", "tick").out and not runs(sb)
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40), head_pr(2, "b" * 40)])  # rerun: the job ran and passed
    assert "new head bbbbbbbb on PR #2" in sb.grove("schedule", "tick").out


def test_pr_head_queues_one_more_review_when_a_head_seen_failing_has_passed(sb, gh_repo):
    """GH-187: a head seen with failing checks gets one more review (`--again`), once, when every check has passed; never while one is pending, failed or not run, and not for a head seen green."""
    watcher(sb)
    answer(sb, "pr-list.json", [head_pr(9, "9" * 40)])
    sb.grove("schedule", "tick")  # the first look only records
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40, checks=("FAILURE",)), head_pr(2, "b" * 40)])
    assert "new head aaaaaaaa on PR #1" in sb.grove("schedule", "tick").out
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40, checks=("SUCCESS", "")), head_pr(2, "b" * 40, checks=("SUCCESS", "SUCCESS"))])
    assert sb.grove("schedule", "tick").out.count("PR #") == 0  # one check still pending
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40, checks=("SUCCESS", "FAILURE")), head_pr(2, "b" * 40, checks=("SUCCESS",))])
    assert sb.grove("schedule", "tick").out.count("PR #") == 0  # one failed
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40, checks=("SUCCESS", "SUCCESS")), head_pr(2, "b" * 40, checks=("SUCCESS",))])
    out = sb.grove("schedule", "tick").out
    assert "checks passed on aaaaaaaa, PR #1" in out and "PR #2" not in out  # PR #2 was never red
    assert runs(sb)[-1]["ctx"]["again"] is True
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40, checks=("FAILURE",))])
    sb.grove("schedule", "tick")
    answer(sb, "pr-list.json", [head_pr(1, "a" * 40, checks=("SUCCESS",))])
    assert "PR #1" not in sb.grove("schedule", "tick").out  # once per head
