"""grove mode: one set of permission modes (ask, edits, auto, full) mapped to
each agent's own settings, a default per repo in its policy ("agentMode"),
--mode on the commands that start an agent, switching a running one through
herdr (faked as in test_board), and each agent's mode on the board."""
from __future__ import annotations

import argparse
import json

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)


@pytest.fixture
def g(grove_mod, monkeypatch):
    monkeypatch.setattr(grove_mod, "_claude_ask", "manual")  # no claude --help run
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)  # the same on every runner; the Windows tests set it
    return grove_mod


def env_of(env: list[str]) -> dict:
    return {k: v for k, _, v in (kv.partition("=") for kv in env)}


def test_each_mode_maps_to_each_agents_own_settings(g):
    assert [g.mode_settings("claude", m)[0] for m in g.MODES] == [
        ["--permission-mode", "manual"], ["--permission-mode", "acceptEdits"],
        ["--permission-mode", "auto"], ["--permission-mode", "bypassPermissions"]]
    assert [g.mode_settings("agy", m)[0] for m in g.MODES] == [
        [], ["--mode", "accept-edits"], ["--mode", "auto"], ["--dangerously-skip-permissions"]]
    tui = {m: json.loads(g.mode_settings("opencode", m)[2]["OPENCODE_CLI_CONFIG_CONTENT"]) for m in g.MODES}
    assert {m: v["session"]["permissions"] for m, v in tui.items()} == {
        "ask": "prompt", "edits": "prompt", "auto": "autoaccept", "full": "autoaccept"}
    rules = {m: g.mode_settings("opencode", m)[1]["permission"] for m in g.MODES}
    assert rules["ask"]["edit"] == "ask" and rules["edits"]["edit"] == "allow"
    assert rules["edits"]["bash"] == {"*": "ask"}
    assert rules["auto"]["bash"]["*"] == "allow" and rules["auto"]["bash"]["sudo *"] == "deny"
    assert rules["full"]["bash"] == {"*": "allow"}
    g._claude_ask = "default"  # a Claude Code from before "manual"
    assert g.mode_settings("claude", "ask")[0] == ["--permission-mode", "default"]


def test_a_mode_an_agent_lacks_falls_back_to_the_nearest_safer_one(g, monkeypatch):
    monkeypatch.setitem(g.NATIVE_MODES, "agy", {"ask": "", "edits": "accept-edits"})
    assert g.native_mode("agy", "full") == ("accept-edits", "edits")
    assert g.native_mode("agy", "ask") == ("", "ask")
    with pytest.raises(g.Fail, match="one of ask, edits, auto, full"):
        g.check_mode("yolo", "--mode")


def test_opencode_gets_its_model_and_its_mode_in_one_config(g):
    args, env = g.agent_command("opencode", "opencode/big-pickle", "go", "auto")
    e = env_of(env)
    config = json.loads(e["OPENCODE_CONFIG_CONTENT"])
    assert config["model"] == "opencode/big-pickle" and config["permission"]["edit"] == "allow"
    assert json.loads(e["OPENCODE_CLI_CONFIG_CONTENT"]) == {"session": {"permissions": "autoaccept"}}
    assert args == ["--standalone", "--prompt", "go"]
    # A mode alone still needs the private server, which reads the config.
    args, env = g.agent_command("opencode", None, None, "ask", ["--continue"])
    assert args == ["--continue", "--standalone"] and "model" not in json.loads(env_of(env)["OPENCODE_CONFIG_CONTENT"])
    # No mode: as before.
    assert g.agent_command("claude", "opus", None) == (["--model", "opus"], [])


def test_claudes_footer_says_its_mode(g):
    def screen(footer):
        return f"❯ \n────\n  {footer} · ← 1 agent\n"
    assert g.claude_screen_mode(screen("⏵⏵ auto mode on (shift+tab to cycle)")) == "auto"
    assert g.claude_screen_mode(screen("⏵⏵ accept edits on (shift+tab to cycle)")) == "acceptEdits"
    assert g.claude_screen_mode(screen("⏸ plan mode on (shift+tab to cycle)")) == "plan"
    assert g.claude_screen_mode(screen("⏸ manual mode on")) == "default"
    assert g.claude_screen_mode(screen("⏵⏵ bypass permissions on")) == "bypassPermissions"
    assert g.claude_screen_mode("❯ \n  ? for shortcuts\n") == "default"  # an older claude shows nothing for it
    # Only the footer counts, not the conversation above it.
    assert g.claude_screen_mode("auto mode on\nmore\ntext\n❯\n  ? for shortcuts\n") == "default"


