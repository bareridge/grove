"""The pack: where grove finds one environment's configuration (GROVE_PACK, the
path in ~/.grove/pack, else the nearest folder at or above grove.py with a
pack.json: a pack holding the engine as its grove/ submodule, or the checkout
grove.py runs from in the layout before the split), what pack.json sets over
the built-in defaults (its Jira among them, which grove policy, grove info and
the briefs carry to the skills), how setup takes the managed files from the
engine and the conventions from the pack, how grove keeps a pack's submodules
checked out, and that nothing in this repo names a team.

The sandbox (conftest) runs the fixture pack's pack.json (tests/pack, a made-up
team's) beside grove.py; the tests here that need the built-in defaults run
without one (the `pack` fixture, None)."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import CHECKOUT, PACK, until
from test_info import parse_table
from fake_board import fake_board_world
from test_board import fakes  # noqa: F401 (fixture)
from test_tui_actions import confirm, drive, herdr_env, pick, type_in, typed, write  # noqa: F401 (herdr_env: fixture)

# What the fixture pack's pack.json sets (tests/pack/pack.json).
TEAM = {"JIRA_SITE": "jira.example.invalid", "GITHUB_ORG": "acme",
        "tracker": {"type": "jira", "project": "PROJ"}, "defaultChange": "ticket", "PACK_REPO": "team-pack"}
TEAM_JIRA = {"site": "jira.example.invalid", "cloudId": "00000000-0000-4000-8000-000000000000", "mcp": "mcp__jira__",
             "statuses": {"start": "In Progress", "review": "Awaiting Review", "done": "Done", "declined": "Declined"}}
NEUTRAL_JIRA = {"site": None, "cloudId": None, "mcp": None,
                "statuses": {"start": "In Progress", "review": "In Review", "done": "Done", "declined": "Declined"}}


def load(sb, monkeypatch):
    """The sandbox's grove.py as a module, with the sandbox's environment (test_board's grove_mod)."""
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_pack_{id(sb)}_{len(sb.env)}", sb.tool / "grove.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def pack():
    """The sandbox pack's pack.json for grove_mod: None, none at all."""
    return None


@pytest.fixture
def grove_mod(sb, monkeypatch, pack):
    """test_board's grove_mod, with `pack` as the pack's pack.json."""
    if pack is None:
        (sb.tool / "pack.json").unlink()
    else:
        (sb.tool / "pack.json").write_text(json.dumps(pack), encoding="utf-8")
    return load(sb, monkeypatch)


def info(sb) -> dict:
    return json.loads(sb.grove("info", "--json").out)


def other_pack(sb, name="other-pack", repos=("elsewhere",)) -> Path:
    """A pack outside the sandbox's layout: a repos.json listing repos, no pack.json."""
    p = sb.root / name
    p.mkdir()
    (p / "repos.json").write_text(json.dumps({"repos": [{"name": r, "url": f"https://example.invalid/{r}.git"}
                                                         for r in repos]}), encoding="utf-8")
    return p


def policy_rows(sb) -> dict[str, list[str]]:
    table = sb.grove("policy").out.split("\n\n")[0]
    return {line.split()[0]: line.split()[1:6] for line in table.splitlines()[1:] if line.strip()}


# --- where the pack is ---------------------------------------------------------------

def test_without_a_setting_the_pack_is_where_grove_runs_from(sb, repo):
    doc = info(sb)
    assert (doc["pack"], doc["pack_path"]) == ("tool", str(sb.tool))
    assert "demo" in policy_rows(sb)


def test_grove_pack_names_the_pack(sb, repo):
    p = other_pack(sb)
    sb.env["GROVE_PACK"] = str(p)
    doc = info(sb)
    assert (doc["pack"], doc["pack_path"]) == ("other-pack", str(p))
    assert list(policy_rows(sb)) == ["elsewhere"]  # its repos.json, not the one beside grove.py
    assert policy_rows(sb)["elsewhere"][2:4] == ["none", "quick"]  # it has no pack.json: the built-in default policy
    sb.grove("policy", "elsewhere", "--set", "directPush=true")
    assert (p / "repos.local.json").is_file() and not (sb.tool / "repos.local.json").exists()


def test_the_pointer_file_names_the_pack_and_grove_pack_wins(sb, repo):
    p, q = other_pack(sb), other_pack(sb, "env-pack", ["fromenv"])
    pointer = sb.home / ".grove" / "pack"
    pointer.parent.mkdir()
    pointer.write_text(f"{p}\n", encoding="utf-8")
    assert info(sb)["pack_path"] == str(p)
    # A relative path is relative to ~/.grove; the first line that has one counts.
    pointer.write_text("\n" + os.path.relpath(p, pointer.parent) + "\n", encoding="utf-8")
    assert info(sb)["pack_path"] == str(p)
    sb.env["GROVE_PACK"] = str(q)
    assert info(sb)["pack_path"] == str(q)


def test_a_pack_that_is_not_a_folder_is_refused(sb, repo):
    sb.env["GROVE_PACK"] = str(sb.root / "missing")
    r = sb.grove("policy", ok=False)
    assert "GROVE_PACK names the pack" in r.err and "not a folder" in r.err
    sb.env["GROVE_PACK"] = str(sb.root)  # a folder, but no repos.json
    assert "has no repos.json" in sb.grove("policy", ok=False).err


def test_a_pack_in_the_dev_layout_keeps_its_config_in_the_base_clone(sb):
    """A pack that is a checkout of <dev>/<repo>/ has its repo by name and <dev>
    by place; a worktree of it reads its own files and main's config.json."""
    sb.env.pop("GROVE_DEV_ROOT")
    dev = sb.root / "elsewhere" / "dev"
    main, wt = dev / "team-pack" / "main", dev / "team-pack" / "quick-Try"
    sb.git("init", "-q", str(main), cwd=sb.root)
    for d in (main, wt):
        d.mkdir(exist_ok=True)
        (d / "repos.json").write_text(json.dumps({"repos": []}), encoding="utf-8")
    (wt / "repos.json").write_text(json.dumps({"repos": [{"name": "trying", "url": "https://example.invalid/t.git"}]}),
                                   encoding="utf-8")
    (main / "config.json").write_text(json.dumps({"name": "from main"}), encoding="utf-8")
    sb.env["GROVE_PACK"] = str(wt)
    doc = info(sb)
    assert (doc["pack"], doc["pack_path"], doc["dev_root"], doc["name"]) == ("team-pack", str(main), str(dev), "from main")
    assert list(policy_rows(sb)) == ["trying"]
    # The pack's own base clone takes no capture (test_setup_takes_the_engines_files_and_the_packs_conventions);
    # here, before the split, the engine and the pack are one folder, a base clone: refused as a whole.
    old_layout = dev / "team-pack" / "main"
    shutil.copy2(sb.tool / "grove.py", old_layout / "grove.py")
    r = run(sb, old_layout / "grove.py", "setup", "capture", ok=False, env={k: v for k, v in sb.env.items() if k != "GROVE_PACK"})
    assert "capture writes into the pack, here the base clone" in r.stderr


# --- pack.json over the built-in defaults ------------------------------------------------

@pytest.mark.parametrize("pack", [json.loads((PACK / "pack.json").read_text(encoding="utf-8"))])
def test_the_fixture_packs_pack_json_sets_a_teams_defaults(grove_mod):
    g = grove_mod
    assert (g.JIRA_SITE, g.GITHUB_ORG, g.PACK_REPO) == (TEAM["JIRA_SITE"], TEAM["GITHUB_ORG"], TEAM["PACK_REPO"])
    assert g.default_policy() == {"tracker": TEAM["tracker"], "defaultChange": TEAM["defaultChange"]}
    assert g.policy({"name": "x"})["tracker"] == "jira:PROJ" and g.policy({"name": "x"})["defaultChange"] == "ticket"
    assert g.entry_tracker(None) == {"type": "jira", "project": ""}
    assert g.jira_browse("PROJ-9") == "https://jira.example.invalid/browse/PROJ-9"
    assert g.default_url("x") == "https://github.com/acme/x.git"
    (q,) = g.ticket_questions("jira")
    assert q["ask"] == "Billing work?" and [o["value"] for o in q["options"]] == ["no", "yes"]
    assert g.ticket_questions("github") == []
    assert g.pack_logo_path() is None  # the sandbox has no logo.py: the plain header
    assert g.jira_details() == TEAM_JIRA and g.CLOSED_STATUSES == ("done", "declined")
    assert g.jira_mcp() == "the Jira MCP (its tools mcp__jira__*, cloudId 00000000-0000-4000-8000-000000000000)"
    assert not g.PACK_ERRORS


def test_without_pack_json_the_defaults_are_neutral(grove_mod, monkeypatch):
    g = grove_mod
    assert (g.JIRA_SITE, g.GITHUB_ORG, g.PACK_REPO) == ("", "", None)
    assert g.default_policy() == {"tracker": None, "defaultChange": "ticket"}
    p = g.policy({"name": "x"})
    assert (p["tracker"], p["defaultChange"], p["scope"]) == ("none", "quick", "work")
    assert g.policy({"name": "x", "tracker": {"type": "jira", "project": "OPS"}})["defaultChange"] == "ticket"
    assert g.entry_tracker(None) is None
    assert g.jira_browse("OPS-1") == "OPS-1" and g.default_url("x") == ""
    monkeypatch.setenv("JIRA_EMAIL", "me@example.invalid")
    monkeypatch.setenv("JIRA_API_TOKEN", "token")
    assert g.jira_headers() is None and "no Jira site" in g.jira_missing()
    assert g.ticket_questions("jira") == [] and g.pack_logo_path() is None
    assert g.jira_details() == NEUTRAL_JIRA and g.jira_mcp() == "the Jira MCP"
    assert not g.PACK_ERRORS


def test_without_pack_json_the_commands_say_nothing_of_a_team(sb, repo, monkeypatch):
    (sb.tool / "pack.json").unlink()
    assert "(default none)" in " ".join(sb.grove("add-repo", "--help").out.split())
    r = sb.grove("add-repo", "fresh", ok=False)
    assert "Give fresh's clone URL" in r.err
    assert policy_rows(sb)["demo"][2:4] == ["jira:PROJ", "ticket"]  # its entry names its tracker: the default does not apply
    r = sb.grove("policy", "demo", "--set", "directPush=true", "--share", ok=False)
    assert "names no \"repo\"" in r.err


def test_jira_site_variable_wins_over_pack_json(sb, monkeypatch):
    sb.env["JIRA_SITE"] = "jira.example.invalid"
    assert load(sb, monkeypatch).jira_browse("PROJ-1") == "https://jira.example.invalid/browse/PROJ-1"


@pytest.mark.parametrize("pack", [{"defaultPolicy": {"tracker": "github:me/x"}}, {"jiraSite": "x.example.invalid"},
                                  {"jira": "x.example.invalid"}, {"jira": {"site": "x", "project": "OPS"}},
                                  {"jira": {"cloudId": 5}}, {"jira": {"statuses": {"review": ""}}},
                                  {"jira": {"statuses": {"approve": "Approved"}}},
                                  {"newTicketQuestions": [{"ask": "Only one?", "options": [{"label": "Yes"}]}]},
                                  {"defaultPolicy": {"tracker": "jira:OPS", "defaultChange": "sometimes"}}])
def test_a_malformed_pack_json_is_refused(sb, repo, pack):
    (sb.tool / "pack.json").write_text(json.dumps(pack), encoding="utf-8")
    assert "pack.json" in sb.grove("policy", ok=False).err
    (sb.tool / "pack.json").write_text("{ not json", encoding="utf-8")
    assert "pack.json could not be read" in sb.grove("policy", ok=False).err


OPS = {"defaultPolicy": {"tracker": "jira:OPS", "defaultChange": "quick"}, "githubOrg": "acme",
       "jira": {"site": "ops.example.invalid", "mcp": "mcp__jira__", "statuses": {"review": "Code Review", "done": "Closed"}}}


@pytest.mark.parametrize("pack", [OPS])
def test_another_teams_pack(grove_mod):
    g = grove_mod
    assert g.policy({"name": "x"})["tracker"] == "jira:OPS" and g.policy({"name": "x"})["defaultChange"] == "quick"
    assert g.jira_browse("OPS-2") == "https://ops.example.invalid/browse/OPS-2"
    assert g.jira_details() == {"site": "ops.example.invalid", "cloudId": None, "mcp": "mcp__jira__",
                                "statuses": {"start": "In Progress", "review": "Code Review", "done": "Closed", "declined": "Declined"}}
    assert g.CLOSED_STATUSES == ("closed", "declined") and g.jira_mcp() == "the Jira MCP (its tools mcp__jira__*)"
    assert g.default_url("x") == "https://github.com/acme/x.git"


# --- grove tui's new-ticket questions ---------------------------------------------

QUESTION = {"ask": "Customer-facing?", "trackers": ["jira"], "instruction": "the support label when it is customer-facing",
            "options": [{"value": "no", "label": "No"},
                        {"value": "yes", "label": "Yes", "detail": "users will notice it", "brief": "Customer-facing: yes",
                         "confirm": "labelled support"}]}


def new_ticket(sb, g, fakes, monkeypatch, answer=None) -> tuple[str, str]:
    """grove tui's new ticket for demo (Jira), handed to the launcher: (confirmation, brief)."""
    fake_board_world(sb, g, fakes, monkeypatch)
    fakes.panes.append({"pane_id": "w8:p1", "workspace_id": "w8", "tab_id": "w8:t1", "agent": "claude",
                        "agent_status": "done", "cwd": str(sb.dev)})
    seen = {}

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "new-ticket")
        await type_in(app, pilot, "Export the deliveries")
        await write(app, pilot, "")
        if answer:
            await pick(app, pilot, answer)
        await pick(app, pilot, "main")
        await write(app, pilot, "")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: typed(fakes), "the launcher's brief")

    drive(g, [go])
    (_, text), = typed(fakes)
    return seen["confirm"], Path(text[len("Read your brief at "):-len(" and follow it.")]).read_text(encoding="utf-8")


