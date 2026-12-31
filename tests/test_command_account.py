"""An account with a "command": the agent of its repos is started through a program of the person's own (a
gateway, a wrapper), never directly. Everything is fake: an agy that only prints, wrapper scripts that call it
by name the way a real wrapper does, a real interactive bash with an rc file of our own. No real agent starts
and no gateway is contacted. Accounts without "command" are covered by test_accounts.py and stay as they are."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys

import pytest

from test_accounts import configure, fake_program
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_limits import fixture
from test_switch import worktree_env  # noqa: F401 (fixture)
from test_switch_agent import kind, started, switch

pytestmark = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="the shim and the wrappers are POSIX shell scripts")

KEY = "sk-fake-gateway-key-77"


def wrapper(sb, name="agy-gateway", body='command agy "$@"\n') -> str:
    """A wrapper as a person writes one: it sets its own sign-in, then calls the agent by name."""
    f = sb.bin / name
    f.write_text("#!/bin/bash\n" + f"export GATEWAY_KEY={KEY}\n" + body, encoding="utf-8")
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return name


def fake_agy(sb) -> None:
    fake_program(sb, "agy", 'echo "REAL-AGY key=${GATEWAY_KEY:-none} args=$*"\n')


def client(sb, **extra) -> dict:
    acct = {"agent": "agy", "command": "agy-gateway", **extra}
    configure(sb, accounts={"client": acct, "default": {}}, accountFor={"repos": {"demo": "client"}})
    return acct


@pytest.fixture
def bash_shell(monkeypatch):
    monkeypatch.setenv("SHELL", shutil.which("bash"))


def bindir(sb):
    return sb.home / ".grove" / "accounts" / "client" / "bin"


def open_demo(sb, g):
    sb.grove("new-quick", "demo", "Plain")
    return g.herdr_open("demo", sb.dev / "demo" / "quick-Plain", "1/1")


def workspace_path(fakes) -> str:
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    return next(x for x in create if x.startswith("PATH="))[5:]


def starts(fakes):
    return [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]


def nothing_started(fakes) -> bool:
    return not [c for c in fakes.calls if c[:3] in (("herdr", "workspace", "create"), ("herdr", "agent", "start"))]


# --- the setting itself (8) -------------------------------------------------------------------

@pytest.mark.parametrize("acct,why", [
    ({"agent": "agy", "command": 5}, "the program to run"),
    ({"agent": "agy", "command": []}, "the program to run"),
    ({"agent": "agy", "command": ["ok", 3]}, "the program to run"),
    ({"agent": "agy", "command": ""}, "names no program"),
    ({"agent": "agy", "command": "agy-gateway --profile x"}, "Arguments go in a list"),
    ({"agent": "agy", "command": "bin/gateway"}, "neither a name on PATH nor an absolute path"),
    ({"command": "gw"}, 'needs "agent"'),
    ({"agent": "nope", "command": "gw"}, "nope"),
    ({"agent": "agy", "command": "gw", "login": ["x"]}, "signs in itself"),
    ({"agent": "agy", "command": "gw", "isolate": "claude-config"}, "keeps Claude Code apart"),
])
def test_a_bad_command_is_refused_when_the_config_is_read(sb, repo, acct, why):
    configure(sb, accounts={"client": acct}, accountFor={})
    assert why in sb.grove("policy", ok=False).text


def test_the_default_account_takes_no_command(sb, repo):
    configure(sb, accounts={"default": {"agent": "agy", "command": "gw"}}, accountFor={})
    assert 'no "command"' in sb.grove("policy", ok=False).text


def test_a_command_is_a_string_or_a_list_with_no_shell_and_only_a_leading_tilde(sb, repo, grove_mod):
    configure(sb, accounts={"a": {"agent": "agy", "command": "~/bin/my gw"},
                            "b": {"agent": "agy", "command": ["~/gw", "--profile", "$HOME", "~/x", "~", "a b;c"]},
                            "c": {"agent": "agy", "command": "gw"}})
    accts = grove_mod.accounts_config()["accounts"]
    home = str(sb.home)
    assert accts["a"]["command"] == [f"{home}/bin/my gw"]  # a string is the one program, spaces and all
    assert accts["b"]["command"] == [f"{home}/gw", "--profile", "$HOME", f"{home}/x", "~", "a b;c"]  # nothing else is expanded
    assert accts["c"]["command"] == ["gw"]


def test_without_a_command_nothing_changes(sb, repo, grove_mod, fakes):
    configure(sb, accounts={"org": {"agent": "claude"}, "default": {}}, accountFor={"repos": {"demo": "org"}})
    assert "COMMAND" not in sb.grove("account").out and " via " not in sb.grove("policy").out
    acct = grove_mod.account_for(grove_mod.find_repo("demo"))
    assert "command" not in acct and grove_mod.account_isolation(acct) == "claude-config"


def test_a_missing_command_starts_nothing_and_does_not_fall_back(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    client(sb)
    with pytest.raises(grove_mod.Fail) as e:
        open_demo(sb, grove_mod)
    assert "agy-gateway was not found" in str(e.value) and "none uses another account" in str(e.value)
    assert nothing_started(fakes)
    (sb.bin / "agy-gateway").write_text("#!/bin/sh\n", encoding="utf-8")  # there, but not executable
    with pytest.raises(grove_mod.Fail, match="not executable"):
        grove_mod.herdr_open("demo", sb.dev / "demo" / "quick-Plain", "1/1")
    assert nothing_started(fakes)


def test_on_windows_a_command_account_is_refused_clearly(sb, repo, grove_mod, monkeypatch):
    client(sb)
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", True)
    with pytest.raises(grove_mod.Fail, match="needs a POSIX shell, and Windows has not"):
        grove_mod.account_env_for_account(grove_mod.account_for(grove_mod.find_repo("demo")), "agy", "demo runs on account client")


# --- starting through the command (1, 2, 9) -----------------------------------------------------

def test_herdr_starts_agy_through_the_shim_which_runs_the_command(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    assert open_demo(sb, grove_mod)
    pathvar = workspace_path(fakes)
    assert pathvar.split(os.pathsep)[0] == str(bindir(sb))
    assert kind(started(fakes)) == "agy"
    # what herdr's `agy` runs in that shell: the wrapper, which sets its key and reaches the real agy
    out = subprocess.run(["agy", "--continue"], env={**sb.env, "PATH": pathvar}, capture_output=True, text=True, cwd=sb.root)
    assert out.stdout.strip() == f"REAL-AGY key={KEY} args=--continue" and out.returncode == 0


def test_a_wrapper_that_calls_the_agent_by_name_never_loops_back_into_the_shim(sb, repo, grove_mod, fakes, bash_shell):
    """`command agy "$@"` in the wrapper: our folder, and every other account's, are off PATH by then."""
    fake_agy(sb)
    wrapper(sb, body='echo "PATH=$PATH" >&2\ncommand agy "$@"\n')
    configure(sb, accounts={"client": {"agent": "agy", "command": "agy-gateway"},
                            "other": {"agent": "agy", "isolate": "env", "env": {"K": {"secret": "k"}}}, "default": {}},
              accountFor={"repos": {"demo": "client"}})
    other_bin = sb.home / ".grove" / "accounts" / "other" / "bin"
    other_bin.mkdir(parents=True)
    fake = other_bin / "agy"
    fake.write_text("#!/bin/sh\necho OTHER-ACCOUNTS-SHIM\n", encoding="utf-8")
    fake.chmod(0o755)
    assert open_demo(sb, grove_mod)
    # a workspace of the client account that has the other's folder on its PATH too, ours spelled with a trailing slash
    pathvar = workspace_path(fakes).replace(str(bindir(sb)), str(bindir(sb)) + "/", 1) + os.pathsep + str(other_bin)
    out = subprocess.run(["agy", "-x"], env={**sb.env, "PATH": pathvar}, capture_output=True, text=True, cwd=sb.root, timeout=20)
    assert out.stdout.strip() == f"REAL-AGY key={KEY} args=-x", out.stderr
    assert str(bindir(sb)) not in out.stderr and str(other_bin) not in out.stderr


