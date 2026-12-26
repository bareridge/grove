"""config.json's "accounts": an AI subscription account per scope or repo, two at
once. Everything here is fake: folders for CLAUDE_CONFIG_DIR, an agy and a bwrap
that only log, a claude that only writes a marker file. No real sign-in, keyring
or token is read or made. Without "accounts" nothing changes."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from test_board import fakes, grove_mod  # noqa: F401 (fixtures)

TOKEN = "fake-secret-value-9f3"


def configure(sb, **extra) -> None:
    path = sb.tool / "config.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data.update(extra)
    path.write_text(json.dumps(data), encoding="utf-8")


def fake_program(sb, name: str, body: str) -> None:
    f = sb.bin / name
    f.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    f.chmod(f.stat().st_mode | stat.S_IEXEC)


def sign_in_claude(sb, account: str) -> None:
    d = sb.home / ".grove" / "accounts" / account / "claude"
    d.mkdir(parents=True)
    (d / ".credentials.json").write_text("{}", encoding="utf-8")  # a marker: never a real token


ORG = {"org": {"agent": "claude"}, "default": {}}


@pytest.fixture
def work(sb, repo, grove_mod, monkeypatch):
    """demo on the work scope, mapped to account org; a second repo on the personal scope."""
    sb.add_repo("mine", scope="personal")
    configure(sb, accounts=ORG, accountFor={"scopes": {"work": "org"}})
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    return grove_mod


def entry(sb, g, name):
    return g.find_repo(name)


def test_resolution_is_repo_over_scope_over_default(sb, repo, grove_mod):
    sb.add_repo("a", scope="work")
    sb.add_repo("b", scope="personal")
    sb.add_repo("c", scope="work")
    configure(sb, accounts={"org": {}, "mine": {}, "default": {}}, accountFor={"scopes": {"work": "org"}, "repos": {"C": "mine"}})
    cfg = grove_mod.accounts_config()
    pick = lambda n: grove_mod.account_for(grove_mod.find_repo(n), cfg)
    assert (pick("a")["name"], pick("a")["from"]) == ("org", "scope work")
    assert (pick("b")["name"], pick("b")["from"]) == ("default", "default")
    assert (pick("c")["name"], pick("c")["from"]) == ("mine", "repo c")


def test_no_accounts_changes_nothing(sb, repo, grove_mod, fakes):
    assert grove_mod.accounts_config() == {}
    assert grove_mod.account_for(grove_mod.find_repo("demo")) is None
    assert "ACCOUNT" not in sb.grove("policy").out and "ACCOUNT" not in sb.grove("board").out
    assert "accounts" not in json.loads(sb.grove("info", "--json").out)
    assert 'has no "accounts"' in sb.grove("account", ok=False).text
    assert not (sb.home / ".grove" / "accounts").exists()


@pytest.mark.parametrize("accounts,accountfor,why", [
    ({"org": {"bogus": 1}}, {}, '"bogus" is not a setting'),
    ({"org": {"isolate": "vm"}}, {}, '"isolate" is one of'),
    ({"org": {"env": {"K": "plain-text"}}}, {}, "never from config.json"),
    ({"org": {"isolate": "env"}}, {}, 'needs an "env"'),
    ({"org": {}}, {"scopes": {"work": "nope"}}, 'no account "nope"'),
    ({"org": {"agent": "nope"}}, {}, "nope"),
])
def test_a_bad_accounts_setting_is_refused(sb, repo, accounts, accountfor, why):
    configure(sb, accounts=accounts, accountFor=accountfor)
    assert why in sb.grove("policy", ok=False).text


def test_a_claude_account_gets_its_own_config_folder(sb, work, fakes):
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    (sb.home / ".claude").mkdir()
    (sb.home / ".claude" / "CLAUDE.md").write_text("rules", encoding="utf-8")
    (sb.home / ".claude" / "skills").mkdir()
    sign_in_claude(sb, "org")
    folder = sb.home / ".grove" / "accounts" / "org" / "claude"

    assert work.herdr_open("demo", path, "1/1")
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert f"CLAUDE_CONFIG_DIR={folder}" in create
    # the pre-trust went to the account's folder, not the launcher's
    assert json.loads((folder / ".claude.json").read_text(encoding="utf-8"))["projects"][str(path)]["hasTrustDialogAccepted"]
    assert not (sb.home / ".claude.json").exists()
    # the shared rules and skills are linked, not copied
    assert (folder / "CLAUDE.md").is_symlink() and (folder / "CLAUDE.md").read_text(encoding="utf-8") == "rules"
    assert (folder / "skills").is_symlink() and not (folder / "hooks").exists()  # nothing to link to


def test_a_repo_on_default_starts_exactly_as_before(sb, work, fakes):
    sb.grove("new-quick", "mine", "Plain")
    path = sb.dev / "mine" / "quick-Plain"
    assert work.herdr_open("mine", path, "1/1")
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert "--env" not in create
    assert (sb.home / ".claude.json").exists()
    assert not (sb.home / ".grove" / "accounts").exists()


def test_an_account_that_is_not_signed_in_is_refused_and_never_falls_back(sb, work, fakes):
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    with pytest.raises(work.Fail) as e:
        work.herdr_open("demo", path, "1/1")
    assert "account org" in str(e.value) and "grove account login org" in str(e.value) and "none uses another account" in str(e.value)
    assert not [c for c in fakes.calls if c[:3] in (("herdr", "workspace", "create"), ("herdr", "agent", "start"))]
    assert not (sb.home / ".claude.json").exists()


def test_the_accounts_agent_is_started_and_agent_still_wins(sb, repo, grove_mod, fakes, monkeypatch):
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    configure(sb, accounts={"org": {"agent": "opencode", "isolate": "env", "env": {"K": {"secret": "k"}}}},
              accountFor={"repos": {"demo": "org"}})
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    assert grove_mod.worktree_agent(path) == "opencode"
    assert grove_mod.worktree_agent(path, "claude") == "claude"
    configure(sb, accountFor={})
    assert grove_mod.worktree_agent(path) == grove_mod.default_agent()


@pytest.mark.skipif(os.name == "nt", reason="an environment account needs a POSIX shell")
def test_an_env_account_never_puts_a_secret_on_a_command_line(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    """The value is fetched by `grove secret run` as the agent starts, inside the shim: herdr's
    arguments (and so a process listing or an error naming them) hold only the shim's folder."""
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    configure(sb, accounts={"org": {"agent": "opencode", "env": {"MY_KEY": {"secret": "op://v/i/f"}}}}, accountFor={"repos": {"demo": "org"}})
    fake_program(sb, "opencode", "echo real\n")

    class Broker:
        def request(self, *a, **k):
            return TOKEN
        obtain = ask = vault_read = request
    monkeypatch.setattr(grove_mod, "secret_module", lambda: Broker())
    sb.grove("new-quick", "demo", "Plain")
    assert grove_mod.herdr_open("demo", sb.dev / "demo" / "quick-Plain", "1/1")
    assert TOKEN not in json.dumps(fakes.calls)
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    bindir = next(x for x in create if x.startswith("PATH="))[5:].split(os.pathsep)[0]
    shim = (sb.home / ".grove" / "accounts" / "org" / "bin" / "opencode").read_text(encoding="utf-8")
    assert bindir == str(sb.home / ".grove" / "accounts" / "org" / "bin")
    assert " secret run --env MY_KEY=op://v/i/f -- " in shim and str(sb.bin / "opencode") in shim and TOKEN not in shim
    seen = capsys.readouterr()
    assert TOKEN not in seen.out + seen.err


