"""The board's data layer, which grove board and grove tui share: worktrees,
herdr agent state, ticket status (Jira, GitHub issues), PR state and checks,
and each worktree's local git state.

These run grove in-process (grove_mod: the sandbox's copy of grove.py, imported
with the sandbox's environment), git for real against the sandbox's repos, and
herdr, gh and Jira faked at the functions that reach them (herdr, gh_json,
jira_status), so nothing leaves the sandbox. grove board's output is pinned
exactly (BOARD): the TUI's refactor must not change it. board_world, built
here with grove's own commands, is what fake_board's World describes as data
for grove tui's tests: these tests are the proof the real readers feed that
shape.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest


@pytest.fixture
def grove_mod(sb, monkeypatch):
    """The sandbox's grove.py as a module, with the sandbox's environment."""
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_sb_{id(sb)}", sb.tool / "grove.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Fakes:
    """What herdr, gh and Jira answer, and the calls they got."""

    def __init__(self, g, dev: Path):
        self.g, self.dev = g, dev
        self.calls: list[tuple] = []
        self.herdr_up = True
        self.workspaces: list[dict] = []
        self.panes: list[dict] = []
        self.prs: dict[str, dict] = {}          # gh pr view <n>
        self.pr_lists: dict[str, list] = {}     # gh pr list, by the base clone's repo name
        self.asked: list[dict] = []             # gh search prs --review-requested=@me, in gh's shape
        self.mine: list[dict] = []              # my open PRs (my_prs), in GraphQL's shape (mine_pr)
        self.gone: dict[str, dict] = {}         # my_prs' nodes(ids:): a PR no longer open, by id, in GraphQL's shape
        self.naming: list[dict] = []            # anyone's open PRs, in GitHub's search (open_ticket_prs): {repo, number, title, isDraft}
        self.naming_why = ""                    # why gh cannot search, when it cannot
        self.me = "me"
        self.issues: dict[str, dict] = {}
        self.jira: dict[str, tuple[str, str]] = {}
        self.server_env: dict[str, str] | None = None   # the herdr server's environment; None: the test's own
        self.pane_env: dict[str, dict] = {}             # what a pane was opened with, and exported since

    def _opened(self, pane_id: str, args: tuple) -> None:
        self.pane_env[pane_id] = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--env")

    def _type(self, pane_id: str, text: str) -> None:
        """What grove types into a pane's shell that matters here: an export, and the question which agent it
        would run (the file it sources), answered by a real interactive shell with the pane's environment."""
        env = self.pane_env.setdefault(pane_id, {})
        if text.startswith("export "):
            k, _, v = text[len("export "):].partition("=")
            env[k] = "".join(shlex.split(v))
        elif "GROVE-ASK-" in text:
            base = dict(os.environ) if self.server_env is None else dict(self.server_env)
            subprocess.run([os.environ.get("SHELL") or "/bin/sh", "-i", "-c", text], env={**base, **env},
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=20)

    def herdr(self, *args, timeout=15):
        self.calls.append(("herdr", *args))
        if not self.herdr_up:
            raise self.g.HerdrError("server_not_running", "no server")
        if args[:2] == ("workspace", "list"):
            return {"workspaces": self.workspaces}
        if args[:2] == ("api", "snapshot"):
            return {"snapshot": {"workspaces": self.workspaces, "tabs": [{"tab_id": p["tab_id"], "label": p.get("tab", "1")} for p in self.panes],
                                 "agents": [], "panes": self.panes}}
        # The writes grove open and grove tui make: a workspace, claude in it, switching to it, typing into it.
        if args[:2] in (("pane", "send-text"), ("pane", "run")):
            self._type(args[2], args[3])
        if args[:2] in (("pane", "send-text"), ("pane", "send-keys"), ("pane", "run"), ("workspace", "focus")):
            return {}
        if args[:2] == ("workspace", "create"):
            wid = f"w{len(self.workspaces) + 10}"
            self.workspaces.append({"workspace_id": wid, "label": args[args.index("--label") + 1]})
            pane = {"pane_id": f"{wid}:p1", "workspace_id": wid, "tab_id": f"{wid}:t1", "agent": None, "agent_status": "unknown",
                    "cwd": args[args.index("--cwd") + 1]}
            self.panes.append(pane)
            self._opened(pane["pane_id"], args)
            return {"workspace": {"workspace_id": wid}, "root_pane": {"pane_id": pane["pane_id"]}}
        if args[:2] == ("workspace", "close"):  # grove close / remove: the workspace and its panes go
            self.workspaces = [w for w in self.workspaces if w["workspace_id"] != args[2]]
            self.panes = [p for p in self.panes if p["workspace_id"] != args[2]]
            return {}
        if args[:2] == ("pane", "split"):  # grove switch-agent: a pane beside the old agent's, in its workspace
            near = next(p for p in self.panes if p["pane_id"] == args[2])
            n = sum(p["workspace_id"] == near["workspace_id"] for p in self.panes) + 1
            pane = {"pane_id": f"{near['workspace_id']}:p{n}", "workspace_id": near["workspace_id"], "tab_id": near["tab_id"],
                    "agent": None, "agent_status": "unknown", "cwd": args[args.index("--cwd") + 1]}
            self.panes.append(pane)
            self._opened(pane["pane_id"], args)
            return {"pane": {"pane_id": pane["pane_id"]}}
        if args[:2] == ("pane", "close"):
            self.panes = [p for p in self.panes if p["pane_id"] != args[2]]
            return {"type": "ok"}
        if args[:2] == ("agent", "list"):
            return {"agents": [{"name": p["agent"]} for p in self.panes if p.get("agent")]}
        if args[:2] == ("agent", "start"):
            pane = next(p for p in self.panes if p["pane_id"] == args[args.index("--pane") + 1])
            pane.update(agent=args[args.index("--kind") + 1], agent_status="idle")
            return {}
        raise self.g.HerdrError("not_found", "no process info")

    def gh_json(self, args, cwd=None):
        self.calls.append(("gh", *args))
        if args[:2] == ["pr", "view"]:
            pr = self.prs.get(args[2])
            return (pr, "") if pr else (None, "not found")
        if args[:2] == ["pr", "list"]:
            return self.pr_lists.get(Path(cwd).parent.name, []), ""
        if args[:2] == ["search", "prs"]:
            return self.asked, ""
        if args[:2] == ["api", "graphql"] and "viewer {" in args[3]:  # my_prs
            import re as _re
            data = {"viewer": {"login": self.me, "pullRequests": {"nodes": list(self.mine)}}}
            if m := _re.search(r"gone: nodes\(ids: (\[[^\]]*\])\)", args[3]):
                import json as _json
                ids = _json.loads(m.group(1))
                if any(i not in self.gone and i not in {n["id"] for n in self.mine} for i in ids):
                    return None, "Could not resolve to a node with the global id"
                data["gone"] = [self.gone.get(i) or next(n for n in self.mine if n["id"] == i) for i in ids]
            return {"data": data}, ""
        if args[:2] == ["api", "graphql"] and "search(" in args[3]:  # open_ticket_prs, matched as loosely as GitHub does
            import re as _re
            if self.naming_why:
                return None, self.naming_why
            return {"data": {alias: {"nodes": [
                {"number": p["number"], "title": p["title"], "isDraft": p.get("isDraft", False), "repository": {"nameWithOwner": p["repo"]}}
                for p in self.naming if key.split("-")[0] in p["title"]]}
                for alias, key in _re.findall(r'(t\d+): search\(.*?in:title \\"([^"\\]+)\\"', args[3])}}, ""
        if args[:2] == ["api", "graphql"]:  # branch_prs: the PRs of just these branches, in GraphQL's shape
            import re as _re
            query = args[3]
            repo = _re.search(r'name: "([^"]+)"', query).group(1)
            data = {}
            for alias, branch in _re.findall(r'(b\d+): pullRequests\(headRefName: "([^"]+)"', query):
                nodes = []
                for pr in self.pr_lists.get(repo, []):
                    if pr["headRefName"] == branch:
                        node = {k: v for k, v in pr.items() if k != "statusCheckRollup"}
                        node["commits"] = {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": pr.get("statusCheckRollup") or []}}}}]}
                        nodes.append(node)
                data[alias] = {"nodes": nodes}
            return {"data": {"repository": data}}, ""
        if args[:2] == ["issue", "view"]:
            issue = self.issues.get(args[2])
            return (issue, "") if issue else (None, "not found")
        return None, "gh fake: unexpected call"

    def jira_status(self, key, hdr):
        self.calls.append(("jira", key))
        return self.jira.get(key, ("not found", ""))


@pytest.fixture
def fakes(grove_mod, sb, monkeypatch):
    f = Fakes(grove_mod, sb.dev)
    monkeypatch.setattr(grove_mod, "herdr_cli", lambda: "herdr")
    monkeypatch.setattr(grove_mod, "herdr", f.herdr)
    monkeypatch.setattr(grove_mod, "gh_json", f.gh_json)
    monkeypatch.setattr(grove_mod, "jira_status", f.jira_status)
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: {"Authorization": "Basic fake"})
    return f


