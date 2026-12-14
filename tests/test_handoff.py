"""Continuing a change on another machine: grove handoff on the machine the
work was done on (machine A, the sandbox's own <dev>) checks it is clean and
pushed and prints the command; new-ticket / new-quick --from-branch on machine
B (a second <dev> and HOME, cloning the same origin) continues the branch with
a hand-over brief. Every refusal leaves nothing half made."""
import json
import shlex

import pytest


@pytest.fixture
def machine_b(sb, repo):
    """A second machine: its own <dev> with demo's base clone from the same
    origin, and its own HOME (so its briefs are its own). Returns a function
    that runs grove there."""
    dev_b, home_b = sb.root / "dev-b", sb.root / "home-b"
    (dev_b / "demo").mkdir(parents=True)
    home_b.mkdir()
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(dev_b / "demo" / "main"), cwd=sb.root)

    def grove_b(*args, ok=True):
        env_a = dict(sb.env)
        sb.env.update({"GROVE_DEV_ROOT": str(dev_b), "HOME": str(home_b), "USERPROFILE": str(home_b)})
        try:
            return sb.grove(*args, ok=ok)
        finally:
            sb.env.clear()
            sb.env.update(env_a)
    grove_b.dev, grove_b.home = dev_b, home_b
    return grove_b


def pushed_quick(sb, name="Feat", files=None):
    """On machine A: a quick change with one commit, pushed."""
    sb.grove("new-quick", "demo", name)
    wt = sb.dev / "demo" / f"quick-{name}"
    sha = sb.commit(wt, files or {"feat.txt": "half done\n"}, "Half of the feature")
    sb.git("push", "-q", "-u", "origin", f"quick-{name}", cwd=wt)
    return wt, sha


def test_a_quick_change_continues_on_the_other_machine_in_two_commands(sb, repo, machine_b):
    wt, sha = pushed_quick(sb)
    r = sb.grove("handoff", "--note", "Tests still to write", cwd=wt)  # from inside the worktree: no arguments
    assert "can be continued on another machine" in r.out
    assert "grove new-quick demo Feat --from-branch --note 'Tests still to write'" in r.out
    doc = json.loads(sb.grove("handoff", "demo", "quick-Feat", "--note", "Tests still to write", "--json").out)
    assert doc["ok"] and doc["head"] == sha and doc["base"] == "main" and doc["behind"] == 0
    assert doc["command"] == ["grove", "new-quick", "demo", "Feat", "--from-branch", "--note", "Tests still to write"]

    r = machine_b(*doc["command"][1:])
    wt_b = machine_b.dev / "demo" / "quick-Feat"
    assert sb.git("rev-parse", "HEAD", cwd=wt_b) == sha
    assert sb.git("rev-parse", "--abbrev-ref", "@{upstream}", cwd=wt_b) == "origin/quick-Feat"  # git push just works
    assert "(continued from origin)" in r.out
    brief = (machine_b.home / ".grove" / "briefs" / "demo-quick-Feat.md").read_text(encoding="utf-8")
    assert "continued from another machine" in brief and "Half of the feature" in brief
    assert "Tests still to write" in brief and "no rebase, amend or force push" in brief
    assert f'Read your brief at {machine_b.home / ".grove" / "briefs" / "demo-quick-Feat.md"}' in r.out
    # Nothing on machine A moved.
    assert sb.git("rev-parse", "HEAD", cwd=wt) == sha and not sb.git("status", "--porcelain", cwd=wt)