def test_a_command_that_still_finds_the_shim_is_stopped_not_looped(sb, repo, grove_mod, fakes, bash_shell):
    """A wrapper that puts our folder back on PATH finds the shim again: exit 97, no endless loop."""
    fake_agy(sb)
    wrapper(sb, body=f'PATH={bindir(sb)}:$PATH agy "$@"\n')
    client(sb)
    assert open_demo(sb, grove_mod)
    out = subprocess.run([str(bindir(sb) / "agy")], env={**sb.env, "PATH": f"{bindir(sb)}{os.pathsep}{sb.env['PATH']}"},
                         capture_output=True, text=True, cwd=sb.root, timeout=20)
    assert out.returncode == 97 and "would never end" in out.stderr and "REAL-AGY" not in out.stdout


def test_the_shim_is_private_and_the_wrappers_key_is_never_read_or_shown(sb, repo, grove_mod, fakes, bash_shell, capsys):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    assert open_demo(sb, grove_mod)
    shim = bindir(sb) / "agy"
    assert stat.S_IMODE(shim.stat().st_mode) == 0o700
    assert KEY not in shim.read_text(encoding="utf-8")
    seen = capsys.readouterr()
    assert KEY not in json.dumps(fakes.calls) + seen.out + seen.err + sb.grove("account").text + sb.grove("policy").text


def test_arguments_of_the_command_are_never_printed(sb, repo, grove_mod, fakes, bash_shell):
    """The command's arguments are the person's: listings and messages name the program and nothing after it."""
    fake_agy(sb)
    wrapper(sb)
    configure(sb, accounts={"client": {"agent": "agy", "command": ["agy-gateway", f"--key={KEY}"]}, "default": {}},
              accountFor={"repos": {"demo": "client"}})
    for cmd in ("account", "policy", "board"):
        assert KEY not in sb.grove(cmd).text
    assert "agy-gateway" in sb.grove("account").out and " via agy-gateway" in sb.grove("policy").out
    configure(sb, accounts={"client": {"agent": "agy", "command": ["missing-gw", f"--key={KEY}"]}, "default": {}})
    with pytest.raises(grove_mod.Fail) as e:
        open_demo(sb, grove_mod)
    assert KEY not in str(e.value)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Antigravity's isolation (bwrap) is Linux only")