def board_world(sb, repo, fakes):
    """demo (Jira) with a ticket on an integration branch, a quick change and a
    review checkout; gh-tracked "tool" with an issue's worktree; herdr with the
    ticket's own workspace and a pane of another workspace inside the quick change.
    The repos and worktrees are built once per test process and copied after
    (Sandbox.world); the fakes are set up every time."""
    sb.world("board", lambda: build_board_world(sb, repo))

    fakes.workspaces = [{"workspace_id": "w1", "label": "PROJ-9-Feature (demo)"}, {"workspace_id": "w2", "label": "scratch"}]
    fakes.panes = [
        {"pane_id": "p1", "workspace_id": "w1", "tab_id": "t1", "agent": "claude", "agent_status": "working",
         "cwd": str(sb.dev / "demo" / "PROJ-9-Feature")},
        {"pane_id": "p2", "workspace_id": "w2", "tab_id": "t2", "tab": "2", "agent": "claude", "agent_status": "blocked",
         "cwd": str(sb.dev / "demo" / "quick-Plain")},
    ]
    fakes.prs["7"] = {"number": 7, "title": "Someone's change", "state": "OPEN", "isDraft": False, "reviewDecision": "APPROVED",
                      "headRefOid": sb.git("rev-parse", "HEAD", cwd=sb.dev / "demo" / "review-PR7"),
                      "headRefName": "feature-7", "url": "https://example.invalid/pull/7"}
    fakes.jira["PROJ-9"] = ("In Progress", "A feature whose summary is long enough to be cut at fifty")
    fakes.issues["3"] = {"number": 3, "title": "The thing", "state": "OPEN", "url": "https://example.invalid/issues/3"}