@pytest.mark.skipif(os.name == "nt", reason="the fake agy is a shell script")
def test_a_shim_never_runs_another_accounts_shim(sb, repo, grove_mod, monkeypatch):
    """agy for account B is found past account A's generated agy, never A's script."""
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    configure(sb, accounts={"a": {"agent": "agy"}, "b": {"agent": "agy"}}, accountFor={})
    fake_program(sb, "agy", "echo real\n")
    a_bin = sb.home / ".grove" / "accounts" / "a" / "bin"
    a_bin.mkdir(parents=True)
    fake_program(sb, "placeholder", "")
    (a_bin / "agy").write_text("#!/bin/sh\necho account-a\n", encoding="utf-8")
    (a_bin / "agy").chmod(0o755)
    monkeypatch.setenv("PATH", str(a_bin) + os.pathsep + os.environ["PATH"])  # as in an account A workspace
    assert grove_mod.real_program("agy") == str(sb.bin / "agy")
    bindir = grove_mod.agy_shim({"name": "b", "agent": "agy"})
    assert str(sb.bin / "agy") in (bindir / "agy").read_text(encoding="utf-8")
    assert str(a_bin) not in (bindir / "agy").read_text(encoding="utf-8")


def test_an_account_for_another_agent_refuses_this_one(sb, work, fakes):
    path = sb.dev / "demo" / "quick-Plain"
    sb.grove("new-quick", "demo", "Plain")
    configure(sb, accounts={"org": {"agent": "agy"}, "default": {}})
    with pytest.raises(work.Fail) as e:
        work.herdr_open("demo", path, "1/1", agent="claude")
    assert "keeps Antigravity apart" in str(e.value)