def test_a_command_account_may_keep_its_own_state_folder_under_bwrap(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    fake_program(sb, "bwrap", 'printf "%s\\n" "$@" > "$BWRAP_LOG"\n')
    client(sb, isolate="agy-state")
    assert open_demo(sb, grove_mod)
    text = (bindir(sb) / "agy").read_text(encoding="utf-8")
    assert "bwrap --dev-bind / /" in text and str(sb.bin / "agy-gateway") in text
    assert (sb.home / ".grove" / "accounts" / "client" / "antigravity-cli").is_dir()
    assert grove_mod.account_signed_in({"name": "client", **grove_mod.accounts_config()["accounts"]["client"]}) == (True, "")


# --- the person's own shell must not win (3) ------------------------------------------------------

def rc(sb, text):
    (sb.home / ".bashrc").write_text(text, encoding="utf-8")


def test_an_interactive_shell_that_resolves_agy_to_the_shim_is_accepted(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, "export FOO=1\nalias ll='ls -l'\n")
    assert open_demo(sb, grove_mod)


def test_a_path_line_in_the_rc_file_that_puts_the_real_agy_first_is_refused(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, f'export PATH="{sb.bin}:$PATH"\n')  # the real agy's folder, put in front of ours
    with pytest.raises(grove_mod.Fail) as e:
        open_demo(sb, grove_mod)
    assert "puts" in str(e.value) and str(sb.bin) in str(e.value) and "No agent was started" in str(e.value)
    assert nothing_started(fakes)


def test_an_alias_that_only_adds_an_option_is_allowed_and_the_option_reaches_the_agent(sb, repo, grove_mod, fakes, bash_shell):
    """The person's rc has a PATH line (no agent in that folder) and alias agy='agy --some-flag'."""
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    local = sb.home / ".local" / "bin"
    local.mkdir(parents=True)
    rc(sb, 'export PATH="$HOME/.local/bin:$PATH"\nalias agy=\'agy --some-flag\'\necho "rc says hello"\n')
    assert open_demo(sb, grove_mod)
    out = subprocess.run(["bash", "-i", "-c", "agy go"], env={**sb.env, "PATH": workspace_path(fakes)}, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, cwd=sb.root, timeout=30)
    assert f"REAL-AGY key={KEY} args=--some-flag go" in out.stdout   # through the command, the option passed on


def test_the_same_with_an_agent_in_the_path_folder_is_refused(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    local = sb.home / ".local" / "bin"
    local.mkdir(parents=True)
    shutil.copy(sb.bin / "agy", local / "agy")
    rc(sb, 'export PATH="$HOME/.local/bin:$PATH"\nalias agy=\'agy --some-flag\'\n')
    with pytest.raises(grove_mod.Fail, match="puts .*first") as e:
        open_demo(sb, grove_mod)
    assert str(local) in str(e.value) and nothing_started(fakes)


@pytest.mark.parametrize("alias", ["alias agy='other-agy --some-flag'", "alias agy='agy; echo hi'", "alias agy='agy $(id)'",
                                   "alias agy='agy sub'", "alias agy='env agy -x'", "alias agy='agy -x | cat'"])
def test_any_other_alias_for_the_agent_is_refused(sb, repo, grove_mod, fakes, bash_shell, alias):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, alias + "\n")
    with pytest.raises(grove_mod.Fail, match="alias for agy") as e:
        open_demo(sb, grove_mod)
    assert "No agent was started" in str(e.value) and nothing_started(fakes)


def test_what_the_rc_file_prints_is_not_taken_for_the_answer(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, f'echo "{sb.bin}/agy"\necho "alias agy=\'x\'"\nPROMPT_COMMAND=\'echo "{sb.bin}/agy"\'\n')
    assert open_demo(sb, grove_mod)
    rc(sb, f'export PATH="{sb.bin}:$PATH"\n')   # and a real fault is still found among noise
    why = grove_mod.shim_wins(bindir(sb), "agy", {**sb.env, "PATH": f"{bindir(sb)}{os.pathsep}{sb.env['PATH']}"})
    assert why and "puts" in why


def test_a_slow_rc_file_ends_in_a_clear_reason(sb, repo, grove_mod, fakes, bash_shell, monkeypatch):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, "sleep 20\n")
    monkeypatch.setattr(grove_mod, "SHIM_CHECK_TIMEOUT", 1)
    with pytest.raises(grove_mod.Fail, match="did not say which agy it would run within 1 seconds") as e:
        open_demo(sb, grove_mod)
    assert "startup files are slow" in str(e.value) and nothing_started(fakes)


def test_a_shell_that_ends_before_answering_is_refused(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, "exit 0\n")
    with pytest.raises(grove_mod.Fail, match="did not answer which agy"):
        open_demo(sb, grove_mod)


def test_a_shell_function_for_the_agent_is_refused(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, 'agy() { command agy --some-flag "$@"; }\n')
    with pytest.raises(grove_mod.Fail, match="function or command for agy"):
        open_demo(sb, grove_mod)
    assert nothing_started(fakes)


def test_a_shell_that_cannot_be_asked_is_a_refusal_too(sb, repo, grove_mod, fakes, monkeypatch):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    odd = sb.root / "bash"  # named like a covered shell, but it ends before answering
    odd.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    odd.chmod(0o755)
    monkeypatch.setenv("SHELL", str(odd))
    with pytest.raises(grove_mod.Fail, match="did not answer which agy"):
        open_demo(sb, grove_mod)
    assert nothing_started(fakes)


# --- other repos and other agents stay as they are -------------------------------------------------

def test_other_repos_start_exactly_as_before(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    sb.add_repo("mine", scope="personal")
    client(sb)
    sb.grove("new-quick", "mine", "Plain")
    assert grove_mod.herdr_open("mine", sb.dev / "mine" / "quick-Plain", "1/1")
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert "--env" not in create and not (sb.home / ".grove" / "accounts").exists()


def test_the_accounts_command_runs_only_its_own_agent(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    sb.grove("new-quick", "demo", "Plain")
    with pytest.raises(grove_mod.Fail, match="runs only Antigravity, through its own command, not Claude Code"):
        grove_mod.herdr_open("demo", sb.dev / "demo" / "quick-Plain", "1/1", agent="claude")
    assert grove_mod.worktree_agent(sb.dev / "demo" / "quick-Plain") == "agy"
    assert nothing_started(fakes)


# --- switch and failover keep to the repo's account (4) --------------------------------------------

def test_switch_without_account_keeps_to_the_repos_command_account_or_refuses(sb, repo, grove_mod):
    client(sb)
    entry = grove_mod.find_repo("demo")
    acct, _ = grove_mod.resolve_switch_account(entry, "agy", None)
    assert acct["name"] == "client" and acct["command"]
    with pytest.raises(grove_mod.Fail) as e:  # not "default" with a note: the work does not move to another account
        grove_mod.resolve_switch_account(entry, "claude", None)
    assert "runs only Antigravity" in str(e.value) and "does not go to another account" in str(e.value)
    with pytest.raises(grove_mod.Fail, match="does not go out through account default"):
        grove_mod.resolve_switch_account(entry, "agy", "default")
    assert grove_mod.resolve_switch_account(entry, "agy", "client")[0]["name"] == "client"


def test_a_repo_with_a_plain_account_switches_to_default_as_it_always_did(sb, repo, grove_mod):
    configure(sb, accounts={"org": {"agent": "agy"}, "default": {}}, accountFor={"repos": {"demo": "org"}})
    entry = grove_mod.find_repo("demo")
    assert grove_mod.resolve_switch_account(entry, "claude", None)[0]["name"] == "default"
    assert grove_mod.resolve_switch_account(entry, "agy", "default")[0]["name"] == "default"


def test_failover_never_moves_a_command_repo_to_another_agent_and_says_why_once(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, accounts={"client": {"agent": "claude", "command": "gw"}, "default": {}}, accountFor={"repos": {"demo": "client"}},
              failover={"rules": [{"from": "claude", "to": "agy"}]})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("claude"))
    assert grove_mod.failover_sweep(wait=0)["failedOver"] == [] and not starts(fakes)
    (event,) = [e for e in grove_mod.failover_timeline() if e["event"] == "refused"]
    assert "account client" in event["why"] and "not moved" in event["why"]
    grove_mod.failover_sweep(wait=0)
    assert len([e for e in grove_mod.failover_timeline() if e["event"] == "refused"]) == 1  # once, not at each sweep
    assert not grove_mod.failover_state()
    assert ("herdr", "pane", "close", "w1:p1") not in fakes.calls


def test_failover_to_another_account_does_not_take_a_command_repos_work_out(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, accounts={"client": {"agent": "claude", "command": "gw"}, "other": {}, "default": {}},
              accountFor={"repos": {"demo": "client"}}, failover={"rules": [{"from": "claude", "to": "claude", "account": "other"}]})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("claude"))
    assert grove_mod.failover_sweep(wait=0)["failedOver"] == [] and not starts(fakes)
    (event,) = [e for e in grove_mod.failover_timeline() if e["event"] == "refused"]
    assert "moves it to account other" in event["why"]


