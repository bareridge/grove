"""config.json's "identities": the commit name and email per scope (or repo),
set in each base clone by setup install, reported by setup status and policy,
and checked before anything is pushed. Without "identities" nothing changes."""
from __future__ import annotations

import json
import subprocess

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)

WORK = {"name": "A Developer", "email": "dev@work.example.invalid"}
HOME = {"name": "A Developer", "email": "1+dev@users.noreply.example.invalid"}


def configure(sb, identities) -> None:
    path = sb.tool / "config.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data["identities"] = identities
    path.write_text(json.dumps(data), encoding="utf-8")


def has_local_email(sb, folder) -> bool:
    return subprocess.run(["git", "config", "--local", "--get", "user.email"], cwd=folder, env=sb.env,
                          capture_output=True).returncode == 0


def test_resolution_is_repo_over_scope_over_none(sb, grove_mod):
    sb.add_repo("a", scope="work")
    sb.add_repo("b", scope="personal")
    sb.add_repo("c", scope="personal")
    configure(sb, {"work": WORK, "personal": HOME, "repos": {"C": WORK}})
    cfg = grove_mod.identities_config()
    ident = lambda n: grove_mod.identity_for({"name": n, "scope": {"a": "work"}.get(n, "personal")}, cfg)
    assert ident("a")["email"] == WORK["email"] and ident("a")["from"] == "scope work"
    assert ident("b")["email"] == HOME["email"]
    assert ident("c")["email"] == WORK["email"] and ident("c")["from"] == "repo c"
    assert grove_mod.identity_for({"name": "d", "scope": "work"}, {"personal": HOME}) is None


def test_a_bad_identities_setting_is_refused(sb, repo):
    configure(sb, {"work": {"name": "x"}})
    assert 'scope "work"' in sb.grove("policy", ok=False).err
    configure(sb, {"team": WORK})
    assert "neither a scope" in sb.grove("policy", ok=False).err


def test_install_sets_each_base_clone_and_worktrees_inherit(sb):
    work, personal = sb.add_repo("w", scope="work"), sb.add_repo("p", scope="personal")
    configure(sb, {"work": WORK, "personal": HOME})
    r = sb.grove("setup", "install")
    assert HOME["email"] in r.out
    assert sb.git("config", "--local", "user.email", cwd=work) == WORK["email"]
    assert sb.git("config", "--local", "user.email", cwd=personal) == HOME["email"]
    sb.grove("new-quick", "p", "Fix")
    wt = sb.dev / "p" / "quick-Fix"
    sb.git("commit", "-q", "--allow-empty", "-m", "x", cwd=wt)
    assert sb.git("log", "-1", "--format=%ae|%ce", cwd=wt) == f"{HOME['email']}|{HOME['email']}"
    # Run again: nothing changes.
    assert "set        identity" not in sb.grove("setup", "install").out


def test_status_names_a_clone_whose_identity_differs_and_writes_nothing(sb):
    work = sb.add_repo("w", scope="work")
    configure(sb, {"work": WORK})
    out = sb.grove("setup", "status").out
    assert "Commit identities" in out and "unset" in out and WORK["email"] in out
    assert not has_local_email(sb, work)  # status wrote nothing
    sb.git("config", "--local", "user.email", "other@example.invalid", cwd=work)
    assert "differs" in sb.grove("setup", "status").out
    sb.grove("setup", "install")
    assert "differs" not in sb.grove("setup", "status").out


def test_policy_shows_the_identity_and_where_it_comes_from(sb):
    sb.add_repo("w", scope="work")
    sb.add_repo("p", scope="personal")
    configure(sb, {"work": WORK, "repos": {"p": HOME}})
    out = sb.grove("policy").out
    assert f"{WORK['email']} (scope work)" in out and f"{HOME['email']} (repo p)" in out


def test_without_identities_nothing_is_set_shown_or_checked(sb):
    work = sb.add_repo("w", scope="work")
    out = sb.grove("setup", "install").out
    assert "identity" not in out.lower() or "Commit identities" not in out
    assert not has_local_email(sb, work)
    assert "IDENTITY" not in sb.grove("policy").out
    assert "Commit identities" not in sb.grove("setup", "status").out
    sb.grove("new-quick", "w", "Fix")
    wt = sb.dev / "w" / "quick-Fix"
    sb.commit(wt, {"f.txt": "x\n"})
    assert "nothing to check" in sb.grove("check-identity", "w", "quick-Fix").out


def test_check_identity_refuses_a_commit_with_another_email_and_names_it(sb):
    sb.add_repo("p", scope="personal")
    configure(sb, {"personal": HOME})
    sb.grove("setup", "install")
    sb.grove("new-quick", "p", "Fix")
    wt = sb.dev / "p" / "quick-Fix"
    good = sb.commit(wt, {"a.txt": "a\n"}, "good one")
    sb.git("-c", f"user.email={WORK['email']}", "commit", "-q", "--allow-empty", "-m", "wrong one", cwd=wt)
    r = sb.grove("check-identity", "p", "quick-Fix", ok=False)
    assert WORK["email"] in r.err and "wrong one" in r.err and "good one" not in r.err and "Nothing was pushed" in r.err
    # From inside the worktree, with no arguments, the same.
    assert "wrong one" in sb.grove("check-identity", ok=False, cwd=wt).err
    assert "Going on" in sb.grove("check-identity", "p", "quick-Fix", "--anyway").err
    assert good  # the good commit is the first one


def test_check_identity_passes_when_every_commit_is_the_repos(sb):
    sb.add_repo("p", scope="personal")
    configure(sb, {"personal": HOME})
    sb.grove("setup", "install")
    sb.grove("new-quick", "p", "Fix")
    sb.commit(sb.dev / "p" / "quick-Fix", {"a.txt": "a\n"})
    assert "Every commit" in sb.grove("check-identity", "p", "quick-Fix").out


def test_publish_refuses_a_wrong_email_and_pushes_nothing(sb):
    sb.add_repo("p", scope="personal", directPush=True)
    configure(sb, {"personal": HOME})
    sb.grove("setup", "install")
    sb.grove("new-quick", "p", "Fix")
    wt = sb.dev / "p" / "quick-Fix"
    sb.git("-c", f"user.email={WORK['email']}", "commit", "-q", "--allow-empty", "-m", "wrong one", cwd=wt)
    main = sb.git("rev-parse", "main", cwd=sb.origin / "p.git")
    r = sb.grove("publish-quick", "p", "Fix", ok=False)
    assert "wrong one" in r.err and WORK["email"] in r.err
    assert sb.git("rev-parse", "main", cwd=sb.origin / "p.git") == main
    sb.grove("publish-quick", "p", "Fix", "--anyway")
    assert sb.git("rev-parse", "main", cwd=sb.origin / "p.git") != main


@pytest.mark.parametrize("a,b", [
    ("https://example.com/Owner/Name.git", "git@example.com:owner/name"),
    ("ssh://git@example.com/owner/name/", "https://example.com/owner/name"),
])
def test_a_submodules_url_matches_a_listed_repo_however_it_is_written(grove_mod, a, b):
    assert grove_mod.norm_url(a) == grove_mod.norm_url(b)