def build_board_world(sb, repo) -> None:
    """What board_world is on disk: grove's own commands, as a person would run them."""
    sb.grove("new-quick", "demo", "Integration")
    sb.git("push", "-q", "-u", "origin", "quick-Integration", cwd=sb.dev / "demo" / "quick-Integration")
    sb.grove("new-ticket", "demo", "PROJ-9", "Feature", "--base", "quick-Integration", "--no-jira")
    sb.grove("new-quick", "demo", "Plain")
    sb.git("push", "-q", "origin", "HEAD:refs/pull/7/head", cwd=repo)
    sb.set_pr(7, title="Someone's change", headRefOid=sb.git("rev-parse", "HEAD", cwd=repo))
    sb.grove("new-review", "demo", "7")
    sb.add_repo("tool", tracker={"type": "github", "repo": "me/tool"})
    (sb.dev / "tool" / "GH-3-Thing").parent.mkdir(exist_ok=True)
    sb.git("worktree", "add", "-q", "-b", "GH-3-Thing", str(sb.dev / "tool" / "GH-3-Thing"), cwd=sb.dev / "tool" / "main")


# grove board's output for board_world, as it printed before the TUI's refactor.
BOARD = """\
REPO  WORKTREE                                  HERDR      AGENT    TICKET / PR        SUMMARY
demo  PROJ-9-Feature  (base quick-Integration)  w1         working  In Progress        A feature whose summary is long enough to be cu...
demo  quick-Integration                         -          -        -
demo  quick-Plain                               scratch/2  blocked  -
demo  review-PR7                                -          -        PR open, approved  Someone's change
tool  GH-3-Thing                                -          -        open               The thing
"""

BOARD_BARE = """REPO  WORKTREE                                  HERDR  AGENT  TICKET / PR        SUMMARY
demo  PROJ-9-Feature  (base quick-Integration)  -      -      ?
demo  quick-Integration                         -      -      -
demo  quick-Plain                               -      -      -
demo  review-PR7                                -      -      PR open, approved  Someone's change
No workspace or agent state (no herdr server running).
Jira status needs JIRA_EMAIL and JIRA_API_TOKEN: set them as user environment variables (Windows: set once, no restart needed).
"""


def board_out(g, capsys, repo=None):
    import argparse
    capsys.readouterr()
    g.cmd_board(argparse.Namespace(repo=repo))
    return capsys.readouterr().out


def test_board_output_is_unchanged(sb, repo, grove_mod, fakes, capsys):
    board_world(sb, repo, fakes)
    assert board_out(grove_mod, capsys) == BOARD


def test_board_without_herdr_or_jira_is_unchanged(sb, repo, grove_mod, fakes, capsys, monkeypatch):
    board_world(sb, repo, fakes)
    fakes.herdr_up = False
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    assert board_out(grove_mod, capsys, "demo") == BOARD_BARE
    assert not any(c[0] == "jira" for c in fakes.calls)


# The board's rows (grove_tui.Board.rows) for board_world, in what does not
# depend on the clock or the commit: the real readers and fake_board's World
# must agree on it, so a TUI test on the fake world shows what the real one would.
ROWS = [
    ("demo", "PROJ-9-Feature", "PROJ-9-Feature", "ticket", "w1", "working", "PROJ-9", "jira", "In Progress", "quick-Integration", None, "active"),
    ("demo", "quick-Integration", "quick-Integration", "quick", "-", "-", "", "", "", "main", None, "active"),
    ("demo", "quick-Plain", "quick-Plain", "quick", "scratch/2", "blocked", "", "", "", "main", None, "active"),
    ("demo", "review-PR7", "(detached)", "review", "-", "-", "", "pr", "PR open, approved", "main", 7, "in review"),
    ("tool", "GH-3-Thing", "GH-3-Thing", "ticket", "-", "-", "GH-3", "github", "open", "main", None, "active"),
]
GIT_KEYS = {"base", "ahead", "behind", "dirty", "sha", "age", "subject", "committed", "fetched", "unpushed", "touched"}


def board_rows(g) -> list[tuple]:
    """Board.rows after every read, pinned to ROWS' fields; the git state's keys checked."""
    sys.path.insert(0, str(Path(g.__file__).resolve().parents[0]))
    import grove_tui
    b = grove_tui.Board(g, None)
    b.read_trees()
    b.read_herdr()
    b.read_git()
    b.read_remote()
    rows = b.rows()
    assert all(set(r["git"]) == GIT_KEYS for r in rows)
    return [(r["repo"], r["folder"], r["branch"], r["kind"], r["where"], r["agent"], r["ticket"], r["tracker"], r["status"],
             r["base"], r["pr"]["number"] if r["pr"] else None, r["state"]) for r in rows]


