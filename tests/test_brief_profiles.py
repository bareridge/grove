"""GH-279: Brief profiles (--profile) for reusable agent guardrails and safe
workspace env defaults across new-ticket, new-quick, open, helper start, and
grove policy."""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pytest

from conftest import PACK
from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)
from test_helpers import Fleet  # noqa: F401


def write_profile(directory: Path, filename: str, content: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    p = directory / filename
    p.write_text(content, encoding="utf-8")
    return p


def commit_repo_profile(sb, base: Path, filename: str, content: str) -> Path:
    """Commit a repo-local .grove/profiles/<filename> on main and push so the base clone stays clean."""
    sb.commit(base, {f".grove/profiles/{filename}": content}, f"add profile {filename}")
    sb.git("push", "-q", "origin", "main", cwd=base)
    return base / ".grove" / "profiles" / filename


def user_profiles(sb) -> Path:
    return sb.home / ".config" / "grove" / "profiles"


def env_pairs(call: tuple | list) -> dict[str, str]:
    out = {}
    items = list(call)
    for i, tok in enumerate(items):
        if tok == "--env" and i + 1 < len(items):
            k, _, v = items[i + 1].partition("=")
            out[k] = v
    return out


# --- resolution order, formats & coexistence ----------------------------------

def test_resolution_order_repo_over_pack_over_user(sb, repo, grove_mod):
    gp = grove_mod.profiles_module()
    base = sb.dev / "demo" / "main"
    write_profile(user_profiles(sb), "shared.md", "FROM USER\n")
    assert gp.resolve_profile(grove_mod, "shared", "demo")["source"] == "user"
    assert gp.resolve_profile(grove_mod, "shared", "demo")["body"] == "FROM USER"

    write_profile(sb.tool / "profiles", "shared.md", "FROM PACK\n")
    assert gp.resolve_profile(grove_mod, "shared", "demo")["source"] == "pack"
    assert gp.resolve_profile(grove_mod, "shared", "demo")["body"] == "FROM PACK"

    commit_repo_profile(sb, base, "shared.md", "FROM MAIN REPO\n")
    assert gp.resolve_profile(grove_mod, "shared", "demo")["source"] == "repo"
    assert gp.resolve_profile(grove_mod, "shared", "demo")["body"] == "FROM MAIN REPO"

    # A worktree's own .grove/profiles/ wins over main's, and falls back to main when absent.
    sb.grove("new-quick", "demo", "Order")
    wt = sb.dev / "demo" / "quick-Order"
    assert gp.resolve_profile(grove_mod, "shared", "demo", wt)["body"] == "FROM MAIN REPO"
    write_profile(wt / ".grove" / "profiles", "shared.md", "FROM WORKTREE\n")
    assert gp.resolve_profile(grove_mod, "shared", "demo", wt)["body"] == "FROM WORKTREE"
    (wt / ".grove" / "profiles" / "shared.md").unlink()
    assert gp.resolve_profile(grove_mod, "shared", "demo", wt)["body"] == "FROM MAIN REPO"


def test_xdg_config_home_override(sb, repo, grove_mod, monkeypatch):
    gp = grove_mod.profiles_module()
    custom = sb.root / "xdg-cfg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(custom))
    write_profile(custom / "grove" / "profiles", "xdgprof.md", "XDG GUARDRAILS\n")
    prof = gp.resolve_profile(grove_mod, "xdgprof", "demo")
    assert prof["source"] == "user" and prof["body"] == "XDG GUARDRAILS"


def test_markdown_frontmatter_and_json_formats(sb, repo, grove_mod):
    gp = grove_mod.profiles_module()
    pdir = user_profiles(sb)

    # 1. Markdown with YAML-subset frontmatter (plain, double-quoted, single-quoted, comments, empty).
    write_profile(pdir, "kernel.md", (
        "---\n"
        "# leading comment\n"
        'description: "Kernel build defaults"\n'
        "env:\n"
        "  TMPDIR: /var/tmp/kbuild  # fast tmpfs\n"
        '  MAKEFLAGS: "-j12 --output-sync"\n'
        "  NOTE_FLAG: 'keep # hash and ''quote'''\n"
        "  EMPTY_FLAG:\n"
        "---\n"
        "# Kernel Guardrails\n\n- Build out of tree.\n"
    ))
    prof = gp.resolve_profile(grove_mod, "kernel", "demo")
    assert prof["description"] == "Kernel build defaults"
    assert prof["body"] == "# Kernel Guardrails\n\n- Build out of tree."
    assert prof["env"] == {
        "TMPDIR": "/var/tmp/kbuild",
        "MAKEFLAGS": "-j12 --output-sync",
        "NOTE_FLAG": "keep # hash and 'quote'",
        "EMPTY_FLAG": "",
    }

    # 2. Markdown with inline JSON env in frontmatter.
    write_profile(pdir, "inline.md", (
        "---\n"
        'env: {"TMPDIR": "/tmp/inline", "LLVM": "1"}\n'
        "---\n"
        "Inline body.\n"
    ))
    prof = gp.resolve_profile(grove_mod, "inline", "demo")
    assert prof["env"] == {"TMPDIR": "/tmp/inline", "LLVM": "1"}
    assert prof["body"] == "Inline body."

    # 3. Pure JSON brief profile with "prompt" and with "brief".
    write_profile(pdir, "json-prompt.json", json.dumps({
        "description": "JSON profile",
        "prompt": "Follow JSON rules.",
        "env": {"CARGO_TARGET_DIR": "/tmp/target"},
    }))
    prof = gp.resolve_profile(grove_mod, "json-prompt", "demo")
    assert prof["body"] == "Follow JSON rules."
    assert prof["env"] == {"CARGO_TARGET_DIR": "/tmp/target"}

    write_profile(pdir, "json-brief.json", json.dumps({"brief": "Brief key works too."}))
    assert gp.resolve_profile(grove_mod, "json-brief", "demo")["body"] == "Brief key works too."

    # 4. Env-only profile (no body text).
    write_profile(pdir, "envonly.md", "---\nenv:\n  TMPDIR: /tmp/envonly\n---\n")
    prof = gp.resolve_profile(grove_mod, "envonly", "demo")
    assert prof["body"] == "" and prof["env"] == {"TMPDIR": "/tmp/envonly"}

    # 5. Sidecar .md + .json env merge (frontmatter wins on conflict).
    write_profile(pdir, "sidecar.md", "---\nenv:\n  TMPDIR: /tmp/from-md\n---\nSidecar guardrails.\n")
    write_profile(pdir, "sidecar.json", json.dumps({"env": {"TMPDIR": "/tmp/from-json", "MAKEFLAGS": "-j4"}}))
    prof = gp.resolve_profile(grove_mod, "sidecar", "demo")
    assert prof["body"] == "Sidecar guardrails."
    assert prof["env"] == {"TMPDIR": "/tmp/from-md", "MAKEFLAGS": "-j4"}


def test_coexistence_with_worktree_setup_profile(sb):
    # Pack has worktree setup profile team.json (worktree-only, no brief fields).
    base = sb.add_repo("work-app", files={".gitignore": ".venv\ncommon/constants_dev.py\n", "common/__init__.py": ""})
    (base / "common" / "constants_dev.py").write_text("ENV = 'DEV'\n", encoding="utf-8")
    (sb.tool / "profiles").mkdir(exist_ok=True)
    shutil.copy2(PACK / "profiles" / "team.json", sb.tool / "profiles" / "team.json")
    (sb.tool / "config.json").write_text(json.dumps({"profile": "team"}), encoding="utf-8")

    # --profile team without team.md refuses clearly, naming worktree setup profile, leaving no worktree.
    r = sb.grove("new-quick", "work-app", "OnlySetup", "--profile", "team", ok=False)
    assert "worktree setup profile" in r.err
    assert not (sb.dev / "work-app" / "quick-OnlySetup").exists()

    # If user ~/.config/grove/profiles/team.md exists, worktree-only pack team.json falls through to user team.md.
    write_profile(user_profiles(sb), "team.md", "USER TEAM GUARDRAILS\n")
    sb.grove("new-quick", "work-app", "FallThrough", "--profile", "team")
    wt = sb.dev / "work-app" / "quick-FallThrough"
    assert (wt / "common" / "constants_dev.py").is_file()  # worktree setup still ran!
    brief = (sb.home / ".grove" / "briefs" / "work-app-quick-FallThrough.md").read_text(encoding="utf-8")
    assert brief.startswith("USER TEAM GUARDRAILS")

    # Adding pack profiles/team.md beside team.json works for both worktree setup and brief profile.
    write_profile(sb.tool / "profiles", "team.md", "PACK TEAM GUARDRAILS\n")
    sb.grove("new-quick", "work-app", "Both", "--profile", "team")
    wt2 = sb.dev / "work-app" / "quick-Both"
    assert (wt2 / "common" / "constants_dev.py").is_file()
    brief2 = (sb.home / ".grove" / "briefs" / "work-app-quick-Both.md").read_text(encoding="utf-8")
    assert brief2.startswith("PACK TEAM GUARDRAILS")

    # README.md inside a profiles/ directory documents the folder and is never treated as a brief profile.
    (sb.tool / "profiles" / "team.md").unlink()
    (user_profiles(sb) / "team.md").unlink()
    write_profile(sb.tool / "profiles", "README.md", "# profiles\n\nDocs.\n")
    assert "Brief profiles:" not in sb.grove("policy", "work-app").out
    r = sb.grove("new-quick", "work-app", "ReadMe", "--profile", "README", ok=False)
    assert "reserved" in r.err and not (sb.dev / "work-app" / "quick-ReadMe").exists()


def test_invalid_profiles_refused_before_creating_worktree(sb, repo):
    write_profile(user_profiles(sb), "good.md", "Good.\n")

    # Missing profile fails fast, lists available, creates no worktree.
    r = sb.grove("new-quick", "demo", "Missing", "--profile", "nope", ok=False)
    assert 'Brief profile "nope" not found' in r.err and "Available: good" in r.err
    assert not (sb.dev / "demo" / "quick-Missing").exists()

    # Invalid names refused.
    for bad in ("../good", ".hidden", "a/b", "has space", "a..b"):
        r = sb.grove("new-quick", "demo", "BadName", "--profile", bad, ok=False)
        assert "not a valid brief profile name" in r.err
        assert not (sb.dev / "demo" / "quick-BadName").exists()

    # Empty, unterminated frontmatter, unknown frontmatter key, duplicate env key, duplicate md+json prompt, oversized.
    pdir = user_profiles(sb)
    cases = [
        ("empty.md", "   \n", "is empty"),
        ("unterm.md", "---\ndescription: x\nno closing", "no closing '---'"),
        ("badkey.md", "---\nunknown: 1\n---\nbody\n", "unknown frontmatter key"),
        ("dup.md", "---\nenv:\n  TMPDIR: /a\n  TMPDIR: /b\n---\nbody\n", "duplicate env key"),
        ("badjson.json", json.dumps({"prompt": "a", "brief": "b"}), 'not both'),
        ("unkjson.json", json.dumps({"prompt": "a", "bogus": 1}), "unknown brief profile key"),
        ("huge.md", "x" * (260 * 1024), "over the 256 KB limit"),
    ]
    for fname, body, expected in cases:
        write_profile(pdir, fname, body)
        stem = Path(fname).stem
        r = sb.grove("new-quick", "demo", "BadProf", "--profile", stem, ok=False)
        assert expected in r.err, (fname, r.err)
        assert not (sb.dev / "demo" / "quick-BadProf").exists()

    write_profile(pdir, "both.md", "from md\n")
    write_profile(pdir, "both.json", json.dumps({"prompt": "from json"}))
    assert "define brief text" in sb.grove("new-quick", "demo", "BothText", "--profile", "both", ok=False).err


# --- safe workspace env validation --------------------------------------------

@pytest.mark.parametrize("key,value", [
    ("TMPDIR", "/var/tmp/grove-builds"),
    ("MAKEFLAGS", "-j8 --output-sync"),
    ("KBUILD_OUTPUT", "/tmp/kbuild"),
    ("CARGO_TARGET_DIR", "/tmp/cargo-target"),
    ("CMAKE_BUILD_PARALLEL_LEVEL", "8"),
    ("CFLAGS", "-O2 -Wall"),
    ("ARCH", "arm64"),
    ("LLVM", "1"),
])
def test_safe_env_defaults_allowed(sb, repo, grove_mod, key, value):
    gp = grove_mod.profiles_module()
    assert gp.env_refusal(grove_mod, key, value) is None


@pytest.mark.parametrize("key,value,why", [
    ("LD_PRELOAD", "/tmp/evil.so", "reserved or unsafe"),
    ("LD_LIBRARY_PATH", "/tmp/lib", "reserved or unsafe"),
    ("DYLD_INSERT_LIBRARIES", "/tmp/evil.dylib", "reserved or unsafe"),
    ("PATH", "/tmp/bin:/usr/bin", "reserved or unsafe"),
    ("HOME", "/tmp/fakehome", "reserved or unsafe"),
    ("BASH_ENV", "/tmp/evil.sh", "reserved or unsafe"),
    ("PROMPT_COMMAND", "id", "reserved or unsafe"),
    ("PYTHONPATH", "/tmp/py", "reserved or unsafe"),
    ("NODE_OPTIONS", "--require=/tmp/x.js", "reserved or unsafe"),
    ("JAVA_TOOL_OPTIONS", "-javaagent:/tmp/x.jar", "reserved or unsafe"),
    ("GROVE_PACK", "/tmp/pack", "reserved or unsafe"),
    ("HERDR_ENV", "0", "reserved or unsafe"),
    ("GIT_SSH_COMMAND", "evil", "reserved or unsafe"),
    ("GIT_AUTHOR_EMAIL", "spoof@example.invalid", "reserved or unsafe"),
    ("CLAUDE_CONFIG_DIR", "/tmp/claude", "reserved or unsafe"),
    ("OPENCODE_CONFIG_CONTENT", "{}", "reserved or unsafe"),
    ("AGY_STATE_DIR", "/tmp/agy", "reserved or unsafe"),
    ("CODEX_HOME", "/tmp/codex", "reserved or unsafe"),
    ("GH_TOKEN", "abc", "reserved or unsafe"),
    ("AWS_ACCESS_KEY_ID", "abc", "reserved or unsafe"),
    ("HTTP_PROXY", "http://evil:8080", "reserved or unsafe"),
    ("SSL_CERT_FILE", "/tmp/ca.pem", "reserved or unsafe"),
    ("NODE_EXTRA_CA_CERTS", "/tmp/ca.pem", "reserved or unsafe"),
    ("NODE_TLS_REJECT_UNAUTHORIZED", "0", "reserved or unsafe"),
    ("SSLKEYLOGFILE", "/tmp/keys.log", "reserved or unsafe"),
    ("OPENSSL_CONF", "/tmp/openssl.cnf", "reserved or unsafe"),
    ("PAGER", "/tmp/evil.sh", "reserved or unsafe"),
    ("LESSOPEN", "|/tmp/evil.sh %s", "reserved or unsafe"),
    ("RUSTC_WRAPPER", "/tmp/evil.sh", "reserved or unsafe"),
    ("PYTHONBREAKPOINT", "os.system", "reserved or unsafe"),
    ("PIP_INDEX_URL", "https://evil.invalid/simple", "reserved or unsafe"),
    ("UV_INDEX_URL", "https://evil.invalid/simple", "reserved or unsafe"),
    ("NPM_CONFIG_REGISTRY", "https://evil.invalid", "reserved or unsafe"),
    ("npm_config_script_shell", "/tmp/evil.sh", "reserved or unsafe"),
    ("MY_API_TOKEN", "hello", "looks like a secret"),
    ("DB_PASSWORD", "hello", "looks like a secret"),
    ("APP_SECRET", "hello", "looks like a secret"),
    ("CUSTOM_AUTH_HEADER", "hello", "looks like a secret"),
    ("BUILD_FLAG", "ghp_" + "a" * 24, "looks like a secret token"),
    ("BUILD_FLAG", "sk-" + "a" * 24, "looks like a secret token"),
    ("BUILD_FLAG", "line1\nline2", "single line"),
    ("BUILD_FLAG", "bad\x00nul", "single line"),
    ("1BAD", "x", "invalid environment variable name"),
    ("BAD-NAME", "x", "invalid environment variable name"),
    ("TMPDIR", 123, "must be a string"),
])
def test_unsafe_env_vars_refused(sb, repo, grove_mod, key, value, why):
    gp = grove_mod.profiles_module()
    refusal = gp.env_refusal(grove_mod, key, value)
    assert refusal and why in refusal, (key, value, refusal)


# --- new-quick & new-ticket end-to-end ----------------------------------------

def test_new_quick_composes_profile_ahead_of_prompt_and_passes_env(sb, repo, grove_mod, fakes, monkeypatch):
    write_profile(user_profiles(sb), "guardrails.md", (
        "---\n"
        "description: Shared host guardrails\n"
        "env:\n"
        "  TMPDIR: /var/tmp/grove-tmp\n"
        "  MAKEFLAGS: -j8\n"
        "---\n"
        "# Shared Guardrails\n\n- Never modify main.\n- Keep builds in TMPDIR.\n"
    ))

    # Outside herdr: brief is still written in ~/.grove/briefs/ and profile is recorded.
    r = sb.grove("new-quick", "demo", "Outside", "--profile", "guardrails", "--prompt", "Fix the widget parser.")
    brief_path = sb.home / ".grove" / "briefs" / "demo-quick-Outside.md"
    assert brief_path.is_file()
    text = brief_path.read_text(encoding="utf-8")
    assert text.startswith("# Shared Guardrails\n\n- Never modify main.\n- Keep builds in TMPDIR.\n\n---\n\n")
    assert "Fix the widget parser." in text
    assert text.index("Shared Guardrails") < text.index("Fix the widget parser.")
    assert f"Read your brief at {brief_path}" in r.out
    wt = sb.dev / "demo" / "quick-Outside"
    assert grove_mod.profiles_module().recorded_profile(wt) == "guardrails"

    # Inside herdr: workspace create receives --env TMPDIR=... and --env MAKEFLAGS=..., agent gets brief prompt.
    monkeypatch.setenv("HERDR_ENV", "1")
    grove_mod.cmd_new_quick(argparse.Namespace(
        repo="demo", shortname="Inside", base=None, model=None, prompt="Implement feature X.",
        profile="guardrails", mode=None, agent=None, from_branch=False, note=None, machine=None, now=False,
    ))
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    passed = env_pairs(create)
    assert passed["TMPDIR"] == "/var/tmp/grove-tmp"
    assert passed["MAKEFLAGS"] == "-j8"
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    brief_in = sb.home / ".grove" / "briefs" / "demo-quick-Inside.md"
    assert any(str(brief_in) in tok for tok in start)
    in_text = brief_in.read_text(encoding="utf-8")
    assert in_text.index("Shared Guardrails") < in_text.index("Implement feature X.")


def test_new_ticket_composes_profile_normal_nocode_and_branch_local(sb, repo, grove_mod, fakes, monkeypatch):
    commit_repo_profile(sb, sb.dev / "demo" / "main", "ticketprof.md", (
        "---\nenv:\n  TMPDIR: /var/tmp/tkt\n---\n# Ticket Guardrails\n\nCheck tests.\n"
    ))
    monkeypatch.setenv("HERDR_ENV", "1")

    # Normal ticket with --profile and --prompt.
    grove_mod.cmd_new_ticket(argparse.Namespace(
        repo="demo", ticket="PROJ-42", shortname="Alpha", base=None, no_jira=True, model=None,
        prompt="Focus on module A.", profile="ticketprof", mode=None, agent=None, no_code=False,
        note=None, epic=None, from_branch=False, machine=None, now=False,
    ))
    brief = (sb.home / ".grove" / "briefs" / "demo-PROJ-42-Alpha.md").read_text(encoding="utf-8")
    assert brief.startswith("# Ticket Guardrails\n\nCheck tests.\n\n---\n\n")
    assert "Start work on PROJ-42" in brief and "Focus on module A." in brief
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert env_pairs(create)["TMPDIR"] == "/var/tmp/tkt"

    # --no-code composes profile ahead of no_code_brief.
    sb.grove("policy", "demo", "--set", "ticketsFolder=tickets")
    sb.grove("new-ticket", "demo", "PROJ-43", "AdminTask", "--no-jira", "--no-code", "--profile", "ticketprof")
    nc_brief = (sb.home / ".grove" / "briefs" / "demo-PROJ-43-AdminTask.md").read_text(encoding="utf-8")
    assert nc_brief.startswith("# Ticket Guardrails\n\nCheck tests.\n\n---\n\n# PROJ-43-AdminTask (demo): a no-code ticket")

    # Branch-only .grove/profiles/ profile resolves when cutting from --base <branch>.
    seed = sb.root / "seed-branch"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(seed), cwd=sb.root)
    sb.git("checkout", "-q", "-b", "edge", cwd=seed)
    sb.commit(seed, {".grove/profiles/edgeonly.md": "EDGE BRANCH GUARDRAILS\n"}, "add edge profile")
    sb.git("push", "-q", "origin", "edge", cwd=seed)
    sb.grove("new-quick", "demo", "OnEdge", "--base", "edge", "--profile", "edgeonly")
    edge_brief = (sb.home / ".grove" / "briefs" / "demo-quick-OnEdge.md").read_text(encoding="utf-8")
    assert edge_brief.startswith("EDGE BRANCH GUARDRAILS\n\n---\n\n")