@pytest.mark.parametrize("pack", [{"newTicketQuestions": [QUESTION]}])
def test_tui_asks_the_packs_new_ticket_questions(sb, grove_mod, fakes, herdr_env, monkeypatch):
    seen, brief = new_ticket(sb, grove_mod, fakes, monkeypatch, answer="yes")
    assert "a Task, assigned to you, labelled, labelled support)" in seen and "Jira PROJ" in seen
    assert "Customer-facing: yes\nKind: " in brief
    assert "a label in use, the support label when it is customer-facing, a short ADF description" in brief


def test_tui_asks_nothing_more_without_pack_json(sb, grove_mod, fakes, herdr_env, monkeypatch):
    seen, brief = new_ticket(sb, grove_mod, fakes, monkeypatch)
    assert "(a Task, assigned to you, labelled)" in seen
    assert "Summary: Export the deliveries\nKind: " in brief
    assert "a label in use, a short ADF description" in brief and "Billing" not in brief


# --- the pack's Jira, as grove shows it to the skills ----------------------------------------

def test_policy_and_info_show_the_packs_jira(sb, repo):
    out = sb.grove("policy", "demo").out
    assert 'Jira (the pack\'s pack.json, "jira")' in out
    assert "  site     jira.example.invalid\n  cloudId  00000000-0000-4000-8000-000000000000\n  MCP      mcp__jira__*" in out
    assert 'statuses start "In Progress", review "Awaiting Review", done "Done", declined "Declined"' in out
    assert info(sb)["jira"] == TEAM_JIRA