# --- Antigravity --------------------------------------------------------------------

def agy_account(sb) -> None:
    configure(sb, accounts={"org": {"agent": "agy", "isolate": "agy-state"}, "default": {}}, accountFor={"scopes": {"work": "org"}})
    fake_program(sb, "agy", 'echo "agy $@"\n')
    fake_program(sb, "bwrap", 'printf "%s\\n" "$@" > "$BWRAP_LOG"\n')


def sign_in_agy(sb) -> None:
    d = sb.home / ".grove" / "accounts" / "org" / "antigravity-cli"
    d.mkdir(parents=True)
    (d / "antigravity-oauth-token").write_text("marker", encoding="utf-8")  # a marker, never a token


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Antigravity's isolation is Linux only")
def test_an_agy_account_runs_agy_through_a_shim_under_bwrap(sb, repo, grove_mod, fakes, monkeypatch):
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    agy_account(sb)
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    with pytest.raises(grove_mod.Fail) as e:
        grove_mod.herdr_open("demo", path, "1/1")
    assert "grove account login org" in str(e.value)

    sign_in_agy(sb)
    assert grove_mod.herdr_open("demo", path, "1/1")
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert start[start.index("--kind") + 1] == "agy"
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    pathvar = next(x for x in create if x.startswith("PATH="))[5:]
    bindir = pathvar.split(os.pathsep)[0]
    assert bindir == str(sb.home / ".grove" / "accounts" / "org" / "bin")
    # the shim runs the real agy under bwrap, with the account's folder over agy's and no session bus
    log = sb.root / "bwrap.log"
    env = {**sb.env, "PATH": pathvar, "BWRAP_LOG": str(log), "XDG_RUNTIME_DIR": str(sb.root / "run"), "DBUS_SESSION_BUS_ADDRESS": "unix:path=x"}
    (sb.root / "run").mkdir()
    (sb.root / "run" / "bus").write_text("", encoding="utf-8")
    subprocess.run([bindir + "/agy", "--continue"], env=env, cwd=path, check=True)
    argv = log.read_text(encoding="utf-8").splitlines()
    state, gemini = str(sb.home / ".grove" / "accounts" / "org" / "antigravity-cli"), str(sb.home / ".gemini" / "antigravity-cli")
    assert argv[:3] == ["--dev-bind", "/", "/"] and argv[argv.index("--bind") + 1: argv.index("--bind") + 3] == [state, gemini]
    assert argv[argv.index("--ro-bind") + 1: argv.index("--ro-bind") + 3] == ["/dev/null", str(sb.root / "run" / "bus")]
    assert argv[argv.index("--unsetenv") + 1] == "DBUS_SESSION_BUS_ADDRESS"
    assert argv[argv.index("--chdir") + 1] == str(path)
    assert argv[-2:] == [str(sb.bin / "agy"), "--continue"] and "--" in argv  # the real agy, not the shim


@pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("bwrap"), reason="needs Linux and bwrap")
def test_the_shim_really_binds_the_account_folder_and_hides_the_bus(sb, repo, grove_mod, monkeypatch):
    if subprocess.run(["bwrap", "--dev-bind", "/", "/", "true"], capture_output=True).returncode:
        pytest.skip("bwrap cannot make a sandbox here")
    configure(sb, accounts={"org": {"agent": "agy"}}, accountFor={"repos": {"demo": "org"}})
    sign_in_agy(sb)
    state = sb.home / ".grove" / "accounts" / "org" / "antigravity-cli"
    fake_program(sb, "agy", f'ls "$HOME/.gemini/antigravity-cli"\necho "bus=${{DBUS_SESSION_BUS_ADDRESS:-none}}"\n')
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent")
    bindir = grove_mod.agy_shim({"name": "org", **grove_mod.accounts_config()["accounts"]["org"]})
    out = subprocess.run([str(bindir / "agy")], capture_output=True, text=True, cwd=sb.root, env={**os.environ}).stdout
    assert "antigravity-oauth-token" in out and "bus=none" in out and state.is_dir()


def test_without_bwrap_or_off_linux_an_agy_account_is_refused_with_the_reason(sb, repo, grove_mod, monkeypatch):
    acct = {"name": "org", "agent": "agy"}
    monkeypatch.setattr(grove_mod.sys, "platform", "win32")
    assert "Linux only" in grove_mod.isolation_refusal(acct, "agy")
    monkeypatch.setattr(grove_mod.sys, "platform", "linux")
    monkeypatch.setattr(grove_mod.shutil, "which", lambda *a, **k: None)
    assert "bwrap, which is not installed" in grove_mod.isolation_refusal(acct, "agy")


# --- where grove reads Claude Code's folder -------------------------------------------

def test_resume_and_the_board_read_the_accounts_folder(sb, work):
    path = sb.dev / "demo" / "quick-Plain"
    assert work.claude_projects(path) == sb.home / ".grove" / "accounts" / "org" / "claude" / "projects"
    assert work.claude_projects(sb.dev / "mine" / "quick-Plain") == sb.home / ".claude" / "projects"
    assert work.claude_homes() == [sb.home / ".claude", sb.home / ".grove" / "accounts" / "org" / "claude"]
    folder = work.claude_projects(path) / work.claude_project_folder(str(path))
    folder.mkdir(parents=True)
    (folder / "11111111-1111-1111-1111-111111111111.jsonl").write_text("{}\n", encoding="utf-8")
    assert work.claude_transcript(path, None).parent == folder
    assert work.claude_transcript(sb.dev / "mine" / "quick-Plain", None) is None


def test_sessions_are_found_in_any_accounts_folder(sb, work):
    tui = work.tui_module("test")
    sid = "22222222-2222-2222-2222-222222222222"
    where = work.claude_homes()[1] / "projects" / "x"
    where.mkdir(parents=True)
    (where / f"{sid}.jsonl").write_text("{}\n", encoding="utf-8")
    assert tui.Sessions().find(sid) is None  # the launcher's folder alone
    assert tui.Sessions(extra=work.claude_homes()[1:]).find(sid) == where / f"{sid}.jsonl"


# --- showing it -------------------------------------------------------------------------

def test_policy_board_info_and_account_show_each_repos_account(sb, work, fakes):
    sb.grove("new-quick", "demo", "Plain")
    pol = sb.grove("policy").out
    assert "ACCOUNT" in pol and "org (scope work)" in pol and "default (default)" in pol
    assert "ACCOUNT" in sb.grove("board").out
    assert json.loads(sb.grove("info", "--json").out)["accounts"] == {"demo": "org", "mine": "default"}
    listing = sb.grove("account").out
    assert "org" in listing and "no" in listing and "demo" in listing
    sign_in_claude(sb, "org")
    assert " yes " in sb.grove("account").out