def test_board_rows_from_the_real_readers(sb, repo, grove_mod, fakes):
    board_world(sb, repo, fakes)
    assert board_rows(grove_mod) == ROWS


def test_board_rows_from_the_fake_world_are_the_same(sb, grove_mod, fakes, monkeypatch):
    from fake_board import fake_board_world
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    assert board_rows(grove_mod) == ROWS


def test_repo_prs_keys_by_branch_and_prefers_the_open_one(sb, repo, grove_mod, fakes):
    fakes.pr_lists["demo"] = [  # newest first, as gh lists them
        {"number": 5, "headRefName": "quick-A", "state": "CLOSED"},
        {"number": 4, "headRefName": "quick-A", "state": "OPEN"},
        {"number": 3, "headRefName": "quick-A", "state": "MERGED"},
        {"number": 2, "headRefName": "PROJ-9-Feature", "state": "MERGED"},
        {"number": 1, "headRefName": "PROJ-9-Feature", "state": "CLOSED"},
    ]
    prs, why = grove_mod.repo_prs("demo")
    assert why == "" and {b: pr["number"] for b, pr in prs.items()} == {"quick-A": 4, "PROJ-9-Feature": 2}
    assert ("gh", "pr", "list", "--state", "all", "--limit", "200", "--json", grove_mod.PR_LIST_FIELDS) in fakes.calls
    assert grove_mod.repo_prs("nope") == ({}, "")
    grove_mod.gh_json = lambda args, cwd=None: (None, "gh not on PATH")
    assert grove_mod.repo_prs("demo") == ({}, "gh not on PATH")


def test_pr_checks_counts_runs_and_statuses(grove_mod):
    pr = {"statusCheckRollup": [
        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"},
        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""},
        {"__typename": "StatusContext", "state": "SUCCESS"},
        {"__typename": "StatusContext", "state": "PENDING"},
        {"__typename": "StatusContext", "state": "ERROR"},
    ]}
    assert grove_mod.pr_checks(pr) == (3, 2, 2)
    assert grove_mod.pr_checks({"statusCheckRollup": None}) == (0, 0, 0)


def test_tree_git_reads_without_writing(sb, repo, grove_mod):
    sb.grove("new-quick", "demo", "Integration")
    sb.git("push", "-q", "-u", "origin", "quick-Integration", cwd=sb.dev / "demo" / "quick-Integration")
    sb.grove("new-ticket", "demo", "PROJ-9", "Feature", "--base", "quick-Integration", "--no-jira")
    wt = sb.dev / "demo" / "PROJ-9-Feature"
    sb.commit(wt, {"a.txt": "a\n"}, "First")
    sb.commit(wt, {"b.txt": "b\n"}, "Second change")
    (wt / "c.txt").write_text("c\n", encoding="utf-8")
    (wt / "a.txt").write_text("changed\n", encoding="utf-8")
    index = (Path(sb.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=wt)) / "index").stat().st_mtime_ns

    st = grove_mod.tree_git("demo", wt, "PROJ-9-Feature")
    assert st["base"] == "quick-Integration" and (st["ahead"], st["behind"]) == (2, 0)
    assert st["dirty"] == 2 and st["subject"] == "Second change" and st["sha"]
    assert st["fetched"] is not None  # new-quick pulled main: FETCH_HEAD is there
    assert (Path(sb.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=wt)) / "index").stat().st_mtime_ns == index

    # A base only local (an integration branch not pushed yet) still counts; main moving on shows as behind.
    sb.grove("new-quick", "demo", "Local")
    sb.git("branch", "quick-Unpushed", "main", cwd=repo)
    sb.git("config", "branch.quick-Local.grove-base", "quick-Unpushed", cwd=repo)
    assert grove_mod.tree_git("demo", sb.dev / "demo" / "quick-Local", "quick-Local")["ahead"] == 0
    st = grove_mod.tree_git("demo", sb.dev / "demo" / "PROJ-9-Feature", "(detached)")
    assert st["base"] == "main" and st["ahead"] == 2


def test_tree_herdr_names_own_workspace_then_others(sb, repo, grove_mod, fakes):
    board_world(sb, repo, fakes)
    spaces, panes, why = grove_mod.herdr_state()
    assert why == ""
    assert grove_mod.tree_herdr("demo", sb.dev / "demo" / "PROJ-9-Feature", spaces, panes) == ("w1", "working")
    assert grove_mod.tree_herdr("demo", sb.dev / "demo" / "quick-Plain", spaces, panes) == ("scratch/2", "blocked")
    assert grove_mod.tree_herdr("demo", sb.dev / "demo" / "review-PR7", spaces, panes) == ("-", "-")
    fakes.herdr_up = False
    assert grove_mod.herdr_state() == (None, None, "no herdr server running")
    assert grove_mod.tree_herdr("demo", sb.dev / "demo" / "PROJ-9-Feature", None, None) == ("-", "-")


