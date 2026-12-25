"""grove tui, driven headless by Textual's pilot: what it shows, its keys, and
that it only reads. The board's world is data (fake_board: no repos, no git;
herdr, gh and Jira faked as in test_board), except only_reads, which runs
the real readers over the sandbox's repos and proves they feed the same."""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys

import pytest

from conftest import CHECKOUT, PACK, wait_for
from fake_board import fake_board_world
from test_board import asked_pr, board_world, fakes, grove_mod  # noqa: F401 (fixtures)

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402


def drive(g, steps, size=(140, 50)):
    """Run the app until it has read everything once, then each step(app, pilot)."""
    async def go():
        app = grove_tui.GroveTui(g)
        async with app.run_test(size=size) as pilot:
            await wait_for(pilot, lambda: "remote" in app.board.when, "the first read")
            await wait_for(pilot, lambda: app.query_one(grove_tui.DataTable).row_count > 0, "the board's rows")
            await pilot.pause(0.1)
            for step in steps:
                await step(app, pilot)
    asyncio.run(go())


def table_rows(app) -> list[list[str]]:
    table = app.query_one(grove_tui.DataTable)
    return [[str(c) for c in table.get_row_at(i)] for i in range(table.row_count)]


def folders(app) -> list[str]:
    return [cells[0].strip() for cells in table_rows(app)]


def refs_and_indexes(sb) -> dict:
    """Every ref of every repo and the mtime of each worktree's index: what a write would change."""
    out = {}
    for base in sorted(sb.dev.glob("*/main")):
        out[str(base)] = sb.git("for-each-ref", "--format=%(refname) %(objectname)", cwd=base)
        for line in sb.git("worktree", "list", "--porcelain", cwd=base).splitlines():
            if line.startswith("worktree "):
                wt = line[9:]
                git_dir = sb.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=wt)
                out[wt] = (sb.git("rev-parse", "HEAD", cwd=wt), (__import__("pathlib").Path(git_dir) / "index").stat().st_mtime_ns)
    return out


def test_tui_shows_what_runs_and_v_asks_before_stopping_it(sb, grove_mod, fakes, monkeypatch):
    import time
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    feature = sb.dev / "demo" / "PROJ-9-Feature"
    rec = {"repo": "demo", "checkout": str(feature), "task": "serve", "ports": [5051], "started": time.time() - 90,
           "child": 4242, "pid": 4241, "pane": "w1:p2", "own_pane": True}
    monkeypatch.setattr(grove_mod, "running_tasks", lambda checkout=None: [rec])
    # No probe of this machine's own :5051: it is a web server (test_running probes real ones).
    monkeypatch.setattr(grove_mod, "web_urls", lambda r: {5051: "http://localhost:5051/"} if 5051 in r.get("ports", []) else {})
    opened = []
    monkeypatch.setattr(grove_tui, "open_url", lambda url: opened.append(url) or True)
    seen = {}

    async def look(app, pilot):
        seen["rows"] = {cells[0].strip(): cells for cells in table_rows(app)}
        ids = [k.value for k in app.query_one(grove_tui.DataTable).rows]
        app.query_one(grove_tui.DataTable).move_cursor(row=ids.index(f"demo\0{feature}"), animate=False)
        await wait_for(pilot, lambda: "http://localhost:5051/" in str(app.query_one("#detail").render()), "the detail pane")
        seen["detail"] = str(app.query_one("#detail").render())
        await pilot.press("w")
        await wait_for(pilot, lambda: opened, "w to open the URL")
        # A click on the URL in the pane opens it too (Textual has the mouse, not the terminal).
        detail = app.query_one("#detail")
        lines = str(detail.render()).split("\n")
        y = next(i for i, line in enumerate(lines) if "http://localhost:5051/" in line)
        x = lines[y].index("http://localhost:5051/") + 3
        inner, outer = detail.content_region, detail.region  # inside its border and padding
        await pilot.click("#detail", offset=(inner.x - outer.x + x, inner.y - outer.y + y))
        await wait_for(pilot, lambda: len(opened) > 1, "the click to open the URL")
        await pilot.press("v")
        await pilot.pause(0.2)
        seen["screen"] = type(app.screen).__name__
        seen["dialog"] = " ".join(str(w.render()) for w in app.screen.query(grove_tui.Static))
        await pilot.press("n")  # no: nothing is stopped
        await pilot.pause(0.1)

    drive(grove_mod, [look])
    assert seen["rows"]["PROJ-9-Feature"][5] == "serve localhost:5051"
    assert seen["rows"]["quick-Plain"][5] == "-"
    detail = seen["detail"]
    assert "Running" in detail and "pid 4242" in detail and "w opens it" in detail and "v stops it" in detail
    assert "  http://localhost:5051/  " in detail  # the whole URL as plain text, for a terminal that finds URLs itself
    assert opened == ["http://localhost:5051/", "http://localhost:5051/"]  # w, then the click
    assert seen["screen"] == "Confirm" and "Ctrl+C in its herdr pane" in seen["dialog"]
    assert not any("stop" in c for c in sb.calls("gh"))


