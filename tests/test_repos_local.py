"""repos.local.json as this environment's repo list: a repo only there is used,
it layers over repos.json, config.json's old full entries still work and move
there, a missing one is seeded from repos.example.json, and a developer's two
environments resolve the same repos and policies once repos.json is empty."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import PACK
from test_board import grove_mod  # noqa: F401 (fixture)
from test_info import with_setup_files


def write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def policy_rows(sb) -> dict[str, list[str]]:
    """grove policy's first table: REPO -> [FROM, SCOPE, TRACKER, DEFAULT, DIRECTPUSH] (AUTOREVIEW left out)."""
    table = sb.grove("policy").out.split("\n\n")[0]
    return {line.split()[0]: line.split()[1:6] for line in table.splitlines()[1:] if line.strip()}


def make_local(sb) -> list[dict]:
    """Move every repos.json entry the sandbox made into repos.local.json."""
    entries, sb.repos = sb.repos, []
    sb.save_repos()
    write(sb.tool / "repos.local.json", {"repos": entries})
    return entries


def test_a_repo_only_in_repos_local_json_is_used(sb):
    sb.add_repo("mine", tracker=None, defaultChange="quick", directPush=True)
    make_local(sb)
    assert read(sb.tool / "repos.json") == {"repos": []}
    assert policy_rows(sb)["mine"] == ["repos.local.json", "work", "none", "quick", "true"]
    sb.grove("new-quick", "mine", "One")
    assert (sb.dev / "mine" / "quick-One").is_dir()
    assert "[quick-One]" in sb.grove("tickets", "mine").out


def test_repos_local_json_layers_over_repos_json_and_adds_its_own(sb):
    sb.add_repo("mine", tracker={"type": "github", "repo": "me/mine"}, clone=False)
    own = make_local(sb)
    sb.add_repo("demo", clone=False)
    write(sb.tool / "repos.local.json", {"repos": [{"name": "demo", "directPush": True}, *own]})
    rows = policy_rows(sb)
    assert list(rows) == ["demo", "mine"]  # repos.json's first, then repos.local.json's own
    assert rows["demo"] == ["repos.json+local", "work", "jira:PROJ", "ticket", "true"]
    assert rows["mine"] == ["repos.local.json", "work", "github:me/mine", "ticket", "false"]
    assert "directPush true (repos.json: false)" in sb.grove("policy", "demo").out


def test_old_config_json_entries_still_work_and_init_local_moves_them(sb, repo):
    write(sb.tool / "config.json", {"worktree": {"demo": {"python": "none"}}, "repos": [
        "demo",
        {"name": "mine", "url": "https://example.invalid/mine.git", "tracker": None, "defaultChange": "quick"},
        {"name": "gone", "url": "https://example.invalid/gone.git", "off": True},
        {"name": "demo", "url": "https://example.invalid/shadow.git"}]})
    r = sb.grove("policy")
    rows = {line.split()[0]: line.split()[1:6] for line in r.out.split("\n\n")[0].splitlines()[1:]}
    assert rows["mine"] == ["config.json", "work", "none", "quick", "false"]
    assert rows["demo"][0] == "repos.json"
    assert "grove policy --init-local moves them" in r.err and "demo has an entry in" in r.err

    r = sb.grove("policy", "--init-local")
    assert "mine: moved from config.json" in r.out and "gone: moved" in r.out and "off: left out" in r.out
    assert read(sb.tool / "repos.local.json")["repos"] == [
        {"name": "mine", "url": "https://example.invalid/mine.git", "tracker": None, "defaultChange": "quick"},
        {"name": "gone", "url": "https://example.invalid/gone.git"}]
    assert read(sb.tool / "config.json") == {"worktree": {"demo": {"python": "none"}}, "repos": ["demo", "mine"]}
    r = sb.grove("policy")
    assert "--init-local" not in r.err
    rows = {line.split()[0]: line.split()[1:6] for line in r.out.split("\n\n")[0].splitlines()[1:]}
    assert rows["mine"] == ["repos.local.json", "work", "none", "quick", "false"]
    assert "is up to date" in sb.grove("policy", "--init-local").out