def test_failover_of_a_repo_on_a_plain_account_still_goes_to_default_as_before(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, accounts={"org": {"agent": "claude"}, "default": {}}, accountFor={"repos": {"demo": "org"}},
              failover={"rules": [{"from": "claude", "to": "agy"}]})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("claude"))
    assert grove_mod.failover_sweep(wait=0)["failedOver"] == ["demo/PROJ-5-Thing"]
    (item,) = grove_mod.failover_state().values()
    assert item["account"] == "default"


# --- resume (5, 7) ------------------------------------------------------------------------------------

def test_a_restart_never_continues_a_conversation_the_accounts_share(grove_mod):
    plain = {"name": "client", "agent": "agy", "command": ["gw"]}
    assert "could continue another account's" in grove_mod.resume_unsafe(plain, "agy")
    assert "agy-state" in grove_mod.resume_unsafe(plain, "agy")
    assert grove_mod.resume_unsafe({**plain, "isolate": "agy-state"}, "agy") is None  # its own state folder: its own newest conversation
    assert grove_mod.resume_unsafe({**plain, "agent": "claude"}, "claude") is None  # by the recorded session id
    assert grove_mod.resume_unsafe({**plain, "agent": "codex"}, "codex")  # resume --last
    assert grove_mod.resume_unsafe({"name": "org", "agent": "agy"}, "agy") is None  # no command: as it was
    assert grove_mod.resume_unsafe(None, "agy") is None


def test_restart_agent_refuses_before_it_touches_the_pane(sb, grove_mod, fakes, worktree_env):
    configure(sb, accounts={"client": {"agent": "agy", "command": "gw"}, "default": {}}, accountFor={"repos": {"demo": "client"}})
    pane = {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}
    with pytest.raises(grove_mod.Fail, match="was not restarted .*nothing was changed"):
        grove_mod.restart_agent(worktree_env, pane, "plan")
    assert not [c for c in fakes.calls if c[:2] == ("herdr", "pane") and c[2] in ("send-text", "send-keys")]


def restart_setup(sb, grove_mod, monkeypatch, **extra):
    state = sb.root / "gw-state"   # the command's own folder (its "state"), so a restart may continue in it: no bwrap, any OS
    state.mkdir()
    configure(sb, accounts={"client": {"agent": "agy", "command": "agy-gateway", "state": str(state), **extra}, "default": {}},
              accountFor={"repos": {"demo": "client"}})
    monkeypatch.setenv("SHELL", shutil.which("bash"))
    monkeypatch.setattr(grove_mod, "pane_runs_agent", lambda pid, kind: False)
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)


def test_restart_agent_puts_the_start_script_first_again_and_continues_in_its_own_state(sb, grove_mod, fakes, worktree_env, monkeypatch):
    """A pane opened before the command was configured has no start script on its PATH: the restart exports it."""
    fake_agy(sb)
    wrapper(sb)
    restart_setup(sb, grove_mod, monkeypatch)
    grove_mod.restart_agent(worktree_env, {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}, "ask")
    typed = [c[4] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]
    assert any(t.startswith(f"export PATH={bindir(sb)}:") for t in typed), typed
    assert "--continue" in started(fakes)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Antigravity's isolation (bwrap) is Linux only")
def test_restart_agent_of_an_agy_state_command_account_continues_in_its_own_state(sb, grove_mod, fakes, worktree_env, monkeypatch):
    fake_agy(sb)
    wrapper(sb)
    fake_program(sb, "bwrap", "true\n")
    configure(sb, accounts={"client": {"agent": "agy", "command": "agy-gateway", "isolate": "agy-state"}, "default": {}},
              accountFor={"repos": {"demo": "client"}})
    monkeypatch.setenv("SHELL", shutil.which("bash"))
    monkeypatch.setattr(grove_mod, "pane_runs_agent", lambda pid, kind: False)
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)
    grove_mod.restart_agent(worktree_env, {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}, "ask")
    assert "--continue" in started(fakes)


def test_restart_agent_refuses_before_quitting_when_the_command_is_gone_or_the_shell_would_win(sb, grove_mod, fakes, worktree_env, monkeypatch):
    fake_agy(sb)
    restart_setup(sb, grove_mod, monkeypatch)   # agy-gateway does not exist
    pane = {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}
    with pytest.raises(grove_mod.Fail, match="agy-gateway was not found.*Nothing was changed"):
        grove_mod.restart_agent(worktree_env, pane, "ask")
    wrapper(sb)
    rc(sb, "alias agy='other'\n")
    with pytest.raises(grove_mod.Fail, match="alias for agy.*Nothing was changed"):
        grove_mod.restart_agent(worktree_env, pane, "ask")
    assert not [c for c in fakes.calls if c[:2] == ("herdr", "pane") and c[2] in ("send-text", "send-keys")]
    assert not starts(fakes)


