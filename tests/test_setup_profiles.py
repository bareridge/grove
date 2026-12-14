"""Worktree setup in three layers: grove's built-in defaults, a committed
profile (profiles/<name>.json, chosen in config.json) and config.json's own
"worktree" section, each overriding the one before key by key."""
import json
import shutil
import sys

import pytest

from conftest import PACK

IGNORE = ".venv\n.env\n*.ini\ncommon/constants_dev.py\ndata/\nconf/\n*.log\nran.txt\n"


def profile(sb, name: str, worktree: dict) -> None:
    (sb.tool / "profiles").mkdir(exist_ok=True)
    (sb.tool / "profiles" / f"{name}.json").write_text(json.dumps({"worktree": worktree}), encoding="utf-8")


def config(sb, **data) -> None:
    (sb.tool / "config.json").write_text(json.dumps(data), encoding="utf-8")


def setup_rows(out: str) -> dict[tuple[str, str], list[str]]:
    """grove policy's worktree setup table: (repo, setting) -> [value, from]."""
    lines = out.split("Worktree setup:")[1].splitlines()[2:]
    rows, repo = {}, None
    for line in lines:
        if not line.strip():
            continue
        cells = [c for c in line.split("  ") if c.strip()]
        if not line.startswith(" "):
            repo, cells = cells[0].strip(), cells[1:]
        rows[(repo, cells[0].strip())] = [c.strip() for c in cells[1:]]
    return rows


@pytest.fixture
def demo(sb):
    """demo's base clone, with the gitignored files a developer keeps in main."""
    base = sb.add_repo("demo", files={".gitignore": IGNORE, "common/__init__.py": "", "mark.py": "open('ran.txt', 'w').write('ran')\n"})
    (base / ".env").write_text("A=1\n", encoding="utf-8")
    (base / "common" / "constants_dev.py").write_text("DEV = True\n", encoding="utf-8")
    (base / "a.ini").write_text("a\n", encoding="utf-8")
    (base / "b.ini").write_text("b\n", encoding="utf-8")
    (base / "data").mkdir()
    (base / "data" / "rows.csv").write_text("1\n", encoding="utf-8")
    (base / "conf").mkdir()
    (base / "big.ini").write_bytes(b"x" * (300 * 1024))
    (base / "run.log").write_text("log\n", encoding="utf-8")
    return base


def test_no_profile_is_the_generic_setup(sb, demo):
    r = sb.grove("new-quick", "demo", "Plain")
    wt = sb.dev / "demo" / "quick-Plain"
    assert (wt / ".env").read_text(encoding="utf-8") == "A=1\n"  # the built-in copy
    assert not (wt / "common" / "constants_dev.py").exists()  # grove names no repo
    assert not (wt / "a.ini").exists()
    # The hint: small gitignored files main has, never data/, folders, big files or logs.
    hint = next(line for line in r.out.splitlines() if "gitignored files this worktree does not" in line)
    assert "a.ini" in hint and "b.ini" in hint and "common/constants_dev.py" in hint
    for never in ("data", "rows.csv", "conf", "big.ini", "run.log", ".venv", ".env"):
        assert never not in hint, hint
    assert '"copy" for demo' in r.out and "a profile" in r.out


def test_layers_override_key_by_key(sb, demo):
    profile(sb, "team", {"demo": {"copy": ["a.ini", "common/constants_dev.py"], "node": "none"}})
    config(sb, profile="team", worktree={"demo": {"copy": ["b.ini"]}})
    rows = setup_rows(sb.grove("policy", "demo").out)
    assert rows[("demo", "copy")] == ["b.ini", "config.json"]
    assert rows[("demo", "node")] == ["none", "profile team"]
    assert rows[("demo", "python")] == ["auto", "built-in"]
    assert rows[("demo", "runInReview")] == ["false", "built-in"]

    r = sb.grove("new-quick", "demo", "Layers")
    wt = sb.dev / "demo" / "quick-Layers"
    assert (wt / "b.ini").is_file()
    assert not (wt / "a.ini").exists() and not (wt / ".env").exists()  # copy is replaced, not merged
    assert "the profile," in r.out and "team.json" in r.out  # the hint names the profile


def test_profile_alone_is_used_and_config_without_repos_keeps_every_repo(sb, demo):
    profile(sb, "team", {"demo": {"copy": [".env", "a.ini"]}})
    config(sb, profile="team")  # no "repos": every repos.json repo is still on
    assert "demo" in sb.grove("setup", "status").out
    sb.grove("new-quick", "demo", "Prof")
    wt = sb.dev / "demo" / "quick-Prof"
    assert (wt / "a.ini").is_file() and (wt / ".env").is_file()


@pytest.mark.parametrize("path", ["data/rows.csv", "out/report.json", "src/out/x.txt", "node_modules/x.js", ".venv/pyvenv.cfg",
                                  "../other/x.ini", "/etc/passwd", "C:/x.ini", "conf/", "*.ini", "creds.local.json", ""])
def test_refused_copy_paths(sb, demo, path):
    config(sb, worktree={"demo": {"copy": [path]}})
    r = sb.grove("new-quick", "demo", "Refused", ok=False)
    assert "refused" in r.err or "not a path" in r.err, r
    assert not (sb.dev / "demo" / "quick-Refused").exists()
    assert "refused" in sb.grove("policy", ok=False).err