def test_tui_shows_every_worktree_and_only_reads(sb, repo, grove_mod, fakes):
    board_world(sb, repo, fakes)
    fakes.pr_lists["demo"] = [
        {"number": 11, "title": "Plain change", "state": "OPEN", "isDraft": False, "reviewDecision": "CHANGES_REQUESTED",
         "headRefName": "quick-Plain", "baseRefName": "main", "url": "https://example.invalid/pull/11",
         "statusCheckRollup": [{"__typename": "CheckRun", "conclusion": "FAILURE"}, {"__typename": "CheckRun", "conclusion": "SUCCESS"}]},
        {"number": 10, "title": "Feature", "state": "MERGED", "isDraft": False, "reviewDecision": "",
         "headRefName": "PROJ-9-Feature", "baseRefName": "quick-Integration", "url": "https://example.invalid/pull/10"},
    ]
    before = refs_and_indexes(sb)
    seen = {}

    async def look(app, pilot):
        seen["rows"] = table_rows(app)
        seen["info"] = str(app.query_one("#info").render())

    drive(grove_mod, [look])
    rows = {cells[0].strip(): cells for cells in seen["rows"]}
    assert "▾ demo (4)" in rows and "▾ tool (1)" in rows
    # FOLDER STATE AGENT MODEL HERDR RUNNING TICKET PR BASE
    feature = rows["PROJ-9-Feature"]  # merged, but its claude is working: active, not done
    assert feature[1] == "active" and feature[2] == "● working" and feature[3] == "-" and feature[4] == "w1"
    assert feature[5] == "-"  # nothing grove task / serve started runs in it
    assert feature[6] == "In Progress" and feature[7] == "#10 merged" and feature[8] == "↳ quick-Integration"
    plain = rows["quick-Plain"]
    assert plain[1] == "active" and plain[2] == "▲ blocked" and plain[4] == "scratch/2" and plain[6] == "quick"
    assert plain[7] == "#11 open ✗ 1/2 changes"
    assert rows["review-PR7"][1] == "in review" and rows["review-PR7"][6] == "review" and rows["review-PR7"][7] == "#7 open, approved"
    assert rows["GH-3-Thing"][1] == "active" and rows["GH-3-Thing"][6] == "open"
    assert "5 worktrees" in seen["info"] and "1 working" in seen["info"] and "1 need you" in seen["info"]

    # Reads only: herdr's and gh's read verbs, and no ref, HEAD or index moved.
    assert {c[1:3] for c in fakes.calls if c[0] == "herdr"} <= {("workspace", "list"), ("api", "snapshot"), ("pane", "process-info")}
    assert {c[1:3] for c in fakes.calls if c[0] == "gh"} <= {("pr", "list"), ("pr", "view"), ("issue", "view"), ("search", "prs"),
                                                          ("api", "graphql")}
    assert all(c[4].startswith("query=query ") for c in fakes.calls if c[1:3] == ("api", "graphql"))  # reads, never a mutation
    assert refs_and_indexes(sb) == before


def test_tui_filter_needs_you_group_and_detail(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def filtered(app, pilot):
        await pilot.press("slash", *"plain")
        await pilot.pause(0.1)
        seen["filter"] = folders(app)
        await pilot.press("escape")
        await pilot.pause(0.1)
        seen["cleared"] = folders(app)

    async def needs(app, pilot):
        await pilot.press("a")
        await pilot.pause(0.1)
        seen["needs"] = folders(app)
        await pilot.press("a", "g")
        await pilot.pause(0.1)
        seen["flat"] = folders(app)

    async def detail(app, pilot):
        await pilot.press("g")
        await pilot.pause(0.1)
        table = app.query_one(grove_tui.DataTable)
        table.move_cursor(row=folders(app).index("PROJ-9-Feature") - 1)
        await pilot.press("j")  # down onto it
        await pilot.pause(0.1)
        seen["detail"] = str(app.query_one("#detail").render())

    drive(grove_mod, [filtered, needs, detail])
    assert seen["filter"] == ["▾ demo (1)", "quick-Plain"]
    assert len(seen["cleared"]) == 7  # two repos, five worktrees
    assert seen["needs"] == ["▾ demo (1)", "quick-Plain"]  # its agent is blocked
    assert "demo/PROJ-9-Feature" in seen["flat"] and not any(f.startswith("▾") for f in seen["flat"])
    d = seen["detail"]
    assert d.startswith("PROJ-9-Feature  (demo)")
    assert "PROJ-9  https://jira.example.invalid/browse/PROJ-9  In Progress  “A feature whose summary" in d
    assert "behind quick-Integration" in d and "herdr   w1" in d


def test_tui_says_what_is_missing(sb, grove_mod, fakes, monkeypatch):
    """No herdr server and no Jira token: the columns say so, nothing breaks."""
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    fakes.herdr_up = False
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    seen = {}

    async def look(app, pilot):
        seen["rows"] = {cells[0].strip(): cells for cells in table_rows(app)}
        seen["info"] = str(app.query_one("#info").render())

    drive(grove_mod, [look])
    feature = seen["rows"]["PROJ-9-Feature"]
    assert feature[2] == "-" and feature[3] == "-" and feature[4] == "-" and feature[5] == "-" and feature[6] == "no token"
    assert "Jira: no token" in seen["info"] and "no agent state (no herdr server running)" in seen["info"]
    assert not any(c[0] == "jira" for c in fakes.calls)


def test_tui_counts_review_requests_lists_them_and_toasts_a_new_one(sb, grove_mod, fakes, monkeypatch):
    """The header counts the PRs asking for your review, R lists them (a repo
    here can be checked out; one not cloned here cannot), and a request that
    arrives after the first read is a toast: the TUI's and, inside herdr, a
    herdr notification. The first read announces nothing."""
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_tui, "in_herdr", lambda: True)
    monkeypatch.setattr(grove_mod, "repo_slug", lambda r: f"acme/{r}")
    fakes.asked = [asked_pr("acme/demo", 77, "Driver efficiency report", "2026-11-04T09:00:00Z", author="kim"),
                   asked_pr("acme/elsewhere", 5, "Somewhere else", "2026-11-03T09:00:00Z")]
    seen = {}

    def toasts():
        return [c for c in fakes.calls if c[:3] == ("herdr", "notification", "show")]

    async def header(app, pilot):
        seen["info"] = str(app.query_one("#info").render())
        seen["first_toasts"] = toasts()
        seen["searches"] = len([c for c in fakes.calls if c[:3] == ("gh", "search", "prs")])

    async def listed(app, pilot):
        await pilot.press("R")
        await pilot.pause(0.2)
        seen["list"] = " | ".join(str(o.prompt) for o in app.screen.query_one(grove_tui.OptionList)._options)
        await pilot.press("enter")  # the first: acme/demo #77
        await pilot.pause(0.2)
        seen["acts"] = " | ".join(str(o.prompt) for o in app.screen.query_one(grove_tui.OptionList)._options)
        await pilot.press("escape", "escape")
        await pilot.pause(0.1)

    async def new_one(app, pilot):
        fakes.asked.append(asked_pr("acme/demo", 78, "A second ask", "2026-11-04T10:00:00Z"))
        app.board.read_remote()
        app.announce_reviews()
        await pilot.pause(0.3)
        seen["toasts"] = toasts()
        seen["info_after"] = str(app.query_one("#info").render()) if app.board_screen.ready() else ""
        app.board_screen.show_info()
        seen["info_after"] = str(app.query_one("#info").render())
        # The same two again: nothing new, nothing more announced.
        app.board.read_remote()
        app.announce_reviews()
        await pilot.pause(0.2)
        seen["toasts_again"] = toasts()

    drive(grove_mod, [header, listed, new_one])
    assert "2 to review (R)" in seen["info"]
    assert seen["first_toasts"] == [] and seen["searches"] == 1
    assert seen["list"].startswith("demo #77  Driver efficiency report   kim | elsewhere #5  Somewhere else   sam · repo not cloned here")
    assert "Open it in the browser" in seen["acts"] and "grove new-review demo 77" in seen["acts"]
    assert len(seen["toasts"]) == 1
    toast = seen["toasts"][0]
    assert toast[3] == "Review requested: demo #78" and toast[5] == "demo #78  A second ask" and toast[7] == "request"
    assert "3 to review (R)" in seen["info_after"]
    assert seen["toasts_again"] == seen["toasts"]


