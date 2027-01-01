"""grove tui: one live screen of every open worktree, for a person at a terminal,
and the place to start, open, finish and remove work and to set up repos.

The board reads what grove board shows, and more, from the same functions in
grove.py (board_trees, herdr_state, ticket_keys, ticket_statuses, repo_prs,
trees_git), each on its own clock: herdr every 2 seconds, local git every 15,
gh and Jira every 60 (r: all now), when it also asks GitHub which PRs ask for
your review (review_requests, one search): the header counts them, R lists
them, and a new one since the last read is a toast, in the TUI and, inside
herdr, a herdr notification, so it reaches you in whatever workspace you are
in. In a repo whose policy has "autoReview" (inside herdr), a new one is also
checked out (grove new-review) and its claude handed a brief to review it, a
second look (auto_review_due decides which). On the same clock it reads my
own open PRs (my_pr_read, one GraphQL request): the header counts them, P
lists them, and a change on one since the last read (approved, changes
requested, comments, checks failing, merged, closed) is a toast; c parks a row
in review (grove close: its herdr workspace closed); a review with something
to answer (changes requested, comments, an approval with comments) is handed
to the claude of the PR's worktree, its workspace reopened first if parked.
A merge of mine moves its Jira ticket to Done as config.json's "doneOnMerge"
says (done_on_merge): after a dialog, on its own when nothing speaks against
it (Board.ticket_doubts), or not until X, the wrap-up screen (WrapUp), which
lists everything finished and does what is ticked in one go.
Reading never writes, but for those records of the requests and PRs last seen,
and of the tickets whose PR merged and that have not moved yet.
Each row gets a state (row_state: active, in review, parked, stale, done,
reviewed), and each claude in it
its model and context, read from the end of its session's transcript
(Sessions), on git's clock; m switches a claude's model (/model typed into it)
or the default every claude grove starts gets (config.json's "model").
e on an integration branch's row or a step's (E: any epic recorded here) opens
the epic screen: the epic's plan (grove.epic_plan) live, each step's status,
worktree, agent, PR and the steps it waits on, and Enter starts a step
(grove epic --start: cut from the branch, its claude briefed).

What it changes, it changes by running grove itself (grove new-ticket,
new-quick, new-review, open, close, remove, add-repo, policy, setup install) as a
subprocess, so every refusal and check is the CLI's own, and its output shows
in a log under the board. What needs judgment or the Jira MCP (creating a
Jira ticket; moving one without a token; finishing) goes to Claude: a brief
written to ~/.grove/briefs and "Read your brief at ... and follow it." typed
into an idle claude through herdr, the launcher's (a claude in <dev>) or the
worktree's own.

Keys are plain letters, arrows, Enter, Esc, Tab and /: no Ctrl or Alt chord, so
none clashes with herdr's (its prefix ctrl+b, ctrl/alt/ctrl+shift+1..9 and its
alt+shift / ctrl+shift+alt arrows).

Linked machines (grove_peers.py): the machines peers.local.json lists, each
through the grove bridge it runs (bridge protocol 1), on the same board with a
MACHINE column and their health in the header; M picks one. On their rows the
keys act there through that bridge (grove.do; send and keys into a pane), and
Enter shows the row's agent pane live (PaneScreen: watch, drawn with pyte).

grove.py runs it (grove tui; grove ui opens it on the repos screen) and passes
itself in: run(grove_module, repo, start). Textual is imported here only, so
every other grove command works without it.
"""
from __future__ import annotations

import asyncio
import calendar
import importlib.util
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Input, OptionList, RichLog, Static, TextArea
from textual.widgets.option_list import Option

HERDR_EVERY, GIT_EVERY, REMOTE_EVERY = 2, 15, 60
HANDOFF_WAIT = 300  # seconds to wait for a claude to be idle before giving it a brief
HANDOFF_POLL = 0.5  # seconds between looks at it

# The colours of the text around the logo (terminal background: black).
BLUE, SKY, GRAY, RED, YELLOW, GREEN, PURPLE = "#6098e2", "#71b2c8", "#8a9099", "#e86246", "#f0c040", "#7cc47c", "#a07ce0"
AGENT_LOOK = {  # herdr's agent states, most needs-you first (grove.AGENT_RANK)
    "blocked": ("▲", f"bold {YELLOW}"),
    "working": ("●", BLUE),
    "done": ("✓", GREEN),
    "idle": ("○", GRAY),
    "unknown": ("?", GRAY),
}
NEEDS_YOU = ("blocked", "done")
OWN_MODEL = "Claude Code's own"
MODEL_CHOICES = (("fable", "the latest Fable"), ("opus", "the latest Opus"), ("sonnet", "the latest Sonnet"), ("haiku", "the latest Haiku"))
READY = ("idle", "done")  # an agent that can take a prompt now
SORTS = ("repo", "attention", "folder", "used")
RETAKE_WITHIN = 30.0  # seconds after r in which a linked machine's next board gives its rows' order


def environment() -> str:
    if os.name == "nt":
        return "Windows"
    if sys.platform == "darwin":
        return "macOS"
    return "WSL" if "microsoft" in platform.release().lower() else "Linux"


