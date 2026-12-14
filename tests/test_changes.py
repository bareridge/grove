"""new-quick / new-ticket make a worktree and its branch; remove-quick /
remove-ticket take them away again once merged, and refuse when they should."""


def test_new_quick_makes_worktree_and_branch(sb, repo):
    r = sb.grove("new-quick", "demo", "Typo")
    wt = sb.dev / "demo" / "quick-Typo"
    assert (wt / "README.md").is_file()
    assert sb.git("branch", "--show-current", cwd=wt) == "quick-Typo"
    assert "quick-Typo" in sb.branches(repo)
    assert str(wt) in r.out


def test_new_ticket_makes_worktree_without_reaching_jira(sb, repo):
    # No JIRA_EMAIL / JIRA_API_TOKEN: the ticket is not moved, and grove says so.
    r = sb.grove("new-ticket", "demo", "PROJ-1234", "Export")
    wt = sb.dev / "demo" / "PROJ-1234-Export"
    assert sb.git("branch", "--show-current", cwd=wt) == "PROJ-1234-Export"
    assert "Jira not moved" in r.out


def test_new_ticket_refusals(sb, repo):
    sb.add_repo("notickets", tracker=None, defaultChange="quick")
    assert "no ticket tracker" in sb.grove("new-ticket", "notickets", "PROJ-1", "X", ok=False).err
    assert "tickets are PROJ-XXXX" in sb.grove("new-ticket", "demo", "OPS-1", "X", "--no-jira", ok=False).err
    assert "Invalid ShortName" in sb.grove("new-quick", "demo", "bad name", ok=False).err
    assert "Base clone not found" in sb.grove("new-quick", "nowhere", "X", ok=False).err


def test_new_refuses_base_clone_off_main_or_dirty(sb, repo):
    sb.git("switch", "-q", "-c", "elsewhere", cwd=repo)
    assert "not main" in sb.grove("new-quick", "demo", "X", ok=False).err
    sb.git("switch", "-q", "main", cwd=repo)
    (repo / "stray.txt").write_text("x", encoding="utf-8")
    assert "uncommitted changes" in sb.grove("new-quick", "demo", "X", ok=False).err
    assert not (sb.dev / "demo" / "quick-X").exists()


def test_remove_quick_after_merge(sb, repo):
    sb.grove("new-quick", "demo", "Fix")
    wt = sb.dev / "demo" / "quick-Fix"
    sha = sb.commit(wt, {"fix.txt": "fixed\n"})
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)  # merged: the branch is in origin/main
    sb.grove("remove-quick", "demo", "Fix")
    assert not wt.exists()
    assert "quick-Fix" not in sb.branches(repo)
    assert sb.git("rev-parse", "HEAD", cwd=repo) == sha  # main pulled
    assert sb.git("worktree", "list", "--porcelain", cwd=repo).count("worktree ") == 1
    # The merge check asked gh first (the stub, which knows no PR), then git.
    assert any(c.startswith("pr list --head quick-Fix") for c in sb.gh_calls())


def test_remove_ticket_after_merge(sb, repo):
    sb.grove("new-ticket", "demo", "PROJ-7", "Thing", "--no-jira")
    wt = sb.dev / "demo" / "PROJ-7-Thing"
    sb.commit(wt, {"thing.txt": "x\n"})
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)
    r = sb.grove("remove-ticket", "demo", "PROJ-7", "--no-jira")
    assert not wt.exists()
    assert "PROJ-7-Thing" not in sb.branches(repo)
    assert "skipped (--no-jira)" in r.out


def test_remove_refuses_unmerged_until_forced(sb, repo):
    sb.grove("new-quick", "demo", "Draft")
    wt = sb.dev / "demo" / "quick-Draft"
    sb.commit(wt, {"draft.txt": "x\n"})
    assert "does not look merged" in sb.grove("remove-quick", "demo", "Draft", ok=False).err
    assert wt.is_dir() and "quick-Draft" in sb.branches(repo)
    sb.grove("remove-quick", "demo", "Draft", "--force")
    assert not wt.exists()
    assert "quick-Draft" not in sb.branches(repo)


def test_remove_refuses_dirty_worktree_until_forced(sb, repo):
    sb.grove("new-quick", "demo", "Dirty")
    wt = sb.dev / "demo" / "quick-Dirty"
    (wt / "notes.txt").write_text("unsaved\n", encoding="utf-8")
    assert "uncommitted changes" in sb.grove("remove-quick", "demo", "Dirty", ok=False).err
    assert (wt / "notes.txt").is_file()
    sb.grove("remove-quick", "demo", "Dirty", "--force")
    assert not wt.exists()


def test_publish_quick_pushes_to_main_only_for_direct_push_repos(sb, repo):
    sb.grove("new-quick", "demo", "Nope")
    assert "never skips review" in sb.grove("publish-quick", "demo", "Nope", ok=False).err

    base = sb.add_repo("scratch", directPush=True)
    sb.grove("new-quick", "scratch", "Tiny")
    wt = sb.dev / "scratch" / "quick-Tiny"
    sha = sb.commit(wt, {"tiny.txt": "x\n"})
    sb.grove("publish-quick", "scratch", "Tiny")
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha
    assert sb.git("rev-parse", "main", cwd=sb.origin / "scratch.git") == sha
    sb.grove("remove-quick", "scratch", "Tiny")
    assert not wt.exists()