def test_agy_under_a_bash_parent_is_still_the_agent(grove_mod, monkeypatch):
    """The wrapper is a bash script: herdr's process list holds bash and, under it, agy."""
    info = {"process_info": {"shell_pid": 1, "foreground_processes": [
        {"pid": 10, "name": "bash", "argv": ["/bin/bash", "/home/x/bin/agy-gateway", "--continue"]},
        {"pid": 11, "name": "agy", "argv": ["/home/x/.local/bin/agy", "--continue"]}]}}
    monkeypatch.setattr(grove_mod, "herdr", lambda *a, **k: info)
    assert grove_mod.pane_runs_agent("p1", "agy")
    only_bash = {"process_info": {"foreground_processes": [{"pid": 10, "name": "bash", "argv": ["/bin/bash", "agy-gateway"]}]}}
    monkeypatch.setattr(grove_mod, "herdr", lambda *a, **k: only_bash)
    assert not grove_mod.pane_runs_agent("p1", "agy")


# --- showing it, and login (5) -------------------------------------------------------------------------

def test_policy_and_account_show_the_command_but_only_when_there_is_one(sb, repo, grove_mod, fakes):
    client(sb)
    assert "client (repo demo) via agy-gateway" in sb.grove("policy").out
    listing = sb.grove("account").out
    assert "COMMAND" in listing and "agy-gateway" in listing and "client" in listing
    assert json.loads(sb.grove("info", "--json").out)["accounts"] == {"demo": "client"}


def test_account_login_is_refused_for_a_command_account(sb, repo):
    client(sb)
    assert "signs in itself" in sb.grove("account", "login", "client", ok=False).text


# --- the usage meter (6) ---------------------------------------------------------------------------------

def test_the_start_script_marks_its_sessions_for_the_status_line(sb, repo, grove_mod, fakes, bash_shell):
    """scripts/statusline.ts reads GROVE_ACCOUNT_COMMAND, set here for the command and what it starts, and
    keeps the person's plan limits away from that session (test/bridge.test.ts)."""
    fake_agy(sb)
    wrapper(sb, body='echo "marker=$GROVE_ACCOUNT_COMMAND"\n')
    client(sb)
    assert open_demo(sb, grove_mod)
    out = subprocess.run([str(bindir(sb) / "agy")], env={**sb.env, "PATH": f"{bindir(sb)}{os.pathsep}{sb.env['PATH']}"},
                         capture_output=True, text=True, cwd=sb.root)
    assert out.stdout.strip() == "marker=client"


# --- the real shape: a list with an argument, whose wrapper runs a second wrapper (brief) -------------