def test_a_missing_repos_local_json_is_seeded_from_the_example(sb, repo):
    sb.add_repo("other", clone=False, directPush=True)
    example = sb.repos[:]  # demo and other
    sb.repos = sb.repos[:1]  # repos.json keeps demo
    sb.save_repos()
    write(sb.tool / "repos.example.json", {"repos": example})
    r = sb.grove("policy")
    assert "from repos.example.json (other)" in r.err
    assert read(sb.tool / "repos.local.json")["repos"] == example[1:]  # demo applies from repos.json: no copy
    rows = {line.split()[0]: line.split()[1:6] for line in r.out.split("\n\n")[0].splitlines()[1:]}
    assert rows == {"demo": ["repos.json", "work", "jira:PROJ", "ticket", "false"],
                    "other": ["repos.local.json", "work", "jira:PROJ", "ticket", "true"]}

    # Once repos.local.json exists the example sets nothing: a repo taken out stays out.
    write(sb.tool / "repos.local.json", {"repos": []})
    assert list(policy_rows(sb)) == ["demo"]


def test_init_local_fills_in_what_repos_json_used_to_give(sb):
    """a developer's team-pack entry had no directPush: repos.json gave it true.
    With repos.json empty it would be false; --init-local fills it in from the
    example, in the example's key order."""
    sb.add_repo("devsetup", clone=False, tracker=None, defaultChange="quick", directPush=True)
    example = make_local(sb)
    write(sb.tool / "repos.example.json", {"repos": example})
    partial = {k: v for k, v in example[0].items() if k != "directPush"}
    write(sb.tool / "repos.local.json", {"repos": [partial]})
    r = sb.grove("policy")
    assert policy_rows(sb)["devsetup"][-1] == "false"
    assert "devsetup has no directPush" in r.err and "--init-local fills" in r.err
    assert "filled in \"directPush\": true" in sb.grove("policy", "--init-local").out
    assert read(sb.tool / "repos.local.json")["repos"] == example
    r = sb.grove("policy")
    assert "has no" not in r.err and policy_rows(sb)["devsetup"][-1] == "true"


def test_add_repo_writes_repos_local_json(sb, repo):
    write(sb.tool / "config.json", {"repos": ["demo"]})
    sb.add_repo("mine", clone=False)
    sb.repos.pop()
    sb.save_repos()
    sb.grove("add-repo", "mine", str(sb.origin / "mine.git"), "--no-tracker", "--direct-push")
    assert read(sb.tool / "repos.local.json")["repos"] == [
        {"name": "mine", "url": str(sb.origin / "mine.git"), "scope": "work", "tracker": None, "defaultChange": "quick", "directPush": True,
        "autoReview": False}]
    assert read(sb.tool / "config.json") == {"repos": ["demo", "mine"]}
    assert read(sb.tool / "repos.json")["repos"] == sb.repos
    assert policy_rows(sb)["mine"] == ["repos.local.json", "work", "none", "quick", "true"]


def test_the_committed_example_is_valid(grove_mod):
    """repos.example.json loads with grove's own reader, one entry per repo, every
    key set and each policy value one grove policy --set would take; repos.json
    is empty."""
    g = grove_mod
    data = g.read_json(PACK / "repos.example.json")
    names = [r["name"] for r in data["repos"]]
    assert len(names) == len(set(n.lower() for n in names)) > 0
    for r in data["repos"]:
        assert set(r) == {"name", "url", *g.POLICY_KEYS}, r["name"]
        assert g.SHORT_RE.match(r["name"]) and r["url"].startswith("https://github.com/acme/")
        p = g.policy(r)
        assert g.parse_tracker(p["tracker"]) == g.entry_tracker(r)
        g.policy_fields([f"{k}={str(p[k]).lower() if k in g.BOOL_KEYS else p[k]}" for k in g.POLICY_KEYS])
        assert p["defaultChange"] == r["defaultChange"] and p["directPush"] is r["directPush"]
    assert g.read_json(PACK / "repos.json") == {"repos": []}