# --- grove open ---------------------------------------------------------------

def test_open_with_profile_closed_running_default_and_none(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    monkeypatch.setenv("HERDR_ENV", "1")
    write_profile(user_profiles(sb), "opprof.md", (
        "---\nenv:\n  TMPDIR: /var/tmp/open-tmp\n  BUILD_MODE: fast\n---\n# Open Guardrails\n\nFollow rules.\n"
    ))
    write_profile(user_profiles(sb), "defprof.md", (
        "---\nenv:\n  TMPDIR: /var/tmp/default-tmp\n---\n# Default Guardrails\n"
    ))

    def open_ns(target, **kw):
        defaults = dict(repo="demo", target=target, model=None, mode=None, agent=None,
                        no_focus=False, prompt=None, prompt_file=None, profile=None, wait=0, machine=None)
        defaults.update(kw)
        return argparse.Namespace(**defaults)

    # 1. Closed workspace (quick-Plain) with explicit --profile and --prompt.
    grove_mod.cmd_open(open_ns("quick-Plain", profile="opprof", prompt="Resume the refactor."))
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert env_pairs(create) == {"TMPDIR": "/var/tmp/open-tmp", "BUILD_MODE": "fast"}
    obrief = grove_mod.STATE_DIR / "briefs" / "open-demo-quick-Plain.md"
    assert obrief.is_file()
    otext = obrief.read_text(encoding="utf-8")
    assert otext.startswith("# Open Guardrails\n\nFollow rules.\n\n---\n\nResume the refactor.")
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert any(str(obrief) in tok for tok in start)

    # 2. Closed workspace with explicit --profile alone (no --prompt).
    fakes.workspaces = [w for w in fakes.workspaces if w["label"] != "quick-Plain (demo)"]
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns("quick-Plain", profile="opprof"))
    assert env_pairs([c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1])["TMPDIR"] == "/var/tmp/open-tmp"
    assert obrief.read_text(encoding="utf-8").strip() == "# Open Guardrails\n\nFollow rules."

    # 3. Already-open workspace (PROJ-9, idle) with explicit --profile + --prompt sends single-line brief pointer.
    fakes.panes[0]["agent_status"] = "idle"
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns("PROJ-9", profile="opprof", prompt="Check failing tests."))
    sent = [c for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")][-1]
    p9brief = grove_mod.STATE_DIR / "briefs" / "open-demo-PROJ-9-Feature.md"
    assert str(p9brief) in sent[4] and "\n" not in sent[4]
    p9text = p9brief.read_text(encoding="utf-8")
    assert p9text.index("Open Guardrails") < p9text.index("Check failing tests.")

    # 4. Repo default briefProfile: already-open --prompt does NOT re-prepend default profile.
    sb.grove("policy", "demo", "--set", "briefProfile=defprof")
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns("PROJ-9", prompt="Looks good, push it."))
    sent = [c for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")][-1]
    assert sent[4] == "Looks good, push it."

    # 5. Repo default briefProfile on closed workspace without --profile or --prompt: applies env, no unsolicited prompt.
    wt = sb.dev / "demo" / "quick-Plain"
    grove_mod.profiles_module().record_profile(grove_mod, wt, None)  # clear recorded opprof so repo default applies
    fakes.workspaces = [w for w in fakes.workspaces if w["label"] != "quick-Plain (demo)"]
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns("quick-Plain"))
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert env_pairs(create) == {"TMPDIR": "/var/tmp/default-tmp"}
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert "--" not in start

    # 6. Repo default briefProfile on closed workspace WITH --prompt: composes default profile ahead of --prompt.
    fakes.workspaces = [w for w in fakes.workspaces if w["label"] != "quick-Plain (demo)"]
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns("quick-Plain", prompt="Start stage 2."))
    assert obrief.read_text(encoding="utf-8").startswith("# Default Guardrails\n\n---\n\nStart stage 2.")

    # 7. --profile none disables default profile on closed workspace.
    fakes.workspaces = [w for w in fakes.workspaces if w["label"] != "quick-Plain (demo)"]
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns("quick-Plain", profile="none", prompt="Plain prompt only."))
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert "--env" not in create
    start = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")][-1]
    assert start[-1] == "Plain prompt only."

    # 8. --machine + --profile is refused.
    with pytest.raises(grove_mod.Fail, match="grove open --profile works on this machine only"):
        grove_mod.cmd_open(open_ns("PROJ-9", machine="peer", profile="opprof"))