def test_a_ticket_on_a_base_continues_with_its_base_and_shortname(sb, repo, machine_b):
    sb.grove("new-quick", "demo", "Integration")
    integ = sb.dev / "demo" / "quick-Integration"
    sb.commit(integ, {"integration.txt": "x\n"}, "integration")
    sb.git("push", "-q", "-u", "origin", "quick-Integration", cwd=integ)
    sb.grove("new-ticket", "demo", "PROJ-7", "Thing", "--base", "quick-Integration", "--no-jira")
    wt = sb.dev / "demo" / "PROJ-7-Thing"
    sha = sb.commit(wt, {"thing.txt": "x\n"}, "The thing, started")
    sb.git("push", "-q", "-u", "origin", "PROJ-7-Thing", cwd=wt)

    doc = json.loads(sb.grove("handoff", "demo", "PROJ-7", "--json").out)  # the key alone names the worktree
    assert doc["command"] == ["grove", "new-ticket", "demo", "PROJ-7", "Thing", "--from-branch", "--base", "quick-Integration"]

    # Without the ShortName: origin's one branch for the key.
    r = machine_b("new-ticket", "demo", "PROJ-7", "--from-branch", "--base", "quick-Integration", "--no-jira")
    assert "ShortName Thing (origin's PROJ-7-Thing)" in r.out
    wt_b = machine_b.dev / "demo" / "PROJ-7-Thing"
    assert sb.git("rev-parse", "HEAD", cwd=wt_b) == sha
    assert sb.git("config", "--get", "branch.PROJ-7-Thing.grove-base", cwd=wt_b) == "quick-Integration"
    brief = (machine_b.home / ".grove" / "briefs" / "demo-PROJ-7-Thing.md").read_text(encoding="utf-8")
    assert "The thing, started" in brief and "integration\n" not in brief  # only the commits since its base
    assert "Read the ticket, PROJ-7" in brief and "No hand-over note was given" in brief


@pytest.mark.parametrize("mess, why", [
    ("modified", "has uncommitted changes"),
    ("untracked", "has uncommitted changes"),
    ("unpushed", "1 commit(s) not on origin"),
    ("never pushed", "is not on origin"),
])
def test_handoff_refuses_what_would_leave_work_behind(sb, repo, mess, why):
    if mess == "never pushed":
        sb.grove("new-quick", "demo", "Feat")
        wt = sb.dev / "demo" / "quick-Feat"
        sb.commit(wt, {"feat.txt": "x\n"})
    else:
        wt, _ = pushed_quick(sb)
        if mess == "modified":
            (wt / "feat.txt").write_text("more\n", encoding="utf-8")
        elif mess == "untracked":
            (wt / "new.txt").write_text("new\n", encoding="utf-8")
        else:
            sb.commit(wt, {"more.txt": "x\n"}, "not pushed")
    assert why in sb.grove("handoff", "demo", "quick-Feat", ok=False).err
    r = sb.grove("handoff", "demo", "quick-Feat", "--json", ok=False)
    doc = json.loads(r.out)
    assert doc["ok"] is False and why in doc["why"]


def test_handoff_says_when_origin_is_ahead_and_refuses_a_review_or_missing_worktree(sb, repo, machine_b):
    wt, _ = pushed_quick(sb)
    machine_b("new-quick", "demo", "Feat", "--from-branch")
    wt_b = machine_b.dev / "demo" / "quick-Feat"
    sb.commit(wt_b, {"b.txt": "x\n"}, "done on B")
    sb.git("push", "-q", cwd=wt_b)
    # Back to A, which is behind: nothing of A's is lost, so it may hand over (B's newer work wins).
    assert "origin has 1 commit(s) this worktree lacks" in sb.grove("handoff", "demo", "quick-Feat").out
    assert "No worktree 'quick-Nope'" in sb.grove("handoff", "demo", "quick-Nope", ok=False).err


def test_from_branch_refusals_make_nothing(sb, repo, machine_b):
    r = machine_b("new-quick", "demo", "Nope", "--from-branch", ok=False)
    assert "No branch quick-Nope on origin" in r.err
    assert not (machine_b.dev / "demo" / "quick-Nope").exists()
    assert "quick-Nope" not in sb.branches(machine_b.dev / "demo" / "main")
    assert "No branch for PROJ-8 on origin" in machine_b("new-ticket", "demo", "PROJ-8", "--from-branch", "--no-jira", ok=False).err
    assert "give it with --from-branch" in machine_b("new-quick", "demo", "X", "--note", "hi", ok=False).err
    assert "Give one of them" in machine_b("new-ticket", "demo", "PROJ-8", "X", "--from-branch", "--no-code", ok=False).err


