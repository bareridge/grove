"""What other programs parse: the --json documents (grove board --json is the
Grove Mobile bridge's input; grove info --json the skills' and the bridge's),
pinned as shapes in pinned/*.json, and every command and flag grove takes
today, pinned in pinned/commands.txt. New fields, commands and flags may be
added; none removed or retyped (tests/contract/README.md).
"""
from __future__ import annotations

import json
import os

from userspace import Contract, check_lines, check_pinned, cs  # noqa: F401


def board_world(cs: Contract) -> None:
    """Every kind of row the board has: a Jira ticket with an open PR, a
    GitHub issue's worktree, a quick change, a review checkout, one in herdr
    with its agent, and a review request and one of the user's own PRs."""
    base = cs.add_repo("demo")
    cs.add_repo("tool", tracker={"type": "github", "repo": "acme/tool"}, defaultChange="quick", directPush=True)
    cs.jira_on(**{"PROJ-1": {"summary": "Login page", "status": "To Do"}})
    cs.set_issue(12, title="Fix the button")
    cs.grove("new-ticket", "demo", "PROJ-1", "Login")
    cs.grove("new-ticket", "tool", "GH-12")
    wt = cs.dev / "demo" / "PROJ-1-Login"
    cs.commit(wt, {"login.txt": "x"}, "login")
    cs.git("push", "-q", "-u", "origin", "PROJ-1-Login", cwd=wt)
    cs.push_pr("demo", 7, {"r.txt": "r"}, title="Someone's change")
    cs.grove("new-review", "demo", "7")
    cs.herdr_on(inside=False)
    cs.env["HERDR_ENV"] = "1"
    cs.grove("new-quick", "demo", "Herd")
    cs.env.pop("HERDR_ENV")
    pr = {"number": 5, "title": "PROJ-1: Login page", "state": "OPEN", "isDraft": False, "reviewDecision": "",
          "headRefName": "PROJ-1-Login", "headRefOid": cs.git("rev-parse", "HEAD", cwd=wt), "baseRefName": "main",
          "url": "https://example.invalid/pull/5", "author": {"login": "me"}, "updatedAt": "2026-12-01T00:00:00Z",
          "createdAt": "2026-12-01T00:00:00Z", "mergedAt": None, "statusCheckRollup": [], "isCrossRepository": False}
    (cs.bin / "pr-list.json").write_text(json.dumps([pr]), encoding="utf-8")
    review = {"number": 7, "title": "Someone's change", "url": "https://example.invalid/pull/7", "isDraft": False,
              "author": {"login": "someone"}, "repository": {"name": "demo", "nameWithOwner": "acme/demo"},
              "updatedAt": "2026-12-01T00:00:00Z", "createdAt": "2026-12-01T00:00:00Z", "state": "open"}
    (cs.bin / "search.json").write_text(json.dumps([review]), encoding="utf-8")
    (cs.bin / "issues.json").write_text(json.dumps([{"number": 12, "title": "Fix the button", "state": "OPEN", "labels": []}]),
                                        encoding="utf-8")
    assert base.exists()


MY_PR = {"id": "PR_1", "number": 9, "title": "GH-3: mine", "url": "https://github.com/acme/tool/pull/9", "state": "OPEN",
         "isDraft": False, "createdAt": "2026-12-01T00:00:00Z", "updatedAt": "2026-12-02T00:00:00Z",
         "headRefName": "GH-3-Mine", "baseRefName": "main", "reviewDecision": "APPROVED",
         "repository": {"nameWithOwner": "acme/tool"},
         "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User", "login": "kim"}}]},
         "reviews": {"nodes": [{"author": {"login": "kim", "__typename": "User"}, "state": "APPROVED",
                                "submittedAt": "2026-12-02T00:00:00Z", "body": "ok", "comments": {"totalCount": 1}}]},
         "comments": {"nodes": [{"author": {"login": "kim", "__typename": "User"}, "createdAt": "2026-12-02T00:00:00Z"}]},
         "timelineItems": {"nodes": [{"createdAt": "2026-12-01T00:00:00Z"}]},
         "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": [
             {"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
             {"__typename": "StatusContext", "context": "ci/legacy", "state": "SUCCESS"}]}}}}]}}


def test_board_json_shape(cs):
    """Two boards merged into one shape: the world as it is, and with
    config.json's model and load limits set and one of the user's own PRs (the
    fields that are null or empty without them)."""
    board_world(cs)
    doc = json.loads(cs.grove("board", "--json").out)
    assert doc["version"] == 1 and doc["grove"]["contracts"]["board"] == 1
    kinds = {r["folder"]: r["kind"] for r in doc["rows"]}
    want = {"PROJ-1-Login": "ticket", "GH-12-FixButton": "ticket", "review-PR7": "review", "quick-Herd": "quick"}
    assert {f: kinds.get(f) for f in want} == want, kinds  # these rows, as these kinds; more rows may appear
    (cs.tool / "config.json").write_text(json.dumps({"model": "sonnet", "maxAgents": 4, "minFreeMemory": 2048}), encoding="utf-8")
    (cs.bin / "viewer.json").write_text(json.dumps({"data": {"viewer": {"login": "me", "pullRequests": {"nodes": [MY_PR]}}}}),
                                        encoding="utf-8")
    doc2 = json.loads(cs.grove("board", "--json").out)
    assert doc2["default_model"] == "sonnet" and doc2["my_prs"], doc2["my_prs_why"]
    cs.no_loadavg()  # as on Windows: no load average, so load.cpuPercent is null (test_load_cpu_percent)
    doc3 = json.loads(cs.grove("board", "--json").out)
    check_pinned("board", doc, doc2, doc3)