@pytest.mark.skipif(os.name == "nt", reason="the fake claude is a shell script")
def test_login_runs_the_agents_sign_in_in_the_accounts_own_folder(sb, work):
    fake_program(sb, "claude", 'echo "$CLAUDE_CONFIG_DIR $@" > "$CLAUDE_CONFIG_DIR/.login-ran"\n'
                               'echo "{}" > "$CLAUDE_CONFIG_DIR/.credentials.json"\n')
    out = sb.grove("account", "login", "org").text
    folder = sb.home / ".grove" / "accounts" / "org" / "claude"
    assert (folder / ".login-ran").read_text(encoding="utf-8") == f"{folder} auth login\n"
    assert "signed in" in out
    assert 'No account "nope"' in sb.grove("account", "login", "nope", ok=False).text
    assert "no sign-in of its own" in sb.grove("account", "login", "default", ok=False).text


def test_a_named_account_without_agent_isolates_the_default_agent_claude(sb, repo, grove_mod, fakes, monkeypatch):
    """A named account like {"org": {}} omits agent, yet still resolves to default_agent()'s isolation."""
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    configure(sb, accounts={"org": {}, "default": {}}, accountFor={"scopes": {"work": "org"}})
    assert grove_mod.account_isolation({"name": "org"}) == "claude-config"
    assert grove_mod.account_isolation({"name": "default"}) is None
    assert grove_mod.claude_homes() == [sb.home / ".claude", sb.home / ".grove" / "accounts" / "org" / "claude"]
    assert "claude-config" in sb.grove("account").out

    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    with pytest.raises(grove_mod.Fail) as e:
        grove_mod.herdr_open("demo", path, "1/1")
    assert "grove account login org" in str(e.value) and "none uses another account" in str(e.value)
    assert not (sb.home / ".claude.json").exists()

    with pytest.raises(grove_mod.Fail) as e:
        grove_mod.herdr_open("demo", path, "1/1", agent="agy")
    assert "keeps Claude Code apart" in str(e.value)

    folder = sb.home / ".grove" / "accounts" / "org" / "claude"
    (folder / ".credentials.json").write_text("{}", encoding="utf-8")
    assert grove_mod.herdr_open("demo", path, "1/1")
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert f"CLAUDE_CONFIG_DIR={folder}" in create
    assert json.loads((folder / ".claude.json").read_text(encoding="utf-8"))["projects"][str(path)]["hasTrustDialogAccepted"]
    assert not (sb.home / ".claude.json").exists()


def test_a_named_account_without_agent_isolates_the_default_agent_agy(sb, repo, grove_mod, monkeypatch):
    """When config.json sets agent=agy, a named account omitting agent gets agy-state isolation."""
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    configure(sb, agent="agy", accounts={"org": {}, "default": {}}, accountFor={"scopes": {"work": "org"}})
    assert grove_mod.account_isolation({"name": "org"}) == "agy-state"
    assert grove_mod.account_isolation({"name": "default"}) is None
    signed, todo = grove_mod.account_signed_in({"name": "org"})
    assert not signed and "grove account login org" in todo
    assert "keeps Antigravity apart" in grove_mod.isolation_refusal({"name": "org"}, "claude")

    sign_in_agy(sb)
    assert grove_mod.account_signed_in({"name": "org"}) == (True, "")


def test_account_json_gives_each_accounts_own_state_folder(sb, repo, grove_mod, capsys):
    run = lambda: (grove_mod.cmd_account(argparse.Namespace(action=None, name=None, json=True)), json.loads(capsys.readouterr().out))[1]
    assert run() == {"accounts": []}
    configure(sb, accounts={
        "default": {},
        "org": {"agent": "agy", "isolate": "agy-state"},
        "team": {"agent": "claude"},
        "gate": {"agent": "agy", "command": "agy-gateway", "state": "~/gate-state"},
        "plain": {"agent": "agy", "command": "agy-gateway"},
    })
    got = {a["name"]: (a["agent"], a["state"]) for a in run()["accounts"]}
    home = grove_mod.STATE_DIR / "accounts"
    assert got["org"] == ("agy", str(home / "org" / "antigravity-cli"))
    assert got["team"] == ("claude", str(home / "team" / "claude"))
    assert got["gate"] == ("agy", str(Path(os.path.expanduser("~/gate-state"))))
    assert got["plain"] == ("agy", None)
    assert got["default"][1] is None