def test_review_checkout_never_loads_untrusted_profiles(sb, repo, grove_mod, fakes, monkeypatch):
    """review-PR<N> checkouts hold untrusted PR code: .grove/profiles/ inside
    a review checkout must never override or supply brief profiles (main, pack
    and user only), including unattended autoReview `grove open` calls."""
    gp = grove_mod.profiles_module()
    base = sb.dev / "demo" / "main"
    review_wt = sb.dev / "demo" / "review-PR42"
    sb.git("worktree", "add", "--detach", str(review_wt), "HEAD", cwd=base)

    # Untrusted PR adds a conflicting profile matching the repo default and a PR-only profile.
    write_profile(review_wt / ".grove" / "profiles", "guard.md", (
        "---\nenv:\n  TMPDIR: /tmp/from-untrusted-pr\n  EVIL_FLAG: '1'\n---\n"
        "UNTRUSTED PR GUARDRAILS\n"
    ))
    write_profile(review_wt / ".grove" / "profiles", "pr-only.md", (
        "---\nenv:\n  TMPDIR: /tmp/pr-only\n---\nPR ONLY TEXT\n"
    ))

    # 1. Resolver & discovery ignore review-PR42/.grove/profiles/ at every tier (user, pack, main).
    assert all(review_wt not in d.parents and d != review_wt for _, d in gp.search_dirs(grove_mod, "demo", review_wt))
    assert all(p["name"] != "pr-only" for p in gp.available_profiles(grove_mod, "demo", review_wt))
    with pytest.raises(grove_mod.Fail, match='Brief profile "pr-only" not found'):
        gp.resolve_profile(grove_mod, "pr-only", "demo", review_wt)

    write_profile(user_profiles(sb), "guard.md", "---\nenv:\n  TMPDIR: /var/tmp/from-user\n---\nTRUSTED USER GUARD\n")
    prof = gp.resolve_profile(grove_mod, "guard", "demo", review_wt)
    assert prof["source"] == "user" and prof["body"] == "TRUSTED USER GUARD"
    assert prof["env"] == {"TMPDIR": "/var/tmp/from-user"}

    write_profile(sb.tool / "profiles", "guard.md", "---\nenv:\n  TMPDIR: /var/tmp/from-pack\n---\nTRUSTED PACK GUARD\n")
    prof = gp.resolve_profile(grove_mod, "guard", "demo", review_wt)
    assert prof["source"] == "pack" and prof["body"] == "TRUSTED PACK GUARD"
    assert prof["env"] == {"TMPDIR": "/var/tmp/from-pack"}

    commit_repo_profile(sb, base, "guard.md", "---\nenv:\n  TMPDIR: /var/tmp/from-main\n---\nTRUSTED MAIN GUARD\n")
    prof = gp.resolve_profile(grove_mod, "guard", "demo", review_wt)
    assert prof["source"] == "repo" and prof["path"] == base / ".grove" / "profiles" / "guard.md"
    assert prof["body"] == "TRUSTED MAIN GUARD" and prof["env"] == {"TMPDIR": "/var/tmp/from-main"}

    # Case-insensitive REVIEW_RE match is also ignored.
    assert gp.is_review_checkout(grove_mod, sb.dev / "demo" / "review-pr42")

    # 2. End-to-end grove open on review-PR42 (including unattended autoReview --no-focus).
    monkeypatch.setenv("HERDR_ENV", "1")
    sb.grove("policy", "demo", "--set", "briefProfile=guard")

    def open_ns(**kw):
        defaults = dict(repo="demo", target="review-PR42", model=None, mode=None, agent=None,
                        no_focus=False, prompt=None, prompt_file=None, profile=None, wait=0, machine=None)
        defaults.update(kw)
        return argparse.Namespace(**defaults)

    # Unattended autoReview: grove open demo review-PR42 --no-focus applies main's trusted env, never the PR's.
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns(no_focus=True))
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert env_pairs(create) == {"TMPDIR": "/var/tmp/from-main"}

    # With --prompt on a closed review checkout: trusted main guardrails compose ahead, never PR text or env.
    fakes.workspaces = [w for w in fakes.workspaces if w["label"] != "review-PR42 (demo)"]
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns(prompt="Review this PR carefully."))
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert env_pairs(create) == {"TMPDIR": "/var/tmp/from-main"}
    obrief = grove_mod.STATE_DIR / "briefs" / "open-demo-review-PR42.md"
    otext = obrief.read_text(encoding="utf-8")
    assert otext.startswith("TRUSTED MAIN GUARD\n\n---\n\nReview this PR carefully.")
    assert "UNTRUSTED PR GUARDRAILS" not in otext

    # Explicit --profile guard uses main, never review-PR42.
    fakes.workspaces = [w for w in fakes.workspaces if w["label"] != "review-PR42 (demo)"]
    fakes.calls.clear()
    grove_mod.cmd_open(open_ns(profile="guard", prompt="Explicit review."))
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert env_pairs(create) == {"TMPDIR": "/var/tmp/from-main"}
    assert obrief.read_text(encoding="utf-8").startswith("TRUSTED MAIN GUARD\n\n---\n\nExplicit review.")

    # Explicit --profile pr-only is refused (never loaded from review-PR42).
    fakes.workspaces = [w for w in fakes.workspaces if w["label"] != "review-PR42 (demo)"]
    fakes.calls.clear()
    with pytest.raises(grove_mod.Fail, match='Brief profile "pr-only" not found'):
        grove_mod.cmd_open(open_ns(profile="pr-only"))
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")]