class Claude:
    """A claude's Shift+Tab cycle, as the fake pane's screen."""

    def __init__(self, g, cycle, at):
        self.cycle, self.at, self.presses = cycle, at, 0
        self.footer = {"default": "⏸ manual mode on", "acceptEdits": "⏵⏵ accept edits on", "plan": "⏸ plan mode on",
                       "auto": "⏵⏵ auto mode on", "bypassPermissions": "⏵⏵ bypass permissions on"}

    def screen(self, pane_id, lines=6):
        return f"❯\n  {self.footer[self.cycle[self.at]]}\n"

    def herdr(self, *args, timeout=15):
        assert args == ("pane", "send-keys", "p1", "shift+tab")
        self.at = (self.at + 1) % len(self.cycle)
        self.presses += 1
        return {}


def test_shift_tab_cycles_a_claude_to_the_mode_or_back_where_it_was(g, monkeypatch):
    c = Claude(g, ["default", "acceptEdits", "plan", "auto"], 3)
    monkeypatch.setattr(g, "herdr_screen", c.screen)
    monkeypatch.setattr(g, "herdr", c.herdr)
    assert g.claude_cycle("p1", "acceptEdits") and c.cycle[c.at] == "acceptEdits" and c.presses == 2
    assert g.claude_cycle("p1", "acceptEdits") and c.presses == 2  # there already: no key
    assert g.claude_cycle("p1", "manual") and c.cycle[c.at] == "default"  # either name of its asking mode
    assert not g.claude_cycle("p1", "bypassPermissions")  # not in a claude's cycle unless started allowing it
    assert c.cycle[c.at] == "default"


def test_an_agent_starts_in_the_mode_asked_else_set_last_else_the_repos(sb, repo, g, fakes):
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"

    def started() -> tuple:
        return [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]

    def reopen(**kw) -> tuple:
        fakes.workspaces.clear()
        assert g.herdr_open("demo", path, "1/1", **kw)
        return started()
    assert "--permission-mode" not in reopen()  # nothing set anywhere: the agent's own default
    assert g.recorded_mode(path) is None
    sb.grove("policy", "demo", "--set", "agentMode=edits")
    assert reopen()[-2:] == ("--permission-mode", "acceptEdits")
    assert reopen(mode="auto")[-2:] == ("--permission-mode", "auto")  # --mode wins
    assert g.recorded_mode(path) == "auto"
    assert (g.mode_record(path).parent / "grove-agent").is_file()  # in the worktree's git folder, beside the agent
    assert reopen()[-2:] == ("--permission-mode", "auto")  # the one set there last
    for cmd in ("new-ticket", "new-quick", "new-review", "open"):
        assert "--mode <mode>" in sb.grove(cmd, "--help").out, cmd


def test_agentmode_is_a_policy_key(sb, repo):
    sb.grove("policy", "demo", "--set", "agentMode=auto")
    assert "auto" in sb.grove("policy", "demo").out.splitlines()[1]
    assert "AGENTMODE" in sb.grove("policy", "demo").out
    assert "agentMode is one of ask, edits, auto, full, none" in sb.grove("policy", "demo", "--set", "agentMode=yolo", ok=False).text
    sb.grove("policy", "demo", "--set", "agentMode=none")
    assert sb.grove("policy", "demo").out.splitlines()[1].rstrip().endswith("-")


def mode(g, *args):
    g.cmd_mode(argparse.Namespace(**dict(zip(("repo", "target", "mode"), (list(args) + [None] * 3)[:3]))))