def test_tui_auto_review_checks_out_a_new_request_and_hands_its_claude_a_second_look(sb, grove_mod, fakes, monkeypatch):
    """In a repo with autoReview, inside herdr, a request that arrives is checked
    out (grove new-review), its workspace opened without switching to it, and its
    claude handed the brief; its toast says so, instead of the plain one. A
    request in a repo without autoReview is only a toast."""
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    sb.repos[0]["autoReview"] = True  # grove policy demo --set autoReview=true
    sb.save_repos()
    monkeypatch.setattr(grove_tui, "in_herdr", lambda: True)
    monkeypatch.setattr(grove_mod, "repo_slug", lambda r: f"acme/{r}")
    fakes.asked = [asked_pr("acme/demo", 77, "Waiting before", "2026-11-04T09:00:00Z")]
    ran, delivered, seen = [], [], {}

    async def fake_grove(self, args, title):
        ran.append(args)
        return 0, ""

    monkeypatch.setattr(grove_tui.GroveTui, "grove", fake_grove)
    monkeypatch.setattr(grove_tui.GroveTui, "deliver", lambda self, repo, folder, brief, steps: delivered.append((repo, folder, brief)))

    def toasts():
        return [c for c in fakes.calls if c[:3] == ("herdr", "notification", "show")]

    async def first(app, pilot):
        seen["first"] = (list(ran), toasts())  # the first read ever records #77 and starts nothing

    async def arrives(app, pilot):
        fakes.asked += [asked_pr("acme/demo", 78, "Fix rounding", "2026-11-04T10:00:00Z", author="kim"),
                        asked_pr("acme/tool", 3, "Not auto", "2026-11-04T10:00:00Z")]
        app.board.read_remote()
        app.announce_reviews()
        app.start_auto_reviews()
        await wait_for(pilot, lambda: delivered, "the auto review's brief")

    drive(grove_mod, [first, arrives])
    assert seen["first"] == ([], [])
    assert ran[0] == ["new-review", "demo", "78"] and ["open", "demo", "review-PR78", "--no-focus"] in ran
    assert not any(a[:2] == ["new-review", "tool"] for a in ran)
    repo_, folder, brief = delivered[0]
    assert (repo_, folder) == ("demo", "review-PR78")
    assert "/review-pr" in brief and "second look" in brief and "kim asked for my review of demo PR #78" in brief
    assert "Post nothing until I say which." in brief
    titles = [t[3] for t in toasts()]
    assert "Review requested: demo #78" in titles and "autoReview" in toasts()[titles.index("Review requested: demo #78")][5]
    assert "Review requested: tool #3" in titles  # the plain toast: tool has no autoReview
    assert len(titles) == 2


