"""grove switch: carry a worktree or Desk session across unmodified official
agent CLIs (claude, agy, opencode, codex, customAgents) and configured accounts
with a provider-neutral handoff brief."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from test_accounts import configure, fake_program, sign_in_agy, sign_in_claude
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_switch_agent import SESSION, kind, started, transcript


def run_switch(g, *args):
    ns = g.parser().parse_args(["switch", *args])
    g.cmd_switch(ns)


def git_dir_of(sb, path: Path) -> Path:
    return Path(sb.git("rev-parse", "--absolute-git-dir", cwd=path))


@pytest.fixture
def worktree_env(sb, repo, grove_mod, fakes, monkeypatch):
    """A Jira-tracked worktree with a commit, uncommitted change, and an idle claude pane."""
    sb.grove("new-ticket", "demo", "PROJ-5", "Thing", "--no-jira")
    path = sb.dev / "demo" / "PROJ-5-Thing"
    sb.commit(path, {"thing.py": "x = 1\n"}, "The thing, half done")
    (path / "wip.py").write_text("y = 2\n", encoding="utf-8")
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "launcher:p1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    fakes.workspaces = [{"workspace_id": "w1", "label": "PROJ-5-Thing (demo)"}]
    fakes.panes = [
        {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude",
         "agent_status": "idle", "agent_session": {"kind": "id", "value": SESSION}, "cwd": str(path)},
        {"pane_id": "w1:p2", "workspace_id": "w1", "tab_id": "w1:t1", "agent": None,
         "agent_status": "unknown", "cwd": str(path)},
    ]
    fakes.jira["PROJ-5"] = ("In Progress", "Build the thing")
    fakes.pr_lists["demo"] = [{
        "number": 42, "title": "PROJ-5: Build the thing", "state": "OPEN", "isDraft": False,
        "reviewDecision": "REVIEW_REQUIRED", "headRefName": "PROJ-5-Thing",
        "headRefOid": sb.git("rev-parse", "HEAD", cwd=path),
        "baseRefName": "main", "url": "https://example.invalid/pull/42", "statusCheckRollup": [],
    }]
    grove_mod.record_agent(path, "claude")
    return path


def test_single_worktree_switch_writes_gitdir_handoff_and_starts_target(sb, grove_mod, fakes, worktree_env, monkeypatch):
    transcript(sb, worktree_env, [("user", "Implement the API."), ("assistant", "Added endpoints. Ready for tests?")], edited=["thing.py"])
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "claude> Added endpoints\n> ")

    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode", "--model", "opencode/big-pickle")

    handoff = git_dir_of(sb, worktree_env) / "handoff.md"
    assert handoff.is_file()
    # Must NEVER pollute git status in the working tree.
    assert "handoff.md" not in sb.git("status", "--porcelain", cwd=worktree_env)
    assert not (worktree_env / "handoff.md").exists()

    text = handoff.read_text(encoding="utf-8")
    assert "# Handoff: PROJ-5-Thing (demo)" in text
    assert "PROJ-5 (In Progress): Build the thing" in text
    assert "PR: #42 (OPEN, review_required)" in text
    assert "The thing, half done" in text
    assert "?? wip.py" in text
    assert "Implement the API." in text
    assert "claude> Added endpoints" in text

    # Escape sent to outgoing pane before closing; old pane closed; workspace & sibling pane preserved.
    esc_idx = fakes.calls.index(("herdr", "pane", "send-keys", "w1:p1", "Escape"))
    close_idx = fakes.calls.index(("herdr", "pane", "close", "w1:p1"))
    start_idx = next(i for i, c in enumerate(fakes.calls) if c[:3] == ("herdr", "agent", "start"))
    assert esc_idx < close_idx < start_idx
    assert [p["pane_id"] for p in fakes.panes] == ["w1:p2", "w1:p3"]
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "close")]

    call = started(fakes)
    assert kind(call) == "opencode"
    prompt = call[-1]
    assert "\n" not in prompt and str(handoff) in prompt
    assert grove_mod.recorded_agent(worktree_env) == "opencode"


def test_target_resolution_variants_and_custom_agent(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, customAgents={"kiro": {"name": "Kiro", "command": ["kiro-cli", "chat"], "herdrKind": "kiro"}})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "tail line")

    # Resolve by ticket key alone across repos
    run_switch(grove_mod, "PROJ-5", "--to", "kiro")
    assert kind(started(fakes)) == "kiro"
    assert grove_mod.recorded_agent(worktree_env) == "kiro"

    # Resolve by omitted target from inside the worktree
    fakes.panes = [{"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "kiro", "agent_status": "idle", "cwd": str(worktree_env)}]
    monkeypatch.chdir(worktree_env)
    run_switch(grove_mod, "--to", "codex")
    assert kind(started(fakes)) == "codex"

    # Custom agent without herdrKind uses `herdr pane run`
    fakes.panes = [{"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "codex", "agent_status": "idle", "cwd": str(worktree_env)}]
    configure(sb, customAgents={"mycli": {"name": "MyCLI", "command": ["mycli", "--chat"]}})
    run_switch(grove_mod, str(worktree_env), "--to", "mycli")
    run_calls = [c for c in fakes.calls if c[:3] == ("herdr", "pane", "run")]
    assert run_calls and "mycli --chat" in run_calls[-1][4]


def test_switch_from_own_pane_closes_own_pane_last(sb, grove_mod, fakes, worktree_env, monkeypatch):
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    fakes.panes[0]["agent_status"] = "working"
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "")
    monkeypatch.chdir(worktree_env)

    # Closing the caller's own pane ends the very process running grove: the timeline line is written before it.
    real_herdr, at_close = grove_mod.herdr, []

    def herdr(*a, **k):
        if a[:2] == ("pane", "close") and a[2] == "w1:p1":
            log = grove_mod.STATE_DIR / grove_mod.FAILOVER_LOG
            at_close.append(log.read_text(encoding="utf-8") if log.exists() else "")
        return real_herdr(*a, **k)
    monkeypatch.setattr(grove_mod, "herdr", herdr)

    run_switch(grove_mod, "--to", "opencode")

    assert at_close and '"event": "switch"' in at_close[0] and '"to": "opencode"' in at_close[0]
    herdr_ops = [c[1:3] for c in fakes.calls if c[0] == "herdr"]
    assert herdr_ops.index(("agent", "start")) < herdr_ops.index(("pane", "close"))
    assert fakes.calls[-1] == ("herdr", "pane", "close", "w1:p1")
    assert ("herdr", "pane", "send-keys", "w1:p1", "Escape") not in fakes.calls


def test_switch_without_open_workspace_creates_one(sb, grove_mod, fakes, worktree_env):
    import os
    fakes.workspaces, fakes.panes = [], []
    run_switch(grove_mod, "PROJ-5-Thing", "--to", "agy")
    assert [w["label"] for w in fakes.workspaces] == ["PROJ-5-Thing (demo)"]
    call = started(fakes)
    assert kind(call) == "agy"
    common = os.path.realpath(sb.dev / "demo" / "main" / ".git")
    assert "--add-dir" in call and call[call.index("--add-dir") + 1] == common
    assert call[-2] == "-i" and str(git_dir_of(sb, worktree_env) / "handoff.md") in call[-1]
    assert (git_dir_of(sb, worktree_env) / "handoff.md").is_file()


def test_switch_to_agy_in_open_workspace_passes_git_common_dir(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import os
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "idle\n")
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "agy")
    call = started(fakes)
    common = os.path.realpath(sb.dev / "demo" / "main" / ".git")
    assert kind(call) == "agy"
    assert "--add-dir" in call and call[call.index("--add-dir") + 1] == common
    assert call.count("--add-dir") == 1
    assert call[-2] == "-i" and str(git_dir_of(sb, worktree_env) / "handoff.md") in call[-1]


def test_desk_switch_writes_state_and_handoff_and_carries_session(sb, repo, grove_mod, fakes, monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "launcher:p1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    notes_dir = grove_mod.DESK_ROOT / "notes"
    notes_dir.mkdir(parents=True)
    (notes_dir / "2026-12-24-queue.md").write_text("# Queue\n", encoding="utf-8")
    (grove_mod.DESK_ROOT / "CLAUDE.md").write_text("# Desk\n", encoding="utf-8")

    fakes.workspaces = [{"workspace_id": "wd", "label": "desk"}]
    fakes.panes = [{"pane_id": "wd:p1", "workspace_id": "wd", "tab_id": "wd:t1", "agent": "claude",
                    "agent_status": "idle", "cwd": str(grove_mod.DESK_ROOT)}]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "Desk summary ready.")

    run_switch(grove_mod, "desk", "--to", "agy")

    ddir = sb.home / ".grove" / "desk"
    state_md = ddir / "state.md"
    handoff_md = ddir / "handoff.md"
    assert handoff_md.is_file()
    assert not state_md.exists()   # state.md is the agent's: grove writes only handoff.md
    assert "2026-12-24-queue.md" in handoff_md.read_text(encoding="utf-8")
    assert "Desk summary ready." in handoff_md.read_text(encoding="utf-8")
    assert ("herdr", "pane", "send-keys", "wd:p1", "Escape") in fakes.calls
    assert ("herdr", "pane", "close", "wd:p1") in fakes.calls
    call = started(fakes)
    assert kind(call) == "agy"
    assert "--add-dir" not in call
    assert str(handoff_md) in call[-1] and str(state_md) in call[-1] and "\n" not in call[-1]


def test_switch_between_multiple_accounts_of_same_provider(sb, grove_mod, fakes, worktree_env):
    configure(sb, accounts={
        "acct-a": {"agent": "claude"},
        "acct-b": {"agent": "claude"},
        "default": {},
    }, accountFor={"scopes": {"work": "acct-a"}})
    sign_in_claude(sb, "acct-a")
    sign_in_claude(sb, "acct-b")

    # Put transcript under acct-a's CLAUDE_CONFIG_DIR
    folder_a = sb.home / ".grove" / "accounts" / "acct-a" / "claude" / "projects" / grove_mod.claude_project_folder(str(worktree_env))
    folder_a.mkdir(parents=True)
    (folder_a / f"{SESSION}.jsonl").write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "From acct-a"}}) + "\n",
        encoding="utf-8",
    )

    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "claude", "--account", "acct-b")

    split = next(c for c in fakes.calls if c[:3] == ("herdr", "pane", "split"))
    dir_b = sb.home / ".grove" / "accounts" / "acct-b" / "claude"
    assert f"CLAUDE_CONFIG_DIR={dir_b}" in split
    assert json.loads((dir_b / ".claude.json").read_text(encoding="utf-8"))["projects"][str(worktree_env)]["hasTrustDialogAccepted"]
    assert "From acct-a" in (git_dir_of(sb, worktree_env) / "handoff.md").read_text(encoding="utf-8")


def test_unsigned_account_refuses_before_touching_outgoing_pane(sb, grove_mod, fakes, worktree_env):
    configure(sb, accounts={"org": {"agent": "claude"}, "default": {}})
    with pytest.raises(grove_mod.Fail, match="grove account login org"):
        run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "claude", "--account", "org")
    assert not [c for c in fakes.calls if c[1] == "pane"]


def test_incompatible_repo_account_falls_back_to_default_when_switching_provider(sb, grove_mod, fakes, worktree_env):
    configure(sb, accounts={"org-agy": {"agent": "agy"}, "default": {}}, accountFor={"scopes": {"work": "org-agy"}})
    fake_program(sb, "agy", "echo agy\n")
    sign_in_agy(sb)
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode")
    assert kind(started(fakes)) == "opencode"


def test_active_edits_settle_before_switching(sb, grove_mod, fakes, worktree_env, monkeypatch):
    fakes.panes[0]["agent_status"] = "working"
    monkeypatch.setattr(grove_mod, "SWITCH_POLL_INTERVAL", 0.0)
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "Editing file...")

    polls = {"n": 0}
    orig_scan = grove_mod.herdr_scan

    def settling_scan(r, p):
        polls["n"] += 1
        if polls["n"] >= 3:
            fakes.panes[0]["agent_status"] = "idle"
        return orig_scan(r, p)

    monkeypatch.setattr(grove_mod, "herdr_scan", settling_scan)
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode", "--wait", "2")
    assert polls["n"] >= 3
    assert kind(started(fakes)) == "opencode"


def test_working_pane_that_never_settles_requires_yes(sb, grove_mod, fakes, worktree_env, monkeypatch):
    fakes.panes[0]["agent_status"] = "working"
    monkeypatch.setattr(grove_mod, "SWITCH_POLL_INTERVAL", 0.0)
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "Still working")

    with pytest.raises(grove_mod.Fail, match="still working"):
        run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode", "--wait", "0")
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "pane", "close")]

    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode", "--wait", "0", "--yes")
    assert kind(started(fakes)) == "opencode"


def test_limit_stopped_pane_switches_immediately_and_sends_escape(sb, grove_mod, fakes, worktree_env, monkeypatch):
    fakes.panes[0]["agent_status"] = "working"
    monkeypatch.setattr(
        grove_mod, "herdr_screen",
        lambda pane, lines=300: "  ⚠ Usage limit reached · limit resets in 4m\n    Continuing automatically in 4m · esc to cancel",
    )
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode", "--wait", "30")
    assert ("herdr", "pane", "send-keys", "w1:p1", "Escape") in fakes.calls
    assert kind(started(fakes)) == "opencode"


def test_cross_scope_warning_timeout_and_repo_exemption(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    sb.add_repo("personal-repo", scope="personal")
    sb.grove("new-quick", "personal-repo", "Fix")
    wt = sb.dev / "personal-repo" / "quick-Fix"
    configure(sb, accounts={"org": {"agent": "claude"}, "default": {}}, accountFor={"scopes": {"work": "org"}})
    sign_in_claude(sb, "org")
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    fakes.workspaces = [{"workspace_id": "wp", "label": "quick-Fix (personal-repo)"}]
    fakes.panes = [{"pane_id": "wp:p1", "workspace_id": "wp", "tab_id": "wp:t1", "agent": "opencode", "agent_status": "idle", "cwd": str(wt)}]

    # 1. Interactive TTY + 'q' cancels cleanly
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(grove_mod, "_read_choice_timeout", lambda t: "q")
    capsys.readouterr()
    run_switch(grove_mod, "personal-repo/quick-Fix", "--to", "claude", "--account", "org")
    out = capsys.readouterr()
    assert 'scoped "personal"' in out.err + out.out
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]

    # 2. Interactive TTY + timeout (None) auto-proceeds (never hard-blocks)
    monkeypatch.setattr(grove_mod, "_read_choice_timeout", lambda t: None)
    run_switch(grove_mod, "personal-repo/quick-Fix", "--to", "claude", "--account", "org")
    assert kind(started(fakes)) == "claude"

    # 3. Interactive TTY + 'e' exempts/assigns the repo in config.json's accountFor.repos
    fakes.panes = [{"pane_id": "wp:p1", "workspace_id": "wp", "tab_id": "wp:t1", "agent": "claude", "agent_status": "idle", "cwd": str(wt)}]
    monkeypatch.setattr(grove_mod, "_read_choice_timeout", lambda t: "e")
    run_switch(grove_mod, "personal-repo/quick-Fix", "--to", "claude", "--account", "org")
    cfg_data = json.loads((sb.tool / "config.json").read_text(encoding="utf-8"))
    assert cfg_data["accountFor"]["repos"]["personal-repo"] == "org"

    # 4. Subsequent switch on the exempted repo produces NO cross-scope warning
    fakes.panes = [{"pane_id": "wp:p1", "workspace_id": "wp", "tab_id": "wp:t1", "agent": "claude", "agent_status": "idle", "cwd": str(wt)}]
    capsys.readouterr()
    run_switch(grove_mod, "personal-repo/quick-Fix", "--to", "claude", "--account", "org")
    out2 = capsys.readouterr()
    assert 'scoped "personal"' not in out2.err + out2.out


def test_cross_scope_warning_skipped_with_yes_or_non_tty(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    sb.add_repo("personal-repo", scope="personal")
    sb.grove("new-quick", "personal-repo", "Fix")
    wt = sb.dev / "personal-repo" / "quick-Fix"
    configure(sb, accounts={"org": {"agent": "claude"}, "default": {}}, accountFor={"scopes": {"work": "org"}})
    sign_in_claude(sb, "org")
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    fakes.workspaces = [{"workspace_id": "wp", "label": "quick-Fix (personal-repo)"}]
    fakes.panes = [{"pane_id": "wp:p1", "workspace_id": "wp", "tab_id": "wp:t1", "agent": "opencode", "agent_status": "idle", "cwd": str(wt)}]

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    capsys.readouterr()
    run_switch(grove_mod, "personal-repo/quick-Fix", "--to", "claude", "--account", "org", "--yes")
    out = capsys.readouterr()
    assert 'scoped "personal"' in out.err + out.out
    assert kind(started(fakes)) == "claude"


def test_bulk_switch_stops_starting_sessions_once_its_time_is_spent(sb, repo, grove_mod, fakes, monkeypatch):
    for n in ("One", "Two", "Three"):
        sb.grove("new-quick", "demo", n)
    fakes.workspaces = [{"workspace_id": f"w{i}", "label": f"quick-{n} (demo)"} for i, n in enumerate(("One", "Two", "Three"), 1)]
    fakes.panes = [{"pane_id": f"w{i}:p1", "workspace_id": f"w{i}", "tab_id": f"w{i}:t1", "agent": "claude", "agent_status": "idle",
                    "cwd": str(sb.dev / "demo" / f"quick-{n}")} for i, n in enumerate(("One", "Two", "Three"), 1)]
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "")
    monkeypatch.setattr(grove_mod, "SWITCH_BULK_TIME", 0)   # the time is already spent after the first
    with pytest.raises(grove_mod.Fail, match="2 left"):
        run_switch(grove_mod, "--from", "claude", "--to", "opencode", "--yes")
    assert sorted(p["agent"] for p in fakes.panes if p["agent"]) == ["claude", "claude", "opencode"]


def test_bulk_switch_filters_by_from_scope_repo_and_limited(sb, repo, grove_mod, fakes, monkeypatch):
    sb.add_repo("personal-repo", scope="personal")
    sb.grove("new-quick", "demo", "One")
    sb.grove("new-quick", "demo", "Two")
    sb.grove("new-quick", "personal-repo", "Three")
    wt1 = sb.dev / "demo" / "quick-One"
    wt2 = sb.dev / "demo" / "quick-Two"
    wt3 = sb.dev / "personal-repo" / "quick-Three"
    grove_mod.DESK_ROOT.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    fakes.workspaces = [
        {"workspace_id": "w1", "label": "quick-One (demo)"},
        {"workspace_id": "w2", "label": "quick-Two (demo)"},
        {"workspace_id": "w3", "label": "quick-Three (personal-repo)"},
        {"workspace_id": "wd", "label": "desk"},
    ]
    fakes.panes = [
        {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle", "cwd": str(wt1)},
        {"pane_id": "w2:p1", "workspace_id": "w2", "tab_id": "w2:t1", "agent": "claude", "agent_status": "working", "cwd": str(wt2)},
        {"pane_id": "w3:p1", "workspace_id": "w3", "tab_id": "w3:t1", "agent": "agy", "agent_status": "idle", "cwd": str(wt3)},
        {"pane_id": "wd:p1", "workspace_id": "wd", "tab_id": "wd:t1", "agent": "claude", "agent_status": "idle", "cwd": str(grove_mod.DESK_ROOT)},
    ]
    screens = {
        "w1:p1": "Normal idle prompt",
        "w2:p1": "  ⚠ Usage limit reached · limit resets in 4h · clau.de/wrap-up\n    Continuing automatically in 4h · esc to cancel",
        "w3:p1": "agy prompt",
        "wd:p1": "Desk idle",
    }
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: screens.get(pane, ""))

    # 1. Bulk --limited: only w2:p1 (rate-limited claude) is switched; w1, w3, and desk stay untouched.
    run_switch(grove_mod, "--from", "claude", "--to", "opencode", "--limited", "--yes")
    assert (git_dir_of(sb, wt2) / "handoff.md").is_file()
    assert not (git_dir_of(sb, wt1) / "handoff.md").exists()
    assert not (sb.home / ".grove" / "desk" / "handoff.md").exists()
    assert next(p for p in fakes.panes if p["workspace_id"] == "w1")["agent"] == "claude"
    assert next(p for p in fakes.panes if p["workspace_id"] == "w3")["agent"] == "agy"
    assert next(p for p in fakes.panes if p["workspace_id"] == "wd")["agent"] == "claude"

    # 2. Bulk --from claude --to codex (remaining claude worktree + desk): switches both w1 and desk, leaves w3 (agy) untouched.
    run_switch(grove_mod, "--from", "claude", "--to", "codex", "--yes")
    assert (git_dir_of(sb, wt1) / "handoff.md").is_file()
    assert (sb.home / ".grove" / "desk" / "handoff.md").is_file()
    assert next(p for p in fakes.panes if p["workspace_id"] == "w3")["agent"] == "agy"

    # 3. Invalid flag combinations
    with pytest.raises(grove_mod.Fail, match="not both"):
        run_switch(grove_mod, "desk", "--from", "claude", "--to", "opencode")
    with pytest.raises(grove_mod.Fail, match="require --from"):
        run_switch(grove_mod, "desk", "--to", "opencode", "--limited")


def test_bulk_switch_skips_review_checkouts(sb, repo, grove_mod, fakes, monkeypatch):
    sb.grove("new-quick", "demo", "RealWork")
    sb.git("push", "-q", "origin", "HEAD:refs/pull/7/head", cwd=repo)
    sb.set_pr(7, title="Review me", headRefOid=sb.git("rev-parse", "HEAD", cwd=repo))
    sb.grove("new-review", "demo", "7")
    wt = sb.dev / "demo" / "quick-RealWork"
    rev = sb.dev / "demo" / "review-PR7"

    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    fakes.workspaces = [
        {"workspace_id": "w1", "label": "quick-RealWork (demo)"},
        {"workspace_id": "wr", "label": "review-PR7 (demo)"},
    ]
    fakes.panes = [
        {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle", "cwd": str(wt)},
        {"pane_id": "wr:p1", "workspace_id": "wr", "tab_id": "wr:t1", "agent": "claude", "agent_status": "idle", "cwd": str(rev)},
    ]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "")

    run_switch(grove_mod, "--from", "claude", "--to", "opencode", "--yes")
    assert (git_dir_of(sb, wt) / "handoff.md").is_file()
    assert not (git_dir_of(sb, rev) / "handoff.md").exists()
    assert next(p for p in fakes.panes if p["workspace_id"] == "wr")["agent"] == "claude"


def test_herdr_errors_raise_fail_or_fall_back_cleanly(sb, grove_mod, fakes, worktree_env, monkeypatch):
    monkeypatch.setattr(grove_mod, "SWITCH_POLL_INTERVAL", 0.0)

    # 1. Unreachable herdr daemon raises Fail (never raw HerdrError) in single worktree, desk, and bulk
    fakes.herdr_up = False
    with pytest.raises(grove_mod.Fail, match="herdr"):
        run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode")
    with pytest.raises(grove_mod.Fail, match="herdr"):
        run_switch(grove_mod, "desk", "--to", "opencode")
    with pytest.raises(grove_mod.Fail, match="herdr"):
        run_switch(grove_mod, "--from", "claude", "--to", "opencode", "--yes")

    # 2. herdr_screen raising HerdrError falls back to '' during single switch & bulk --limited
    fakes.herdr_up = True
    def broken_screen(pane, lines=300):
        raise grove_mod.HerdrError("cli", "pane closed mid-read")

    monkeypatch.setattr(grove_mod, "herdr_screen", broken_screen)
    # Bulk --limited treats unreadable screen as not limited (matches nothing, no crash)
    run_switch(grove_mod, "--from", "claude", "--to", "opencode", "--limited", "--yes")
    # Single switch proceeds cleanly with empty pane tail
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode")
    assert kind(started(fakes)) == "opencode"


def test_bulk_switch_from_own_pane_defers_closing_own_pane_last(sb, repo, grove_mod, fakes, monkeypatch):
    sb.grove("new-quick", "demo", "First")
    sb.grove("new-quick", "demo", "Second")
    wt1 = sb.dev / "demo" / "quick-First"
    wt2 = sb.dev / "demo" / "quick-Second"

    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    fakes.workspaces = [
        {"workspace_id": "w1", "label": "quick-First (demo)"},
        {"workspace_id": "w2", "label": "quick-Second (demo)"},
    ]
    fakes.panes = [
        {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "working", "cwd": str(wt1)},
        {"pane_id": "w2:p1", "workspace_id": "w2", "tab_id": "w2:t1", "agent": "claude", "agent_status": "idle", "cwd": str(wt2)},
    ]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "")

    run_switch(grove_mod, "--from", "claude", "--to", "opencode", "--yes")

    assert (git_dir_of(sb, wt1) / "handoff.md").is_file()
    assert (git_dir_of(sb, wt2) / "handoff.md").is_file()
    starts = [i for i, c in enumerate(fakes.calls) if c[:3] == ("herdr", "agent", "start")]
    own_close_idx = fakes.calls.index(("herdr", "pane", "close", "w1:p1"))
    assert len(starts) == 2
    assert all(s < own_close_idx for s in starts)
    assert fakes.calls[-1] == ("herdr", "pane", "close", "w1:p1")


def test_desk_switch_starts_the_new_agent_in_the_old_ones_folder_and_names_its_instructions(sb, repo, grove_mod, fakes, monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "launcher:p1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    elsewhere = sb.home / "projects" / "elsewhere"
    elsewhere.mkdir(parents=True)
    (elsewhere / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
    (elsewhere / "CLAUDE.md").write_text("# rules\n", encoding="utf-8")
    (sb.home / ".claude").mkdir(exist_ok=True)
    (sb.home / ".claude" / "CLAUDE.md").write_text("# mine\n", encoding="utf-8")
    fakes.workspaces = [{"workspace_id": "wd", "label": "desk"}]
    fakes.panes = [{"pane_id": "wd:p1", "workspace_id": "wd", "tab_id": "wd:t1", "agent": "claude",
                    "agent_status": "idle", "cwd": str(elsewhere)}]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok")

    run_switch(grove_mod, "desk", "--to", "agy")

    split = next(c for c in fakes.calls if c[:3] == ("herdr", "pane", "split"))
    assert split[split.index("--cwd") + 1] == str(elsewhere)
    text = (sb.home / ".grove" / "desk" / "handoff.md").read_text(encoding="utf-8")
    assert f"Folder: {elsewhere}" in text
    for f in (elsewhere / "CLAUDE.md", elsewhere / "AGENTS.md", sb.home / ".claude" / "CLAUDE.md"):
        assert f"`{f}`" in text
    assert "background tasks, timers" in text


def test_desk_switch_falls_back_to_the_desk_folder_when_the_pane_folder_is_gone(sb, repo, grove_mod, fakes, monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "launcher:p1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    grove_mod.DESK_ROOT.mkdir(parents=True, exist_ok=True)
    fakes.workspaces = [{"workspace_id": "wd", "label": "desk"}]
    fakes.panes = [{"pane_id": "wd:p1", "workspace_id": "wd", "tab_id": "wd:t1", "agent": "claude",
                    "agent_status": "idle", "cwd": str(sb.home / "deleted")}]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok")
    run_switch(grove_mod, "desk", "--to", "agy")
    split = next(c for c in fakes.calls if c[:3] == ("herdr", "pane", "split"))
    assert split[split.index("--cwd") + 1] == str(grove_mod.DESK_ROOT)


def test_worktree_handoff_names_the_instruction_files_and_the_lost_background_tasks(sb, grove_mod, fakes, worktree_env):
    (worktree_env / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "agy")
    text = (git_dir_of(sb, worktree_env) / "handoff.md").read_text(encoding="utf-8")
    assert f"`{worktree_env / 'AGENTS.md'}`" in text
    assert "background tasks, timers" in text
