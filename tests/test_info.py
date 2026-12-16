"""The read-mostly commands: --help, policy, tickets and setup. setup runs
against the sandbox's HOME and git config only.

What still differs by platform is asserted in one place, PLATFORM below: only
git's core.autocrlf, which grove.py's git_config_wanted keeps per OS on purpose
(it says why). Everything else these tests check is the same on every OS.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import CHECKOUT, PACK

WINDOWS = os.name == "nt"
PLATFORM = {"autocrlf": "true" if WINDOWS else "input"}
SKILLS = ("start-ticket", "finish-ticket", "remove", "remove-ticket", "start-review", "remove-review", "review-pr")


def test_help(sb):
    for args in (["--help"], []):
        r = sb.grove(*args)
        for cmd in ("new-ticket", "new-quick", "remove", "remove-ticket", "new-review", "policy", "setup"):
            assert cmd in r.out
    assert "remove-review" in sb.grove("remove-review", "--help").out
    assert "_reap" not in sb.grove("--help").out


def test_help_through_the_installed_command():
    exe = shutil.which("grove", path=str(Path(sys.executable).parent))
    assert exe, "uv run should have installed the grove command into the project venv"
    r = subprocess.run([exe, "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and "new-quick" in r.stdout and "usage: grove" in r.stdout


def test_policy_reads_repos_json_overrides_and_config(sb, repo):
    sb.add_repo("tool", tracker=None, defaultChange="quick")
    (sb.tool / "repos.local.json").write_text(json.dumps({"repos": [{"name": "demo", "directPush": True}]}), encoding="utf-8")
    (sb.tool / "config.json").write_text(json.dumps({"repos": [
        "demo", "tool",
        {"name": "mine", "url": "https://example.invalid/mine.git", "tracker": {"type": "github", "repo": "me/mine"}}]}),
        encoding="utf-8")
    table = sb.grove("policy").out.split("\n\n")[0]  # the worktree setup follows, after a blank line
    rows = {line.split()[0]: line.split()[:6] for line in table.splitlines() if line.strip()}
    assert rows["demo"][1:] == ["repos.json+local", "work", "jira:PROJ", "ticket", "true"]
    assert rows["tool"][1:] == ["repos.json", "work", "none", "quick", "false"]
    assert rows["mine"][1:] == ["config.json", "work", "github:me/mine", "ticket", "false"]
    assert "directPush true (repos.json: false)" in sb.grove("policy", "demo").out
    assert "neither" in sb.grove("policy", "nope", ok=False).err


def test_policy_init_local_copies_no_repos_json_entry(sb, repo):
    """A repos.json repo applies anyway, so --init-local copies none of them
    (a copy would pin its values); run again, it changes nothing."""
    sb.grove("policy", "--init-local")
    local = json.loads((sb.tool / "repos.local.json").read_text(encoding="utf-8"))
    assert local["repos"] == []
    assert "is up to date" in sb.grove("policy", "--init-local").out


def test_tickets_lists_worktrees(sb, repo):
    sb.add_repo("other")
    out = sb.grove("new-quick", "demo", "One").out
    # The path on a line of its own, then what to do there: no shell-specific cd line.
    assert f"  {sb.dev / 'demo' / 'quick-One'}\n" in out and "run claude there" in out
    assert not any(line.strip().startswith("cd ") or "&& claude" in line for line in out.splitlines())
    sb.grove("new-ticket", "other", "PROJ-5", "Two", "--no-jira")
    out = sb.grove("tickets").out
    assert "== demo" in out and "== other" in out
    assert "[quick-One]" in out and "[PROJ-5-Two]" in out
    assert "PROJ-5-Two" not in sb.grove("tickets", "demo").out


def with_setup_files(sb) -> None:
    """setup's sources, copied beside the sandbox's grove.py: the engine's dev/,
    desk/ and claude/, and the fixture pack's dev/conventions.md (the part
    dev/CLAUDE.md includes)."""
    shutil.copytree(CHECKOUT / "dev", sb.tool / "dev")
    shutil.copytree(CHECKOUT / "desk", sb.tool / "desk")
    shutil.copytree(CHECKOUT / "claude", sb.tool / "claude")
    shutil.copy2(PACK / "dev" / "conventions.md", sb.tool / "dev" / "conventions.md")


def assembled_claude_md(sb) -> bytes:
    """<dev>/CLAUDE.md as install writes it: dev/CLAUDE.md with its include line
    replaced by dev/conventions.md's text, LF (a Windows checkout's CRLF is not kept)."""
    template = (sb.tool / "dev" / "CLAUDE.md").read_bytes().replace(b"\r", b"")
    part = (sb.tool / "dev" / "conventions.md").read_bytes().replace(b"\r", b"")
    marker = b"<!-- grove: include dev/conventions.md -->\n"
    assert template.count(marker) == 1
    return template.replace(marker, part)


def parse_table(out: str, *headers: str) -> dict[str, dict[str, str]]:
    """The rows of the table in out whose header line is headers, cut at the
    headers' columns (a value may hold spaces), keyed by the second column."""
    lines = out.splitlines()
    at = next(i for i, l in enumerate(lines) if l.split() == list(headers))
    starts = [lines[at].index(h) for h in headers] + [None]
    rows = {}
    for line in lines[at + 1:]:
        if not line.strip():
            break
        row = {h: line[a:b].strip() for h, a, b in zip(headers, starts, starts[1:])}
        rows[row[headers[1]]] = row
    return rows