def test_grove_tui_without_textual_says_how_to_get_it(sb):
    """grove tui is the only command that needs textual: without it, a reinstall hint."""
    shutil.copy2(CHECKOUT / "grove_tui.py", sb.tool / "grove_tui.py")
    shutil.copy2(PACK / "logo.py", sb.tool / "logo.py")
    code = ("import sys; sys.modules['textual'] = None; sys.path.insert(0, sys.argv[1]); import grove;"
            " sys.exit(grove.main(['tui']))")
    r = subprocess.run([sys.executable, "-c", code, str(sb.tool)], cwd=sb.root, env=sb.env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "grove tui needs textual" in r.stderr and "uv tool install --editable --reinstall" in r.stderr
    assert sb.grove("board").code == 0  # everything else still runs


def fixture_logo():
    """The fixture pack's logo module (tests/pack/logo.py)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("fixture_logo", PACK / "logo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_logo_is_the_grid():
    logo = fixture_logo()
    text = grove_tui.logo_text(logo)
    lines = str(text).split("\n")
    assert len(lines) == (len(logo.PIXELS) + 1) // 2
    assert all(ch in logo.CODES + " " for row in logo.PIXELS for ch in row)
    assert len(logo.PALETTE) <= len(logo.CODES)
    assert str(grove_tui.logo_line(logo)) == "▁▃ ACME TOOLS"


def test_the_logo_comes_from_the_pack(sb, grove_mod):
    """pack.json's "logo" names a file in the pack; without one, or with one that
    is missing or broken, the header is grove's name in plain text."""
    assert grove_tui.load_logo(grove_mod) is None  # the sandbox's pack.json names logo.py, not copied there
    assert str(grove_tui.logo_text(None)) == str(grove_tui.logo_line(None)) == "grove"
    shutil.copy2(PACK / "logo.py", sb.tool / "logo.py")
    logo = grove_tui.load_logo(grove_mod)
    assert logo is not None and str(grove_tui.logo_text(logo)) == str(grove_tui.logo_text(fixture_logo()))
    (sb.tool / "logo.py").write_text("PIXELS = [", encoding="utf-8")
    assert grove_tui.load_logo(grove_mod) is None


def test_tui_formats_web_and_other_ports():
    def row(*recs):
        return {"running": list(recs)}
    web = {"task": "serve", "ports": [5051, 5432], "urls": {5051: "http://localhost:5051/"}}
    other = {"task": "db", "ports": [5433], "urls": {}}
    tls = {"task": "wp", "ports": [8443], "urls": {8443: "https://localhost:8443/"}}
    assert grove_tui.ports_text(web) == "localhost:5051 :5432"
    assert grove_tui.ports_text(other) == ":5433"
    assert grove_tui.ports_text({"task": "x", "ports": []}) == "starting…"
    assert str(grove_tui.running_cell(row(web, other))) == "db :5433  serve localhost:5051 :5432"
    # w opens the first web URL, by task: serve's before wp's; none for a row with no web port
    assert grove_tui.row_urls(row(tls, web, other)) == ["http://localhost:5051/", "https://localhost:8443/"]
    assert grove_tui.row_urls(row(other)) == []


def test_tui_w_with_no_web_server_says_so(sb, grove_mod, fakes, monkeypatch):
    import time
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    feature = sb.dev / "demo" / "PROJ-9-Feature"
    rec = {"repo": "demo", "checkout": str(feature), "task": "db", "ports": [5433], "started": time.time(),
           "child": 4242, "pid": 4241, "pane": None}
    monkeypatch.setattr(grove_mod, "running_tasks", lambda checkout=None: [rec])
    monkeypatch.setattr(grove_mod, "web_urls", lambda r: {})
    opened = []
    monkeypatch.setattr(grove_tui, "open_url", lambda url: opened.append(url) or True)
    seen = {}

    async def look(app, pilot):
        ids = [k.value for k in app.query_one(grove_tui.DataTable).rows]
        app.query_one(grove_tui.DataTable).move_cursor(row=ids.index(f"demo\0{feature}"), animate=False)
        await pilot.pause(0.1)
        seen["detail"] = str(app.query_one("#detail").render())
        await pilot.press("w")
        await pilot.pause(0.2)
        seen["log"] = "\n".join(str(line.text) for line in app.query_one("#log").lines)

    drive(grove_mod, [look])
    assert ":5433" in seen["detail"] and "w opens it" not in seen["detail"] and "v stops it" in seen["detail"]
    assert "no web server for PROJ-9-Feature: none of its ports answers as a web server" in seen["log"]
    assert opened == []


def test_tui_pane_keeps_each_link_whole_when_a_line_is_cut(sb, grove_mod, fakes, monkeypatch):
    """A pane line too wide loses its end to "…": the summary or title, never the URL before it."""
    from textual.geometry import Region
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    fakes.pr_lists["demo"] = [
        {"number": 10, "title": "A pull request whose title is long enough to run past the edge of a narrow pane", "state": "OPEN",
         "isDraft": False, "reviewDecision": "", "headRefName": "PROJ-9-Feature", "baseRefName": "quick-Integration",
         "url": "https://example.invalid/pull/10"},
    ]
    seen = {}

    async def look(app, pilot):
        ids = [k.value for k in app.query_one(grove_tui.DataTable).rows]
        feature = sb.dev / "demo" / "PROJ-9-Feature"
        app.query_one(grove_tui.DataTable).move_cursor(row=ids.index(f"demo\0{feature}"), animate=False)
        detail = app.query_one("#detail")
        # The pane fills in when the board's lookups land: wait for the lines, with a limit.
        for _ in range(100):
            await pilot.pause(0.1)
            w, h = detail.size
            seen["lines"] = [strip.text for strip in detail.render_lines(Region(0, 0, w, h))]
            if any("Ticket" in ln for ln in seen["lines"]) and any(ln.lstrip().startswith("PR ") for ln in seen["lines"]):
                break

    drive(grove_mod, [look], size=(100, 50))
    ticket = next(line for line in seen["lines"] if "Ticket" in line)
    pr = next(line for line in seen["lines"] if line.lstrip().startswith("PR "))
    assert "https://jira.example.invalid/browse/PROJ-9 " in ticket and "at fifty" not in ticket, ticket  # the summary is cut
    assert "https://example.invalid/pull/10 " in pr and "narrow pane" not in pr, pr  # the title is cut


def test_tui_board_columns_shrink_back_after_a_wide_cell(sb, grove_mod, fakes, monkeypatch):
    """A DataTable column only grows: one briefly wide cell (a removal pending
    with a long why) must not keep FOLDER wide once the row is normal again,
    and the cursor stays on its row across the rebuild."""
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def widen_then_shrink(app, pilot):
        screen = app.board_screen
        table = app.query_one(grove_tui.DataTable)
        table.move_cursor(row=folders(app).index("quick-Plain"))
        await pilot.pause(0.1)
        width = lambda: table.columns["folder"].content_width  # noqa: E731
        seen["before"] = width()
        row = next(r for r in app.row_by_key.values() if r["folder"] == "quick-Plain")
        row["pending"], row["pending_why"] = True, "held by " + "a very long reason " * 12
        screen.show()
        await pilot.pause(0.1)  # DataTable sizes its columns when idle
        seen["wide"] = width()
        row["pending"], row["pending_why"] = False, ""
        screen.show()
        await pilot.pause(0.1)  # DataTable sizes its columns when idle
        seen["after"] = width()
        seen["cursor"] = folders(app)[table.cursor_row]

    drive(grove_mod, [widen_then_shrink])
    assert seen["wide"] > 140 > seen["before"]  # wider than the screen while pending
    assert seen["after"] == seen["before"]
    assert seen["cursor"] == "quick-Plain"


# --- the epic screen -------------------------------------------------------------------

def epic_world(sb, g, fakes, monkeypatch, all_done=False):
    """The board's world, with quick-Integration recorded as PROJ-1's integration branch and
    PROJ-1's children in Jira: PROJ-9 started (PROJ-9-Feature, cut from the branch), PROJ-10
    waiting on PROJ-11, PROJ-12 ready to start, PROJ-13 Done, its PR #13 merged into the
    branch; all_done: every child Done."""
    w = fake_board_world(sb, g, fakes, monkeypatch)
    w.epic("demo", "quick-Integration", "PROJ-1")
    fakes.jira["PROJ-1"] = ("In Progress", "PDF processes")
    fakes.pr_lists["demo"] = [{"number": 13, "title": "Fuel", "state": "MERGED", "isDraft": False, "reviewDecision": "",
                               "headRefName": "PROJ-13-Fuel", "baseRefName": "quick-Integration", "url": "https://example.invalid/pull/13"}]

    def child(key, summary, status, blocked_by=()):
        status = "Done" if all_done else status
        return {"key": key, "summary": summary, "status": status, "type": "Task", "blocked_by": [list(b) for b in blocked_by]}
    epic = {"key": "PROJ-1", "summary": "PDF processes", "status": "In Progress", "type": "Epic", "children": [
        child("PROJ-9", "A feature", "In Progress"),
        child("PROJ-10", "Trip sheet", "Backlog", [("PROJ-11", "In Progress")]),
        child("PROJ-11", "Drivers", "In Progress"),
        child("PROJ-12", "Export the deliveries", "Backlog", [("PROJ-13", "Done")]),
        child("PROJ-13", "Fuel", "Done")]}
    monkeypatch.setattr(g, "jira_epic", lambda key, hdr: (epic, "") if key == "PROJ-1" else (None, "not found"))
    return w


def epic_cells(screen) -> dict[str, list[str]]:
    table = screen.query_one(grove_tui.DataTable)
    return {k: [str(c) for c in table.get_row_at(i)] for i, (k, _) in enumerate(screen.lines)}


def test_epic_screen_opens_from_a_step_and_starts_one(sb, grove_mod, fakes, monkeypatch):
    from test_tui_actions import confirm, drive as drive_ran, select, type_in, until
    epic_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        select(app, "PROJ-9-Feature")
        await pilot.press("e")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.EpicScreen) and app.screen.plan, "the epic screen, read")
        await pilot.pause(0.1)
        screen = app.screen
        seen["rows"] = epic_cells(screen)
        seen["info"] = str(screen.query_one("#info").render())
        table = screen.query_one(grove_tui.DataTable)
        keys = [k for k, _ in screen.lines]
        # A step ready to start: its ShortName (from its summary), then what --start does.
        table.move_cursor(row=keys.index("PROJ-12"))
        await pilot.pause(0.1)
        seen["detail"] = str(screen.query_one("#detail").render())
        await pilot.press("enter")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), "the ShortName")
        seen["short"] = app.screen.query_one(grove_tui.Input).value
        await type_in(app, pilot, seen["short"])
        seen["confirm"] = await confirm(app, pilot)
        argv = app.run_blocking.argv  # the recorder: each grove command the dialogs led to
        await until(pilot, lambda: any(a[:3] == ["epic", "PROJ-1", "--start"] for a in argv), "grove epic --start")
        # A step still waiting: said first, and started only --anyway.
        table.move_cursor(row=keys.index("PROJ-10"))
        await pilot.press("enter")
        await type_in(app, pilot, "Trip")
        seen["blocked"] = await confirm(app, pilot)
        await until(pilot, lambda: len([a for a in argv if a[:2] == ["epic", "PROJ-1"]]) == 2, "the second --start")
        await pilot.press("escape")
        await until(pilot, lambda: app.screen is app.board_screen, "back on the board")

    ran = drive_ran(grove_mod, [go])
    rows = seen["rows"]
    # KEY STATUS WORKTREE AGENT PR WAITS ON SUMMARY, in the epic's order
    assert list(rows) == ["PROJ-9", "PROJ-10", "PROJ-11", "PROJ-12", "PROJ-13", "add"]  # then "+ add a step"
    assert rows["PROJ-9"][1] == "In Progress" and rows["PROJ-9"][2] == "PROJ-9-Feature" and rows["PROJ-9"][3] == "● working"
    assert rows["PROJ-10"][5] == "PROJ-11 (In Progress)" and rows["PROJ-12"][5] == "PROJ-13 ✓" and rows["PROJ-9"][5] == "-"
    assert "PROJ-1" in seen["info"] and "PDF processes" in seen["info"] and "quick-Integration" in seen["info"]
    assert "1 of 5 steps done" in seen["info"] and "next: PROJ-12" in seen["info"]
    assert "start it: cut from quick-Integration" in seen["detail"]
    assert seen["short"] == "ExportDeliveries"
    assert "Moves PROJ-12 to In Progress." in seen["confirm"] and "step PROJ-12 of PROJ-1" in seen["confirm"]
    assert ["epic", "PROJ-1", "--start", "PROJ-12", "ExportDeliveries", "--repo", "demo"] in ran.argv
    assert "! PROJ-10 waits on PROJ-11 (In Progress): not Done yet" in seen["blocked"]
    assert ["epic", "PROJ-1", "--start", "PROJ-10", "Trip", "--repo", "demo", "--anyway"] in ran.argv