def test_policy_and_info_without_a_jira_in_the_pack(sb, repo):
    (sb.tool / "pack.json").unlink()
    out = sb.grove("policy", "demo").out  # demo's entry names Jira PROJ: the pack's Jira, neutral, is shown
    assert "site     none" in out and "cloudId  none" in out and "MCP      none named" in out
    assert 'review "In Review"' in out
    assert info(sb)["jira"] == NEUTRAL_JIRA


def test_policy_shows_no_jira_for_repos_without_one(sb):
    sb.add_repo("plain", tracker=None)
    assert "Jira (the pack's" not in sb.grove("policy", "plain").out


def test_a_protected_repo_never_skips_review(sb):
    sb.add_repo("ws", directPush=True)
    sb.grove("new-quick", "ws", "Tweak")
    sb.commit(sb.dev / "ws" / "quick-Tweak", {"a.txt": "a\n"})
    sb.grove("policy", "ws", "--set", "protected=true")
    row = next(line.split() for line in sb.grove("policy", "ws").out.splitlines() if line.startswith("ws "))
    assert row[5:7] == ["true", "true"]  # DIRECTPUSH, PROTECTED
    assert "ws is protected: review is never skipped" in sb.grove("publish", "ws", "quick-Tweak", ok=False).err
    sb.grove("policy", "ws", "--set", "protected=false")
    sb.grove("publish", "ws", "quick-Tweak")