def test_a_wrapper_with_an_argument_that_runs_a_second_wrapper_that_calls_agy(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    fake_program(sb, "bwrap", 'while [ "$1" != "--" ]; do shift; done; shift; exec "$@"\n')
    inner = sb.bin / "inner-wrapper"
    inner.write_text(f"#!/bin/bash\nexport GATEWAY_KEY={KEY}\ncommand agy \"$@\"\n", encoding="utf-8")
    inner.chmod(0o755)
    outer = sb.bin / "agy-as"   # agy-as <who> ...: runs the inner wrapper in bwrap with its own state folder
    outer.write_text('#!/bin/bash\nwho=$1; shift\necho "who=$who" >&2\nexec bwrap --bind /a /b -- inner-wrapper "$@"\n', encoding="utf-8")
    outer.chmod(0o755)
    configure(sb, accounts={"client": {"agent": "agy", "command": ["agy-as", "client"]}, "default": {}}, accountFor={"repos": {"demo": "client"}})
    assert open_demo(sb, grove_mod)
    out = subprocess.run(["agy", "--continue"], env={**sb.env, "PATH": workspace_path(fakes)}, capture_output=True, text=True, cwd=sb.root, timeout=20)
    assert out.stdout.strip() == f"REAL-AGY key={KEY} args=--continue", out.stderr
    assert "who=client" in out.stderr and str(bindir(sb)) not in out.stderr


# --- folder trust goes where the account's agent reads it ------------------------------------------------

def trusted(settings) -> list:
    return json.loads(settings.read_text(encoding="utf-8")).get("trustedWorkspaces", []) if settings.exists() else []


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Antigravity's isolation (bwrap) is Linux only")
def test_an_agy_state_account_is_trusted_in_its_own_settings_not_the_persons(sb, repo, grove_mod, fakes, bash_shell, monkeypatch):
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    configure(sb, accounts={"org": {"agent": "agy", "isolate": "agy-state"}, "default": {}}, accountFor={"repos": {"demo": "org"}})
    fake_program(sb, "agy", "echo agy\n")
    fake_program(sb, "bwrap", "true\n")
    state = sb.home / ".grove" / "accounts" / "org" / "antigravity-cli"
    state.mkdir(parents=True)
    (state / "antigravity-oauth-token").write_text("marker", encoding="utf-8")
    (state / "settings.json").write_text(json.dumps({"model": "m", "trustedWorkspaces": ["/old"]}), encoding="utf-8")
    sb.grove("new-quick", "demo", "Plain")
    path = sb.dev / "demo" / "quick-Plain"
    assert grove_mod.herdr_open("demo", path, "1/1")
    data = json.loads((state / "settings.json").read_text(encoding="utf-8"))
    assert data["trustedWorkspaces"] == ["/old", str(path)] and data["model"] == "m"   # only the worktree, the rest kept
    assert (state / "antigravity-oauth-token").read_text(encoding="utf-8") == "marker"   # the sign-in is not touched
    assert not (sb.home / ".gemini" / "antigravity-cli" / "settings.json").exists()      # the person's own is not written


def test_a_command_account_with_a_state_folder_is_trusted_there_and_may_resume(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    state = sb.root / "gw-state"
    state.mkdir()
    client(sb, state=str(state))
    assert grove_mod.resume_unsafe({"name": "client", **grove_mod.accounts_config()["accounts"]["client"]}, "agy") is None
    assert open_demo(sb, grove_mod)
    path = sb.dev / "demo" / "quick-Plain"
    assert trusted(state / "settings.json") == [str(path)]                                # the worktree only, not its parent
    assert not (sb.home / ".gemini" / "antigravity-cli" / "settings.json").exists()


def test_a_command_account_without_a_state_folder_writes_no_trust_and_says_so_once(sb, repo, grove_mod, fakes, bash_shell, capsys):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    assert open_demo(sb, grove_mod)
    sb.grove("new-quick", "demo", "Second")
    assert grove_mod.herdr_open("demo", sb.dev / "demo" / "quick-Second", "1/1", focus=False) is not None
    assert not (sb.home / ".gemini" / "antigravity-cli" / "settings.json").exists()
    err = capsys.readouterr().err
    assert err.count("may ask") == 1


def test_a_state_folder_that_does_not_exist_is_not_created(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb, state="~/gw-state")
    assert open_demo(sb, grove_mod)
    assert not (sb.home / "gw-state").exists()
    assert grove_mod.accounts_config()["accounts"]["client"]["state"] == str(sb.home / "gw-state")


@pytest.mark.parametrize("acct,why", [({"agent": "agy", "state": "/x"}, 'goes with "command"'),
                                      ({"agent": "agy", "command": "gw", "state": "rel/x"}, "absolute folder"),
                                      ({"agent": "agy", "command": "gw", "state": 3}, "absolute folder"),
                                      ({"agent": "agy", "command": "gw", "state": "/x", "isolate": "agy-state"}, "name the folder themselves"),
                                      ({"agent": "codex", "command": "gw", "state": "/x"}, "Claude Code or Antigravity")])
def test_a_bad_state_is_refused(sb, repo, acct, why):
    configure(sb, accounts={"client": acct}, accountFor={})
    assert why in sb.grove("policy", ok=False).text


def test_a_claude_command_account_with_state_resumes_its_own_session_on_a_mode_restart(sb, grove_mod, fakes, worktree_env, monkeypatch):
    wrapper(sb, name="claude-gateway")
    state = sb.root / "claude-state"
    sid = "33333333-3333-3333-3333-333333333333"
    (state / "projects" / "x").mkdir(parents=True)
    (state / "projects" / "x" / f"{sid}.jsonl").write_text("{}\n", encoding="utf-8")
    configure(sb, accounts={"client": {"agent": "claude", "command": "claude-gateway", "state": str(state)}, "default": {}},
              accountFor={"repos": {"demo": "client"}})
    monkeypatch.setenv("SHELL", shutil.which("bash"))
    monkeypatch.setattr(grove_mod, "pane_runs_agent", lambda pid, kind: False)
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)
    assert state in grove_mod.claude_homes() and grove_mod.claude_home_for(worktree_env) == state
    grove_mod.restart_agent(worktree_env, {"agent": "claude", "pane_id": "w1:p1", "workspace": "w", "session": sid}, "ask")
    call = started(fakes)
    assert list(call[call.index("--") + 1:call.index("--") + 3]) == ["--resume", sid]


def test_a_shell_the_check_does_not_cover_is_refused(sb, repo, grove_mod, fakes, monkeypatch):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    fish = sb.root / "fish"
    fish.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fish.chmod(0o755)
    monkeypatch.setenv("SHELL", str(fish))
    with pytest.raises(grove_mod.Fail, match="can only ask bash or zsh .* this shell is fish"):
        open_demo(sb, grove_mod)
    assert nothing_started(fakes)


# --- the pane gets what the check tested (the herdr server's own mise and direnv state) --------

def restores_path(sb, var: str) -> None:
    """A startup file that rebuilds PATH from what a variable saved, as mise's hook does."""
    rc(sb, f'if [ -n "${var}" ]; then PATH="${var}:{bindir(sb)}"; fi\n')


def server(sb, fakes, **extra) -> None:
    """A herdr server started from a shell of its own: every pane inherits its environment."""
    fakes.server_env = {**os.environ, **extra}


def created(fakes) -> tuple:
    return [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]


def test_a_herdr_server_holding_mise_state_still_gives_a_pane_that_runs_the_start_script(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    restores_path(sb, "__MISE_ORIG_PATH")
    server(sb, fakes, __MISE_ORIG_PATH=str(sb.bin), __MISE_DIFF="x", DIRENV_DIFF="x")
    assert open_demo(sb, grove_mod)
    env = created(fakes)
    for name in ("__MISE_ORIG_PATH", "__MISE_DIFF", "__MISE_SESSION", "__MISE_EXE", "DIRENV_DIFF", "DIRENV_DIR"):
        assert f"{name}=" in env
    assert starts(fakes)


def test_the_check_asks_with_the_environment_it_is_given(sb, repo, grove_mod, fakes, bash_shell, monkeypatch):
    """Nothing is taken out before the shell is asked: with mise's variable set it rebuilds PATH and the answer says
    so; empty, as the workspace gets it, it does not. A person's own direnv settings are not touched."""
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    assert open_demo(sb, grove_mod)
    restores_path(sb, "__MISE_ORIG_PATH")
    env = {**sb.env, "PATH": f"{bindir(sb)}{os.pathsep}{sb.env['PATH']}"}
    assert grove_mod.shim_wins(bindir(sb), "agy", {**env, "__MISE_ORIG_PATH": str(sb.bin)})
    assert grove_mod.shim_wins(bindir(sb), "agy", {**env, "__MISE_ORIG_PATH": ""}) is None
    monkeypatch.setenv("__MISE_SOMETHING_NEW", "1")
    monkeypatch.setenv("DIRENV_CONFIG", "/x")
    got = grove_mod.script_env(bindir(sb))
    assert "__MISE_SOMETHING_NEW=" in got and not [kv for kv in got if kv.startswith("DIRENV_CONFIG")]


def test_a_pane_that_would_run_the_plain_agent_gets_no_agent_and_says_why(sb, repo, grove_mod, fakes, bash_shell, capsys):
    """Any other cause: the pane's own shell is asked before anything is started there."""
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    restores_path(sb, "SAVED_PATH")
    server(sb, fakes, SAVED_PATH=str(sb.bin))
    with pytest.raises(grove_mod.Fail, match="in the pane itself, bash runs .*/agy when agy is typed") as e:
        open_demo(sb, grove_mod)
    assert "No agent was started" in str(e.value) and not starts(fakes)
    assert ("herdr", "workspace", "close", "w10") in fakes.calls and not fakes.workspaces
    assert not list((sb.home / ".grove" / "pane-checks").iterdir())


def test_the_pane_check_leaves_the_persons_alias_in_the_pane(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    rc(sb, "alias agy='agy --mine'\n")
    assert open_demo(sb, grove_mod)
    typed = [c[4] for c in fakes.calls if c[:3] == ("herdr", "pane", "run")]
    assert len(typed) == 1 and typed[0].startswith("(. ")   # in a subshell: unalias stays there


def test_a_switch_the_new_pane_would_get_wrong_keeps_the_old_agent(sb, grove_mod, fakes, worktree_env, monkeypatch):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    monkeypatch.setenv("SHELL", shutil.which("bash"))
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "idle\n")
    monkeypatch.setattr(grove_mod, "SWITCH_POLL_INTERVAL", 0)
    fakes.workspaces = [{"workspace_id": "w1", "label": "PROJ-5-Thing (demo)"}]
    fakes.panes = [{"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "agy", "agent_status": "idle",
                    "cwd": str(worktree_env)}]
    restores_path(sb, "SAVED_PATH")
    server(sb, fakes, SAVED_PATH=str(sb.bin))
    with pytest.raises(grove_mod.Fail, match="No agent was started"):
        grove_mod.switch_one("worktree", "demo", worktree_env, "agy")
    assert [p["pane_id"] for p in fakes.panes] == ["w1:p1"] and not starts(fakes)


def test_a_restart_in_a_pane_that_would_run_the_plain_agent_starts_nothing(sb, grove_mod, fakes, worktree_env, monkeypatch):
    fake_agy(sb)
    wrapper(sb)
    restart_setup(sb, grove_mod, monkeypatch)
    restores_path(sb, "SAVED_PATH")
    server(sb, fakes, SAVED_PATH=str(sb.bin))
    with pytest.raises(grove_mod.Fail, match="quit and was not started again: in the pane itself"):
        grove_mod.restart_agent(worktree_env, {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}, "ask")
    assert not starts(fakes)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Antigravity's isolation (bwrap) is Linux only")
def test_a_restart_in_a_restored_pane_puts_an_isolated_accounts_script_back(sb, grove_mod, fakes, worktree_env, monkeypatch):
    """herdr brings a pane back without the workspace's environment: no command, but the record says whose it was.
    Only PATH is typed: mise may be at work in that shell."""
    fake_agy(sb)
    fake_program(sb, "bwrap", "true\n")
    configure(sb, accounts={"client": {"agent": "agy"}, "default": {}}, accountFor={"repos": {"demo": "client"}})
    signed = grove_mod.account_dir({"name": "client"})
    monkeypatch.setenv("SHELL", shutil.which("bash"))
    monkeypatch.setattr(grove_mod, "account_signed_in", lambda acct: (True, ""))
    monkeypatch.setattr(grove_mod, "pane_runs_agent", lambda pid, kind: False)
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)
    grove_mod.record_account(worktree_env, "agy", "client")
    grove_mod.restart_agent(worktree_env, {"agent": "agy", "pane_id": "w1:p1", "workspace": "w", "session": None}, "ask")
    typed = [c[4] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]
    assert any(t.startswith(f"export PATH={signed / 'bin'}:") for t in typed), typed
    assert not [t for t in typed if "__MISE" in t or "DIRENV" in t] and starts(fakes)


def test_a_fish_alias_that_only_adds_options_is_told_from_a_function(grove_mod):
    alias = "# Defined via `source`\nfunction agy --wraps='agy --x' --description 'alias agy=agy --x'\n  agy --x $argv\n        \nend"
    assert grove_mod.fish_adds_options(alias, "agy")
    for body in ("other $argv", "agy --x $argv; echo hi", "agy sub $argv", "agy (id) $argv"):
        assert not grove_mod.fish_adds_options(f"function agy\n  {body}\nend", "agy"), body


def test_a_helper_whose_pane_would_run_the_plain_agent_is_not_started(grove_mod, sb, monkeypatch):
    helpers = grove_mod.sibling_module("grove_helpers")
    monkeypatch.setattr(helpers, "cap_pane", lambda *a: "")
    monkeypatch.setattr(helpers, "helper_limits", lambda g: {})
    monkeypatch.setattr(helpers, "helper_path", lambda g, rec: sb.root)
    monkeypatch.setattr(grove_mod, "pane_refusal", lambda pane, env, kind: f"refused {pane} {kind} {env[0]}")
    monkeypatch.setattr(grove_mod, "herdr", lambda *a, **k: pytest.fail("no agent may be started"))
    with pytest.raises(grove_mod.Fail, match="refused w1:p2 agy PATH=/x"):
        helpers.start_agent(grove_mod, {"folder": "f"}, {"pane_id": "w1:p2", "args": [], "account": ["PATH=/x"]}, "agy", None)


# --- a restart is on the account the agent was started on, never a guess ------------------------

def env_repo(sb, grove_mod, monkeypatch) -> None:
    """demo on an account whose start script asks for its variables (env isolation): no command, no sign-in."""
    fake_program(sb, "claude", "echo claude\n")   # the start script is written around a real one: CI has none
    configure(sb, accounts={"client": {"agent": "claude", "env": {"API_KEY": {"secret": "op://v/i/f"}}}, "default": {}},
              accountFor={"repos": {"demo": "client"}})
    monkeypatch.setenv("SHELL", shutil.which("bash"))
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "idle\n")
    monkeypatch.setattr(grove_mod, "SWITCH_POLL_INTERVAL", 0)
    monkeypatch.setattr(grove_mod, "pane_runs_agent", lambda pid, kind: False)
    monkeypatch.setattr(grove_mod.time, "sleep", lambda s: None)