def test_epic_screen_from_E_and_a_row_with_no_epic(sb, grove_mod, fakes, monkeypatch):
    from test_tui_actions import drive as drive_ran, pick, select, until
    epic_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        select(app, "quick-Plain")  # cut from main: no epic
        await pilot.press("e")
        await pilot.pause(0.2)
        seen["plain"] = type(app.screen).__name__
        await pilot.press("E")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "the epics")
        seen["options"] = [(v, label, hint) for v, label, hint in app.screen.options]
        await pick(app, pilot, "PROJ-1|demo")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.EpicScreen) and app.screen.plan, "the epic screen")
        seen["epic"] = app.screen.epic
        await pilot.press("b")
        await until(pilot, lambda: app.screen is app.board_screen, "back on the board")

    drive_ran(grove_mod, [go])
    assert seen["plain"] == "BoardScreen"
    assert seen["options"] == [("PROJ-1|demo", "PROJ-1", "demo · integration branch quick-Integration")]
    assert seen["epic"] == "PROJ-1"


def test_epic_screen_enter_on_a_done_step_offers_its_pr_its_ticket_or_a_follow_up(sb, grove_mod, fakes, monkeypatch):
    """A Done step has nothing to start: Enter offers its PR, its ticket, or a
    follow-up, a quick change cut from the integration branch for more work on
    what it merged while the epic's result is dialed in."""
    from test_tui_actions import confirm, drive as drive_ran, pick, type_in, until, write
    epic_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        await pilot.press("E")
        await pick(app, pilot, "PROJ-1|demo")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.EpicScreen) and app.screen.plan, "the epic screen")
        screen = app.screen
        table = screen.query_one(grove_tui.DataTable)
        table.move_cursor(row=[k for k, _ in screen.lines].index("PROJ-13"))
        await pilot.pause(0.1)
        seen["detail"] = str(screen.query_one("#detail").render())
        await pilot.press("enter")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "the choice")
        seen["options"] = [(v, label) for v, label, _ in app.screen.options]
        await pick(app, pilot, "follow-up")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), "the ShortName")
        seen["short"] = app.screen.query_one(grove_tui.Input).value
        await type_in(app, pilot, "FuelAgain")
        await write(app, pilot, "Round the litres.")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: app.run_blocking.argv, "grove new-quick")

    ran = drive_ran(grove_mod, [go])
    assert "nothing to start (Done): its PR, its ticket, or a follow-up cut from quick-Integration" in seen["detail"]
    assert seen["options"] == [("pr", "its PR #13, merged"), ("ticket", "its ticket PROJ-13"),
                               ("follow-up", "a follow-up: a quick change cut from quick-Integration")]
    assert seen["short"] == "Fuel"
    assert "branch quick-FuelAgain from quick-Integration" in seen["confirm"] and "A follow-up to PROJ-13" in seen["confirm"]
    assert ran.argv == [["new-quick", "demo", "FuelAgain", "--base", "quick-Integration"]]
    brief = grove_mod.STATE_DIR / "briefs" / "demo-quick-FuelAgain.md"
    assert "Round the litres." in brief.read_text(encoding="utf-8")