def test_the_example_protects_what_never_skips_review(grove_mod):
    example = {r["name"]: r for r in grove_mod.read_json(PACK / "repos.example.json")["repos"]}
    assert [n for n, r in example.items() if r["protected"]] == ["work-app"]


# --- the briefs grove writes take the pack's Jira ----------------------------------------------

def briefs(g) -> tuple[str, str]:
    """A no-code ticket's brief and an epic step's, neither ticket moved by grove."""
    jira = {"type": "jira", "project": "OPS"}
    no_code = g.no_code_brief("ws", "OPS-1", "OPS-1-Dns", "tickets/OPS-1-Dns", jira, moved=False, direct=False)
    step = g.step_brief("ws", {"key": "OPS-10", "summary": "Big"}, {"key": "OPS-11"}, "OPS-9-Branch", [], "OPS-10", moved=False)
    return no_code, step


def test_briefs_without_a_jira_in_the_pack(grove_mod):
    for b in briefs(grove_mod):
        assert "move OPS-1" in b or "move OPS-11" in b
        assert "to In Progress through the Jira MCP (grove did not move it)" in b
        assert "mcp__" not in b and "cloudId" not in b
    assert "comments on the ticket (addOrEditJiraIssueComment, through the Jira MCP)" in briefs(grove_mod)[0]