def test_repo_prs_asks_github_for_just_the_open_branches(sb, repo, grove_mod, fakes, monkeypatch):
    """With the branches, one GraphQL request for those alone (not gh pr list's
    newest 200), back in gh pr list's shape: checks, and no review decision as ""."""
    monkeypatch.setattr(grove_mod, "repo_slug", lambda r: f"me/{r}")
    fakes.pr_lists["demo"] = [
        {"number": 9, "headRefName": "quick-A", "state": "OPEN", "reviewDecision": None,
         "statusCheckRollup": [{"__typename": "CheckRun", "conclusion": "FAILURE"}, {"__typename": "StatusContext", "state": "SUCCESS"}]},
        {"number": 8, "headRefName": "quick-A", "state": "CLOSED", "reviewDecision": "APPROVED"},
        {"number": 7, "headRefName": "quick-B", "state": "MERGED", "reviewDecision": "APPROVED"},
        {"number": 6, "headRefName": "not-open-here", "state": "OPEN", "reviewDecision": ""},
    ]
    prs, why = grove_mod.repo_prs("demo", ["quick-A", "quick-B", "quick-C"])
    assert why == "" and {b: pr["number"] for b, pr in prs.items()} == {"quick-A": 9, "quick-B": 7}
    assert prs["quick-A"]["reviewDecision"] == "" and grove_mod.pr_checks(prs["quick-A"]) == (1, 1, 0)
    assert [c[1:3] for c in fakes.calls if c[0] == "gh"] == [("api", "graphql")]
    monkeypatch.setattr(grove_mod, "repo_slug", lambda r: "")  # not on GitHub: gh pr list, as before
    grove_mod.repo_prs("demo", ["quick-A"])
    assert fakes.calls[-1][1:3] == ("pr", "list")


def asked_pr(repo: str, n: int, title: str, updated: str, author: str = "sam", draft: bool = False) -> dict:
    """A PR as gh search prs --json lists it."""
    return {"repository": {"name": repo.rsplit("/", 1)[-1], "nameWithOwner": repo}, "number": n, "title": title,
            "url": f"https://github.com/{repo}/pull/{n}", "updatedAt": updated, "author": {"login": author}, "isDraft": draft}


def test_review_requests_is_one_search_newest_first(grove_mod, fakes):
    fakes.asked = [asked_pr("acme/demo", 7, "Older", "2026-11-01T10:00:00Z"),
                   asked_pr("acme/tool", 12, "Newer", "2026-11-04T09:00:00Z", author="kim", draft=True)]
    prs, why = grove_mod.review_requests()
    assert why == "" and [p["number"] for p in prs] == [12, 7]
    assert prs[0] == {"number": 12, "title": "Newer", "url": "https://github.com/acme/tool/pull/12", "repo": "acme/tool",
                      "author": "kim", "isDraft": True, "updatedAt": "2026-11-04T09:00:00Z"}
    search = [c for c in fakes.calls if c[:3] == ("gh", "search", "prs")]
    assert len(search) == 1 and "--review-requested=@me" in search[0] and "--state=open" in search[0]
    grove_mod.gh_json = lambda args, cwd=None: (None, "gh not on PATH")
    assert grove_mod.review_requests() == ([], "gh not on PATH")


def test_auto_review_due_starts_what_arrived_since_the_last_read_in_auto_review_repos(sb, repo, grove_mod, fakes, monkeypatch):
    """A request is due when its repo is cloned here with autoReview, it is not a
    draft, and it was not asking at the last read, which is kept on disk. The
    first read ever only records; answered and asked again, it is due again."""
    sb.add_repo("other")
    sb.grove("policy", "demo", "--set", "autoReview=true")
    monkeypatch.setattr(grove_mod, "repo_slug", lambda r: f"acme/{r}")

    def due(*prs):
        fakes.asked = list(prs)
        found, why = grove_mod.review_requests()
        assert why == ""
        return [(r, p["number"]) for r, p in grove_mod.auto_review_due(found)]

    waiting = asked_pr("acme/demo", 70, "Already waiting", "2026-11-04T08:00:00Z")
    assert due(waiting) == []  # no record yet: recorded, nothing started
    assert json.loads(grove_mod.REVIEW_SEEN_PATH.read_text(encoding="utf-8")) == {"format": 1, "asking": [waiting["url"]]}
    new = asked_pr("acme/demo", 71, "New one", "2026-11-04T09:00:00Z")
    draft = asked_pr("acme/demo", 72, "Draft", "2026-11-04T09:00:00Z", draft=True)
    plain = asked_pr("acme/other", 5, "Not auto", "2026-11-04T09:00:00Z")
    away = asked_pr("acme/elsewhere", 6, "Not cloned", "2026-11-04T09:00:00Z")
    assert due(waiting, new, draft, plain, away) == [("demo", 71)]
    assert due(waiting, new, draft, plain, away) == []  # the same again: nothing new
    ready = {**draft, "isDraft": False}
    assert due(waiting, new, ready, plain, away) == [("demo", 72)]  # a draft counts once it is ready
    assert due(waiting, ready, plain, away) == []  # #71 answered: no longer asking
    assert due(waiting, new, ready, plain, away) == [("demo", 71)]  # asked again
    grove_mod.REVIEW_SEEN_PATH.write_text("not json", encoding="utf-8")
    assert due(waiting, new) == []  # unreadable: starts over, as the first read