def test_epic_screen_says_when_every_step_is_done(sb, grove_mod, fakes, monkeypatch):
    from test_tui_actions import drive as drive_ran, pick, until
    epic_world(sb, grove_mod, fakes, monkeypatch, all_done=True)
    seen = {}

    async def go(app, pilot):
        await pilot.press("E")
        await pick(app, pilot, "PROJ-1|demo")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.EpicScreen) and app.screen.plan, "the epic screen")
        seen["info"] = str(app.screen.query_one("#info").render())

    drive_ran(grove_mod, [go])
    assert "5 of 5 steps done" in seen["info"] and "every step done: when the result satisfies you, the epic is ready" in seen["info"]
    assert "next:" not in seen["info"]


def test_board_shows_an_epics_branch_and_nests_what_is_cut_from_it(sb, grove_mod, fakes, monkeypatch):
    """On the board an integration branch's BASE says its epic, the rows cut from it
    (steps, follow-ups) sit under it, indented, and the detail pane names the epic."""
    epic_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def look(app, pilot):
        seen["rows"] = table_rows(app)
        table = app.query_one(grove_tui.DataTable)
        for folder in ("quick-Integration", "PROJ-9-Feature"):
            table.move_cursor(row=folders(app).index(folder))
            await pilot.pause(0.1)
            seen[folder] = str(app.query_one("#detail").render())
        await pilot.press("g")  # flat: no nesting, the BASE column still says
        await pilot.pause(0.1)
        seen["flat"] = table_rows(app)

    drive(grove_mod, [look])
    cells = {c[0].strip(): c for c in seen["rows"]}
    assert [c[0] for c in seen["rows"]][:3] == ["▾ demo (4)", "  quick-Integration", "    PROJ-9-Feature"]  # the step right under its branch
    assert cells["quick-Integration"][8] == "epic PROJ-1" and cells["PROJ-9-Feature"][8] == "↳ quick-Integration"
    assert "Epic    PROJ-1  “PDF processes”  In Progress  ·  its integration branch  ·  e opens the epic" in seen["quick-Integration"]
    assert "Epic    PROJ-1  “PDF processes”  In Progress  ·  cut from quick-Integration, its PR goes there" in seen["PROJ-9-Feature"]
    flat = [c[0] for c in seen["flat"]]
    assert flat[0] == "demo/PROJ-9-Feature" and not any(f.startswith(" ") for f in flat)