@pytest.mark.parametrize("pack", [{**OPS, "jira": {**OPS["jira"], "cloudId": "c-1", "statuses": {"start": "Doing"}}}])
def test_briefs_with_the_packs_jira(grove_mod):
    no_code, step = briefs(grove_mod)
    mcp = "the Jira MCP (its tools mcp__jira__*, cloudId c-1)"
    assert f"First: move OPS-1 to Doing through {mcp} (grove did not move it)" in no_code
    assert f"comments on the ticket (addOrEditJiraIssueComment, through {mcp})" in no_code
    assert f"First: move OPS-11 to Doing through {mcp} (grove did not move it)" in step


# --- no team anywhere in this repo ---------------------------------------------------

# Every file in the engine's repo: the code, the skills, the generic practice
# text, the docs, the example pack and the tests' fixture pack (made-up names).
# A team's names, sites, keys and Jira live in its own pack, never here.
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "build", "node_modules"}
TEXT = {".py", ".md", ".json", ".toml", ".yml", ".yaml", ".ps1", ".sh", ".conf", ".txt", ""}  # not uv.lock: generated, its hashes hold any digits


def repo_files() -> list[str]:
    out = []
    for path in CHECKOUT.rglob("*"):
        rel = path.relative_to(CHECKOUT)
        if (path.is_file() and not any(part in SKIP_DIRS or part.endswith(".egg-info") for part in rel.parts)
                and (path.suffix in TEXT or path.name.startswith(".git"))):
            out.append(rel.as_posix())
    return sorted(out)


# Public repo hygiene check: catch real tokens/keys, Jira cloud domains, real
# tailnets, and non-example email addresses before anything ships.
PRIVATE_OR_SECRET = re.compile("|".join([  # hygiene-pattern
    r"ghp_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"sk-ant-[A-Za-z0-9_-]{20,}",  # hygiene-pattern
    r"ATATT[A-Za-z0-9_-]{20,}", r"AKIA[0-9A-Z]{16}", r"AIza[0-9A-Za-z_-]{35}",  # hygiene-pattern
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",  # hygiene-pattern
    r"atlassian\.net", r"tail[0-9a-f]{5,}",  # hygiene-pattern
    r"[A-Za-z0-9._%+-]+@(?!example\.(?:com|invalid)\b|users\.noreply\.github\.com\b|noreply@)[A-Za-z0-9.-]+\.[A-Za-z]{2,}",  # hygiene-pattern
]))
HYGIENE_ALLOWED = ("hygiene-pattern", "example.com", "example.invalid")


@pytest.mark.parametrize("name", repo_files())
def test_no_private_identifiers_or_secrets(name):
    found = [f"{name}:{n}: {line.strip()}"
             for n, line in enumerate((CHECKOUT / name).read_text(encoding="utf-8", errors="replace").splitlines(), 1)
             if PRIVATE_OR_SECRET.search(line) and not any(a in line for a in HYGIENE_ALLOWED)]
    assert not found, "\n".join(found)


def test_the_scan_covers_the_repo():
    files = repo_files()
    for must in ("grove.py", "grove_tui.py", "README.md", "docs/WORKFLOW.md", "dev/CLAUDE.md", "desk/CLAUDE.md",
                 "claude/skills/start-ticket/SKILL.md", "examples/pack/pack.json", "examples/pack/README.md",
                 "tests/pack/pack.json", "tests/test_epic.py", ".github/workflows/test.yml", "pyproject.toml"):
        assert must in files, must
    # A pack's own files are not the engine's.
    assert not any(f in files for f in ("pack.json", "repos.json", "repos.example.json", "grove_logo.py"))
    assert not any(f.startswith(("profiles/", "tasks/", "docs/logo/")) for f in files)


SKILLS = sorted(p.relative_to(CHECKOUT).as_posix() for p in (CHECKOUT / "claude" / "skills").glob("*/SKILL.md"))
# A status by its name: the skills say it by its role (the start, review, done or declined status).
STATUS_NAME = re.compile(r"In Progress|In Review|Waiting on|\bto Done\b|-> Done|\bDeclined\b|`Done`")


@pytest.mark.parametrize("name", SKILLS)
def test_a_skill_reads_its_jira_from_grove(name):
    text = (CHECKOUT / name).read_text(encoding="utf-8")
    assert not STATUS_NAME.search(text), STATUS_NAME.search(text).group(0)
    if "transitionJiraIssue" in text or "getJiraIssue" in text:  # it reaches Jira: through what grove names
        assert "`grove policy <repo>`" in text and "Jira MCP" in text, name


def test_dev_claude_md_takes_the_packs_conventions():
    """The engine's dev/CLAUDE.md is the practice; a pack's dev/conventions.md
    (its repos, Jira and Confluence conventions) goes in at its include line.
    The example pack and the fixture pack each have one."""
    dev = (CHECKOUT / "dev" / "CLAUDE.md").read_text(encoding="utf-8")
    assert dev.count("<!-- grove: include dev/conventions.md -->") == 1 and "## Jira conventions" not in dev
    for pack in (PACK, CHECKOUT / "examples" / "pack"):
        assert (pack / "dev" / "conventions.md").read_text(encoding="utf-8").strip(), pack