# --- each worktree's git, read in a few calls -------------------------------------------------

def test_trees_git_reads_every_worktree_in_a_few_git_calls(sb, repo, grove_mod, fakes, monkeypatch):
    """One for-each-ref pair per repo and one status per worktree, not four or
    five git calls each, with the same answer as reading each worktree on its own."""
    board_world(sb, repo, fakes)
    g = grove_mod
    trees = g.board_trees(g.board_repos(None))
    assert len(trees) == 5  # demo: three branches and the detached review-PR7; tool: one branch
    real, launches = g.subprocess.run, []

    def counted(cmd, *args, **kw):
        if cmd[0] == "git":
            launches.append(cmd)
        return real(cmd, *args, **kw)
    monkeypatch.setattr(g.subprocess, "run", counted)
    g.forget_bases()
    alone = [g.tree_git_alone(*t) for t in trees]
    n_alone, launches[:] = len(launches), []
    g.forget_bases()
    batched = g.trees_git(trees)
    n_batched = len(launches)
    for a, b in zip(batched, alone):  # age ("38 seconds ago") and fetched (seconds since) move between the two reads
        assert {k: v for k, v in a.items() if k not in ("age", "fetched")} == {k: v for k, v in b.items() if k not in ("age", "fetched")}
        assert a["age"].endswith(" ago") and (a["fetched"] is None) == (b["fetched"] is None)  # tool was never pulled: None
    # demo: its bases (1), for-each-ref (2), a status for each of 3 branches, the detached one alone (3); tool: 1 + 2 + 1.
    assert n_batched == 13 and n_alone >= 4 * 4 + 3


# --- grove board --json: the board for another program (grove-mobile's bridge) --------------------

def board_json(g, capsys, local: bool, repo=None) -> dict:
    import argparse
    capsys.readouterr()
    g.cmd_board(argparse.Namespace(repo=repo, json=True, local=local))
    return json.loads(capsys.readouterr().out)  # stdout is the document alone


def test_board_json_local_reads_nothing_over_the_network(sb, repo, grove_mod, fakes, capsys):
    board_world(sb, repo, fakes)
    doc = board_json(grove_mod, capsys, local=True)
    assert doc["version"] == 1 and doc["remote_read"] is False and abs(doc["at"] - time.time()) < 60
    assert doc["herdr"] == {"read": True, "why": ""} and doc["jira"] == {"read": False, "why": ""}
    assert doc["review_requests"] == [] and doc["my_prs"] == [] and doc["pr_errors"] == {}
    assert doc["review_requests_why"] == "" and doc["my_prs_why"] == ""
    assert not any(c[0] in ("gh", "jira") for c in fakes.calls)  # nothing left the machine
    rows = {r["folder"]: r for r in doc["rows"]}
    assert list(rows) == ["PROJ-9-Feature", "quick-Integration", "quick-Plain", "review-PR7", "GH-3-Thing"]
    feature = rows["PROJ-9-Feature"]
    assert feature["id"] == f"demo\0{sb.dev / 'demo' / 'PROJ-9-Feature'}" and feature["path"] == str(sb.dev / "demo" / "PROJ-9-Feature")
    assert (feature["kind"], feature["ticket"], feature["status"], feature["base"]) == ("ticket", "PROJ-9", "", "quick-Integration")
    assert (feature["workspace"], feature["agent"], feature["agent_top"], feature["state"]) == ("w1", "working", "working", "active")
    assert feature["pr"] is None and set(feature["git"]) == GIT_KEYS and feature["needs_you"] is False and feature["pending"] is False
    plain = rows["quick-Plain"]
    assert (plain["kind"], plain["workspace"], plain["agent"], plain["needs_you"]) == ("quick", None, "blocked", True)
    assert rows["review-PR7"]["pr"] == {"number": 7, "review": ""} and rows["review-PR7"]["branch"] == "(detached)"