def test_grove_mode_switches_a_claude_by_shift_tab_and_restarts_another_agent(sb, repo, g, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    path = sb.dev / "demo" / "PROJ-9-Feature"
    c = Claude(g, ["default", "acceptEdits", "plan", "auto"], 0)
    monkeypatch.setattr(g, "herdr_screen", c.screen)
    real = fakes.herdr

    def herdr(*args, timeout=15):
        if args[-1] == "shift+tab":
            return c.herdr(*args)
        return real(*args, timeout=timeout)
    monkeypatch.setattr(g, "herdr", herdr)
    mode(g, "demo", "PROJ-9", "auto")  # a working claude: Shift+Tab works mid-turn
    assert c.cycle[c.at] == "auto" and g.recorded_mode(path) == "auto"
    mode(g, "ask", "demo", "PROJ-9")  # the mode first, as grove model takes it
    assert c.cycle[c.at] == "default" and g.recorded_mode(path) == "ask"
    # full is not in its cycle: it is started again, which a working claude cannot be.
    with pytest.raises(g.Fail, match="working: let it finish"):
        mode(g, "demo", "PROJ-9", "full")
    assert c.cycle[c.at] == "default"

    # An OpenCode is started again in its pane: /exit, the settings exported, the same session continued.
    fakes.panes[0].update(agent="opencode", agent_status="idle", name="proj-9-feature")
    monkeypatch.setattr(g, "pane_runs_agent", lambda pane_id, kind: False)
    monkeypatch.setattr(g, "pane_env", lambda pane_id, var: json.dumps({"model": "opencode/big-pickle"}))
    fakes.calls.clear()
    mode(g, "demo", "PROJ-9", "auto")
    typed = [c[4] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]
    assert typed[0] == "/exit"
    exports = dict(t[len("export "):].split("=", 1) for t in typed[1:])
    assert set(exports) == {"OPENCODE_CONFIG_CONTENT", "OPENCODE_CLI_CONFIG_CONTENT"}
    assert "big-pickle" in exports["OPENCODE_CONFIG_CONTENT"] and "autoaccept" in exports["OPENCODE_CLI_CONFIG_CONTENT"]
    start = next(c for c in fakes.calls if c[:3] == ("herdr", "agent", "start"))
    assert start[3] == "proj-9-feature" and start[start.index("--") + 1:] == ("--continue", "--standalone")
    assert g.recorded_mode(path) == "auto"

    # No workspace: one is opened with its agent in that mode.
    mode(g, "demo", "quick-Integration", "edits")
    assert [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1][-2:] == ("--permission-mode", "acceptEdits")
    monkeypatch.delenv("HERDR_ENV")
    with pytest.raises(g.Fail, match="through herdr"):
        mode(g, "demo", "PROJ-9", "auto")


def test_the_board_reports_each_agents_mode(sb, repo, g, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    path = sb.dev / "demo" / "PROJ-9-Feature"
    tui = g.tui_module("test")
    rows = {r["folder"]: r for r in tui.board_doc(g, None, local=True)["rows"]}
    assert rows["PROJ-9-Feature"]["modes"] == [{"agent": "claude", "mode": None, "native": None, "from": None}]
    assert rows["quick-Integration"]["modes"] == []
    g.record_mode(path, "edits")
    rows = {r["folder"]: r for r in tui.board_doc(g, None, local=True)["rows"]}
    assert rows["PROJ-9-Feature"]["modes"] == [{"agent": "claude", "mode": "edits", "native": "acceptEdits", "from": "grove"}]


def test_a_claudes_transcript_says_its_mode(g):
    tui = g.tui_module("test")
    tail = (b'{"type":"permission-mode","permissionMode":"auto","sessionId":"x"}\n'
            b'{"type":"user","permissionMode":"acceptEdits","message":{"content":"hi"}}\n')
    assert tui.parse_mode(tail) == "acceptEdits"
    assert tui.parse_mode(b'{"type":"user"}\n') is None


def test_on_windows_a_switch_that_needs_a_restart_is_refused_and_changes_nothing(sb, repo, g, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(g, "ON_WINDOWS", True)
    path = sb.dev / "demo" / "PROJ-9-Feature"
    g.record_mode(path, "edits")
    c = Claude(g, ["default", "acceptEdits", "plan", "auto"], 1)
    monkeypatch.setattr(g, "herdr_screen", c.screen)
    real = fakes.herdr

    def herdr(*args, timeout=15):
        if args[-1] == "shift+tab":
            return c.herdr(*args)
        return real(*args, timeout=timeout)
    monkeypatch.setattr(g, "herdr", herdr)

    def writes() -> list:
        return [x for x in fakes.calls if x[:3] in (("herdr", "pane", "send-text"), ("herdr", "pane", "send-keys"),
                                                     ("herdr", "agent", "start"), ("herdr", "workspace", "create"))]
    # A claude switches by Shift+Tab there as anywhere.
    mode(g, "demo", "PROJ-9", "auto")
    assert c.cycle[c.at] == "auto" and g.recorded_mode(path) == "auto"
    # full is not in its cycle: tried, put back, refused; no restart.
    fakes.calls.clear()
    with pytest.raises(g.Fail, match="does not do on Windows: nothing was changed"):
        mode(g, "demo", "PROJ-9", "full")
    assert c.cycle[c.at] == "auto" and g.recorded_mode(path) == "auto" and writes() == []

    # Any other agent is refused before a single key reaches it.
    fakes.panes[0].update(agent="opencode", agent_status="idle", name="proj-9-feature")
    monkeypatch.setattr(g, "pane_runs_agent", lambda pane_id, kind: pytest.fail("no pane looked at"))
    c.presses = 0
    with pytest.raises(g.Fail, match=r"grove open demo PROJ-9-Feature --mode auto"):
        mode(g, "demo", "PROJ-9", "auto")
    assert c.presses == 0 and writes() == [] and g.recorded_mode(path) == "auto"
    with pytest.raises(g.Fail, match="does not do on Windows"):  # and restart_agent itself refuses
        g.restart_agent(path, fakes.panes[0], "full")
    assert writes() == []


def test_on_windows_starting_an_agent_without_a_mode_is_as_before(sb, repo, g, fakes, monkeypatch):
    monkeypatch.setattr(g, "ON_WINDOWS", True)
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    assert g.herdr_open("demo", path, "1/1", model="opus")
    start = [x for x in fakes.calls if x[:3] == ("herdr", "agent", "start")][-1]
    assert start[-3:] == ("--", "--model", "opus")  # no --permission-mode
    create = [x for x in fakes.calls if x[:3] == ("herdr", "workspace", "create")][-1]
    assert "--env" not in create
    assert not g.mode_record(path).exists()
    fakes.workspaces.clear()
    assert g.herdr_open("demo", path, "1/1", mode="auto")  # a mode at start needs no restart: it works there too
    assert [x for x in fakes.calls if x[:3] == ("herdr", "agent", "start")][-1][-2:] == ("--permission-mode", "auto")


def test_nothing_changes_for_a_user_who_sets_no_mode(sb, repo, g, fakes, monkeypatch):
    """Userspace: with no agentMode and no --mode, starting an agent reads no
    repo list (so seeds, warns and fails nothing it did not before), passes no
    new argument or environment, writes no state file, and grove policy's
    table has no new column."""
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    before = sb.grove("policy", "demo").out
    assert "AGENTMODE" not in before
    monkeypatch.setattr(g, "load_repos", lambda: pytest.fail("herdr_open read the repo list"))
    monkeypatch.setattr(g, "find_repo", lambda *a, **k: pytest.fail("herdr_open read the repo list"))
    assert g.herdr_open("demo", path, "1/1")
    start = [x for x in fakes.calls if x[:3] == ("herdr", "agent", "start")][-1]
    create = [x for x in fakes.calls if x[:3] == ("herdr", "workspace", "create")][-1]
    assert "--" not in start and "--env" not in create
    assert not g.mode_record(path).exists()
    # An unreadable repos.local.json gives no mode, and no failure, where it gave none before.
    g.REPOS_LOCAL_PATH.write_text("{not json", encoding="utf-8")
    assert g.policy_mode("demo") is None


def test_policy_mode_is_read_without_the_repo_list(sb, repo, g):
    sb.grove("policy", "demo", "--set", "agentMode=full")
    assert g.policy_mode("demo") == "full" and g.policy_mode("DEMO") == "full"
    assert g.policy_mode("nope") is None
    sb.grove("policy", "demo", "--set", "agentMode=none")
    assert g.policy_mode("demo") is None