# --- the engine as a pack's grove/ submodule ----------------------------------------------

def engine_copy(dst: Path) -> Path:
    """This checkout's engine files (grove.py, the managed files) copied to dst."""
    dst.mkdir(parents=True, exist_ok=True)
    for f in ("grove.py", "grove_update.py", "grove_fs.py", "grove_profiles.py", "pyproject.toml", ".gitignore"):
        shutil.copy2(CHECKOUT / f, dst / f)
    for d in ("dev", "desk", "claude"):
        shutil.copytree(CHECKOUT / d, dst / d)
    return dst


def pack_copy(dst: Path) -> Path:
    """The fixture pack copied to dst, its repos.json listing the sandbox's repos."""
    shutil.copytree(PACK, dst, dirs_exist_ok=True)
    return dst


def run(sb, script: Path, *args: str, ok: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run([sys.executable, str(script), *args], cwd=sb.root, env=env or sb.env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    assert (r.returncode == 0) is ok, r.stdout + r.stderr
    return r


def test_the_engine_finds_the_pack_above_it(sb, repo):
    """<pack>/grove/grove.py, with nothing set, reads <pack>/pack.json and its
    repos.json; GROVE_PACK still wins."""
    pack = pack_copy(sb.root / "team-pack")
    (pack / "repos.json").write_text(json.dumps({"repos": sb.repos}), encoding="utf-8")
    engine = engine_copy(pack / "grove")
    doc = json.loads(run(sb, engine / "grove.py", "info", "--json").stdout)
    assert (doc["pack"], doc["pack_path"], doc["jira"]) == ("team-pack", str(pack), TEAM_JIRA)
    assert "demo" in run(sb, engine / "grove.py", "policy").stdout
    other = other_pack(sb)
    doc = json.loads(run(sb, engine / "grove.py", "info", "--json", env={**sb.env, "GROVE_PACK": str(other)}).stdout)
    assert doc["pack_path"] == str(other)


def test_an_engine_with_no_pack_says_how_to_name_one(sb):
    """A bare checkout of the engine, no pack above it and none named: a clear refusal."""
    engine = engine_copy(sb.root / "engine")
    r = run(sb, engine / "grove.py", "policy", ok=False)
    assert "grove found no pack" in r.stderr and "GROVE_PACK=<pack folder>" in r.stderr
    assert str(sb.home / ".grove" / "pack") in r.stderr and "examples/pack" in r.stderr
    (sb.root / "engine" / "pack.json").write_text("{}", encoding="utf-8")  # a pack.json, but no repos.json
    assert "has a pack.json but no repos.json" in run(sb, engine / "grove.py", "policy", ok=False).stderr


def submodule_world(sb) -> tuple[Path, Path]:
    """<dev>/team-pack/main: a pack repo (the fixture pack, listing the
    sandbox's repos) whose grove/ is the engine, a submodule of the origin
    "engine" pinned at its one commit; dev/ and claude/ come from the engine
    only. Returns (the pack's base clone, its grove/)."""
    with open(sb.gitconfig, "a", encoding="utf-8") as f:
        f.write('[protocol "file"]\n\tallow = always\n')  # a submodule from a local path, as a test's origin is
    engine_base = sb.add_repo("engine")
    engine_copy(engine_base)
    sb.git("add", "-A", cwd=engine_base)
    sb.git("commit", "-q", "-m", "the engine", cwd=engine_base)
    sb.git("push", "-q", "origin", "main", cwd=engine_base)
    pack = sb.add_repo("team-pack", tracker=None, defaultChange="quick")
    pack_copy(pack)
    (pack / ".gitignore").write_text(".venv\n/config.json\n/repos.local.json\n", encoding="utf-8")
    (pack / "repos.json").write_text(json.dumps({"repos": sb.repos}), encoding="utf-8")
    sb.git("submodule", "add", "-q", str(sb.origin / "engine.git"), "grove", cwd=pack)
    sb.git("add", "-A", cwd=pack)
    sb.git("commit", "-q", "-m", "the pack, the engine as grove/", cwd=pack)
    sb.git("push", "-q", "origin", "main", cwd=pack)
    sb.env.pop("GROVE_DEV_ROOT")  # <dev> is the folder holding the pack's repo
    return pack, pack / "grove"


def test_setup_takes_the_engines_files_and_the_packs_conventions(sb):
    """Run as the pack's submodule, setup installs the engine's dev/CLAUDE.md
    with the pack's conventions at its include line: the same file the layout
    before the split installs. capture refuses to write into the submodule."""
    pack, engine = submodule_world(sb)
    out = run(sb, engine / "grove.py", "setup", "status").stdout
    assert f"engine: {engine}; the pack's parts: {pack}" in out
    assert "dev/CLAUDE.md is installed with dev/conventions.md (the pack's) in place of its include line" in out
    run(sb, engine / "grove.py", "setup", "install")
    installed = (sb.dev / "CLAUDE.md").read_bytes()
    template = (CHECKOUT / "dev" / "CLAUDE.md").read_bytes().replace(b"\r", b"")
    part = (PACK / "dev" / "conventions.md").read_bytes().replace(b"\r", b"")
    assert installed == template.replace(b"<!-- grove: include dev/conventions.md -->\n", part)
    assert (sb.home / ".claude" / "skills" / "start-ticket" / "SKILL.md").read_bytes() == \
        (CHECKOUT / "claude" / "skills" / "start-ticket" / "SKILL.md").read_bytes().replace(b"\r", b"")
    assert sb.git("config", "--global", "--get", "submodule.recurse", cwd=sb.root) == "true"
    out = run(sb, engine / "grove.py", "setup", "status").stdout
    assert "missing" not in out.split("Global git config")[0] and "edited" not in out.split("Global git config")[0]
    r = run(sb, engine / "grove.py", "setup", "capture", ok=False)
    assert "the pack's submodule, which is never edited" in r.stderr

    # A worktree of the engine's repo, with GROVE_PACK naming the pack, captures an edit to the practice into the engine.
    wt = sb.dev / "engine" / "quick-Practice"
    sb.git("worktree", "add", "-q", "-b", "quick-Practice", str(wt), "main", cwd=sb.dev / "engine" / "main")
    live = sb.dev / "CLAUDE.md"
    live.write_bytes(live.read_bytes().replace(b"## Rules\n", b"## Rules\n- A rule of the practice.\n"))
    env = {**sb.env, "GROVE_PACK": str(pack)}
    out = run(sb, wt / "grove.py", "setup", "capture", env=env).stdout
    assert "updated    dev/CLAUDE.md" in out
    assert b"- A rule of the practice.\n" in (wt / "dev" / "CLAUDE.md").read_bytes().replace(b"\r", b"")
    assert (pack / "dev" / "conventions.md").read_bytes() == (PACK / "dev" / "conventions.md").read_bytes()
    # An edit to the conventions goes into the pack: refused while that is its base clone, nothing written.
    live.write_bytes(live.read_bytes().replace(b"- Space **PROJ**", b"- Space **PROJ**, always"))
    r = run(sb, wt / "grove.py", "setup", "capture", env=env, ok=False)
    assert "capture writes into the pack, here the base clone" in r.stderr and "Nothing was captured" in r.stderr
    assert b"always" not in (pack / "dev" / "conventions.md").read_bytes()


def test_a_worktree_of_a_repo_with_submodules_has_them_checked_out(sb):
    """new-quick (as new-ticket and new-review) runs git submodule update --init
    in the new worktree: the pack's grove/ is there, at the pinned commit."""
    pack, _ = submodule_world(sb)
    sb.env["GROVE_DEV_ROOT"] = str(sb.dev)
    r = sb.grove("new-quick", "team-pack", "Pin")
    wt = sb.dev / "team-pack" / "quick-Pin"
    assert "git submodule update --init" in r.out
    assert (wt / "grove" / "grove.py").is_file()
    assert sb.git("rev-parse", "HEAD", cwd=wt / "grove") == sb.git("rev-parse", "HEAD:grove", cwd=wt)


def test_setup_status_flags_a_submodule_off_its_pin(sb):
    """The pack's grove/ moved off the pinned commit, edited, or with a commit
    pushed nowhere: setup status says so, and what to do."""
    pack, engine = submodule_world(sb)

    def states() -> str:
        """The STATE of the pack's grove/ in setup status's Pack submodules table."""
        out = run(sb, engine / "grove.py", "setup", "status").stdout
        return parse_table(out, "STATE", "SUBMODULE", "PINNED", "CHECKOUT")[str(engine)]["STATE"]

    assert states() == "same"
    (engine / "grove.py").write_text((engine / "grove.py").read_text(encoding="utf-8") + "\n# an edit\n", encoding="utf-8")
    assert states() == "dirty" and "move the change there" in run(sb, engine / "grove.py", "setup", "status").stdout
    sb.git("commit", "-q", "-am", "edited in the pack's submodule", cwd=engine)
    assert states() == "moved, unpushed"


def test_info_and_setup_status_warn_when_the_engine_drifts_from_the_pin(sb):
    """The running engine is not the commit the pack records, or its folder has
    edits: grove info and setup status warn, and say what to do. On the pin,
    nothing is said."""
    pack, engine = submodule_world(sb)
    script = engine / "grove.py"
    for cmd in (("info",), ("setup", "status")):
        r = run(sb, script, *cmd)
        assert "but the pack pins" not in r.stdout + r.stderr and "uncommitted changes" not in r.stdout + r.stderr
    pinned = sb.git("rev-parse", "HEAD", cwd=engine)
    (engine / "NOTES.txt").write_text("x\n", encoding="utf-8")
    sb.git("add", "NOTES.txt", cwd=engine)
    sb.git("commit", "-q", "-m", "moves the engine off the pin", cwd=engine)
    moved = sb.git("rev-parse", "HEAD", cwd=engine)
    for cmd in (("info",), ("setup", "status")):
        r = run(sb, script, *cmd)
        out = r.stdout + r.stderr
        assert f"engine: {moved[:7]}, but the pack pins {pinned[:7]}" in out and "check out the pinned commit" in out
    (engine / "grove.py").write_text((engine / "grove.py").read_text(encoding="utf-8") + "\n# an edit\n", encoding="utf-8")
    assert "uncommitted changes" in run(sb, script, "info").stderr + run(sb, script, "info").stdout


def test_no_drift_warning_outside_a_pack(sb, repo):
    """Run from a plain checkout (the layout before the split), nothing is pinned, so nothing is said."""
    out = sb.grove("info")
    assert "but the pack pins" not in out.out + out.err


def test_constraints_txt_matches_the_lock():
    """constraints.txt is what uv.lock exports (uv export --no-hashes --no-dev --no-emit-project);
    the install steps use it, so a change to the lock needs it regenerated."""
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv is not installed")
    r = subprocess.run([uv, "export", "--frozen", "--no-hashes", "--no-dev", "--no-emit-project", "-q"], cwd=CHECKOUT,
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    def body(text: str) -> str:  # the header names the command line it was made with
        return "\n".join(x for x in text.replace("\r\n", "\n").splitlines() if not x.startswith("#    uv export"))

    have = (CHECKOUT / "constraints.txt").read_text(encoding="utf-8")
    assert body(have) == body(r.stdout), \
        "constraints.txt is out of date: uv export --no-hashes --no-dev --no-emit-project -o constraints.txt"


def test_the_dependency_pin_warning(sb, repo, monkeypatch):
    """dependency_drift: quiet when the installed version is the pinned one or
    either is unknown; otherwise the versions and the reinstall command with
    the constraints file. grove info shows both versions."""
    import importlib.metadata
    import importlib.util
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_pin_{id(sb)}", sb.tool / "grove.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    pins = sb.root / "constraints.txt"
    monkeypatch.setattr(g, "CONSTRAINTS_FILE", pins)
    installed = {"v": "8.2.8"}

    def fake_version(name):
        if installed["v"] is None:
            raise importlib.metadata.PackageNotFoundError(name)
        return installed["v"]

    monkeypatch.setattr(importlib.metadata, "version", fake_version)
    assert g.dependency_drift() == ("8.2.8", "", "")  # no constraints file: nothing to compare
    pins.write_text("# header\ncolorama==0.4.6\ntextual==8.2.8\n    # via grove\n", encoding="utf-8")
    assert g.dependency_drift() == ("8.2.8", "8.2.8", "")
    installed["v"] = "9.0.0"
    have, want, warning = g.dependency_drift()
    assert (have, want) == ("9.0.0", "8.2.8")
    assert "textual 9.0.0 is installed, but constraints.txt pins 8.2.8" in warning
    assert "--reinstall" in warning and "--constraints" in warning
    installed["v"] = None  # not installed: nothing to say
    assert g.dependency_drift() == ("", "8.2.8", "")


def test_the_install_steps_use_the_constraints():
    readme = (CHECKOUT / "README.md").read_text(encoding="utf-8")
    assert "--constraints" in readme and "constraints.txt" in readme


def test_the_example_pack_is_valid(sb):
    """examples/pack, which a new pack starts from, is one grove reads with no
    error: info and policy work with GROVE_PACK naming a copy of it (CI also
    runs them on the folder itself)."""
    example = sb.root / "example-pack"
    shutil.copytree(CHECKOUT / "examples" / "pack", example)
    sb.env["GROVE_PACK"] = str(example)
    doc = info(sb)
    assert doc["pack_path"] == str(example) and doc["jira"]["site"] == "jira.example.com"
    rows = policy_rows(sb)
    assert set(rows) == {"my-app", "my-pack"} and rows["my-pack"][2:4] == ["none", "quick"]
    assert json.loads((example / "pack.json").read_text(encoding="utf-8"))["repo"] == "my-pack"