def test_board_json_is_the_tuis_board_and_records_nothing(sb, repo, grove_mod, fakes, capsys):
    from test_my_prs import mine_pr
    board_world(sb, repo, fakes)
    fakes.pr_lists["demo"] = [{"number": 9, "headRefName": "PROJ-9-Feature", "baseRefName": "quick-Integration", "state": "OPEN",
                              "isDraft": False, "reviewDecision": "CHANGES_REQUESTED", "title": "Feature",
                              "url": "https://example.invalid/pull/9",
                              "statusCheckRollup": [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}]}]
    fakes.asked = [asked_pr("acme/other", 41, "Look at this", "2026-11-20T10:00:00Z")]
    fakes.mine = [mine_pr("acme/demo", 9, "Feature", "PROJ-9-Feature", checks=("FAILURE",))]
    doc = board_json(grove_mod, capsys, local=False)
    assert doc["remote_read"] is True and doc["jira"] == {"read": True, "why": ""}
    rows = {r["folder"]: r for r in doc["rows"]}
    feature = rows["PROJ-9-Feature"]
    assert feature["status"] == "In Progress" and feature["summary"].startswith("A feature whose summary")
    assert feature["pr"]["number"] == 9 and feature["pr"]["reviewDecision"] == "CHANGES_REQUESTED" and "_checks" not in feature["pr"]
    assert feature["needs_you"] is True and feature["state"] == "active"
    assert rows["review-PR7"]["pr"] == {"number": 7, "review": "PR open, approved"} and rows["review-PR7"]["state"] == "in review"
    assert rows["GH-3-Thing"]["status"] == "open" and rows["GH-3-Thing"]["summary"] == "The thing"
    assert [(p["repo"], p["number"], p["author"], p["isDraft"]) for p in doc["review_requests"]] == [("acme/other", 41, "sam", False)]
    assert [(p["repo"], p["number"], p["review"], p["failing"]) for p in doc["my_prs"]] == [("acme/demo", 9, "none yet", True)]
    assert doc["pr_errors"] == {} and doc["review_requests_why"] == "" and doc["my_prs_why"] == ""
    # It only reads: grove tui's records of what it last saw are not written, so its next read still announces.
    assert not grove_mod.MY_PRS_PATH.exists() and not grove_mod.REVIEW_SEEN_PATH.exists()


def test_board_json_is_whole_when_herdr_and_github_are_unreachable(sb, repo, grove_mod, fakes, capsys, monkeypatch):
    board_world(sb, repo, fakes)
    fakes.herdr_up = False
    monkeypatch.setattr(grove_mod, "gh_json", lambda args, cwd=None: (None, "gh not on PATH"))
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    doc = board_json(grove_mod, capsys, local=False)
    assert doc["remote_read"] is True
    assert doc["herdr"] == {"read": False, "why": "no herdr server running"}
    assert doc["jira"] == {"read": False, "why": "no JIRA_EMAIL / JIRA_API_TOKEN"}
    assert doc["review_requests_why"] == "gh not on PATH" and doc["my_prs_why"] == "gh not on PATH"
    assert doc["pr_errors"] == {"demo": "gh not on PATH", "tool": "gh not on PATH"}
    rows = {r["folder"]: r for r in doc["rows"]}
    assert (rows["PROJ-9-Feature"]["agent"], rows["PROJ-9-Feature"]["workspace"], rows["PROJ-9-Feature"]["status"]) == ("-", None, "")
    assert rows["review-PR7"]["pr"] == {"number": 7, "review": "PR: gh not on PATH"}
    assert rows["GH-3-Thing"]["status"] == "gh not on PATH"


HERDR_DOWN = r'''
import json, sys
print(json.dumps({"error": {"code": "server_not_running", "message": "no server"}}), file=sys.stderr)
sys.exit(1)
'''


def test_board_json_stdout_is_the_document_alone(sb, repo):
    """Run as the bridge runs it, grove board --json as a process: the document
    alone on stdout, exit 0 with no herdr server and gh refusing (the sandbox's stubs)."""
    from conftest import CHECKOUT, PACK
    shutil.copy2(CHECKOUT / "grove_tui.py", sb.tool / "grove_tui.py")
    shutil.copy2(PACK / "logo.py", sb.tool / "logo.py")
    sb._stub("herdr", HERDR_DOWN)
    sb.grove("new-quick", "demo", "Thing")
    doc = json.loads(sb.grove("board", "--json", "--local").out)
    assert doc["herdr"] == {"read": False, "why": "no herdr server running"} and doc["remote_read"] is False
    assert [row["folder"] for row in doc["rows"]] == ["quick-Thing"]
    assert not sb.gh_calls()
    doc = json.loads(sb.grove("board", "--json").out)
    assert doc["remote_read"] is True and doc["rows"][0]["pr"] is None
    refused = "gh stub: tests never reach GitHub"
    assert (doc["review_requests_why"], doc["my_prs_why"], doc["pr_errors"]) == (refused, refused, {"demo": refused})
    assert "--json" in sb.grove("board", "--local", ok=False).err  # --local goes with --json


# --- grove info --json, and the "grove" object board --json and epic --json carry ----------------
# A client working with several groves (grove-mobile: one bridge per grove) keys everything by it.

BOARD_KEYS = {"version", "at", "remote_read", "herdr", "jira", "default_model", "rows", "review_requests",
              "review_requests_why", "my_prs", "my_prs_why", "pr_errors"}
INFO_KEYS = {"version", "name", "environment", "host", "dev_root", "pack", "pack_path", "grove_version", "engine", "contracts", "jira", "features", "commands"}