def claude_pane(fakes, path) -> dict:
    fakes.workspaces = [{"workspace_id": "w1", "label": "PROJ-5-Thing (demo)"}]
    fakes.panes = [{"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle",
                    "cwd": str(path)}]
    return {"agent": "claude", "pane_id": "w1:p1", "workspace": "w", "session": None}


def typed_text(fakes) -> list[str]:
    return [c[4] for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]


def test_after_a_switch_to_default_a_restart_stays_on_default(sb, grove_mod, fakes, worktree_env, monkeypatch):
    env_repo(sb, grove_mod, monkeypatch)
    claude_pane(fakes, worktree_env)
    grove_mod.switch_one("worktree", "demo", worktree_env, "claude", asked_account="default", yes=True)
    assert grove_mod.recorded_account(worktree_env, "claude") == "default"
    pane = fakes.panes[-1]
    grove_mod.restart_agent(worktree_env, {"agent": "claude", "pane_id": pane["pane_id"], "workspace": "w", "session": None}, "ask")
    assert not [t for t in typed_text(fakes) if t.startswith("export PATH=")], typed_text(fakes)


def test_a_restart_with_no_record_and_no_start_script_refuses_before_quitting(sb, grove_mod, fakes, worktree_env, monkeypatch):
    env_repo(sb, grove_mod, monkeypatch)
    pane = claude_pane(fakes, worktree_env)
    with pytest.raises(grove_mod.Fail, match="no record of the account.*grove open demo PROJ-5-Thing --mode ask.*Nothing was changed"):
        grove_mod.restart_agent(worktree_env, pane, "ask")
    grove_mod.record_account(worktree_env, "agy", "client")   # a record of another kind's agent is not this one's
    with pytest.raises(grove_mod.Fail, match="no record of the account"):
        grove_mod.restart_agent(worktree_env, pane, "ask")
    assert not typed_text(fakes) and not starts(fakes)