def test_setup_status_touches_nothing(sb, repo):
    with_setup_files(sb)
    before = sb.gitconfig.read_bytes()
    out = sb.grove("setup", "status").out
    files = parse_table(out, "STATE", "REPO", "MACHINE")
    assert files["dev/CLAUDE.md"] == {"STATE": "missing on machine", "REPO": "dev/CLAUDE.md",
                                      "MACHINE": str(sb.dev / "CLAUDE.md")}
    assert files["desk/CLAUDE.md"] == {"STATE": "missing on machine", "REPO": "desk/CLAUDE.md",
                                       "MACHINE": str(sb.root / "desk" / "CLAUDE.md")}  # <desk> is beside <dev>
    for s in SKILLS:
        assert files[f"claude/skills/{s}/SKILL.md"]["MACHINE"] == str(sb.home / ".claude" / "skills" / s / "SKILL.md")
    config = parse_table(out, "STATE", "KEY", "WANTED", "CURRENT")
    assert config["init.defaultBranch"]["STATE"] == "same"  # read from the sandbox's GIT_CONFIG_GLOBAL
    assert config["core.autocrlf"]["STATE"] == "unset" and config["core.autocrlf"]["WANTED"] == PLATFORM["autocrlf"]
    assert config["core.longpaths"]["WANTED"] == "true"
    repos = parse_table(out, "STATE", "REPO", "FROM", "ONMACHINE", "SCOPE", "TRACKER", "DEFAULT", "DIRECTPUSH", "URL")
    assert repos["demo"]["STATE"] == "cloned"
    assert sb.gitconfig.read_bytes() == before
    assert list(sb.home.iterdir()) == [] and not (sb.dev / "CLAUDE.md").exists() and not (sb.root / "desk").exists()


def test_setup_install_writes_only_into_the_sandbox(sb, repo):
    with_setup_files(sb)
    sb.add_repo("later", clone=False)  # in repos.json, not cloned yet: install clones it
    sb.grove("setup", "install")

    # dev/CLAUDE.md with the pack's conventions in place of its include line, the same on every OS.
    assert (sb.dev / "CLAUDE.md").read_bytes() == assembled_claude_md(sb)
    assert (sb.root / "desk" / "CLAUDE.md").read_bytes() == (sb.tool / "desk" / "CLAUDE.md").read_bytes().replace(b"\r", b"")
    for s in SKILLS:
        assert (sb.home / ".claude" / "skills" / s / "SKILL.md").is_file()
    assert (sb.dev / "later" / "main" / "README.md").is_file()
    cfg = sb.git("config", "--global", "--get", "core.autocrlf", cwd=sb.root)
    assert cfg == PLATFORM["autocrlf"]

    out = sb.grove("setup", "status").out
    assert {r["STATE"] for r in parse_table(out, "STATE", "REPO", "MACHINE").values()} == {"same"}
    assert {r["STATE"] for r in parse_table(out, "STATE", "KEY", "WANTED", "CURRENT").values()} == {"same"}


def test_dev_root_is_the_folder_holding_team_pack_main(sb):
    """Without GROVE_DEV_ROOT, <dev> comes from where grove.py is: the folder that
    holds team-pack/main, run from that base clone (the installed command)
    or from a worktree beside it (setup install and capture run there). A copy
    anywhere else uses ~/dev."""
    dev = sb.root / "somewhere" / "dev"
    main, worktree = dev / "team-pack" / "main", dev / "team-pack" / "quick-Trial"
    sb.git("init", "-q", str(main), cwd=sb.root)
    worktree.mkdir()
    for d in (main, worktree):
        for f in ("grove.py", "repos.json"):
            shutil.copy2(sb.tool / f, d / f)
    env = {k: v for k, v in sb.env.items() if k != "GROVE_DEV_ROOT"}

    def claude_md_at(script: Path) -> str:
        r = subprocess.run([sys.executable, str(script), "setup", "status"], cwd=sb.root, env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert r.returncode == 0, r.stdout + r.stderr
        return parse_table(r.stdout, "STATE", "REPO", "MACHINE")["dev/CLAUDE.md"]["MACHINE"]

    assert claude_md_at(main / "grove.py") == str(dev / "CLAUDE.md")
    assert claude_md_at(worktree / "grove.py") == str(dev / "CLAUDE.md")
    assert claude_md_at(sb.tool / "grove.py") == str(sb.home / "dev" / "CLAUDE.md")


def test_setup_capture_copies_a_live_edit_back(sb):
    with_setup_files(sb)
    sb.grove("setup", "install")
    live = sb.dev / "CLAUDE.md"
    live.write_bytes(live.read_bytes() + b"\nA live edit.\n")
    assert parse_table(sb.grove("setup", "status").out, "STATE", "REPO", "MACHINE")["dev/CLAUDE.md"]["STATE"] == "edited"
    sb.grove("setup", "capture")
    assert (sb.tool / "dev" / "CLAUDE.md").read_bytes().replace(b"\r", b"").endswith(b"\nA live edit.\n")
    assert parse_table(sb.grove("setup", "status").out, "STATE", "REPO", "MACHINE")["dev/CLAUDE.md"]["STATE"] == "same"


def test_version(sb):
    """grove --version needs no pack: the plain version on stable, the edge build (1.2.0-edge.0) on edge."""
    import re
    shutil.copy2(CHECKOUT / "pyproject.toml", sb.tool / "pyproject.toml")
    version = re.search(r'(?m)^version = "([^"]+)"', (CHECKOUT / "pyproject.toml").read_text(encoding="utf-8")).group(1)
    assert sb.grove("--version").out.strip() == "grove " + re.sub(r"a(\d+)$", r"-edge.\1", version)
