"""--base <branch>: a change cut from an integration branch instead of main.
new-ticket / new-quick record it (branch.<name>.grove-base), publish-quick
pushes to it, remove's ancestry check uses it, tickets and board show it, and
without --base nothing is recorded."""


def integration(sb, repo, name="quick-Integration", push=True):
    """An integration branch with one commit main lacks: its worktree beside
    the base clone, pushed to origin unless push=False."""
    sb.grove("new-quick", "demo", name.removeprefix("quick-"))
    wt = sb.dev / "demo" / name
    sha = sb.commit(wt, {"integration.txt": "x\n"}, "integration")
    if push:
        sb.git("push", "-q", "-u", "origin", name, cwd=wt)
    return wt, sha


def test_new_ticket_cuts_from_the_base_and_records_it(sb, repo):
    _, sha = integration(sb, repo)
    r = sb.grove("new-ticket", "demo", "PROJ-9", "Feature", "--base", "quick-Integration", "--no-jira")
    wt = sb.dev / "demo" / "PROJ-9-Feature"
    assert sb.git("rev-parse", "HEAD", cwd=wt) == sha
    assert sb.git("branch", "--show-current", cwd=wt) == "PROJ-9-Feature"
    assert "-b PROJ-9-Feature origin/quick-Integration   (base quick-Integration)" in r.out
    assert "base quick-Integration recorded" in r.out
    # Recorded in the repo's config, readable from the base clone and the worktree alike.
    assert sb.git("config", "--get", "branch.PROJ-9-Feature.grove-base", cwd=repo) == "quick-Integration"
    assert sb.git("config", "--get", "branch.PROJ-9-Feature.grove-base", cwd=wt) == "quick-Integration"
    # Not made to track origin/<base>: the push sets the upstream, as for a branch cut from main.
    assert sb.git("config", "--default", "", "--get", "branch.PROJ-9-Feature.remote", cwd=wt) == ""


def test_new_quick_takes_a_local_only_base(sb, repo):
    # The integration branch exists only in its worktree beside the base clone, not on origin.
    _, sha = integration(sb, repo, "quick-Local", push=False)
    r = sb.grove("new-quick", "demo", "Feat", "--base", "quick-Local")
    wt = sb.dev / "demo" / "quick-Feat"
    assert sb.git("rev-parse", "HEAD", cwd=wt) == sha
    assert "-b quick-Feat quick-Local   (base quick-Local)" in r.out
    assert sb.git("config", "--get", "branch.quick-Feat.grove-base", cwd=repo) == "quick-Local"


def test_base_refusals_and_main_records_nothing(sb, repo):
    assert "No branch nope on origin or in" in sb.grove("new-quick", "demo", "X", "--base", "nope", ok=False).err
    assert not (sb.dev / "demo" / "quick-X").exists()
    assert "not a valid branch name" in sb.grove("new-quick", "demo", "X", "--base", "bad..name", ok=False).err
    assert "cannot be its own base" in sb.grove("new-quick", "demo", "X", "--base", "quick-X", ok=False).err
    r = sb.grove("new-quick", "demo", "Plain", "--base", "main")
    assert "-b quick-Plain main" in r.out and "recorded" not in r.out
    assert sb.git("config", "--default", "", "--get", "branch.quick-Plain.grove-base", cwd=repo) == ""
    r = sb.grove("new-quick", "demo", "NoBase")
    assert "-b quick-NoBase main\n" in r.out and "recorded" not in r.out


def test_tickets_and_board_show_the_base(sb, repo):
    integration(sb, repo)
    sb.grove("new-ticket", "demo", "PROJ-9", "Feature", "--base", "quick-Integration", "--no-jira")
    sb.grove("new-quick", "demo", "Plain")
    out = sb.grove("tickets", "demo").out
    assert "PROJ-9-Feature: base quick-Integration" in out
    assert "quick-Plain: base" not in out
    out = sb.grove("board", "demo").out
    assert "PROJ-9-Feature  (base quick-Integration)" in out
    assert "quick-Plain  (base" not in out and "quick-Integration  (base" not in out


def test_remove_accepts_a_change_merged_into_its_base(sb, repo):
    _, before = integration(sb, repo)
    sb.grove("new-ticket", "demo", "PROJ-9", "Feature", "--no-jira", "--base", "quick-Integration")
    wt = sb.dev / "demo" / "PROJ-9-Feature"
    sb.commit(wt, {"feature.txt": "x\n"})
    assert "not an ancestor of origin/quick-Integration or origin/main" in sb.grove("remove-ticket", "demo", "PROJ-9", "--no-jira", ok=False).err
    sb.git("push", "-q", "origin", "HEAD:quick-Integration", cwd=wt)  # merged into the integration branch, not main
    main_before = sb.git("rev-parse", "HEAD", cwd=repo)
    sb.grove("remove-ticket", "demo", "PROJ-9", "--no-jira")
    assert not wt.exists()
    assert "PROJ-9-Feature" not in sb.branches(repo)
    assert sb.git("rev-parse", "HEAD", cwd=repo) == main_before  # main pulled, and main is unchanged
    # The recorded base went with the branch.
    assert sb.git("config", "--default", "", "--get", "branch.PROJ-9-Feature.grove-base", cwd=repo) == ""


def test_remove_accepts_a_change_whose_base_reached_main(sb, repo):
    # The integration branch merged to main and was deleted on origin: the change is an ancestor of main.
    iwt, _ = integration(sb, repo)
    sb.grove("new-quick", "demo", "Feat", "--base", "quick-Integration")
    wt = sb.dev / "demo" / "quick-Feat"
    sb.commit(wt, {"feature.txt": "x\n"})
    sb.git("push", "-q", "origin", "HEAD:main", cwd=wt)
    sb.git("push", "-q", "origin", "--delete", "quick-Integration", cwd=wt)
    sb.grove("remove-quick", "demo", "Feat")
    assert not wt.exists()


def test_publish_quick_pushes_to_the_base(sb, repo):
    base = sb.add_repo("scratch", directPush=True)
    sb.grove("new-quick", "scratch", "Integration")
    iwt = sb.dev / "scratch" / "quick-Integration"
    sb.commit(iwt, {"integration.txt": "x\n"}, "integration")
    sb.git("push", "-q", "-u", "origin", "quick-Integration", cwd=iwt)
    main_sha = sb.git("rev-parse", "main", cwd=sb.origin / "scratch.git")

    sb.grove("new-quick", "scratch", "Tiny", "--base", "quick-Integration")
    wt = sb.dev / "scratch" / "quick-Tiny"
    sha = sb.commit(wt, {"tiny.txt": "x\n"})
    r = sb.grove("publish-quick", "scratch", "Tiny")
    assert "rebase on origin/quick-Integration" in r.out and "Pushed to quick-Integration" in r.out
    assert sb.git("rev-parse", "quick-Integration", cwd=sb.origin / "scratch.git") == sha
    assert sb.git("rev-parse", "main", cwd=sb.origin / "scratch.git") == main_sha  # main untouched
    assert sb.git("rev-parse", "HEAD", cwd=base) == main_sha
    sb.grove("remove-quick", "scratch", "Tiny")
    assert not wt.exists()