def test_from_branch_reuses_a_local_branch_behind_origin_and_refuses_one_with_its_own_commits(sb, repo, machine_b):
    wt, _ = pushed_quick(sb)
    base_b = machine_b.dev / "demo" / "main"
    sb.git("fetch", "-q", "origin", cwd=base_b)
    sb.git("branch", "quick-Feat", "origin/main", cwd=base_b)  # an old local branch, behind origin's
    machine_b("new-quick", "demo", "Feat", "--from-branch")
    assert sb.git("rev-parse", "HEAD", cwd=machine_b.dev / "demo" / "quick-Feat") == sb.git("rev-parse", "HEAD", cwd=wt)

    pushed_quick(sb, "Other")
    sb.git("branch", "quick-Other", "origin/main", cwd=base_b)
    sb.git("worktree", "add", "-q", str(sb.root / "scratch"), "quick-Other", cwd=base_b)
    sb.commit(sb.root / "scratch", {"mine.txt": "x\n"}, "B's own")
    sb.git("worktree", "remove", str(sb.root / "scratch"), cwd=base_b)
    r = machine_b("new-quick", "demo", "Other", "--from-branch", ok=False)
    assert "has 1 commit(s) origin/quick-Other lacks" in r.err
    assert not (machine_b.dev / "demo" / "quick-Other").exists()


def test_info_lists_handoff_and_the_commands_with_their_options(sb, repo):
    doc = json.loads(sb.grove("info", "--json").out)
    assert doc["features"]["handoff"] == {"available": True, "why": ""}
    assert doc["contracts"]["handoff"] == 1
    commands = {c.split()[0]: c.split()[1:] for c in doc["commands"]}
    assert {"--from-branch", "--note", "--base"} <= set(commands["new-quick"])
    assert "--from-branch" in commands["new-ticket"] and {"--json", "--note"} <= set(commands["handoff"])
    assert not any(c.startswith("_") for c in commands)
    assert "handoff" in sb.grove("info").out


def remember_agent(sb, wt, kind):
    """What grove records when it starts an agent in a worktree (herdr_open's record_agent)."""
    gitdir = sb.git("rev-parse", "--absolute-git-dir", cwd=wt)
    with open(f"{gitdir}/grove-agent", "w", encoding="utf-8") as f:
        f.write(kind + "\n")


def test_handoff_carries_an_agent_that_is_not_the_default(sb, repo, machine_b):
    wt, sha = pushed_quick(sb, "Oc")
    doc = json.loads(sb.grove("handoff", "demo", "quick-Oc", "--json").out)
    assert doc["agent"] is None and "--agent" not in doc["command"]  # no agent started there yet

    remember_agent(sb, wt, "claude")  # the default: nothing to carry
    doc = json.loads(sb.grove("handoff", "demo", "quick-Oc", "--json").out)
    assert doc["agent"] == "claude" and "--agent" not in doc["command"]

    remember_agent(sb, wt, "opencode")
    doc = json.loads(sb.grove("handoff", "demo", "quick-Oc", "--json").out)
    assert doc["agent"] == "opencode"
    assert doc["command"] == ["grove", "new-quick", "demo", "Oc", "--from-branch", "--agent", "opencode"]
    assert "grove new-quick demo Oc --from-branch --agent opencode --note x" in sb.grove("handoff", "demo", "quick-Oc", "--note", "x").out

    r = machine_b(*doc["command"][1:])  # the other machine takes it (it offers opencode too)
    assert sb.git("rev-parse", "HEAD", cwd=machine_b.dev / "demo" / "quick-Oc") == sha

    # OpenCode the default here: the worktree's agent is the default again, so nothing is carried.
    (sb.tool / "config.json").write_text(json.dumps({"agent": "opencode"}), encoding="utf-8")
    doc = json.loads(sb.grove("handoff", "demo", "quick-Oc", "--json").out)
    assert doc["agent"] == "opencode" and "--agent" not in doc["command"]