def test_info_json_stdout_is_the_document_alone(sb, repo):
    """Run as a bridge runs it, as a process: the document alone on stdout,
    nothing over the network, herdr not running said so, not guessed."""
    from conftest import CHECKOUT
    shutil.copy2(CHECKOUT / "pyproject.toml", sb.tool / "pyproject.toml")
    sb._stub("herdr", HERDR_DOWN)
    r = sb.grove("info", "--json")
    doc = json.loads(r.out)
    assert set(doc) == INFO_KEYS and doc["version"] == 1 and r.err == ""
    assert doc["contracts"] == {"board": 1, "epic": 1, "info": 1, "handoff": 1, "plugins": 1}
    assert doc["environment"] in ("windows", "wsl", "linux", "macos") and doc["dev_root"] == str(sb.dev)
    assert doc["pack"] == "tool" and doc["pack_path"] == str(sb.tool)  # the folder holding config.json and repos.json
    version = re.search(r'(?m)^version = "([^"]+)"', (CHECKOUT / "pyproject.toml").read_text(encoding="utf-8")).group(1)
    assert doc["grove_version"] == version  # the sandbox's tool folder is no git checkout: no commit
    f = doc["features"]
    assert f["trackers"] == ["jira"] and f["herdr"] == {"available": False, "why": "no herdr server running"}
    assert f["epics"] == {"available": False, "why": "no JIRA_EMAIL / JIRA_API_TOKEN"}  # the sandbox has no token
    assert f["tasks"]["available"] is False and f["tasks"]["repos"] == {} and f["serve"]["repos"] == []
    assert not sb.gh_calls()
    assert "name" in sb.grove("info").out  # the plain form, for a person


@pytest.mark.parametrize("env, label", [("windows", "Windows"), ("wsl", "WSL"), ("linux", "Linux"), ("macos", "macOS")])
def test_info_default_name_is_the_machine_and_environment(grove_mod, monkeypatch, env, label):
    monkeypatch.setattr(grove_mod, "grove_environment", lambda: env)
    monkeypatch.setattr(grove_mod, "grove_host", lambda: "GORF-THE-SECOND")
    assert grove_mod.grove_name() == f"GORF-THE-SECOND ({label})"


def test_info_name_from_config_wins_and_is_set_with_name(sb, repo):
    sb._stub("herdr", HERDR_DOWN)
    default = json.loads(sb.grove("info", "--json").out)["name"]
    assert default.endswith(")")
    assert "Work PC" in sb.grove("info", "--name", "Work PC").out
    assert json.loads((sb.tool / "config.json").read_text(encoding="utf-8"))["name"] == "Work PC"
    assert json.loads(sb.grove("info", "--json").out)["name"] == "Work PC"
    sb.grove("info", "--name", "none")
    assert "name" not in json.loads((sb.tool / "config.json").read_text(encoding="utf-8"))
    assert json.loads(sb.grove("info", "--json").out)["name"] == default


def test_info_features_say_what_is_missing(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    f = grove_mod.grove_info()["features"]
    assert f["trackers"] == ["github", "jira"]  # demo in Jira, tool in GitHub Issues
    assert f["epics"] == {"available": True, "why": ""} and f["herdr"] == {"available": True, "why": ""}
    fakes.herdr_up = False
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    f = grove_mod.grove_info()["features"]
    assert f["herdr"] == {"available": False, "why": "no herdr server running"}
    assert f["epics"] == {"available": True, "why": ""}  # no Jira token, but a GitHub-tracked repo and gh
    monkeypatch.setattr(grove_mod, "gh_exe", lambda: None)
    assert grove_mod.grove_info()["features"]["epics"] == {"available": False, "why": "no JIRA_EMAIL / JIRA_API_TOKEN, and gh not on PATH"}
    monkeypatch.setattr(grove_mod, "herdr_cli", lambda: None)
    assert grove_mod.grove_info()["features"]["herdr"] == {"available": False, "why": "herdr not found"}
    # A task script makes a task (and serve) available, by repo.
    serve = sb.tool / "tasks" / "demo" / "serve.py"
    serve.parent.mkdir(parents=True)
    serve.write_text("print('serving')\n", encoding="utf-8")
    f = grove_mod.grove_info()["features"]
    assert f["tasks"] == {"available": True, "why": "", "repos": {"demo": ["serve"]}}
    assert f["serve"] == {"available": True, "why": "", "repos": ["demo"]}


def test_board_json_carries_the_grove_and_is_otherwise_unchanged(sb, repo, grove_mod, fakes, capsys):
    board_world(sb, repo, fakes)
    doc = board_json(grove_mod, capsys, local=True)
    assert list(doc)[0] == "grove" and set(doc) == BOARD_KEYS | {"grove", "load"} and doc["version"] == 1
    assert doc["grove"] == grove_mod.grove_info()  # the same object grove info --json prints
    assert doc["grove"]["features"]["herdr"]["available"] == doc["herdr"]["read"]
    assert not any(c[0] in ("gh", "jira") for c in fakes.calls)
    # The board itself is grove tui's, field for field, as before.
    from conftest import CHECKOUT
    sys.path.insert(0, str(CHECKOUT))
    try:
        import grove_tui
    finally:
        sys.path.remove(str(CHECKOUT))
    assert grove_tui.BOARD_JSON_VERSION == grove_mod.CONTRACTS["board"]
    rest = grove_tui.board_doc(grove_mod.grove_module(), None, True)
    assert set(rest) == BOARD_KEYS
    assert [r["folder"] for r in rest["rows"]] == [r["folder"] for r in doc["rows"]]