def test_folder_or_big_file_in_main_is_refused_before_the_worktree(sb, demo):
    for rel, why in (("conf", "is a folder"), ("big.ini", "small files only")):
        config(sb, worktree={"demo": {"copy": [rel]}})
        r = sb.grove("new-quick", "demo", "Big", ok=False)
        assert why in r.err, r
        assert not (sb.dev / "demo" / "quick-Big").exists()


def test_bad_settings_and_profiles_are_refused(sb, demo):
    config(sb, worktree={"demo": {"cpy": ["a.ini"]}})
    assert "not a worktree setting" in sb.grove("policy", ok=False).err
    config(sb, worktree={"demo": {"python": "pip"}})
    assert "one of auto, uv-sync, requirements, none" in sb.grove("policy", ok=False).err
    profile(sb, "team", {})
    config(sb, profile="nobody")
    r = sb.grove("new-quick", "demo", "X", ok=False)
    assert "no " in r.err and "nobody.json" in r.err and "Profiles: team" in r.err
    config(sb, profile="../team")
    assert "name of a file" in sb.grove("policy", ok=False).err


def test_run_steps_run_in_a_change_and_skip_in_a_review(sb, demo):
    run = [f'"{sys.executable}" mark.py']
    profile(sb, "team", {"demo": {"run": run}})
    config(sb, profile="team")
    r = sb.grove("new-quick", "demo", "Run")
    assert (sb.dev / "demo" / "quick-Run" / "ran.txt").is_file(), r

    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)
    sha = sb.commit(author, {"feature.txt": "1\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/7/head", cwd=author)
    sb.set_pr(7, headRefOid=sha)
    r = sb.grove("new-review", "demo", "7")
    review = sb.dev / "demo" / "review-PR7"
    assert not (review / "ran.txt").exists()
    assert "run step(s) from profile team skipped" in r.out
    assert (review / ".env").is_file()  # copies still happen

    sb.grove("remove", "demo", "review-PR7")
    profile(sb, "team", {"demo": {"run": run, "runInReview": True}})
    sb.grove("new-review", "demo", "7")
    assert (review / "ran.txt").is_file()


def test_a_failing_run_step_warns_and_leaves_the_worktree(sb, demo):
    config(sb, worktree={"demo": {"run": [f'"{sys.executable}" -c "raise SystemExit(3)"', f'"{sys.executable}" mark.py']}})
    r = sb.grove("new-quick", "demo", "Fails")
    wt = sb.dev / "demo" / "quick-Fails"
    assert wt.is_dir()
    assert "exited 3" in r.text
    assert not (wt / "ran.txt").exists()  # the steps after a failure do not run


def test_saving_config_keeps_the_worktree_keys(sb, demo):
    config(sb, profile="team", repos=["demo"], worktree={"demo": {"copy": ["a.ini"]}})
    profile(sb, "team", {})
    sb.git("init", "-q", "--bare", str(sb.origin / "mine.git"), cwd=sb.root)
    seed = sb.root / "seed-mine"
    sb.git("clone", "-q", str(sb.origin / "mine.git"), str(seed), cwd=sb.root)
    sb.commit(seed, {"README.md": "# mine\n"})
    sb.git("push", "-q", "origin", "main", cwd=seed)
    sb.grove("add-repo", "mine", str(sb.origin / "mine.git"), "--no-tracker")
    data = json.loads((sb.tool / "config.json").read_text(encoding="utf-8"))
    assert data["profile"] == "team"
    assert data["worktree"] == {"demo": {"copy": ["a.ini"]}}
    assert [r if isinstance(r, str) else r["name"] for r in data["repos"]] == ["demo", "mine"]


def test_a_packs_profile_copies_constants_dev(sb):
    # A repo's copy lives in a profile of the pack (the fixture's profiles/team.json), never in grove.
    base = sb.add_repo("work-app", files={".gitignore": ".venv\ncommon/constants_dev.py\n", "common/__init__.py": ""})
    (base / "common" / "constants_dev.py").write_text("ENV = 'DEVELOPMENT'\n", encoding="utf-8")
    (sb.tool / "profiles").mkdir()
    shutil.copy2(PACK / "profiles" / "team.json", sb.tool / "profiles" / "team.json")
    config(sb, profile="team", repos=["work-app"])
    r = sb.grove("new-ticket", "work-app", "PROJ-1", "Dev", "--no-jira")
    wt = sb.dev / "work-app" / "PROJ-1-Dev"
    assert (wt / "common" / "constants_dev.py").read_text(encoding="utf-8") == "ENV = 'DEVELOPMENT'\n"
    assert "copied common" in r.out
    assert "gitignored files this worktree does not" not in r.out  # nothing left to hint at
    # Without the profile it is not copied: grove's code names no repo.
    config(sb, repos=["work-app"])
    sb.grove("new-ticket", "work-app", "PROJ-2", "Plain", "--no-jira")
    assert not (sb.dev / "work-app" / "PROJ-2-Plain" / "common" / "constants_dev.py").exists()