def ago(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    s = int(seconds)
    return f"{s}s" if s < 90 else f"{s // 60}m" if s < 5400 else f"{s // 3600}h" if s < 172800 else f"{s // 86400}d"


def in_herdr() -> bool:
    return os.environ.get("HERDR_ENV") == "1"


# --- the logo -----------------------------------------------------------------

# The pack may bring a logo (pack.json's "logo": a Python file beside it, with
# PIXELS, CODES and PALETTE, and LINE, its one-line form); without one the
# header is grove's name in plain text.

def load_logo(g):
    """The pack's logo module, or None: none set, or not loadable."""
    path = g.pack_logo_path()
    if path is None:
        return None
    try:
        spec = importlib.util.spec_from_file_location("grove_pack_logo", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.PIXELS, mod.CODES, mod.PALETTE  # noqa: B018 - what a logo must have
        return mod
    except Exception:  # noqa: BLE001 - any broken logo: the plain header (a warning would land under the screen)
        return None


def plain_logo() -> Text:
    return Text("grove", style=Style(color=BLUE, bold=True), no_wrap=True, end="")


def logo_text(logo) -> Text:
    """The logo's pixels as half blocks: ▀ with the upper pixel as the colour
    and the lower as the background, ▄ when only the lower is set, a space (the
    terminal's own background) when neither. No logo: the plain header."""
    if logo is None:
        return plain_logo()
    pal, codes, rows = logo.PALETTE, logo.CODES, logo.PIXELS
    width = max(len(r) for r in rows)
    rows = [r.ljust(width) for r in rows] + ([" " * width] if len(rows) % 2 else [])
    text = Text(no_wrap=True, end="")
    for y in range(0, len(rows), 2):
        for top, bot in zip(rows[y], rows[y + 1]):
            t = pal[codes.index(top)] if top != " " else None
            b = pal[codes.index(bot)] if bot != " " else None
            if t and b:
                text.append("▀", Style(color=t, bgcolor=b))
            elif t:
                text.append("▀", Style(color=t))
            elif b:
                text.append("▄", Style(color=b))
            else:
                text.append(" ")
        if y + 2 < len(rows):
            text.append("\n")
    return text


def logo_line(logo) -> Text:
    """The logo in one line, for a short or narrow terminal: its LINE, a list
    of (text, colour, bold), else the plain header."""
    line = getattr(logo, "LINE", None)
    if not line:
        return plain_logo()
    text = Text(no_wrap=True, end="")
    for part, colour, bold in line:
        text.append(part, Style(color=colour, bold=bold))
    return text


class Top(Horizontal):
    """The logo and, beside it, the screen's own lines (#info)."""

    def compose(self) -> ComposeResult:
        logo = self.app.logo
        yield Static(logo_text(logo), id="logo")
        yield Static(logo_line(logo), id="logo-line")
        yield Static("", id="info")


# --- rows ---------------------------------------------------------------------

def kind_of(g, folder: str) -> str:
    if g.REVIEW_RE.match(folder):
        return "review"
    if folder.startswith("quick-"):
        return "quick"
    return "ticket" if re.match(r"^[A-Z][A-Z0-9]+-[0-9]+[-_]", folder) else "other"


class Board:
    """What the board shows, refreshed piece by piece from grove's readers.
    Each refresh replaces whole values, so the screen can read them any time."""

    def __init__(self, g, only: str | None):
        self.g, self.only = g, only
        self.trees: list[tuple[str, Path, str]] = []
        self.keys: dict = {}
        self.pending: set[tuple[str, Path]] = set()
        self.pending_why: dict[tuple[str, Path], str] = {}  # what each pending removal waits on (its reaper's log)
        self.spaces = self.panes = None
        self.no_herdr = "not read yet"
        self.git: dict[tuple[str, Path], dict] = {}
        self.status: dict = {}
        self.prs: dict[str, dict[str, dict]] = {}
        self.pr_errors: dict[str, str] = {}
        self.reviews: list[dict] = []        # the PRs asking for your review (review_requests)
        self.reviews_why = ""
        self.seen_reviews: set[str] | None = None  # their urls at the last read; None before the first
        self.new_reviews: list[dict] = []    # asked since the last read: what announce_reviews toasts
        self.auto = False                    # start reviews on their own (autoReview repos): inside herdr only
        self.auto_due: list[tuple[str, dict]] = []  # (repo, pr) to check out and review: what start_auto_reviews takes
        self.auto_why = ""                   # why auto_review_due could not say, if it could not
        self.auto_lock = threading.Lock()    # load_all and load_remote may read at once: one compares and records at a time
        self.mine: list[dict] = []           # my open PRs, every repo (my_pr_read)
        self.mine_why = ""
        self.mine_keys: dict[str, tuple] = {}  # each one's ticket (branch_ticket), by its url
        self.mine_tree: dict[tuple[str, str], dict] = {}  # by (repo here, branch): the board row's own
        self.mine_changes: list[dict] = []   # what changed on them since the last read: what announce_mine toasts
        self.mine_lock = threading.Lock()
        self.hdr = g.jira_headers()
        self.when: dict[str, float] = {}
        self.sessions = Sessions(extra=g.claude_homes()[1:])
        self.models: dict[tuple[str, Path], list[dict]] = {}
        self.default_model: str | None = None  # config.json's "model": what every claude grove starts gets
        self.running: dict[str, list[dict]] = {}
        self.stale_days = stale_days(g)
        self.epics: dict[str, dict[str, str]] = {}  # per repo, integration branch -> its epic (epic_links)
        self.record = True                   # keep the record of my PRs seen (my_pr_read); grove board --json only reads
        self.done_mode = done_on_merge(g)
        self.unmoved: dict[str, dict] = {}   # Jira key -> its merged PR: tickets not moved to Done since (keep_unmoved)
        self.unmoved_read = False
        self.unmoved_lock = threading.Lock()
        self.open_prs: dict[str, list[dict]] = {}  # Jira key -> anyone's open PRs naming it (open_ticket_prs)
        self.open_why = ""
        self.slug_of: dict[str, str] = {}    # repo here -> <owner>/<name>, lower case
        self.engine_update: dict | None = None

    def read_trees(self) -> None:
        g = self.g
        g.forget_bases()  # another grove may have recorded one since
        self.trees = g.board_trees(g.board_repos(self.only))
        self.keys = g.ticket_keys(self.trees)
        self.epics = {r: g.epic_links(g.repo_root(r) / "main") for r in sorted({r for r, _, _ in self.trees})}
        jobs = {(r, p): job for r, p, _ in self.trees if (job := g.pending_job(r, p))}
        self.pending = set(jobs)
        self.pending_why = {k: g.pending_why(job) for k, job in jobs.items()}
        self.stale_days = stale_days(g)
        self.done_mode = done_on_merge(g)
        try:
            self.default_model = g.default_model()
        except g.Fail:
            self.default_model = None
        self.when["trees"] = time.time()

    def read_herdr(self) -> None:
        self.spaces, self.panes, self.no_herdr = self.g.herdr_state()
        self.read_running()
        self.when["herdr"] = time.time()

    def read_running(self) -> None:
        """What grove task / grove serve runs in each checkout, with its ports (on herdr's clock)."""
        recs = self.g.running_tasks()
        # Which ports are web servers: asked once each, kept; every task's at once (web_urls: every port at once).
        with ThreadPoolExecutor(max_workers=8) as pool:
            urls = list(pool.map(self.g.web_urls, recs))
        running: dict[str, list[dict]] = {}
        for rec, found in zip(recs, urls):
            rec["urls"] = found
            running.setdefault(checkout_key(rec.get("checkout", "")), []).append(rec)
        self.running = running

    def read_git(self, models: bool = True) -> None:
        # All worktrees at once (trees_git: two git calls per repo, one git status each).
        # Not one whose removal is pending: a git there holds the folder its reaper waits for.
        todo = [t for t in self.trees if (t[0], t[1]) not in self.pending]
        states = self.g.trees_git(todo) if todo else []
        kept = {k: v for k, v in self.git.items() if k in self.pending}
        self.git = {**kept, **{(r, p): st for (r, p, _), st in zip(todo, states)}}
        if models:  # not while herdr is being read at the same time (board_doc): then after both
            self.read_models()
        self.when["git"] = time.time()

    def read_models(self) -> None:
        """Each worktree's claudes' models (Sessions), on git's clock: the panes
        herdr last showed in it, most needs-you first."""
        g, spaces, panes = self.g, self.spaces, self.panes
        models = {}
        for r, p, _ in self.trees:
            if panes is None:
                continue
            own = [w for w in spaces or [] if w.get("label") == g.herdr_label(r, p.name)]
            agents = [q for q in g.task_panes(g.panes_in(panes, p, own), p) if q.get("agent") == "claude"]
            agents.sort(key=lambda q: g.AGENT_RANK.index(q["status"]) if q["status"] in g.AGENT_RANK else len(g.AGENT_RANK))
            found = [m for q in agents if (m := self.sessions.read(q.get("session")))]
            if found:
                models[(r, p)] = found
        self.models = models

    def read_remote(self) -> None:
        # Every repo's gh pr list and the ticket lookups, all at once: the network
        # is the wait, so a repo more costs nothing.
        g = self.g
        self.hdr = g.jira_headers()  # a token set or rotated since (Windows user environment) applies now
        repos = sorted({r for r, _, _ in self.trees})
        branches = {r: sorted({b for rr, _, b in self.trees if rr == r and b != "(detached)"}) for r in repos}
        keys = {**self.keys, **{("epic", r, e): g.epic_ticket_key(r, e) for r, links in self.epics.items() for e in links.values()}}
        with ThreadPoolExecutor(max_workers=8) as pool:
            status = pool.submit(g.ticket_statuses, keys, self.hdr)
            asked = pool.submit(g.review_requests)
            mine = pool.submit(self.read_mine)
            upd = pool.submit(self.read_engine_update) if self.record else None
            listed = list(pool.map(lambda r: g.repo_prs(r, branches[r]), repos))
            status = status.result()
            self.reviews, self.reviews_why = asked.result()
            mine.result()
            if upd is not None:
                upd.result()
        # My PRs' tickets: a branch with a worktree here is looked up already; any other, now.
        here = self.slugs()
        self.mine_keys = {p["url"]: k for p in self.mine
                          if (k := g.branch_ticket(here.get(p["repo"].lower()) or p["repo"].rsplit("/", 1)[-1], p["branch"]))}
        self.mine_tree = {(r, p["branch"]): p for p in self.mine if (r := here.get(p["repo"].lower()))}
        extra = {u: k for u, k in self.mine_keys.items() if k not in status}
        if extra:
            status.update(g.ticket_statuses(extra, self.hdr))
        self.status = status
        self.prs = {repo: prs for repo, (prs, _) in zip(repos, listed)}
        self.pr_errors = {repo: why for repo, (_, why) in zip(repos, listed) if why}
        self.slug_of = {r: slug for slug, r in here.items()}
        if self.record:
            self.read_unmoved()
        # A request that was not there at the last read is new; the first read announces
        # nothing (the header shows the count), and a read gh failed changes nothing.
        if not self.reviews_why:
            urls = {p["url"] for p in self.reviews}
            due = self.read_auto_due()
            auto = {p["url"] for _, p in due}
            if self.seen_reviews is not None:
                # One reviewed on its own has a toast of its own (start_auto_reviews).
                self.new_reviews += [p for p in self.reviews if p["url"] not in self.seen_reviews and p["url"] not in auto]
            self.seen_reviews = urls
            self.auto_due += due
        self.when["remote"] = time.time()

    def read_mine(self) -> None:
        """My open PRs and what changed on them (my_pr_read: one GraphQL request).
        A read gh failed changes nothing but the note that says so."""
        with self.mine_lock:  # load_all and load_remote may read at once: one compares and records at a time
            try:
                prs, changes, why = self.g.my_pr_read(record=self.record)
            except OSError as e:
                prs, changes, why = [], [], str(e)
        self.mine_why = why
        if not why:
            self.mine = prs
            self.mine_changes += changes

    def read_engine_update(self) -> None:
        """Check for a newer engine release on the pack's channel (cached 1h)."""
        if not self.record:
            return
        eng = getattr(self.g, "PACK_ENGINE", None) or {}
        if not (eng.get("channel") or eng.get("tag")):
            return
        try:
            self.engine_update = self.g.check_engine_update(max_age=3600, write_cache=True)
        except Exception:  # noqa: BLE001 - an update check must never break the board
            self.engine_update = None

    # --- merged, and the ticket not moved yet ---

    def keep_unmoved(self, add: dict[str, dict] | None = None, drop: list[str] | tuple = ()) -> None:
        """Add tickets whose PR merged to the record of those not moved to Done
        yet, or drop ones that moved; kept across runs (UNMOVED_FILE), so one
        with no worktree here is still in the wrap-up screen tomorrow."""
        path = self.g.STATE_DIR / UNMOVED_FILE
        with self.unmoved_lock:
            if not self.unmoved_read:
                self.unmoved_read = True
                try:
                    data = self.g.read_json(path)
                    if self.g.state_newer(path, data):
                        raise ValueError("a newer format")
                    kept = data["tickets"]
                    self.unmoved = {k: pr for k, pr in kept.items() if pr["repo"] and pr["number"]}
                except Exception:  # noqa: BLE001 - none yet, or unreadable: start over
                    self.unmoved = {}
            now = {**self.unmoved, **{k: {f: pr.get(f) or "" for f in ("repo", "number", "title", "url", "branch")}
                                      for k, pr in (add or {}).items()}}
            now = {k: pr for k, pr in now.items() if k not in drop}
            if now == self.unmoved:
                return
            self.unmoved = now
            if self.g.state_newer(path):
                return  # a newer format on disk, now or since: kept for this run, the file left alone
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(self.g.stamped({"tickets": now}), indent=2) + "\n", encoding="utf-8")
            except OSError:
                pass  # kept for this run at least

    def read_unmoved(self) -> None:
        """The tickets whose PR merged and that are not Done: the record, less
        those that moved since, and which other PRs of each are open (one
        GraphQL request, only while there is such a ticket)."""
        g = self.g
        here = {slug: r for r, slug in self.slug_of.items()}
        self.keep_unmoved(add=dict(merged_tickets(g, here, list(self.mine_changes))))
        keys = {k: ("jira", "", k) for k in self.unmoved}
        if missing := {k: key for k, key in keys.items() if key not in self.status}:
            self.status = {**self.status, **g.ticket_statuses(missing, self.hdr)}
        self.keep_unmoved(drop=[k for k, key in keys.items() if self.settled(key)])
        owners = {s.split("/")[0] for s in here} | {pr["repo"].split("/")[0].lower() for pr in self.unmoved.values()}
        self.open_prs, self.open_why = g.open_ticket_prs(sorted({k[2] for k in self.owed()}), sorted(owners))

    def settled(self, key: tuple) -> bool:
        """The ticket is done, declined or closed, as last read."""
        return self.status.get(key, ("", ""))[0].lower() in (*self.g.CLOSED_STATUSES, "closed")

    def owed(self) -> set[tuple]:
        """The Jira tickets with a merged PR that are not Done: those in the
        record, and those of a worktree here whose PR merged."""
        rows = {key for r, p, b in self.trees if (key := self.keys.get((r, p))) and key[0] == "jira" and (r, p) not in self.pending
                and (self.prs.get(r, {}).get(b) or {}).get("state") == "MERGED"}
        return {key for key in rows | {("jira", "", k) for k in self.unmoved} if not self.settled(key)}

    def ticket_doubts(self, key: tuple) -> list[str]:
        """Why a ticket whose PR merged may not be finished, [] for the plain
        case: another PR of it is open (mine, a worktree's here, or anyone's
        that names it), another worktree of it has not merged, or its merged
        worktree holds work the merge does not have."""
        merged = {(pr["repo"].lower(), pr["number"]) for pr in self.unmoved.values()}
        others: dict[tuple, str] = {}
        says = []

        def is_open(repo: str, name: str, pr: dict) -> None:
            others.setdefault((repo.lower(), pr["number"]), f"{name} #{pr['number']}" + (" (draft)" if pr.get("isDraft") else ""))
        for r, p, b in self.trees:
            if self.keys.get((r, p)) != key or (r, p) in self.pending:
                continue
            pr = self.prs.get(r, {}).get(b)
            ident = (self.slug_of.get(r, r), pr["number"]) if pr else None
            if pr and (pr["state"] == "MERGED" or ident in merged):
                merged.add(ident)
                if left := work_left(self.git.get((r, p), {}), pr):
                    says.append(f"{p.name} has {left}")
            elif pr and pr["state"] == "OPEN":
                is_open(ident[0], r, pr)
            else:
                says.append(f"its worktree {p.name} has not merged")
        for pr in self.mine:
            if self.mine_keys.get(pr["url"]) == key:
                is_open(pr["repo"], pr["repo"].rsplit("/", 1)[-1], pr)
        if key[0] == "jira":
            for pr in self.open_prs.get(key[2], []):
                is_open(pr["repo"], pr["repo"].rsplit("/", 1)[-1], pr)
        # One that just merged can still be listed as open by a reader a moment behind.
        if still := [name for ident, name in others.items() if ident not in merged]:
            says.insert(0, f"another PR of it is open: {', '.join(still)}")
        elif key[0] == "jira" and self.open_why:
            says.insert(0, f"GitHub did not say whether another PR of it is open ({self.open_why})")
        return says

    def undecided(self) -> dict[tuple, list[str]]:
        """With doneOnMerge auto, the tickets that did not move on their own, each with why."""
        if self.done_mode != "auto" or "remote" not in self.when:
            return {}
        return {key: why for key in self.owed() if (why := self.ticket_doubts(key))}

    def slugs(self) -> dict[str, str]:
        """{<owner>/<name>, lower case: repo} of the repos cloned here."""
        return {slug.lower(): r for r in self.g.board_repos(self.only) for slug in self.g.repo_slugs(r)}

    def tree_of(self, pr: dict, here: dict[str, str]) -> tuple[str, Path] | None:
        """(repo, path) of the open worktree on a PR's branch, if there is one."""
        repo = here.get(pr["repo"].lower())
        return next(((r, p) for r, p, b in self.trees if r == repo and b == pr["branch"]), None)

    def read_auto_due(self) -> list[tuple[str, dict]]:
        """The review requests to check out and review on their own (auto_review_due), when this board does that."""
        if not self.auto:
            return []
        with self.auto_lock:
            try:
                due, self.auto_why = self.g.auto_review_due(self.reviews), ""
            except (self.g.Fail, OSError) as e:
                due, self.auto_why = [], str(e)
        return due

    def rows(self) -> list[dict]:
        g, now, read = self.g, time.time(), "remote" in self.when
        out = []
        gp = pins_module(g)
        pins = gp.load(g) if gp else {}
        placed = gp.place(g, self.spaces, self.panes, [(r, p) for r, p, _ in self.trees]) if gp else {}
        for r, p, branch in self.trees:
            elsewhere = p.parent != g.repo_root(r)
            folder = str(p) if elsewhere else p.name
            where, agent = g.tree_herdr(r, p, self.spaces, self.panes)
            own = [w["workspace_id"] for w in self.spaces or [] if w.get("label") == g.herdr_label(r, p.name)]
            key = self.keys.get((r, p))
            status, summary = self.status.get(key, ("", "")) if key else ("", "")
            kind = kind_of(g, p.name)
            pr = None
            if kind == "review":
                pr = {"number": int(g.REVIEW_RE.match(p.name).group(1)), "review": status}
            elif branch != "(detached)":
                pr = self.prs.get(r, {}).get(branch)
            gs = self.git.get((r, p), {})
            links = self.epics.get(r, {})  # an integration branch's row, or one cut from it (a step, a follow-up)
            out.append({
                "id": f"{r}\0{p}", "repo": r, "path": p, "folder": folder, "elsewhere": elsewhere, "branch": branch, "kind": kind,
                "where": where, "workspace": own[0] if own else None, "agent": agent, "agent_top": agent.split(" ")[0],
                "agents": g.tree_agents(r, p, self.spaces, self.panes),
                "modes": [{k: m[k] for k in ("agent", "mode", "native", "from")}
                          for m in g.tree_modes(r, p, self.spaces, self.panes, self.sessions)],
                "ticket": key[2] if key and key[0] in ("jira", "github") else "", "tracker": key[0] if key else "",
                "tracker_repo": key[1] if key else "", "status": status, "ticket_summary": summary if kind != "review" else "",
                "summary": summary or (pr or {}).get("title", ""), "pr": pr, "git": gs, "base": gs.get("base", ""),
                "epic": links.get(branch) or links.get(gs.get("base", "")) or "", "epic_branch": branch in links,
                "pending": (r, p) in self.pending, "pending_why": self.pending_why.get((r, p), ""), "herdr_read": self.panes is not None,
                "models": self.models.get((r, p), []), "mine": self.mine_tree.get((r, branch)),
                "running": self.running.get(checkout_key(p), []),
            })
            if hs := g.helpers_of(r, p, self.panes):  # only for a task with helpers: any other row is as it was
                out[-1].update(helpers=hs, helper_count=len(hs))
            out[-1]["state"] = row_state(out[-1], read, self.stale_days, now)
            if gp:  # its name, pin and use (grove pins): "", False and 0 for one nobody touched
                inside = [q for q in self.panes or [] if placed.get(q["pane_id"]) == (r, p)]  # as grove pins places them
                out[-1].update(gp.look(pins, gp.tree_keys(p, inside), gp.clock()))
        return out


BOARD_JSON_VERSION = 1


def pins_module(g):
    """grove_pins, or None when it cannot be loaded: a board without pins is still a board."""
    try:
        return g.sibling_module("grove_pins")
    except Exception:  # noqa: BLE001
        return None


def board_doc(g, only: str | None, local: bool = False, keep: dict | None = None) -> dict:
    """grove board --json: the board as one document: the rows Board.rows makes
    (each with needs_you), the PRs asking for my review and my own open PRs,
    read once, herdr and git at the same time. local: only what this machine
    answers (worktrees, git, herdr, what runs), no gh or Jira: remote_read
    false and the network's fields empty, for a reader that asks every few
    seconds. A reader that cannot (no herdr server, gh unreachable, no Jira
    token) says why in herdr.why, jira.why, review_requests_why, my_prs_why
    and pr_errors; the document is still whole. It only reads: grove tui's
    records of the review requests and PRs it last saw are left as they are."""
    b = Board(g, only)
    b.record = False
    b.read_trees()
    with ThreadPoolExecutor(max_workers=2) as pool:
        herdr, git = pool.submit(b.read_herdr), pool.submit(b.read_git, False)
        herdr.result(), git.result()
    b.read_models()  # after both: the panes herdr showed, on git's clock
    if keep is not None:
        keep["panes"] = b.panes  # board --json's load counts its agents from these: no second herdr read
    remote_why = ""
    if not local:
        try:
            b.read_remote()
        except Exception as e:  # noqa: BLE001 - a reader's own surprise: the network part goes, the rest stays
            remote_why = f"{type(e).__name__}: {e}"
    remote_read = "remote" in b.when
    rows = b.rows()
    for row in rows:
        if (pr := row["pr"]) and "statusCheckRollup" in pr:
            pr["_checks"] = g.pr_checks(pr)
        row["needs_you"] = needs_you(row)
        if pr:
            pr.pop("_checks", None)
    jira_read = remote_read and bool(b.hdr)
    repos = sorted({r for r, _, _ in b.trees})
    skipped: list = []
    if remote_read:
        try:
            skipped = g.bot_skipped_prs()
        except Exception:  # noqa: BLE001 - a display only: the board stays whole without it
            skipped = []

    def why(read_why: str) -> str:
        return "" if local else remote_why or read_why
    doc = {
        "version": BOARD_JSON_VERSION,
        "at": int(time.time()),
        "remote_read": remote_read,
        "herdr": {"read": b.panes is not None, "why": "" if b.panes is not None else b.no_herdr},
        "jira": {"read": jira_read, "why": "" if local or jira_read else why("no JIRA_EMAIL / JIRA_API_TOKEN")},
        "default_model": b.default_model,
        "rows": rows,
        "review_requests": b.reviews if remote_read else [],
        "review_requests_why": why(b.reviews_why),
        "my_prs": b.mine if remote_read else [],
        "my_prs_why": why(b.mine_why),
        "pr_errors": {} if local else {r: remote_why for r in repos} if remote_why else dict(b.pr_errors),
    }
    if skipped:  # only with autoReviewTiers and something skipped: the document is otherwise exactly as it was
        doc["bot_skipped"] = skipped
    return doc


def checkout_key(path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def ports_text(rec: dict) -> str:
    """Its ports, short: localhost:5051 for a web server, :5432 for anything else."""
    urls = rec.get("urls") or {}
    return " ".join(f"localhost:{p}" if p in urls else f":{p}" for p in rec.get("ports") or []) or "starting…"


def row_urls(row: dict) -> list[str]:
    """Every web URL what runs in the worktree serves, in RUNNING's order."""
    return [u for rec in sorted(row["running"], key=lambda r: r.get("task", ""))
            for p in rec.get("ports") or [] if (u := (rec.get("urls") or {}).get(p))]


def running_cell(row: dict) -> Text:
    """What runs in the worktree: each task with the ports it listens on."""
    if not row["running"]:
        return Text("-", style=GRAY)
    text = Text()
    for i, rec in enumerate(sorted(row["running"], key=lambda r: r.get("task", ""))):
        if i:
            text.append("  ")
        text.append(rec.get("task", "?"), style=f"bold {GREEN}")
        text.append(f" {ports_text(rec)}", style=GREEN if rec.get("ports") else GRAY)
    return text


def needs_you(row: dict) -> bool:
    """An agent blocked or done, or an open PR with failing checks or changes requested."""
    pr = row["pr"] or {}
    if row["agent_top"] in NEEDS_YOU:
        return True
    return pr.get("state") == "OPEN" and (pr.get("_checks", (0, 0, 0))[1] > 0 or pr.get("reviewDecision") == "CHANGES_REQUESTED")


def agent_cell(agent: str) -> Text:
    top = agent.split(" ")[0]
    if top not in AGENT_LOOK:
        return Text("-", style=GRAY)
    mark, style = AGENT_LOOK[top]
    return Text(f"{mark} {agent}", style=style)


def ticket_cell(row: dict, jira_ok: bool, read: bool) -> Text:
    if row["kind"] == "quick":
        return Text("quick", style=GRAY)
    if row["kind"] == "review":
        return Text("review", style=GRAY)
    if not row["ticket"]:
        return Text("-", style=GRAY)
    if row["tracker"] == "jira" and not jira_ok:
        return Text("no token", style=GRAY)
    if not read:
        return Text("…", style=GRAY)
    status = row["status"] or "?"
    style = {"in progress": BLUE, "done": GREEN, "closed": GREEN, "in review": SKY,
             "open": BLUE}.get(status.lower(), "")
    return Text(status if len(status) <= 16 else status[:15] + "…", style=style)


def pr_cell(g, row: dict, read: bool) -> Text:
    pr = row["pr"]
    if row["kind"] == "review":
        review = (pr or {}).get("review") or ""
        text = Text(f"#{pr['number']} ", style="bold")
        text.append(review.removeprefix("PR ") or ("…" if not read else "?"), style=SKY if "open" in review else GRAY)
        return text
    if not pr:
        return Text("…" if not read else "-", style=GRAY)
    text = Text(f"#{pr['number']} ", style="bold")
    state = "draft" if pr.get("isDraft") and pr["state"] == "OPEN" else pr["state"].lower()
    text.append(state, style={"open": BLUE, "draft": GRAY, "merged": PURPLE, "closed": GRAY}.get(state, ""))
    if pr["state"] == "OPEN":
        passed, failed, pending = pr.get("_checks") or g.pr_checks(pr)
        total = passed + failed + pending
        if failed:
            text.append(f" ✗ {failed}/{total}", style=RED)
        elif pending:
            text.append(f" ⋯ {passed}/{total}", style=YELLOW)
        elif total:
            text.append(f" ✓ {passed}/{total}", style=GREEN)
        decision = pr.get("reviewDecision") or ""
        if decision == "APPROVED":
            text.append(" approved", style=GREEN)
        elif decision == "CHANGES_REQUESTED":
            text.append(" changes", style=RED)
    return text


def base_cell(row: dict) -> Text:
    """↳ the branch a change was cut from (its PR goes there); an integration branch: its epic."""
    base = row["base"]
    if row.get("epic_branch"):
        return Text(f"epic {row['epic']}", style=f"bold {SKY}")
    if not base or base == "main":
        return Text("")
    return Text("↳ " + (base if len(base) <= 24 else base[:23] + "…"), style=SKY)


FOLDER_WIDTH = 40


def nest_steps(rows: list[dict]) -> list[tuple[dict, bool]]:
    """The rows with each one cut from an integration branch shown here (its
    steps and follow-ups) right under that branch's row, in their own order,
    marked nested; the rest where they were."""
    branches = {(r.get("peer", ""), r["repo"], r["branch"]) for r in rows if r["epic_branch"]}

    def under(r: dict):
        key = (r.get("peer", ""), r["repo"], r["base"])
        return key if not r["epic_branch"] and key in branches else None
    out = []
    for r in rows:
        if under(r):
            continue
        out.append((r, False))
        if (r.get("peer", ""), r["repo"], r["branch"]) in branches:
            out += [(s, True) for s in rows if under(s) == (r.get("peer", ""), r["repo"], r["branch"])]
    return out


def folder_cell(row: dict, grouped: bool, nested: bool = False) -> Text:
    """The folder's name; one outside <dev>/<repo> (an agent's own checkout in a
    temp folder, say) by the end of its path, marked: the detail pane has all of it.
    nested: under its integration branch's row, indented."""
    text = Text(("    " if nested else "  ") if grouped else "")
    if row.get("pinned"):
        text.append("★ ", style=f"bold {YELLOW}")
    if not grouped:
        text.append(row["repo"] + "/", style=GRAY)
    name = "…" + os.sep + os.sep.join(row["path"].parts[-2:]) if row["elsewhere"] else row["folder"]
    if given := row.get("name"):  # the name it was given first, then its folder
        text.append(given if len(given) <= FOLDER_WIDTH else given[:FOLDER_WIDTH - 1] + "…", style="bold")
        text.append("  ")
    if len(name) > FOLDER_WIDTH:
        name = name[:FOLDER_WIDTH - 1] + "…"
    text.append(name, style=GRAY + " strike" if row["pending"] else (GRAY if row["elsewhere"] or row.get("name") else ""))
    if row["elsewhere"]:
        text.append(" (elsewhere)", style=GRAY)
    if row["pending"]:
        text.append("  " + pending_cell(row), style=GRAY)
    return text


def pending_cell(row: dict) -> str:
    """A pending removal and what it waits on: "removal pending · held by ssh tunnel (pid 49072)"."""
    why = row.get("pending_why")
    return "removal pending" + (f" · {why}" if why else "")


def removable(row: dict, remote_read: bool) -> str:
    """"" when x (and X, for each done row) may remove the row's worktree, else
    why not: finished(), and grove made it, it is not pending, and grove tui
    does not run inside it. Never --force: that stays a deliberate command in a
    shell."""
    if row["elsewhere"] or row["kind"] == "other":
        return "grove did not make this worktree: remove it with git worktree remove"
    if row["pending"]:
        return "its removal is pending already: x on it alone closes what holds it"
    why = finished(row, remote_read)
    if why:
        return why
    return runs_inside(row)


def runs_inside(row: dict) -> str:
    """Why grove tui cannot remove the row's worktree: it runs inside it ("" when not)."""
    here = os.path.realpath(os.getcwd())
    root = os.path.realpath(row["path"])
    if here == root or here.startswith(root + os.sep):
        return "grove tui itself runs inside it: start grove tui from another folder"
    return ""


def finished(row: dict, remote_read: bool) -> str:
    """"" when nothing in the worktree is left to lose, else why not: a review
    checkout any time; a change once its PR merged and with nothing uncommitted."""
    if row["kind"] != "review":
        pr = row["pr"]
        if not remote_read:
            return "its PR is not read yet: wait a moment"
        if not pr:
            return "it has no PR: nothing has merged"
        if pr["state"] != "MERGED":
            return f"PR #{pr['number']} is {pr['state'].lower()}, not merged (grove remove --force in a shell discards unmerged work)"
    if row["git"].get("dirty"):
        return f"it has {row['git']['dirty']} uncommitted file(s)"
    return ""


# --- each row's state ---------------------------------------------------------

STALE_DAYS = 7  # config.json's "staleDays" overrides it
# The board's order within a repo: live work on top, what X wraps up at the bottom.
STATE_ORDER = {"": 0, "active": 0, "in review": 1, "parked": 2, "stale": 3, "done": 4, "reviewed": 4, "removing": 5}
STATE_LOOK = {"active": BLUE, "in review": SKY, "parked": GRAY, "stale": YELLOW, "done": PURPLE, "reviewed": PURPLE, "removing": GRAY}
FINISHED = ("done", "reviewed")  # what X removes
UNMOVED_FILE = "merged-tickets.json"  # in ~/.grove: the tickets whose PR merged, not moved to Done yet
DIMMED = FINISHED + ("parked",)


def stale_days(g) -> float:
    """config.json's "staleDays" (a positive number), else STALE_DAYS."""
    try:
        days = g.config_data().get("staleDays", STALE_DAYS)
    except Exception:  # noqa: BLE001 - a config.json grove cannot read: the board says nothing of it, grove does
        return STALE_DAYS
    return days if isinstance(days, (int, float)) and not isinstance(days, bool) and days > 0 else STALE_DAYS


def done_on_merge(g) -> str:
    """config.json's "doneOnMerge": what a merge of mine does to its Jira ticket.
    "ask" (the default, as for anything unknown): a dialog on the board;
    "auto": moved to Done on its own unless Board.ticket_doubts has a reason
    not to; "off" (or false): nothing, until X."""
    try:
        v = g.config_data().get("doneOnMerge", "ask")
    except Exception:  # noqa: BLE001 - a config.json grove cannot read: the default
        return "ask"
    v = "off" if v is False else v.strip().lower() if isinstance(v, str) else "ask"
    return v if v in ("auto", "off") else "ask"


def work_left(gs: dict, pr: dict | None) -> str:
    """What a worktree whose PR merged holds that the merge does not: "" for
    nothing. tree_git's unpushed alone does not say: once the merged branch is
    deleted on GitHub it counts from main, where a squash merge left none of
    the branch's commits; so its last commit is compared with the PR's."""
    left = []
    if n := gs.get("dirty"):
        left.append(f"{n} uncommitted file{'s' if n != 1 else ''}")
    head = (pr or {}).get("headRefOid") or ""
    if gs.get("unpushed") and not (gs.get("sha") and head.startswith(gs["sha"])):
        left.append(f"a last commit that is not the one PR #{(pr or {}).get('number')} merged (not pushed?)")
    return " and ".join(left)


def wrap_rows(b: Board, rows: list[dict]) -> list[dict]:
    """The wrap-up screen's rows: each change here whose PR merged, each review
    that is over, and each ticket whose PR merged with no worktree here. Each:
    row (None without a worktree), ticket (its Jira key when it is still to
    move, else ""), pr, name, reasons (why it starts unticked), keep (its
    worktree stays: there is something in it to lose, or grove cannot remove
    it; ticked, only its ticket moves), does (what ticking it does) and can
    (there is something to do)."""
    g, out, listed = b.g, [], set()
    to_done = f"→ {g.STATUS['done']}" + ("" if b.hdr else " (by the launcher's claude)")
    for row in rows:
        review, pr = row["kind"] == "review", row["pr"] or {}
        key = b.keys.get((row["repo"], row["path"])) if row["ticket"] else None  # a review's is its PR, not a ticket
        if row["pending"]:
            listed.add(key)  # its removal was asked for, and moved its ticket then
            continue
        if not (row["state"] == "reviewed" if review else pr.get("state") == "MERGED"):
            continue
        listed.add(key)
        owed = bool(key) and not b.settled(key)
        jira = owed and row["tracker"] == "jira"
        if left := work_left(row["git"], pr):
            keep = f"{row['path'].name} has {left}"
        elif not row["git"]:
            keep = "its git state is not read yet"
        elif row["agent_top"] in ("working", "blocked"):
            keep = f"its agent is {row['agent_top']}"
        else:
            keep = removable(row, True)
        does = [f"{row['ticket']} {to_done}"] if jira else []
        if not keep:
            does += [f"issue {row['ticket']} closed"] if owed and not jira else []
            does += ["workspace closed"] if row["workspace"] else []
            does += ["worktree removed"] if review else ["worktree and branch removed", "main pulled"]
        elif does:
            does.append("the worktree stays")
        reasons = list(dict.fromkeys((b.ticket_doubts(key) if owed else []) + ([keep] if keep else [])))
        out.append({"id": row["id"], "row": row, "ticket": row["ticket"] if jira else "", "pr": pr,
                    "name": f"{row['repo']}/{row['path'].name}", "reasons": reasons, "keep": bool(keep), "does": does, "can": bool(does)})
    for k, pr in b.unmoved.items():
        key = ("jira", "", k)
        if key not in listed and not b.settled(key):
            out.append({"id": f"ticket\0{k}", "row": None, "ticket": k, "pr": pr, "name": k, "reasons": b.ticket_doubts(key),
                        "keep": True, "does": [f"{k} {to_done}"], "can": True})
    return out


def touched(row: dict) -> float | None:
    """When the worktree last changed: its last commit or its newest uncommitted file."""
    times = [t for t in (row["git"].get("committed"), row["git"].get("touched")) if t]
    return max(times) if times else None


def row_state(row: dict, remote_read: bool, days: float, now: float) -> str:
    """What the row is, the first that fits:
    removing   its removal is pending;
    active     an agent working or blocked in it;
    reviewed   a review checkout whose PR merged or closed;
    done       a change finished (PR merged, nothing uncommitted);
    in review  its PR is open (or a draft), nothing uncommitted or unpushed;
    parked     no herdr workspace or pane is open in it (c closes one; Enter
               opens it again), only once herdr is read: in review, or with no
               open PR and changed too lately to be stale (an epic's branch stays
               active: its steps are listed under it);
    stale      no open PR and nothing changed (commit or uncommitted file) for
               `days`; or its PR closed unmerged and nothing is in hand;
    active     anything else: uncommitted or unpushed work, started lately.
    Commits or edits its open PR lacks keep it active, window or not: that PR waits on them.
    "" while what decides it is not read yet."""
    if row["pending"]:
        return "removing"
    busy = row["agent_top"] in ("working", "blocked")
    gs, pr = row["git"], row["pr"] or {}
    if row["kind"] == "review":
        review = pr.get("review") or ""
        if busy:
            return "active"
        if review.startswith(("PR merged", "PR closed")):
            return "reviewed"
        return "in review" if review.startswith(("PR open", "PR draft")) else ""
    if busy:
        return "active"
    if not gs:
        return ""
    working = bool(gs.get("dirty") or gs.get("unpushed"))
    shut = bool(row.get("herdr_read")) and row["where"] == "-"
    if not remote_read:
        return "active" if working else ""
    if not finished(row, True):
        return "done"
    if pr.get("state") == "OPEN":
        if working:
            return "active"
        return "parked" if shut else "in review"
    last = touched(row)
    if last and now - last > days * 86400:
        return "stale"  # forgotten edits too: nothing changed, commit or file, in `days`
    if pr.get("state") == "CLOSED" and not working:
        return "stale"
    return "parked" if shut and not row.get("epic_branch") else "active"


def state_cell(row: dict, read: bool, now: float) -> Text:
    state = row["state"]
    if not state:
        return Text("…" if not read else "-", style=GRAY)
    text = Text(state, style=STATE_LOOK.get(state, ""))
    last = touched(row)
    if state == "stale" and last:
        text.append(f" {ago(now - last)}", style=GRAY)
    if state in ("in review", "parked") and (flag := nudge_flag(row.get("mine"))):
        text.append(" ")
        text.append_text(flag)
    if row.get("decide"):
        text.append(" to decide", style=f"bold {YELLOW}")
    return text


def nudge_flag(pr: dict | None) -> Text | None:
    """"waiting 3d" (working days with no review, past reviewNudgeDays) or
    "nudged 1d ago" (a reminder sent, the clock running again); None otherwise."""
    if not pr:
        return None
    if pr.get("overdue"):
        return Text(f"waiting {int(pr['waiting_days'])}d", style=f"bold {YELLOW}")
    if pr.get("nudge_ago") is not None and not pr.get("reviewed_at", "") > pr.get("nudged", ""):
        return Text(f"nudged {int(pr['nudge_ago'])}d ago", style=GRAY)
    return None


# --- which model each claude runs, from its session's transcript ----------------

SESSION_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
MODEL_RE = re.compile(r"^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(\[1m\])?$")
SWITCH_RE = re.compile(r"^<local-command-stdout>Set model to `([^`]+)`")
SHOWN_RE = re.compile(r"^(Fable|Opus|Sonnet|Haiku) (\d+(?:\.\d+)?)( \(1M context\))?$")
TAIL = 256 * 1024  # bytes of a transcript read from its end


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def short_model(model: str) -> str:
    """claude-opus-5-5 as opus-5.5; an id of another shape as itself, cut short.
    Never a guess: what the transcript says, shortened."""
    m = MODEL_RE.match(model)
    if m:
        return f"{m.group(1)}-{m.group(2)}" + (f".{m.group(3)}" if m.group(3) else "") + ("[1m]" if m.group(4) else "")
    return model if len(model) <= 16 else model[:15] + "…"


def tokens(n: int) -> str:
    return f"{n}" if n < 1000 else f"{n / 1000:.0f}k" if n < 999_500 else f"{n / 1_000_000:.1f}M"


class Sessions:
    """Each claude session's model and context size, read from the end of its
    transcript (<claude home>/projects/<folder>/<session id>.jsonl), found by the
    session id herdr reports for its pane: the model of its last reply, or of a
    /model switch made after that reply; the context, the tokens that reply was
    sent. Read again only when the file changes. None, never a guess, whenever
    any of it is missing: no id, no file, no reply in its last TAIL bytes."""

    def __init__(self, home: Path | None = None, extra: list[Path] | None = None):
        self.home = home
        self.extra = list(extra or [])  # more Claude Code folders to look in: config.json's accounts'
        self.paths: dict[str, Path] = {}
        self.seen: dict[str, tuple[tuple, dict | None]] = {}
        self.modes: dict[str, tuple[tuple, str | None, float]] = {}

    def find(self, session: str) -> Path | None:
        path = self.paths.get(session)
        if path and path.is_file():
            return path
        homes = [self.home or claude_home(), *self.extra]
        path = next((p for h in homes for p in (h / "projects").glob(f"*/{session}.jsonl") if p.is_file()), None)
        if path:
            self.paths[session] = path
        return path

    def read(self, session: str | None) -> dict | None:
        """{"model": "opus-5.5", "id": "claude-opus-5-5", "context": 92000 or None}, or None."""
        if not session or not SESSION_RE.match(session):
            return None
        try:
            path = self.find(session)
            if not path:
                return None
            st = path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
            if session in self.seen and self.seen[session][0] == stamp:
                return self.seen[session][1]
            with path.open("rb") as f:
                f.seek(max(0, st.st_size - TAIL))
                tail = f.read()
        except OSError:
            return None
        found = parse_tail(tail, st.st_size > TAIL)
        self.seen[session] = (stamp, found)
        self.modes[session] = (stamp, parse_mode(tail), st.st_mtime)
        return found

    def mode(self, session: str | None) -> tuple[str, float] | None:
        """(the claude's permission mode, as its transcript last records it, the
        transcript's mtime), or None when it records none yet."""
        if not session or not SESSION_RE.match(session):
            return None
        path = self.find(session)
        try:
            st = path.stat() if path else None
        except OSError:
            return None
        if st is None:
            return None
        if (st.st_mtime_ns, st.st_size) != (self.modes.get(session) or ((),))[0]:
            self.seen.pop(session, None)
            self.read(session)
        got = self.modes.get(session)
        return (got[1], got[2]) if got and got[1] else None


def parse_mode(tail: bytes) -> str | None:
    """The newest permission mode a transcript's last bytes record (Claude Code
    writes {"type": "permission-mode", "permissionMode": ...} lines, and a
    "permissionMode" on each prompt): "auto", "acceptEdits", ..., or None."""
    import re
    found = re.findall(rb'"permissionMode"\s*:\s*"([A-Za-z]+)"', tail)
    return found[-1].decode() if found else None


def parse_tail(tail: bytes, cut: bool) -> dict | None:
    """The newest model in a transcript's last bytes (cut: its first line is
    partial); see Sessions."""
    import json
    lines = tail.decode("utf-8", "replace").splitlines()
    if cut:
        lines = lines[1:]
    switched = None
    for line in reversed(lines):
        if '"assistant"' not in line and "Set model to" not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain"):
            continue
        message = entry.get("message") or {}
        if entry.get("type") == "user" and switched is None and isinstance(message.get("content"), str):
            m = SWITCH_RE.match(message["content"])
            if m:
                switched = m.group(1)
            continue
        if entry.get("type") != "assistant" or not isinstance(message, dict):
            continue
        model = message.get("model")
        if not isinstance(model, str) or not model or model.startswith("<"):
            return None  # an error placeholder (<synthetic>): no model to show
        usage = message.get("usage") or {}
        sent = [usage.get(k) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
        context = sum(n for n in sent if isinstance(n, int)) or None
        if switched:
            m = SHOWN_RE.match(switched)
            if not m:
                return {"model": switched if len(switched) <= 16 else switched[:15] + "…", "id": switched, "context": context}
            shown = f"{m.group(1).lower()}-{m.group(2)}" + ("[1m]" if m.group(3) else "")
            return {"model": shown, "id": switched, "context": context}
        return {"model": short_model(model), "id": model, "context": context}
    return None


def off_default(found: dict, default: str | None) -> bool:
    """The claude runs something other than the default new ones get: its id is
    not the default, and its family (opus of opus-5.5) is not the default alias."""
    return bool(default) and found["id"] != default and found["model"].split("-")[0] != default.lower()


def model_cell(row: dict, default: str | None = None) -> Text:
    models = row["models"]
    if not models:
        # Another agent (OpenCode, Antigravity): its model is not read, its kind is shown.
        others = [k for k in row.get("agents") or [] if k != "claude"]
        return Text(", ".join(others) or "-", style=GRAY)
    text = Text()
    for name in dict.fromkeys(m["model"] for m in models):
        if text:
            text.append(", ")
        found = next(m for m in models if m["model"] == name)
        text.append(name, style=f"bold {SKY}" if off_default(found, default) else "")
    if len(models) == 1 and models[0]["context"]:
        text.append(f" {tokens(models[0]['context'])}", style=GRAY)
    return text


# --- talking to claude through herdr ------------------------------------------

def herdr_snapshot_panes(g) -> list[dict]:
    """Every pane but a helper's, from one herdr call: pane_id, workspace_id, agent, agent_status, cwd."""
    snap = g.herdr_snapshot()
    helpers = {t.get("tab_id") for t in snap.get("tabs", []) if g.helper_folder(t.get("label"))}
    return [p for p in snap.get("panes", []) if p.get("tab_id") not in helpers]


def agent_pane_in(g, workspace_id: str) -> dict | None:
    return next((p for p in herdr_snapshot_panes(g) if p.get("workspace_id") == workspace_id and p.get("agent")), None)


def launcher_pane(g) -> dict | None:
    """The launcher: a claude whose pane started in <dev> or a repo's main
    folder (dev/CLAUDE.md, "The launcher tab"); an idle one first."""
    dev = os.path.realpath(g.DEV_ROOT)

    def is_launcher(p: dict) -> bool:
        cwd = os.path.realpath(p.get("cwd") or "")
        return bool(p.get("agent")) and (cwd == dev or (os.path.dirname(os.path.dirname(cwd)) == dev and os.path.basename(cwd) == "main"))
    panes = [p for p in herdr_snapshot_panes(g) if is_launcher(p)]
    panes.sort(key=lambda p: p.get("agent_status") not in READY)
    return panes[0] if panes else None


def open_launcher(g) -> str:
    """A herdr workspace "launcher" in <dev> with claude in it; its workspace id."""
    made = g.herdr("workspace", "create", "--cwd", str(g.DEV_ROOT), "--label", "launcher", "--no-focus")
    taken = {a.get("name") for a in g.herdr("agent", "list")["agents"]}
    try:
        g.herdr("agent", "start", g.agent_name("launcher", taken), "--kind", "claude", "--pane", made["root_pane"]["pane_id"], timeout=60)
    except g.HerdrError as e:
        if e.code != "agent_not_ready":
            raise
    return made["workspace"]["workspace_id"]


def send_prompt(g, pane_id: str, text: str) -> None:
    g.herdr("pane", "send-text", pane_id, text)
    g.herdr("pane", "send-keys", pane_id, "Enter")


def write_brief(g, name: str, text: str) -> Path:
    path = g.STATE_DIR / "briefs" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")
    return path


def auto_review_brief(repo: str, pr: dict) -> str:
    """What the claude in a review checkout autoReview made is asked to do."""
    who = pr.get("author") or "A teammate"
    return (f"{who} asked for my review of {repo} PR #{pr['number']}, \"{pr['title']}\" ({pr['url']}). "
            f"grove tui checked it out on its own: autoReview is on for {repo}.\n\n"
            "Run /review-pr on it as a second look (the skill's \"A second look\" section): the author reviewed it "
            "before asking, so be a little critical, but do not redo their work.\n\n"
            "If you reviewed this PR here before, the author has pushed since: look at what changed since your last look "
            "first, then the PR as a whole.\n\n"
            "End with the verdict and the paste-ready comment, and ask me whether to post it as an approval, a request "
            "for changes or a comment. Post nothing until I say which.")


REVIEW_KINDS = ("changes requested", "approved", "comments")  # a review hand-off's kinds, the strongest first


def review_to_answer(change: dict) -> bool:
    """A change on my PR that a claude has something to do about: changes
    requested, new comments, or an approval that came with some (n); a bare
    approval has nothing to answer."""
    return change["what"] in ("changes requested", "comments") or (change["what"] == "approved" and change["n"] > 0)


def review_brief(repo: str, pr: dict, change: dict, mode: bool | str = True, reopened: bool = False) -> str:
    """What the claude in a PR's worktree is asked to do when a review on it has
    something to answer (review_to_answer), by its kind: changes requested are
    addressed; an approval's or a comment's points are taken where cheap and
    right. mode: review_handoff's; "reply" lets it push and reply on GitHub,
    otherwise it reports and waits. reopened: its workspace was parked."""
    slug, n, what = pr["repo"], pr["number"], change["what"]
    by, k = change.get("by") or "A reviewer", change.get("n") or 0
    said = f"{k} comment{'s' if k != 1 else ''}"
    head = {"changes requested": f"{by} requested changes on my PR",
            "approved": f"{by} approved my PR, with {said} to answer, on",
            "comments": f"{k} new comment{'s' if k != 1 else ''} on my PR" if k else "New comments on my PR"}[what]
    where = ("grove tui reopened this workspace for it: the worktree was parked while the PR waited on review." if reopened
             else "grove tui handed it to you here, in the PR's worktree.")
    if what == "changes requested":
        act = ("2. Address each point here in the worktree: change the code where the reviewer is right; where you think "
               "they are not, say why instead of changing it.\n")
    else:
        act = ("2. " + ("The PR is approved: nothing here blocks the merge" if what == "approved"
                        else "These are comments, not a request for changes")
               + ". Take each optional nit or suggestion that is cheap and right, here in the worktree, and for the rest "
               "say why not. Answer any question.\n")
    if mode == "reply":
        last = ("4. Once the tests pass, push your commits and reply on GitHub to each comment, saying what changed or why "
                f"not: an inline one in its thread (`gh api repos/{slug}/pulls/{n}/comments/<id>/replies -f body=...`), "
                f"the rest with `gh pr comment {n} --repo {slug}`. Then report back what you did.\n\n"
                "config.json's autoAddress is \"reply\", so pushing and replying are yours; merging, re-requesting review "
                "and moving the ticket are not. If a test fails or a point needs my call, push nothing and ask.")
    else:
        last = ("4. Report back: what each comment asked, what you changed or why not, how the tests went, and a draft reply "
                "per comment, ready for me to post.\n\n"
                "Commit here if it helps, but push nothing, reply to nothing on GitHub and move no ticket until I say so.")
    return (f"{head} {slug} #{n}, \"{pr['title']}\" ({pr['url']}). {where}\n\n"
            f"1. Read the review: `gh pr view {n} --repo {slug} --comments` and the inline comments, "
            f"`gh api repos/{slug}/pulls/{n}/comments`, the latest first.\n"
            + act
            + "3. Run the tests, and whatever else this repo's CLAUDE.md asks before a PR.\n" + last)


def brief_prompt(path: Path) -> str:
    return f"Read your brief at {path} and follow it."


def review_handoff(g) -> bool | str:
    """config.json's "autoAddress": whether a review on my PR with something to
    answer is handed to its worktree's claude (its workspace reopened if parked).
    True (the default): it addresses the points and reports, pushing and
    replying nothing; "reply": it also pushes and replies on GitHub; false: off,
    only the toast."""
    try:
        v = g.config_data().get("autoAddress", True)
    except Exception:  # noqa: BLE001 - a config.json grove cannot read: the default
        return True
    if v is False or v == 0 or (isinstance(v, str) and v.strip().lower() in ("false", "off", "no")):
        return False
    return "reply" if isinstance(v, str) and v.strip().lower() == "reply" else True


def open_url(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001 - no browser here: the caller shows the link instead
        return False


def last_line(out: str) -> str:
    """A command's last line that says something: its error, when it failed."""
    return next((l.strip() for l in reversed(out.splitlines()) if l.strip()), "")


def grove_argv(g, args: list[str]) -> list[str]:
    """grove <args>, run by this Python from the grove.py this TUI was given."""
    return [sys.executable, str(Path(g.__file__).resolve()), *args]


# --- my PRs -----------------------------------------------------------------------

def iso_epoch(stamp: str) -> float | None:
    """GitHub's 2026-11-22T18:47:55Z as epoch seconds (None when blank or unreadable)."""
    try:
        return float(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return None


def waiting(prs: list[dict]) -> list[dict]:
    """My PRs that wait on a review: open, not a draft, neither approved nor sent back."""
    return [p for p in prs if not p["isDraft"] and p["review"] not in ("approved", "changes requested")]


def mine_count(prs: list[dict]) -> Text:
    """The header's: "3 waiting on review, 1 approved, 1 changes requested (P)"."""
    text = Text()
    n = len(waiting(prs))
    text.append(f"{n} waiting on review", style=SKY if n else GRAY)
    for state, style in (("approved", GREEN), ("changes requested", f"bold {RED}")):
        if k := sum(1 for p in prs if p["review"] == state):
            text.append(f", {k} {state}", style=style)
    if k := sum(1 for p in prs if p.get("overdue")):
        text.append(f", {k} waiting too long", style=f"bold {YELLOW}")
    if prs:
        text.append(" (P)", style=GRAY)
    return text


def mine_order(prs: list[dict]) -> list[dict]:
    """Changes requested and failing checks first, then the longest waiting; drafts last."""
    return sorted(prs, key=lambda p: (p["isDraft"], p["review"] != "changes requested", not p["failing"], p["ready"]))


def mine_cells(g, pr: dict, ticket: str, status: str, folder: str, now: float) -> tuple[Text, ...]:
    """One PR's row in the P list: PR, title, waiting, asked, review, checks, last activity, ticket, worktree."""
    ready = iso_epoch(pr["ready"])
    since = Text(ago(now - ready) if ready else "-")
    if pr["isDraft"]:
        since = Text("draft", style=GRAY)
    elif flag := nudge_flag(pr):
        since.append(" · ")
        since.append_text(flag)
    review = Text(pr["review"], style={"approved": GREEN, "changes requested": f"bold {RED}", "commented": SKY}.get(pr["review"], GRAY))
    if pr["review_by"]:
        review.append(f" {pr['review_by']}", style=GRAY)
    passed, failed, pending = g.pr_checks(pr)
    total = passed + failed + pending
    checks = (Text(f"✗ {failed}/{total}", style=RED) if failed else Text(f"⋯ {passed}/{total}", style=YELLOW) if pending
              else Text(f"✓ {passed}/{total}", style=GREEN) if total else Text("-", style=GRAY))
    updated = iso_epoch(pr["updated"])
    title = pr["title"] if len(pr["title"]) <= 48 else pr["title"][:47] + "…"
    tk = Text(ticket, style="bold") if ticket else Text("-", style=GRAY)
    if ticket and status:
        tk.append(" " + (status if len(status) <= 18 else status[:17] + "…"), style=GRAY)
    return (Text(f"{pr['repo'].rsplit('/', 1)[-1]} #{pr['number']}", style="bold"), Text(title), since,
            Text(", ".join(pr["reviewers"]) or "-", style="" if pr["reviewers"] else GRAY), review, checks,
            Text(ago(now - updated) if updated else "-", style=GRAY), tk,
            Text(folder or "no worktree", style="" if folder else GRAY))


TITLE_KEY_RE = re.compile(r"^([A-Z][A-Z0-9]+-[0-9]+)\b")


def merged_tickets(g, here: dict[str, str], changes: list[dict]) -> list[tuple[str, dict]]:
    """(Jira key, pr) of each merged PR among changes whose branch names a Jira
    ticket (branch_ticket; a record from before branches were kept: its
    title's leading key), each key once."""
    out: dict[str, dict] = {}
    for c in changes:
        if c["what"] != "merged":
            continue
        pr = c["pr"]
        repo = here.get(pr["repo"].lower()) or pr["repo"].rsplit("/", 1)[-1]
        if pr.get("branch"):
            k = g.branch_ticket(repo, pr["branch"])
        else:
            m = TITLE_KEY_RE.match(pr.get("title") or "")
            k = ("jira", "", m.group(1)) if m else None
        if k and k[0] == "jira" and k[2] not in out:
            out[k[2]] = pr
    return list(out.items())


CHANGE_SAYS = {  # what: (title, herdr sound)
    "approved": ("PR approved", "done"),
    "changes requested": ("Changes requested", "request"),
    "comments": ("New comments", "request"),
    "checks failing": ("Checks failing", "request"),
    "waiting too long": ("Waiting on review", "request"),
    "merged": ("PR merged", "done"),
    "closed": ("PR closed unmerged", "request"),
}


def change_text(change: dict, done_mode: str = "ask") -> tuple[str, str]:
    """(title, body) of the notice for one change on my PRs (done_mode: done_on_merge's)."""
    pr, what = change["pr"], change["what"]
    where = f"{pr['repo'].rsplit('/', 1)[-1]} #{pr['number']}"
    body = pr["title"]
    if what in ("approved", "changes requested"):
        body += f" ({change['by']})" if change["by"] else ""
        body += f" · {change['n']} comment{'s' if change['n'] != 1 else ''}" if change["n"] else ""
    elif what == "comments":
        body = f"{change['n']} new on: {body}"
    elif what == "checks failing":
        body += f" ({change['n']} failing)"
    elif what == "waiting too long":
        body += (f" · {change['n']} working day{'s' if change['n'] != 1 else ''}, no review"
                 + (f" from {change['by']} · u nudges" if change["by"] else " · no reviewer asked"))
    elif what == "merged":
        # auto: a toast of its own says the ticket moved, or the board that it waits.
        body += {"ask": " · its ticket to Done? (asked on the board)", "off": " · X wraps it up"}.get(done_mode, "")
    return f"{CHANGE_SAYS[what][0]}: {where}", body


class MyPrs(ModalScreen):
    """P: my open PRs as a table; Enter picks one (("pick", url)), u nudges its
    reviewers (("nudge", url)), Esc goes back (None)."""
    BINDINGS = [Binding("escape", "back", "back"), Binding("u", "nudge", "nudge")]

    def __init__(self, title: str, note: Text, rows: list[tuple[str, tuple[Text, ...]]]):
        super().__init__()
        self.title_text, self.note, self.rows = title, note, rows

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog full"):
            yield Static(Text(self.title_text, style=f"bold {BLUE}"), classes="title")
            yield Static(self.note, classes="note")
            yield DataTable(id="mine", cursor_type="row", zebra_stripes=False)
            yield Static(Text("↑↓ move · Enter pick · u nudge its reviewers · Esc back", style=GRAY), classes="keys")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for label in ("PR", "TITLE", "WAITING", "ASKED", "REVIEW", "CHECKS", "ACTIVITY", "TICKET", "WORKTREE"):
            table.add_column(label)
        for url, cells in self.rows:
            table.add_row(*cells, key=url)
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        self.dismiss(("pick", event.row_key.value) if event.row_key else None)

    def action_nudge(self) -> None:
        table = self.query_one(DataTable)
        if table.cursor_row is not None and table.row_count:
            self.dismiss(("nudge", table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value))

    def action_back(self) -> None:
        self.dismiss(None)


class WrapUp(ModalScreen):
    """X: everything finished (wrap_rows), the plain ones ticked; Space (or a
    click) ticks or unticks, Enter takes the ticked ones (their ids), Esc goes
    back (None)."""
    # Enter before the table gets it: there, a click on the row under the cursor selects too, and must not start it all.
    BINDINGS = [Binding("escape", "back", "back"), Binding("space", "tick", "tick"), Binding("enter", "go", "go", priority=True)]

    def __init__(self, rows: list[dict]):
        super().__init__()
        self.rows = {w["id"]: w for w in rows}
        self.ticked = {w["id"] for w in rows if w["can"] and not w["reasons"]}

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog full"):
            yield Static("", classes="title")
            yield Static(Text("One after another, as x does (grove remove, never --force). One still held open is left as it is: "
                              "x it alone to close what holds it.", style=GRAY), classes="note")
            yield DataTable(id="wrap", cursor_type="row", zebra_stripes=False)
            yield Static("", id="wrap-detail")
            yield Static(Text("↑↓ move · Space tick or untick · Enter do what is ticked · Esc back", style=GRAY), classes="keys")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for label, key in (("", "tick"), ("WHAT", "what"), ("PR", "pr"), ("WHAT HAPPENS", "does")):
            table.add_column(label, key=key)
        for w in self.rows.values():
            repo = w["row"]["repo"] if w["row"] else w["pr"]["repo"].rsplit("/", 1)[-1]
            table.add_row(self.box(w), Text(w["name"], style="bold"), Text(f"{repo} #{w['pr']['number']}"), self.says(w), key=w["id"])
        self.show_title()
        table.focus()

    def box(self, w: dict) -> Text:
        if not w["can"]:
            return Text(" - ", style=GRAY)
        return Text("[x]", style=f"bold {GREEN}") if w["id"] in self.ticked else Text("[ ]", style=GRAY)

    def says(self, w: dict) -> Text:
        """Why it starts unticked, then what ticking it does."""
        text = Text("; ".join(w["reasons"]), style=YELLOW if w["reasons"] else "")
        if w["does"]:
            text.append(("  ·  if ticked: " if w["reasons"] else "") + ", ".join(w["does"]), style=GRAY if w["reasons"] else "")
        return text

    def show_title(self) -> None:
        self.query_one(".title", Static).update(Text(f"Wrap up · {len(self.ticked)} of {len(self.rows)} ticked", style=f"bold {BLUE}"))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        """The whole of a row the table cuts short."""
        event.stop()
        if w := self.rows.get(event.row_key.value if event.row_key else ""):
            detail = Text(f"“{w['pr']['title']}”\n" if w["pr"].get("title") else "")
            self.query_one("#wrap-detail", Static).update(detail.append_text(self.says(w)))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        self.action_tick()

    def action_tick(self) -> None:
        table = self.query_one(DataTable)
        w = self.rows[table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value]
        if not w["can"]:
            self.app.notify(f"{w['name']}: nothing X can do: {'; '.join(w['reasons'])}.", severity="warning")
            return
        self.ticked ^= {w["id"]}
        table.update_cell(w["id"], "tick", self.box(w))
        self.show_title()

    def action_go(self) -> None:
        if not self.ticked:
            self.app.notify("Nothing is ticked: Space ticks a row, Esc goes back.", severity="warning")
            return
        self.dismiss([i for i in self.rows if i in self.ticked])

    def action_back(self) -> None:
        self.dismiss(None)


# --- dialogs --------------------------------------------------------------------

class Choose(ModalScreen):
    """A pick from a list of (value, label, hint); Enter picks, Esc goes back (None)."""
    BINDINGS = [Binding("escape", "back", "back")]

    def __init__(self, title: str, options: list[tuple[str, str, str]], note: str = "", start: str | None = None):
        super().__init__()
        self.title_text, self.options, self.note, self.start = title, options, note, start

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(Text(self.title_text, style=f"bold {BLUE}"), classes="title")
            if self.note:
                yield Static(Text(self.note, style=GRAY), classes="note")
            items = []
            for value, label, hint in self.options:
                t = Text(label, style="bold")
                if hint:
                    t.append(f"   {hint}", style=GRAY)
                items.append(Option(t, id=value))
            yield OptionList(*items)
            yield Static(Text("↑↓ move · Enter pick · Esc back", style=GRAY), classes="keys")

    def on_mount(self) -> None:
        ol = self.query_one(OptionList)
        values = [o[0] for o in self.options]
        ol.highlighted = values.index(self.start) if self.start in values else 0
        ol.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_back(self) -> None:
        self.dismiss(None)


class Ask(ModalScreen):
    """One line of text; Enter takes it (once check(value) says "" for fine), Esc goes back (None)."""
    BINDINGS = [Binding("escape", "back", "back")]

    def __init__(self, title: str, note: str = "", default: str = "", check=None, placeholder: str = ""):
        super().__init__()
        self.title_text, self.note, self.default, self.check, self.placeholder = title, note, default, check, placeholder

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(Text(self.title_text, style=f"bold {BLUE}"), classes="title")
            if self.note:
                yield Static(Text(self.note, style=GRAY), classes="note")
            yield Input(value=self.default, placeholder=self.placeholder)
            yield Static("", classes="error")
            yield Static(Text("Enter take it · Esc back", style=GRAY), classes="keys")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        value = event.value.strip()
        why = self.check(value) if self.check else ("" if value else "give a value")
        if why:
            self.query_one(".error", Static).update(Text(why, style=RED))
            return
        self.dismiss(value)

    def action_back(self) -> None:
        self.dismiss(None)


class Write(ModalScreen):
    """Some lines of text (a brief, a description). Tab to Done or Skip; Esc goes back (None)."""
    BINDINGS = [Binding("escape", "back", "back")]

    def __init__(self, title: str, note: str = "", text: str = "", skip: str = "Skip", done: str = "Done"):
        super().__init__()
        self.title_text, self.note, self.text, self.skip, self.done = title, note, text, skip, done

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Static(Text(self.title_text, style=f"bold {BLUE}"), classes="title")
            if self.note:
                yield Static(Text(self.note, style=GRAY), classes="note")
            yield TextArea(self.text, id="text")
            with Horizontal(classes="buttons"):
                yield Button(self.done, id="done", variant="primary")
                yield Button(self.skip, id="skip")
            yield Static(Text("Tab to the buttons · Enter on one · Esc back", style=GRAY), classes="keys")

    def on_mount(self) -> None:
        self.query_one(TextArea).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(self.query_one(TextArea).text.strip() if event.button.id == "done" else "")

    def action_back(self) -> None:
        self.dismiss(None)


class Confirm(ModalScreen):
    """What is about to happen; y or Enter goes ahead (True), n or Esc does not (False)."""
    BINDINGS = [Binding("y", "yes", "yes"), Binding("n", "no", "no"), Binding("escape", "no", "no")]

    def __init__(self, title: str, lines: list[str], yes: str = "Go ahead"):
        super().__init__()
        self.title_text, self.lines, self.yes = title, lines, yes

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Static(Text(self.title_text, style=f"bold {BLUE}"), classes="title")
            body = Text()
            for i, line in enumerate(self.lines):
                body.append(("\n" if i else "") + line, style=YELLOW if line.startswith("!") else "")
            yield Static(body, classes="note")
            with Horizontal(classes="buttons"):
                yield Button(f"{self.yes} (y)", id="yes", variant="primary")
                yield Button("Cancel (n)", id="no")

    def on_mount(self) -> None:
        self.query_one("#yes", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


def board_help(classic: bool) -> str:
    """BOARD_HELP; the classic board binds no S, L, T, F, * or N, so their lines are left out."""
    return "\n".join(l for l in BOARD_HELP.splitlines() if not re.match(r"^([SLTF]|\* / N)\s{2,}", l)) + "\n" if classic else BOARD_HELP


def keys_help(screen_cls) -> str:
    """The KEYS block of ?: every binding of the screen as it is bound, so help cannot drift from the keys."""
    names = {"asterisk": "*", "slash": "/", "question_mark": "?", "full_stop": ".", "escape": "Esc", "enter": "Enter", "space": "space", "tab": "Tab"}
    seen, lines = set(), []
    for b in screen_cls.BINDINGS:
        if b.description and (b.key, b.description) not in seen:
            seen.add((b.key, b.description))
            lines.append(f"{names.get(b.key, b.key):<10}  {b.description}" + ("" if b.show else "   (not in the footer)"))
    return "KEYS (the footer shows the first six: space lists what applies to the row)\n" + "\n".join(lines) + "\n\n"


async def run_menu(screen, title: str, items: list[tuple[str, str, str]], note: str) -> None:
    pick = await screen.app.ask(Choose(title, list(items), note))
    if pick:
        await screen.run_action(pick)


# --- the board ------------------------------------------------------------------

BOARD_HELP = """\
n           new work: a ticket, a new ticket (Claude creates it), a quick change, a review
Enter       go to the worktree's herdr workspace, or open one with claude
o / t       open its PR / its ticket in the browser
f           finish: /finish-ticket, typed into its idle claude
m           model: switch its claude's model (/model, typed into it once idle), or the default new claudes start on
S           switch: carry its session to another agent or account (grove switch; inside herdr)
L           switch every limited session (agent out of usage) to another agent (grove switch --limited)
T           timeline: its moves between agents and accounts, in the log
* / N       pin it (★), or unpin it; give its agent a name (empty takes it away): shared with the phone app
c           park it: close its herdr workspace while its PR waits on review (in review, its claude idle); Enter reopens it
u           nudge: a reminder for its PR's reviewers, drafted as a PR comment for you to edit and post (or not)
x           remove it: merged and clean only (a review: any time); on a removal pending, close what holds it
X           wrap up: everything finished on one screen, ticked: its ticket to Done, its workspace closed, its worktree
            removed, main pulled; Enter does it all. One with something against it (another PR of its ticket open,
            uncommitted files, commits not pushed) is listed unticked, with why; Space ticks or unticks
v           serve: start the app (grove serve) in a "serve" tab of its herdr workspace; on one running, stop it
w           open the web server it runs in the browser (the first, if several); a click on a link in the pane does too
p           repos: on or off here, rules, add a repo, up to date?
/           filter; Enter keeps it, Esc clears it
a           only what needs you: an agent blocked or done, failing checks, changes requested
R           the PRs asking for your review, every repo: open one in the browser, or check it out
            (a repo with autoReview, inside herdr: a new one is checked out and its claude reviews it on its own)
B           the PRs grove's review bot skipped or light-reviewed (autoReviewTiers repos): Run full review, or open one
P           my open PRs, every repo: waiting how long, asked whom, reviewed?, checks, ticket; go to its worktree or open it
            (approved, changes requested, new comments, checks failing, merged, closed: a toast; inside herdr, a review
            with something to answer goes to its worktree's claude, a parked one's workspace reopened (autoAddress);
            merged: config.json's doneOnMerge, here "{done}": ask (move its ticket to Done now? its worktree left for
            X), auto (the ticket moves on its own; with something against it, it waits: "to decide") or off (until X);
            waiting {nudge} working days with no review: flagged "waiting Nd", a toast once; u nudges)
e           its epic, live: on an integration branch or a step cut from one (grove epic); Enter there starts the next step
BASE        ↳ the branch a change was cut from, where its PR goes; `epic PROJ-10138` on an epic's integration branch,
            the rows cut from it (its steps, follow-ups) nested under it
E           pick one of the epics recorded in the repos here
g · s · r   group by repo · sort (repo, attention, folder, used) · read everything now
            (used: pinned, what needs you, the rest by how much you open it, then parked, stale, done, reviewed,
            removing; taken when you choose it or press r, so rows do not move under you)
M           linked machines (peers.local.json): every machine, this one, then each other one; their rows have a MACHINE.
            With none linked, M asks for a tailnet address and links it (as `grove machine add`); A does so any time
            On another machine's row: Enter shows its agent's pane here, live, to type into (or opens its workspace
            there first); o t f m c x and v (stop) do there what they do here, through that machine's grove bridge
l           show or hide the log of what grove ran
F           send feedback: a bug or an idea, with screenshots, filed as a public GitHub issue (you see it all first)
q           quit
STATE       active: an agent working or blocked, uncommitted or unpushed work, or just started
            in review: its PR is open · parked: in review, its workspace closed (c), dimmed below in review
            stale: no PR (or closed unmerged), untouched {days} days
            done: PR merged, nothing uncommitted · reviewed: a review whose PR merged or closed
            (done and reviewed: dimmed, at the bottom, what X wraps up; stale is never removed in bulk)
            to decide (doneOnMerge auto): its PR merged, its ticket not moved; the pane below says why, X lists it
MODEL       the model of each claude in it and the context its last reply was sent; one not the default stands out
RUNNING     what grove task / grove serve runs in it, and the ports it listens on (every 2s): localhost:5051 is a web server
herdr every 2s, git and models every 15s, GitHub and Jira every 60s; a new review request, or a change on one of
your PRs, is a toast (inside herdr, a herdr one)."""


BOARD_COLUMNS = (("FOLDER", "folder"), ("STATE", "state"), ("AGENT", "agent"), ("MODEL", "model"), ("HERDR", "herdr"),
                 ("RUNNING", "running"), ("TICKET", "ticket"), ("PR", "pr"), ("BASE", "base"))
REPOS_COLUMNS = tuple((label, label.lower()) for label in (
    "REPO", "HERE", "BASE CLONE", "WORKTREES", "RULES FROM", "TRACKER", "DEFAULT", "DIRECT PUSH", "AUTO REVIEW", "PENDING PR"))


def set_columns(table: DataTable, columns: tuple) -> None:
    """Empty the table, its columns too, and add them again: a DataTable column
    only ever grows to its widest cell, so one cell that was briefly wide (a
    folder's "removal pending · <why>") would keep it wide for good. Re-added
    columns size to the rows shown now."""
    table.clear(columns=True)
    for label, key in columns:
        table.add_column(label, key=key)


class BoardScreen(Screen):
    classic = False
    # The footer shows the keys that open everything (show=True); every other key still works, listed in ? and
    # in the actions menu (space). Footer order is this order.
    BINDINGS = [
        Binding("enter", "open", "open"),
        Binding("n", "app.new_work", "new"),
        Binding("space", "actions", "actions"),
        Binding("slash", "filter", "filter"),
        Binding("question_mark", "help", "help"),
        Binding("q", "app.quit", "quit"),
        Binding("tab", "views", "views", show=False),
        Binding("o", "open_pr", "PR", show=False),
        Binding("t", "open_ticket", "ticket", show=False),
        Binding("f", "finish", "finish", show=False),
        Binding("m", "model", "model", show=False),
        Binding("S", "switch", "switch agent", show=False),
        Binding("L", "switch_limited", "switch limited", show=False),
        Binding("T", "timeline", "timeline", show=False),
        Binding("x", "remove", "remove", show=False),
        Binding("X", "wrap_up", "wrap up", show=False),
        Binding("c", "park", "park", show=False),
        Binding("u", "nudge", "nudge", show=False),
        Binding("asterisk", "pin", "pin", show=False),
        Binding("N", "rename", "rename", show=False),
        Binding("v", "serve", "serve", show=False),
        Binding("w", "web", "web", show=False),
        Binding("F", "feedback", "send feedback", show=False),
        Binding("p", "app.repos", "repos", show=False),
        Binding("a", "needs_you", "needs you", show=False),
        Binding("R", "reviews", "reviews", show=False),
        Binding("B", "bot_skipped", "bot-skipped PRs", show=False),
        Binding("P", "mine", "my PRs", show=False),
        Binding("e", "epic", "epic", show=False),
        Binding("E", "app.epics", "epics", show=False),
        Binding("M", "machine", "machine", show=False),
        Binding("A", "add_machine", "add a machine", show=False),
        Binding("escape", "clear", "clear", show=False),
        Binding("g", "group", "group", show=False),
        Binding("s", "sort", "sort", show=False),
        Binding("r", "app.refresh", "refresh", show=False),
        Binding("l", "app.toggle_log", "log", show=False),
        Binding("j", "down", "down", show=False),
        Binding("k", "up", "up", show=False),
    ]

    def compose(self) -> ComposeResult:
        yield Top(id="top")
        yield Input(placeholder="filter: repo, folder, ticket, PR, agent", id="filter")
        yield DataTable(id="board", cursor_type="row", zebra_stripes=False)
        yield Static("", id="detail")
        yield RichLog(id="log", wrap=False, markup=False, highlight=False, max_lines=500)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        set_columns(table, self.columns())
        table.focus()
        fit(self)

    def columns(self) -> tuple:
        """BOARD_COLUMNS, and first which machine, once another is linked."""
        return ((("MACHINE", "machine"),) if self.tui.links else ()) + BOARD_COLUMNS

    def on_resize(self, event) -> None:
        fit(self)

    @property
    def tui(self) -> "GroveTui":
        return self.app  # type: ignore[return-value]

    def ready(self) -> bool:
        """Its widgets are all there: a refresh can arrive before the header row
        (Top) has composed, e.g. while grove ui opens straight on the repos screen."""
        return self.is_mounted and bool(self.query("#info")) and bool(self.query("#detail"))

    # --- showing ---------------------------------------------------------------

    def visible(self, rows: list[dict]) -> list[dict]:
        t = self.tui
        if t.machine is not None:
            rows = [r for r in rows if r.get("peer", "") == t.machine]
        if t.only_needs:
            rows = [r for r in rows if needs_you(r)]
        if t.filter:
            f = t.filter.lower()
            rows = [r for r in rows if any(f in str(v).lower() for v in (
                r["repo"], r["folder"], r.get("name", ""), r["ticket"], r["status"], r["summary"], r["agent"], r["base"], r.get("peer", ""),
                (r["pr"] or {}).get("number", ""), (r["pr"] or {}).get("title", "")))]
        rank = t.g.AGENT_RANK
        order = {
            "repo": lambda r: (r["repo"], r["folder"]),
            "attention": lambda r: (rank.index(r["agent_top"]) if r["agent_top"] in rank else len(rank), r["repo"], r["folder"]),
            "folder": lambda r: (r["folder"].lower(), r["repo"]),
            "used": lambda r: (r["repo"], r["folder"]),
        }[t.sort]
        rows = sorted(rows, key=order)
        if t.sort == "used":
            rows = t.by_use(rows)
        else:
            rows = sorted(rows, key=lambda r: STATE_ORDER.get(r["state"], 0))  # stable: done last, each state in the sort's order
        if t.grouped:
            rows = sorted(rows, key=lambda r: (t.machine_rank(r), r["repo"]))  # stable: keeps the order within each repo
        elif t.links:
            rows = sorted(rows, key=t.machine_rank)
        return rows

    def show(self) -> None:
        t = self.tui
        b = t.board
        rows = self.visible(t.all_rows())
        read_remote, now = "remote" in b.when, time.time()
        columns = self.columns()
        lines = []
        for req in t.secrets:  # a request waiting for a value: its own line at the top, Enter opens the page to type it on
            head = Text(f"🔑 {req['name']}", style=f"bold {YELLOW}")
            where = f"{req['worktree']} · {req['agent']}" if req.get("worktree") and req.get("agent") else (req.get("worktree") or req.get("agent") or "")
            lines.append((f"secret\0{req['id']}", (head, Text("secret requested — Enter to type it" + (f" ({where})" if where else ""), style=YELLOW)) + ("",) * max(0, len(columns) - 2)))
        last_group = None
        for row, nested in (nest_steps(rows) if t.grouped or t.sort == "used" else [(r, False) for r in rows]):
            group = (row.get("peer", ""), row["repo"])
            if t.grouped and group != last_group:
                last_group = group
                count = sum(1 for r in rows if (r.get("peer", ""), r["repo"]) == group)
                head = Text("▾ ", style=f"bold {BLUE}")
                if row.get("peer"):
                    link = t.links[row["peer"]]
                    head.append(f"{link.peer.badge} · ", style=f"bold {link.peer.color}")
                head.append(f"{row['repo']} ({count})", style=f"bold {BLUE}")
                key = f"repo\0{row['repo']}" if not row.get("peer") else f"peerrepo\0{row['peer']}\0{row['repo']}"
                lines.append((key, (head,) + ("",) * (len(columns) - 1)))
            if row.get("peer"):
                cells = peer_cells(row, t.links[row["peer"]], t.grouped, nested, now)
            else:
                cells = (folder_cell(row, t.grouped, nested), state_cell(row, read_remote, now), agent_cell(row["agent"]), model_cell(row, b.default_model),
                         Text(row["where"], style=GRAY if row["where"] == "-" else ""), running_cell(row),
                         ticket_cell(row, bool(b.hdr), read_remote), pr_cell(t.g, row, read_remote), base_cell(row))
            if t.links:
                cells = (machine_cell(row, t.links),) + cells
            if row["state"] in DIMMED:
                for cell in cells:
                    cell.stylize("dim")
            lines.append((row["id"], cells))
        signature = [(k, tuple(str(c) for c in cells)) for k, cells in lines]
        if signature != t.shown:
            t.shown = signature
            table = self.query_one(DataTable)
            keep = t.selected
            set_columns(table, columns)
            for key, cells in lines:
                table.add_row(*cells, key=key)
            ids = [k for k, _ in lines]
            if keep in ids:
                table.move_cursor(row=ids.index(keep), animate=False)
            elif lines:
                first = next((i for i, k in enumerate(ids) if not k.startswith(("repo\0", "peerrepo\0"))), 0)
                table.move_cursor(row=first, animate=False)
        self.show_info()
        self.show_detail()

    def empty_text(self) -> str:
        t = self.tui
        if not t.board.when.get("trees"):
            return "Reading worktrees…"
        if not t.board.trees and not t.peer_rows:
            return "No open worktrees. n starts one."
        return "Nothing matches" + (" the filter" if t.filter else "") + (" and needs you" if t.only_needs else "") + "."

    def show_info(self) -> None:
        t = self.tui
        b, now = t.board, time.time()
        rows = t.all_rows()
        local = len(b.trees)
        working = sum(1 for r in rows if r["agent_top"] == "working")
        waiting = sum(1 for r in rows if r["agent_top"] in NEEDS_YOU)
        text = Text(no_wrap=True)
        text.append("grove", style=f"bold {BLUE}")
        text.append(f"  ·  {t.g.DEV_ROOT}  ·  {environment()}\n", style=GRAY)
        text.append(f"{len(rows)} worktrees", style="bold")
        if t.links:
            text.append(f" ({local} here)", style=GRAY)
        text.append("  ·  ", style=GRAY)
        text.append(f"{working} working", style=BLUE)
        text.append("  ·  ", style=GRAY)
        text.append(f"{waiting} need you", style=f"bold {YELLOW}" if waiting else GRAY)
        if "remote" in b.when and not b.reviews_why:
            text.append("  ·  ", style=GRAY)
            text.append(f"{len(b.reviews)} to review", style=f"bold {YELLOW}" if b.reviews else GRAY)
            if b.reviews:
                text.append(" (R)", style=GRAY)
        if "remote" in b.when and not b.mine_why:
            text.append("  ·  ", style=GRAY)
            text.append_text(mine_count(b.mine))
        states = [r["state"] for r in rows]
        for state in ("parked", "done", "reviewed", "stale"):
            if n := states.count(state):
                text.append("  ·  ", style=GRAY)
                text.append(f"{n} {state}", style=STATE_LOOK[state])
        if t.undecided:
            text.append("  ·  ", style=GRAY)
            text.append(f"{len(t.undecided)} to decide", style=f"bold {YELLOW}")
        if t.undecided or b.unmoved or any(r["state"] in FINISHED and not r.get("peer") for r in rows):
            text.append("  (X wraps up)", style=GRAY)
        text.append("\n")
        if b.engine_update:
            u = b.engine_update
            if u.get("mode") == "tag":
                text.append(f"update  pack holds grove at {u['latest']} (now {u['current']}) · run grove update\n",
                            style=f"bold {YELLOW}")
            else:
                text.append(f"update  grove {u['latest']} ({u['channel']}) is out (now {u['current']}) · run grove update\n",
                            style=f"bold {YELLOW}")
        if t.links:
            text.append("machines  ", style=GRAY)
            text.append(f"{here_name()} (here)", style="bold" if t.machine == "" else GRAY)
            for link in t.links.values():
                text.append("  ·  ", style=GRAY)
                health = peer_health(link, now)
                if t.machine == link.peer.name:
                    health.stylize("underline")
                text.append_text(health)
            text.append("  ·  A adds a machine", style=GRAY)
            text.append("\n")
        try:  # opt-in: a line only where a device was added
            gd = t.g.sibling_module("grove_device")
            devs = gd.device_rows(t.g, cached=True)
        except Exception:  # noqa: BLE001 - never stops the board
            devs = []
        if devs:
            text.append("devices  ", style=GRAY)
            text.append("  ·  ".join(gd.summary(r) for r in devs), style=GRAY)
            text.append("\n")
        ages = [("herdr", "herdr"), ("git", "git"), ("GitHub", "remote")]
        text.append("  ·  ".join(f"{name} {ago(now - b.when[k]) if k in b.when else '…'}" for name, k in ages), style=GRAY)
        text.append("  ·  ", style=GRAY)
        text.append("Jira " + (ago(now - b.when["remote"]) if "remote" in b.when else "…") if b.hdr else "Jira: no token", style=GRAY)
        text.append("  ·  ", style=GRAY)
        text.append(f"new claudes: {b.default_model}" if b.default_model else "new claudes: Claude Code's own model (m sets a default)", style=GRAY)
        notes = []
        if b.panes is None and "herdr" in b.when:
            notes.append(f"no agent state ({b.no_herdr})")
        if b.pr_errors:
            notes.append("PRs not read: " + ", ".join(f"{r} ({why})" for r, why in sorted(b.pr_errors.items())))
        if b.reviews_why:
            notes.append(f"review requests not read ({b.reviews_why})")
        if b.mine_why:
            notes.append(f"my PRs not read ({b.mine_why})")
        notes += t.peer_errors
        if t.machine is not None:
            notes.append(f"machine: {t.machine or here_name() + ' (here)'} only (M: the next)")
        if t.only_needs:
            notes.append("showing only what needs you (a)" if self.classic else "view: needs you (tab, or a, to change)")
        if t.filter:
            notes.append(f"filter: {t.filter}")
        if not t.grouped or t.sort != "repo":
            notes.append(f"sort: {t.sort}" + ("" if t.grouped else ", not grouped"))
        if notes:
            text.append("\n" + "  ·  ".join(notes), style=GRAY)
        self.query_one("#info", Static).update(text)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self.tui.selected = event.row_key.value if event.row_key else None
        self.show_detail()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_open()

    def show_detail(self) -> None:
        t = self.tui
        row = t.row_by_key.get(t.selected or "")
        detail = self.query_one("#detail", Static)
        if not row:
            if t.selected and t.selected.startswith("secret\0"):
                req = next((r for r in t.secrets if r["id"] == t.selected.split("\0", 1)[1]), None)
                if req:
                    detail.update(Text(f"{req['name']} is waiting for a value" + (f" ({req['label']})" if req.get("label") and req["label"] != req["name"] else "")
                                       + (f", asked in {req['worktree']}" if req.get("worktree") else "")
                                       + ".\nEnter opens the page to type it in the browser and approve it with a passkey; the phone can answer it too.", style=YELLOW))
                    return
            if t.selected and t.selected.startswith("peerrepo\0"):
                _, peer, repo = t.selected.split("\0", 2)
                n = sum(1 for r in t.peer_rows if r["peer"] == peer and r["repo"] == repo)
                detail.update(Text(f"{repo} on {peer}: {n} open worktree{'s' if n != 1 else ''}", style=GRAY))
            elif t.selected and t.selected.startswith("repo\0"):
                repo = t.selected.split("\0", 1)[1]
                n = sum(1 for r, _, _ in t.board.trees if r == repo)
                why = t.board.pr_errors.get(repo)
                detail.update(Text(f"{repo}: {n} open worktree{'s' if n != 1 else ''}  ·  {t.g.repo_root(repo) / 'main'}"
                                   + (f"\nPRs not read: {why}" if why else ""), style=GRAY))
            else:
                detail.update(Text(self.empty_text(), style=GRAY))
            return
        if row.get("peer"):
            detail.update(peer_detail(row, t.links[row["peer"]]))
            return
        g, b = t.g, t.board
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(row["folder"] if not row["elsewhere"] else row["path"].name, style="bold")
        text.append(f"  ({row['repo']}" + (", outside its repo folder)" if row["elsewhere"] else ")"), style=GRAY)
        if row["pending"]:
            text.append("  " + pending_cell(row), style=YELLOW)
            text.append(": x closes what holds it and removes it", style=GRAY)
        elif row["state"]:
            text.append("  ")
            text.append_text(state_cell(row, True, time.time()))
            if row["state"] in FINISHED:
                text.append(": x removes it, X wraps up everything finished", style=GRAY)
            elif row["state"] == "in review" and row["kind"] in ("ticket", "quick"):
                text.append(": c parks it (closes its workspace) while it waits", style=GRAY)
            elif row["state"] == "parked":
                gs, waits = row["git"], (row["pr"] or {}).get("state") == "OPEN"
                left = [f"{gs[k]} {what}" for k, what in (("dirty", "uncommitted file(s)"), ("unpushed", "unpushed commit(s)")) if gs.get(k)]
                text.append(": its workspace is closed" + (" while its PR waits" if waits else "") + (f", {' and '.join(left)} left" if left else "")
                            + "; Enter opens it again", style=GRAY)
            elif row["state"] == "stale":
                pr_state, dirty = (row["pr"] or {}).get("state"), row["git"].get("dirty")
                why = {"CLOSED": "its PR closed unmerged", "MERGED": "its PR merged"}.get(pr_state, "no PR")
                if dirty:
                    why += f", {dirty} uncommitted file(s) left"
                if touched(row) and time.time() - touched(row) > b.stale_days * 86400:
                    why += f", nothing changed in {b.stale_days:g} days"
                text.append(f": {why} (flagged only: nothing removes it in bulk)", style=GRAY)
        if row.get("decide"):
            text.append(f"\n{row['ticket']} was not moved to {g.STATUS['done']}: {row['decide']} (X lists it)", style=YELLOW)

        def line(label: str) -> None:
            text.append(f"\n{label:<8}", style=GRAY)

        if row["ticket"]:
            line("Ticket")
            text.append(row["ticket"], style="bold")
            # Each link before the long text after it: a line too wide for the pane loses
            # its end to "…", and a cut URL is one neither a click nor the terminal can open.
            url = ticket_url(g, row)
            text.append("  ")
            text.append(url, style=Style(color=SKY, link=url))
            status = row["status"] if (b.hdr or row["tracker"] != "jira") else ("no token: JIRA_EMAIL / JIRA_API_TOKEN, " + g.JIRA_HINT)
            text.append(f"  {status or '…'}")
            if row["ticket_summary"]:
                text.append(f"  “{row['ticket_summary']}”")
        if row["epic"]:
            line("Epic")
            text.append(row["epic"], style="bold")
            e_status, e_summary = b.status.get(g.epic_ticket_key(row["repo"], row["epic"]), ("", ""))
            if e_summary:
                text.append(f"  “{e_summary}”")
            if e_status:
                text.append(f"  {e_status}")
            text.append("  ·  its integration branch" if row["epic_branch"] else f"  ·  cut from {row['base']}, its PR goes there", style=GRAY)
            text.append("  ·  e opens the epic", style=GRAY)
        pr = row["pr"]
        if pr:
            line("PR")
            if row["kind"] == "review":
                text.append(f"#{pr['number']}  {(pr.get('review') or '…').removeprefix('PR ')}")
                if row["summary"]:
                    text.append(f"  “{row['summary']}”")
            else:
                state = "draft" if pr.get("isDraft") and pr["state"] == "OPEN" else pr["state"].lower()
                text.append(f"#{pr['number']} {state} → {pr.get('baseRefName', '?')}")
                if pr.get("url"):
                    text.append("  ")
                    text.append(pr["url"], style=Style(color=SKY, link=pr["url"]))
                if pr["state"] == "OPEN":
                    passed, failed, pending = pr.get("_checks") or g.pr_checks(pr)
                    if passed + failed + pending:
                        parts = [f"{n} {w}" for n, w in ((failed, "failing"), (pending, "pending"), (passed, "passed")) if n]
                        text.append("  ·  checks " + ", ".join(parts), style=RED if failed else "")
                    decision = (pr.get("reviewDecision") or "").lower().replace("_", " ")
                    if decision:
                        text.append(f"  ·  {decision}")
                if pr["state"] == "MERGED":
                    text.append("  ·  merged: x removes this worktree", style=PURPLE)
                mine = row.get("mine")
                if mine and pr["state"] == "OPEN":
                    if mine.get("overdue"):
                        text.append(f"  ·  waiting {int(mine['waiting_days'])} working days with no review"
                                    + (f" from {', '.join(mine['reviewers'])} (u nudges)" if mine["reviewers"] else " (no reviewer asked)"),
                                    style=YELLOW)
                    elif mine.get("reviewers"):
                        text.append(f"  ·  asked {', '.join(mine['reviewers'])}", style=GRAY)
                text.append(f"  “{pr.get('title', '')}”")
        elif row["kind"] in ("ticket", "quick") and "remote" in b.when:
            line("PR")
            text.append("none yet: f finishes it (/finish-ticket)" if row["repo"] not in b.pr_errors
                        else f"not read ({b.pr_errors[row['repo']]})", style=GRAY)
        gs = row["git"]
        if gs:
            line("Branch")
            text.append(row["branch"] if row["branch"] != "(detached)" else "detached", style="bold" if row["branch"] != "(detached)" else GRAY)
            if gs.get("ahead") is not None:
                text.append(f"  {gs['ahead']} ahead, {gs['behind']} behind {gs['base']}")
                text.append(f" (fetched {ago(gs['fetched'])} ago)" if gs.get("fetched") is not None else "", style=GRAY)
            if gs.get("dirty"):
                text.append(f"  ·  {gs['dirty']} uncommitted", style=YELLOW)
            if gs.get("sha"):
                line("Last")
                text.append(gs["sha"], style=SKY)
                text.append(f" {gs['age']}  ", style=GRAY)
                text.append(gs["subject"])
        line("herdr")
        if b.panes is None:
            text.append(b.no_herdr, style=GRAY)
        else:
            text.append(row["where"] if row["where"] != "-" else "no workspace: Enter opens one", style="" if row["where"] != "-" else GRAY)
            if row["agent"] != "-":
                text.append("  ·  ")
                text.append_text(agent_cell(row["agent"]))
        for rec in sorted(row["running"], key=lambda r: r.get("task", "")):
            line("Running")
            text.append(rec.get("task", "?"), style=f"bold {GREEN}")
            ports, urls = rec.get("ports") or [], rec.get("urls") or {}
            for port in ports:
                # The whole URL as one plain run of text: a link (OSC 8) where the terminal
                # keeps it, and a URL Windows Terminal finds by itself where it does not.
                text.append("  ")
                if port in urls:
                    text.append(urls[port], style=Style(color=SKY, underline=True, link=urls[port]))
                else:
                    text.append(f":{port}")
            if not ports:
                text.append("  no port yet", style=GRAY)
            text.append(f"  ·  {ago(time.time() - rec.get('started', time.time()))}  ·  pid {rec.get('child')}", style=GRAY)
            text.append("  ·  " + ("in its herdr pane" if rec.get("pane") else "outside herdr"), style=GRAY)
            text.append(("  ·  w opens it" if urls else "") + "  ·  v stops it", style=GRAY)
        if row["models"]:
            line("Model")
            text.append(", ".join(m["id"] + (f" · context {tokens(m['context'])}" if m["context"] else "") for m in row["models"]))
            if any(off_default(m, b.default_model) for m in row["models"]):
                text.append(f"  ·  not the default ({b.default_model})", style=SKY)
            text.append("  ·  m switches it", style=GRAY)
        line("Path")
        text.append(str(row["path"]), style=GRAY)
        detail.update(text)

    def current(self) -> dict | None:
        return self.tui.row_by_key.get(self.tui.selected or "")

    # --- keys --------------------------------------------------------------------

    # --- the actions menu and the views ------------------------------------------

    def menu_items(self) -> list[tuple[str, str, str]]:
        """(action, label, key) for what applies to the row under the cursor, then the board's own."""
        row = self.current()
        items: list[tuple[str, str, str]] = []
        if row:
            local = not row.get("peer") and not row.get("elsewhere") and row["kind"] != "other"
            work = row["kind"] in ("ticket", "quick") and not row.get("elsewhere")
            items.append(("open", "Open its workspace", "enter"))
            if row["pr"]:
                items.append(("open_pr", "Open the PR", "o"))
            if row["ticket"]:
                items.append(("open_ticket", "Open the ticket", "t"))
            if work:
                items.append(("finish", "Finish", "f"))
            if local or row.get("peer"):
                items.append(("model", "Model", "m"))
            if local and row["kind"] != "review":
                items.append(("switch", "Switch to another agent or account", "S"))
                items.append(("timeline", "Timeline of switches", "T"))
            if work and row["state"] == "in review":
                items.append(("park", "Park", "c"))
            if row["pr"] and not row.get("peer"):
                items.append(("nudge", "Nudge reviewers", "u"))
            if local or row.get("peer"):
                items.append(("serve", "Serve (start or stop)", "v"))
            if row_urls(row) or row.get("urls"):
                items.append(("web", "Open the web page", "w"))
            if row["kind"] != "review" and row["branch"] != "(detached)":
                items.append(("epic", "Epic", "e"))
            items.append(("remove", "Remove", "x"))
            if local or row.get("peer"):
                items.append(("pin", "Unpin" if row.get("pinned") else "Pin", "*"))
                items.append(("rename", "Rename", "N"))
        items += [("switch_limited", "Switch every limited session to another agent", "L"),
                  ("wrap_up", "Wrap up everything finished", "X"),
                  ("reviews", "PRs asking for my review", "R"),
                  ("bot_skipped", "PRs the review bot skipped or light-reviewed", "B"),
                  ("mine", "My open PRs", "P"),
                  ("app.repos", "Repos", "p"),
                  ("app.epics", "Epics recorded here", "E"),
                  ("group", "Group by repo (toggle)", "g"),
                  ("sort", "Sort (next order)", "s"),
                  ("app.refresh", "Read everything now", "r"),
                  ("app.toggle_log", "Show or hide the log", "l")]
        if self.tui.links:
            items.append(("machine", "Machine (next)", "M"))
        items.append(("add_machine", "Add a machine", "A"))
        if not self.classic:
            items.append(("feedback", "Send feedback", "F"))
        return items

    @work(exclusive=True, group="menu")
    async def action_actions(self) -> None:
        """space: what applies to this row, each with its key."""
        row = self.current()
        await run_menu(self, row["folder"] if row else "grove tui", self.menu_items(), "Each key also works on the board by itself.")

    VIEWS = (("all", "All", "every worktree"), ("needs", "Needs you", "an agent blocked or done, failing checks, changes requested"),
             ("reviews", "Reviews", "the PRs asking for your review"), ("mine", "My PRs", "my open PRs, every repo"))

    @work(exclusive=True, group="menu")
    async def action_views(self) -> None:
        """tab: All, Needs you, Reviews, My PRs."""
        t = self.tui
        pick = await self.app.ask(Choose("View", [(v, label, hint) for v, label, hint in self.VIEWS],
                                         start="needs" if t.only_needs else "all"))
        if pick == "all" or pick == "needs":
            t.only_needs = pick == "needs"
            self.show()
        elif pick == "reviews":
            t.show_reviews()
        elif pick == "mine":
            t.show_mine()

    def action_filter(self) -> None:
        box = self.query_one("#filter", Input)
        box.add_class("on")
        box.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.tui.filter = event.value.strip()
        self.show()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one(DataTable).focus()

    def action_clear(self) -> None:
        t = self.tui
        box = self.query_one("#filter", Input)
        if box.value or box.has_class("on"):
            box.value = ""
            box.remove_class("on")
            t.filter = ""
        elif t.only_needs:
            t.only_needs = False
        self.query_one(DataTable).focus()
        self.show()

    def action_reviews(self) -> None:
        self.tui.show_reviews()

    def action_bot_skipped(self) -> None:
        self.tui.show_bot_skipped()

    def action_mine(self) -> None:
        self.tui.show_mine()

    def action_epic(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "epic")
        elif row:
            self.tui.open_epic(row)

    def action_park(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "park")
        elif row:
            self.tui.park(row)

    def action_nudge(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "nudge")
        elif row:
            self.tui.nudge(row)

    def action_needs_you(self) -> None:
        self.tui.only_needs = not self.tui.only_needs
        self.show()

    def action_machine(self) -> None:
        """M: every machine, this one, then each linked one, in turn."""
        t = self.tui
        if not t.links:
            t.add_machine()
            return
        order = [None, ""] + list(t.links)
        t.machine = order[(order.index(t.machine) + 1) % len(order)] if t.machine in order else None
        self.show()

    def action_add_machine(self) -> None:
        """A: link another machine by pasting its tailnet address."""
        self.tui.add_machine()

    def action_group(self) -> None:
        self.tui.grouped = not self.tui.grouped
        self.show()

    def action_sort(self) -> None:
        t = self.tui
        t.sort = SORTS[(SORTS.index(t.sort) + 1) % len(SORTS)]
        t.used.clear()  # the order by use is taken as the sort is chosen
        self.show()

    def action_pin(self) -> None:
        if row := self.current():
            self.tui.pin_row(row)

    def action_rename(self) -> None:
        if row := self.current():
            self.tui.rename_row(row)

    def action_help(self) -> None:
        nudge = self.tui.g.nudge_days()
        self.app.notify(("" if self.classic else keys_help(type(self)))
                        + board_help(self.classic).format(days=f"{self.tui.board.stale_days:g}", nudge=f"{nudge:g}" if nudge else "(off: 0)",
                                            done=self.tui.board.done_mode),
                        title="grove tui", timeout=20)

    def action_down(self) -> None:
        self.query_one(DataTable).action_cursor_down()

    def action_up(self) -> None:
        self.query_one(DataTable).action_cursor_up()

    def action_feedback(self) -> None:
        self.tui.send_feedback()

    def action_open(self) -> None:
        sel = self.tui.selected or ""
        if sel.startswith("secret\0"):
            req = next((r for r in self.tui.secrets if r["id"] == sel.split("\0", 1)[1]), None)
            if req and not open_url(req["url"]):
                self.app.notify(f"Open {req['url']} in a browser to type {req['name']}.", timeout=15)
            return
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "open")
        elif row:
            self.tui.open_row(row)

    def action_open_pr(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "pr")
            return
        if not row or not row["pr"]:
            self.app.notify("No PR for this row" + ("" if not row else " yet") + ".", severity="warning")
            return
        slug = self.tui.g.pr_slug(row["repo"])
        url = row["pr"].get("url") or (f"https://github.com/{slug}/pull/{row['pr']['number']}" if slug else "")
        self.tui.browse(url)

    def action_open_ticket(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "ticket")
            return
        if not row or not row["ticket"]:
            self.app.notify("No ticket for this row (a quick change or a review has none).", severity="warning")
            return
        self.tui.browse(ticket_url(self.tui.g, row))

    def action_finish(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "finish")
        elif row:
            self.tui.finish(row)

    def action_model(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "model")
        elif row:
            self.tui.model(row)

    def action_switch(self) -> None:
        row = self.current()
        if row and not row.get("peer") and row["kind"] != "review" and not row.get("elsewhere"):
            self.tui.switch(row)
        elif row:
            self.app.notify("S switches a worktree of this machine (not a review checkout or a linked machine's).", severity="warning")

    def action_switch_limited(self) -> None:
        self.tui.switch_limited()

    def action_timeline(self) -> None:
        row = self.current()
        if row and not row.get("peer") and row["kind"] != "review":
            self.tui.timeline(row)

    def action_remove(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "remove")
        elif row:
            self.tui.remove(row)

    def action_wrap_up(self) -> None:
        self.tui.wrap_up()

    def action_serve(self) -> None:
        row = self.current()
        if row and row.get("peer"):
            self.tui.peer_action(row, "serve")
        elif row:
            self.tui.serve(row)

    def action_web(self) -> None:
        row = self.current()
        if not row:
            return
        if row.get("peer"):
            self.tui.peer_action(row, "web")
            return
        urls = row_urls(row)
        if not urls:
            why = ("nothing grove task / grove serve started runs in it" if not row["running"] else
                   "what runs in it has no port yet" if not any(r.get("ports") for r in row["running"]) else
                   "none of its ports answers as a web server")
            self.tui.log_write(Text(f"w: no web server for {row['folder']}: {why}.", style=GRAY))
            self.app.notify(f"No web server for {row['folder']}: {why}.", severity="warning")
            return
        self.tui.log_write(Text(f"▸ open {urls[0]}" + (f" (also {', '.join(urls[1:])}: in the pane)" if urls[1:] else ""),
                                style=f"bold {BLUE}"))
        self.tui.browse(urls[0])

    def on_click(self, event) -> None:
        """A click on a link in the pane opens it: Textual has the mouse, so the terminal would not."""
        link = event.style.link if event.style else None
        widget = getattr(event, "widget", None)
        if link and widget is not None and widget.id == "detail":
            event.stop()
            self.tui.browse(link)


def ticket_url(g, row: dict) -> str:
    if row["tracker"] == "jira":
        return g.jira_browse(row['ticket'])
    return f"https://github.com/{row['tracker_repo']}/issues/{g.issue_number(row['ticket'])}"


def fit(screen: Screen) -> None:
    """The full logo when there is room for it and a table under it; else one line."""
    w, h = screen.app.size
    screen.query_one("#top").set_class(w < 110 or h < 40, "compact")


# --- the repos screen -------------------------------------------------------------

REPOS_HELP = """\
space       on or off in this environment (config.json); nothing is cloned or deleted
e           edit its rules: its entry in repos.local.json; a repos.json repo's here only or for everyone (a PR)
u           undo this environment's override of a repos.json repo: repos.json applies as committed
a           add a repo: one known here but not on yet, or a new one (yours, or for everyone)
c           clone it (not cloned yet)
p           pull every base clone that is behind (on main and clean only)
f           fetch every base clone, to see what is behind
i           install the managed files and git config (grove setup install)
Enter       its worktrees, on the board
R           releases: each repo's unreleased PRs and a release in progress with its next step (read-only)
b or Esc    back to the board
q           quit"""


def repos_help(classic: bool) -> str:
    """REPOS_HELP; the classic screen binds no R, so its line for it is left out."""
    return "\n".join(l for l in REPOS_HELP.splitlines() if not (classic and l.startswith("R "))) if classic else REPOS_HELP


class Releases(ModalScreen):
    """R on the repos screen: each repo's PRs merged since its last release tag and a release in progress with its next step,
    from grove release's saved state (read-only: it runs nothing; Esc goes back)."""
    BINDINGS = [Binding("escape", "back", "back")]

    def __init__(self, rows: list[dict]):
        super().__init__()
        self.rows = rows

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog full"):
            yield Static(Text("Releases", style=f"bold {BLUE}"), classes="title")
            yield DataTable(id="releases", cursor_type="row", zebra_stripes=False)
            yield Static("", id="release-prs")
            yield Static(Text("↑↓ move · Esc back · grove release <repo> cuts one", style=GRAY), classes="keys")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for label in ("REPO", "LAST RELEASE", "UNRELEASED", "IN PROGRESS", "NEXT STEP"):
            table.add_column(label)
        for r in self.rows:
            ip = r["in_progress"]
            table.add_row(r["repo"], r["last_tag"] or "none", "could not read" if r.get("why") else str(len(r["unreleased"])), ip["tag"] if ip else "", ip["next"] if ip else "",
                          key=r["repo"])
        if not self.rows:
            self.query_one("#release-prs", Static).update("No repo with a base clone here.")
        table.focus()
        self.show_prs()

    def show_prs(self) -> None:
        table = self.query_one(DataTable)
        if not self.rows or table.cursor_row is None:
            return
        r = self.rows[min(table.cursor_row, len(self.rows) - 1)]
        if r.get("why"):
            self.query_one("#release-prs", Static).update(Text(f"{r['repo']}: could not read its unreleased PRs: {r['why']}"))
            return
        text = Text(f"{r['repo']}: " + ("nothing unreleased" if not r["unreleased"] else f"{len(r['unreleased'])} PR(s) since {r['last_tag'] or 'the start'}"))
        for x in r["unreleased"][:12]:
            text.append(f"\n  #{x['number']} {x['title']}")
        if len(r["unreleased"]) > 12:
            text.append(f"\n  … and {len(r['unreleased']) - 12} more")
        self.query_one("#release-prs", Static).update(text)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        self.show_prs()

    def action_back(self) -> None:
        self.dismiss(None)


class ReposScreen(Screen):
    classic = False
    # space keeps its old meaning here (on or off); the actions menu is "." on this screen.
    BINDINGS = [
        Binding("enter", "open", "open"),
        Binding("n", "add", "new"),
        Binding("space", "toggle", "on/off"),
        Binding("full_stop", "actions", "actions"),
        Binding("question_mark", "help", "help"),
        Binding("q", "app.quit", "quit"),
        Binding("escape", "back", "back"),
        Binding("b", "back", "board", show=False),
        Binding("e", "edit", "rules", show=False),
        Binding("u", "undo", "undo override", show=False),
        Binding("a", "add", "add repo", show=False),
        Binding("c", "clone", "clone", show=False),
        Binding("p", "pull", "pull", show=False),
        Binding("f", "fetch", "fetch", show=False),
        Binding("i", "install", "install", show=False),
        Binding("E", "app.epics", "epics", show=False),
        Binding("R", "releases", "releases", show=False),
        Binding("l", "app.toggle_log", "log", show=False),
        Binding("r", "reload", "reload", show=False),
    ]

    def action_releases(self) -> None:
        self.app.show_releases()

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.extra: dict = {}

    def compose(self) -> ComposeResult:
        yield Top(id="top")
        yield DataTable(id="repos", cursor_type="row", zebra_stripes=False)
        yield Static("", id="detail")
        yield RichLog(id="log", wrap=False, markup=False, highlight=False, max_lines=500)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        set_columns(table, REPOS_COLUMNS)
        table.focus()
        fit(self)
        self.show_info()
        self.reload()

    def on_resize(self, event) -> None:
        fit(self)

    @property
    def g(self):
        return self.app.g

    @work(thread=True, exclusive=True, group="repos")
    def reload(self) -> None:
        g = self.g
        rows, orphans = g.ui_rows()
        for r in rows:
            r["base_state"] = g.ui_base_state(r)
        extra = {"orphans": orphans, "unlisted": g.ui_unlisted(rows, orphans),
                 "files": g.managed_rows(), "config": g.git_config_rows(), "read": time.time()}
        self.app.call_from_thread(self.show, rows, extra)

    def action_reload(self) -> None:
        self.reload()

    def show(self, rows: list[dict], extra: dict) -> None:
        self.rows, self.extra = rows, extra
        table = self.query_one(DataTable)
        keep = table.cursor_row
        set_columns(table, REPOS_COLUMNS)
        for r in rows:
            s = r["base_state"]
            if r["state"] != "cloned":
                clone = Text("not cloned" + (": c clones it" if r["on"] else ""), style=YELLOW if r["on"] else GRAY)
            elif s["ok"]:
                clone = Text("main ✓", style=GREEN)
            elif s["pull"]:
                clone = Text(f"behind {s['behind']}: p pulls", style=YELLOW)
            else:
                clone = Text(s["todo"], style=RED)
            src = r["from"]
            table.add_row(
                Text(r["repo"], style="bold" if r["on"] else GRAY),
                Text("on", style=GREEN) if r["on"] else Text("off", style=GRAY),
                clone,
                Text(str(len(r["trees"])) if r["trees"] else "-", style="" if r["trees"] else GRAY),
                Text(src, style=YELLOW if src == self.g.FROM_OVERRIDDEN else (SKY if src in (self.g.FROM_OWN, self.g.FROM_LEGACY) else GRAY)),
                Text(r["tracker"]), Text(r["defaultChange"]),
                Text("yes" if r["directPush"] else "no", style="" if r["directPush"] else GRAY),
                Text("yes" if r["autoReview"] else "no", style="" if r["autoReview"] else GRAY),
                Text(", ".join(r["pending"]) or "-", style=YELLOW if r["pending"] else GRAY),
                key=r["repo"])
        if rows:
            table.move_cursor(row=min(keep, len(rows) - 1), animate=False)
        self.show_info()
        self.show_detail()

    def show_info(self) -> None:
        if not self.query("#info"):
            return
        g, x = self.g, self.extra
        text = Text(no_wrap=True)
        text.append("grove", style=f"bold {BLUE}")
        text.append("  ·  repos", style="bold")
        text.append(f"  ·  {g.DEV_ROOT}  ·  {environment()}\n", style=GRAY)
        profile = (g.config_data() or {}).get("profile") if g.CONFIG_PATH.exists() else None
        text.append(f"config.json  {g.CONFIG_PATH if g.CONFIG_PATH.exists() else 'none (every known repo is on)'}"
                    + (f"  ·  profile {profile}" if profile else "") + "\n", style=GRAY)
        text.append(f"repos.local.json  {g.REPOS_LOCAL_PATH if g.REPOS_LOCAL_PATH.exists() else 'none (only repos.json' + chr(39) + 's repos)'}\n",
                    style=GRAY)
        if x:
            bad_files = [f for f in x["files"] if f[0] != "same"]
            bad_config = [c for c in x["config"] if c[0] != "same"]
            if bad_files or bad_config:
                text.append(f"setup: {len(bad_files)} managed file(s) and {len(bad_config)} git setting(s) differ: i installs",
                            style=YELLOW)
            else:
                text.append(f"setup: all {len(x['files'])} managed files and {len(x['config'])} git settings match", style=GREEN)
        else:
            text.append("reading…", style=GRAY)
        self.query_one("#info", Static).update(text)

    def current(self) -> dict | None:
        table = self.query_one(DataTable)
        if not self.rows or table.cursor_row is None or table.cursor_row >= len(self.rows):
            return None
        return self.rows[table.cursor_row]

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self.show_detail()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        r = self.current()
        if r:
            self.app.board_filter(r["repo"])

    def show_detail(self) -> None:
        r, g, x = self.current(), self.g, self.extra
        detail = self.query_one("#detail", Static)
        if not r:
            detail.update(Text("Reading repos…" if not x else "No repos: a adds one.", style=GRAY))
            return
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(r["repo"], style="bold")
        text.append(f"  {r['url']}", style=GRAY)
        text.append("\nRules   ", style=GRAY)
        where = {g.FROM_SHARED: "repos.json, the same for everyone (e: change it here only, or for everyone by PR)",
                 g.FROM_OVERRIDDEN: "repos.json, overridden in this environment by repos.local.json (u undoes it)",
                 g.FROM_OWN: "your own entry in repos.local.json (e edits it)",
                 g.FROM_LEGACY: "an old entry in config.json (e edits it and moves it to repos.local.json)"}[r["from"]]
        text.append(where)
        entry = g.find_repo(r["repo"])
        if entry and entry.get("_overrides"):
            text.append("\nOverride", style=GRAY)
            text.append("  " + "; ".join(g.override_notes(entry)), style=YELLOW)
        text.append("\nHere    ", style=GRAY)
        text.append("on: this environment works with it (config.json)" if r["on"] else "off: not worked with here (space turns it on)")
        text.append("\nClone   ", style=GRAY)
        s = r["base_state"]
        text.append(f"{r['base']}  ·  {s['todo']}" if r["state"] == "cloned" else f"{r['base']}  ·  {s['todo']}")
        if r["trees"]:
            text.append("\nOpen    ", style=GRAY)
            text.append(", ".join(p.name for p, _ in r["trees"]))
        if r["pending"]:
            text.append("\nPR      ", style=GRAY)
            text.append(f"{', '.join(r['pending'])} changes its repos.json entry (not merged yet)", style=YELLOW)
        notes = []
        for name, branches in sorted((x.get("orphans") or {}).items()):
            notes.append(f"{', '.join(branches)} adds {name} to repos.json (PR not merged yet)")
        if x.get("unlisted"):
            notes.append(f"cloned but in neither repos.local.json nor repos.json: {', '.join(x['unlisted'])} (a adds one)")
        if notes:
            text.append("\n" + "\n".join(notes), style=GRAY)
        detail.update(text)

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_help(self) -> None:
        self.app.notify(("" if self.classic else keys_help(type(self))) + repos_help(self.classic), title="grove tui · repos", timeout=20)

    def action_open(self) -> None:
        r = self.current()
        if r:
            self.app.board_filter(r["repo"])

    @work(exclusive=True, group="menu")
    async def action_actions(self) -> None:
        r = self.current()
        items = []
        if r:
            items.append(("toggle", "On or off in this environment", "space"))
            items.append(("edit", "Edit its rules", "e"))
            if r["from"] == self.g.FROM_OVERRIDDEN:
                items.append(("undo", "Undo this environment's override", "u"))
            if r["state"] != "cloned":
                items.append(("clone", "Clone it", "c"))
        items += [("add", "Add a repo", "n"), ("pull", "Pull every base clone that is behind", "p"),
                  ("fetch", "Fetch every base clone", "f"), ("install", "Install the managed files and git config", "i"),
                  ("reload", "Read again", "r")]
        await run_menu(self, "repos", items, "Each key also works by itself.")

    def action_toggle(self) -> None:
        r = self.current()
        if r:
            self.app.repo_toggle(r, self)

    def action_edit(self) -> None:
        r = self.current()
        if r:
            self.app.repo_edit(r, self)

    def action_undo(self) -> None:
        r = self.current()
        if not r:
            return
        if r["from"] != self.g.FROM_OVERRIDDEN:
            self.app.notify(f"{r['repo']} has no override in this environment.", severity="warning")
            return
        self.app.repo_undo(r, self)

    def action_add(self) -> None:
        self.app.repo_add(self)

    def action_clone(self) -> None:
        r = self.current()
        if not r:
            return
        if r["state"] == "cloned":
            self.app.notify(f"{r['repo']} is cloned already: {r['base']}", severity="warning")
            return
        self.app.repo_clone(r, self)

    def action_pull(self) -> None:
        self.app.repos_pull(self.rows, self)

    def action_fetch(self) -> None:
        self.app.repos_fetch(self.rows, self)

    def action_install(self) -> None:
        self.app.setup_install(self)


# --- the epic screen ----------------------------------------------------------------
# One Jira epic as a live plan (grove epic, from epic_plan): its integration
# branch and PR, and each child step with its status, worktree, agent, PR and
# the steps it waits on. Enter works on a step: one not started is started
# (grove epic --start: cut from the branch, its claude briefed), a started one's
# workspace is focused. Jira and GitHub on the board's 60 s clock, agents on
# herdr's (the board's own reads).

EPIC_HELP = """\
Enter       work on it: a step not started is started (grove epic --start: its worktree cut from the integration
            branch, Jira's start status, a herdr workspace whose claude is briefed on the step), after a ShortName and a
            confirmation; one waiting on a step not Done says so first. A started one: its herdr workspace.
            A Done one: its PR, its ticket, or a follow-up (a quick change cut from the branch: dialing the result in)
a           add a step (or Enter on "+ add a step"): its summary, optionally why / what / done when, and which step it
            comes after; grove creates the child Task in Jira (grove epic --add: Backlog, assigned to you, the epic's
            labels, the Why / What / Done when template, a Blocks link from the step before). Then, if you like, the
            epic tab's claude fleshes it out: paste screenshots there
m           merge the step's PR into the integration branch (grove epic --merge: a merge commit, the branch pulled in
            the epic's worktree, the step Done, the integration PR's Plan updated), then offers to remove its worktree
d           mark a step Done in Jira, nothing else: one done on the integration branch itself, with no PR of its own
s           sort out a row that is no plain step: a child that is not a step (close it as covered, or unparent it on its
            ticket), or a worktree cut from the branch that is no child (keep it as a follow-up, or add a step for it)
o / t       its PR / its ticket in the browser
u           nudge: a reminder for its PR's reviewers, as on the board
E           another epic recorded here
r           read the plan again now
b or Esc    back to the board
q           quit
KEY         * the integration branch's own ticket, open until the branch merges to main
WAITS ON    the steps it waits on (Jira's "is blocked by" links among the epic's children): one not Done in yellow
Below the rule: worktrees cut from the integration branch that are no child of the epic: follow-ups dialing the
            result in, or a step not made a child yet (every step is one).
Jira and GitHub every 60s, agents every 2s."""

ADD_ROW = "add"   # the epic screen's trailing "+ add a step" row
STEP_TEMPLATE = "Why:\n\nWhat:\n\nDone when:\n"
EPIC_COLUMNS = (("KEY", "key"), ("STATUS", "status"), ("WORKTREE", "worktree"), ("AGENT", "agent"), ("PR", "pr"),
                ("WAITS ON", "waits"), ("SUMMARY", "summary"))
STATUS_LOOK = {"in progress": BLUE, "done": GREEN, "declined": GRAY, "in review": SKY, "backlog": GRAY}


def epic_of(g, repo: str, branch: str, base: str) -> str | None:
    """The epic a board row belongs to: the one its branch is the integration branch of, or its base is."""
    links = g.epic_links(g.repo_root(repo) / "main")
    return links.get(branch) or (links.get(base) if base else None)


def step_text(text: str) -> dict[str, str]:
    """The add-a-step box's text as --why / --what / --done-when: the lines under
    "Why:", "What:" and "Done when:" (text on the heading's own line too); text
    under no heading is What."""
    out, cur = {"why": [], "what": [], "done_when": []}, "what"
    heads = {"why": "why", "what": "what", "done when": "done_when"}
    for line in (text or "").splitlines():
        head, _, rest = line.partition(":")
        if head.strip().lower() in heads and _:
            cur = heads[head.strip().lower()]
            line = rest
        if line.strip():
            out[cur].append(line.rstrip())
    return {k: "\n".join(v).strip() for k, v in out.items()}


def default_summary(r: dict) -> str:
    """A stray's summary for a step made of it: its PR's title, else its folder's words."""
    if r["pr"] and r["pr"]["title"]:
        return r["pr"]["title"]
    name = r["worktrees"][0]["folder"].removeprefix("quick-") if r["worktrees"] else ""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|[-_.]+", " ", name).strip()


def status_cell(status: str) -> Text:
    return Text(status if len(status) <= 16 else status[:15] + "…", style=STATUS_LOOK.get(status.lower(), ""))


def epic_pr_cell(pr: dict | None) -> Text:
    """#12 open, approved · conflicts · → <base> when it goes elsewhere than it should."""
    if not pr:
        return Text("-", style=GRAY)
    text = Text(f"#{pr['number']} ", style="bold")
    look = {"OPEN": GRAY if pr["draft"] else BLUE, "MERGED": PURPLE, "CLOSED": GRAY}.get(pr["gh_state"], "")
    text.append(pr["state"], style=look)
    if pr["gh_state"] == "OPEN" and pr["mergeable"] == "conflicting":
        text.append(" conflicts", style=RED)
    if pr["elsewhere"]:
        text.append(f" → {pr['base']}", style=YELLOW)
    return text


def waits_cell(row: dict, closed: tuple[str, ...]) -> Text:
    """Each step it waits on: one not Done in yellow with its status, one Done greyed."""
    if not row["waits_on"]:
        return Text("-", style=GRAY)
    text = Text()
    for i, (key, status) in enumerate(row["waits_on"]):
        if i:
            text.append(", ", style=GRAY)
        if status.lower() in closed:
            text.append(f"{key} ✓", style=GRAY)
        else:
            text.append(f"{key} ({status})", style=f"bold {YELLOW}")
    return text


class EpicScreen(Screen):
    classic = False
    BINDINGS = [
        Binding("enter", "work", "open"),
        Binding("n", "add", "new"),
        Binding("space", "actions", "actions"),
        Binding("question_mark", "help", "help"),
        Binding("q", "app.quit", "quit"),
        Binding("escape", "back", "back"),
        Binding("b", "back", "board", show=False),
        Binding("a", "add", "add a step", show=False),
        Binding("m", "merge", "merge", show=False),
        Binding("d", "done", "done", show=False),
        Binding("s", "sort", "sort out", show=False),
        Binding("o", "open_pr", "PR", show=False),
        Binding("t", "open_ticket", "ticket", show=False),
        Binding("u", "nudge", "nudge", show=False),
        Binding("E", "app.epics", "epics", show=False),
        Binding("r", "reload", "refresh", show=False),
        Binding("l", "app.toggle_log", "log", show=False),
        Binding("j", "down", "down", show=False),
        Binding("k", "up", "up", show=False),
    ]

    def __init__(self, epic: str, repo: str | None = None):
        super().__init__()
        self.epic, self.repo = epic, repo
        self.plan: dict | None = None
        self.why = ""                  # why the plan could not be read, if it could not
        self.read_at: float | None = None
        self.lines: list = []          # what the table shows: [(key, cells)], to rebuild only on a change
        self.by_key: dict[str, dict] = {}

    def compose(self) -> ComposeResult:
        yield Top(id="top")
        yield DataTable(id="epic", cursor_type="row", zebra_stripes=False)
        yield Static("", id="detail")
        yield RichLog(id="log", wrap=False, markup=False, highlight=False, max_lines=500)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        set_columns(table, EPIC_COLUMNS)
        table.focus()
        fit(self)
        self.query_one("#log").set_class(self.app.log_open, "on")
        self.show()
        self.reload()
        self.set_interval(REMOTE_EVERY, self.reload)
        self.set_interval(HERDR_EVERY, self.show)  # the agents, from the board's herdr reads

    def on_resize(self, event) -> None:
        fit(self)

    @property
    def g(self):
        return self.app.g

    @work(thread=True, exclusive=True, group="epic")
    def reload(self) -> None:
        g = self.g
        try:
            plan, why = g.epic_plan(self.epic, self.repo), ""
        except (g.Fail, OSError) as e:
            plan, why = None, str(e)
        self.app.call_from_thread(self.loaded, plan, why)

    def loaded(self, plan: dict | None, why: str) -> None:
        if plan is not None or not self.plan:
            self.plan = plan
        self.why, self.read_at = why, time.time()
        if self.is_mounted:
            self.show()

    def action_reload(self) -> None:
        self.app.notify(f"Reading {self.epic} again…", timeout=2)
        self.reload()

    # --- showing ---------------------------------------------------------------

    def agent_of(self, w: dict) -> str:
        """A worktree's agent state, from the board's latest herdr read (every 2 s), else the plan's."""
        b = self.app.board
        if b.panes is None:
            return w["agent"]
        return self.g.tree_herdr(w["repo"], Path(w["path"]), b.spaces, b.panes)[1]

    def cells(self, r: dict) -> tuple:
        g = self.g
        ws = r["worktrees"]
        key = Text(r["key"] or "-", style="bold")
        if r["is_branch_ticket"]:
            key.append(" *", style=SKY)
        where = Text(", ".join(w["folder"] + (f" ({w['repo']})" if w["elsewhere"] else "") + (" (removal pending)" if w["pending"] else "")
                               for w in ws) or "-", style="" if ws else GRAY)
        summary = r["summary"] if len(r["summary"]) <= 60 else r["summary"][:59] + "…"
        cells = (key, status_cell(r["status"]), where, agent_cell(self.agent_of(ws[0]) if ws else "-"), epic_pr_cell(r["pr"]),
                 waits_cell(r, g.CLOSED_STATUSES), Text(summary))
        if r["status"].lower() in g.CLOSED_STATUSES and not ws:
            for cell in cells:
                cell.stylize("dim")
        return cells

    def show(self) -> None:
        if not self.is_mounted:
            return
        plan, lines, by_key = self.plan, [], {}
        if plan:
            steps = [r for r in plan["rows"] if not r["stray"]]
            strays = [r for r in plan["rows"] if r["stray"]]
            for r in steps:
                by_key[r["key"]] = r
                lines.append((r["key"], self.cells(r)))
            if plan["jira"]:
                lines.append((ADD_ROW, (Text("+ add a step", style=f"bold {GREEN}"), Text(""), Text(""), Text(""), Text(""), Text(""),
                                        Text(f"a child Task of {plan['epic']}, created in Jira (a)", style=GRAY))))
            if strays:
                why = f"not a child of {plan['epic']}: cut from {plan['branch']}" if plan["jira"] else "known here (Jira not read)"
                lines.append(("rule", (Text(f"── {why}", style=GRAY), Text(""), Text(""), Text(""), Text(""), Text(""), Text(""))))
            for r in strays:
                k = f"stray\0{r['worktrees'][0]['path']}"
                by_key[k] = r
                lines.append((k, self.cells(r)))
        self.by_key = by_key
        signature = [(k, tuple(str(c) for c in cells)) for k, cells in lines]
        if signature != [(k, tuple(str(c) for c in cells)) for k, cells in self.lines]:
            table = self.query_one(DataTable)
            keep = self.selected_key()
            self.lines = lines
            set_columns(table, EPIC_COLUMNS)  # re-added: a column shrinks back after a wide cell
            for k, cells in lines:
                table.add_row(*cells, key=k)
            keys = [k for k, _ in lines]
            if keep in keys:
                table.move_cursor(row=keys.index(keep), animate=False)
        self.show_info()
        self.show_detail()

    def selected_key(self) -> str | None:
        table = self.query_one(DataTable)
        if not self.lines or table.cursor_row is None or table.cursor_row >= len(self.lines):
            return None
        return self.lines[table.cursor_row][0]

    def current(self) -> dict | None:
        return self.by_key.get(self.selected_key() or "")

    def show_info(self) -> None:
        if not self.query("#info"):
            return
        plan = self.plan
        text = Text(no_wrap=True)
        text.append("grove", style=f"bold {BLUE}")
        text.append("  ·  epic  ", style=GRAY)
        text.append(self.epic, style="bold")
        if plan and plan["jira"]:
            text.append(f"  {plan['summary']}  ")
            text.append_text(status_cell(plan["status"]))
        text.append("\n")
        if not plan:
            text.append(f"not read: {self.why}" if self.why else "reading…", style=RED if self.why else GRAY)
            self.query_one("#info", Static).update(text)
            return
        if plan["branch"]:
            text.append("integration branch  ", style=GRAY)
            text.append(plan["branch"], style="bold")
            text.append(f" ({plan['repo']})", style=GRAY)
            if plan["ahead"] is not None:
                text.append(f"  ·  {plan['ahead']} ahead of main, ", style=GRAY)
                text.append(f"{plan['behind']} behind", style=YELLOW if plan["behind"] else GRAY)
            text.append("\nintegration PR  ", style=GRAY)
            if plan["pr"]:
                text.append_text(epic_pr_cell(plan["pr"]))
            else:
                text.append("none yet" + (f" ({plan['pr_why']})" if plan["pr_why"] else ""), style=GRAY)
        else:
            text.append(f"no integration branch recorded{' in ' + plan['repo'] if plan['repo'] else ''}: "
                        f"grove epic {self.epic} --link <branch> records one", style=YELLOW)
        text.append("\n")
        if plan["jira"]:
            text.append(f"{plan['done']} of {plan['steps']} steps done", style="bold")
            nxt = next((r["key"] for r in plan["rows"] if not r["stray"] and not r["is_branch_ticket"] and not r["worktrees"]
                        and r["status"].lower() == "backlog" and not self.g.open_waits(r)), None)
            if nxt:
                text.append(f"  ·  next: {nxt} (Enter on it starts it)", style=GREEN)
            elif plan["steps"] and plan["done"] == plan["steps"]:
                text.append("  ·  every step done: when the result satisfies you, the epic is ready (/epic finish in its tab"
                            + (f" marks #{plan['pr']['number']} ready" if plan["pr"] else "") + ")", style=GREEN)
        else:
            text.append(f"Jira not read ({plan['jira_why']}): the steps are Jira's", style=YELLOW)
        notes = list(plan["warnings"])
        if plan["herdr_why"] and self.app.board.panes is None:
            notes.append(f"no agent state ({plan['herdr_why']})")
        if self.why:
            notes.append(f"last read failed: {self.why}")
        if self.read_at:
            notes.append(f"read {ago(time.time() - self.read_at)} ago; r reads again")
        if notes:
            text.append("\n" + "  ·  ".join(notes), style=GRAY)
        self.query_one("#info", Static).update(text)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self.show_detail()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_work()

    def show_detail(self) -> None:
        detail = self.query_one("#detail", Static)
        r, plan, g = self.current(), self.plan, self.g
        if not r and self.selected_key() == ADD_ROW:
            detail.update(Text(f"Enter or a adds a step: its summary here, grove creates it in Jira as a child Task of {self.epic} "
                               "(Backlog, assigned to you, the epic's labels, the Why / What / Done when template); then the epic "
                               "tab's claude can flesh it out, screenshots and all.", style=GRAY))
            return
        if not r:
            if self.selected_key() == "rule":
                detail.update(Text("Worktrees cut from the integration branch that are no child of the epic: a follow-up "
                                   "(a quick change dialing the result in) belongs here; a step should be a child in Jira.", style=GRAY))
            else:
                detail.update(Text("Reading the plan…" if not plan else "No children yet: every step is a child Task of the epic.",
                                   style=GRAY))
            return
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(r["key"] or r["worktrees"][0]["folder"], style="bold")
        text.append(f"  {r['summary']}" if r["summary"] else ("  the integration branch's own ticket" if r["is_branch_ticket"] else ""))

        def line(label: str) -> None:
            text.append(f"\n{label:<9}", style=GRAY)
        line("Status")
        text.append_text(status_cell(r["status"]))
        if r["is_branch_ticket"]:
            text.append("  ·  the integration branch's own ticket: its work is the epic tab's", style=GRAY)
        if r["waits_on"]:
            line("Waits on")
            text.append_text(waits_cell(r, g.CLOSED_STATUSES))
        for w in r["worktrees"]:
            line("Worktree")
            text.append(w["path"])
            text.append(f"  ·  agent {self.agent_of(w)}", style=GRAY)
        if r["pr"]:
            line("PR")
            text.append_text(epic_pr_cell(r["pr"]))
            if r["pr"]["url"]:
                text.append(f"  {r['pr']['url']}  ", style=Style(color=SKY, link=r["pr"]["url"]))
        if r["key"]:
            line("Ticket")
            url = g.jira_browse(r['key'])
            text.append(f"{url}  ", style=Style(color=SKY, link=url))
        line("Enter")
        text.append(self.enter_says(r), style=GRAY)
        if (keys := self.keys_say(r)):
            line("Keys")
            text.append(keys, style=GRAY)
        detail.update(text)

    def keys_say(self, r: dict) -> str:
        """What m, d and s do on this row, when they do something."""
        g, pr, branch = self.g, r["pr"], (self.plan or {}).get("branch")
        if r["stray"]:
            return "s: keep it as a follow-up, or add a step for it"
        if r["is_branch_ticket"]:
            return ""
        done = r["status"].lower() in g.CLOSED_STATUSES
        says = []
        if pr and not pr["elsewhere"] and pr["gh_state"] == "OPEN":
            says.append(f"m merges #{pr['number']} into {branch}, then {r['key']} Done")
        elif pr and pr["gh_state"] == "MERGED" and not done:
            says.append(f"m: #{pr['number']} is merged, so m pulls {branch} and moves {r['key']} to Done")
        elif not done:
            says.append("d marks it Done (a step done on the branch itself, no PR of its own)")
        if not done:
            says.append("s if it is no step")
        return "  ·  ".join(says)

    def enter_says(self, r: dict) -> str:
        g = self.g
        if r["worktrees"]:
            return "its herdr workspace (opened with claude if none is)"
        if r["stray"] or r["is_branch_ticket"]:
            return "nothing: no worktree here"
        if r["status"].lower() in g.CLOSED_STATUSES:
            return f"nothing to start ({r['status']}): its PR, its ticket, or a follow-up cut from {self.plan['branch']}"
        waits = g.open_waits(r)
        return ("start it: " + (f"it waits on {', '.join(k for k, _ in waits)}, not Done yet (asked first); " if waits else "")
                + f"cut from {self.plan['branch']}, its claude briefed")

    # --- keys --------------------------------------------------------------------

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_help(self) -> None:
        self.app.notify(("" if self.classic else keys_help(type(self))) + EPIC_HELP, title=f"grove tui · epic {self.epic}", timeout=20)

    def action_down(self) -> None:
        self.query_one(DataTable).action_cursor_down()

    def action_up(self) -> None:
        self.query_one(DataTable).action_cursor_up()

    @work(exclusive=True, group="menu")
    async def action_actions(self) -> None:
        r = self.current()
        items = []
        if r and self.plan:
            items.append(("work", "Work on it (start, or open its workspace)", "enter"))
            if r["pr"]:
                items += [("open_pr", "Open the PR", "o"), ("merge", "Merge the PR into the branch", "m"), ("nudge", "Nudge reviewers", "u")]
            if r["key"]:
                items.append(("open_ticket", "Open the ticket", "t"))
            items += [("done", "Mark Done", "d"), ("sort", "Sort out", "s")]
        items += [("add", "Add a step", "n"), ("reload", "Read the plan again", "r"), ("app.epics", "Another epic", "E"), ("back", "Back to the board", "Esc")]
        await run_menu(self, f"epic {self.epic}", items, "Each key also works by itself.")

    def action_work(self) -> None:
        if self.selected_key() == ADD_ROW:
            self.action_add()
            return
        r = self.current()
        if r and self.plan:
            self.app.epic_work(self, r)

    def action_add(self) -> None:
        if self.plan:
            self.app.epic_add(self)

    def action_merge(self) -> None:
        r = self.current()
        if r and self.plan:
            self.app.epic_merge(self, r)

    def action_done(self) -> None:
        r = self.current()
        if r and self.plan:
            self.app.epic_mark_done(self, r)

    def action_sort(self) -> None:
        r = self.current()
        if r and self.plan:
            self.app.epic_sort(self, r)

    def action_open_ticket(self) -> None:
        r = self.current()
        if not r or not r["key"]:
            self.app.notify("No ticket for this row.", severity="warning")
            return
        self.app.browse(self.g.jira_browse(r['key']))

    def action_open_pr(self) -> None:
        r = self.current()
        if not r or not r["pr"]:
            self.app.notify("No PR for this row" + ("" if not r else " yet") + ".", severity="warning")
            return
        self.app.browse(r["pr"]["url"])

    def action_nudge(self) -> None:
        r = self.current()
        if not r:
            return
        b = self.app.board
        pr = next((p for p in b.mine if r["pr"] and p.get("url") == r["pr"]["url"]), None)
        if not pr:
            why = ("it has no PR" if not r["pr"] else "your PRs are not read yet" if "remote" not in b.when else
                   f"your PRs not read ({b.mine_why})" if b.mine_why else "its PR is not an open one of yours (as last read)")
            self.app.notify(f"u nudges the reviewers of one of your open PRs: {why}.", severity="warning", timeout=10)
            return
        self.app.nudge_row(pr)


# --- the app ------------------------------------------------------------------------

# --- linked machines --------------------------------------------------------------

# Other machines' groves on the same board (grove_peers: peers.local.json, one
# bridge per machine, bridge protocol 1). Their rows carry "peer", the
# machine's name; every key on such a row goes to that machine's bridge
# (grove.do, send, keys, watch), never to this machine's grove or herdr.

def peers_module():
    """grove_peers, imported, or loaded from beside this file: an install made
    before it existed maps only the modules it had then (uv tool install
    --editable), and linking needs no reinstall for that alone."""
    try:
        import grove_peers
        return grove_peers
    except ImportError:
        path = Path(__file__).with_name("grove_peers.py")
        spec = importlib.util.spec_from_file_location("grove_peers", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["grove_peers"] = mod
        spec.loader.exec_module(mod)
        return mod


def here_name() -> str:
    """This machine's name, short (the MACHINE column of its own rows)."""
    return (platform.node() or "here").split(".")[0]


PEER_LOOK = {"online": ("●", GREEN), "connecting": ("◌", GRAY), "offline": ("○", GRAY), "refused": ("✕", RED), "too old": ("✕", YELLOW)}


def machine_cell(row: dict, links: dict) -> Text:
    link = links.get(row.get("peer") or "")
    if not link:
        return Text(here_name()[:12], style=GRAY)
    return Text(link.peer.badge, style=f"bold {link.peer.color}")


def peer_health(link, now: float) -> Text:
    """One machine's health for the header: ● Lab 6, ○ Desk offline 2m: no answer."""
    s = link.state
    mark, colour = PEER_LOOK.get(s.status, ("?", GRAY))
    text = Text(f"{mark} ", style=colour)
    text.append(link.peer.badge, style=f"bold {link.peer.color}")
    if s.status == "online":
        text.append(f" {len(s.rows)}" if s.board_read else " …", style=GRAY)
        herdr = s.herdr or {}
        if herdr and not herdr.get("connected", True):
            text.append(" no herdr", style=YELLOW)
        if s.board_error:
            text.append(f" {s.board_error[:60]}", style=YELLOW)
    else:
        heard = f", heard {ago(now - s.heard)} ago" if s.heard and s.status != "connecting" else ""
        text.append(f" {s.status}" + (f" {ago(now - s.since)}" if s.status == "offline" else "") + heard, style=GRAY)
        if s.error and s.status != "connecting":
            text.append(f": {s.error[:70]}", style=GRAY)
    return text


def peer_pr_cell(row: dict, read: bool) -> Text:
    pr = row["pr"]
    if row["kind"] == "review":
        if not pr:
            return Text("-", style=GRAY)
        review = pr.get("review", "")
        text = Text(f"#{pr['number']} ", style="bold")
        text.append(review.removeprefix("PR "), style=SKY if "open" in review else GRAY)
        return text
    if not pr:
        return Text("…" if not read else "-", style=GRAY)
    text = Text(f"#{pr['number']} ", style="bold")
    state = "draft" if pr.get("isDraft") and pr["state"] == "OPEN" else pr["state"].lower()
    text.append(state, style={"open": BLUE, "draft": GRAY, "merged": PURPLE, "closed": GRAY}.get(state, ""))
    if pr["state"] == "OPEN":
        passed, failed, pending = pr["_checks"]
        total = passed + failed + pending
        if failed:
            text.append(f" ✗ {failed}/{total}", style=RED)
        elif pending:
            text.append(f" ⋯ {passed}/{total}", style=YELLOW)
        elif total:
            text.append(f" ✓ {passed}/{total}", style=GREEN)
        decision = pr.get("reviewDecision") or ""
        if decision == "APPROVED":
            text.append(" approved", style=GREEN)
        elif decision == "CHANGES_REQUESTED":
            text.append(" changes", style=RED)
    return text


def peer_cells(row: dict, link, grouped: bool, nested: bool, now: float) -> tuple[Text, ...]:
    """A remote row's cells, column for column as a local one's (BOARD_COLUMNS)."""
    read = link.state.remote
    folder = folder_cell(row, grouped, nested)
    state = Text(row["state"], style=STATE_LOOK.get(row["state"], "")) if row["state"] else Text("…" if not read else "-", style=GRAY)
    model = Text(row["model"] or "-", style="" if row["model"] else GRAY)
    running = (Text(" ".join(row["urls"]), style=GREEN) if row["urls"] else Text("running", style=GREEN)) if row["is_running"] \
        else Text("-", style=GRAY)
    return (folder, state, agent_cell(row["agent"]), model, Text(row["where"], style=GRAY if row["where"] == "-" else ""),
            running, ticket_cell(row, True, read), peer_pr_cell(row, read), base_cell(row))


# A terminal's colours as pyte names them, as Rich does.
PYTE_COLOURS = {"black": "black", "red": "red", "green": "green", "brown": "yellow", "yellow": "yellow", "blue": "blue",
                "magenta": "magenta", "cyan": "cyan", "white": "white"}
HEX_RE = re.compile(r"^[0-9a-fA-F]{6}$")


def pyte_colour(c: str) -> str | None:
    if not c or c == "default":
        return None
    if c in PYTE_COLOURS:
        return PYTE_COLOURS[c]
    if c.startswith("bright") and c[6:] in PYTE_COLOURS:
        return "bright_" + PYTE_COLOURS[c[6:]]
    return f"#{c}" if HEX_RE.match(c) else None


def screen_text(screen) -> Text:
    """A pyte screen as Rich text, colours and all, with its cursor shown."""
    text = Text(no_wrap=True, end="")
    styles: dict = {}
    cursor = None if screen.cursor.hidden else (screen.cursor.y, screen.cursor.x)
    for y in range(screen.lines):
        line = screen.buffer[y]
        run, run_key = [], None
        for x in range(screen.columns):
            ch = line[x]
            if ch.data == "":  # the second cell of a wide character
                continue
            key = (ch.fg, ch.bg, ch.bold, ch.italics, ch.underscore, ch.reverse != ((y, x) == cursor))
            if key != run_key:
                if run:
                    text.append("".join(run), styles[run_key])
                run, run_key = [], key
                if key not in styles:
                    styles[key] = Style(color=pyte_colour(key[0]), bgcolor=pyte_colour(key[1]), bold=key[2] or None,
                                        italic=key[3] or None, underline=key[4] or None, reverse=key[5] or None)
            run.append(ch.data)
        if run:
            text.append("".join(run), styles[run_key])
        if y + 1 < screen.lines:
            text.append("\n")
    return text


def peer_detail(row: dict, link) -> Text:
    """The pane under the board for another machine's row: what its bridge says of it."""
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append(row["folder"], style="bold")
    text.append(f"  ({row['repo']}, on ", style=GRAY)
    text.append(link.peer.name, style=f"bold {link.peer.color}")
    grove = row["grove_name"] if row["grove_name"] and row["grove_name"] != link.peer.name else ""
    text.append((f" · {grove}" if grove else "") + ")", style=GRAY)
    if row["pending"]:
        text.append("  removal pending there", style=YELLOW)
    elif row["state"]:
        text.append("  ")
        text.append(row["state"], style=STATE_LOOK.get(row["state"], ""))

    def line(label: str) -> None:
        text.append(f"\n{label:<8}", style=GRAY)

    if row["ticket"]:
        line("Ticket")
        text.append(row["ticket"], style="bold")
        if row["ticket_url"]:
            text.append("  ")
            text.append(row["ticket_url"], style=Style(color=SKY, link=row["ticket_url"]))
        text.append(f"  {row['status'] or '…'}")
        if row["ticket_summary"]:
            text.append(f"  “{row['ticket_summary']}”")
    if row["epic"]:
        line("Epic")
        text.append(row["epic"], style="bold")
        text.append("  ·  its integration branch" if row["epic_branch"] else f"  ·  cut from {row['base']}", style=GRAY)
    pr = row["pr"]
    if pr:
        line("PR")
        if row["kind"] == "review":
            text.append(f"#{pr['number']}  {pr['review'].removeprefix('PR ')}")
        else:
            state = "draft" if pr.get("isDraft") and pr["state"] == "OPEN" else pr["state"].lower()
            text.append(f"#{pr['number']} {state} → {row['base'] or '?'}")
            if pr.get("url"):
                text.append("  ")
                text.append(pr["url"], style=Style(color=SKY, link=pr["url"]))
            passed, failed, pending = pr["_checks"]
            if pr["state"] == "OPEN" and passed + failed + pending:
                parts = [f"{n} {w}" for n, w in ((failed, "failing"), (pending, "pending"), (passed, "passed")) if n]
                text.append("  ·  checks " + ", ".join(parts), style=RED if failed else "")
            decision = (pr.get("reviewDecision") or "").lower().replace("_", " ")
            if decision and pr["state"] == "OPEN":
                text.append(f"  ·  {decision}")
            if pr.get("title"):
                text.append(f"  “{pr['title']}”")
    gs = row["git"]
    line("Branch")
    text.append(row["branch"] or "detached", style="bold" if row["branch"] else GRAY)
    if gs.get("ahead") is not None:
        text.append(f"  {gs['ahead']} ahead, {gs['behind']} behind {gs['base'] or 'its base'}")
    if gs.get("dirty"):
        text.append(f"  ·  {gs['dirty']} uncommitted", style=YELLOW)
    line("Agent")
    panes = link.panes_of(row["workspace"])
    if not row["workspace"]:
        text.append("no workspace open there: Enter opens one (grove open on " + link.peer.name + ")", style=GRAY)
    elif not panes:
        text.append(f"its workspace's panes are not in {link.peer.name}'s session", style=GRAY)
    for i, pane in enumerate(panes[:3]):
        if i:
            text.append("  ·  ", style=GRAY)
        if pane.get("agent"):
            text.append_text(agent_cell(f"{pane.get('status', 'unknown')} {pane['agent']}"))
        else:
            text.append(pane.get("name", pane["pane_id"]))
        text.append(f" ({pane.get('tab', '')})", style=GRAY)
    if panes:
        text.append("  ·  Enter shows it here", style=GRAY)
    if row["model"]:
        line("Model")
        text.append(row["model"])
    if row["is_running"]:
        line("Running")
        text.append(" ".join(row["urls"]) or "something grove started", style=GREEN)
        text.append(f"  ·  on {link.peer.name}  ·  v stops it", style=GRAY)
    line("Path")
    text.append(f"{row['path']}", style=GRAY)
    line("Keys")
    text.append("Enter its agent, here  ·  o PR  ·  t ticket  ·  f finish  ·  m model  ·  c park  ·  x remove  ·  v stop"
                f"  ·  each through {link.peer.name}'s grove bridge", style=GRAY)
    return text


PANE_HELP = ("Type, and Enter sends it to the agent (an empty Enter presses Enter) · Tab: keys go straight to the pane "
             "(arrows, Enter, Esc, digits: a dialog's choices), Tab again to type · Esc: back to the board")


class PaneScreen(Screen):
    """A remote agent's pane, live: herdr's screen streamed by the machine's
    bridge (watch: frames of ANSI bytes, read-only, never resizing the
    desktop's pane), drawn through a terminal emulator (pyte), with a line to
    type into it (send) and a mode that passes keys straight through (keys)."""

    BINDINGS = [Binding("tab", "toggle_mode", "keys / type", priority=True),
                Binding("escape", "leave", "back", priority=True)]

    def __init__(self, link, row: dict, pane: dict):
        super().__init__()
        self.link, self.row, self.pane = link, row, pane
        self.keys_mode = False
        self.closed_why = ""
        self.screen_ = None
        self.stream = None
        self.drawn_at = 0.0
        self.draw_due = False

    def compose(self) -> ComposeResult:
        yield Static("", id="pane-head")
        yield Static("", id="pane-term")
        yield Input(placeholder=f"to {self.pane.get('agent') or self.pane.get('name', 'the pane')} on {self.link.peer.name}",
                    id="pane-input")
        yield Static(Text(PANE_HELP, style=GRAY), id="pane-keys")

    def on_mount(self) -> None:
        import pyte  # only for a remote pane: the rest of grove tui runs without it
        term = self.query_one("#pane-term", Static)
        term.can_focus = True
        cols = max(20, min(400, (self.size.width or 100) - 2))
        rows = max(5, min(200, (self.size.height or 30) - 5))
        self.screen_ = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen_)
        self.query_one("#pane-input", Input).focus()
        self.call_after_refresh(self.show_head)  # not mounted yet while on_mount runs
        self.start_watch(cols, rows)

    @work(group="pane")
    async def start_watch(self, cols: int, rows: int) -> None:
        try:
            await self.link.watch(self.pane["pane_id"], cols, rows, self.take)
        except peers_module().Refused as e:
            self.closed_why = str(e)
            self.show_head()

    def on_unmount(self) -> None:
        if self.link.pane_sink == self.take:
            asyncio.ensure_future(self.link.unwatch())

    def take(self, msg: dict) -> None:
        import base64
        if msg.get("pane") != self.pane["pane_id"]:
            return
        if msg["t"] == "closed":
            self.closed_why = msg.get("reason") or "closed"
            self.show_head()
            return
        try:
            data = base64.b64decode(msg.get("bytes") or "")
        except ValueError:
            return
        width, height = msg.get("width"), msg.get("height")
        if msg.get("full"):
            self.screen_.reset()
        if isinstance(width, int) and isinstance(height, int) and (width, height) != (self.screen_.columns, self.screen_.lines):
            self.screen_.resize(height, width)
        self.stream.feed(data)
        self.closed_why = ""
        self.schedule_draw()

    def schedule_draw(self) -> None:
        """At most 20 draws a second: a busy pane sends many small frames."""
        if self.draw_due:
            return
        wait = max(0.01, 0.05 - (time.time() - self.drawn_at))
        self.draw_due = True
        self.set_timer(wait, self.draw)

    def draw(self) -> None:
        self.draw_due = False
        self.drawn_at = time.time()
        if self.is_mounted:
            self.query_one("#pane-term", Static).update(screen_text(self.screen_))

    def current_pane(self) -> dict:
        return next((p for p in self.link.state.panes if p.get("pane_id") == self.pane["pane_id"]), self.pane)

    def show_head(self) -> None:
        if not self.is_mounted:
            return
        pane, row, s = self.current_pane(), self.row, self.link.state
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(self.link.peer.badge, style=f"bold {self.link.peer.color}")
        text.append(f"  {row['repo']}/{row['folder']}", style="bold")
        if pane.get("agent"):
            text.append("  ·  ")
            text.append_text(agent_cell(f"{pane.get('status', 'unknown')} {pane['agent']}"))
        text.append(f"  ·  {pane.get('workspace', '')} · {pane.get('tab', '')} ({pane['pane_id']})", style=GRAY)
        if s.status != "online":
            text.append(f"  ·  {self.link.peer.name} is {s.status}: the view comes back when it does", style=YELLOW)
        elif self.closed_why:
            text.append(f"  ·  not showing: {self.closed_why}", style=YELLOW)
        text.append("  ·  " + ("KEYS go to the pane (Tab: type instead)" if self.keys_mode else "typing (Tab: keys)"),
                    style=f"bold {YELLOW}" if self.keys_mode else GRAY)
        self.query_one("#pane-head", Static).update(text)

    def action_toggle_mode(self) -> None:
        self.keys_mode = not self.keys_mode
        (self.query_one("#pane-term") if self.keys_mode else self.query_one("#pane-input")).focus()
        self.show_head()

    def action_leave(self) -> None:
        if self.keys_mode:
            self.press_key("escape", None)
            return
        self.app.pop_screen()

    def on_key(self, event) -> None:
        if not self.keys_mode or event.key in ("tab",):
            return
        event.stop()
        event.prevent_default()
        self.press_key(event.key, event.character)

    @work(group="pane-type")
    async def press_key(self, key: str, char: str | None) -> None:
        how = peers_module().bridge_key(key, char)
        if not how:
            self.app.notify(f"{key}: not a key the bridge can press.", severity="warning", timeout=4)
            return
        kind, value = how
        try:
            if kind == "keys":
                await self.link.press(self.pane["pane_id"], [value])
            else:
                await self.link.type_text(self.pane["pane_id"], value)
        except peers_module().Refused as e:
            self.app.notify(f"{self.link.peer.name}: {e}", severity="error", timeout=8)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value
        event.input.value = ""
        self.send_line(text)

    @work(group="pane-type")
    async def send_line(self, text: str) -> None:
        try:
            if text:
                await self.link.type_text(self.pane["pane_id"], text, submit=True)
            else:
                await self.link.press(self.pane["pane_id"], ["enter"])
        except peers_module().Refused as e:
            self.app.notify(f"{self.link.peer.name}: {e}", severity="error", timeout=8)


class ClassicBoardScreen(BoardScreen, inherit_bindings=False):
    """--classic: today's board keys and footer, as they were before GH-24, kept as they were
    (but X, which wraps up here too: the prune it replaces is gone)."""
    classic = True
    BINDINGS = [
        Binding("tab", "app.focus_next", "next", show=False),
        Binding("shift+tab", "app.focus_previous", "previous", show=False),
        Binding("q", "app.quit", "quit"),
        Binding("n", "app.new_work", "new"),
        Binding("enter", "open", "open", show=False),
        Binding("o", "open_pr", "PR"),
        Binding("t", "open_ticket", "ticket"),
        Binding("f", "finish", "finish"),
        Binding("m", "model", "model"),
        Binding("x", "remove", "remove"),
        Binding("X", "wrap_up", "wrap up"),
        Binding("c", "park", "park"),
        Binding("u", "nudge", "nudge", show=False),
        Binding("v", "serve", "serve"),
        Binding("w", "web", "web"),
        Binding("p", "app.repos", "repos"),
        Binding("slash", "filter", "filter"),
        Binding("a", "needs_you", "needs you"),
        Binding("R", "reviews", "reviews"),
        Binding("P", "mine", "my PRs"),
        Binding("e", "epic", "epic"),
        Binding("E", "app.epics", "epics", show=False),
        Binding("M", "machine", "machine", show=False),
        Binding("A", "add_machine", "add a machine", show=False),
        Binding("question_mark", "help", "help"),
        Binding("escape", "clear", "clear", show=False),
        Binding("g", "group", "group", show=False),
        Binding("s", "sort", "sort", show=False),
        Binding("r", "app.refresh", "refresh", show=False),
        Binding("l", "app.toggle_log", "log", show=False),
        Binding("j", "down", "down", show=False),
        Binding("k", "up", "up", show=False),
    ]


class ClassicEpicScreen(EpicScreen, inherit_bindings=False):
    """--classic: today's epic keys and footer, as they were before GH-24, kept as they were."""
    classic = True
    BINDINGS = [
        Binding("tab", "app.focus_next", "next", show=False),
        Binding("shift+tab", "app.focus_previous", "previous", show=False),
        Binding("q", "app.quit", "quit"),
        Binding("b", "back", "board"),
        Binding("escape", "back", "board", show=False),
        Binding("enter", "work", "work on it", show=False),
        Binding("a", "add", "add a step"),
        Binding("m", "merge", "merge"),
        Binding("d", "done", "done"),
        Binding("s", "sort", "sort out"),
        Binding("o", "open_pr", "PR"),
        Binding("t", "open_ticket", "ticket"),
        Binding("u", "nudge", "nudge", show=False),
        Binding("E", "app.epics", "epics", show=False),
        Binding("r", "reload", "refresh"),
        Binding("question_mark", "help", "help"),
        Binding("l", "app.toggle_log", "log", show=False),
        Binding("j", "down", "down", show=False),
        Binding("k", "up", "up", show=False),
    ]


class ClassicReposScreen(ReposScreen, inherit_bindings=False):
    """--classic: today's repos keys and footer, as they were before GH-24, kept as they were."""
    classic = True
    BINDINGS = [
        Binding("tab", "app.focus_next", "next", show=False),
        Binding("shift+tab", "app.focus_previous", "previous", show=False),
        Binding("q", "app.quit", "quit"),
        Binding("b", "back", "board"),
        Binding("escape", "back", "board", show=False),
        Binding("space", "toggle", "on/off here"),
        Binding("e", "edit", "rules"),
        Binding("u", "undo", "undo override", show=False),
        Binding("a", "add", "add repo"),
        Binding("c", "clone", "clone", show=False),
        Binding("p", "pull", "pull"),
        Binding("f", "fetch", "fetch"),
        Binding("i", "install", "install", show=False),
        Binding("E", "app.epics", "epics", show=False),
        Binding("question_mark", "help", "help"),
        Binding("l", "app.toggle_log", "log", show=False),
        Binding("r", "reload", "reload", show=False),
    ]


def screen_classes(classic: bool) -> dict:
    return ({"board": ClassicBoardScreen, "epic": ClassicEpicScreen, "repos": ClassicReposScreen} if classic else
            {"board": BoardScreen, "epic": EpicScreen, "repos": ReposScreen})


class GroveTui(App, inherit_bindings=False):
    TITLE = "grove"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: ansi_default; }
    #top { height: auto; }
    #logo { width: auto; height: auto; padding: 1 2 0 1; }
    #logo-line { width: auto; height: 1; padding: 0 1; display: none; }
    #info { width: 1fr; height: auto; padding: 1 1 0 2; text-wrap: nowrap; text-overflow: ellipsis; }
    .compact #logo { display: none; }
    .compact #logo-line { display: block; }
    .compact #info { padding: 0 1; }
    #filter { display: none; margin: 0 1; border: round #3468b2; background: ansi_default; }
    #filter.on { display: block; }
    DataTable { height: 1fr; margin: 1 1 0 1; background: ansi_default; scrollbar-size-vertical: 1; }
    DataTable > .datatable--header { background: ansi_default; color: #8a9099; text-style: bold; }
    DataTable > .datatable--cursor { background: #1f3a63; }
    DataTable > .datatable--hover { background: ansi_default; }
    #detail { height: auto; max-height: 10; margin: 0 1; padding: 0 1; border-top: solid #3468b2; background: ansi_default;
              text-wrap: nowrap; text-overflow: ellipsis; }
    #log { display: none; height: 10; margin: 0 1; border-top: solid #3a3f45; background: ansi_default; }
    #log.on { display: block; }
    Footer { background: ansi_default; }
    #pane-head { height: 1; margin: 0 1; text-wrap: nowrap; text-overflow: ellipsis; }
    #pane-term { height: 1fr; margin: 0 1; background: ansi_default; overflow: hidden; }
    #pane-input { margin: 0 1; border: round #3468b2; background: ansi_default; }
    #pane-keys { height: auto; margin: 0 1; }
    ModalScreen { align: center middle; background: rgba(0, 0, 0, 0.6); }
    .dialog { width: 88; max-width: 95%; height: auto; max-height: 90%; padding: 1 2; border: round #3468b2; background: #0d1420; }
    .dialog.wide { width: 100; }
    .dialog.full { width: 100%; max-width: 100%; }
    .dialog #mine, .dialog #wrap { height: auto; max-height: 20; margin: 0; background: #0d1420; }
    .dialog #wrap-detail { height: auto; min-height: 2; margin-top: 1; }
    .dialog .title { margin-bottom: 1; }
    .dialog .note { margin-bottom: 1; }
    .dialog OptionList { height: auto; max-height: 18; border: none; background: #0d1420; }
    .dialog OptionList > .option-list--option-highlighted { background: #1f3a63; }
    .dialog Input { border: round #3468b2; background: #0d1420; }
    .dialog TextArea { height: 10; border: round #3468b2; background: #0d1420; }
    .dialog .error { height: auto; }
    .dialog .keys { margin-top: 1; }
    .dialog .buttons { height: auto; margin-top: 1; }
    .dialog Button { margin-right: 2; }
    """

    def __init__(self, g, only: str | None = None, start: str = "board", classic: bool = False):
        super().__init__(ansi_color=True)
        self.g, self.start, self.classic = g, start, classic
        self.screens = screen_classes(classic)
        self.logo = load_logo(g)
        self.board = Board(g, only)
        self.grouped, self.only_needs, self.sort, self.filter = True, False, "repo", ""
        self.used: dict[str, float] = {}  # the used sort's order: each row's use when it was taken (by_use)
        self.retake: dict[str, tuple[int, float]] = {}  # after r, by machine: its boards then, and until when
        self.shown: list = []
        self.row_by_key: dict[str, dict] = {}
        self.selected: str | None = None
        # Typed secret requests waiting on this machine's bridge (grove_secret.pending_requests): pinned on the board, Enter opens the link.
        self.secrets: list[dict] = []
        self.board_screen = self.screens["board"]()
        self.log_open = False
        self.undecided: dict[tuple, list[str]] = {}  # Board.undecided, as of the last show
        self.wrapping = False  # a wrap-up is running: one at a time
        # Linked machines (grove_peers): one link per enabled peer, run once mounted.
        self.machine: str | None = None   # M: None every machine, "" this one, else a peer's name
        self.peer_rows: list[dict] = []
        self.peer_errors: list[str] = []
        self.links: dict = {}
        self.peer_show_due = False
        self.load_peers()

    def load_peers(self) -> None:
        """peers.local.json's enabled peers, each a link (not connected yet); what is wrong with the file, said in the header."""
        try:
            gp = peers_module()
            peers, self.peer_errors = gp.load_peers(gp.peers_path(self.g))
        except Exception as e:  # noqa: BLE001 - a broken peers file must not keep the board from opening
            peers, self.peer_errors = [], [f"linked machines: {type(e).__name__}: {e}"]
        peers = [p for p in peers if p.enabled]
        if not peers:
            return
        missing = [m for m in ("websockets", "pyte") if importlib.util.find_spec(m) is None]
        if missing:
            self.peer_errors.append(f"linked machines need {' and '.join(missing)}, which this grove install does not have yet: "
                                    f'uv tool install --editable --reinstall "{self.g.ENGINE_HOME}"')
            return
        self.links = {p.name: gp.PeerLink(p, on_change=self.peer_changed) for p in peers}

    def peer_changed(self) -> None:
        """A machine's status, groves, rows or panes changed: the board again, at most every 0.2 s."""
        if self.peer_show_due:
            return
        self.peer_show_due = True
        self.set_timer(0.2, self.peer_show)

    def peer_show(self) -> None:
        self.peer_show_due = False
        self.show()
        if isinstance(self.screen, PaneScreen):
            self.screen.show_head()

    def all_rows(self) -> list[dict]:
        """Every row the board has: this machine's, in its trees' order, then each linked machine's."""
        b = self.board
        local = [self.row_by_key[k] for r, p, _ in b.trees if (k := f"{r}\0{p}") in self.row_by_key]
        return local + self.peer_rows

    def machine_rank(self, row: dict) -> int:
        """This machine first, then the peers in peers.local.json's order."""
        names = list(self.links)
        return 0 if not row.get("peer") else 1 + (names.index(row["peer"]) if row["peer"] in names else len(names))

    # --- pins, names and use (grove pins) -------------------------------------------

    def by_use(self, rows: list[dict]) -> list[dict]:
        """The used sort. A row's use is taken once, when it first shows, so opening one
        here or on the phone moves nothing until the sort is chosen again or r."""
        gp = pins_module(self.g)
        if not gp:
            return rows

        # A linked machine's answer to r comes after the first redraw: its rows' order is taken again then.
        for name, (boards, until) in list(self.retake.items()):
            link = self.links.get(name)
            if not link or time.time() > until:
                del self.retake[name]
            elif link.state.boards > boards:
                del self.retake[name]
                for r in rows:
                    if r.get("peer") == name:
                        self.used.pop(r["id"], None)

        def key(r: dict) -> tuple[int, float]:
            use = self.used.setdefault(r["id"], r.get("use", 0.0))
            return gp.order_key(bool(r.get("pinned")), r.get("needs", False) if r.get("peer") else needs_you(r), r["state"], use)
        return sorted(rows, key=key)

    def pins_change(self, row: dict, action: str, name: str | None = None) -> bool:
        """grove pins pin / unpin / name / open on a row of this machine; True when done."""
        gp = pins_module(self.g)
        if not gp:
            self.notify("Pins are not available in this grove install: reinstall it.", severity="error")
            return False
        try:
            gp.change(self.g, action, repo=row["repo"], folder=row["path"].name, name=name)
        except (self.g.Fail, OSError) as e:
            if action != "open":  # a count is never worth a message
                self.notify(str(e), severity="error", timeout=10)
            return False
        return True

    def grove_row(self, row: dict) -> bool:
        """It is a worktree grove lists, which a pin or a name can be kept for."""
        if not row.get("peer") and (row["elsewhere"] or row["kind"] == "other"):
            self.notify("grove did not make this worktree, so it keeps no pin or name for it.", severity="warning")
            return False
        return True

    def pin_row(self, row: dict) -> None:
        if self.grove_row(row):
            self.pin_flow(row)

    @work(exclusive=True, group="action")
    async def pin_flow(self, row: dict) -> None:
        on = not row.get("pinned")
        if row.get("peer"):
            self.peer_pins(row, {"t": "pins.pin", "pinned": on})
        elif await asyncio.to_thread(self.pins_change, row, "pin" if on else "unpin"):
            self.show()

    def rename_row(self, row: dict) -> None:
        if self.grove_row(row):
            self.rename_flow(row)

    @work(exclusive=True, group="action")
    async def rename_flow(self, row: dict) -> None:
        name = await self.ask(Ask(f"Name {row['folder']}", "Shown here and on the phone. Empty takes the name away.",
                                  default=row.get("name", "")))
        if name is None:
            return
        if row.get("peer"):
            self.peer_pins(row, {"t": "pins.name", "name": name.strip()})
        elif await asyncio.to_thread(self.pins_change, row, "name", name):
            self.show()

    def peer_pins(self, row: dict, msg: dict, quiet: bool = False) -> None:
        """A pins message about another machine's row, to its bridge: it keeps that machine's."""
        link = self.links.get(row["peer"])
        if not link:
            return
        if "pins" not in (link.state.bridge.get("extensions") or []):
            if not quiet:
                self.notify(f"{link.peer.name}'s bridge keeps no pins or names: update grove there.", severity="warning")
            return
        self.run_worker(self.send_pins(link, {**msg, "grove": row["grove"], "repo": row["repo"], "folder": row["folder"]},
                                       quiet), group="pins", exit_on_error=False)

    async def send_pins(self, link, msg: dict, quiet: bool) -> None:
        gp = peers_module()
        try:
            answer = await link.request(msg, 30.0)
            why = "" if answer.get("ok") else str(answer.get("error") or answer.get("message") or "refused")
        except gp.Refused as e:
            why = str(e)
        if why and not quiet:
            self.notify(f"{link.peer.name}: {why}", severity="error", timeout=10)

    def count_open(self, row: dict) -> None:
        """Enter on a row is one use of its agent."""
        if row.get("peer"):
            self.peer_pins(row, {"t": "pins.open"}, quiet=True)
        elif not row["elsewhere"] and row["kind"] != "other":
            self.run_worker(lambda: self.pins_change(row, "open"), thread=True, group="pins", exit_on_error=False)

    def get_default_screen(self) -> Screen:
        return self.board_screen

    def on_mount(self) -> None:
        self.board.auto = in_herdr()  # without herdr there is no claude to hand a review to
        if self.start == "repos":
            self.push_screen(self.screens["repos"]())
        self.set_interval(1, self.tick)
        self.set_interval(HERDR_EVERY, self.load_herdr)
        self.set_interval(GIT_EVERY, self.load_local)
        self.set_interval(REMOTE_EVERY, self.load_remote)
        for name, link in self.links.items():
            self.run_worker(link.run(), group=f"peer-{name}", exit_on_error=False)
        self.load_all()

    def tick(self) -> None:
        if self.board_screen.ready():
            self.board_screen.show_info()

    # --- reading (threads; the screen updates on the main thread) --------------

    @work(thread=True, exclusive=True, group="all")
    def load_all(self) -> None:
        b = self.board
        b.read_trees()
        b.read_herdr()
        self.call_from_thread(self.show)
        b.read_git()
        self.call_from_thread(self.show)
        b.read_remote()
        self.call_from_thread(self.show)
        self.call_from_thread(self.announce_reviews)
        self.call_from_thread(self.start_auto_reviews)
        self.call_from_thread(self.announce_mine)

    @work(thread=True, exclusive=True, group="herdr")
    def load_herdr(self) -> None:
        self.board.read_herdr()
        try:
            self.secrets = self.g.secret_module().pending_requests()
        except Exception:  # noqa: BLE001 - no bridge, an older one, or no sockets here: nothing is pinned
            self.secrets = []
        self.call_from_thread(self.show)

    @work(thread=True, exclusive=True, group="local")
    def load_local(self) -> None:
        self.board.read_trees()
        self.board.read_git()
        self.call_from_thread(self.show)

    @work(thread=True, exclusive=True, group="remote")
    def load_remote(self) -> None:
        self.board.read_remote()
        self.call_from_thread(self.show)
        self.call_from_thread(self.announce_reviews)
        self.call_from_thread(self.start_auto_reviews)
        self.call_from_thread(self.announce_mine)

    # --- review requests -----------------------------------------------------------

    def announce_reviews(self) -> None:
        """A toast for each review request that arrived since the last read: the
        TUI's own, and inside herdr a herdr notification too, which shows over
        every workspace, so it reaches you wherever you are. Nothing on the first
        read: the header's count is what says what already waits."""
        new, self.board.new_reviews = self.board.new_reviews, []
        if not new:
            return
        what = [f"{p['repo'].rsplit('/', 1)[-1]} #{p['number']}  {p['title']}" for p in new]
        self.notify("\n".join(what), title=f"Review requested  ·  R lists {'them' if len(new) > 1 else 'it'}", timeout=20)
        if not in_herdr():
            return
        g = self.g
        title = "Review requested: " + (f"{new[0]['repo'].rsplit('/', 1)[-1]} #{new[0]['number']}" if len(new) == 1
                                        else f"{len(new)} PRs")

        def toast() -> None:
            try:
                g.herdr("notification", "show", title, "--body", "; ".join(what), "--sound", "request")
            except g.HerdrError as e:
                self.call_from_thread(self.log_write, f"herdr notification: {e}")
        self.run_worker(toast, thread=True, group="toast")

    def start_auto_reviews(self) -> None:
        """Each review request auto_review_due found: a toast that says so (inside
        herdr a herdr one too), and its review started (auto_review)."""
        due, self.board.auto_due = self.board.auto_due, []
        if self.board.auto_why:
            self.log_write(Text(f"autoReview: {self.board.auto_why}", style=RED))
            self.board.auto_why = ""
        g = self.g
        for repo, pr in due:
            folder = f"review-PR{pr['number']}"
            self.notify(f"{repo} #{pr['number']}  {pr['title']}\nautoReview: checking it out; its claude takes a second look "
                        f"in {g.herdr_label(repo, folder)}.", title="Review requested", timeout=20)

            def toast(repo=repo, pr=pr) -> None:
                try:
                    g.herdr("notification", "show", f"Review requested: {repo} #{pr['number']}", "--body",
                            f"{pr['title']} ({pr['author']}). autoReview: claude is reviewing it.", "--sound", "request")
                except g.HerdrError as e:
                    self.call_from_thread(self.log_write, f"herdr notification: {e}")
            self.run_worker(toast, thread=True, group="toast")
            self.auto_review(repo, pr)

    @work(group="auto-review")
    async def auto_review(self, repo: str, pr: dict) -> None:
        """grove new-review for a review request, without a question (it moves a
        checkout already there to the PR's new head), a workspace with claude if
        none is open (in the background: you are not switched away from what you
        are doing), and the brief: /review-pr, as a second look."""
        g, n = self.g, str(pr["number"])
        folder = f"review-PR{n}"
        code, out = await self.grove(["new-review", repo, n, *self.pr_repo_args(repo, pr["repo"])], f"grove new-review {repo} {n}   (autoReview)")
        if code != 0:
            self.after(code, out, "", f"autoReview: grove new-review {repo} {n} failed")
            return
        label = g.herdr_label(repo, folder)
        try:
            open_already = bool(await asyncio.to_thread(g.herdr_workspaces, label))
        except g.HerdrError:
            open_already = True  # herdr cannot say: the brief waits for a claude there, and says so if none comes
        if not open_already:
            await self.grove(["open", repo, folder, "--no-focus"], f"grove open {repo} {folder} --no-focus   (autoReview)")
        self.after(0, out, f"{folder} is checked out: its claude reviews it.", "")
        self.deliver(repo, folder, auto_review_brief(repo, pr), [])

    @work(exclusive=True, group="action")
    async def show_reviews(self) -> None:
        """R: the PRs asking for your review; one picked opens in the browser or
        is checked out to review (grove new-review), when its repo is one here."""
        g, b = self.g, self.board
        if not b.reviews:
            self.notify("No PR asks for your review." if not b.reviews_why else f"Review requests not read: {b.reviews_why}",
                        severity="warning" if b.reviews_why else "information")
            return
        here = {slug.lower(): r for r in g.board_repos(None) for slug in g.repo_slugs(r)}
        options = []
        for p in b.reviews:
            hint = p["author"] + (" · draft" if p["isDraft"] else "")
            if p["repo"].lower() not in here:
                hint += " · repo not cloned here"
            options.append((p["url"], f"{p['repo'].rsplit('/', 1)[-1]} #{p['number']}  {p['title'][:60]}", hint))
        url = await self.ask(Choose(f"Review requested · {len(b.reviews)} PR{'s' if len(b.reviews) != 1 else ''}", options,
                                    f"As of the last GitHub read ({ago(time.time() - b.when['remote'])} ago); r reads again."))
        pr = next((p for p in b.reviews if p["url"] == url), None)
        if not pr:
            return
        repo = here.get(pr["repo"].lower())
        folder = f"review-PR{pr['number']}"
        acts = [("open", "Open it in the browser", pr["url"])]
        if repo:
            have = any(r == repo and p.name == folder for r, p, _ in b.trees)
            acts.append(("checkout", "Check it out to review", f"grove new-review {repo} {pr['number']}: {g.repo_root(repo) / folder}"
                         + (", already there: moves it to the PR's new head" if have else ", read-only, with claude")))
        else:
            acts.append(("none", f"Check it out: {pr['repo']} is not a repo cloned here", "n, + another repo… adds one"))
        act = await self.ask(Choose(f"{pr['repo']} #{pr['number']}", acts, pr["title"]))
        if act == "open":
            self.browse(pr["url"])
        elif act == "checkout":
            await self.check_out_review(repo, str(pr["number"]), pr["repo"])

    async def show_bot_skipped(self) -> None:
        """B: the open PRs the review bot skipped or light-reviewed at their current head (grove board --json's
        bot_skipped); one picked is given the full review (grove review-press: the full-review label) or opens in the browser."""
        g = self.g
        self.notify("Reading the review bot's skipped and light-reviewed PRs…")
        try:
            found = await asyncio.to_thread(g.bot_skipped_prs)
        except Exception as e:  # noqa: BLE001 - a read, shown as what it is
            self.notify(f"Not read: {type(e).__name__}: {e}", severity="warning")
            return
        if not found:
            self.notify("The review bot skipped or light-reviewed no open PR (it needs autoReview and autoReviewTiers on a repo).")
            return
        options = [(f"{p['repo']}#{p['pr']}", f"{p['repo']} #{p['pr']}  {p['title'][:50]}",
                    ("skipped" if p["mode"] == "skip" else "light review") + (f": {p['why']}" if p["why"] else "")) for p in found]
        picked = await self.ask(Choose(f"Skipped or light-reviewed · {len(found)}", options, "The bot's decision at the PR's current head."))
        pr = next((p for p in found if f"{p['repo']}#{p['pr']}" == picked), None)
        if not pr:
            return
        act = await self.ask(Choose(f"{pr['repo']} #{pr['pr']}", [("full", "Run full review", "labels it full-review: the watcher queues the full review of this head"),
                                                                   ("open", "Open it in the browser", pr["url"])], pr["title"]))
        if act == "full":
            code, out = await self.grove(["review-press", pr["repo"], str(pr["pr"]), "--sha", pr["sha"]], f"full review of {pr['repo']} #{pr['pr']}")
            self.after(code, out, f"Queued the full review of {pr['repo']} #{pr['pr']}.", "The full review was not queued")
        elif act == "open" and pr["url"]:
            self.browse(pr["url"])

    # --- my PRs ---------------------------------------------------------------------

    def announce_mine(self) -> None:
        """A toast for each change on my PRs since the last read (my_pr_changes):
        the TUI's own and, inside herdr, a herdr notification (one per change, or
        one for them all past three). Inside herdr, with config.json's
        "autoAddress" not false (review_handoff), a review with something to
        answer (review_to_answer) goes to the claude of the PR's worktree, the
        strongest one per PR, once: an open workspace's claude gets the brief
        as soon as it is idle (review_to_claude); a parked one is reopened
        first (reopen_for_review); a worktree with neither, or none here, gets
        the toast only."""
        changes, self.board.mine_changes = self.board.mine_changes, []
        if not changes:
            return
        g, b = self.g, self.board
        here = b.slugs()
        rows = {(r["repo"], r["path"]): r for r in self.row_by_key.values()}
        mode = review_handoff(g) if in_herdr() else False
        pick: dict[str, dict] = {}  # url: the one change handed off for that PR
        for change in changes:
            best = pick.get(change["pr"]["url"])
            if mode and review_to_answer(change) and (
                    best is None or REVIEW_KINDS.index(change["what"]) < REVIEW_KINDS.index(best["what"])):
                pick[change["pr"]["url"]] = change
        notices = []
        for change in changes:
            title, body = change_text(change, b.done_mode)
            if pick.get(change["pr"]["url"]) is change:
                tree = b.tree_of(change["pr"], here)
                row = rows.get(tree) if tree else None
                does = "addresses them" if change["what"] == "changes requested" else "looks at them"
                if row and row["state"] == "parked" and (row["pr"] or {}).get("state") == "OPEN":
                    body += f" · its workspace reopens and its claude {does}"
                    self.reopen_for_review(row, change, mode)
                elif row and row["workspace"]:
                    body += f" · its claude {does}"
                    self.review_to_claude(row, change, mode, reopened=False)
            notices.append((title, body, CHANGE_SAYS[change["what"]][1]))
        if merged := merged_tickets(g, here, changes):
            b.keep_unmoved(add=dict(merged))
            if b.done_mode == "ask":
                self.offer_done(merged)
            elif b.done_mode == "auto":
                self.done_on_its_own(merged)
        self.notify("\n".join(f"{t}  {bd}" for t, bd, _ in notices), title="Your PRs  ·  P lists them", timeout=20)
        if not in_herdr():
            return
        if len(notices) > 3:
            notices = [(f"{len(notices)} changes on your PRs", "; ".join(t for t, _, _ in notices), "request")]

        def toast() -> None:
            for title, body, sound in notices:
                try:
                    g.herdr("notification", "show", title, "--body", body, "--sound", sound)
                except g.HerdrError as e:
                    self.call_from_thread(self.log_write, f"herdr notification: {e}")
        self.run_worker(toast, thread=True, group="toast")

    @work(group="merged-done")
    async def offer_done(self, merged: list[tuple[str, dict]]) -> None:
        """My PRs just merged: their Jira tickets to Done now, after one
        confirmation (grove done; without a token, the launcher's claude), not
        when their worktrees are removed (doneOnMerge "ask"). One Done already is
        left out; asked once the board is the screen in front, so it never lands
        on another dialog. Declined, X lists each."""
        g, b = self.g, self.board
        if b.hdr:
            now = await asyncio.to_thread(lambda: {k: g.jira_status(k, b.hdr)[0] for k, _ in merged})
            merged = [(k, pr) for k, pr in merged if now[k].lower() != g.STATUS["done"].lower()]
        if not merged:
            return
        while self.screen is not self.board_screen:
            await asyncio.sleep(1)
        keys = [k for k, _ in merged]
        lines = [f"{k}: {pr['repo'].rsplit('/', 1)[-1]} PR #{pr['number']} merged, “{pr['title']}”" for k, pr in merged]
        lines.append("Moved to Done now; any worktree stays as it is (X wraps it up, and finds the ticket Done)."
                     + ("" if b.hdr else " No Jira token here: the launcher's claude moves them."))
        if not await self.ask(Confirm(f"Merged: move {', '.join(keys)} to Done?", lines, yes="Move to Done")):
            self.notify("Left as they are: X lists them when you wrap up.", timeout=8)
            return
        if b.hdr:
            code, out = await self.grove(["done", *keys], f"grove done {' '.join(keys)}")
            if code == 0:
                b.keep_unmoved(drop=keys)
            self.after(code, out, f"{', '.join(keys)} → Done.", "grove done failed")
            return
        self.done_by_launcher(merged)

    def done_by_launcher(self, merged: list[tuple[str, dict]]) -> None:
        """No Jira token here: one brief for the launcher's claude to move these
        tickets, [(key, its merged PR: repo, number)], through the Jira MCP."""
        g, keys = self.g, [k for k, _ in merged]
        listed = "\n".join(f"- {k}: {pr['repo']} PR #{pr['number']} merged" + (f" ({pr['url']})" if pr.get("url") else "") for k, pr in merged)
        brief = write_brief(g, "done-" + "-".join(keys), f"""# Move {', '.join(keys)} to {g.STATUS['done']}, from grove tui

These tickets' PRs merged. This machine has no Jira token, so grove tui could not move them:
{listed}

Move each to {g.STATUS['done']} through {g.jira_mcp()}, if it is not there already, and say so in one line. Nothing else.""")
        self.board.keep_unmoved(drop=keys)
        self.to_launcher(brief, f"{', '.join(keys)} → {g.STATUS['done']}")

    async def move_to_done(self, key: str) -> str:
        """grove done for one ticket, and its line in the log: "" when it moved, else why not."""
        code, out = await self.grove(["done", key], f"grove done {key}")
        if code:
            return last_line(out) or f"grove done: exit {code}"
        self.board.keep_unmoved(drop=[key])
        self.log_write(Text(f"{key} → {self.g.STATUS['done']}", style=GREEN))
        return ""

    @work(group="merged-done")
    async def done_on_its_own(self, merged: list[tuple[str, dict]]) -> None:
        """My PRs just merged: their tickets to Done with a toast and a log line,
        no question (doneOnMerge "auto"). One with a reason not to
        (Board.ticket_doubts) is left, marked on the board, for X."""
        g, b = self.g, self.board
        if not b.open_why and any(k not in b.open_prs for k, _ in merged):
            await asyncio.to_thread(b.read_unmoved)  # merged after the read that asked about the others
        if b.hdr:
            now = await asyncio.to_thread(lambda: {k: g.jira_status(k, b.hdr)[0] for k, _ in merged})
            merged = [(k, pr) for k, pr in merged if now[k].lower() not in g.CLOSED_STATUSES]
        go = []
        for k, pr in merged:
            if why := b.ticket_doubts(("jira", "", k)):
                self.log_write(Text(f"{k} waits for you (X): {'; '.join(why)}", style=YELLOW))
            else:
                go.append((k, pr))
        if not go:
            return
        if not b.hdr:
            self.done_by_launcher(go)
            return
        failed = {k: why for k, _ in go if (why := await self.move_to_done(k))}
        if moved := [k for k, _ in go if k not in failed]:
            self.notify("\n".join(f"{k} → {g.STATUS['done']}" for k in moved), title="Merged", timeout=8)
        for k, why in failed.items():
            self.notify(f"{k} did not move: {why} (X lists it)", severity="error", timeout=15)
        self.load_all()

    @work(group="auto-address")
    async def reopen_for_review(self, row: dict, change: dict, mode: bool | str) -> None:
        """A parked worktree whose PR got a review with something to answer: its
        workspace opened again without switching you to it (grove open
        --no-focus), and its claude handed the brief (review_to_claude)."""
        repo, folder = row["repo"], row["path"].name
        code, out = await self.grove(["open", repo, folder, "--no-focus"], f"grove open {repo} {folder} --no-focus   ({change['what']})")
        if code != 0:
            self.after(code, out, "", f"{change['what'].capitalize()} on {folder}: grove open failed")
            return
        self.after(0, out, f"{folder}: {change['what']}, its claude is on it.", "")
        self.review_to_claude(row, change, mode, reopened=True)

    def review_to_claude(self, row: dict, change: dict, mode: bool | str, reopened: bool) -> None:
        """review_brief for the claude in the PR's worktree, in a brief of its own
        (the worktree's first brief stays as it was), typed in once it is idle."""
        repo, folder, pr = row["repo"], row["path"].name, change["pr"]
        self.deliver(repo, folder, review_brief(repo, pr, change, mode, reopened), [], name=f"{repo}-{folder}-PR{pr['number']}-review")

    @work(exclusive=True, group="action")
    async def show_releases(self) -> None:
        """R on the repos screen: grove release --status for every repo (local clones and saved state, no network); nothing runs."""
        g = self.g
        try:
            rows = await asyncio.to_thread(lambda: g.sibling_module("grove_release").all_status(g))
        except Exception as e:  # a broken release policy must not take the board down
            self.notify(f"Releases not read: {e}", severity="warning")
            return
        await self.ask(Releases(rows))

    @work(exclusive=True, group="action")
    async def show_mine(self) -> None:
        """P: my open PRs, every repo; one picked goes to its worktree (as Enter
        does) or opens in the browser."""
        g, b = self.g, self.board
        if not b.mine:
            self.notify("You have no open PR." if not b.mine_why else f"Your PRs not read: {b.mine_why}",
                        severity="warning" if b.mine_why else "information")
            return
        here, now = b.slugs(), time.time()
        rows, trees = [], {}
        for p in mine_order(b.mine):
            tree = b.tree_of(p, here)
            trees[p["url"]] = tree
            key = b.mine_keys.get(p["url"])
            status = (b.status.get(key, ("", ""))[0] if key[0] != "jira" or b.hdr else "no token") if key else ""
            rows.append((p["url"], mine_cells(g, p, key[2] if key else "", status, tree[1].name if tree else "", now)))
        note = mine_count(b.mine)
        note.append(f"  ·  as of the last GitHub read ({ago(now - b.when['remote'])} ago); r reads again", style=GRAY)
        picked = await self.ask(MyPrs(f"My PRs · {len(b.mine)} open", note, rows))
        act, url = picked if picked else (None, None)
        pr = next((p for p in b.mine if p["url"] == url), None)
        if not pr:
            return
        if act == "nudge":
            await self.nudge_pr(pr)
            return
        tree = trees.get(url)
        row = self.row_by_key.get(f"{tree[0]}\0{tree[1]}") if tree else None
        acts = []
        if row:
            acts.append(("go", "Go to its worktree", f"{row['folder']}: its herdr workspace" + ("" if row["workspace"] else ", opened with claude")))
        acts.append(("open", "Open it in the browser", pr["url"]))
        acts.append(("nudge", "Nudge its reviewers", "a reminder drafted as a PR comment, posted only once you confirm it"))
        act = await self.ask(Choose(f"{pr['repo']} #{pr['number']}", acts,
                                    pr["title"] + ("" if row else "  ·  no worktree here for its branch")))
        if act == "go" and row:
            self.open_row(row)
        elif act == "open":
            self.browse(pr["url"])
        elif act == "nudge":
            await self.nudge_pr(pr)

    def nudge(self, row: dict) -> None:
        """u on a board row: a reminder for its PR's reviewers (nudge_pr)."""
        if not row.get("mine"):
            why = ("your PRs are not read yet" if "remote" not in self.board.when else
                   f"your PRs not read ({self.board.mine_why})" if self.board.mine_why else
                   "no open PR of yours is on its branch (as last read)")
            self.notify(f"u nudges the reviewers of one of your open PRs: {why}.", severity="warning", timeout=10)
            return
        self.nudge_row(row["mine"])

    @work(exclusive=True, group="action")
    async def nudge_row(self, pr: dict) -> None:
        await self.nudge_pr(pr)

    async def nudge_pr(self, pr: dict) -> None:
        """A polite reminder for the PR's requested reviewers, drafted
        (nudge_text), shown to edit, and posted as a PR comment (grove nudge)
        only on "Post it"; nothing without a reviewer asked."""
        g = self.g
        where = f"{pr['repo']} #{pr['number']}"
        if not pr.get("reviewers"):
            self.notify(f"{where}: no reviewer requested: ask someone first (on GitHub), then u nudges them.",
                        severity="warning", timeout=10)
            return
        if pr.get("review") in ("approved", "changes requested"):
            self.notify(f"{where} is {pr['review']}: it waits on you, not a reviewer.", severity="warning", timeout=10)
            return
        who = ", ".join(pr["reviewers"])
        note = (f"Edit it if you like. Post it adds this comment to the PR (grove nudge: gh pr comment), which notifies {who}, "
                "and the flag says nudged. Nothing is posted otherwise."
                + (f" Last nudged {int(pr['nudge_ago'])} working day(s) ago." if pr.get("nudge_ago") is not None else ""))
        text = await self.ask(Write(f"Nudge {who} on {where}", note, g.nudge_text(pr), skip="Don't post", done="Post it"))
        if not text:
            return
        code, out = await self.grove(["nudge", pr["repo"], str(pr["number"]), "--message", text], f"grove nudge {where}")
        self.after(code, out, f"Nudged {who} on {where}.", "grove nudge failed")

    def show(self) -> None:
        self.row_by_key = {row["id"]: row for row in self.board.rows()}
        self.undecided = self.board.undecided()
        for row in self.row_by_key.values():
            if (row["pr"] or {}).get("state") == "MERGED" and row["ticket"]:
                row["decide"] = "; ".join(self.undecided.get(self.board.keys.get((row["repo"], row["path"])), []))
            if row["pr"] and "statusCheckRollup" in row["pr"]:
                row["pr"].setdefault("_checks", self.g.pr_checks(row["pr"]))
        gp = sys.modules.get("grove_peers")
        self.peer_rows = [gp.peer_row(link, r) for link in self.links.values() for r in link.state.rows] if gp and self.links else []
        self.row_by_key.update({row["id"]: row for row in self.peer_rows})
        if self.board_screen.ready():
            self.board_screen.show()

    # --- another machine's rows (grove_peers) ---------------------------------------

    def peer_action(self, row: dict, what: str) -> None:
        """A board key on another machine's row: done there, through its bridge."""
        link = self.links.get(row["peer"])
        if not link:
            return
        name = link.peer.name
        if what in ("pr", "ticket"):
            url = ((row["pr"] or {}).get("url") if what == "pr" else row["ticket_url"]) or ""
            if url:
                self.browse(url)
            else:
                self.notify(f"No {'PR' if what == 'pr' else 'ticket'} link for {row['folder']} on {name}"
                            + (" (its bridge sends links for GitHub issues only)" if what == "ticket" and row["ticket"] else "") + ".",
                            severity="warning")
            return
        if what == "web":
            if row["urls"]:
                self.notify(f"{row['folder']} serves on {name}: {', '.join(row['urls'])}. A localhost address there is "
                            "not this machine's: open it on that machine.", timeout=12)
            else:
                self.notify(f"Nothing grove started serves a web page in {row['folder']} on {name}.", severity="warning")
            return
        if what in ("epic", "nudge"):
            key = {"epic": "e", "nudge": "u"}[what]
            self.notify(f"{key} works on this machine's rows only: on {name}, use its own grove tui (or grove-mobile).",
                        severity="warning", timeout=10)
            return
        flows = {"open": self.peer_open, "finish": self.peer_finish, "model": self.peer_model,
                 "remove": self.peer_remove, "park": self.peer_park, "serve": self.peer_stop}
        flows[what](link, row)

    def peer_ok(self, link, row: dict) -> bool:
        if link.state.status != "online":
            self.notify(f"{link.peer.name} is {link.state.status}: nothing can be done there now.", severity="warning")
            return False
        if row["pending"]:
            self.notify(f"{row['folder']}'s removal is pending on {link.peer.name}.", severity="warning")
            return False
        return True

    async def peer_do(self, link, row: dict, action: str, done: str, **fields) -> bool:
        """grove.do on the row's machine, in its grove, logged as a local grove command is."""
        gp = peers_module()
        args = " ".join(str(v) for v in fields.values())
        self.log_write(Text(f"▸ {link.peer.name}: grove {action} {args}", style=f"bold {BLUE}"))
        try:
            ok, out = await link.grove_do(action, row["grove"], **fields)
        except gp.Refused as e:
            ok, out = False, str(e)
        for line in out.splitlines():
            self.log_write(Text("  " + line))
        self.log_write(Text("  done" if ok else "  refused", style=GREEN if ok else RED))
        last = next((l.strip() for l in reversed(out.splitlines()) if l.strip()), "")
        if ok:
            self.notify(done, timeout=6)
        else:
            self.notify(f"{link.peer.name}: grove {action} failed" + (f": {last}" if last else ""), severity="error", timeout=15)
        return ok

    def herdr_machine_focus(self, link, row: dict) -> str | None:
        """A machine saved in herdr's sidebar, with the worktree's workspace open there: focus it
        (grove open --machine) instead of streaming its pane, and return its label. None: go on as
        before. Blocking (herdr over SSH): run in a thread, never on the UI's."""
        g = self.g
        if not g.herdr_bin():
            return None
        label = g.herdr_machine_of(link.peer.name)
        try:
            return label if label and g.herdr_machine_open(label, row["repo"], row["folder"]) else None
        except g.HerdrError:
            return None

    @work(exclusive=True, group="action")
    async def peer_open(self, link, row: dict) -> None:
        """Enter: the agent's pane, live, here; with no workspace open there, grove open first (after a yes)."""
        if not self.peer_ok(link, row):
            return
        if row["workspace"] and (label := await asyncio.to_thread(self.herdr_machine_focus, link, row)):
            self.count_open(row)
            self.notify(f"{row['folder']} is open on {label}: select {label} in herdr's sidebar.", timeout=8)
            return
        pane = link.agent_pane(row["workspace"]) or next(iter(link.panes_of(row["workspace"])), None)
        if not pane:
            if not await self.ask(Confirm(f"Open {row['folder']} on {link.peer.name}", [
                    f"grove open {row['repo']} {row['folder']} --no-focus, on {link.peer.name}: a herdr workspace there with its agent.",
                    "Its agent's pane then shows here, live, to type into."], yes="Open it")):
                return
            if not await self.peer_do(link, row, "open", f"{row['folder']} is open on {link.peer.name}.",
                                      repo=row["repo"], folder=row["folder"]):
                return
            for _ in range(60):  # its board says which workspace once read (every few seconds there)
                fresh = next((r for r in link.state.rows if r.get("id") == row["remote"].get("id")), None)
                pane = fresh and link.agent_pane(fresh.get("workspace"))
                if pane:
                    break
                await asyncio.sleep(0.5)
            if not pane:
                self.notify(f"{row['folder']} is open on {link.peer.name}; its agent is not in the session yet: Enter again in a moment.",
                            timeout=10)
                return
        self.count_open(row)
        await self.push_screen(PaneScreen(link, row, pane))

    @work(exclusive=True, group="action")
    async def peer_finish(self, link, row: dict) -> None:
        """f: /finish-ticket typed into its idle agent there, as f does here."""
        if not self.peer_ok(link, row):
            return
        if row["kind"] not in ("ticket", "quick"):
            self.notify("f finishes a ticket or a quick change: a review checkout has nothing to finish.", severity="warning")
            return
        if (row["pr"] or {}).get("state") == "MERGED":
            self.notify(f"PR #{row['pr']['number']} merged already: x removes the worktree.", severity="warning")
            return
        pane = link.agent_pane(row["workspace"])
        if not pane:
            self.notify(f"No agent is open for {row['folder']} on {link.peer.name}: Enter opens its workspace first.", severity="warning")
            return
        if pane.get("status") in ("working", "blocked"):
            self.notify(f"Its agent on {link.peer.name} is " + ("working" if pane["status"] == "working" else "waiting at a prompt")
                        + ": f again once it is idle.", severity="warning")
            return
        if not await self.ask(Confirm(f"Finish {row['folder']} on {link.peer.name}", [
                f"/finish-ticket, typed into {pane.get('agent', 'its agent')} on {link.peer.name}: it rebases, pushes and opens the PR.",
                "It stops and says so if the tree has uncommitted changes or the rebase conflicts."], yes="Finish it")):
            return
        try:
            await link.type_text(pane["pane_id"], "/finish-ticket", submit=True, clear=True)
        except peers_module().Refused as e:
            self.notify(f"{link.peer.name}: {e}", severity="error", timeout=10)
            return
        self.notify(f"/finish-ticket is typed into {row['folder']}'s agent on {link.peer.name}.", timeout=6)

    @work(exclusive=True, group="action")
    async def peer_model(self, link, row: dict) -> None:
        """m: grove model <model> there, which types /model into its claude once idle."""
        if not self.peer_ok(link, row):
            return
        options = [(m, m, why) for m, why in MODEL_CHOICES] + [("+other", "another…", "a full model id")]
        model = await self.ask(Choose(f"{row['folder']} on {link.peer.name} · model", options,
                                      f"Now: {row['model'] or 'not read'}. grove model there switches its claude (once idle)."))
        if model == "+other":
            model = await self.ask(Ask("Model id", "As claude --model takes it.", check=lambda v: "" if v and " " not in v else "a model id"))
        if not model:
            return
        await self.peer_do(link, row, "model", f"{row['folder']} on {link.peer.name}: {model}.",
                           repo=row["repo"], folder=row["folder"], model=model)

    @work(exclusive=True, group="action")
    async def peer_park(self, link, row: dict) -> None:
        """c: grove close there, for a row in review whose agent is idle."""
        if not self.peer_ok(link, row):
            return
        if row["state"] != "in review" or not row["workspace"]:
            self.notify("c parks a row in review with its workspace open"
                        + (f": it is {row['state']}" if row["state"] else "") + ".", severity="warning")
            return
        pane = link.agent_pane(row["workspace"])
        if pane and pane.get("status") in ("working", "blocked"):
            self.notify(f"Its agent on {link.peer.name} is busy: c again once it is idle.", severity="warning")
            return
        if not await self.ask(Confirm(f"Park {row['folder']} on {link.peer.name}", [
                f"grove close {row['repo']} {row['folder']}, on {link.peer.name}: its herdr workspace there closes while its PR waits.",
                "The worktree stays as it is; Enter opens it again."], yes="Park it")):
            return
        await self.peer_do(link, row, "close", f"Parked {row['folder']} on {link.peer.name}.", repo=row["repo"], folder=row["folder"])

    @work(exclusive=True, group="action")
    async def peer_remove(self, link, row: dict) -> None:
        """x: grove remove there (never --force: grove there refuses unmerged or dirty work)."""
        if not self.peer_ok(link, row):
            return
        if row["kind"] != "review":
            why = finished(row, link.state.remote)
            if why:
                self.notify(f"x removes {row['folder']} on {link.peer.name} once nothing is left to lose: {why}.", severity="warning", timeout=10)
                return
        if not await self.ask(Confirm(f"Remove {row['folder']} on {link.peer.name}", [
                f"grove remove {row['repo']} {row['folder']}, on {link.peer.name}: the worktree and its branch go there.",
                "grove there checks it first, and refuses what is not merged and clean."], yes="Remove it")):
            return
        await self.peer_do(link, row, "remove", f"{row['folder']} is removed on {link.peer.name}.", repo=row["repo"], folder=row["folder"])

    @work(exclusive=True, group="action")
    async def peer_stop(self, link, row: dict) -> None:
        """v on a row with something running there: grove stop. Starting one is for that machine's own grove tui."""
        if not self.peer_ok(link, row):
            return
        if not row["is_running"]:
            self.notify(f"v starts the app on this machine's rows only: on {link.peer.name}, start it there.", severity="warning")
            return
        if not await self.ask(Confirm(f"Stop what runs in {row['folder']} on {link.peer.name}",
                                      [f"grove stop {row['repo']} {row['folder']}, on {link.peer.name}."], yes="Stop it")):
            return
        await self.peer_do(link, row, "stop", f"Stopped what ran in {row['folder']} on {link.peer.name}.", repo=row["repo"], folder=row["folder"])

    def add_machine(self) -> None:
        """M with no machine linked, A otherwise: ask for a tailnet address, then link it."""
        self.run_worker(self.add_machine_flow(), group="add-machine", exit_on_error=False)

    async def add_machine_flow(self) -> None:
        """One line: the address as pasted. The same check as `grove machine add`; the machine's rows appear without a restart."""
        gp = peers_module()
        text = ""
        while True:
            text = await self.ask(Ask("Paste a machine's tailnet address",
                                      "e.g. lab.<tailnet>.ts.net (it runs `grove bridge`). Added to peers.local.json.",
                                      default=text, placeholder="lab.<tailnet>.ts.net"))
            if not text:
                return
            self.notify(f"Looking for a bridge at {text}…", timeout=3)
            try:
                url, info = await gp.probe(text)
                peer = gp.add_machine(gp.peers_path(self.g), text, info, url)
            except gp.Refused as e:
                self.notify(str(e), severity="error", timeout=15)
                continue
            except ImportError as e:
                self.notify(f"Linking a machine needs {e.name}: uv tool install --editable --reinstall \"{self.g.ENGINE_HOME}\"",
                            severity="error", timeout=15)
                return
            break
        link = gp.PeerLink(peer, on_change=self.peer_changed)
        self.links[peer.name] = link
        self.run_worker(link.run(), group=f"peer-{peer.name}", exit_on_error=False)
        self.notify(f"Linked {peer.name}: its rows appear as it answers.", timeout=6)
        self.peer_changed()

    async def peer_new_work(self, link) -> None:
        """n, on another machine: a quick change, an existing ticket or a review, started there (grove.do)."""
        gp = peers_module()
        groves = [x for x in link.state.groves if not x.get("unsupported") and not x.get("error")]
        if not groves:
            self.notify(f"{link.peer.name} has no grove that answers.", severity="warning")
            return
        grove = groves[0]["id"]
        if len(groves) > 1:
            grove = await self.ask(Choose(f"New work on {link.peer.name} · which grove",
                                          [(x["id"], x.get("name") or x["id"], x["id"]) for x in groves]))
            if not grove:
                return
        try:
            answer = await link.read({"t": "repos.list", "grove": grove}, "repos")
        except gp.Refused as e:
            self.notify(f"{link.peer.name}: {e}", severity="error")
            return
        repos = [r for r in answer.get("repos") or [] if r.get("grove") == grove]
        if not repos:
            self.notify(f"{link.peer.name} lists no repo" + (f": {answer['error']}" if answer.get("error") else "."), severity="warning")
            return
        repo = await self.ask(Choose(f"New work on {link.peer.name} · which repo",
                                     [(r["name"], r["name"], f"{r.get('tracker', '')} · {r.get('defaultChange', '')}") for r in repos]))
        if not repo:
            return
        entry = next(r for r in repos if r["name"] == repo)
        kinds = ([("ticket", "Existing ticket", "its key: GH-12, #12 or PROJ-123")] if entry.get("tracker", "none") != "none" else [])
        kinds += [("quick", "Quick change", "no ticket, still a PR"), ("review", "Review a PR", "its number: a read-only checkout")]
        kind = await self.ask(Choose(f"New work on {link.peer.name} · {repo} · what", kinds, "", start=entry.get("defaultChange")))
        target = {"repo": repo, "grove": grove, "remote": {}, "pending": False}
        if kind == "quick":
            name = await self.ask(Ask(f"{repo} on {link.peer.name} · ShortName", "1 to 40 letters, digits, hyphens: quick-<it>.",
                                      check=lambda v: "" if re.fullmatch(r"[A-Za-z0-9-]{1,40}", v or "") else "1 to 40 letters, digits, hyphens"))
            if name:
                await self.peer_do(link, target, "new-quick", f"quick-{name} is started on {link.peer.name}.", repo=repo, name=name)
        elif kind == "ticket":
            key = await self.ask(Ask(f"{repo} on {link.peer.name} · ticket", "GH-12, #12, 12 or PROJ-123.",
                                     check=lambda v: "" if re.fullmatch(r"(GH-|#)?\d+|[A-Z][A-Z0-9]+-\d+", v or "") else "a ticket's key"))
            if not key:
                return
            name = await self.ask(Ask(f"{key} · ShortName (optional)", "Empty: grove there picks it from the ticket.",
                                      check=lambda v: "" if re.fullmatch(r"[A-Za-z0-9-]{0,40}", v or "") else "letters, digits, hyphens"))
            if name is None:
                return
            await self.peer_do(link, target, "new-ticket", f"{key} is started on {link.peer.name}.", repo=repo, key=key,
                               **({"name": name} if name else {}))
        elif kind == "review":
            number = await self.ask(Ask(f"{repo} on {link.peer.name} · review", "The PR's number.",
                                        check=lambda v: "" if (v or "").isdigit() else "a PR number"))
            if number:
                await self.peer_do(link, target, "new-review", f"review-PR{number} is checked out on {link.peer.name}.",
                                   repo=repo, number=number)

    def action_refresh(self) -> None:
        self.notify("Reading everything again…", timeout=2)
        self.used.clear()  # the used sort's order is taken again
        self.load_all()
        self.retake = {name: (link.state.boards, time.time() + RETAKE_WITHIN) for name, link in self.links.items()}
        for link in self.links.values():
            if link.state.status == "online":
                self.run_worker(link.send({"t": "grove.refresh"}), group="peer-refresh", exit_on_error=False)

    def action_repos(self) -> None:
        self.push_screen(self.screens["repos"]())

    # --- epics ------------------------------------------------------------------------

    def show_epic(self, epic: str, repo: str | None) -> None:
        screen = self.screens["epic"](epic, repo)
        if isinstance(self.screen, EpicScreen):
            self.switch_screen(screen)
        else:
            self.push_screen(screen)

    def open_epic(self, row: dict) -> None:
        """e on a board row: the epic its branch is the integration branch of, or its base is."""
        if row["kind"] == "review" or row["branch"] == "(detached)":
            self.notify("e opens the epic of an integration branch or a step: a review checkout is neither.", severity="warning")
            return
        epic = epic_of(self.g, row["repo"], row["branch"], row["base"])
        if not epic:
            self.notify(f"e opens the epic of an integration branch or a step cut from one: {row['folder']} is neither. "
                        "E lists the epics recorded here.", severity="warning", timeout=10)
            return
        self.show_epic(epic, row["repo"])

    @work(exclusive=True, group="action")
    async def action_epics(self) -> None:
        """E: the epics recorded in the repos here (each an integration branch's grove-epic), to pick one."""
        g = self.g

        def found() -> list[tuple[str, str, str]]:
            return sorted((epic, r, branch) for r in g.board_repos(self.board.only)
                          for branch, epic in g.epic_links(g.repo_root(r) / "main").items())
        epics = await asyncio.to_thread(found)
        if not epics:
            self.notify("No epic is recorded in the repos here: an integration branch is recorded with grove epic <EPIC> --link "
                        "(or started with new-ticket --epic).", severity="warning", timeout=10)
            return
        pick = await self.ask(Choose("Epics", [(f"{e}|{r}", e, f"{r} · integration branch {b}") for e, r, b in epics]))
        if pick:
            epic, repo = pick.split("|", 1)
            self.show_epic(epic, repo)

    @work(exclusive=True, group="action")
    async def epic_work(self, screen: EpicScreen, r: dict) -> None:
        """Enter on the epic screen: a started step (or the branch, or a stray) goes
        to its workspace, as Enter on the board; a step not started is started
        (grove epic --start), after its ShortName and a confirmation."""
        g, plan = self.g, screen.plan
        if r["worktrees"]:
            w = r["worktrees"][0]
            row = self.row_by_key.get(f"{w['repo']}\0{w['path']}")
            if row:
                self.open_row(row)
            elif in_herdr():
                code, out = await self.grove(["open", w["repo"], w["folder"]], f"grove open {w['repo']} {w['folder']}")
                self.after(code, out, f"{w['folder']}: its workspace.", "grove open failed")
            else:
                self.notify("Enter switches to the worktree's herdr workspace: run grove tui inside herdr.", severity="warning")
            return
        key, epic, repo, branch = r["key"], plan["epic"], plan["repo"], plan["branch"]
        if r["stray"] or r["is_branch_ticket"]:
            self.notify(f"{key or 'This row'} has no worktree here.", severity="warning")
            return
        if r["status"].lower() in g.CLOSED_STATUSES:
            await self.epic_done(screen, r)
            return
        if not branch:
            self.notify(f"{epic} has no integration branch recorded: a step is cut from it. grove epic {epic} --link <branch> records one.",
                        severity="warning", timeout=10)
            return
        home_repo, step_arg = repo, key
        if r.get("repo") and r["repo"] != repo:  # a step of another repo (GH-40): its own GH-n, cut from that repo's branch
            theirs = next((o for o in plan.get("repos") or [] if o["repo"] == r["repo"]), None)
            if not theirs or not theirs["branch"]:
                self.notify(f"{r['repo']} has no integration branch for {epic}: see the notes below the plan.", severity="warning", timeout=10)
                return
            repo, branch = r["repo"], theirs["branch"]
            key = f"{g.GH_PREFIX}-{g.split_ref(key)[1]}" if g.split_ref(key) else key
        short = await self.ask(Ask(f"{key} · ShortName", f"{key}: {r['status']} · “{r['summary']}”\n"
                                   f"2-4 PascalCase words: the folder is {key}-<ShortName>.",
                                   default=g.shortname_from_title(r["summary"]),
                                   check=lambda v: "" if v and g.SHORT_RE.match(v) else "letters, digits, '.', '_' and '-' only"))
        if not short:
            return
        folder = f"{key}-{short}"
        waits = g.open_waits(r)
        lines = self.start_lines(repo, folder, branch, [
            f"Moves {key} to {g.STATUS['start']}.",
            f"Briefs its claude: step {key} of {epic}, its base {branch} and where its PR goes, the steps merged there; "
            "the step itself it reads from the ticket."])
        if waits:
            lines.insert(0, f"! {key} waits on {', '.join(f'{k} ({s})' for k, s in waits)}: not Done yet. Start it anyway?")
        if not await self.ask(Confirm(f"Start {key}, a step of {epic}", lines, yes="Start it anyway" if waits else "Start it")):
            return
        args = ["epic", epic, "--start", step_arg, short, "--repo", home_repo] + (["--anyway"] if waits else [])
        code, out = await self.grove(args, "grove " + " ".join(args))
        self.after(code, out, f"{folder} started: its claude has the step's brief.", f"Starting {key} failed")
        screen.reload()

    async def epic_done(self, screen: EpicScreen, r: dict) -> None:
        """Enter on a Done step: nothing to start, so its PR, its ticket, or a
        follow-up: a quick change cut from the integration branch, for more work
        on what the step merged while the epic's result is dialed in."""
        g, plan = self.g, screen.plan
        key, epic, repo, branch = r["key"], plan["epic"], plan["repo"], plan["branch"]
        pr = r["pr"]
        options = []
        if pr and pr["url"]:
            options.append(("pr", f"its PR #{pr['number']}, {pr['state']}", "in the browser"))
        options.append(("ticket", f"its ticket {key}", "in the browser"))
        if branch:
            options.append(("follow-up", f"a follow-up: a quick change cut from {branch}",
                            "more work on what it merged, no ticket; its PR goes to the branch"))
        pick = await self.ask(Choose(f"{key} is {r['status']}: nothing to start", options,
                                     f"More work on it is a new change: a follow-up, listed under the rule here, "
                                     f"or a new step of {epic} (a child ticket: /epic add in the epic tab)."))
        if pick == "pr":
            self.browse(pr["url"])
        elif pick == "ticket":
            self.browse(g.jira_browse(key))
        elif pick == "follow-up":
            short = await self.ask(Ask(f"{key} · follow-up ShortName", f"A quick change cut from {branch}, after {key} “{r['summary']}”.\n"
                                       "2-4 PascalCase words: the folder is quick-<ShortName>.",
                                       default=g.shortname_from_title(r["summary"]),
                                       check=lambda v: "" if v and g.SHORT_RE.match(v) else "letters, digits, '.', '_' and '-' only"))
            if not short:
                return
            brief = await self.ask_brief(f"quick-{short}")
            if brief is None:
                return
            folder = g.quick_branch(short)
            extra = [f"A follow-up to {key}: no ticket; its PR goes to {branch}, and it shows under the rule on the epic screen."]
            extra += ["Its claude reads your brief first."] if brief else []
            if not await self.ask(Confirm(f"Start {folder}, a follow-up to {key}", self.start_lines(repo, folder, branch, extra), yes="Start it")):
                return
            args = ["new-quick", repo, short, "--base", branch]
            code, out = await self.grove(args, "grove " + " ".join(args))
            self.after(code, out, f"{folder} is ready.", f"grove new-quick {short} failed")
            if code == 0:
                self.deliver(repo, folder, brief, [])
            screen.reload()

    @work(exclusive=True, group="action")
    async def epic_add(self, screen: EpicScreen, summary: str = "") -> None:
        """a on the epic screen (or Enter on "+ add a step"): grove epic --add."""
        await self.add_step(screen, summary)

    async def add_step(self, screen: EpicScreen, summary: str = "") -> None:
        """A step's summary, optionally why / what / done when, and the step it
        comes after; grove epic --add creates it in Jira; then an offer to have
        the epic tab's claude flesh it out, where screenshots can be pasted."""
        g, plan = self.g, screen.plan
        if not plan or not plan["jira"]:
            self.notify(f"A step is a child of {screen.epic} in Jira, which is not read here"
                        + (f" ({plan['jira_why']})" if plan else "") + ".", severity="warning", timeout=10)
            return
        epic, repo, branch = plan["epic"], plan["repo"], plan["branch"]
        summary = await self.ask(Ask(f"{epic} · add a step", f"A child Task of {epic} “{plan['summary']}”, created in Jira by grove: "
                                     "Backlog, assigned to you, the epic's labels.\nIts summary, in the siblings' style:",
                                     default=summary, check=lambda v: "" if v.strip() else "a summary, please"))
        if not summary:
            return
        text = await self.ask(Write(f"{summary} · why, what, done when (optional)",
                                    "A line or two under each, or Skip: the template stands (a step of the epic, its summary, "
                                    f"merged into {branch or 'the branch'}) and the epic tab's claude can flesh it out next, "
                                    "screenshots and all.", text=STEP_TEMPLATE, skip="Skip: the template"))
        if text is None:
            return
        parts = step_text(text)
        steps = [r for r in plan["rows"] if not r["stray"] and not r["is_branch_ticket"]]
        last_open = next((r["key"] for r in reversed(steps) if r["status"].lower() not in g.CLOSED_STATUSES), None)
        options = [("", "last", "Jira ranks a new child last; no step it waits on")]
        options += [(r["key"], f"after {r['key']}", f"{r['status']} · {r['summary'][:50]} · ranked right after it, and it waits on it")
                    for r in steps]
        after = await self.ask(Choose(f"{summary} · after which step?", options,
                                      "The step it builds on: ranked right after it, with a Blocks link (WAITS ON).", start=last_open or ""))
        if after is None:
            return
        given = [k for k in ("why", "what", "done_when") if parts[k]]
        lines = [f"Creates “{summary}” in Jira: a Task under {epic}, Backlog, assigned to you, labelled like the epic "
                 "(its labels, else a sibling's).",
                 "Its description: Why / What / Done when, " + ("from what you wrote" if given else "the template")
                 + f", Done when ending “Merged into {branch or 'the integration branch'}.”"]
        lines.append(f"Ranks it right after {after}, with a Blocks link: it waits on {after}." if after else "It goes last among the steps.")
        if plan["pr"] and plan["pr"]["gh_state"] == "OPEN":
            lines.append(f"Updates the Plan in the integration PR #{plan['pr']['number']}.")
        if not await self.ask(Confirm(f"Add a step to {epic}", lines, yes="Create it")):
            return
        args = ["epic", epic, "--add", summary] + (["--after", after] if after else [])
        args += [a for k, flag in (("why", "--why"), ("what", "--what"), ("done_when", "--done-when")) if parts[k] for a in (flag, parts[k])]
        args += ["--repo", repo] if repo else []
        code, out = await self.grove(args, f"grove epic {epic} --add “{summary}”")
        key = next((m.group(1) for ln in out.splitlines() if (m := re.match(r"\s*([A-Z][A-Z0-9]+-[0-9]+) created: ", ln))), None)
        self.after(code, out, f"{key or 'The step'} added to {epic}.", "Adding the step failed")
        screen.reload()
        if code or not key:
            return
        pick = await self.ask(Choose(f"{key} is in Jira: flesh it out?", [
            ("tab", "in the epic tab: its claude fleshes it out", "paste screenshots there, describe the ask; it edits the description"),
            ("ticket", f"open {key} in the browser", "edit it there yourself"),
            ("done", "leave it", "the template stands; Enter on it starts it")],
            "grove tui cannot take a pasted image; the epic tab's claude can."))
        if pick == "ticket":
            self.browse(g.jira_browse(key))
        elif pick == "tab":
            await self.flesh_out(plan, key, summary)

    async def flesh_out(self, plan: dict, key: str, summary: str) -> None:
        """The epic tab (the integration branch's workspace, opened if it is not)
        focused, and its claude briefed to flesh out a new step with you."""
        g, epic, repo, branch = self.g, plan["epic"], plan["repo"], plan["branch"]
        tree = next((r for r in self.board.rows() if r["repo"] == repo and r["branch"] == branch), None) if branch else None
        if not tree:
            self.notify(f"{epic}'s integration branch has no worktree here, so no epic tab: flesh {key} out on its ticket.",
                        severity="warning", timeout=10)
            self.browse(g.jira_browse(key))
            return
        folder = tree["path"].name
        brief = write_brief(g, f"flesh-{key}", f"""# Flesh out {key}, a new step of {epic}, from grove tui

grove tui just created {key} “{summary}” as a child Task of {epic} (Backlog, assigned to me, the template description:
Why, What, Done when ending “Merged into {branch}.”). Flesh it out with me:

1. Read {key} and {epic} (getJiraIssue): the epic's description holds the rules every step follows.
2. Ask me what the step is about. I paste screenshots and describe the ask here.
3. Rewrite {key}'s description in ADF by CLAUDE.md's "Writing a description or comment": Why, What, Done when (keep
   “Merged into {branch}.”), and Builds on with the steps it needs, one card per bullet. Attach the screenshots I
   paste to {key} if your tools can; if they cannot, say so and I drag them onto the ticket.
4. Say in one line what changed. Do not start the step: Enter on it on grove tui's epic screen does that.""")
        if not in_herdr():
            self.notify(f"grove tui runs outside herdr, so it cannot reach the epic tab. Tell its claude: \"{brief_prompt(brief)}\"",
                        severity="warning", timeout=30)
            return
        label = g.herdr_label(repo, folder)
        try:
            spaces = await asyncio.to_thread(g.herdr_workspaces, label)
            if spaces:
                await asyncio.to_thread(g.herdr, "workspace", "focus", spaces[0]["workspace_id"])
            else:
                code, out = await self.grove(["open", repo, folder], f"grove open {repo} {folder}")
                if code:
                    self.after(code, out, "", "Opening the epic tab failed")
                    return
        except g.HerdrError as e:
            self.notify(f"herdr would not switch to the epic tab ({e}). Tell its claude: \"{brief_prompt(brief)}\"",
                        severity="error", timeout=30)
            return
        self.to_workspace(label, brief_prompt(brief), f"flesh out {key}", brief)

    @work(exclusive=True, group="action")
    async def epic_merge(self, screen: EpicScreen, r: dict) -> None:
        """m on the epic screen: grove epic --merge, after a confirmation of each
        stage; then an offer to remove the step's worktree."""
        g, plan = self.g, screen.plan
        key, epic, repo, branch, pr = r["key"], plan["epic"], plan["repo"], plan["branch"], r["pr"]
        if r["stray"] or r["is_branch_ticket"]:
            self.notify("m merges a step's PR into the integration branch: " + (
                "this is the branch's own ticket, whose PR goes to main when the epic is ready." if r["is_branch_ticket"] else
                "this worktree is no step (a follow-up's PR is merged on GitHub)."), severity="warning", timeout=10)
            return
        if not branch:
            self.notify(f"{epic} has no integration branch recorded.", severity="warning")
            return
        if not pr:
            self.notify(f"{key} has no PR into {branch}: f on the board (or /finish-ticket in its tab) opens one; "
                        "a step done on the branch itself: d.", severity="warning", timeout=10)
            return
        if pr["elsewhere"] or pr["gh_state"] == "CLOSED":
            self.notify(f"{key}'s PR #{pr['number']} " + (f"goes to {pr['base']}, not {branch}." if pr["elsewhere"] else
                                                         "was closed without merging."), severity="warning", timeout=10)
            return
        merged = pr["gh_state"] == "MERGED"
        if merged and r["status"].lower() == "done":
            self.notify(f"{key} is merged and Done: nothing to do.", timeout=6)
            return
        soft = None
        if not merged:
            if (hard := g.merge_refusal(pr, True)):
                self.notify(f"Not merged: {hard}", severity="warning", timeout=10)
                return
            soft = g.merge_refusal(pr, False)
        lines = [f"#{pr['number']} is merged already: the rest only." if merged else
                 f"Merges #{pr['number']} into {branch} on GitHub: a merge commit, the step's branch kept."]
        if soft:
            lines.insert(0, f"! {soft.replace(' with --anyway', '')}")
        lines += [f"Pulls {branch} in its worktree ({plan['branch_folder']}).", f"Moves {key} to Done."]
        if plan["pr"] and plan["pr"]["gh_state"] == "OPEN":
            lines.append(f"Updates the Plan in the integration PR #{plan['pr']['number']}.")
        if not await self.ask(Confirm(f"Merge {key} into {branch}", lines, yes="Merge it anyway" if soft else "Go ahead")):
            return
        args = ["epic", epic, "--merge", key, "--repo", repo] + (["--anyway"] if soft else [])
        code, out = await self.grove(args, "grove " + " ".join(args))
        self.after(code, out, f"#{pr['number']} merged into {branch}; {key} Done.", f"Merging {key} failed")
        screen.reload()
        w = r["worktrees"][0] if r["worktrees"] else None
        if code or not w or w["elsewhere"]:
            return
        if not await self.ask(Confirm(f"Remove {w['folder']}?", [
                f"#{pr['number']} is merged into {branch}: the step's worktree has done its job.",
                f"Deletes {w['path']} and its branch {w['branch']}; closes its herdr workspace (its claude must be idle)."],
                yes="Remove it")):
            return
        code, out = await self.grove(["remove", w["repo"], w["folder"]], f"grove remove {w['repo']} {w['folder']}")
        self.after(code, out, f"Removed {w['folder']}.", f"grove remove {w['folder']} failed")
        screen.reload()

    @work(exclusive=True, group="action")
    async def epic_mark_done(self, screen: EpicScreen, r: dict) -> None:
        """d on the epic screen: grove epic --done, Jira only, after a confirmation."""
        g, plan = self.g, screen.plan
        key, epic, repo, branch, pr = r["key"], plan["epic"], plan["repo"], plan["branch"], r["pr"]
        if r["stray"] or r["is_branch_ticket"]:
            self.notify("d marks a step Done: " + ("the branch's own ticket goes Done when the epic's PR merges."
                                                   if r["is_branch_ticket"] else "this worktree is no child of the epic."),
                        severity="warning", timeout=10)
            return
        if r["status"].lower() in g.CLOSED_STATUSES:
            self.notify(f"{key} is {r['status']} already.", timeout=6)
            return
        anyway = bool(pr and pr["gh_state"] == "OPEN")
        lines = [f"Moves {key} to Done in Jira, nothing else: a step done on {branch or 'the integration branch'} itself, "
                 "with no PR of its own."]
        if anyway:
            lines.insert(0, f"! Its PR #{pr['number']} is open: m merges it and moves {key} to Done. Mark it Done anyway?")
        if r["worktrees"]:
            lines.append(f"Its worktree {r['worktrees'][0]['folder']} stays.")
        if plan["pr"] and plan["pr"]["gh_state"] == "OPEN":
            lines.append(f"Updates the Plan in the integration PR #{plan['pr']['number']}.")
        if not await self.ask(Confirm(f"{key} → Done", lines, yes="Done anyway" if anyway else "Mark it Done")):
            return
        args = ["epic", epic, "--done", key, "--repo", repo] + (["--anyway"] if anyway else [])
        code, out = await self.grove(args, "grove " + " ".join(args))
        self.after(code, out, f"{key} is Done.", f"Moving {key} to Done failed")
        screen.reload()

    @work(exclusive=True, group="action")
    async def epic_sort(self, screen: EpicScreen, r: dict) -> None:
        """s on the epic screen: a row that is no plain step, sorted out. A child
        that is not a step: closed as covered (Done), or unparented on its
        ticket. A worktree cut from the branch that is no child: kept as a
        follow-up, or a step added for it."""
        g, plan = self.g, screen.plan
        if r["is_branch_ticket"]:
            self.notify(f"{r['key']} is the integration branch's own ticket: it belongs to the epic.", timeout=8)
            return
        if r["stray"]:
            folder = r["worktrees"][0]["folder"]
            pick = await self.ask(Choose(f"{folder}: cut from {plan['branch']}, no child of {plan['epic']}", [
                ("keep", "keep it: a follow-up", "a quick change dialing the result in belongs here, under the rule"),
                ("step", "add a step for it", f"a child Task of {plan['epic']} in Jira; this worktree stays a follow-up's")]))
            if pick == "step":
                await self.add_step(screen, default_summary(r))
            return
        key = r["key"]
        if r["status"].lower() in g.CLOSED_STATUSES:
            self.notify(f"{key} is {r['status']}: nothing to sort out.", timeout=6)
            return
        pick = await self.ask(Choose(f"{key} “{r['summary']}”: not a step of {plan['epic']}?", [
            ("covered", "close it as covered: Done", f"its work is covered by the epic (grove epic --done)"),
            ("unparent", "take it out of the epic", "on its ticket: Parent → none (opens it in the browser)"),
            ("keep", "leave it: it is a step", "")],
            "Every child of the epic counts as a step. A ticket that only led to the epic (the one that triggered it) is none."))
        if pick == "covered":
            if not await self.ask(Confirm(f"{key} → Done, as covered", [f"Moves {key} to Done in Jira: covered by {plan['epic']}'s work."]
                                          + ([f"! Its PR #{r['pr']['number']} is open."] if r["pr"] and r["pr"]["gh_state"] == "OPEN" else []),
                                          yes="Mark it Done")):
                return
            args = ["epic", plan["epic"], "--done", key, "--repo", plan["repo"], "--anyway"]
            code, out = await self.grove(args, "grove " + " ".join(args))
            self.after(code, out, f"{key} is Done, as covered.", f"Moving {key} to Done failed")
            screen.reload()
        elif pick == "unparent":
            self.browse(g.jira_browse(key))
            self.notify(f"On {key}: Parent → none. The epic screen drops it on its next read (r reads now).", timeout=10)

    def board_filter(self, repo: str) -> None:
        """Back to the board, showing the repo's worktrees."""
        while len(self.screen_stack) > 1:
            self.pop_screen()
        box = self.board_screen.query_one("#filter", Input)
        box.add_class("on")
        box.value = repo
        self.board_screen.query_one(DataTable).focus()

    def browse(self, url: str) -> None:
        if not url:
            self.notify("No link for this row.", severity="warning")
            return

        def go() -> None:
            if not open_url(url):
                self.call_from_thread(self.notify, url, title="Open this link (no browser here)", timeout=20)
        self.run_worker(go, thread=True, group="browse")

    # --- the log, and running grove ---------------------------------------------------

    def log_widget(self) -> RichLog | None:
        for screen in reversed(self.screen_stack):
            found = screen.query("#log")
            if found:
                return found.first()
        return None

    def action_toggle_log(self) -> None:
        self.log_open = not self.log_open
        log = self.log_widget()
        if log:
            log.set_class(self.log_open, "on")

    def log_write(self, line: Text | str) -> None:
        log = self.log_widget()
        if log:
            if not self.log_open:
                self.log_open = True
                log.add_class("on")
            log.write(line)

    def run_blocking(self, argv: list[str], title: str) -> tuple[int, str]:
        """A command, its output into the log as it comes: (exit code, output). Runs in a thread."""
        self.call_from_thread(self.log_write, Text(f"▸ {title}", style=f"bold {BLUE}"))
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        try:
            proc = subprocess.Popen(argv, cwd=str(self.g.DEV_ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
        except OSError as e:
            self.call_from_thread(self.log_write, Text(f"  could not run it: {e}", style=RED))
            return 127, str(e)
        out = []
        for line in proc.stdout:
            out.append(line)
            self.call_from_thread(self.log_write, Text("  " + line.rstrip("\n")))
        code = proc.wait()
        self.call_from_thread(self.log_write, Text(f"  {'done' if code == 0 else f'failed (exit {code})'}",
                                                   style=GREEN if code == 0 else RED))
        return code, "".join(out)

    async def grove(self, args: list[str], title: str) -> tuple[int, str]:
        """grove <args> as a subprocess: the CLI's own checks, refusals and output."""
        return await asyncio.to_thread(self.run_blocking, grove_argv(self.g, args), title)

    async def run_cmd(self, argv: list[str], title: str) -> tuple[int, str]:
        return await asyncio.to_thread(self.run_blocking, argv, title)

    def after(self, code: int, out: str, done: str, failed: str) -> None:
        """Say how a grove command went: its last error line when it failed."""
        if code == 0:
            self.notify(done, timeout=6)
        else:
            last = last_line(out)
            self.notify(f"{failed}: {last}" if last else failed, severity="error", timeout=15)
        self.load_all()

    async def ask(self, screen) -> object:
        return await self.push_screen_wait(screen)

    # --- hand-offs to claude -------------------------------------------------------

    def hand_off(self, find_pane, prompt: str, what: str, brief: Path | None) -> None:
        """Type prompt into the claude find_pane() returns, once it is idle; in a
        thread, so the board carries on. Never into one working or waiting at a
        prompt (that would answer it): it waits, up to HANDOFF_WAIT."""
        def run() -> None:
            deadline = time.time() + HANDOFF_WAIT
            told = False
            while time.time() < deadline:
                try:
                    pane = find_pane()
                except self.g.HerdrError:
                    pane = None
                if pane and pane.get("agent_status") in READY:
                    try:
                        send_prompt(self.g, pane["pane_id"], prompt)
                    except self.g.HerdrError as e:
                        self.call_from_thread(self.notify, f"{what}: herdr would not type into it ({e}).", severity="error")
                        return
                    self.call_from_thread(self.notify, f"{what}: handed to claude in {pane.get('workspace_id')}.", timeout=8)
                    return
                if pane and pane.get("agent_status") == "blocked" and not told:
                    told = True
                    self.call_from_thread(self.notify, f"{what}: the claude in {pane.get('workspace_id')} is waiting at a prompt "
                                                       "(a folder trust check?). Answer it there; the brief follows.", timeout=15)
                time.sleep(HANDOFF_POLL)
            where = f" The brief is {brief}: tell a claude \"{brief_prompt(brief)}\"" if brief else ""
            self.call_from_thread(self.notify, f"{what}: no idle claude took it within {HANDOFF_WAIT // 60} minutes.{where}",
                                  severity="warning", timeout=30)
        self.run_worker(run, thread=True, group="handoff")

    def to_launcher(self, brief: Path, what: str) -> None:
        """Give a brief to the launcher's claude (opening a launcher workspace if none)."""
        if not in_herdr():
            self.notify(f"{what}: grove tui runs outside herdr, so it cannot reach the launcher. "
                        f"Tell your launcher: \"{brief_prompt(brief)}\"", severity="warning", timeout=30)
            return
        g = self.g

        def find() -> dict | None:
            return launcher_pane(g)
        try:
            if not launcher_pane(g):
                wid = open_launcher(g)
                self.notify(f"No launcher was open: opened one, workspace {wid}.", timeout=8)
        except g.HerdrError as e:
            self.notify(f"{what}: herdr would not open a launcher ({e}). Tell one: \"{brief_prompt(brief)}\"",
                        severity="error", timeout=30)
            return
        self.hand_off(find, brief_prompt(brief), what, brief)

    def to_workspace(self, label: str, prompt: str, what: str, brief: Path | None) -> None:
        """Give a prompt to the claude in grove's workspace labelled label (as soon as it exists and is idle)."""
        g = self.g

        def find() -> dict | None:
            spaces = g.herdr_workspaces(label)
            return agent_pane_in(g, spaces[0]["workspace_id"]) if spaces else None
        self.hand_off(find, prompt, what, brief)

    # --- board actions ----------------------------------------------------------------

    def open_row(self, row: dict) -> None:
        if not in_herdr():
            self.notify("Enter switches to the worktree's herdr workspace: run grove tui inside herdr.", severity="warning")
            return
        if row["elsewhere"] or row["kind"] == "other":
            self.notify("grove did not make this worktree, so it has no grove workspace.", severity="warning")
            return
        if row["workspace"]:
            try:
                self.g.herdr("workspace", "focus", row["workspace"])
            except self.g.HerdrError as e:
                self.notify(f"herdr would not switch: {e}", severity="error")
                return
            self.count_open(row)
            return
        self.open_workspace(row)

    @work(exclusive=True, group="action")
    async def open_workspace(self, row: dict) -> None:
        label = self.g.herdr_label(row["repo"], row["path"].name)
        if not await self.ask(Confirm(f"Open {row['folder']}", [
                f"No herdr workspace is open for it. This opens \"{label}\" in {row['path']}, starts claude there and switches to it."],
                yes="Open it")):
            return
        code, out = await self.grove(["open", row["repo"], row["path"].name], f"grove open {row['repo']} {row['path'].name}")
        if not code:
            self.count_open(row)
        self.after(code, out, f"Opened {label}.", "grove open failed")

    def finish(self, row: dict) -> None:
        if row["kind"] not in ("ticket", "quick") or row["elsewhere"]:
            self.notify("f finishes a ticket or a quick change: a review checkout has nothing to finish.", severity="warning")
            return
        if (row["pr"] or {}).get("state") == "MERGED":
            self.notify(f"PR #{row['pr']['number']} merged already: x removes the worktree.", severity="warning")
            return
        if not in_herdr():
            self.notify("f types /finish-ticket into the worktree's claude through herdr: run grove tui inside herdr.", severity="warning")
            return
        self.finish_row(row)

    @work(exclusive=True, group="action")
    async def finish_row(self, row: dict) -> None:
        g = self.g
        pane = agent_pane_in(g, row["workspace"]) if row["workspace"] else None
        status = (pane or {}).get("agent_status")
        if pane and status == "working":
            self.notify(f"The claude in {row['workspace']} is working: f again once it is idle.", severity="warning")
            return
        if pane and status == "blocked":
            self.notify(f"The claude in {row['workspace']} is waiting at a prompt: answer it first.", severity="warning")
            return
        what = "rebases it on its base, pushes, opens the PR" + (f" and moves the ticket to {g.STATUS['review']}"
                                                                    if row["tracker"] == "jira" else "")
        lines = [f"/finish-ticket, typed into the claude in {row['workspace'] or 'a new workspace for it'}: it {what}.",
                 "It stops and says so if the tree has uncommitted changes or the rebase conflicts."]
        if not pane:
            lines.insert(0, "! No claude is open for it: this opens its workspace first.")
        if not await self.ask(Confirm(f"Finish {row['folder']}", lines, yes="Finish it")):
            return
        if not pane:
            code, out = await self.grove(["open", row["repo"], row["path"].name], f"grove open {row['repo']} {row['path'].name}")
            if code:
                self.after(code, out, "", "grove open failed")
                return
        self.to_workspace(g.herdr_label(row["repo"], row["path"].name), "/finish-ticket", f"Finish {row['folder']}", None)

    def park(self, row: dict) -> None:
        """c: park a row in review: close its herdr workspace (grove close), its
        worktree left as it is, while its PR waits; Enter opens it again."""
        if not in_herdr():
            self.notify("c closes the worktree's herdr workspace: run grove tui inside herdr.", severity="warning")
            return
        if row["kind"] not in ("ticket", "quick") or row["elsewhere"]:
            self.notify("c parks a ticket or quick change whose PR waits on review.", severity="warning")
            return
        if row["state"] == "parked":
            self.notify(f"{row['folder']} is parked already: Enter opens it again.", severity="warning")
            return
        if row["state"] != "in review":
            why = f"it is {row['state']}" if row["state"] else "it is not read yet"
            self.notify(f"c parks a row in review (its PR open, nothing uncommitted or unpushed): {why}.", severity="warning", timeout=10)
            return
        if not row["workspace"]:
            self.notify(f"No grove workspace is open for {row['folder']}; its panes are in {row['where']}: close them there.",
                        severity="warning", timeout=10)
            return
        self.park_row(row)

    @work(exclusive=True, group="action")
    async def park_row(self, row: dict) -> None:
        g = self.g
        try:
            pane = agent_pane_in(g, row["workspace"])
        except g.HerdrError as e:
            self.notify(f"herdr would not say what runs in {row['workspace']}: {e}", severity="error")
            return
        status = (pane or {}).get("agent_status")
        if status in ("working", "blocked"):
            self.notify(f"The claude in {row['workspace']} is " + ("working" if status == "working" else "waiting at a prompt")
                        + ": c again once it is idle.", severity="warning")
            return
        label = g.herdr_label(row["repo"], row["path"].name)
        pr = row["pr"] or {}
        if not await self.ask(Confirm(f"Park {row['folder']}", [
                f"grove close {row['repo']} {row['path'].name}: closes the herdr workspace \"{label}\""
                + (" and the claude in it" if pane else "") + f", while PR #{pr.get('number', '?')} waits on review.",
                f"The worktree stays as it is. Enter opens the workspace again (claude --resume there picks up its session)."
                + (" If a review on the PR has something to answer (changes requested, comments), its workspace reopens "
                   "and its claude is briefed on it." if review_handoff(g) else "")], yes="Park it")):
            return
        code, out = await self.grove(["close", row["repo"], row["path"].name], f"grove close {row['repo']} {row['path'].name}")
        self.after(code, out, f"Parked {row['folder']}.", "grove close failed")

    def model(self, row: dict) -> None:
        """m: switch the model of the claude in the worktree's workspace (/model
        typed into it once idle), open its workspace with a claude on one, or set
        the default every claude grove starts gets (grove model --default)."""
        if not in_herdr():
            self.notify("m types /model into the worktree's claude through herdr: run grove tui inside herdr "
                        "(grove model --default <model> sets the default from a shell).", severity="warning", timeout=10)
            return
        self.model_row(row)

    @work(exclusive=True, group="action")
    async def model_row(self, row: dict) -> None:
        g = self.g
        default = self.board.default_model
        current = row["models"][0] if row["models"] else None
        try:
            pane = agent_pane_in(g, row["workspace"]) if row["workspace"] else None
        except g.HerdrError as e:
            self.notify(f"herdr would not say what runs in {row['workspace']}: {e}", severity="error")
            return
        if row["workspace"] and not pane:
            self.notify(f"No claude in {row['folder']}'s workspace {row['workspace']}: run claude --model <model> there.", severity="warning")
            return
        options = [(m, m, hint) for m, hint in MODEL_CHOICES]
        options.append(("other", "another model…", "a full id, e.g. claude-opus-5-5[1m]"))
        options.append(("default", f"the default for new claudes: {default or OWN_MODEL}…",
                        "config.json's \"model\": what every claude grove starts gets (claude --model)"))
        note = (f"Runs {current['id']} now." if current else "No model read for it yet.") + (
            " /model typed into its claude once it is idle: that claude keeps it; Claude Code also saves it as its own default,"
            " which grove's default overrides for the claudes it starts." if pane else
            " No herdr workspace is open for it: this opens one with claude on the model.")
        family = current["model"].split("-")[0] if current else None
        pick = await self.ask(Choose(f"Model for {row['folder']}", options, note=note, start=family or default))
        if pick is None:
            return
        if pick == "default":
            await self.set_default_model(default)
            return
        model = pick
        if pick == "other":
            model = await self.ask(Ask("Model", note="an alias (opus, sonnet, haiku, fable) or a full id Claude Code accepts",
                                       default=current["id"] if current else "", placeholder="claude-opus-5-5[1m]",
                                       check=lambda v: "" if v and " " not in v else "a model alias or id, without spaces"))
            if not model:
                return
        label = g.herdr_label(row["repo"], row["path"].name)
        if pane:
            self.to_workspace(label, f"/model {model}", f"Model {model} for {row['folder']}", None)
            return
        if row["elsewhere"] or row["kind"] == "other":
            self.notify("grove did not make this worktree, so it has no grove workspace: claude --model in it instead.", severity="warning")
            return
        if not await self.ask(Confirm(f"Open {row['folder']} on {model}", [
                f"No claude is open for it. This opens \"{label}\" in {row['path']}, starts claude --model {model} there and switches to it."],
                yes="Open it")):
            return
        code, out = await self.grove(["open", row["repo"], row["path"].name, "--model", model],
                                     f"grove open {row['repo']} {row['path'].name} --model {model}")
        self.after(code, out, f"Opened {label} with claude on {model}.", "grove open failed")

    async def set_default_model(self, default: str | None) -> None:
        options = [(m, m, hint) for m, hint in MODEL_CHOICES]
        options.append(("other", "another model…", "a full id, e.g. claude-opus-5-5[1m]"))
        options.append(("none", "none", "Claude Code's own default: ~/.claude/settings.json's model, which /model in any session rewrites"))
        pick = await self.ask(Choose("Default model for new claudes", options, start=default or "none",
                                     note=f"Now: {default or 'none'}. Every claude grove starts from then on gets claude --model <it>; "
                                          "open ones keep theirs. Written to config.json (grove model --default)."))
        if pick is None:
            return
        value = pick
        if pick == "other":
            value = await self.ask(Ask("Default model", note="an alias (opus, sonnet, haiku, fable) or a full id Claude Code accepts",
                                       default=default or "", placeholder="claude-opus-5-5[1m]",
                                       check=lambda v: "" if v and " " not in v else "a model alias or id, without spaces"))
            if not value:
                return
        code, out = await self.grove(["model", "--default", value], f"grove model --default {value}")
        self.after(code, out, f"New claudes start on {value}." if value != "none" else "New claudes start on Claude Code's own default.",
                   "grove model failed")

    def remove(self, row: dict) -> None:
        if row["pending"]:
            why = runs_inside(row)
            if why:
                self.notify(f"x does not remove {row['path'].name}: {why}.", severity="warning", timeout=10)
                return
            self.finish_pending(row)
            return
        why = removable(row, "remote" in self.board.when)
        if why:
            self.notify(f"x does not remove {row['path'].name}: {why}.", severity="warning", timeout=10)
            return
        self.remove_row(row)

    @work(exclusive=True, group="action")
    async def remove_row(self, row: dict) -> None:
        g, b = self.g, self.board
        name = row["path"].name
        lines = [f"Deletes {row['path']}" + ("" if row["kind"] == "review" else f" and its branch {row['branch']}") + "."]
        if row["kind"] != "review":
            lines.append(f"PR #{row['pr']['number']} merged; nothing is uncommitted. Then pulls main.")
            if row["tracker"] == "jira":
                lines.append(f"Moves {row['ticket']} to Done" + ("." if b.hdr else ": by the launcher's claude (no Jira token here)."))
            elif row["tracker"] == "github":
                lines.append(f"Makes sure issue {row['ticket']} is closed.")
        if row["workspace"]:
            lines.append(f"Closes its herdr workspace {row['workspace']} (its claude must be idle).")
        # What X leaves it unticked for: said, and yours to decide.
        lines += [f"! {why}" for w in wrap_rows(b, [row]) if w["row"] for why in w["reasons"]]
        if not await self.ask(Confirm(f"Remove {name}", lines, yes="Remove it")):
            return
        code, out = await self.grove(["remove", row["repo"], name], f"grove remove {row['repo']} {name}")
        if code and "--close-holders" in out:
            held = [l.strip() for l in out.splitlines() if l.strip()][-6:]
            if await self.ask(Confirm(f"{name} is still held open", ["! " + held[-1]] + held[:-1] + [
                    "Close what holds it (claude, shells, herdr panes there) and remove it?"], yes="Close them and remove")):
                code, out = await self.grove(["remove", row["repo"], name, "--close-holders"],
                                             f"grove remove {row['repo']} {name} --close-holders")
        self.after(code, out, f"Removed {name}.", f"grove remove {name} failed")
        if code == 0 and row["tracker"] == "jira" and not b.hdr:
            b.keep_unmoved(drop=[row["ticket"]])
            brief = write_brief(g, f"done-{row['ticket']}", f"""# Move {row['ticket']} to {g.STATUS['done']}, from grove tui

grove tui removed {row['repo']}'s worktree {name} (its PR #{row['pr']['number']} merged). This machine has no Jira
token, so the ticket did not move. Move {row['ticket']} to {g.STATUS['done']} through {g.jira_mcp()}, if it is not there already,
and say so in one line. Nothing else.""")
            self.to_launcher(brief, f"{row['ticket']} → {g.STATUS['done']}")

    @work(exclusive=True, group="action")
    async def finish_pending(self, row: dict) -> None:
        """x on a row whose removal waits on something: grove remove --close-holders,
        after a confirmation. The tracker moved when the removal was asked for."""
        name = row["path"].name
        why = row.get("pending_why") or "its reaper's log says nothing yet"
        lines = [f"Its removal is pending: {why}.",
                 f"Runs grove remove {row['repo']} {name} --close-holders: stops the reaper waiting for it, closes what holds the folder "
                 f"(herdr panes, and processes on the allowlist only: {' '.join(self.g.HOLDER_ALLOWLIST)}, an ssh tunnel only "
                 "when nothing is connected; anything else and it refuses), then removes it as x does.",
                 "A Claude Code session closed there resumes with 'claude --resume'."]
        if not await self.ask(Confirm(f"Finish removing {name}", lines, yes="Close them and remove")):
            return
        code, out = await self.grove(["remove", row["repo"], name, "--close-holders"],
                                     f"grove remove {row['repo']} {name} --close-holders")
        self.after(code, out, f"Removed {name}.", f"grove remove {name} failed")

    def switch(self, row: dict) -> None:
        """S: carry the worktree's session to another agent or account (grove switch)."""
        if not in_herdr():
            self.notify("S switches through herdr: run grove tui inside herdr (grove switch <worktree> --to <agent> from a shell).",
                        severity="warning", timeout=10)
            return
        self.switch_row(row)

    def switch_choices(self) -> tuple[list[tuple[str, str, str]], list[str]]:
        g = self.g
        agents = [(k, g.agent_name_of(k), "") for k in g.offered_agents()]
        try:
            accounts = list((g.accounts_config() or {}).get("accounts") or {})
        except g.Fail:
            accounts = []
        return agents, accounts

    async def pick_account(self, accounts: list[str]) -> str | None | bool:
        """None: the repo's own (no --account); False: backed out; else the account's name."""
        if not accounts:
            return None
        pick = await self.ask(Choose("Account", [("", "as grove would choose", "the repo's account, else the default")] +
                                     [(a, a, "") for a in accounts], start=""))
        if pick is None:
            return False
        return pick or None

    @work(exclusive=True, group="action")
    async def switch_row(self, row: dict) -> None:
        agents, accounts = self.switch_choices()
        pick = await self.ask(Choose(f"Switch {row['folder']} to", agents,
                                     note="The agent is stopped (its automatic continue cancelled), a handoff note is written, and the new one starts in the same workspace.",
                                     start=None))
        if pick is None:
            return
        account = await self.pick_account(accounts)
        if account is False:
            return
        what = f"{row['repo']}/{row['path'].name}"
        args = ["switch", what, "--to", pick] + (["--account", account] if account else [])
        if not await self.ask(Confirm(f"Switch {row['folder']}", [f"grove {' '.join(args)}"], yes="Switch")):
            return
        code, out = await self.grove(args, f"grove {' '.join(args)}")
        self.after(code, out, f"{row['folder']} now runs {pick}.", "grove switch failed")

    def switch_limited(self) -> None:
        """L: every session whose agent hit a usage limit, to another agent (grove switch --from --to --limited)."""
        if not in_herdr():
            self.notify("L switches through herdr: run grove tui inside herdr.", severity="warning", timeout=10)
            return
        self.switch_limited_run()

    @work(exclusive=True, group="action")
    async def switch_limited_run(self) -> None:
        agents, accounts = self.switch_choices()
        frm = await self.ask(Choose("Which agent hit its limit", agents, note="Only sessions whose pane shows a real usage-limit message are switched.",
                                    start=None))
        if frm is None:
            return
        to = await self.ask(Choose("Switch them to", [a for a in agents if a[0] != frm] or agents, start=None))
        if to is None:
            return
        account = await self.pick_account(accounts)
        if account is False:
            return
        args = ["switch", "--from", frm, "--to", to, "--limited"] + (["--account", account] if account else [])
        if not await self.ask(Confirm("Switch every limited session", [f"grove {' '.join(args)}"], yes="Switch them")):
            return
        code, out = await self.grove(args, f"grove {' '.join(args)}")
        self.after(code, out, "Limited sessions switched.", "grove switch failed")

    @work(exclusive=True, group="action")
    async def timeline(self, row: dict) -> None:
        """T: the worktree's moves between agents and accounts, in the log."""
        await self.grove(["timeline", f"{row['repo']}/{row['path'].name}"], f"grove timeline {row['repo']}/{row['path'].name}")

    def wrap_up(self) -> None:
        """X: everything finished, on one screen (WrapUp); Enter does what is ticked."""
        if "remote" not in self.board.when:
            self.notify("X waits for the PRs to be read: a moment.", severity="warning")
            return
        if self.wrapping:
            self.notify("The last wrap-up is still running: l shows its log.", severity="warning")
            return
        rows = wrap_rows(self.board, self.board.rows())
        if not rows:
            self.notify("Nothing is finished: no merged PR with a worktree or a ticket left, and no finished review.", timeout=6)
            return
        self.ask_wrap_up(rows)

    @work(exclusive=True, group="action")
    async def ask_wrap_up(self, rows: list[dict]) -> None:
        picked = await self.ask(WrapUp(rows))
        if picked:
            self.wrapping = True
            self.do_wrap_up([w for w in rows if w["id"] in picked])

    @work(group="wrap-up")  # a group of its own: another key's action must not cancel it halfway
    async def do_wrap_up(self, rows: list[dict]) -> None:
        """Each ticked row, one after another: grove remove (which moves its
        ticket), or grove done where the worktree stays or there is none. Then
        a line per row in the log, what it did and what it could not, and one
        toast. Without a Jira token, one brief takes the tickets to Done."""
        g, b = self.g, self.board
        done, report, by_launcher = g.STATUS["done"], [], {}
        try:
            for w in rows:
                did, could_not = [], ""
                row, ticket = w["row"], w["ticket"]
                if not w["keep"]:
                    name = row["path"].name
                    code, out = await self.grove(["remove", row["repo"], name], f"grove remove {row['repo']} {name}")
                    if code == 0:
                        did.append("removed")
                    elif "--close-holders" in out:
                        could_not = "not removed: held open, x it alone to close what holds it"
                    else:
                        could_not = f"not removed: {last_line(out) or f'exit {code}'}"
                if ticket and not could_not:
                    if not b.hdr:
                        by_launcher[ticket] = {"repo": row["repo"] if row else w["pr"]["repo"], "number": w["pr"]["number"],
                                               "url": w["pr"].get("url")}
                        did.append(f"{ticket} → {done} by the launcher's claude")
                    elif w["keep"]:
                        could_not = await self.move_to_done(ticket)
                    else:  # grove remove moved it, but exits 0 when Jira would not: ask Jira
                        status = (await asyncio.to_thread(g.jira_status, ticket, b.hdr))[0]
                        if status.lower() == done.lower():
                            b.keep_unmoved(drop=[ticket])
                        else:
                            could_not = f"{ticket} did not move to {done}: it is {status}"
                            # Its worktree is gone: on record, so X still lists it.
                            b.keep_unmoved(add={ticket: {**w["pr"], "repo": b.slug_of.get(row["repo"], row["repo"]), "branch": row["branch"]}})
                    if b.hdr and not could_not:
                        did.append(f"{ticket} → {done}")
                report.append((w["name"], did, could_not))
        finally:
            self.wrapping = False
        for name, did, could_not in report:
            said = "; ".join(did + ([could_not] if could_not else []))
            self.log_write(Text(f"{'✗' if could_not else '✓'} {name}: {said}", style=RED if could_not else GREEN))
        failed = [f"{name}: {could_not}" for name, _, could_not in report if could_not]
        self.notify("\n".join([f"Wrapped up {len(report) - len(failed)} of {len(report)}; the log says what each did."] + failed),
                    severity="warning" if failed else "information", timeout=20 if failed else 8)
        self.load_all()
        if by_launcher:
            self.done_by_launcher(list(by_launcher.items()))

    # --- serve: start or stop a worktree's app --------------------------------------------

    def serve(self, row: dict) -> None:
        """v: stop what runs in the worktree, or start its app in a "serve" tab of
        its herdr workspace, where its output shows and Ctrl+C stops it too."""
        if row["running"]:
            self.stop_row(row)
            return
        if not in_herdr():
            self.notify(f"v starts the app in a herdr tab: run grove tui inside herdr, or grove serve in {row['path']}.",
                        severity="warning", timeout=10)
            return
        if row["elsewhere"] or row["kind"] == "other":
            self.notify("grove did not make this worktree, so it has no grove workspace: grove serve in it instead.", severity="warning")
            return
        g = self.g
        if "serve" not in g.repo_tasks(row["repo"]) and not g.convention_serve(row["path"]):
            self.notify(f"{row['repo']} has no serve task and no way to run itself grove knows (.wp-env.json, a compose file, "
                        "package.json dev/start). grove task, in it, lists its tasks.", severity="warning", timeout=12)
            return
        self.start_row(row)

    @work(exclusive=True, group="action")
    async def start_row(self, row: dict) -> None:
        g = self.g
        label = g.herdr_label(row["repo"], row["path"].name)
        if not row["workspace"]:
            if not await self.ask(Confirm(f"Serve {row['folder']}", [
                    f"No herdr workspace is open for it. This opens \"{label}\" (with claude), then starts grove serve in a "
                    "\"serve\" tab there."], yes="Open and serve")):
                return
            code, out = await self.grove(["open", row["repo"], row["path"].name], f"grove open {row['repo']} {row['path'].name}")
            if code:
                self.after(code, out, "", "grove open failed")
                return
        spaces = await asyncio.to_thread(g.herdr_workspaces, label)
        if not spaces:
            self.notify(f"No herdr workspace \"{label}\" to start it in.", severity="error")
            return
        try:
            # GROVE_OWN_PANE: grove stop closes the pane once the app is down, as it opened it.
            made = await asyncio.to_thread(g.herdr, "tab", "create", "--workspace", spaces[0]["workspace_id"], "--cwd", str(row["path"]),
                                           "--label", "serve", "--env", "GROVE_OWN_PANE=1")
            await asyncio.to_thread(g.herdr, "pane", "run", made["root_pane"]["pane_id"], "grove serve")
        except (g.HerdrError, KeyError, TypeError) as e:
            self.notify(f"herdr would not start it: {e}", severity="error", timeout=12)
            return
        self.log_write(Text(f"▸ grove serve in {row['path']} (tab \"serve\" of {label})", style=f"bold {BLUE}"))
        self.notify(f"Starting {row['folder']}'s app in the \"serve\" tab of {label}: RUNNING shows it, and its port, once it is up.",
                    timeout=8)

    @work(exclusive=True, group="action")
    async def stop_row(self, row: dict) -> None:
        recs = row["running"]
        lines = [f"{r.get('task')} ({ports_text(r)}, pid {r.get('child')}): "
                 + ("Ctrl+C in its herdr pane, ended if it is still up after a few seconds" if r.get("pane")
                    else "its processes ended (it is not in a herdr pane grove can type Ctrl+C into)") for r in recs]
        if any(r.get("own_pane") for r in recs):
            lines.append("The \"serve\" tab grove opened for it closes too.")
        if not await self.ask(Confirm(f"Stop {row['folder']}", lines, yes="Stop it")):
            return
        code, out = await self.grove(["stop", row["repo"], row["path"].name], f"grove stop {row['repo']} {row['path'].name}")
        self.after(code, out, f"Stopped {row['folder']}.", "grove stop failed")

    # --- new work ------------------------------------------------------------------------

    def action_new_work(self) -> None:
        self.new_work()

    @work(exclusive=True, group="action")
    async def send_feedback(self) -> None:
        """grove feedback's questions and its report to confirm (grove_feedback.py)."""
        await self.g.sibling_module("grove_feedback").tui_flow(self, sys.modules[__name__])

    @work(exclusive=True, group="action")
    async def new_work(self) -> None:
        g = self.g
        if self.links:
            options = [("", f"{here_name()} (here)", "this machine")] + [
                (n, n, link.state.status + (f": {link.state.error}" if link.state.error else ""))
                for n, link in self.links.items()]
            where = await self.ask(Choose("New work · on which machine", options))
            if where is None:
                return
            if where:
                link = self.links[where]
                if link.state.status != "online":
                    self.notify(f"{where} is {link.state.status}: nothing can be started there now.", severity="warning")
                    return
                await self.peer_new_work(link)
                return
        repo = await self.pick_repo()
        if not repo:
            return
        # A repo just shared (its repos.json PR not merged) has the default policy until then.
        entry = g.find_repo(repo) or {"name": repo}
        p = g.policy(entry)
        tracker = g.entry_tracker(entry)
        kinds = []
        if tracker:
            ticket_hint = f"{tracker.get('project') or 'PROJ'}-XXXX" if tracker["type"] == "jira" else "GH-12, an issue of " + tracker["repo"]
            kinds.append(("ticket", "Existing ticket", f"start {ticket_hint}"))
            if tracker["type"] == "jira":
                kinds.append(("new-ticket", "New ticket", "describe it: the launcher's claude creates it in Jira, then starts it"))
            else:
                kinds.append(("new-ticket", "New issue", "describe it: the launcher's claude opens the issue, then starts it"))
        kinds.append(("quick", "Quick change", "no ticket, still a PR" + ("; may skip the PR" if g.skips_review(p) else "")))
        kinds.append(("review", "Review a PR", "someone else's, a read-only checkout"))
        note = f"{repo}: tracker {p['tracker']}, {p['defaultChange']} by default" + ("" if tracker else ": no tickets, every change is quick")
        kind = await self.ask(Choose(f"New work · {repo} · what", kinds, note,
                                     start="ticket" if p["defaultChange"] == "ticket" and tracker else "quick"))
        if not kind:
            return
        if kind == "ticket":
            await self.new_ticket(repo, tracker)
        elif kind == "new-ticket":
            await self.new_tracker_ticket(repo, tracker)
        elif kind == "quick":
            await self.new_quick(repo)
        else:
            await self.new_review(repo)

    async def pick_repo(self) -> str | None:
        g = self.g
        rows = await asyncio.to_thread(g.repo_rows)
        options = []
        for r in sorted(rows, key=lambda r: (not (r["on"] and r["state"] == "cloned"), r["repo"])):
            hint = f"{r['tracker']} · {r['defaultChange']}" + (" · direct push" if r["directPush"] else "")
            if not r["on"]:
                hint += " · off in this environment"
            if r["state"] != "cloned":
                hint += " · not cloned: asks first"
            options.append((r["repo"], r["repo"], hint))
        options.append(("+add", "+ another repo…", "one not set up here, or a new one"))
        repo = await self.ask(Choose("New work · which repo", options))
        if repo == "+add":
            return await self.add_repo_flow()
        if repo and next(r for r in rows if r["repo"] == repo)["state"] != "cloned":
            r = next(r for r in rows if r["repo"] == repo)
            if not await self.ask(Confirm(f"Clone {repo}", ([f"! {repo} is off in this environment (a repo may belong to the other one, "
                                                             "Windows or WSL)."] if not r["on"] else []) +
                                          [f"{repo} has no base clone here yet. This clones it to "
                                           f"{g.repo_root(repo) / 'main'} and lists it in config.json (grove add-repo)."],
                                          yes="Clone it")):
                return None
            code, out = await self.grove(["add-repo", repo], f"grove add-repo {repo}")
            self.after(code, out, f"{repo} is cloned.", f"grove add-repo {repo} failed")
            return repo if code == 0 else None
        return repo

    async def pick_base(self, repo: str) -> str | None:
        """main, or an open change's branch in the repo (an integration branch), or another typed."""
        branches = sorted({b for r, p, b in self.board.trees if r == repo and b != "(detached)" and p.parent == self.g.repo_root(r)})
        options = [("main", "main", "the usual")] + [(b, b, "an open worktree's branch: the PR goes there") for b in branches]
        options.append(("+other", "another branch…", "on origin, or local"))
        base = await self.ask(Choose(f"{repo} · cut it from", options,
                                     "An integration branch (feature PRs that merge into one branch) is picked here; everything else is main."))
        if base == "+other":
            base = await self.ask(Ask(f"{repo} · base branch", "Its name, on origin or a local branch.",
                                      check=lambda v: "" if v and " " not in v else "a branch name"))
        return base

    async def ask_brief(self, title: str) -> str | None:
        return await self.ask(Write(f"{title} · what should claude start on? (optional)",
                                    "This becomes the brief its claude reads first, so it starts work at once. "
                                    "Skip it and the claude just waits for you.", skip="Skip: no brief"))

    async def ask_kind(self, repo: str) -> str | None:
        """code or no-code, for a repo whose policy has a ticketsFolder; code (no question) otherwise."""
        folder = self.g.policy(self.g.find_repo(repo) or {"name": repo})["ticketsFolder"]
        if not folder:
            return "code"
        return await self.ask(Choose(f"{repo} · what kind of ticket", [
            ("code", "code", "a change to this repo's code"),
            ("no-code", "no-code", f"configuration, investigation or admin: notes in {folder}/, the work recorded in the ticket and Confluence")]))

    def start_lines(self, repo: str, folder: str, base: str, extra: list[str]) -> list[str]:
        g = self.g
        lines = [f"Pulls {repo}'s main, makes {g.repo_root(repo) / folder}, branch {folder} from {'main' if base == 'main' else base}.",
                 "Installs its dependencies (worktree setup: venv, npm, copied files)."]
        lines += extra
        if in_herdr():
            lines.append(f"Opens herdr workspace \"{g.herdr_label(repo, folder)}\" with claude in it.")
        else:
            lines.append("! grove tui runs outside herdr: no workspace or claude is opened; open a tab there yourself.")
        return lines

    def deliver(self, repo: str, folder: str, brief_text: str, steps: list[str], name: str | None = None) -> None:
        """After a worktree is made: its claude gets a brief when there is one (or a step it must do).
        name: the brief's file (under STATE_DIR/briefs), <repo>-<folder> without it."""
        if not brief_text and not steps:
            return
        body = f"# {folder} ({repo}), from grove tui\n\n"
        if steps:
            body += "First:\n" + "\n".join(f"- {s}" for s in steps) + "\n\n"
        body += brief_text if brief_text else "Then wait for me."
        brief = write_brief(self.g, name or f"{repo}-{folder}", body)
        if in_herdr():
            self.to_workspace(self.g.herdr_label(repo, folder), brief_prompt(brief), folder, brief)
        else:
            self.notify(f"Brief for {folder} is {brief}: tell its claude \"{brief_prompt(brief)}\"", timeout=30)

    async def new_ticket(self, repo: str, tracker: dict) -> None:
        g, b = self.g, self.board
        jira = tracker["type"] == "jira"

        def check(v: str) -> str:
            try:
                g.ticket_key(repo, tracker, v)
                return ""
            except g.Fail as e:
                return str(e)
        project = tracker.get("project") or ""
        raw = await self.ask(Ask(f"{repo} · ticket", f"{project or 'PROJ'}-XXXX (Jira{' ' + project if project else ''})" if jira
                                 else f"GH-12, #12 or 12 (an issue of {tracker['repo']})",
                                 check=check, placeholder=f"{project or 'PROJ'}-1234" if jira else "GH-12"))
        if not raw:
            return
        key = g.ticket_key(repo, tracker, raw)
        summary, status, why = "", "", ""
        if jira and b.hdr:
            status, summary = await asyncio.to_thread(g.jira_status, key, b.hdr)
        elif not jira:
            issue, why = await asyncio.to_thread(g.gh_issue, tracker["repo"], key)
            if issue:
                status, summary = issue["state"].lower(), issue["title"]
                if issue["state"] != "OPEN":
                    self.notify(f"Issue #{issue['number']} is closed: reopen it to work on it.", severity="error", timeout=10)
                    return
        found = (f"{key}: {status} · “{summary}”" if summary else
                 f"{key}: {status or why or ('not read: no Jira token here' if jira else 'not read')}")
        short = await self.ask(Ask(f"{key} · ShortName", f"{found}\n2-4 PascalCase words joined by hyphens: the folder is {key}-<ShortName>.",
                                   default=g.shortname_from_title(summary) if summary else "",
                                   check=lambda v: "" if v and g.SHORT_RE.match(v) else "letters, digits, '.', '_' and '-' only"))
        if not short:
            return
        kind = await self.ask_kind(repo)
        if not kind:
            return
        no_code = kind == "no-code"
        base = await self.pick_base(repo)
        if not base:
            return
        if no_code:
            brief = await self.ask(Write(f"{key} · anything to add to its brief? (optional)",
                                         "Its claude is briefed already: do the work, log it in the notes, record it in the ticket, "
                                         "keep the Confluence page current. What you write here is added.", skip="Skip: nothing to add"))
        else:
            brief = await self.ask_brief(key)
        if brief is None:
            return
        folder = f"{key}-{short}"
        extra = []
        steps = []
        if jira:
            if b.hdr:
                extra.append(f"Moves {key} to {g.STATUS['start']}.")
            else:
                extra.append(f"Its claude moves {key} to {g.STATUS['start']} (no Jira token here: through the Jira MCP).")
                steps.append(f"Move {key} to {g.STATUS['start']} through {g.jira_mcp()} (grove could not: no Jira token here), unless it is there already.")
        if [p for r, p, _ in b.trees if r == repo and re.match(rf"^{re.escape(key)}[-_]", p.name)]:
            extra.append(f"! {key} has a worktree already (one ticket = one worktree).")
        if no_code:
            notes = f"{g.policy(g.find_repo(repo))['ticketsFolder']}/{folder}/README.md"
            extra.append(f"A no-code ticket: writes {notes} and briefs its claude to do the work, "
                         "record it in the ticket and keep the topic's Confluence page current" + (", with your words added." if brief else "."))
        elif brief:
            extra.append("Its claude reads your brief first.")
        if not await self.ask(Confirm(f"Start {folder}", self.start_lines(repo, folder, base, extra), yes="Start it")):
            return
        args = ["new-ticket", repo, key, short] + ([] if base == "main" else ["--base", base])
        title = "grove " + " ".join(args + (["--no-code"] if no_code else []))
        if no_code:
            # grove writes the brief (with the start-status step when it could not move the ticket)
            # and starts the claude on it.
            args += ["--no-code"] + (["--note", brief] if brief else [])
        code, out = await self.grove(args, title)
        self.after(code, out, f"{folder} is ready.", f"grove new-ticket {key} failed")
        if code == 0 and not no_code:
            self.deliver(repo, folder, brief, steps)

    async def new_quick(self, repo: str) -> None:
        g = self.g
        short = await self.ask(Ask(f"{repo} · quick change", "Its ShortName, 2-4 PascalCase words joined by hyphens: the folder is quick-<ShortName>.",
                                   check=lambda v: "" if v and g.SHORT_RE.match(v) else "letters, digits, '.', '_' and '-' only",
                                   placeholder="Fix-Report-Typo"))
        if not short:
            return
        base = await self.pick_base(repo)
        if not base:
            return
        brief = await self.ask_brief(f"quick-{short}")
        if brief is None:
            return
        folder = g.quick_branch(short)
        extra = ["No ticket; /finish-ticket opens its PR without a key."] + (["Its claude reads your brief first."] if brief else [])
        if not await self.ask(Confirm(f"Start {folder}", self.start_lines(repo, folder, base, extra), yes="Start it")):
            return
        args = ["new-quick", repo, short] + ([] if base == "main" else ["--base", base])
        code, out = await self.grove(args, "grove " + " ".join(args))
        self.after(code, out, f"{folder} is ready.", f"grove new-quick {short} failed")
        if code == 0:
            self.deliver(repo, folder, brief, [])

    async def new_review(self, repo: str) -> None:
        g = self.g
        base = g.repo_root(repo) / "main"
        prs, why = await asyncio.to_thread(g.gh_json, ["pr", "list", "--state", "open", "--limit", "50", "--json", "number,title,author,isDraft"], base)
        mine, _ = await asyncio.to_thread(g.gh_json, ["pr", "list", "--state", "open", "--search", "review-requested:@me", "--json", "number"], base)
        asked = {p["number"] for p in mine or []}
        have = {p.name for r, p, _ in self.board.trees if r == repo}
        options = []
        for pr in sorted(prs or [], key=lambda p: (p["number"] not in asked, -p["number"])):
            hint = (pr.get("author") or {}).get("login", "")
            if pr["number"] in asked:
                hint = "asks for your review · " + hint
            if pr.get("isDraft"):
                hint += " · draft"
            if f"review-PR{pr['number']}" in have:
                hint += " · checked out: picking it moves it to the PR's new head"
            options.append((str(pr["number"]), f"#{pr['number']} {pr['title'][:60]}", hint))
        options.append(("+number", "a PR by number…", ""))
        note = "" if prs is not None else f"Open PRs not read ({why})."
        n = await self.ask(Choose(f"{repo} · review which PR", options, note))
        if n == "+number":
            n = await self.ask(Ask(f"{repo} · PR number", check=lambda v: "" if re.match(r"^#?(PR-?)?[1-9][0-9]*$", v, re.I) else "a number: 401"))
            n = re.sub(r"\D", "", n) if n else n
        if not n:
            return
        await self.check_out_review(repo, n)

    def pr_repo_args(self, repo: str, slug: str) -> list[str]:
        """new-review's --pr-repo, when the PR asked for is on another GitHub repo than repo's PRs'."""
        return ["--pr-repo", slug] if slug and slug.lower() != self.g.pr_slug(repo).lower() else []

    async def check_out_review(self, repo: str, n: str, slug: str = "") -> None:
        """Confirm and run grove new-review for PR #n of repo (on GitHub repo slug, when not repo's PRs'), with an optional brief."""
        g = self.g
        brief = await self.ask_brief(f"review-PR{n}")
        if brief is None:
            return
        folder = f"review-PR{n}"
        lines = [f"Fetches PR #{n}'s head and checks it out, detached and read-only, at {g.repo_root(repo) / folder}.",
                 "Installs its dependencies; no run steps (they would run the PR's code)."]
        lines.append(f"Opens herdr workspace \"{g.herdr_label(repo, folder)}\" with claude (/review-pr reviews it)." if in_herdr()
                     else "! grove tui runs outside herdr: no workspace or claude is opened.")
        if brief:
            lines.append("Its claude reads your brief first.")
        if not await self.ask(Confirm(f"Review PR #{n} in {repo}", lines, yes="Check it out")):
            return
        code, out = await self.grove(["new-review", repo, n, *self.pr_repo_args(repo, slug)], f"grove new-review {repo} {n}")
        self.after(code, out, f"{folder} is ready.", f"grove new-review {n} failed")
        if code == 0:
            self.deliver(repo, folder, brief, [])

    async def new_tracker_ticket(self, repo: str, tracker: dict) -> None:
        """A ticket that does not exist yet: described here, created by the launcher's claude
        (the Jira conventions are judgment: type, assignee, label, epic), then started."""
        g = self.g
        jira = tracker["type"] == "jira"
        noun = "ticket" if jira else "issue"
        summary = await self.ask(Ask(f"{repo} · new {noun}", "Its summary, one line." + (" It becomes the Jira summary." if jira else ""),
                                     placeholder="Intranet: export deliveries to CSV"))
        if not summary:
            return
        details = await self.ask(Write(f"{repo} · new {noun} · why and what",
                                       "A few lines: the problem or reason, what it should deliver, how to tell it is done.",
                                       skip="Skip"))
        if details is None:
            return
        answers = []  # (question, the option picked), the pack's questions for this tracker
        for q in g.ticket_questions(tracker["type"]):
            picked = await self.ask(Choose(f"{repo} · {q['ask']}", [(o["value"], o["label"], o["detail"]) for o in q["options"]]))
            if not picked:
                return
            answers.append((q, next(o for o in q["options"] if o["value"] == picked)))
        kind = await self.ask_kind(repo)
        if not kind:
            return
        base = await self.pick_base(repo)
        if not base:
            return
        brief = await self.ask_brief(f"new {noun}")
        if brief is None:
            return
        notes = "".join(", " + o["confirm"] for _, o in answers if o["confirm"])
        lines = [f"Your launcher's claude creates the {noun} in {'Jira ' + (tracker.get('project') or '') if jira else tracker['repo']}" +
                 (", by the Jira conventions (a Task, assigned to you, labelled" + notes + ")"
                  if jira else notes and f" ({notes[2:]})") + ",",
                 f"then starts it in {repo} with /start-ticket" + (" as a no-code ticket" if kind == "no-code" else "")
                 + ("" if base == "main" else f" off {base}") + ".",
                 "Its workspace appears on the board; " + ("its claude reads your brief first." if brief else "its claude waits for you.")]
        if not in_herdr():
            lines.append("! grove tui runs outside herdr: it writes the brief for your launcher to read instead.")
        if not await self.ask(Confirm(f"New {noun} in {repo}", lines, yes="Hand it to the launcher")):
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        work = write_brief(self.g, f"work-{repo}-{stamp}", brief) if brief else None
        musts = "".join(q["instruction"] + ", " for q, _ in answers if q["instruction"])
        if jira:
            kind_lines = []
            create = (f"in Jira {tracker.get('project') or ''}, following the Jira conventions in CLAUDE.md (a Task, assigned to me, "
                      f"a label in use, {musts}a short ADF description from the text above)")
        else:
            kind_lines = ["Tracker: GitHub Issues of " + tracker["repo"]]
            create = "in " + tracker["repo"] + " with gh, assigned to me" + (f" ({musts[:-2]})" if musts else "")
        kind_lines += [o["brief"] for _, o in answers if o["brief"]]
        kind_line = "\n".join(kind_lines)
        start = (", as a no-code ticket (--no-code)" if kind == "no-code" else "") + ("" if base == "main" else ", --base " + base)
        then = (f"Once its workspace is open and its claude idle, type into it: \"{brief_prompt(work)}\"" if work
                else "Leave its claude waiting for me.")
        text = f"""# New {noun} for {repo}, from grove tui

Summary: {summary}
{kind_line + chr(10) if kind_line else ""}Kind: {kind}
Base: {base}

{details or '(no description given)'}

1. Create the {noun} {create}.
2. Start it in {repo} with /start-ticket, a ShortName from the summary{start}.
3. {then}
Say in one line what you created and where it is."""
        brief_path = write_brief(self.g, f"new-{noun}-{repo}-{stamp}", text)
        self.to_launcher(brief_path, f"New {noun} in {repo}")

    # --- repos ---------------------------------------------------------------------

    def repo_toggle(self, r: dict, screen: ReposScreen) -> None:
        self.repo_toggle_flow(r, screen)

    @work(exclusive=True, group="action")
    async def repo_toggle_flow(self, r: dict, screen: ReposScreen) -> None:
        to = "off" if r["on"] else "on"
        if to == "off" and r["trees"]:
            if not await self.ask(Confirm(f"Turn {r['repo']} off here", [
                    f"! It has {len(r['trees'])} open worktree(s); they stay as they are.",
                    "config.json stops listing it; its base clone stays where it is."], yes="Turn it off")):
                return
        code, out = await self.grove(["policy", r["repo"], "--here", to], f"grove policy {r['repo']} --here {to}")
        self.after(code, out, f"{r['repo']} is {to} here.", "grove policy failed")
        screen.reload()

    def repo_undo(self, r: dict, screen: ReposScreen) -> None:
        self.repo_undo_flow(r, screen)

    @work(exclusive=True, group="action")
    async def repo_undo_flow(self, r: dict, screen: ReposScreen) -> None:
        entry = self.g.find_repo(r["repo"])
        if not await self.ask(Confirm(f"Undo {r['repo']}'s override", [
                "repos.local.json overrides here: " + "; ".join(self.g.override_notes(entry)),
                "This drops it: repos.json applies as committed."], yes="Undo it")):
            return
        code, out = await self.grove(["policy", r["repo"], "--reset"], f"grove policy {r['repo']} --reset")
        self.after(code, out, f"{r['repo']} follows repos.json again.", "grove policy failed")
        screen.reload()

    def repo_edit(self, r: dict, screen: ReposScreen) -> None:
        self.repo_edit_flow(r, screen)

    @work(exclusive=True, group="action")
    async def repo_edit_flow(self, r: dict, screen: ReposScreen) -> None:
        g = self.g
        name = r["repo"]
        local = r["from"] in (g.FROM_OWN, g.FROM_LEGACY)
        cur = {k: r[k] for k in g.POLICY_KEYS}
        scope = await self.ask(Choose(f"{name} · scope", [("work", "work", "a work repo"), ("personal", "personal", "your own")], start=cur["scope"]))
        if not scope:
            return
        tracker = await self.pick_tracker(name, cur["tracker"])
        if not tracker:
            return
        if tracker == "none":
            default = "quick"
        else:
            default = await self.ask(Choose(f"{name} · what a change is by default", [
                ("ticket", "ticket", "/start-ticket asks for a key"), ("quick", "quick", "a quick change unless you ask for a ticket")],
                start=cur["defaultChange"]))
            if not default:
                return
        direct = await self.ask(Choose(f"{name} · may a quick change skip the PR?", [
            ("false", "no", "every change through a PR"), ("true", "yes", "directPush: publish-quick pushes straight to main")],
            start=str(cur["directPush"]).lower()))
        if not direct:
            return
        auto = await self.ask(Choose(f"{name} · start a review of each PR asking yours?", [
            ("false", "no", "a toast, and R checks it out when you pick it"),
            ("true", "yes", "autoReview: grove tui (inside herdr) checks it out and its claude takes a second look")],
            start=str(cur["autoReview"]).lower()))
        if not auto:
            return
        folder = cur["ticketsFolder"]
        if tracker != "none":
            def check_folder(v: str) -> str:
                try:
                    g.parse_tickets_folder(v)
                    return ""
                except ValueError as e:
                    return str(e)
            raw = await self.ask(Ask(f"{name} · folder for no-code tickets",
                                     "ticketsFolder: where a no-code ticket keeps its notes (e.g. tickets); none: no such tickets.",
                                     default=folder or "none", check=check_folder))
            if not raw:
                return
            folder = g.parse_tickets_folder(raw)
        new = {"scope": scope, "tracker": tracker, "defaultChange": default, "directPush": direct == "true",
               "autoReview": auto == "true", "ticketsFolder": folder}
        changed = {k: v for k, v in new.items() if v != cur[k]}
        if not changed:
            self.notify(f"{name}: nothing changed.")
            return
        what = ", ".join(f"{k} {str(cur[k]).lower()} → {str(v).lower()}" for k, v in changed.items())
        sets = [x for k, v in changed.items() for x in ("--set", f"{k}={str(v).lower() if k in g.BOOL_KEYS else 'none' if v is None else v}")]
        if local:
            if not await self.ask(Confirm(f"{name}: {what}", [f"{name} is your own repo: its entry in {g.REPOS_LOCAL_PATH} changes, in place."],
                                          yes="Save it")):
                return
            args = ["policy", name, *sets]
        else:
            where = await self.ask(Choose(f"{name}: {what}", [
                ("local", "This environment only", f"repos.local.json; no PR, repos.json unchanged")]
                + ([("share", "Everyone", f"a repos.json PR from {g.repo_root(g.PACK_REPO) / ('quick-Policy-' + name)}")]
                   if g.PACK_REPO else [])))
            if not where:
                return
            args = ["policy", name, *sets] + (["--share"] if where == "share" else [])
        code, out = await self.grove(args, "grove " + " ".join(args))
        self.after(code, out, f"{name}: {what}.", "grove policy failed")
        screen.reload()

    async def pick_tracker(self, name: str, current: str) -> str | None:
        g = self.g
        options = []
        default = g.default_policy()["tracker"]
        if default:
            options.append((g.tracker_label(default), f"Jira {default['project']}", f"{default['project']}-XXXX tickets"))
        if g.GITHUB_ORG:
            options.append((f"github:{g.GITHUB_ORG}/{name}", "its GitHub Issues", f"GH-12 keys, issues of {g.GITHUB_ORG}/{name}"))
        options.append(("none", "none", "no tickets: every change is quick"))
        if current not in [o[0] for o in options]:
            options.insert(0, (current, current, "as it is"))
        options.append(("+other", "another…", "jira:<PROJECT> or github:<owner>/<name>"))
        t = await self.ask(Choose(f"{name} · tickets", options, start=current))
        if t == "+other":
            def check(v: str) -> str:
                try:
                    self.g.parse_tracker(v)
                    return ""
                except ValueError as e:
                    return str(e)
            t = await self.ask(Ask(f"{name} · tracker", "jira:<PROJECT> or github:<owner>/<name>", check=check))
        return t

    def repo_add(self, screen: ReposScreen) -> None:
        self.repo_add_flow(screen)

    @work(exclusive=True, group="action")
    async def repo_add_flow(self, screen: ReposScreen) -> None:
        await self.add_repo_flow()
        screen.reload()

    async def add_repo_flow(self) -> str | None:
        """grove add-repo, asked for: a repo repos.local.json (or repos.json) knows is
        cloned and listed here; a new one gets its policy, kept local or shared by PR."""
        g = self.g
        name = await self.ask(Ask("Add a repo · its name", "Its folder under " + str(g.DEV_ROOT) + ", the same as its GitHub name.",
                                  check=lambda v: "" if v and g.SHORT_RE.match(v) else "letters, digits, '.', '_' and '-' only",
                                  placeholder="my-repo"))
        if not name:
            return None
        known = g.find_repo(name)
        if known:
            where = (g.entry_home(known) or g.REPOS_PATH).name
            have = (g.repo_root(known["name"]) / "main" / ".git").exists()
            if not await self.ask(Confirm(f"Add {known['name']}", [
                    f"{known['name']} is in {where} already ({g.policy(known)['tracker']}, {g.policy(known)['defaultChange']} by default).",
                    ("Its base clone is there already; " if have else f"Clones {known['url']} to {g.repo_root(known['name']) / 'main'}; ")
                    + "lists it in config.json, so this environment works with it."], yes="Add it")):
                return None
            args = ["add-repo", known["name"]]
        else:
            url = await self.ask(Ask(f"{name} · clone URL", default=g.default_url(name)))
            if not url:
                return None
            tracker = await self.pick_tracker(name, g.tracker_label(g.default_policy()["tracker"]))
            if not tracker:
                return None
            default = "quick" if tracker == "none" else await self.ask(Choose(f"{name} · what a change is by default", [
                ("ticket", "ticket", ""), ("quick", "quick", "")], start=g.default_policy()["defaultChange"]))
            if not default:
                return None
            direct = await self.ask(Choose(f"{name} · may a quick change skip the PR?", [("false", "no", ""), ("true", "yes", "directPush")]))
            if not direct:
                return None
            scope = await self.ask(Choose(f"{name} · scope", [("work", "work", "a work repo"), ("personal", "personal", "your own")]))
            if not scope:
                return None
            share = await self.ask(Choose(f"{name} · who is it for", [
                ("local", "Just me", f"an entry in repos.local.json, this environment only; no PR")]
                + ([("share", "Everyone", f"a PR adding it to repos.json (from {g.PACK_REPO}'s quick-AddRepo-{name})")]
                   if g.PACK_REPO else [])))
            if not share:
                return None
            args = ["add-repo", name, url, "--scope", scope, "--tracker", tracker, "--default-change", default] + \
                   (["--direct-push"] if direct == "true" else []) + (["--share"] if share == "share" else [])
            if not await self.ask(Confirm(f"Add {name}", [
                    f"Clones {url} to {g.repo_root(name) / 'main'}, adds it to repos.local.json and lists it in config.json.",
                    f"Tracker {tracker}, {default} by default, direct push {'yes' if direct == 'true' else 'no'}, scope {scope}.",
                    "Opens the PR adding it to repos.json for everyone." if share == "share" else "Kept local: no PR, nobody else sees it."],
                    yes="Add it")):
                return None
        code, out = await self.grove(args, "grove " + " ".join(args))
        self.after(code, out, f"{args[1]} is set up.", f"grove add-repo {args[1]} failed")
        return args[1] if code == 0 else None

    def repo_clone(self, r: dict, screen: ReposScreen) -> None:
        self.repo_clone_flow(r, screen)

    @work(exclusive=True, group="action")
    async def repo_clone_flow(self, r: dict, screen: ReposScreen) -> None:
        if not await self.ask(Confirm(f"Clone {r['repo']}", [f"Clones {r['url']} to {r['base']} and lists it in config.json (grove add-repo)."],
                                      yes="Clone it")):
            return
        code, out = await self.grove(["add-repo", r["repo"]], f"grove add-repo {r['repo']}")
        self.after(code, out, f"{r['repo']} is cloned.", f"grove add-repo {r['repo']} failed")
        screen.reload()

    def repos_pull(self, rows: list[dict], screen: ReposScreen) -> None:
        self.repos_pull_flow(rows, screen)

    @work(exclusive=True, group="action")
    async def repos_pull_flow(self, rows: list[dict], screen: ReposScreen) -> None:
        behind = [r for r in rows if r.get("base_state", {}).get("pull")]
        if not behind:
            self.notify("No base clone is behind (as of the last fetch: f fetches).")
            return
        if not await self.ask(Confirm("Pull base clones", [f"git pull --ff-only in {r['base']} ({r['base_state']['behind']} behind)" for r in behind]
                                      + [f"! {r['repo']} is grove itself: restart grove tui afterwards to run the new version."
                                         for r in behind if self.g.holds_grove(r["base"])],
                                      yes="Pull")):
            return
        failed = 0
        for r in behind:
            code, _ = await self.run_cmd(["git", "-C", str(r["base"]), "pull", "--ff-only"], f"git pull  ({r['base']})")
            failed += bool(code)
        self.notify(f"Pulled {len(behind) - failed} of {len(behind)}." + (" See the log (l)." if failed else ""),
                    severity="error" if failed else "information")
        screen.reload()
        self.load_all()

    def repos_fetch(self, rows: list[dict], screen: ReposScreen) -> None:
        self.repos_fetch_flow(rows, screen)

    @work(exclusive=True, group="action")
    async def repos_fetch_flow(self, rows: list[dict], screen: ReposScreen) -> None:
        cloned = [r for r in rows if r["state"] == "cloned"]
        results = await asyncio.gather(*(self.run_cmd(["git", "-C", str(r["base"]), "fetch", "origin", "--prune", "--quiet"],
                                                      f"git fetch  ({r['repo']})") for r in cloned))
        failed = [r["repo"] for r, (code, _) in zip(cloned, results) if code]
        self.notify(f"Fetched {len(cloned) - len(failed)} base clone(s)." + (f" Failed: {', '.join(failed)}." if failed else ""),
                    severity="warning" if failed else "information")
        screen.reload()

    def setup_install(self, screen: ReposScreen) -> None:
        self.setup_install_flow(screen)

    @work(exclusive=True, group="action")
    async def setup_install_flow(self, screen: ReposScreen) -> None:
        g = self.g
        if not await self.ask(Confirm("grove setup install", [
                f"Copies CLAUDE.md, the skills and .gitignore_global ({g.managed_where()}) into place and sets the global git config.",
                f"A live file with edits that are in no committed version is backed up to {g.BACKUP_ROOT} first.",
                "Clones any base clone this environment works with that is missing."], yes="Install")):
            return
        code, out = await self.grove(["setup", "install"], "grove setup install")
        self.after(code, out, "Installed.", "grove setup install failed")
        screen.reload()


def run(g, only: str | None = None, start: str = "board", classic: bool = False) -> None:
    GroveTui(g, only, start, classic).run()


# --- grove flags (GH-39): opt-in changes on one screen ---------------------------------

class FlagsScreen(Screen):
    """Opt in to new changes automatically (top), the flags that are off (New, newest first) and the flags
    that are on (Recently opted in, newest first by when they were turned on). space toggles, Enter describes."""
    BINDINGS = [
        Binding("space", "toggle", "toggle"),
        Binding("enter", "describe", "details"),
        Binding("q", "app.quit", "quit"),
        Binding("escape", "app.quit", "quit", show=False),
        Binding("j", "down", "down", show=False),
        Binding("k", "up", "up", show=False),
    ]

    def compose(self) -> ComposeResult:
        yield Static("grove flags: new changes are off until you opt in", id="flags-head")
        yield OptionList(id="flags-list")
        yield Static("", id="flags-detail")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#flags-list", OptionList).focus()
        self.refresh_list()

    def refresh_list(self, keep: str | None = None) -> None:
        g = self.app.g
        ol = self.query_one("#flags-list", OptionList)
        rows = g.flags_list()
        ol.clear_options()
        auto = g.flags_auto_on()
        ol.add_option(Option(f"[{'x' if auto else ' '}] Opt in to new changes automatically", id="auto"))
        ol.add_option(Option("New", id="h-new", disabled=True))
        off = [r for r in rows if not r["on"]][::-1]
        for r in off:
            ol.add_option(Option(f"  [ ] {r['title']}  ({r['release']}; {r['where']})  {r['what']}", id=f"flag:{r['key']}"))
        if not off:
            ol.add_option(Option("  nothing new", id="n-new", disabled=True))
        ol.add_option(Option("Recently opted in", id="h-on", disabled=True))
        on = sorted((r for r in rows if r["on"]), key=lambda r: r["at"] or "", reverse=True)
        for r in on:
            ol.add_option(Option(f"  [x] {r['title']}  {r['at'] or ''}  ({'auto' if r['by'] == 'auto' else 'you'})", id=f"flag:{r['key']}"))
        if not on:
            ol.add_option(Option("  nothing yet", id="n-on", disabled=True))
        if keep:
            try:
                ol.highlighted = ol.get_option_index(keep)
            except Exception:  # noqa: BLE001 - it moved to another list; stay where we are
                ol.highlighted = 0
        elif ol.highlighted is None:
            ol.highlighted = 0

    def current(self) -> str | None:
        ol = self.query_one("#flags-list", OptionList)
        if ol.highlighted is None:
            return None
        return ol.get_option_at_index(ol.highlighted).id

    def action_down(self) -> None:
        self.query_one("#flags-list", OptionList).action_cursor_down()

    def action_up(self) -> None:
        self.query_one("#flags-list", OptionList).action_cursor_up()

    def action_describe(self) -> None:
        cur = self.current()
        g = self.app.g
        if cur == "auto":
            text = g.FLAGS_AUTO_WARNING
        elif cur and cur.startswith("flag:"):
            f = g.FLAGS[cur[5:]]
            text = f"{f['title']} (added in {f['release']}; shows in {f['where']}): {f['what']}"
        else:
            return
        self.query_one("#flags-detail", Static).update(text)

    def action_toggle(self) -> None:
        cur = self.current()
        g = self.app.g
        if cur == "auto":
            if g.flags_auto_on():
                g.flags_auto_set(False)
                self.refresh_list(cur)
                return

            def done(yes: bool | None) -> None:
                if yes:
                    g.flags_auto_set(True)
                    g.flags_apply_auto()
                self.refresh_list(cur)

            self.app.push_screen(Confirm("Opt in to new changes automatically", [g.FLAGS_AUTO_WARNING], yes="Turn on"), done)
        elif cur and cur.startswith("flag:"):
            key = cur[5:]
            g.flag_set(key, not g.flag_on(key))
            self.refresh_list(cur)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.action_describe()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.action_describe()


class FlagsApp(App, inherit_bindings=False):
    TITLE = "grove flags"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: ansi_default; }
    #flags-head { height: 1; margin: 1 2 0 2; text-style: bold; }
    #flags-list { height: 1fr; margin: 1 1 0 1; background: ansi_default; border: none; }
    #flags-detail { height: auto; max-height: 6; margin: 0 2; border-top: solid #3468b2; }
    Footer { background: ansi_default; }
    ModalScreen { align: center middle; background: rgba(0, 0, 0, 0.6); }
    .dialog { width: 88; max-width: 95%; height: auto; padding: 1 2; border: round #3468b2; background: #0d1420; }
    .dialog .title { margin-bottom: 1; }
    .dialog .note { margin-bottom: 1; }
    .dialog .buttons { height: auto; margin-top: 1; }
    .dialog Button { margin-right: 2; }
    """

    def __init__(self, g):
        super().__init__(ansi_color=True)
        self.g = g

    def on_mount(self) -> None:
        self.push_screen(FlagsScreen())


def run_flags(g) -> None:
    FlagsApp(g).run()