# --- a developer's two environments, before and after repos.json is emptied ---------

FIVE = [
    ("work-app", {"directPush": False}),
    ("workspace", {"directPush": True}),
    ("services", {"directPush": True}),
    ("team-pack", {"tracker": None, "defaultChange": "quick", "directPush": True}),
    ("reports", {"directPush": False}),
]


def five_repos(sb, on: list[str]) -> tuple[list[dict], Path]:
    """The five repos as repos.json had them (sandbox URLs), cloned where on,
    and the folder config.json and repos.local.json live in: team-pack's
    base clone, as on a real machine (gitignored there, as in the real repo)."""
    for name, pol in FIVE:
        files = {".gitignore": ".venv\n/config.json\n/repos.local.json\n"} if name == "team-pack" else None
        sb.add_repo(name, clone=name in on, files=files, **pol)
    return [dict(r) for r in sb.repos], sb.dev / "team-pack" / "main"


def outputs(sb) -> dict[str, str]:
    """What should not change: policy's values, which repos are on, the worktrees."""
    table = sb.grove("policy").out.split("\n\n")[0].splitlines()
    lines = sb.grove("setup", "status").out.splitlines()
    at = next(i for i, line in enumerate(lines) if "ONMACHINE" in line)  # the Repos table
    repos = [line for line in lines[at:lines.index("", at)] if line.split()[0] in ("STATE", "cloned", "missing", "not")]
    assert len(repos) == 1 + len(FIVE) + (1 if any("portal" in line for line in repos) else 0), "\n".join(repos)
    return {
        "policy": "\n".join(" ".join(line.split()[:1] + line.split()[2:]) for line in table),  # without FROM
        "repos": "\n".join(" ".join(line.split()[:2] + line.split()[3:]) for line in repos),  # without FROM
        "tickets": sb.grove("tickets").out,
        "board": sb.grove("board").out,
    }


def test_a_developers_windows_environment_keeps_its_repos_and_policies(sb):
    with_setup_files(sb)
    on = ["work-app", "workspace", "team-pack", "reports"]
    committed, home = five_repos(sb, on)
    sb.grove("new-quick", "team-pack", "Thing")
    # His repos.local.json: a copy of repos.json, devsetup without directPush, power-bi's set true.
    local = [dict(r) for r in committed]
    del local[3]["directPush"]
    local[4]["directPush"] = True
    write(home / "repos.local.json", {"repos": local})
    write(home / "config.json", {"repos": on})
    before = outputs(sb)
    assert "reports work jira:PROJ ticket true" in before["policy"]

    sb.repos = []
    sb.save_repos()
    write(sb.tool / "repos.example.json", {"repos": committed})
    r = sb.grove("policy", "--init-local")
    assert "team-pack: filled in \"directPush\": true" in r.out
    assert read(home / "config.json") == {"repos": on}
    assert outputs(sb) == before
    assert set(row[0] for row in policy_rows(sb).values()) == {"repos.local.json"}


def test_a_developers_wsl_environment_keeps_its_repos_and_policies(sb):
    with_setup_files(sb)
    committed, home = five_repos(sb, ["services", "team-pack"])
    portal = {"name": "portal", "url": "https://example.invalid/portal.git", "scope": "personal",
              "tracker": {"type": "github", "repo": "me/portal"}, "defaultChange": "ticket", "directPush": False}
    write(home / "config.json", {"repos": ["services", "team-pack", portal]})
    before = outputs(sb)

    sb.repos = []
    sb.save_repos()
    write(sb.tool / "repos.example.json", {"repos": committed})
    # The first command after the pull seeds repos.local.json; portal still works from config.json.
    assert "from repos.example.json" in sb.grove("policy").err
    assert outputs(sb) == before
    sb.grove("policy", "--init-local")
    assert read(home / "config.json") == {"repos": ["services", "team-pack", "portal"]}
    assert read(home / "repos.local.json")["repos"] == committed + [portal]
    assert outputs(sb) == before