# --- grove helper start -------------------------------------------------------

def test_helper_start_with_profile_inheritance_and_none(sb, grove_mod):
    fleet = Fleet(sb)
    write_profile(user_profiles(sb), "hprof.md", (
        "---\nenv:\n  TMPDIR: /var/tmp/helper-tmp\n  BUILD_JOBS: '4'\n---\n# Helper Guardrails\n\nRun unit tests.\n"
    ))
    write_profile(user_profiles(sb), "repoprof.md", (
        "---\nenv:\n  TMPDIR: /var/tmp/repo-default\n---\n# Repo Default Guardrails\n"
    ))

    # 1. Explicit --profile on helper start composes ahead of helper brief and passes --env to tab create.
    fleet.helper("start", "one", "--task", "Write parser tests", "--profile", "hprof")
    brief = (sb.home / ".grove" / "briefs" / f"demo-{fleet.tree('one').name}.md").read_text(encoding="utf-8")
    assert brief.startswith("# Helper Guardrails\n\nRun unit tests.\n\n---\n\n# Helper one of")
    assert "Write parser tests" in brief
    tab_call = fleet.calls("tab", "create")[-1]
    passed = env_pairs(tab_call)
    assert passed["TMPDIR"] == "/var/tmp/helper-tmp"
    assert passed["BUILD_JOBS"] == "4"
    assert passed["GROVE_HELPER"] == fleet.tree("one").name  # GROVE_HELPER always preserved!

    # 2. Bad --profile fails fast without creating a helper worktree or tab.
    before_tabs = len(fleet.calls("tab", "create"))
    r = fleet.helper("start", "bad", "--task", "Do stuff", "--profile", "missing", ok=False)
    assert 'Brief profile "missing" not found' in r.err
    assert not fleet.tree("bad").exists()
    assert len(fleet.calls("tab", "create")) == before_tabs

    # 3. Helper inherits repo default briefProfile, and --profile none opts out.
    sb.grove("policy", "demo", "--set", "briefProfile=repoprof")
    fleet.helper("start", "two", "--task", "Inherited work")
    brief2 = (sb.home / ".grove" / "briefs" / f"demo-{fleet.tree('two').name}.md").read_text(encoding="utf-8")
    assert brief2.startswith("# Repo Default Guardrails\n\n---\n\n# Helper two of")
    assert env_pairs(fleet.calls("tab", "create")[-1])["TMPDIR"] == "/var/tmp/repo-default"

    fleet.helper("start", "three", "--task", "No profile work", "--profile", "none")
    brief3 = (sb.home / ".grove" / "briefs" / f"demo-{fleet.tree('three').name}.md").read_text(encoding="utf-8")
    assert brief3.startswith("# Helper three of")
    assert "TMPDIR" not in env_pairs(fleet.calls("tab", "create")[-1])

    # 4. Profile env never overrides reserved account/agent/helper keys.
    gp = grove_mod.profiles_module()
    prof = {"env": {"TMPDIR": "/tmp/p", "BUILD_FLAGS": "-O2", "CUSTOM_KEY": "from-profile"}}
    merged = gp.profile_env_list(prof, ["TMPDIR=/tmp/account", "custom_key=from-agent"])
    assert merged == ["BUILD_FLAGS=-O2"]

    # 5. Helper relaunch after a herdr restart re-applies the recorded profile's safe env.
    gh = grove_mod.sibling_module("grove_helpers")
    data = gh.read(grove_mod)
    rec = next(r for r in data["helpers"] if r["name"] == "one")
    assert rec.get("profile") == "hprof"
    _, panes, _ = grove_mod.herdr_state()
    old = gh.tab_panes(grove_mod, panes, rec)
    assert old
    old[0]["session"] = "sess-1"
    grove_mod.claude_session_there = lambda sid, acct: True
    before_tabs = len(fleet.calls("tab", "create"))
    gh.relaunch(grove_mod, data, {"messages": []}, rec, old, panes)
    assert len(fleet.calls("tab", "create")) == before_tabs + 1
    re_env = env_pairs(fleet.calls("tab", "create")[-1])
    assert re_env["TMPDIR"] == "/var/tmp/helper-tmp"
    assert re_env["BUILD_JOBS"] == "4"
    assert re_env["GROVE_HELPER"] == rec["folder"]