# --- the epic screen's a, m, d and s ---------------------------------------------------

async def open_epic(app, pilot):
    from test_tui_actions import pick, until
    await pilot.press("E")
    await pick(app, pilot, "PROJ-1|demo")
    await until(pilot, lambda: isinstance(app.screen, grove_tui.EpicScreen) and app.screen.plan, "the epic screen")
    await pilot.pause(0.1)
    return app.screen


def on_row(screen, key):
    screen.query_one(grove_tui.DataTable).move_cursor(row=[k for k, _ in screen.lines].index(key))


def test_epic_screen_adds_a_step_and_hands_it_to_the_epic_tab(sb, grove_mod, fakes, monkeypatch):
    """a (or Enter on the trailing "+ add a step" row): the summary, optionally why /
    what / done when, the step it comes after, then grove epic --add; then the epic
    tab's claude is briefed to flesh it out, where screenshots can be pasted."""
    from test_tui_actions import confirm, drive as drive_ran, pick, type_in, typed, until, write
    monkeypatch.setenv("HERDR_ENV", "1")
    epic_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        screen = await open_epic(app, pilot)
        seen["rows"] = epic_cells(screen)
        on_row(screen, "add")
        await pilot.pause(0.1)
        seen["detail"] = str(screen.query_one("#detail").render())
        await pilot.press("enter")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), "the summary")
        await pilot.press("escape")                          # Esc: nothing asked of grove
        await until(pilot, lambda: app.screen is screen, "back")
        args = ("epic", "PROJ-1", "--add", "Fuel card export", "--after", "PROJ-11", "--why", "Drivers ask for it.",
                "--what", "- A CSV\n- Per card", "--done-when", "Accounting reads it", "--repo", "demo")
        app.run_blocking.answers[args] = (0, "PROJ-60 created: Fuel card export\n  a Task under PROJ-1\n")
        await pilot.press("a")
        await type_in(app, pilot, "Fuel card export")
        await write(app, pilot, "Why: Drivers ask for it.\nWhat:\n- A CSV\n- Per card\nDone when:\nAccounting reads it\n")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "after which step")
        seen["after"] = [(v, label) for v, label, _ in app.screen.options]
        seen["start"] = app.screen.start
        await pick(app, pilot, "PROJ-11")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "flesh it out?")
        seen["offer"] = [v for v, _, _ in app.screen.options]
        await pick(app, pilot, "tab")
        await until(pilot, lambda: ["open", "demo", "quick-Integration"] in app.run_blocking.argv, "the epic tab opened")
        # grove open made the workspace (faked here): its claude, idle, gets the brief.
        fakes.workspaces.append({"workspace_id": "w30", "label": "quick-Integration (demo)"})
        fakes.panes.append({"pane_id": "w30:p1", "workspace_id": "w30", "tab_id": "w30:t1", "agent": "claude",
                            "agent_status": "idle", "cwd": str(sb.dev / "demo" / "quick-Integration")})
        await until(pilot, lambda: typed(fakes), "the brief typed in")

    ran = drive_ran(grove_mod, [go])
    assert list(seen["rows"])[-1] == "add" and seen["rows"]["add"][0] == "+ add a step"
    assert "Enter or a adds a step" in seen["detail"]
    assert seen["after"][0] == ("", "last") and ("PROJ-11", "after PROJ-11") in seen["after"] and seen["start"] == "PROJ-12"
    assert "Creates “Fuel card export” in Jira: a Task under PROJ-1, Backlog, assigned to you" in seen["confirm"]
    assert "from what you wrote" in seen["confirm"] and "Ranks it right after PROJ-11, with a Blocks link" in seen["confirm"]
    assert ran.argv[0] == ["epic", "PROJ-1", "--add", "Fuel card export", "--after", "PROJ-11", "--why", "Drivers ask for it.",
                           "--what", "- A CSV\n- Per card", "--done-when", "Accounting reads it", "--repo", "demo"]
    assert seen["offer"] == ["tab", "ticket", "done"]
    brief = grove_mod.STATE_DIR / "briefs" / "flesh-PROJ-60.md"
    text = brief.read_text(encoding="utf-8")
    assert "Flesh out PROJ-60, a new step of PROJ-1" in text and "I paste screenshots" in text and "Merged into quick-Integration." in text
    assert typed(fakes) == [("w30:p1", f"Read your brief at {brief} and follow it.")]


