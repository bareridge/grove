"""The board's world as data, for grove tui's tests: no repos on disk, no git.

grove tui tests what the board shows and what its keys do, not git: a World
names the repos and worktrees and what grove's readers would read for each
(each worktree's git state as tree_git reports it, the bases recorded, the
epics), and stands in for the readers that run git (open_worktrees, tree_git,
trees_git, base_branches, epic_links, review_status, branch_counts, ui_base_state,
git_config_rows, clone_remotes); herdr, gh and Jira are test_board's Fakes. Any git grove
would still run is an error naming the call, so a reader left out is found,
not slow. Each test is then a few file writes instead of a world of clones,
and nothing in it waits on a process.

test_board's board_world is the same world built with git, by grove's own
commands: its tests, and test_tui's only_reads test, prove the real readers
feed the same shape (BOARD, pinned, is grove board over the real readers).
"""
from __future__ import annotations

import time
from pathlib import Path


def no_git(name: str):
    def refused(*args, **kw):
        where = f" in {kw['cwd']}" if kw.get("cwd") else ""
        raise AssertionError(f"a fake world runs no git: {name} {' '.join(map(str, args))}{where}")
    return refused


class World:
    """Repos, worktrees and their readers' answers, as data; see the module docstring."""

    def __init__(self, sb, g, fakes, monkeypatch):
        self.sb, self.g, self.fakes, self.mp = sb, g, fakes, monkeypatch
        self.trees: dict[str, list[tuple[Path, str]]] = {}  # repo -> [(path, branch)], as open_worktrees lists them
        self.git: dict[Path, dict] = {}                     # path -> tree_git's dict
        self.bases: dict[str, dict[str, str]] = {}          # repo -> {branch: the base it was cut from} (base_branches)
        self.epics: dict[str, dict[str, str]] = {}          # repo -> {branch: its epic} (epic_links)
        self.install()

    def repo(self, name: str, **policy) -> Path:
        """A repo known here with its base clone in place (<dev>/<name>/main/.git: a
        folder, which is all the board checks), the entry as Sandbox.add_repo writes it."""
        base = self.sb.dev / name / "main"
        (base / ".git").mkdir(parents=True)
        self.sb.repos.append({"name": name, "url": f"https://github.invalid/acme/{name}.git", "scope": "work",
                              "tracker": {"type": "jira", "project": "PROJ"}, "defaultChange": "ticket", "directPush": False, **policy})
        self.sb.save_repos()
        self.trees.setdefault(name, [])
        return base

    def tree(self, repo: str, folder: str, branch: str | None = None, base: str = "main", **git) -> Path:
        """A worktree of a repo (its folder made, so paths resolve), on its branch
        (the folder's name; "(detached)" for a review checkout), cut from base,
        with tree_git's fields: clean, pushed, committed five minutes ago, unless
        given otherwise (dirty=2, committed=..., unpushed=1)."""
        path = self.sb.dev / repo / folder
        path.mkdir(parents=True)
        branch = branch or folder
        self.trees[repo].append((path, branch))
        if base != "main":
            self.bases.setdefault(repo, {})[branch] = base
        self.git[path] = {"base": base, "ahead": 0, "behind": 0, "dirty": 0, "sha": "0123abc", "age": "5 minutes ago",
                          "subject": "initial", "committed": time.time() - 300, "fetched": 60.0, "unpushed": 0, "touched": None, **git}
        return path

    def epic(self, repo: str, branch: str, epic: str) -> None:
        """branch is epic's integration branch (what grove epic --link records)."""
        self.epics.setdefault(repo, {})[branch] = epic

    def age(self, repo: str, folder: str, days: float) -> None:
        """The worktree's last commit `days` ago."""
        self.git[self.sb.dev / repo / folder]["committed"] = time.time() - days * 86400

    def install(self) -> None:
        g, mp = self.g, self.mp

        def repo_of(base) -> str:
            return Path(base).parent.name  # <dev>/<repo>/main

        real_base_state = g.ui_base_state
        mp.setattr(g, "open_worktrees", lambda repo: sorted(self.trees.get(repo, [])))
        mp.setattr(g, "tree_git", lambda repo, path, branch: dict(self.git[Path(path)]))
        mp.setattr(g, "trees_git", lambda trees: [dict(self.git[Path(p)]) for _, p, _ in trees])
        mp.setattr(g, "base_branches", lambda base: dict(self.bases.get(repo_of(base), {})))
        mp.setattr(g, "epic_links", lambda base: dict(self.epics.get(repo_of(base), {})))
        mp.setattr(g, "review_status", lambda pr, path: g.pr_state(pr))  # no HEAD to compare with the PR's
        mp.setattr(g, "branch_counts", lambda base, branch, remote="origin": (0, 0))
        mp.setattr(g, "ui_base_state", lambda r: {"branch": "main", "clean": "yes", "ahead": "0", "behind": "0", "todo": "up to date",
                                                  "pull": False, "ok": True} if r["state"] == "cloned" else real_base_state(r))
        mp.setattr(g, "git_config_rows", lambda: [])
        mp.setattr(g, "clone_remotes", lambda base: ({}, ""))  # no remotes: PRs on the URL's repo
        for name in ("git", "git_out", "git_ok"):
            mp.setattr(g, name, no_git(name))


def fake_board_world(sb, g, fakes, monkeypatch) -> World:
    """test_board's board_world as data: demo (Jira) with PROJ-9-Feature cut from the
    integration branch quick-Integration, the quick change quick-Plain and the
    review checkout review-PR7; gh-tracked tool with GH-3-Thing; herdr with the
    ticket's own workspace and a pane of another workspace inside the quick
    change; the same PR, ticket and issue answers."""
    w = World(sb, g, fakes, monkeypatch)
    w.repo("demo")
    w.tree("demo", "quick-Integration")
    w.tree("demo", "PROJ-9-Feature", base="quick-Integration")
    w.tree("demo", "quick-Plain")
    w.tree("demo", "review-PR7", branch="(detached)")
    w.repo("tool", tracker={"type": "github", "repo": "me/tool"})
    w.tree("tool", "GH-3-Thing")

    fakes.workspaces = [{"workspace_id": "w1", "label": "PROJ-9-Feature (demo)"}, {"workspace_id": "w2", "label": "scratch"}]
    fakes.panes = [
        {"pane_id": "p1", "workspace_id": "w1", "tab_id": "t1", "agent": "claude", "agent_status": "working",
         "cwd": str(sb.dev / "demo" / "PROJ-9-Feature")},
        {"pane_id": "p2", "workspace_id": "w2", "tab_id": "t2", "tab": "2", "agent": "claude", "agent_status": "blocked",
         "cwd": str(sb.dev / "demo" / "quick-Plain")},
    ]
    fakes.prs["7"] = {"number": 7, "title": "Someone's change", "state": "OPEN", "isDraft": False, "reviewDecision": "APPROVED",
                      "headRefOid": "0123abc0123abc0123abc0123abc0123abc01234", "headRefName": "feature-7",
                      "url": "https://example.invalid/pull/7"}
    fakes.jira["PROJ-9"] = ("In Progress", "A feature whose summary is long enough to be cut at fifty")
    fakes.issues["3"] = {"number": 3, "title": "The thing", "state": "OPEN", "url": "https://example.invalid/issues/3"}
    return w