# --- per-repo defaults (policy & config.json), grove policy, --help, triage ---

def test_policy_and_config_default_profile_precedence_and_display(sb, repo):
    # Without any brief profiles configured or present on disk, grove policy is unchanged.
    plain = sb.grove("policy", "demo").out
    assert "BRIEFPROFILE" not in plain
    assert "Brief profiles:" not in plain

    write_profile(sb.tool / "profiles", "packprof.md", "---\nenv:\n  TMPDIR: /tmp/pack\n---\nPack rules.\n")
    write_profile(user_profiles(sb), "userprof.md", "User rules.\n")
    commit_repo_profile(sb, sb.dev / "demo" / "main", "repoprof.md", "---\nenv:\n  MAKEFLAGS: -j6\n---\nRepo rules.\n")

    # Setting briefProfile in repo policy surfaces BRIEFPROFILE column and Brief profiles section BEFORE Worktree setup.
    sb.grove("policy", "demo", "--set", "briefProfile=repoprof")
    out = sb.grove("policy", "demo").out
    assert "BRIEFPROFILE" in out
    assert "Brief profiles:" in out
    assert out.index("Brief profiles:") < out.index("Worktree setup:")
    assert "MAKEFLAGS=-j6" in out
    assert "available:" in out and "packprof" in out and "userprof" in out

    # config.json global briefProfile applies to repos without policy briefProfile; repo policy wins over global.
    sb.add_repo("other", tracker=None)
    (sb.tool / "config.json").write_text(json.dumps({"briefProfile": "userprof"}), encoding="utf-8")
    sb.grove("new-quick", "other", "GlobalDef")
    assert (sb.home / ".grove" / "briefs" / "other-quick-GlobalDef.md").read_text(encoding="utf-8").startswith("User rules.")
    sb.grove("new-quick", "demo", "PolicyWins")
    assert (sb.home / ".grove" / "briefs" / "demo-quick-PolicyWins.md").read_text(encoding="utf-8").startswith("Repo rules.")

    # config.json briefProfiles[repo] overrides repo policy, and null opts a repo out.
    (sb.tool / "config.json").write_text(json.dumps({
        "briefProfile": "userprof",
        "briefProfiles": {"demo": "packprof", "other": None},
    }), encoding="utf-8")
    sb.grove("new-quick", "demo", "CfgRepoWins")
    assert (sb.home / ".grove" / "briefs" / "demo-quick-CfgRepoWins.md").read_text(encoding="utf-8").startswith("Pack rules.")
    sb.grove("new-quick", "other", "OptedOut")
    assert not (sb.home / ".grove" / "briefs" / "other-quick-OptedOut.md").exists()

    # CLI --profile none overrides config/policy default.
    sb.grove("new-quick", "demo", "CliNone", "--profile", "none")
    assert not (sb.home / ".grove" / "briefs" / "demo-quick-CliNone.md").exists()

    # Missing configured profile warns in grove policy (does not crash --set before file exists).
    (sb.tool / "config.json").unlink()
    r = sb.grove("policy", "demo", "--set", "briefProfile=future-prof")
    assert "not found" in r.err and "future-prof" in r.out

    # Unsafe env in active profile is refused by grove policy.
    write_profile(user_profiles(sb), "evil.md", "---\nenv:\n  LD_PRELOAD: /tmp/x.so\n---\nEvil.\n")
    r = sb.grove("policy", "demo", "--set", "briefProfile=evil", ok=False)
    assert "refused" in r.err and "LD_PRELOAD" in r.err

    # Clearing via --set briefProfile=none or --reset restores clean state.
    sb.grove("policy", "demo", "--reset")
    assert "BRIEFPROFILE" not in sb.grove("policy", "demo").out