def test_a_pane_that_shows_its_start_script_needs_no_record_and_a_different_record_refuses(sb, grove_mod, fakes, worktree_env, monkeypatch):
    env_repo(sb, grove_mod, monkeypatch)
    pane = claude_pane(fakes, worktree_env)
    held = grove_mod.env_shim(grove_mod.account_for(grove_mod.find_repo("demo")), "claude")
    monkeypatch.setattr(grove_mod, "pane_env", lambda pid, var: f"{held}{os.pathsep}/usr/bin")
    grove_mod.record_account(worktree_env, "claude", "default")
    with pytest.raises(grove_mod.Fail, match="recorded account default.*account client's start script.*Nothing was changed"):
        grove_mod.restart_agent(worktree_env, pane, "ask")
    grove_mod.record_account(worktree_env, "claude", None)
    grove_mod.restart_agent(worktree_env, pane, "ask")
    assert any(t.startswith(f"export PATH={held}{os.pathsep}") for t in typed_text(fakes))
    assert grove_mod.recorded_account(worktree_env, "claude") == "client"


def test_open_records_the_account_and_without_accounts_nothing_is_recorded(sb, repo, grove_mod, fakes, bash_shell):
    fake_agy(sb)
    wrapper(sb)
    client(sb)
    assert open_demo(sb, grove_mod)
    path = sb.dev / "demo" / "quick-Plain"
    assert grove_mod.recorded_account(path, "agy") == "client"
    cfg = sb.tool / "config.json"
    cfg.write_text(json.dumps({k: v for k, v in json.loads(cfg.read_text(encoding="utf-8")).items() if k not in ("accounts", "accountFor")}),
                   encoding="utf-8")
    fakes.workspaces.clear()
    assert grove_mod.herdr_open("demo", path, "1/1")
    assert not grove_mod.account_record(path).exists()


def test_a_missing_start_script_refuses(sb, grove_mod, fakes):
    why = grove_mod.pane_refusal("w1:p1", [f"PATH={sb.root / 'gone'}"], "agy")
    assert why and "has no start script for agy" in why and not fakes.calls


def test_a_helper_whose_pane_is_slow_is_tried_again_later(grove_mod, sb, monkeypatch):
    helpers = grove_mod.sibling_module("grove_helpers")
    monkeypatch.setattr(helpers, "cap_pane", lambda *a: "")
    monkeypatch.setattr(helpers, "helper_limits", lambda g: {})
    monkeypatch.setattr(helpers, "helper_path", lambda g, rec: sb.root)
    monkeypatch.setattr(grove_mod, "pane_refusal", lambda pane, env, kind: grove_mod.PaneSlow("slow"))
    with pytest.raises(helpers.Later, match="slow"):
        helpers.start_agent(grove_mod, {"folder": "f"}, {"pane_id": "w1:p2", "args": [], "account": []}, "agy", None)


@pytest.mark.parametrize("how", ["switch", "switch-agent"])
@pytest.mark.parametrize("runs,left", [(False, "before"), (True, "after"), (None, None)])
def test_a_switch_whose_new_agent_fails_to_start_puts_the_old_record_back(sb, grove_mod, fakes, worktree_env, monkeypatch, how, runs, left):
    """Run from the old agent's own pane, which stays open: a later restart must not take it for the new account's."""
    env_repo(sb, grove_mod, monkeypatch)
    claude_pane(fakes, worktree_env)
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    before, after = ("client", "default") if how == "switch" else ("default", "client")
    grove_mod.record_account(worktree_env, "claude", before)

    def herdr(*args, **kw):
        if args[:2] == ("agent", "start"):
            raise grove_mod.HerdrError("cli", "no start")
        return fakes.herdr(*args, **kw)

    monkeypatch.setattr(grove_mod, "herdr", herdr)
    monkeypatch.setattr(grove_mod, "herdr_pane_runs_agent", lambda pane: runs)
    with pytest.raises(grove_mod.Fail, match="no start"):
        if how == "switch":
            grove_mod.switch_one("worktree", "demo", worktree_env, "claude", asked_account="default", yes=True)
        else:
            switch(grove_mod, "claude", "demo", "PROJ-5-Thing", force=True)
    want = {"before": before, "after": after, None: None}[left]
    assert grove_mod.recorded_account(worktree_env, "claude") == want