def test_step_text_reads_the_box(grove_mod):
    assert grove_tui.step_text(grove_tui.STEP_TEMPLATE) == {"why": "", "what": "", "done_when": ""}
    assert grove_tui.step_text("Why: because\nWhat:\n- a\n- b\ndone when: it works") == \
        {"why": "because", "what": "- a\n- b", "done_when": "it works"}
    assert grove_tui.step_text("just this") == {"why": "", "what": "just this", "done_when": ""}


def test_epic_screen_merges_a_step_then_offers_to_remove_its_worktree(sb, grove_mod, fakes, monkeypatch):
    from test_tui_actions import confirm, drive as drive_ran, until
    epic_world(sb, grove_mod, fakes, monkeypatch)
    fakes.pr_lists["demo"].append({"number": 9, "title": "A feature", "state": "OPEN", "isDraft": False, "reviewDecision": "",
                                   "mergeable": "MERGEABLE", "headRefName": "PROJ-9-Feature", "baseRefName": "quick-Integration",
                                   "url": "https://example.invalid/pull/9"})
    seen = {}

    async def go(app, pilot):
        screen = await open_epic(app, pilot)
        on_row(screen, "PROJ-9")
        await pilot.pause(0.1)
        seen["detail"] = str(screen.query_one("#detail").render())
        await pilot.press("m")
        seen["merge"] = await confirm(app, pilot)
        seen["remove"] = await confirm(app, pilot)
        await until(pilot, lambda: len(app.run_blocking.argv) == 2, "grove remove")
        # A step with no PR: m says so, and d is its key.
        on_row(screen, "PROJ-11")
        await pilot.press("m")
        await pilot.pause(0.2)
        seen["no_pr"] = type(app.screen).__name__

    ran = drive_ran(grove_mod, [go])
    assert "m merges #9 into quick-Integration, then PROJ-9 Done" in seen["detail"]
    assert "! #9 is not approved yet: merge it anyway." in seen["merge"]
    assert "Merges #9 into quick-Integration on GitHub: a merge commit" in seen["merge"] and "Moves PROJ-9 to Done." in seen["merge"]
    assert "Deletes" in seen["remove"] and "PROJ-9-Feature" in seen["remove"]
    assert ran.argv == [["epic", "PROJ-1", "--merge", "PROJ-9", "--repo", "demo", "--anyway"], ["remove", "demo", "PROJ-9-Feature"]]
    assert seen["no_pr"] == "EpicScreen"


def test_epic_screen_marks_a_step_done_and_sorts_out_what_is_no_step(sb, grove_mod, fakes, monkeypatch):
    from test_tui_actions import confirm, drive as drive_ran, pick, until
    w = epic_world(sb, grove_mod, fakes, monkeypatch)
    w.tree("demo", "quick-RoundLitres", base="quick-Integration")    # cut from the branch, no child: a stray
    seen = {}

    async def go(app, pilot):
        screen = await open_epic(app, pilot)
        argv = app.run_blocking.argv
        on_row(screen, "PROJ-11")
        await pilot.press("d")
        seen["done"] = await confirm(app, pilot)
        await until(pilot, lambda: len(argv) == 1, "grove epic --done")
        # A child that is no step: closed as covered.
        on_row(screen, "PROJ-10")
        await pilot.press("s")
        await pick(app, pilot, "covered")
        seen["covered"] = await confirm(app, pilot)
        await until(pilot, lambda: len(argv) == 2, "grove epic --done, as covered")
        # A worktree cut from the branch that is no child: a step for it, its summary from the folder.
        stray = next(k for k, _ in screen.lines if k.startswith("stray"))
        on_row(screen, stray)
        await pilot.press("s")
        await pick(app, pilot, "step")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), "the summary")
        seen["summary"] = app.screen.query_one(grove_tui.Input).value
        await pilot.press("escape")

    ran = drive_ran(grove_mod, [go])
    assert "Moves PROJ-11 to Done in Jira, nothing else" in seen["done"]
    assert "Moves PROJ-10 to Done in Jira: covered by PROJ-1's work." in seen["covered"]
    assert ran.argv == [["epic", "PROJ-1", "--done", "PROJ-11", "--repo", "demo"],
                        ["epic", "PROJ-1", "--done", "PROJ-10", "--repo", "demo", "--anyway"]]
    assert seen["summary"] == "Round Litres"