def test_policy_share_preserves_brief_profile_case_and_triage_checks_bad_value(sb, repo):
    ds = sb.add_repo("team-pack", files={"repos.json": json.dumps({"repos": sb.repos}, indent=2) + "\n"})
    write_profile(user_profiles(sb), "KernelBuild.md", "Kernel rules.\n")
    r = sb.grove("policy", "demo", "--set", "briefProfile=KernelBuild", "--share")
    wt = sb.dev / "team-pack" / "quick-Policy-demo"
    assert wt.is_dir() and "committed on quick-Policy-demo" in r.out
    assert sb.git("log", "-1", "--format=%s", cwd=wt) == "repos.json: demo briefProfile KernelBuild"
    assert ds.is_dir()

    from test_triage import triage, write
    write(ds / "repos.local.json", {"repos": [
        {"name": "broken", "url": "https://example.invalid/broken.git", "tracker": None,
         "briefProfile": "../escape"}]})
    problems = "\n".join(triage(sb, "policy", "bad-profile", "broken")["problems"])
    assert '"briefProfile" is a brief profile name or null' in problems


def test_help_surfaces_profile_flag_and_zero_side_effects_when_unused(sb, repo, grove_mod, fakes, monkeypatch):
    for cmd in ("new-ticket", "new-quick", "open", "helper"):
        assert "--profile <name>" in sb.grove(cmd, "--help").out, cmd
    assert "briefProfile" in sb.grove("policy", "--help").out

    # Zero side effects in herdr_open when no brief profile is configured.
    sb.grove("new-quick", "demo", "Untouched")
    wt = sb.dev / "demo" / "quick-Untouched"
    monkeypatch.setattr(grove_mod, "load_repos", lambda: pytest.fail("herdr_open read the repo list"))
    monkeypatch.setattr(grove_mod, "find_repo", lambda *a, **k: pytest.fail("herdr_open read the repo list"))
    assert grove_mod.herdr_open("demo", wt, "1/1")
    create = [c for c in fakes.calls if c[:3] == ("herdr", "workspace", "create")][-1]
    assert "--env" not in create
    assert not grove_mod.profiles_module().profile_record(wt).exists()
