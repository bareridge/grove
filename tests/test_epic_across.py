"""Epics across repos (GH-40): a GitHub epic (o/demo#1) whose task list names
issues of other repos grove knows (o/app#5, or its URL) as steps. Each repo has
its own integration branch, the epic's own one's name unless that repo records
another; grove epic shows every repo's steps, starts one in its own repo, merges
it there, and writes the Plan into each repo's integration PR, linking the others.

gh is faked in-process, per repo (issues by slug, PRs by the repo a command runs
in), so nothing leaves the sandbox. A single-repo epic's behaviour is
test_epic_github.py's, unchanged.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_epic import gh_pr, grove_mod, run  # noqa: F401  (grove_mod is a fixture)

HOME, APP = "o/demo", "o/app"
EPIC_BODY = """Canopy, across repos.

- [ ] #2 The branch
- [ ] #3 Home step
- [ ] o/app#5 **A1** (app) App step
- [ ] https://github.com/o/app/issues/6 App done
- [ ] o/app#7 App, recorded
- [ ] other/unknown#9 Not a repo grove knows
"""
TRAILER = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"


class World:
    """A scripted gh across repos: issues by (slug, number), PRs by (repo, head)
    and their bodies by (repo, number); every change recorded with the repo it
    ran in."""

    def __init__(self, g, monkeypatch):
        self.issues: dict[tuple[str, int], dict] = {}
        self.prs: dict[str, dict[str, dict]] = {}
        self.bodies: dict[tuple[str, str], str] = {}
        self.ran: list[tuple[str, list[str]]] = []
        self.closed: list[tuple[str, int]] = []
        self.on_merge = {}
        self.subs: list[tuple[str, int]] = []   # o/demo#1's sub-issues, as (slug, number)
        monkeypatch.setattr(g, "gh_exe", lambda: "gh")
        monkeypatch.setattr(g, "gh_json", self.json)
        monkeypatch.setattr(g, "gh_run", self.run)
        monkeypatch.setattr(g, "gh_issue", self.view)
        monkeypatch.setattr(g, "herdr_state", lambda: (None, None, "faked"))
        monkeypatch.setattr(g, "repo_prs", lambda repo, heads: ({h: p for h, p in self.prs.get(repo, {}).items() if h in heads}, ""))

    def add(self, slug, n, title, state="OPEN", reason="", body=""):
        self.issues[(slug, n)] = {"number": n, "title": title, "state": state, "stateReason": reason, "body": body, "labels": []}

    def view(self, slug, key):
        i = self.issues.get((slug, int(key.split("-")[1])))
        return ({"number": i["number"], "title": i["title"], "state": i["state"],
                 "url": f"https://github.com/{slug}/issues/{i['number']}"}, "") if i else (None, "not found")

    @staticmethod
    def repo_of(cwd) -> str:
        return Path(cwd).parent.name

    def json(self, args, cwd=None):
        if args[:2] == ["issue", "view"]:
            i = self.issues.get((args[args.index("-R") + 1], int(args[2])))
            return (i, "") if i else (None, "not found")
        if args[:2] == ["issue", "list"]:
            slug = args[args.index("-R") + 1]
            return [{k: v for k, v in i.items() if k != "body"} for (s, _), i in self.issues.items() if s == slug], ""
        if args[0] == "api" and "/sub_issues" in args[1]:
            return [{"number": n, "repository_url": f"https://api.github.com/repos/{s}"} for s, n in self.subs], ""
        if args[:3] == ["pr", "list", "--base"]:
            return [p for p in self.prs.get(self.repo_of(cwd), {}).values() if p["baseRefName"] == args[3]], ""
        if args[:2] == ["pr", "view"]:
            return {"body": self.bodies.get((self.repo_of(cwd), args[2]), "")}, ""
        raise AssertionError(f"World: unexpected gh {' '.join(args)}")

    def run(self, args, cwd=None, input=None):
        repo = self.repo_of(cwd) if cwd else ""
        self.ran.append((repo, list(args)))
        if args[:2] == ["issue", "close"]:
            slug, n = args[args.index("-R") + 1], int(args[2])
            self.issues[(slug, n)].update(state="CLOSED", stateReason="COMPLETED")
            self.closed.append((slug, n))
            return 0, ""
        if args[:2] == ["pr", "merge"]:
            pr = next(p for p in self.prs[repo].values() if str(p["number"]) == args[2])
            pr["state"] = "MERGED"
            if (hook := self.on_merge.get((repo, args[2]))):
                hook()
            return 0, ""
        if args[:2] == ["pr", "edit"]:
            self.bodies[(repo, args[2])] = input
            return 0, ""
        raise AssertionError(f"World: unexpected gh {' '.join(args)}")


@pytest.fixture
def repos(sb):
    sb.add_repo("demo", tracker={"type": "github", "repo": HOME})
    sb.add_repo("app", tracker={"type": "github", "repo": APP})
    return sb


@pytest.fixture
def world(grove_mod, monkeypatch, repos):
    w = World(grove_mod, monkeypatch)
    w.add(HOME, 1, "Canopy", body=EPIC_BODY)
    w.add(HOME, 2, "The branch")
    w.add(HOME, 3, "Home step")
    w.add(APP, 5, "App step")
    w.add(APP, 6, "App done", state="CLOSED", reason="COMPLETED")
    w.add(APP, 7, "App, recorded")
    w.add(APP, 3, "Not the home GH-3")
    return w


def canopy(sb, g, capsys):
    """demo's quick-Canopy, recorded as o/demo#1's integration branch, pushed."""
    run(g, capsys, "new-quick", "demo", "Canopy")
    wt = sb.dev / "demo" / "quick-Canopy"
    sb.commit(wt, {"canopy.txt": "x\n"}, "canopy")
    sb.git("push", "-q", "-u", "origin", "quick-Canopy", cwd=wt)
    assert "quick-Canopy is GH-1's integration branch" in run(g, capsys, "epic", "o/demo#1", "--link", "quick-Canopy", "--repo", "demo")
    return wt


def app_branch(sb):
    """app gets a branch of the same name, on origin (as git push origin main:quick-Canopy makes it)."""
    base = sb.dev / "app" / "main"
    sb.git("push", "-q", "origin", "main:refs/heads/quick-Canopy", cwd=base)
    sb.git("fetch", "-q", "origin", cwd=base)


def test_the_task_list_names_steps_of_known_repos_only(grove_mod, repos, world):
    info, why = grove_mod.github_epic(HOME, "GH-1")
    assert why == ""
    assert [(c["key"], c["status"], c["slug"], c["ref"]) for c in info["children"]] == [
        ("GH-2", "Open", HOME, "o/demo#2"), ("GH-3", "Open", HOME, "o/demo#3"),
        ("o/app#5", "Open", APP, "o/app#5"), ("o/app#6", "Done", APP, "o/app#6"), ("o/app#7", "Open", APP, "o/app#7")]
    # The old reading is unchanged for what it saw: own refs only, another repo's URL no step.
    assert grove_mod.task_list_numbers(EPIC_BODY, HOME) == [2, 3]
    assert grove_mod.task_list_refs("- [ ] https://github.com/x/y/issues/4 see #8\n- [ ] x/y#5 then #6", HOME, {"o/app"}) == [(HOME, 6)]


def test_keys_and_refs(grove_mod, repos):
    g = grove_mod
    assert g.epic_key(None, "o/demo#1") == "o/demo#1" and g.epic_key(None, "https://github.com/O/Demo/issues/1") == "o/demo#1"
    assert g.epic_key({"type": "github", "repo": APP}, "o/demo#1") == "o/demo#1"
    assert g.resolve_epic("o/demo#1", "app") == ("GH-1", "demo") and g.resolve_epic("GH-1", "app") == ("GH-1", "app")
    with pytest.raises(g.Fail, match="other/x is no repo grove knows"):
        g.resolve_epic("other/x#1", None)
    assert [g.step_key("github", x, HOME) for x in ("o/app#5", "app#5", "app:GH-5", "https://github.com/o/app/issues/5")] == ["o/app#5"] * 4
    assert [g.step_key("github", x, HOME) for x in ("o/demo#3", "demo#3", "#3", "GH-3", "3")] == ["GH-3"] * 5
    assert g.link_value("o/demo#1", "demo") == "GH-1" and g.link_value("o/demo#1", "app") == "o/demo#1"


def test_the_plan_shows_every_repo_and_its_branch(sb, grove_mod, world, capsys):
    canopy(sb, grove_mod, capsys)
    # app has no branch of that name yet: said, with what to do.
    text = run(grove_mod, capsys, "epic", "o/demo#1")
    assert "  app               no integration branch" in text
    assert "app has steps of o/demo#1 but no integration branch: push one named quick-Canopy there" in text
    app_branch(sb)
    world.prs["demo"] = {"quick-Canopy": gh_pr(10, "quick-Canopy", "main", draft=True)}
    world.prs["app"] = {"quick-Canopy": gh_pr(20, "quick-Canopy", "main", draft=True)}
    text = run(grove_mod, capsys, "epic", "o/demo#1")
    lines = text.splitlines()
    assert lines[0] == "GH-1  Canopy  (Open)"
    assert lines[1].startswith("integration branch  quick-Canopy (demo): 1 ahead of main")
    assert lines[2].startswith("integration PR      #10 draft -> main")
    assert lines[3].startswith("  app               quick-Canopy (same name): 0 ahead of main, 0 behind; PR #20 draft")
    header = next(ln for ln in lines if ln.startswith("REPO"))
    assert header.split()[:3] == ["REPO", "KEY", "STATUS"]
    rows = [ln.split() for ln in lines if ln.startswith(("demo ", "app "))]
    assert [(r[0], r[1]) for r in rows] == [("demo", "GH-2"), ("demo", "GH-3"), ("app", "GH-5"), ("app", "GH-6"), ("app", "GH-7")]
    assert "1 of 5 steps done; open: GH-2, GH-3, o/app#5, o/app#7" in text
    plan = json.loads(run(grove_mod, capsys, "epic", "GH-1", "--repo", "demo", "--json"))
    assert [(o["repo"], o["slug"], o["branch"], o["how"], o["pr"]["number"]) for o in plan["repos"]] == [
        ("demo", HOME, "quick-Canopy", "home", 10), ("app", APP, "quick-Canopy", "same name", 20)]
    assert [(r["key"], r["repo"], r["ref"]) for r in plan["rows"]][2] == ("o/app#5", "app", "o/app#5")


def test_start_cuts_a_step_in_its_own_repo_from_its_branch(sb, grove_mod, world, capsys):
    canopy(sb, grove_mod, capsys)
    # No branch in app yet: refused, saying how to make one; nothing made.
    out = run(grove_mod, capsys, "epic", "o/demo#1", "--start", "o/app#5", ok=False)
    assert "app has steps of o/demo#1 but no integration branch" in out and "Then: grove epic GH-1 --start o/app#5" in out
    assert not list((sb.dev / "app").glob("GH-5-*"))
    app_branch(sb)
    out = run(grove_mod, capsys, "epic", "o/demo#1", "--start", "app#5")
    assert "-b GH-5-AppStep origin/quick-Canopy   (base quick-Canopy, from epic o/demo#1)" in out
    wt = sb.dev / "app" / "GH-5-AppStep"
    assert wt.is_dir() and sb.git("config", "--get", "branch.GH-5-AppStep.grove-base", cwd=sb.dev / "app" / "main") == "quick-Canopy"
    brief = (sb.home / ".grove" / "briefs" / "app-GH-5-AppStep.md").read_text(encoding="utf-8")
    assert "# GH-5-AppStep (app): step GH-5 of epic o/demo#1" in brief
    assert "gh issue view 5 -R o/app --comments" in brief and "gh issue view 1 -R o/demo --comments" in brief
    assert "The epic spans repos" in brief
    # Its worktree is the step's row now, in app; the home GH-3 is not app's GH-3.
    plan = grove_mod.epic_plan("GH-1", "demo")
    by = {r["key"]: r for r in plan["rows"]}
    assert [w["folder"] for w in by["o/app#5"]["worktrees"]] == ["GH-5-AppStep"] and by["GH-3"]["worktrees"] == []
    assert "o/app#5 is started already" in run(grove_mod, capsys, "epic", "o/demo#1", "--start", "o/app#5")
    assert "other/unknown#9 is not a child of GH-1" in run(grove_mod, capsys, "epic", "o/demo#1", "--start", "other/unknown#9", ok=False)


def test_a_recorded_branch_wins_and_new_ticket_finds_the_epic(sb, grove_mod, world, capsys):
    canopy(sb, grove_mod, capsys)
    base = sb.dev / "app" / "main"
    sb.git("push", "-q", "origin", "main:refs/heads/app-Canopy", cwd=base)
    sb.git("fetch", "-q", "origin", cwd=base)
    run(grove_mod, capsys, "new-quick", "app", "Integ", "--base", "app-Canopy")
    sb.git("branch", "-q", "app-Canopy", "origin/app-Canopy", cwd=base)
    out = run(grove_mod, capsys, "epic", "o/demo#1", "--link", "app-Canopy", "--repo", "app")
    assert "app-Canopy is o/demo#1's integration branch" in out
    assert sb.git("config", "--get", "branch.app-Canopy.grove-epic", cwd=base) == "o/demo#1"
    plan = grove_mod.epic_plan("o/demo#1")
    assert [(o["repo"], o["branch"], o["how"]) for o in plan["repos"]] == [("demo", "quick-Canopy", "home"), ("app", "app-Canopy", "recorded")]
    # A step of the epic started by hand in app, without --base, is cut from app's branch; another issue from main.
    out = run(grove_mod, capsys, "new-ticket", "app", "GH-7", "Recorded")
    assert "-b GH-7-Recorded origin/app-Canopy   (base app-Canopy, from epic o/demo#1)" in out
    out = run(grove_mod, capsys, "new-ticket", "app", "GH-3", "Other")
    assert "-b GH-3-Other main\n" in out
    # The step's checkout names the epic.
    assert run(grove_mod, capsys, "epic", cwd=sb.dev / "app" / "GH-7-Recorded").splitlines()[0] == "GH-1  Canopy  (Open)"
    assert "app-Canopy (app) is no longer o/demo#1's integration branch" in run(
        grove_mod, capsys, "epic", "o/demo#1", "--unlink", "--repo", "app")


def test_merge_lands_the_step_in_its_repo_and_syncs_every_integration_pr(sb, grove_mod, world, capsys):
    canopy(sb, grove_mod, capsys)
    app_branch(sb)
    run(grove_mod, capsys, "epic", "o/demo#1", "--start", "o/app#5", "AppStep")
    wt = sb.dev / "app" / "GH-5-AppStep"
    sha = sb.commit(wt, {"step.txt": "x\n"}, "step")
    sb.git("push", "-q", "-u", "origin", "GH-5-AppStep", cwd=wt)
    world.prs["demo"] = {"quick-Canopy": gh_pr(10, "quick-Canopy", "main", draft=True)}
    world.prs["app"] = {"quick-Canopy": gh_pr(20, "quick-Canopy", "main", draft=True),
                        "GH-5-AppStep": gh_pr(21, "GH-5-AppStep", "quick-Canopy", review="APPROVED")}
    world.bodies[("demo", "10")] = "The demo side.\n\n" + TRAILER
    world.bodies[("app", "20")] = "The app side."
    world.on_merge[("app", "21")] = lambda: sb.git("push", "-q", "origin", "GH-5-AppStep:quick-Canopy", cwd=wt)
    out = run(grove_mod, capsys, "epic", "GH-1", "--repo", "demo", "--merge", "o/app#5")
    assert ("app", ["pr", "merge", "21", "--merge"]) in world.ran
    assert "1/4 merging #21 into quick-Canopy" in out and "origin/quick-Canopy fetched" in out
    assert sb.git("rev-parse", "origin/quick-Canopy", cwd=sb.dev / "app" / "main") == sha
    assert world.closed == [(APP, 5)]
    demo, app = world.bodies[("demo", "10")], world.bodies[("app", "20")]
    assert demo.startswith("The demo side.\n\n<!-- grove:plan") and demo.rstrip().endswith(TRAILER)
    for body, here in ((demo, "demo"), (app, "app")):
        assert "An integration branch of epic [o/demo#1](https://github.com/o/demo/issues/1): Canopy." in body
        assert "- demo (o/demo), `quick-Canopy`: [#10](https://example.invalid/pull/10) draft" in body
        assert "- app (o/app), `quick-Canopy`: [#20](https://example.invalid/pull/20) draft" in body
        assert f"`quick-Canopy`: [#{10 if here == 'demo' else 20}](https://example.invalid/pull/{10 if here == 'demo' else 20}) draft (this PR)" in body
        assert "- [x] [o/app#5](https://github.com/o/app/issues/5) App step: Done, #21 merged" in body
        assert "- [ ] [o/demo#3](https://github.com/o/demo/issues/3) Home step: Open" in body
        assert "2 of 5 steps done." in body
    # Again: the rest only; both Plans current.
    world.ran.clear()
    out = run(grove_mod, capsys, "epic", "o/demo#1", "--sync-pr")
    assert "demo: #10's Plan is current" in out and "app: #20's Plan is current" in out
    assert world.ran == []
    # --done closes a step of another repo in its own repo.
    out = run(grove_mod, capsys, "epic", "o/demo#1", "--done", "app#7")
    assert world.closed == [(APP, 5), (APP, 7)] and "o/app#7 -> Done (GitHub only)" in out


def test_a_step_started_already_is_focused_even_with_no_branch_in_its_repo(sb, grove_mod, world, capsys):
    canopy(sb, grove_mod, capsys)
    run(grove_mod, capsys, "new-ticket", "app", "GH-5", "ByHand", "--base", "main")
    out = run(grove_mod, capsys, "epic", "o/demo#1", "--start", "o/app#5")
    assert "o/app#5 is started already" in out and str(sb.dev / "app" / "GH-5-ByHand") in out
    # Its worktree is not cut from an integration branch app does not have: the plan says what app lacks.
    assert "app has steps of o/demo#1 but no integration branch" in run(grove_mod, capsys, "epic", "o/demo#1")


def test_a_sub_issue_of_another_known_repo_is_a_step_there(grove_mod, repos, world):
    world.add(APP, 8, "App, a sub-issue")
    world.subs = [(APP, 8), ("other/unknown", 9)]
    info, _ = grove_mod.github_epic(HOME, "GH-1")
    assert [c["key"] for c in info["children"]][:2] == ["o/app#8", "GH-2"]   # sub-issues first; an unknown repo's is none
    assert info["children"][0]["summary"] == "App, a sub-issue" and "GH-9" not in [c["key"] for c in info["children"]]
