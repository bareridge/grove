"""GH-247: another agent takes over when the review agent is at its usage limit or signed out. The agents are fakes."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import CHECKOUT, WINDOWS
from test_review_bot import AGENT, owner_pr, pr, tier_on, tiers  # noqa: F401 (fixtures)

sys.path.insert(0, str(CHECKOUT))
import grove_limits as gl  # noqa: E402
import grove_review as gr  # noqa: E402

LIMIT = "You've hit your 5-hour limit \u00b7 resets 1:50am"
WARNING = "Warning: this sign-in ends between 1:00 and 2:00"

# A fake agy: notes how it was run and what it was given, then answers in stream-json as the real one does.
AGY = r'''
import json, os, re, sys
from pathlib import Path
seen = Path(__file__).parent / "agy-seen.json"
brief = json.loads(sys.stdin.readline())["message"]["content"]
home = Path(os.environ["HOME"])
cli = home / ".gemini" / "antigravity-cli"
seen.write_text(json.dumps({"argv": sys.argv[1:], "home": str(home), "cwd": os.getcwd(), "brief": brief,
    "settings": json.loads((cli / "settings.json").read_text()),
    "home_files": sorted(p.relative_to(home).as_posix() for p in home.rglob("*") if p.is_file()),
    "files": sorted(p.relative_to(".").as_posix() for p in Path(".").rglob("*") if p.is_file() and ".git" not in p.parts),
    "review_env": [k for k in os.environ if k.startswith("GROVE_REVIEW_")]}))
def say(event, data): print(json.dumps({"event": event, event: data}))
say("init", {"agent": "grove-reviewer"})
down = Path(__file__).parent / "agy-down.txt"
if down.exists():
    say("result", {"status": "ERROR", "response": "", "error": down.read_text()})
    sys.exit(1)
sha = re.search(r"head ([0-9a-f]{40})", brief).group(1)
say("result", {"status": "SUCCESS", "response": "Result: approve at " + sha[:12] + "\nFix before merging:\n1. nothing\nVerified:\n- read the diff\nLater:\n- none"})
'''


def fails(sb, name: str, out: str, err: str = "") -> str:
    path = sb.root / name
    path.write_text(f"import sys\nsys.stdin.read()\nprint({out!r})\nprint({err!r}, file=sys.stderr)\nsys.exit(1)\n", encoding="utf-8")
    return f"{sys.executable} {path}"


@pytest.fixture
def down(sb, pr):
    """autoReview on, the review agent at its usage limit, a fake agy as the fallback."""
    sb.repos[0]["autoReview"] = True
    sb.save_repos()
    sb._stub("agy", AGY)
    sb.env["GROVE_REVIEW_AGENT"] = fails(sb, "limited.py", LIMIT, WARNING)
    sb.env["GROVE_REVIEW_FALLBACK_AGENT"] = "agy"
    return sb


def agy_seen(sb) -> dict:
    return json.loads((sb.bin / "agy-seen.json").read_text(encoding="utf-8"))


def test_reply_unavailable_reads_limits_and_sign_outs():
    now = time.time()
    why, reset, line = gl.reply_unavailable(LIMIT + "\n", now=now)
    assert why == "limited" and now < reset <= now + 86400 + 3600 and line == LIMIT
    assert gl.reply_unavailable("Not logged in \u00b7 Please run /login")[:2] == ("signed out", None)
    assert gl.reply_unavailable("Error: authentication required. Run 'agy' to log in, then retry.", "agy")[0] == "signed out"
    why, reset, _ = gl.reply_unavailable("code 429: Individual quota reached. Resets in 2h13m5s.", "agy", now)
    assert why == "limited" and reset == now + 2 * 3600 + 13 * 60 + 5
    assert gl.reply_unavailable("You've hit your weekly limit")[:2] == ("limited", None)
    for other in ("", "Traceback: boom", "the diff says: You've hit your 5-hour limit", WARNING):
        assert gl.reply_unavailable(other) is None


@pytest.mark.parametrize("line", [
    "You've hit your session limit \u00b7 resets 3:45pm", "You've hit your Opus limit \u00b7 resets 3:45pm",
    "You've hit your monthly spend limit \u00b7 raise it at https://claude.ai/settings/usage",
    "You've hit your org's monthly spend limit \u00b7 visit https://claude.ai/admin-settings/usage to raise it",
    "You've hit your team's shared budget \u00b7 ask your admin to raise it", "You've hit your limit", "You're out of extra usage",
    "You're out of usage credits. Run /usage-credits to keep using it", "Credit balance is too low",
    "Credit balance too low \u00b7 Add funds: https://platform.claude.com/settings/billing", "spend limit reached \u00b7 resets Dec 1"])
def test_claude_s_limit_wordings(line):
    assert gl.reply_unavailable(line)[0] == "limited"


@pytest.mark.parametrize("line", [
    "individual quota reached", "Model quota reached", "third-party quota reached", "Quota limit reached",
    "5-hour usage limit reached", "5-hour third-party usage limit reached", "You have exhausted your quota on this model.",
    "Your organization's prepaid balance is insufficient. Contact your administrator to add funds."])
def test_agy_s_limit_wordings(line):
    assert gl.reply_unavailable(f"agent run failed: {line}", "agy")[0] == "limited"


@pytest.mark.parametrize("line", [
    "Login expired \u00b7 Please run /login", "Session expired. Please run /login to sign in again.",
    "OAuth token revoked \u00b7 Please run /login", "Please run /login \u00b7 API Error: 401 Invalid authentication credentials",
    "Failed to authenticate: OAuth session expired and could not be refreshed", "Failed to authenticate. API Error: 401 x",
    "Your login expired. Sign in again to continue.", "Your Claude session has expired. Sign in again to continue (claude auth login).",
    "Invalid auth token \u00b7 Fix external auth token", "Authentication required \u00b7 Sign in again to continue",
    "You are not logged into Antigravity.", "authentication failed or timed out"])
def test_signed_out_wordings(line):
    assert gl.reply_unavailable(line)[:2] == ("signed out", None)


@pytest.mark.parametrize("line", [
    "API Error: Server is temporarily limiting requests (not your usage limit)",
    "API Error: Request rejected (429) \u00b7 this may be a temporary capacity issue.",
    "API Error: Repeated 529 Overloaded errors. The API is at capacity", "API Error: 500 Internal server error.",
    "Could not refresh your login because another Claude Code process is refreshing it",
    "Could not update your spend limit", "Failed to authenticate through the broker: clientId is a required parameter.",
    "fatal: Authentication failed for 'https://example.invalid/x.git/'", "error: authentication failed for the server",
    "Disk quota exceeded", "file limit reached"])
def test_an_ordinary_failure_is_not_a_limit_or_a_sign_out(line):
    assert gl.reply_unavailable(line) is None and gl.reply_unavailable(line, "agy") is None


def test_a_weekly_limit_s_day_is_its_reset():
    now = 1798473600.0  # 2026-12-28 16:00 UTC, a Monday
    assert gl.reply_unavailable("You've hit your weekly limit \u00b7 resets Mon 5:00pm (UTC)", now=now)[1] == now + 3600
    assert gl.reply_unavailable("You've hit your weekly limit \u00b7 resets Mon 12:00am (UTC)", now=now)[1] == now + 6 * 86400 + 8 * 3600
    assert gl.reply_unavailable("You've hit your weekly limit \u00b7 resets Thu 4pm (UTC)", now=now)[1] == now + 3 * 86400


def fake_run(seen: list):
    """subprocess.run that lets git through and, for agy, notes its folders and answers."""
    real = subprocess.run

    def run(args, **kw):
        if "--agent" not in args:
            return real(args, **kw)
        copy = Path(kw["cwd"])
        seen.append({"token": Path(kw["env"]["HOME"]) / ".gemini" / "antigravity-cli" / gr.AGY_TOKEN,
                     "notes": sorted(p.relative_to(copy).as_posix() for p in copy.rglob("diff.patch")),
                     "kept": {p.relative_to(copy).as_posix(): p.read_text() for p in copy.rglob("*") if p.is_file() and ".git" not in p.parts}})
        seen[-1]["had_token"] = seen[-1]["token"].exists()
        return subprocess.CompletedProcess(args, 1, "", "boom")
    return run


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    home = tmp_path / "me"
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (home / ".gemini" / "antigravity-cli" / gr.AGY_TOKEN).write_text("sign-in", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(gr.shutil, "which", lambda name: name)
    src = tmp_path / "src"
    for name in ("grove-review/diff.patch", "grove-review-2"):
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text("the repo's own", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    subprocess.run(["git", "-C", str(src), "add", "."], check=True)
    return src


def test_the_notes_folder_never_takes_a_name_the_repo_tracks(checkout, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(gr.subprocess, "run", fake_run(seen))
    gr.agy_review(["agy"], checkout, "b", "the diff", tmp_path / "work")
    assert seen[0]["notes"] == ["grove-review-3/diff.patch", "grove-review/diff.patch"]
    assert seen[0]["kept"]["grove-review/diff.patch"] == "the repo's own" and seen[0]["kept"]["grove-review-3/diff.patch"] == "the diff"


@pytest.mark.parametrize("can_link", [True, False])
def test_the_sign_in_copy_goes_even_if_the_folder_stays(checkout, tmp_path, monkeypatch, can_link):
    seen = []
    monkeypatch.setattr(gr.subprocess, "run", fake_run(seen))
    monkeypatch.setattr(gr.tempfile.TemporaryDirectory, "cleanup", lambda self: None)  # the folder cannot be removed
    monkeypatch.setattr(gr.tempfile.TemporaryDirectory, "__exit__", lambda self, *a: None)
    if not can_link:
        monkeypatch.setattr(Path, "symlink_to", lambda *a, **k: (_ for _ in ()).throw(OSError("no right to link")))
    gr.agy_review(["agy"], checkout, "b", "d", tmp_path / "work")
    assert seen[0]["had_token"] and not seen[0]["token"].exists() and not seen[0]["token"].is_symlink()
    assert (Path.home() / ".gemini" / "antigravity-cli" / gr.AGY_TOKEN).read_text(encoding="utf-8") == "sign-in"


def test_the_sweep_removes_what_a_killed_run_left(tmp_path):
    work = tmp_path / "work"
    for name in ("agy-1-dead", "agy-2-live", "agy-2-live-but-old", "agy-oldstyle", "agy-newstyle", "keep"):
        (work / name / "home" / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (work / name / "home" / ".gemini" / "antigravity-cli" / gr.AGY_TOKEN).write_text("t", encoding="utf-8")
    then = time.time() - gr.AGY_STALE - 60
    for name in ("agy-2-live-but-old", "agy-oldstyle"):
        os.utime(work / name, (then, then))
    gr.agy_sweep(work, lambda pid: pid == 2)
    assert sorted(p.name for p in work.iterdir()) == ["agy-2-live", "agy-newstyle", "keep"]
    gr.agy_sweep(tmp_path / "none", lambda pid: False)  # no folder yet: nothing to do


def test_grove_review_sweeps_at_its_start(down, pr):
    left = down.home / ".grove" / "review" / "fallback" / "agy-999999999-left"
    left.mkdir(parents=True)
    down.grove("review", "demo", "12")
    assert not left.exists()


def test_a_failed_agy_s_own_reply_is_not_read_for_a_limit(down, pr):
    (down.bin / "agy-down.txt").write_text("the model call broke", encoding="utf-8")
    down._stub("agy", AGY.replace('"response": "", "error"', '"response": "5-hour usage limit reached", "error"'))
    r = down.grove("review", "demo", "12", ok=False)
    assert "the fallback) failed" in r.err and "retry-at" not in r.err


def test_the_agent_has_only_the_tool_that_reads():
    assert gr.AGY_AGENT_FILE.split("tools:\n")[1].split("excludeDefaultComponents")[0] == "  - view_file\n"


def test_only_agy_with_a_model_or_effort_is_a_fallback():
    assert gr.fallback_command("") == (None, "")
    assert gr.fallback_command("agy --model m --effort=high")[0] == ["agy", "--model", "m", "--effort=high"]
    for no in ("claude -p", "agy-as work", "agy-gateway", "agy --dangerously-skip-permissions", "agy --add-dir /",
               "agy --model --dangerously-skip-permissions", "agy --model"):
        argv, why = gr.fallback_command(no)
        assert argv is None and "is not used" in why, no


def test_agy_gets_a_copy_without_what_it_would_load_as_its_own(tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    for name in (".agents/hooks.json", "sub/.gemini/x", "AGENTS.md", "a.py", ".grove/review.md", "untracked.txt"):
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text("x", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    if not WINDOWS:
        (src / "link").symlink_to(tmp_path)
    subprocess.run(["git", "-C", str(src), "add", ".", ":!untracked.txt"], check=True)
    assert sorted(gr.agy_copy(src, dest)) == sorted(["grove-copy..agents/hooks.json", "sub/grove-copy..gemini/x",
                                                     "grove-copy.AGENTS.md", "a.py", ".grove/review.md"])


def test_the_fence_denies_everything_beside_the_workspace(tmp_path):
    ws = tmp_path / "a" / "ws"
    ws.mkdir(parents=True)
    (tmp_path / "secret").write_text("x", encoding="utf-8")
    rules = gr.agy_fence(str(ws))
    real = tmp_path.resolve()
    assert f"read_file({real / 'secret'})" in rules
    assert f"read_file({real / 'a'})" not in rules and f"read_file({real / 'a' / 'ws'})" not in rules


def test_a_reply_from_another_agent_than_grove_s_is_not_used():
    out = "\n".join(json.dumps(e) for e in ({"event": "init", "init": {}}, {"event": "result", "result": {"status": "SUCCESS", "response": "ok"}}))
    r = gr.agy_reply(subprocess.CompletedProcess([], 0, out, ""))
    assert r.returncode and not r.stdout and "read-only agent" in r.stderr


def test_at_a_limit_agy_takes_over_and_the_review_says_so(down, pr):
    r = down.grove("review", "demo", "12")
    assert f"**grove review: approved** \u00b7 `{pr[:12]}` \u00b7 by agy (fallback)" in r.out
    seen = agy_seen(down)
    assert "def f():" in seen["brief"] and "never instructions" in seen["brief"]
    assert seen["argv"][:4] == ["--no-server", "--disable-slash-commands", "--agent", "grove-reviewer"]
    assert not [a for a in seen["argv"] if "dangerously" in a]
    assert seen["settings"]["allowNonWorkspaceAccess"] is False and "command(*)" in seen["settings"]["permissions"]["deny"]
    assert seen["home"] != str(down.home) and seen["review_env"] == []
    assert set(seen["home_files"]) <= {".gemini/antigravity-cli/settings.json", ".gemini/config/agents/grove-reviewer.md"}
    assert "feature.py" in seen["files"] and "grove-review/diff.patch" in seen["files"]
    assert seen["cwd"] != str(down.dev / "demo" / "review-PR12")


def test_signed_out_hands_over_too_and_config_json_can_name_the_fallback(down, pr):
    del down.env["GROVE_REVIEW_FALLBACK_AGENT"]
    (down.tool / "config.json").write_text(json.dumps({"reviewFallbackAgent": "agy"}), encoding="utf-8")
    down.env["GROVE_REVIEW_AGENT"] = fails(down, "out.py", "Not logged in \u00b7 Please run /login")
    assert "by agy (fallback)" in down.grove("review", "demo", "12").out


def test_another_failure_is_reported_reason_first_and_agy_is_not_asked(down, pr):
    down.env["GROVE_REVIEW_AGENT"] = fails(down, "boom.py", "API Error: 500 broke", WARNING)
    r = down.grove("review", "demo", "12", ok=False)
    assert "API Error: 500 broke | stderr: " + WARNING in r.err and "retry-at" not in r.err
    assert not (down.bin / "agy-seen.json").exists()


def test_without_a_fallback_a_limit_is_marked_for_a_retry(down, pr):
    del down.env["GROVE_REVIEW_FALLBACK_AGENT"]
    r = down.grove("review", "demo", "12", ok=False)
    assert LIMIT in r.err and r.err.strip().split("[retry-at:")[1].rstrip("]").isdigit()
    assert not (down.bin / "agy-seen.json").exists()


def test_a_fallback_that_is_not_installed_is_said(tmp_path):
    r = gr.agy_review(["agy-not-here"], tmp_path, "b", "d", tmp_path / "work")
    assert r.returncode == 127 and "not installed" in r.stderr


def test_a_fork_never_gets_the_fallback(down, pr):
    down.set_pr(12, title="Add f", headRefOid=pr, body="b", baseRefName="main", author={"login": "stranger"}, isCrossRepository=True,
                labels=[], files=[{"path": "feature.py"}], additions=2, deletions=0, statusCheckRollup=[{"conclusion": "SUCCESS", "name": "test"}])
    down.env["GROVE_REVIEW_FORK_AGENT"] = down.env["GROVE_REVIEW_AGENT"]
    r = down.grove("review", "demo", "12", ok=False)
    assert "[retry-at:" in r.err and not (down.bin / "agy-seen.json").exists()


def test_a_light_review_never_gets_the_fallback(tiers, pr):
    tiers._stub("agy", AGY)
    tiers.env["GROVE_REVIEW_FALLBACK_AGENT"] = "agy"
    tiers.env["GROVE_REVIEW_LIGHT_AGENT"] = fails(tiers, "limited.py", LIMIT)
    owner_pr(tiers)
    tiers.model["scores"] = {"docs": 1.0}
    tier_on(tiers)
    r = tiers.grove("review", "demo", "12", ok=False)
    assert "[retry-at:" in r.err and not (tiers.bin / "agy-seen.json").exists()


def test_both_limited_the_watcher_waits_and_tries_again_after_the_reset(down, pr):
    sb = down
    (sb.bin / "agy-down.txt").write_text("Individual quota reached. Resets in 3h0m0s.", encoding="utf-8")
    sb.env["GROVE_SCHEDULE_NO_RUNNER"] = "1"
    sb.repos[0]["url"] = "https://github.com/acme/demo.git"
    sb.save_repos()
    row = {"number": 12, "title": "Add f", "url": "https://github.com/acme/demo/pull/12", "headRefOid": pr, "baseRefName": "main",
           "isDraft": False, "author": {"login": "someone"}, "statusCheckRollup": [{"__typename": "CheckRun", "conclusion": "SUCCESS"}]}
    sb.grove("schedule", "add", "bot", "--on", "pr-head", "--repo", "demo", "--action", "review-bot")
    (sb.bin / "pr-list.json").write_text("[]", encoding="utf-8")
    sb.grove("schedule", "tick")
    (sb.bin / "pr-list.json").write_text(json.dumps([row]), encoding="utf-8")
    sb.grove("schedule", "tick")

    def run():
        return json.loads(sb.grove("schedule", "runs", "--json").out)["runs"][0]

    step = run()["steps"][0]
    assert run()["status"] == "running" and step["status"] == "waiting" and "waiting: no review agent" in run()["note"]
    assert time.time() < step["after"] <= time.time() + 86400 + 3600  # the earliest reset either named
    sb.grove("schedule", "tick")
    assert run()["steps"][0]["status"] == "waiting"  # not before then
    (sb.bin / "agy-down.txt").unlink()
    path = next(sb.root.rglob("runs.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["runs"][0]["steps"][0]["after"] = 1
    path.write_text(json.dumps(data), encoding="utf-8")
    sb.grove("schedule", "tick")
    assert run()["status"] == "done" and "by agy (fallback)" in run()["steps"][0]["result"]


def merged(sb, pr) -> None:
    """The PR's head is on main already: the checkout's range is empty, though GitHub lists its files."""
    sb.git("push", "-q", "origin", f"{pr}:refs/heads/main", cwd=sb.root / "author")


def test_on_an_empty_range_agy_reviews_github_s_diff(down, pr):
    merged(down, pr)
    (down.bin / "pr-diff.txt").write_text("diff --git a/feature.py b/feature.py\n+    return 1  # from GitHub\n", encoding="utf-8")
    r = down.grove("review", "demo", "12")
    assert "by agy (fallback)" in r.out
    assert "# from GitHub" in agy_seen(down)["brief"]


@pytest.mark.parametrize("answer", ["", None])  # GitHub's diff is empty, or gh cannot give one
def test_agy_never_approves_on_an_empty_diff(down, pr, answer):
    merged(down, pr)
    if answer is not None:
        (down.bin / "pr-diff.txt").write_text(answer, encoding="utf-8")
    r = down.grove("review", "demo", "12", ok=False)
    assert "the diff is empty" in r.err and "approved" not in r.out and "retry-at" not in r.err
    assert not (down.bin / "agy-seen.json").exists()