def test_board_json_local_shape(cs):
    """--local skips the network: no Jira, no gh."""
    board_world(cs)
    n_jira, n_gh = len(cs.jira_calls()), len(cs.gh_calls())
    doc = json.loads(cs.grove("board", "--json", "--local").out)
    assert len(cs.jira_calls()) == n_jira and len(cs.gh_calls()) == n_gh
    cs.no_loadavg()
    doc2 = json.loads(cs.grove("board", "--json", "--local").out)
    check_pinned("board-local", doc, doc2)


def test_load_cpu_percent(cs):
    """load.cpuPercent is the 1-minute load average as a whole percent of the
    cores where the OS has one (Linux, macOS, WSL), and null only where it has
    none (Windows), as it always has been (README: grove load)."""
    cs.add_repo("demo")
    load = json.loads(cs.grove("board", "--json", "--local").out)["load"]
    if hasattr(os, "getloadavg"):
        assert isinstance(load["cpuPercent"], int) and not isinstance(load["cpuPercent"], bool), load
    else:
        assert load["cpuPercent"] is None, load
    cs.no_loadavg()
    assert json.loads(cs.grove("board", "--json", "--local").out)["load"]["cpuPercent"] is None
    assert isinstance(load["cores"], int) and load["cores"] >= 1


def test_windows_load_with_no_load_average(cs):
    """The case PR #56's first Windows run failed on, forced on Linux: an OS
    with no load average (os.getloadavg gone, as on Windows). board --json
    (with and without --local) and grove load --json still meet the pinned
    shapes alone, with cpuPercent null and every other load field set, and
    grove load's text says the cores without a percent. A start still goes
    ahead (the load gate needs no load average)."""
    board_world(cs)
    cs.no_loadavg()
    full = json.loads(cs.grove("board", "--json").out)
    local = json.loads(cs.grove("board", "--json", "--local").out)
    check_pinned("board", full)
    check_pinned("board-local", local)
    for doc in (full["load"], local["load"], json.loads(cs.grove("load", "--json").out)):
        assert doc["cpuPercent"] is None, doc
        assert all(doc[k] is not None for k in ("freeMemoryMB", "totalMemoryMB", "cores", "room")), doc
    cpu = next(x for x in cs.grove("load").out.splitlines() if x.startswith("cpu"))
    assert cpu.split()[1:] == [str(local["load"]["cores"]), "cores"], cpu
    cs.grove("new-quick", "demo", "NoLoadavg")
    assert (cs.dev / "demo" / "quick-NoLoadavg").is_dir()


def test_info_json_shape(cs):
    cs.add_repo("demo")
    doc = json.loads(cs.grove("info", "--json").out)
    assert doc["version"] == 1 and doc["dev_root"] == str(cs.dev)
    # These keys and values stay; new keys (a new status role) may be added.
    jira = doc["jira"]
    assert (jira["site"], jira["cloudId"], jira["mcp"]) == ("jira.example.invalid", "00000000-0000-4000-8000-000000000000", "mcp__jira__")
    want = {"start": "In Progress", "review": "Awaiting Review", "done": "Done", "declined": "Declined"}
    assert {k: jira["statuses"].get(k) for k in want} == want, jira
    # Old enum values stay, new ones may appear (a new agent kind, a new tracker): pinned as lines, a superset check.
    check_lines("values", sorted([f"agent kind {a['kind']}" for a in doc["features"]["agents"]["kinds"]]
                                 + [f"tracker {t}" for t in doc["features"]["trackers"]]))
    check_pinned("info", doc)


def test_tickets_and_policy_json_free_outputs_stay_text(cs):
    """grove tickets is git worktree list per repo: a path, a sha, [branch]."""
    cs.add_repo("demo")
    cs.grove("new-quick", "demo", "A")
    rows = [x.rsplit(None, 2) for x in cs.grove("tickets").out.splitlines() if not x.startswith("==")]
    assert all(len(r) == 3 and r[2].startswith("[") for r in rows), rows


def test_every_command_and_flag_is_kept(cs):
    """Every command and flag today's grove takes (info --json's "commands",
    which the bridge reads) is still taken."""
    doc = json.loads(cs.grove("info", "--json").out)
    have = []
    for entry in doc["commands"]:
        cmd, *flags = entry.split()
        have += [cmd] + [f"{cmd} {f}" for f in flags]
    check_lines("commands", have)
    # And argparse still accepts each, help and all.
    for entry in doc["commands"]:
        cmd = entry.split()[0]
        r = cs.grove(cmd, "--help", ok=None)
        assert r.code == 0, (cmd, r)
        for flag in entry.split()[1:]:
            assert flag in r.out, (cmd, flag)
