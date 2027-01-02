#!/usr/bin/env python3
"""grove: the worktree workflow, one command for Windows, WSL / Linux and macOS.

One change = one branch = one worktree = one agent session. Layout, one folder
per repo under <dev>, the folder that holds the pack's repo (C:\\dev or ~/dev,
typically; GROVE_DEV_ROOT overrides it):

  <dev>/<repo>/main                 base clone (main only, never edited)
  <dev>/<repo>/PROJ-XXXX-ShortName  a ticket's worktree, branch = folder name
  <dev>/<repo>/GH-12-ShortName      the same for GitHub issue #12 (a github-tracked repo)
  <dev>/<repo>/quick-ShortName      a change with no ticket; still a PR
  <dev>/<repo>/review-PR<N>         someone else's PR #N, to review: detached, no branch, read-only

  grove new-ticket    <repo> <PROJ-XXXX|GH-12> [<ShortName>] [--base <branch>] [--no-jira] [--no-code [--note <text>]]
                      start a ticket; --no-code: work that is not code (its notes in <ticketsFolder>/<folder>/)
  grove new-quick     <repo> <ShortName> [--base <branch>] [--prompt <text>] [--ephemeral]   start a quick change
  grove schedule      [list|add|run|pause|resume|remove|runs|approve|deny|tick] [<name>]   work on a timer or an event
                      new-ticket / new-quick --from-branch [--note <text>]: continue the branch pushed from another machine
  grove handoff       [[<repo>] <folder>] [--note <text>] [--json]
                      check a change is clean and pushed, and print the command that continues it on another machine
  grove publish       <repo> <folder>         skip the PR: push a quick change or a no-code ticket to main, or its
                      --base ("directPush" repos). publish-quick <repo> <ShortName> is the same for a quick change.
  grove pre-finish    [<path>] [--skip-pre-finish]   run the repo's preFinish check (policy) before a push; publish runs it itself
  grove new-review    <repo> <PR#>            check out a PR to review it (again: move it to the PR's new head)
  grove review-press <repo> <PR>          the Run full review button: label the PR full-review (--sha, --webhook)
  grove review-record [<repo>]            per repo: PRs triage would have skipped or light-reviewed, and the misses
  grove review        <repo> <PR#> [--post]   review a PR in bot mode (autoReview repos): print the verdict; --post posts it as a comment
  grove remove        [[<repo>] <folder>] [--force] [--close-holders] [--no-jira]
                      remove a worktree: a ticket's or quick change's after merge, or a review checkout.
                      <folder>: PROJ-XXXX[-Name], GH-12[-Name], quick-<Name> or review-PR<N>. In a
                      worktree, no arguments: that one, checked now and removed once its tab closes.
                      (remove-ticket <repo> <key|quick-Name>, remove-quick <repo> <Name> and
                      remove-review <repo> <PR#> are the same, by their older names.)
  grove gc            [<repo>] [--dry-run] [--yes] [--ephemeral-only]
                      find and remove clean, closed worktrees that are merged into their base or ephemeral
                      with no unmerged commits (dry-run preview by default; --yes removes them)
  grove add-repo      <repo> [<url>] [--scope work|personal] [--tracker <tracker>|--no-tracker]
                      [--default-change ticket|quick] [--direct-push] [--share]
  grove tickets       [<repo>]                list worktrees
  grove board         [<repo>]                worktrees with herdr agent state and ticket / PR status
  grove holders       <path>                  processes with a working directory (or a program) inside <path>
  grove policy        [<repo>] [--init-local]   each repo's policy and worktree setup, defaults filled in
                      (--init-local: write repos.local.json from repos.example.json, or bring it up to date)
                      <repo> --set key=value [--share] | --reset | --here on|off   change it (repos.local.json, config.json, or a PR)
  grove device        [add|list|remove|take|release] [<name>] [--for 30m] [--no-wait]   a test machine one agent holds at a time (opt-in)
  grove info          [--json] [--name <text>|none]   who this grove is: name, environment, machine, pack, version, features
  grove triage        [<text>] [--no-agent] [--json]   grove misbehaves: snapshot its state and logs, and start an
                      agent that finds the cause and drafts an issue (it asks before posting or changing anything)
  grove setup         [status|install|capture]   lay down / inspect / capture this machine's setup
  grove ui                                    interactive: repos, up to date?, settings (grove tui's repos screen at a terminal)
  grove tui           [<repo>]                live board: worktrees, agents, tickets, PRs; start, open, finish and remove work
  grove open          [[<repo>] <folder>] [--no-focus]   switch to a worktree's herdr workspace, or open one with claude (inside herdr)
  grove model         [<model> [[<repo>] <folder>]] [--default <model>|none]   the model each claude runs; switch one; the default
  grove mode          [[<repo>] <folder>] [ask|edits|auto|full]   each agent's permission mode; switch one
  grove deps          [[<repo>] <folder>]     apply the worktree setup again: finish a .venv, copies, npm install
  grove task          [--on <machine>] [<name> [args...]]   run one of this repo's tasks in the checkout it runs in (or on a linked machine); no name: list them
  grove serve         [args...]               start the checkout's app: its serve task, or the repo's own way to run
  grove stop          [[<repo>] <folder>] [--task <name>]   stop what grove task / serve runs there (Ctrl+C in its herdr pane)

A repo's entry is its URL and policy: scope (work|personal), tracker
({"type": "jira", "project": "PROJ"}, {"type": "github", "repo": "<owner>/<name>"}
for that repo's GitHub Issues, or null for none: no tickets), defaultChange
(ticket|quick), directPush (a quick change or a no-code ticket may skip the
PR), protected (review is never skipped, whatever directPush says), autoReview (grove tui checks out each PR asking your review there, and
its claude takes a second look) and ticketsFolder (the folder no-code tickets
keep their notes in, e.g. "tickets"; null: the repo has none) and agentMode
(the permission mode its agents start in, ask|edits|auto|full; null: each
agent's own default). A missing key
means scope work and the pack's default policy (pack.json's "defaultPolicy";
built in: no tracker). grove policy and --tracker write a tracker as
jira:<PROJECT>, github:<owner>/<name> or none.

Packs: grove is the engine; what is one environment's (its repo lists,
profiles, tasks, conventions, logo and pack.json's settings: Jira (site,
cloudId, MCP, status names), GitHub org, default policy, new-ticket questions)
is its pack, a folder: GROVE_PACK, else the path in ~/.grove/pack, else the
nearest folder at or above grove.py with a pack.json (the pack that holds this
engine as its grove/ submodule). grove info shows it. The engine brings the
managed files setup installs (dev/, desk/, claude/), with the pack's
dev/conventions.md put into dev/CLAUDE.md at its include line.

repos.local.json (local, never committed) in the pack repo's base clone is
this environment's list of repos: a full entry for each (grove add-repo writes
one; grove policy <repo> --set edits it). repos.json (in the pack,
committed, empty until the team shares an entry) holds entries the same for
everyone, changed by PR (grove add-repo --share, grove policy --share); an
entry in repos.local.json of the same name overrides one there key by key, and
grove policy shows which values are overridden. A repo in either is known here.
repos.example.json (in the pack, committed) is only ever a seed: grove
writes a missing repos.local.json from it (grove policy --init-local, setup
install, or the first command that needs the repos).

config.json (local, never committed), beside repos.local.json, holds the
profile, the "worktree" section and the "repos" list: the names of the repos
worked with in this environment. Without the list every known repo is. A full
entry in that list is from before repos.local.json held them: it still works,
and grove policy --init-local moves it there.

Models: config.json's "model" (opus, sonnet, haiku, fable, or a full id) is
what every claude grove starts gets (claude --model), and --model on new-ticket,
new-quick, new-review and open overrides it for one. Without it, Claude Code's
own default applies: ~/.claude/settings.json's "model", which a /model switch in
any session rewrites, so one upgraded session makes every later one start on
that model; a grove default keeps a switch to the session it was made in. grove
model shows the default and what each open worktree's claude runs (from its
session's transcript, as grove tui's MODEL column), switches one (/model typed
into it, idle only) and sets the default (--default).

Permission modes: one set for every agent, safest first: ask (asks before
edits and commands), edits (edits without asking), auto (acts without asking,
holding back what looks risky) and full (asks nothing). Each is mapped to the
agent's own settings: Claude Code's permission modes (manual, acceptEdits,
auto, bypassPermissions); OpenCode's TUI auto-accept and its permission rules
(its auto denies a few destructive commands, having no judge of risk);
Antigravity's --mode and --dangerously-skip-permissions. An agent with no
setting for a mode gets the nearest safer one. A repo's policy "agentMode" is
what its agents start in, --mode on new-ticket, new-quick, new-review and open
overrides it, and grove mode <mode> switches a running one: a claude by
Shift+Tab (read back from its footer), any other agent (and a claude into full,
which needs a start flag) by /exit and a start again in its pane, continuing
its session, idle only. board --json reports each agent's mode.

Worktree setup: what a new worktree gets beyond git's checkout, in three
layers, each overriding the one before key by key. Built in: a .venv by uv for
a Python project, npm for a Node one (npm ci with a package-lock.json, so
the lockfile is never rewritten), and main's .env copied. Then a profile,
profiles/<name>.json in the pack (committed, so others can use it),
chosen by "profile": "<name>" in config.json. Then config.json's own
"worktree" section, for this machine only. Both are {"<repo>": {...}} with
"copy" (single small files from main; never folders, data/, out/, caches or
*.local.json), "python" (auto|uv-sync|requirements|none), "node"
(auto|install|ci|none), "run" (commands run in the worktree afterwards) and
"runInReview" (a review checkout skips run steps unless this is true: they
would run the PR's code). Only paths and commands, never secrets. grove names
no repo itself; grove policy shows each repo's setup and where each value comes
from. A new worktree also lists the small gitignored files main has that it
lacks, as candidates for copy. A setup step that fails (uv, npm, a run step)
leaves the worktree without a half-built .venv and is repeated at the end;
grove deps finishes it.

Tasks: scripts that make working with one repo easier, run by grove task in
a checkout of it (grove serve runs the one called serve). grove names none: it
finds <repo>/<name>.<ext> in config.json's "tasks" folders (this machine's, in
order; often a developer's own repo), then the pack's tasks/ (the
team's). .ps1, .cmd, .bat and .py on Windows; .sh, .py and executables
elsewhere. Without a serve task, grove serve runs the repo's own way to run
itself: .wp-env.json, a compose file, package.json's dev or start script. A task
runs in the checkout, with Ctrl+C switched on and GROVE_REPO, GROVE_CHECKOUT and
GROVE_BASE (the base clone) set.

Jira: new-ticket and remove move the ticket (to the pack's start and done
statuses, In Progress and Done unless pack.json's "jira" names others) when
JIRA_EMAIL and JIRA_API_TOKEN are set and --no-jira is not given; the Claude
Code skills pass --no-jira and move it through the Jira MCP instead. On
Windows they are read from the user environment when the process lacks them,
so setting them once there needs no restart of herdr or the shell.

Base branch: a change that belongs on an integration branch rather than main
(feature PRs that merge into one branch, which alone merges to main) is cut
with --base <branch> on new-ticket or new-quick: from origin/<branch>, or a
local branch of that name (the integration branch's own worktree, not pushed
yet); a branch that is neither is refused. grove records it as git config
branch.<name>.grove-base, which git deletes with the branch, and from then on
/finish-ticket rebases on it and opens the PR against it, publish-quick pushes
to it, remove's ancestry check uses it, and tickets and board show it. Without
--base nothing is recorded and main is the base, as before.

Epics: a big task is a Jira epic (or a GitHub issue, GH-33, whose task list
and sub-issues are its steps) whose children are its steps and whose
integration branch (one child's, the branch ticket's) alone merges to main.
new-ticket --epic <epic> (or grove epic <epic> --link) records that branch as
branch.<name>.grove-epic; a ticket started without --base in a repo that
records an epic has its Jira parent read (a GitHub epic's steps, gh), and a step of a recorded epic is
cut from its integration branch as --base would. grove epic shows the epic's
children with status, worktree, agent and PR, and the integration PR. A GitHub
epic's task list may name issues of other repos grove knows (owner/name#12):
those steps are worked in their own repo, cut from its integration branch (the
one it records for the epic's ref, else one of the same name), and --sync-pr
writes the Plan into every repo's integration PR, each linking the others.

Removing: what remove does follows from the folder. A ticket's or quick
change's must be merged (or --force) and clean (or --force); its branch is
deleted, main pulled, and a ticket moved in its tracker. A review checkout
needs no merge, has no branch of its own (leftover review branches go) and
pulls nothing. Run from inside the worktree (its own agent tab), remove does
every check, and the tracker step, now, then starts a detached reaper and
exits. The reaper waits until
nothing holds the folder (inside herdr it first closes the worktree's
workspace, once the agent there is idle), checks that HEAD has not moved and
the worktree is still clean, and removes it as from outside. Meanwhile
grove tickets and board show "removal pending"; its log is
~/.grove/logs/<repo>-<folder>.log. From outside, remove removes it now,
stopping a waiting reaper.

Reviews: new-review fetches a PR's head with gh and git (refs/pull/<N>/head)
and checks it out detached at <dev>/<repo>/review-PR<N>, with the same
dependency setup as a change's worktree and no local branch. grove remove
<repo> review-PR<N> refuses while something holds the folder, removes the
worktree and deletes any review branch left over (pr<N>, or one at the PR's
head). No tracker is touched.

Python: a worktree with a Python project (pyproject.toml with uv.lock, or
requirements.txt; the worktree setup's "python" can pick one) gets its own .venv, built by uv from its cache (uv sync, or
uv venv + uv pip install -r), with main's venv's Python unless the repo pins
one; it is removed with the worktree. A worktree from before has a .venv link
to main's venv instead; removing it removes the link only.

GitHub Issues: a ticket is GH-<number> (new-ticket also takes #12 or 12) and
gh reads it: new-ticket refuses a closed issue and, without a ShortName, makes
one from its title; the PR says "Closes #12", so merging closes it, and
remove closes it with gh if that did not happen. Nothing is In Progress.

herdr: run inside herdr (HERDR_ENV=1), new-ticket, new-quick and new-review
also open a herdr workspace in the worktree and start claude there,
remove closes it (and any other herdr pane in the worktree) instead of
stopping processes (run from inside it, once its agent is idle), and board
shows each worktree's agent state (board from any shell, as long as a herdr server is running). Otherwise,
outside herdr nothing changes.

Installed as the grove command (pyproject.toml): uv tool install --editable
<pack>/grove, the engine as the pack's base clone holds it (a submodule), so
the command runs this file from there and pulling the pack updates it. One code path for every OS: what differs is left
to the two dependencies, psutil (finds and stops the processes that hold a
worktree open) and colorama (turns on ANSI colour in a Windows console; a no-op
elsewhere). Run as python grove.py without them, every command but the holder
checks still works, in plain text. The one setting that still differs by OS is
git's core.autocrlf (git_config_wanted says why).
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as _dt
import difflib
import hashlib
import importlib
import importlib.util
import json
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

try:
    import grove_fs
except ImportError:  # an editable install made before grove_fs existed does not list it: load it from beside this file
    import importlib.util as _ilu
    _path = Path(__file__).with_name("grove_fs.py")
    if _path.exists():
        _spec = _ilu.spec_from_file_location("grove_fs", _path)
        grove_fs = _ilu.module_from_spec(_spec)
        sys.modules["grove_fs"] = grove_fs
        _spec.loader.exec_module(grove_fs)
    else:  # grove.py copied alone: plain reads and replaces, as before grove_fs
        class grove_fs:  # noqa: N801 - stands in for the module
            replace = staticmethod(os.replace)

            @staticmethod
            def read_text(path, encoding="utf-8"):
                return Path(path).read_text(encoding=encoding)


class _OnFirstUse:
    """A module imported the first time it is used: psutil (the holder checks)
    and urllib (Jira) cost every command's start some 40 ms, and most commands
    never touch them."""

    def __init__(self, name: str):
        self._name, self._module = name, None

    def __getattr__(self, attr: str):
        if self._module is None:
            self._module = importlib.import_module(self._name)
        return getattr(self._module, attr)


# Run as python grove.py without the install, psutil may be missing: everything but the holder checks works.
psutil = _OnFirstUse("psutil") if importlib.util.find_spec("psutil") else None
urllib_request, urllib_error = _OnFirstUse("urllib.request"), _OnFirstUse("urllib.error")

HERE = Path(__file__).resolve().parent

# --- the pack -------------------------------------------------------------------
# grove is the engine; a pack is one environment's configuration: its repo
# lists (repos.json, repos.example.json), profiles/, tasks/, its conventions
# (dev/conventions.md, put into the installed <dev>/CLAUDE.md), its logo and
# pack.json, the settings that would otherwise be one team's defaults in this
# code. The engine (this folder, ENGINE_DIR) brings the rest of the managed
# files setup installs: dev/, desk/ and claude/. One pack folder, found once,
# here: GROVE_PACK, else the path in ~/.grove/pack, else the nearest folder at
# or above this grove.py that has a pack.json (a pack holds the engine as its
# grove/ submodule: <pack>/grove/grove.py finds <pack>/pack.json; a checkout
# with the pack's files beside grove.py, the layout before the split, finds
# its own), else the folder grove.py runs from. The machine's own files
# (config.json, repos.local.json) live once, in the base clone of the pack's
# repo when there is one (a pack worktree uses main's), else in the pack
# folder itself.

PACK_POINTER = Path.home() / ".grove" / "pack"
PACK_JSON = "pack.json"
PACK_ERRORS: list[str] = []  # a pack that is set but unusable: every command refuses (main) rather than guess
# The engine's own committed files: grove.py, the managed files dev/, desk/ and claude/.
ENGINE_DIR = HERE


def checkout_base(folder: Path) -> Path | None:
    """<x>/<repo>/main when folder is a checkout in <x>/<repo>/ (that base clone
    itself or a worktree beside it), else None."""
    main = folder.parent / "main"
    return main if (main / ".git").exists() else None


def pack_setting() -> tuple[Path | None, str]:
    """(folder, what set it) of the pack this environment names: GROVE_PACK,
    else the path in ~/.grove/pack (relative to ~/.grove); (None, "") when
    neither does."""
    raw = os.environ.get("GROVE_PACK", "").strip()
    source = "GROVE_PACK"
    if not raw:
        try:
            lines = PACK_POINTER.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            lines = []
        raw, source = next((x.strip() for x in lines if x.strip()), ""), str(PACK_POINTER)
    if not raw:
        return None, ""
    p = Path(os.path.expanduser(raw))
    return (p if p.is_absolute() else PACK_POINTER.parent / p).resolve(), source


def pack_above(folder: Path) -> Path | None:
    """The nearest folder at or above folder that has a pack.json: the pack
    whose grove/ submodule this engine is (or, before the split, the checkout
    grove.py runs from). None when there is none."""
    return next((d for d in (folder, *folder.parents) if (d / PACK_JSON).is_file()), None)


def read_pack(folder: Path) -> dict:
    """The pack's pack.json, {} when it has none. An unreadable one is an error
    (PACK_ERRORS), never a silent fall back to the built-in defaults."""
    path = folder / PACK_JSON
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        PACK_ERRORS.append(f"{path} could not be read: {e}")
        return {}
    if not isinstance(data, dict):
        PACK_ERRORS.append(f"{path} could not be read: it is not a JSON object.")
        return {}
    return data


_pack_set, PACK_SOURCE = pack_setting()
if _pack_set is not None and not _pack_set.is_dir():
    PACK_ERRORS.append(f"{PACK_SOURCE} names the pack {_pack_set}, which is not a folder. Fix or remove that setting.")
_pack_found = None if _pack_set is not None else pack_above(HERE)
# The pack's committed files are read here.
PACK_DIR = _pack_set or _pack_found or HERE
PACK = read_pack(PACK_DIR)
# The engine is the pack's submodule (<pack>/grove), not the folder the pack's files sit in.
ENGINE_IN_PACK = PACK_DIR != ENGINE_DIR and PACK_DIR in ENGINE_DIR.parents


def pack_str(key: str) -> str:
    """A string setting of pack.json, "" when unset (or not a string: an error)."""
    v = PACK.get(key)
    if v is None:
        return ""
    if not isinstance(v, str):
        PACK_ERRORS.append(f'{PACK_DIR / PACK_JSON}: "{key}" is a string, not {json.dumps(v)}.')
        return ""
    return v.strip()


def _dev_root() -> Path:
    """<dev>: GROVE_DEV_ROOT if set. Otherwise the folder that holds the pack's
    repo, when the pack is a checkout of one (<dev>/<repo>/main or a worktree
    beside it: the installed command is an editable install of that base clone).
    Else ~/dev."""
    if os.environ.get("GROVE_DEV_ROOT"):
        return Path(os.environ["GROVE_DEV_ROOT"])
    base = checkout_base(PACK_DIR)
    return base.parent.parent if base else Path.home() / "dev"


DEV_ROOT = _dev_root()
# The pack's repo under <dev>, where a repos.json change for everyone is a quick
# change with a PR: pack.json's "repo", else the repo the pack folder is a
# checkout of; None when neither (sharing by PR is then not possible).
PACK_REPO = pack_str("repo") or (PACK_DIR.parent.name if checkout_base(PACK_DIR) else None)
_pack_base = DEV_ROOT / PACK_REPO / "main" if PACK_REPO else None
# Where config.json and repos.local.json live: the pack repo's base clone, else the pack folder.
PACK_HOME = _pack_base if _pack_base and (_pack_base / ".git").exists() else PACK_DIR


def engine_home() -> Path:
    """What uv tool install --editable installs: the engine as the pack's base
    clone holds it (<dev>/<pack repo>/main/grove) when grove runs as a pack's
    submodule; else the base clone of the checkout grove.py runs from (before
    the split, the engine and the pack were one repo); else this folder."""
    if ENGINE_IN_PACK:
        base = checkout_base(PACK_DIR)
        inside = base / ENGINE_DIR.relative_to(PACK_DIR) if base else None
        return inside if inside and (inside / "grove.py").is_file() else ENGINE_DIR
    return checkout_base(ENGINE_DIR) or ENGINE_DIR


ENGINE_HOME = engine_home()


def engine_submodule_pin() -> str | None:
    """The commit SHA the pack pins ENGINE_DIR to as a git submodule, or None
    when grove is not inside a pack or is a plain (untracked) checkout there."""
    if not ENGINE_IN_PACK:
        return None
    rel = ENGINE_DIR.relative_to(PACK_DIR).as_posix()
    m = re.match(r"^160000 commit ([0-9a-f]+)\t", git_out("ls-tree", "HEAD", rel, cwd=PACK_DIR))
    return m.group(1) if m else None


def holds_grove(base: Path) -> bool:
    """Whether pulling the base clone base updates the grove that runs: it is
    the engine's checkout, or the pack's that holds it as its grove/ submodule."""
    b = os.path.realpath(base)
    sub = bool(engine_submodule_pin())
    for e in {os.path.realpath(ENGINE_HOME), os.path.realpath(HERE)}:
        if e == b or (sub and e.startswith(b.rstrip(os.sep) + os.sep)):
            return True
    return False
# <desk>: the folder for the user's sessions that are no repo change (its
# desk/CLAUDE.md is a managed file), beside <dev>: C:\desk, ~/desk.
DESK_ROOT = DEV_ROOT.parent / "desk"
REPOS_PATH = PACK_DIR / "repos.json"
CONFIG_PATH = PACK_HOME / "config.json"
REPOS_LOCAL_PATH = PACK_HOME / "repos.local.json"
REPOS_EXAMPLE_PATH = PACK_DIR / "repos.example.json"
# The pack's Jira: pack.json's "jira", {"site", "cloudId", "mcp", "statuses"}.
# The site is where grove's REST calls and ticket links go; the cloudId and the
# MCP server's tool prefix ("mcp__<server>__") are for the skills and the
# briefs, whose claude moves tickets through that MCP; "statuses" names the
# project's status for each role a ticket passes through (JIRA_ROLES). The
# skills and briefs say a status by its role, never by name, and read the
# names with grove policy or grove info. Built in: no site, no cloudId, no MCP
# prefix (whichever Jira MCP the session has), and Jira's usual names.
JIRA_ROLES = {"start": "In Progress", "review": "In Review", "done": "Done", "declined": "Declined"}
JIRA_KEYS = ("site", "cloudId", "mcp", "statuses")


def pack_jira() -> dict:
    """pack.json's "jira" with the built-ins filled in; a malformed one is an error (PACK_ERRORS)."""
    where = f'{PACK_DIR / PACK_JSON}: "jira"'
    if "jiraSite" in PACK:
        PACK_ERRORS.append(f'{PACK_DIR / PACK_JSON}: "jiraSite" is now "jira": {{"site": ...}}.')
    raw = PACK.get("jira") or {}
    if not isinstance(raw, dict) or set(raw) - set(JIRA_KEYS):
        PACK_ERRORS.append(f'{where} is an object with any of {", ".join(JIRA_KEYS)}.')
        raw = {}
    out = {}
    for k in JIRA_KEYS[:3]:
        v = raw.get(k)
        if v is not None and not isinstance(v, str):
            PACK_ERRORS.append(f'{where}: "{k}" is a string, not {json.dumps(v)}.')
            v = None
        out[k] = (v or "").strip()
    statuses = raw.get("statuses") or {}
    if not isinstance(statuses, dict) or any(r not in JIRA_ROLES or not isinstance(v, str) or not v.strip()
                                             for r, v in statuses.items()):
        PACK_ERRORS.append(f'{where}: "statuses" maps a role ({", ".join(JIRA_ROLES)}) to its status name.')
        statuses = {}
    out["statuses"] = {r: (statuses.get(r) or name).strip() for r, name in JIRA_ROLES.items()}
    return out


JIRA = pack_jira()
ENGINE_KEYS = ("channel", "tag", "url")
ENGINE_CHANNELS = ("stable", "edge")
STABLE_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
EDGE_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)-edge\.(\d+)$")
RELEASE_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


def pack_engine() -> dict:
    """pack.json's "engine", {"channel", "tag", "url"}: channel or tag (not both)
    chooses which release the pack follows; a malformed one is an error (PACK_ERRORS)."""
    where = f'{PACK_DIR / PACK_JSON}: "engine"'
    raw = PACK.get("engine")
    if raw is None:
        return {"channel": "", "tag": "", "url": ""}
    if not isinstance(raw, dict) or set(raw) - set(ENGINE_KEYS):
        PACK_ERRORS.append(f'{where} is an object with any of {", ".join(ENGINE_KEYS)}.')
        return {"channel": "", "tag": "", "url": ""}
    out = {"channel": "", "tag": "", "url": ""}
    err_before = len(PACK_ERRORS)
    for k in ENGINE_KEYS:
        v = raw.get(k)
        if v is None:
            continue
        if not isinstance(v, str):
            PACK_ERRORS.append(f'{where}: "{k}" is a string, not {json.dumps(v)}.')
            continue
        out[k] = v.strip()
    if isinstance(raw.get("channel"), str) and not out["channel"]:
        PACK_ERRORS.append(f'{where}: "channel" is one of {", ".join(ENGINE_CHANNELS)}, not {json.dumps(raw["channel"])}.')
    elif out["channel"] and out["channel"] not in ENGINE_CHANNELS:
        PACK_ERRORS.append(f'{where}: "channel" is one of {", ".join(ENGINE_CHANNELS)}, not {json.dumps(out["channel"])}.')
        out["channel"] = ""
    if isinstance(raw.get("tag"), str) and not out["tag"]:
        PACK_ERRORS.append(f'{where}: "tag" is a release tag like v1.2.1, not {json.dumps(raw["tag"])}.')
    elif out["tag"] and not RELEASE_TAG_RE.match(out["tag"]):
        PACK_ERRORS.append(f'{where}: "tag" is a release tag like v1.2.1, not {json.dumps(out["tag"])}.')
        out["tag"] = ""
    if out["channel"] and out["tag"]:
        PACK_ERRORS.append(f'{where}: set "channel" or "tag", not both.')
        out["tag"] = ""
    elif not out["channel"] and not out["tag"] and len(PACK_ERRORS) == err_before:
        PACK_ERRORS.append(f'{where}: set either "channel" ({", ".join(ENGINE_CHANNELS)}) or "tag" (like v1.2.1).')
    return out


PACK_ENGINE = pack_engine()
# The Jira site: JIRA_SITE, else the pack's. Without one, grove never calls
# Jira (jira_headers is None) and shows a ticket's key without a link.
JIRA_SITE = os.environ.get("JIRA_SITE") or JIRA["site"]
# A status by its role: STATUS["review"] is the status a ticket goes to when its PR opens.
STATUS = JIRA["statuses"]
# The GitHub owner a new repo's URL defaults to (grove add-repo <name>); without one, add-repo asks for the URL.
GITHUB_ORG = pack_str("githubOrg")
# The holders --close-holders may stop: process names without .exe, any case.
HOLDER_ALLOWLIST = ["claude", "agy", "bwrap", "opencode", "opencode.exe", "codex", "codex.exe", "node", "bash", "sh", "zsh", "powershell", "pwsh", "cmd", "conhost", "ssh"]
KEY_RE = re.compile(r"^[A-Z][A-Z0-9]+-[0-9]+$")
GH_PREFIX = "GH"  # a GitHub issue's key: GH-12, branch GH-12-ShortName
SHORT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
# How to get psutil: install the grove command, once per environment.
# Run from an engine checkout with no pack above it and none named.
NO_PACK = (f"grove found no pack: none is named, and no folder at or above {HERE} has a {PACK_JSON}. Point grove at"
           f" one: GROVE_PACK=<pack folder> for one shell or a trial, or the folder on the first line of {PACK_POINTER}"
           f" for this user; or run the engine as a pack's grove/ submodule, installed with uv tool install --editable"
           f" <pack>/grove. A pack is a folder with a pack.json and a repos.json (README: Packs; the engine's"
           f" examples/pack is one to start from).")
INSTALL_HINT = (f'Install the grove command with uv (https://docs.astral.sh/uv/): uv tool install --editable '
                f'"{ENGINE_HOME}" --constraints "{ENGINE_HOME / "constraints.txt"}"  (README: Setting up a new machine).')


def jira_browse(key: str) -> str:
    """A Jira issue's page, or the key alone when no Jira site is set."""
    return f"https://{JIRA_SITE}/browse/{key}" if JIRA_SITE else key


def jira_details() -> dict:
    """The pack's Jira as grove policy and grove info --json show it: site (with
    JIRA_SITE), cloudId and mcp (the MCP server's tool prefix), None when unset,
    and the status name of each role."""
    return {"site": JIRA_SITE or None, "cloudId": JIRA["cloudId"] or None, "mcp": JIRA["mcp"] or None,
            "statuses": dict(STATUS)}


def jira_mcp() -> str:
    """How a brief names the Jira MCP: with its tools' prefix and cloudId when the pack names them."""
    bits = [f"its tools {JIRA['mcp']}*" if JIRA["mcp"] else "", f"cloudId {JIRA['cloudId']}" if JIRA["cloudId"] else ""]
    bits = [b for b in bits if b]
    return "the Jira MCP" + (f" ({', '.join(bits)})" if bits else "")

# --- output -------------------------------------------------------------------

# Line by line, so our output and git's (and stderr) interleave in order. A
# character the console cannot show (a herdr label can hold any) prints as ?.
sys.stdout.reconfigure(line_buffering=True, errors="replace")
# Colour on a terminal, once colorama has turned on ANSI handling in a Windows
# console (Windows Terminal has it already, a PowerShell 5.1 console window does
# not); colorama does nothing elsewhere. Without colorama, no colour at all.
# Not on a terminal (piped, a skill, the tests) it is not even imported.
_COLOR = False
if sys.stdout.isatty():
    try:
        from colorama import just_fix_windows_console
    except ImportError:
        pass
    else:
        just_fix_windows_console()
        _COLOR = True


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def step(msg: str) -> None:
    print(_c("36", msg), flush=True)


def ok(msg: str) -> None:
    print(_c("32", msg), flush=True)


def note(msg: str) -> None:
    print(_c("33", msg), flush=True)


def dim(msg: str) -> None:
    print(_c("2;33", msg), flush=True)


def warn(msg: str) -> None:
    print(_c("33", f"WARNING: {msg}"), file=sys.stderr, flush=True)


_warned: set[str] = set()


def warn_once(msg: str) -> None:
    if msg not in _warned:
        _warned.add(msg)
        warn(msg)


class Fail(Exception):
    """A refusal or failure: printed in red, exit 1."""


# --- git ----------------------------------------------------------------------

def git(*args: str, cwd: Path | str | None = None, check: bool = False, quiet: bool = False) -> int:
    """Run git with its output going to the console. Returns the exit code."""
    cmd = ["git"] + ([f"-C", str(cwd)] if cwd else []) + list(args)
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL if quiet else None, stderr=subprocess.DEVNULL if quiet else None)
    if check and r.returncode:
        raise Fail(f"git {' '.join(args)} failed" + (f" in {cwd}" if cwd else ""))
    return r.returncode


def git_out(*args: str, cwd: Path | str | None = None) -> str:
    """Run git and return its stdout, stripped ("" on failure)."""
    cmd = ["git"] + ([f"-C", str(cwd)] if cwd else []) + list(args)
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def git_bytes(*args: str, cwd: Path | str | None = None) -> bytes:
    """Run git and return its raw stdout bytes (b"" on failure)."""
    cmd = ["git"] + (["-C", str(cwd)] if cwd else []) + list(args)
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout if r.returncode == 0 else b""


def git_ok(*args: str, cwd: Path | str | None = None) -> bool:
    cmd = ["git"] + ([f"-C", str(cwd)] if cwd else []) + list(args)
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def git_count(rng: str, cwd: Path) -> int:
    try:
        return int(git_out("rev-list", "--count", rng, cwd=cwd) or 0)
    except ValueError:
        return 0


# --- repo policy: repos.local.json, repos.json and config.json ---------------
# repos.local.json (local, never committed) is this developer's list of repos:
# one full entry per repo, {"name", "url", "scope", "tracker", "defaultChange",
# "directPush", "autoReview", "ticketsFolder", "agentMode", "commitRules"}. repos.json (committed, empty unless the team shares an entry)
# holds entries the same for everyone, changed by PR; a repos.local.json entry
# of a repos.json repo's name overrides it key by key, in this environment
# only. A repo in either one is known here. repos.example.json (committed)
# never sets anyone's policy: it is what a missing repos.local.json is seeded
# from. config.json (local, never committed) holds the profile, the "worktree"
# section and the "repos" list: the names of the repos worked with in this
# environment (without the list, every known repo). A full entry in that list
# is from before repos.local.json held them: still read, and moved there by
# grove policy --init-local.

POLICY_KEYS = ("scope", "tracker", "defaultChange", "directPush", "protected", "autoReview", "autoReviewPost", "autoReviewTiers", "autoReviewLightLines", "ticketsFolder", "agentMode", "commitRules", "preFinish", "release", "maxHelpers", "briefProfile")
BOOL_KEYS = ("directPush", "protected", "autoReview", "autoReviewPost", "autoReviewTiers")
# Keys added after repos.json was emptied: repos.example.json's value is what a
# new environment starts with, never a gap in an existing entry to warn about.
OPT_IN_KEYS = ("protected", "autoReview", "autoReviewPost", "autoReviewTiers", "autoReviewLightLines", "ticketsFolder", "agentMode", "commitRules", "preFinish", "release", "maxHelpers", "briefProfile")
# Where an entry's policy comes from, as grove policy's FROM column shows it.
FROM_SHARED, FROM_OVERRIDDEN, FROM_OWN, FROM_LEGACY = "repos.json", "repos.json+local", "repos.local.json", "config.json"


def read_json(path: Path) -> dict:
    return json.loads(grove_fs.read_text(path, "utf-8-sig"))


# The state files grove writes under ~/.grove carry "format": N, the shape of that file. An
# engine that meets a newer N than it knows (a development build wrote it, or a newer grove
# on this machine) says so in one line and leaves the file alone: it reads as absent and is
# never rewritten, so what the newer engine kept is not lost to a guess. A file with no
# "format" is format 1 (every file written before the key existed).
STATE_FORMAT = 1


def stamped(data: dict) -> dict:
    """data with "format" first: what a state file is written as."""
    return {"format": STATE_FORMAT, **{k: v for k, v in data.items() if k != "format"}}


def state_newer(path: Path, data=None) -> bool:
    """True, with one line the first time, when path (or data, as read from it) says a
    format newer than this engine's STATE_FORMAT. Absent or unreadable: False (the file's
    own readers already cope)."""
    if data is None:
        try:
            data = read_json(path)
        except (OSError, ValueError):
            return False
    n = data.get("format") if isinstance(data, dict) else None
    if isinstance(n, int) and not isinstance(n, bool) and n > STATE_FORMAT:
        warn_once(f"{path} is state format {n}, newer than this grove's {STATE_FORMAT} (a newer or development build wrote it): "
                  "left alone, not read or changed.")
        return True
    return False


def committed_repos() -> list[dict]:
    """repos.json's entries as committed. If it cannot be read the list is
    empty: no shared entries, the safe side."""
    try:
        return [r for r in read_json(REPOS_PATH)["repos"] if r.get("name")]
    except Exception as e:  # noqa: BLE001 - any unreadable file means "no shared policy"
        warn(f"No shared repo policy loaded from {REPOS_PATH}: {e}")
        return []


def example_repos() -> list[dict]:
    """repos.example.json's entries ([] without it). Only ever a seed."""
    if not REPOS_EXAMPLE_PATH.exists():
        return []
    try:
        return [r for r in read_json(REPOS_EXAMPLE_PATH)["repos"] if isinstance(r, dict) and r.get("name")]
    except Exception as e:  # noqa: BLE001
        warn(f"{REPOS_EXAMPLE_PATH} could not be read: {e}")
        return []


def seed_entries(committed: list[dict]) -> list[dict]:
    """What a new repos.local.json starts as: repos.example.json's entries for
    the repos repos.json does not list (a repos.json repo needs no copy: it
    applies anyway, and a copy would pin its values)."""
    names = {r["name"].lower() for r in committed}
    return [r for r in example_repos() if r["name"].lower() not in names]


def seed_local_repos(committed: list[dict]) -> list[dict]:
    """Write repos.local.json from repos.example.json when there is none, so a
    new machine (or one from before repos.local.json held the repo list) has
    its repos. Returns the entries written ([] when nothing was)."""
    if REPOS_LOCAL_PATH.exists():
        return []
    seed = seed_entries(committed)
    if seed:
        save_repo_list(REPOS_LOCAL_PATH, seed)
        print(_c("33", f"Wrote {REPOS_LOCAL_PATH} from {REPOS_EXAMPLE_PATH.name} ({', '.join(r['name'] for r in seed)}): "
                       f"this environment's repo list, yours to edit (grove policy <repo> --set ...)."),
              file=sys.stderr, flush=True)
    return seed


def local_items(committed: list[dict]) -> list[dict]:
    """repos.local.json's entries as written ([] without one), seeding it first
    when it is missing."""
    seed_local_repos(committed)
    if not REPOS_LOCAL_PATH.exists():
        return []
    try:
        items = read_json(REPOS_LOCAL_PATH)["repos"]
        if not isinstance(items, list):
            raise ValueError('"repos" is not a list')
    except Exception as e:  # noqa: BLE001
        raise Fail(f"{REPOS_LOCAL_PATH} could not be read: {e}")
    return [x for x in items if isinstance(x, dict) and x.get("name")]


def overridden(entry: dict, over: dict) -> dict:
    """entry with the keys of over that change something, marked "_overrides"
    (those keys) and "_base" (the repos.json entry). A key equal to repos.json,
    or one whose policy comes out the same, is no override."""
    after = {**entry, **over}
    before_p, after_p = policy(entry), policy(after)
    keys = [k for k, v in over.items()
            if entry.get(k) != v and not (k in POLICY_KEYS and before_p[k] == after_p[k])]
    if not keys:
        return entry
    return {**entry, **{k: over[k] for k in keys}, "_overrides": keys, "_base": entry}


def example_gaps(entry: dict, example: dict | None) -> dict:
    """The keys repos.example.json's entry of the same name has and entry
    lacks, where the lack changes something (a policy key whose default
    differs, or the url): what repos.json gave it before it was emptied."""
    if not example:
        return {}
    gaps = {k: v for k, v in example.items() if k != "name" and k not in entry and k not in OPT_IN_KEYS}
    now, filled = policy(entry), policy({**entry, **gaps})
    return {k: v for k, v in gaps.items() if k not in POLICY_KEYS or filled[k] != now[k]}


def known_repos() -> list[dict]:
    """Every repo this environment knows but config.json's old entries:
    repos.json's, each with its repos.local.json override applied, then
    repos.local.json's own, marked "_own", in the file's order."""
    committed = committed_repos()
    own: dict[str, dict] = {}
    for item in local_items(committed):
        own.setdefault(item["name"].lower(), {k: v for k, v in item.items() if not k.startswith("_")})
    out = []
    for r in committed:
        over = own.pop(r["name"].lower(), None)
        out.append(overridden(r, {k: v for k, v in over.items() if k != "name"}) if over else r)
    example = {r["name"].lower(): r for r in example_repos()}
    for key, item in own.items():
        gaps = example_gaps(item, example.get(key))
        if gaps:
            warn_once(f"{REPOS_LOCAL_PATH}: {item['name']} has no {', '.join(gaps)}, which repos.json used to give it "
                      f"({repo_line(gaps)[2:-2]}). grove policy --init-local fills them in from {REPOS_EXAMPLE_PATH.name}.")
        out.append({**item, "_own": True})
    return out


def override_notes(entry: dict) -> list[str]:
    """One "key value (repos.json: value)" per key repos.local.json overrides."""
    def show(v) -> str:
        return str(v).lower() if isinstance(v, bool) else commit_rules_label(v) if isinstance(v, dict) and set(v) <= set(COMMIT_RULE_VALUES) else str(v)

    base = entry["_base"]
    out = []
    for k in entry.get("_overrides", []):
        now, was = (policy(entry)[k], policy(base)[k]) if k in POLICY_KEYS else (entry.get(k), base.get(k))
        out.append(f"{k} {show(now)} (repos.json: {show(was)})")
    return out


def config_data() -> dict:
    """config.json as a whole ({} without one): "repos", and the worktree
    setup's "profile" and "worktree"."""
    if not CONFIG_PATH.exists():
        return {}
    try:
        data = read_json(CONFIG_PATH)
    except Exception as e:  # noqa: BLE001
        raise Fail(f"{CONFIG_PATH} could not be read: {e}")
    if not isinstance(data, dict):
        raise Fail(f"{CONFIG_PATH} could not be read: it is not a JSON object.")
    return data


def offered_agents() -> list[str]:
    """The agent kinds this grove starts, the default first: pack.json's
    "agents" (a list of kinds from AGENTS or customAgents), else every kind
    grove knows, Claude Code first; then the custom agents ("customAgents")
    the list does not name."""
    specs = agent_specs()
    custom = [k for k in specs if k not in AGENTS]
    kinds = PACK.get("agents")
    if kinds is None:
        return list(AGENTS) + custom
    where = f'{PACK_DIR / PACK_JSON}: "agents"'
    if not isinstance(kinds, list) or not kinds or not all(isinstance(k, str) and k.strip() for k in kinds):
        raise Fail(f"{where} is a list of agent kinds ({', '.join(AGENTS)}), the default first, not {json.dumps(kinds)}.")
    kinds = list(dict.fromkeys(k.strip() for k in kinds))
    unknown = [k for k in kinds if k not in specs]
    if unknown:
        raise Fail(f"{where} names {', '.join(unknown)}, which grove cannot start (it knows {', '.join(specs)}).")
    return kinds + [k for k in custom if k not in kinds]


def pack_plugins() -> list[dict]:
    """pack.json's "plugins": what this pack declares, each {"id", "name",
    "command" (argv, its program first), "contract"}; [] without it. grove
    only publishes them (grove info); a client runs them, never grove."""
    plugins = PACK.get("plugins")
    if plugins is None:
        return []
    where = f'{PACK_DIR / PACK_JSON}: "plugins"'
    shape = '{"id", "name", "command": [program, args...], "contract": 1}'
    if not isinstance(plugins, list):
        raise Fail(f"{where} is a list of plugins, each {shape}, not {json.dumps(plugins)}.")
    out, seen = [], set()
    for i, p in enumerate(plugins):
        at = f"{where}[{i}]"
        if not isinstance(p, dict):
            raise Fail(f"{at} is a plugin, {shape}, not {json.dumps(p)}.")
        pid, name, command, contract = p.get("id"), p.get("name"), p.get("command"), p.get("contract")
        if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", pid):
            raise Fail(f'{at}: "id" is the plugin\'s id, lowercase letters, digits, - and _ (such as "lichen"), not {json.dumps(pid)}.')
        if pid in seen:
            raise Fail(f'{at}: "id" "{pid}" is declared twice.')
        seen.add(pid)
        if not isinstance(name, str) or not name.strip():
            raise Fail(f'{at}: "name" is the plugin\'s display name, a non-empty string, not {json.dumps(name)}.')
        if (not isinstance(command, list) or not command
                or not all(isinstance(c, str) and c.strip() for c in command)):
            raise Fail(f'{at}: "command" is the plugin\'s program and its arguments, a non-empty list of strings '
                       f'(such as ["grove-{pid}"]), not {json.dumps(command)}.')
        if isinstance(contract, bool) or not isinstance(contract, int) or contract < 1:
            raise Fail(f'{at}: "contract" is the grove plugin contract it speaks, a whole number '
                       f'({CONTRACTS["plugins"]} here), not {json.dumps(contract)}.')
        cmds = p.get("commands", {})
        if (not isinstance(cmds, dict) or not all(re.fullmatch(r"[a-z][a-z0-9-]*", c) and isinstance(h, str) and h.strip()
                                                  for c, h in cmds.items())):
            raise Fail(f'{at}: "commands" is the grove subcommands the plugin provides, each a lowercase name and its help '
                       f'(such as {{"boot": "resume work after a reboot"}}), not {json.dumps(cmds)}.')
        steps = p.get("releaseSteps", {})
        if (not isinstance(steps, dict) or not all(k in ("before-tag", "after-publish") and isinstance(h, str) and h.strip()
                                                   for k, h in steps.items())):
            raise Fail(f'{at}: "releaseSteps" is the grove release steps the plugin runs, "before-tag" and/or "after-publish", '
                       f'each with its help, not {json.dumps(steps)}.')
        out.append({"id": pid, "name": name.strip(), "command": list(command), "contract": contract,
                    **({"commands": dict(cmds)} if cmds else {}), **({"releaseSteps": dict(steps)} if steps else {})})
    return out


def builtin_commands(p: argparse.ArgumentParser | None = None) -> set[str]:
    """Top-level subcommand names built into grove."""
    p = p or parser()
    return {n for act in p._actions if isinstance(act, argparse._SubParsersAction) for n in act.choices}


def plugin_command(name: str) -> tuple[dict, str] | None:
    """Resolve a grove subcommand name (unqualified or <plugin-id>:<cmd>) to (plugin, cmd), or None."""
    try:
        plugins = pack_plugins()
    except Fail:
        return None
    if not plugins:
        return None
    if ":" in name:
        pid, cmd = name.split(":", 1)
        plugin = next((p for p in plugins if p["id"] == pid), None)
        if not plugin:
            declared = ", ".join(p["id"] for p in plugins)
            raise Fail(f'grove {name}: no plugin "{pid}" is declared in {PACK_JSON} (declared: {declared}).')
        cmds = plugin.get("commands", {})
        if cmd not in cmds:
            if cmds:
                raise Fail(f'grove {name}: plugin "{pid}" has no command "{cmd}" (it provides {", ".join(cmds)}).')
            raise Fail(f'grove {name}: plugin "{pid}" provides no subcommands.')
        return plugin, cmd
    matches = [p for p in plugins if name in p.get("commands", {})]
    if not matches:
        return None
    if len(matches) > 1:
        ids = ", ".join(f'"{p["id"]}"' for p in matches)
        qualified = ", ".join(f"grove {p['id']}:{name}" for p in matches)
        raise Fail(f'grove {name}: command "{name}" is provided by multiple plugins ({ids}); run one of: {qualified}.')
    return matches[0], name


def plugin_command_warnings(builtin: set[str] | None = None) -> list[str]:
    """Warnings for plugin subcommands that shadow a built-in or collide across plugins."""
    try:
        plugins = pack_plugins()
    except Fail:
        return []
    if not plugins:
        return []
    own = builtin if builtin is not None else builtin_commands()
    warnings: list[str] = []
    providers: dict[str, list[str]] = {}
    for p in plugins:
        pid = p["id"]
        for c in p.get("commands", {}):
            if c in own:
                warnings.append(
                    f'plugin "{pid}" declares command "{c}", which is a built-in grove command '
                    f"(grove {c} runs grove's; use grove {pid}:{c} for the plugin)"
                )
            else:
                providers.setdefault(c, []).append(pid)
    for c, pids in providers.items():
        if len(pids) > 1:
            names = ", ".join(f'"{pid}"' for pid in pids)
            qualified = ", ".join(f"grove {pid}:{c}" for pid in pids)
            warnings.append(f'plugin command "{c}" is declared by multiple plugins ({names}); use {qualified}')
    return warnings


def run_plugin_command(plugin: dict, name: str, args: list[str], invoked: str | None = None) -> int:
    """grove <name> <args...> for a subcommand a plugin provides: runs
    <command> grove-plugin run <name> <args...> with the terminal as it is,
    GROVE_DEV (the dev folder), GROVE_PACK (the pack's folder) and GROVE_PLUGIN set, and returns its exit code."""
    label = invoked or name
    if plugin["contract"] != CONTRACTS["plugins"]:
        raise Fail(f"grove {label}: plugin {plugin['id']} speaks plugin contract {plugin['contract']}; this grove knows {CONTRACTS['plugins']}.")
    if not shutil.which(plugin["command"][0]):
        raise Fail(f"grove {label}: plugin {plugin['id']}'s program, {plugin['command'][0]}, is not on PATH.")
    env = {**os.environ, "GROVE_DEV": str(DEV_ROOT), "GROVE_PACK": str(PACK_DIR), "GROVE_PLUGIN": plugin["id"]}
    try:
        code = subprocess.call([*plugin["command"], "grove-plugin", "run", name, *args], env=env)
    except OSError as e:
        raise Fail(f"grove {label}: plugin {plugin['id']} could not start ({plugin['command'][0]}: {e.strerror or e}).") from None
    return 128 - code if code < 0 else code  # killed by a signal: the shell's 128 + signal


def run_plugin_release_step(plugin: dict, phase: str, extra_env: dict) -> int:
    """A release step a plugin declared ("releaseSteps"): <command> grove-plugin release <phase>, with the terminal as it is,
    the GROVE_RELEASE_* values and GROVE_DEV, GROVE_PACK, GROVE_PLUGIN set. Returns its exit code (non-zero stops the release)."""
    if plugin["contract"] != CONTRACTS["plugins"]:
        raise Fail(f"plugin {plugin['id']} speaks plugin contract {plugin['contract']}; this grove knows {CONTRACTS['plugins']}.")
    if not shutil.which(plugin["command"][0]):
        raise Fail(f"plugin {plugin['id']}'s program, {plugin['command'][0]}, is not on PATH.")
    env = {**os.environ, **extra_env, "GROVE_DEV": str(DEV_ROOT), "GROVE_PACK": str(PACK_DIR), "GROVE_PLUGIN": plugin["id"]}
    try:
        code = subprocess.call([*plugin["command"], "grove-plugin", "release", phase], env=env)
    except OSError as e:
        raise Fail(f"plugin {plugin['id']} could not start ({plugin['command'][0]}: {e.strerror or e}).") from None
    return 128 - code if code < 0 else code


def plugins_feature() -> list[dict]:
    """grove info's plugins: pack.json's "plugins", each with "available"
    (its program is on PATH here and it speaks the plugin contract this grove
    knows) and "why" (what is missing). Never runs one. [] when the pack
    declares none, or declares them wrongly (grove info says why)."""
    try:
        plugins = pack_plugins()
    except Fail:
        return []
    rows = []
    for p in plugins:
        if p["contract"] != CONTRACTS["plugins"]:
            why = f"it speaks plugin contract {p['contract']}; this grove knows {CONTRACTS['plugins']}"
        elif not shutil.which(p["command"][0]):
            why = f"{p['command'][0]} is not on PATH"
        else:
            why = ""
        rows.append({**p, "available": not why, "why": why})
    return rows


def check_agent(kind: str, where: str) -> str:
    """kind, when this grove offers it; else Fail naming where it came from."""
    kind = kind.strip()
    offered = offered_agents()
    if kind not in offered:
        broken = custom_agent_problems().get(kind)
        if broken:
            raise Fail(f"{where} is \"{kind}\", a custom agent grove cannot start: {broken}")
        known = "" if kind in agent_specs() else f" grove knows no agent \"{kind}\";"
        raise Fail(f"{where} is \"{kind}\":{known} this grove starts {', '.join(offered)}"
                   + (f" (pack.json's \"agents\")." if "agents" in PACK else "."))
    return kind


def default_agent() -> str:
    """config.json's "agent": which agent kind grove starts (one of
    offered_agents()), else the first that pack.json's "agents" offers, else
    "claude"."""
    agent = config_data().get("agent")
    if agent is None:
        return offered_agents()[0]
    if not isinstance(agent, str) or not agent.strip():
        raise Fail(f'{CONFIG_PATH}: "agent" must be a non-empty agent kind (one of {", ".join(offered_agents())}), not {json.dumps(agent)}.')
    return check_agent(agent, f'{CONFIG_PATH}: "agent"')


def models_accepted(kind: str | None = None) -> str:
    """What the agent grove starts takes as --model, for messages."""
    return agent_specs().get(kind or default_agent(), AGENTS["claude"])["models"]


def own_default_model(kind: str | None = None) -> str:
    """Where the agent's own default model lives, when config.json has none."""
    return agent_specs().get(kind or default_agent(), AGENTS["claude"])["own_model"]


def default_model() -> str | None:
    """config.json's "model": what every agent grove starts gets (claude
    --model, agy --model), so a /model switch in one session, which the agent
    saves as its own default for every later session, stays in that session.
    It is for the agent config.json's "agent" names. None without one: the
    agent's own default."""
    model = config_data().get("model")
    if model is None:
        return None
    if not isinstance(model, str) or not model.strip():
        raise Fail(f'{CONFIG_PATH}: "model" is {models_accepted()}, not {json.dumps(model)}.')
    return model.strip()


def save_config_value(key: str, value) -> None:
    """Set one top-level key of config.json (None drops it), keeping the rest as it is."""
    try:
        old = read_json(CONFIG_PATH) if CONFIG_PATH.exists() else {}
    except Exception as e:  # noqa: BLE001
        raise Fail(f"{CONFIG_PATH} could not be read: {e}")
    data = dict(old) if isinstance(old, dict) else {}
    if value is None:
        data.pop(key, None)
    else:
        data[key] = value
    write_config(CONFIG_PATH, data)


# --- flags: opt-in changes (GH-39) ---------------------------------------------
# New behaviour that changes an existing command or key is opt-in until a MAJOR
# release. Each flag is boolean and off by default; a flag leaves this registry
# when its behaviour becomes the default (config that still names it is ignored).
# Oldest first; the screen lists the newest first.
FLAGS: dict[str, dict] = {
    "simpleTui": {
        "title": "Simple TUI",
        "what": "grove tui and grove ui get the short footer, the space actions menu and the tab views. "
                "Off, they behave as in 1.1 (the classic keys and footer).",
        "release": "1.2.0",
        "where": "grove tui, grove ui",
    },
}


def flag_check(key: str) -> str:
    if key not in FLAGS:
        raise KeyError(f"unknown flag {key!r}; the registry has: {', '.join(FLAGS)}")
    return key


def flags_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def flags_records(data: dict | None = None) -> dict:
    """config.json's "flags": {key: {"on", "at", "by"}}. Keys the registry does not know stay as they are."""
    recs = (config_data() if data is None else data).get("flags")
    return recs if isinstance(recs, dict) else {}


def flag_on(key: str) -> bool:
    """Is this flag on? A key the registry does not know raises KeyError (a typo must not read as off)."""
    flag_check(key)
    rec = flags_records().get(key)
    return isinstance(rec, dict) and rec.get("on") is True


def flags_auto_on() -> bool:
    return config_data().get("flagsAuto") is True


def flags_apply_auto() -> list[str]:
    """With "flagsAuto" on, turn on every registered flag config has never recorded (by "auto", now),
    and queue it for the one-time notice. A flag turned off by hand has a record, so it stays off."""
    data = config_data()
    if data.get("flagsAuto") is not True:
        return []
    recs = dict(flags_records(data))
    new = [k for k in FLAGS if k not in recs]
    if not new:
        return []
    at = flags_now()
    for k in new:
        recs[k] = {"on": True, "at": at, "by": "auto"}
    data["flags"] = recs
    pending = data.get("flagsAnnounce")
    data["flagsAnnounce"] = [k for k in (pending if isinstance(pending, list) else []) if k not in new] + new
    write_config(CONFIG_PATH, data)
    return new


def flags_announce() -> None:
    """The one-time "Turned on: ..." line for flags auto opt-in turned on since the last start."""
    flags_apply_auto()
    data = config_data()
    pending = [k for k in data.get("flagsAnnounce", []) if k in FLAGS] if isinstance(data.get("flagsAnnounce"), list) else []
    if "flagsAnnounce" in data:
        save_config_value("flagsAnnounce", None)
    if pending:
        note(f"Turned on: {', '.join(FLAGS[k]['title'] for k in pending)}. grove flags to change.")


def flag_set(key: str, on: bool, by: str = "you") -> None:
    flag_check(key)
    data = config_data()
    recs = dict(flags_records(data))
    recs[key] = {"on": on, "at": flags_now(), "by": by}
    data["flags"] = recs
    write_config(CONFIG_PATH, data)


def flags_auto_set(on: bool) -> None:
    """Turning it on changes no flag now; turning it off changes none either."""
    save_config_value("flagsAuto", True if on else None)


FLAGS_AUTO_WARNING = ("Every new opt-in change will be turned on for you as soon as your grove has it. "
                      "You can turn any of them off here, one at a time.")


def flags_list() -> list[dict]:
    """Every registered flag as grove flags list --json shows it (version 1): key, on, at, by, release, where, title, what."""
    recs = flags_records()
    out = []
    for k, f in FLAGS.items():
        r = recs.get(k) if isinstance(recs.get(k), dict) else {}
        out.append({"key": k, "on": r.get("on") is True, "at": r.get("at"), "by": r.get("by"),
                    "release": f["release"], "where": f["where"], "title": f["title"], "what": f["what"]})
    return out


def cmd_flags(a) -> None:
    """grove flags: the screen; list, on, off and auto for scripts."""
    act = a.action
    if act is None:
        if sys.stdin.isatty() and sys.stdout.isatty():
            flags_announce()
            tui_module("flags").run_flags(grove_module())
            return
        act = "list"
    if act == "list":
        flags_announce()
        rows = flags_list()
        if getattr(a, "json", False):
            print(json.dumps({"version": 1, "auto": flags_auto_on(), "flags": rows}, indent=2))
            return
        print(f"Opt in to new changes automatically: {'on' if flags_auto_on() else 'off'}")
        for r in rows:
            print(f"  {r['key']:<12} {'on ' if r['on'] else 'off'}  {r['at'] or '-':<26} {r['by'] or '-':<5} {r['release']:<7} {r['title']}")
        return
    if act in ("on", "off"):
        if not a.target:
            raise Fail(f"grove flags {act} needs a flag key: {', '.join(FLAGS)}")
        if a.target not in FLAGS:
            raise Fail(f"No flag {a.target}. The flags are: {', '.join(FLAGS)}.")
        flag_set(a.target, act == "on")
        ok(f"{FLAGS[a.target]['title']} ({a.target}) is {act}.")
        return
    if act == "auto":
        if a.target not in ("on", "off"):
            raise Fail("grove flags auto needs on or off.")
        if a.target == "on":
            warn(FLAGS_AUTO_WARNING)
        flags_auto_set(a.target == "on")
        ok(f"Opt in to new changes automatically: {a.target}.")
        return
    raise Fail(f"Unknown grove flags action {act}.")


def config_items() -> list | None:
    """config.json's "repos" list (names, and old full entries), or None
    without one: no config.json, or one that only sets up worktrees."""
    data = config_data()
    if "repos" not in data:
        return None
    if not isinstance(data["repos"], list):
        raise Fail(f'{CONFIG_PATH} could not be read: "repos" is not a list.')
    return list(data["repos"])


def legacy_repos(known: list[dict] | None = None) -> list[dict]:
    """config.json's full entries, from before repos.local.json held them,
    marked "_local": read as before until grove policy --init-local moves them.
    One for a repo repos.json or repos.local.json lists is ignored."""
    names = {r["name"].lower() for r in (known if known is not None else known_repos())}
    out = []
    for item in config_items() or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        if item["name"].lower() in names:
            warn_once(f"{CONFIG_PATH}: {item['name']} has an entry in {REPOS_LOCAL_PATH.name} or repos.json too, so its "
                      f"entry here is ignored. grove policy --init-local leaves just its name here.")
            continue
        out.append({**item, "_local": True})
    if out:
        warn_once(f"{CONFIG_PATH} holds the entries of {', '.join(r['name'] for r in out)}; a repo's entry belongs in "
                  f"{REPOS_LOCAL_PATH.name} now. They work as they are; grove policy --init-local moves them.")
    return out


def load_repos() -> list[dict]:
    """Every repo this environment knows: repos.json's and repos.local.json's,
    then config.json's old entries."""
    known = known_repos()
    return known + legacy_repos(known)


def entry_home(entry: dict) -> Path | None:
    """The file an entry is edited in place in: repos.local.json for a repo
    only it lists, config.json for an old entry there; None for a repos.json
    repo (overridden in repos.local.json, or changed for everyone by PR)."""
    return CONFIG_PATH if entry.get("_local") else (REPOS_LOCAL_PATH if entry.get("_own") else None)


def entry_tracker(entry: dict | None) -> dict | None:
    """An entry's tracker with its type filled in: {"type": "jira", "project": ...},
    {"type": "github", "repo": "<owner>/<name>"}, or None for none. An entry
    without one has the pack's default (default_policy); a repo no list has is
    the default's tracker with no fixed project (Jira), or none."""
    default = default_policy()["tracker"]
    if entry is None:
        return {"type": "jira", "project": ""} if default and default["type"] == "jira" else None
    t = entry.get("tracker", default)
    return {**t, "type": t.get("type") or "jira"} if isinstance(t, dict) else None


def tracker_label(t: dict | None) -> str:
    """jira:<PROJECT>, github:<owner>/<name> or none: how policy shows a tracker, and
    what the ui's policy editor takes (parse_tracker reads it back)."""
    if t is None:
        return "none"
    return f'github:{t.get("repo") or ""}' if t["type"] == "github" else f'{t["type"]}:{t.get("project") or ""}'


def parse_tracker(s: str) -> dict | None:
    """The inverse of tracker_label. Raises ValueError for anything else."""
    if s == "none":
        return None
    if re.match(r"^jira:[A-Z][A-Z0-9]+$", s):
        return {"type": "jira", "project": s[5:]}
    if re.match(r"^github:[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", s):
        return {"type": "github", "repo": s[7:]}
    raise ValueError(f"'{s}' is not a tracker: none, jira:<PROJECT> (e.g. jira:PROJ) or github:<owner>/<name>")


# The policy of a repo whose entry leaves a key out: pack.json's
# "defaultPolicy", {"tracker": "jira:<PROJECT>" | "none", "defaultChange":
# "ticket" | "quick"}. Built in: no tracker (so quick changes), and a repo
# whose entry names a tracker gets tickets.
_default_policy: dict | None = None


def default_policy() -> dict:
    """{"tracker": a tracker dict or None, "defaultChange": "ticket" | "quick",
    for a repo with a tracker (one without has quick changes only)}."""
    global _default_policy
    if _default_policy is None:
        where = f'{PACK_DIR / PACK_JSON}: "defaultPolicy"'
        raw = PACK.get("defaultPolicy") or {}
        if not isinstance(raw, dict):
            PACK_ERRORS.append(f'{where} is an object, {{"tracker": ..., "defaultChange": ...}}.')
            raw = {}
        tracker = None
        try:
            tracker = parse_tracker(raw.get("tracker") or "none")
            if tracker and tracker["type"] != "jira":
                raise ValueError("a default tracker is jira:<PROJECT> or none: a GitHub tracker is one repo's")
        except (ValueError, TypeError) as e:
            PACK_ERRORS.append(f"{where}: {e}.")
            tracker = None
        change = raw.get("defaultChange") or "ticket"
        if change not in ("ticket", "quick"):
            PACK_ERRORS.append(f'{where}: "defaultChange" is ticket or quick, not {json.dumps(change)}.')
            change = "ticket"
        _default_policy = {"tracker": tracker, "defaultChange": change}
    return _default_policy


def ticket_questions(tracker_type: str) -> list[dict]:
    """The questions grove tui asks about a new ticket before handing it to the
    launcher, for a repo tracked in tracker_type (jira, github): pack.json's
    "newTicketQuestions", each {"ask", "trackers" (default: every one),
    "instruction" (what the launcher's claude is told to do about it, in its
    create step), "options": [{"value", "label", "detail", "brief" (the line
    the brief gets for that answer), "confirm" (a note in the confirmation)}]}.
    Built in: none. A malformed one is an error (PACK_ERRORS) and is skipped."""
    raw = PACK.get("newTicketQuestions") or []
    where = f'{PACK_DIR / PACK_JSON}: "newTicketQuestions"'
    if not isinstance(raw, list):
        PACK_ERRORS.append(f"{where} is a list of questions.")
        return []
    out = []
    for i, q in enumerate(raw):
        try:
            opts = q["options"]
            if not (isinstance(q["ask"], str) and q["ask"].strip() and isinstance(opts, list) and len(opts) >= 2):
                raise ValueError
            options = [{"value": str(o.get("value") or o["label"].lower()), "label": str(o["label"]),
                        **{k: str(o.get(k) or "") for k in ("detail", "brief", "confirm")}} for o in opts]
            if len({o["value"] for o in options}) != len(options):
                raise ValueError
            trackers = q.get("trackers") or ["jira", "github"]
        except (KeyError, TypeError, ValueError, AttributeError):
            PACK_ERRORS.append(f'{where}[{i}] is {{"ask": "...", "options": [{{"label": ...}}, ...two or more, distinct]}}.')
            continue
        if tracker_type in trackers:
            out.append({"ask": q["ask"].strip(), "instruction": str(q.get("instruction") or ""), "options": options})
    return out


def pack_logo_path() -> Path | None:
    """pack.json's "logo": a Python file in the pack (PIXELS, CODES, PALETTE and
    LINE) for grove tui's header; None without one, or when it is missing."""
    rel = pack_str("logo")
    if not rel:
        return None
    path = PACK_DIR / rel
    return path if path.is_file() else None


def default_policy_words() -> str:
    """The default policy, for a message: "Jira PROJ tickets" or "no tracker, quick changes"."""
    d = default_policy()
    if d["tracker"] is None:
        return "no tracker, quick changes"
    return f'Jira {d["tracker"]["project"]} {d["defaultChange"]}s'


def policy(entry: dict) -> dict:
    """One entry with its defaults filled in. A missing key is work, and the
    pack's default policy (default_policy); without a tracker there are no
    tickets, so the default change is always quick. "from" says where the entry
    lives: repos.local.json, repos.json, repos.json with an override from
    repos.local.json (repos.json+local), or an old entry in config.json."""
    tracker = tracker_label(entry_tracker(entry))
    return {
        "repo": entry["name"],
        "from": (FROM_LEGACY if entry.get("_local") else FROM_OWN if entry.get("_own")
                 else FROM_OVERRIDDEN if entry.get("_overrides") else FROM_SHARED),
        "scope": entry.get("scope") or "work",
        "tracker": tracker,
        "defaultChange": "quick" if tracker == "none" else (entry.get("defaultChange") or default_policy()["defaultChange"]),
        "directPush": bool(entry.get("directPush")),
        "protected": bool(entry.get("protected")),
        "autoReview": bool(entry.get("autoReview")),
        # The review bot's watcher (grove schedule --on pr-head) posts its reviews only with this; without it, it records (shadow).
        "autoReviewPost": bool(entry.get("autoReviewPost")),
        # Off: every PR gets the full review (triage stays shadow-only). On: grove review acts on triage's skip / light / full decision.
        "autoReviewTiers": bool(entry.get("autoReviewTiers")),
        # The largest diff (lines added + removed) a light review may take.
        "autoReviewLightLines": entry["autoReviewLightLines"] if isinstance(entry.get("autoReviewLightLines"), int) and not isinstance(entry.get("autoReviewLightLines"), bool) and entry["autoReviewLightLines"] > 0 else 80,
        "ticketsFolder": entry.get("ticketsFolder") or None,
        # The permission mode its agents start in (MODES); None: each agent's own default.
        "agentMode": entry.get("agentMode") if entry.get("agentMode") in MODES else None,
        # {"signoff": "required", "aiTrailers": "forbid"}, only the rules set; None: no commit rules.
        "commitRules": commit_rules(entry.get("commitRules")),
        # A command run in the worktree before finish pushes anything; None: no check.
        "preFinish": entry["preFinish"].strip() if isinstance(entry.get("preFinish"), str) and entry["preFinish"].strip() else None,
        # grove release's section (grove_release.py): None until set; the defaults are detected when it runs.
        "release": entry["release"] if isinstance(entry.get("release"), dict) and entry["release"] else None,
        # The most helpers one of its tasks may have open (grove helper); None: config.json's, else 3.
        "maxHelpers": entry["maxHelpers"] if isinstance(entry.get("maxHelpers"), int) and not isinstance(entry.get("maxHelpers"), bool) and entry["maxHelpers"] >= 0 else None,
        # Default brief profile name (--profile) for this repo; None: config.json's or none.
        "briefProfile": (entry["briefProfile"].strip()
                         if isinstance(entry.get("briefProfile"), str)
                         and profiles_module().valid_name(entry["briefProfile"].strip())
                         and entry["briefProfile"].strip().lower() not in ("none", "null") else None),
    }


def find_repo(name: str, repos: list[dict] | None = None) -> dict | None:
    for r in repos if repos is not None else load_repos():
        if r["name"].lower() == name.lower():
            return r
    return None


def repos_with(key: str) -> list[str]:
    return [r["name"] for r in load_repos() if policy(r)[key]]


def skips_review(p: dict) -> bool:
    """May a quick change or a no-code ticket of this policy skip the PR
    (grove publish)? Only with directPush, and never in a protected repo,
    whatever its directPush says."""
    return p["directPush"] and not p["protected"]


# --- commit identity ------------------------------------------------------------
# config.json's "identities" gives a name and email per scope ("work",
# "personal"), and optionally per repo under "repos"; a repo's own wins over its
# scope's. grove sets them in each base clone's own git config (worktrees share
# it), reports drift in setup status, and refuses to push commits made with
# another email. Without "identities" nothing here does anything.

def identities_config() -> dict:
    """config.json's "identities", checked: {} when there is none."""
    raw = config_data().get("identities")
    if raw is None:
        return {}
    where = f'{CONFIG_PATH}: "identities"'

    def one(v, label: str) -> dict:
        if (not isinstance(v, dict) or not all(isinstance(v.get(k), str) and v[k].strip() for k in ("name", "email"))
                or "@" not in v["email"]):
            raise Fail(f'{where}, {label}: give {{"name": "...", "email": "..."}}.')
        return {"name": v["name"].strip(), "email": v["email"].strip()}

    if not isinstance(raw, dict):
        raise Fail(f'{where} is an object: {{"work": {{...}}, "personal": {{...}}, "repos": {{"<repo>": {{...}}}}}}.')
    out: dict = {}
    for k, v in raw.items():
        if k == "repos":
            if not isinstance(v, dict):
                raise Fail(f'{where}, "repos" is an object of repo name to {{"name", "email"}}.')
            out["repos"] = {n.lower(): one(i, f'repo "{n}"') for n, i in v.items()}
        elif k in ("work", "personal"):
            out[k] = one(v, f'scope "{k}"')
        else:
            raise Fail(f'{where}: "{k}" is neither a scope (work, personal) nor "repos".')
    return out


def identity_for(entry: dict, cfg: dict | None = None) -> dict | None:
    """The identity a repo's commits carry: {"name", "email", "from"} (from:
    "repo <name>" or "scope <scope>"), the repo's own over its scope's, or None."""
    cfg = identities_config() if cfg is None else cfg
    mine = (cfg.get("repos") or {}).get(entry["name"].lower())
    if mine:
        return {**mine, "from": f"repo {entry['name']}"}
    scope = policy(entry)["scope"]
    if scope in cfg:
        return {**cfg[scope], "from": f"scope {scope}"}
    return None


def norm_url(url: str) -> str:
    """A clone URL to compare by: host/owner/name, lower case, without scheme, .git or a trailing slash."""
    u = url.strip().lower().rstrip("/")
    if "://" in u:
        u = re.sub(r"^[^@/]*@", "", u.split("://", 1)[1])
    else:  # scp-like: git@host:owner/name
        u = re.sub(r"^[^@]*@", "", u).replace(":", "/", 1)
    return u[:-4] if u.endswith(".git") else u


def identity_targets(entry: dict, base: Path, cfg: dict) -> list[tuple[str, Path, dict]]:
    """[(label, folder, identity)] for a base clone and each of its checked-out
    submodules whose URL is a listed repo's (its own identity); a submodule of
    no listed repo is left alone."""
    out = []
    ident = identity_for(entry, cfg)
    if ident:
        out.append((entry["name"], base, ident))
    gm = base / ".gitmodules"
    if gm.is_file():
        by_url = {norm_url(r["url"]): r for r in load_repos() if r.get("url")}
        for key, url in re.findall(r"^submodule\.(.+)\.url (.*)$", git_out("config", "-f", str(gm), "--get-regexp", r"^submodule\..*\.url$"), re.M):
            path = git_out("config", "-f", str(gm), "--get", f"submodule.{key}.path")
            sub = by_url.get(norm_url(url))
            if path and sub and (base / path / ".git").exists() and (sid := identity_for(sub, cfg)):
                out.append((f"{entry['name']}/{path}", base / path, sid))
    return out


def identity_state(folder: Path, ident: dict) -> tuple[str, str]:
    """("same" | "unset" | "differs", the clone's own "name <email>")."""
    name = git_out("config", "--local", "--get", "user.name", cwd=folder)
    email = git_out("config", "--local", "--get", "user.email", cwd=folder)
    cur = f"{name} <{email}>" if (name or email) else ""
    if not cur:
        return "unset", ""
    return ("same" if (name, email) == (ident["name"], ident["email"]) else "differs"), cur


def identity_rows(cfg: dict) -> list[list[str]]:
    """[state, repo, wanted, current, from] per cloned repo (and submodule) this machine works with."""
    rows = []
    for r in repo_rows():
        entry = find_repo(r["repo"])
        if not r["on"] or r["state"] != "cloned" or not entry:
            continue
        for label, folder, ident in identity_targets(entry, r["base"], cfg):
            state, cur = identity_state(folder, ident)
            rows.append([state, label, f"{ident['name']} <{ident['email']}>", cur or "-", ident["from"]])
    return rows


def apply_identity(entry: dict, base: Path) -> None:
    """Set user.name and user.email in the base clone's own config (and its
    listed submodules'), where they differ. Nothing without identities."""
    cfg = identities_config()
    for label, folder, ident in identity_targets(entry, base, cfg):
        state, _ = identity_state(folder, ident)
        if state == "same":
            print(f"  unchanged  identity of {label}: {ident['email']}")
            continue
        git("config", "--local", "user.name", ident["name"], cwd=folder, check=True)
        git("config", "--local", "user.email", ident["email"], cwd=folder, check=True)
        ok(f"  set        identity of {label}: {ident['name']} <{ident['email']}> ({ident['from']})")


# --- commit rules ---------------------------------------------------------------
# A repo's policy "commitRules" ({"signoff": "required", "aiTrailers": "forbid"})
# is what some projects demand of every commit: a human Signed-off-by line and no
# AI attribution trailers. Off unless set. grove check-identity (run by
# /finish-ticket) and grove publish refuse a branch that breaks one.

COMMIT_RULE_VALUES = {"signoff": ("required",), "aiTrailers": ("forbid",)}
# A name or email in a Co-Authored-By or Signed-off-by line that is an AI tool, not a person.
# Known tool identities only, so a person who shares a first name with one (Devin, Cursor) is not taken for it.
AI_NAME_RE = re.compile(r"\bclaude\b|anthropic|copilot|openai|chatgpt|\bgpt-\d|\bcodex\b|gemini[- ](?:cli|code)|aider|devin\.ai|cognition\.ai"
                        r"|cursor(?:agent|\.com)|\[bot\]|-bot\b", re.I)
AI_TOOL_RE = re.compile(AI_NAME_RE.pattern + r"|\bAI\b|\bLLM\b|\bgemini\b|\bcursor\b", re.I)
# "Generated with/by" only when it names an AI tool: "generated by protoc" is a description, not attribution.
AI_TRAILER_RES = (re.compile(r"^\s*Claude-Session:", re.I), re.compile(r"\bGenerated (?:with|by)\b.*(?:" + AI_TOOL_RE.pattern + r")", re.I))


def commit_rules(v) -> dict | None:
    """A policy's commitRules, normalized: only the known rules with a known value; None when none is set."""
    if not isinstance(v, dict):
        return None
    out = {k: v[k] for k in COMMIT_RULE_VALUES if v.get(k) in COMMIT_RULE_VALUES[k]}
    return out or None


def commit_rules_label(v: dict | None) -> str:
    return ",".join(f"{k}={x}" for k, x in v.items()) if v else "-"


def parse_commit_rules(v: str) -> dict | None:
    """--set commitRules=...: "signoff=required,aiTrailers=forbid", the same as JSON, or none."""
    v = v.strip()
    if v.lower() in ("", "none", "null"):
        return None
    try:
        raw = json.loads(v) if v.startswith("{") else dict(p.strip().split("=", 1) for p in v.split(","))
        if not isinstance(raw, dict):
            raise ValueError
    except ValueError:
        raise ValueError(f"'{v}' is not signoff=required,aiTrailers=forbid (either one alone is fine), or none") from None
    for k, x in raw.items():
        if k not in COMMIT_RULE_VALUES or x not in COMMIT_RULE_VALUES[k]:
            raise ValueError("commitRules takes " + " and ".join(f"{k}={'|'.join(vs)}" for k, vs in COMMIT_RULE_VALUES.items()) + f", not {k}={x}")
    return commit_rules(raw)


def commit_rules_refusal(path: Path, repo: str, rng: list[str], base: str = "origin/main") -> str:
    """Why the commits in rng (in the worktree at path) break the repo's commitRules: each commit by its hash
    and subject, what is wrong and the fix. "" when they all keep them, or the repo has no rules."""
    entry = find_repo(repo)
    rules = policy(entry)["commitRules"] if entry else None
    if not rules:
        return ""
    bad = []
    raw = git_out("log", "--no-merges", "--format=%h%x1f%s%x1f%B%x1e", *rng, cwd=path)
    for rec in raw.split("\x1e"):
        if not rec.strip():
            continue
        sha, subject, body = (rec.strip("\n").split("\x1f", 2) + ["", ""])[:3]
        lines = body.splitlines()
        why = []
        if rules.get("signoff") == "required":
            humans = [l for l in lines if re.match(r"^\s*Signed-off-by:\s*\S", l, re.I) and not AI_NAME_RE.search(l)]
            if not humans:
                why.append("no Signed-off-by from a person")
        if rules.get("aiTrailers") == "forbid":
            for l in lines:
                if (re.match(r"^\s*Co-Authored-By:", l, re.I) and AI_NAME_RE.search(l)) or any(r.search(l) for r in AI_TRAILER_RES):
                    why.append(f"AI attribution: {l.strip()}")
        if why:
            bad.append(f"  {sha.strip()} {subject}\n" + "\n".join(f"      {w}" for w in why))
    if not bad:
        return ""
    fix = []
    if rules.get("signoff") == "required":
        fix.append(f"a missing sign-off: git commit --amend -s (the last commit), or git rebase --exec 'git commit --amend --no-edit -s' {base}")
    if rules.get("aiTrailers") == "forbid":
        fix.append(f"an AI trailer: reword it away with git rebase -i {base} (mark the commit reword and delete the line)")
    return (f"{len(bad)} commit(s) break the commit rules of {repo} ({commit_rules_label(rules)}):\n" + "\n".join(bad)
            + "\nNothing was pushed. Fix " + "; ".join(fix) + ". When the user says so, push with --anyway.")


def identity_refusal(path: Path, repo: str, rng: list[str]) -> str:
    """Why the commits in rng (git log's revision arguments, in the worktree at path) may not be pushed: each
    whose author or committer email is not the repo's identity. "" when they
    all are, or no identity is configured for the repo."""
    entry = find_repo(repo)
    ident = identity_for(entry) if entry else None
    if not ident:
        return ""
    want = ident["email"].lower()
    bad = []
    for line in git_out("log", "--format=%h%x09%ae%x09%ce%x09%s", *rng, cwd=path).splitlines():
        sha, ae, ce, subject = (line.split("\t", 3) + ["", "", "", ""])[:4]
        wrong = sorted({e for e in (ae, ce) if e.lower() != want})
        if wrong:
            bad.append(f"  {sha} {subject}  ({', '.join(wrong)})")
    if not bad:
        return ""
    return (f"{len(bad)} commit(s) are not by {ident['email']}, the identity of {repo} ({ident['from']}):\n" + "\n".join(bad)
            + f"\nNothing was pushed. Fix them (git rebase -r --exec 'git commit --amend --no-edit --reset-author' origin/main, after "
              f"grove setup install sets the identity) or, when the user says so, push with --anyway.")


def cmd_check_identity(a) -> None:
    """Refuse a branch with a commit of another email than its repo's identity."""
    if a.repo and a.folder:
        repo, path = a.repo, repo_root(a.repo) / a.folder
        if not path.is_dir():
            raise Fail(f"No worktree at {path}.")
    else:
        repo, path = here_checkout()
    branch = git_out("branch", "--show-current", cwd=path)
    if not branch:
        raise Fail(f"{path} is not on a branch.")
    entry = find_repo(repo)
    ident = identity_for(entry) if entry else None
    rules = policy(entry)["commitRules"] if entry else None
    if not ident and not rules:
        print(f"No identity (config.json \"identities\") or commit rules (policy commitRules) are configured for {repo}: nothing to check.")
        return
    target = base_branch(ticket_base(repo), branch)
    git("fetch", "origin", "--quiet", cwd=path)
    rng = ([f"origin/{target}..HEAD"] if git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{target}", cwd=path)
           else ["HEAD", "--not", "--remotes"])
    problems = [w for w in (identity_refusal(path, repo, rng), commit_rules_refusal(path, repo, rng, f"origin/{target}")) if w]
    if problems and not a.anyway:
        raise Fail("\n".join(problems))
    for why in problems:
        warn(why.split("\nNothing was pushed")[0] + "\n  Going on: --anyway.")
    if not problems:
        what = [f"by {ident['email']}"] if ident else []
        if rules:
            what.append(f"within the commit rules ({commit_rules_label(rules)})")
        ok(f"Every commit of {branch} is " + " and ".join(what) + ".")


def repo_line(r: dict | str) -> str:
    """One entry as save_repo_list writes it (without the indent and comma)."""
    if isinstance(r, str):
        return json.dumps(r)
    return "{ " + ", ".join(f"{json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in r.items()
                            if not k.startswith("_")) + " }"


def save_repo_list(path: Path, items: list) -> None:
    """{"repos": [...]}, keeping the file's other keys (config.json's "profile",
    "worktree" and "model"), in their order; see write_config."""
    try:
        old = read_json(path) if path.exists() else {}
    except Exception:  # noqa: BLE001 - an unreadable file is rewritten with the list alone
        old = {}
    data = dict(old) if isinstance(old, dict) else {}
    if "repos" not in data:
        data = {"repos": items, **data}
    data["repos"] = items
    write_config(path, data)


def write_config(path: Path, data: dict) -> None:
    """The file with "repos" one entry per line, keys in their order, so it
    stays easy to read and a new repo is a one-line diff. UTF-8, no BOM, keeping
    the file's line endings (a Windows checkout has CRLF)."""
    parts = ['  "repos": [\n' + ",\n".join("    " + repo_line(r) for r in v) + "\n  ]" if k == "repos" else
             f"  {json.dumps(k)}: " + json.dumps(v, indent=2).replace("\n", "\n  ") for k, v in data.items()]
    text = "{\n" + ",\n".join(parts) + "\n}\n"
    if path.exists() and b"\r\n" in path.read_bytes():
        text = text.replace("\n", "\r\n")
    path.write_bytes(text.encode("utf-8"))


# --- shared steps -------------------------------------------------------------

def repo_root(repo: str) -> Path:
    return DEV_ROOT / repo


def ticket_base(repo: str) -> Path:
    base = repo_root(repo) / "main"
    if not (base / ".git").exists():
        if find_repo(repo):
            raise Fail(f"Base clone not found: {base}. {repo} is known here; clone it with: grove add-repo {repo}")
        raise Fail(f"Base clone not found: {base}. {repo} is in neither repos.local.json nor repos.json; grove add-repo {repo} clones it and adds it to repos.local.json (--share: to repos.json, by PR).")
    return base


def assert_base_on_clean_main(base: Path) -> None:
    branch = git_out("branch", "--show-current", cwd=base)
    if branch != "main":
        raise Fail(f"{base} is on '{branch}', not main. Base clones stay on main - fix that first.")
    if git_out("status", "--porcelain", cwd=base):
        raise Fail(f"{base} has uncommitted changes. Base clones are never edited - clean it up first.")


def valid_shortname(s: str) -> str:
    if not SHORT_RE.match(s):
        raise Fail(f"Invalid ShortName '{s}': letters, digits, '.', '_' and '-' only.")
    return s


def quick_branch(s: str) -> str:
    return s if s.startswith("quick-") else f"quick-{s}"


BASE_KEY = "grove-base"  # git config branch.<name>.grove-base: the branch a change was cut from, when not main


_BASES: dict[str, dict[str, str]] = {}


def base_branches(base: Path) -> dict[str, str]:
    """Every base recorded in a repo's config, branch -> the branch it was cut
    from (grove-base), from one git call and kept for the rest of
    the run: listing a dozen worktrees reads it once, not once each. Recording a
    base drops it (forget_bases), and grove tui drops it at each refresh."""
    key = os.path.realpath(base)
    if key not in _BASES:
        found = {}
        for line in git_out("config", "--get-regexp", rf"^branch\..*\.{BASE_KEY}$", cwd=base).splitlines():
            name, _, value = line.partition(" ")
            branch = name[len("branch."):].rsplit(".", 1)[0]
            found[branch] = value
        _BASES[key] = found
    return _BASES[key]


def forget_bases() -> None:
    _BASES.clear()


EPHEMERAL_KEY = "grove-ephemeral"  # git config branch.<name>.grove-ephemeral: true for --ephemeral quick worktrees


def ephemeral_branches(base: Path) -> set[str]:
    """Every branch marked --ephemeral in a repo's config
    (branch.<name>.grove-ephemeral = true; git branch -D removes it with the branch)."""
    out = set()
    for line in git_out("config", "--get-regexp", rf"^branch\..*\.{EPHEMERAL_KEY}$", cwd=base).splitlines():
        name, _, value = line.partition(" ")
        if value.strip().lower() in ("true", "1", "yes", "on"):
            out.add(name[len("branch."):].rsplit(".", 1)[0])
    return out


def is_ephemeral(base: Path, branch: str) -> bool:
    """Whether branch was started with --ephemeral (branch.<name>.grove-ephemeral = true)."""
    if not branch or branch == "(detached)":
        return False
    val = git_out("config", "--get", f"branch.{branch}.{EPHEMERAL_KEY}", cwd=base)
    return val.strip().lower() in ("true", "1", "yes", "on")


EPIC_KEY = "grove-epic"  # git config branch.<name>.grove-epic: the Jira epic whose integration branch <name> is


def epic_links(base: Path) -> dict[str, str]:
    """Every integration branch recorded in a repo's config, branch -> its epic
    (branch.<name>.grove-epic, beside grove-base: every worktree reads the
    same, and git branch -D takes it away with the branch)."""
    out = {}
    for line in git_out("config", "--get-regexp", rf"^branch\..*\.{EPIC_KEY}$", cwd=base).splitlines():
        name, _, value = line.partition(" ")
        out[name[len("branch."):].rsplit(".", 1)[0]] = value.strip()
    return out


def epic_branch(base: Path, epic: str) -> str | None:
    """The integration branch recorded for an epic in this repo, or None."""
    return next((b for b, e in sorted(epic_links(base).items()) if e == epic), None)


def epic_base(base: Path, key: str, tracker: dict | None = None) -> tuple[str | None, str]:
    """(base, epic) for a ticket started without --base: its parent epic's
    integration branch, when this repo records one, else (None, ""). The
    tracker is read only when the repo records an epic at all; without a Jira
    token grove says so and cuts from main (the skill passes --base itself, as
    before). An integration branch's own ticket is cut from main: it is the
    epic's child too. A GitHub-tracked repo (tracker): the ticket is a step of
    the recorded epic whose steps (sub-issues, task list) name it."""
    links = epic_links(base)
    if not links:
        return None, ""
    epics = ", ".join(sorted(set(links.values())))
    if tracker and tracker["type"] == "github":
        if not gh_exe():
            dim(f"  {key}'s epic not read (gh not on PATH). If it is a step of {epics}, give --base <its integration branch>.")
            return None, ""
        mine = full_ref(tracker["repo"], issue_number(key)).lower()
        for epic in sorted(set(links.values())):
            where, local = epic_slug_key(epic, tracker["repo"])
            info, why = github_epic(where, local)
            if info is None:
                raise Fail(f"Cannot read {epic} in {where} ({why}), to tell whether {key} is one of its steps, whose "
                           f"integration branch is here. Give --base <branch> (--base main for none).")
            if mine in [c.get("ref", "").lower() for c in info["children"]]:
                branch = epic_branch(base, epic)
                if not branch or branch.startswith(f"{key}-") or branch.startswith(f"{key}_"):
                    return None, ""
                return branch, epic
        return None, ""
    hdr = jira_headers()
    if not hdr:
        dim(f"  {key}'s epic not read (no JIRA_EMAIL / JIRA_API_TOKEN). If it is a step of {epics}, give --base <its integration branch>.")
        return None, ""
    parent, why = jira_parent(key, hdr)
    if why:
        raise Fail(f"Cannot read {key}'s parent in Jira ({why}), to tell whether it is a step of {epics}, whose integration "
                   f"branch is here. Give --base <branch> (--base main for none).")
    branch = epic_branch(base, parent) if parent else None
    if not branch or branch.startswith(f"{key}-") or branch.startswith(f"{key}_"):
        return None, ""
    return branch, parent


def epic_key(tracker: dict | None, raw: str) -> str:
    """An epic's key, checked: epics are Jira's or GitHub's (an issue, GH-33;
    #33 and 33 mean the same), so a repo with no tracker has none. A GitHub
    issue of any repo is also owner/name#33 (or its URL), kept as that ref."""
    if tracker is not None and tracker.get("type") not in ("jira", "github"):
        raise Fail(f"Epics are Jira's or GitHub's: this repo's tickets are {tracker_label(tracker)}.")
    if (ref := split_ref(raw)):  # owner/name#12 (or its URL): an epic of that repo, steps maybe in this one (GH-40)
        slug, number = ref
        return full_ref(canonical_slug(slug), number)
    m = re.match(rf"^(?:{GH_PREFIX}-|#)?([1-9][0-9]*)$", raw, re.I)
    if m and (tracker is None or tracker.get("type") == "github"):
        return f"{GH_PREFIX}-{m.group(1)}"
    if tracker is not None and tracker.get("type") == "github":
        raise Fail(f"Invalid epic '{raw}': a GitHub issue of {tracker.get('repo')}, {GH_PREFIX}-<number> (or #<number>).")
    if not KEY_RE.match(raw):
        raise Fail(f"Invalid epic key '{raw}' (expected e.g. PROJ-10138, or {GH_PREFIX}-33 for a GitHub issue).")
    return raw


def canonical_slug(slug: str) -> str:
    """slug as grove's repo entry spells it, when grove knows the repo."""
    name = slug_repo(slug)
    t = entry_tracker(find_repo(name)) if name else None
    return t["repo"] if t else slug


def epic_slug_key(epic: str, slug: str) -> tuple[str, str]:
    """(the repo whose issue the epic is, its key there): a full ref names its
    repo; GH-12 is an issue of slug, the repo it is recorded in."""
    ref = split_ref(epic)
    return (ref[0], f"{GH_PREFIX}-{ref[1]}") if ref else (slug, epic)


def link_value(epic: str, repo: str) -> str:
    """What branch.<name>.grove-epic records in repo for epic: a full ref of the
    repo's own issue as its key there (GH-12, as ever), any other as given."""
    ref = split_ref(epic)
    slug = github_slug(repo)
    return f"{GH_PREFIX}-{ref[1]}" if ref and slug and ref[0].lower() == slug.lower() else epic


def resolve_epic(epic: str, repo: str | None) -> tuple[str, str | None]:
    """(epic, repo) as the epic verbs take them: a full ref (owner/name#12) of
    a repo grove knows becomes that repo's GH-12, the repo its home; any other
    key is left as it is. A full ref of a repo grove does not know is refused."""
    ref = split_ref(epic)
    if not ref:
        return epic, repo
    home = slug_repo(ref[0])
    if not home:
        raise Fail(f"{epic}: {ref[0]} is no repo grove knows (a GitHub-tracked one in repos.json or repos.local.json): "
                   f"add it (grove add-repo), or give the epic as its repo's GH-{ref[1]} with --repo.")
    return f"{GH_PREFIX}-{ref[1]}", home


def link_epic(base: Path, branch: str, epic: str) -> None:
    """Record branch as epic's integration branch (branch.<branch>.grove-epic)."""
    git("config", f"branch.{branch}.{EPIC_KEY}", epic, cwd=base, check=True)
    print(f"  {branch} is {epic}'s integration branch (branch.{branch}.{EPIC_KEY}): "
          f"a step of {epic} started without --base is cut from it.")


def base_branch(base: Path, branch: str) -> str:
    """The branch a change's PR goes to: the one --base recorded for it
    (branch.<name>.grove-base in the repo's config, so every worktree and the
    base clone read the same; git branch -D takes it away with the branch),
    else main."""
    return base_branches(base).get(branch) or "main"


def resolve_base(base: Path, name: str, branch: str, remote: str = "origin") -> str:
    """The start point for a worktree cut with --base <name>, after the base
    clone's pull fetched origin: origin/<name>, or a local branch of that
    name (an integration branch worked on in a worktree beside it, not pushed
    yet). Refuses what is neither."""
    if not git_ok("check-ref-format", "--branch", name):
        raise Fail(f"'{name}' is not a valid branch name.")
    if name == branch:
        raise Fail(f"{branch} cannot be its own base.")
    for rem in dict.fromkeys((remote, "origin")):  # the remote its PRs go through (a fork's) first
        if git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/{rem}/{name}", cwd=base):
            return f"{rem}/{name}"
    if git_ok("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", cwd=base):
        return name
    raise Fail(f"No branch {name} on origin or in {base}: --base takes an existing branch (push it first, or spell it as git has it).")


# --- worktree setup: built-in defaults, a profile, config.json ---------------
# What a new worktree gets beyond git's checkout. grove knows kinds of project
# (uv for Python, npm for Node), never particular repos, and the repos never
# learn grove exists. Three layers, each overriding the one before key by key:
# the built-in defaults; a committed profile, profiles/<name>.json beside this
# script, chosen by "profile": "<name>" in config.json; and config.json's own
# "worktree" section, for this machine alone. Both hold {"<repo>": {key: value}}.
# Only paths and commands, never secrets; and nothing that copies data, caches or
# run outputs into a worktree ("Data lives once").

PROFILES_DIR = PACK_DIR / "profiles"
SETUP_DEFAULTS = {
    "copy": [".env"],       # single small files from main, when main has them and the worktree does not
    "python": "auto",       # auto (uv sync with uv.lock, else requirements.txt), uv-sync, requirements, none
    "node": "auto",         # auto (npm ci with package-lock.json, else npm install), install, ci, none
    "run": [],              # commands run in the worktree after the rest, through the shell
    "runInReview": False,   # run them in a review checkout too: they would run someone else's PR code
}
SETUP_CHOICES = {"python": ("auto", "uv-sync", "requirements", "none"), "node": ("auto", "install", "ci", "none")}
# Folders whose contents are never copied or hinted at: data, run outputs, venvs, caches.
NEVER_COPY = {"data", "out", ".venv", "venv", "node_modules", ".git", "__pycache__", ".cache",
              ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox"}
COPY_MAX = 256 * 1024  # bytes: a "small" file, to copy or to hint at
# Gitignored files never worth a hint: compiled Python, logs, backups and editor leftovers.
NOT_HINTED = re.compile(r"(\.py[co]|\.log|\.bak|\.bak-[^/]*|\.orig|\.swp|~|(^|/)\.DS_Store)$", re.I)


def copy_refusal(rel: str) -> str | None:
    """Why a copy entry is refused, or None: it must be one file inside the repo,
    not data, a cache, a run output or a *.local.json credential."""
    if not isinstance(rel, str) or not rel.strip():
        return "not a path"
    parts = rel.replace("\\", "/").split("/")
    if rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel) or ".." in parts:
        return "not a path inside the repo"
    if rel.endswith(("/", "\\")) or any(c in rel for c in "*?["):
        return "single files only, never folders or patterns"
    if any(p.lower() in NEVER_COPY for p in parts):
        return "data, caches and run outputs stay in main (Data lives once)"
    if parts[-1].lower().endswith(".local.json"):
        return "*.local.json credentials stay in main (Data lives once)"
    return None


def setup_layer(where: str, section) -> dict[str, dict]:
    """A layer's "worktree" section, checked, by lower-case repo name. A wrong key
    or value is refused, so a typo never silently changes nothing."""
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise Fail(f'{where}: "worktree" is a map of repo name to settings, e.g. {{"<repo>": {{"copy": ["..."]}}}}.')
    out = {}
    for repo, s in section.items():
        if not isinstance(s, dict):
            raise Fail(f"{where}: {repo}'s worktree setup is not a map of settings.")
        for k, v in s.items():
            if k not in SETUP_DEFAULTS:
                raise Fail(f"{where}: {repo} has '{k}', which is not a worktree setting ({', '.join(SETUP_DEFAULTS)}).")
            if k in SETUP_CHOICES and v not in SETUP_CHOICES[k]:
                raise Fail(f"{where}: {repo}'s {k} is {json.dumps(v)}: one of {', '.join(SETUP_CHOICES[k])}.")
            if k in ("copy", "run") and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                raise Fail(f"{where}: {repo}'s {k} is a list of strings.")
            if k == "runInReview" and not isinstance(v, bool):
                raise Fail(f"{where}: {repo}'s runInReview is true or false.")
            for rel in v if k == "copy" else []:
                why = copy_refusal(rel)
                if why:
                    raise Fail(f"{where}: {repo} copies {json.dumps(rel)}, refused: {why}.")
        out[repo.lower()] = s
    return out


def load_profile() -> tuple[str | None, Path | None, dict[str, dict]]:
    """config.json's profile: its name, its file and its checked worktree setup,
    or (None, None, {}) without one. Named profiles only: profiles/<name>.json."""
    name = config_data().get("profile")
    if name is None:
        return None, None, {}
    if not isinstance(name, str) or not re.match(r"^[A-Za-z0-9._-]+$", name) or name.startswith("."):
        raise Fail(f'{CONFIG_PATH}: "profile" is the name of a file in {PROFILES_DIR}, without .json, not {json.dumps(name)}.')
    path = PROFILES_DIR / f"{name}.json"
    if not path.is_file():
        have = sorted(p.stem for p in PROFILES_DIR.glob("*.json")) if PROFILES_DIR.is_dir() else []
        raise Fail(f'{CONFIG_PATH} chooses profile "{name}", but there is no {path}.'
                   + (f" Profiles: {', '.join(have)}." if have else ""))
    try:
        data = read_json(path)
    except Exception as e:  # noqa: BLE001
        raise Fail(f"{path} could not be read: {e}")
    return name, path, setup_layer(str(path), data.get("worktree") if isinstance(data, dict) else None)


def setup_layers() -> list[tuple[str, dict[str, dict]]]:
    """(label, {repo: settings}) per layer that applies, lowest first. The
    built-in layer is under "*": every repo."""
    name, _, prof = load_profile()
    layers = [("built-in", {"*": SETUP_DEFAULTS})]
    if name:
        layers.append((f"profile {name}", prof))
    layers.append(("config.json", setup_layer(str(CONFIG_PATH), config_data().get("worktree"))))
    return layers


def worktree_setup(repo: str, layers: list | None = None) -> dict[str, tuple]:
    """repo's worktree setup, {key: (value, where it came from)}."""
    out = {}
    for where, by_repo in layers if layers is not None else setup_layers():
        for k, v in {**by_repo.get("*", {}), **by_repo.get(repo.lower(), {})}.items():
            out[k] = (v, where)
    return out


def check_copies(base: Path, setup: dict) -> None:
    """Refuse, before the worktree is made, a copy entry that is a folder in main
    or too large to be a config file."""
    for rel in setup["copy"][0]:
        src = base / rel
        if src.is_dir():
            raise Fail(f"{rel} is a folder in {base}, and copy takes single files only ({setup['copy'][1]}).")
        if src.is_file() and src.stat().st_size > COPY_MAX:
            raise Fail(f"{rel} in {base} is {src.stat().st_size // 1024} KB, over {COPY_MAX // 1024} KB: copy takes small files only, "
                       f"and data stays in main ({setup['copy'][1]}).")


def copy_files(base: Path, path: Path, setup: dict) -> None:
    copies, where = setup["copy"]
    for rel in copies:
        src, dst = base / rel, path / rel
        if not src.is_file():
            if where != "built-in":
                dim(f"  {rel}: not in main, not copied")
            continue
        if dst.exists():
            continue
        if not dst.parent.is_dir():
            dim(f"  {rel}: no folder {Path(rel).parent} in the worktree, not copied")
            continue
        shutil.copy2(src, dst)
        print(f"  copied {Path(rel)}")


def npm_install(path: Path, mode: str) -> None:
    """npm ci when there is a package-lock.json, so the worktree's lockfile stays
    as committed (npm install rewrites it, leaving the worktree dirty); npm
    install without one, or when the setup says install."""
    if mode == "none" or not (path / "package.json").is_file():
        return
    if mode == "auto" and (path / "grove.py").is_file() and (path / "bridge" / "main.ts").is_file():
        # grove's own checkout: its package.json is the bridge's (Bun, bun.lock), kept at the
        # root so a git URL still installs it as grove-bridge. A worktree of grove has always
        # got no npm step, and npm install here would write a package-lock.json into it.
        return
    npm = shutil.which("npm")
    if not npm:
        warn("  package.json present but npm is not on PATH - skipped npm install.")
        return
    lock = (path / "package-lock.json").is_file()
    ci = lock and mode in ("auto", "ci")
    if mode == "ci" and not lock:
        warn("  node is ci, but there is no package-lock.json: npm install instead.")
    code = subprocess.run([npm, "ci" if ci else "install", "--no-fund", "--no-audit"], cwd=path).returncode
    if code:
        warn(f"  npm {'ci' if ci else 'install'} exited {code}: node_modules is incomplete.")
        setup_incomplete(f"npm {'ci' if ci else 'install'} exited {code}")


# What a worktree's setup could not finish, as it happened: worktree_ready
# repeats it at the end, where it is not lost among the install output, and
# grove deps fails on it.
SETUP_INCOMPLETE: list[str] = []


def setup_incomplete(what: str) -> None:
    SETUP_INCOMPLETE.append(what)


def run_steps(repo: str, path: Path, setup: dict, review: bool) -> None:
    cmds, where = setup["run"]
    if not cmds:
        return
    if review and not setup["runInReview"][0]:
        note(f"  {len(cmds)} run step(s) from {where} skipped: in a review checkout they would run the PR's code "
             f'("runInReview": true for {repo} runs them).')
        return
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    for cmd in cmds:
        print(f"  run ({where}): {cmd}")
        code = subprocess.run(cmd, shell=True, cwd=path, env=env, stdin=subprocess.DEVNULL).returncode
        if code:
            warn(f"  '{cmd}' exited {code}: the worktree is there; the steps after it did not run. Finish them by hand in {path}")
            setup_incomplete(f"run step '{cmd}' exited {code}")
            return


def init_submodules(path: Path) -> None:
    """git submodule update --init in a checkout of a repo that has submodules
    (a .gitmodules): git worktree add leaves them empty folders. A pack's
    grove/ (the engine it pins) is one. Each is checked out at the commit the
    checkout pins; a submodule already there is left as it is unless the pin
    moved."""
    if not (path / ".gitmodules").is_file():
        return
    print("  git submodule update --init --recursive")
    if git("submodule", "update", "--init", "--recursive", cwd=path):
        warn(f"  git submodule update --init failed: the submodules are not all checked out. Run it again in {path}.")
        setup_incomplete("git submodule update --init failed")


def install_dependencies(repo: str, base: Path, path: Path, setup: dict, review: bool = False) -> None:
    """The worktree setup (worktree_setup) applied to a new worktree: its
    submodules first, then the rest. review (a review checkout): install
    exactly what the lockfile says and never rewrite it, so the checkout stays
    as the PR has it, and skip run steps unless the repo's setup opts in."""
    init_submodules(path)
    build_venv(base, path, review, setup["python"][0])
    copy_files(base, path, setup)
    npm_install(path, setup["node"][0])
    run_steps(repo, path, setup, review)


def ignored_files(base: Path, path: Path) -> list[str]:
    """Small gitignored files main has and the worktree does not: candidates for
    copy. Never a wholly ignored folder (a venv, node_modules, data/, out/), a
    cache, a log, a credential or anything large."""
    r = subprocess.run(["git", "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"],
                       cwd=base, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        return []
    out = []
    for rel in r.stdout.split("\0"):
        if not rel or rel.endswith("/") or copy_refusal(rel) or NOT_HINTED.search(rel):
            continue
        try:
            if not (base / rel).is_file() or (base / rel).stat().st_size > COPY_MAX or (path / rel).exists():
                continue
        except OSError:
            continue
        out.append(rel)
    return sorted(out)


def hint_ignored(repo: str, base: Path, path: Path) -> None:
    """Say which small gitignored files of main this worktree lacks, and where
    to add them to copy."""
    missing = ignored_files(base, path)
    if not missing:
        return
    shown = ", ".join(missing[:8]) + (f" and {len(missing) - 8} more" if len(missing) > 8 else "")
    name, prof, _ = load_profile()
    where = f"the profile, {prof}," if name else f"a profile ({PROFILES_DIR / '<name>.json'}, chosen by \"profile\" in config.json)"
    note(f"  main has gitignored files this worktree does not: {shown}")
    print(f'  If it needs one, add it to "copy" for {repo} in {where} or in the "worktree" section of {CONFIG_PATH} (this machine only).')


# A worktree's Python project gets its own .venv, built by uv: a gitignored
# folder inside the worktree, removed with it. uv installs from its cache with
# hardlinks, so a venv costs seconds and little disk. The same code on every OS.

PYTHON_FILES = ("pyproject.toml", "uv.lock", "requirements.txt", ".python-version")


def is_dir_link(p: Path) -> bool:
    """A symlink, or a Windows junction (a reparse point, which os.path.islink
    does not report and os.path.isjunction only from Python 3.12). The
    attribute is only set on Windows, so elsewhere this is islink."""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def drop_venv_link(path: Path) -> bool:
    """A worktree made before worktrees had their own venv has .venv as a link
    (a junction on Windows, a symlink elsewhere) to main's venv. Remove the link
    only: os.unlink takes a symlink or a junction itself on every OS and never
    goes into what it points to, where rmtree or uv would write into main."""
    venv = path / ".venv"
    if not is_dir_link(venv):
        return False
    os.unlink(venv)
    return True


def venv_version(venv: Path) -> str | None:
    """The Python version of a venv, from its pyvenv.cfg: "version" (python -m
    venv) or "version_info" (uv)."""
    try:
        text = (venv / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"^\s*version(?:_info)?\s*=\s*(\d+\.\d+(?:\.\d+)?)", text, re.M)
    return m.group(1) if m else None


def pick_python(base: Path, path: Path) -> tuple[str | None, str]:
    """The Python a worktree's venv is built with, and why: the repo's own pin
    (.python-version, or requires-python in pyproject.toml or uv.lock, which
    records one even when pyproject.toml has none), which uv reads itself, else
    main's venv's version, so the worktree behaves like main, else whatever uv
    finds."""
    if (path / ".python-version").is_file():
        return None, f"pinned by .python-version ({(path / '.python-version').read_text().strip()})"
    for name in ("pyproject.toml", "uv.lock"):
        try:
            m = re.search(r'^\s*requires-python\s*=\s*["\']([^"\']+)', (path / name).read_text(encoding="utf-8"), re.M)
        except OSError:
            continue
        if m:
            return None, f"requires-python {m.group(1)} in {name}"
    v = venv_version(base / ".venv")
    if v:
        return v, "main's venv"
    return None, "uv's default; main has no venv"


def build_venv(base: Path, path: Path, frozen: bool = False, mode: str = "auto") -> None:
    """The worktree's own .venv: pyproject.toml with uv.lock -> uv sync (--frozen
    for a review checkout, so uv.lock is never rewritten); else requirements.txt
    -> uv venv + uv pip install -r. mode (the worktree setup's "python") picks
    one of them (uv-sync, requirements), or none. A missing uv, or a uv that
    fails, is a warning: the worktree is there either way, and the commands to
    finish it are printed."""
    if drop_venv_link(path):
        print("  removed the old .venv link to main's venv (the link only; main's venv is untouched)")
    if mode == "none":
        return
    if mode == "uv-sync" or (mode == "auto" and (path / "pyproject.toml").is_file() and (path / "uv.lock").is_file()):
        kind = "uv sync"
        if not (path / "pyproject.toml").is_file():
            warn("  python is uv-sync, but there is no pyproject.toml: no .venv built.")
            return
    elif (path / "requirements.txt").is_file():
        kind = "requirements.txt"
    else:
        if mode == "requirements":
            warn("  python is requirements, but there is no requirements.txt: no .venv built.")
        return
    version, why = pick_python(base, path)
    py = ["--python", version] if version else []
    if kind == "uv sync":
        cmds = [["uv", "sync", *(["--frozen"] if frozen else []), *py]]
    else:
        cmds = [] if (path / ".venv" / "pyvenv.cfg").is_file() else [["uv", "venv", "--quiet", *py, ".venv"]]
        cmds.append(["uv", "pip", "install", "--quiet", "--python", ".venv", "-r", "requirements.txt"])
    # --directory: the commands run in the worktree, and print as one line each to run from anywhere.
    cmds = [[c[0], "--directory", str(path), *c[1:]] for c in cmds]
    by_hand = "".join(f'\n    uv --directory "{path}" {" ".join(c[3:])}' for c in cmds)
    uv = shutil.which("uv")
    if not uv:
        warn(f"  {kind} project, but uv is not on PATH: no .venv built. Install uv (https://docs.astral.sh/uv/getting-started/installation/), then: grove deps, in {path}")
        setup_incomplete("no .venv: uv is not on PATH")
        return
    print(f"  .venv with uv: {f'Python {version} ({why})' if version else why}")
    started = time.time()
    venv = path / ".venv"
    made_here = not venv.exists()
    # VIRTUAL_ENV of the calling shell (main's venv, activated) must not steer uv.
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    for c in cmds:
        if subprocess.run([uv, *c[1:]], env=env, stdin=subprocess.DEVNULL).returncode:
            # A .venv made here and left half-built (uv venv done, the install
            # not) looks finished to everything after it: remove it. One that was
            # already there (grove deps finishing it) stays for the next try.
            gone = ""
            if made_here and venv.is_dir() and not is_dir_link(venv):
                shutil.rmtree(venv, ignore_errors=True)
                gone = " The half-built .venv is removed, so nothing takes it for a finished one."
            warn(f"  uv {' '.join(c[3:])} failed: the worktree is there without a .venv.{gone} "
                 f"Once the cause is fixed: grove deps, in {path} (or by hand:{by_hand})")
            setup_incomplete(f"uv {' '.join(c[3:])} failed: no complete .venv")
            return
    print(f"  .venv ready: Python {venv_version(path / '.venv') or '?'}, {time.time() - started:.0f} s")


def add_change_worktree(repo: str, branch: str, steps: int, base_name: str | None = None, epic: str = "",
                        from_branch: bool = False, cut_from: str = "", ephemeral: bool = False) -> Path:
    """The steps new-ticket and new-quick share: pull the base clone, add the
    worktree and branch from main, or from --base's branch (or the integration
    branch of the epic it is a step of: epic names it), or attach an existing
    local branch, record the base when it is not main, install dependencies.
    from_branch (--from-branch): the branch is not cut but continued, from
    origin/<branch> as another machine pushed it, tracking it; --base is then
    only recorded. Refused when origin has no such branch, or when a local
    branch of that name has commits origin's lacks.
    cut_from (grove helper): cut from that local branch as it is, with nothing
    pulled or fetched, and record base_name."""
    base = ticket_base(repo)
    if not cut_from:
        assert_base_on_clean_main(base)
    if branch.lower() == "main":
        raise Fail(f"'{branch}' is reserved.")
    path = repo_root(repo) / branch
    if path.exists():
        raise Fail(f"Worktree folder already exists: {path}")
    setup = worktree_setup(repo)
    check_copies(base, setup)

    if not cut_from:
        step(f"1/{steps} git pull  ({base})")
        git("pull", "--ff-only", cwd=base, check=True)
    if base_name == "main":
        base_name = None
    remote = pr_home(repo)[1] if base_name and not cut_from else "origin"
    if remote != "origin":
        git("fetch", "-q", remote, cwd=base, quiet=True)  # a fork's branches, as the pull fetched origin's
    start = cut_from or (resolve_base(base, base_name, branch, remote) if base_name else "main")
    tag = f"   (base {base_name}{f', from epic {epic}' if epic else ''})" if base_name else ""
    if from_branch:
        continue_remote_branch(base, path, branch, steps, tag)
    elif git_out("branch", "--list", branch, cwd=base):
        step(f"2/{steps} git worktree add {path} {branch}   (existing branch){tag}")
        git("worktree", "add", str(path), branch, cwd=base, check=True)
    else:
        # --no-track: a branch cut from origin/<base> is not made to track it;
        # like one cut from main, its upstream is set by the push.
        track = ["--no-track"] if start.startswith("origin/") else []
        step(f"2/{steps} git worktree add {' '.join(track + [str(path)])} -b {branch} {start}{tag}")
        git("worktree", "add", *track, str(path), "-b", branch, start, cwd=base, check=True)
    if base_name:
        git("config", f"branch.{branch}.{BASE_KEY}", base_name, cwd=base, check=True)
        forget_bases()
        print(f"  base {base_name} recorded (branch.{branch}.{BASE_KEY}): /finish-ticket rebases on it and opens the PR against it.")
    if ephemeral:
        git("config", f"branch.{branch}.{EPHEMERAL_KEY}", "true", cwd=base, check=True)
        print(f"  ephemeral recorded (branch.{branch}.{EPHEMERAL_KEY} = true): grove close removes it automatically when clean with no commits ahead of {base_name or 'main'}.")

    step(f"3/{steps} dependencies")
    install_dependencies(repo, base, path, setup)
    hint_ignored(repo, base, path)
    dim("  Data and caches stay in main; see the Data lives once rule.")
    return path


def fetch_remote_branch(cwd: Path, branch: str) -> bool:
    """Fetch origin's <branch> into origin/<branch>, whatever the clone's
    refspec: False when origin has no such branch (or cannot be reached)."""
    return git_ok("fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=cwd)


def continue_remote_branch(base: Path, path: Path, branch: str, steps: int, tag: str) -> None:
    """--from-branch's step 2: the worktree on <branch> as origin has it,
    tracking origin/<branch>. A local branch of that name is reused when
    origin's contains it (moved up to origin's), refused when it has commits
    of its own: they would be this machine's work, never thrown away."""
    remote = f"origin/{branch}"
    if not fetch_remote_branch(base, branch):
        raise Fail(f"No branch {branch} on origin: --from-branch continues a branch pushed from another machine. "
                   f"Push it there first (grove handoff checks it), or spell it as git has it.")
    if git_out("branch", "--list", branch, cwd=base):
        own = git_count(f"{remote}..{branch}", base)
        if own:
            raise Fail(f"The local branch {branch} has {own} commit(s) {remote} lacks: this machine's own work, which "
                       f"--from-branch would leave behind. Push or merge them first, or delete the branch if they are not wanted.")
        if git_count(f"{branch}..{remote}", base):
            git("branch", "-f", branch, remote, cwd=base, check=True)
        step(f"2/{steps} git worktree add {path} {branch}   (existing branch, at {remote}){tag}")
        git("worktree", "add", str(path), branch, cwd=base, check=True)
        git("branch", f"--set-upstream-to={remote}", branch, cwd=base, quiet=True, check=True)
    else:
        step(f"2/{steps} git worktree add --track -b {branch} {path} {remote}   (continued from origin){tag}")
        git("worktree", "add", "--track", "-b", branch, str(path), remote, cwd=base, check=True)


def handover_brief(repo: str, folder: str, path: Path, base_name: str | None, note: str | None,
                   read_first: str = "") -> str:
    """What the claude of a worktree continued with --from-branch is told
    first: the branch came from another machine, what is on it since its base
    (read from git here, never guessed), the hand-over note when one was given,
    and how to carry on without rewriting what was pushed from there."""
    target = base_name or "main"
    since = f"origin/{target}" if git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{target}", cwd=path) else target
    head = git_out("log", "-1", "--format=%h %s", cwd=path)
    count = git_count(f"{since}..HEAD", path)
    log = git_out("log", "--format=   - %h %s (%an, %ar)", "-15", f"{since}..HEAD", cwd=path)
    more = f"\n   - ... and {count - 15} older" if count > 15 else ""
    stat = git_out("diff", "--shortstat", f"{since}...HEAD", cwd=path)
    commits = (f"Its {count} commit(s) since {target}, newest first:\n{log}{more}\n\nAgainst {target}: {stat or 'no file changes'}."
               if count else f"It has no commits since {target} yet.")
    handed = (f"The hand-over note from the other machine:\n\n{note.strip()}" if note and note.strip() else
              "No hand-over note was given: work out what is left from the commits, the code and the ticket, if it has one.")
    first = f"1. {read_first}\n" if read_first else ""
    n = 2 if read_first else 1
    return f"""# {folder} ({repo}): continued from another machine

This worktree continues the branch {folder}, pushed from another machine: grove checked it out from origin/{folder}, at {head}. It tracks origin/{folder}. What was done there is in the branch, not in any earlier session's memory. Its base is {target}: /finish-ticket rebases on it and opens the PR against it.

{commits}

{handed}

{first}{n}. Read what the commits did (git log -p {since}..HEAD, as far as you need) and say in a few lines where the work stands and what is left, then carry on.
{n + 1}. Do not rewrite what was pushed from the other machine (no rebase, amend or force push) unless I ask, or until /finish-ticket rebases it when the change is done: its worktree may still be there.
{n + 2}. Commit as you go, and push (git push) before you stop: the next machine continues from origin, as this one did.
"""


def worktree_ready(path: Path, label: str, in_herdr: bool = False) -> None:
    if SETUP_INCOMPLETE:
        warn(f"{label} the worktree is made, but its setup is incomplete: {'; '.join(SETUP_INCOMPLETE)}. "
             f"Once the cause is fixed: grove deps, in {path}")
    else:
        ok(f"{label} ready")
    print()
    note(f"  {path}")
    if in_herdr:
        print("  Its agent tab is the herdr workspace above.")
    else:
        print("  Open a dedicated agent tab in that folder and run claude there.")


def ticket_key(repo: str, tracker: dict | None, raw: str) -> str:
    """The key new-ticket was given, checked against the repo's tracker (its policy
    says whether a repo takes tickets, and from which tracker). A GitHub issue is
    GH-<number>; GH-12, #12 and 12 all mean issue 12."""
    if tracker is None:
        raise Fail(f'{repo} has no ticket tracker ("tracker": null, grove policy {repo}): its changes are quick changes. Use: grove new-quick {repo} <ShortName>')
    if tracker["type"] == "github":
        m = re.match(rf"^(?:{GH_PREFIX}-|#)?([1-9][0-9]*)$", raw, re.I)
        if not m:
            raise Fail(f"{repo}'s tickets are GitHub issues of {tracker.get('repo')}: {GH_PREFIX}-<number> (or #<number>), not {raw}.")
        return f"{GH_PREFIX}-{m.group(1)}"
    if not KEY_RE.match(raw):
        raise Fail(f"Invalid ticket key '{raw}' (expected e.g. PROJ-9228).")
    project = tracker.get("project")
    if project and raw.split("-")[0] != project:
        raise Fail(f"{repo}'s tickets are {project}-XXXX ({tracker['type']} project {project}, grove policy {repo}), not {raw}.")
    return raw


# --- GitHub Issues ------------------------------------------------------------
# A repo whose tracker is {"type": "github", "repo": "<owner>/<name>"} keeps its
# tickets in that repo's Issues. Its key is GH-<number>; gh (already logged in
# for PRs) reads and closes them, so no extra token is needed.

def issue_number(key: str) -> str:
    return key.split("-", 1)[1]


def gh_issue(slug: str, key: str) -> tuple[dict | None, str]:
    """(issue, "") with number, title, state ("OPEN"/"CLOSED") and url, or (None,
    why) when gh cannot read it. Only fields old gh knows (WSL's apt gh is 2.46)."""
    return gh_json(["issue", "view", issue_number(key), "-R", slug, "--json", "number,title,state,url"])


def gh_exe() -> str | None:
    """gh's full path, or None. Run by that path, not as "gh": on Windows
    subprocess finds only gh.exe by a bare name, never a gh.cmd or gh.bat shim
    that shutil.which (and so the "is gh there?" checks) does find."""
    return shutil.which("gh")


def gh_json(args: list[str], cwd: Path | None = None) -> tuple[dict | None, str]:
    """One gh read: (its JSON, "") or (None, why)."""
    gh = gh_exe()
    if not gh:
        return None, "gh not on PATH"
    r = subprocess.run([gh, *args], cwd=cwd,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        err = (r.stderr or "").strip().splitlines()
        return None, ("not found" if any("Could not resolve" in l or "not found" in l.lower() for l in err)
                      else (err[-1] if err else f"gh exit {r.returncode}"))
    try:
        return json.loads(r.stdout), ""
    except ValueError:
        return None, "unreadable gh output"


def mark_not_run(slug: str, rollup: list[dict] | None) -> None:
    """Marks "notRun" each cancelled check run whose Actions job ran no step (no runner picked it up: a cancel after about 15
    minutes, not a verdict on the code). One that ran a step (a timeout), or that gh cannot say, stays the failure it is."""
    for c in rollup or []:
        job = re.search(r"/actions/runs/\d+/job/(\d+)", c.get("detailsUrl") or "")
        if c.get("conclusion") == "CANCELLED" and job:
            got, _ = gh_json(["api", f"repos/{slug}/actions/jobs/{job[1]}"])
            if isinstance(got, dict) and got.get("steps") == []:
                c["notRun"] = True


def close_issue(slug: str, key: str, prs: list[str], merged: bool) -> None:
    """After remove (a ticket): the PR's "Closes #N" normally closed the issue when it
    merged. If it is still open, close it, unless the branch was not merged
    (removed with --force): then the work did not land and it stays open."""
    issue, why = gh_issue(slug, key)
    n = issue_number(key)
    if issue is None:
        warn(f"Could not read issue #{n} of {slug} ({why}). Check it by hand: https://github.com/{slug}/issues/{n}")
        return
    if issue["state"] != "OPEN":
        print(f"  #{n} is closed: {issue['url']}")
        return
    if not merged:
        note(f"  #{n} left open: the branch was removed without being merged. {issue['url']}")
        return
    by = f"#{prs[0]}" if prs else "the merged branch"
    r = subprocess.run([gh_exe() or "gh", "issue", "close", n, "-R", slug, "--reason", "completed", "--comment", f"Closed by {by}, merged."],
                       stdout=subprocess.DEVNULL)
    if r.returncode:
        warn(f"gh issue close failed for #{n} of {slug}. Close it by hand: {issue['url']}")
    else:
        print(f"  #{n} was still open (its PR did not say \"Closes #{n}\"); closed it, comment \"Closed by {by}, merged.\"")


# An epic in a GitHub-tracked repo is an issue whose steps are other issues of
# the same repo: its sub-issues (GitHub's own, in their order) and the issues
# its body lists as a task list ("- [ ] #26 title" or "- [ ] <issue url>"),
# read together. Its key is GH-<number>, like any ticket's. A step is open or
# closed: grove shows them as Open, Done (closed as completed) and Declined
# (closed as not planned).

TASK_ITEM_RE = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(.*)$")
ISSUE_REF_RE = re.compile(r"(?:https?://github\.com/([\w.-]+/[\w.-]+)/issues/|(?<![\w/&])#)([1-9][0-9]*)\b")
TRACKER_NAMES = {"jira": "Jira", "github": "GitHub"}


def task_list_numbers(body: str, slug: str) -> list[int]:
    """The issues of repo slug a body lists as task-list items, in order: the
    first issue each item names (#12, or a URL of this repo's issue)."""
    out: list[int] = []
    for line in (body or "").splitlines():
        item = TASK_ITEM_RE.match(line)
        ref = ISSUE_REF_RE.search(item.group(2)) if item else None
        if ref and (ref.group(1) is None or ref.group(1).lower() == slug.lower()) and int(ref.group(2)) not in out:
            out.append(int(ref.group(2)))
    return out


# Epics across repos (GH-40): a GitHub epic's task list (and its sub-issues) may
# name issues of other repos, by full ref (owner/name#12) or URL. Those are steps
# too, but only of repos grove knows (a GitHub-tracked entry in repos.json or
# repos.local.json): a ref to any other repo is no step, as before. A step of
# another repo has the key owner/name#12 (its ref); in its own repo it is GH-12,
# its worktree GH-12-ShortName, cut from that repo's integration branch: the one
# recorded there for the epic's ref (branch.<name>.grove-epic owner/name#N), else
# a branch of the same name as the epic's own integration branch.

FULL_REF_RE = re.compile(r"^(?:https?://github\.com/)?([\w.-]+/[\w.-]+)(?:#|/issues/)([1-9][0-9]*)/?$", re.I)
TASK_REF_RE = re.compile(r"(?:https?://github\.com/([\w.-]+/[\w.-]+)/issues/|(?<![\w/&])([\w.-]+/[\w.-]+)?#)([1-9][0-9]*)\b")


def github_repos() -> dict[str, str]:
    """Every GitHub-tracked repo grove knows: its slug, lowercased -> its name."""
    out = {}
    for r in load_repos():
        t = entry_tracker(r)
        if t and t["type"] == "github" and t.get("repo"):
            out.setdefault(t["repo"].lower(), r["name"])
    return out


def slug_repo(slug: str) -> str | None:
    """The repo grove knows whose GitHub Issues are slug's, or None."""
    return github_repos().get((slug or "").lower())


def full_ref(slug: str, number: int | str) -> str:
    return f"{slug}#{number}"


def split_ref(ref: str) -> tuple[str, str] | None:
    """(slug, number) of a full ref (owner/name#12, or an issue URL), or None."""
    m = FULL_REF_RE.match((ref or "").strip())
    return (m.group(1), m.group(2)) if m else None


def task_list_refs(body: str, slug: str, known: set[str] | None = None) -> list[tuple[str, int]]:
    """The issues a body lists as task-list items, in order, as (slug, number):
    the first issue each item names that is repo slug's (#12, a URL of it, or
    slug#12) or, with known (lowercased slugs), another known repo's
    (owner/name#12 or its URL). The repo's own come back with slug as given."""
    out: list[tuple[str, int]] = []
    for line in (body or "").splitlines():
        item = TASK_ITEM_RE.match(line)
        if not item:
            continue
        for ref in TASK_REF_RE.finditer(item.group(2)):
            other = ref.group(1) or ref.group(2)
            if other is None or other.lower() == slug.lower():
                hit = (slug, int(ref.group(3)))
            elif known and other.lower() in known:
                hit = (other, int(ref.group(3)))
            elif ref.group(1):  # another repo's URL, not known here: the item is no step, as before
                break
            else:  # owner/name#12 of a repo not known here: passed over, as before (the old pattern never saw it)
                continue
            if hit not in out:
                out.append(hit)
            break
    return out


def github_epic(slug: str, key: str) -> tuple[dict | None, str]:
    """An epic and its steps as epic_plan reads them, the same shape as
    jira_epic's: ({key, summary, status, type, labels, children: [{key,
    summary, status, type, labels, blocked_by: [], slug, number, ref}], body,
    sub_issues}, "") or (None, why). The children: the epic's sub-issues in
    their order, then the issues its task list names that are not sub-issues.
    A child of the epic's own repo has the key GH-<number>; one of another repo
    grove knows (GH-40), its full ref, owner/name#<number>, read with one gh
    issue list per such repo. GitHub has no "blocked by" link grove reads, so
    blocked_by is empty."""
    n = issue_number(key)
    d, why = gh_json(["issue", "view", n, "-R", slug, "--json", "number,title,state,body,labels"])
    if d is None:
        return None, why
    known = set(github_repos())
    subs, _ = gh_json(["api", f"repos/{slug}/issues/{n}/sub_issues?per_page=100"])
    sub_refs = []
    for i in subs if isinstance(subs, list) else []:
        if not (isinstance(i, dict) and i.get("number")):
            continue
        m = re.search(r"/repos/([\w.-]+/[\w.-]+)$", i.get("repository_url") or "")
        other = m.group(1) if m else slug
        if other.lower() == slug.lower():
            sub_refs.append((slug, int(i["number"])))
        elif other.lower() in known:
            sub_refs.append((other, int(i["number"])))
    refs = [r for r in dict.fromkeys([*sub_refs, *task_list_refs(d.get("body") or "", slug, known)]) if r != (slug, int(n))]
    listed, why = issue_list(slug)
    if listed is None:
        return None, f"children: {why}"
    by_ref = {(slug.lower(), int(i["number"])): i for i in listed}
    for other in dict.fromkeys(s_ for s_, _ in refs if s_.lower() != slug.lower()):
        theirs, _ = issue_list(other)  # another repo's issues, unread: its steps show "?" (gh says why on --start)
        by_ref.update({(other.lower(), int(i["number"])): i for i in theirs or []})

    def row(i: dict | None, s_: str, number: int) -> dict:
        i = i or {}
        state = (i.get("state") or "").upper()
        status = "?" if not state else "Open" if state == "OPEN" else (STATUS["declined"] if (i.get("stateReason") or "").upper() == "NOT_PLANNED" else STATUS["done"])
        own = s_.lower() == slug.lower()
        return {"key": f"{GH_PREFIX}-{number}" if own else full_ref(s_, number), "summary": i.get("title") or "", "status": status,
                "type": "Issue", "labels": [l.get("name", "") for l in i.get("labels") or [] if isinstance(l, dict)], "blocked_by": [],
                "slug": slug if own else s_, "number": number, "ref": full_ref(slug if own else s_, number)}
    me = row(d, slug, int(n))
    return {**me, "type": "Epic", "children": [row(by_ref.get((s_.lower(), x)), s_, x) for s_, x in refs],
            "body": d.get("body") or "", "sub_issues": bool(sub_refs)}, ""


def issue_list(slug: str) -> tuple[list | None, str]:
    """Every issue of a repo, open and closed, as github_epic reads them (with
    stateReason, or without it on an old gh)."""
    listed, why = gh_json(["issue", "list", "-R", slug, "--state", "all", "--limit", "500",
                           "--json", "number,title,state,stateReason,labels"])
    if listed is None:
        listed, why = gh_json(["issue", "list", "-R", slug, "--state", "all", "--limit", "500", "--json", "number,title,state,labels"])
    return listed, why


def github_slug(repo: str | None) -> str | None:
    """The GitHub repo (owner/name) whose Issues track repo's tickets, or None."""
    entry = find_repo(repo) if repo else None
    t = entry_tracker(entry) if entry else None
    return t["repo"] if t and t["type"] == "github" and t.get("repo") else None


def epic_ticket_key(repo: str, epic: str) -> tuple[str, str, str]:
    """The ticket_keys key of an epic's own issue: a GitHub issue of the repo's
    tracker, else a Jira key."""
    slug = github_slug(repo)
    return ("github", slug, epic) if slug else ("jira", "", epic)


def epic_kind(epic: str, repo: str | None) -> str:
    """"github" or "jira": the repo's tracker says; a repo not known here, the
    key does (GH-<number> is a GitHub issue's)."""
    entry = find_repo(repo) if repo else None
    if entry is not None:
        t = entry_tracker(entry)
        return "github" if t and t["type"] == "github" else "jira"
    return "github" if epic.upper().startswith(f"{GH_PREFIX}-") else "jira"


def read_epic(epic: str, repo: str | None) -> tuple[dict | None, str, str]:
    """(the epic with its children, why not, its tracker's kind), from Jira or
    GitHub by the repo's tracker. Reads only."""
    kind = epic_kind(epic, repo)
    if kind == "github":
        slug = github_slug(repo)
        if not slug:
            return None, "GitHub issue numbers belong to a repo: give --repo <repo>, or run it in one of the repo's checkouts", kind
        if not gh_exe():
            return None, "gh not on PATH", kind
        info, why = github_epic(slug, epic)
        return info, why, kind
    hdr = jira_headers()
    if not hdr:
        return None, f"needs JIRA_EMAIL and JIRA_API_TOKEN: {JIRA_HINT}", kind
    info, why = jira_epic(epic, hdr)
    return info, why, kind


SHORT_STOPWORDS ={"a", "an", "the", "for", "to", "of", "in", "on", "and", "or", "with", "from", "by", "at", "is", "be"}


def shortname_from_title(title: str) -> str:
    """A ShortName from an issue title: its first four significant words,
    capitalised and run together, letters and digits only, at most 40 characters.
    "Add CSV export for the deliveries page" -> AddCSVExportDeliveries."""
    ascii_ = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()  # Über -> Uber
    words = [w for w in re.findall(r"[A-Za-z0-9]+", ascii_) if w.lower() not in SHORT_STOPWORDS]
    return "".join(w[0].upper() + w[1:] for w in words[:4])[:40]


# --- Jira ---------------------------------------------------------------------

JIRA_HINT = "set them as user environment variables (Windows: set once, no restart needed)."
USER_ENV_REGISTRY = os.name == "nt"  # the user environment is read from the registry on Windows only

def user_env(name: str) -> str | None:
    """A Windows user environment variable as it is now (HKCU\\Environment), not
    as it was when this process's parent started: one set or changed since
    (setx, the Environment Variables dialog) is seen without restarting herdr
    or the shell. None elsewhere, when unset, or with GROVE_USER_ENV=0 (the
    tests' sandbox, so the machine's own token never applies there)."""
    if not USER_ENV_REGISTRY or os.environ.get("GROVE_USER_ENV") == "0":
        return None
    return registry_user_env(name)


def registry_user_env(name: str) -> str | None:
    """HKCU\\Environment\\<name>, a REG_EXPAND_SZ expanded; None when absent."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            value, kind = winreg.QueryValueEx(k, name)
        if not isinstance(value, str):
            return None
        if kind == winreg.REG_EXPAND_SZ:
            value = winreg.ExpandEnvironmentStrings(value)
    except (ImportError, OSError):
        return None
    return value or None


def env_or_user(name: str) -> str | None:
    """The Windows user environment's variable, or else this process's. The
    registry comes first because it is what setx and the Environment Variables
    dialog write: a process started earlier (herdr's server, a claude session,
    a shell) still carries the old value, so a rotated token would otherwise
    keep failing there until it restarts. Off Windows, and under
    GROVE_USER_ENV=0, it is the process's alone."""
    return user_env(name) or os.environ.get(name)


def jira_headers() -> dict | None:
    """REST headers from JIRA_EMAIL / JIRA_API_TOKEN, or None when they are not
    set (or no Jira site is: JIRA_SITE, pack.json's "jira"'s "site"). Each is the
    Windows user environment's, or else the process's, read at every call: a
    token added or rotated there applies without a restart."""
    if not JIRA_SITE:
        return None
    email, token = env_or_user("JIRA_EMAIL"), env_or_user("JIRA_API_TOKEN")
    if not email or not token:
        return None
    auth = base64.b64encode(f"{email}:{token}".encode()).decode()
    return {"Authorization": f"Basic {auth}", "Accept": "application/json", "Content-Type": "application/json"}


def jira_missing() -> str:
    """Why jira_headers is None, as a message says it."""
    if not JIRA_SITE:
        return "no Jira site: JIRA_SITE, or pack.json's \"jira\": {\"site\": ...}"
    return "JIRA_EMAIL / JIRA_API_TOKEN not set as user environment variables"


def jira_status(key: str, hdr: dict) -> tuple[str, str]:
    """(status, summary) of one issue; the status says why when it cannot be read."""
    url = f"https://{JIRA_SITE}/rest/api/3/issue/{key}?fields=status,summary"
    try:
        with urllib_request.urlopen(urllib_request.Request(url, headers=hdr), timeout=30) as resp:
            f = json.load(resp)["fields"]
        return f["status"]["name"], f.get("summary") or ""
    except urllib_error.HTTPError as e:
        return ("not found" if e.code == 404 else f"HTTP {e.code}"), ""
    except (urllib_error.URLError, KeyError, ValueError, OSError):
        return "unreachable", ""


def jira_get(path: str, hdr: dict, body: dict | None = None) -> tuple[dict | None, str]:
    """One read of Jira's REST API, /rest/api/3/<path> (a POST with body, as
    search/jql takes): (its JSON, "") or (None, why)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib_request.Request(f"https://{JIRA_SITE}/rest/api/3/{path}", data=data, headers=hdr,
                                 method="POST" if data else "GET")
    try:
        with urllib_request.urlopen(req, timeout=30) as resp:
            return json.load(resp), ""
    except urllib_error.HTTPError as e:
        return None, "not found" if e.code == 404 else f"HTTP {e.code}"
    except (urllib_error.URLError, ValueError, OSError):
        return None, "unreachable"


def jira_parent(key: str, hdr: dict) -> tuple[str | None, str]:
    """(key's parent, None when it has none; "") or (None, why it could not be read)."""
    d, why = jira_get(f"issue/{key}?fields=parent", hdr)
    if d is None:
        return None, why
    return ((d.get("fields") or {}).get("parent") or {}).get("key"), ""


def _jira_row(issue: dict) -> dict:
    f = issue.get("fields") or {}
    return {"key": issue.get("key", ""), "summary": f.get("summary") or "", "status": (f.get("status") or {}).get("name", "?"),
            "type": (f.get("issuetype") or {}).get("name", ""), "blocked_by": blocked_by(f.get("issuelinks") or []),
            "labels": list(f.get("labels") or [])}


def blocked_by(links: list[dict]) -> list[list[str]]:
    """[key, status] of each issue this one "is blocked by": its Blocks links
    whose other issue is on the inward side (Jira puts that issue under
    inwardIssue, and the link reads as type.inward from here)."""
    out = []
    for link in links:
        other = link.get("inwardIssue")
        if (link.get("type") or {}).get("name") == "Blocks" and other and other.get("key"):
            out.append([other["key"], (((other.get("fields") or {}).get("status")) or {}).get("name", "?")])
    return out


def jira_epic(epic: str, hdr: dict) -> tuple[dict | None, str]:
    """An epic and its children in the epic's order (rank): ({key, summary,
    status, type, labels, children: [{key, summary, status, type, labels,
    blocked_by: [[key, status]]}]}, "") or (None, why)."""
    d, why = jira_get(f"issue/{epic}?fields=summary,status,issuetype,labels", hdr)
    if d is None:
        return None, why
    s, why = jira_get("search/jql", hdr, {"jql": f"parent = {epic} ORDER BY rank", "maxResults": 100,
                                          "fields": ["summary", "status", "issuetype", "issuelinks", "labels"]})
    if s is None:
        return None, f"children: {why}"
    return {**_jira_row(d), "children": [_jira_row(i) for i in s.get("issues") or []]}, ""


def jira_send(path: str, hdr: dict, body: dict | None = None, method: str = "POST", api: str = "api/3") -> tuple[dict | None, str]:
    """One write to Jira's REST API, /rest/<api>/<path>: (its JSON, {} when it
    answers with no body, as a link, an edit or a rank does; "") or (None, why,
    with Jira's own error messages when it gives them)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib_request.Request(f"https://{JIRA_SITE}/rest/{api}/{path}", data=data, headers=hdr, method=method)
    try:
        with urllib_request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
        return (json.loads(raw) if raw.strip() else {}), ""
    except urllib_error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}")
            said = "; ".join([*(err.get("errorMessages") or []), *(f"{k}: {v}" for k, v in (err.get("errors") or {}).items())])
        except (ValueError, OSError, AttributeError):
            said = ""
        return None, f"HTTP {e.code}" + (f" ({said})" if said else "")
    except (urllib_error.URLError, ValueError, OSError):
        return None, "unreachable"


def jira_transition(key: str, target: str) -> bool:
    """Move key to target through Jira's REST API; True when it did."""
    hdr = jira_headers()
    if not hdr:
        print(f"  Jira not moved ({jira_missing()}; the skills move it through MCP). By hand: {jira_browse(key)}")
        return False
    url = f"https://{JIRA_SITE}/rest/api/3/issue/{key}/transitions"
    try:
        with urllib_request.urlopen(urllib_request.Request(url, headers=hdr), timeout=30) as resp:
            transitions = json.load(resp)["transitions"]
    except (urllib_error.URLError, KeyError, ValueError) as e:
        warn(f"Jira: could not read transitions for {key} - {e}")
        return False
    t = next((t for t in transitions if t["to"]["name"].lower() == target.lower() or t["name"].lower() == target.lower()), None)
    if not t and jira_status(key, hdr)[0].lower() == target.lower():
        print(f"  {key} is {target} already")
        return True
    if not t:
        warn(f"Jira: {key} has no transition to '{target}' from its current status. Available: {', '.join(t['to']['name'] for t in transitions)}")
        return False
    body = json.dumps({"transition": {"id": t["id"]}}).encode()
    try:
        urllib_request.urlopen(urllib_request.Request(url, data=body, headers=hdr, method="POST"), timeout=30).close()
        print(f"  {key} -> {target}")
        return True
    except urllib_error.URLError as e:
        warn(f"Jira: transition of {key} to '{target}' failed - {e}")
        return False


# --- holders ------------------------------------------------------------------
# A folder that is a process's working directory cannot be deleted on Windows,
# and elsewhere that process (usually the agent tab still open there) would be
# left in a deleted directory. So: find the holders first, and stop only
# allowlisted ones, only when asked. psutil does the per-OS work.

def _inside(cwd: str, root: str) -> bool:
    # normcase: case-insensitive with either slash on Windows, unchanged elsewhere.
    cwd, root = os.path.normcase(cwd).rstrip(os.sep) + os.sep, os.path.normcase(root).rstrip(os.sep) + os.sep
    return cwd.startswith(root)


def _need_psutil() -> None:
    if psutil is None:
        raise Fail(f"psutil is missing, so grove cannot see which processes hold a folder. {INSTALL_HINT}")


def holders(path: Path) -> list[dict]:
    """Every process whose working directory is inside path, or that runs a
    program from inside it (the worktree's .venv python, say, started from
    elsewhere: on Windows it keeps its files from being deleted): pid, parent
    pid, name (without .exe), start time and cwd (or the program, when only
    that is inside). "yours" marks this command's own shell (any ancestor of
    this process), which is never stopped."""
    _need_psutil()
    # A process's cwd is a resolved path, so <path> is resolved too.
    root = os.path.realpath(path)
    me = psutil.Process()
    mine = {p.pid for p in me.parents()}
    out = []
    # Only the cheap fields for every process: on Windows ppid and create_time
    # take a snapshot of all processes each (seconds, for a few hundred), so
    # they are read for the few that hold the folder.
    for p in psutil.process_iter(["pid", "name", "cwd", "exe"], ad_value=None):
        i = p.info
        if i["pid"] == me.pid:
            continue
        # A Windows 8.3 short name (C:\Users\ROBERT~1) reads as a different path: resolve it.
        for k in ("cwd", "exe"):
            if i[k] and "~" in i[k]:
                i[k] = os.path.realpath(i[k])
        if i["cwd"] and _inside(i["cwd"], root):
            where = i["cwd"].rstrip("\\/") or i["cwd"]
        elif i["exe"] and _inside(i["exe"], root):
            where = f"runs {i['exe']}"
        else:
            continue
        try:
            i["ppid"], i["create_time"] = p.ppid(), p.create_time()
        except psutil.Error:
            i["ppid"], i["create_time"] = 0, None
        started = _dt.datetime.fromtimestamp(i["create_time"]).strftime("%Y-%m-%d %H:%M:%S") if i["create_time"] else ""
        out.append({"pid": i["pid"], "ppid": i["ppid"] or 0, "name": re.sub(r"\.exe$", "", i["name"] or "?", flags=re.I),
                    "started": started, "created": i["create_time"], "cwd": where, "yours": i["pid"] in mine, "proc": p})
    return out


def ssh_tunnel_idle(proc) -> bool:
    """An ssh -N port-forward is idle when nothing is connected to the local
    ports it listens on: none of its established connections is on one of its
    listening ports. (Its own session to the remote host does not count.)"""
    try:
        _, busy = tunnel_ports(proc.net_connections(kind="tcp"))
    except psutil.Error:
        return False  # cannot tell: treat as in use
    return not busy


def tunnel_ports(conns) -> tuple[set[int], bool]:
    """An ssh's local ports, from its TCP connections: the ones it listens on,
    and whether a client is connected to any of them."""
    listen = {c.laddr.port for c in conns if c.status == psutil.CONN_LISTEN}
    return listen, any(c.status == psutil.CONN_ESTABLISHED and c.laddr and c.laddr.port in listen for c in conns)


# -N, alone or bundled after flags that take no value (-fN, -NT, -NL <spec>).
SSH_FORWARD_ONLY = re.compile(r"-[46AaCfGgKkMNnqsTtVvXxYy]*N.*")
# Where an orphan is reparented (Linux, WSL, macOS): a parent by one of these names is no parent.
INIT_NAMES = ("init", "systemd", "launchd")


def ssh_forward_only(argv: list[str]) -> bool:
    """An ssh command line with -N: port forwards only, no remote command or shell."""
    return any(SSH_FORWARD_ONLY.fullmatch(a) for a in argv[1:])


def parent_gone(proc) -> bool:
    """Whether a process was left behind: its parent has exited (its pid gone,
    or taken by a later process), or it was handed to init, as an orphan is.
    A live parent of any other kind (a shell, an agent, a script) keeps it."""
    ppid = proc.ppid()
    if ppid in (0, 1):
        return True
    try:
        parent = psutil.Process(ppid)
        if parent.create_time() > proc.create_time() + 1:
            return True  # the pid was reused after the real parent exited (Windows keeps the old ppid)
        return re.sub(r"\.exe$", "", parent.name(), flags=re.I).lower() in INIT_NAMES
    except psutil.NoSuchProcess:
        return True


def orphan_tunnel(h: dict) -> list[int]:
    """The local ports of a holder the reaper stops on its own: an orphaned,
    idle ssh tunnel. That is an ssh -N (forwards only), whose parent is gone
    (the agent that opened it ended without closing it), listening on at least
    one local port with nothing connected. [] for anything else, which the
    reaper waits for; when in doubt (a process it cannot read), [] too."""
    if h["name"].lower() != "ssh" or h["yours"]:
        return []
    proc = h["proc"]
    try:
        if not ssh_forward_only(proc.cmdline()) or not parent_gone(proc):
            return []
        listen, busy = tunnel_ports(proc.net_connections(kind="tcp"))
    except psutil.Error:
        return []
    return [] if busy else sorted(listen)


def holder_text(h: dict) -> str:
    """A holder as the reaper's log and grove tui name it: "ssh tunnel (pid 49072)", "claude (pid 7)"."""
    name = h["name"]
    if name.lower() == "ssh":
        try:
            name = "ssh tunnel" if ssh_forward_only(h["proc"].cmdline()) else name
        except psutil.Error:
            pass
    return f"{name} (pid {h['pid']})"


def stop_process(proc) -> bool:
    """Stop one holder and wait for it to exit: until it is gone its handles
    still pin the folder. SIGHUP first where there is one: an interactive shell
    (the tab hosting an agent) ignores SIGTERM but exits on hangup, as when its
    terminal closes. Windows has no signals; there both are TerminateProcess."""
    try:
        proc.send_signal(getattr(signal, "SIGHUP", signal.SIGTERM))
        try:
            proc.wait(1)
        except psutil.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(5)
            except psutil.TimeoutExpired:
                pass
    except psutil.NoSuchProcess:
        pass
    except psutil.AccessDenied:
        return False
    return True


def show_holders(rows: list[dict]) -> None:
    print(f"{'PID':<8} {'PARENT':<8} {'NAME':<12} {'STARTED':<20} CWD")
    for h in rows:
        print(f"{h['pid']:<8} {h['ppid']:<8} {h['name']:<12} {h['started']:<20} {h['cwd']}" + ("  (runs this grove)" if h["yours"] else ""))


def stop_holders(path: Path, rows: list[dict], before=None) -> None:
    """Stop the holders, all allowlisted, or refuse touching any. before(),
    if given, runs once none is refused, before the first is stopped."""
    refused = [h for h in rows if h["name"].lower() not in HOLDER_ALLOWLIST
               or (h["name"].lower() == "ssh" and not ssh_tunnel_idle(h["proc"]))]
    if refused:
        show_holders(refused)
        raise Fail("Not stopping the process(es) above: not on the allowlist, or an ssh tunnel with a client connected. Close them by hand and re-run.")
    if before:
        before()
    # Children before parents, so a shell does not respawn or outlive its agent.
    for h in sorted(rows, key=lambda h: h["pid"] in {r["ppid"] for r in rows}):
        if stop_process(h["proc"]):
            print(f"  stopped {h['name']} ({h['pid']})")
        else:
            warn(f"  could not stop {h['name']} ({h['pid']})")
    deadline = time.time() + 5
    while True:
        left = holders(path)
        if not left:
            return
        if time.time() >= deadline:
            break
        time.sleep(0.3)
    show_holders(left)
    raise Fail("Still held after stopping holders. Close the process(es) above by hand and re-run.")


# --- herdr --------------------------------------------------------------------
# herdr (https://herdr.dev) is a terminal workspace manager for coding agents;
# every pane it runs has HERDR_ENV=1. Inside it, new-ticket / new-quick open a
# workspace for the worktree and start claude there, remove closes it
# (and any other herdr pane still in the worktree) instead of stopping
# processes, and board shows each worktree's agent state. grove still creates and
# removes the worktree; herdr only opens and closes the workspace. Outside herdr
# none of this runs, except board, which reads herdr's state from any shell
# while its server runs.
#
# herdr reports no working directory for a workspace, so grove's workspace for a
# worktree is the one labelled herdr_label(). Which pane is in which worktree
# comes from `pane process-info`: the foreground processes' real working
# directories (a pane's own cwd is where its shell started).

AGENT_RANK = ["blocked", "working", "done", "idle", "unknown"]  # most needs-you first


class HerdrError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def herdr_cli() -> str | None:
    """The herdr CLI (a pane's HERDR_BIN_PATH, else herdr on PATH), inside herdr or not."""
    exe = os.environ.get("HERDR_BIN_PATH")
    return exe if exe and os.path.isfile(exe) else shutil.which("herdr")


def herdr_bin() -> str | None:
    """The herdr CLI when this process runs inside a herdr pane, else None.
    Opening and closing workspaces is gated on this; board only needs herdr_cli()."""
    return herdr_cli() if os.environ.get("HERDR_ENV") == "1" else None


# herdr commands that print nothing when they work (herdr 0.9.5: typing into a
# pane, or running a command in one). Every other command answers JSON, and one
# that prints nothing failed.
HERDR_SILENT = {("pane", "send-text"), ("pane", "send-keys"), ("pane", "run")}


def herdr(*args: str, timeout: float = 15) -> dict:
    """One herdr CLI call: its JSON "result" ({} for HERDR_SILENT's commands,
    which print nothing). Errors (JSON on stderr) raise HerdrError."""
    try:
        r = subprocess.run([herdr_cli() or "herdr", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise HerdrError("cli", str(e)) from e
    out, err = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    if r.returncode:
        try:
            e = json.loads(err)["error"]
            raise HerdrError(e.get("code", ""), e.get("message", err.strip()))
        except (ValueError, KeyError, TypeError):
            raise HerdrError("cli", (err or out).strip() or f"exit {r.returncode}") from None
    if not out.strip() and tuple(args[:2]) in HERDR_SILENT:
        return {}
    try:
        return json.loads(out)["result"]
    except (ValueError, KeyError) as e:
        raise HerdrError("cli", f"unexpected output from herdr {' '.join(args)}") from e


def herdr_label(repo: str, folder: str) -> str:
    # The key first: the sidebar cuts long labels at the end.
    return f"{folder} ({repo})"


# A helper (grove helper, grove_helpers.py) is a worktree helper-<leader folder>.<name>
# whose agent runs in a tab of the leader's workspace, labelled like the folder.
HELPER_RE = re.compile(r"^helper-(.+)\.[A-Za-z0-9][A-Za-z0-9-]*$")


def helper_folder(name: str) -> bool:
    return bool(HELPER_RE.match(name or ""))


def helper_pane(p: dict) -> bool:
    """The pane is in a helper's tab."""
    return helper_folder(p.get("tab") or "")


def task_panes(panes: list[dict], path: Path) -> list[dict]:
    """The panes without other worktrees' helpers: what "the agent of this
    worktree" is picked from. A helper's own worktree keeps its own."""
    return [p for p in panes if not helper_pane(p) or p.get("tab") == path.name]


def herdr_workspaces(label: str) -> list[dict]:
    return [w for w in herdr("workspace", "list")["workspaces"] if w.get("label") == label]


def herdr_machines() -> list[str] | None:
    """The labels of herdr's saved SSH machines (herdr machine list --json), or
    None when there is no herdr or its herdr lacks `machine` (before 0.9.5)."""
    exe = herdr_cli()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "machine", "list", "--json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        data = json.loads(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if isinstance(data, dict):
        data = data.get("result", data)
        data = data.get("machines") if isinstance(data, dict) else data
    if not isinstance(data, list):
        return None
    return [str(m.get("label") or m.get("name")) for m in data if isinstance(m, dict) and (m.get("label") or m.get("name"))]


def herdr_machine_of(name: str, labels: list[str] | None = None) -> str | None:
    """The herdr machine label that is the linked machine `name` (same name,
    case aside): grove keeps no second list, the label is the link. labels:
    herdr_machines() already read, for a caller asking about several."""
    labels = herdr_machines() if labels is None else labels
    return next((m for m in labels or [] if m.lower() == name.strip().lower()), None)


def herdr_machine_open(label: str, repo: str, folder: str) -> bool:
    """Switch herdr to a worktree's workspace on its saved machine: True when
    one is open there and was focused, False when none is."""
    want = herdr_label(repo, folder)
    spaces = [w for w in herdr("--machine", label, "workspace", "list")["workspaces"] if w.get("label") == want]
    if not spaces:
        return False
    herdr("--machine", label, "workspace", "focus", spaces[0]["workspace_id"])
    return True


def herdr_panes() -> list[dict]:
    """Every pane with its agent (if any) and the agent's session id (herdr's
    agent_session, for claude its session's id; None without one), its tab and
    workspace labels, and the pids and working directories of its shell and
    foreground processes: snapshot_panes of a snapshot read now."""
    return snapshot_panes(herdr_snapshot())


def herdr_snapshot() -> dict:
    """herdr api snapshot, an Antigravity pane's status as its screen shows it
    where herdr misses it (a status line under agy's footer does that)."""
    snap = herdr("api", "snapshot")["snapshot"]
    if any(p.get("agent") == "agy" for p in snap.get("panes", [])):
        sibling_module("grove_helper_msg").corrected(grove_module(), snap)
    return snap


def snapshot_panes(snap: dict) -> list[dict]:
    """herdr_panes from a snapshot (herdr api snapshot) already read, plus one
    herdr call per pane for its processes."""
    tabs = {t["tab_id"]: t.get("label", "") for t in snap.get("tabs", [])}
    spaces = {w["workspace_id"]: w.get("label", "") for w in snap.get("workspaces", [])}
    names = {a["pane_id"]: a.get("name") for a in snap.get("agents", [])}

    def pane(p: dict) -> dict:
        out = {"pane_id": p["pane_id"], "workspace_id": p.get("workspace_id"), "tab_id": p.get("tab_id"),
               "workspace": spaces.get(p.get("workspace_id"), ""), "tab": tabs.get(p.get("tab_id"), ""),
               "agent": p.get("agent"), "name": names.get(p["pane_id"]), "status": p.get("agent_status") or "unknown",
               "terminal": p.get("terminal_id"),
               "session": session.get("value") if (session := p.get("agent_session") or {}).get("kind") == "id" else None,
               "pids": set(), "cwds": [p["cwd"]] if p.get("cwd") else []}
        try:
            info = herdr("pane", "process-info", "--pane", p["pane_id"])["process_info"]
            out["pids"] = {info.get("shell_pid")} | {f.get("pid") for f in info.get("foreground_processes", [])}
            out["cwds"] = [f["cwd"] for f in info.get("foreground_processes", []) if f.get("cwd")] or out["cwds"]
        except HerdrError:
            pass
        return out
    # One herdr call per pane, all at once: a dozen panes in the time of one.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=16) as pool:
        panes = list(pool.map(pane, snap.get("panes", [])))
    if agy := [p for p in panes if p["agent"] == "agy" and p["session"]]:
        roots = agy_state_roots()
        for p in agy:
            p["session"] = agy_top_conversation(p["session"], roots)
    return panes


def panes_in(panes: list[dict], path: Path, spaces: list[dict]) -> list[dict]:
    """The panes in grove's workspace(s) for the worktree, or working inside it."""
    root = os.path.realpath(path)
    own = {w["workspace_id"] for w in spaces}
    return [p for p in panes if p["workspace_id"] in own or any(_inside(c, root) for c in p["cwds"])]


def agent_state(panes: list[dict]) -> str:
    """The state that most needs attention among the panes' agents, e.g. "blocked" or "idle (2)"."""
    states = [p["status"] for p in panes if p["agent"]]
    if not states:
        return "-"
    top = min(states, key=lambda s: AGENT_RANK.index(s) if s in AGENT_RANK else len(AGENT_RANK))
    return top if len(states) == 1 else f"{top} ({len(states)})"


def agent_name(folder: str, taken: set[str]) -> str:
    # herdr agent names: [a-z][a-z0-9_-]{0,31}, unique among live agents.
    base = re.sub(r"[^a-z0-9_-]+", "-", folder.lower()).strip("-_") or "agent"
    base = (base if base[0].isalpha() else f"a-{base}")[:32]
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base[:32 - len(str(n)) - 1]}-{n}"
    return name


AGY_HOME = Path.home() / ".gemini"  # Antigravity CLI's own folder: antigravity-cli/ (state), config/ (customizations)
AGY_SETTINGS = AGY_HOME / "antigravity-cli" / "settings.json"
AGY_CONFIG = AGY_HOME / "config"
AGY_CONVERSATION = re.compile(r"[A-Za-z0-9-]{8,80}")
AGY_MAX_DEPTH = 16  # how far up a chain of subagents is followed


def agy_state_roots() -> list[Path]:
    """Every state folder agy conversations may live in: the person's own, then each account's."""
    roots = [AGY_HOME / "antigravity-cli"]
    try:
        for name, a in (accounts_config().get("accounts") or {}).items():
            if (d := account_state_dir({"name": name, **a}, "agy")) and d not in roots:
                roots.append(d)
    except Fail:
        pass
    return roots


def agy_top_conversation(conversation: str, roots: list[Path]) -> str:
    """The top-level conversation an Antigravity one belongs to. herdr's hook runs for subagents too and reports
    theirs as the pane's session; agy records who started whom in conversation_summaries.db. Read-only and
    tolerant: no database, no row, a locked file or an unknown layout give the reported id back."""
    import sqlite3
    if not AGY_CONVERSATION.fullmatch(conversation):
        return conversation
    for root in roots:
        db = root / "conversation_summaries.db"
        if not db.is_file():
            continue
        try:
            con = sqlite3.connect(db.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.1)
            try:
                at, seen = conversation, set()
                while len(seen) <= AGY_MAX_DEPTH:
                    seen.add(at)
                    row = con.execute("SELECT parent_conversation_id FROM conversation_summaries "
                                      "WHERE conversation_id = ?", (at,)).fetchone()
                    if row is None:
                        if at == conversation:
                            break  # not this folder's: the next one may know it
                        return at  # a parent with no row of its own is as far up as the database goes
                    parent = row[0]
                    if not parent:
                        return at
                    if not isinstance(parent, str) or not AGY_CONVERSATION.fullmatch(parent) or parent in seen:
                        return conversation
                    at = parent
                else:
                    return conversation  # deeper than agy nests
            finally:
                con.close()
        except (sqlite3.Error, OSError):
            continue
    return conversation


# The agents grove can start in a herdr workspace, by herdr's agent kind (herdr
# agent start --kind): how each takes its first message and a model, and what
# messages say about it. pack.json's "agents" picks which of them a grove
# offers, the default first; config.json's "agent" (or --agent) picks one.
#   prompt:    the flags before the start prompt ([] : the prompt is the last argument)
#   model:     how a model is passed: ("args", [flags]) puts the flags then the
#              model on the command line; ("env", VAR, [flags]) puts {"model": m}
#              as JSON in VAR on the workspace and adds the flags (OpenCode's TUI
#              takes no --model: OPENCODE_CONFIG_CONTENT, read by a private
#              server, --standalone, since the shared background one has its own)
#   switch:    what typed into an idle session switches its model, None when it cannot
#   picker:    with no switch, where the session picks a model itself, for messages
#   processes: its process names, for the holders allowlist
AGENTS = {
    "claude": {"name": "Claude Code", "prompt": [], "model": ("args", ["--model"]), "switch": "/model {model}",
               "resume": "claude --resume", "processes": ["claude"],
               "models": "a model Claude Code accepts (opus, sonnet, haiku, fable, or a full id)",
               "own_model": "Claude Code's own default (~/.claude/settings.json's \"model\", which a /model switch in any session rewrites)"},
    "opencode": {"name": "OpenCode", "prompt": ["--prompt"], "model": ("env", "OPENCODE_CONFIG_CONTENT", ["--standalone"]),
                 "switch": None, "picker": "/models", "resume": "opencode --continue", "processes": ["opencode", "opencode.exe"],
                 "models": "a model OpenCode accepts, provider/model (opencode models lists them, e.g. opencode/big-pickle)",
                 "own_model": "OpenCode's own default (~/.config/opencode/opencode.json's \"model\", else its last used)"},
    "agy": {"name": "Antigravity", "prompt": ["-i"], "model": ("args", ["--model"]), "switch": "/model {model}",
            "resume": "agy --continue", "processes": ["agy"],
            "models": "a model id Antigravity accepts (agy models lists them, e.g. gemini-4-neon-high)",
            "own_model": f"Antigravity's own default ({AGY_SETTINGS}'s \"model\", which /model rewrites)"},
    # Codex's /model opens a picker, so there is no switch by name.
    "codex": {"name": "Codex", "prompt": [], "model": ("args", ["--model"]), "switch": None, "picker": "/model",
              "resume": "codex resume --last", "processes": ["codex", "codex.exe"],
              "models": "a model Codex accepts (codex --model, e.g. gpt-5-codex)",
              "own_model": "Codex's own default (config.toml's \"model\" in CODEX_HOME, else ~/.codex)"},
}


# --- custom agents ----------------------------------------------------------------
# Any other agent, defined by its command line: "customAgents" in pack.json
# (shared) or config.json (this machine's own, which wins for the same kind),
# {"<kind>": {"command": [program, args...], ...}}. grove starts it in the
# worktree's herdr workspace like a built-in one. With "herdrKind" (one of
# herdr agent start's kinds, such as cursor, kiro or grok) herdr starts it and
# reports its state; without one grove runs the command in the pane, and the
# board shows no state for it. "acp" is the agent's Agent Client Protocol
# command, published in grove info for a client (the chat view) to drive it;
# grove itself never runs it. A broken entry is left out (grove info says why,
# and --agent naming it is refused with the reason); nothing else changes.
CUSTOM_AGENT_KEYS = {"name", "command", "prompt", "model", "herdrKind", "acp", "resume"}
CUSTOM_AGENT_SHAPE = ('{"command": [program, args...], "name", "prompt": [flags] or null, "model": [flags] or null, '
                      '"herdrKind", "acp": [program, args...], "resume"}')


def _argv(v) -> bool:
    return isinstance(v, list) and bool(v) and all(isinstance(x, str) and x.strip() for x in v)


def _flags(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)


def custom_agent(kind: str, d) -> dict:
    """A "customAgents" entry as an AGENTS spec, or ValueError saying what is wrong."""
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", kind):
        raise ValueError(f'its kind is lowercase letters, digits, - and _, starting with a letter (such as "kiro"), not {json.dumps(kind)}')
    if kind in AGENTS:
        raise ValueError(f"{kind} is an agent grove knows already; a custom one needs a name of its own")
    if not isinstance(d, dict):
        raise ValueError(f"it is {CUSTOM_AGENT_SHAPE}, not {json.dumps(d)}")
    extra = sorted(set(d) - CUSTOM_AGENT_KEYS)
    if extra:
        raise ValueError(f"it has {', '.join(extra)}, which grove does not know (it takes {', '.join(sorted(CUSTOM_AGENT_KEYS))})")
    command = d.get("command")
    if not _argv(command):
        raise ValueError(f'"command" is its program and arguments, a non-empty list of strings (such as ["{kind}"]), not {json.dumps(command)}')
    name = d.get("name", kind)
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f'"name" is its display name, a non-empty string, not {json.dumps(name)}')
    prompt = d.get("prompt", [])
    if prompt is not None and not _flags(prompt):
        raise ValueError(f'"prompt" is the flags before the start message ([] : the message is the last argument), or null for none, not {json.dumps(prompt)}')
    model = d.get("model")
    if model is not None and not _flags(model):
        raise ValueError(f'"model" is the flags before a model (such as ["--model"]), or null when it takes none, not {json.dumps(model)}')
    hk = d.get("herdrKind")
    if hk is not None and (not isinstance(hk, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", hk)):
        raise ValueError(f'"herdrKind" is one of herdr agent start\'s kinds (herdr agent start --help lists them), not {json.dumps(hk)}')
    acp = d.get("acp")
    if acp is not None and not _argv(acp):
        raise ValueError(f'"acp" is its Agent Client Protocol command, a non-empty list of strings, not {json.dumps(acp)}')
    resume = d.get("resume")
    if resume is not None and (not isinstance(resume, str) or not resume.strip()):
        raise ValueError(f'"resume" is the command that brings back a closed session, not {json.dumps(resume)}')
    name = name.strip()
    program = Path(command[0]).name
    return {"name": name, "prompt": prompt, "model": ("args", model) if model is not None else None,
            "switch": None, "picker": None, "resume": resume.strip() if resume else " ".join(command),
            "processes": list(dict.fromkeys([program, Path(program).stem])),
            "models": f"a model {name} accepts (passed as {' '.join(model)} <model>)" if model is not None else f"nothing: {name} takes no model from grove",
            "own_model": f"{name}'s own default",
            "custom": {"command": list(command), "herdrKind": hk, "acp": list(acp) if acp else None}}


def _custom_agents() -> tuple[dict, dict]:
    """({kind: spec}, {kind: what is wrong}) from pack.json's and config.json's
    "customAgents"; config.json's entry wins for a kind both define. Never
    raises: a broken entry, or a whole "customAgents" that is not an object,
    is a problem, and a config.json that cannot be read adds nothing here (the
    commands that read it say so, as before)."""
    specs, problems = {}, {}
    try:
        local = config_data().get("customAgents")
    except Fail:
        local = None
    for where, block in ((f"{PACK_DIR / PACK_JSON}", PACK.get("customAgents")), (str(CONFIG_PATH), local)):
        if block is None:
            continue
        if not isinstance(block, dict):
            problems["customAgents"] = f'{where}: "customAgents" is {{"<kind>": {CUSTOM_AGENT_SHAPE}}}, not {json.dumps(block)}.'
            continue
        for kind, d in block.items():
            try:
                specs[kind] = custom_agent(kind, d)
                problems.pop(kind, None)
            except ValueError as e:
                specs.pop(kind, None)
                problems[kind] = f'{where}: "customAgents"."{kind}": {e}.'
    return specs, problems


def agent_specs() -> dict:
    """Every agent grove can start: AGENTS, then the custom ones."""
    return {**AGENTS, **_custom_agents()[0]}


def custom_agent_problems() -> dict:
    """{kind: what is wrong} for the "customAgents" entries grove left out."""
    return _custom_agents()[1]


def herdr_start_kind(kind: str) -> str | None:
    """The kind herdr agent start is given for the agent: a built-in one's own,
    a custom one's "herdrKind", None when grove runs its command itself."""
    spec = agent_specs()[kind]
    return spec["custom"]["herdrKind"] if "custom" in spec else kind


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def codex_transcript(path: Path, newest: int = 300) -> Path | None:
    """The newest Codex session transcript started in the worktree:
    <CODEX_HOME>/sessions/YYYY/MM/DD/rollout-*.jsonl whose first line (its
    session_meta) has the worktree as its cwd, among the newest sessions.
    None when there is none, or it cannot be read."""
    root = os.path.realpath(path)
    try:
        files = sorted(codex_home().glob("sessions/*/*/*/rollout-*.jsonl"), key=lambda f: f.name, reverse=True)[:newest]
    except OSError:
        return None
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                first = json.loads(fh.readline() or "{}")
        except (OSError, ValueError):
            continue
        cwd = (first.get("payload") or {}).get("cwd") if isinstance(first, dict) else None
        if isinstance(cwd, str) and os.path.realpath(cwd) == root:
            return f
    return None


def codex_model(path: Path) -> str | None:
    """The model of the newest turn in the worktree's Codex transcript, None when it has none."""
    f = codex_transcript(path)
    if not f:
        return None
    try:
        with open(f, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 256 * 1024))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "turn_context":
            model = (row.get("payload") or {}).get("model")
            if isinstance(model, str) and model:
                return model
    return None


def agent_name_of(kind: str) -> str:
    """The product an agent kind is, for messages: "Claude Code", "OpenCode"."""
    specs = agent_specs()
    return specs[kind]["name"] if kind in specs else kind


def resume_hint(kind: str | None = None) -> str:
    """How a closed session of the agent grove starts comes back, for messages."""
    kind = kind or default_agent()
    spec = agent_specs().get(kind, AGENTS["claude"])
    return f"a{'n' if spec['name'][0] in 'AEIOU' else ''} {spec['name']} session resumes with '{spec['resume']}'"


def agy_worktree_git_dir(path: Path | None) -> str | None:
    """The shared git common directory of an ordinary git worktree when it
    resolves outside path, else None. Passed to agy as --add-dir so its
    sandbox can reach worktree git metadata without prompting on launch.
    Helper worktrees (GH-266 / PR #267) and review checkouts (review-PR<N>)
    stay fenced: write access to shared git data exposes hooks/config and
    nested-repo fsmonitor escapes."""
    if path is None:
        return None
    p = Path(path)

    def fenced(name: str) -> bool:
        return helper_folder(name) or bool(REVIEW_RE.match(name))

    if any(fenced(part) for part in p.parts) or not p.is_dir():
        return None
    root = os.path.realpath(p)
    if any(fenced(part) for part in Path(root).parts):
        return None
    raw = git_out("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=p)
    if not raw:
        return None
    common = os.path.realpath(p / raw)
    if not os.path.isdir(common) or _inside(common, root):
        return None
    return common


def _has_add_dir(args: list[str], directory: str, cwd: Path | None = None) -> bool:
    """Whether args already pass --add-dir for directory (two tokens or --add-dir=...)."""
    want = os.path.normcase(os.path.realpath(directory))
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break
        val = None
        if arg == "--add-dir" and i + 1 < len(args):
            val = args[i + 1]
            i += 2
        elif arg.startswith("--add-dir="):
            val = arg[len("--add-dir="):]
            i += 1
        else:
            i += 1
            continue
        if val:
            resolved = os.path.realpath((cwd / val) if cwd is not None else val)
            if os.path.normcase(resolved) == want:
                return True
    return False


def agent_command(kind: str, model: str | None, prompt: str | None, mode: str | None = None,
                  resume: list[str] | None = None, path: Path | None = None) -> tuple[list[str], list[str]]:
    """(the agent's arguments after herdr agent start's --, the workspace's
    KEY=VALUE environment) that start kind on model in permission mode (MODES)
    with prompt, resuming its last session with resume's arguments when given.
    When path is an ordinary git worktree (not a helper or review checkout)
    whose git common dir resolves outside path, Antigravity (agy) gets
    --add-dir <git-common-dir>."""
    spec = agent_specs()[kind]
    args, env, config = list(resume or []), [], {}
    how = spec["model"]
    if model:
        if how is None:
            note(f"  {spec['name']} takes no model from grove: it starts on {spec['own_model']}, not {model}.")
        elif how[0] == "env":
            config["model"] = model
        else:
            args += [*how[1], model]
    if mode and "custom" in spec:
        note(f"  {spec['name']} has no permission mode grove can set: it starts in its own ({mode} not applied).")
    elif mode:
        margs, mconfig, menv = mode_settings(kind, mode)
        args += margs
        config.update(mconfig)
        env += [f"{k}={v}" for k, v in menv.items()]
    if config:  # only OpenCode takes its settings as JSON in the environment
        env.insert(0, f"{how[1]}={json.dumps(config)}")
        args += [f for f in how[2] if f not in args]
    if path is not None and herdr_start_kind(kind) == "agy":
        if git_dir := agy_worktree_git_dir(path):
            existing = [*spec["custom"]["command"][1:], *args] if "custom" in spec else args
            if not _has_add_dir(existing, git_dir, cwd=Path(path)):
                args += ["--add-dir", git_dir]
    if prompt:
        if spec["prompt"] is None:
            note(f"  {spec['name']} takes no start message on its command line: give it the brief yourself.")
        else:
            args += [*spec["prompt"], prompt]
    return args, env


# --- permission modes ---------------------------------------------------------
# One set of modes for every agent, safest first, each mapped to the agent's own
# settings (mode_settings); an agent with no setting for a mode gets the nearest
# safer one it has (native_mode). A repo's policy "agentMode" is what its agents
# start in; grove mode switches a running one, and the mode last set is recorded
# beside the agent kind (grove-mode in the worktree's git folder).
MODES = ("ask", "edits", "auto", "full")
MODE_HELP = ("ask (asks before edits and commands), edits (edits files without asking, asks before commands), "
             "auto (acts without asking, holding back what looks risky), full (asks nothing)")
# Each agent's own setting for each mode; a mode missing is one it has none for.
#   claude:   its --permission-mode (ask: "manual", "default" before Claude Code named it so)
#   opencode: its TUI's session.permissions (prompt or autoaccept, in OPENCODE_CLI_CONFIG_CONTENT)
#             and the server's permission rules (in OPENCODE_CONFIG_CONTENT)
#   agy:      its --mode, or --dangerously-skip-permissions; ask is no flag
#   codex:    its --sandbox and --ask-for-approval: ask is read-only (every edit and
#             command asks), edits is workspace-write (edits freely, asks to go beyond
#             the sandbox), auto is --approve-for-me (its automatic review of requests),
#             full is --dangerously-bypass-approvals-and-sandbox
NATIVE_MODES = {
    "claude": {"ask": "default", "edits": "acceptEdits", "auto": "auto", "full": "bypassPermissions"},
    "opencode": {"ask": "prompt", "edits": "prompt", "auto": "autoaccept", "full": "autoaccept"},
    "agy": {"ask": "", "edits": "accept-edits", "auto": "auto", "full": "skip-permissions"},
    "codex": {"ask": "read-only", "edits": "workspace-write", "auto": "approve-for-me", "full": "bypass"},
}
# Claude Code's permission modes as grove names them; plan and dontAsk have no grove mode.
CLAUDE_MODES = {"default": "ask", "manual": "ask", "acceptEdits": "edits", "auto": "auto", "bypassPermissions": "full"}
# OpenCode has no judge of risk: its auto auto-accepts everything but these commands, denied.
OPENCODE_RISKY = ("git push --force*", "git push -f*", "git reset --hard*", "git clean -f*", "rm -rf *", "sudo *")


def check_mode(value: str, where: str) -> str:
    v = (value or "").strip().lower()
    if v not in MODES:
        raise Fail(f"{where}: a permission mode is one of {', '.join(MODES)}, not {json.dumps(value)}. {MODE_HELP}.")
    return v


def native_mode(kind: str, mode: str) -> tuple[str, str]:
    """(the agent's own setting, the grove mode it is) for mode: mode's own, else
    the nearest safer mode the agent has."""
    own = NATIVE_MODES.get(kind, {})
    for m in reversed(MODES[:MODES.index(mode) + 1]):
        if m in own:
            return own[m], m
    raise Fail(f"{agent_name_of(kind)} has no permission mode grove can set.")


_claude_ask: str | None = None


def claude_ask_mode() -> str:
    """Claude Code's name for its asking mode: "manual" where its --help lists it, else "default"."""
    global _claude_ask
    if _claude_ask is None:
        try:
            r = subprocess.run(["claude", "--help"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
            _claude_ask = "manual" if b'"manual"' in r.stdout else "default"
        except (OSError, subprocess.TimeoutExpired):
            _claude_ask = "default"
    return _claude_ask


def mode_settings(kind: str, mode: str) -> tuple[list[str], dict, dict]:
    """(command-line arguments, settings for the agent's JSON config, extra
    environment) that start kind in mode."""
    native, mode = native_mode(kind, mode)
    if kind == "claude":
        return ["--permission-mode", claude_ask_mode() if native == "default" else native], {}, {}
    if kind == "opencode":
        bash = ({"*": "ask"} if mode in ("ask", "edits") else
                {"*": "allow", **{p: "deny" for p in OPENCODE_RISKY}} if mode == "auto" else {"*": "allow"})
        rules = {"edit": "ask" if mode == "ask" else "allow", "bash": bash,
                 "webfetch": "ask" if mode in ("ask", "edits") else "allow"}
        return [], {"permission": rules}, {"OPENCODE_CLI_CONFIG_CONTENT": json.dumps({"session": {"permissions": native}})}
    if kind == "agy":
        return ([] if not native else ["--dangerously-skip-permissions"] if native == "skip-permissions"
                else ["--mode", native]), {}, {}
    if kind == "codex":
        return {"read-only": ["-s", "read-only", "-a", "on-request"],
                "workspace-write": ["-s", "workspace-write", "-a", "on-request"],
                "approve-for-me": ["--approve-for-me"],
                "bypass": ["--dangerously-bypass-approvals-and-sandbox"]}[native], {}, {}
    return [], {}, {}


def mode_record(path: Path) -> Path | None:
    """grove-mode in the worktree's own git folder, beside grove-agent: found
    from its .git file without running git (the board asks for every row)."""
    dot = path / ".git"
    try:
        if dot.is_dir():
            return dot / "grove-mode"
        line = dot.read_text(encoding="utf-8").strip() if dot.is_file() else ""
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = Path(line[len("gitdir:"):].strip())
    return (gitdir if gitdir.is_absolute() else path / gitdir) / "grove-mode"


def recorded_mode(path: Path) -> str | None:
    """The permission mode grove last started or switched the worktree's agent to."""
    f = mode_record(path)
    try:
        mode = f.read_text(encoding="utf-8").strip() if f and f.is_file() else ""
    except OSError:
        return None
    return mode if mode in MODES else None


def record_mode(path: Path, mode: str | None) -> None:
    f = mode_record(path)
    try:
        if f and mode:
            f.write_text(mode + "\n", encoding="utf-8")
        elif f and f.is_file():
            f.unlink()
    except OSError as e:
        warn(f"could not record {path}'s permission mode ({mode}): {e}")


def policy_mode(repo: str) -> str | None:
    """The repo's policy "agentMode", read with no side effects: no repo list
    seeded, no warning, no failure. herdr_open asks on every start, including
    in commands that never read the repo list before (grove open), and those
    must behave as they did. repos.local.json's entry wins over repos.json's,
    then config.json's old entries; a value that is not a mode is none."""
    for path in (REPOS_LOCAL_PATH, REPOS_PATH, CONFIG_PATH):
        try:
            items = read_json(path).get("repos") if path.is_file() else None
        except Exception:  # noqa: BLE001 - unreadable: no mode from it, as if absent
            items = None
        for e in items if isinstance(items, list) else []:
            if isinstance(e, dict) and str(e.get("name", "")).lower() == repo.lower() and "agentMode" in e:
                return e["agentMode"] if e["agentMode"] in MODES else None
    return None


def worktree_mode(repo: str, path: Path, asked: str | None = None) -> str | None:
    """The permission mode to start the worktree's agent in: --mode, else the
    one grove set there last, else the repo's policy, else None (the agent's own default)."""
    if asked:
        return check_mode(asked, "--mode")
    return recorded_mode(path) or policy_mode(repo)


def herdr_screen(pane_id: str, lines: int = 12) -> str:
    """The last lines a pane shows, as text."""
    try:
        r = subprocess.run([herdr_cli() or "herdr", "pane", "read", pane_id, "--lines", str(lines)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise HerdrError("cli", str(e)) from e
    if r.returncode:
        raise HerdrError("cli", r.stderr.decode("utf-8", "replace").strip() or f"exit {r.returncode}")
    return r.stdout.decode("utf-8", "replace")


# What Claude Code's footer says in each of its modes; none of them is its asking mode.
CLAUDE_FOOTER = (("bypassPermissions", "bypass permissions on"), ("acceptEdits", "accept edits on"),
                 ("plan", "plan mode on"), ("auto", "auto mode on"), ("dontAsk", "don't ask mode on"),
                 ("default", "manual mode on"))


def claude_screen_mode(screen: str) -> str:
    """Claude Code's permission mode from the footer of its screen: "default" when it shows none."""
    tail = "\n".join([ln for ln in screen.splitlines() if ln.strip()][-3:]).lower()
    return next((mode for mode, text in CLAUDE_FOOTER if text in tail), "default")


def claude_cycle(pane_id: str, want: str, tries: int = 6) -> bool:
    """Shift+Tab into a running claude until its footer shows want (a Claude
    Code mode). False, back in the mode it was in, when its cycle has no want
    (bypassPermissions is in it only for a claude started allowing it)."""
    def now() -> str:
        return claude_screen_mode(herdr_screen(pane_id))

    def press(before: str) -> str:
        herdr("pane", "send-keys", pane_id, "shift+tab")
        for _ in range(20):
            time.sleep(0.15)
            after = now()
            if after != before:
                return after
        return before

    start = cur = now()
    if CLAUDE_MODES.get(cur, cur) == CLAUDE_MODES.get(want, want):
        return True
    for _ in range(tries):
        cur = press(cur)
        if CLAUDE_MODES.get(cur, cur) == CLAUDE_MODES.get(want, want):
            return True
        if cur == start:
            return False
    for _ in range(tries):  # not found: back where it was
        if cur == start:
            return False
        cur = press(cur)
    if cur != start:
        raise Fail(f"Shift+Tab could not put the claude in {pane_id} back in {start} (it shows {cur}): set it there.")
    return False


def pane_runs_agent(pane_id: str, kind: str) -> bool:
    info = herdr("pane", "process-info", "--pane", pane_id)["process_info"]
    names = set(agent_specs()[kind]["processes"])
    return any(f.get("name") in names or Path((f.get("argv") or [""])[0]).name in names
               for f in info.get("foreground_processes", []))


def pane_env(pane_id: str, var: str) -> str | None:
    """var in the environment of the pane's shell (Linux: /proc), None when unreadable."""
    try:
        pid = herdr("pane", "process-info", "--pane", pane_id)["process_info"].get("shell_pid")
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except (HerdrError, OSError, TypeError):
        return None
    for item in raw.split(b"\0"):
        k, _, v = item.partition(b"=")
        if k.decode("utf-8", "replace") == var:
            return v.decode("utf-8", "replace")
    return None


# Starting an agent again in its pane exports its settings in the pane's shell
# (POSIX export) and reads the shell's environment from /proc: not on Windows.
ON_WINDOWS = os.name == "nt"


def restart_refused(kind: str, where: str, repo: str, folder: str, mode: str) -> Fail:
    """Why a switch that needs the agent started again is refused on Windows, nothing having changed."""
    return Fail(f"Switching the {kind} in {where} to {mode} needs it started again in its pane, which grove does not do "
                f"on Windows: nothing was changed. Switch it there yourself, or close its workspace (grove close {repo} {folder}) "
                f"and grove open {repo} {folder} --mode {mode}, which starts it in {mode}.")


# --- AI subscription accounts -----------------------------------------------------
# config.json's "accounts" runs some repos' agents on another subscription, at the
# same time as the rest: {"accounts": {"org": {"agent": "agy", "isolate": "agy-state"},
# "default": {}}, "accountFor": {"scopes": {"work": "org"}, "repos": {"<repo>": "org"}}}.
# A repo's own entry wins over its scope's, as in "identities"; a repo with none uses
# "default" (today's behaviour). Each agent is kept apart its own way (ISOLATIONS).
# "command" (needs "agent"): the program that stands for that agent on this account, a gateway or wrapper
# of the person's own: grove puts a start script named like the agent first on the workspace's PATH,
# which runs the command, never the agent itself (command_shim). Without it nothing changes.
# Without "accounts" nothing here does anything.

ACCOUNT_KEYS = ("agent", "isolate", "dir", "env", "login", "command", "state")
# isolate: how the account's agent is kept apart from the others.
#   claude-config: its own CLAUDE_CONFIG_DIR (sign-in, history, memory), linked to the shared rules
#   agy-state:     Antigravity's state folder bound over ~/.gemini/antigravity-cli under bwrap, no D-Bus (Linux)
#   env:           per-workspace environment from "env" (secrets broker names), no folder
ISOLATIONS = {"claude-config": "claude", "agy-state": "agy", "env": None}
# What a Claude Code account folder shares with ~/.claude: the rules are the same on every account.
CLAUDE_SHARED = ("CLAUDE.md", "skills", "hooks", "commands", "agents", "settings.json")
# The default way to sign in, by agent: its arguments (an account's "login" replaces them).
LOGIN_ARGS = {"claude": ["auth", "login"], "agy": []}


def accounts_config() -> dict:
    """config.json's "accounts" and "accountFor", checked: {} when there is no
    "accounts", else {"accounts": {name: {...}}, "scopes": {...}, "repos": {...}}."""
    data = config_data()
    raw = data.get("accounts")
    if raw is None:
        return {}
    where = f'{CONFIG_PATH}: "accounts"'
    if not isinstance(raw, dict):
        raise Fail(f'{where} is an object of account name to its settings: {{"org": {{"agent": "agy", "isolate": "agy-state"}}, "default": {{}}}}.')
    accounts: dict = {}
    for name, v in raw.items():
        if not isinstance(v, dict):
            raise Fail(f'{where}, "{name}": an object, {{}} for the default sign-in.')
        if bad := [k for k in v if k not in ACCOUNT_KEYS]:
            raise Fail(f'{where}, "{name}": "{bad[0]}" is not a setting ({", ".join(ACCOUNT_KEYS)}).')
        acct = dict(v)
        if "agent" in acct:
            acct["agent"] = check_agent(acct["agent"], f'{where}, "{name}": "agent"') if isinstance(acct["agent"], str) else \
                check_agent("", f'{where}, "{name}": "agent"')
        if "isolate" in acct and acct["isolate"] not in ISOLATIONS:
            raise Fail(f'{where}, "{name}": "isolate" is one of {", ".join(ISOLATIONS)}, not {json.dumps(acct["isolate"])}.')
        if "command" in acct:
            acct["command"] = check_command(acct["command"], f'{where}, "{name}": "command"')
            if name == "default":
                raise Fail(f'{where}, "default": no "command": it is the sign-in of every repo with no account of its own, which a command would take over. Give the command its own account.')
            if "agent" not in acct or acct["agent"] not in AGENTS:
                raise Fail(f'{where}, "{name}": "command" needs "agent", the one it stands for ({", ".join(AGENTS)}): grove starts the command whenever that agent starts.')
            if "login" in acct:
                raise Fail(f'{where}, "{name}": "login" is for the sign-in grove runs; with a "command" the command signs in itself.')
        if "state" in acct:
            st = acct["state"]
            if "command" not in acct:
                raise Fail(f'{where}, "{name}": "state" goes with "command" (an isolated account has its own folder already).')
            st = os.path.expanduser(st) if isinstance(st, str) and (st == "~" or st.startswith("~/")) else st
            if acct.get("agent") not in ("claude", "agy") or acct.get("isolate") in ("agy-state", "claude-config"):
                raise Fail(f'{where}, "{name}": "state" is for a command of Claude Code or Antigravity that keeps its own folder, '
                           'and not with "isolate": "agy-state" or "claude-config" (those name the folder themselves).')
            if not isinstance(st, str) or not os.path.isabs(st):
                raise Fail(f'{where}, "{name}": "state" is the absolute folder (~ allowed) that takes the place of the agent\'s own: '
                           "~/.gemini/antigravity-cli for Antigravity, CLAUDE_CONFIG_DIR for Claude Code.")
            acct["state"] = st
        if "dir" in acct and (not isinstance(acct["dir"], str) or not Path(acct["dir"]).is_absolute()):
            raise Fail(f'{where}, "{name}": "dir" is an absolute folder path.')
        if "login" in acct and not (isinstance(acct["login"], list) and all(isinstance(x, str) for x in acct["login"])):
            raise Fail(f'{where}, "{name}": "login" is a list of arguments for the agent\'s sign-in.')
        env = acct.get("env")
        if env is not None:
            if not isinstance(env, dict) or not all(isinstance(s, dict) and isinstance(s.get("secret"), str) and s["secret"].strip()
                                                    for s in env.values()):
                raise Fail(f'{where}, "{name}": "env" maps a variable to {{"secret": "<name>"}}: the value comes from grove secret, never from config.json.')
        if acct.get("isolate") == "env" and not env:
            raise Fail(f'{where}, "{name}": "isolate": "env" needs an "env".')
        if env and "isolate" in acct and acct["isolate"] != "env":
            raise Fail(f'{where}, "{name}": "env" goes with "isolate": "env".')
        if acct.get("command") and acct.get("isolate") in ISOLATIONS and ISOLATIONS[acct["isolate"]] not in (None, acct["agent"]):
            raise Fail(f'{where}, "{name}": "isolate": "{acct["isolate"]}" keeps {agent_name_of(ISOLATIONS[acct["isolate"]])} apart, not {agent_name_of(acct["agent"])}.')
        accounts[name] = acct
    wherefor = f'{CONFIG_PATH}: "accountFor"'
    pick = data.get("accountFor") or {}
    if not isinstance(pick, dict) or bad_keys(pick, ("scopes", "repos")):
        raise Fail(f'{wherefor} is {{"scopes": {{"work": "org"}}, "repos": {{"<repo>": "org"}}}}.')
    out = {"accounts": accounts, "scopes": {}, "repos": {}}
    for part in ("scopes", "repos"):
        m = pick.get(part) or {}
        if not isinstance(m, dict):
            raise Fail(f'{wherefor}, "{part}" is an object of {part[:-1]} to account name.')
        for k, name in m.items():
            if name not in accounts and name != "default":
                raise Fail(f'{wherefor}, "{part}", "{k}": no account "{name}" in "accounts" ({", ".join(accounts) or "none"}).')
            out[part][k.lower() if part == "repos" else k] = name
    return out


def check_command(raw, where: str) -> list[str]:
    """A "command" as the list of words to run: a string is the one program (a name on PATH or an
    absolute path, spaces and all), a list its arguments after it. No shell reads either: nothing is
    expanded but a leading ~ (the program's, or an argument's ~/). Raises Fail naming where."""
    shape = (f'{where} is the program to run, "agy-gateway" or "~/bin/agy-gateway", or a list with its arguments, '
             '["agy-gateway", "--profile", "work"]: grove runs it as it is, with no shell, and keeps no key in it (the command holds its own).')
    if isinstance(raw, str):
        words = [raw]
        if raw.strip() and re.search(r"\s", raw.strip()) and "/" not in raw:
            raise Fail(f'{where}: "{raw}" is one program name with a space in it. Arguments go in a list: ["{raw.split()[0]}", ...].')
    elif isinstance(raw, list) and raw and all(isinstance(x, str) for x in raw):
        words = list(raw)
    else:
        raise Fail(shape)
    if not words[0].strip() or any(re.search(r"[\0\r\n]", w) for w in words):
        raise Fail(f"{where} names no program, or has a line break in it. " + shape)
    words = [os.path.expanduser(w) if w.startswith("~/") or (i == 0 and w == "~") else w for i, w in enumerate(words)]
    prog = words[0]
    if ("/" in prog or "\\" in prog) and not os.path.isabs(prog):
        raise Fail(f'{where}: "{prog}" is neither a name on PATH nor an absolute path (a leading ~ counts): a relative one would mean another program from every folder.')
    return words


def command_program(acct: dict) -> list[str]:
    """The account's command with its program resolved to a file (a name is looked up on PATH, past every
    account's generated programs). Raises Fail, naming the account and what to do, when there is none."""
    prog, *args = acct["command"]
    found = prog if os.sep in prog or "/" in prog else real_program(prog)
    if not (found and os.path.isfile(found) and os.access(found, os.X_OK)):
        raise Fail(f"Account {acct['name']}: its command {Path(prog).name} was not found or is not executable"
                   + ("" if os.sep in prog or "/" in prog else " (it is not on PATH)") + ". No agent was started, and none uses another account.")
    return [found, *args]


def bad_keys(d: dict, allowed: tuple) -> list:
    return [k for k in d if k not in allowed]


def account_for(entry: dict, cfg: dict | None = None) -> dict | None:
    """The account a repo's agents run on: {"name", "from", **settings} (from:
    "repo <name>", "scope <scope>" or "default"), the repo's own over its scope's,
    else "default" (no isolation, today's behaviour). None when no "accounts" is configured."""
    cfg = accounts_config() if cfg is None else cfg
    if not cfg:
        return None
    name, why = None, "default"
    if (n := cfg["repos"].get(entry["name"].lower())):
        name, why = n, f"repo {entry['name']}"
    elif (n := cfg["scopes"].get(policy(entry)["scope"])):
        name, why = n, f"scope {policy(entry)['scope']}"
    name = name or "default"
    return {"name": name, "from": why, **cfg["accounts"].get(name, {})}


def account_isolation(acct: dict) -> str | None:
    """The isolation an account uses: its "isolate", else the one its agent needs, None for none."""
    if acct.get("isolate"):
        return acct["isolate"]
    if acct.get("env"):
        return "env"
    if acct["name"] == "default" or acct.get("command"):  # a command signs itself in: nothing is kept apart unless asked
        return None
    return {"claude": "claude-config", "agy": "agy-state"}.get(acct.get("agent") or default_agent())


def account_dir(acct: dict) -> Path:
    return Path(acct["dir"]) if acct.get("dir") else STATE_DIR / "accounts" / acct["name"]


def account_claude_dir(acct: dict) -> Path | None:
    """The CLAUDE_CONFIG_DIR of an account that has one (its isolation's, or the "state" a Claude Code command keeps its own in), else None."""
    if acct.get("state") and acct.get("agent") == "claude":
        return Path(acct["state"])
    return account_dir(acct) / "claude" if account_isolation(acct) == "claude-config" else None


def account_for_path(path: Path) -> dict | None:
    """The account of the repo a worktree belongs to (<dev>/<repo>/<folder>), None without accounts or a listed repo."""
    try:
        if not accounts_config():
            return None
        entry = find_repo(Path(path).resolve().parent.name)
    except (Fail, OSError):
        return None
    return account_for(entry) if entry else None


def claude_account_dir(entry: dict | None) -> Path | None:
    """The Claude Code folder of a repo's account, None for the launcher's own."""
    acct = account_for(entry) if entry else None
    return account_claude_dir(acct) if acct else None


def claude_home_for(path: Path | None = None) -> Path:
    """The Claude Code folder holding a worktree's sessions: its account's, else the launcher's (CLAUDE_CONFIG_DIR or ~/.claude)."""
    acct = account_for_path(path) if path else None
    return (acct and account_claude_dir(acct)) or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def claude_homes() -> list[Path]:
    """Every Claude Code folder sessions may live in: the launcher's, then each account's."""
    homes = [Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")]
    try:
        cfg = accounts_config()
        for name, a in (cfg.get("accounts") or {}).items():
            d = account_claude_dir({"name": name, **a})
            if d and d not in homes:
                homes.append(d)
    except Fail:
        return homes
    return homes


def link_shared_claude(acct: dict) -> list[str]:
    """Link an account's Claude Code folder to the shared global rules, skills,
    hooks and settings of ~/.claude, so every account follows the same ones. An
    entry that already exists in the account folder is left as it is. Returns what was linked."""
    home, shared = account_claude_dir(acct), Path.home() / ".claude"
    home.mkdir(parents=True, exist_ok=True)
    linked = []
    for name in CLAUDE_SHARED:
        src, dst = shared / name, home / name
        if src.exists() and not (dst.exists() or dst.is_symlink()):
            try:
                dst.symlink_to(src, target_is_directory=src.is_dir())
                linked.append(name)
            except OSError as e:
                warn(f"could not link {dst} to {src}: {e}")
    return linked


def agy_state(acct: dict) -> Path:
    return account_dir(acct) / "antigravity-cli"


def account_signed_in(acct: dict) -> tuple[bool, str]:
    """(signed in, what to do when not) for an account, read from files only: never a token's value."""
    iso = account_isolation(acct)
    login = f"grove account login {acct['name']}"
    if acct.get("command"):
        return True, ""  # the command's own business: grove reads no sign-in of it
    if iso == "claude-config":
        home = account_claude_dir(acct)
        if (home / ".credentials.json").is_file():
            return True, ""
        try:
            data = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("oauthAccount"):
                return True, ""
        except (OSError, ValueError):
            pass
        return False, f"it is not signed in: {login}"
    if iso == "agy-state":
        if (agy_state(acct) / "antigravity-oauth-token").is_file():
            return True, ""
        return False, f"it is not signed in: {login}"
    if iso == "env":
        return True, ""  # the secrets are fetched when the agent starts
    return True, ""


def isolation_refusal(acct: dict, kind: str) -> str | None:
    """Why an account cannot start this agent kind, or None."""
    if acct.get("command"):
        if kind != acct["agent"]:
            return (f"runs only {agent_name_of(acct['agent'])}, through its own command, not {agent_name_of(kind)}: "
                    f"start {agent_name_of(acct['agent'])}, or give the repo another account")
        if ON_WINDOWS or os.name == "nt":
            return "has a command, which needs a POSIX shell, and Windows has not"
    iso = account_isolation(acct)
    if iso is None:
        return None
    needs = ISOLATIONS[iso]
    if needs and kind != needs:
        return (f"it keeps {agent_name_of(needs)} apart ({iso}), not {agent_name_of(kind)}: "
                f"start {agent_name_of(needs)}, or give the repo another account")
    if iso == "agy-state":
        if not sys.platform.startswith("linux"):
            return "Antigravity's isolation needs bwrap, which is Linux only"
        if not shutil.which("bwrap"):
            return "Antigravity's isolation needs bwrap, which is not installed"
    return None


def bwrap_argv(acct: dict, real: list[str]) -> list[str]:
    """The bwrap command that runs real (an Antigravity command) with the
    account's state folder over ~/.gemini/antigravity-cli and no D-Bus session
    bus, so its sign-in comes from the folder and never from the desktop keyring."""
    home = Path.home()
    argv = ["bwrap", "--dev-bind", "/", "/", "--bind", str(agy_state(acct)), str(home / ".gemini" / "antigravity-cli")]
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.exists(os.path.join(runtime, "bus")):
        argv += ["--ro-bind", "/dev/null", os.path.join(runtime, "bus")]
    return [*argv, "--unsetenv", "DBUS_SESSION_BUS_ADDRESS", "--chdir", os.getcwd(), "--", *real]


def account_bin_dirs() -> list[Path]:
    """Every account's folder of generated programs (<account>/bin), which a real program is never looked up in."""
    try:
        cfg = accounts_config()
    except Fail:
        return []
    return [account_dir({"name": n, **a}) / "bin" for n, a in (cfg.get("accounts") or {}).items()]


def real_program(name: str) -> str | None:
    """The program name resolves to on PATH, leaving out every account's generated ones: a
    shim of one account must never run another's."""
    skip = {os.path.normcase(os.path.abspath(d)) for d in account_bin_dirs()}
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if os.path.normcase(os.path.abspath(p)) not in skip)
    return shutil.which(name, path=path)


def write_shim(acct: dict, kind: str, prefix: list[str]) -> Path:
    """Write <account>/bin/<kind>, a script that runs the real program with prefix (a
    command, shell-quoted here) in front of it, and return its folder. Idempotent."""
    import shlex
    real = real_program(kind)
    if not real:
        raise Fail(f"Account {acct['name']}: {kind} is not installed (not on PATH).")
    bindir = account_dir(acct) / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    text = "\n".join(["#!/bin/sh", f"# grove account {acct['name']}: written by grove, rewritten at every start.",
                      f'exec {shlex.join(prefix)} -- {shlex.quote(real)} "$@"', ""])
    shim = bindir / kind
    if not shim.exists() or shim.read_text(encoding="utf-8") != text:
        shim.write_text(text, encoding="utf-8")
        shim.chmod(0o755)
    return bindir


def agy_shim(acct: dict) -> Path:
    """The shim folder that runs the real agy under bwrap in the account's isolation (herdr,
    resume and /model switches all run "agy", so they run inside it)."""
    state, gemini = agy_state(acct), Path.home() / ".gemini" / "antigravity-cli"
    state.mkdir(parents=True, exist_ok=True)
    gemini.mkdir(parents=True, exist_ok=True)  # the mount point
    prefix = ["bwrap", "--dev-bind", "/", "/", "--bind", str(state), str(gemini)]
    shim = account_dir(acct) / "bin" / "agy"
    import shlex
    real = real_program("agy")
    if not real:
        raise Fail(f"Account {acct['name']}: agy is not installed (not on PATH).")
    text = "\n".join([
        "#!/bin/sh", f"# grove account {acct['name']}: Antigravity with its own state folder and no desktop keyring.",
        'if [ -n "$XDG_RUNTIME_DIR" ] && [ -e "$XDG_RUNTIME_DIR/bus" ]; then',
        f'  exec {shlex.join(prefix)} --ro-bind /dev/null "$XDG_RUNTIME_DIR/bus" --unsetenv DBUS_SESSION_BUS_ADDRESS --chdir "$PWD" -- {shlex.quote(real)} "$@"',
        "fi",
        f'exec {shlex.join(prefix)} --unsetenv DBUS_SESSION_BUS_ADDRESS --chdir "$PWD" -- {shlex.quote(real)} "$@"', ""])
    shim.parent.mkdir(parents=True, exist_ok=True)
    if not shim.exists() or shim.read_text(encoding="utf-8") != text:
        shim.write_text(text, encoding="utf-8")
        shim.chmod(0o755)
    return shim.parent


def env_shim(acct: dict, kind: str) -> Path:
    """The shim folder whose program for kind asks the secrets broker for the account's variables as
    it starts and runs the real one with them in its own environment only: a value never goes on a
    command line (herdr's, a process listing) or into a message, and is not kept anywhere."""
    if os.name == "nt":
        raise Fail(f"Account {acct['name']}: an environment account needs a POSIX shell, which Windows has not.")
    prefix = [sys.executable, str(Path(__file__).resolve()), "secret", "run"]
    for var, src in acct["env"].items():
        prefix += ["--env", f"{var}={src['secret']}"]
    return write_shim(acct, kind, prefix)


def account_env_for_account(acct: dict | None, kind: str, subject: str) -> list[str]:
    """The KEY=VALUE environment for an explicit account dict and agent kind:
    [] when acct is None or has no isolation. Raises Fail naming subject when
    the account cannot start kind or is not signed in."""
    if not acct or (account_isolation(acct) is None and not acct.get("command")):
        return []
    refusal = isolation_refusal(acct, kind)
    if refusal:
        raise Fail(f"{subject}, but {refusal}.")
    iso = account_isolation(acct)
    if acct.get("command"):
        return command_env(acct, kind, subject)
    if iso == "env":  # no value is read here: the shim asks for them as the agent starts
        return script_env(env_shim(acct, kind))
    if iso == "claude-config":
        link_shared_claude(acct)
    signed, todo = account_signed_in(acct)
    if not signed:
        raise Fail(f"{subject}, and {todo}. No agent was started, and none uses another account.")
    if iso == "claude-config":
        return [f"CLAUDE_CONFIG_DIR={account_claude_dir(acct)}"]
    return script_env(agy_shim(acct))


# What mise and direnv keep in a shell's environment to put PATH back as it was. A pane inherits the herdr
# server's environment, which holds them when the server was started from a shell where either is active:
# the pane's shell then rebuilds PATH without the start script's folder. Empty is the same as unset to both.
SHELL_STATE = ("__MISE_ORIG_PATH", "__MISE_DIFF", "__MISE_SESSION", "__MISE_EXE",
               "DIRENV_DIFF", "DIRENV_DIR", "DIRENV_FILE", "DIRENV_WATCHES")


def script_env(bindir: Path) -> list[str]:
    """The environment of an account with a start script: its folder first on PATH, and mise's and direnv's
    state empty (the caller's own __MISE_* too, whatever else mise keeps there). The person's settings for
    either (MISE_*, DIRENV_CONFIG) are left as they are."""
    names = dict.fromkeys([*SHELL_STATE, *sorted(k for k in os.environ if k.startswith("__MISE_"))])
    return [f"PATH={bindir}{os.pathsep}{os.environ.get('PATH', '')}", *(f"{k}=" for k in names)]


def script_dir(env: list[str]) -> Path | None:
    """The start script's folder an account's environment puts first on PATH, None when it has none."""
    return next((Path(kv[5:].split(os.pathsep)[0]) for kv in env if kv.startswith("PATH=")), None)


def command_shim(acct: dict, kind: str) -> Path:
    """Write <account>/bin/<kind>: the start script that runs the account's command where the agent would
    start, and return its folder. It takes this account's folder and every other account's off PATH first, so a
    command that calls the agent by name (command agy "$@") finds the real one and never this script again;
    one that still ends up here is stopped (exit 97) rather than looping. Under the account's isolation, if it
    has one. Private to the person (0700): the command may hold what it needs. Rewritten only when it differs."""
    import shlex
    argv = command_program(acct)
    iso = account_isolation(acct)
    bindir = account_dir(acct) / "bin"
    skip = []
    for d in [*account_bin_dirs(), bindir]:
        for form in (os.path.abspath(d), os.path.realpath(d)):
            if form not in skip:
                skip.append(form)
    name = acct["name"]
    loop_note = (f"grove account {name}: its command ran {kind} and found grove's start script again, which would never end. "
                 f"The command must run the real {kind} (by name: grove leaves its own folders off PATH for it, or by its full path).")
    lines = ["#!/bin/sh", f"# grove account {name}: runs its command in place of {kind}. Written by grove, rewritten at every start.",
             f'if [ "${{GROVE_ACCOUNT_COMMAND:-}}" = {shlex.quote(name)} ]; then',
             f"  echo {shlex.quote(loop_note)} >&2",
             "  exit 97", "fi",
             f"GROVE_ACCOUNT_COMMAND={shlex.quote(name)}; export GROVE_ACCOUNT_COMMAND",
             "grove_path=; grove_ifs=$IFS; IFS=:", "for grove_d in $PATH; do", '  case "${grove_d%/}" in',
             f"    {'|'.join(shlex.quote(d) for d in skip)}) ;;", '    *) grove_path="${grove_path:+$grove_path:}$grove_d" ;;', "  esac", "done",
             "IFS=$grove_ifs; PATH=$grove_path; export PATH; unset grove_path grove_ifs grove_d"]
    if iso == "env":
        prefix = [sys.executable, str(Path(__file__).resolve()), "secret", "run"]
        for var, src in acct["env"].items():
            prefix += ["--env", f"{var}={src['secret']}"]
        lines.append(f'exec {shlex.join(prefix)} -- {shlex.join(argv)} "$@"')
    elif iso == "agy-state":
        state, gemini = agy_state(acct), Path.home() / ".gemini" / "antigravity-cli"
        state.mkdir(parents=True, exist_ok=True)
        gemini.mkdir(parents=True, exist_ok=True)
        bw = shlex.join(["bwrap", "--dev-bind", "/", "/", "--bind", str(state), str(gemini)])
        lines += ['if [ -n "$XDG_RUNTIME_DIR" ] && [ -e "$XDG_RUNTIME_DIR/bus" ]; then',
                  f'  exec {bw} --ro-bind /dev/null "$XDG_RUNTIME_DIR/bus" --unsetenv DBUS_SESSION_BUS_ADDRESS --chdir "$PWD" -- {shlex.join(argv)} "$@"',
                  "fi", f'exec {bw} --unsetenv DBUS_SESSION_BUS_ADDRESS --chdir "$PWD" -- {shlex.join(argv)} "$@"']
    else:
        lines.append(f'exec {shlex.join(argv)} "$@"')
    text = "\n".join([*lines, ""])
    shim = bindir / kind
    bindir.mkdir(parents=True, exist_ok=True)
    if not shim.exists() or shim.read_text(encoding="utf-8") != text:
        shim.unlink(missing_ok=True)
        fd = os.open(shim, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    return bindir


SHIM_CHECK_TIMEOUT = 30  # seconds the person's shell has to answer which agent it would run


def option_alias(text: str, kind: str) -> bool:
    """True for the alias line `alias agy='agy --flag ...'` a shell prints: its first word is the agent's own
    name and only options follow, with nothing a shell would run or expand (; & | < > ( ) $ ` or a line break)."""
    import shlex
    m = re.fullmatch(r"alias " + re.escape(kind) + r"=(.*)", text.strip())
    if not m:
        return False
    try:
        (value,) = shlex.split(m.group(1))
        words = shlex.split(value)
    except ValueError:
        return False
    return (not re.search(r"[;&|<>()$`\n\r]", value) and words[:1] == [kind]
            and all(w.startswith("-") and len(w) > 1 for w in words[1:]))


def shim_wins(bindir: Path, kind: str, env: dict) -> str | None:
    """None when kind, typed in the person's own interactive shell (its startup files read, with env the
    workspace gets), runs the start script in bindir; else why not. Asked twice in one shell, between marker lines
    (whatever the startup files print is not an answer): what `command -v` says, and what it says once an alias and
    a function of that name are set aside, which is what PATH finds. The script must be that second answer; an
    alias that only adds options after the agent's own name still runs whatever PATH finds, so it is allowed.
    A function, another alias, a PATH entry that wins, a shell that does not answer: refused with the reason."""
    shell = os.environ.get("SHELL") or ""
    if not shell:
        try:
            import pwd
            shell = pwd.getpwuid(os.getuid()).pw_shell
        except (ImportError, KeyError, OSError):
            shell = ""
    shell = shell if shell and os.path.exists(shell) else shutil.which("sh") or "/bin/sh"
    name, tag = Path(shell).name, f"GROVE-ASK-{os.urandom(6).hex()}"
    if name not in ("bash", "zsh", "sh", "dash", "ksh", "mksh"):
        return (f"grove can only ask bash or zsh (and the POSIX shells) which {kind} they would run, and this shell is {name}: "
                f"without that answer the plain {kind} might run instead (set SHELL to one of them for grove)")
    script = ask_script(kind, tag)
    try:
        out = subprocess.run([shell, "-i", "-c", script], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=SHIM_CHECK_TIMEOUT).stdout
    except subprocess.TimeoutExpired:
        return (f"{name} did not say which {kind} it would run within {SHIM_CHECK_TIMEOUT} seconds "
                "(its startup files are slow, or wait for input)")
    except (OSError, subprocess.SubprocessError) as e:
        return f"{name} could not be asked which {kind} it would run ({e})"
    return shim_verdict(out, tag, name, bindir, kind)


def ask_script(kind: str, tag: str) -> str:
    """The POSIX commands that ask a shell which program kind is, between marker lines."""
    return (f"printf '\\n{tag}-1\\n'; command -v {kind}; printf '{tag}-2\\n'; unalias {kind} 2>/dev/null; "
            f"unset -f {kind} 2>/dev/null; command -v {kind}; printf '{tag}-3\\n'")


def shim_verdict(out: str, tag: str, name: str, bindir: Path, kind: str) -> str | None:
    """What the answer of ask_script (from the shell called name) means: None when kind runs the start script."""
    lines = [ln.strip() for ln in out.splitlines()]
    try:
        i1, i2, i3 = (lines.index(f"{tag}-{n}") for n in (1, 2, 3))
    except ValueError:
        return f"{name} did not answer which {kind} it would run (its startup files may have ended it or printed over the answer)"
    typed = next((ln for ln in reversed(lines[i1 + 1:i2]) if ln), "")
    found = next((ln for ln in reversed(lines[i2 + 1:i3]) if ln), "")
    want = str(bindir / kind)
    if not (found and os.path.isabs(found) and os.path.exists(found) and os.path.realpath(found) == os.path.realpath(want)):
        if found and os.path.isabs(found):
            return (f"{name} runs {found} when {kind} is typed, not grove's start script ({want}): a PATH line in its startup "
                    f"file puts {Path(found).parent} first. Put it after grove's folder, or leave that folder out of the line")
        return f"{name} resolves {kind} to {found or 'nothing'}, not grove's start script ({want})"
    if typed == found or option_alias(typed, kind):
        return None
    if typed.startswith("alias ") or "aliased" in typed:
        return (f"{name} has an alias for {kind} ({typed[:80]}), which runs before anything on PATH: only one that keeps "
                f"the name and adds options (alias {kind}='{kind} --flag') is allowed; remove it, or give it another name")
    return f"{name} has a function or command for {kind} ({typed[:80] or 'nothing'}) that runs before grove's start script"


def command_env(acct: dict, kind: str, subject: str) -> list[str]:
    """The workspace environment of an account with a command: its start script's folder first on PATH, and the
    config folder of a claude-config isolation. Raises Fail when the command is missing, or when the person's shell
    would run the plain agent instead of the script: no agent is started then, and none uses another account."""
    if ON_WINDOWS or os.name == "nt":
        raise Fail(f"{subject}, but an account with a command needs a POSIX shell, which Windows has not.")
    iso = account_isolation(acct)
    if iso == "claude-config":
        link_shared_claude(acct)
    bindir = command_shim(acct, kind)
    env = script_env(bindir)
    if iso == "claude-config":
        env.append(f"CLAUDE_CONFIG_DIR={account_claude_dir(acct)}")
    if why := shim_wins(bindir, kind, {**os.environ, **dict(kv.split("=", 1) for kv in env)}):
        raise Fail(f"{subject}, but {why}. No agent was started (it would have run without the command), and none uses another account.")
    return env


def pane_shell(pane_id: str) -> str:
    """The name of the program a pane's shell runs; the person's SHELL when the process cannot be read."""
    name = ""
    try:
        pid = herdr("pane", "process-info", "--pane", pane_id)["process_info"]["shell_pid"]
        try:
            name = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
        except OSError:
            import psutil
            name = psutil.Process(pid).name()
    except Exception:  # noqa: BLE001 - no psutil, gone, or not ours to read
        pass
    return name or Path(os.environ.get("SHELL") or "sh").name


def fish_adds_options(text: str, kind: str) -> bool:
    """True for what `functions agy` prints for an alias that only adds options: one line, the agent's own name,
    options, then $argv."""
    body = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    return (len(body) == 3 and body[0].startswith(f"function {kind}") and body[2] == "end"
            and bool(re.fullmatch(rf"(command )?{re.escape(kind)}( -[^\s;&|<>()$`]+)* \$argv;?", body[1])))


class PaneSlow(str):
    """Why a pane was not asked in time: it may pass."""


def pane_shim_check(pane_id: str, bindir: Path, kind: str) -> str | None:
    """shim_wins, asked in the pane itself, after its startup files and prompt hooks and before anything is
    started there: None when kind typed in it runs the start script in bindir, else why not. The answer
    comes back through a file; the pane only sources the question, so nothing in its shell changes."""
    shell, tag = pane_shell(pane_id), f"GROVE-ASK-{os.urandom(6).hex()}"
    folder = STATE_DIR / "pane-checks"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    ask, answer = folder / f"{tag}.sh", folder / f"{tag}.out"
    import shlex
    if shell == "fish":
        ask.write_text(f"begin; printf '{tag}-1\\n'; if functions -q {kind}; functions {kind}; end; printf '{tag}-2\\n'; "
                       f"command -v {kind}; printf '{tag}-3\\n'; end > {shlex.quote(str(answer))}\n", encoding="utf-8")
        line = f"source {shlex.quote(str(ask))}"
    elif shell in ("nu", "elvish", "xonsh", "pwsh", "tcsh", "csh"):
        return f"grove cannot ask the pane's shell, {shell}, which {kind} it would run"
    else:  # a subshell: unalias and unset must not reach the pane's own shell
        ask.write_text(f"{{ {ask_script(kind, tag)}; }} > {shlex.quote(str(answer))}\n", encoding="utf-8")
        line = f"(. {shlex.quote(str(ask))})"
    try:
        herdr("pane", "run", pane_id, line)
        deadline = time.monotonic() + SHIM_CHECK_TIMEOUT
        while True:
            out = answer.read_text(encoding="utf-8", errors="replace") if answer.exists() else ""
            if f"{tag}-3" in out:
                break
            if time.monotonic() >= deadline:
                return PaneSlow(f"the pane's shell ({shell}) did not say which {kind} it would run within {SHIM_CHECK_TIMEOUT} "
                                "seconds (its startup files are slow, wait for input, or started something else)")
            time.sleep(0.1)
    except HerdrError as e:
        return PaneSlow(f"the pane's shell could not be asked which {kind} it would run (herdr: {e})")
    finally:
        ask.unlink(missing_ok=True)
        answer.unlink(missing_ok=True)
    if shell != "fish":
        why = shim_verdict(out, tag, shell, bindir, kind)
    else:
        lines = out.splitlines()
        typed = "\n".join(lines[lines.index(f"{tag}-1") + 1:lines.index(f"{tag}-2")]).strip()
        found = next((ln.strip() for ln in reversed(lines[lines.index(f"{tag}-2") + 1:lines.index(f"{tag}-3")]) if ln.strip()), "")
        want = str(bindir / kind)
        if not (found and os.path.exists(found) and os.path.realpath(found) == os.path.realpath(want)):
            why = f"fish runs {found or 'nothing'} when {kind} is typed, not grove's start script ({want})"
        elif typed and not fish_adds_options(typed, kind):
            why = f"fish has a function for {kind} that runs before grove's start script"
        else:
            why = None
    return why and f"in the pane itself, {why}"


def pane_refusal(pane_id: str, env: list[str], kind: str) -> str | None:
    """Why no agent of kind (herdr's kind, the program typed) may start in the pane, for an account
    environment env: None when env has no start script, or the pane's shell would run it. A PaneSlow
    when the pane did not answer."""
    bindir = script_dir(env)
    if not bindir:
        return None
    if not (bindir / kind).is_file():
        why = f"the account has no start script for {kind} ({bindir / kind} is missing)"
    else:
        why = pane_shim_check(pane_id, bindir, kind)
    if not why:
        return None
    text = f"{why}. No agent was started (it would have run without the account), and none uses another account."
    return PaneSlow(text) if isinstance(why, PaneSlow) else text


def account_env(entry: dict, kind: str) -> list[str]:
    """The KEY=VALUE environment an agent of kind starts with on a repo's account:
    [] without "accounts" or on "default". Raises Fail, naming why and what to do,
    when the account cannot start the agent or is not signed in: never another
    account's sign-in instead. Creates the account's folders and links."""
    acct = account_for(entry)
    if not acct or (account_isolation(acct) is None and not acct.get("command")):
        return []
    return account_env_for_account(acct, kind, f"{entry['name']} runs on account {acct['name']} ({acct['from']})")


SWITCH_WARN_TIMEOUT = 3.0


def resolve_switch_account(entry: dict | None, to_kind: str, asked_account: str | None) -> tuple[dict | None, dict]:
    """Resolve the target account for `grove switch`: explicit --account, else
    the repo's configured account if compatible with to_kind, else default."""
    cfg = accounts_config()
    own = account_for(entry, cfg) if entry and cfg else None
    if own and own.get("command"):
        # A repo on an account with a command keeps to it: its work never goes out through another account, and
        # is never moved to an agent the command does not stand for (no fallback to "default").
        if asked_account is not None and asked_account.strip() != own["name"]:
            raise Fail(f"{entry['name']} is set to account {own['name']} ({own['from']}), whose command its agent runs through: "
                       f"nothing was moved, and its work does not go out through account {asked_account.strip()}. "
                       'Change "accountFor" first, if it should.')
        if asked_account is None:
            if refusal := isolation_refusal(own, to_kind):
                raise Fail(f"{entry['name']} is set to account {own['name']} ({own['from']}), which {refusal}: nothing was moved, "
                           "and its work does not go to another account.")
            return own, cfg
    if asked_account is not None:
        name = asked_account.strip()
        if name == "default":
            return {"name": "default", "from": "--account", **cfg.get("accounts", {}).get("default", {})}, cfg
        if not cfg:
            raise Fail(f'{CONFIG_PATH} has no "accounts": cannot use --account "{name}".')
        if name not in cfg["accounts"]:
            raise Fail(f'No account "{name}" in {CONFIG_PATH} ({", ".join(cfg["accounts"]) or "none"}).')
        return {"name": name, "from": "--account", **cfg["accounts"][name]}, cfg
    if not cfg:
        return None, {}
    if entry is None:
        return {"name": "default", "from": "default", **cfg["accounts"].get("default", {})}, cfg
    acct = account_for(entry, cfg)
    if acct and isolation_refusal(acct, to_kind) is None:
        return acct, cfg
    if acct:
        note(f"  account {acct['name']} is isolated for another agent; using default {agent_name_of(to_kind)} sign-in (pass --account to choose another).")
    return {"name": "default", "from": "default", **cfg["accounts"].get("default", {})}, cfg


def cross_scope_mismatch(entry: dict | None, acct: dict | None, cfg: dict) -> tuple[str, str] | None:
    """Return (repo_scope, acct_scope_desc) when switching entry onto acct crosses
    scopes and entry is not already exempted in accountFor.repos; else None."""
    if not entry or not acct or not cfg:
        return None
    target_name = acct["name"]
    if cfg["repos"].get(entry["name"].lower()) == target_name:
        return None
    repo_scope = policy(entry)["scope"]
    acct_scopes = [s for s, a in cfg["scopes"].items() if a == target_name]
    if acct_scopes and repo_scope not in acct_scopes:
        return repo_scope, ", ".join(acct_scopes)
    if target_name == "default" and (scoped := cfg["scopes"].get(repo_scope)) and scoped != "default":
        return repo_scope, f"default (repo scope {repo_scope} uses {scoped})"
    return None


def assign_repo_account(repo_name: str, acct_name: str) -> None:
    """Persist accountFor.repos[repo_name] = acct_name in config.json."""
    try:
        data = read_json(CONFIG_PATH) if CONFIG_PATH.exists() else {}
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    acct_for = data.setdefault("accountFor", {})
    if not isinstance(acct_for, dict):
        acct_for = {}
        data["accountFor"] = acct_for
    repos_map = acct_for.setdefault("repos", {})
    if not isinstance(repos_map, dict):
        repos_map = {}
        acct_for["repos"] = repos_map
    repos_map[repo_name] = acct_name
    write_config(CONFIG_PATH, data)


def _read_choice_timeout(timeout: float) -> str | None:
    """Read a single keypress or line from stdin with timeout seconds; None on timeout."""
    if timeout <= 0:
        return None
    if os.name == "nt":
        import msvcrt
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if msvcrt.kbhit():
                ch = msvcrt.getwch()
                return ch
            time.sleep(0.05)
        return None
    import select
    fd = None
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        fd = None
    if fd is not None and os.isatty(fd):
        import termios
        import tty
        old_attrs = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            ready, _, _ = select.select([fd], [], [], timeout)
            if not ready:
                return None
            return os.read(fd, 1).decode("utf-8", "replace")
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
    ready, _, _ = select.select([sys.stdin], [], [], timeout)
    if not ready:
        return None
    return sys.stdin.readline().strip()[:1]


def confirm_cross_scope(entry: dict, acct_name: str, repo_scope: str, acct_scope_desc: str,
                        *, yes: bool = False, timeout: float | None = None) -> str:
    """Warn on cross-scope account use without hard-blocking; offers to exempt/assign
    the repo in config.json's accountFor.repos. Returns 'proceed', 'exempt', or 'cancel'."""
    wait_s = SWITCH_WARN_TIMEOUT if timeout is None else timeout
    warn(f'{entry["name"]} is scoped "{repo_scope}", but account "{acct_name}" belongs to "{acct_scope_desc}".')
    if yes:
        note("  proceeding (--yes).")
        return "proceed"
    if not sys.stdin.isatty():
        note("  non-interactive terminal: proceeding automatically (use --yes to suppress wait).")
        return "proceed"
    print(f'  [Enter] continue now  [e] exempt/assign {entry["name"]} to "{acct_name}" in config.json (accountFor.repos)  [q] cancel')
    print(f"  Continuing in {wait_s:g}s... ", end="", flush=True)
    ch = _read_choice_timeout(wait_s)
    print()
    if ch is None or ch in ("", "\r", "\n", "y", "Y"):
        return "proceed"
    if ch.lower() == "e":
        assign_repo_account(entry["name"], acct_name)
        ok(f'  assigned {entry["name"]} to account "{acct_name}" in {CONFIG_PATH} (accountFor.repos).')
        return "exempt"
    if ch.lower() in ("q", "n", "\x03"):
        return "cancel"
    return "proceed"


def resume_unsafe(acct: dict | None, kind: str) -> str | None:
    """Why the newest conversation of a folder must not be continued for an agent on this account, else None.
    An account with a command that keeps no state folder of its own shares the agent's with the person's own
    account, so "--continue" could pick up a conversation of another: Claude Code alone is resumed by its
    recorded session id, which belongs to one conversation."""
    if not acct or not acct.get("command") or kind == "claude" or acct.get("state"):
        return None
    if account_isolation(acct) == "agy-state" and kind == "agy":
        return None
    return (f"account {acct['name']} has a command and no state folder of its own, so continuing the newest {agent_name_of(kind)} "
            f"conversation could continue another account's" + ('; "isolate": "agy-state" gives it one' if kind == "agy" else ""))


def restart_agent(path: Path, pane: dict, mode: str) -> None:
    """Quit the idle agent in pane (/exit) and start it again in the same pane
    in mode, continuing its session, on the model it ran. Never on Windows
    (cmd_mode refuses first; this refuses before touching the pane too)."""
    kind, pid = pane["agent"], pane["pane_id"]
    if ON_WINDOWS:
        raise restart_refused(kind, pane.get("workspace") or pid, path.parent.name, path.name, mode)
    own = account_for_path(path)   # None without "accounts": the pane is left as it is
    where = pane.get("workspace") or pid
    try:
        acct, held = restart_account(path, pane, mode, own) if own else (None, None)
    except Fail as e:
        raise Fail(f"The {kind} in {where} was not restarted: {e} Nothing was changed.") from None
    if why := resume_unsafe(acct, kind):
        raise Fail(f"The {kind} in {where} was not restarted ({why}): nothing was changed. Set {mode} in the session itself.")
    # The pane may have opened before the account had a start script, or been restored by herdr without the
    # workspace's environment: the account's goes on it again. A missing command, or an account that is not
    # signed in, refuses now, before the agent quits; so does a shell that would run the plain agent, for a command.
    account: list[str] = []
    try:
        if held:
            account = script_env(held)
        elif acct and acct.get("command"):
            account = account_env(find_repo(path.parent.name), kind)
        elif acct:
            account = account_env_for_account(acct, kind, f"{path.parent.name} restarting on account {acct['name']}")
    except Fail as e:
        raise Fail(f"The {kind} in {where} was not restarted: {e} Nothing was changed.") from None
    model, resume = None, ["--continue"]
    if kind == "claude":
        # A claude that has sent nothing has no transcript, so no session to continue: it starts afresh.
        sessions = tui_module("mode").Sessions(extra=claude_homes()[1:])
        resume = []
        if pane.get("session") and sessions.find(pane["session"]):
            resume = ["--resume", pane["session"]]
            found = sessions.read(pane["session"])
            model = found["id"] if found else None
    elif kind == "codex":
        resume = ["resume", "--last"]  # the newest session of this folder; its subcommand comes before the flags
    elif kind == "opencode":
        try:
            model = json.loads(pane_env(pid, AGENTS[kind]["model"][1]) or "{}").get("model")
        except (ValueError, AttributeError):
            model = None
    model = model or (default_model() if kind == default_agent() else None)
    herdr("pane", "send-text", pid, "/exit")
    herdr("pane", "send-keys", pid, "Enter")
    for i in range(60):
        time.sleep(0.25)
        if not pane_runs_agent(pid, kind):
            break
        if i == 6:  # OpenCode's command menu takes a second Enter
            herdr("pane", "send-keys", pid, "Enter")
    else:
        raise Fail(f"The {kind} in {pane['workspace'] or pid} did not quit on /exit: switch it there.")
    args, env = agent_command(kind, model, None, mode, resume, path=path)
    # Not the empty mise and direnv state a new pane opens with: here their hooks may be at work in the shell.
    env = [*(kv for kv in account if kv.split("=")[0] not in SHELL_STATE and not kv.startswith("__MISE_")), *env]
    import shlex
    for kv in env:  # the workspace's environment was set when it opened: these replace it in its shell
        k, _, v = kv.partition("=")
        herdr("pane", "send-text", pid, f"export {k}={shlex.quote(v)}")
        herdr("pane", "send-keys", pid, "Enter")
    if why := pane_refusal(pid, account, kind):
        import shlex
        raise Fail(f"The {kind} in {pane['workspace'] or pid} quit and was not started again: {why} "
                   f"Once that is put right, start it there: {kind} {shlex.join(args)}")
    taken = {a.get("name") for a in herdr("agent", "list")["agents"]}
    name = pane.get("name") if pane.get("name") and pane.get("name") not in taken else agent_name(path.name, taken)
    if acct:
        record_account(path, kind, acct["name"])
    try:
        herdr("agent", "start", name, "--kind", kind, "--pane", pid, "--", *args, timeout=60)
    except HerdrError as e:
        if e.code != "agent_not_ready":
            import shlex
            raise Fail(f"The {kind} in {pane['workspace'] or pid} quit but did not start again ({e}): "
                       f"start it there, {kind} {shlex.join(args)}") from None
        note(f"  {kind} started again (agent {name}) and is waiting at a prompt: answer it in {pane['workspace'] or pid}.")


def shell_line(argv: list[str]) -> str:
    """argv as one line for the pane's shell to run: POSIX quoting, or Windows' own on Windows."""
    if os.name == "nt":
        return subprocess.list2cmdline(argv)
    import shlex
    return shlex.join(argv)


def agent_record(path: Path) -> Path | None:
    """Where the worktree's agent kind is recorded: grove-agent in its own git
    folder (.git/worktrees/<name>), so it goes with the worktree."""
    gitdir = git_out("rev-parse", "--absolute-git-dir", cwd=path)
    return Path(gitdir) / "grove-agent" if gitdir else None


def recorded_agent(path: Path) -> str | None:
    """The agent kind grove last started in the worktree, when it is one this grove still offers."""
    f = agent_record(path)
    try:
        kind = f.read_text(encoding="utf-8").strip() if f and f.is_file() else ""
    except OSError:
        return None
    return kind if kind in agent_specs() and kind in offered_agents() else None


def account_record(path: Path) -> Path | None:
    """grove-account in the worktree's own git folder, beside grove-agent: the account its agent was last started on."""
    f = mode_record(path)
    return f.with_name("grove-account") if f else None


def record_account(path: Path, kind: str, name: str | None) -> None:
    """name: the account grove starts a kind agent on in the worktree; None (no "accounts") drops an old record."""
    f = account_record(path)
    try:
        if f and name:
            f.write_text(json.dumps({"account": name, "agent": kind}) + "\n", encoding="utf-8")
        elif f:
            f.unlink(missing_ok=True)
    except OSError as e:
        warn(f"could not record {path}'s account ({name}): {e}")


def recorded_account(path: Path, kind: str) -> str | None:
    """The account recorded for the worktree's kind agent, None without a record (an agent of another kind, started
    by hand say, is not the one recorded)."""
    f = account_record(path)
    try:
        data = json.loads(f.read_text(encoding="utf-8")) if f and f.is_file() else {}
    except (OSError, ValueError):
        return None
    return data.get("account") if isinstance(data, dict) and data.get("agent") == kind else None


@contextlib.contextmanager
def account_recorded(path: Path, kind: str, name: str | None, pane_id: str):
    """record_account around a switch's start in pane_id. A start that fails puts the old record back, so an old
    agent still running is not taken for one on the new account. An agent that runs all the same keeps the new
    one; when herdr cannot say, no record is left, and a restart refuses rather than guess."""
    f = account_record(path)
    old = f.read_text(encoding="utf-8") if f and f.is_file() else None
    record_account(path, kind, name)
    try:
        yield
    except BaseException:
        running = herdr_pane_runs_agent(pane_id)
        if f and running is not True:
            try:
                if running is False and old is not None:
                    f.write_text(old, encoding="utf-8")
                else:
                    f.unlink(missing_ok=True)
            except OSError as e:
                warn(f"could not put {path}'s account record back: {e}")
        raise


def restart_account(path: Path, pane: dict, mode: str, own: dict) -> tuple[dict | None, Path | None]:
    """Which account an agent restarted in pane is on, never guessed: (the account, None), or (the account, its
    start script's folder) when the pane's PATH is what says. (None, None): the repo is on no account of its
    own, and the pane is left as it is. own: the repo's account. Raises Fail when it cannot be told."""
    kind, repo = pane["agent"], path.parent.name
    if own.get("command"):   # its work goes through nothing else: switch and failover refuse to move it
        return own, None
    cfg = accounts_config()
    scripts = {account_dir({"name": n, **a}) / "bin": {"name": n, "from": "pane", **a} for n, a in cfg["accounts"].items()}
    held = Path((pane_env(pane["pane_id"], "PATH") or "").split(os.pathsep)[0])   # Linux only: unreadable elsewhere
    held = held if held in scripts and (held / kind).exists() else None
    if name := recorded_account(path, kind):
        if name != "default" and name not in cfg["accounts"]:
            raise Fail(f"it was started on account {name}, which {CONFIG_PATH} no longer has.")
        if held and held != account_dir({"name": name, **cfg["accounts"].get(name, {})}) / "bin":
            raise Fail(f"grove recorded account {name} for it, but its pane's PATH holds account {scripts[held]['name']}'s "
                       "start script.")
        return {"name": name, "from": "record", **cfg["accounts"].get(name, {})}, None
    if held:
        return scripts[held], held
    if own["name"] == "default" and account_isolation(own) is None:
        return None, None
    raise Fail(f"grove has no record of the account it was started on (an older grove started it, or it was started by "
               f"hand), and its pane does not show one, so a restart could move it to another account. Set {mode} in the "
               f"session itself; or end that session, grove close {repo} {path.name}, then grove open {repo} {path.name} "
               f"--mode {mode}, which starts it on the repo's account, {own['name']}.")


def worktree_agent(path: Path, asked: str | None = None) -> str:
    """The agent kind to start in the worktree: --agent, else the one grove
    started there before, else its repo's account's agent (config.json's
    "accounts"), else the default."""
    if asked:
        return check_agent(asked, "--agent")
    if recorded := recorded_agent(path):
        return recorded
    acct = account_for_path(path)
    return acct["agent"] if acct and acct.get("agent") else default_agent()


def record_agent(path: Path, kind: str) -> None:
    f = agent_record(path)
    try:
        if f:
            f.write_text(kind + "\n", encoding="utf-8")
    except OSError as e:
        warn(f"could not record {path}'s agent ({kind}): {e}")


def _update_json(cfg: Path, change) -> bool:
    """Read cfg (a JSON object, {} when missing), let change edit it in place
    (True when it changed something) and write it back atomically if so."""
    data = json.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
    if not isinstance(data, dict):
        raise ValueError("it is not a JSON object")
    if not change(data):
        return False
    cfg.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg.with_name(cfg.name + ".grove-tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    grove_fs.replace(tmp, cfg)
    return True


def account_state_dir(acct: dict, kind: str) -> Path | None:
    """The folder an account's agent keeps its state in when that is not the person's own: an account's
    "state" (a command that keeps its state where only its wrapper knows), else the folder of its isolation
    (agy-state, claude-config). None when it uses the person's own."""
    if acct.get("state"):
        return Path(acct["state"])
    iso = account_isolation(acct)
    if iso == "agy-state" and kind == "agy":
        return agy_state(acct)
    if iso == "claude-config" and kind == "claude":
        return account_claude_dir(acct)
    return None


def trust_for_account(path: Path, kind: str, acct: dict | None) -> None:
    """trust_folder for the worktree path, in the state folder of the agent's account when it has one of its
    own (the person's own folders are not what that agent reads). An account with a command and no known state
    folder gets no trust written anywhere, and is told once that the agent may ask. Never a parent folder."""
    if acct and acct.get("command") and not account_state_dir(acct, kind):
        if kind in ("claude", "agy", "codex"):
            warn_once(f"account {acct['name']}: its command keeps {agent_name_of(kind)}'s state where only it knows, so its "
                      f'worktrees are not pre-trusted and the agent may ask; name that folder in the account\'s "state" to have them trusted.')
        return
    st = account_state_dir(acct, kind) if acct else None
    if st is None:
        trust_folder(path, kind, account_claude_dir(acct) if acct else None)
    elif acct.get("state") and not st.is_dir():
        warn_once(f"account {acct['name']}: its \"state\" folder {st} does not exist yet, so {path} is not pre-trusted and the agent may ask.")
    elif kind == "claude":
        trust_folder(path, kind, st)
    else:
        trust_folder(path, kind, agy_dir=st)


def trust_folder(path: Path, kind: str = "claude", claude_dir: Path | None = None, agy_dir: Path | None = None) -> None:
    """Pre-trust a worktree for the agent grove starts there, so it starts
    without the folder trust prompt: Claude Code's .claude.json
    (hasTrustDialogAccepted; in CLAUDE_CONFIG_DIR when it is set, else the home
    folder), Antigravity's settings.json (trustedWorkspaces), Codex's
    config.toml (trust_level, codex_trust). claude_dir: the Claude Code folder of the
    worktree's account, instead of the launcher's.
    Best effort: a warning on failure, and a file that is unreadable is left alone."""
    def claude(data: dict) -> bool:
        entry = data.setdefault("projects", {}).setdefault(str(path), {})
        if entry.get("hasTrustDialogAccepted") is True:
            return False
        entry["hasTrustDialogAccepted"] = True
        return True

    def agy(data: dict) -> bool:
        trusted = data.setdefault("trustedWorkspaces", [])
        if not isinstance(trusted, list):
            raise ValueError('"trustedWorkspaces" is not a list')
        if str(path) in trusted:
            return False
        trusted.append(str(path))
        return True

    if kind == "claude":
        cfg, change = (claude_dir or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home())) / ".claude.json", claude
    elif kind == "agy":
        cfg, change = (agy_dir / "settings.json") if agy_dir else AGY_SETTINGS, agy
    elif kind == "codex":
        codex_trust(path)
        return
    else:
        return
    try:
        if _update_json(cfg, change):
            print(f"  trusted {path} for {agent_name_of(kind)}")
    except (OSError, ValueError) as e:
        warn(f"could not pre-trust {path} for {agent_name_of(kind)}: {e}")


def codex_trust(path: Path) -> None:
    """Pre-trust the worktree in Codex's config.toml (CODEX_HOME, else ~/.codex):
    a [projects."<path>"] table with trust_level = "trusted", appended. Only
    where that folder exists (Codex has run here), never where the path has a
    table already (trusted or not: the user's choice stands), and never in a
    file whose projects are written another way (projects = ..., or dotted
    keys), which a new table could break. Where Python reads TOML (3.11+), the
    new file is parsed first and left unwritten if it would not parse."""
    home = codex_home()
    cfg = home / "config.toml"
    if not home.is_dir():
        return
    try:
        text = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
        key = json.dumps(str(path), ensure_ascii=False)
        if re.search(r"^\s*\[\s*projects\s*\.\s*(" + re.escape(key) + "|" + re.escape("'" + str(path) + "'") + r")\s*\]", text, re.M):
            return
        if re.search(r"^\s*projects\s*(=|\.)", text, re.M):
            raise ValueError("its projects are not written as [projects.\"<path>\"] tables, so grove leaves it alone")
        new = text + ("" if not text or text.endswith("\n") else "\n") + f"\n[projects.{key}]\ntrust_level = \"trusted\"\n"
        try:
            import tomllib
        except ImportError:
            tomllib = None
        if tomllib:
            try:
                tomllib.loads(new)
            except tomllib.TOMLDecodeError as e:
                raise ValueError(f"it would not parse with the trust added ({e}), so grove leaves it alone")
        tmp = cfg.with_name(cfg.name + ".grove-tmp")
        tmp.write_text(new, encoding="utf-8")
        grove_fs.replace(tmp, cfg)
        print(f"  trusted {path} for Codex")
    except (OSError, ValueError) as e:
        warn(f"could not pre-trust {path} for Codex ({cfg}): {e}")


def herdr_open(repo: str, path: Path, step_label: str, focus: bool = False, model: str | None = None,
               prompt: str | None = None, agent: str | None = None, mode: str | None = None,
               profile: dict | None = None) -> bool:
    """Open a herdr workspace in the worktree and start its agent in it (focus:
    and switch to it): agent (--agent), else the kind grove started there
    before, else the default (worktree_agent); on model, else config.json's
    default model when the agent is the default one, else the agent's own; in
    permission mode (--mode), else the one set there last, else the repo's
    policy (worktree_mode); with prompt as its first message when given; with
    profile's safe workspace env defaults when given. False (with a warning) when herdr
    would not; the worktree itself is ready either way. A refused --agent
    raises Fail before anything opens."""
    label = herdr_label(repo, path.name)
    agent_kind = worktree_agent(path, agent)
    model = model or (default_model() if agent_kind == default_agent() else None)
    mode = worktree_mode(repo, path, mode)
    step(f"{step_label} herdr workspace \"{label}\", {agent_kind}" + (f" on {model}" if model else "")
         + (f", mode {mode}" if mode else "") + (f", profile {profile['name']}" if profile else ""))
    brief = wid = None
    launched = False  # the agent's command has been given to herdr: from then on it may be running
    try:
        existing = herdr_workspaces(label)
        if existing:
            if profile and profile.get("env"):
                dim(f"  profile {profile['name']} env defaults apply when opening a new workspace.")
            if focus:
                herdr("workspace", "focus", existing[0]["workspace_id"])
                print(f"  switched to workspace {existing[0]['workspace_id']}")
            else:
                note(f"  herdr workspace {existing[0]['workspace_id']} is already labelled \"{label}\"; left as it is.")
            return True
        entry = find_repo(repo) if accounts_config() else None  # no "accounts": the repo list is not read
        account = account_env(entry, agent_kind) if entry else []  # refuses an account that is not signed in
        trust_for_account(path, agent_kind, account_for(entry) if entry else None)
        if prompt and re.search(r"[\r\n]", prompt):  # herdr refuses a multi-line argument: the agent reads it from a private file
            brief = STATE_DIR / "briefs" / f"open-{repo}-{path.name}.md"
            for old in brief.parent.glob("open-*.md"):  # earlier ones, long read
                try:
                    if time.time() - old.stat().st_mtime > 86400:
                        old.unlink(missing_ok=True)
                except OSError:
                    pass
            write_private(brief, prompt.rstrip() + "\n")
            prompt = f"Read your prompt at {brief} and follow it."
        agent_args, agent_env = agent_command(agent_kind, model, prompt, mode, path=path)
        prof_env = profiles_module().profile_env_list(profile, [*account, *agent_env]) if profile else []
        agent_env = [*prof_env, *account, *agent_env]
        made = herdr("workspace", "create", "--cwd", str(path), "--label", label, *([] if focus else ["--no-focus"]),
                     *[x for kv in agent_env for x in ("--env", kv)])
        wid, pane = made["workspace"]["workspace_id"], made["root_pane"]["pane_id"]
        print(f"  opened workspace {wid}")
        if why := pane_refusal(pane, account, herdr_start_kind(agent_kind) or agent_kind):
            herdr_discard(wid, brief, why)
            raise Fail(f"{entry['name']} runs on account {account_for(entry)['name']}, but {why}")
        taken = {a.get("name") for a in herdr("agent", "list")["agents"]}
        name = agent_name(path.name, taken)
        record_agent(path, agent_kind)
        record_mode(path, mode)
        if profile:
            profiles_module().record_profile(grove_module(), path, profile["name"])
        record_account(path, agent_kind, account_for(entry)["name"] if entry else None)
        spec = agent_specs()[agent_kind]
        if "custom" in spec:
            command = spec["custom"]["command"]
            if not spec["custom"]["herdrKind"]:
                # herdr knows no such kind: the pane's shell runs it, and herdr reports no state for it.
                launched = True
                herdr("pane", "run", pane, shell_line([*command, *agent_args]))
                print(f"  {agent_kind} started there ({' '.join(command)}; herdr reports no state for it, so the board shows -)")
                if not focus:
                    print(f"  Switch to it in the herdr sidebar, or: herdr workspace focus {wid}")
                return True
            # herdr starts its kind's own program: the command's arguments go after it.
            agent_args = [*command[1:], *agent_args]
        launched = True
        since = time.time()
        try:
            herdr("agent", "start", name, "--kind", herdr_start_kind(agent_kind), "--pane", pane,
                  *(["--", *agent_args] if agent_args else []), timeout=60)
            print(f"  {agent_kind} started there (agent {name}" + (f", on {model}" if model else "") + ")")
            if herdr_start_kind(agent_kind) == "agy":
                agy_begin(pane, agent_args, since)
        except HerdrError as e:
            if e.code == "agent_not_ready":
                # In a folder it has not seen, the agent may wait at an interactive prompt.
                note(f"  {agent_kind} started (agent {name}) and is waiting at a prompt: answer it in workspace {wid}.")
            else:
                running = herdr_pane_runs_agent(pane)
                if running is None:
                    warn(f"herdr: {e}. It is unknown whether the prompt was sent (and whether the {agent_kind} started): "
                         f"look in workspace {wid} before trying again.")
                    return False
                if not running:
                    herdr_discard(wid, brief, f"herdr: {e}. The {agent_kind} did not start and the prompt was not sent")
                    return False
                note(f"  herdr: {e}, but the {agent_kind} did start (agent {name})" + (" with the prompt." if prompt else "."))
        if not focus:
            print(f"  Switch to it in the herdr sidebar, or: herdr workspace focus {wid}")
        return True
    except HerdrError as e:
        if launched and e.code == "cli":  # a timeout: the command may be running already
            warn(f"herdr: {e}. It is unknown whether the prompt was sent (and whether the {agent_kind} started)"
                 + (f": look in workspace {wid} before trying again." if wid else "."))
        elif wid:
            herdr_discard(wid, brief, f"herdr: {e}. Nothing was started and the prompt was not sent")
        else:
            if brief:
                brief.unlink(missing_ok=True)
            warn(f"herdr: {e}" + (". The prompt was not sent." if prompt else ""))
        return False


AGY_BEGIN_WAIT = 15.0  # after herdr has started it: one that runs its prompt shows it within a few seconds


def agy_prompt_seen(prompt: str, since: float) -> bool:
    """Whether a conversation written since then holds the prompt."""
    for root in agy_state_roots():
        for f in root.glob("brain/*/.system_generated/logs/transcript.jsonl"):
            try:
                if f.stat().st_mtime < since - 2:
                    continue
                with open(f, encoding="utf-8", errors="replace") as rows:
                    for line in rows:
                        row = json.loads(line)
                        if row.get("type") == "USER_INPUT" and prompt.strip() in str(row.get("content")):
                            return True
            except (OSError, ValueError, AttributeError):
                continue
    return False


def agy_begin(pane: str, args: list[str], since: float) -> None:
    """Antigravity sometimes drops the prompt it was started with (-i): it starts
    two conversations at once and sends the message to neither. Wait for a sign
    that it has one (herdr's session, or a conversation holding the prompt); with
    none, type the prompt, once, into its empty box. Never into a dialog, a turn
    or text someone typed, and nothing when herdr cannot say."""
    if "-i" not in args[:-1]:
        return
    prompt = args[args.index("-i") + 1]
    mm = sibling_module("grove_helper_msg")
    wait = float(os.environ.get("GROVE_AGY_BEGIN_WAIT") or AGY_BEGIN_WAIT)
    deadline = time.monotonic() + wait
    try:
        while True:
            p = next((x for x in herdr_snapshot().get("panes", []) if x.get("pane_id") == pane), None)
            if p is None or p.get("agent_session") or p.get("agent_status") == "blocked" or agy_prompt_seen(prompt, since):
                return  # it has begun, or waits for the user, or is gone
            if time.monotonic() >= deadline:
                break
            time.sleep(0.5)
        if p.get("agent") != "agy" or p.get("agent_status") not in ("idle", "done") \
                or not mm.box_empty("agy", mm.screen_of(grove_module(), pane)):
            note(f"  Antigravity may not have begun: look at pane {pane}. Its prompt: {prompt}")
            return
        text = prompt
        if "\n" in text:  # typed, a newline could send half of it
            path = STATE_DIR / "briefs" / f"begin-{hashlib.sha256(prompt.encode()).hexdigest()[:12]}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            write_private(path, prompt + "\n")
            text = f"Read your prompt at {path} and follow it."
        if mm.send(grove_module(), pane, text) == "delivered":
            note("  Antigravity had not taken its prompt: typed it once.")
        else:
            warn(f"Antigravity had not taken its prompt, and typing it may have failed: look at pane {pane}. It is: {prompt}")
    except HerdrError as e:
        warn(f"herdr: {e}: whether Antigravity took its prompt is unknown (pane {pane}): {prompt}")


def herdr_discard(wid: str, brief: Path | None, why: str) -> None:
    """Close the workspace herdr_open just made, with nothing running in it, and drop the prompt file; say so."""
    try:
        herdr("workspace", "close", wid)
        warn(f"{why}; the workspace was closed.")
    except HerdrError as e:
        warn(f"{why}; closing workspace {wid} failed too ({e}): close it yourself (herdr workspace close {wid}).")
    if brief:
        brief.unlink(missing_ok=True)


def herdr_pane_runs_agent(pane_id: str) -> bool | None:
    """Whether an agent runs in the pane now; None when herdr cannot say."""
    try:
        return any(p["pane_id"] == pane_id and p.get("agent") for p in herdr_panes())
    except HerdrError:
        return None


def herdr_scan(repo: str, path: Path) -> tuple[list[dict], list[dict]] | None:
    """grove's herdr workspace(s) for the worktree, and the panes in them or
    working inside it. None (with a warning) when herdr cannot say."""
    try:
        spaces = herdr_workspaces(herdr_label(repo, path.name))
        return spaces, panes_in(herdr_panes(), path, spaces)
    except HerdrError as e:
        warn(f"herdr: {e}; checking for processes as outside herdr.")
        return None


def herdr_runs_here(spaces: list[dict], panes: list[dict]) -> bool:
    """This command runs in the worktree's herdr workspace, or in a pane working inside it."""
    mine_ws, mine_pane = os.environ.get("HERDR_WORKSPACE_ID"), os.environ.get("HERDR_PANE_ID")
    return any(w["workspace_id"] == mine_ws for w in spaces) or any(p["pane_id"] == mine_pane for p in panes)


def herdr_check(spaces: list[dict], panes: list[dict], close_holders: bool) -> list[dict]:
    """remove-* inside herdr, before anything is touched: refuse while an agent
    in the worktree is working or waiting on a prompt, or a pane outside its
    workspace is in it, unless --close-holders. This command's own pane does
    not count (run from inside, it is the one whose turn ends last). Returns
    those other panes, to close with the workspace."""
    own = os.environ.get("HERDR_PANE_ID")
    note("herdr panes in this worktree:")
    if panes:
        table(["PANE", "WORKSPACE", "TAB", "AGENT", "STATE"],
              [[p["pane_id"], p["workspace"], p["tab"], p["agent"] or "-", p["status"] if p["agent"] else "-"] for p in panes], "  ")
    busy = [p for p in panes if p["pane_id"] != own and p["agent"] and p["status"] in ("working", "blocked")]
    if busy and not close_holders:
        raise Fail(f"An agent there is working or waiting on a prompt. Let it finish, or re-run with --close-holders to close it anyway ({resume_hint()}).")
    others = [p for p in panes if p["pane_id"] != own and p["workspace_id"] not in {w["workspace_id"] for w in spaces}]
    if others and not close_holders:
        raise Fail(f"Close the herdr panes above that are outside its workspace, or re-run with --close-holders to close them ({resume_hint()}).")
    return others


def herdr_close(repo: str, path: Path, spaces: list[dict], others: list[dict], step_label: str) -> list[str]:
    """Close grove's workspace for the worktree and the other herdr panes in it
    (herdr_check passed them), instead of stopping processes. What is left
    (anything outside herdr) is the holder check's. Returns the ids of the
    workspaces whose close succeeded (a failed close is only warned about)."""
    label = herdr_label(repo, path.name)
    step(f"{step_label} close the worktree's herdr workspace / panes")
    closed = []
    try:
        for w in spaces:
            herdr("workspace", "close", w["workspace_id"])
            closed.append(w["workspace_id"])
            print(f"  closed herdr workspace {w['workspace_id']} \"{label}\"")
        for p in others:
            herdr("pane", "close", p["pane_id"])
            print(f"  closed herdr pane {p['pane_id']} (tab \"{p['tab']}\" in workspace \"{p['workspace']}\")")
    except HerdrError as e:
        warn(f"herdr: {e}")
    # The panes' processes exit as herdr closes them; give them a moment.
    deadline = time.time() + 5
    while holders(path) and time.time() < deadline:
        time.sleep(0.3)
    return closed


def close_workspaces(repo: str, path: Path, spaces: list[dict], others: list[dict], step_label: str, saved_ids=()) -> None:
    """herdr_close, then stop what the agent in a workspace that is now closed
    left holding the worktree. Only a workspace known to be closed counts: one
    herdr_close closed, or one in saved_ids (the ids from before anything was
    closed) that the fresh scan no longer lists, because it closed on its own.
    A close that failed stops nothing."""
    closed = set(herdr_close(repo, path, spaces, others, step_label))
    closed |= set(saved_ids) - {w["workspace_id"] for w in spaces}
    if closed:
        stop_agent_leftovers(path, closed)


def proc_environ_value(pid: int, name: str, proc_root: str = "/proc") -> str | None:
    """One variable of a process's environment, read from <proc_root>/<pid>/environ
    (Linux only: None anywhere else, when it is not set, or when it cannot be read)."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        raw = (Path(proc_root) / str(pid) / "environ").read_bytes()
    except OSError:
        return None
    prefix = name.encode() + b"="
    for item in raw.split(b"\0"):
        if item.startswith(prefix):
            return item[len(prefix):].decode(errors="replace")
    return None


def agent_leftovers(held: list[dict], workspace_ids, proc_root: str = "/proc") -> list[dict]:
    """The holders that belong to a herdr workspace grove has closed: processes
    the agent started there (an MCP server helper, say) that outlived it,
    reparented to init with their working directory still in the worktree. Each
    carries the closed workspace's id as HERDR_WORKSPACE_ID, exactly. Anything
    without that marker, or whose environment cannot be read, is not one."""
    ids = {i for i in workspace_ids if i}
    return [h for h in held if not h["yours"] and ids and proc_environ_value(h["pid"], "HERDR_WORKSPACE_ID", proc_root) in ids]


def stop_agent_leftovers(path: Path, workspace_ids, proc_root: str = "/proc", wait: float = 3) -> None:
    """Stop what a closed herdr workspace's agent left holding the worktree:
    SIGTERM, then SIGKILL for what is still there after a short wait."""
    left = agent_leftovers(holders(path), workspace_ids, proc_root)
    if not left:
        return
    for h in left:
        print(f"  stopping {h['name']} ({h['pid']}): left behind by the agent in the closed herdr workspace")
        try:
            h["proc"].terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs([h["proc"] for h in left], timeout=wait)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(alive, timeout=wait)


# --- no-code tickets ------------------------------------------------------------
# A ticket whose work is configuration, investigation or admin rather than code
# (checking a domain's DNS records, limiting an Entra app to its users). It is
# an ordinary ticket worktree and branch, PROJ-XXXX-ShortName, but its work lives
# in <ticketsFolder>/PROJ-XXXX-ShortName/ (the repo's policy names the folder;
# repos without one have no no-code tickets): a README with what, status and a
# dated log. Its claude is briefed to do the work, record it in the ticket as
# comments and keep the topic's Confluence page current; the notes land on main
# like any change, by PR or, in a directPush repo, by grove publish.

def tickets_folder(repo: str) -> str:
    """The repo's ticketsFolder, or a Fail saying how to set one."""
    entry = find_repo(repo)
    folder = policy(entry)["ticketsFolder"] if entry else None
    if not folder:
        raise Fail(f"{repo} has no folder for no-code tickets (\"ticketsFolder\" in its policy). "
                   f"To give it one: grove policy {repo} --set ticketsFolder=tickets")
    return folder


def no_code_notes(repo: str, path: Path) -> Path | None:
    """The notes folder of the no-code ticket worktree path is, or None: a code
    ticket, a quick change, or a repo with no ticketsFolder."""
    entry = find_repo(repo)
    folder = policy(entry)["ticketsFolder"] if entry else None
    notes = path / folder / path.name if folder else None
    return notes if notes and notes.is_dir() else None


def ticket_url(tracker: dict, key: str) -> str:
    if tracker["type"] == "github":
        return f"https://github.com/{tracker['repo']}/issues/{issue_number(key)}"
    return jira_browse(key)


def scaffold_ticket_notes(path: Path, folder_rel: str, folder: str, key: str, tracker: dict, summary: str) -> Path:
    """<path>/<folder_rel>/<folder>/README.md, the no-code ticket's notes: what,
    status and a dated log. Left uncommitted, for its claude to fill in; one
    already there (the branch has it) is kept as it is."""
    notes = path / folder_rel / folder / "README.md"
    if notes.exists():
        print(f"  {notes.relative_to(path).as_posix()} is there already (on the branch): kept as it is.")
        return notes
    notes.parent.mkdir(parents=True, exist_ok=True)
    today = time.strftime("%Y-%m-%d")
    title = summary or folder[len(key) + 1:].replace("-", " ")
    notes.write_text(f"""# {key}: {title}

- Ticket: [{key}]({ticket_url(tracker, key)})
- Confluence: (no page yet)
- Status: {STATUS['start']}
- Started: {today}

## What

(From the ticket: what is asked, and why.)

## Done when

-

## Log

### {today}

- Started: grove new-ticket --no-code.
""", encoding="utf-8")
    return notes


def write_grove_brief(name: str, text: str) -> Path:
    """A brief in ~/.grove/briefs, as grove tui writes them: a claude is told to read it."""
    path = STATE_DIR / "briefs" / f"{name}.md"
    write_private(path, text.rstrip() + "\n")
    return path


def brief_prompt(path: Path) -> str:
    return f"Read your brief at {path} and follow it." + state_prompt()


def no_code_brief(repo: str, key: str, folder: str, notes_rel: str, tracker: dict, moved: bool, direct: bool,
                  note: str | None = None) -> str:
    """What a no-code ticket's claude is told first: do the work, document it in
    the ticket and its notes, keep the Confluence page current, finish."""
    jira = tracker["type"] == "jira"
    first = ""
    if jira and not moved:
        first = (f"First: move {key} to {STATUS['start']} through {jira_mcp()} (grove did not move it), "
                 "unless it is there already.\n\n")
    read = (f"Read {key} (getJiraIssue) and its comments" if jira else
            f"Read issue #{issue_number(key)} of {tracker['repo']} (gh issue view {issue_number(key)} -R {tracker['repo']} --comments)")
    comment = (f"comments on the ticket (addOrEditJiraIssueComment, through {jira_mcp()}), short, written by the Jira "
               "conventions in CLAUDE.md" if jira else
               f"comments on the issue (gh issue comment {issue_number(key)} -R {tracker['repo']})")
    finish = ("/finish-ticket, when I say it is done: it pushes the notes straight to main (grove publish, no PR) "
              "unless I ask for a PR" if direct else "/finish-ticket, when I say it is done: a PR with the notes, as usual")
    text = f"""# {folder} ({repo}): a no-code ticket

{key} is a no-code ticket: its work is configuration, investigation or admin, not a code change. The goal is to get the work done, document it in the ticket, and keep the Confluence page for its topic current. Its notes are {notes_rel}/README.md, in this worktree (made by grove, not yet committed).

{first}1. {read}. Fill in the README's What and Done when from it, then show me your plan.
2. Do the work. Before changing anything outside this repo (an admin console, DNS, Entra, a mailbox, a server), say what you will change and wait for my go-ahead; looking and reading need none.
3. Keep the README's Log as you go: a dated entry for what was checked, changed or found, with the evidence (commands, values, screenshots saved beside it). Never a secret.
4. Record it in the ticket: {comment}. One at each milestone (findings, a decision, a change made, the result), not one per step.
5. Keep the topic's Confluence page current, by the Confluence conventions in CLAUDE.md: update the page for the system this ticket touches, or create one, link it and the ticket both ways, and put its URL in the README.
6. Commit the notes as you go. Finish with {finish}.
"""
    if note:
        text += f"\nAlso, from me:\n\n{note.strip()}\n"
    return text


def step_brief(repo: str, epic_info: dict, row: dict, branch: str, merged_steps: list[tuple[str, int]], epic_label: str,
               moved: bool = True, folder: str = "", tracker: dict | None = None, epic_slug: str = "") -> str:
    """What a step's claude is told first (grove epic --start): which epic it
    belongs to, its base and where its PR goes, what is merged there already,
    where the rules are. Nothing about the step's own content: that is the
    ticket's, which it reads itself. A GitHub-tracked repo (tracker): the step and
    the epic are issues, read with gh, and nothing needs moving."""
    key, epic = row["key"], epic_info["key"]
    folder = folder or key
    remote = pr_home(repo)[1]  # the remote the integration branch's PRs go through (a fork's, not origin)
    if tracker and tracker["type"] == "github":
        slug, n, en = tracker["repo"], issue_number(key), issue_number(epic)
        eslug = epic_slug or slug
        if eslug.lower() != slug.lower():  # an epic of another repo (GH-40): named by its full ref
            epic = full_ref(eslug, en)
        across = (f" The epic spans repos: this repo's steps land in its {branch}, the other repos' in theirs, "
                  "and each repo's integration PR links the others.") if eslug.lower() != slug.lower() else ""
        merged = ("\n".join(f"   - {k}: PR #{n_}" for k, n_ in merged_steps) if merged_steps
                  else "   - none yet: this is the first step to land there.")
        return f"""# {folder} ({repo}): step {key} of epic {epic}

{key} is a step of epic {epic} ({epic_info.get('summary') or 'its summary not read'}). The integration branch is {branch}: your base (this worktree was cut from it) and where your PR goes, never main. /finish-ticket does that from the recorded base. The PR says "Closes #{n}", which closes the issue only on the default branch: grove closes it when the PR is merged into {branch}.{across}

1. Read {key} (gh issue view {n} -R {slug} --comments): the issue is the step. What the step is comes from it, not from this brief.
2. Read the epic, {epic} (gh issue view {en} -R {eslug} --comments): its description holds the rules every step follows.
3. Already merged into {branch}, so build on them and do not redo them:
{merged}
4. Say in a few lines how you will do the step, then do it. Keep it small: one step, one PR.
5. Commit as you go, and push the branch (git push -u {remote} {folder}) before you stop for the day: a step in flight is never only on this machine.
6. When it is done, say so; /finish-ticket then opens its PR into {branch}.

The epic tab (the integration branch's own) is herdr workspace "{epic_label}", if it is open: what concerns the epic as a whole goes there, not here.
"""
    first = "" if moved else (f"First: move {key} to {STATUS['start']} through {jira_mcp()} (grove did not move it), "
                              "unless it is there already.\n\n")
    waits = row.get("waits_on") or []
    waits_text = ("It waits on " + ", ".join(f"{k} ({s})" for k, s in waits) + ", as Jira's Blocks links say.") if waits else ""
    merged = ("\n".join(f"   - {k}: PR #{n}" for k, n in merged_steps) if merged_steps
              else "   - none yet: this is the first step to land there.")
    return f"""# {folder} ({repo}): step {key} of epic {epic}

{key} is a step of epic {epic} ({epic_info.get('summary') or 'its summary not read'}). The integration branch is {branch}: your base (this worktree was cut from it) and where your PR goes, never main. /finish-ticket does that from the recorded base. {waits_text}

{first}1. Read {key} with getJiraIssue: its description is the step (Why, What, Done when), with its Builds on / Waits on. What the step is comes from the ticket, not from this brief.
2. Read the epic, {epic}, with getJiraIssue: its description holds the rules every step follows.
3. Already merged into {branch}, so build on them and do not redo them:
{merged}
4. Say in a few lines how you will do the step, then do it. Keep it small: one step, one PR.
5. Commit as you go, and push the branch (git push -u {remote} {folder}) before you stop for the day: a step in flight is never only on this machine.
6. When it is done, say so; /finish-ticket then opens its PR into {branch}.

The epic tab (the integration branch's own) is herdr workspace "{epic_label}", if it is open: what concerns the epic as a whole goes there, not here.
"""


# --- commands: start ----------------------------------------------------------

def remote_shortname(repo: str, key: str) -> str:
    """The ShortName of the branch origin has for a ticket (<key>-<ShortName>),
    for new-ticket --from-branch without one: exactly one, or refused."""
    base = ticket_base(repo)
    out = subprocess.run(["git", "-C", str(base), "ls-remote", "--heads", "origin", f"refs/heads/{key}-*", f"refs/heads/{key}_*"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if out.returncode:
        raise Fail(f"Cannot list origin's branches for {key} ({(out.stderr or '').strip() or f'git exit {out.returncode}'}).")
    names = sorted({l.split("refs/heads/", 1)[1] for l in out.stdout.splitlines() if "refs/heads/" in l})
    if not names:
        raise Fail(f"No branch for {key} on origin ({key}-<ShortName>): --from-branch continues one pushed from another machine. "
                   "Push it there first (grove handoff checks it).")
    if len(names) > 1:
        raise Fail(f"Origin has more than one branch for {key} ({', '.join(names)}): give the ShortName.")
    note(f"ShortName {names[0][len(key) + 1:]} (origin's {names[0]})")
    return names[0][len(key) + 1:]


def asked_agent(a) -> str | None:
    """--agent, checked against the agents this grove offers before anything
    is made (None without it)."""
    asked = getattr(a, "agent", None)
    return check_agent(asked, "--agent") if asked else None


def _precheck_brief_profile(repo: str, asked: str | None, allow_branch_only: bool) -> tuple[str | None, dict | None]:
    """Validate and resolve the brief profile before creating a worktree.
    When allow_branch_only is True (--base / --from-branch), a profile not yet
    found in main/pack/user may still exist on the target branch and is resolved
    after checkout; an invalid/unsafe profile already found fails at once."""
    gp = profiles_module()
    g = grove_module()
    name = gp.effective_profile_name(g, repo, asked, strict=True)
    if not name:
        return None, None
    if not allow_branch_only:
        return name, gp.resolve_profile(g, name, repo)
    for label, d in gp.search_dirs(g, repo):
        if not d.is_dir():
            continue
        prof, _ = gp._load_from_dir(g, d, label, name)
        if prof is not None:
            return name, prof
    return name, None


def cmd_new_ticket(a) -> None:
    asked_agent(a)
    asked_profile = getattr(a, "profile", None)
    if asked_profile is not None:
        profiles_module().check_name(grove_module(), asked_profile, "--profile", allow_none=True)
    if gate_start(a, "ticket"):
        return
    tracker = entry_tracker(find_repo(a.repo))
    key = ticket_key(a.repo, tracker, a.ticket)
    from_branch = bool(getattr(a, "from_branch", False))
    if from_branch and getattr(a, "no_code", False):
        raise Fail("--from-branch continues a branch pushed from another machine; --no-code starts a new one. Give one of them.")
    if from_branch and not a.shortname:
        a.shortname = remote_shortname(a.repo, key)
    issue = None
    if tracker["type"] == "github":
        # The issue must exist and be open; its title suggests the ShortName.
        issue, why = gh_issue(tracker["repo"], key)
        if issue is None:
            if why != "gh not on PATH" or not a.shortname:
                raise Fail(f"Cannot read issue #{issue_number(key)} of {tracker['repo']} ({why}).")
            warn(f"gh not on PATH: issue #{issue_number(key)} of {tracker['repo']} not checked.")
        elif issue["state"] != "OPEN":
            raise Fail(f"Issue #{issue['number']} of {tracker['repo']} is closed ({issue['url']}). Reopen it first to work on it.")
        if not a.shortname and issue:
            a.shortname = shortname_from_title(issue["title"])
            if not a.shortname:
                raise Fail(f"No ShortName could be made from the title \"{issue['title']}\"; give one.")
            note(f"ShortName {a.shortname} (from \"{issue['title']}\")")
    if not a.shortname:
        raise Fail(f"Give a ShortName: grove new-ticket {a.repo} {key} <ShortName>")
    valid_shortname(a.shortname)
    base = ticket_base(a.repo)
    existing = [l for l in git_out("worktree", "list", "--porcelain", cwd=base).splitlines()
                if re.search(rf"^worktree .*[\\/]{re.escape(key)}[-_]", l)]
    if existing:
        warn("A worktree for {} already exists (one ticket = one worktree):\n{}".format(key, "\n".join(existing)))
    no_code = bool(getattr(a, "no_code", False))
    folder_rel = tickets_folder(a.repo) if no_code else None
    if getattr(a, "note", None) and not (no_code or from_branch):
        raise Fail("--note adds to a no-code ticket's brief, or is the hand-over note of --from-branch: give it with one of them.")
    prof_name, pre_prof = _precheck_brief_profile(a.repo, asked_profile, bool(a.base or from_branch))
    herdr_on = bool(herdr_bin())
    make_brief = getattr(a, "step_brief", None)  # grove epic --start: the step's brief, from (folder, moved)
    writes_brief_step = no_code or bool(make_brief) or from_branch or bool(pre_prof and pre_prof["body"]) or bool(prof_name and pre_prof is None)
    steps = 5 + herdr_on + writes_brief_step
    folder = f"{key}-{a.shortname}"
    epic, from_epic = getattr(a, "epic", None), getattr(a, "from_epic", "")
    if epic:
        epic = link_value(epic_key(tracker, epic), a.repo)
        if (have := epic_branch(base, epic)) and have != folder:
            raise Fail(f"{epic}'s integration branch in {a.repo} is already {have}. An epic has one; "
                       f"to move it: grove epic {epic} --unlink, then --link the new one.")
    elif a.base is None and tracker["type"] in ("jira", "github"):
        a.base, from_epic = epic_base(base, key, tracker)
    path = add_change_worktree(a.repo, folder, steps, a.base, from_epic, from_branch=from_branch)
    gp = profiles_module()
    profile = gp.resolve_profile(grove_module(), prof_name, a.repo, path) if prof_name else None
    if profile:
        gp.record_profile(grove_module(), path, profile["name"])
    if epic:
        link_epic(base, folder, epic)
    moved, summary = True, issue["title"] if issue else ""
    if tracker["type"] == "github":
        step(f"4/{steps} GitHub issue")
        if issue:
            print(f"  #{issue['number']} {issue['title']}  ({issue['url']})")
        print(f"  Nothing to move: the PR says \"Closes #{issue_number(key)}\", so merging it closes the issue.")
    else:
        step(f"4/{steps} Jira -> {STATUS['start']}")
        if a.no_jira:
            print("  skipped (--no-jira)")
            moved = False
        else:
            moved = jira_transition(key, STATUS["start"])
        if no_code and (hdr := jira_headers()):
            summary = jira_status(key, hdr)[1]
    n = 5
    prompt = None
    profile_brief = False
    if no_code:
        step(f"{n}/{steps} notes: {folder_rel}/{folder}/README.md, and its claude's brief")
        notes = scaffold_ticket_notes(path, folder_rel, folder, key, tracker, summary)
        body = gp.compose_brief(profile, no_code_brief(a.repo, key, folder, f"{folder_rel}/{folder}", tracker,
                                                       moved, policy(find_repo(a.repo))["directPush"], a.note))
        brief = write_grove_brief(f"{a.repo}-{folder}", body)
        print(f"  {notes}")
        if profile:
            print(f"  profile {profile['name']} ({profile['source']}: {profile['path']})")
        print(f"  brief {brief}")
        prompt = brief_prompt(brief)
        n += 1
    elif make_brief:
        step(f"{n}/{steps} its claude's brief: step {key} of {from_epic}")
        brief = write_grove_brief(f"{a.repo}-{folder}", gp.compose_brief(profile, make_brief(folder, moved)))
        if profile:
            print(f"  profile {profile['name']} ({profile['source']}: {profile['path']})")
        print(f"  brief {brief}")
        prompt = brief_prompt(brief)
        n += 1
    elif from_branch:
        step(f"{n}/{steps} its claude's brief: the hand-over")
        what = "issue" if tracker["type"] == "github" else "ticket"
        body = gp.compose_brief(profile, handover_brief(
            a.repo, folder, path, a.base, a.note, f"Read the {what}, {key}, and its comments: the work is still what it says."))
        brief = write_grove_brief(f"{a.repo}-{folder}", body)
        if profile:
            print(f"  profile {profile['name']} ({profile['source']}: {profile['path']})")
        print(f"  brief {brief}")
        prompt = brief_prompt(brief)
        n += 1
    else:
        task_prompt = (f"Start work on {key} ({folder}): read the {'issue' if tracker['type'] == 'github' else 'ticket'} "
                       "and its comments first, and follow a plan in a comment if there is one."
                       + (f" Also: {a.prompt.strip()}" if (getattr(a, "prompt", None) or "").strip() else "")
                       + secrets_hint() + notify_hint())
        if profile and profile["body"]:
            step(f"{n}/{steps} its agent's brief: profile {profile['name']}")
            brief = write_grove_brief(f"{a.repo}-{folder}", gp.compose_brief(profile, task_prompt))
            print(f"  profile {profile['name']} ({profile['source']}: {profile['path']})")
            print(f"  brief {brief}")
            prompt = brief_prompt(brief)
            profile_brief = True
            n += 1
        else:
            prompt = task_prompt
    opened = herdr_on and herdr_open(a.repo, path, f"{n}/{steps}", model=getattr(a, "model", None), prompt=prompt,
                                     mode=getattr(a, "mode", None),
                                     agent=asked_agent(a), **({"profile": profile} if profile else {}))
    worktree_ready(path, f"{steps}/{steps}", opened)
    if prompt and not opened:
        who = ("A no-code ticket" if no_code else "Continued from another machine" if from_branch
               else f"Profile {profile['name']}" if profile_brief else "A step")
        print(f"  {who}: tell the claude there \"{prompt}\"")


def cmd_new_quick(a) -> None:
    asked_agent(a)
    asked_profile = getattr(a, "profile", None)
    if asked_profile is not None:
        profiles_module().check_name(grove_module(), asked_profile, "--profile", allow_none=True)
    if gate_start(a, "quick"):
        return
    branch = quick_branch(valid_shortname(a.shortname))
    from_branch = bool(getattr(a, "from_branch", False))
    ephemeral = bool(getattr(a, "ephemeral", False))
    if getattr(a, "note", None) and not from_branch:
        raise Fail("--note is the hand-over note of --from-branch: give it with --from-branch.")
    prof_name, pre_prof = _precheck_brief_profile(a.repo, asked_profile, bool(a.base or from_branch))
    herdr_on = bool(herdr_bin())
    writes_brief_step = from_branch or bool(pre_prof and pre_prof["body"]) or bool(prof_name and pre_prof is None)
    steps = 4 + herdr_on + writes_brief_step
    path = add_change_worktree(a.repo, branch, steps, a.base, from_branch=from_branch, ephemeral=ephemeral)
    gp = profiles_module()
    profile = gp.resolve_profile(grove_module(), prof_name, a.repo, path) if prof_name else None
    if profile:
        gp.record_profile(grove_module(), path, profile["name"])
    task_prompt = f"Start work on this quick change ({branch}). If its task is not clear from the launcher's plan or the branch name, ask the user." + (f" Its task: {a.prompt.strip()}" if (getattr(a, "prompt", None) or "").strip() else "") + secrets_hint() + notify_hint()
    profile_brief = False
    if from_branch:
        step(f"4/{steps} its claude's brief: the hand-over")
        brief = write_grove_brief(f"{a.repo}-{branch}", gp.compose_brief(profile, handover_brief(a.repo, branch, path, a.base, a.note)))
        if profile:
            print(f"  profile {profile['name']} ({profile['source']}: {profile['path']})")
        print(f"  brief {brief}")
        prompt = brief_prompt(brief)
    elif profile and profile["body"]:
        step(f"4/{steps} its agent's brief: profile {profile['name']}")
        brief = write_grove_brief(f"{a.repo}-{branch}", gp.compose_brief(profile, task_prompt))
        print(f"  profile {profile['name']} ({profile['source']}: {profile['path']})")
        print(f"  brief {brief}")
        prompt = brief_prompt(brief)
        profile_brief = True
    else:
        prompt = task_prompt
    opened = herdr_on and herdr_open(a.repo, path, f"{steps - 1}/{steps}", model=getattr(a, "model", None), prompt=prompt,
                                     mode=getattr(a, "mode", None),
                                     agent=asked_agent(a), **({"profile": profile} if profile else {}))
    worktree_ready(path, f"{steps}/{steps}", opened)
    if (from_branch or profile_brief) and not opened:
        who = "Continued from another machine" if from_branch else f"Profile {profile['name']}"
        print(f"  {who}: tell the claude there \"{prompt}\"")
    if ephemeral:
        print(f"  Ephemeral worktree: grove close {a.repo} {branch} removes it automatically when clean with no commits ahead of {a.base or 'main'} (or grove gc --yes).")
    else:
        print(f"  No ticket. Finish with /finish-ticket (PR title without a key); clean up with grove remove (in it) or grove remove {a.repo} {branch}.")


# --- commands: handoff --------------------------------------------------------
# Continuing a change on another machine: the branch travels through origin,
# never a process or a folder. grove handoff, on the machine the work was done
# on, commits and pushes nothing: it checks that everything is on origin (the
# worktree clean, no commit unpushed) and prints the command that continues it
# on the other machine, grove new-ticket|new-quick ... --from-branch, with the
# hand-over note (--note: what is left) the claude there is briefed with, and
# --agent when the worktree's agent is not the default one. Grove
# knows no machine: the person, or a program such as grove-mobile, carries the
# command to the other one.

def handoff_doc(repo: str, target: str, note: str | None, agent: str | None = None, budget: int | None = None) -> dict:
    """grove handoff's checks and result, as handoff --json gives it. Refuses
    (Fail) what would leave work behind: uncommitted or untracked changes,
    a branch origin lacks, commits not pushed. agent (--agent): continue there
    with that agent kind instead, the conversation so far (switch-agent's,
    within budget characters) carried in the hand-over note."""
    path = find_worktree(repo, target)
    folder = path.name
    if re.match(r"^review-PR[0-9]+$", folder, re.I):
        raise Fail(f"{folder} is a review checkout: there is nothing of yours to hand over. Review it on the other machine with grove new-review.")
    branch = git_out("branch", "--show-current", cwd=path)
    if not branch or branch == "main":
        raise Fail(f"{path} is on {branch or 'no branch (detached)'}: a change's worktree is on its own branch.")
    if branch != folder:
        raise Fail(f"{path} is on {branch}, not {folder}: the other machine continues the branch named for the folder. Switch back first.")
    dirty = git_out("status", "--porcelain", cwd=path).splitlines()
    if dirty:
        shown = "\n".join(f"    {l}" for l in dirty[:10]) + (f"\n    ... and {len(dirty) - 10} more" if len(dirty) > 10 else "")
        raise Fail(f"{path} has uncommitted changes, which the other machine would not get. Commit and push them first:\n{shown}")
    if not fetch_remote_branch(path, branch):
        raise Fail(f"{branch} is not on origin (or origin cannot be reached): the other machine continues from origin. "
                   f"Push it first: git push -u origin {branch}")
    ahead, behind = git_count(f"origin/{branch}..HEAD", path), git_count(f"HEAD..origin/{branch}", path)
    if ahead:
        raise Fail(f"{branch} has {ahead} commit(s) not on origin, which the other machine would not get. Push them first: git push")
    base = ticket_base(repo)
    target_base = base_branch(base, branch)
    if branch.startswith("quick-"):
        args = ["grove", "new-quick", repo, branch.removeprefix("quick-")]
    else:
        m = re.match(r"^([A-Z][A-Z0-9]+-[0-9]+)[-_](.+)$", branch)
        if not m:
            raise Fail(f"{branch} is not a branch grove makes (PROJ-XXXX-ShortName, GH-12-ShortName or quick-ShortName).")
        args = ["grove", "new-ticket", repo, m.group(1), m.group(2)]
    args.append("--from-branch")
    if target_base != "main":
        args += ["--base", target_base]
    # The agent grove started in the worktree goes along when it is not the
    # default one (the other machine's default may differ; there --agent is
    # refused, before anything is made, if that grove does not offer it).
    was = recorded_agent(path)
    if agent:
        # Checked against what grove knows, not what this grove offers: the
        # other machine's grove refuses it, before anything is made, if it
        # does not offer it.
        if agent not in AGENTS:
            raise Fail(f"--agent is \"{agent}\": grove knows {', '.join(AGENTS)}.")
        args += ["--agent", agent]
        carried = handoff_conversation(path, was, budget if budget and budget > 0 else HANDOFF_BUDGET)
        note = (note.strip() + "\n\n" if note and note.strip() else "") + carried
    else:
        agent = was
        try:
            default = default_agent()
        except Fail:
            default = None
        if agent and agent != default:
            args += ["--agent", agent]
    if note and note.strip():
        args += ["--note", note.strip()]
    return {"version": CONTRACTS["handoff"], "ok": True, "repo": repo, "folder": folder, "branch": branch, "base": target_base,
            "head": git_out("rev-parse", "HEAD", cwd=path), "subject": git_out("log", "-1", "--format=%s", cwd=path),
            "behind": behind, "note": (note or "").strip(), "agent": agent, "command": args}


def handoff_conversation(path: Path, kind: str | None, budget: int) -> str:
    """The conversation of the worktree's agent, for a hand-over note to another
    agent on another machine (which can read nothing here): its open pane's, or
    the folder's newest Claude Code transcript."""
    pane = None
    if herdr_bin():
        try:
            spaces = herdr_workspaces(herdr_label(path.parent.name, path.name))
            own = {w["workspace_id"] for w in spaces}
            pane = next((p for p in task_panes(herdr_panes(), path) if p.get("agent") and p["workspace_id"] in own), None)
        except HerdrError:
            pane = None
    kind = (pane or {}).get("agent") or kind
    kind = kind if kind in AGENTS else None
    conv, screen, _ = agent_conversation(path, pane, kind)
    if kind is None and conv and conv["turns"]:
        kind = "claude"  # its transcript is Claude Code's
    name = agent_name_of(kind) if kind else "the previous agent"
    return (f"Until now {name} worked on this on the other machine; its conversation, for you to carry on from:\n\n"
            + conversation_text(conv, screen, name, budget, local=False))


def cmd_handoff(a) -> None:
    """grove handoff [[<repo>] <folder>] [--note <text>] [--json]: check that a
    change can be continued on another machine and say how. Commits, pushes
    and stops nothing."""
    try:
        repo, target = worktree_args(a.repo, a.target, "handoff")
        doc = handoff_doc(repo, target, a.note, getattr(a, "agent", None), getattr(a, "budget", None))
    except Fail as e:
        if a.json:
            print(json.dumps({"version": CONTRACTS["handoff"], "ok": False, "why": str(e)}))
        raise
    if a.json:
        print(json.dumps(doc))
        return
    import shlex
    ok(f"{doc['branch']} is on origin and its worktree is clean: it can be continued on another machine.")
    print(f"  at {doc['head'][:10]} {doc['subject']}" + (f"   (base {doc['base']})" if doc["base"] != "main" else ""))
    if doc["behind"]:
        note(f"  origin has {doc['behind']} commit(s) this worktree lacks: the other machine continues from origin's.")
    print()
    print("  On the other machine:")
    note(f"  {shlex.join(doc['command'])}")
    if not doc["note"]:
        dim("  Add --note \"<what is left>\" to it: its claude is briefed with that note, the branch's commits and the ticket.")
    print()
    dim(f"  Leave this worktree idle from now on: anything done here must be pushed again before the other machine continues. "
        f"Once the work goes on there, grove remove {doc['repo']} {doc['folder']} --force removes it here (its commits are on origin).")


# --- commands: switch-agent ------------------------------------------------------
# A change is not tied to the agent it started with. grove switch-agent stops
# the agent in the worktree's herdr workspace and starts another kind there,
# briefed with a switch note: the ticket, what was done (git), how the session
# began, its last exchanges and what was left open, read from the agent's
# transcript (Claude Code's, which grove reads) or, for another agent, from
# the end of its terminal, all within a size budget. The worktree itself is
# left as it is: commits and uncommitted changes carry over untouched.
# grove handoff --agent carries the same conversation in the hand-over note,
# for another machine and another agent at once.

SWITCH_BUDGET = 12000   # characters of conversation in a switch note
HANDOFF_BUDGET = 6000   # ... in a hand-over note, which travels on a command line
TURN_CAP = 2000         # characters of one message, at most
SCREEN_LINES = 300      # lines of terminal read from an agent grove has no transcript reader for


def claude_projects(path: Path | None = None) -> Path:
    """The projects folder of the Claude Code a worktree runs: its account's (config.json's "accounts"), else the launcher's."""
    return claude_home_for(path) / "projects"


def claude_transcript(path: Path, session: str | None) -> Path | None:
    """A Claude Code session's transcript: by herdr's session id when it has
    one, else the newest one of the worktree's own projects folder (Claude Code
    names it for the folder, every character that is not a letter or digit a -)."""
    projects = claude_projects(path)
    if session and re.match(r"^[0-9a-fA-F-]{36}$", session):
        found = next((p for p in projects.glob(f"*/{session}.jsonl") if p.is_file()), None)
        if found:
            return found
    folder = projects / claude_project_folder(str(path))
    try:
        files = [p for p in folder.glob("*.jsonl") if p.is_file()]
    except OSError:
        return None
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def claude_project_folder(path: str) -> str:
    """The name Claude Code gives a working folder's projects folder: every
    character that is not a letter or digit a - (/home/me/dev/x as
    -home-me-dev-x, C:\\dev\\x as C--dev-x)."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def edited_relative(files: list[str], root: str, pathmod=os.path) -> list[str]:
    """The files an agent edited, relative to the worktree when inside it
    (pathmod: os.path, or ntpath / posixpath to read another system's paths:
    on Windows case-insensitive and with either slash), else as they are."""
    top = pathmod.normcase(pathmod.normpath(root)).rstrip(pathmod.sep) + pathmod.sep
    out = []
    for f in files:
        if pathmod.normcase(pathmod.normpath(f)).startswith(top):
            f = pathmod.relpath(f, root).replace(pathmod.sep, "/")
        if f not in out:
            out.append(f)
    return out


# What the harness puts in a user turn that the person did not type.
_NOT_TYPED = re.compile(r"^\s*(<(command-name|command-message|command-args|local-command-stdout|local-command-stderr|"
                        r"local-command-caveat|system-reminder|bash-input|bash-stdout|bash-stderr|task-notification)\b|Caveat: )")


def read_claude_conversation(transcript: Path) -> dict:
    """A Claude Code transcript as {"turns": [(role, text)], "files": [paths
    edited]}: what the person typed and the agent's text replies, oldest first
    (tool calls and results, thinking, side chains and harness messages left
    out). Unreadable lines are skipped, never guessed at."""
    turns, files = [], []
    try:
        lines = transcript.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"turns": [], "files": []}
    for line in lines:
        if '"user"' not in line and '"assistant"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get("isSidechain") or e.get("isMeta") or e.get("type") not in ("user", "assistant"):
            continue
        content = (e.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content if isinstance(content, list) else []
        text = []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and isinstance(b.get("text"), str):
                if e["type"] == "user" and _NOT_TYPED.match(b["text"]):
                    continue
                text.append(b["text"].strip())
            elif b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                f = b["input"].get("file_path") or b["input"].get("notebook_path")
                if b.get("name") in ("Edit", "Write", "MultiEdit", "NotebookEdit") and isinstance(f, str) and f not in files:
                    files.append(f)
        text = "\n\n".join(t for t in text if t)
        if not text:
            continue
        if turns and turns[-1][0] == e["type"]:  # one reply in several entries
            turns[-1] = (e["type"], turns[-1][1] + "\n\n" + text)
        else:
            turns.append((e["type"], text))
    return {"turns": turns, "files": files}


def herdr_screen(pane: str, lines: int = SCREEN_LINES) -> str:
    """The end of a herdr pane's terminal, as text ("" when herdr cannot read it)."""
    try:
        r = subprocess.run([herdr_cli() or "herdr", "pane", "read", pane, "--source", "recent-unwrapped", "--lines", str(lines)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.decode("utf-8", "replace").rstrip() if r.returncode == 0 else ""


def _cut(text: str, cap: int) -> str:
    text = text.strip()
    return text if len(text) <= cap else text[:cap].rstrip() + f" […{len(text) - cap} more characters]"


def open_questions(turns: list[tuple[str, str]]) -> list[str]:
    """What was left open: the questions in the agent's last reply, when the
    person has not answered it yet."""
    if not turns or turns[-1][0] != "assistant":
        return []
    found = []
    for line in turns[-1][1].splitlines():
        line = line.strip().lstrip("-*0123456789. ").strip()
        for q in re.split(r"(?<=[.!?:])\s+", line):
            if q.endswith("?") and len(q) > 8 and q not in found:
                found.append(_cut(q, 400))
    return found[-8:]


def conversation_text(conv: dict | None, screen: str, from_name: str, budget: int, transcript: Path | None = None,
                      local: bool = True) -> str:
    """The conversation sections of a switch or hand-over note: how the session
    began, the last exchanges (newest kept first, within budget characters),
    what is still open. From the terminal's end (screen) when there is no
    transcript."""
    turns = (conv or {}).get("turns") or []
    if not turns:
        if screen:
            shown = screen[-budget:]
            return (f"## The end of {from_name}'s session\n\ngrove has no transcript of it, so this is its terminal's last "
                    f"{len(shown.splitlines())} lines, as they were:\n\n```\n{shown}\n```\n")
        return f"## The conversation\n\ngrove could read nothing of {from_name}'s session: no transcript, no terminal.\n"
    who = {"user": "User", "assistant": from_name}
    out = []
    first, rest = turns[0], turns[1:]
    if first[0] == "user":
        began = _cut(first[1], min(TURN_CAP, budget // 4))
        out.append(f"## How the session began\n\nThe user's first message:\n\n> " + began.replace("\n", "\n> ") + "\n")
        budget -= len(began)
    else:
        rest = turns
    kept, used = [], 0
    for role, text in reversed(rest):
        piece = f"**{who[role]}:** {_cut(text, TURN_CAP)}\n"
        if kept and used + len(piece) > budget:
            break
        kept.append(piece)
        used += len(piece)
    kept.reverse()
    left = len(rest) - len(kept)
    head = "## The last exchanges, oldest first\n\n"
    if left:
        head += (f"({left} earlier message(s) left out" +
                 (f"; the whole transcript is {transcript}" if local and transcript else "") + ".)\n\n")
    out.append(head + "\n".join(kept))
    qs = open_questions(turns)
    if turns[-1][0] == "user":
        out.append("## Still open\n\nThe user's last message, above, has no reply yet: start there.\n")
    elif qs:
        out.append(f"## Still open\n\n{from_name}'s last message asked this, and the user has not answered yet:\n\n"
                   + "\n".join(f"- {q}" for q in qs) + "\n\nAsk the user again only what they have not answered above.\n")
    else:
        out.append(f"## Still open\n\nNothing was left as a question: {from_name}'s last message, above, says where it stood.\n")
    return "\n".join(out)


def ticket_section(repo: str, folder: str) -> str:
    """What the switch note says about the change's ticket, and how to read it."""
    tracker = entry_tracker(find_repo(repo))
    m = re.match(r"^([A-Z][A-Z0-9]+-[0-9]+)[-_]", folder)
    if folder.startswith("quick-") or not m or not tracker:
        return "This is a quick change: it has no ticket, so what it is for is in the conversation below."
    key = m.group(1)
    if tracker["type"] == "github":
        n = issue_number(key)
        return (f"{key} is issue #{n} of {tracker['repo']}. Read it and its comments first: "
                f"`gh issue view {n} -R {tracker['repo']} --comments`. The work is still what it says.")
    return (f"{key} is a Jira ticket. Read it and its comments first (getJiraIssue through {jira_mcp()}, or your Jira tool). "
            "The work is still what it says.")


def work_section(repo: str, path: Path, files: list[str]) -> str:
    """What was done, from git (never from memory): the branch's commits since
    its base, what is not committed, and the files the agent edited."""
    branch = git_out("branch", "--show-current", cwd=path) or "(detached)"
    target = base_branch(ticket_base(repo), branch) if branch != "(detached)" else "main"
    since = f"origin/{target}" if git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{target}", cwd=path) else target
    count = git_count(f"{since}..HEAD", path)
    log = git_out("log", "--format=- %h %s (%ar)", "-15", f"{since}..HEAD", cwd=path)
    out = [f"Branch {branch}, base {target}: /finish-ticket rebases on it and opens the PR against it."]
    out.append(f"\nIts {count} commit(s) since {target}, newest first:\n\n{log}" + (f"\n- ... and {count - 15} older" if count > 15 else "")
               if count else f"\nNo commits since {target} yet.")
    dirty = git_out("status", "--porcelain", cwd=path).splitlines()
    if dirty:
        shown = "\n".join(f"    {l}" for l in dirty[:20]) + (f"\n    ... and {len(dirty) - 20} more" if len(dirty) > 20 else "")
        out.append(f"\nNot committed yet (left exactly as it was, yours to carry on):\n\n{shown}")
    else:
        out.append("\nNothing uncommitted.")
    if files:
        rel = edited_relative(files, str(path))
        out.append("\nFiles it edited in the session: " + ", ".join(rel[-30:]) + ".")
    return "\n".join(out)


def switch_note(repo: str, path: Path, from_kind: str | None, to_kind: str, conv: dict | None, screen: str,
                budget: int, transcript: Path | None = None) -> str:
    """The new agent's first read after grove switch-agent: the ticket, what was
    done, the conversation, what is open, and how to carry on."""
    from_name = agent_name_of(from_kind) if from_kind else "the previous agent"
    to_name = agent_name_of(to_kind)
    files = (conv or {}).get("files") or []
    same = from_kind == to_kind
    lead = (f"You take over this change from an earlier {from_name} session" if same else
            f"You ({to_name}) take over this change from {from_name}") + (
        ", which worked on it in this same worktree until now: grove stopped it and started you. Nothing on disk moved: "
        "the commits and uncommitted changes are exactly as it left them. The user should not have to repeat anything: "
        "what they asked and what was said is below.")
    return f"""# {path.name} ({repo}): switched from {from_name} to {to_name}

{lead}

## The ticket

{ticket_section(repo, path.name)}

## What was done

{work_section(repo, path, files)}

{conversation_text(conv, screen, from_name, budget, transcript)}
## Carry on

1. Read the ticket (if it has one), then the commits and the uncommitted diff (git log -p, git diff) as far as you need.
2. Say in a few lines where the work stands and what is next, then carry on. Do not ask the user for what is already above.
3. Follow the repo's conventions (its CLAUDE.md or AGENTS.md). Commit as you go; /finish-ticket, when the user asks, opens the PR.
4. Never ask for a secret in chat or echo one: use `grove secret run --env NAME=op://Grove/item/field -- <command>`.
"""


def agent_conversation(path: Path, pane: dict | None, kind: str | None) -> tuple[dict | None, str, Path | None]:
    """(conversation, terminal end, transcript) of the agent in the worktree:
    Claude Code's transcript (its pane's session, else the folder's newest),
    else the end of its pane's terminal."""
    conv, transcript, screen = None, None, ""
    if kind in (None, "claude"):
        transcript = claude_transcript(path, pane.get("session") if pane else None)
        if transcript:
            conv = read_claude_conversation(transcript)
    if not (conv and conv["turns"]) and pane:
        screen = herdr_screen(pane["pane_id"])
    return conv, screen, transcript


def cmd_switch_agent(a) -> None:
    """grove switch-agent [[<repo>] <folder>] <agent> [--model M] [--budget N]:
    stop the agent in the worktree's herdr workspace and start <agent> there,
    with a switch note as its start prompt. Inside herdr only; --note-only
    writes the note and starts nothing (anywhere)."""
    # The agent is the last positional: [[<repo>] <folder>] come before it.
    pos = [x for x in (a.repo, a.target, a.agent) if x is not None]
    if not pos:
        raise Fail(f"grove switch-agent [[<repo>] <folder>] <agent>: the agent is one of {', '.join(offered_agents())}.")
    *where, kind = pos
    repo, target = worktree_args(*(where + [None] * (2 - len(where))), "switch-agent")
    to_kind = check_agent(kind, "the agent")
    path = find_worktree(repo, target)
    if re.match(r"^review-PR[0-9]+$", path.name, re.I):
        raise Fail(f"{path.name} is a review checkout: start its review again with the agent you want (grove new-review).")
    budget = a.budget if a.budget and a.budget > 0 else SWITCH_BUDGET
    in_herdr = bool(herdr_bin())
    if not in_herdr and not a.note_only:
        raise Fail("grove switch-agent stops and starts agents through herdr: run it in a herdr pane "
                   "(or --note-only, to write the switch note and start the new agent yourself).")
    spaces, panes = (herdr_scan(repo, path) or ([], [])) if in_herdr else ([], [])
    panes = task_panes(panes, path)
    own_ws = {w["workspace_id"] for w in spaces}
    agents = [p for p in panes if p.get("agent") and p["workspace_id"] in own_ws]
    old = None
    if agents:
        # The one that least needs attention: an idle one if there is one.
        agents.sort(key=lambda p: AGENT_RANK.index(p["status"]) if p["status"] in AGENT_RANK else len(AGENT_RANK))
        old = agents[-1]
        mine = old["pane_id"] == os.environ.get("HERDR_PANE_ID")
        if old["status"] in ("working", "blocked") and not (mine or a.force or a.note_only):
            raise Fail(f"The {old['agent']} in \"{old['workspace']}\" is "
                       f"{'working' if old['status'] == 'working' else 'waiting at a prompt'}: let it finish its turn "
                       "(or answer it), then switch; --force switches it anyway.")
    from_kind = old["agent"] if old else recorded_agent(path)
    from_kind = from_kind if from_kind in AGENTS else None
    step(f"1/3 the switch note for {agent_name_of(to_kind)}")
    conv, screen, transcript = agent_conversation(path, old, from_kind)
    if from_kind is None and conv and conv["turns"]:
        from_kind = "claude"  # its transcript is Claude Code's
    text = switch_note(repo, path, from_kind, to_kind, conv, screen, budget, transcript)
    brief = write_grove_brief(f"{repo}-{path.name}-switch", text)
    turns = len((conv or {}).get("turns") or [])
    print(f"  {brief}  ({len(text)} characters; " + (f"{turns} message(s) in the transcript {transcript})" if turns else
                                                    "from the terminal's end)" if screen else "no conversation found)"))
    prompt = brief_prompt(brief)
    if a.note_only:
        ok("Switch note written; nothing stopped or started (--note-only).")
        print(f"  Start {agent_name_of(to_kind)} in {path} and tell it: \"{prompt}\"")
        return
    model = a.model or (default_model() if to_kind == default_agent() else None)
    if not spaces:
        step("2/3 no herdr workspace is open there: nothing to stop")
        step("3/3 open one")
        if not herdr_open(repo, path, "3/3", focus=True, model=model, prompt=prompt, agent=to_kind):
            raise Fail(f"herdr would not open a workspace for {path}. Start {agent_name_of(to_kind)} there yourself: \"{prompt}\"")
        return
    anchor = old or next((p for p in panes if p["workspace_id"] in own_ws), None)
    if anchor is None:
        raise Fail(f"herdr shows no pane in {path}'s workspace {spaces[0]['workspace_id']}: grove close {repo} {path.name}, "
                   f"then grove switch-agent {repo} {path.name} {to_kind} opens one.")
    entry = find_repo(repo) if accounts_config() else None
    account = account_env(entry, to_kind) if entry else []  # refuses an account that is not signed in
    agent_args, agent_env = agent_command(to_kind, model, prompt, path=path)
    agent_env = [*account, *agent_env]
    trust_for_account(path, to_kind, account_for(entry) if entry else None)
    try:
        # A new pane beside the old one first, so the workspace (and any other
        # pane in it, a server say) stays open while the old agent goes.
        step(f"2/3 start {agent_name_of(to_kind)}" + (f" on {model}" if model else "") + f" beside pane {anchor['pane_id']}")
        made = herdr("pane", "split", anchor["pane_id"], "--direction", "right", "--cwd", str(path), "--no-focus",
                     *[x for kv in agent_env for x in ("--env", kv)])
        pane = (made.get("pane") or made)["pane_id"]
        if why := pane_refusal(pane, account, to_kind):
            herdr("pane", "close", pane)
            raise Fail(f"Nothing was moved: {why}")
        # Run from the old agent's own pane (it was asked to switch itself),
        # closing that pane ends this command too: it goes last.
        mine = bool(old) and old["pane_id"] == os.environ.get("HERDR_PANE_ID")
        if old and not mine:
            herdr("pane", "close", old["pane_id"])
            print(f"  stopped the {old['agent']} in pane {old['pane_id']} (closed it)")
        taken = {x.get("name") for x in herdr("agent", "list")["agents"]}
        name = agent_name(path.name, taken)
        record_agent(path, to_kind)
        since = time.time()
        with account_recorded(path, to_kind, account_for(entry)["name"] if entry else None, pane):
            try:
                herdr("agent", "start", name, "--kind", to_kind, "--pane", pane, *(["--", *agent_args] if agent_args else []), timeout=60)
                print(f"  {to_kind} started in pane {pane} (agent {name}" + (f", on {model}" if model else "") + ")")
                if to_kind == "agy":
                    agy_begin(pane, agent_args, since)
            except HerdrError as e:
                if e.code != "agent_not_ready":
                    raise
                note(f"  {to_kind} started (agent {name}) and is waiting at a prompt: answer it in pane {pane}.")
    except HerdrError as e:
        raise Fail(f"herdr: {e}. The switch note is {brief}: start {agent_name_of(to_kind)} in {path} with \"{prompt}\".")
    step("3/3 done")
    ok(f"{path.name}: {agent_name_of(from_kind) if from_kind else 'its agent'} -> {agent_name_of(to_kind)}, briefed with {brief}.")
    if from_kind:
        dim(f"  The old session is kept: {resume_hint(from_kind)} (in {path}).")
    if mine:
        sys.stdout.flush()
        try:
            herdr("pane", "close", old["pane_id"])
        except HerdrError as e:
            warn(f"herdr: {e}: close pane {old['pane_id']} yourself.")


# --- commands: switch ------------------------------------------------------------
# Carry an active worktree or Desk session across unmodified official agent CLIs
# (claude, agy, opencode, codex, customAgents) and configured accounts with a
# provider-neutral handoff brief (<worktree_git_dir>/handoff.md for worktrees,
# ~/.grove/desk/state.md + handoff.md for Desk).

SWITCH_POLL_INTERVAL = 0.5
SWITCH_SETTLE_TIMEOUT = 30.0
SWITCH_BULK_TIME = 200.0   # seconds: a bulk switch starts no further session after this (the bridge ends it at 300), the rest is said


def desk_state_dir() -> Path:
    return STATE_DIR / "desk"


def pane_is_limited(screen: str, status: str = "", agent: str | None = None, now: float | None = None) -> bool:
    """True when the pane of a stopped agent (or one waiting out its limit itself) shows a real
    usage/rate/quota limit message: grove_limits decides, for every caller."""
    return sibling_module("grove_limits").limit_hit(screen, status, agent, now)


def pane_limit_state(screen: str, status: str = "", agent: str | None = None, now: float | None = None) -> str:
    """grove_limits.limit_state: "limited", "unclear" (a limit message whose reset time could be old or far ahead) or "not"."""
    return sibling_module("grove_limits").limit_state(screen, status, agent, now)


def resolve_switch_target(raw: str | None) -> tuple[str, str | None, Path]:
    """Resolve <worktree|desk> (or omitted cwd) to ('desk', None, DESK_ROOT) or
    ('worktree', repo, path)."""
    here = os.path.realpath(os.getcwd())
    desk_real = os.path.realpath(DESK_ROOT)
    dev_real = os.path.realpath(DEV_ROOT)

    if raw is None:
        if here == desk_real or _inside(here, desk_real):
            return "desk", None, DESK_ROOT
        repo, target = worktree_args(None, None, "switch")
        return "worktree", repo, find_worktree(repo, target)

    token = raw.strip()
    if token.lower() == "desk":
        return "desk", None, DESK_ROOT

    candidate = Path(token)
    if candidate.exists():
        real = os.path.realpath(candidate)
        if real == desk_real or _inside(real, desk_real):
            return "desk", None, DESK_ROOT
        if _inside(real, dev_real):
            parts = Path(real).relative_to(dev_real).parts
            if len(parts) >= 2 and parts[1] != "main":
                return "worktree", parts[0], DEV_ROOT / parts[0] / parts[1]
            raise Fail(f"{candidate} is not a worktree (main is the base clone).")

    if "/" in token or "\\" in token:
        repo_part, folder_part = re.split(r"[/\\]", token, maxsplit=1)
        if repo_part and folder_part:
            return "worktree", repo_part, find_worktree(repo_part, folder_part)

    if _inside(here, dev_real):
        parts = Path(here).relative_to(dev_real).parts
        if parts:
            try:
                return "worktree", parts[0], find_worktree(parts[0], token)
            except Fail:
                pass

    exact: list[tuple[str, Path]] = []
    keyed: list[tuple[str, Path]] = []
    for r in board_repos():
        for p, _ in open_worktrees(r):
            if p.name.lower() == token.lower():
                exact.append((r, p))
            elif re.match(rf"^{re.escape(token)}[-_]", p.name, re.I):
                keyed.append((r, p))
    matches = exact or keyed
    if len(matches) == 1:
        return "worktree", matches[0][0], matches[0][1]
    if len(matches) > 1:
        listed = ", ".join(f"{r}/{p.name}" for r, p in matches)
        raise Fail(f"'{token}' matches multiple worktrees ({listed}); pass <repo>/<folder>.")
    raise Fail(f"No worktree '{token}' found (give <repo>/<folder>, a unique folder/key, or 'desk').")


def _safe_herdr_screen(pane_id: str, lines: int = SCREEN_LINES) -> str:
    """Read pane terminal tail, returning '' on HerdrError."""
    try:
        return herdr_screen(pane_id, lines=lines)
    except HerdrError:
        return ""


def desk_herdr_scan() -> tuple[list[dict], list[dict]] | None:
    """Return (workspaces, panes) for the Desk session, or None (with warning) on HerdrError."""
    try:
        spaces = [w for w in herdr("workspace", "list")["workspaces"]
                  if (w.get("label") or "").strip().lower() == "desk"]
        return spaces, panes_in(herdr_panes(), DESK_ROOT, spaces)
    except HerdrError as e:
        warn(f"herdr: {e}")
        return None


def switch_from_matches(pane: dict, from_kind: str, recorded: str | None) -> bool:
    """True if pane is running from_kind (matching either pane['agent'] or herdrStartKind)."""
    agent = pane.get("agent")
    if not agent or helper_pane(pane):
        return False
    if agent == from_kind:
        return True
    hk = herdr_start_kind(from_kind) if from_kind in agent_specs() else None
    if hk and agent == hk and (recorded in (None, from_kind)):
        return True
    return False


def claude_transcript_any(path: Path, session: str | None) -> Path | None:
    """Find a Claude Code transcript for path in its repo's account folder or any
    other configured Claude Code home."""
    found = claude_transcript(path, session)
    if found:
        return found
    folder_name = claude_project_folder(str(path))
    for home in claude_homes():
        projects = home / "projects"
        if session and re.match(r"^[0-9a-fA-F-]{36}$", session):
            hit = next((p for p in projects.glob(f"*/{session}.jsonl") if p.is_file()), None)
            if hit:
                return hit
        folder = projects / folder_name
        try:
            files = [p for p in folder.glob("*.jsonl") if p.is_file()]
        except OSError:
            files = []
        if files:
            return max(files, key=lambda p: p.stat().st_mtime)
    return None


def worktree_issue_pr_state(repo: str, path: Path, branch: str) -> str:
    """Best-effort issue and PR state for a worktree handoff brief."""
    lines: list[str] = []
    entry = find_repo(repo)
    tracker = entry_tracker(entry) if entry else None
    m = re.match(r"^([A-Z][A-Z0-9]+-[0-9]+)[-_]", path.name)
    if path.name.startswith("quick-") or not m or not tracker:
        lines.append("- Ticket: none (quick change)")
    else:
        key = m.group(1)
        if tracker["type"] == "github":
            n = issue_number(key)
            issue, why = gh_json(["issue", "view", n, "-R", tracker["repo"], "--json", "number,title,state,url"])
            if issue:
                lines.append(f"- Issue: #{issue.get('number', n)} ({issue.get('state', 'OPEN')}): {issue.get('title', '')} ({issue.get('url', '')})")
            else:
                lines.append(f"- Issue: {key} (#{n} of {tracker['repo']}; status unavailable: {why})")
        else:
            hdr = jira_headers()
            if hdr:
                status, summary = jira_status(key, hdr)
                lines.append(f"- Ticket: {key} ({status}): {summary}")
            else:
                lines.append(f"- Ticket: {key} (Jira credentials not set; read via {jira_mcp()})")
    if branch != "(detached)":
        prs, why = repo_prs(repo, [branch])
        pr = prs.get(branch)
        if pr:
            extras = [pr.get("state", "OPEN")]
            if pr.get("isDraft"):
                extras.append("draft")
            if pr.get("reviewDecision"):
                extras.append(pr["reviewDecision"].lower())
            lines.append(f"- PR: #{pr.get('number')} ({', '.join(extras)}): {pr.get('title', '')} ({pr.get('url', '')})")
        elif why:
            lines.append(f"- PR: status unavailable ({why})")
        else:
            lines.append(f"- PR: none open for {branch}")
    return "\n".join(lines)


def worktree_handoff_path(path: Path) -> Path:
    """<worktree_git_dir>/handoff.md, kept out of git status."""
    gitdir = git_out("rev-parse", "--absolute-git-dir", cwd=path)
    if not gitdir:
        raise Fail(f"{path} is not a git worktree.")
    return Path(gitdir) / "handoff.md"


def state_file_path(kind: str, path: Path) -> Path:
    """The state file the agent that has the work keeps: <worktree git dir>/state.md, ~/.grove/desk/state.md for the Desk."""
    return desk_state_dir() / "state.md" if kind == "desk" else worktree_handoff_path(path).with_name("state.md")


def write_private(path: Path, text: str) -> None:
    """Written whole and swapped in (a crash leaves the old file or the new), readable by the user only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # 0600 from the start: never readable, even for a moment
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    try:
        os.chmod(tmp, 0o600)   # a leftover .tmp from a crash keeps its old mode otherwise
    except OSError:
        pass
    os.replace(tmp, path)


def age_text(seconds: float) -> str:
    seconds = max(0, int(seconds))
    for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= n:
            return f"{seconds // n} {unit}{'s' if seconds // n != 1 else ''}"
    return "under a minute"


def state_section(kind: str, folder: Path, transcript: Path | None, now: float | None = None) -> str:
    """The handoff's first section: the agent's state.md as it is, how old it is, and whether the work moved on after it
    (a later commit or message): then the new agent checks it against git before acting."""
    now = time.time() if now is None else now
    try:
        p = state_file_path(kind, folder)
        text = p.read_text(encoding="utf-8").strip() if p.is_file() else ""
        written = p.stat().st_mtime if text else None
    except (OSError, Fail):
        text, written = "", None
    if not text:
        return ("## State\n\nThe previous agent kept no state file, so nothing here says what it decided or planned: "
                "rely on the sections below, and ask the user when a decision is unclear.")
    seen = []
    last_commit = None
    if kind != "desk":
        out = git_out("log", "-1", "--format=%ct", cwd=folder)
        last_commit = float(out) if out and out.strip().isdigit() else None
        if last_commit:
            seen.append(f"last commit {age_text(now - last_commit)} ago")
    last_msg = None
    try:
        last_msg = transcript.stat().st_mtime if transcript else None
    except OSError:
        pass
    if last_msg:
        seen.append(f"last message {age_text(now - last_msg)} ago")
    stale = any(t and t > written for t in (last_commit, last_msg))
    line = f"State written {age_text(now - written)} ago" + (f" ({', '.join(seen)})" if seen else "") + "."
    if stale:
        line += " The work moved on after it was written: check it against git before acting."
    return f"## State (kept by the previous agent)\n\n{line}\n\n{text}"


STATE_PROMPT = ("Keep your state file current: `grove state set` replaces it from stdin (the whole text), `grove state show` reads it. It holds the goal, "
                "the user's decisions and limits in their own words, what is done, what runs now, the next step, what must not be touched, "
                "open questions; update it after a decision, a finished step and before a long wait. Never put a secret in it.")


def state_prompt() -> str:
    """STATE_PROMPT while config.json has "failover", else nothing: grove tells no agent about it for a user without failover."""
    return (" " + STATE_PROMPT) if config_data().get("failover") is not None else ""


def cmd_state(a) -> None:
    """grove state [show|path|set] [--target <worktree|desk>]: the state file the agent that has the work keeps up to date."""
    kind, _, path = resolve_switch_target(a.target)
    p = state_file_path(kind, path)
    if a.action == "path":
        print(p)
    elif a.action == "set":
        text = sys.stdin.read()
        if not text.strip():
            raise Fail("grove state set: the text is empty; not replacing the state file.")
        write_private(p, text.rstrip() + "\n")
        ok(f"State written to {p}.")
    else:
        print(p.read_text(encoding="utf-8") if p.is_file() else f"(no state file yet: {p})", end="")


def instruction_files(folder: Path) -> list[Path]:
    """The instruction files that exist for an agent working in folder: its CLAUDE.md and AGENTS.md, and the user's global
    CLAUDE.md. The next provider may not load them by itself, so the handoff names them."""
    found = [folder / "CLAUDE.md", folder / "AGENTS.md", Path.home() / ".claude" / "CLAUDE.md"]
    return [f for f in found if f.is_file()]


def carry_on_rules(folder: Path) -> str:
    """The lines every handoff's "Carry on" ends with: the instruction files to read, and what did not survive the move."""
    files = instruction_files(folder)
    return (("Read the instruction files that apply here, the new agent may not load them by itself: " + ", ".join(f"`{f}`" for f in files) + ".\n")
            if files else "") + \
        "The previous agent's background tasks, timers and scheduled wake-ups are gone with it: start again any that are still needed.\n"


def render_worktree_handoff(repo: str, path: Path, from_kind: str | None, to_kind: str,
                            to_acct: dict | None, conv: dict | None, screen: str,
                            budget: int, transcript: Path | None = None) -> str:
    """Render provider-neutral handoff.md for a worktree."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    from_name = agent_name_of(from_kind) if from_kind else "previous agent"
    to_name = agent_name_of(to_kind)
    branch = git_out("branch", "--show-current", cwd=path) or "(detached)"
    target = base_branch(ticket_base(repo), branch) if branch != "(detached)" else "main"
    since = f"origin/{target}" if git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{target}", cwd=path) else target
    count = git_count(f"{since}..HEAD", path)
    log = git_out("log", "--format=- %h %s (%ar)", "-15", f"{since}..HEAD", cwd=path) if count else ""
    if not log:
        recent = git_out("log", "--format=- %h %s (%ar)", "-5", "HEAD", cwd=path)
        commits_block = f"No commits since {target} yet.\n\nLatest on {branch}:\n{recent}" if recent else f"No commits since {target} yet."
    else:
        commits_block = f"{count} commit(s) since {target} (newest first):\n\n{log}" + (f"\n- ... and {count - 15} older" if count > 15 else "")

    dirty = git_out("status", "--porcelain", cwd=path).splitlines()
    status_block = ("Clean working tree." if not dirty else
                    "Uncommitted changes (preserved in place):\n\n" +
                    "\n".join(f"    {l}" for l in dirty[:30]) +
                    (f"\n    ... and {len(dirty) - 30} more" if len(dirty) > 30 else ""))

    files = (conv or {}).get("files") or []
    edited_block = ("\nEdited in session: " + ", ".join(edited_relative(files, str(path))[-30:]) + ".") if files else ""
    acct_line = f"\n- Account: {to_acct['name']}" if to_acct and to_acct.get("name") else ""

    sections = [
        f"# Handoff: {path.name} ({repo})\n\n"
        f"- From: {from_name}\n- To: {to_name}{acct_line}\n- Branch: {branch} (base: {target})\n- Updated: {now}",
        state_section("worktree", path, transcript),
        f"## Issue & PR state\n\n{worktree_issue_pr_state(repo, path, branch)}",
        f"## Git status\n\n{status_block}",
        f"## Recent commits\n\n{commits_block}{edited_block}",
    ]
    if (conv or {}).get("turns"):
        sections.append(f"## Session context\n\n{conversation_text(conv, '', from_name, budget, transcript)}")
    if screen.strip():
        tail = "\n".join(screen.strip().splitlines()[-80:])[-min(budget, 8000):]
        sections.append(f"## Outgoing pane tail\n\n```\n{tail}\n```")
    sections.append(
        "## Carry on\n\n"
        "1. Commits and uncommitted changes in this worktree are untouched; inspect `git status` / `git diff` / `git log` as needed.\n"
        "2. Continue directly from where the previous agent left off without asking the user to repeat themselves.\n"
        "3. Follow the repo's conventions (`CLAUDE.md` / `AGENTS.md`).\n"
        + carry_on_rules(path)
    )
    return "\n\n".join(sections).rstrip() + "\n"


def write_desk_handoff(from_kind: str | None, to_kind: str, to_acct: dict | None,
                       conv: dict | None, screen: str, budget: int,
                       transcript: Path | None = None, folder: Path | None = None) -> tuple[Path, Path]:
    """Write ~/.grove/desk/handoff.md for a Desk session: the agent's state.md first, then what grove found out.
    state.md itself is the agent's: grove never writes it (grove state)."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ddir = desk_state_dir()
    ddir.mkdir(parents=True, exist_ok=True)
    state_path = ddir / "state.md"
    handoff_path = ddir / "handoff.md"

    notes_dir = DESK_ROOT / "notes"
    recent_notes: list[str] = []
    if notes_dir.is_dir():
        try:
            files = sorted((p for p in notes_dir.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
            recent_notes = [f"- {p.name}" for p in files[:15]]
        except OSError:
            pass

    open_trees: list[str] = []
    for r in board_repos():
        for p, b in open_worktrees(r):
            open_trees.append(f"- {r}/{p.name} ({b})")

    from_name = agent_name_of(from_kind) if from_kind else "previous agent"
    to_name = agent_name_of(to_kind)
    acct_name = to_acct["name"] if to_acct and to_acct.get("name") else "default"
    folder = folder or DESK_ROOT   # where the session runs: a Desk session may be somewhere else, with its own instructions

    qs = open_questions((conv or {}).get("turns") or [])
    handoff_parts = [
        f"# Desk Handoff\n\n- From: {from_name}\n- To: {to_name}\n- Account: {acct_name}\n- Updated: {now}\n- State: {state_path}\n- Folder: {folder}",
        state_section("desk", folder, transcript),
        "## Recent desk notes\n\n" + ("\n".join(recent_notes) if recent_notes else "- (none)"),
        "## Open worktrees\n\n" + ("\n".join(open_trees[:30]) if open_trees else "- (none)"),
    ]
    if qs:
        handoff_parts.append("## Open questions from last session\n\n" + "\n".join(f"- {q}" for q in qs))
    if (conv or {}).get("turns"):
        handoff_parts.append(f"## Session context\n\n{conversation_text(conv, '', from_name, budget, transcript)}")
    if screen.strip():
        tail = "\n".join(screen.strip().splitlines()[-80:])[-min(budget, 8000):]
        handoff_parts.append(f"## Outgoing pane tail\n\n```\n{tail}\n```")
    handoff_parts.append(
        "## Carry on\n\n"
        f"1. Read `{state_path}`.\n"
        "2. Continue the Desk session from where the previous agent left off without asking the user to repeat themselves.\n"
        + carry_on_rules(folder)
    )
    write_private(handoff_path, "\n\n".join(handoff_parts).rstrip() + "\n")   # it holds the state file's text: for the user only
    try:
        (ddir / "agent").write_text(to_kind + "\n", encoding="utf-8")
    except OSError:
        pass
    return state_path, handoff_path


def _start_switched_agent(pane_id: str, name: str, to_kind: str, agent_args: list[str],
                          wid: str, model: str | None) -> None:
    """Start the target CLI in pane_id, supporting built-in and customAgents."""
    spec = agent_specs()[to_kind]
    if "custom" in spec:
        command = spec["custom"]["command"]
        if not spec["custom"]["herdrKind"]:
            herdr("pane", "run", pane_id, shell_line([*command, *agent_args]))
            print(f"  {to_kind} started in pane {pane_id} ({' '.join(command)})")
            return
        agent_args = [*command[1:], *agent_args]
    since = time.time()
    try:
        herdr("agent", "start", name, "--kind", herdr_start_kind(to_kind), "--pane", pane_id,
              *(["--", *agent_args] if agent_args else []), timeout=60)
        print(f"  {to_kind} started in pane {pane_id} (agent {name}" + (f", on {model}" if model else "") + ")")
        if herdr_start_kind(to_kind) == "agy":
            agy_begin(pane_id, agent_args, since)
    except HerdrError as e:
        if e.code != "agent_not_ready":
            raise
        note(f"  {to_kind} started (agent {name}) and is waiting at a prompt: answer it in workspace {wid}.")


SWITCH_CONFIRM_TIMEOUT = 6.0


def confirm_agent_stopped(pane_id: str, agent: str, label: str, timeout: float | None = None) -> None:
    """Fail unless the agent in pane_id is stopped and not counting down to continue by itself."""
    deadline = time.monotonic() + (SWITCH_CONFIRM_TIMEOUT if timeout is None else timeout)
    lim = sibling_module("grove_limits")
    while True:
        try:
            pane = next((p for p in herdr_panes() if p["pane_id"] == pane_id), None)
        except HerdrError as e:
            raise Fail(f"herdr: {e}: could not confirm the {agent} in {label} stopped; not switching.") from None
        if pane is None:
            return  # gone
        try:
            screen = herdr_screen(pane_id, lines=80)
        except HerdrError:
            screen = ""
        # An unreadable pane (an error, or nothing at all) cannot be confirmed: that is not "no countdown".
        if screen.strip() and pane["status"] != "working" and not lim.auto_resume_pending(screen):
            return
        if time.monotonic() >= deadline:
            raise Fail(f"Could not confirm the {agent} in {label} stopped (it is still {pane['status']} or counting down to continue): "
                       "not switching, so two agents never work in one worktree.")
        time.sleep(SWITCH_POLL_INTERVAL)


def confirm_pane_gone(pane_id: str, label: str) -> None:
    try:
        still = any(p["pane_id"] == pane_id for p in herdr_panes())
    except HerdrError as e:
        raise Fail(f"herdr: {e}: could not confirm the old agent's pane in {label} closed; not starting the new one.") from None
    if still:
        raise Fail(f"The old agent's pane {pane_id} in {label} is still open after closing it: not starting the new one.")


def switch_one(kind: str, repo: str | None, path: Path, to_kind: str, *,
               asked_account: str | None = None, model: str | None = None,
               yes: bool = False, wait: float = SWITCH_SETTLE_TIMEOUT,
               budget: int = SWITCH_BUDGET, expected_from: str | None = None,
               defer_close_mine: bool = False, verify_stopped: bool = False, log: str | None = "manual",
               resume_session: str | None = None, reuse_handoff: bool = False, folder: str | None = None) -> dict:
    """Safely switch a single worktree or Desk session to to_kind (and optional account).
    verify_stopped (failover): the outgoing agent is checked to be stopped, its automatic
    continue cancelled, before the new one starts, and its pane checked gone after; when
    that cannot be confirmed nothing is switched. log: how this move is recorded in the timeline
    ("manual", or None when the caller records it, as failover does). resume_session (failover's hand-back): the
    Claude Code session to bring back, when the new agent is claude and its transcript is there; else a fresh one.
    reuse_handoff (failover finishing a move that was cut short): the handoff the cut-short move wrote is kept, not
    rewritten from a pane that is gone. folder (a Desk session's, recorded before the move): where the new agent starts when
    the old pane, which would say, is gone."""
    to_kind = check_agent(to_kind, "--to")
    if kind == "worktree" and re.match(r"^review-PR[0-9]+$", path.name, re.I):
        raise Fail(f"{path.name} is a review checkout: start its review again with the agent you want (grove new-review).")
    if not (herdr_bin() or herdr_cli()):
        raise Fail("grove switch requires herdr on PATH (or HERDR_BIN_PATH).")

    entry = find_repo(repo) if repo else None
    acct, cfg = resolve_switch_account(entry, to_kind, asked_account)
    acct_subject = f"{repo or 'desk'} switching to account {acct['name']}" if acct else ""
    acct_env = account_env_for_account(acct, to_kind, acct_subject)

    mismatch = cross_scope_mismatch(entry, acct, cfg)
    if mismatch:
        choice = confirm_cross_scope(entry, acct["name"], mismatch[0], mismatch[1], yes=yes)
        if choice == "cancel":
            note(f"  cancelled switching {path.name}.")
            return {"status": "cancelled", "target": f"{repo}/{path.name}"}

    if kind == "desk":
        DESK_ROOT.mkdir(parents=True, exist_ok=True)
        scan = desk_herdr_scan()
        if scan is None:
            raise Fail("herdr could not inspect Desk.")
        spaces, panes = scan
        label = "desk"
    else:
        scan = herdr_scan(repo, path)
        if scan is None:
            raise Fail(f"herdr could not inspect {path}.")
        spaces, panes = scan
        label = herdr_label(repo, path.name)

    if kind != "desk":
        panes = task_panes(panes, path)
    own_ws = {w["workspace_id"] for w in spaces}
    agents = [p for p in panes if p.get("agent") and p["workspace_id"] in own_ws]
    old = None
    if agents:
        if expected_from:
            rec = recorded_agent(path) if kind == "worktree" else None
            matched = [p for p in agents if switch_from_matches(p, expected_from, rec)]
            if matched:
                agents = matched
        agents.sort(key=lambda p: AGENT_RANK.index(p["status"]) if p["status"] in AGENT_RANK else len(AGENT_RANK))
        old = agents[-1]

    # The new agent starts where the old one ran: a Desk session may run in any folder, and its instructions and memory go with it.
    where = next((Path(c) for c in [*((old or {}).get("cwds") or []), folder or ""] if kind == "desk" and c and Path(c).is_dir()), path)
    mine = bool(old) and old["pane_id"] == os.environ.get("HERDR_PANE_ID")
    if mine and verify_stopped:
        raise Fail("The agent to fail over is the one running this command: run grove failover outside it, so it can be confirmed stopped.")
    screen = _safe_herdr_screen(old["pane_id"], lines=SCREEN_LINES) if old else ""
    if old and not mine and old["status"] in ("working", "blocked") and not pane_is_limited(screen, old["status"], old["agent"]):
        deadline = time.monotonic() + max(0.0, wait)
        while time.monotonic() < deadline:
            time.sleep(SWITCH_POLL_INTERVAL)
            cur_spaces, cur_panes = (desk_herdr_scan() or (spaces, panes)) if kind == "desk" else (herdr_scan(repo, path) or (spaces, panes))
            cur_ws = {w["workspace_id"] for w in cur_spaces}
            refreshed = next((p for p in cur_panes if p["pane_id"] == old["pane_id"] and p["workspace_id"] in cur_ws), None)
            if refreshed is None:
                old = None
                break
            old = refreshed
            screen = _safe_herdr_screen(old["pane_id"], lines=SCREEN_LINES)
            if old["status"] not in ("working", "blocked") or pane_is_limited(screen, old["status"], old["agent"]):
                break
        if old and old["status"] in ("working", "blocked") and not pane_is_limited(screen, old["status"], old["agent"]):
            if not yes:
                raise Fail(f"The {old['agent']} in \"{old.get('workspace') or label}\" is still {old['status']} "
                           f"after waiting {wait:g}s: let it settle, or pass --yes to switch anyway.")
            warn(f"  {old['agent']} did not settle within {wait:g}s; proceeding (--yes).")

    if kind == "worktree":
        from_kind = (old["agent"] if old else None) or recorded_agent(path)
    else:
        desk_agent_file = desk_state_dir() / "agent"
        saved_desk = desk_agent_file.read_text(encoding="utf-8").strip() if desk_agent_file.is_file() else ""
        from_kind = (old["agent"] if old else None) or (saved_desk or None)

    conv, transcript = None, None
    if from_kind in (None, "claude"):
        transcript = claude_transcript_any(where, old.get("session") if old else None)
        if transcript:
            conv = read_claude_conversation(transcript)
    if old:
        screen = _safe_herdr_screen(old["pane_id"], lines=SCREEN_LINES)
        if not mine:
            try:
                # Cancel any outgoing CLI auto-resume timer so outgoing and incoming never collide.
                herdr("pane", "send-keys", old["pane_id"], "Escape")
            except HerdrError as e:
                if verify_stopped:
                    raise Fail(f"herdr: {e}: could not stop the {old['agent']} in {label}; not switching.") from None
            if verify_stopped:
                confirm_agent_stopped(old["pane_id"], old["agent"], label)

    if kind == "worktree":
        handoff_path = worktree_handoff_path(path)
        if not (reuse_handoff and handoff_path.is_file()):
            write_private(handoff_path, render_worktree_handoff(repo, path, from_kind, to_kind, acct, conv, screen, budget, transcript))
        prompt = f"Read {handoff_path} and continue from where the previous agent left off." + state_prompt()
    else:
        if reuse_handoff and (desk_state_dir() / "handoff.md").is_file():
            state_path, handoff_path = desk_state_dir() / "state.md", desk_state_dir() / "handoff.md"
        else:
            state_path, handoff_path = write_desk_handoff(from_kind, to_kind, acct, conv, screen, budget, transcript, folder=where)
        prompt = f"Read {handoff_path} and {state_path} and continue the Desk session from where the previous agent left off." + state_prompt()

    target_model = model or (default_model() if to_kind == default_agent() else None)
    mode = worktree_mode(repo, path) if repo else None
    trust_for_account(where, to_kind, acct)
    resumed = bool(resume_session) and to_kind == "claude" and claude_session_there(resume_session, acct)
    if resumed:
        # The original conversation, with its own context; the one-line prompt points it at what happened meanwhile.
        prompt = (f"You are back after a usage limit: another agent carried on meanwhile. Read {handoff_path} for what it did, "
                  "and check git before you go on." + state_prompt())
    if kind == "worktree" and (STATE_DIR / "helpers.json").exists():
        prompt += sibling_module("grove_helpers").lead_note(grove_module(), repo, path.name)
    agent_args, agent_env = agent_command(to_kind, target_model, prompt, mode,
                                          ["--resume", resume_session] if resumed else None, path=where)
    full_env = [*acct_env, *agent_env]

    try:
        if not spaces:
            made = herdr("workspace", "create", "--cwd", str(where), "--label", label,
                         *[x for kv in full_env for x in ("--env", kv)])
            wid, new_pane = made["workspace"]["workspace_id"], made["root_pane"]["pane_id"]
            if why := pane_refusal(new_pane, acct_env, herdr_start_kind(to_kind) or to_kind):
                herdr("workspace", "close", wid)
                raise Fail(f"{acct_subject}, but {why}")
            taken = {x.get("name") for x in herdr("agent", "list")["agents"]}
            name = agent_name(path.name if kind == "worktree" else "desk", taken)
            if kind == "worktree":
                record_agent(path, to_kind)
            with account_recorded(path, to_kind, acct["name"] if acct else None, new_pane) if kind == "worktree" else contextlib.nullcontext():
                _start_switched_agent(new_pane, name, to_kind, agent_args, wid, target_model)
        else:
            anchor = old or next((p for p in panes if p["workspace_id"] in own_ws), None)
            wid = spaces[0]["workspace_id"]
            env_args = [x for kv in full_env for x in ("--env", kv)]
            if anchor:
                made = herdr("pane", "split", anchor["pane_id"], "--direction", "right", "--cwd", str(where), "--no-focus", *env_args)
                new_pane = (made.get("pane") or made)["pane_id"]
            elif kind == "worktree" and helpers_of(repo, path, None):
                # Only helpers' tabs are left: never split one of theirs.
                new_pane = herdr("tab", "create", "--workspace", wid, "--cwd", str(where), "--no-focus", *env_args)["root_pane"]["pane_id"]
            else:
                raise Fail(f"herdr shows no pane in {path}'s workspace {spaces[0]['workspace_id']}.")
            if why := pane_refusal(new_pane, acct_env, herdr_start_kind(to_kind) or to_kind):
                herdr("pane", "close", new_pane)
                raise Fail(f"{acct_subject}, but {why}")   # before the old pane goes: nothing was moved
            if old and not mine:
                try:
                    herdr("pane", "close", old["pane_id"])
                    if verify_stopped:
                        confirm_pane_gone(old["pane_id"], label)
                except (HerdrError, Fail):
                    try:   # the old pane is not confirmed closed: the empty split pane must not stay for the next retry to add to
                        herdr("pane", "close", new_pane)
                    except HerdrError:
                        pass
                    raise
            taken = {x.get("name") for x in herdr("agent", "list")["agents"]}
            name = agent_name(path.name if kind == "worktree" else "desk", taken)
            if kind == "worktree":
                record_agent(path, to_kind)
            with account_recorded(path, to_kind, acct["name"] if acct else None, new_pane) if kind == "worktree" else contextlib.nullcontext():
                _start_switched_agent(new_pane, name, to_kind, agent_args, wid, target_model)
    except HerdrError as e:
        raise Fail(f"herdr: {e}. Handoff written to {handoff_path}: start {agent_name_of(to_kind)} in {path} with \"{prompt}\".")

    target_label = f"{repo}/{path.name}" if kind == "worktree" else "desk"
    acct_desc = f" ({acct['name']})" if acct and acct.get("name") else ""
    ok(f"{target_label}: {agent_name_of(from_kind) if from_kind else 'agent'} -> {agent_name_of(to_kind)}{acct_desc} (handoff: {handoff_path}).")
    if log:  # before the caller's own pane closes: that ends the process running grove
        failover_log({"event": "switch", "target": target_label, "from": from_kind, "to": to_kind,
                      "account": acct["name"] if acct else None, "via": log})
    close_pane = None
    if mine:
        if defer_close_mine:
            close_pane = old["pane_id"]
        else:
            sys.stdout.flush()
            try:
                herdr("pane", "close", old["pane_id"])
            except HerdrError as e:
                warn(f"herdr: {e}: close pane {old['pane_id']} yourself.")
    return {"status": "switched", "target": target_label, "from": from_kind, "to": to_kind, "resumed": resumed,
            "account": acct["name"] if acct else None, "handoff": str(handoff_path), "close_pane": close_pane}


def claude_session_there(session: str, acct: dict | None) -> bool:
    """A Claude Code transcript for session exists in the home the new claude will run in (its account's, else the launcher's):
    only then can it be resumed."""
    if not re.match(r"^[0-9a-fA-F-]{36}$", session or ""):
        return False
    home = (account_claude_dir(acct) if acct else None) or claude_homes()[0]
    try:
        return any(p.is_file() for p in (home / "projects").glob(f"*/{session}.jsonl"))
    except OSError:
        return False


def switch_candidates(from_kind: str, all_spaces: list[dict], all_panes: list[dict], *, repo: str | None = None,
                      scope: str | None = None, limited: bool = False, now: float | None = None,
                      unclear: list[str] | None = None) -> list[tuple[bool, str, str | None, Path]]:
    """The sessions running from_kind that a bulk switch (or a failover) would carry:
    (has_own_pane, 'worktree'|'desk', repo, path), review checkouts left out, optionally
    only those in a repo or scope and only those whose pane shows a usage limit."""
    own_pane_id = os.environ.get("HERDR_PANE_ID")
    candidates: list[tuple[bool, str, str | None, Path]] = []
    for r in board_repos(repo):
        if scope:
            entry = find_repo(r)
            if not entry or policy(entry)["scope"].lower() != scope.lower():
                continue
        for wt_path, _ in open_worktrees(r):
            if re.match(r"^review-PR[0-9]+$", wt_path.name, re.I):
                continue
            label = herdr_label(r, wt_path.name)
            ws_ids = {w["workspace_id"] for w in all_spaces if w.get("label") == label}
            if not ws_ids:
                continue
            rec = recorded_agent(wt_path)
            matching = [p for p in task_panes(all_panes, wt_path) if p["workspace_id"] in ws_ids and switch_from_matches(p, from_kind, rec)]
            if not matching:
                continue
            if limited and not any(pane_is_limited(_safe_herdr_screen(p["pane_id"], lines=80), p["status"], p["agent"], now) for p in matching):
                if unclear is not None and any(pane_limit_state(_safe_herdr_screen(p["pane_id"], lines=80), p["status"], p["agent"], now) == "unclear" for p in matching):
                    unclear.append(f"{r}/{wt_path.name}")
                continue
            has_own = bool(own_pane_id) and any(p["pane_id"] == own_pane_id for p in matching)
            candidates.append((has_own, "worktree", r, wt_path))

    if not repo and not scope:
        desk_ws_ids = {w["workspace_id"] for w in all_spaces if (w.get("label") or "").strip().lower() == "desk"}
        if desk_ws_ids:
            matching = [p for p in all_panes if p["workspace_id"] in desk_ws_ids and switch_from_matches(p, from_kind, None)]
            if matching and (not limited or any(pane_is_limited(_safe_herdr_screen(p["pane_id"], lines=80), p["status"], p["agent"], now) for p in matching)):
                has_own = bool(own_pane_id) and any(p["pane_id"] == own_pane_id for p in matching)
                candidates.append((has_own, "desk", None, DESK_ROOT))
    return candidates


def cmd_switch(a) -> None:
    """grove switch <worktree|desk> --to <agent> [--account <name>] [--yes]
    or grove switch --from <agent> --to <agent> [--scope <scope>] [--repo <repo>] [--limited] [--yes]."""
    budget = a.budget if a.budget and a.budget > 0 else SWITCH_BUDGET
    wait = a.wait if a.wait is not None and a.wait >= 0 else SWITCH_SETTLE_TIMEOUT

    if a.from_agent:
        if a.target is not None:
            raise Fail("grove switch: give either <worktree|desk> or --from <agent>, not both.")
        from_kind = check_agent(a.from_agent, "--from")
        to_kind = check_agent(a.to_agent, "--to")
        if not (herdr_bin() or herdr_cli()):
            raise Fail("grove switch requires herdr on PATH (or HERDR_BIN_PATH).")

        try:
            all_spaces = herdr("workspace", "list")["workspaces"]
            all_panes = herdr_panes()
        except HerdrError as e:
            raise Fail(f"herdr: {e}") from None

        candidates = switch_candidates(from_kind, all_spaces, all_panes, repo=a.repo, scope=a.scope, limited=a.limited)

        if not candidates:
            note(f"No active {agent_name_of(from_kind)} sessions matched" + (" (--limited)" if a.limited else "") + ".")
            return

        # Switch the caller's own candidate last and defer closing its pane until all others are done.
        candidates.sort(key=lambda c: c[0])
        switched, cancelled, failed = 0, 0, []
        deferred_close: list[str] = []
        began, left = time.monotonic(), 0
        for _, c_kind, c_repo, c_path in candidates:
            if switched + cancelled + len(failed) and time.monotonic() - began > SWITCH_BULK_TIME:
                left += 1
                continue
            try:
                res = switch_one(c_kind, c_repo, c_path, to_kind, asked_account=a.account, model=a.model,
                                 yes=a.yes, wait=wait, budget=budget, expected_from=from_kind,
                                 defer_close_mine=True)
                if res["status"] == "cancelled":
                    cancelled += 1
                else:
                    switched += 1
                    if res.get("close_pane"):
                        deferred_close.append(res["close_pane"])
            except Fail as e:
                label = f"{c_repo}/{c_path.name}" if c_repo else "desk"
                warn(f"  {label}: {e}")
                failed.append((label, str(e)))
        if left:
            failed.append(("bulk switch", f"out of time, {left} left: run it again for them"))
        ok(f"Bulk switch complete: {switched} switched, {cancelled} cancelled, {len(failed)} failed.")
        if deferred_close:
            sys.stdout.flush()
            for pid in deferred_close:
                try:
                    herdr("pane", "close", pid)
                except HerdrError as e:
                    warn(f"herdr: {e}: close pane {pid} yourself.")
        if failed:
            raise Fail("; ".join(f"{lbl}: {msg}" for lbl, msg in failed))
        return

    if a.scope or a.repo or a.limited:
        raise Fail("grove switch: --scope, --repo, and --limited require --from <agent>.")
    c_kind, c_repo, c_path = resolve_switch_target(a.target)
    switch_one(c_kind, c_repo, c_path, a.to_agent, asked_account=a.account, model=a.model,
               yes=a.yes, wait=wait, budget=budget)


# --- commands: failover ----------------------------------------------------------
# Opt-in, and only the owner's own list. config.json's "failover" says, per scope or
# repo, where a session goes when its agent hits a usage limit, and whether it comes
# back once the limit has had time to reset:
#   "failover": {"rules": [{"from": "claude", "to": "agy", "scope": "work", "repo": "demo",
#                           "account": "other", "model": "m", "handBack": true, "handBackAfter": 300}]}
# (scope, repo, account, model: optional; handBack and notify off unless true; handBackAfter in
# minutes, default 300.) Without "failover" nothing here does anything, and no provider
# or account outside a rule is ever used. grove failover sweeps once, or with --watch
# every --interval seconds, and moves a session only when grove_limits sees a real limit
# message in the pane of a stopped agent, as grove switch does, after confirming the old
# agent stopped. A worktree failed over stays failed over: a limit in the new agent too
# stops there with one notification, never back and forth. Hand-back waits until the
# failed-over agent's turn is finished.
# ~/.grove/failover.json says who has each worktree (written before a move, atomically, so
# a crash leaves "switching" for the next sweep to settle from the panes);
# ~/.grove/failover-log.jsonl is the timeline, one line per move.

FAILOVER_SWEEP = "failover-sweep.json"   # when the last sweep ended, and by what ({at, pid, watch})
FAILOVER_STATE = "failover.json"
FAILOVER_LOG = "failover-log.jsonl"
FAILOVER_HAND_BACK_AFTER = 300  # minutes: a 5-hour usage window
FAILOVER_RESET_MARGIN = 300     # seconds after a known reset before the hand-back
FAILOVER_RETURN_COOLDOWN = 60   # minutes after a hand-back before a limit may move the worktree again


def failover_command_account(kind: str, repo: str | None) -> dict | None:
    """The account of a worktree's repo when it has a command, else None (a Desk session, no accounts, a repo with none)."""
    if kind != "worktree" or not repo:
        return None
    try:
        cfg = accounts_config()
        entry = find_repo(repo) if cfg else None
        acct = account_for(entry, cfg) if entry else None
    except Fail:
        return None
    return acct if acct and acct.get("command") else None


def failover_rules() -> list[dict]:
    """config.json's "failover" rules, checked ([] when there is no "failover")."""
    raw = config_data().get("failover")
    if raw is None:
        return []
    where = f'{CONFIG_PATH}: "failover"'
    rules = raw.get("rules") if isinstance(raw, dict) else None
    if not isinstance(rules, list) or not rules:
        raise Fail(f'{where} must be {{"rules": [{{"from": "claude", "to": "agy"}}, ...]}}.')
    accounts = (accounts_config() or {}).get("accounts") or {}
    out = []
    for i, r in enumerate(rules):
        here = f"{where}, rule {i + 1}"
        if not isinstance(r, dict):
            raise Fail(f"{here}: must be an object.")
        for k in r:
            if k not in ("from", "to", "scope", "repo", "account", "model", "handBack", "handBackAfter", "notify"):
                raise Fail(f'{here}: unknown key "{k}".')
        for k in ("from", "to"):
            if not isinstance(r.get(k), str):
                raise Fail(f'{here}: "{k}" is an agent ({", ".join(AGENTS)}).')
        frm, to = check_agent(r["from"], f'{here} "from"'), check_agent(r["to"], f'{here} "to"')
        if frm == to and not r.get("account"):
            raise Fail(f'{here}: "from" and "to" are both {frm}: name an "account" to fail over across accounts.')
        after = r.get("handBackAfter", FAILOVER_HAND_BACK_AFTER)
        if isinstance(after, bool) or not isinstance(after, (int, float)) or after < 0:
            raise Fail(f'{here}: "handBackAfter" is minutes, a number.')
        for k in ("scope", "repo", "account", "model"):
            if k in r and not (isinstance(r[k], str) and r[k].strip()):
                raise Fail(f'{here}: "{k}" must be text.')
        if r.get("account") and r["account"] != "default" and r["account"] not in accounts:
            raise Fail(f'{here}: no account "{r["account"]}" in "accounts" ({", ".join(accounts) or "none"}).')
        for k in ("handBack", "notify"):
            if k in r and not isinstance(r[k], bool):
                raise Fail(f'{here}: "{k}" is true or false.')
        out.append({**r, "from": frm, "to": to, "handBack": r.get("handBack", False), "handBackAfter": after, "afterSet": "handBackAfter" in r, "notify": r.get("notify", False)})
    return out


def failover_key(kind: str, repo: str | None, path: Path | str) -> str:
    return f"{kind}|{repo or ''}|{path}"


def failover_label(item: dict) -> str:
    return f"{item['repo']}/{Path(item['path']).name}" if item.get("repo") else "desk"


def failover_state() -> dict[str, dict]:
    """Who has each failed-over worktree: {key: {kind, repo, path, owner, from, to, phase, at, ...}}."""
    p = STATE_DIR / FAILOVER_STATE
    try:
        data = read_json(p) if p.exists() else {}
    except Exception:  # noqa: BLE001
        return {}
    items = data.get("worktrees") if isinstance(data, dict) else None
    return {k: v for k, v in items.items() if isinstance(v, dict)} if isinstance(items, dict) else {}


def save_failover_state(items: dict[str, dict]) -> None:
    """Written whole and swapped in, so a crash leaves the old file or the new, never half."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_DIR / (FAILOVER_STATE + ".tmp")
    tmp.write_text(json.dumps({"worktrees": items}, indent=1), encoding="utf-8")
    os.replace(tmp, STATE_DIR / FAILOVER_STATE)


def failover_log(event: dict) -> None:
    """One line on the timeline (~/.grove/failover-log.jsonl); the file keeps its last 1000 lines."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log = STATE_DIR / FAILOVER_LOG
    try:
        if log.exists() and log.stat().st_size > 40_000:   # 1000 lines are never smaller than this
            lines = log.read_text(encoding="utf-8").splitlines()
            tail = lines[-999:]   # room for the line about to be written
            if len(lines) >= 1000:
                tmp = log.with_name(log.name + ".tmp")
                tmp.write_text("\n".join(tail) + "\n", encoding="utf-8")
                os.replace(tmp, log)   # swapped in whole, so a line appended meanwhile by another process is not lost to a half-written file
    except OSError:
        pass
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.time(), **event}) + "\n")


def failover_timeline(limit: int = 50) -> list[dict]:
    p = STATE_DIR / FAILOVER_LOG
    out: list[dict] = []
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
    return out


def failover_notify(title: str, body: str) -> None:
    try:
        mod = notify_module()
        mod.send(mod.build_message(title, body))
    except Exception:  # noqa: BLE001 - a notification never stops a sweep
        pass


def _failover_panes(item: dict) -> list[dict]:
    path = Path(item["path"])
    scan = desk_herdr_scan() if item["kind"] == "desk" else herdr_scan(item["repo"], path)
    if scan is None:
        raise HerdrError("unreadable", "herdr could not say what runs there")  # "don't know", never "no panes"
    panes = scan[1] if item["kind"] == "desk" else task_panes(scan[1], path)
    return [p for p in panes if p.get("agent")]


def failover_out_panes(spaces: list[dict], panes: list[dict], repo: str | None, path: Path, agent: str) -> list[str]:
    """The ids of the panes running agent in a worktree's (or the Desk's) workspace: the ones a move closes."""
    label = herdr_label(repo, path.name) if repo else "desk"
    ws = {w["workspace_id"] for w in spaces if (w.get("label") or "").strip().lower() == label.lower()}
    panes = task_panes(panes, path)
    return [p["pane_id"] for p in panes if p["workspace_id"] in ws and switch_from_matches(p, agent, None)]


def failover_folder(spaces: list[dict], panes: list[dict], path: Path, agent: str) -> str | None:
    """Where a Desk session's agent runs (its pane's folder), to start its successor there even when the pane is gone."""
    ws = {w["workspace_id"] for w in spaces if (w.get("label") or "").strip().lower() == "desk"}
    return next((c for p in panes if p["workspace_id"] in ws and switch_from_matches(p, agent, None) for c in p.get("cwds") or [] if Path(c).is_dir()), None)


def failover_screen(spaces: list[dict], panes: list[dict], repo: str | None, path: Path, agent: str) -> str:
    """The tail of the panes running agent in a worktree's (or the Desk's) workspace."""
    label = herdr_label(repo, path.name) if repo else "desk"
    ws = {w["workspace_id"] for w in spaces if (w.get("label") or "").strip().lower() == label.lower()}
    panes = task_panes(panes, path)
    return "\n".join(_safe_herdr_screen(p["pane_id"], lines=80) for p in panes
                     if p["workspace_id"] in ws and switch_from_matches(p, agent, None))


def failover_session(spaces: list[dict], panes: list[dict], repo: str | None, path: Path, agent: str) -> str | None:
    """The Claude Code session id of the pane running agent (claude) in a worktree's or the Desk's workspace, for a hand-back to resume."""
    if agent != "claude":
        return None
    label = herdr_label(repo, path.name) if repo else "desk"
    ws = {w["workspace_id"] for w in spaces if (w.get("label") or "").strip().lower() == label.lower()}
    panes = task_panes(panes, path)
    return next((p["session"] for p in panes if p["workspace_id"] in ws and p.get("session") and switch_from_matches(p, agent, None)), None)


FAILOVER_REVIVE_WITHIN = 3600   # seconds: a cut-short move's handoff older than this is not acted on


def failover_revive(item: dict, agent: str, back: bool, wait: float, now: float) -> bool:
    """Start `agent` in a worktree (or the Desk) where a cut-short move left nobody, from the handoff that move wrote,
    once. False (and nothing started) when there is no fresh handoff or the start does not go through."""
    try:
        path = Path(item["path"])
        handoff = (desk_state_dir() / "handoff.md") if item["kind"] == "desk" else worktree_handoff_path(path)
        if not handoff.is_file() or not 0 <= now - handoff.stat().st_mtime <= FAILOVER_REVIVE_WITHIN:
            return False
        switch_one(item["kind"], item["repo"], path, agent, asked_account=None if back else item.get("account"), yes=True, wait=wait,
                   log=None, reuse_handoff=True, resume_session=item.get("session") if back else None,
                   model=None if back else item.get("model"), folder=item.get("folder"))
        return True
    except (Fail, HerdrError, OSError) as e:
        warn(f"  {failover_label(item)}: could not restart {agent}: {e}")
        return False


def failover_sweep(*, dry_run: bool = False, wait: float = SWITCH_SETTLE_TIMEOUT, now: float | None = None) -> dict:
    """One pass. Returns {"failedOver", "handedBack", "stopped", "unclear", "errors"}: lists of labels
    (errors: messages). dry_run says what would move and writes nothing."""
    rules = failover_rules()
    now = time.time() if now is None else now
    res: dict = {"failedOver": [], "handedBack": [], "stopped": [], "unclear": [], "errors": []}
    if not rules:
        return res
    if not (herdr_bin() or herdr_cli()):
        raise Fail("grove failover requires herdr on PATH (or HERDR_BIN_PATH).")
    try:
        spaces, panes = herdr("workspace", "list")["workspaces"], herdr_panes()
    except HerdrError as e:
        raise Fail(f"herdr: {e}") from None
    state = failover_state()
    persist = (lambda: None) if dry_run else (lambda: save_failover_state(state))

    # A crash or reboot halfway left "switching" or "handing-back": the panes say who has the worktree.
    # A herdr that cannot be read says nothing: the item stays as it is for the next sweep.
    for key, item in list(state.items()):
        if item.get("phase") not in ("switching", "handing-back"):
            continue
        label = failover_label(item)
        try:
            found = _failover_panes(item)
        except HerdrError:
            continue
        back = item["phase"] == "handing-back"
        here, there = (item["from"], item["to"]) if back else (item["to"], item["from"])  # who it moves to, who it leaves
        if here == there:
            # Two accounts of one agent: the kind cannot say who has it, the pane that was to close can.
            old = set(item.get("outPane") or [])
            old_alive = any(p["pane_id"] in old for p in found)
            new_there = any(p["agent"] == here and p["pane_id"] not in old for p in found)
            moved, stayed = (not old_alive and new_there), (old_alive and not new_there)
            nobody = not old_alive and not new_there
            if old_alive and new_there:
                continue  # both: not for grove to settle
        else:
            running = {p["agent"] for p in found}
            moved, stayed, nobody = (here in running and there not in running), (there in running and here not in running), not running & {here, there}
        if moved:
            item["phase"], item["owner"] = ("returned", item["from"]) if back else ("failed-over", item["to"])
            item["at"] = now if back else item["at"]
            log_it = {"event": "settled", "target": label, "owner": item["owner"]}
            if item.get("notify") and not dry_run:   # the interrupted move did happen: said once, as a move is
                failover_notify(f"{label}: " + (f"back on {agent_name_of(item['owner'])}" if back else f"moved to {agent_name_of(item['owner'])}"),
                                "A move that was cut short went through; the agent carries on from the handoff.")
        elif stayed and back:
            item["phase"], item["owner"] = "failed-over", item["to"]   # the hand-back did not happen: it will be tried again
            log_it = {"event": "settled", "target": label, "owner": item["owner"]}
        elif stayed:
            del state[key]   # the failover did not happen: nothing is held, the next limit message starts it again
            log_it = {"event": "abandoned", "target": label, "owner": item["from"]}
        elif nobody and not found and not dry_run and failover_revive(item, here, back, wait, now):
            # Nobody had it, no agent of any kind runs there, and the handoff the cut-short move wrote is fresh: the agent
            # it was moving to is started once, by the same steps as any move. If that fails, the notice below is all there is.
            item["phase"], item["owner"] = ("returned", item["from"]) if back else ("failed-over", item["to"])
            item["at"] = now
            log_it = {"event": "settled", "target": label, "owner": item["owner"], "revived": True}
            if item.get("notify"):
                failover_notify(f"{label}: {agent_name_of(item['owner'])} restarted",
                                "A move was cut short and nobody was running: grove started the agent it was moving to, from the handoff.")
        elif nobody:
            # Nobody has it: said once, and a hand-back's worktree never moved on its own again.
            if back:
                item["phase"], item["owner"], item["at"] = "returned", None, now
            else:
                del state[key]
            log_it = {"event": "abandoned", "target": label, "owner": None}
            if not dry_run:
                failover_notify(f"{label}: no agent running", "A switch was interrupted and no agent is running there now. Start one by hand (grove open).")
        else:
            continue
        if not dry_run:
            failover_log(log_it)
    # Old news goes: a failover nobody hands back after its window, a hand-back after its cooldown, an
    # exhausted worktree after its window (hand-back or not), so one limit never turns failover off for good.
    for key, item in list(state.items()):
        age = (now - item["at"]) / 60
        if item["phase"] == "returned" and age >= FAILOVER_RETURN_COOLDOWN:
            del state[key]
        elif item["phase"] == "exhausted" and (now - item.get("exhaustedAt", item["at"])) / 60 >= item.get("after", FAILOVER_HAND_BACK_AFTER):
            del state[key]
        elif item["phase"] == "failed-over" and not item.get("handBack") and age >= item.get("after", FAILOVER_HAND_BACK_AFTER):
            del state[key]
    persist()

    # The agent that took over being limited too: said once, then left alone (whatever rules there are).
    for key, item in list(state.items()):
        if item["phase"] not in ("failed-over", "returned") or not item.get("owner"):
            continue
        label = failover_label(item)
        try:
            owned = [p for p in _failover_panes(item) if p["agent"] == item["owner"]]
        except HerdrError:
            continue
        if owned and any(pane_is_limited(_safe_herdr_screen(p["pane_id"], lines=80), p["status"], p["agent"], now) for p in owned):
            if label not in res["stopped"]:
                res["stopped"].append(label)
            if not dry_run:
                item["phase"], item["exhaustedAt"] = "exhausted", now
                persist()
                failover_log({"event": "stopped", "target": label, "agent": item["owner"]})
                failover_notify(f"{label}: out of usage everywhere",
                                f"{agent_name_of(item['owner'])} hit its limit too after the last switch. grove stopped switching it; "
                                "go on by hand (grove switch) when one has quota again.")

    just: set[str] = set()
    for rule in rules:
        for _, c_kind, c_repo, c_path in sorted(
                switch_candidates(rule["from"], spaces, panes, repo=rule.get("repo"), scope=rule.get("scope"), limited=True, now=now, unclear=res["unclear"]),
                key=lambda c: c[0]):
            key, label = failover_key(c_kind, c_repo, c_path), f"{c_repo}/{c_path.name}" if c_repo else "desk"
            held = state.get(key)
            if held:
                # The worktree already moved (or came back) and is limited again: stop, say so once.
                if held["phase"] != "exhausted" and not dry_run:
                    held["phase"], held["exhaustedAt"] = "exhausted", now
                    held["notified"] = True
                    persist()
                    failover_log({"event": "stopped", "target": label, "agent": rule["from"]})
                    failover_notify(f"{label}: out of usage everywhere",
                                    f"{agent_name_of(rule['from'])} hit its limit too after the last switch. grove stopped switching it; "
                                    "go on by hand (grove switch) when one has quota again.")
                    if label not in res["stopped"]:
                        res["stopped"].append(label)
                elif held["phase"] != "exhausted" and label not in res["stopped"]:
                    res["stopped"].append(label)
                continue
            account = rule.get("account") or ("default" if accounts_config() else None)
            own = failover_command_account(c_kind, c_repo)
            if own:
                # A repo on an account with a command keeps to it: no rule moves its work to another account or to an
                # agent the command does not stand for. Said once (the same refusal is not written again).
                if rule.get("account") and rule["account"] != own["name"]:
                    why = f'account {own["name"]} (its command) is where {label} runs, and the rule moves it to account {rule["account"]}'
                elif refusal := isolation_refusal(own, rule["to"]):
                    why = f"{label} is on account {own['name']}, which {refusal}"
                else:
                    why, account = None, own["name"]
                if why:
                    why = f"{why}: not moved"
                    last = next((x for x in reversed(failover_timeline(200)) if x.get("target") == label), {})
                    if not dry_run and (last.get("event"), last.get("why")) != ("refused", why):
                        warn(f"  {label}: {why}")
                        failover_log({"event": "refused", "target": label, "why": why})
                    continue
            if dry_run:
                res["failedOver"].append(label)
                continue
            resets = sibling_module("grove_limits").reset_time(
                failover_screen(spaces, panes, c_repo, c_path, rule["from"]), now, rule["from"])
            state[key] = {"kind": c_kind, "repo": c_repo, "path": str(c_path), "owner": rule["from"], "from": rule["from"],
                          "to": rule["to"], "phase": "switching", "at": now, "after": rule["handBackAfter"], "afterSet": rule["afterSet"],
                          "handBack": rule["handBack"], "notify": rule["notify"], "account": account, "resetsAt": resets,
                          "session": failover_session(spaces, panes, c_repo, c_path, rule["from"]),
                          "model": rule.get("model"), "folder": failover_folder(spaces, panes, c_path, rule["from"]) if c_kind == "desk" else None,
                          "fromAccount": ((account_for_path(c_path) or {}).get("name") or "default") if c_kind == "worktree" and accounts_config() else None,
                          "outPane": failover_out_panes(spaces, panes, c_repo, c_path, rule["from"])}
            persist()
            try:
                r = switch_one(c_kind, c_repo, c_path, rule["to"], asked_account=account, model=rule.get("model"),
                               yes=True, wait=wait, expected_from=rule["from"], verify_stopped=True, log=None)
            except Fail as e:
                warn(f"  {label}: {e}")
                res["errors"].append(f"{label}: {e}")
                last = next((x for x in reversed(failover_timeline(200)) if x.get("target") == label), {})
                if (last.get("event"), last.get("why")) != ("refused", str(e)):   # a refusal that repeats is written once
                    failover_log({"event": "refused", "target": label, "why": str(e)})
                if "not switching" in str(e) or "Could not confirm" in str(e):
                    del state[key]  # nothing was touched: the next sweep may try again
                else:
                    try:   # the old pane still there and no new agent beside it: nothing moved (a herdr that cannot be read says nothing)
                        found = _failover_panes(state[key])
                        old = set(state[key].get("outPane") or [])
                        if any(p["pane_id"] in old for p in found) and not any(p["agent"] == rule["to"] and p["pane_id"] not in old for p in found):
                            del state[key]
                    except HerdrError:
                        pass
                persist()  # else it stays "switching": the next sweep settles it from the panes
                continue
            state[key].update(phase="failed-over", owner=rule["to"], at=now)
            persist()
            res["failedOver"].append(label)
            just.add(key)
            failover_log({"event": "failover", "target": label, "from": rule["from"], "to": rule["to"], "account": r.get("account")})
            if rule["notify"]:
                failover_notify(f"{label}: moved to {agent_name_of(rule['to'])}",
                                f"{agent_name_of(rule['from'])} hit its limit. {agent_name_of(rule['to'])} carries on from the handoff"
                                + (f"; it goes back after the reset." if rule["handBack"] else "."))

    for key, item in list(state.items()):
        # The reset the CLI named, plus a margin, when it is known and the rule did not set handBackAfter itself; else the
        # window (default 300 minutes), and never before the reset.
        reset = item.get("resetsAt") or 0
        due = reset + FAILOVER_RESET_MARGIN if reset and not item.get("afterSet") else max(item["at"] + item["after"] * 60, reset)
        if key in just or item["phase"] != "failed-over" or not item.get("handBack") or now < due:
            continue
        label = failover_label(item)
        try:
            cur = [p for p in _failover_panes(item) if switch_from_matches(p, item["to"], None)]
        except HerdrError:
            continue
        if not cur:
            del state[key]  # someone moved it by hand
            failover_log({"event": "dropped", "target": label, "why": f"no {item['to']} left there"}) if not dry_run else None
            persist()
            continue
        if any(p["status"] != "idle" and p["status"] != "done" for p in cur):
            continue  # a turn is in progress (or it asks something): wait for the next sweep
        if dry_run:
            res["handedBack"].append(label)
            continue
        item["phase"] = "handing-back"   # written before the move: a crash leaves it for the next sweep to settle
        item["outPane"] = [p["pane_id"] for p in cur]   # the panes the move closes: how a same-agent hand-back is settled
        persist()
        try:
            back = switch_one(item["kind"], item["repo"], Path(item["path"]), item["from"], yes=True, wait=wait,
                              expected_from=item["to"], verify_stopped=True, log=None, resume_session=item.get("session"))
        except Fail as e:
            warn(f"  {label}: {e}")
            res["errors"].append(f"{label}: {e}")
            if "not switching" in str(e) or "Could not confirm" in str(e):
                item["phase"] = "failed-over"   # nothing was touched: tried again next sweep
            persist()
            continue
        item.update(phase="returned", owner=item["from"], at=now)
        persist()
        res["handedBack"].append(label)
        failover_log({"event": "handBack", "target": label, "from": item["to"], "to": item["from"], "resumed": back.get("resumed", False)})
        if item.get("notify"):
            failover_notify(f"{label}: back on {agent_name_of(item['from'])}",
                            "The limit has reset: " + ("the first conversation is resumed." if back.get("resumed") else "a fresh session carries on from the handoff."))
    persist()
    return res


class _Survivor:
    """A stream that goes quiet when its reader is gone (a sweep started by a bridge that has since exited, its output pipe
    closed): a message nobody reads must never stop a move halfway, nor make a started agent look like a failed start."""
    def __init__(self, stream):
        self._s = stream

    def _guard(self, name, *a):
        if self._s is not None:
            try:
                return getattr(self._s, name)(*a)
            except (BrokenPipeError, OSError, ValueError):
                self._s = None
        return 0 if name == "write" else None

    def write(self, text):
        return self._guard("write", text)

    def flush(self):
        return self._guard("flush")

    def isatty(self):
        return bool(self._s and getattr(self._s, "isatty", lambda: False)())

    def __getattr__(self, name):
        return getattr(self._s, name) if self._s is not None else (lambda *a, **k: None)


class SweepBusy(Exception):
    """Another sweep holds the lock: this one does not run (never two at once)."""


def failover_sweep_info() -> dict:
    """Whether a sweep runs now and when the last one ended: {"running", "pid", "at", "watch"} (at None: none yet)."""
    lock = STATE_DIR / "locks" / "failover.lock"
    pid = _read_lock_pid(lock)
    try:
        last = read_json(STATE_DIR / FAILOVER_SWEEP)
    except Exception:  # noqa: BLE001 - no such file, or not JSON: no sweep known
        last = {}
    last = last if isinstance(last, dict) else {}
    at = last.get("at")
    return {"running": bool(pid) and _pid_alive(pid), "pid": pid or None,
            "at": at if isinstance(at, (int, float)) and not isinstance(at, bool) else None, "watch": last.get("watch") is True}


def failover_sweep_once(a) -> dict | None:
    """One sweep under the lock (None when another sweep holds it), and a note of when it ended. A dry run
    touches nothing, so it takes no lock."""
    if a.dry_run:
        return failover_sweep(dry_run=True)
    busy = lambda pid: f"A failover sweep is already running (process {pid})."  # noqa: E731
    try:
        with pid_lock(STATE_DIR / "locks" / "failover.lock", busy, fail=SweepBusy):
            try:
                return failover_sweep()
            finally:
                try:   # the sweep ended, however it ended: someone is running failover
                    write_private(STATE_DIR / FAILOVER_SWEEP, json.dumps({"at": time.time(), "pid": os.getpid(), "watch": bool(a.watch)}))
                except OSError:
                    pass
    except SweepBusy:
        return None


def cmd_failover(a) -> None:
    """grove failover [--watch] [--interval S] [--dry-run] [--status] [--json]."""
    if a.status:
        state, log, sweep = failover_state(), failover_timeline(), failover_sweep_info()
        if a.json:
            print(json.dumps({"rules": failover_rules(), "worktrees": state, "timeline": log, "sweep": sweep}, indent=1))
            return
        if sweep["running"]:
            note(f"A sweep is running now (process {sweep['pid']}).")
        elif sweep["at"] is None:
            note("No sweep has run: nothing runs failover. Run the bridge on this machine, or grove failover --watch.")
        else:
            age = time.time() - sweep["at"]
            note(f"The last sweep ended {age_text(age)} ago" + (" (grove failover --watch)." if sweep["watch"] else "."))
            if age > 600:
                warn("  Over 10 minutes ago: nothing seems to be sweeping now. Is the bridge or grove failover --watch running?")
        if not state and not log:
            note("No failovers recorded.")
        for i in state.values():
            note(f"  {failover_label(i)}: {i['from']} -> {i['to']} ({i['phase']}, held by {i['owner']})")
        for e in log[-10:]:
            note(f"  {time.strftime('%Y-%m-%d %H:%M', time.localtime(e['at']))} {e['event']} {e.get('target', '')}")
        return
    if not a.dry_run:
        out, err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = _Survivor(out), _Survivor(err)
        try:
            return cmd_failover_sweeps(a)
        finally:
            sys.stdout, sys.stderr = out, err
    return cmd_failover_sweeps(a)


def cmd_failover_sweeps(a) -> None:
    if not failover_rules():
        raise Fail(f'{CONFIG_PATH} has no "failover": add {{"failover": {{"rules": [{{"from": "claude", "to": "agy"}}]}}}} to turn it on.')
    interval = max(5.0, a.interval)
    while True:
        try:
            res = failover_sweep_once(a)
        except (Fail, HerdrError) as e:
            if not a.watch:
                raise
            warn(f"failover: {e}; trying again in {interval:g}s.")   # a herdr restart does not end the watch
            time.sleep(interval)
            continue
        if res is None:
            if a.json:
                print(json.dumps({"busy": True}), flush=True)
            else:
                note("Another sweep is running: this one is skipped.")
            if not a.watch:
                return
            time.sleep(interval)
            continue
        if a.json:
            print(json.dumps(res), flush=True)
        else:
            for key, text in (("failedOver", "would fail over" if a.dry_run else "failed over"),
                              ("handedBack", "would hand back" if a.dry_run else "handed back"),
                              ("stopped", "limited again, left alone"),
                              ("unclear", "shows a limit whose reset time could be old or far ahead, so not switched")):
                if res[key]:
                    ok(f"{text}: {', '.join(res[key])}")
            if not any(res.values()):
                note("Nothing limited; nothing to hand back.")
        if not a.watch:
            if res["errors"]:
                raise Fail("; ".join(res["errors"]))
            return
        time.sleep(interval)


TIMELINE_MOVES = ("switch", "failover", "handBack", "settled", "abandoned")
TIMELINE_FIELDS = ("at", "event", "from", "to", "account", "via", "why", "agent", "owner")


def timeline_threads(only: str | None = None, limit: int = 500) -> list[dict]:
    """One thread per Desk or worktree, across providers: every move grove made there, oldest
    first (a manual switch, a failover, a hand-back, a stop), and who has it now when failover
    knows. Newest thread first."""
    threads: dict[str, dict] = {}
    for e in failover_timeline(100000 if only else limit):
        t = e.get("target")
        if not isinstance(t, str) or not t:
            continue
        threads.setdefault(t, {"target": t, "events": []})["events"].append({k: e[k] for k in TIMELINE_FIELDS if k in e})
    for item in failover_state().values():
        th = threads.setdefault(failover_label(item), {"target": failover_label(item), "events": []})
        th["owner"], th["phase"] = item.get("owner"), item.get("phase")
    for th in threads.values():
        # The last MOVE, not the last event: a stop, a refusal or a drop after it moves nothing. Which event is a move,
        # and who has it after it, is decided per event (tests/test_timeline.py: EVENT_OWNER).
        last = next((e for e in reversed(th["events"]) if e["event"] in TIMELINE_MOVES), None)
        if last and last["event"] == "switch" and last.get("to"):
            # A manual switch after a failover: failover.json does not know it, the newest move does.
            th["owner"], th["phase"] = last["to"], ""
        elif last and last["event"] == "abandoned":
            # The move did not happen, or nobody is left: the event's own word (none, when nobody), whatever was said before.
            th["owner"], th["phase"] = last.get("owner") or "", ""
        # failover, handBack, settled: failover.json says (it was written by the same move)
    out = [t for t in threads.values() if only is None or t["target"] == only]
    out.sort(key=lambda t: t["events"][-1]["at"] if t["events"] else 0, reverse=True)
    return out


def cmd_timeline(a) -> None:
    """grove timeline [<worktree|desk>] [--json]: the moves between agents and accounts, one thread per Desk or worktree."""
    only = None
    if a.target is not None:
        kind, repo, path = resolve_switch_target(a.target)
        only = f"{repo}/{path.name}" if kind == "worktree" else "desk"
    threads = timeline_threads(only)
    if a.json:
        print(json.dumps({"timeline": threads}, indent=1))
        return
    if not threads:
        note("No switches recorded.")
    for th in threads:
        held = f" (now {th['owner']})" if th.get("owner") else ""
        note(f"{th['target']}{held}")
        for e in th["events"]:
            moved = f" {e['from']} -> {e['to']}" if e.get("from") or e.get("to") else ""
            note(f"  {time.strftime('%Y-%m-%d %H:%M', time.localtime(e['at']))} {e['event']}{moved}"
                 + (f" ({e['account']})" if e.get("account") else "") + (f": {e['why']}" if e.get("why") else ""))


# --- commands: remove ---------------------------------------------------------
# grove remove takes away any worktree grove made; what it does follows from the
# folder's kind: a ticket's (PROJ-XXXX-*, GH-12-*) and a quick change's
# (quick-*) need their branch merged, lose it, pull main, and a ticket moves in
# its tracker; a review checkout (review-PR<N>) needs no merge, has no branch of
# its own (leftover review branches go) and pulls nothing. remove-ticket,
# remove-quick and remove-review are the same, by their older names.

def worktree_args(repo: str | None, target: str | None, cmd: str) -> tuple[str, str]:
    """(repo, folder) from [<repo>] [<folder>]: with neither, the worktree this
    runs in; with <folder> alone, one of the repo this runs in."""
    here = Path(os.path.realpath(os.getcwd()))
    try:
        parts = here.relative_to(os.path.realpath(DEV_ROOT)).parts
    except ValueError:
        parts = ()
    if target is None:  # one argument: the folder
        target, repo = repo, None
    if repo is None:
        if not parts:
            raise Fail(f"Not inside {DEV_ROOT}: give the repo and folder, grove {cmd} <repo> <folder> (PROJ-XXXX, GH-12, quick-<ShortName> or review-PR<N>).")
        repo = parts[0]
    if target is None:
        if len(parts) < 2 or parts[1] == "main":
            raise Fail(f"Not inside a worktree (main is the base clone): give the folder, grove {cmd} <repo> <folder>.")
        target = parts[1]
    return repo, target


def find_worktree(repo: str, target: str) -> Path:
    """An open worktree of the repo by its folder, or by a ticket key that names
    exactly one (PROJ-9756 for PROJ-9756-SystemSettings-DirectEdit)."""
    trees = [p for p, _ in open_worktrees(repo)]
    exact = [p for p in trees if p.name.lower() == target.lower()]
    if exact:
        return exact[0]
    keyed = [p for p in trees if re.match(rf"^{re.escape(target)}[-_]", p.name, re.I)]
    if len(keyed) == 1:
        return keyed[0]
    names = ", ".join(p.name for p in (keyed or trees)) or "none"
    raise Fail(f"No worktree '{target}' in {repo}" + (" is ambiguous" if keyed else "") + f" (open: {names}).")


def _write_open_brief(repo: str, folder: str, text: str) -> Path:
    """Write a private brief for grove open under ~/.grove/briefs/open-*.md, pruning stale ones."""
    brief = STATE_DIR / "briefs" / f"open-{repo}-{folder}.md"
    if brief.parent.is_dir():
        for old in brief.parent.glob("open-*.md"):
            try:
                if time.time() - old.stat().st_mtime > 86400:
                    old.unlink(missing_ok=True)
            except OSError:
                pass
    write_private(brief, text.rstrip() + "\n")
    return brief


def cmd_open(a) -> None:
    """grove open [[<repo>] <folder>]: switch to the worktree's herdr workspace,
    or open one there with claude in it. Inside herdr only. --no-focus: open
    one without switching to it, and leave one already open as it is."""
    if not herdr_bin():
        raise Fail("grove open works inside herdr only (HERDR_ENV=1): run it in a herdr pane.")
    if getattr(a, "machine", None):
        if getattr(a, "prompt", None) is not None or getattr(a, "prompt_file", None) is not None:
            raise Fail("grove open --prompt works on this machine only: run grove open there to deliver it.")
        if getattr(a, "profile", None) is not None:
            raise Fail("grove open --profile works on this machine only: run grove open there to use it.")
        if not a.repo or not a.target:
            raise Fail("grove open --machine <name> <repo> <folder>: name the worktree on that machine.")
        label = herdr_machine_of(a.machine)
        if not label:
            raise Fail(f'"{a.machine}" is not in herdr\'s sidebar (herdr machine add --label {a.machine} <ssh target>; '
                       "grove machine add offers it).")
        try:
            if getattr(a, "no_focus", False):
                spaces = herdr("--machine", label, "workspace", "list")["workspaces"]
                if any(w.get("label") == herdr_label(a.repo, a.target) for w in spaces):
                    ok(f'"{herdr_label(a.repo, a.target)}" is open on {label}; left as it is (--no-focus).')
                    return
            elif herdr_machine_open(label, a.repo, a.target):
                ok(f'Focused "{herdr_label(a.repo, a.target)}" on {label}: select {label} in herdr\'s sidebar to see it.')
                return
        except HerdrError as e:
            raise Fail(f"herdr could not reach {label}: {e}") from None
        raise Fail(f'No workspace "{herdr_label(a.repo, a.target)}" is open on {label}: start it there '
                   f"(grove open {a.repo} {a.target}, run on that machine), then try again.")
    repo, target = worktree_args(a.repo, a.target, "open")
    path = find_worktree(repo, target)
    if (m := HELPER_RE.match(path.name)) and (path.parent / m.group(1)).is_dir():
        raise Fail(f"{path.name} is a helper of {m.group(1)}: it runs in a tab of that workspace (grove helper list).")
    prompt = open_prompt(a)
    gp = profiles_module()
    g = grove_module()
    asked_profile = getattr(a, "profile", None)
    focus = not getattr(a, "no_focus", False)
    wait = max(0, getattr(a, "wait", 0) or 0)
    profile = None
    profile_wt = None if REVIEW_RE.match(path.name) else path

    if asked_profile is not None:
        explicit = gp.check_name(g, asked_profile, "--profile", allow_none=True)
        if explicit:
            profile = gp.resolve_profile(g, explicit, repo, profile_wt)
            if profile["body"]:
                brief = _write_open_brief(repo, path.name, gp.compose_brief(profile, prompt))
                running_prompt = f"Read your brief at {brief} and follow it."
                if open_prompt_to_running(repo, path, running_prompt, wait, focus=focus):
                    if profile["env"]:
                        dim(f"  profile {profile['name']} env defaults apply when opening a new workspace.")
                    return
                prompt = brief_prompt(brief)
            elif prompt:
                if open_prompt_to_running(repo, path, prompt, wait, focus=focus):
                    if profile["env"]:
                        dim(f"  profile {profile['name']} env defaults apply when opening a new workspace.")
                    return
        elif prompt and open_prompt_to_running(repo, path, prompt, wait, focus=focus):
            return
    else:
        if prompt and open_prompt_to_running(repo, path, prompt, wait, focus=focus):
            return
        prof_name = gp.effective_profile_name(g, repo, None, path, use_recorded=True, strict=True)
        if prof_name:
            already = False
            if not prompt:
                try:
                    already = bool(herdr_workspaces(herdr_label(repo, path.name)))
                except HerdrError:
                    already = False
            if not already:
                profile = gp.resolve_profile(g, prof_name, repo, profile_wt)
                if prompt and profile["body"]:
                    brief = _write_open_brief(repo, path.name, gp.compose_brief(profile, prompt))
                    prompt = brief_prompt(brief)

    if not herdr_open(repo, path, "1/1", focus=focus, model=getattr(a, "model", None),
                      agent=asked_agent(a), mode=getattr(a, "mode", None), prompt=prompt,
                      **({"profile": profile} if profile else {})):
        raise Fail(f"herdr would not open a workspace for {path}.")


def open_prompt(a) -> str | None:
    """grove open's --prompt text, or --prompt-file's contents (- reads stdin); None without either."""
    text, file = getattr(a, "prompt", None), getattr(a, "prompt_file", None)
    if text is not None and file is not None:
        raise Fail("grove open: give --prompt or --prompt-file, not both.")
    if file is not None:
        try:
            text = sys.stdin.read() if file == "-" else Path(file).read_text(encoding="utf-8")
        except OSError as e:
            raise Fail(f"grove open --prompt-file {file}: {e}") from None
    if text is not None and not text.strip():
        raise Fail("grove open: the prompt is empty.")
    return text.strip() if text is not None else None


def open_prompt_to_running(repo: str, path: Path, prompt: str, wait: int = 0, focus: bool = False) -> bool:
    """Type prompt into the idle agent of the worktree's open herdr workspace, as its next
    message. False when no workspace is open there (herdr_open then starts the agent with
    it as its first message); Fail while the agent is working or waiting on a prompt, or
    when the workspace has no agent, nothing sent."""
    scan = herdr_scan(repo, path)
    if scan is None:
        raise Fail(f"herdr could not say what runs in {path}.")
    spaces, panes = scan
    if not spaces:
        return False
    own = {w["workspace_id"] for w in spaces}  # its workspace's agents only, not another's that works in its folder
    kinds = {k for k in (herdr_start_kind(k) for k in agent_specs()) if k}
    agents = [p for p in task_panes(panes, path) if p["workspace_id"] in own and p.get("agent") in kinds]
    if not agents:
        raise Fail(f"No agent in {path}'s herdr workspace {spaces[0]['workspace_id']}: close it (grove close {repo} {path.name}), "
                   f"then grove open {repo} {path.name} --prompt ... starts one with it.")
    agents.sort(key=lambda p: AGENT_RANK.index(p["status"]) if p["status"] in AGENT_RANK else len(AGENT_RANK))
    pane = agents[-1]  # the one that least needs you
    deadline = time.time() + wait
    while pane["status"] not in ("idle", "done"):
        if time.time() >= deadline:
            raise Fail(f"The {pane['agent']} in {pane['workspace'] or pane['pane_id']} is {pane['status']}: nothing was sent; "
                       "try again when it is idle (grove open --wait <seconds> waits for it).")
        time.sleep(1)
        scan = herdr_scan(repo, path)
        now = [p for p in (scan[1] if scan else []) if p["pane_id"] == pane["pane_id"]]
        pane = now[0] if now else pane
    try:
        herdr("pane", "send-text", pane["pane_id"], prompt)
    except HerdrError as e:
        if e.code == "cli":  # a timeout or a broken call: the text may be in the pane already
            raise Fail(f"herdr: {e}: it is unknown whether the prompt was sent: look in the pane before trying again.") from None
        raise Fail(f"herdr: {e}: nothing was sent.") from None
    try:
        herdr("pane", "send-keys", pane["pane_id"], "Enter")
    except HerdrError as e:
        raise Fail(f"herdr: {e}: the prompt was typed, but it is unknown whether the prompt was sent: look in the pane before trying again.") from None
    if focus:
        try:
            herdr("workspace", "focus", pane["workspace_id"])
        except HerdrError as e:
            warn(f"herdr could not switch to the workspace: {e}")  # the prompt went; nothing to retry
    ok(f"Sent the prompt to the {pane['agent']} in {pane['workspace'] or pane['pane_id']} ({path.name}).")
    return True


def cmd_close(a) -> None:
    """grove close [[<repo>] <folder>]: close the worktree's herdr workspace and
    leave the worktree as it is (parking a change whose PR waits on review;
    grove open brings it back). When the worktree was started with --ephemeral
    and is clean with no commits ahead of its base, automatically remove the
    worktree and its local branch after closing the workspace. Inside herdr
    only. Never while an agent there is working or waiting at a prompt, nor
    from a pane inside it."""
    if not herdr_bin():
        raise Fail("grove close works inside herdr only (HERDR_ENV=1): run it in a herdr pane.")
    repo, target = worktree_args(a.repo, a.target, "close")
    path = find_worktree(repo, target)
    label = herdr_label(repo, path.name)
    spaces = herdr_workspaces(label)
    if not spaces:
        note(f"No herdr workspace \"{label}\" is open: nothing to close.")
        return
    ids = {w["workspace_id"] for w in spaces}
    panes = [p for p in herdr_panes() if p.get("workspace_id") in ids]
    own = os.environ.get("HERDR_PANE_ID")
    if any(p["pane_id"] == own for p in panes):
        raise Fail(f"grove close runs inside \"{label}\": run it from another workspace (grove tui's c does).")
    busy = [p for p in panes if p.get("agent") and p.get("status") in ("working", "blocked")]
    if busy:
        p = busy[0]
        raise Fail(f"The {p['agent']} in \"{label}\" is {'working' if p['status'] == 'working' else 'waiting at a prompt'}: "
                   "let it finish its turn, then close it.")
    base = ticket_base(repo)
    branch = git_out("branch", "--show-current", cwd=path)
    ephemeral = bool(branch and branch == path.name and is_ephemeral(base, branch))
    if not ephemeral:
        step(f"1/1 close herdr workspace \"{label}\" (the worktree stays)")
        for w in spaces:
            herdr("workspace", "close", w["workspace_id"])
            print(f"  closed herdr workspace {w['workspace_id']}")
        dim(f"  {path} is left as it is: grove open {repo} {path.name} (Enter in grove tui) opens it again; "
            f"{resume_hint()} there.")
        return

    step(f"1/2 close herdr workspace \"{label}\" (ephemeral)")
    for w in spaces:
        herdr("workspace", "close", w["workspace_id"])
        print(f"  closed herdr workspace {w['workspace_id']}")
    # Give closed workspace processes a moment to exit before checking holders
    # (GROVE_CLOSE_WAIT shortens or skips the wait in tests).
    close_wait = float(os.environ.get("GROVE_CLOSE_WAIT") or 5.0)
    if close_wait > 0 and psutil is not None and not _inside(os.path.realpath(os.getcwd()), os.path.realpath(path)):
        deadline = time.time() + close_wait
        while time.time() < deadline:
            held = holders(path)
            if not held or any(h["yours"] for h in held):
                break
            time.sleep(min(0.3, max(0.0, deadline - time.time())))

    why_keep, head_sha, may_go = ephemeral_close_check(repo, base, path, branch)
    if why_keep:
        step(f"2/2 ephemeral worktree kept ({why_keep})")
        dim(f"  {path} and branch {branch} are left as they are: grove open {repo} {path.name} opens it again; "
            f"grove remove {repo} {path.name} removes it when ready.")
        return

    cancel_pending(repo, path)
    step(f"2/2 remove ephemeral worktree {path} and local branch {branch}")
    remove_worktree(base, path, force=False)
    git("worktree", "prune", cwd=base)
    helpers_leave(repo, path.name, may_go)
    if head_sha and git_out("rev-parse", "--verify", f"refs/heads/{branch}", cwd=base) == head_sha:
        git("branch", "-D", branch, cwd=base)
    ok(f"Removed ephemeral worktree {path} and local branch {branch}.")


def cmd_done(a) -> None:
    """grove done <ticket>...: move Jira tickets to Done once their PR merged,
    touching no worktree (grove remove still removes it, and finds the ticket
    Done already). Needs JIRA_EMAIL / JIRA_API_TOKEN; the skills move tickets
    through the Jira MCP instead. A GitHub issue is closed by its PR
    (Closes #12), or by grove remove."""
    keys = [k.upper() for k in a.tickets]
    for k in keys:
        if k.startswith("GH-"):
            raise Fail(f"{k} is a GitHub issue: its PR closes it (Closes #{issue_number(k)}), or grove remove does.")
        if not re.match(r"^[A-Z][A-Z0-9]+-[0-9]+$", k):
            raise Fail(f"{k} is not a Jira key (PROJ-1234).")
    if not jira_headers():
        raise Fail("No Jira token (JIRA_EMAIL / JIRA_API_TOKEN as user environment variables, " + JIRA_HINT
                   + "): the skills move tickets through the Jira MCP instead.")
    failed = []
    for i, k in enumerate(keys, 1):
        step(f"{i}/{len(keys)} Jira {k} -> {STATUS['done']}")
        if not jira_transition(k, STATUS["done"]):
            failed.append(k)
    if failed:
        raise Fail(f"Not moved: {', '.join(failed)}.")


def cmd_deps(a) -> None:
    """grove deps [[<repo>] <folder>]: apply the repo's worktree setup to a
    worktree that exists: its .venv, copies and npm install, as new-ticket would.
    For one whose setup failed or was interrupted, or after its dependency files
    changed. A review checkout installs exactly what its lockfiles say. Run
    steps are not repeated: they ran once, when the worktree was made."""
    repo, target = worktree_args(a.repo, a.target, "deps")
    path = find_worktree(repo, target)
    base = ticket_base(repo)
    review = bool(re.match(r"^review-PR[0-9]+$", path.name, re.I))
    setup = worktree_setup(repo)
    check_copies(base, setup)
    step(f"1/1 dependencies  ({path})")
    init_submodules(path)
    build_venv(base, path, review, setup["python"][0])
    copy_files(base, path, setup)
    npm_install(path, setup["node"][0])
    if setup["run"][0]:
        dim(f"  run steps ({setup['run'][1]}) are not repeated; they ran when the worktree was made.")
    if SETUP_INCOMPLETE:
        raise Fail(f"{path}'s setup is still incomplete: {'; '.join(SETUP_INCOMPLETE)}.")
    ok(f"{path}'s dependencies are in place.")


# --- tasks: grove task / grove serve ------------------------------------------
# A task is a script that makes working with one repo easier, run in a
# checkout of it: start the app, seed a database, open a tunnel. grove names no
# repo and no task; it finds them, most specific first, in config.json's
# "tasks" folders (this machine's, often a developer's own repo, in order), then
# the pack's tasks/ (the team's), each holding <repo>/<task>.<ext>. A
# repo's own way to run itself (its .wp-env.json, compose file or package.json
# dev script) needs no task: grove serve runs it when no serve task is found.
# A task runs in the checkout with Ctrl+C switched on, whatever the terminal
# passed down (a herdr pane passes it switched off), and knows where it is:
# GROVE_REPO, GROVE_CHECKOUT, GROVE_BASE (the base clone, where data lives).

TASKS_DIR = PACK_DIR / "tasks"
TASK_EXTS = (".ps1", ".cmd", ".bat", ".py") if os.name == "nt" else (".sh", ".py", "")


def task_dirs() -> list[tuple[str, Path]]:
    """(label, folder) to find tasks in, most specific first."""
    raw = config_data().get("tasks", [])
    if not (isinstance(raw, list) and all(isinstance(x, str) and x.strip() for x in raw)):
        raise Fail(f'{CONFIG_PATH}: "tasks" is a list of folders, each holding <repo>/<task> scripts.')
    out = []
    for x in raw:
        p = Path(os.path.expanduser(x))
        out.append(("config.json", p if p.is_absolute() else CONFIG_PATH.parent / p))
    out.append((PACK_REPO or "pack", TASKS_DIR))
    return out


def repo_tasks(repo: str) -> dict[str, tuple[Path, str]]:
    """{task name: (script, label of the folder it came from)} for a repo. The
    first folder with a name wins; a name starting with _ or . is a helper."""
    found: dict[str, tuple[Path, str]] = {}
    for label, d in task_dirs():
        folder = next((p for p in (d.iterdir() if d.is_dir() else []) if p.is_dir() and p.name.lower() == repo.lower()), None)
        for f in sorted(folder.iterdir()) if folder else []:
            if not f.is_file() or f.name.startswith(("_", ".")) or f.suffix.lower() not in TASK_EXTS:
                continue
            if f.suffix == "" and not os.access(f, os.X_OK):
                continue
            found.setdefault(f.stem.lower(), (f, label))
    return found


def convention_serve(path: Path) -> tuple[list[str], str] | None:
    """The checkout's own way to run itself, by its ecosystem's convention, or None."""
    if (path / ".wp-env.json").is_file():
        return ["npx", "wp-env", "start"], ".wp-env.json"
    for name in ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml"):
        if (path / name).is_file():
            return ["docker", "compose", "up"], name
    try:
        scripts = read_json(path / "package.json").get("scripts") or {}
    except Exception:  # noqa: BLE001 - no package.json, or not one with scripts
        scripts = {}
    if "dev" in scripts:
        return ["npm", "run", "dev"], "package.json's dev script"
    if "start" in scripts:
        return ["npm", "start"], "package.json's start script"
    return None


def task_argv(script: Path) -> list[str]:
    ext = script.suffix.lower()
    if ext == ".ps1":
        shell = "powershell" if os.name == "nt" else (shutil.which("pwsh") or "pwsh")
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    if ext in (".cmd", ".bat"):
        return ["cmd.exe", "/c", str(script)]
    if ext == ".py":
        return [sys.executable, str(script)]
    if ext == ".sh":
        return ["sh", str(script)]
    return [str(script)]


def here_checkout() -> tuple[str, Path]:
    """(repo, checkout) this runs in: <dev>/<repo>/<folder>, main included."""
    here = Path(os.path.realpath(os.getcwd()))
    try:
        parts = here.relative_to(os.path.realpath(DEV_ROOT)).parts
    except ValueError:
        parts = ()
    if len(parts) < 2 or not (DEV_ROOT / parts[0] / parts[1] / ".git").exists():
        raise Fail(f"Not inside a checkout under {DEV_ROOT} (<repo>/<folder>): run it in the worktree, or main.")
    return parts[0], DEV_ROOT / parts[0] / parts[1]


def ctrl_c_on() -> None:
    """Take Ctrl+C even when started with it switched off: Windows passes
    "ignore Ctrl+C" down to child processes, and a herdr pane starts its shell
    so, which leaves a server run there impossible to stop."""
    if os.name == "nt":
        import ctypes  # noqa: PLC0415
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)


def run_foreground(argv: list[str], cwd: Path, env: dict, record: dict | None = None) -> int:
    """argv in cwd, in this console, until it exits. Ctrl+C reaches it as it
    reaches grove; grove waits for it to shut down, then returns its code.
    record: what to write under ~/.grove/running while it runs (running_tasks)."""
    ctrl_c_on()
    # npm and npx are npm.cmd / npx.cmd on Windows: found on PATH, by full name.
    argv = [shutil.which(argv[0], path=env.get("PATH")) or argv[0], *argv[1:]]
    try:
        child = subprocess.Popen(argv, cwd=cwd, env=env)
    except OSError as e:
        raise Fail(f"Could not start {argv[0]}: {e}")
    written = write_running(record, child.pid) if record else None
    try:
        while True:
            try:
                return child.wait()
            except KeyboardInterrupt:
                continue
    finally:
        if written:
            written.unlink(missing_ok=True)


# --- running tasks: what grove task / serve has running, and stopping it -------
# While a task runs, ~/.grove/running/<repo>--<folder>--<task>--<pid>.json says
# so: its checkout, grove's own pid and start time (a pid reused later is not
# taken for it), the task's pid, and the herdr pane it runs in. grove removes it
# when the task exits; one left by a grove that was killed is stale, ignored by
# readers and pruned by the next write. grove stop ends a task the way Ctrl+C
# would: Ctrl+C typed into its herdr pane, else (or if that is not enough) its
# processes ended.

STOP_WAIT = 10  # seconds a task gets to shut down after Ctrl+C before its processes are ended


def running_dir() -> Path:
    return STATE_DIR / "running"


def proc_started(pid: int) -> float | None:
    """When pid started, or None if it is not running (or psutil is missing)."""
    if psutil is None:
        return None
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def is_live(rec: dict) -> bool:
    started = proc_started(rec.get("pid", -1))
    return started is not None and abs(started - rec.get("created", 0)) < 1


def write_running(record: dict, child: int) -> Path | None:
    d = running_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.json"):
            try:
                rec_old = read_json(old)
                if state_newer(old, rec_old):
                    continue
                if not is_live(rec_old):
                    old.unlink(missing_ok=True)
            except (OSError, ValueError):
                old.unlink(missing_ok=True)
        rec = {"format": STATE_FORMAT, **record, "pid": os.getpid(), "created": proc_started(os.getpid()) or time.time(), "child": child,
               "started": time.time(), "pane": os.environ.get("HERDR_PANE_ID") if os.environ.get("HERDR_ENV") == "1" else None,
               "own_pane": os.environ.get("GROVE_OWN_PANE") == "1"}
        path = d / f"{record['repo']}--{Path(record['checkout']).name}--{record['task']}--{os.getpid()}.json"
        path.write_text(json.dumps(rec, indent=2), encoding="utf-8")
        return path
    except OSError as e:
        warn(f"could not note the running task in {d}: {e} (grove tui will not show it)")
        return None


def listening_ports(pid: int) -> list[int]:
    """The TCP ports pid and its descendants listen on (an app's own, however deep)."""
    if psutil is None:
        return []
    try:
        root = psutil.Process(pid)
        procs = [root, *root.children(recursive=True)]
    except psutil.Error:
        return []
    ports = set()
    for p in procs:
        try:
            conns = p.net_connections(kind="tcp") if hasattr(p, "net_connections") else p.connections(kind="tcp")
        except psutil.Error:
            continue
        ports.update(c.laddr.port for c in conns if c.status == psutil.CONN_LISTEN and c.laddr)
    return sorted(ports)


# A port a task listens on is a web server when it answers a HEAD / with an HTTP
# status line: asked of this machine only (127.0.0.1, then ::1), nothing sent but
# the request line and Host, nothing read but the first few bytes, nothing kept
# but http, https or neither, per pid and port. HTTPS when plain HTTP gets a TLS
# record, a closed connection or a 400 (nginx's and Go's "plain HTTP to an HTTPS
# port") and TLS then answers. A port that takes the connection but does not
# answer in time is asked again on the next read, WEB_TRIES times in all; one
# neither address connects to (refused: on Windows, after its retries) is not.

WEB_TIMEOUT = 0.5
WEB_TRIES = 3
_web_seen: dict[tuple[int, int], str | None] = {}
_web_tries: dict[tuple[int, int], int] = {}


def _http_status(sock, port: int) -> bytes:
    """The first bytes a socket answers HEAD / with ("HTTP/1.1 200"), b"" when it closes."""
    sock.sendall(f"HEAD / HTTP/1.0\r\nHost: localhost:{port}\r\n\r\n".encode())
    got = b""
    while len(got) < 12:
        chunk = sock.recv(12 - len(got))
        if not chunk:
            break
        got += chunk
    return got


def probe_web(port: int, timeout: float = WEB_TIMEOUT) -> str | None:
    """"http" or "https" when localhost:port is a web server, None when it is
    something else or refuses, "" when it connected but did not answer in time."""
    import socket  # noqa: PLC0415
    for host in ("127.0.0.1", "::1"):
        try:
            s = socket.create_connection((host, port), timeout)
        except OSError:
            continue  # refused (on Windows, a timeout), or no IPv6 here: the next address
        try:
            with s:
                first = _http_status(s, port)
        except socket.timeout:  # TimeoutError from 3.10
            return ""
        except OSError:
            first = b""  # reset: as a TLS server may answer plain text
        plain = first.startswith(b"HTTP/")
        if plain and first[9:12] != b"400":
            return "http"
        if plain or first[:1] in (b"\x15", b"\x16") or not first:
            import ssl  # noqa: PLC0415
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE  # a dev server's own certificate
            try:
                with socket.create_connection((host, port), timeout) as raw, ctx.wrap_socket(raw, server_hostname="localhost") as s:
                    if _http_status(s, port).startswith(b"HTTP/"):
                        return "https"
            except (OSError, ssl.SSLError):
                pass
        return "http" if plain else None
    return None


def web_url(pid: int, port: int) -> str | None:
    """http://localhost:<port>/ (or https) when pid's port is a web server, else None."""
    key = (pid, port)
    if key not in _web_seen:
        scheme = probe_web(port)
        _web_tries[key] = _web_tries.get(key, 0) + 1
        if scheme != "" or _web_tries[key] >= WEB_TRIES:
            _web_seen[key] = scheme or None
        if scheme == "":
            return None
    scheme = _web_seen[key]
    return f"{scheme}://localhost:{port}/" if scheme else None


def web_urls(rec: dict) -> dict[int, str]:
    """A running task's web ports, each with its URL: every port probed at
    once, as one that is not a web server answers only when web_url's wait is up."""
    ports = rec.get("ports") or []
    if not ports:
        return {}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as pool:
        urls = list(pool.map(lambda p: web_url(rec.get("child", -1), p), ports))
    return {p: u for p, u in zip(ports, urls) if u}


def running_tasks(checkout: Path | None = None) -> list[dict]:
    """The tasks running now (all, or one checkout's), each with "ports" and
    "path" (its record). Reading never writes: a stale record is skipped."""
    d = running_dir()
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            rec = read_json(f)
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or state_newer(f, rec) or not is_live(rec):
            continue
        if checkout is not None and os.path.normcase(os.path.realpath(rec.get("checkout", ""))) != os.path.normcase(os.path.realpath(checkout)):
            continue
        out.append({**rec, "path": f, "ports": listening_ports(rec.get("child", -1))})
    return out


def end_tree(pid: int) -> None:
    """Every process under pid, then pid itself: ended, not asked (TerminateProcess on Windows)."""
    try:
        root = psutil.Process(pid)
        procs = [*root.children(recursive=True), root]
    except psutil.Error:
        return
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=5)


def stop_task(rec: dict) -> str:
    """End one running task, Ctrl+C first; how it went, in a few words."""
    _need_psutil()
    grove_proc = psutil.Process(rec["pid"])
    how = ""
    if rec.get("pane") and herdr_cli():
        try:
            herdr("pane", "send-keys", rec["pane"], "ctrl+c")
            how = "Ctrl+C in its herdr pane"
        except HerdrError as e:
            how = f"herdr would not type Ctrl+C ({e})"
    if how.startswith("Ctrl+C"):
        try:
            grove_proc.wait(STOP_WAIT)
        except psutil.TimeoutExpired:
            how += f", then ended: still running after {STOP_WAIT} s"
            end_tree(rec["child"])
        except psutil.Error:
            pass
    else:
        how = (how + "; " if how else "") + "ended (not in a herdr pane grove can type into)"
        end_tree(rec["child"])
    try:
        grove_proc.wait(5)
    except psutil.TimeoutExpired:
        end_tree(rec["pid"])
    except psutil.Error:
        pass
    Path(rec["path"]).unlink(missing_ok=True)
    if rec.get("own_pane") and rec.get("pane") and herdr_cli():
        try:
            herdr("pane", "close", rec["pane"])
            how += "; its pane closed"
        except HerdrError:
            pass
    return how


def cmd_stop(a) -> None:
    """grove stop [[<repo>] <folder>] [--task <name>]: stop what grove task /
    grove serve runs in a checkout (the one it runs in, without arguments)."""
    if a.repo is None and a.target is None:
        repo, path = here_checkout()
    else:
        if a.target is None:
            a.target, a.repo = a.repo, None
        repo = a.repo or here_checkout()[0]
        path = repo_root(repo) / a.target
        if not (path / ".git").exists():
            raise Fail(f"No checkout {path}.")
    recs = [r for r in running_tasks(path) if not a.task or r.get("task") == a.task.lower()]
    if not recs:
        raise Fail(f"Nothing grove started is running in {path}" + (f" as task {a.task}" if a.task else "") + ".")
    for rec in recs:
        how = stop_task(rec)
        ok(f"Stopped {rec['task']} in {path.name} (pid {rec['child']}): {how}.")


def cmd_task(a) -> None:
    """grove task [<name> [args...]]: run one of this repo's tasks in the
    checkout this runs in; with no name, list them."""
    repo, path = here_checkout()
    tasks = repo_tasks(repo)
    serve = None if "serve" in tasks else convention_serve(path)
    if not a.name:
        if not tasks and not serve:
            print(f"No tasks for {repo}. A task is a script <repo>/<name>.<{'|'.join(e.lstrip('.') or 'executable' for e in TASK_EXTS)}> in "
                  f"one of: {', '.join(str(d) for _, d in task_dirs())} (config.json's \"tasks\" folders first).")
        for name, (script, label) in sorted(tasks.items()):
            print(f"  {name:<14} {script}   ({label})")
        if serve:
            print(f"  {'serve':<14} {' '.join(serve[0])}   ({serve[1]})")
        for rec in running_tasks(path):
            urls = web_urls(rec)
            ports = " ".join(urls.get(p, f":{p}") for p in rec["ports"]) or "no port yet"
            note(f"  running: {rec['task']}  {ports}  pid {rec['child']}, for {int(time.time() - rec['started'])} s"
                 f"{'  (herdr pane ' + rec['pane'] + ')' if rec.get('pane') else ''}: grove stop ends it")
        return
    argv, what, name = task_command(repo, path, a.name, a.args)
    if getattr(a, "on", None):
        return task_on(a, repo, path, name)
    env = task_env(repo, path, name)
    dim(f"grove task {name}: {what}, in {path}")
    code = run_foreground(argv, path, env, {"repo": repo, "checkout": str(path), "task": name, "what": what})
    if code:
        sys.exit(code)


def task_command(repo: str, path: Path, task: str, args: list[str]) -> tuple[list[str], str, str]:
    """(argv, what it is, the task's lowercase name) for one of the repo's tasks in a checkout."""
    tasks = repo_tasks(repo)
    serve = None if "serve" in tasks else convention_serve(path)
    name = task.lower()
    if name in tasks:
        script, label = tasks[name]
        argv, what = task_argv(script) + args, f"{script} ({label})"
    elif name == "serve" and serve:
        argv, what = serve[0] + args, serve[1]
    else:
        have = ", ".join(sorted(tasks) + (["serve"] if serve else [])) or "none"
        raise Fail(f"{repo} has no task '{task}' (its tasks: {have}; grove task lists them)."
                   + (" serve: no serve task, and the checkout has no .wp-env.json, compose file or package.json dev/start script."
                      if name == "serve" else ""))
    return argv, what, name


def task_env(repo: str, path: Path, name: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    env.update({"GROVE_REPO": repo, "GROVE_CHECKOUT": str(path), "GROVE_BASE": str(repo_root(repo) / "main"), "GROVE_TASK": name})
    return env


# --- grove task --on: a task on a linked machine ------------------------------------
# A build the machine at hand is slow at (a kernel, a GPU driver) runs on a linked
# machine with more cores (peers.local.json, through its bridge): the pushed commit
# travels through origin, grove there keeps a checkout of it and runs the task, the
# output streams back, and the files the task's sidecar names come back into main's
# data folder. Opt-in: nothing here runs without --on.

REMOTE_OUTPUT_CHUNK = 192 * 1024
RESULT_MARK = "\x1e"  # starts a line grove remote-task prints for the bridge, not for a reader


def task_outputs(script: Path) -> list[str]:
    """The files a task makes, from the sidecar beside its script (<name>.json,
    {"outputs": ["out/Image"]}): relative paths inside the checkout. [] without one."""
    side = script.with_suffix(".json")
    if not side.is_file():
        return []
    try:
        outputs = read_json(side).get("outputs", [])
    except (OSError, ValueError, AttributeError) as e:
        raise Fail(f'{side}: could not be read ({e}); it should be {{"outputs": ["out/Image"]}}.')
    if not (isinstance(outputs, list) and len(outputs) <= 32 and all(isinstance(x, str) and safe_output_path(x) for x in outputs)):
        raise Fail(f'{side}: "outputs" is a list of up to 32 paths inside the checkout (relative, no "..", no drive or backslash).')
    return outputs


def safe_output_path(path: str) -> bool:
    return bool(path) and len(path) <= 200 and not path.startswith("/") and not re.search(r"[\\:\0]", path) and ".." not in path.split("/")


def task_on(a, repo: str, path: Path, name: str) -> None:
    """grove task --on <machine> <name>: run the task in this checkout's commit on a linked machine."""
    import asyncio
    gp, peers = peers_of_machine()
    want = a.on.strip()
    peer = next((p for p in peers if p.name.lower() == want.lower()), None)
    if peer is None:
        raise Fail(f'No linked machine is called "{want}" ({", ".join(p.name for p in peers) or "none linked"}; peers.local.json links them).')
    if git_out("status", "--porcelain", cwd=path):
        raise Fail(f"{path} has uncommitted changes, which {peer.name} would not get. Commit and push them first.")
    commit = git_out("rev-parse", "HEAD", cwd=path)
    if git("fetch", "origin", "--quiet", cwd=path, quiet=True):
        raise Fail(f"origin cannot be reached, so it cannot be checked that {commit[:10]} is there for {peer.name} to fetch.")
    if not git_out("for-each-ref", "--contains", commit, "--count=1", "--format=%(refname)", "refs/remotes/origin", cwd=path):
        raise Fail(f"HEAD ({commit[:10]}) is not on origin, which is where {peer.name} gets it: push it first (git push).")
    script = repo_tasks(repo).get(name, (None, ""))[0]
    outputs = task_outputs(script) if script else []
    branch = git_out("branch", "--show-current", cwd=path)
    fields = {"repo": repo, "commit": commit, "name": name, "args": list(a.args), **({"outputs": outputs} if outputs else {}),
              **({"branch": branch} if branch else {})}
    dest = repo_root(repo) / "main" / "data" / "remote" / path.name
    dim(f"grove task {name}: on {peer.name}, at {commit[:10]}" + (f", copying back {', '.join(outputs)} to {dest}" if outputs else ""))

    def out(text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()
    try:
        result = asyncio.run(gp.run_task(peer, fields, out, dest))
    except gp.Refused as e:
        raise Fail(str(e))
    except KeyboardInterrupt:
        raise Fail(f"Stopped: the connection to {peer.name} is closed, which stops the task there.")
    if not result.ok:
        why = result.message or (f"the task exited {result.code}" if result.code else "it failed")
        raise Fail(f"{name} on {peer.name} did not succeed: {why}.")
    ok(f"{name} ran on {peer.name}" + (f"; copied back to {dest}: {', '.join(result.files)}" if result.files else "") + ".")


_HELD_LOCKS: list = []  # kept open for the life of the process: the lock goes when it does


def lock_checkout(path: Path) -> None:
    """One run at a time in a build checkout: a second would switch its files under the first
    and share its output folders. The lock is a file beside the checkout; the OS drops it
    when the run ends, however it ends. Raises Fail when another run holds it."""
    f = open(path.parent / f"{path.name}.lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise Fail(f"{path.name} is busy: another task is running in it for a linked machine. Try again when that one ends.")
    _HELD_LOCKS.append(f)


def stop_tree(child: subprocess.Popen) -> None:
    """End a task and everything it started (make, compilers): its whole process group, or on
    Windows its tree; SIGKILL if it is still up after 5 seconds."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(child.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            os.killpg(child.pid, 0)
        except OSError:
            return
        time.sleep(0.1)
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except OSError:
        pass


def remote_task_checkout(repo: str, commit: str, branch: str | None) -> Path:
    """The checkout grove keeps here for tasks run for a linked machine: one per
    branch (build-<branch>), detached at the commit, made on first use and reused,
    so what the build left behind makes the next one incremental."""
    base = repo_root(repo) / "main"
    if not (base / ".git").exists():
        raise Fail(f"{repo} has no base clone here ({base}).")
    if not re.match(r"^[0-9a-f]{40}$", commit):
        raise Fail("A commit is its full 40-character hash.")
    if git("fetch", "origin", "--quiet", cwd=base, quiet=True) or not git_ok("cat-file", "-e", f"{commit}^{{commit}}", cwd=base):
        raise Fail(f"{commit[:10]} is not on origin (or origin cannot be reached): push it first.")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", branch or commit[:8]).strip("-.")[:60] or commit[:8]
    path = repo_root(repo) / f"build-{slug}"
    lock_checkout(path)
    if (path / ".git").exists():
        git("checkout", "--quiet", "--detach", "--force", commit, cwd=path, check=True)
    else:
        git("worktree", "add", "--quiet", "--detach", str(path), commit, cwd=base, check=True)
    return path


def cmd_remote_task(a) -> None:
    """grove remote-task [--output P]... [--branch B] <repo> <commit> <name> [-- args]: what a
    linked machine's `grove task --on` runs here, through the bridge (bridge protocol: task.run):
    the task in the commit's checkout, its output on stdout, then the outputs it was asked for and
    a result, as lines that start with RESULT_MARK."""
    args = a.args[1:] if a.args[:1] == ["--"] else a.args
    path = remote_task_checkout(a.repo, a.commit, a.branch)
    argv, what, name = task_command(a.repo, path, a.name, args)
    env = task_env(a.repo, path, name)
    for rel in a.output:
        if not safe_output_path(rel):
            raise Fail(f"{rel!r} is not a path inside the checkout.")
    print(f"grove task {name}: {what}, in {path}", flush=True)
    ctrl_c_on()
    try:
        child = subprocess.Popen(argv, cwd=path, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}))
    except OSError as e:
        raise Fail(f"Could not start {argv[0]}: {e}")
    if hasattr(signal, "SIGTERM"):  # the bridge ends us when the other machine hangs up: end the task with us
        signal.signal(signal.SIGTERM, lambda *_: (stop_tree(child), sys.exit(143)))
    out = sys.stdout.buffer
    tail = b"\n"
    for chunk in iter(lambda: child.stdout.read1(65536), b""):
        # The task's text can never pass for a result line: the mark is replaced where it prints one.
        chunk = chunk.replace(RESULT_MARK.encode(), "\ufffd".encode())
        out.write(chunk)
        out.flush()
        tail = chunk[-1:]
    code = child.wait()
    if tail != b"\n":
        out.write(b"\n")
    missing = []
    if code == 0:
        root = path.resolve()
        for rel in a.output:
            f = (path / rel).resolve()
            if root not in f.parents or not f.is_file():
                missing.append(rel)
                continue
            size, offset = f.stat().st_size, 0
            with open(f, "rb") as fh:
                while True:
                    piece = fh.read(REMOTE_OUTPUT_CHUNK)
                    offset += len(piece)
                    last = offset >= size
                    msg = {"path": rel, "offset": offset - len(piece), "size": size, "data": base64.b64encode(piece).decode(), "last": last}
                    out.write(f"{RESULT_MARK}grove-file {json.dumps(msg)}\n".encode())
                    if last:
                        break
    out.write(f"{RESULT_MARK}grove-end {json.dumps({'code': code, 'missing': missing})}\n".encode())
    out.flush()


def cmd_serve(a) -> None:
    """grove serve [args...]: the task called serve, or the checkout's own way to run itself."""
    a.name = "serve"
    cmd_task(a)


def cmd_remove(a) -> None:
    """grove remove [<repo>] [<folder>]: with neither, the worktree this runs in;
    with <folder> alone, one of the repo this runs in."""
    a.repo, a.target = worktree_args(a.repo, a.target, "remove")
    t = a.target
    if re.match(r"^#?[0-9]+$", t):
        raise Fail(f"'{t}' could be issue #{t.lstrip('#')} or PR #{t.lstrip('#')}: give GH-{t.lstrip('#')} for the issue's worktree, or review-PR{t.lstrip('#')} for the PR's review checkout.")
    if m := re.match(r"^(?:review-PR|PR-?)([1-9][0-9]*)$", t, re.I):
        a.pr = m.group(1)
        cmd_remove_review(a)
    elif t.startswith("quick-"):
        a.ticket = t
        cmd_remove_ticket(a)
    elif m := re.match(r"^([A-Z][A-Z0-9]+-[0-9]+)(?:[-_].*)?$", t):
        a.ticket, a.folder = m.group(1), t
        cmd_remove_ticket(a)
    else:
        raise Fail(f"'{t}' is not a folder grove makes: PROJ-XXXX[-ShortName], GH-12[-ShortName], quick-<ShortName> or review-PR<N>.")


def helpers_leave(repo: str, folder: str, may_go: list[int]) -> None:
    """The helpers of a task whose worktree was just removed (grove_helpers):
    of may_go only, judged before anything was closed."""
    if (STATE_DIR / "helpers.json").exists():
        sibling_module("grove_helpers").leader_leaves(grove_module(), repo, folder, may_go)


def cmd_remove_ticket(a) -> None:
    repo, ticket = a.repo, a.ticket
    tracker = entry_tracker(find_repo(repo))
    if tracker and tracker["type"] == "github" and not ticket.startswith("quick-"):
        ticket = ticket_key(repo, tracker, ticket)
    if not re.match(r"^([A-Z][A-Z0-9]+-[0-9]+|quick-[A-Za-z0-9._-]+)$", ticket):
        raise Fail(f"Invalid ticket '{ticket}' (a PROJ-XXXX or GH-<number> key, or quick-<ShortName>).")
    base = ticket_base(repo)
    root = repo_root(repo)
    quick = ticket.startswith("quick-")
    dirs = [d.name for d in sorted(root.iterdir()) if d.is_dir() and d.name != "main"
            and (d.name == ticket if quick else re.match(rf"^{re.escape(ticket)}[-_]", d.name))]
    if not dirs:
        raise Fail(f"No worktree folder {root / ticket}" if quick else f"No worktree folder matching {root / ticket}-*")
    if getattr(a, "folder", None) in dirs:  # grove remove gave the whole folder name
        dirs = [a.folder]
    if len(dirs) > 1:
        raise Fail(f"More than one worktree matches {ticket} ({', '.join(dirs)}): give the whole folder name, grove remove {repo} <folder>.")
    path = root / dirs[0]
    branch = git_out("branch", "--show-current", cwd=path) or dirs[0]
    target = base_branch(base, branch)

    git("fetch", "origin", "--prune", "--quiet", cwd=base)
    # Merged? Prefer the PR state (squash merges are not git ancestors), fall
    # back to ancestry: of the branch it was cut from (--base), and of main,
    # which the integration branch may have reached since.
    prs = []
    gh = gh_exe()
    if gh:
        r = subprocess.run([gh, "pr", "list", *pr_repo_args(repo), "--head", branch, "--state", "merged", "--json", "number", "--jq", ".[].number"],
                           cwd=base, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        prs = r.stdout.split()
    merged = bool(prs)
    if not merged:
        merged = any(git_ok("merge-base", "--is-ancestor", branch, f"origin/{b}", cwd=base) for b in dict.fromkeys((target, "main")))
    if not merged and not a.force:
        where = f"origin/{target}" + (" or origin/main" if target != "main" else "")
        raise Fail(f"{branch} does not look merged (no merged PR, not an ancestor of {where}). Re-run with --force to remove anyway.")
    if not a.force and (subs := submodule_changes(path)):
        raise Fail(submodule_refusal(path, subs))
    if git_out("status", "--porcelain", cwd=path) and not a.force:
        raise Fail(f"{path} has uncommitted changes. Commit or stash them, or re-run with --force.")

    steps = 4 if not quick else 3
    may_go = []
    if (STATE_DIR / "helpers.json").exists():  # a helper with work left refuses, before anything changes
        may_go = sibling_module("grove_helpers").leader_check(grove_module(), repo, path.name, a.force)
    # The command that finishes a removal its reaper did not (said in the log and grove tickets).
    again = f"grove remove {repo} {path.name}" + (" --force" if a.force else "")
    plan = clear_holders(repo, path, a.close_holders, steps)
    if plan is not None:
        # Run from inside the worktree: the tracker now, the removal once this tab closes.
        if plan.get("pending"):
            return
        n = 1 if quick else 2
        if not quick:
            ticket_done(tracker, ticket, prs, merged, a.no_jira, f"1/{n}")
        remove_on_close(repo, base, path, plan, f"{n}/{n}", again, force=a.force, close_holders=a.close_holders,
                        branch=branch, helpers=may_go)
        return
    cancel_pending(repo, path)

    step(f"1/{steps} git worktree remove {path}")
    remove_worktree(base, path, a.force)
    git("worktree", "prune", cwd=base)
    helpers_leave(repo, path.name, may_go)

    step(f"2/{steps} delete local branch {branch}")
    git("branch", "-D", branch, cwd=base)

    step(f"3/{steps} git pull main")
    assert_base_on_clean_main(base)
    git("pull", "--ff-only", cwd=base)

    if not quick:
        ticket_done(tracker, ticket, prs, merged, a.no_jira, "4/4")
    ok(f"Done. Remaining worktrees for {repo} :")
    git("worktree", "list", cwd=base)


def ticket_done(tracker: dict | None, ticket: str, prs: list[str], merged: bool, no_jira: bool, step_label: str) -> None:
    """remove's tracker step for a ticket: a GitHub issue closed, or Jira -> Done."""
    if tracker and tracker["type"] == "github":
        step(f"{step_label} GitHub issue #{issue_number(ticket)} closed?")
        close_issue(tracker["repo"], ticket, prs, merged)
    else:
        step(f"{step_label} Jira -> Done")
        if no_jira:
            print("  skipped (--no-jira)")
        else:
            jira_transition(ticket, STATUS["done"])


def clear_holders(repo: str, path: Path, close_holders: bool, steps: int) -> dict | None:
    """Before a worktree is removed. Run from outside it: inside herdr close its
    workspace; then refuse while any process has its working directory there
    (or runs a program from there, such as the worktree's .venv python), or
    with --close-holders stop the allowlisted ones; returns None, and the
    caller removes it now. Run from inside it (this command's working
    directory, or that of a process in the chain that runs it, is there;
    inside herdr, also from its workspace): nothing is closed or stopped now,
    and it returns the plan for remove_on_close. Nothing is touched while it
    refuses."""
    _need_psutil()
    scan = herdr_scan(repo, path) if herdr_bin() else None
    held = holders(path)
    if (_inside(os.path.realpath(os.getcwd()), os.path.realpath(path)) or any(h["yours"] for h in held)
            or (scan and herdr_runs_here(*scan))):
        return on_close_plan(repo, path, held, scan, close_holders)
    if scan and (scan[0] or scan[1]):
        others = herdr_check(*scan, close_holders)
        # A reaper waiting for the folder goes first: freed, it would race this command to remove it.
        cancel_pending(repo, path)
        close_workspaces(repo, path, scan[0], others, f"0/{steps}")
        held = holders(path)
    if held:
        note(f"Processes holding {path} (their working directory, or a program they run, is inside it):")
        show_holders(held)
        if not close_holders:
            raise Fail(f"Close those tabs, or re-run with --close-holders to stop them ({resume_hint()}). Allowlist: {' '.join(HOLDER_ALLOWLIST)}.")
        step(f"0/{steps} stop holders (--close-holders)")
        stop_holders(path, held, before=lambda: cancel_pending(repo, path))


def submodule_changes(path: Path) -> list[str]:
    """What removing a checkout would lose from its initialised submodules (a
    pack's grove/, the engine), whose clones live in the worktree's own git
    folder and go with it: one line each, "grove/: uncommitted changes",
    "grove/: 2 commits not on its remote". A moved pin shows in the checkout's
    own git status too. [] with no submodules, or none initialised."""
    if not (path / ".gitmodules").is_file():
        return []
    out = []
    for line in git_out("submodule", "status", "--recursive", cwd=path).splitlines():
        # " <sha> <path> (<describe>)", "+" (off its pin) or "U" (conflicted) for one checked out; git_out's
        # strip takes the first line's space. "-<sha> <path>": never initialised here, nothing of its own to lose.
        m = re.match(r"^[ +U]?[0-9a-f]+ (.+?)(?: \(.*\))?$", line)
        if not m:
            continue
        sub = path / m.group(1)
        what = []
        if git_out("status", "--porcelain", cwd=sub):
            what.append("uncommitted changes")
        if n := len(git_out("rev-list", "HEAD", "--branches", "--not", "--remotes", cwd=sub).split()):
            what.append(f"{n} commit{'s' if n > 1 else ''} not on its remote")
        if what:
            out.append(f"{m.group(1)}/: {', '.join(what)}")
    return out


def submodule_refusal(path: Path, subs: list[str]) -> str:
    return (f"{path} has changes in its submodule ({'; '.join(subs)}), which go with the worktree. "
            "A change to a submodule (a pack's grove/ is the engine) belongs in a worktree of that submodule's own repo: "
            "move it there, or re-run with --force to discard it.")


def remove_worktree(base: Path, path: Path, force: bool) -> None:
    """git worktree remove, without git's interactive "Deletion of directory
    failed. Should I try again? (y/n)" (Git for Windows asks it when something
    still has a file open, and a skill cannot answer it). Retried here instead:
    a just-stopped holder, an editor or a virus scan can hold a file briefly."""
    # The worktree's own .venv is a folder in it and goes with it. A worktree
    # from before that has a .venv link to main's venv: that link goes first, by
    # itself, so nothing that deletes the worktree's files can follow it into main.
    if drop_venv_link(path):
        print("  removed the old .venv link to main's venv (the link only; main's venv is untouched)")
    # git refuses any worktree with a submodule initialised in it ("working
    # trees containing submodules cannot be moved or removed") unless given its
    # --force, which also skips its own check for changes. So grove checks the
    # worktree and its submodules itself, once more here, and passes git's
    # --force only when nothing would be lost (or the user gave grove's
    # --force). Never git submodule deinit: a submodule's registration is in
    # the config every worktree shares, main's too.
    git_force = force
    if not force and (path / ".gitmodules").is_file() and (path / ".git").exists():
        if subs := submodule_changes(path):
            raise Fail(submodule_refusal(path, subs))
        if git_out("status", "--porcelain", cwd=path):
            raise Fail(f"{path} has uncommitted changes. Commit or stash them, or re-run with --force.")
        git_force = True
    env = dict(os.environ, GIT_ASK_YESNO="false")
    cmd = ["git", "-C", str(base), "worktree", "remove"] + (["--force"] if git_force else []) + [str(path)]
    for attempt in range(4):
        if attempt:
            time.sleep(2)
            print(f"  retrying ({attempt + 1}/4)")
        registered = any(Path(l[9:]) == path or os.path.realpath(l[9:]) == os.path.realpath(path)
                         for l in git_out("worktree", "list", "--porcelain", cwd=base).splitlines() if l.startswith("worktree "))
        if registered:
            if subprocess.run(cmd, env=env).returncode == 0:
                return
        else:
            # git unregistered it but could not delete the folder: finish the
            # delete. The old .venv link is gone already.
            shutil.rmtree(path, ignore_errors=True)
            if not path.exists():
                return
    held = holders(path) if path.exists() else []
    if held:
        show_holders(held)
    raise Fail(f"git worktree remove failed for {path}" + ("; the processes above still hold it." if held else
               ". Something still has a file open in it (an editor, Explorer, a virus scan); close it and re-run."))


def cmd_remove_quick(a) -> None:
    a.ticket = quick_branch(a.shortname)
    a.no_jira = True
    cmd_remove_ticket(a)


# --- ephemeral worktree checks and grove gc -----------------------------------

def worktree_dirty_reason(path: Path) -> str:
    """Why a worktree is not clean ("" when clean). Fail-closed if git status cannot run."""
    ok_s, out = git_lines("--no-optional-locks", "status", "--porcelain", cwd=path)
    if not ok_s:
        return "git status could not be read"
    if out.strip():
        return "uncommitted changes"
    if subs := submodule_changes(path):
        return f"submodule changes ({'; '.join(subs)})"
    return ""


def base_refs_for(base: Path, repo: str, target: str) -> list[str]:
    """Existing git refs representing target (and main when target != main),
    remote refs first so a fetched origin/<target> wins over a stale local one."""
    remote = pr_home(repo)[1] if repo else "origin"
    candidates = []
    for b in dict.fromkeys((target, "main")):
        for rem in dict.fromkeys((remote, "origin")):
            candidates.append(f"refs/remotes/{rem}/{b}")
        candidates.append(f"refs/heads/{b}")
    out = []
    for ref in dict.fromkeys(candidates):
        if git_ok("rev-parse", "--verify", "--quiet", ref, cwd=base):
            out.append(ref)
    return out


def commits_ahead_of_base(base: Path, repo: str, branch: str) -> tuple[int | None, str]:
    """(commits ahead of branch's base, reason when non-zero or unknown).
    Returns (0, "") only when branch is confirmed to be an ancestor of an existing
    ref for its recorded base (or main). Fail-closed (None, why) if refs cannot be read."""
    target = base_branch(base, branch)
    head_ref = f"refs/heads/{branch}"
    if not git_ok("rev-parse", "--verify", "--quiet", head_ref, cwd=base):
        return None, f"branch {branch} not found"
    refs = base_refs_for(base, repo, target)
    if not refs:
        return None, f"base branch {target} not found"
    if any(git_ok("merge-base", "--is-ancestor", head_ref, ref, cwd=base) for ref in refs):
        return 0, ""
    ok_c, out = git_lines("rev-list", "--count", f"{refs[0]}..{head_ref}", cwd=base)
    if ok_c and out.strip().isdigit():
        n = int(out.strip())
        return n, f"{n} commit{'s' if n != 1 else ''} ahead of {target}"
    return None, f"could not compare with {target}"


def branch_had_work(base: Path, branch: str) -> bool:
    """Whether a non-ephemeral branch had commits of its own (so being an ancestor
    of its base means its work was merged, rather than a freshly cut branch with
    no commits yet)."""
    ok_r, log = git_lines("reflog", "show", "--format=%gs", f"refs/heads/{branch}", cwd=base)
    if not ok_r:
        return False
    lines = [ln.strip() for ln in log.splitlines() if ln.strip()]
    if any(ln.startswith(("commit", "cherry-pick", "revert")) for ln in lines):
        return True
    return any(ln == f"branch: Created from origin/{branch}" for ln in lines)


def merged_pr_covers_head(base: Path, head_sha: str, target: str, pr: dict | None) -> bool:
    """Whether a merged PR on this branch covers the worktree's current HEAD
    (handles squash and rebase merges without losing commits added after merge)."""
    if not pr or pr.get("state") != "MERGED":
        return False
    pr_base = pr.get("baseRefName") or ""
    if pr_base and pr_base not in (target, "main"):
        return False
    pr_sha = pr.get("headRefOid") or ""
    if not pr_sha:
        return False
    return head_sha == pr_sha or git_ok("merge-base", "--is-ancestor", head_sha, pr_sha, cwd=base)


def herdr_open_reason(repo: str, path: Path, spaces: list[dict] | None, panes: list[dict] | None) -> str:
    """Why a worktree is open in herdr ("" when no workspace or pane is open in it)."""
    if panes is None:
        return ""
    label = herdr_label(repo, path.name)
    own = [w for w in (spaces or []) if w.get("label") == label]
    ps = panes_in(panes, path, own)
    if own:
        ids = ", ".join(w["workspace_id"] for w in own)
        return f"open herdr workspace ({ids})"
    if ps:
        places = sorted({f"{q['workspace']}/{q['tab']}" for q in ps})
        return f"open herdr pane ({', '.join(places)})"
    return ""


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def ephemeral_close_check(repo: str, base: Path, path: Path, branch: str) -> tuple[str, str, list[int]]:
    """Safety checks before grove close auto-removes an ephemeral worktree.
    Returns (why_keep, head_sha, may_go_helpers); why_keep is "" only when safe."""
    if not path.is_dir():
        return "worktree folder is gone", "", []
    if not any(_same_path(p, path) for p, _ in open_worktrees(repo)):
        return "not a registered worktree", "", []
    cur = git_out("branch", "--show-current", cwd=path)
    if cur != branch:
        return f"checked out on {cur or 'detached HEAD'}, not {branch}", "", []
    head_sha = git_out("rev-parse", "--verify", "HEAD", cwd=path)
    if not head_sha:
        return "HEAD could not be read", "", []
    if dirty_why := worktree_dirty_reason(path):
        return dirty_why, head_sha, []
    ahead, ahead_why = commits_ahead_of_base(base, repo, branch)
    if ahead != 0:
        return ahead_why or "commits ahead of base", head_sha, []
    try:
        fresh_spaces = herdr_workspaces(herdr_label(repo, path.name))
        fresh_panes = herdr_panes()
    except HerdrError as e:
        return f"herdr could not be read ({e})", head_sha, []
    if why_h := herdr_open_reason(repo, path, fresh_spaces, fresh_panes):
        return why_h, head_sha, []
    if _inside(os.path.realpath(os.getcwd()), os.path.realpath(path)):
        return "current working directory", head_sha, []
    if psutil is None:
        return "psutil is missing (cannot check processes holding it)", head_sha, []
    if held := holders(path):
        names = ", ".join(sorted({h["name"] for h in held}))
        return f"held by {names}", head_sha, []
    deps = [p.name for p, b in open_worktrees(repo)
            if not _same_path(p, path) and b != "(detached)" and base_branch(base, b) == branch]
    if deps:
        return f"base branch of {', '.join(sorted(deps))}", head_sha, []
    may_go: list[int] = []
    if (STATE_DIR / "helpers.json").exists():
        try:
            may_go = sibling_module("grove_helpers").leader_check(grove_module(), repo, path.name, False)
        except Fail as e:
            return str(e), head_sha, []
    return "", head_sha, may_go


def _gc_recheck(c: dict, here: str, herdr_active: bool) -> str:
    """Final safety check right before grove gc removes a worktree."""
    path, branch = c["path"], c["branch"]
    if not path.is_dir():
        return "folder no longer exists"
    if (job := pending_job(c["repo"], path)) and reaper_proc(job):
        return "removal pending"
    if git_out("branch", "--show-current", cwd=path) != branch:
        return "checked-out branch changed"
    if git_out("rev-parse", "--verify", "HEAD", cwd=path) != c["head"]:
        return "HEAD moved"
    if dirty_why := worktree_dirty_reason(path):
        return dirty_why
    if herdr_active:
        spaces, panes, no_herdr = herdr_state()
        if panes is None:
            return f"herdr unreadable ({no_herdr})"
        if why_h := herdr_open_reason(c["repo"], path, spaces, panes):
            return why_h
    if _inside(here, os.path.realpath(path)):
        return "current working directory"
    if held := holders(path):
        names = ", ".join(sorted({h["name"] for h in held}))
        return f"held by {names}"
    deps = [p.name for p, b in open_worktrees(c["repo"])
            if not _same_path(p, path) and b != "(detached)" and base_branch(c["base"], b) == branch]
    if deps:
        return f"base branch of {', '.join(sorted(deps))}"
    return ""


def cmd_gc(a) -> None:
    """grove gc [<repo>] [--dry-run] [--yes] [--ephemeral-only]: find and
    remove clean worktrees with no open herdr workspace/agent that are either
    merged into their base or ephemeral with no unmerged commits. Defaults to
    a dry-run preview unless --yes is passed (--dry-run always previews)."""
    dry_run = bool(getattr(a, "dry_run", False)) or not bool(getattr(a, "yes", False))
    ephemeral_only = bool(getattr(a, "ephemeral_only", False))
    if not dry_run:
        _need_psutil()
    if a.repo:
        ticket_base(a.repo)
        repos = [a.repo]
    else:
        repos = board_repos()
    if not repos:
        print("No open worktrees.")
        return
    spaces, panes, no_herdr = herdr_state()
    if panes is None:
        if os.environ.get("HERDR_ENV") or no_herdr not in ("herdr not found", "no herdr server running"):
            raise Fail(f"Cannot read herdr ({no_herdr}): refusing to run grove gc without knowing which workspaces are open.")
    here = os.path.realpath(os.getcwd())
    if dry_run and psutil is None:
        warn("psutil is missing: cannot check non-herdr processes holding worktrees.")

    eligible: list[dict] = []
    skipped: list[tuple[str, Path, str, str]] = []
    for repo in repos:
        base = repo_root(repo) / "main"
        trees = open_worktrees(repo)
        if not trees:
            continue
        if not git_ok("fetch", "origin", "--prune", "--quiet", cwd=base):
            warn(f"{repo}: git fetch origin failed; checking local refs only.")
        remote = pr_home(repo)[1]
        if remote != "origin":
            if not git_ok("fetch", remote, "--prune", "--quiet", cwd=base):
                warn(f"{repo}: git fetch {remote} failed; checking local refs only.")

        ephemerals = ephemeral_branches(base)
        dependents: dict[str, list[str]] = {}
        for p, b in trees:
            if b != "(detached)":
                t = base_branch(base, b)
                if t != "main" and t != b:
                    dependents.setdefault(t, []).append(p.name)

        repo_eligible: list[dict] = []
        repo_skipped: list[tuple[str, Path, str, str]] = []
        need_pr_check: list[dict] = []
        for path, branch in trees:
            if HELPER_RE.match(path.name):
                repo_skipped.append((repo, path, branch, "helper worktree"))
                continue
            if REVIEW_RE.match(path.name):
                repo_skipped.append((repo, path, branch, "review checkout"))
                continue
            if branch == "(detached)":
                repo_skipped.append((repo, path, branch, "detached HEAD"))
                continue
            if branch == "main":
                repo_skipped.append((repo, path, branch, "on main branch"))
                continue
            if branch != path.name:
                repo_skipped.append((repo, path, branch, f"checked out on {branch}, not {path.name}"))
                continue
            if not path.is_dir():
                repo_skipped.append((repo, path, branch, "folder missing"))
                continue
            is_eph = branch in ephemerals
            if ephemeral_only and not is_eph:
                repo_skipped.append((repo, path, branch, "not ephemeral"))
                continue
            if (job := pending_job(repo, path)) and reaper_proc(job):
                repo_skipped.append((repo, path, branch, "removal pending"))
                continue
            if why_h := herdr_open_reason(repo, path, spaces, panes):
                repo_skipped.append((repo, path, branch, why_h))
                continue
            if _inside(here, os.path.realpath(path)):
                repo_skipped.append((repo, path, branch, "current working directory"))
                continue
            if psutil is not None and (held := holders(path)):
                names = ", ".join(sorted({h["name"] for h in held}))
                repo_skipped.append((repo, path, branch, f"held by {names}"))
                continue
            if dirty_why := worktree_dirty_reason(path):
                repo_skipped.append((repo, path, branch, dirty_why))
                continue
            may_go: list[int] = []
            if (STATE_DIR / "helpers.json").exists():
                try:
                    may_go = sibling_module("grove_helpers").leader_check(grove_module(), repo, path.name, False)
                except Fail as e:
                    repo_skipped.append((repo, path, branch, str(e)))
                    continue
            head_sha = git_out("rev-parse", "--verify", "HEAD", cwd=path)
            if not head_sha:
                repo_skipped.append((repo, path, branch, "HEAD could not be read"))
                continue
            target = base_branch(base, branch)
            ahead, ahead_why = commits_ahead_of_base(base, repo, branch)
            item = {"repo": repo, "base": base, "path": path, "branch": branch, "target": target,
                    "head": head_sha, "is_eph": is_eph, "ahead": ahead, "ahead_why": ahead_why, "may_go": may_go}
            if ahead == 0:
                if is_eph:
                    reason = "ephemeral, merged" if branch_had_work(base, branch) else "ephemeral"
                    repo_eligible.append({**item, "reason": reason})
                elif branch_had_work(base, branch):
                    reason = f"merged into {target}" if target != "main" else "merged"
                    repo_eligible.append({**item, "reason": reason})
                else:
                    need_pr_check.append(item)
            else:
                need_pr_check.append(item)

        if need_pr_check:
            prs, pr_why = repo_prs(repo, [c["branch"] for c in need_pr_check])
            if pr_why:
                dim(f"  {repo}: PRs not checked ({pr_why}); using git ancestry only.")
            for c in need_pr_check:
                pr = prs.get(c["branch"])
                if merged_pr_covers_head(base, c["head"], c["target"], pr):
                    num = pr.get("number")
                    tag = f" (PR #{num})" if num else ""
                    reason = f"ephemeral, merged{tag}" if c["is_eph"] else f"merged{tag}"
                    repo_eligible.append({**c, "reason": reason})
                elif c["ahead"] == 0:
                    repo_skipped.append((repo, c["path"], c["branch"], "no commits yet"))
                elif pr and pr.get("state") == "MERGED":
                    num = pr.get("number")
                    pr_base = pr.get("baseRefName") or ""
                    if pr_base and pr_base not in (c["target"], "main"):
                        repo_skipped.append((repo, c["path"], c["branch"], f"PR #{num} merged into {pr_base}, not {c['target']}"))
                    elif not pr.get("headRefOid"):
                        repo_skipped.append((repo, c["path"], c["branch"], f"PR #{num} head commit unknown"))
                    else:
                        repo_skipped.append((repo, c["path"], c["branch"], f"unmerged commits after PR #{num} merged"))
                else:
                    repo_skipped.append((repo, c["path"], c["branch"], c["ahead_why"] or "unmerged"))

        # Never delete a branch while another kept worktree uses it as its recorded base.
        while True:
            elig_names = {c["path"].name for c in repo_eligible}
            moved = []
            for c in list(repo_eligible):
                kept_deps = [d for d in dependents.get(c["branch"], []) if d not in elig_names]
                if kept_deps:
                    moved.append((c, f"base branch of {', '.join(sorted(kept_deps))}"))
            if not moved:
                break
            for c, why in moved:
                repo_eligible.remove(c)
                repo_skipped.append((repo, c["path"], c["branch"], why))

        elig_target = {c["branch"]: c["target"] for c in repo_eligible}

        def _base_depth(branch_name: str) -> int:
            depth, cur, seen = 0, branch_name, set()
            while cur in elig_target and cur not in seen:
                seen.add(cur)
                nxt = elig_target[cur]
                if nxt not in elig_target:
                    break
                depth += 1
                cur = nxt
            return depth

        repo_eligible.sort(key=lambda c: (-_base_depth(c["branch"]), c["path"].name))
        eligible.extend(repo_eligible)
        skipped.extend(repo_skipped)

    if not eligible and not skipped:
        print("No open worktrees.")
        return

    if dry_run:
        if eligible:
            note(f"Would remove {len(eligible)} worktree{'s' if len(eligible) != 1 else ''} (dry run):")
            table(["REPO", "WORKTREE", "BASE", "REASON"],
                  [[c["repo"], c["path"].name, c["target"], c["reason"]] for c in eligible], "  ")
        else:
            print("No worktrees eligible for cleanup.")
        if skipped:
            dim(f"Kept {len(skipped)} worktree{'s' if len(skipped) != 1 else ''}:")
            table(["REPO", "WORKTREE", "WHY"], [[r, p.name, w] for r, p, _, w in skipped], "  ")
        if eligible:
            dim(f"Dry run: nothing was removed. Re-run with --yes to remove the {len(eligible)} worktree{'s' if len(eligible) != 1 else ''} above.")
        return

    if not eligible:
        print("No worktrees eligible for cleanup.")
        if skipped:
            dim(f"Kept {len(skipped)} worktree{'s' if len(skipped) != 1 else ''}:")
            table(["REPO", "WORKTREE", "WHY"], [[r, p.name, w] for r, p, _, w in skipped], "  ")
        return

    herdr_active = panes is not None
    removed: list[dict] = []
    failed: list[tuple[dict, str]] = []
    touched_repos: set[str] = set()
    for i, c in enumerate(eligible, 1):
        if recheck_why := _gc_recheck(c, here, herdr_active):
            warn(f"  skipped {c['repo']}/{c['path'].name}: changed since scan ({recheck_why})")
            skipped.append((c["repo"], c["path"], c["branch"], recheck_why))
            continue
        step(f"{i}/{len(eligible)} remove {c['repo']}/{c['path'].name} ({c['reason']})")
        try:
            cancel_pending(c["repo"], c["path"])
            remove_worktree(c["base"], c["path"], force=False)
            git("worktree", "prune", cwd=c["base"])
            helpers_leave(c["repo"], c["path"].name, c["may_go"])
            if git_out("rev-parse", "--verify", f"refs/heads/{c['branch']}", cwd=c["base"]) == c["head"]:
                git("branch", "-D", c["branch"], cwd=c["base"])
            print(f"  removed {c['path']} and local branch {c['branch']}")
            removed.append(c)
            touched_repos.add(c["repo"])
        except Fail as e:
            warn(f"  could not remove {c['repo']}/{c['path'].name}: {e}")
            failed.append((c, str(e)))

    for repo in sorted(touched_repos):
        base = repo_root(repo) / "main"
        try:
            assert_base_on_clean_main(base)
            git("pull", "--ff-only", cwd=base, check=True, quiet=True)
        except Fail as e:
            warn(f"{repo}: main not pulled ({e})")

    if removed:
        ok(f"Removed {len(removed)} worktree{'s' if len(removed) != 1 else ''}.")
    if skipped:
        dim(f"Kept {len(skipped)} worktree{'s' if len(skipped) != 1 else ''}:")
        table(["REPO", "WORKTREE", "WHY"], [[r, p.name, w] for r, p, _, w in skipped], "  ")
    if failed:
        raise Fail(f"Could not remove {len(failed)} worktree{'s' if len(failed) != 1 else ''}: "
                   + "; ".join(f"{c['repo']}/{c['path'].name} ({e})" for c, e in failed))


# --- remove on close ----------------------------------------------------------
# grove remove (or its older names) run from inside the worktree
# (from its own agent tab) do every check, and the tracker step, now. The folder
# itself cannot go yet: on Windows a folder that is a process's working
# directory cannot be deleted, and elsewhere this tab would be left in a deleted
# folder. So grove starts a detached reaper (grove _reap, not in --help) and exits:
# the reaper waits until nothing holds the folder (inside herdr it first closes
# the worktree's workspace, once the agent there has finished its turn), checks
# again that nothing changed in it, and removes it as remove from outside would.
#
# A reaper's job is written to ~/.grove/pending/<repo>-<folder>.json while it
# waits (grove tickets and grove board show "removal pending") and its log to
# ~/.grove/logs/<repo>-<folder>.log. The same remove-* from outside the worktree
# works as before, stopping a waiting reaper first, and finishes one whose
# reaper died (a reboot).

STATE_DIR = Path.home() / ".grove"

LOG_CAP = 5 * 1024 * 1024  # a log file this big is rotated
LOG_KEEP = 2               # rotated copies kept beside the current file: name.log.1, name.log.2


def rotate_log(path, cap: int = LOG_CAP, keep: int = LOG_KEEP) -> bool:
    """Size-capped rotation by copy and truncate, so a process that holds the file open in append mode
    (a detached runner, the bridge) keeps writing to it and nothing is reopened. True if it rotated.
    Lines written between the copy and the truncate are lost. The writer's file must be one that
    always appends (open_log_append): a plain Windows handle keeps its old offset after the truncate."""
    path = Path(path)
    try:
        if path.stat().st_size <= cap:
            return False
        for n in range(keep, 1, -1):
            older = path.with_name(f"{path.name}.{n - 1}")
            if older.exists():
                os.replace(older, path.with_name(f"{path.name}.{n}"))
        with open(path, "rb") as src, open(path.with_name(f"{path.name}.1"), "wb") as dst:
            shutil.copyfileobj(src, dst)
        with open(path, "r+b") as f:
            f.truncate(0)
        return True
    except OSError:  # a log is never worth failing over
        return False


def open_log_append(path):
    """A binary file object on a log, every write of which goes to the file's current end, for the
    process that writes it and for a child that gets it as stdout/stderr. On Linux and macOS that is
    append mode, which a child inherits. On Windows a child does not inherit Python's append flag
    and would keep its old offset after rotate_log truncates the file (NULs fill the gap), so the
    handle is opened with FILE_APPEND_DATA and without FILE_WRITE_DATA: Windows then appends
    whatever the offset. Shared for read, write and delete, so rotate_log can copy and truncate."""
    path = str(path)
    if os.name != "nt":
        return open(path, "ab")
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    FILE_APPEND_DATA, SHARE_ALL, OPEN_ALWAYS, NORMAL = 0x4, 0x7, 4, 0x80
    h = k32.CreateFileW(path, FILE_APPEND_DATA, SHARE_ALL, None, OPEN_ALWAYS, NORMAL, None)
    if h is None or h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(h, os.O_APPEND | os.O_BINARY if hasattr(os, "O_BINARY") else os.O_APPEND), "ab")


# The reaper's clocks; GROVE_REAP_POLL / GROVE_REAP_SETTLE shorten them (the tests do).
REAP_POLL = float(os.environ.get("GROVE_REAP_POLL") or 1.0)  # seconds between holder checks; 5x after the first ten minutes
REAP_HERDR_SETTLE = float(os.environ.get("GROVE_REAP_SETTLE") or 5.0)  # herdr: at least this long, and two idle reads in a row, before closing
REAP_TIMEOUT = 12 * 3600  # a tab left open longer than this: the reaper gives up, and says so in its log
# A detached child, one code path: on Windows its own console without a window
# (so the git it runs opens none), its own process group, and out of the
# parent's job when the job allows it; elsewhere a new session, so a closing
# terminal's hangup does not reach it. The Windows flags are 0 elsewhere, and
# start_new_session is ignored on Windows.
DETACH = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
BREAKAWAY = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)


def pending_files(repo: str, folder: str, state: Path = STATE_DIR) -> tuple[Path, Path]:
    """A worktree's pending-removal marker and its reaper's log."""
    return state / "pending" / f"{repo}-{folder}.json", state / "logs" / f"{repo}-{folder}.log"


def pending_marker(repo: str, path: Path) -> tuple[Path, dict] | None:
    """The removal pending for this worktree, if any: its marker in
    STATE_DIR, and its job, as the reaper got it."""
    marker, _ = pending_files(repo, path.name, STATE_DIR)
    try:
        job = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if state_newer(marker, job):  # a newer format: not ours to read, stop or drop
        return None
    if os.path.realpath(job.get("path", "")) == os.path.realpath(path):
        return marker, job
    return None


def pending_job(repo: str, path: Path) -> dict | None:
    """The removal pending for this worktree, if any: its job."""
    found = pending_marker(repo, path)
    return found[1] if found else None


def reaper_proc(job: dict):
    """The job's reaper process while it runs, else None."""
    if psutil is None:
        return None
    try:
        p = psutil.Process(job["pid"])
        return p if abs(p.create_time() - job["started"]) < 1 else None
    except (psutil.Error, KeyError, TypeError):
        return None


def pending_text(job: dict) -> str:
    if reaper_proc(job):
        return f"removal pending: once the tabs in it close (log {job['log']})"
    return f"removal pending, but its reaper is not running (a reboot?): {job['again']} from another folder finishes it"


def pending_why(job: dict) -> str:
    """What a pending removal waits on, for grove tui: its reaper's latest log
    line from this run ("held by ssh tunnel (pid 49072)"), without its time;
    or that its reaper is not running. "" when its log says nothing yet."""
    if not reaper_proc(job):
        return "its reaper is not running (a reboot?)"
    try:
        with open(job["log"], "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 8192))
            tail = f.read().decode("utf-8", errors="replace")
    except (OSError, KeyError, TypeError):
        return ""
    lines = [l for l in tail.splitlines() if l.strip()]
    starts = [i for i, l in enumerate(lines) if l.startswith("--- ")]
    run = lines[starts[-1] + 1:] if starts else lines
    return re.sub(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", "", run[-1]) if run else ""


def cancel_pending(repo: str, path: Path) -> None:
    """remove-* from outside: the removal happens now, so a reaper still
    waiting for the folder is stopped and its marker dropped."""
    found = pending_marker(repo, path)
    if not found:
        return
    marker, job = found
    p = reaper_proc(job)
    if p:
        for q in [*p.children(recursive=True), p]:  # a venv launcher's python is its child
            try:
                q.terminate()
            except psutil.Error:
                pass
        psutil.wait_procs([p], timeout=5)
        print(f"  stopped the reaper that was waiting to remove it (pid {job['pid']})")
    marker.unlink(missing_ok=True)


def on_close_plan(repo: str, path: Path, held: list[dict], scan, close_holders: bool) -> dict:
    """clear_holders run from inside the worktree: what remove_on_close needs.
    Refuses (touching nothing) when the reaper itself would hold the folder,
    or herdr has an agent or pane there that outside herdr_check refuses too.
    {"pending": job} when a reaper already waits to remove it."""
    for p in (sys.executable, __file__):
        if _inside(os.path.realpath(p), os.path.realpath(path)):
            raise Fail(f"This grove runs from inside {path} ({p}), so it would hold the folder open itself. Run the installed grove command instead.")
    job = pending_job(repo, path)
    if job and reaper_proc(job):
        ok(f"{path}: {pending_text(job)}. Nothing more to do here; this command did not start a second one.")
        return {"pending": job}
    herdr_plan = None
    if scan and (scan[0] or scan[1]):
        herdr_check(*scan, close_holders)
        herdr_plan = {"label": herdr_label(repo, path.name), "pane": os.environ.get("HERDR_PANE_ID", ""),
                      "workspace": any(w["workspace_id"] == os.environ.get("HERDR_WORKSPACE_ID") for w in scan[0]),
                      "workspace_ids": [w["workspace_id"] for w in scan[0]]}
    rest = [h for h in held if not h["yours"]]
    if rest:
        note(f"Also in {path} (the removal waits for these to end too; most go when this tab closes):")
        show_holders(rest)
    return {"herdr": herdr_plan}


def remove_on_close(repo: str, base: Path, path: Path, plan: dict, step_label: str, again: str, **extra) -> None:
    """Start the reaper that removes the worktree once nothing holds it, and say so."""
    step(f"{step_label} remove {path.name} once this tab closes")
    marker, log = pending_files(repo, path.name)
    if state_newer(marker):  # before a reaper is started that could not record itself
        raise Fail(f"{marker} was written by a newer grove: its pending removal is left as it is, and nothing was started.")
    job = {"repo": repo, "base": str(base), "path": str(path), "head": git_out("rev-parse", "HEAD", cwd=path),
           "herdr": plan["herdr"], "again": again, "log": str(log), "token": os.urandom(8).hex(), **extra}
    marker.parent.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    args = [sys.executable, os.path.abspath(__file__), "_reap", json.dumps(job)]
    rotate_log(log)
    with open_log_append(log) as out:
        kw = dict(cwd=base, stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True, start_new_session=True)
        try:
            p = subprocess.Popen(args, creationflags=DETACH | BREAKAWAY, **kw)
        except OSError:  # a job that refuses breakaway
            p = subprocess.Popen(args, creationflags=DETACH, **kw)
    try:
        started = psutil.Process(p.pid).create_time()
    except psutil.Error:
        started = 0
    marker.write_text(json.dumps({"format": STATE_FORMAT, **job, "pid": p.pid, "started": started}, indent=2), encoding="utf-8")
    print(f"  reaper pid {p.pid}, log {log}")
    what = ("the checkout and its review branches" if job.get("pr") else
            f"the worktree and branch {job['branch']}, then main is pulled")
    h = plan["herdr"]
    if h and h["workspace"]:
        ok(f"Checks passed. herdr closes workspace \"{h['label']}\" once this session is idle; then {path} is removed ({what}).")
    else:
        ok(f"Checks passed. {path} is removed once this tab closes ({what}). Close it when you are done here.")
    dim(f"  Until then grove tickets shows it as removal pending. If it is still there later, {again} from another folder finishes it.")


def cmd_reap(a) -> None:
    """The reaper (grove _reap <job>), started by remove_on_close, detached, its
    output going to the log. Waits until nothing holds the folder, checks that
    nothing changed in it since the command's checks, and removes it."""
    job = json.loads(a.job)
    marker, _ = pending_files(job["repo"], Path(job["path"]).name)
    print(f"--- {_dt.datetime.now():%Y-%m-%d %H:%M:%S} reaper pid {os.getpid()}: remove {job['path']} once nothing holds it")
    try:
        reap(job)
    except Exception as e:  # the log is the only place anyone sees this
        reap_log(f"failed: {type(e).__name__}: {e}. Nothing more is removed; {job['again']} from another folder finishes it.")
    finally:
        try:
            rec = json.loads(marker.read_text(encoding="utf-8"))
            if rec.get("token") == job["token"] and not state_newer(marker, rec):
                marker.unlink()
        except (OSError, ValueError):
            pass


def reap_log(msg: str) -> None:
    print(f"{_dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def reap(job: dict) -> None:
    repo, base, path = job["repo"], Path(job["base"]), Path(job["path"])
    start = time.time()
    deadline = start + REAP_TIMEOUT
    if job["herdr"]:
        reap_herdr(job, deadline)
    last, tried = None, set()
    while True:
        if time.time() >= deadline:
            reap_log(f"gave up after {REAP_TIMEOUT // 3600} hours: still held. Nothing removed; {job['again']} from another folder finishes it.")
            return
        if not path.exists():
            reap_log(f"{path} is gone already (removed by hand?). Nothing more to do.")
            return
        held = holders(path)
        if held:
            if stop_orphan_tunnels(held, tried):
                continue  # look again at once: it may have been the last
            lasting = [h for h in held if not transient(h)]
            names = sorted(holder_text(h) for h in lasting)
            if names and names != last:
                reap_log(f"held by {', '.join(names)}")
                last = names
            # Only a git status read passing through: it ends on its own in a moment.
            time.sleep(REAP_POLL if not lasting or time.time() - start < 600 else 5 * REAP_POLL)
            continue
        why = changed_since(job)
        if why:
            reap_log(f"{why} since the checks, so nothing is removed. Look at it; {job['again']} from another folder removes it.")
            return
        reap_log("nothing holds it any more: removing")
        try:
            remove_worktree(base, path, job["force"])
            break
        except Fail as e:
            reap_log(f"{e} Trying again.")
            last = None
            time.sleep(REAP_POLL)
    git("worktree", "prune", cwd=base)
    if not job.get("pr"):
        helpers_leave(repo, path.name, job.get("helpers", []))  # before the branch they were cut from goes
    if job.get("branch"):
        git("branch", "-D", job["branch"], cwd=base)
    if job.get("pr"):
        # A review: its leftover branches; main is not pulled, as from outside.
        for b in review_branches(repo, base, job["pr"], set(job["shas"]), path):
            git("branch", "-D", b, cwd=base)
    else:
        try:
            assert_base_on_clean_main(base)
            git("pull", "--ff-only", cwd=base)
        except Fail as e:
            reap_log(f"{e} main not pulled.")
    reap_log(f"removed {path}")


# A git this young (seconds) holding the folder is a status read passing
# through (grove tui's, grove board's), not a tab left open: the reaper waits
# it out without naming it.
TRANSIENT_GIT = 30


def transient(h: dict) -> bool:
    return h["name"].lower() == "git" and bool(h.get("created")) and time.time() - h["created"] < TRANSIENT_GIT


def stop_orphan_tunnels(held: list[dict], tried: set[int]) -> bool:
    """The reaper's one exception to waiting: it stops an orphaned, idle ssh
    tunnel (orphan_tunnel) holding the folder, and logs it (its pid and local
    ports, never where it forwards to). Each pid is tried once. True when it
    stopped one."""
    stopped = False
    for h in held:
        if h["pid"] in tried:
            continue
        ports = orphan_tunnel(h)
        if not ports:
            continue
        tried.add(h["pid"])
        what = f"ssh tunnel (pid {h['pid']}), local port{'s' if len(ports) > 1 else ''} {', '.join(map(str, ports))}"
        if stop_process(h["proc"]):
            reap_log(f"stopped {what}: its parent is gone and nothing is connected")
            stopped = True
        else:
            reap_log(f"could not stop {what}; waiting for it to end")
    return stopped


def changed_since(job: dict) -> str:
    """Why the worktree may not go after all ("" when it may): a new commit
    since the checks, or (unless --force) changes in it."""
    path = Path(job["path"])
    if not any(os.path.realpath(p) == os.path.realpath(path) for p, _ in open_worktrees(job["repo"])):
        return ""  # half removed already (git unregistered it): finishing the delete is all that is left
    head = git_out("rev-parse", "HEAD", cwd=path)
    if head != job["head"]:
        return f"HEAD moved from {job['head'][:8]} to {head[:8] or '?'}"
    if not job["force"] and (subs := submodule_changes(path)):
        return f"its submodule has changes ({'; '.join(subs)})"
    if not job["force"] and git_out("status", "--porcelain", cwd=path):
        return "it has uncommitted changes"
    return ""


def reap_herdr(job: dict, deadline: float) -> None:
    """Inside herdr: once the agent in the pane that ran the command has
    finished its turn (it still moves the ticket and reports after grove
    returns), close the worktree's workspace, and the other panes in it that
    the command was allowed to close, as remove does from outside."""
    h, path = job["herdr"], Path(job["path"])
    reap_log(f"herdr: closes workspace \"{h['label']}\" once its claude is idle")
    start, calm, errors = time.time(), 0, 0
    while time.time() < deadline:
        time.sleep(REAP_POLL)
        try:
            snap = herdr_snapshot()
            errors = 0
        except HerdrError as e:
            errors += 1
            if errors < 5:
                continue
            reap_log(f"herdr: {e}. Not closing the workspace; waiting for its tabs to close.")
            return
        pane = next((p for p in snap.get("panes", []) if p.get("pane_id") == h["pane"]), None)
        busy = bool(pane and pane.get("agent") and pane.get("agent_status") in ("working", "blocked"))
        calm = 0 if busy else calm + 1
        if calm >= 2 and time.time() - start >= REAP_HERDR_SETTLE:
            break
    else:
        return
    scan = herdr_scan(job["repo"], path)
    if scan is None:
        return
    spaces, panes = scan
    own = {w["workspace_id"] for w in spaces}
    others = [p for p in panes if p["workspace_id"] not in own and p["pane_id"] != h["pane"]] if job["close_holders"] else []
    saved = h.get("workspace_ids") or []
    if spaces or others or saved:
        close_workspaces(job["repo"], path, spaces, others, "herdr:", saved)


# --- commands: publish-quick --------------------------------------------------

def cmd_publish_quick(a) -> None:
    a.folder = quick_branch(a.shortname)
    cmd_publish(a)


def publish_folder(repo: str, raw: str) -> str:
    """The worktree folder grove publish was given: quick-<Name>, or a ticket's
    folder, by its whole name or its key (PROJ-9841, GH-12) when one matches."""
    if raw.startswith("quick-"):
        return raw
    root = repo_root(repo)
    m = re.match(r"^([A-Z][A-Z0-9]+-[0-9]+)(?:[-_].*)?$", raw)
    if not m:
        raise Fail(f"Give a quick change's folder (quick-<Name>) or a ticket's (PROJ-XXXX[-Name]), not {raw}.")
    if (root / raw).is_dir() and raw != m.group(1):
        return raw
    dirs = [d.name for d in sorted(root.iterdir()) if d.is_dir() and re.match(rf"^{re.escape(m.group(1))}[-_]", d.name)] if root.is_dir() else []
    if len(dirs) != 1:
        raise Fail(f"No worktree folder {root / raw}" if not dirs else
                   f"More than one worktree matches {raw} ({', '.join(dirs)}): give the whole folder name.")
    return dirs[0]


def cmd_publish(a) -> None:
    """Push a quick change, or a no-code ticket's notes, straight to main (or
    the base it was cut from), no PR: directPush repos only. A code ticket
    always goes through a PR."""
    direct = [r["name"] for r in load_repos() if skips_review(policy(r))]
    branch = publish_folder(a.repo, a.folder)
    quick = branch.startswith("quick-")
    what = "quick change" if quick else "ticket"
    entry = find_repo(a.repo)
    if entry and policy(entry)["protected"]:
        raise Fail(f'{a.repo} is protected: review is never skipped there, whatever its directPush says. Finish this {what} with /finish-ticket (a PR).')
    if a.repo not in direct:
        raise Fail(f'{a.repo} never skips review: finish this {what} with /finish-ticket (a PR). Repos that may push straight to main ("directPush": true, grove policy): {", ".join(direct) or "none"}.')
    base = ticket_base(a.repo)
    path = repo_root(a.repo) / branch
    if not path.is_dir():
        raise Fail(f"No {'quick ' if quick else ''}worktree at {path}.")
    if not quick and not no_code_notes(a.repo, path):
        folder = policy(find_repo(a.repo))["ticketsFolder"]
        where = f" (its notes in {folder}/{branch}/)" if folder else ""
        raise Fail(f"{branch} is a code ticket: finish it with /finish-ticket (a PR). Only a quick change or a no-code ticket{where} may skip the PR.")
    current = git_out("branch", "--show-current", cwd=path)
    if current != branch:
        raise Fail(f"{path} is on '{current}', not {branch}.")
    if git_out("status", "--porcelain", cwd=path):
        raise Fail(f"{path} has uncommitted changes. Commit them first; only commits are pushed.")
    target = base_branch(base, branch)  # the branch it was cut from (--base), else main

    step(f"1/3 rebase on origin/{target}")
    git("fetch", "origin", "--prune", "--quiet", cwd=path)
    if not git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{target}", cwd=path):
        raise Fail(f"origin/{target} (the base {branch} was cut from) does not exist; nothing was pushed.")
    if git("rebase", f"origin/{target}", cwd=path):
        git("rebase", "--abort", cwd=path)
        raise Fail(f"Rebase on origin/{target} hit conflicts and was aborted; nothing was pushed. Resolve with 'git rebase origin/{target}' in {path}.")
    count = git_count(f"origin/{target}..HEAD", path)
    if count:
        run_pre_finish(a.repo, path, bool(getattr(a, "skip_pre_finish", False)))
    if count and not getattr(a, "anyway", False) and (why := "\n".join(
            w for w in (identity_refusal(path, a.repo, [f"origin/{target}..HEAD"]),
                        commit_rules_refusal(path, a.repo, [f"origin/{target}..HEAD"], f"origin/{target}")) if w)):
        raise Fail(why)
    if count == 0:
        step(f"2/3 nothing to push: {branch} has no commits that {target} lacks")
    else:
        step(f"2/3 push {count} commit(s) to {target} (no PR)")
        git("log", "--oneline", "--reverse", f"origin/{target}..HEAD", cwd=path)
        if git("push", "origin", f"HEAD:{target}", cwd=path):
            raise Fail(f"git push to {target} failed; main was not pulled.")

    step(f"3/3 pull main ({base})")
    assert_base_on_clean_main(base)
    git("pull", "--ff-only", cwd=base, check=True)
    pushed = f"Pushed to {target}" if count else "Nothing pushed"
    ok(f"{pushed}. main is at {git_out('log', '--oneline', '-1', cwd=base)}. Clean up with grove remove (in it: removed once its tab closes) or grove remove {a.repo} {branch}.")
    if not quick:
        print("  No PR, so the ticket was not moved: move it as its state says (the /finish-ticket skill does).")


# --- commands: pre-finish -------------------------------------------------------
# A repo's "preFinish" policy is a command (style checks, a patch checker, the
# project's own precheck) that must pass before anything is pushed. /finish-ticket
# runs grove pre-finish before its push, grove publish runs it itself.

def _file_digest(p: Path, _seen: frozenset[str] = frozenset()) -> tuple:
    """Content fingerprint of one worktree path (never follows symlinks)."""
    import hashlib
    try:
        st = os.lstat(p)
    except OSError:
        return ("missing",)
    if stat.S_ISLNK(st.st_mode):
        try:
            return ("link", os.readlink(p))
        except OSError:
            return ("link", None)
    if stat.S_ISDIR(st.st_mode):
        if (p / ".git").exists():
            return ("gitdir", stat.S_IMODE(st.st_mode), worktree_snapshot(p, _seen))
        return ("dir", stat.S_IMODE(st.st_mode))
    if not stat.S_ISREG(st.st_mode):
        return ("other", stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode))
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
    except OSError:
        return ("unreadable", stat.S_IMODE(st.st_mode))
    return ("file", stat.S_IMODE(st.st_mode), h.hexdigest())


def worktree_snapshot(path: Path, _seen: frozenset[str] = frozenset()) -> tuple[bytes, dict[str, tuple]]:
    """State of a worktree: git status --porcelain=v2 (HEAD, index hashes, modes,
    untracked paths) plus content digests of every dirty or untracked path (and
    nested snapshots of dirty submodules), so a second edit to an already-modified,
    untracked, or submodule file is still detected."""
    key = os.path.realpath(path)
    if key in _seen:
        return b"", {}
    seen = _seen | {key}
    raw = git_bytes("status", "--porcelain=v2", "--branch", "-uall", "-z", cwd=path)
    if not raw:
        return raw, {}
    root: Path | None = None
    digests: dict[str, tuple] = {}
    records = iter(raw.split(b"\0"))
    for rec in records:
        if not rec or rec.startswith(b"#"):
            continue
        kind = rec[:1]
        if kind == b"1":
            parts = rec.split(b" ", 8)
            rel_b = parts[8] if len(parts) > 8 else b""
        elif kind == b"2":
            parts = rec.split(b" ", 9)
            rel_b = parts[9] if len(parts) > 9 else b""
            next(records, None)  # skip <origPath>
        elif kind == b"u":
            parts = rec.split(b" ", 10)
            rel_b = parts[10] if len(parts) > 10 else b""
        elif kind == b"?":
            rel_b = rec[2:]
        else:
            continue
        if rel_b:
            if root is None:
                top = git_bytes("rev-parse", "--show-toplevel", cwd=path).rstrip(b"\r\n")
                root = Path(os.fsdecode(top)) if top else path
            rel = os.fsdecode(rel_b)
            digests[rel] = _file_digest(root / rel, seen)
    return raw, digests


def run_pre_finish(repo: str, path: Path, skip: bool = False) -> str:
    """Run the repo's preFinish command in path. Returns "" when there is none or
    it passed, else the line for the PR body (skipped). A failure raises Fail,
    its output already shown, so nothing is pushed."""
    entry = find_repo(repo)
    command = policy(entry)["preFinish"] if entry else None
    if not command:
        return ""
    if skip:
        warn(f"preFinish skipped (--skip-pre-finish): {command}")
        return f"preFinish check skipped (`{command}` was not run before this push)."
    step(f"preFinish: {command}")
    before = worktree_snapshot(path)
    try:
        # shell=True: sh -c, or cmd /c with the quoting cmd expects when the command starts with a quote
        code = subprocess.run(command, shell=True, cwd=path).returncode
    except OSError as e:
        raise Fail(f"preFinish could not start ({command}): {e}. Nothing was pushed.") from None
    if code == 127 or (os.name == "nt" and code == 9009):
        raise Fail(f"preFinish command not found ({command}), exit {code}. Nothing was pushed. Fix the policy (grove policy {repo} --set preFinish=...), "
                   f"or pass --skip-pre-finish (recorded in the PR body) when the user says so.")
    if code:
        raise Fail(f"preFinish failed (exit {code}): {command}. Nothing was pushed. Fix what it reports and commit, "
                   f"or pass --skip-pre-finish (recorded in the PR body) when the user says so.")
    if worktree_snapshot(path) != before:
        raise Fail(f"preFinish changed the worktree ({command}): its edits are not in the commits, so they would stay behind. "
                   f"Nothing was pushed. Review and commit them, then finish again.")
    ok("preFinish passed")
    return ""


def cmd_pre_finish(a) -> None:
    """grove pre-finish [path] [--skip-pre-finish]: the repo's preFinish check,
    for /finish-ticket before it pushes. With --skip-pre-finish it runs nothing
    and prints the line the PR body must carry."""
    path = Path(a.path).resolve() if a.path else here_checkout()[1]
    try:
        repo = path.relative_to(os.path.realpath(DEV_ROOT)).parts[0]
    except ValueError:
        raise Fail(f"{path} is not under {DEV_ROOT} (<repo>/<folder>).") from None
    line = run_pre_finish(repo, path, a.skip_pre_finish)
    if line:
        print(f"PR body line: {line}")
    elif not (find_repo(repo) and policy(find_repo(repo))["preFinish"]):
        print(f"  No preFinish check for {repo}: nothing to run.")


# --- commands: review checkouts -----------------------------------------------
# Reviewing someone else's PR: <dev>/<repo>/review-PR<N>, a detached worktree at
# the PR's head commit with the same dependency setup as a change's worktree. It
# has no local branch and is read-only: nothing is edited or committed there.
# grove remove takes it away again when the review is done; no tracker moves.

REVIEW_RE = re.compile(r"^review-PR([1-9][0-9]*)$", re.I)


def pr_number(raw: str) -> str:
    """401, #401, PR401, PR-401 and review-PR401 all mean PR 401."""
    m = re.match(r"^(?:review-PR|PR-?|#)?([1-9][0-9]*)$", raw, re.I)
    if not m:
        raise Fail(f"Invalid PR '{raw}' (a number: 401, #401 or PR401).")
    return m.group(1)


def review_path(repo: str, n: str) -> Path:
    return repo_root(repo) / f"review-PR{n}"


def gh_pr(base: Path, n: str, repo: str | None = None, slug: str = "") -> tuple[dict | None, str]:
    """(pr, "") with number, title, state (OPEN/CLOSED/MERGED), isDraft,
    reviewDecision, headRefOid, headRefName and url, or (None, why). gh finds
    the repo from the base clone's origin, unless repo's PRs are elsewhere
    (pr_home: a fork) or slug names the GitHub repo the PR is on."""
    where = ["-R", slug] if slug else pr_repo_args(repo)
    return gh_json(["pr", "view", n, *where, "--json", "number,title,state,isDraft,reviewDecision,headRefOid,headRefName,url"], cwd=base)


def pr_state(pr: dict) -> str:
    """merged, closed, or open / draft with its review decision: "open, approved"."""
    if pr["state"] != "OPEN":
        return pr["state"].lower()
    decision = (pr.get("reviewDecision") or "").lower().replace("_", " ")
    return ("draft" if pr.get("isDraft") else "open") + (f", {decision}" if decision else "")


def review_status(pr: dict, path: Path) -> str:
    """pr_state, plus a note when the PR has commits the checkout lacks."""
    moved = path.is_dir() and git_out("rev-parse", "HEAD", cwd=path) not in ("", pr["headRefOid"])
    return pr_state(pr) + (", new commits: grove new-review again" if moved else "")


def review_home(repo: str, base: Path, slug: str = "") -> tuple[str, str]:
    """(GitHub repo, remote of the base clone) a PR to review is on: slug's, when
    the request names one and a remote reaches it; else repo's PRs' (pr_home)."""
    home_slug, home_remote = pr_home(repo)
    if not slug or slug.lower() == home_slug.lower():
        return home_slug, home_remote
    slugs, _ = clone_remotes(base)
    named = [r for r, sl in slugs.items() if sl.lower() == slug.lower()]
    return slug, "origin" if "origin" in named or not named else named[0]


def fetch_pr_head(base: Path, n: str, pr: dict, remote: str = "origin") -> str:
    """Fetch the PR's head (refs/pull/<N>/head, which works for a fork's PR too)
    from the remote its repo is, without making a local branch. Returns the commit."""
    if git("fetch", "--quiet", remote, f"refs/pull/{n}/head", cwd=base):
        raise Fail(f"git fetch of PR #{n}'s head failed.")
    sha = git_out("rev-parse", "FETCH_HEAD", cwd=base)
    if sha != pr["headRefOid"]:
        note(f"  the PR moved while fetching: checking out {sha[:8]}, not {pr['headRefOid'][:8]}")
    return sha


def review_ready_notes(repo: str, n: str, pr: dict) -> None:
    print(f"  PR #{n} ({pr_state(pr)}): {pr['title']}  {pr['url']}")
    print("  A review checkout is read-only: nothing is edited or committed there. In its agent tab: /review-pr")
    print(f"  New commits on the PR later: grove new-review {repo} {n} again. When done: grove remove (in it) or grove remove {repo} review-PR{n}")


def cmd_new_review(a) -> None:
    asked_agent(a)
    n = pr_number(a.pr)
    base = ticket_base(a.repo)
    path = review_path(a.repo, n)
    where, remote = review_home(a.repo, base, getattr(a, "pr_repo", None) or "")
    pr, why = gh_pr(base, n, slug=where)
    if pr is None:
        raise Fail(f"Cannot read PR #{n} of {a.repo} ({why}).")
    no_install = bool(getattr(a, "no_install", False))  # an outside fork's PR in bot mode: its code is read, never built or run
    if path.exists():
        refresh_review(a.repo, base, path, n, pr, remote, no_install)
        return
    if pr["state"] != "OPEN":
        warn(f"PR #{n} is {pr['state'].lower()}; checking it out anyway.")
    assert_base_on_clean_main(base)
    setup = worktree_setup(a.repo)
    check_copies(base, setup)
    steps = 6 if herdr_bin() and not getattr(a, "no_open", False) else 5  # no_open: grove review opens no workspace or agent
    step(f"1/{steps} git pull  ({base})")
    git("pull", "--ff-only", cwd=base, check=True)
    step(f"2/{steps} fetch PR #{n}'s head ({pr['headRefName']})")
    sha = fetch_pr_head(base, n, pr, remote)
    step(f"3/{steps} git worktree add --detach {path} {sha[:8]}   (no local branch)")
    git("worktree", "add", "--detach", str(path), sha, cwd=base, check=True)
    step(f"4/{steps} dependencies")
    if no_install:
        dim("  skipped: this PR is from an outside fork, so nothing of it is built or run here (a read-only review)." if not getattr(a, "defer_install", False)
            else "  skipped for now: a tiered review installs only once it has chosen the full review.")
    else:
        install_dependencies(a.repo, base, path, setup, review=True)
    hint_ignored(a.repo, base, path)
    dim("  Data and caches stay in main; see the Data lives once rule.")
    opened = steps == 6 and herdr_open(a.repo, path, f"5/{steps}", model=getattr(a, "model", None), agent=asked_agent(a),
                                       mode=getattr(a, "mode", None))
    worktree_ready(path, f"{steps}/{steps}", opened)
    review_ready_notes(a.repo, n, pr)


def refresh_review(repo: str, base: Path, path: Path, n: str, pr: dict, remote: str = "origin", no_install: bool = False) -> None:
    """new-review for a checkout that exists: move it to the PR's current head,
    for a second look after the author pushed."""
    if not any(os.path.realpath(p) == os.path.realpath(path) for p, _ in open_worktrees(repo)):
        raise Fail(f"{path} exists but is not a worktree of {base}. Move it aside and re-run.")
    if git_out("branch", "--show-current", cwd=path):
        raise Fail(f"{path} has a branch checked out; a review checkout is detached. Remove it (grove remove {repo} review-PR{n}) and re-run.")
    head = git_out("rev-parse", "HEAD", cwd=path)
    if head == pr["headRefOid"]:
        ok(f"{path} is at PR #{n}'s head already ({head[:8]}).")
        review_ready_notes(repo, n, pr)
        return
    if git_out("status", "--porcelain", "--untracked-files=no", cwd=path):
        raise Fail(f"{path} has changes to tracked files, and a review checkout is read-only. Look at them (git -C \"{path}\" status) and discard them first.")
    step(f"1/2 fetch PR #{n}'s head ({pr['headRefName']})")
    sha = fetch_pr_head(base, n, pr, remote)
    step(f"2/2 move the checkout {head[:8]} -> {sha[:8]}")
    git("checkout", "--quiet", "--detach", sha, cwd=path, check=True)
    if git_ok("merge-base", "--is-ancestor", head, sha, cwd=path):
        print("  new commits since the last look:")
        git("log", "--oneline", "--reverse", f"{head}..{sha}", cwd=path)
    else:
        note(f"  the PR was rebased or force-pushed: compare {head[:8]} with {sha[:8]}, not only the new commits")
    init_submodules(path)  # a PR that moves a submodule's pin: the checkout shows the PR's
    deps = ["package-lock.json", *PYTHON_FILES]
    changed = git_out("diff", "--name-only", head, sha, "--", *deps, cwd=path).split()
    if changed and no_install:
        dim(f"  {', '.join(changed)} changed: not installed (an outside fork's PR is never built or run here).")
    elif changed:
        print(f"  {', '.join(changed)} changed:")
        setup = worktree_setup(repo)
        check_copies(base, setup)
        install_dependencies(repo, base, path, setup, review=True)
    elif is_dir_link(path / ".venv") and not no_install:
        build_venv(base, path, True, worktree_setup(repo)["python"][0])  # a checkout from before worktrees had their own venv
    ok(f"{path} is at PR #{n}'s head.")
    review_ready_notes(repo, n, pr)


# --- grove review: the PR reviewer (grove_review.py, GH-75) ---------------------------

REVIEW_DIR = STATE_DIR / "review"


def bot_review_file(slug: str, n: str) -> Path:
    """One file per PR (so two reviews finishing together never overwrite each other's), named by the GitHub repo."""
    return REVIEW_DIR / "last" / (re.sub(r"[^A-Za-z0-9._-]", "_", slug) + f"#{n}.json")


def bot_review_last(slug: str, n: str) -> dict:
    """What the last posted review of this PR covered: {"sha", "blockers"}."""
    try:
        return json.loads(bot_review_file(slug, n).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def bot_review_remember(slug: str, n: str, sha: str, blockers: list[str]) -> None:
    path = bot_review_file(slug, n)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"sha": sha, "blockers": blockers}, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def bot_review_save_raw(slug: str, n: str, sha: str, reply: str, kind: str = "reply") -> Path:
    """The agent's reply as it came, beside the review state, so a refused one can be read.
    One file per run (a time and the process in the name): a repeated review never replaces an earlier reply."""
    path = REVIEW_DIR / "raw" / (re.sub(r"[^A-Za-z0-9._-]", "_", slug) + f"#{n}-{sha[:12]}-{time.time_ns()}-{os.getpid()}-{kind}.txt")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(reply, encoding="utf-8")
    except OSError:
        pass  # a reply that cannot be saved is still reviewed
    return path


def _win_pid_alive(pid: int) -> bool:
    """Windows process check without psutil, via kernel32 OpenProcess + GetExitCodeProcess."""
    if pid <= 0 or pid > 0xFFFFFFFF:
        return False
    import ctypes  # noqa: PLC0415
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.GetExitCodeProcess.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    handle = k32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: process exists
    try:
        code = ctypes.c_uint32()
        if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


def _pid_alive(pid: int) -> bool:
    """Whether process pid is running (not gone, and not a zombie)."""
    if pid <= 0:
        return False
    if psutil is not None:
        if not psutil.pid_exists(pid):
            return False
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
        except psutil.Error:
            return True
    if os.name == "nt":
        return _win_pid_alive(pid)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_lock_pid(path: Path) -> int | None:
    """The PID stored in a lock file, 0 if unreadable/corrupt, or None if the file disappeared."""
    try:
        return int(path.read_text(encoding="utf-8").strip() or 0)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return 0


def _unlink_if_same(path: Path, expected_id: tuple[int, int]) -> None:
    try:
        cur = path.stat()
        if (cur.st_dev, cur.st_ino) == expected_id:
            path.unlink(missing_ok=True)
    except OSError:
        pass


PID_LOCK_GUARD_WAIT = 2.0  # seconds a lock's taking or releasing waits for another one in progress


def _pid_lock_guard(path: Path):
    """The OS file lock every take-over and release of the locks in path's folder happens under, so a stale
    lock is checked and removed in one step that no other run can come between. It lives beside that folder
    and is never removed; the OS drops it when its holder exits, crashed or not. Yields whether it was got
    within PID_LOCK_GUARD_WAIT seconds."""
    import contextlib

    @contextlib.contextmanager
    def held():
        guard = path.parent.parent / f".{path.parent.name}.lockguard"
        fd = os.open(guard, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                import fcntl  # noqa: PLC0415

                def take():
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

                def give():
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except ImportError:
                import msvcrt  # noqa: PLC0415

                def take():
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

                def give():
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            deadline = time.monotonic() + PID_LOCK_GUARD_WAIT
            got = False
            while True:
                try:
                    take()
                    got = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.02)
            try:
                yield got
            finally:
                if got:
                    give()
        finally:
            os.close(fd)
    return held()


def pid_lock(path: Path, busy, fail=Fail):
    """One process at a time at path: a lock file naming its process, written whole first then linked into place
    so a concurrent arrival never sees it empty. One left by a process that is gone is taken over; on exit, only
    this holder's own lock is removed. Taking over and removing happen under _pid_lock_guard, so two runs that
    find the same stale lock can never both take it, nor one remove the other's. busy(pid) formats the refusal."""
    import contextlib

    def refuse(pid):
        if pid and _pid_alive(pid):
            return fail(busy(pid))
        return fail(f"Cannot take the lock {path}: another run is taking it over right now. Try again.")

    @contextlib.contextmanager
    def held():
        path.parent.mkdir(parents=True, exist_ok=True)
        mine = path.with_name(f"{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
        mine.write_text(str(os.getpid()), encoding="utf-8")  # written whole first, then linked into place: never seen empty
        try:
            mine_id = (lambda st: (st.st_dev, st.st_ino))(mine.stat())
            with _pid_lock_guard(path) as got:
                if not got:
                    raise refuse(_read_lock_pid(path))
                for _ in range(3):
                    try:
                        os.link(mine, path)  # atomic: it exists with its content, or another process holds it
                        break
                    except FileExistsError:
                        pid = _read_lock_pid(path)
                        if pid is None:
                            continue
                        if _pid_alive(pid):
                            raise fail(busy(pid))
                        # Its owner is gone, and under the guard nobody else can take or remove it meanwhile.
                        path.unlink(missing_ok=True)
                else:
                    raise fail(f"Cannot take the lock {path}.")
        finally:
            mine.unlink(missing_ok=True)
        try:
            yield
        finally:
            with _pid_lock_guard(path):  # removed even if the guard is not got in time: it is this holder's own
                _unlink_if_same(path, mine_id)
    return held()


def review_lock(slug: str, n: str):
    """Never two reviews at once of one PR: a lock file naming its process, taken before the work and
    released after; one left by a process that is gone is taken over."""
    path = REVIEW_DIR / "locks" / (re.sub(r"[^A-Za-z0-9._-]", "_", slug) + f"#{n}.lock")
    return pid_lock(path, lambda pid: f"A review of PR #{n} is already running (process {pid}); there is never a second one at once.")


def review_app_poster(gr, post: bool):
    """The GitHub App poster when one is configured (config.json "reviewApp") and a post is asked for, else None.
    Its key must already be in the environment (grove secret run), so a missing one is found before any work is done."""
    app = gr.app_config(config_data())
    if not (post and app):
        os.environ.pop(gr.APP_KEY_ENV, None)  # a key given for nothing is not kept either
        return None
    pem = os.environ.pop(gr.APP_KEY_ENV, "")  # out of the environment now: the checkout's installs and the agent never inherit it
    if not pem.strip():
        pem = sibling_module("grove_secret").kept_value(gr.APP_KEY_ENV, say=lambda m: print(m, file=sys.stderr))  # kept here: no phone
    if not pem.strip():
        raise Fail(f"A GitHub App is configured for reviews (config.json \"reviewApp\"), but its private key is not in the environment. "
                   f"Run: grove secret run --env {gr.APP_KEY_ENV} -- grove review <repo> <PR> --post (asks the phone once for this run)")
    return gr.AppPoster(app, pem)


def review_triage_env(gr, held: str = ""):
    """The environment triage reads its key from: a copy with `held` (the key cmd_review took out of os.environ, from grove
    secret run), or None (the process's own) when it still holds the key, else a copy with a kept key (grove secret keep)
    for this one step. A key is never left in os.environ while the checkout installs the PR's dependencies."""
    name = gr.ENV_PREFIX + "TRIAGE_KEY"
    if held:
        return {name: held}
    if os.environ.get(name):
        return None
    say = lambda m: print(m + " This review runs on triage's defaults.", file=sys.stderr)  # noqa: E731
    kept = sibling_module("grove_secret").kept_value(name, say=say)
    return {name: kept} if kept else None


def cmd_review(a) -> None:
    """grove review <repo> <PR> [--post]: review a PR in bot mode and print the verdict (nothing is posted without --post)."""
    gr = sibling_module("grove_review")
    # Both keys leave os.environ now: the checkout's installs run a PR's scripts, which must not inherit them.
    triage_key = os.environ.pop(gr.ENV_PREFIX + "TRIAGE_KEY", "")
    poster = review_app_poster(gr, a.post)
    entry = find_repo(a.repo)
    if not (entry and policy(entry)["autoReview"]):
        raise Fail(f"{a.repo} has no autoReview in its policy, so grove review does nothing there (grove policy {a.repo} --set autoReview=true).")
    where, _ = review_home(a.repo, ticket_base(a.repo), getattr(a, "pr_repo", None) or "")
    with review_lock(where, pr_number(a.pr)):  # a dry run refreshes the same review-PR<N> checkout a posted review reads
        gr.agy_sweep(REVIEW_DIR / "fallback", _pid_alive)  # what a killed fallback run left, its sign-in copy with it
        return review_pr(a, gr, poster, triage_key)


def skip_noted(slug: str, n: str, sha: str | None = None) -> str:
    """The head a skip note was posted for (none: ""); with sha, remember it."""
    path = REVIEW_DIR / "skipped" / (re.sub(r"[^A-Za-z0-9._-]", "_", slug) + f"#{n}.txt")
    if sha is None:
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sha, encoding="utf-8")
    return sha


def review_files(path: Path, rng: str) -> tuple[list[str], int, list[str]]:
    """(paths, lines changed, special paths) of the whole PR, from the checkout; both sides of a rename are listed, a
    binary file counts as huge. Special: a symlink (120000), a submodule (160000), an executable (100755) or a changed
    file mode, whatever the file is called: never low risk."""
    names = [x for x in git_out("diff", "--name-only", "--no-renames", rng, cwd=path).splitlines() if x]
    lines = 0
    for row in git_out("diff", "--numstat", "--no-renames", rng, cwd=path).splitlines():
        a, _, rest = row.partition("\t")
        b = rest.partition("\t")[0]
        lines += 10**6 if a == "-" or b == "-" else int(a) + int(b)
    special = []
    for row in git_out("diff", "--raw", "--no-renames", rng, cwd=path).splitlines():
        meta, _, name = row.partition("\t")
        fields = meta.lstrip(":").split()
        if len(fields) < 2 or not name:
            continue
        old, new = fields[0], fields[1]
        if {old, new} & {"120000", "160000", "100755"} or (old != new and "000000" not in (old, new)):
            special.append(name)
    return names, lines, special


def review_people() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(owners, agents) whose PRs may be light-reviewed: the gh user's login and config.json's "reviewOwners", and
    "reviewAgents" (the owner's agents, which push to the repo's own branches). The repo's GitHub owner is not one:
    in an organisation's repo it is the org's name, not a person. None known: nobody, so nothing is light."""
    cfg = config_data() or {}
    me, _ = gh_json(["api", "user"])
    names = lambda key: tuple(x for x in cfg.get(key) or [] if isinstance(x, str) and x)  # noqa: E731
    return tuple(dict.fromkeys([*(([me.get("login")] if isinstance(me, dict) and me.get("login") else [])), *names("reviewOwners")])), names("reviewAgents")


def review_protected(entry: dict) -> tuple[str, ...]:
    """The branches a PR into which always gets the full review: the repo's stable branch (its release section), else main."""
    rel = policy(entry)["release"] or {}
    return (rel.get("stable") or "main",)


def open_pr_heads(slugs_to_repos: dict[str, str]) -> dict[tuple[str, int], str]:
    """{(repo, PR number): head sha} of the open PRs of these GitHub repos ({slug: grove repo name}), one gh call each."""
    out: dict[tuple[str, int], str] = {}
    for slug, name in slugs_to_repos.items():
        found, _ = gh_json(["pr", "list", "-R", slug, "--state", "open", "--limit", "100", "--json", "number,headRefOid"])
        for p in found or []:
            if isinstance(p.get("number"), int) and p.get("headRefOid"):
                out[(name, p["number"])] = p["headRefOid"]
    return out


def bot_skipped_prs() -> list[dict]:
    """The open PRs the review bot skipped or light-reviewed at their current head (autoReviewTiers repos only), each with
    its title and url: what grove tui and Grove Mobile list, with the Run full review action. [] when nothing is on."""
    gr = sibling_module("grove_review")
    rows = gr.shadow_rows(REVIEW_DIR / "shadow.jsonl")
    names = {}
    for r in load_repos():
        pol = policy(r)
        if pol["autoReview"] and pol["autoReviewTiers"] and any(x["repo"] == r["name"] and x["would"] != "full" for x in rows):
            if slug := pr_slug(r["name"]):
                names[slug] = r["name"]
    if not names:
        return []
    heads = open_pr_heads(names)
    out = []
    for item in gr.bot_skipped(rows, heads):
        slug = next(s for s, n in names.items() if n == item["repo"])
        info, _ = gh_json(["pr", "view", str(item["pr"]), "-R", slug, "--json", "title,url"])
        out.append({**item, "title": (info or {}).get("title", ""), "url": (info or {}).get("url", "")})
    return out


def cmd_review_press(a) -> None:
    """grove review-press <repo> <PR> [--sha <sha>]: what pressing Run full review does: puts the full-review label on the PR
    (as the gh login), so the watcher queues the full review of the head. Only in a repo with autoReview and autoReviewTiers,
    on an open PR; with --sha, only while the PR is still at that commit (a button on an older head does nothing).
    With --webhook the arguments are read from a check_run webhook on stdin, after its signature (--signature,
    GROVE_REVIEW_WEBHOOK_SECRET) is verified."""
    gr = sibling_module("grove_review")
    repo, n, sha = a.repo, a.pr, getattr(a, "sha", None)
    if getattr(a, "webhook", False):
        packed = os.environ.get("GROVE_REVIEW_WEBHOOK_BODY")  # the bridge passes the body this way: it cannot feed stdin
        raw = base64.b64decode(packed) if packed else sys.stdin.buffer.read()
        if not gr.verify_signature(os.environ.get(gr.WEBHOOK_SECRET_ENV, ""), raw, getattr(a, "signature", "") or ""):
            raise Fail("The webhook's signature does not verify: nothing is done.")
        try:
            tgt = gr.press_target(json.loads(raw))
        except ValueError as e:
            raise Fail(f"Not a Run full review press ({e}): nothing is done.")
        known = [r["name"] for r in load_repos() if tgt["repo"] in repo_slugs(r["name"])]
        if not known:
            raise Fail(f"{tgt['repo']} is not a repo grove works with here: nothing is done.")
        repo, n, sha = known[0], str(tgt["pr"]), tgt["sha"]
    entry = find_repo(repo or "")
    pol = policy(entry) if entry else None
    if not (pol and pol["autoReview"] and pol["autoReviewTiers"]):
        raise Fail(f"{repo} has no autoReview and autoReviewTiers in its policy: there is nothing to run in full.")
    n = pr_number(n or "")
    slug = pr_slug(repo)
    got, why = gh_json(["pr", "view", n, "-R", slug, "--json", "state,headRefOid,labels"])
    if got is None:
        raise Fail(f"Cannot read PR #{n} of {repo} ({why}).")
    if got.get("state") != "OPEN":
        raise Fail(f"PR #{n} is {str(got.get('state')).lower()}: no review to run.")
    if sha and got.get("headRefOid") != sha:
        raise Fail(f"PR #{n} is at {str(got.get('headRefOid'))[:8]} now, not {sha[:8]}: that button is for an older commit.")
    if any(l.get("name") == "full-review" for l in got.get("labels") or []):
        ok(f"PR #{n} already has the full-review label: the full review is queued.")
        return
    api = gh_label_api(gr)
    try:
        api("POST", f"/repos/{slug}/issues/{n}/labels", {"labels": ["full-review"]})
    except gr.GitHubError as e:
        if e.status == 404 or e.status == 422:  # the label does not exist yet: create it once, then add it
            try:
                api("POST", f"/repos/{slug}/labels", {"name": "full-review", "color": "0e8a16", "description": "Ask grove's review bot for the full review"})
                api("POST", f"/repos/{slug}/issues/{n}/labels", {"labels": ["full-review"]})
            except gr.GitHubError as e2:
                raise Fail(f"Could not add the full-review label: {e2}")
        else:
            raise Fail(f"Could not add the full-review label: {e}")
    ok(f"Added the full-review label to PR #{n} of {repo}: the watcher queues the full review of {str(got.get('headRefOid'))[:8]}.")


def cmd_review_record(a) -> None:
    """grove review-record [<repo>]: per repo, how many PRs triage would have skipped or light-reviewed, and the misses."""
    gr = sibling_module("grove_review")
    path = REVIEW_DIR / "shadow.jsonl"
    repos = sorted({r.get("repo") for r in gr.shadow_rows(path)})
    repos = [r for r in repos if r and (not a.repo or r == a.repo)]
    if not repos:
        print(f"No review record yet{' for ' + a.repo if a.repo else ''} ({path}).")
        return
    rows = []
    for r in repos:
        rep = gr.shadow_report(path, r)
        rows.append([r, str(rep["n"]), str(rep["would_skip"]), str(rep["would_light"]), str(len(rep["misses"]))])
    table(["REPO", "REVIEWED", "WOULD SKIP", "WOULD LIGHT", "MISSES"], rows)
    for r in repos:
        for m in gr.shadow_report(path, r)["misses"]:
            print(f"  miss: {r} #{m.get('pr')} at {str(m.get('sha'))[:8]}: triage would have been a {m['would']} ({m.get('why', '')}); the full review requested changes")
        why = gr.record_warning(path, r)
        if why:
            warn(f"{r}: {why}.")
        else:
            ok(f"{r}: no misses over enough PRs.")


def gh_label_api(gr):
    """api(method, path, payload) through the gh login, for the label calls (raises GitHubError like the App's)."""
    def api(method: str, path: str, payload: dict | None = None):
        p = subprocess.run([gh_exe() or "gh", "api", "-X", method, path, "--input", "-"], input=json.dumps(payload or {}),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        if p.returncode:
            err = (p.stderr or "") + (p.stdout or "")
            m = re.search(r"HTTP (\d{3})|\((\d{3})\)", err)
            raise gr.GitHubError(int(next(g for g in m.groups() if g)) if m else 0, err.strip())
        return json.loads(p.stdout) if (p.stdout or "").strip() else {}
    return api


def review_check_run(gr, poster, where: str, head: str, mode: str, why: str) -> None:
    """The App's check run with the Run full review action, on a skipped or light-reviewed head. Never raises and
    never changes the review: without checks: write the label still works."""
    if not poster:
        return
    try:
        poster.check_run(where, head, mode, why)
        dim("  check run: posted, with a Run full review action.")
    except (gr.GitHubError, ValueError) as e:
        warn(f"No check run with the Run full review action ({e}); the full-review label still asks for it. The App needs checks: write.")


def review_labels(gr, poster, where: str, n: str, tri: dict, rules: dict, current: list[str], post: bool) -> None:
    """Put triage's labels on the PR (a dry run only says what it would do). Never raises and never changes the review."""
    plan = gr.label_plan(tri, rules, current)
    if plan is None:
        why = "triage did not run" if not tri.get("ok") else "turned off in the repo's review rules"
        dim(f"  labels: unchanged ({why}).")
        return
    add, remove = plan
    if not (add or remove):
        dim("  labels: already as triage scores them.")
        return
    if not post:
        dim("  dry run: would add " + (", ".join(add) or "no label") + "; remove " + (", ".join(remove) or "none") + ".")
        return
    api = poster.api if poster else gh_label_api(gr)
    wanted = [l for l in gr.label_names(tri["scores"], rules)]
    res = gr.sync_labels(api, where, n, wanted, current)
    if res["error"]:
        warn(f"Labels not fully applied: {res['error']} The review is not affected.")
    if res["added"] or res["removed"]:
        ok("Labels: added " + (", ".join(res["added"]) or "none") + "; removed " + (", ".join(res["removed"]) or "none") + ".")


def review_pr(a, gr, poster, triage_key: str = "") -> None:
    import shlex
    import types
    n = pr_number(a.pr)
    base = ticket_base(a.repo)
    path = review_path(a.repo, n)
    where, remote = review_home(a.repo, base, getattr(a, "pr_repo", None) or "")
    pr_fields = "number,title,body,author,baseRefName,headRefOid,isCrossRepository,isDraft,labels,files,additions,deletions,statusCheckRollup"
    def read_pr() -> dict:
        got, why = gh_json(["pr", "view", n, "-R", where, "--json", pr_fields], cwd=base)
        if got is None:
            raise Fail(f"Cannot read PR #{n} of {a.repo} ({why}).")
        mark_not_run(where, got.get("statusCheckRollup"))
        return got
    pr = read_pr()
    not_run = [c.get("name") or "a job" for c in pr.get("statusCheckRollup") or [] if c.get("notRun")]
    if not_run:  # no runner picked these up: CI is incomplete, so nothing is approved or objected to until they run (rerun them)
        raise Fail(f"PR #{n}: CI is incomplete, not reviewed: not run (cancelled with no step run): {', '.join(not_run)}. Rerun them; the review follows once CI has finished.")
    fork = bool(pr.get("isCrossRepository"))  # an outside fork: read-only review, nothing of it is installed or run on this host
    tiers = policy(find_repo(a.repo))["autoReviewTiers"]
    # With the tiers on, nothing is installed until the mode is full: a light review reads a diff, and an install runs the PR's scripts.
    cmd_new_review(types.SimpleNamespace(repo=a.repo, pr=n, pr_repo=getattr(a, "pr_repo", None), model=None, mode=None, agent=None, no_open=True,
                                         no_install=fork or tiers, defer_install=tiers and not fork))
    head = git_out("rev-parse", "HEAD", cwd=path)
    if getattr(a, "expect_head", None) and head != a.expect_head:  # the watcher's run was queued for another head: it never reviews this one
        raise Fail(f"PR #{n} is at {head[:8]}, not {a.expect_head[:8]} (the head this review was queued for): nothing is reviewed.")
    if head != pr.get("headRefOid"):  # a push landed between reading the PR and fetching its head: re-read so the brief and CI match the checkout
        pr = read_pr()
        if head != pr.get("headRefOid"):
            raise Fail(f"PR #{n} moved while preparing the review (checkout {head[:8]}, PR head {str(pr.get('headRefOid') or '')[:8]}): nothing is reviewed.")
        fork = bool(pr.get("isCrossRepository"))
    git("fetch", "--quiet", remote, pr["baseRefName"], cwd=path)
    last = bot_review_last(where, n)
    unknown_earlier = False
    light_upgrade = False
    pr_labels = [l["name"] for l in pr.get("labels") or []]
    if poster:  # the App's own earlier reviews on GitHub are what a re-review builds on
        try:
            mine = poster.reviews(where, n)
        except (gr.GitHubError, ValueError) as e:
            raise Fail(f"Cannot read the App's earlier reviews of PR #{n}: {e}")
        mine = [r for r in mine if r.get("state") != "DISMISSED"]  # a review someone dismissed was withdrawn: it neither blocks a new one nor is built on
        at_head = [r for r in mine if (r.get("commit_id") or "") == head]
        light_upgrade = bool(at_head) and "full-review" in pr_labels and all(gr.is_light_review(r.get("body") or "") for r in at_head)
        # `--again` (the watcher: every check has passed on a head whose review asked for changes while CI was not green) allows one more, full review of the head.
        passed, failed, pending = pr_checks(pr)
        again = bool(getattr(a, "again", False)) and len(at_head) == 1 and at_head[0].get("state") == "CHANGES_REQUESTED" and passed > 0 and not (failed or pending)
        if at_head and not light_upgrade and not again:
            ok(f"PR #{n} was already reviewed at {head[:8]} by the App: never two reviews for one commit.")
            # a rerun still retries the labels (an earlier run may have been refused or cut off); no review is posted
            rules = gr.load_rules(path)
            diff = git_out("diff", "--unified=3", f"{remote}/{pr['baseRefName']}...{head}", cwd=path)
            review_labels(gr, poster, where, n, gr.triage("pull request", pr["title"], pr.get("body") or "", diff, rules, env=review_triage_env(gr, triage_key)), rules,
                          pr_labels, bool(a.post))
            return
        theirs = gr.last_bot_review(mine)
        if theirs:
            same = last.get("sha") == theirs["sha"]  # our own record of that review, when we have it
            last = {"sha": theirs["sha"], "blockers": last["blockers"] if same else theirs["blockers"]}
            unknown_earlier = bool(theirs.get("unreadable")) and not same
        else:  # no live review of the App's on GitHub (none yet, or all dismissed): a record of ours is of a withdrawn review
            last = {}
    rng_from = last.get("sha", "")
    # Keep the diff range separate from carried-forward findings: same-head reruns (both App light-to-full upgrades and non-App reruns) review the whole PR while still answering earlier blockers.
    expected = list(last.get("blockers", [])) if rng_from else []  # asked to be answered one by one
    if rng_from == head or (rng_from and not git_ok("merge-base", "--is-ancestor", rng_from, head, cwd=path)):
        rng_from = ""  # the same head again, or rebased: the whole PR
    diff = git_out("diff", "--unified=3", f"{rng_from}..{head}" if rng_from else f"{remote}/{pr['baseRefName']}...{head}", cwd=path)
    # The gates read the checkout, not gh's file list: that names only a rename's new path, and a pure rename is 0 lines.
    # --no-renames lists both sides of a rename (a delete and an add), so each is judged on its own path.
    files, lines, special = review_files(path, f"{remote}/{pr['baseRefName']}...{head}")
    facts = {"base": pr["baseRefName"], "author": (pr.get("author") or {}).get("login", ""), "fork": bool(pr.get("isCrossRepository")),
             "draft": bool(pr.get("isDraft")), "body": pr.get("body") or "", "files": files, "special": special,
             "lines": lines, "labels": pr_labels}
    facts["ci"], ci_text = gr.ci_summary(pr.get("statusCheckRollup"))
    rules = gr.load_rules(path)
    tri = gr.triage("pull request", pr["title"], facts["body"], diff, rules, env=review_triage_env(gr, triage_key))
    pol = policy(find_repo(a.repo))
    owners, agents = review_people()
    protected = review_protected(find_repo(a.repo))
    decision = gr.effort(facts, tri["scores"], owners=owners, agents=agents, max_lines=pol["autoReviewLightLines"], protected=protected)
    triage_text = gr.triage_line(tri)
    step(f"PR #{n} {pr['title']}  ({gr.review_range(rng_from, head)})")
    print(f"  {triage_text}")
    mode = "full"  # what is actually done; the decision is only what triage would do
    if pol["autoReviewTiers"] and decision[0] != "full" and facts["base"] not in protected:  # the hard gate again: a PR into the stable branch is always full
        if expected or unknown_earlier:  # earlier blockers must be answered one by one: only the full review does that
            print(f"  tiers: would be a {decision[0]} review ({decision[1]}), but an earlier review has blockers to answer: the full review")
        elif gr.sampled(head):
            print(f"  tiers: would be a {decision[0]} review ({decision[1]}); this head is in the share that gets the full review anyway, to keep counting")
        else:
            mode = decision[0]
    if mode == "full":
        if not pol["autoReviewTiers"]:
            print(f"  shadow: would be a {decision[0]} review ({decision[1]}); the full review runs regardless")
    elif mode == "skip":
        note_text = gr.skip_note(decision[1], head, triage_text if tri["ok"] else "")
        print(f"  skip: {decision[1]}")
        print(note_text)
        gr.shadow_record(REVIEW_DIR / "shadow.jsonl", a.repo, int(n), head, decision, None, tri["scores"], mode="skip")
        if not a.post:
            dim("  dry run: nothing was posted (--post posts the note as a comment).")
            review_labels(gr, poster, where, n, tri, rules, facts["labels"], False)
            return
        if skip_noted(where, n) == head:
            ok(f"PR #{n} already has its skip note for {head[:8]}: not posted again.")
            review_labels(gr, poster, where, n, tri, rules, facts["labels"], True)  # a rerun retries the labels only
            return
        if poster:
            try:
                poster.comment(where, n, note_text)
            except (gr.GitHubError, ValueError) as e:
                raise Fail(f"The App could not post the note: {e}. It is printed above.")
        else:
            import tempfile
            REVIEW_DIR.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", suffix=".md", dir=REVIEW_DIR, delete=False, encoding="utf-8") as f:
                f.write(note_text)
                tmp = Path(f.name)
            try:
                p = subprocess.run([gh_exe() or "gh", "pr", "comment", n, "-R", where, "--body-file", str(tmp)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            finally:
                tmp.unlink(missing_ok=True)
            if p.returncode:
                raise Fail(f"gh could not post the note: {(p.stderr or '').strip()[-300:]}")
        skip_noted(where, n, head)
        ok(f"Posted a skip note on PR #{n} at {head[:8]} (no review, no approval).")
        review_check_run(gr, poster, where, head, "skip", decision[1])
        review_labels(gr, poster, where, n, tri, rules, facts["labels"], True)
        return
    else:
        print(f"  light review: {decision[1]}")
    ctx = gr.build_context(path, diff)
    def related_base(name: str):
        base_of = repo_root(name) / "main"
        return base_of if find_repo(name) and (base_of / ".git").exists() else None
    if tiers and not fork and mode == "full":  # the full review is what installs the checkout's dependencies, as a review always did
        setup = worktree_setup(a.repo)
        check_copies(base, setup)
        install_dependencies(a.repo, base, path, setup, review=True)
    def full_brief(text: str) -> str:  # the brief of the full review, on this diff
        return gr.agent_brief(pr, gr.review_range(rng_from, head), triage_text, rules, gr.render_context(ctx), ci_text,
                              expected, userspace=gr.yes(tri["scores"], "userspace"), diff=text, fork=fork,
                              related=gr.related_repos(rules, related_base), ci_state="green" if gr.ci_all_succeeded(pr.get("statusCheckRollup")) else "")
    brief = gr.light_brief(pr, gr.review_range(rng_from, head), triage_text, rules, diff, ci_text) if mode == "light" else full_brief(diff)
    # a Windows path keeps its backslashes (shlex's non-POSIX mode), and its quotes are taken off
    # A fork's PR is read by an agent that cannot run anything: GROVE_REVIEW_FORK_AGENT, else claude with only its reading tools.
    # GROVE_REVIEW_AGENT (which may run commands, as /review-pr does) is never used on a fork's code.
    agent_text = (os.environ.get("GROVE_REVIEW_FORK_AGENT") or "claude -p --tools Read,Grep,Glob") if fork else (os.environ.get("GROVE_REVIEW_AGENT") or "claude -p")
    if mode == "light":  # a cheaper model that can only read, whatever the full review's agent is
        agent_text = os.environ.get("GROVE_REVIEW_LIGHT_AGENT") or "claude -p --model claude-haiku-5-5 --tools Read,Grep,Glob"
    agent = [t.strip("\"'") if os.name == "nt" else t for t in shlex.split(agent_text, posix=os.name != "nt")]
    if fork:
        step("outside fork: a read-only review (nothing of the PR is installed, built or run here)")
    verdict = None

    spare = None  # takes over at a usage limit or a sign-out (GH-247): never on a fork or a light review, which it cannot be held to
    if not fork and mode == "full":
        spare, why_not = gr.fallback_command(os.environ.get(gr.FALLBACK_ENV) or str((config_data() or {}).get(gr.FALLBACK_KEY) or ""),
                                             posix=os.name != "nt")
        if why_not:
            warn(why_not)
    limits = sibling_module("grove_limits")
    down = []  # (agent, why, reset, its line) of each that cannot work now
    by = ""

    class Down(Exception):
        pass

    def ask(prompt: str, kind: str):
        name = "agy" if by else Path(agent[0]).stem
        if by:
            r = gr.agy_review(spare, path, prompt, diff, REVIEW_DIR / "fallback")
        else:
            r = subprocess.run(agent, cwd=path, input=prompt, env=gr.agent_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8", errors="replace")
        raw = bot_review_save_raw(where, n, head, r.stdout or "", kind)  # saved before anything else, also from a failed agent
        if r.returncode:
            # agy's stdout is the model's reply, which may quote any of these words: only its own reason (stderr) is read
            cannot = limits.reply_unavailable(r.stderr if by else f"{r.stderr or ''}\n{r.stdout or ''}", "agy" if by else None)
            if cannot:
                down.append((name, *cannot))
                raise Down()
            raise Fail(f"The review agent{' (agy, the fallback)' if by else ''} failed (exit {r.returncode}): "
                       f"{gr.failure_reason(r.stdout, r.stderr)} Its output is saved in {raw}.")
        return r.stdout, raw

    def review_once():
        reply, raw = ask(brief, "reply")
        try:
            parsed = gr.parse_review(reply, head, expected, unknown_earlier)
        except gr.StaleReview as e:  # a review of another commit is not restated: that would relabel it
            raise Fail(f"The agent's reply is not a review of this commit ({e}); nothing is posted. Saved in {raw}.")
        except ValueError as e:
            warn(f"The agent's reply is not in the review format ({e}); asking it once to restate it. The reply is saved in {raw}.")
            try:
                named_sha = gr.restate_sha(reply, head)  # a Result line naming another commit is not restated
            except gr.StaleReview as e3:
                raise Fail(f"The agent's reply is not a review of this commit ({e3}); nothing is posted. Saved in {raw}.")
            reply2, raw2 = ask(gr.restate_brief(reply, str(e), expected, named_sha), "restated")
            try:
                parsed = gr.parse_review(reply2, head, expected, unknown_earlier)
            except ValueError as e2:
                print(reply2 or reply)
                raise Fail(f"The agent's reply is still not a review ({e2}); nothing is posted. What came back is printed above and saved in {raw} and {raw2}.")
        return parsed

    try:
        try:
            parsed = review_once()
        except Down:
            if spare:
                by = "agy"
                warn(f"{down[0][0]} is {down[0][1]} ({down[0][3][:160]}): agy takes over, read-only, with the same brief.")
                if not diff.strip():  # a merged PR's range is empty here; agy cannot run git, so it would approve what it never saw
                    diff = github_pr_diff(where, n)
                    brief = full_brief(diff)
                try:
                    parsed = review_once()
                except Down:
                    parsed = None
            else:
                parsed = None
            if parsed is None:
                resets = [r for _, _, r, _ in down if r]
                when = f"after {time.strftime('%Y-%m-%d %H:%M', time.localtime(min(resets)))}" if resets else "later"
                said = "; ".join(f"{who} is {why}: {line[:120]}" for who, why, _, line in down)
                # the schedule reads the mark at the end of this line and runs the review again then
                raise Fail(f"PR #{n} is not reviewed, try again {when}. {said} [retry-at:{int(min(resets)) if resets else 'later'}]")
        verdict = parsed["verdict"]
    finally:
        gr.shadow_record(REVIEW_DIR / "shadow.jsonl", a.repo, int(n), head, decision, verdict, tri["scores"], mode=mode)  # one row per review
    body = gr.format_review(parsed, head, triage_text if tri["ok"] else "", mode=mode, fixed=parsed.get("earlier"), by=by)
    print(body)
    if not a.post:
        dim("  dry run: nothing was posted (--post posts it as a review comment).")
        review_labels(gr, poster, where, n, tri, rules, facts["labels"], False)
        return
    if poster:
        try:
            posted = poster.post(where, n, head, parsed, body, [f["path"] for f in pr.get("files") or []])
        except (gr.GitHubError, ValueError) as e:
            raise Fail(f"The App could not post the review: {e}. The review is printed above.")
        bot_review_remember(where, n, head, parsed["blockers"])
        ok(f"Posted as the App on PR #{n} at {head[:8]}: {gr.event_for(parsed)}{' ' + posted['html_url'] if posted.get('html_url') else ''}.")
        if mode == "light":
            review_check_run(gr, poster, where, head, "light", decision[1])
        review_labels(gr, poster, where, n, tri, rules, facts["labels"], True)
        return
    import tempfile
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".md", dir=REVIEW_DIR, delete=False, encoding="utf-8") as f:
        f.write(body)
        tmp = Path(f.name)
    try:
        p = subprocess.run([gh_exe() or "gh", "pr", "review", n, "-R", where, "--comment", "--body-file", str(tmp)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    finally:
        tmp.unlink(missing_ok=True)
    if p.returncode:
        raise Fail(f"gh could not post the review: {(p.stderr or '').strip()[-300:]}")
    bot_review_remember(where, n, head, parsed["blockers"])
    ok(f"Posted as a comment on PR #{n} at {head[:8]}.")
    review_labels(gr, poster, where, n, tri, rules, facts["labels"], True)


def github_pr_diff(where: str, n: str) -> str:
    """GitHub's own diff of PR n, for the fallback reviewer when the checkout's range is empty; Fail when GitHub gives none:
    nothing is ever approved on an empty diff."""
    p = subprocess.run([gh_exe() or "gh", "pr", "diff", n, "-R", where], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, encoding="utf-8", errors="replace")
    if p.returncode or not p.stdout.strip():
        why = (p.stderr or "").strip()[-300:] if p.returncode else "gh pr diff is empty"
        raise Fail(f"PR #{n} is not reviewed: the diff is empty, in the checkout and on GitHub ({why}), so the fallback "
                   "reviewer would see no change. Nothing is posted.")
    return p.stdout


def review_branches(repo: str, base: Path, n: str, shas: set[str], path: Path) -> list[str]:
    """Local branches left over from reviewing PR n: pr<N>, pr-<N> or
    review-PR<N> (a hand-made checkout's), and any branch whose tip is the PR's
    head commit (gh pr checkout makes one). Never main, never one checked out in
    another worktree; the commits are all on GitHub, at the PR."""
    names = {f"pr{n}", f"pr-{n}", f"review-pr{n}"}
    busy = {b for p, b in open_worktrees(repo) if os.path.realpath(p) != os.path.realpath(path)}
    out = []
    for line in git_out("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/", cwd=base).splitlines():
        name, _, sha = line.partition(" ")
        if name != "main" and name not in busy and (name.lower() in names or sha in shas):
            out.append(name)
    return out


def cmd_remove_review(a) -> None:
    repo, n = a.repo, pr_number(a.pr)
    base = ticket_base(repo)
    path = review_path(repo, n)
    pr, why = gh_pr(base, n)
    if pr is None:
        warn(f"Cannot read PR #{n} ({why}): only branches named pr{n} or at the checkout's commit are deleted.")
    head = git_out("rev-parse", "HEAD", cwd=path) if path.is_dir() else ""
    branches = review_branches(repo, base, n, {s for s in (head, pr and pr["headRefOid"]) if s}, path)
    if not path.exists() and not branches:
        raise Fail(f"No review checkout {path}, and no review branch for PR #{n}.")

    if path.exists():
        if not any(os.path.realpath(p) == os.path.realpath(path) for p, _ in open_worktrees(repo)):
            raise Fail(f"{path} is not a worktree of {base}, so it is not removed here. Look at it and remove it by hand.")
        if not a.force and (subs := submodule_changes(path)):
            raise Fail(submodule_refusal(path, subs))
        dirty = git_out("status", "--porcelain", cwd=path)
        if dirty and not a.force:
            print(dirty)
            raise Fail(f"{path} has the changes above, and a review checkout is read-only. Look at them; re-run with --force to discard them.")
        plan = clear_holders(repo, path, a.close_holders, 3)
        if plan is not None:
            # Run from inside the checkout: removed once this tab closes.
            if plan.get("pending"):
                return
            step(f"1/2 PR #{n}")
            print(f"  {pr_state(pr)}: {pr['title']}  {pr['url']}" if pr else f"  not read ({why})")
            again = f"grove remove {repo} {path.name}" + (" --force" if a.force else "")
            remove_on_close(repo, base, path, plan, "2/2", again, force=a.force, close_holders=a.close_holders,
                            pr=n, shas=sorted(s for s in (head, pr and pr["headRefOid"]) if s))
            return
        cancel_pending(repo, path)
        step(f"1/3 git worktree remove {path}")
        remove_worktree(base, path, a.force)
    else:
        step(f"1/3 no folder {path}")
    git("worktree", "prune", cwd=base)

    step("2/3 delete review branch(es)")
    for b in branches:
        git("branch", "-D", b, cwd=base)
    if not branches:
        print("  none")

    step(f"3/3 PR #{n}")
    print(f"  {pr_state(pr)}: {pr['title']}  {pr['url']}" if pr else f"  not read ({why})")
    ok(f"Done. Remaining worktrees for {repo} :")
    git("worktree", "list", cwd=base)


# --- commands: add-repo -------------------------------------------------------

def cmd_add_repo(a) -> None:
    """Work with a repo in this environment: clone <dev>/<repo>/main, keep its
    entry in repos.local.json (a new repo, with its policy: no PR) and list it
    in config.json. --share instead opens the PR that adds it to repos.json for
    everyone (a quick worktree in the pack's repo)."""
    if not SHORT_RE.match(a.name):
        raise Fail(f"Invalid repo name '{a.name}'.")
    if a.no_tracker and a.tracker not in (None, "none"):
        raise Fail("--no-tracker and --tracker disagree. Drop one of them.")
    try:
        tracker = parse_tracker("none" if a.no_tracker else (a.tracker or tracker_label(default_policy()["tracker"])))
    except ValueError as e:
        raise Fail(f"--tracker: {e}.")
    if tracker is None and a.default_change == "ticket":
        raise Fail("No tracker means no tickets, so --default-change ticket cannot apply. Drop one of them.")
    flags = a.direct_push or a.no_tracker or a.tracker or a.scope or a.default_change
    known = find_repo(a.name)
    home = entry_home(known) if known else None  # None: a repos.json repo, or a new one
    name = known["name"] if known else a.name
    base = repo_root(name) / "main"
    have = (base / ".git").exists()
    url = a.url
    if known:
        if url and url != known["url"]:
            warn(f"{name} is in {home.name if home else 'repos.json'} with url {known['url']}; using that.")
        if flags and not home:
            warn(f"{name} is in repos.json; its policy is unchanged. Change it for this environment with grove policy {name} --set "
                 f"key=value ({REPOS_LOCAL_PATH.name}), or for everyone with --share (a PR).")
        url = known["url"]
    elif not url:
        url = git_out("remote", "get-url", "origin", cwd=base) if have else default_url(name)
        if not url:
            raise Fail(f"Give {name}'s clone URL: grove add-repo {name} <url> (pack.json sets no \"githubOrg\" to default to).")
    if not have and base.exists():
        raise Fail(f"{base} exists but is not a git clone. Move it aside and re-run.")

    if known and home:
        # Flags given for a repo of your own change its entry, which (if it is
        # an old one in config.json) moves to repos.local.json.
        entry = {k: v for k, v in known.items() if not k.startswith("_") and k != "off"}
        if a.scope:
            entry["scope"] = a.scope
        if a.tracker or a.no_tracker:
            entry["tracker"] = tracker
        if entry_tracker(entry) is None:
            if a.default_change == "ticket":
                raise Fail(f"{name} has no tracker, so --default-change ticket cannot apply. Give it one with --tracker.")
            entry["defaultChange"] = "quick"
        elif a.default_change:
            entry["defaultChange"] = a.default_change
        if a.direct_push:
            entry["directPush"] = True
    elif not known:
        entry = {"name": name, "url": url, "scope": a.scope or "work",
                 "tracker": tracker,
                 "defaultChange": a.default_change or ("quick" if tracker is None else default_policy()["defaultChange"]),
                 "directPush": bool(a.direct_push), "autoReview": False}
    else:
        entry = None  # a repos.json repo: its entry is there

    if have:
        step(f"1/3 base clone already there: {base}")
    else:
        step(f"1/3 git clone {url} {base}")
        base.parent.mkdir(parents=True, exist_ok=True)
        if git("clone", url, str(base)):
            raise Fail("git clone failed; nothing else was changed. Check the URL and 'gh auth status'.")
        branch = git_out("branch", "--show-current", cwd=base)
        if branch != "main":
            warn(f"{base} is on '{branch}'. The workflow assumes the default branch is main.")

    if (e := find_repo(name) or entry):
        apply_identity(e, base)  # its own git config; nothing without "identities"
    pending = None
    if entry is None:
        step("2/3 repos.local.json")
        print(f"  nothing to add: repos.json lists {name}")
    elif a.share:
        step("2/3 repos.json")
        if known:
            save_own_entry(entry)  # kept here too, so nothing changes before the PR merges
        pending = submit_repo_entry(entry)
    else:
        step("2/3 repos.local.json")
        save_own_entry(entry)
        if not known:
            print(f"  {name} is your own repo, in this environment only (tracker {tracker_label(entry_tracker(entry))}, "
                  f"default change {policy(entry)['defaultChange']}). --share would open a PR adding it to repos.json for everyone.")

    step("3/3 config.json")
    add_to_config(name)

    ok(f"Ready: {base}")
    print(f"  Do the repo's own local setup (venv, config, .env) once in main, then grove new-ticket {name} ... or grove new-quick {name} ...")
    if pending and not known:
        print(f"  Until that PR merges, {name} has the default policy ({default_policy_words()}, PR-only). After it merges: grove remove {pack_repo()} quick-AddRepo-{name}")


def default_url(name: str) -> str:
    """A new repo's clone URL when none is given: on GitHub under pack.json's "githubOrg"; "" without one."""
    return f"https://github.com/{GITHUB_ORG}/{name}.git" if GITHUB_ORG else ""


def pack_repo() -> str:
    """The pack's repo under <dev>, where a change for everyone is a quick change with a PR."""
    if not PACK_REPO:
        raise Fail(f"The pack, {PACK_DIR}, is not a checkout of a repo under {DEV_ROOT}, and its {PACK_JSON} names no "
                   f'"repo": a change for everyone (a repos.json PR) has nowhere to go.')
    return PACK_REPO


def save_own_entry(entry: dict) -> None:
    """Write a repo's full entry in repos.local.json, replacing one of that
    name. An old entry of that name in config.json is the caller's to retire
    (add_to_config, or retire_config_entry)."""
    items = read_json(REPOS_LOCAL_PATH)["repos"] if REPOS_LOCAL_PATH.exists() else []
    new = {k: v for k, v in entry.items() if not k.startswith("_")}
    at = next((i for i, x in enumerate(items) if isinstance(x, dict) and x.get("name", "").lower() == new["name"].lower()), None)
    if at is None:
        items.append(new)
    elif items[at] != new:
        items[at] = new
    else:
        print(f"  {REPOS_LOCAL_PATH.name} has {new['name']} as it is already")
        return
    save_repo_list(REPOS_LOCAL_PATH, items)
    print(f"  {'added' if at is None else 'updated'} {new['name']} in {REPOS_LOCAL_PATH}: {repo_line(new)}")


def retire_config_entry(items: list, name: str) -> str | None:
    """config.json's old full entry of name, in items (its "repos" list),
    replaced by just the name, or dropped if it was "off": true. Returns what
    happened, or None when there was no such entry."""
    key = name.lower()
    at = next((i for i, x in enumerate(items) if isinstance(x, dict) and x.get("name", "").lower() == key), None)
    if at is None:
        return None
    entry = items.pop(at)
    if entry.get("off"):
        return "off: left out of the list"
    if not any(isinstance(x, str) and x.lower() == key for x in items):
        items.insert(at, entry["name"])
    return "listed by name"


def add_to_config(name: str) -> None:
    """List a repo by name in config.json, so this environment works with it,
    replacing an old full entry of that name. Without a list in config.json
    every known repo is on already, so nothing is written."""
    items = config_items()
    if items is None:
        print(f"  no repo list in {CONFIG_PATH}, so this environment works with every known repo, {name} too")
        return
    key = name.lower()
    at = next((i for i, x in enumerate(items) if (x if isinstance(x, str) else x.get("name", "")).lower() == key), None)
    if at is not None and items[at] == name:
        print(f"  already lists {name}")
        return
    if at is None:
        items.append(name)
    else:
        items[at] = name
    save_repo_list(CONFIG_PATH, items)
    print(f"  {'added' if at is None else 'now lists just the name of'} {name}")


def submit_repo_entry(entry: dict) -> Path | None:
    """Add a new repo to repos.json by PR (submit_repos_change). Returns the
    worktree path, or None when main already lists the repo."""
    name = entry["name"]
    branch = f"quick-AddRepo-{name}"
    if (repo_root(pack_repo()) / branch).exists():
        raise Fail(f"{repo_root(pack_repo()) / branch} already exists: a PR adding {name} may be open already. Finish it from there with /finish-ticket.")

    def add(items: list[dict]) -> bool:
        if any(r.get("name") == name for r in items):
            print(f"  main lists {name} already.")
            return False
        items.append(entry)
        return True

    p = policy(entry)
    body = (f"Adds {name} ({entry['url']}) to repos.json: scope {p['scope']}, tracker {p['tracker']}, default change "
            f"{p['defaultChange']}, directPush={p['directPush']}. Opened by grove add-repo.")
    return submit_repos_change(branch, add, f"Add {name} to repos.json", body)


def submit_repos_change(branch: str, change, title: str, body: str) -> Path | None:
    """Change repos.json the way any change to the pack lands: in a quick
    worktree cut from main, one commit, pushed, PR opened. change(items) edits
    the entry list in place and returns False when there is nothing to do. If
    the worktree is open already (its PR not merged yet), the change is one more
    commit there and the open PR picks it up. Returns the worktree path, or None
    when nothing changed."""
    ds_base = ticket_base(pack_repo())
    assert_base_on_clean_main(ds_base)
    path = repo_root(pack_repo()) / branch
    if path.exists():
        current = git_out("branch", "--show-current", cwd=path)
        if current != branch:
            raise Fail(f"{path} is on '{current}', not {branch}.")
        if git_out("status", "--porcelain", cwd=path):
            raise Fail(f"{path} has uncommitted changes. Commit or discard them there first.")
        src = path
    else:
        git("pull", "--ff-only", "--quiet", cwd=ds_base, check=True)
        src = ds_base
    items = read_json(src / "repos.json")["repos"]
    if not change(items):
        return None
    if src == ds_base:
        git("worktree", "add", "--quiet", str(path), "-b", branch, "main", cwd=ds_base, check=True)
    else:
        print(f"  {branch} is open already; adding a commit there")
    save_repo_list(path / "repos.json", items)
    git("commit", "--quiet", "-m", title, "--", "repos.json", cwd=path, check=True)
    print(f"  committed on {branch} ({path})")
    if git("push", "--quiet", "-u", "origin", branch, cwd=path):
        warn(f"git push failed. Push and open the PR from {path} with /finish-ticket.")
        return path
    gh = gh_exe()
    if not gh:
        warn(f"gh is not on PATH. Open the PR for {branch} by hand.")
        return path
    r = subprocess.run([gh, "pr", "view", branch, "--json", "url,state", "--jq", 'select(.state == "OPEN") | .url'],
                       cwd=path, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    if r.returncode == 0 and r.stdout.strip():
        ok(f"  PR updated: {r.stdout.strip()}")
        return path
    r = subprocess.run([gh, "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body],
                       cwd=path, stdout=subprocess.PIPE, text=True)
    if r.returncode:
        warn(f"gh pr create failed. Open the PR from {path} with /finish-ticket.")
    else:
        ok(f"  PR: {r.stdout.strip()}")
    return path


# --- commands: listing --------------------------------------------------------

def cmd_tickets(a) -> None:
    repos = [a.repo] if a.repo else sorted(d.name for d in DEV_ROOT.iterdir() if (d / "main" / ".git").exists())
    for r in repos:
        base = repo_root(r) / "main"
        step(f"== {r}")
        git("worktree", "list", cwd=base)
        for p, b in open_worktrees(r):
            job = pending_job(r, p)
            if job:
                print(f"  {p.name}: {pending_text(job)}")
            if b != "(detached)" and (target := base_branch(base, b)) != "main":
                print(f"  {p.name}: base {target} (cut from it; its PR goes there)")
            if b != "(detached)" and is_ephemeral(base, b):
                print(f"  {p.name}: ephemeral (removed on close when clean with no commits ahead of {base_branch(base, b)})")
            m = REVIEW_RE.match(p.name)
            if m:
                pr, why = gh_pr(base, m.group(1), r)
                print(f"  {p.name}: " + (f"PR #{pr['number']} {review_status(pr, p)}: {pr['title']}" if pr else f"PR not read ({why})"))


def tree_label(repo: str, path: Path, branch: str) -> str:
    """A worktree's folder, with its branch when that is not the folder's name
    (a review checkout has none: it is detached), and the branch it was cut
    from when that is not main."""
    folder = path.name if path.parent == repo_root(repo) else str(path)
    label = folder if folder == branch or (branch == "(detached)" and REVIEW_RE.match(path.name)) else f"{folder} [{branch}]"
    target = base_branch(repo_root(repo) / "main", branch) if branch != "(detached)" else "main"
    return label if target == "main" else f"{label}  (base {target})"


def open_worktrees(repo: str) -> list[tuple[Path, str]]:
    """(path, branch) of each of a repo's worktrees except the base clone."""
    base = repo_root(repo) / "main"
    out, path, branch = [], None, ""
    for line in git_out("worktree", "list", "--porcelain", cwd=base).splitlines() + [""]:
        if line.startswith("worktree "):
            path = Path(line[9:])
        elif line.startswith("branch "):
            branch = line[7:].removeprefix("refs/heads/")
        elif not line and path:
            if os.path.realpath(path) != os.path.realpath(base):
                out.append((path, branch or "(detached)"))
            path, branch = None, ""
    return out


# --- the board: what grove board and grove tui show ---------------------------
# One row per open worktree, from sources each read by its own function: board
# reads each once; grove tui (grove_tui.py) reads each on its own clock, herdr
# often, local git less, gh and Jira (the network) least. All of them only read:
# no fetch, no index refresh, no herdr, gh or Jira writes.

def board_repos(only: str | None = None) -> list[str]:
    """The repos with a base clone under <dev>, or just the one asked for
    (none when <dev> does not exist yet: a new machine, a pack tried out)."""
    if only:
        return [only]
    return sorted(d.name for d in DEV_ROOT.iterdir() if (d / "main" / ".git").exists()) if DEV_ROOT.is_dir() else []


def board_trees(repos: list[str]) -> list[tuple[str, Path, str]]:
    """(repo, path, branch) of every open worktree of the repos, each repo's git
    worktree list run at once."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as pool:
        lists = list(pool.map(open_worktrees, repos))
    # A helper is its leader's: no row of its own while the leader's worktree is there.
    return [(r, p, b) for r, trees in zip(repos, lists) for p, b in trees
            if not ((m := HELPER_RE.match(p.name)) and (repo_root(r) / m.group(1)).is_dir())]


def herdr_state() -> tuple[list[dict] | None, list[dict] | None, str]:
    """(workspaces, panes, "") while a herdr server runs, else (None, None, why).
    Any shell can read it; HERDR_ENV is not needed."""
    if not herdr_cli():
        return None, None, "herdr not found"
    try:
        snap = herdr_snapshot()  # one call: its workspaces are what workspace list answers
        return snap.get("workspaces", []), snapshot_panes(snap), ""
    except HerdrError as e:
        return None, None, "no herdr server running" if e.code == "server_not_running" else f"herdr: {e}"


def tree_herdr(repo: str, path: Path, spaces: list[dict] | None, panes: list[dict] | None) -> tuple[str, str]:
    """(where, agent state) of one worktree: grove's own workspace for it by id,
    then any other workspace/tab with a pane inside it; "-" for none, and both
    "-" when herdr is not running."""
    if panes is None:
        return "-", "-"
    own = [w for w in spaces if w.get("label") == herdr_label(repo, path.name)]
    # A helper's state is its leader's only while it waits at a prompt: the user has to see that.
    ps = [q for q in panes_in(panes, path, own)
          if not helper_pane(q) or q.get("tab") == path.name or q.get("status") == "blocked"]
    own_ids = {w["workspace_id"] for w in own}
    places = [w["workspace_id"] for w in own] + sorted({f"{q['workspace']}/{q['tab']}" for q in ps if q["workspace_id"] not in own_ids})
    return ", ".join(places) or "-", agent_state(ps)


def tree_agents(repo: str, path: Path, spaces: list[dict] | None, panes: list[dict] | None) -> list[str]:
    """The agent kinds running in the worktree (in its workspace, or a pane
    inside it), each once, most needs-you first: ["opencode"], [] for none."""
    if panes is None:
        return []
    own = [w for w in spaces or [] if w.get("label") == herdr_label(repo, path.name)]
    ps = sorted((q for q in task_panes(panes_in(panes, path, own), path) if q["agent"]),
                key=lambda q: AGENT_RANK.index(q["status"]) if q["status"] in AGENT_RANK else len(AGENT_RANK))
    return list(dict.fromkeys(q["agent"] for q in ps))


def ticket_keys(trees: list[tuple[str, Path, str]]) -> dict[tuple[str, Path], tuple[str, ...]]:
    """What each worktree's status is looked up by. A ticket's key is its
    tracker's: (tracker type, GitHub repo or "", key). A review checkout's is
    its PR, read with gh: ("pr", repo, number, path). A quick change has none."""
    trackers = {r["name"]: t for r in load_repos() if (t := entry_tracker(r))}
    keys = {}
    for r, p, _ in trees:
        if k := branch_ticket(r, p.name, trackers):
            keys[(r, p)] = k
        elif m := REVIEW_RE.match(p.name):
            keys[(r, p)] = ("pr", r, m.group(1), str(p))
    return keys


def branch_ticket(repo: str, name: str, trackers: dict | None = None) -> tuple[str, str, str] | None:
    """The ticket a folder or branch name (PROJ-9756-SystemSettings, GH-12-Thing)
    names, as ticket_keys keys it: (tracker type, GitHub repo or "", key), by
    the repo's tracker (a repo not known here: Jira); None for a quick change,
    a repo with no tracker, or a name with no key."""
    if trackers is None:
        trackers = {r["name"]: t for r in load_repos() if (t := entry_tracker(r))}
    m = re.match(r"^([A-Z][A-Z0-9]+-[0-9]+)[-_]", name)
    t = trackers.get(repo, {"type": "jira"}) if (repo in trackers or not find_repo(repo)) else None
    return (t["type"], t.get("repo") or "", m.group(1)) if m and t else None


def ticket_lookup(k: tuple[str, ...], hdr: dict | None) -> tuple[str, str]:
    """(status, summary) for one ticket_keys key: Jira by REST, a GitHub issue or a review's PR by gh."""
    kind = k[0]
    if kind == "pr":
        pr, why = gh_pr(repo_root(k[1]) / "main", k[2], k[1])
        return (f"PR {review_status(pr, Path(k[3]))}", pr["title"]) if pr else (f"PR: {why}", "")
    if kind == "jira":
        return jira_status(k[2], hdr)
    if kind != "github":
        return f"{kind}?", ""
    issue, why = gh_issue(k[1], k[2])
    return (issue["state"].lower(), issue["title"]) if issue else (why, "")


def ticket_statuses(keys: dict, hdr: dict | None) -> dict[tuple[str, ...], tuple[str, str]]:
    """One lookup per distinct key, in parallel; Jira's only with its headers."""
    want = sorted({k for k in keys.values() if k[0] != "jira" or hdr})
    if not want:
        return {}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip(want, pool.map(lambda k: ticket_lookup(k, hdr), want)))


PR_LIST_FIELDS = "number,title,state,isDraft,reviewDecision,headRefName,headRefOid,baseRefName,url,statusCheckRollup"


def url_slug(url: str) -> str:
    """<owner>/<name> of a GitHub URL; "" when it is not a GitHub one."""
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url or "")
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def repo_slug(repo: str) -> str:
    """<owner>/<name> on GitHub, from the repo's URL; "" when it is not a GitHub one."""
    return url_slug((find_repo(repo) or {}).get("url", ""))


def clone_remotes(base: Path) -> tuple[dict[str, str], str]:
    """A clone's remotes ({name: GitHub slug, "" when not GitHub}) and the one
    gh resolves as base (remote.<name>.gh-resolved = base, which gh repo
    set-default writes), "" for none: one git call."""
    slugs, resolved = {}, ""
    for line in git_out("config", "--get-regexp", r"^remote\..*\.(url|gh-resolved)$", cwd=base).splitlines():
        key, _, value = line.partition(" ")
        name, var = key[len("remote."):].rsplit(".", 1)
        if var == "url":
            slugs[name] = url_slug(value.strip())
        elif value.strip() == "base":
            resolved = name
    return slugs, resolved


def pr_home(repo: str) -> tuple[str, str]:
    """Where repo's PRs live: (<owner>/<name>, the remote of its base clone that
    reaches it). A repo worked through a fork has them on the fork, not on the
    upstream its URL names: the tracker's GitHub repo when a remote points to it
    (github:<owner>/<name>), else the remote gh resolves as base, else the URL,
    pushed to through origin. ("", "origin") when none is on GitHub."""
    base = repo_root(repo) / "main"
    slugs, resolved = clone_remotes(base) if (base / ".git").exists() else ({}, "")
    by_slug = {}
    for name, slug in slugs.items():  # origin first, so it wins a tie
        if slug and (slug.lower() not in by_slug or name == "origin"):
            by_slug[slug.lower()] = name
    tracked = (github_slug(repo) or "").lower()
    if tracked in by_slug:
        return slugs[by_slug[tracked]], by_slug[tracked]
    if resolved and slugs.get(resolved):
        return slugs[resolved], resolved
    url = repo_slug(repo) or slugs.get("origin", "")
    return url, by_slug.get(url.lower(), "origin")


def pr_slug(repo: str) -> str:
    """The GitHub repo (<owner>/<name>) of repo's PRs (pr_home), "" for none."""
    return pr_home(repo)[0]


def repo_slugs(repo: str) -> list[str]:
    """The GitHub repos a PR of repo may be on: its PRs' (pr_home), then its
    URL's when that differs (a fork's upstream). What maps a PR found by a
    GitHub search back to the repo here."""
    return list(dict.fromkeys(x for x in (pr_slug(repo), repo_slug(repo)) if x))


def pr_repo_args(repo: str | None) -> list[str]:
    """gh's -R for repo's PRs, or nothing (gh then finds the repo itself)."""
    slug = pr_slug(repo) if repo else ""
    return ["-R", slug] if slug else []


PR_GRAPHQL_FIELDS = """number title state isDraft reviewDecision mergeable headRefName headRefOid baseRefName url
  commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) { nodes {
    __typename ... on CheckRun { name status conclusion } ... on StatusContext { context state } } } } } } }"""


def branch_prs(slug: str, branches: list[str]) -> tuple[list[dict] | None, str]:
    """The PRs whose head is one of branches, newest first, in gh pr list's
    shape: one GraphQL request for them all. (None, why) when gh cannot."""
    owner, name = slug.split("/", 1)
    parts = [f"b{i}: pullRequests(headRefName: {json.dumps(b)}, first: 5, orderBy: {{field: CREATED_AT, direction: DESC}})"
             f" {{ nodes {{ {PR_GRAPHQL_FIELDS} }} }}" for i, b in enumerate(branches)]
    query = f"query {{ repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{ {' '.join(parts)} }} }}"
    data, why = gh_json(["api", "graphql", "-f", f"query={query}"])
    if data is None:
        return None, why
    try:
        found = data["data"]["repository"]
        prs = []
        for i in range(len(branches)):
            for pr in found[f"b{i}"]["nodes"]:
                commits = (pr.pop("commits", None) or {}).get("nodes") or [{}]
                rollup = ((commits[-1].get("commit") or {}).get("statusCheckRollup") or {}).get("contexts") or {}
                prs.append({**pr, "reviewDecision": pr.get("reviewDecision") or "", "statusCheckRollup": rollup.get("nodes") or []})
    except (KeyError, TypeError, IndexError):
        return None, "unreadable gh output"
    return prs, ""


def repo_prs(repo: str, branches: list[str] | None = None) -> tuple[dict[str, dict], str]:
    """The repo's PRs by head branch: ({branch: pr}, "") or ({}, why). Given the
    branches (an open worktree's each), one GraphQL request asks for just those:
    under a second, where listing the newest 200 PRs takes several. Otherwise,
    or for a repo not on GitHub, gh pr list's newest 200. An open PR wins over
    closed ones on the same branch, then the newest."""
    slug = pr_slug(repo)
    if slug and branches:
        prs, why = branch_prs(slug, branches)
    else:
        prs, why = gh_json(["pr", "list", *(["-R", slug] if slug else []), "--state", "all", "--limit", "200", "--json", PR_LIST_FIELDS],
                           cwd=repo_root(repo) / "main")
    if prs is None:
        return {}, why
    out: dict[str, dict] = {}
    for pr in prs:  # gh lists the newest first
        have = out.get(pr["headRefName"])
        if have is None or (pr["state"] == "OPEN" and have["state"] != "OPEN"):
            out[pr["headRefName"]] = pr
    return out, ""


def open_ticket_prs(keys: list[str], owners: list[str]) -> tuple[dict[str, list[dict]], str]:
    """The open PRs, anyone's, whose title names each Jira key, in the GitHub
    owners' repos: ({key: [{repo (<owner>/<name>), number, isDraft}]}, "") from
    one GraphQL request, or ({}, why) when gh cannot say. Only those owners: a
    key such as PROJ-12 is in strangers' titles too."""
    if not keys or not owners:
        return {k: [] for k in keys}, ""
    where = " ".join(f"user:{o}" for o in owners)
    parts = []
    for i, k in enumerate(keys):
        search = json.dumps(f'is:pr is:open in:title "{k}" {where}')
        parts.append(f"t{i}: search(type: ISSUE, first: 20, query: {search})"
                     " { nodes { ... on PullRequest { number title isDraft repository { nameWithOwner } } } }")
    data, why = gh_json(["api", "graphql", "-f", f"query=query {{ {' '.join(parts)} }}"])
    if data is None:
        return {}, why
    out = {}
    try:
        for i, k in enumerate(keys):
            # GitHub's search splits words its own way: only a title with the key itself counts (PROJ-1 is not PROJ-12).
            named = re.compile(rf"(?<![A-Z0-9-]){re.escape(k)}(?![0-9])", re.I)
            out[k] = [{"repo": n["repository"]["nameWithOwner"], "number": int(n["number"]), "isDraft": bool(n.get("isDraft"))}
                      for n in data["data"][f"t{i}"]["nodes"] if n and named.search(n["title"])]
    except (KeyError, TypeError, ValueError):
        return {}, "unreadable gh output"
    return out, ""


REVIEW_SEARCH_FIELDS = "repository,number,title,url,updatedAt,author,isDraft"


def review_requests() -> tuple[list[dict], str]:
    """The open PRs that ask for the gh user's review, in every repo GitHub lets
    them search, newest activity first: one gh search. Each: number, title, url,
    repo (<owner>/<name>), author, isDraft, updatedAt. ([], why) when gh cannot."""
    found, why = gh_json(["search", "prs", "--review-requested=@me", "--state=open", "--limit", "50", "--json", REVIEW_SEARCH_FIELDS])
    if found is None:
        return [], why
    try:
        out = [{"number": int(pr["number"]), "title": pr.get("title") or "", "url": pr.get("url") or "",
                "repo": (pr.get("repository") or {}).get("nameWithOwner") or "",
                "author": (pr.get("author") or {}).get("login") or "", "isDraft": bool(pr.get("isDraft")),
                "updatedAt": pr.get("updatedAt") or ""} for pr in found]
    except (KeyError, TypeError, ValueError, AttributeError):
        return [], "unreadable gh output"
    return sorted(out, key=lambda p: p["updatedAt"], reverse=True), ""


# The review requests at grove tui's last read, across runs: what auto_review_due
# compares with, so a request that arrived while no grove tui ran is still new.
REVIEW_SEEN_PATH = STATE_DIR / "review-requests.json"


def auto_review_due(requests: list[dict]) -> list[tuple[str, dict]]:
    """(repo, pr) for each review request grove tui starts a review of without
    being asked: its repo is cloned here with "autoReview" in its policy, it is
    not a draft, and it was not asking at the last read (REVIEW_SEEN_PATH,
    which becomes the requests now). A request answered drops out of the
    search, so asked again, it is new again; a draft counts once it is ready.
    No record yet, or one unreadable: it is written and nothing is due, so
    turning autoReview on starts the requests that arrive from then on."""
    asking = sorted(p["url"] for p in requests if not p.get("isDraft"))
    try:
        data = read_json(REVIEW_SEEN_PATH)
        if state_newer(REVIEW_SEEN_PATH, data):
            return []  # a newer format: left alone, nothing due
        seen = set(data["asking"])
    except FileNotFoundError:
        seen = None
    except Exception:  # noqa: BLE001 - unreadable: start over, as the first read does
        seen = None
    if seen is None or set(asking) != seen:
        REVIEW_SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        REVIEW_SEEN_PATH.write_text(json.dumps(stamped({"asking": asking}), indent=2) + "\n", encoding="utf-8")
    if seen is None:
        return []
    auto = {}
    for name in board_repos(None):
        entry = find_repo(name)
        if entry and policy(entry)["autoReview"]:
            auto.update((slug.lower(), name) for slug in repo_slugs(name))
    return [(auto[p["repo"].lower()], p) for p in requests
            if not p.get("isDraft") and p["url"] not in seen and p["repo"].lower() in auto]


CHECK_PASS = {"SUCCESS", "NEUTRAL", "SKIPPED"}
CHECK_FAIL = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}


def pr_checks(pr: dict) -> tuple[int, int, int]:
    """(passed, failed, pending) of a PR's checks: check runs by their conclusion
    (none yet: pending), commit statuses by their state."""
    passed = failed = pending = 0
    for c in pr.get("statusCheckRollup") or []:
        result = (c.get("conclusion") or "") if c.get("__typename") != "StatusContext" else (c.get("state") or "")
        if c.get("notRun"):  # cancelled with no step run (mark_not_run): not a verdict, CI has not finished
            pending += 1
        elif result in CHECK_PASS:
            passed += 1
        elif result in CHECK_FAIL:
            failed += 1
        else:
            pending += 1
    return passed, failed, pending


# --- my PRs: the author's side -----------------------------------------------------
# The open PRs the gh user wrote, in every repo, for grove tui's P list, and what
# changed on them since its last read, for its toasts: approved, changes
# requested, new comments, checks turning failing, merged, closed unmerged.

MY_PR_FIELDS = """id number title url state isDraft createdAt updatedAt headRefName baseRefName reviewDecision
  repository { nameWithOwner }
  reviewRequests(first: 20) { nodes { requestedReviewer { __typename ... on User { login } ... on Team { slug }
    ... on Bot { login } ... on Mannequin { login } } } }
  reviews(last: 50) { nodes { author { login __typename } state submittedAt body comments { totalCount } } }
  comments(last: 50) { nodes { author { login __typename } createdAt } }
  timelineItems(itemTypes: [READY_FOR_REVIEW_EVENT], last: 1) { nodes { ... on ReadyForReviewEvent { createdAt } } }
  commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) { nodes {
    __typename ... on CheckRun { name status conclusion } ... on StatusContext { context state } } } } } } }"""
GONE_FIELDS = "... on PullRequest { id number title url state repository { nameWithOwner } }"

# My open PRs at grove tui's last read, across runs: what my_pr_changes compares
# with, so a PR approved or merged while no grove tui ran is still announced.
MY_PRS_PATH = STATE_DIR / "my-prs.json"
REVIEW_STATES = ("none yet", "commented", "approved", "changes requested")


def review_state(reviews: list[dict], decision: str) -> tuple[str, str]:
    """(state, who) of a PR's reviews by others (reviews already without the
    author's own and bots'): changes requested or approved by the latest
    deciding review of each reviewer (GitHub's own decision first, when it has
    one), else commented, else none yet; who: the reviewer(s) behind it."""
    latest: dict[str, str] = {}
    commented: list[str] = []
    for r in sorted(reviews, key=lambda r: r.get("at") or ""):
        if r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[r["who"]] = r["state"]
        elif r["state"] == "COMMENTED" and r["who"] not in commented:
            commented.append(r["who"])
    changes = [w for w, s in latest.items() if s == "CHANGES_REQUESTED"]
    approved = [w for w, s in latest.items() if s == "APPROVED"]
    if decision == "CHANGES_REQUESTED" or (changes and decision != "APPROVED"):
        return "changes requested", ", ".join(changes)
    if decision == "APPROVED" or approved:
        return "approved", ", ".join(approved)
    if commented:
        return "commented", ", ".join(commented)
    return "none yet", ""


def my_pr_shape(pr: dict, me: str) -> dict:
    """One PR of my_prs' GraphQL answer, flattened: repo, branch, base,
    reviewers (asked, not yet answered), review / review_by (review_state),
    others (reviews and comments by others: a count that grows with each new
    one), talk (as others, but only what says something to answer: a comment,
    or a review with a body or inline comments; a bare approval is not),
    others_at (the latest), ready (when it was opened or last marked
    ready), statusCheckRollup (as pr_checks reads it) and failing."""
    def by_others(nodes: list[dict], when: str) -> list[dict]:
        return [{"who": (n.get("author") or {}).get("login") or "ghost", "state": n.get("state", ""), "at": n.get(when) or "",
                 "says": bool((n.get("body") or "").strip()) or bool(((n.get("comments") or {}).get("totalCount")) or 0)}
                for n in nodes or [] if (n.get("author") or {}).get("login") != me
                and (n.get("author") or {}).get("__typename") != "Bot" and n.get("state") != "PENDING"]
    reviews = by_others(pr["reviews"]["nodes"], "submittedAt")
    comments = by_others(pr["comments"]["nodes"], "createdAt")
    review, who = review_state(reviews, pr.get("reviewDecision") or "")
    commits = (pr.get("commits") or {}).get("nodes") or [{}]
    rollup = ((commits[-1].get("commit") or {}).get("statusCheckRollup") or {}).get("contexts") or {}
    ready = [n.get("createdAt") for n in (pr.get("timelineItems") or {}).get("nodes") or [] if n.get("createdAt")]
    asked = []
    for n in (pr.get("reviewRequests") or {}).get("nodes") or []:
        r = n.get("requestedReviewer") or {}
        if name := r.get("login") or r.get("slug"):
            asked.append(name)
    out = {"id": pr["id"], "number": int(pr["number"]), "title": pr.get("title") or "", "url": pr.get("url") or "",
           "repo": (pr.get("repository") or {}).get("nameWithOwner") or "", "state": pr.get("state") or "OPEN",
           "isDraft": bool(pr.get("isDraft")), "branch": pr.get("headRefName") or "", "base": pr.get("baseRefName") or "",
           "created": pr.get("createdAt") or "", "ready": (ready[-1] if ready else pr.get("createdAt")) or "",
           "updated": pr.get("updatedAt") or "", "reviewers": asked, "review": review, "review_by": who,
           "others": len(reviews) + len(comments), "talk": sum(r["says"] for r in reviews) + len(comments), "others_at": max([r["at"] for r in reviews + comments] or [""]),
           "reviewed_at": max([r["at"] for r in reviews] or [""]),
           "statusCheckRollup": rollup.get("nodes") or []}
    out["failing"] = pr_checks(out)[1] > 0
    return out


def my_prs(gone: list[str] | None = None) -> tuple[list[dict], dict[str, dict], str]:
    """The gh user's open PRs, in every repo, longest waiting first, each as
    my_pr_shape makes it, and the state now of the PRs gone (node ids: those
    open at the last read), {id: {state, number, title, url, repo}}: one
    GraphQL request. ([], {}, why) when gh cannot. A gone id GitHub no longer
    knows (a deleted repo, lost access) fails the whole request: it is asked
    again without them, and they are left out."""
    def ask(ids: list[str]) -> tuple[dict | None, str]:
        query = ("query { viewer { login pullRequests(states: OPEN, first: 50, orderBy: {field: CREATED_AT, direction: ASC}) "
                 f"{{ nodes {{ {MY_PR_FIELDS} }} }} }}"
                 + (f" gone: nodes(ids: {json.dumps(ids)}) {{ {GONE_FIELDS} }}" if ids else "") + " }")
        return gh_json(["api", "graphql", "-f", f"query={query}"])
    ids = sorted(gone or [])
    data, why = ask(ids)
    if data is None and ids:
        data, why = ask([])
    if data is None:
        return [], {}, why
    try:
        viewer = data["data"]["viewer"]
        me = viewer["login"]
        prs = [my_pr_shape(pr, me) for pr in viewer["pullRequests"]["nodes"]]
        was = {}
        for n in (data["data"].get("gone") or []):
            if n and n.get("id"):
                was[n["id"]] = {"state": n.get("state") or "", "number": n.get("number"), "title": n.get("title") or "",
                                "url": n.get("url") or "", "repo": (n.get("repository") or {}).get("nameWithOwner") or ""}
    except (KeyError, TypeError, ValueError, AttributeError):
        return [], {}, "unreadable gh output"
    return prs, was, ""


def my_pr_changes(seen: dict | None, prs: list[dict], gone: dict[str, dict]) -> tuple[list[dict], dict]:
    """What changed on my PRs since the last read, and the record to keep now.
    seen: the last record ({id: {number, title, url, repo, branch, review, failing,
    others, talk}}), None before the first read, which announces nothing. Each
    change is {"pr", "what", "by", "n"}, what one of approved, changes requested
    (n: the new things said with it, talk: a review body, inline comments,
    comments; 0 for a bare approval), comments (n new, review or not), checks
    failing, waiting too long (n: its working days, by: the reviewers asked;
    nudge_state sets "overdue"), merged, closed; one notice per transition:
    approved or changes requested takes in the comments that came with it; a
    PR still open but no longer listed (past the first 50) is kept as it was."""
    record = {p["id"]: {"number": p["number"], "title": p["title"], "url": p["url"], "repo": p["repo"], "branch": p["branch"],
                        "review": p["review"], "failing": p["failing"], "others": p["others"], "talk": p["talk"], "overdue": bool(p.get("overdue"))}
              for p in prs}
    if seen is None:
        return [], record
    changes = []
    for p in prs:
        was = seen.get(p["id"])
        if not was:
            continue  # opened since: I know
        if p["review"] != was.get("review") and p["review"] in ("approved", "changes requested"):
            # A record from before talk was kept: all that is new by others counts as said.
            talk = was.get("talk", p["talk"] - max(0, p["others"] - was.get("others", 0)))
            changes.append({"pr": p, "what": p["review"], "by": p["review_by"], "n": max(0, p["talk"] - talk)})
        elif p["others"] > was.get("others", 0):
            changes.append({"pr": p, "what": "comments", "by": "", "n": p["others"] - was.get("others", 0)})
        if p["failing"] and not was.get("failing"):
            changes.append({"pr": p, "what": "checks failing", "by": "", "n": pr_checks(p)[1]})
        if p.get("overdue") and not was.get("overdue"):
            changes.append({"pr": p, "what": "waiting too long", "by": ", ".join(p["reviewers"]), "n": int(p["waiting_days"])})
    for pid, was in seen.items():
        if pid in record:
            continue
        now = gone.get(pid)
        if not now:
            continue  # GitHub no longer knows it
        if now["state"] == "OPEN":
            record[pid] = was
        elif now["state"] in ("MERGED", "CLOSED"):
            changes.append({"pr": {**was, **now}, "what": "merged" if now["state"] == "MERGED" else "closed", "by": "", "n": 0})
    return changes, record


def my_pr_read(record: bool = True) -> tuple[list[dict], list[dict], str]:
    """One read of my open PRs (my_prs), and what changed on them since the
    last read (my_pr_changes, against MY_PRS_PATH, which becomes this read):
    (prs, changes, ""), or ([], [], why) when gh cannot, which changes nothing.
    No record yet, or one unreadable: it is written and nothing is announced.
    record=False only reads (grove board --json): MY_PRS_PATH is left as it
    was, so grove tui still announces what changed since its own last read."""
    seen, nudged = read_my_prs()
    prs, gone, why = my_prs(list(seen or {}))
    if why:
        return [], [], why
    days, now = nudge_days(), time.time()
    for p in prs:
        p["nudged"] = nudged.get(p["url"], "")
        p.update(nudge_state(p, days, now))
    changes, now_seen = my_pr_changes(seen, prs, gone)
    kept = {u: at for u, at in nudged.items() if any(p["url"] == u for p in prs)}  # a nudge of a PR gone is forgotten
    if record and (now_seen != seen or kept != nudged):
        write_my_prs(now_seen, kept)
    return prs, changes, ""


def read_my_prs() -> tuple[dict | None, dict[str, str]]:
    """MY_PRS_PATH: (the PRs at the last read, None before the first or when
    unreadable, which starts over; {url: when} of the nudges sent)."""
    try:
        data = read_json(MY_PRS_PATH)
        if state_newer(MY_PRS_PATH, data):
            return None, {}
        seen = data.get("prs")
        nudged = data.get("nudged") or {}
        return (seen if isinstance(seen, dict) else None), (nudged if isinstance(nudged, dict) else {})
    except Exception:  # noqa: BLE001 - none yet, or unreadable
        return None, {}


def write_my_prs(record: dict, nudged: dict[str, str]) -> None:
    if state_newer(MY_PRS_PATH):
        return
    MY_PRS_PATH.parent.mkdir(parents=True, exist_ok=True)
    MY_PRS_PATH.write_text(json.dumps(stamped({"prs": record, "nudged": nudged}), indent=2) + "\n", encoding="utf-8")


# --- the review nudge: a PR nobody has looked at in reviewNudgeDays working days ---

NUDGE_DAYS = 2  # config.json's "reviewNudgeDays" overrides it; 0 or false turns the nudge off


def nudge_days() -> float:
    """config.json's "reviewNudgeDays": working days a PR may wait with no
    review before it is flagged (NUDGE_DAYS without it); 0 or false: off."""
    try:
        days = config_data().get("reviewNudgeDays", NUDGE_DAYS)
    except Fail:
        return NUDGE_DAYS
    if days is False or days == 0:
        return 0
    return days if isinstance(days, (int, float)) and not isinstance(days, bool) and days > 0 else NUDGE_DAYS


def working_days(start: float, end: float, tz=None) -> float:
    """Working days from start to end (epoch seconds), Saturdays and Sundays
    not counted, in the local calendar (tz: another, for tests); a fraction
    for part of a day; 0 when end is not after start."""
    from datetime import datetime, timedelta
    if end <= start:
        return 0.0
    cur, stop, days = datetime.fromtimestamp(start, tz), datetime.fromtimestamp(end, tz), 0.0
    while cur < stop:
        nxt = min((cur + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0), stop)
        if cur.weekday() < 5:
            days += (nxt - cur).total_seconds() / 86400
        cur = nxt
    return days


def iso_epoch(stamp: str) -> float | None:
    """GitHub's 2026-11-22T18:47:55Z as epoch seconds (None when blank or unreadable)."""
    import calendar
    try:
        return float(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return None


def epoch_iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def nudge_state(pr: dict, days: float, now: float, tz=None) -> dict:
    """How long a PR of mine has waited with no review, in working days, and
    whether that is too long: waiting_since (when it was opened or marked
    ready, the latest review by someone else, or my last nudge, whichever is
    last), waiting_days, overdue (past `days`, with the PR open for review:
    not a draft, not approved or sent back) and nudge_ago (working days since
    the nudge, None without one)."""
    stamps = [t for s in (pr.get("ready"), pr.get("reviewed_at"), pr.get("nudged")) if s and (t := iso_epoch(s))]
    since = max(stamps) if stamps else None
    waiting = working_days(since, now, tz) if since else 0.0
    nudged = iso_epoch(pr.get("nudged") or "")
    open_for_review = not pr.get("isDraft") and pr.get("review") not in ("approved", "changes requested")
    return {"waiting_since": epoch_iso(since) if since else "", "waiting_days": waiting,
            "overdue": bool(days) and open_for_review and waiting >= days,
            "nudge_ago": working_days(nudged, now, tz) if nudged else None}


def nudge_text(pr: dict) -> str:
    """The reminder grove nudge posts: short, polite, the reviewers asked by login."""
    who = " ".join(f"@{r}" for r in pr.get("reviewers") or [])
    days = int(pr.get("waiting_days") or 0)
    wait = f"{days} working day{'s' if days != 1 else ''}" if days else "a little while"
    return (f"{who} a gentle nudge: this PR has been waiting on review for {wait}. "
            "Could you take a look when you get a chance? Thanks!")


def cmd_nudge(a) -> None:
    """grove nudge <repo> <number> --message <text>: post a review reminder as
    a comment on my PR (gh pr comment) and record when, so grove tui's flag
    says "nudged" and waits reviewNudgeDays again before flagging it. grove
    tui drafts the message (nudge_text) and runs this once you confirm it."""
    slug = a.repo if "/" in a.repo else pr_slug(a.repo)
    if not slug:
        raise Fail(f"{a.repo} is not a GitHub repo known here: give <owner>/<name>.")
    text = (a.message or "").strip()
    if not text:
        raise Fail("Give the reminder's text: --message <text>.")
    gh = gh_exe()
    if not gh:
        raise Fail("gh is not on PATH.")
    step(f"1/1 comment on {slug} #{a.number}")
    r = subprocess.run([gh, "pr", "comment", str(a.number), "--repo", slug, "--body", text],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise Fail(f"gh pr comment failed: {(r.stdout or '').strip() or f'exit {r.returncode}'}")
    print(f"  posted: {(r.stdout or '').strip()}")
    seen, nudged = read_my_prs()
    nudged[f"https://github.com/{slug}/pull/{a.number}"] = epoch_iso(time.time())
    write_my_prs(seen or {}, nudged)
    dim("  recorded: grove tui flags it \"nudged\" and waits reviewNudgeDays again.")



def tree_git(repo: str, path: Path, branch: str) -> dict:
    """A worktree's local state, read without fetching or touching the index:
    base (the branch its PR goes to), ahead / behind that base as last fetched
    (None when there is no such branch), uncommitted files, the last commit
    (sha, age, subject, and when: committed, epoch seconds), how long ago the
    repo was last fetched (seconds), commits not pushed (unpushed: ahead of its
    upstream, or of its base with no upstream; None detached) and when the
    newest uncommitted file was last changed (touched, epoch seconds, or None).
    One worktree's trees_git."""
    return trees_git([(repo, path, branch)])[0]


# What a branch's refs say, from one git for-each-ref per repo: its last commit,
# its upstream and how far ahead of it. Records end in \x1e: a subject holds no
# newline, but one field per line is a habit not worth relying on.
REF_FORMAT = ("%(refname)%00%(objectname:short)%00%(committerdate:relative)%00%(contents:subject)%00"
              "%(committerdate:unix)%00%(upstream)%00%(upstream:track,nobracket)%1e")


def git_lines(*args: str, cwd: Path) -> tuple[bool, str]:
    """(ran cleanly, its stdout as is) of one git read."""
    r = subprocess.run(["git", "-C", str(cwd), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       text=True, encoding="utf-8", errors="replace")
    return r.returncode == 0, r.stdout


def ahead_behind(base: Path, heads: list[str], against: list[str]) -> dict[tuple[str, str], tuple[int, int]]:
    """{(head, ref): (ahead, behind)} of each head against each ref, one git
    call (for-each-ref's %(ahead-behind:), git 2.41). {} when git cannot."""
    if not heads or not against:
        return {}
    fmt = "%(refname)" + "".join(f"%00%(ahead-behind:{r})" for r in against)
    ok, out = git_lines("for-each-ref", f"--format={fmt}", *heads, cwd=base)
    counts = {}
    for line in out.splitlines() if ok else []:
        head, *pairs = line.split("\0")
        for r, pair in zip(against, pairs):
            a, _, b = pair.partition(" ")
            if a.isdigit() and b.isdigit():
                counts[(head, r)] = (int(a), int(b))
    return counts


def repo_refs(repo: str, branches: list[str]) -> dict[str, dict] | None:
    """What trees_git reads from a repo's refs for its worktrees' branches, in
    two git calls however many: {branch: {base, ahead, behind, sha, age,
    subject, committed, unpushed}}. A branch the refs do not name (unborn) is
    left out; None when git cannot (the worktree is then read on its own)."""
    base_clone = repo_root(repo) / "main"
    targets = {b: base_branch(base_clone, b) for b in branches}
    heads = sorted(f"refs/heads/{b}" for b in branches)
    bases = sorted({f"refs/remotes/origin/{t}" for t in targets.values()} | {f"refs/heads/{t}" for t in targets.values()})
    ok, out = git_lines("for-each-ref", f"--format={REF_FORMAT}", *heads, *bases, cwd=base_clone)
    if not ok:
        return None
    refs = {}
    for record in out.split("\x1e"):
        fields = record.lstrip("\n").split("\0")
        if len(fields) == 7:
            refs[fields[0]] = fields
    # The ref each branch is counted against: origin's copy of its base as last
    # fetched, else a local one (an integration branch not pushed yet), else none.
    against = {}
    for b, t in targets.items():
        for name in (f"origin/{t}", t):
            if f"refs/remotes/{name}" in refs or (name == t and f"refs/heads/{t}" in refs):
                against[b] = name
                break
    counts = ahead_behind(base_clone, [h for h in heads if h in refs], sorted(set(against.values())))
    result = {}
    for b in branches:
        head = f"refs/heads/{b}"
        if head not in refs:
            continue
        _, sha, age, subject, when, upstream, track = refs[head]
        ahead = behind = None
        if (ref := against.get(b)):
            if (head, ref) not in counts:  # a git before 2.41: counted as tree_git_alone does
                n = git_out("rev-list", "--left-right", "--count", f"{ref}...{head}", cwd=base_clone).split()
                if len(n) == 2:
                    counts[(head, ref)] = (int(n[1]), int(n[0]))
            ahead, behind = counts.get((head, ref), (None, None))
        m = re.search(r"ahead (\d+)", track)
        unpushed = (int(m.group(1)) if m else 0) if upstream and track != "gone" else (ahead or 0)
        result[b] = {"base": targets[b], "ahead": ahead, "behind": behind, "sha": sha, "age": age, "subject": subject,
                     "committed": int(when) if when.isdigit() else None, "unpushed": unpushed}
    return result


def trees_git(trees: list[tuple[str, Path, str]]) -> list[dict]:
    """tree_git for many worktrees at once, in their order. What is the
    branch's (last commit, ahead / behind its base, unpushed) comes from
    repo_refs, two git calls per repo; what is the worktree's (uncommitted
    files) from one git status each; all of them in parallel. git launches
    are what a read costs (README: Tests), so a dozen worktrees take about
    one launch each, not five. A detached worktree (a review checkout), or a
    branch the refs do not answer for, is read on its own (tree_git_alone)."""
    from concurrent.futures import ThreadPoolExecutor
    by_repo: dict[str, list[str]] = {}
    for r, _, b in trees:
        if b != "(detached)":
            by_repo.setdefault(r, []).append(b)
    with ThreadPoolExecutor(max_workers=16) as pool:
        refs_f = {r: pool.submit(repo_refs, r, sorted(set(bs))) for r, bs in by_repo.items()}
        status_f = {i: pool.submit(git_out, "--no-optional-locks", "status", "--porcelain", cwd=p)
                    for i, (_, p, b) in enumerate(trees) if b != "(detached)"}
        refs = {r: f.result() for r, f in refs_f.items()}
        alone = {i: pool.submit(tree_git_alone, r, p, b) for i, (r, p, b) in enumerate(trees)
                 if b == "(detached)" or b not in (refs.get(r) or {})}
        out = []
        for i, (r, p, b) in enumerate(trees):
            if i in alone:
                out.append(alone[i].result())
                continue
            status = status_f[i].result()
            out.append({**refs[r][b], "dirty": len(status.splitlines()) if status else 0,
                        "fetched": fetched_ago(r), "touched": newest_change(p, status)})
    return out


def fetched_ago(repo: str) -> float | None:
    """Seconds since the repo was last fetched (its FETCH_HEAD). Every worktree
    on the board is one the base clone's git worktree list names, so its
    common git dir is the base clone's: no git call to ask."""
    try:
        return time.time() - (repo_root(repo) / "main" / ".git" / "FETCH_HEAD").stat().st_mtime
    except OSError:
        return None


def tree_git_alone(repo: str, path: Path, branch: str) -> dict:
    """tree_git read in the worktree itself, five git calls: for a detached
    one, whose HEAD no ref names, and a branch repo_refs could not answer for."""
    base_clone = repo_root(repo) / "main"
    target = base_branch(base_clone, branch) if branch != "(detached)" else "main"
    ahead = behind = None
    for ref in (f"origin/{target}", target):
        counts = git_out("rev-list", "--left-right", "--count", f"{ref}...HEAD", cwd=path).split()
        if len(counts) == 2:
            behind, ahead = int(counts[0]), int(counts[1])
            break
    status = git_out("--no-optional-locks", "status", "--porcelain", cwd=path)
    sha, age, subject, when = (git_out("log", "-1", "--format=%h%x00%cr%x00%s%x00%ct", cwd=path).split("\0") + ["", "", "", ""])[:4]
    unpushed = None
    if branch != "(detached)":
        up = git_out("rev-list", "--count", "@{upstream}..HEAD", cwd=path)
        unpushed = int(up) if up.isdigit() else (ahead or 0)
    fetched = fetched_ago(repo)
    return {"base": target, "ahead": ahead, "behind": behind, "dirty": len(status.splitlines()) if status else 0,
            "sha": sha, "age": age, "subject": subject, "committed": int(when) if when.isdigit() else None,
            "fetched": fetched, "unpushed": unpushed, "touched": newest_change(path, status)}


def newest_change(path: Path, status: str) -> float | None:
    """When the newest of git status --porcelain's files (the first 200) was
    last changed; a deleted one does not count. None for none. (git_out strips
    the output, so the first line may have lost its leading status space.)"""
    newest = None
    for line in status.splitlines()[:200]:
        name = (line[3:] if line[2:3] == " " else line[2:]).split(" -> ")[-1].strip().strip('"')
        try:
            t = (path / name).stat().st_mtime
        except OSError:
            continue
        newest = t if newest is None else max(newest, t)
    return newest


def cmd_board(a) -> None:
    """Every open worktree with its herdr workspace and agent state (while a
    herdr server runs) and, for a ticket, its status in the repo's tracker: Jira
    (with JIRA_EMAIL / JIRA_API_TOKEN) or GitHub Issues (with gh); for a review
    checkout, its PR's state (with gh). --json: the whole board, as grove tui
    reads it, as one JSON document (grove_tui.board_doc); --local leaves out
    what goes over the network."""
    if getattr(a, "local", False) and not getattr(a, "json", False):
        raise Fail("--local goes with --json: grove board --json --local.")
    if getattr(a, "json", False):
        board_json(a.repo, a.local)
        return
    trees = board_trees(board_repos(a.repo))
    if not trees:
        print("No open worktrees.")
        show_devices()
        return
    spaces, panes, no_herdr = herdr_state()
    keys = ticket_keys(trees)
    hdr = jira_headers()
    status_of = ticket_statuses(keys, hdr)

    rows = []
    for r, p, branch in trees:
        where, state = tree_herdr(r, p, spaces, panes)
        key = keys.get((r, p))
        status, summary = status_of.get(key, ("?", "")) if key else ("-", "")
        label = tree_label(r, p, branch) + (" (removal pending)" if pending_job(r, p) else "")
        if helpers := helpers_of(r, p, panes):
            n = len(helpers)
            label += f"  +{n} helper{'s' if n > 1 else ''}"
            if asking := [h["name"] for h in helpers if h["state"] == "blocked"]:
                label += f" ({', '.join(asking)} waiting at a prompt)"
        rows.append([r, label, where, state, status,
                     summary if len(summary) <= 50 else summary[:47] + "..."])
    head = ["REPO", "WORKTREE", "HERDR", "AGENT", "TICKET / PR", "SUMMARY"]
    if acfg := accounts_config():  # accounts configured: the account each repo's agent runs on, a column only then
        head.insert(4, "ACCOUNT")
        for row in rows:
            entry = find_repo(row[0])
            row.insert(4, account_for(entry, acfg)["name"] if entry else "-")
    table(head, rows)
    show_devices()
    if panes is None:
        dim(f"No workspace or agent state ({no_herdr}).")
    if not hdr and any(k[0] == "jira" for k in keys.values()):
        dim(f"Jira status needs JIRA_EMAIL and JIRA_API_TOKEN: {JIRA_HINT}")


def helpers_of(repo: str, path: Path, panes: list[dict] | None) -> list[dict]:
    """The task's helpers (grove_helpers.board_list); none, and nothing read,
    for a grove that never started one."""
    if not (STATE_DIR / "helpers.json").exists():
        return []
    try:
        return sibling_module("grove_helpers").board_list(grove_module(), repo, path.name, panes)
    except Exception:  # noqa: BLE001 - a surprise in an optional part never stops the board
        return []


def device_rows(with_status: bool = True) -> list[dict]:
    """The devices added (grove device), none for most: a board with no device is as it was."""
    try:
        return sibling_module("grove_device").device_rows(grove_module(), with_status)
    except Exception:  # noqa: BLE001 - a surprise in an optional part never stops the board
        return []


def show_devices() -> None:
    if devs := device_rows():
        gd = sibling_module("grove_device")
        for r in devs:
            dim("device " + gd.summary(r))


def board_json(repo: str | None, local: bool) -> None:
    """grove board --json [--local]: the document alone on stdout, anything
    else said while reading it (a warning, a dim note) on stderr, so a program
    reading stdout parses it whole."""
    import contextlib
    out = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        keep: dict = {}
        doc = tui_module("board --json").board_doc(grove_module(), repo, local, keep=keep)
        try:
            load = machine_load(lenient=True, panes=keep.get("panes", _UNREAD))
        except Exception:  # no psutil: the board without its load, and nothing more said (as before "load" existed)
            load = None
        doc = {"grove": grove_info(herdr=(doc["herdr"]["read"], doc["herdr"]["why"])), **doc, "load": load}
        if acfg := accounts_config():  # only where accounts are configured: the document is as it was otherwise
            doc["accounts"] = {r["name"]: account_for(r, acfg)["name"] for r in load_repos()}
        if devs := device_rows(not local):  # only where a device was added: the document is as it was otherwise
            doc["devices"] = devs
        text = json.dumps(doc, default=lambda o: sorted(o) if isinstance(o, (set, frozenset)) else str(o))  # a Path: its text
    out.write(text + "\n")
    out.flush()



# --- load, limits and the queue -----------------------------------------------
# Nothing decided where new work should go, or held it back on a full machine.
# Each grove reports its machine's load (grove load, and "load" in board --json,
# which the bridge passes on), config.json's "maxAgents" and "minFreeMemory"
# (MB) say when this machine is full, and a start that finds it full waits in
# ~/.grove/queue.json: `grove queue run --watch`, which the first queued start
# launches by itself, starts it when room frees up. --machine auto picks, among
# this machine and the linked ones (peers.local.json), one with room.

LOAD_VERSION = 1
QUEUE_FILE = STATE_DIR / "queue.json"
QUEUE_PID = STATE_DIR / "queue.pid"
QUEUE_POLL = float(os.environ.get("GROVE_QUEUE_POLL") or 20.0)  # seconds between the watcher's looks


def machine_name() -> str:
    """This machine's short name, the one --machine takes and the board's MACHINE column shows."""
    return (platform.node() or "here").split(".")[0]


def machine_limits(lenient: bool = False) -> dict:
    """config.json's "maxAgents" (agents running here at most) and "minFreeMemory"
    (MB available at least, to start one more); None for each one not set.
    A malformed one is a Fail, or with lenient (a start, the board) a warning
    and ignored: a typo in config.json never stops a start. lenient: a
    config.json that cannot be read is no limits here (what reads it next
    reports it, as it always did)."""
    try:
        data = config_data()
    except Fail:
        if not lenient:
            raise
        data = {}
    out = {}
    for key in ("maxAgents", "minFreeMemory"):
        v = data.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
            msg = f'{CONFIG_PATH}: "{key}" is a whole number of {"agents" if key == "maxAgents" else "MB"} (0 or more), not {json.dumps(v)}.'
            if not lenient:
                raise Fail(msg)
            warn_once(msg + " It is ignored.")
            v = None
        out[key] = v
    return out


def load_verdict(agents: int, free_mb: int, limits: dict) -> tuple[bool, str]:
    """(room, why not): whether one more agent may start on a machine with these numbers."""
    top, floor = limits.get("maxAgents"), limits.get("minFreeMemory")
    if top is not None and agents >= top:
        return False, f"{agents} agents running, maxAgents is {top}"
    if floor is not None and free_mb < floor:
        return False, f"{free_mb} MB available, minFreeMemory is {floor}"
    return True, ""


_UNREAD = object()


def machine_load(lenient: bool = False, panes=_UNREAD) -> dict:
    """This machine's load, as `grove load --json` and board --json's "load" give
    it: memory (available and total, MB), agents (panes with an agent, in herdr),
    cpu (the 1-minute load average as a percent of the cores; None where the OS
    has none), the limits, and room: may one more agent start here. A Fail when
    it cannot be measured (no psutil); lenient: see machine_limits. panes: herdr's,
    already read by the caller (None: herdr not read), so herdr is not asked again."""
    if psutil is None:
        raise Fail("grove load needs psutil, which is not installed: uv tool install --editable --reinstall " + str(ENGINE_HOME))
    try:
        mem = psutil.virtual_memory()
        cores = psutil.cpu_count() or 1
    except Exception as e:  # an OS psutil cannot read
        raise Fail(f"this machine's memory could not be read ({e})")
    if panes is _UNREAD:
        try:
            _, panes, _ = herdr_state()
        except Exception:  # herdr unreadable: the agents are not counted
            panes = None
    agents = sum(1 for p in panes or [] if p.get("agent"))
    try:
        cpu = round(os.getloadavg()[0] / cores * 100)
    except (AttributeError, OSError):
        cpu = None
    limits = machine_limits(lenient)
    free = int(mem.available // (1024 * 1024))
    room, why_not = load_verdict(agents, free, limits)
    return {"version": LOAD_VERSION, "machine": machine_name(), "at": int(time.time()), "freeMemoryMB": free,
            "totalMemoryMB": int(mem.total // (1024 * 1024)), "agents": agents, "agentsRead": panes is not None,
            "cpuPercent": cpu, "cores": cores, "maxAgents": limits["maxAgents"], "minFreeMemory": limits["minFreeMemory"],
            "room": room, "why": why_not}


def queue_read() -> dict:
    try:
        data = json.loads(grove_fs.read_text(QUEUE_FILE))
        if state_newer(QUEUE_FILE, data):
            return {"next": 1, "items": []}
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"next": 1, "items": []}


def queue_write(q: dict) -> None:
    if state_newer(QUEUE_FILE):
        return
    QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = QUEUE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(stamped(q), indent=2), encoding="utf-8")
    grove_fs.replace(tmp, QUEUE_FILE)


def queue_argv(a) -> list[str]:
    """The command a start was asked as, to run again later: the original
    arguments without --machine and --now (it is queued on this machine, to run here)."""
    out, skip = [], False
    for x in list(RAW_ARGV):
        if skip:
            skip = False
        elif x == "--machine":
            skip = True
        elif x != "--now" and not x.startswith("--machine="):
            out.append(x)
    return out


RAW_ARGV: list[str] = []  # the command line main() was given, for queue_argv


def queue_add(a, argv: list[str] | None = None, **more) -> dict:
    if state_newer(QUEUE_FILE):
        raise Fail(f"{QUEUE_FILE} was written by a newer grove: nothing was queued, and the file is left as it is.")
    q = queue_read()
    item = {"id": q["next"], "argv": argv or queue_argv(a), "at": int(time.time()), "machine": machine_name(), **more}
    q["next"] += 1
    q["items"].append(item)
    queue_write(q)
    return item


def queue_runner_alive() -> bool:
    if psutil is None:
        return False
    try:
        pid = int(QUEUE_PID.read_text(encoding="utf-8").strip())
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            return False
    except (OSError, ValueError, psutil.Error):
        return False
    try:
        return "queue" in psutil.Process(pid).cmdline()  # after a reboot the pid may be another program's
    except psutil.Error:
        return True


def queue_ensure_runner(quiet: bool = False) -> None:
    """Start `grove queue run --watch` in the background unless one runs: it
    starts the queue as room frees up and delivers helpers' messages
    (grove_helper_msg), and ends when neither has anything left. quiet: say
    nothing, and it holds no worktree as its working folder."""
    if os.environ.get("GROVE_QUEUE_NO_RUNNER") or queue_runner_alive():
        return
    log = STATE_DIR / "logs" / "queue.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    rotate_log(log)
    args = [sys.executable, os.path.abspath(__file__), "queue", "run", "--watch"]
    with open_log_append(log) as out:
        # Not the pane or the helper it was started from: it acts for everyone.
        env = {k: v for k, v in os.environ.items() if k not in ("GROVE_HELPER", "HERDR_PANE_ID")}
        kw = dict(stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True, start_new_session=True, env=env)
        if quiet and not queue_read()["items"]:  # a queued command may name files from where it was asked
            kw["cwd"] = str(STATE_DIR)
        try:
            p = subprocess.Popen(args, creationflags=DETACH | BREAKAWAY, **kw)
        except OSError:
            p = subprocess.Popen(args, creationflags=DETACH, **kw)
    QUEUE_PID.write_text(str(p.pid), encoding="utf-8")
    if not quiet:
        dim(f"  queue runner pid {p.pid}, log {log}")


def helper_messages_tick() -> bool:
    """One look at the helpers' messages; True while some wait. Nothing is read
    for a grove that never started a helper, and no surprise here stops the queue."""
    if not (STATE_DIR / "helpers.json").exists():
        return False
    try:
        mm = sibling_module("grove_helper_msg")
        if not mm.waiting(grove_module()):
            return False
        mm.tick(grove_module(), sibling_module("grove_helpers"))
        return mm.waiting(grove_module())
    except Exception as e:  # noqa: BLE001
        warn(f"helper messages: {e}")
        return True


def queue_describe(item: dict) -> str:
    return "grove " + " ".join(item.get("argv") or [])


def queue_start_next() -> str | None:
    """Start the oldest waiting start, if this machine has room: its command
    runs here (--now). The line that says what happened, or None (nothing
    waits, or no room). A start that fails stays listed with its error, and
    is not tried again until removed."""
    q = queue_read()
    # A waiting helper has a gate of its own (its task's limit), so one that
    # cannot start yet does not hold up what was queued after it.
    for item in [i for i in q["items"] if not i.get("error")]:
        try:
            if "helper" in item:
                if not sibling_module("grove_helpers").start_queued(grove_module(), item):
                    continue
            else:
                if not machine_load()["room"]:
                    return None
                a = parser().parse_args([*item["argv"], "--now"])
                a.fn(a)
            break
        except Fail as e:
            q = queue_read()
            for i in q["items"]:
                if i["id"] == item["id"]:
                    i["error"] = str(e)
            queue_write(q)
            return f"#{item['id']} could not start: {e}"
    else:
        return None
    q = queue_read()  # what the start itself changed
    q["items"] = [i for i in q["items"] if i["id"] != item["id"]]
    queue_write(q)
    return f"#{item['id']} started: {queue_describe(item)}"


def machine_args(sp) -> None:
    sp.add_argument("--machine", metavar="<name>|auto",
                    help="start it on a linked machine (peers.local.json), or auto: on one with room, this one first; "
                         "a full machine queues the start (grove queue)")
    sp.add_argument("--now", action="store_true", help="start it here whatever the load: maxAgents and minFreeMemory are not asked")


def cmd_pins(a) -> None:
    """Pins, given names and use of the agents here (grove_pins)."""
    sibling_module("grove_pins").cmd_pins(grove_module(), a)


def cmd_helper(a) -> None:
    """grove helper: a task's agent starts, lists, stops and merges helpers (grove_helpers)."""
    sibling_module("grove_helpers").cmd_helper(grove_module(), a)


def cmd_load(a) -> None:
    """grove load [--json]: this machine's load and whether it has room."""
    doc = machine_load()
    if a.json:
        print(json.dumps(doc))
        return
    rows = [["machine", doc["machine"]], ["memory", f"{doc['freeMemoryMB']} MB available of {doc['totalMemoryMB']}"
                                           + (f" (minFreeMemory {doc['minFreeMemory']})" if doc["minFreeMemory"] is not None else "")],
            ["agents", f"{doc['agents']}" + (f" (maxAgents {doc['maxAgents']})" if doc["maxAgents"] is not None else "")
                       + ("" if doc["agentsRead"] else " (herdr not read)")],
            ["cpu", f"{doc['cpuPercent']}% of {doc['cores']} cores" if doc["cpuPercent"] is not None else f"{doc['cores']} cores"],
            ["room", "yes" if doc["room"] else f"no: {doc['why']}"]]
    width = max(len(k) for k, _ in rows)
    for k, v in rows:
        print(f"{k:<{width}}  {v}")


def cmd_queue(a) -> None:
    """grove queue [list | run [--watch] | remove <id> | clear]: the starts waiting
    for a machine with room."""
    action = a.action or "list"
    q = queue_read()
    if action == "list":
        if a.json:
            print(json.dumps({"version": LOAD_VERSION, "items": q["items"], "runner": queue_runner_alive(), "load": machine_load()}))
            return
        if not q["items"]:
            print("Nothing is waiting.")
            return
        table(["#", "WAITING", "COMMAND"], [[str(i["id"]), f"{max(0, int(time.time()) - i.get('at', 0)) // 60} min",
                                              queue_describe(i) + (f"   FAILED: {i['error']}" if i.get("error") else "")]
                                             for i in q["items"]])
        load = machine_load()
        dim(("Room here: the first starts at the next look." if load["room"] else f"No room here: {load['why']}.")
            + (" The runner is going." if queue_runner_alive() else " No runner: grove queue run --watch starts it by itself."))
    elif action == "run":
        if a.watch:
            QUEUE_PID.parent.mkdir(parents=True, exist_ok=True)
            QUEUE_PID.write_text(str(os.getpid()), encoding="utf-8")
        while True:
            rotate_log(STATE_DIR / "logs" / "queue.log")
            line = queue_start_next()
            if line:
                ok(line)
            messages = helper_messages_tick()
            if not a.watch:
                if line is None and any(not i.get("error") for i in queue_read()["items"]):
                    note(f"No room here: {machine_load()['why'] or 'the task of each waiting helper is at its limit'}.")
                if line is None or not queue_read()["items"]:
                    return
                continue
            queued = any(not i.get("error") for i in queue_read()["items"])
            if not queued and not messages:
                return
            pause = QUEUE_POLL
            if messages:
                pause = sibling_module("grove_helper_msg").pause(grove_module())
                pause = min(QUEUE_POLL, pause) if queued else pause
            time.sleep(pause)
    elif action == "remove":
        if not a.id:
            raise Fail("grove queue remove <id>: the # grove queue lists.")
        keep = [i for i in q["items"] if str(i["id"]) != str(a.id).lstrip("#")]
        if len(keep) == len(q["items"]):
            raise Fail(f"Nothing in the queue is #{str(a.id).lstrip('#')}.")
        q["items"] = keep
        queue_write(q)
        ok(f"#{str(a.id).lstrip('#')} is out of the queue.")
    elif action == "clear":
        q["items"] = []
        queue_write(q)
        ok("The queue is empty.")
    else:
        raise Fail("grove queue [list | run [--watch] | remove <id> | clear]")


def peers_of_machine() -> tuple[object, list]:
    gp = peers_module()
    peers, errors = gp.load_peers(gp.peers_path(grove_module()))
    for e in errors:
        warn(e)
    return gp, [p for p in peers if p.enabled]


def peers_module():
    """grove_peers, imported, or loaded from beside this file (an install made before it existed)."""
    try:
        import grove_peers
        return grove_peers
    except ImportError:
        spec = importlib.util.spec_from_file_location("grove_peers", HERE / "grove_peers.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["grove_peers"] = mod
        spec.loader.exec_module(mod)
        return mod


def route_machine(a, kind: str) -> bool:
    """--machine <name>|auto on new-ticket / new-quick: True when the start was
    handled (on a linked machine, or queued), False to go on here. --now, a
    start from the queue, never routes."""
    want = (getattr(a, "machine", None) or "").strip()
    if not want or getattr(a, "now", False):
        return False
    plain = not any(getattr(a, k, None) for k in ("base", "model", "agent", "from_branch", "no_code", "note", "epic", "no_jira", "prompt", "profile", "ephemeral"))
    here = machine_name()
    if want.lower() in (here.lower(), "here", "local"):
        return False
    gp, peers = peers_of_machine()
    if want.lower() != "auto":
        peer = next((p for p in peers if p.name.lower() == want.lower()), None)
        if peer is None:
            raise Fail(f'No linked machine is called "{want}" ({", ".join([here, *(p.name for p in peers)])}; peers.local.json links them).')
        if getattr(a, "mode", None):
            raise Fail(f"A start on {peer.name} goes through its bridge, which takes no --mode: leave it out, or run it there.")
        if not plain:
            raise Fail(f"A start on {peer.name} goes through its bridge, which takes the repo and the name only: "
                       "leave out --base, --model, --agent, --prompt, --profile, --from-branch, --no-code, --note, --epic, --no-jira and --ephemeral, or run it there.")
        return remote_start(gp, [peer], a, kind, only=True)
    try:
        mine = machine_load(lenient=True)
    except Exception as e:  # not measured here: ask the linked machines, else start here
        dim(f"  Load here not measured ({e}).")
        mine = None
    if mine is not None and mine["room"]:
        return False  # here, with no wait: this machine has room
    if peers and plain and remote_start(gp, peers, a, kind, only=False):
        return True
    return False  # no machine has room: the gate here queues it


def remote_start(gp, peers: list, a, kind: str, only: bool) -> bool:
    """Start the change on the first of peers (the one with the most memory
    available first) that answers with room; only: that one, with or without room (it queues there)."""
    import asyncio
    repo = a.repo
    fields = ("new-quick", {"repo": repo, "name": a.shortname}) if kind == "quick" else \
             ("new-ticket", {"repo": repo, "key": a.ticket, **({"name": a.shortname} if a.shortname else {})})
    where, out = asyncio.run(gp.start_where(peers, fields[0], fields[1], require_room=not only))
    if where is None:
        if only:
            raise Fail(out)
        note(f"No linked machine has room ({out}).")
        return False
    ok(f"Started on {where}.")
    for line in out.splitlines():
        print(f"  {line}")
    if label := herdr_machine_of(where):
        m = re.search(rf"[/\\]{re.escape(repo)}[/\\]((?:quick|review|[A-Za-z]+)-[^/\\\s]+)", out)
        print(f'  In herdr: select the machine "{label}" in the sidebar'
              + (f', workspace "{herdr_label(repo, m.group(1))}".' if m else "."))
    return True


def gate_start(a, kind: str) -> bool:
    """A new-ticket / new-quick, before anything is made: True when it was sent
    elsewhere or queued (nothing more to do), False to start it here.

    Opt-in and fail-safe: with no --machine and neither maxAgents nor
    minFreeMemory set it returns at once, measuring nothing (no psutil, no
    herdr read: the start as it always was). With them, a load that cannot be
    measured starts here as before, with a dim note; a malformed limit is a
    warning, ignored."""
    if getattr(a, "now", False) or getattr(a, "from_branch", False):
        return False
    asked = bool((getattr(a, "machine", None) or "").strip())
    if not asked and all(v is None for v in machine_limits(lenient=True).values()):
        return False
    if asked and route_machine(a, kind):
        return True
    try:
        load = machine_load(lenient=True)
    except Exception as e:  # no psutil, an OS without the data: start here, as before
        dim(f"  Load not measured ({e}): starting here.")
        return False
    if load["room"]:
        return False
    item = queue_add(a)
    ok(f"{machine_name()} is full ({load['why']}): queued as #{item['id']}. It starts by itself when there is room (grove queue).")
    queue_ensure_runner()
    return True


# --- who this grove is ----------------------------------------------------------
# A grove is one <dev> folder with its repos, worktrees, herdr and trackers. A
# client working with several (a phone app with one bridge per grove) keys
# everything by the grove it came from: grove info --json says who this one is
# and what it can do here, and board --json and epic --json carry the same
# object as "grove". It reads only this machine: no network.

# The JSON documents grove speaks and their versions. A new field is no new
# version; a field that goes or changes its meaning is.
# plugins: the grove plugin contract a pack.json "plugins" entry declares and
# grove info publishes (features.plugins); grove runs a plugin only for a subcommand it provides.
CONTRACTS = {"board": 1, "epic": 1, "info": 1, "handoff": 1, "plugins": 1}
ENVIRONMENTS = {"windows": "Windows", "wsl": "WSL", "linux": "Linux", "macos": "macOS"}


def grove_environment() -> str:
    """windows, wsl, linux or macos: where this grove runs."""
    if os.name == "nt":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if os.environ.get("WSL_DISTRO_NAME") or "microsoft" in platform.uname().release.lower():
        return "wsl"
    return "linux"


def grove_host() -> str:
    """The machine's name (WSL's is its Windows PC's unless wsl.conf sets another)."""
    return platform.node() or os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or ""


def grove_name() -> str:
    """config.json's "name" (grove info --name sets it), else "<host> (<environment>)"."""
    name = config_data().get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    if name is not None:
        warn_once(f'{CONFIG_PATH}: "name" is this grove\'s display name, a string; {json.dumps(name)} is ignored.')
    return f"{grove_host() or 'this machine'} ({ENVIRONMENTS[grove_environment()]})"


def grove_pack() -> tuple[str, Path]:
    """(name, folder) of this grove's pack, as the pack section resolves it: the
    folder holding this machine's config.json and repos.local.json (the pack
    repo's base clone, or the pack folder itself), named for its repo when it
    is a base clone (<repo>/main)."""
    is_base = PACK_HOME.name == "main" and (PACK_HOME / ".git").exists()
    return (PACK_HOME.parent.name if is_base else PACK_HOME.name), PACK_HOME


def grove_version() -> str:
    """The installed grove's version: pyproject.toml's beside grove.py, plus
    the checkout's short commit when it is a git checkout ("1.0.0+54b22eb")."""
    version = ""
    try:
        m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', (HERE / "pyproject.toml").read_text(encoding="utf-8"))
        version = m.group(1) if m else ""
    except OSError:
        pass
    commit = git_out("rev-parse", "--short", "HEAD", cwd=HERE) if (HERE / ".git").exists() else ""
    return "+".join(x for x in (version, commit) if x)


def grove_build_version() -> str:
    """The build `grove --version` shows: the plain version on stable; on edge
    (a pre-release, 1.2.0a0 in PEP 440) the exact build, "1.2.0-edge.7", from the
    tag git describe finds, or from the stamped version of a built wheel."""
    version = ""
    try:
        m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', (HERE / "pyproject.toml").read_text(encoding="utf-8"))
        version = m.group(1) if m else ""
    except OSError:
        pass
    pre = re.fullmatch(r"(\d+\.\d+\.\d+)a(\d+)", version)
    if not pre:
        return version or "unknown"
    if (HERE / ".git").exists():
        d = git_out("describe", "--tags", "--match", "v*-edge.*", cwd=HERE)
        if d:
            return d[1:]
    return f"{pre.group(1)}-edge.{pre.group(2)}"


def grove_features(herdr: tuple[bool, str] | None = None) -> dict:
    """What this grove can do here, read cheaply and never guessed: trackers,
    the trackers its repos (those with a base clone here) use, jira, github or
    none; epics, readable with a Jira token and a Jira-tracked repo, or gh and a
    GitHub-tracked one; herdr, a
    herdr server answering (herdr: (read, why) a caller read already); tasks,
    each repo's grove task scripts; serve, the repos with a serve task (grove
    serve may still find a checkout's own way to run). Each but trackers is
    {"available": bool, "why": what is missing, or ""}."""
    repos = board_repos()
    entries = {r["name"].lower(): r for r in load_repos()}
    trackers = sorted({(entry_tracker(entries.get(r.lower())) or {"type": "none"})["type"] for r in repos})
    if "jira" not in trackers and "github" not in trackers:
        epics = (False, "no repo here is tracked in Jira or GitHub")
    elif "jira" in trackers and jira_headers():
        epics = (True, "")
    elif "github" in trackers and gh_exe():
        epics = (True, "")
    else:
        jira_why = "no Jira site (pack.json's \"jira\")" if not JIRA_SITE else "no JIRA_EMAIL / JIRA_API_TOKEN"
        epics = (False, (jira_why + (", and gh not on PATH" if "github" in trackers else ""))
                 if "jira" in trackers else "gh not on PATH")
    if herdr is None:
        _, panes, why = herdr_state()
        herdr = (panes is not None, why)
    tasks, tasks_why = {}, ""
    try:
        for r in repos:
            if (names := sorted(repo_tasks(r))):
                tasks[r] = names
    except (Fail, OSError) as e:
        tasks, tasks_why = {}, str(e)
    serve = sorted(r for r, names in tasks.items() if "serve" in names)

    def feature(on: bool, why: str, **more) -> dict:
        return {"available": on, "why": "" if on else why, **more}
    return {
        # Continue a change pushed from another machine: grove handoff there,
        # new-ticket|new-quick --from-branch here. Always available: git alone.
        "handoff": feature(True, ""),
        "trackers": trackers,
        "epics": feature(*epics),
        "herdr": feature(*herdr),
        "tasks": feature(bool(tasks), tasks_why or "no repo here has a task", repos=tasks),
        "serve": feature(bool(serve), "no repo here has a serve task (grove serve may still find a checkout's own)", repos=serve),
        "agents": agents_feature(),
        "plugins": plugins_feature(),
    }


def agents_feature() -> dict:
    """grove info's agents: the kinds this grove starts (pack.json's "agents"),
    the default (config.json's "agent", else the first), each with its name and
    whether its command is on PATH here."""
    try:
        kinds, default = offered_agents(), default_agent()
    except Fail as e:
        return {"available": False, "why": str(e), "default": None, "kinds": []}
    specs, problems = agent_specs(), custom_agent_problems()
    rows = []
    for k in kinds:
        spec = specs[k]
        if "custom" in spec:  # a custom agent's row says so, with its commands; a built-in's is as it was
            c = spec["custom"]
            rows.append({"kind": k, "name": spec["name"], "installed": bool(shutil.which(c["command"][0])), "custom": True,
                         "command": c["command"], "herdrKind": c["herdrKind"], "acp": c["acp"]})
        else:
            rows.append({"kind": k, "name": spec["name"], "installed": bool(shutil.which(spec["processes"][0]))})
    out = {"available": True, "why": "", "default": default, "kinds": rows}
    if problems:
        out["problems"] = problems
    return out


def engine_release(path: Path = HERE) -> str:
    """The release tag path is on, or nearest tag and distance (local git only,
    no network). Returns "" when path is not a git checkout or has no release tags."""
    if not (path / ".git").exists():
        return ""
    tags = [t.strip() for t in git_out("tag", "--points-at", "HEAD", cwd=path).splitlines() if t.strip()]
    stable = [(tuple(int(x) for x in m.groups()), t) for t in tags if (m := STABLE_TAG_RE.match(t))]
    if stable:
        return max(stable)[1]
    edge = [(tuple(int(x) for x in m.groups()), t)
            for t in tags if (m := EDGE_TAG_RE.match(t))]
    if edge:
        return max(edge)[1]
    return git_out("describe", "--tags", "--match", "v[0-9]*.[0-9]*.[0-9]*", "--abbrev=7", "HEAD", cwd=path)


def engine_info() -> dict:
    """How this pack gets the engine and which release it is on (local only)."""
    channel = PACK_ENGINE["channel"] or None
    tag = PACK_ENGINE["tag"] or None
    sub = bool(engine_submodule_pin())
    mode = "channel" if channel else "tag" if tag else "submodule" if sub else "local"
    return {"mode": mode, "channel": channel, "tag": tag, "release": engine_release() or None, "path": str(ENGINE_HOME)}


def check_engine_update(max_age: float = 0, write_cache: bool = False) -> dict | None:
    """Check whether a newer engine release (or held tag mismatch) applies.
    Returns None immediately when pack.json sets neither channel nor tag."""
    if not (PACK_ENGINE["channel"] or PACK_ENGINE["tag"]):
        return None
    return sibling_module("grove_update").check_update(grove_module(), max_age=max_age, write_cache=write_cache)


def grove_info(herdr: tuple[bool, str] | None = None) -> dict:
    """Who this grove is: grove info --json, and the "grove" object at the top
    of board --json and epic --json."""
    pack, pack_path = grove_pack()
    doc = {"version": CONTRACTS["info"], "name": grove_name(), "environment": grove_environment(), "host": grove_host(),
            "dev_root": str(DEV_ROOT), "pack": pack, "pack_path": str(pack_path), "grove_version": grove_version(),
            "engine": engine_info(),
            "contracts": dict(CONTRACTS), "jira": jira_details(), "features": grove_features(herdr),
            "commands": grove_commands()}
    if acfg := accounts_config():  # only where accounts are configured: the document is as it was otherwise
        doc["accounts"] = {r["name"]: account_for(r, acfg)["name"] for r in load_repos()}
    return doc


def grove_commands() -> list[str]:
    """The commands this grove takes (grove --help's), each with the options it
    takes, so another grove or a program can tell what it may ask of this one:
    ["handoff --json --note", "new-quick --base --from-branch ...", ...]."""
    sub = next(x for x in parser()._actions if isinstance(x, argparse._SubParsersAction))
    out = []
    for name, sp in sorted(sub.choices.items()):
        if name.startswith("_"):
            continue
        opts = sorted({o for x in sp._actions for o in x.option_strings if o.startswith("--") and o != "--help"})
        out.append(" ".join([name, *opts]))
    return out


def engine_drift() -> list[str]:
    """Why the engine that runs is not the one its pack pins or holds: [] when
    it is, or when grove is not run from a pack (a plain clone pins nothing).
    The install is editable, so a pull or checkout inside the pack's grove/
    moves the engine while the pin stays where it was."""
    pinned = engine_submodule_pin()
    if pinned:
        running = git_out("rev-parse", "HEAD", cwd=ENGINE_DIR)
        if not running:
            return []
        out = []
        if running != pinned:
            out.append(f"engine: {running[:7]}, but the pack pins {pinned[:7]} (move the pin, or check out the pinned commit)")
        if git_out("status", "--porcelain", cwd=ENGINE_DIR):
            out.append(f"engine: uncommitted changes in {ENGINE_DIR} (engine changes are PRs, from a worktree of the engine)")
        if PACK_ENGINE["channel"] or PACK_ENGINE["tag"]:
            out.append(f"engine: {ENGINE_DIR} is still a git submodule while pack.json sets \"engine\" (see README: Moving from a submodule)")
        return out
    held = PACK_ENGINE["tag"]
    if held and (ENGINE_DIR / ".git").exists():
        running = git_out("rev-parse", "HEAD", cwd=ENGINE_DIR)
        want = git_out("rev-parse", "--verify", "--quiet", f"refs/tags/{held}^{{commit}}", cwd=ENGINE_DIR)
        out = []
        if running and running != want:
            cur = engine_release(ENGINE_DIR) or running[:7]
            out.append(f"engine: {cur}, but the pack holds at {held} (run grove update)")
        if git_out("status", "--porcelain", cwd=ENGINE_DIR):
            out.append(f"engine: uncommitted changes in {ENGINE_DIR} (engine changes are PRs, from a worktree of the engine)")
        return out
    if PACK_ENGINE["channel"] and (ENGINE_DIR / ".git").exists():
        if git_out("status", "--porcelain", cwd=ENGINE_DIR):
            return [f"engine: uncommitted changes in {ENGINE_DIR} (engine changes are PRs, from a worktree of the engine)"]
    return []


CONSTRAINTS_FILE = HERE / "constraints.txt"  # exported from uv.lock; the install pins its dependencies to it


def pinned_version(name: str) -> str:
    """The version constraints.txt pins name to ("" when there is no such file or line)."""
    try:
        text = CONSTRAINTS_FILE.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(rf"(?mi)^{re.escape(name)}==([^\s;]+)", text)
    return m.group(1) if m else ""


def dependency_drift(name: str = "textual") -> tuple[str, str, str]:
    """(installed, pinned, warning) for one dependency: the warning is "" when
    they agree or either is unknown."""
    try:
        from importlib import metadata
        have = metadata.version(name)
    except Exception:
        have = ""
    want = pinned_version(name)
    warning = ""
    if have and want and have != want:
        warning = (f"{name} {have} is installed, but constraints.txt pins {want}: reinstall with"
                   f' uv tool install --editable --reinstall "{ENGINE_HOME}" --constraints "{ENGINE_HOME / "constraints.txt"}"')
    return have, want, warning


def cmd_info(a) -> None:
    """grove info: who this grove is (its name, environment, machine, <dev>,
    pack, version, contracts and features); --json as one document on stdout;
    --name <text>|none sets or drops config.json's "name"."""
    if a.name is not None:
        value = a.name.strip()
        if not value:
            raise Fail("grove info --name <text>|none: this grove's display name, or none for the default.")
        save_config_value("name", None if value.lower() == "none" else value)
        ok(f"{CONFIG_PATH}: " + ('no "name"' if value.lower() == "none" else f'"name": {json.dumps(value)}')
           + f". This grove is {grove_name()}.")
        return
    if a.json:
        import contextlib
        out = sys.stdout
        with contextlib.redirect_stdout(sys.stderr):  # only the document on stdout
            text = json.dumps(grove_info())
        out.write(text + "\n")
        out.flush()
        return
    info = grove_info()
    f = info["features"]
    rows = [["name", info["name"]], ["environment", info["environment"]], ["host", info["host"]],
            ["dev root", info["dev_root"]], ["pack", f"{info['pack']} ({info['pack_path']})"],
            ["grove", info["grove_version"] or "?"]]
    eng = info["engine"]
    rel = eng["release"] or "untagged"
    if eng["channel"]:
        rows.append(["engine", f"{rel} (channel: {eng['channel']})"])
    elif eng["tag"]:
        rows.append(["engine", f"{rel} (held at {eng['tag']})"])
    elif eng["mode"] == "submodule":
        rows.append(["engine", f"{rel} (submodule)"])
    elif eng["release"]:
        rows.append(["engine", eng["release"]])
    rows += [["contracts", ", ".join(f"{k} {v}" for k, v in info["contracts"].items())],
             ["trackers", ", ".join(f["trackers"]) or "-"]]
    for k in ("epics", "herdr", "tasks", "serve", "handoff"):
        x = f[k]
        detail = ", ".join(x["repos"]) if k in ("tasks", "serve") else ""
        rows.append([k, ("yes" + (f": {detail}" if detail else "")) if x["available"] else f"no: {x['why']}"])
    if acfg := accounts_config():  # only where accounts are configured
        rows.append(["accounts", "; ".join(f"{n}: {', '.join(r['name'] for r in load_repos() if account_for(r, acfg)['name'] == n) or '-'}"
                                          for n in acfg["accounts"])])
    ag = f["agents"]
    rows.append(["agents", ", ".join(f"{a['kind']}" + (" (default)" if a["kind"] == ag["default"] else "")
                                     + ("" if a["installed"] else " (not installed)") for a in ag["kinds"])
                 if ag["available"] else f"no: {ag['why']}"])
    for why in (ag.get("problems") or {}).values():
        rows.append(["", f"left out: {why}"])
    try:
        pack_plugins()
        rows.append(["plugins", ", ".join(f"{p['id']}" + ("" if p["available"] else f" (no: {p['why']})")
                                          for p in f["plugins"]) or "-"])
    except Fail as e:
        rows.append(["plugins", f"no: {e}"])
    have, want, dep_warning = dependency_drift("textual")
    if have or want:
        rows.append(["textual", f"{have or '?'} (pinned {want or 'none'})"])
    width = max(len(k) for k, _ in rows)
    for k, v in rows:
        print(f"{k:<{width}}  {v}")
    for why in [*engine_drift(), *([dep_warning] if dep_warning else []), *plugin_command_warnings()]:
        warn(why)

# --- triage ----------------------------------------------------------------------
# grove triage [<text>]: when grove misbehaves, an agent finds out why. grove
# gathers what it knows about itself into a snapshot (its version and source,
# grove info, policy and tickets as the user would see them, a check of the repo
# lists, herdr's state, its own logs, the bridge's log, the engine's open
# issues, the config files), each part on its own so one that fails is a line
# in the snapshot, never the end of it, with anything that looks like a secret
# masked. Then it briefs a claude with a playbook: diagnose from the snapshot
# and grove's source, explain, check the known issues and draft one; it reads
# only, and asks before posting or changing anything. Inside herdr the claude
# starts in its own workspace, in ~/.grove/triage/<stamp>/ (no worktree: it
# changes no repo); elsewhere grove prints the command that starts it.
# --no-agent gathers the snapshot only; --json says what was made, for a
# program such as the bridge (a triage started from the phone). It reads the
# pack's files itself, so it runs even when the pack is broken: that is when
# it is wanted.

TRIAGE_VERSION = 1  # triage --json's document
TRIAGE_DIR = STATE_DIR / "triage"
TRIAGE_KEYS = ("name", "url", *POLICY_KEYS)
TRIAGE_TAIL = 40          # lines of each log
TRIAGE_LOGS = 6           # grove's newest logs
TRIAGE_FILE_CAP = 20_000  # characters of each file shown
SECRET_NAME_RE = re.compile(r"TOKEN|SECRET|PASSW|API_?KEY|PRIVATE|CREDENTIAL", re.I)
SECRET_RES = [
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)(\bauthorization:\s*|\bbearer\s+|\bbasic\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)(\b[A-Z0-9_]*(?:token|secret|passw(?:or)?d|api_?key)[A-Z0-9_]*\b\s*[=:]\s*[\"']?)[^\s\"',}]{6,}"),
]
MASK = "<redacted>"


def redact(text: str) -> str:
    """text with what looks like a secret masked: the values of this process's
    environment variables named like one, and common token shapes."""
    for k, v in os.environ.items():
        if SECRET_NAME_RE.search(k) and len(v) >= 6:
            text = text.replace(v, MASK)
    for rx in SECRET_RES:
        text = rx.sub(lambda m: (m.group(1) if m.groups() and m.group(1) else "") + MASK, text)
    return text


def tail_text(path: Path, lines: int = TRIAGE_TAIL) -> str:
    """The last lines of a text file, read from its end (a log can be big)."""
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - 64_000))
        data = f.read().decode("utf-8", "replace")
    return "\n".join(data.splitlines()[-lines:])


def triage_run(args: list[str], timeout: float = 60, env: dict | None = None) -> str:
    """One command as the user would run it: its exit code, then its output and
    errors; a command that cannot start or hangs says so."""
    try:
        r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"(could not run: {e})"
    out = r.stdout.decode("utf-8", "replace").rstrip()
    return f"exit {r.returncode}\n{out}" if out else f"exit {r.returncode} (no output)"


def triage_grove(*args: str, timeout: float = 60) -> str:
    """grove <args>, this same grove.py, as a separate run. Its output in UTF-8
    (as grove tui runs grove), so a Windows console's code page does not garble
    it on the way to the snapshot."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    return triage_run([sys.executable, str(HERE / "grove.py"), *args], timeout=timeout, env=env)


def policy_problems() -> list[str]:
    """What is wrong in the repo lists, read from the files themselves
    (repos.json, repos.local.json, config.json) and never written: a value grove
    does not take, and what grove does with it instead; a key it does not read;
    a name given twice; a repo config.json's list names that no file knows.
    Only grove triage asks: every other command reads the lists as before."""
    out: list[str] = []
    names: dict[str, list[str]] = {}

    def entries(path: Path, key: str = "repos") -> list | None:
        if not path.exists():
            return None
        try:
            data = read_json(path)
        except Exception as e:  # noqa: BLE001 - what is wrong is the finding
            out.append(f"{path}: not readable JSON ({e}). Every command that reads it fails or skips it.")
            return None
        if not isinstance(data, dict):
            out.append(f"{path}: not a JSON object.")
            return None
        if key not in data:
            return None
        if not isinstance(data[key], list):
            out.append(f'{path}: "{key}" is not a list.')
            return None
        return data[key]

    def check(where: str, e: dict) -> None:
        name = e.get("name")
        at = f"{where}: {name or '(no name)'}"
        if not isinstance(name, str) or not name.strip():
            out.append(f'{where}: an entry with no "name" ({json.dumps(e)[:120]}): grove skips it.')
            return
        names.setdefault(name.lower(), []).append(where)
        for k in e:
            if k not in TRIAGE_KEYS and not k.startswith("_"):
                close = difflib.get_close_matches(k, TRIAGE_KEYS, n=1, cutoff=0.6)
                out.append(f'{at}: "{k}" is not a key grove reads, so it is ignored'
                           + (f' (did you mean "{close[0]}"?)' if close else "") + ".")
        if "scope" in e and e["scope"] not in ("work", "personal"):
            out.append(f'{at}: "scope" is work or personal, not {json.dumps(e["scope"])}.')
        if "tracker" in e:
            t = e["tracker"]
            if isinstance(t, str):
                out.append(f'{at}: "tracker" is the string {json.dumps(t)}, but an entry\'s tracker is an object '
                           f'({{"type": "jira", "project": "PROJ"}} or {{"type": "github", "repo": "<owner>/<name>"}}) or null: '
                           f"grove reads this as no tracker, so the repo gets quick changes only and new-ticket refuses it."
                           + (f" ({json.dumps(t)} is how grove policy shows one; grove policy {name} --set tracker={t} writes it.)"
                              if re.match(r"^(jira|github):", t) else ""))
            elif t is not None and not isinstance(t, dict):
                out.append(f'{at}: "tracker" is {json.dumps(t)}: grove reads it as no tracker.')
            elif isinstance(t, dict):
                kind = t.get("type") or "jira"
                if kind not in ("jira", "github"):
                    out.append(f'{at}: tracker type {json.dumps(kind)} is not one grove knows (jira, github).')
                elif kind == "jira" and not re.match(r"^[A-Z][A-Z0-9]+$", str(t.get("project") or "")):
                    out.append(f'{at}: a Jira tracker needs "project", a key such as PROJ, not {json.dumps(t.get("project"))}.')
                elif kind == "github" and not re.match(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", str(t.get("repo") or "")):
                    out.append(f'{at}: a GitHub tracker needs "repo", <owner>/<name>, not {json.dumps(t.get("repo"))}.')
        if "defaultChange" in e and e["defaultChange"] not in ("ticket", "quick", None, ""):
            out.append(f'{at}: "defaultChange" is ticket or quick, not {json.dumps(e["defaultChange"])}.')
        for k in BOOL_KEYS:
            if k in e and not isinstance(e[k], bool) and e[k] is not None:
                out.append(f'{at}: "{k}" is true or false, not {json.dumps(e[k])}: grove reads it as '
                           f'{str(bool(e[k])).lower()}' + (" (a non-empty string is true, even \"false\")" if isinstance(e[k], str) else "") + ".")
        if "commitRules" in e and e["commitRules"] is not None:
            cr = e["commitRules"]
            if not isinstance(cr, dict):
                out.append(f'{at}: "commitRules" is an object like {{"signoff": "required", "aiTrailers": "forbid"}} or null, not {json.dumps(cr)}: grove reads it as no rules.')
            else:
                for k, x in cr.items():
                    if k not in COMMIT_RULE_VALUES or x not in COMMIT_RULE_VALUES[k]:
                        out.append(f'{at}: commitRules "{k}": {json.dumps(x)} is not a rule grove knows ('
                                   + ", ".join(f'{n}: {"|".join(vs)}' for n, vs in COMMIT_RULE_VALUES.items()) + "): ignored.")
        if "ticketsFolder" in e and e["ticketsFolder"] is not None and not isinstance(e["ticketsFolder"], str):
            out.append(f'{at}: "ticketsFolder" is a folder name or null, not {json.dumps(e["ticketsFolder"])}.')
        if "preFinish" in e and e["preFinish"] is not None and not isinstance(e["preFinish"], str):
            out.append(f'{at}: "preFinish" is a command (a string) or null, not {json.dumps(e["preFinish"])}: grove reads it as no check.')
        if "briefProfile" in e and e["briefProfile"] is not None:
            bp = e["briefProfile"]
            if not isinstance(bp, str) or not profiles_module().valid_name(bp.strip()) or bp.strip().lower() in ("none", "null"):
                out.append(f'{at}: "briefProfile" is a brief profile name or null, not {json.dumps(bp)}: grove reads it as none.')

    for path in (REPOS_PATH, REPOS_LOCAL_PATH):
        items = entries(path)
        for e in items or []:
            if isinstance(e, dict):
                check(path.name, e)
            else:
                out.append(f"{path}: an entry that is not an object ({json.dumps(e)[:80]}): grove skips it.")
    listed = entries(CONFIG_PATH)
    for item in listed or []:
        if isinstance(item, dict):
            check(CONFIG_PATH.name, item)
    for name, where in names.items():
        for w in sorted({w for w in where if where.count(w) > 1}):
            out.append(f"{w}: {name} is listed more than once; grove takes the first.")
    known = set(names)
    for item in listed or []:
        if isinstance(item, str) and item.lower() not in known:
            out.append(f'{CONFIG_PATH}: "repos" names {item}, which no repo list ({REPOS_PATH.name}, {REPOS_LOCAL_PATH.name}) has.')
    return out


def bridge_log(platform_name: str | None = None) -> str:
    """The grove bridge's log: GROVE_BRIDGE_LOG, else ~/.grove/grove-bridge.log
    (where the bridge's Windows task writes it: %USERPROFILE%\\.grove), else, on
    Linux, its systemd user unit's journal; what was looked at when there is none."""
    platform_name = platform_name or sys.platform
    looked = []
    for p in [os.environ.get("GROVE_BRIDGE_LOG"), str(STATE_DIR / "grove-bridge.log")]:
        if not p:
            continue
        looked.append(p)
        if Path(p).is_file():
            try:
                return f"{p} (last {TRIAGE_TAIL} lines)\n{tail_text(Path(p))}"
            except OSError as e:
                return f"{p}: could not be read ({e})"
    if platform_name.startswith("linux") and shutil.which("journalctl"):
        r = triage_run(["journalctl", "--user", "-u", "grove-bridge", "-n", str(TRIAGE_TAIL), "--no-pager", "-q"], timeout=10)
        if r.startswith("exit 0\n"):
            return "journalctl --user -u grove-bridge\n" + r.split("\n", 1)[1]
        looked.append("journalctl --user -u grove-bridge")
    return "No bridge log found (looked at: " + ", ".join(looked) + "). The bridge may not run on this machine."


def engine_github_repo(path: Path) -> str | None:
    """<owner>/<name> of the GitHub repo path is a checkout of, or None."""
    url = git_out("remote", "get-url", "origin", cwd=path) if path.is_dir() else ""
    m = re.search(r"github\.com[:/]([A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?$", url or "")
    return m.group(1) if m else None


def triage_snapshot(text: str) -> tuple[str, dict]:
    """The snapshot's Markdown, and what is known for --json (problems, the
    engine's repo). Each part is gathered on its own: one that fails says so."""
    parts: list[tuple[str, str]] = []
    facts: dict = {}

    def part(title: str, fn, fence: bool = True) -> None:
        try:
            body = str(fn()).rstrip() or "(nothing)"
        except Exception as e:  # noqa: BLE001 - a part that fails is itself a finding
            body, fence = f"(could not be gathered: {type(e).__name__}: {e})", True
        parts.append((title, redact(f"```\n{body}\n```" if fence else body)))

    def engine() -> str:
        is_git = (HERE / ".git").exists()
        rows = [f"grove version: {grove_version() or '?'}", f"grove.py: {HERE / 'grove.py'}",
                f"engine home (what uv tool install --editable installs): {ENGINE_HOME}",
                f"python: {sys.version.split()[0]} ({sys.executable})", f"platform: {platform.platform()}",
                f"dev root: {DEV_ROOT}", f"pack: {PACK_DIR} (from {PACK_SOURCE or 'the folder at or above grove.py'})",
                f"config.json and repos.local.json: {PACK_HOME}", f"state: {STATE_DIR}"]
        if is_git:
            rows += [f"engine checkout: branch {git_out('branch', '--show-current', cwd=HERE) or '(detached)'}, "
                     f"commit {git_out('log', '-1', '--format=%h %s (%cr)', cwd=HERE)}",
                     "engine checkout changes: " + (", ".join(git_out("status", "--porcelain", cwd=HERE).splitlines()[:10]) or "none")]
            facts["engine_repo"] = engine_github_repo(HERE)
            if facts["engine_repo"]:
                rows.append(f"engine repo: {facts['engine_repo']}")
        rows.append("pack errors (every command but triage refuses while there is one): "
                    + ("; ".join(PACK_ERRORS) if PACK_ERRORS else "none"))
        return "\n".join(rows)

    def problems() -> str:
        found = policy_problems()
        facts["problems"] = found
        return "\n".join(f"- {p}" for p in found) if found else "No problems found in the repo lists."

    def herdr_part() -> str:
        spaces, panes, why = herdr_state()
        if panes is None:
            return f"herdr: {why}." + ("" if os.environ.get("HERDR_ENV") == "1" else " (This shell is not inside herdr.)")
        lines = [f"{len(spaces)} workspace(s), {len(panes)} pane(s). This shell inside herdr: {os.environ.get('HERDR_ENV') == '1'}."]
        for w in spaces:
            lines.append(f"- workspace {w.get('workspace_id')}: {w.get('label') or '(no label)'}")
        for p in panes:
            if p.get("agent"):
                lines.append(f"  - pane {p.get('pane_id')} ({p.get('workspace')}/{p.get('tab')}): agent {p.get('agent')}, "
                             f"{p.get('status')}, in {', '.join(p.get('cwds') or []) or '?'}")
        return "\n".join(lines)

    def logs() -> str:
        found = sorted((STATE_DIR / "logs").glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if (STATE_DIR / "logs").is_dir() else []
        pending = sorted((STATE_DIR / "pending").glob("*.json")) if (STATE_DIR / "pending").is_dir() else []
        out = [f"{len(found)} log(s) in {STATE_DIR / 'logs'}; the {min(len(found), TRIAGE_LOGS)} newest:"]
        for p in found[:TRIAGE_LOGS]:
            when = _dt.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            out += [f"\n#### {p.name} ({when}, last {TRIAGE_TAIL} lines)", "```", tail_text(p), "```"]
        out.append(f"\nRemovals pending ({STATE_DIR / 'pending'}): " + (", ".join(p.stem for p in pending) or "none"))
        return "\n".join(out)

    def issues() -> str:
        slug = facts.get("engine_repo") or engine_github_repo(HERE)
        if not slug:
            return "The engine is not a checkout of a GitHub repo here: no issues read."
        if not gh_exe():
            return f"gh is not on PATH: {slug}'s issues not read."
        r = triage_run([gh_exe(), "issue", "list", "-R", slug, "--state", "open", "--limit", "40"], timeout=30)
        return f"gh issue list -R {slug} --state open\n{r}"

    def files() -> str:
        out = []
        for p in (PACK_DIR / PACK_JSON, REPOS_PATH, REPOS_LOCAL_PATH, CONFIG_PATH):
            if not p.is_file():
                out.append(f"#### {p}\n(none)")
                continue
            body = p.read_text(encoding="utf-8", errors="replace")
            cut = body[:TRIAGE_FILE_CAP] + ("\n... (cut)" if len(body) > TRIAGE_FILE_CAP else "")
            out.append(f"#### {p}\n```json\n{cut.rstrip()}\n```")
        return "\n\n".join(out)

    part("grove itself", engine)
    part("Repo lists checked (repos.json, repos.local.json, config.json)", problems, fence=False)
    part("grove info", lambda: triage_grove("info"))
    part("grove policy", lambda: triage_grove("policy"))
    part("grove tickets", lambda: triage_grove("tickets", timeout=90))
    part("herdr", herdr_part)
    part("grove's logs", logs, fence=False)
    part("The bridge's log", bridge_log)
    part("Known open issues", issues)
    part("Config files (secrets masked)", files, fence=False)
    stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    md = [f"# grove triage snapshot, {stamp}", "", f"On {grove_host()}. What the user said: "
          + (redact(text.strip()) if text.strip() else "(nothing: look for anything wrong)"), ""]
    for title, body in parts:
        md += [f"## {title}", "", body, ""]
    return "\n".join(md), facts


def triage_brief(text: str, folder: Path, snapshot: Path, engine_repo: str | None) -> str:
    """The playbook a triage claude is told to follow."""
    where = f"the engine's repo, {engine_repo}" if engine_repo else "the engine's repo (its GitHub remote was not found: ask the user)"
    return f"""# grove triage

You are diagnosing a problem with grove, the worktree workflow tool (the `grove` command). You were started by `grove triage`.
{"The user said: " + redact(text.strip()) if text.strip() else "The user gave no description: look for anything wrong."}

Your folder is {folder}. It is not a repo, and nothing in it is committed.

## Read first
- The snapshot grove gathered just now: {snapshot}. It has grove's version and source, grove info, policy and tickets as the user sees them, a check of the repo lists ("Repo lists checked"), herdr's state, grove's logs, the bridge's log, the engine's open issues and the config files (secrets masked).
- grove's source is {HERE / 'grove.py'} (grove tui: grove_tui.py beside it; its README beside it too). Read the code behind what you see rather than guessing.

## Playbook
1. Say in one line what you are looking at.
2. Find the cause. Start from the snapshot; to look further, run grove's read-only commands (`grove info`, `grove policy [<repo>]`, `grove tickets`, `grove board --local`, `grove holders <path>`, `grove <command> --help`), read the files and logs it names, and read grove's code. Run nothing that starts, removes, finishes, publishes or edits anything.
3. Explain it to the user plainly: what is wrong, where (file and key, or code and line), why grove behaves as it does, and the fix. Keep it short.
4. Check the known open issues in the snapshot (and `gh issue list -R {engine_repo or '<owner>/<name>'} --search <words>`) for this one.
5. Draft an issue in {folder / 'issue-draft.md'}: a title; what happens; how to reproduce it; the evidence (snippets of the snapshot); the cause; the fix you suggest; and the related issues. When the cause is only this machine's own config (a typo in repos.local.json, say), the draft says how grove could have caught or explained it better, or you say that no issue is needed.
6. Ask the user before anything that changes something: posting the issue (`gh issue create -R {engine_repo or '<owner>/<name>'} --title ... --body-file {folder / 'issue-draft.md'}`, to {where}), commenting on one, or fixing their config. A fix to grove's code is a change of its own, started from the launcher, not here.

## Rules
- Never print, paste or post a secret; the snapshot masks them, keep it that way in the draft.
- Never edit anything under {DEV_ROOT}, the pack, or grove's own files, unless the user asks for that one change.
"""


def triage_start_lines(folder: Path, prompt: str, windows: bool | None = None) -> list[str]:
    """How to start the triage agent by hand, outside herdr. On Windows two
    lines, each fine in cmd and in either PowerShell (Windows PowerShell 5.1
    has no &&); elsewhere one, for any POSIX shell. Paths quoted: a Windows
    user folder may have a space."""
    windows = os.name == "nt" if windows is None else windows
    if windows:
        return [f'cd "{folder}"', f'claude "{prompt}"']
    import shlex
    return [f"cd {shlex.quote(str(folder))} && claude {shlex.quote(prompt)}"]


def cmd_triage(a) -> None:
    """grove triage [<text>] [--no-agent] [--json] [--model <m>] [--agent <kind>]."""
    import contextlib
    text = " ".join(a.text or [])
    out = sys.stdout
    with contextlib.redirect_stdout(sys.stderr) if a.json else contextlib.nullcontext():
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        folder = TRIAGE_DIR / stamp
        folder.mkdir(parents=True, exist_ok=True)
        step("1/3 the snapshot: grove, its repo lists, herdr, logs, the bridge, known issues")
        md, facts = triage_snapshot(text)
        snapshot = folder / "snapshot.md"
        snapshot.write_text(md, encoding="utf-8")
        print(f"  {snapshot}")
        for p in facts.get("problems") or []:
            warn(p)
        step("2/3 the brief: the playbook")
        brief = write_grove_brief(f"triage-{stamp}", triage_brief(text, folder, snapshot, facts.get("engine_repo")))
        print(f"  {brief}")
        prompt = brief_prompt(brief)
        opened = False
        if a.no_agent:
            note("3/3 no agent (--no-agent): the snapshot is all.")
        elif herdr_bin():
            try:
                opened = herdr_open("grove", folder, "3/3", focus=not a.json, model=a.model, prompt=prompt, agent=a.agent)
            except Fail as e:
                warn(f"no agent started: {e}")
        else:
            step("3/3 its agent: outside herdr, start it yourself")
        if not a.no_agent and not opened:
            for line in triage_start_lines(folder, prompt):
                print(f"  {line}")
    if a.json:
        doc = {"version": TRIAGE_VERSION, "ok": True, "folder": str(folder), "snapshot": str(snapshot), "brief": str(brief),
               "prompt": prompt, "opened": opened, "label": herdr_label("grove", folder.name), "problems": facts.get("problems") or [],
               "engine_repo": facts.get("engine_repo")}
        out.write(json.dumps(doc) + "\n")
        out.flush()
    else:
        ok(f"Triage {'started in herdr' if opened else 'ready'}: {folder}")


# --- epics ----------------------------------------------------------------------
# A big task is a Jira epic: its children are the plan (a step identified but
# not started is a Backlog child), one integration branch alone merges to main,
# and each step is its own worktree cut from that branch, its PR going there.
# The branch is the one made for one of the epic's children (the branch
# ticket), recorded once as branch.<name>.grove-epic; new-ticket then cuts the
# epic's other children from it, and grove epic shows where the whole thing is.

TREE_KEY_RE = re.compile(r"^([A-Z][A-Z0-9]+-[0-9]+)[-_]")
CLOSED_STATUSES = (STATUS["done"].lower(), STATUS["declined"].lower())


def epic_target(repo: str | None, target: str) -> tuple[str, str]:
    """(repo, branch) that --link names: a worktree's folder, its branch or the
    ticket key it starts with, or a branch on origin or in the base clone; ""
    is the checkout this runs in. The repo is --repo's, else this checkout's."""
    if not target:
        r, path = here_checkout()
        if repo and repo != r:
            raise Fail(f"This checkout is {r}'s, not {repo}'s: name the branch.")
        branch = git_out("branch", "--show-current", cwd=path)
        if not branch or branch == "main":
            raise Fail(f"{path} is on {branch or 'no branch'}: an integration branch is a ticket's. Name it.")
        return r, branch
    if not repo:
        try:
            repo = here_checkout()[0]
        except Fail:
            raise Fail("Which repo? Give --repo <repo>, or run it in one of the repo's checkouts.") from None
    base = ticket_base(repo)
    hits = sorted({b for p, b in open_worktrees(repo) if b != "(detached)"
                   and (target in (p.name, b) or re.match(rf"^{re.escape(target)}[-_]", p.name))})
    if len(hits) == 1:
        return repo, hits[0]
    if len(hits) > 1:
        raise Fail(f"{target} names more than one worktree of {repo}: {', '.join(hits)}.")
    if any(git_ok("rev-parse", "--verify", "--quiet", ref, cwd=base) for ref in (f"refs/heads/{target}", f"refs/remotes/origin/{target}")):
        return repo, target
    raise Fail(f"No worktree or branch {target} in {repo}.")


def epic_home(epic: str, repo: str | None) -> tuple[str | None, str | None]:
    """(repo, integration branch) of an epic: in --repo, else whichever repo
    here records it (a GitHub issue's key, GH-33, is the repo's own: the repo
    this runs in first); (repo or None, None) when none does."""
    if not repo and epic.upper().startswith(f"{GH_PREFIX}-"):
        try:
            here = here_checkout()[0]
        except Fail:
            here = None
        if here and (b := own_epic_branch(here, epic)):
            return here, b
    for r in ([repo] if repo else board_repos()):
        if (b := own_epic_branch(r, epic)):
            return r, b
    return repo, None


def own_epic_branch(repo: str, epic: str) -> str | None:
    """The integration branch repo records for epic: as the key itself, or (a
    GitHub issue of the repo's own) as its full ref, owner/name#12."""
    base = ticket_base(repo)
    if (b := epic_branch(base, epic)):
        return b
    slug = github_slug(repo)
    if slug and epic.upper().startswith(f"{GH_PREFIX}-"):
        want = full_ref(slug, issue_number(epic)).lower()
        return next((b for b, e in sorted(epic_links(base).items()) if e.lower() == want), None)
    return None


def repo_epic_branch(repo: str, ref: str, home_branch: str | None) -> tuple[str | None, str]:
    """(integration branch, how it was found) of another repo's steps of the
    epic whose full ref is ref: the branch that repo records for it (grove
    epic <ref> --link <branch> --repo <repo>), else a branch there of the same
    name as the epic's own integration branch, local or on origin as last
    fetched; (None, "") for neither."""
    if not (repo_root(repo) / "main" / ".git").exists():
        return None, ""
    base = ticket_base(repo)
    if (b := next((b for b, e in sorted(epic_links(base).items()) if e.lower() == ref.lower()), None)):
        return b, "recorded"
    if home_branch and any(git_ok("rev-parse", "--verify", "--quiet", r_, cwd=base)
                           for r_ in (f"refs/heads/{home_branch}", f"refs/remotes/origin/{home_branch}")):
        return home_branch, "same name"
    return None, ""


def epic_here() -> str:
    """The epic of the checkout this runs in: the one its branch is the
    integration branch of, the one its base is, or its ticket's parent in Jira
    (a GitHub-tracked repo: the recorded epic whose steps name its ticket)."""
    try:
        repo, path = here_checkout()
    except Fail:
        raise Fail("Which epic? Give its key (grove epic PROJ-10138), or run it in one of its worktrees.") from None
    base = repo_root(repo) / "main"
    branch = git_out("branch", "--show-current", cwd=path)
    links = epic_links(base)
    if branch in links:
        return links[branch]
    if branch and base_branch(base, branch) in links:
        return links[base_branch(base, branch)]
    m = TREE_KEY_RE.match(path.name)
    tracker = entry_tracker(find_repo(repo)) if find_repo(repo) else None
    if tracker and tracker["type"] == "github":
        if m and (found := epic_base(base, m.group(1), tracker)[1]):
            return found
        raise Fail(f"{path.name} is no epic's integration branch or step that grove knows of: give the epic's key (grove epic GH-33).")
    hdr = jira_headers()
    if m and hdr:
        parent, _ = jira_parent(m.group(1), hdr)
        if parent:
            return parent
    raise Fail(f"{path.name} is no epic's integration branch or step{'' if hdr else ' that grove knows of (Jira not read: no token)'}: give the epic's key.")


ADD_ONLY = ("after", "why", "what", "done_when", "label")


def cmd_epic(a) -> None:
    start = getattr(a, "start", None)
    verbs = [name for name, on in (("--link", a.link is not None), ("--unlink", a.unlink), ("--start", bool(start)),
                                   ("--add", getattr(a, "add", None) is not None), ("--merge", bool(getattr(a, "merge", None))),
                                   ("--done", bool(getattr(a, "done", None))), ("--sync-pr", getattr(a, "sync_pr", False))) if on]
    if len(verbs) > 1:
        raise Fail(f"{' and '.join(verbs)}: one at a time.")
    if getattr(a, "add", None) is None and (extra := [f"--{o.replace('_', '-')}" for o in ADD_ONLY if getattr(a, o, None)]):
        raise Fail(f"{', '.join(extra)}: these describe the step --add creates.")
    epic = epic_key(None, a.epic) if a.epic else None
    if a.link is not None:
        if not epic:
            raise Fail("--link records an epic's integration branch: give the epic, grove epic PROJ-10138 --link [<branch>].")
        repo, branch = epic_target(a.repo, a.link)
        base = ticket_base(repo)
        epic_key(entry_tracker(find_repo(repo)) if find_repo(repo) else None, epic)
        epic = link_value(epic, repo)
        if (have := epic_branch(base, epic)) and have != branch:
            raise Fail(f"{epic}'s integration branch in {repo} is already {have}: --unlink it first.")
        if (was := epic_links(base).get(branch)) and was != epic:
            note(f"{branch} was {was}'s integration branch; now {epic}'s.")
        link_epic(base, branch, epic)
        return
    if a.unlink:
        if not epic:
            raise Fail("--unlink takes the epic: grove epic PROJ-10138 --unlink.")
        if split_ref(epic) and a.repo:  # another repo's epic, recorded in this one by its full ref
            repo, branch = a.repo, epic_branch(ticket_base(a.repo), link_value(epic, a.repo))
        else:
            epic, a.repo = resolve_epic(epic, a.repo)
            repo, branch = epic_home(epic, a.repo)
        if not branch:
            raise Fail(f"No integration branch is recorded for {epic}{f' in {repo}' if repo else ''}.")
        git("config", "--unset", f"branch.{branch}.{EPIC_KEY}", cwd=ticket_base(repo), check=True)
        print(f"  {branch} ({repo}) is no longer {epic}'s integration branch.")
        return
    epic, a.repo = resolve_epic(epic or epic_here(), a.repo)
    if start:
        epic_start(epic, a)
    elif getattr(a, "add", None) is not None:
        epic_add(epic, a)
    elif getattr(a, "merge", None):
        epic_merge(epic, a)
    elif getattr(a, "done", None):
        epic_done(epic, a)
    elif getattr(a, "sync_pr", False):
        epic_sync_pr(epic, a.repo)
    elif getattr(a, "json", False):
        plan = epic_plan(epic, a.repo)
        print(json.dumps({"grove": grove_info(herdr=(not plan["herdr_why"], plan["herdr_why"])), **plan}, indent=2))
    else:
        show_epic(epic, a.repo)


EPIC_PR_FIELDS = PR_LIST_FIELDS + ",mergeable"


def epic_pr(pr: dict | None, want: str) -> dict | None:
    """A PR as epic_plan gives it: number, state in pr_state's words ("open,
    approved", "draft", "merged"), gh_state (GitHub's own: OPEN, MERGED,
    CLOSED), draft, review ("approved", "changes requested" or ""), mergeable
    ("mergeable", "conflicting", "unknown", or "" when not read), checks
    ("failing", "pending", "passing", or "" for none), base, url,
    title, and elsewhere: it goes to another branch than want."""
    if not pr:
        return None
    passed, failed, pending = pr_checks(pr)
    return {"number": pr["number"], "state": pr_state(pr), "gh_state": pr["state"], "draft": bool(pr.get("isDraft")),
            "review": (pr.get("reviewDecision") or "").lower().replace("_", " "), "mergeable": (pr.get("mergeable") or "").lower(),
            "checks": "failing" if failed else "pending" if pending else "passing" if passed else "",
            "base": pr.get("baseRefName") or "", "url": pr.get("url") or "", "title": pr.get("title") or "",
            "elsewhere": (pr.get("baseRefName") or "") != want}


def epic_pr_text(pr: dict | None) -> str:
    """One row's PR as grove epic prints it: "#12 open, approved", plus
    ", conflicts" when GitHub says it cannot merge, " -> <base>" when it goes
    elsewhere than it should."""
    if not pr:
        return "-"
    text = f"#{pr['number']} {pr['state']}"
    if pr["gh_state"] == "OPEN" and pr["mergeable"] == "conflicting":
        text += ", conflicts"
    return text + (f" -> {pr['base']}" if pr["elsewhere"] else "")


def open_waits(row: dict) -> list[list[str]]:
    """The steps a row waits on that are not finished (Done or Declined)."""
    return [w for w in row.get("waits_on") or [] if w[1].lower() not in CLOSED_STATUSES]


def epic_plan(epic: str, repo_opt: str | None = None) -> dict:
    """Everything grove knows about an epic, in one dict: grove epic prints it,
    --json dumps it, grove tui's epic screen shows it, --start acts on it.

    The epic: epic, summary, status, jira (read or not: its tracker's, Jira or
    GitHub), jira_why, tracker ("jira" or "github") and tracker_repo (the
    GitHub repo, owner/name, or ""). Its repo and
    integration branch: repo, branch, branch_key (the branch ticket),
    branch_folder (that branch's worktree here), ahead / behind <pr_remote>/main as
    last fetched, and the integration PR, pr (epic_pr's shape). rows: one per
    child in the epic's order (key, is_branch_ticket, status, summary,
    worktrees: [{repo, path, folder, branch, elsewhere, agent, pending}], pr,
    waits_on: [[key, status]] of the sibling steps it "is blocked by", stray:
    False, repo: the repo the step is worked in, ref: owner/name#12 for a
    GitHub issue, else its key), then the strays (stray: True), worktrees cut
    from an integration branch that are no child. steps, done and open count
    the steps (the branch ticket is no step); warnings; herdr_why and pr_why
    when those could not be read. repos: each repo the epic's steps are worked
    in, its own first ({repo, slug, branch, how: "home", "recorded", "same
    name" or "", branch_folder, ahead, behind, pr, pr_why, cloned}): a GitHub
    epic's steps may be issues of other repos grove knows (GH-40), each repo
    with its own integration branch. Reads only: one Jira search (GitHub: the
    epic, its sub-issues, each repo's issues), one GitHub request for the heads
    and one gh pr list --base <branch> per repo."""
    epic, repo_opt = resolve_epic(epic, repo_opt)
    repo, branch = epic_home(epic, repo_opt)
    base = ticket_base(repo) if repo else None
    read_repo = repo
    if not read_repo and epic.upper().startswith(f"{GH_PREFIX}-"):
        try:
            read_repo = here_checkout()[0]
        except Fail:
            pass
    info, jira_why, kind = read_epic(epic, read_repo)
    children = info["children"] if info else []
    status_of = {c["key"]: c["status"] for c in children}
    branch_key = m.group(1) if branch and (m := TREE_KEY_RE.match(branch)) else None
    home_slug = (github_slug(read_repo) or "") if kind == "github" else ""
    epic_ref = full_ref(home_slug, issue_number(epic)) if home_slug else epic

    def row_repo(c: dict) -> str | None:
        """The repo a child is worked in: the epic's own, or (a GitHub issue of another repo) the repo grove knows for it."""
        if kind != "github" or (c.get("slug") or home_slug).lower() == home_slug.lower():
            return repo or read_repo
        return slug_repo(c["slug"])

    def local_key(c: dict) -> str:
        return f"{GH_PREFIX}-{c['number']}" if kind == "github" and c.get("number") else c["key"]

    homes = {c["key"]: row_repo(c) for c in children}
    home = repo or read_repo
    branches: dict[str, str | None] = {home: branch} if home else {}
    how: dict[str, str] = {home: "home"} if home else {}
    slugs: dict[str, str] = {home: home_slug} if home else {}
    for c in children:
        r = homes[c["key"]]
        if r and r not in branches:
            branches[r], how[r] = repo_epic_branch(r, epic_ref, branch)
            slugs[r] = c.get("slug") or ""
    child_local = {r: {local_key(c) for c in children if homes[c["key"]] == r} for r in branches}

    trees = board_trees(board_repos())
    by_key: dict[str, list[tuple[str, Path, str]]] = {}
    for t in trees:
        if (m := TREE_KEY_RE.match(t[1].name)):
            by_key.setdefault(m.group(1), []).append(t)

    def trees_of(c: dict) -> list[tuple[str, Path, str]]:
        """A child's worktrees: a Jira key's in any repo; a GitHub issue's in its own repo only (GH-12 is a number per repo)."""
        ts = by_key.get(local_key(c), [])
        return [t for t in ts if t[0] == homes[c["key"]]] if kind == "github" else ts

    strays = []
    for r, b in branches.items():
        if not b:
            continue
        rbase = ticket_base(r)
        strays += [t for t in trees if t[0] == r and t[2] != b and base_branch(rbase, t[2]) == b
                   and not ((m := TREE_KEY_RE.match(t[1].name)) and m.group(1) in child_local[r])]
    if not info:  # without Jira, what is known here: the branch ticket and the worktrees cut from the branch
        strays = ([t for t in by_key.get(branch_key, []) if t[0] == repo] if branch_key else []) + strays

    spaces, panes, no_herdr = herdr_state()
    prs: dict[str, dict] = {}
    into: dict[str, list] = {}
    why_of: dict[str, str] = {}
    for r, b in branches.items():
        if r == home and not repo:  # no integration branch recorded: nothing read from GitHub for the epic's own repo, as before
            prs[r], into[r], why_of[r] = {}, [], ""
            continue
        heads = sorted({t[2] for c in children if homes[c["key"]] == r for t in trees_of(c) if t[0] == r and t[2] != "(detached)"}
                       | {t[2] for t in strays if t[0] == r} | ({b} if b else set()))
        got, why_of[r] = ({}, "") if not heads else repo_prs(r, heads)
        prs[r] = got
        into[r] = []
        if b:
            listed, why_into = gh_json(["pr", "list", *pr_repo_args(r), "--base", b, "--state", "all", "--limit", "100", "--json", EPIC_PR_FIELDS],
                                       cwd=ticket_base(r))
            into[r] = [pr for pr in listed or [] if pr.get("baseRefName") == b]
            why_of[r] = why_of[r] or why_into
    pr_why = why_of.get(repo, "") if repo else ""

    def find_pr(r: str | None, key: str | None, heads: list[str]) -> dict | None:
        """The PR of one row: its worktree's branch's, else (a step whose branch
        is gone) the newest PR into its integration branch from a branch of its key."""
        b = branches.get(r) if r else None
        want = "main" if r == repo and branch and key == branch_key else b or "main"
        pr = next((prs.get(r, {})[h] for h in heads if h in prs.get(r, {})), None)
        if pr is None and key:
            pr = next((p for p in into.get(r, []) if (m := TREE_KEY_RE.match(p["headRefName"])) and m.group(1) == key), None)
        return epic_pr(pr, want)

    def worktrees(ts: list[tuple[str, Path, str]], home: str | None) -> list[dict]:
        return [{"repo": r, "path": str(p), "folder": p.name, "branch": b, "elsewhere": bool(home) and r != home,
                 "agent": tree_herdr(r, p, spaces, panes)[1], "pending": bool(pending_job(r, p))} for r, p, b in ts]

    rows, warnings = [], []
    for c in children:
        r = homes[c["key"]]
        ts = trees_of(c)
        waits = [[k, status_of[k]] for k, _ in c.get("blocked_by") or [] if k in status_of and k != c["key"]]
        own = r == (repo or read_repo)
        rows.append({"key": c["key"], "is_branch_ticket": own and c["key"] == branch_key, "status": c["status"], "summary": c["summary"],
                     "worktrees": worktrees(ts, repo if own else r), "pr": find_pr(r, local_key(c), [b for r_, p, b in ts if r_ == r]),
                     "waits_on": waits, "stray": False, "repo": r, "ref": c.get("ref") or c["key"]})
        rb = branches.get(r) if r else None
        if rb and not (own and c["key"] == branch_key):
            warnings += [f"{p.name} is not cut from {rb}: its PR would not go to the integration branch."
                         + ("" if own else f" ({r})")
                         for r_, p, b in ts if r_ == r and base_branch(ticket_base(r), b) != rb]
    for r, p, b in strays:
        key = m.group(1) if (m := TREE_KEY_RE.match(p.name)) else None
        own = r == repo
        ref = full_ref(slugs[r], issue_number(key)) if kind == "github" and key and slugs.get(r) else key
        rows.append({"key": key if own else ref, "is_branch_ticket": own and bool(key) and key == branch_key,
                     "status": "(not a child)" if info else "?", "summary": "", "worktrees": worktrees([(r, p, b)], r),
                     "pr": find_pr(r, key, [b]), "waits_on": [], "stray": True, "repo": r, "ref": ref})

    repos_out = []
    for r, b in branches.items():
        cloned = r == home or (repo_root(r) / "main" / ".git").exists()
        ra, rbh = branch_counts(ticket_base(r), b, pr_home(r)[1]) if b and cloned else (None, None)
        repos_out.append({"repo": r, "slug": slugs.get(r, ""), "branch": b, "how": how.get(r, ""),
                          "branch_folder": next((p.name for r_, p, b_ in trees if r_ == r and b_ == b), b or ""),
                          "ahead": ra, "behind": rbh, "pr": epic_pr(prs[r].get(b), "main") if b else None,
                          "pr_why": why_of.get(r, ""), "cloned": cloned})
        if r == home or b:
            continue
        if not cloned:
            warnings.append(f"{r} has steps of {epic_ref} but no base clone here: grove setup install (or grove add-repo {r}) clones it.")
        else:
            warnings.append(f"{r} has steps of {epic_ref} but no integration branch: "
                            + (f"push one named {branch} there (git push origin origin/main:refs/heads/{branch}, in {ticket_base(r)}), or "
                               if branch else "")
                            + f"record one: grove epic {epic_ref} --link <branch> --repo {r}.")

    if kind != "github":  # a Jira epic's plan is what it always was, field for field (GH-40 is GitHub's)
        repos_out = None
        for r in rows:
            r.pop("repo"), r.pop("ref")
    remote = pr_home(repo)[1] if repo else "origin"
    ahead, behind = branch_counts(base, branch, remote) if branch else (None, None)
    steps = [c for c in children if c["key"] != branch_key]
    plan = {"epic": epic, "summary": info["summary"] if info else "", "status": info["status"] if info else "",
            "jira": bool(info), "jira_why": "" if info else jira_why,
            "tracker": kind, "tracker_repo": (github_slug(read_repo) or "") if kind == "github" else "",
            "repo": repo, "branch": branch, "branch_key": branch_key,
            "branch_folder": next((p.name for r, p, b in trees if r == repo and b == branch), branch or ""),
            "ahead": ahead, "behind": behind, "pr_remote": remote, "pr": epic_pr(prs.get(repo, {}).get(branch), "main") if branch else None, "pr_why": pr_why,
            "rows": rows, "steps": len(steps), "done": sum(c["status"].lower() in CLOSED_STATUSES for c in steps),
            "open": [c["key"] for c in steps if c["status"].lower() not in CLOSED_STATUSES],
            "branch_open": any(c["key"] == branch_key and c["status"].lower() not in CLOSED_STATUSES for c in children),
            "warnings": warnings, "herdr_why": "" if panes is not None else no_herdr}
    if repos_out is not None:
        plan["repos"] = repos_out
    return plan


def branch_counts(base: Path, branch: str, remote: str = "origin") -> tuple[int | None, int | None]:
    """(ahead, behind) of an integration branch against the main its PR goes
    to, as last fetched: <remote>/main, where remote is the one its PRs go
    through (pr_home: a fork's, else origin). The local branch, else
    <remote>/<branch>; (None, None) for neither."""
    for ref in (branch, f"{remote}/{branch}"):
        counts = git_out("rev-list", "--left-right", "--count", f"{remote}/main...{ref}", cwd=base).split()
        if len(counts) == 2:
            return int(counts[1]), int(counts[0])
    return None, None


NO_STEPS = {"jira": "No children yet: every step is a child Task of the epic.",
            "github": "No steps yet: every step is an issue in the epic's task list (or a sub-issue of it)."}


def waits_text(row: dict) -> str:
    """WAITS ON: each step the row waits on, with its status."""
    return ", ".join(f"{k} ({s})" for k, s in row["waits_on"]) or "-"


def show_epic(epic: str, repo_opt: str | None) -> None:
    """The epic's children in its order, with Jira status, worktree, agent, PR
    and the steps each waits on; the integration branch, its PR and how far it
    is behind main; worktrees cut from the branch that are no child of the
    epic. Reads only (epic_plan)."""
    plan = epic_plan(epic, repo_opt)
    repo, branch, branch_key = plan["repo"], plan["branch"], plan["branch_key"]
    across = cross_repo(plan)
    rows = []
    for r in plan["rows"]:
        ws = r["worktrees"]
        where = ", ".join(w["folder"] + (f" ({w['repo']})" if w["elsewhere"] else "") + (" (removal pending)" if w["pending"] else "")
                          for w in ws) or "-"
        summary = r["summary"] if len(r["summary"]) <= 50 else r["summary"][:47] + "..."
        key = (r["key"] or "-") if not across or not r["key"] or not split_ref(r["key"]) else f"{GH_PREFIX}-{split_ref(r['key'])[1]}"
        rows.append(([r["repo"] or "?"] if across else [])
                    + [key + (" *" if r["is_branch_ticket"] else ""), r["status"], where,
                       ", ".join(w["agent"] for w in ws) or "-", epic_pr_text(r["pr"]), waits_text(r), summary])

    print(f"{epic}  {plan['summary']}  ({plan['status']})" if plan["jira"] else epic)
    tname = TRACKER_NAMES[plan["tracker"]]
    if not plan["jira"]:
        warn(f"{tname} not read ({plan['jira_why']}): the children, their status and the plan are {tname}'s.")
    if branch:
        line = f"integration branch  {branch} ({repo})"
        if plan["ahead"] is not None:
            line += f": {plan['ahead']} ahead of main, {plan['behind']} behind ({plan.get('pr_remote') or 'origin'}/main as last fetched)"
        print(line)
        ipr, why = plan["pr"], plan["pr_why"]
        print("integration PR      " + (f"#{ipr['number']} {ipr['state']} -> {ipr['base']}  {ipr['url']}" if ipr
                                         else f"none yet{f' ({why})' if why else ''}"))
    else:
        print(f"integration branch  none recorded{f' in {repo}' if repo else ''}: grove epic {epic} --link <branch>, "
              f"or new-ticket --epic {epic} for the branch ticket")
    for o in plan["repos"][1:] if across else []:
        if not o["branch"]:
            print(f"  {o['repo']:<18}no integration branch" + ("" if o["cloned"] else " (no base clone here)"))
            continue
        line = f"  {o['repo']:<18}{o['branch']}" + (" (same name)" if o["how"] == "same name" else "")
        if o["ahead"] is not None:
            line += f": {o['ahead']} ahead of main, {o['behind']} behind"
        opr, why_o = o["pr"], o["pr_why"]
        line += "; PR " + (f"#{opr['number']} {opr['state']}  {opr['url']}" if opr else "none yet" + (f" ({why_o})" if why_o else ""))
        print(line)
    print()
    if rows:
        table((["REPO"] if across else []) + ["KEY", "STATUS", "WORKTREE", "AGENT", "PR", "WAITS ON", "SUMMARY"], rows)
    elif plan["jira"]:
        print(NO_STEPS[plan["tracker"]])
    if branch_key:
        dim(f"* {branch_key}: the integration branch's own ticket, open until the branch merges to main.")
    if plan["jira"]:
        open_ = plan["open"]
        print(f"\n{plan['done']} of {plan['steps']} steps done" + (f"; open: {', '.join(open_)}" if open_ else "")
              + (f" + {branch_key} (the branch)" if branch_key and plan["branch_open"] else ""))
    for w in plan["warnings"]:
        warn(w)
    if branch and plan["jira"] and any(r["stray"] for r in plan["rows"]):
        dim(f"(not a child): cut from {branch} but not a child of {epic} in {tname}; every step is one.")
    if plan["herdr_why"]:
        dim(f"No agent state ({plan['herdr_why']}).")


def cross_repo(plan: dict) -> bool:
    """Does the epic have steps in more than its own repo (GH-40)?"""
    return len(plan.get("repos") or []) > 1


def epic_start(epic: str, a) -> None:
    """grove epic <EPIC> --start <step> [ShortName]: the step cut from the
    integration branch (new-ticket with the recorded branch as its base), Jira
    to its start status, and its claude briefed (step_brief), as a no-code ticket's
    is. Refuses a key that is no child of the epic, the branch ticket, and a
    step that waits on one not Done (--anyway starts it all the same); a step
    with a worktree already is focused instead."""
    if len(a.start) > 2:
        raise Fail("--start takes a step's key and, optionally, its ShortName: grove epic PROJ-10138 --start PROJ-10142 [ShortName].")
    repo, branch = epic_home(epic, a.repo)
    kind = epic_kind(epic, repo)
    tname = TRACKER_NAMES[kind]
    key = step_key(kind, a.start[0], github_slug(repo) or "")
    if not branch:
        raise Fail(f"No integration branch is recorded for {epic}{f' in {repo}' if repo else ''}: a step is cut from it. "
                   f"Record it first: grove epic {epic} --link <branch>.")
    epic_key(entry_tracker(find_repo(repo)) if find_repo(repo) else None, epic)
    if kind == "github":
        if not gh_exe():
            raise Fail(f"--start reads {epic}'s steps in GitHub, to know {key} is one of them: it needs gh on PATH. "
                       f"Without it: grove new-ticket {repo} {key} <ShortName> --base {branch}.")
    elif not jira_headers():
        raise Fail(f"--start reads {epic}'s children in Jira, to know {key} is one of its steps: it needs JIRA_EMAIL and "
                   f"JIRA_API_TOKEN ({JIRA_HINT}) Without them: grove new-ticket {repo} {key} <ShortName> --base {branch}.")
    plan = epic_plan(epic, repo)
    if not plan["jira"]:
        raise Fail(f"Cannot read {epic} in {tname} ({plan['jira_why']}).")
    steps = [r for r in plan["rows"] if not r["stray"]]
    row = next((r for r in steps if r["key"].lower() == key.lower()), None)
    if row is None:
        raise Fail(f"{key} is not a child of {epic} in {tname} (its children: {', '.join(r['key'] for r in steps) or 'none'}). "
                   + ("Every step is one: add it to the epic's task list (or as a sub-issue), then start it." if kind == "github"
                      else "Every step is one: set its parent first, then start it."))
    if row["is_branch_ticket"]:
        raise Fail(f"{key} is the integration branch's own ticket ({branch}), not a step: its work is the epic tab's.")
    if row["worktrees"]:
        w = row["worktrees"][0]
        more = len(row["worktrees"]) - 1
        note(f"{key} is started already: {w['path']}" + (f" (and {more} more)" if more else ""))
        if herdr_bin():
            herdr_open(w["repo"], Path(w["path"]), "1/1", focus=True, model=getattr(a, "model", None), agent=asked_agent(a),
                       mode=getattr(a, "mode", None))
        else:
            print("  Its agent tab is there: open one in that folder if none is.")
        return
    step_repo, step_branch = repo, branch
    if row.get("repo") and row["repo"] != repo:  # a step of another repo (GH-40): cut from that repo's integration branch
        step_repo = row["repo"]
        theirs = next((o for o in plan.get("repos") or [] if o["repo"] == step_repo), None)
        step_branch = theirs["branch"] if theirs else None
        if not step_branch:
            raise Fail(next((w for w in plan["warnings"] if w.startswith(f"{step_repo} has steps")),
                            f"{step_repo} has no integration branch for {epic}.") + f" Then: grove epic {epic} --start {key}.")
    elif kind == "github" and row.get("repo") is None and split_ref(row["key"]):
        raise Fail(f"{key} is an issue of {split_ref(row['key'])[0]}, a repo grove does not know here: grove add-repo it first.")
    if row["status"].lower() in CLOSED_STATUSES and not a.anyway:
        raise Fail(f"{key} is {row['status']} already. To start it all the same: --anyway.")
    if (blockers := open_waits(row)):
        what = ", ".join(f"{k} ({s})" for k, s in blockers)
        if not a.anyway:
            raise Fail(f"{key} waits on {what}: not Done yet. Start it all the same with --anyway.")
        warn(f"{key} waits on {what}; started anyway (--anyway).")
    if len(a.start) > 1:
        short = a.start[1]
    else:
        short = shortname_from_title(row["summary"])
        if not short:
            raise Fail(f"No ShortName could be made from \"{row['summary']}\"; give one: --start {key} <ShortName>.")
        note(f"ShortName {short} (from \"{row['summary']}\")")
    merged = [(r["key"], r["pr"]["number"]) for r in steps if not r["is_branch_ticket"] and r["pr"]
              and r["pr"]["gh_state"] == "MERGED" and r["pr"]["base"] == step_branch and r.get("repo", step_repo) == step_repo]
    label = herdr_label(repo, plan["branch_folder"])
    info = {"key": epic, "summary": plan["summary"]}
    tracker = entry_tracker(find_repo(step_repo)) if kind == "github" and find_repo(step_repo) else None
    home_slug = plan.get("tracker_repo") or ""
    ticket = f"{GH_PREFIX}-{split_ref(key)[1]}" if split_ref(key) else key  # GH-12 in its own repo
    local_row = {**row, "key": ticket}
    from_epic = epic if step_repo == repo else full_ref(home_slug, issue_number(epic)) if home_slug else epic
    cmd_new_ticket(argparse.Namespace(
        repo=step_repo, ticket=ticket, shortname=short, base=step_branch, from_epic=from_epic, epic=None, no_jira=a.no_jira,
        model=getattr(a, "model", None), mode=getattr(a, "mode", None), agent=getattr(a, "agent", None), no_code=False, note=None,
        step_brief=lambda folder, moved: step_brief(step_repo, info, local_row, step_branch, merged, label, moved, folder, tracker,
                                                    home_slug)))


# --- epics: the verbs that change the plan -----------------------------------------
# --add creates a step in Jira itself (no claude in the loop: the template is good
# enough for a step, and the epic tab's claude can polish it); --merge lands a
# step's PR in the integration branch and carries the rest (pull, Done, the PR's
# Plan); --done is Jira only, for a step done on the branch itself; --sync-pr
# writes the plan into the integration PR's body, so GitHub shows it too.

def adf_inline(text: str, project: str) -> list[dict]:
    """One line as ADF inline nodes: the project's keys (PROJ-1234) as inlineCards,
    URLs as links, the rest text. The text after a card starts with whatever
    follows it, punctuation included: no space is added."""
    nodes, pos = [], 0
    for m in re.finditer(rf"\b{re.escape(project)}-[0-9]+\b|https?://[^\s<>]*[^\s<>.,;:!?)\]'\"]", text):
        if m.start() > pos:
            nodes.append({"type": "text", "text": text[pos:m.start()]})
        tok = m.group(0)
        if tok.startswith("http"):
            nodes.append({"type": "text", "text": tok, "marks": [{"type": "link", "attrs": {"href": tok}}]})
        else:
            nodes.append({"type": "inlineCard", "attrs": {"url": jira_browse(tok)}})
        pos = m.end()
    if pos < len(text):
        nodes.append({"type": "text", "text": text[pos:]})
    return nodes


def adf_heading(text: str) -> dict:
    return {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": text}]}


def adf_bullets(items: list[list[dict]]) -> dict:
    return {"type": "bulletList", "content": [{"type": "listItem", "content": [{"type": "paragraph", "content": i}]} for i in items]}


def adf_lines(text: str, project: str, bullets: bool) -> list[dict]:
    """A section's text as ADF blocks: lines starting "- " or "* " as a bullet
    list, other lines as paragraphs; bullets: every line a bullet."""
    blocks, run = [], []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        item = line[2:].strip() if line[:2] in ("- ", "* ") else (line if bullets else None)
        if item is not None:
            run.append(adf_inline(item, project))
            continue
        if run:
            blocks.append(adf_bullets(run))
            run = []
        blocks.append({"type": "paragraph", "content": adf_inline(line, project)})
    if run:
        blocks.append(adf_bullets(run))
    return blocks


def step_description(epic: dict, summary: str, branch: str | None, after: dict | None,
                     why: str = "", what: str = "", done_when: str = "") -> dict:
    """A step's description in ADF, by CLAUDE.md's shape: Why, What, Done when
    (always ending "Merged into <the integration branch>."), and Builds on with
    the step it comes after. What is not given is the template's: the epic tab's
    claude fleshes it out."""
    project = epic["key"].split("-")[0]
    card = {"type": "inlineCard", "attrs": {"url": jira_browse(epic['key'])}}
    into = f"Merged into {branch}." if branch else "Merged into the epic's integration branch."
    content = [adf_heading("Why")]
    content += adf_lines(why, project, bullets=False) or [{"type": "paragraph", "content": [
        {"type": "text", "text": "A step of "}, card,
        {"type": "text", "text": f": {epic['summary']}." if epic.get("summary") else "."}]}]
    content += [adf_heading("What")] + (adf_lines(what, project, bullets=True) or [adf_bullets([adf_inline(summary, project)])])
    done = adf_lines(done_when, project, bullets=True)
    if "merged into" not in (done_when or "").lower():
        done.append(adf_bullets([[{"type": "text", "text": into}]]))
    content += [adf_heading("Done when")] + done
    if after:
        content += [adf_heading("Builds on"), adf_bullets([[
            {"type": "inlineCard", "attrs": {"url": jira_browse(after['key'])}},
            {"type": "text", "text": ": comes first; this step waits on it."}]])]
    return {"type": "doc", "version": 1, "content": content}


def step_labels(info: dict, after: dict | None, extra: list[str]) -> tuple[list[str], str]:
    """(the labels a new step carries, where they came from): the epic's own
    labels, else a sibling's (the step it comes after, else the newest child
    carrying any), spelled as there; plus --label's."""
    labels, source = list(info.get("labels") or []), f"{info['key']}'s"
    if not labels:
        kids = info.get("children") or []
        sib = after if after and after.get("labels") else next((c for c in reversed(kids) if c.get("labels")), None)
        if sib:
            labels, source = list(sib["labels"]), f"{sib['key']}'s"
    out = list(dict.fromkeys([*labels, *extra]))
    return out, (source if labels else "--label") + (" + --label" if labels and extra else "")


def need_jira(epic: str, verb: str) -> dict:
    """Jira's headers for a verb that changes the plan; Fail without a token."""
    hdr = jira_headers()
    if not hdr:
        raise Fail(f"{verb} works on {epic}'s children in Jira: it needs JIRA_EMAIL and JIRA_API_TOKEN ({JIRA_HINT}) "
                   "Without them, /epic in the epic tab does it through the Jira MCP.")
    return hdr


def epic_jira(epic: str, verb: str) -> tuple[dict, dict]:
    """(Jira headers, the epic with its children) for a verb that changes the plan; Fail without them."""
    hdr = need_jira(epic, verb)
    info, why = jira_epic(epic, hdr)
    if not info:
        raise Fail(f"Cannot read {epic} in Jira ({why}).")
    return hdr, info


def epic_add(epic: str, a) -> None:
    """grove epic <EPIC> --add "summary" [--after <step>] [--why/--what/--done-when ...] [--label ...]:
    a child Task of the epic, created over Jira's REST API: Backlog, assigned
    to the user, the epic's labels (else a sibling's), the ADF template
    (step_description); with --after, a Blocks link from that step and ranked
    right after it. Then the integration PR's Plan, if there is one."""
    summary = " ".join((a.add or "").split())
    if not summary:
        raise Fail("--add takes the step's summary: grove epic PROJ-10138 --add \"Trip sheet: export to PDF\".")
    if epic_kind(epic, epic_home(epic, a.repo)[0]) == "github":
        return epic_add_github(epic, a, summary)
    hdr, info = epic_jira(epic, "--add")
    if info["type"] and info["type"].lower() != "epic":
        raise Fail(f"{epic} is a {info['type']}, not an epic: a step is an epic's child.")
    kids = info["children"]
    after = None
    if a.after:
        after = next((c for c in kids if c["key"] == a.after), None)
        if not after:
            raise Fail(f"--after {a.after}: not a child of {epic} (its children: {', '.join(c['key'] for c in kids) or 'none'}).")
    repo, branch = epic_home(epic, a.repo)
    labels, source = step_labels(info, after, a.label or [])
    if not labels:
        raise Fail(f"Every ticket gets a label, and neither {epic} nor its children carry one: give --label <label>, "
                   "one already in use, spelled as it is used.")
    me, why = jira_get("myself", hdr)
    if not me or not me.get("accountId"):
        raise Fail(f"Cannot read your Jira account ({why or 'no accountId'}): a new step is assigned to you.")
    fields = {"project": {"key": epic.split("-")[0]}, "issuetype": {"name": "Task"}, "summary": summary,
              "assignee": {"accountId": me["accountId"]}, "labels": labels, "parent": {"key": epic},
              "description": step_description(info, summary, branch, after, a.why or "", a.what or "", a.done_when or "")}
    made, why = jira_send("issue", hdr, {"fields": fields})
    if not made or not made.get("key"):
        raise Fail(f"Jira would not create the step ({why or 'no key in its answer'}).")
    key = made["key"]
    ok(f"{key} created: {summary}")
    print(f"  a Task under {epic}, Backlog, assigned to you, labels {', '.join(labels)} ({source}): {jira_browse(key)}")
    if after:
        link_after(key, after["key"], hdr)
        _, why = jira_send("issue/rank", hdr, {"issues": [key], "rankAfterIssue": after["key"]}, method="PUT", api="agile/1.0")
        if why:
            warn(f"Jira: {key} not ranked after {after['key']} ({why}): it sits last among {epic}'s children; drag it on the epic's card.")
        else:
            print(f"  ranked right after {after['key']} among {epic}'s children")
    else:
        print(f"  last among {epic}'s children (Jira ranks a new child last; --after <step> places it)")
    sync_after(epic, repo)


def github_step_body(epic: str, epic_summary: str, summary: str, branch: str | None, after: str | None,
                     why: str = "", what: str = "", done_when: str = "") -> str:
    """A GitHub step's body, by the same shape as a Jira step's: Why, What, Done
    when (always ending "Merged into <the integration branch>."), Builds on."""
    def bullets(text: str, default: str = "") -> list[str]:
        out = [(ln.strip()[2:].strip() if ln.strip()[:2] in ("- ", "* ") else ln.strip()) for ln in (text or "").splitlines() if ln.strip()]
        return [f"- {x}" for x in out] or ([f"- {default}"] if default else [])
    n = issue_number(epic)
    why_lines = [ln.strip() for ln in (why or "").splitlines() if ln.strip()] or [f"A step of #{n}" + (f": {epic_summary}." if epic_summary else ".")]
    done = bullets(done_when)
    if "merged into" not in (done_when or "").lower():
        done.append(f"- Merged into {branch}." if branch else "- Merged into the epic's integration branch.")
    parts = ["## Why", "", *why_lines, "", "## What", "", *bullets(what, summary), "", "## Done when", "", *done]
    if after:
        parts += ["", "## Builds on", "", f"- #{issue_number(after)}: comes first."]
    return "\n".join(parts) + "\n"


def with_task_item(body: str, item: str, after_number: str | None) -> str:
    """body with a task-list item added: right after the item that names
    issue after_number, else after the last task-list item, else in a new
    "## Steps" section at the end."""
    lines = (body or "").rstrip("\n").splitlines()
    tasks = [i for i, ln in enumerate(lines) if TASK_ITEM_RE.match(ln)]
    at = next((i for i in tasks if re.search(rf"(?<![0-9])#{after_number}\b|/issues/{after_number}\b", lines[i])), None) if after_number else None
    if at is None and tasks:
        at = tasks[-1]
    if at is not None:
        lines.insert(at + 1, item)
        return "\n".join(lines) + "\n"
    return ((body or "").rstrip() + "\n\n" if (body or "").strip() else "") + "## Steps\n\n" + item + "\n"


def epic_add_github(epic: str, a, summary: str) -> None:
    """--add on a GitHub-tracked epic: a new issue (assigned to you, --label's
    labels, a Why / What / Done when body), listed in the epic's task list
    (right after --after's item, else last) and, when the epic has sub-issues,
    one of them too. Then the integration PR's Plan."""
    repo, branch = epic_home(epic, a.repo)
    repo = repo or (here_checkout()[0] if epic_kind(epic, None) == "github" else None)
    need_tracker(epic, "--add", repo)
    info, why = read_epic(epic, repo)[:2]
    if info is None:
        raise Fail(f"Cannot read {epic} in GitHub ({why}).")
    slug = github_slug(repo)
    after = None
    if a.after:
        after = step_key("github", a.after)
        if after not in [c["key"] for c in info["children"]]:
            raise Fail(f"--after {a.after}: not a child of {epic} (its children: {', '.join(c['key'] for c in info['children']) or 'none'}).")
    body = github_step_body(epic, info["summary"], summary, branch, after, a.why or "", a.what or "", a.done_when or "")
    args = ["issue", "create", "-R", slug, "--title", summary, "--body-file", "-", "--assignee", "@me"]
    for label in a.label or []:
        args += ["--label", label]
    code, out = gh_run(args, input=body)
    m = re.search(rf"github\.com/{re.escape(slug)}/issues/([0-9]+)", out, re.I)
    if code or not m:
        raise Fail(f"GitHub would not create the step ({last_line(out) or f'gh exit {code}'}).")
    n = m.group(1)
    key = f"{GH_PREFIX}-{n}"
    ok(f"{key} created: {summary}")
    print(f"  an issue of {slug}, open, assigned to you" + (f", labels {', '.join(a.label)}" if a.label else "") + f": https://github.com/{slug}/issues/{n}")
    epic_n = issue_number(epic)
    if not info["sub_issues"] or any(TASK_ITEM_RE.match(ln) for ln in info["body"].splitlines()):
        new = with_task_item(info["body"], f"- [ ] #{n} {summary}", issue_number(after) if after else None)
        code, out = gh_run(["issue", "edit", epic_n, "-R", slug, "--body-file", "-"], input=new)
        if code:
            warn(f"{epic}'s task list was not updated ({last_line(out) or f'gh exit {code}'}): add \"- [ ] #{n}\" to it by hand.")
        else:
            print(f"  listed in {epic}'s task list" + (f", right after {after}" if after else ", last"))
    if info["sub_issues"]:
        d, why = gh_json(["api", f"repos/{slug}/issues/{n}"])
        code, out = (gh_run(["api", "-X", "POST", f"repos/{slug}/issues/{epic_n}/sub_issues", "-F", f"sub_issue_id={d['id']}"])
                     if d and d.get("id") else (1, why))
        if code:
            warn(f"{key} was not made a sub-issue of {epic} ({last_line(out) or f'gh exit {code}'}): add it on GitHub.")
        else:
            print(f"  a sub-issue of {epic} (last: GitHub places a new sub-issue last)")
    sync_after(epic, repo)


def link_after(key: str, after: str, hdr: dict) -> None:
    """A Blocks link, after blocks key (key "is blocked by" after: it waits on
    it), read back to make sure it reads that way round."""
    _, why = jira_send("issueLink", hdr, {"type": {"name": "Blocks"}, "inwardIssue": {"key": after}, "outwardIssue": {"key": key}})
    if why:
        warn(f"Jira: no Blocks link made ({why}): link it by hand, {after} blocks {key}.")
        return
    d, _ = jira_get(f"issue/{key}?fields=issuelinks", hdr)
    if d is not None and after not in [k for k, _ in blocked_by((d.get("fields") or {}).get("issuelinks") or [])]:
        warn(f"Jira: a Blocks link between {after} and {key} was made but does not read \"{key} is blocked by {after}\": "
             f"check it on {jira_browse(key)}")
        return
    print(f"  {key} is blocked by {after} (a Blocks link): it waits on it")


def step_key(kind: str, raw: str, home_slug: str = "") -> str:
    """A step's key as typed, checked: GH-12 (#12 and 12 too) for a GitHub-tracked epic, else a Jira key.
    A GitHub epic's step in another repo (GH-40) is owner/name#12 (or its URL, or <repo>#12 for a repo
    grove knows); one of home_slug, the epic's own repo, is GH-12 however it is typed."""
    if kind == "github":
        ref = split_ref(raw)
        if not ref and (m := re.match(rf"^([\w.-]+)[#:](?:{GH_PREFIX}-)?([1-9][0-9]*)$", raw, re.I)) and (slug := github_slug(m.group(1))):
            ref = (slug, m.group(2))
        if ref:
            if home_slug and ref[0].lower() == home_slug.lower():
                return f"{GH_PREFIX}-{ref[1]}"
            return full_ref(canonical_slug(ref[0]), ref[1])
        m = re.match(rf"^(?:{GH_PREFIX}-|#)?([1-9][0-9]*)$", raw, re.I)
        if not m:
            raise Fail(f"Invalid step '{raw}' (expected e.g. {GH_PREFIX}-12, #12 or 12).")
        return f"{GH_PREFIX}-{m.group(1)}"
    if not KEY_RE.match(raw):
        raise Fail(f"Invalid step key '{raw}' (expected e.g. PROJ-10142).")
    return raw


def need_tracker(epic: str, verb: str, repo: str | None) -> str:
    """The epic's tracker kind, after checking grove can work on its steps: gh
    for GitHub, a token for Jira (need_jira)."""
    kind = epic_kind(epic, repo)
    if kind == "github":
        if not gh_exe():
            raise Fail(f"{verb} works on {epic}'s steps in GitHub: it needs gh on PATH, logged in.")
    else:
        need_jira(epic, verb)
    return kind


def close_step(plan: dict, key: str) -> bool:
    """A step to Done in its tracker: a Jira transition, or the GitHub issue
    closed as completed (a PR into an integration branch does not close its
    issue: only the default branch's merges do). True when it is."""
    if plan["tracker"] != "github":
        return jira_transition(key, STATUS["done"])
    slug, n = split_ref(key) or (plan["tracker_repo"], issue_number(key))  # a step of another repo: owner/name#12
    code, out = gh_run(["issue", "close", n, "-R", slug, "--reason", "completed"])
    if code:
        warn(f"gh issue close failed for #{n} of {slug}: {last_line(out) or f'gh exit {code}'}")
        return False
    print(f"  {key} -> Done (closed)")
    return True


def step_url(plan: dict, key: str) -> str:
    if plan["tracker"] == "github" and (ref := split_ref(key)):  # a step of another repo: owner/name#12
        return f"https://github.com/{ref[0]}/issues/{ref[1]}"
    return (f"https://github.com/{plan['tracker_repo']}/issues/{issue_number(key)}" if plan["tracker"] == "github"
            else jira_browse(key))


def plan_step(epic: str, key: str, a, verb: str) -> tuple[dict, dict]:
    """(the plan, the step's row) for --merge and --done: refused for what is no
    child, and for the branch ticket."""
    repo = epic_home(epic, a.repo)[0]
    kind = epic_kind(epic, repo)
    key = step_key(kind, key, github_slug(repo) or "")
    need_tracker(epic, verb, repo)
    tname = TRACKER_NAMES[kind]
    plan = epic_plan(epic, a.repo)
    if not plan["jira"]:
        raise Fail(f"Cannot read {epic} in {tname} ({plan['jira_why']}).")
    steps = [r for r in plan["rows"] if not r["stray"]]
    row = next((r for r in steps if r["key"].lower() == key.lower()), None)
    if row is None:
        raise Fail(f"{key} is not a child of {epic} in {tname} (its children: {', '.join(r['key'] for r in steps) or 'none'}).")
    if row["is_branch_ticket"]:
        raise Fail(f"{key} is the integration branch's own ticket: it goes Done when the branch merges to main "
                   "(/epic finish, then /remove in the epic tab), not as a step.")
    return plan, row


def step_home(plan: dict, row: dict) -> tuple[str | None, str | None]:
    """(repo, integration branch) a step's PR merges in: the epic's own, or
    (a step of another repo, GH-40) that repo's."""
    if row.get("repo") and row["repo"] != plan["repo"]:
        o = next((o for o in plan.get("repos") or [] if o["repo"] == row["repo"]), None)
        return row["repo"], o["branch"] if o else None
    return plan["repo"], plan["branch"]


def epic_done(epic: str, a) -> None:
    """grove epic <EPIC> --done <step>: the step to Done in Jira, nothing else
    (a step done on the integration branch itself, with no PR of its own). A
    step whose PR is open is refused: --merge lands it (--anyway: Done all the same)."""
    plan, row = plan_step(epic, a.done, a, "--done")
    key = row["key"]
    if row["status"].lower() == "done":
        print(f"  {key} is Done already")
        return
    pr = row["pr"]
    if pr and pr["gh_state"] == "OPEN" and not a.anyway:
        raise Fail(f"{key}'s PR #{pr['number']} is open: --merge merges it into {step_home(plan, row)[1] or 'the branch'} and moves {key} "
                   "to Done. --done is for a step with no PR of its own; --anyway moves it all the same.")
    step(f"{key} -> {STATUS['done']} ({TRACKER_NAMES[plan['tracker']]} only)")
    if not close_step(plan, key):
        raise Fail(f"{key} did not move to {STATUS['done']}: {step_url(plan, key)}")
    sync_after(epic, plan["repo"])


def gh_run(args: list[str], cwd: Path | None = None, input: str | None = None) -> tuple[int, str]:
    """One gh command that changes something: (exit code, its output, stdout and stderr)."""
    gh = gh_exe()
    if not gh:
        return 127, "gh not on PATH"
    r = subprocess.run([gh, *args], cwd=cwd, input=input, stdin=None if input is not None else subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout or ""


def last_line(out: str) -> str:
    return next((ln.strip() for ln in reversed(out.splitlines()) if ln.strip()), "")


def merge_refusal(pr: dict, anyway: bool) -> str | None:
    """Why a step's open PR is not merged: a draft, conflicts, failing checks,
    changes requested; without --anyway, also not approved yet or checks still running."""
    n = pr["number"]
    if pr["draft"]:
        return f"#{n} is a draft: mark it ready first (in its tab, or on GitHub)."
    if pr["mergeable"] == "conflicting":
        return f"#{n} conflicts with its base: rebase the step on the branch in its tab first."
    if pr["checks"] == "failing":
        return f"#{n}'s checks are failing: fix them first."
    if pr["review"] == "changes requested":
        return f"#{n} has changes requested: address them first."
    if anyway:
        return None
    if pr["review"] != "approved":
        return f"#{n} is not approved yet: merge it anyway with --anyway."
    if pr["checks"] == "pending":
        return f"#{n}'s checks are still running: wait, or merge it anyway with --anyway."
    return None


def epic_merge(epic: str, a) -> None:
    """grove epic <EPIC> --merge <step>: the step's PR merged into the
    integration branch (a merge commit, its branch kept), the branch pulled in
    its worktree, the step to Done, the integration PR's Plan updated. Each
    stage reported; it stops at a refusal before the merge (no PR, one into
    another branch, a draft, conflicts, failing checks, changes requested; not
    approved or checks running unless --anyway). A PR merged already (on
    GitHub, by hand) gets the rest."""
    plan, row = plan_step(epic, a.merge, a, "--merge")
    key = row["key"]
    repo, branch = step_home(plan, row)
    if not branch:
        raise Fail(f"No integration branch is recorded for {epic}: grove epic {epic} --link <branch>.")
    pr = row["pr"]
    if not pr:
        raise Fail(f"{key} has no PR into {branch}: /finish-ticket in its tab opens one. A step done on the branch itself: --done.")
    n = pr["number"]
    if pr["elsewhere"]:
        raise Fail(f"{key}'s PR #{n} goes to {pr['base']}, not {branch}: change its base on GitHub first.")
    if pr["gh_state"] == "CLOSED":
        raise Fail(f"{key}'s PR #{n} was closed without merging: reopen it, or open another.")
    base = ticket_base(repo)
    if pr["gh_state"] == "MERGED":
        note(f"#{n} is merged into {branch} already: the rest only.")
    else:
        if (why := merge_refusal(pr, a.anyway)):
            raise Fail(why)
        step(f"1/4 merging #{n} into {branch} (a merge commit; its branch is kept)")
        code, out = gh_run(["pr", "merge", str(n), *pr_repo_args(repo), "--merge"], cwd=base)
        if code:
            raise Fail(f"GitHub did not merge #{n}: {last_line(out) or f'gh exit {code}'}")
        print(f"  #{n} merged into {branch}: {pr['url']}")
    step(f"2/4 pulling {branch}")
    pull_integration(repo, branch)
    step(f"3/4 {key} -> Done")
    if row["status"].lower() == "done":
        print(f"  {key} is Done already")
    elif not close_step(plan, key):
        warn(f"{key} did not move to {STATUS['done']}: move it by hand, {step_url(plan, key)}")
    step("4/4 the integration PR's Plan")
    sync_after(epic, plan["repo"])
    for w in row["worktrees"]:
        dim(f"{key}'s worktree {w['folder']} can go now that #{n} is merged: grove remove {w['repo']} {w['folder']}")


def pull_integration(repo: str, branch: str) -> None:
    """The integration branch brought up to date after a merge into it: pulled
    (fast-forward only) in its worktree, else its local branch fetched; said
    when it could not be, never forced."""
    base = ticket_base(repo)
    remote = pr_home(repo)[1]
    path = next((p for r, p, b in board_trees([repo]) if b == branch), None)
    if path:
        if git("pull", "-q", "--ff-only", cwd=path, quiet=True):
            warn(f"git pull in {path} did not fast-forward (uncommitted changes in the way, or local commits): pull it there by hand.")
        else:
            print(f"  {path.name} pulled")
        return
    if git_ok("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", cwd=base):
        if git("fetch", "-q", remote, f"{branch}:{branch}", cwd=base, quiet=True):
            warn(f"{branch} (no worktree here) did not fast-forward to {remote}/{branch}: update it by hand.")
        else:
            print(f"  {branch} fetched (no worktree here)")
    else:
        git("fetch", "-q", remote, cwd=base, quiet=True)
        print(f"  {remote}/{branch} fetched (no worktree or local branch here)")


def sync_after(epic: str, repo: str | None) -> None:
    """After --add, --merge or --done: the integration PR's Plan, when there is
    an open one; said, never fatal, when it cannot be."""
    try:
        plan = epic_plan(epic, repo)
        if cross_repo(plan) and any(o["pr"] and o["pr"]["gh_state"] == "OPEN" for o in plan["repos"]):
            epic_sync_pr(epic, repo, plan)
            return
        if not plan["pr"] or plan["pr"]["gh_state"] != "OPEN":
            dim(f"No open integration PR{' for ' + plan['branch'] if plan['branch'] else ''} yet: its Plan is written once there is one "
                f"(grove epic {epic} --sync-pr).")
            return
        epic_sync_pr(epic, repo, plan)
    except Fail as e:
        warn(f"The integration PR's Plan was not updated: {e}")


PLAN_START = "<!-- grove:plan: grove epic --sync-pr rewrites this section -->"
PLAN_END = "<!-- /grove:plan -->"
PLAN_RE = re.compile(r"<!-- grove:plan\b.*?-->.*?<!-- /grove:plan -->", re.S)


def plan_step_line(r: dict, plan: dict | None = None) -> str:
    """One step of the Plan: a task-list item (ticked when Done), its key as a
    link, summary, status, PR and what it waits on."""
    done = r["status"].lower() in CLOSED_STATUSES
    url = step_url(plan, r["key"]) if plan else jira_browse(r['key'])
    name = (r.get("ref") or r["key"]) if plan and cross_repo(plan) and plan["tracker"] == "github" else r["key"]  # GH-3 is ambiguous across repos
    text = f"- [{'x' if done else ' '}] [{name}]({url}) {r['summary']}: {r['status']}"
    if r["pr"]:
        text += f", #{r['pr']['number']} {r['pr']['state']}" + (f" (goes to {r['pr']['base']})" if r["pr"]["elsewhere"] else "")
    if (waits := open_waits(r)) and not done:
        text += ", waits on " + ", ".join(k for k, _ in waits)
    return text


def plan_section(plan: dict, here: str | None = None) -> str:
    """The integration PR's ## Plan, from epic_plan: the epic, how the branches
    merge, one line per step in the epic's order, the branch ticket, follow-ups.
    An epic across repos (GH-40): each repo's integration PR, linked, and the
    one this body is (here, a repo) marked."""
    epic, branch = plan["epic"], plan["branch"]
    rows = [r for r in plan["rows"] if not r["stray"]]
    steps = [r for r in rows if not r["is_branch_ticket"]]
    if cross_repo(plan):
        name = full_ref(plan["tracker_repo"], issue_number(epic)) if plan["tracker"] == "github" and plan["tracker_repo"] else epic
        lines = [PLAN_START, "## Plan", "",
                 f"An integration branch of epic [{name}]({step_url(plan, epic)})" + (f": {plan['summary']}." if plan["summary"] else ".")
                 + " The epic's steps are in several repos: each step merges into its own repo's integration branch by its own PR; "
                 "each integration branch merges to `main` when the epic is ready.", "", "Integration PRs:", ""]
        for o in plan["repos"]:
            what = (f"[#{o['pr']['number']}]({o['pr']['url']}) {o['pr']['state']}" if o["pr"]
                    else "no PR yet" if o["branch"] else "no integration branch yet")
            lines.append(f"- {o['repo']}" + (f" ({o['slug']})" if o["slug"] else "") + (f", `{o['branch']}`" if o["branch"] else "")
                         + f": {what}" + (" (this PR)" if o["repo"] == here else ""))
        lines += ["", "Steps:", ""]
    else:
        lines = [PLAN_START, "## Plan", "",
                 f"The integration branch of epic [{epic}]({step_url(plan, epic)})" + (f": {plan['summary']}." if plan["summary"] else ".")
                 + f" Each step merges into `{branch}` by its own PR; `{branch}` merges to `main` when the epic is ready.", ""]
    lines += [plan_step_line(r, plan) for r in steps] or [NO_STEPS[plan["tracker"]]]
    lines += ["", f"{plan['done']} of {plan['steps']} steps done."]
    for r in rows:
        if r["is_branch_ticket"]:
            lines.append(f"This branch's own ticket: [{r['key']}]({step_url(plan, r['key'])}) {r['summary']} ({r['status']}), "
                         "open until this PR merges.")
    follow = [r for r in plan["rows"] if r["stray"] and r["pr"]]
    if follow:
        lines += ["", "Follow-ups (quick changes cut from the branch): "
                  + ", ".join(f"{r['worktrees'][0]['folder']} #{r['pr']['number']} {r['pr']['state']}" for r in follow) + "."]
    return "\n".join(lines + [PLAN_END])


def with_plan(body: str, section: str) -> str:
    """body with its Plan section replaced, or added: before a closing
    "Generated with Claude Code" line when the body ends with one, else at the end."""
    if PLAN_RE.search(body):
        return PLAN_RE.sub(lambda _: section, body, count=1)
    lines = body.rstrip().splitlines()
    if lines and "Generated with [Claude Code]" in lines[-1]:
        head = "\n".join(lines[:-1]).rstrip()
        return (head + "\n\n" if head else "") + section + "\n\n" + lines[-1] + "\n"
    return (body.rstrip() + "\n\n" if body.strip() else "") + section + "\n"


def epic_sync_pr(epic: str, repo_opt: str | None, plan: dict | None = None) -> None:
    """grove epic <EPIC> --sync-pr: the integration PR's body gets a ## Plan
    section (plan_section), replaced on every run, the rest of the body left as
    it is: GitHub shows the plan and the merge order without a chat."""
    plan = plan or epic_plan(epic, repo_opt)
    branch = plan["branch"]
    if not branch:
        raise Fail(f"No integration branch is recorded for {epic}: grove epic {epic} --link <branch>.")
    if not plan["jira"]:
        raise Fail(f"the Plan is {epic}'s children, and {TRACKER_NAMES[plan['tracker']]} was not read ({plan['jira_why']}).")
    if cross_repo(plan):
        return sync_prs_across(epic, plan)
    pr = plan["pr"]
    if not pr:
        why = f" ({plan['pr_why']})" if plan["pr_why"] else ""
        raise Fail(f"{branch} has no PR yet{why}: the Plan lives in the integration PR's body (the epic tab opens it, as a draft).")
    n = pr["number"]
    if pr["gh_state"] != "OPEN":
        raise Fail(f"#{n} is {pr['state']}: its body is left as it is.")
    base = ticket_base(plan["repo"])
    d, why = gh_json(["pr", "view", str(n), *pr_repo_args(plan["repo"]), "--json", "body"], cwd=base)
    if d is None:
        raise Fail(f"cannot read #{n}'s body ({why}).")
    body = d.get("body") or ""
    new = with_plan(body, plan_section(plan))
    if new.strip() == body.strip():
        print(f"  #{n}'s Plan is current")
        return
    code, out = gh_run(["pr", "edit", str(n), *pr_repo_args(plan["repo"]), "--body-file", "-"], cwd=base, input=new)
    if code:
        raise Fail(f"gh pr edit #{n} failed: {last_line(out) or f'gh exit {code}'}")
    print(f"  #{n}'s Plan updated: {plan['done']} of {plan['steps']} steps done, {pr['url']}")


def sync_prs_across(epic: str, plan: dict) -> None:
    """--sync-pr for an epic across repos (GH-40): every repo's open
    integration PR gets the Plan, each marked as itself; a repo with no PR, or
    one merged or closed, is said and left. Refused when no repo has an open one."""
    done_any = False
    for o in plan["repos"]:
        pr = o["pr"]
        if not o["branch"]:
            dim(f"  {o['repo']}: no integration branch for {epic}, so no PR to write the Plan in.")
            continue
        if not pr:
            dim(f"  {o['repo']}: {o['branch']} has no PR yet" + (f" ({o['pr_why']})" if o["pr_why"] else "")
                + ": its Plan is written once there is one.")
            continue
        n = pr["number"]
        if pr["gh_state"] != "OPEN":
            dim(f"  {o['repo']}: #{n} is {pr['state']}: its body is left as it is.")
            continue
        base = ticket_base(o["repo"])
        d, why = gh_json(["pr", "view", str(n), *pr_repo_args(o["repo"]), "--json", "body"], cwd=base)
        if d is None:
            warn(f"{o['repo']}: cannot read #{n}'s body ({why}).")
            continue
        done_any = True
        body = d.get("body") or ""
        new = with_plan(body, plan_section(plan, o["repo"]))
        if new.strip() == body.strip():
            print(f"  {o['repo']}: #{n}'s Plan is current")
            continue
        code, out = gh_run(["pr", "edit", str(n), *pr_repo_args(o["repo"]), "--body-file", "-"], cwd=base, input=new)
        if code:
            warn(f"{o['repo']}: gh pr edit #{n} failed: {last_line(out) or f'gh exit {code}'}")
            continue
        print(f"  {o['repo']}: #{n}'s Plan updated: {plan['done']} of {plan['steps']} steps done, {pr['url']}")
    if not done_any:
        raise Fail(f"No repo of {epic} has an open integration PR whose body grove could read: "
                   "the Plan lives in those PRs' bodies (each epic tab opens its PR, as a draft).")


def tui_module(cmd: str):
    """grove_tui.py, imported here only (it needs textual), so every other
    command works without it."""
    try:
        import grove_tui
    except ImportError as e:
        if e.name not in ("textual", "rich"):
            raise
        raise Fail(f"grove {cmd} needs {e.name}, which this grove install does not have yet: reinstall it, "
                   f'uv tool install --editable --reinstall "{ENGINE_HOME}"') from None
    return grove_tui


def grove_module():
    """This module, as grove_tui takes it (run(grove, ...), Board(grove, ...)):
    itself, or, loaded under another name as the tests load it, a view of its globals."""
    import types
    return sys.modules.get(__name__) or types.SimpleNamespace(**globals())


CLASSIC_HELP = "the board as it was before the short footer: its footer, keys and screens, unchanged (what it is without the simpleTui flag)"
SIMPLE_HELP = "the short footer and space menu, whatever the simpleTui flag says"


def tui_classic(a) -> bool:
    """--classic and --simple force the old or new TUI; otherwise the simpleTui flag decides (off: as in 1.1)."""
    if getattr(a, "classic", False):
        return True
    if getattr(a, "simple", False):
        return False
    return not flag_on("simpleTui")


def cmd_tui(a) -> None:
    """grove tui: the board, live, full screen (grove_tui.py)."""
    flags_announce()
    tui_module("tui").run(grove_module(), a.repo, classic=tui_classic(a))


MODEL_ALIASES = ("opus", "sonnet", "haiku", "fable")  # claude --model's aliases for the latest of each


def cmd_model(a) -> None:
    """grove model: the default model grove starts each claude with (config.json's
    "model") and the model each open worktree's claude runs, from its session's
    transcript. --default <model>|none sets the default. <model> [[<repo>]
    <folder>] switches the claude in that worktree (/model, typed into it while
    it is idle), or opens its workspace with one on that model."""
    if a.default is not None:
        value = a.default.strip()
        if not value:
            raise Fail(f"grove model --default <model>|none: {models_accepted()}, or none.")
        save_config_value("model", None if value.lower() == "none" else value)
        if value.lower() == "none":
            ok(f"{CONFIG_PATH}: no \"model\": an agent grove starts gets {own_default_model()}.")
        else:
            ok(f"{CONFIG_PATH}: \"model\": {json.dumps(value)}. Every {default_agent()} grove starts from now on starts on {value}; open ones keep theirs.")
        return
    if a.model is None:
        show_models()
        return
    model = a.model.strip()
    repo, target = worktree_args(a.repo, a.target, "model")
    path = find_worktree(repo, target)
    if not herdr_bin():
        raise Fail("grove model switches a claude through herdr: run it in a herdr pane (or /model in that claude).")
    scan = herdr_scan(repo, path)
    if scan is None:
        raise Fail(f"herdr could not say what runs in {path}.")
    spaces, panes = scan
    claudes = [p for p in task_panes(panes, path) if p.get("agent") in AGENTS]
    if not claudes:
        if spaces:
            raise Fail(f"No agent in {path}'s herdr workspace {spaces[0]['workspace_id']}: close it (grove close {repo} {path.name}), "
                       f"then grove model {model} {repo} {path.name} opens one on {model}.")
        if not herdr_open(repo, path, "1/1", focus=True, model=model):
            raise Fail(f"herdr would not open a workspace for {path}.")
        return
    claudes.sort(key=lambda p: AGENT_RANK.index(p["status"]) if p["status"] in AGENT_RANK else len(AGENT_RANK))
    pane = claudes[-1]  # the one that least needs you: an idle one if there is one
    if pane["status"] not in ("idle", "done"):
        raise Fail(f"The {pane['agent']} in {pane['workspace'] or pane['pane_id']} is {pane['status']}: "
                   + ("let it finish" if pane["status"] == "working" else "answer its prompt") + f", then grove model {model} again.")
    switch = AGENTS[pane["agent"]]["switch"]
    if switch is None:
        raise Fail(f"{agent_name_of(pane['agent'])} takes no model by name in a running session: pick it there ({AGENTS[pane['agent']]['picker']}), "
                   f"or close its workspace (grove close {repo} {path.name}) and grove open {repo} {path.name} --model {model}.")
    herdr("pane", "send-text", pane["pane_id"], switch.format(model=model))
    herdr("pane", "send-keys", pane["pane_id"], "Enter")
    ok(f"{switch.format(model=model)} typed into the {pane['agent']} in {pane['workspace'] or pane['pane_id']} ({path.name}). "
       f"{agent_name_of(pane['agent'])} saves a /model choice as its own default; the agents grove starts get config.json's \"model\" instead.")


def pane_mode(path: Path, pane: dict, sessions=None) -> dict:
    """The permission mode of the agent in pane: {"mode": a grove mode, or
    Claude Code's own name for one grove has none for (plan), or None when
    unknown, "native": the agent's own name, "from": "transcript" (a claude's,
    newer than grove's record) or "grove" (what grove last set) or None}."""
    rec = mode_record(path)
    mode = recorded_mode(path)
    out = {"mode": mode, "native": native_mode(pane["agent"], mode)[0] if mode and pane["agent"] in NATIVE_MODES else None,
           "from": "grove" if mode else None}
    if pane["agent"] == "claude" and pane.get("session") and sessions is not None:
        found = sessions.mode(pane["session"])
        if found:
            native, stamp = found
            try:
                newer = not (rec and rec.is_file()) or stamp >= rec.stat().st_mtime
            except OSError:
                newer = True
            if newer:
                out = {"mode": CLAUDE_MODES.get(native, native), "native": native, "from": "transcript"}
    return out


def tree_modes(repo: str, path: Path, spaces: list[dict] | None, panes: list[dict] | None, sessions=None) -> list[dict]:
    """Each agent running in the worktree with its permission mode (pane_mode),
    most needs-you first: [{"agent": "claude", "pane": ..., "mode": "auto", ...}]."""
    if panes is None:
        return []
    own = [w for w in spaces or [] if w.get("label") == herdr_label(repo, path.name)]
    ps = sorted((q for q in task_panes(panes_in(panes, path, own), path) if q["agent"]),
                key=lambda q: AGENT_RANK.index(q["status"]) if q["status"] in AGENT_RANK else len(AGENT_RANK))
    return [{"agent": q["agent"], "pane": q["pane_id"], **pane_mode(path, q, sessions)} for q in ps]


def cmd_mode(a) -> None:
    """grove mode [[<repo>] <folder>] [<mode>]: with a mode, switch the
    worktree's agent to it (a claude by Shift+Tab, read back from its footer;
    another agent, or a claude into full, by /exit and a start again in its
    pane, continuing its session, idle only), or open its workspace with one in
    it; with none, every open worktree's agents and their modes."""
    args = [x for x in (a.repo, a.target, a.mode) if x is not None]
    mode = None
    if args and args[-1].lower() in MODES:
        mode = args.pop().lower()
    elif args and args[0].lower() in MODES:  # the mode first, as grove model takes it
        mode = args.pop(0).lower()
    if len(args) > 2:
        raise Fail(f"grove mode [[<repo>] <folder>] [<mode>]: a mode is one of {', '.join(MODES)}, not {args[-1]}.")
    if mode is None:
        show_modes(*(args + [None, None])[:2])
        return
    repo, target = worktree_args(args[0] if args else None, args[1] if len(args) > 1 else None, "mode")
    path = find_worktree(repo, target)
    if not herdr_bin():
        raise Fail("grove mode switches an agent through herdr: run it in a herdr pane (or Shift+Tab in that claude).")
    scan = herdr_scan(repo, path)
    if scan is None:
        raise Fail(f"herdr could not say what runs in {path}.")
    spaces, panes = scan
    agents = [p for p in task_panes(panes, path) if p.get("agent") in AGENTS]
    if not agents:
        if spaces:
            raise Fail(f"No agent in {path}'s herdr workspace {spaces[0]['workspace_id']}: close it (grove close {repo} {path.name}), "
                       f"then grove mode {repo} {path.name} {mode} opens one in {mode}.")
        if not herdr_open(repo, path, "1/1", focus=True, mode=mode):
            raise Fail(f"herdr would not open a workspace for {path}.")
        return
    agents.sort(key=lambda p: AGENT_RANK.index(p["status"]) if p["status"] in AGENT_RANK else len(AGENT_RANK))
    pane = agents[-1]  # the one that least needs you: an idle one if there is one
    kind, where = pane["agent"], pane["workspace"] or pane["pane_id"]
    native, got = native_mode(kind, mode)
    if got != mode:
        note(f"  {agent_name_of(kind)} has no {mode} mode: {got}, the nearest safer one.")
    if kind == "claude" and pane["status"] != "blocked":
        if claude_cycle(pane["pane_id"], native):  # False: back in the mode it was in
            record_mode(path, got)
            ok(f"The claude in {where} ({path.name}) is in {got} ({claude_ask_mode() if native == 'default' else native}).")
            return
        if ON_WINDOWS:
            raise restart_refused(kind, where, repo, path.name, got)
        note(f"  {native} is not in this claude's Shift+Tab cycle (it was started without it): starting it again in {got}.")
    elif ON_WINDOWS and kind != "claude":  # before any key: the agent is left exactly as it is (a blocked claude can Shift+Tab once answered)
        raise restart_refused(kind, where, repo, path.name, got)
    if pane["status"] not in ("idle", "done"):
        raise Fail(f"The {kind} in {where} is {pane['status']}: "
                   + ("let it finish" if pane["status"] == "working" else "answer its prompt") + f", then grove mode {mode} again.")
    restart_agent(path, pane, got)
    record_mode(path, got)
    ok(f"The {kind} in {where} ({path.name}) started again in {got}, continuing its session.")


def show_modes(repo: str | None = None, target: str | None = None) -> None:
    """grove mode with no mode: each open worktree's agents with their permission modes (one worktree's with a folder)."""
    trees = board_trees(board_repos())
    if target is not None or repo is not None:
        r, t = worktree_args(repo, target, "mode")
        path = find_worktree(r, t)
        trees = [x for x in trees if x[1] == path]
    spaces, panes, why = herdr_state()
    if panes is None:
        dim(f"No agent state ({why}).")
        return
    sessions = tui_module("mode").Sessions(extra=claude_homes()[1:])
    rows = []
    for r, p, _ in trees:
        for m in tree_modes(r, p, spaces, panes, sessions):
            rows.append([r, p.name, m["agent"], m["mode"] or "-", m["native"] or "-",
                         {"transcript": "its transcript", "grove": "grove"}.get(m["from"], "-"),
                         policy_mode(r) or "-"])
    if rows:
        table(["REPO", "WORKTREE", "AGENT", "MODE", "ITS OWN", "FROM", "REPO DEFAULT"], rows)
        dim("MODE - is the agent's own default (grove set none). REPO DEFAULT is the policy's agentMode: "
            "grove policy <repo> --set agentMode=<mode>|none.")
    else:
        dim("No agent open in a worktree.")


def show_models() -> None:
    """grove model with no arguments: the default, and each open worktree's claudes with their models."""
    model = default_model()
    if model:
        print(f"New {default_agent()}s start on {model} (config.json's \"model\").")
    else:
        print(f"No default model in config.json: an agent grove starts gets {own_default_model()}. "
              "grove model --default <model> sets one.")
    trees = board_trees(board_repos())
    spaces, panes, why = herdr_state()
    if panes is None:
        dim(f"No agent state ({why}).")
        return
    tui = tui_module("model")
    sessions = tui.Sessions(extra=claude_homes()[1:])
    rows = []
    for r, p, _ in trees:
        own = [w for w in spaces or [] if w.get("label") == herdr_label(r, p.name)]
        for q in task_panes(panes_in(panes, p, own), p):
            if q.get("agent") not in AGENTS:
                continue
            found = sessions.read(q.get("session")) if q["agent"] == "claude" else None
            codex = (codex_model(p) or "?") if q["agent"] == "codex" else None
            rows.append([r, p.name, q["workspace"] or q["pane_id"], q["status"] if q["agent"] == "claude" else f"{q['agent']} {q['status']}",
                         found["id"] if found else "?" if q["agent"] == "claude" else codex or "-",
                         tui.tokens(found["context"]) if found and found["context"] else "-"])
    if rows:
        table(["REPO", "WORKTREE", "HERDR", "AGENT", "MODEL", "CONTEXT"], rows)
        dim("MODEL is the model of the claude's last reply, or a /model switch since, from its session's transcript (a codex's: its last turn's); "
            "? when it has none yet (- for another agent, whose transcript grove does not read).")
    else:
        dim("No claude open in a worktree.")


def cmd_holders(a) -> None:
    full = Path(os.path.realpath(a.path))
    rows = holders(full)
    if not rows:
        print(f"Nothing holds {full}.")
    else:
        show_holders(rows)


def table(headers: list[str], rows: list[list[str]], indent: str = "") -> None:
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    for row in [headers] + rows:
        print(indent + "  ".join(str(x).ljust(w) for x, w in zip(row, widths)).rstrip())


POLICY_VALUES = {"scope": ("work", "personal"), "defaultChange": ("ticket", "quick"), "directPush": ("true", "false"),
                 "protected": ("true", "false"), "autoReview": ("true", "false"), "autoReviewPost": ("true", "false"), "autoReviewTiers": ("true", "false"), "agentMode": (*MODES, "none")}


TICKETS_FOLDER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*(/[A-Za-z0-9_][A-Za-z0-9._-]*)*$")


def parse_tickets_folder(v: str) -> str | None:
    """A ticketsFolder value: a folder relative to the repo's root ("tickets",
    "docs/tickets"), or none (or empty) for no no-code tickets."""
    v = v.strip().strip("/")
    if v.lower() in ("", "none", "null"):
        return None
    if not TICKETS_FOLDER_RE.match(v):
        raise ValueError(f"'{v}' is not a folder inside the repo: letters, digits, '.', '_', '-' and '/', e.g. tickets")
    return v


def policy_fields(sets: list[str]) -> dict:
    """--set key=value ... as entry fields: a tracker as repos.json writes it,
    directPush, protected and autoReview bools, ticketsFolder a folder or None,
    agentMode a permission mode or None (none), commitRules rules or None."""
    out = {}
    for s in sets:
        k, sep, v = s.partition("=")
        if not sep or k not in POLICY_KEYS:
            raise Fail(f"--set {s}: give key=value, the key one of {', '.join(POLICY_KEYS)}.")
        if k == "autoReviewLightLines":
            if not v.strip().isdigit() or int(v) < 1:
                raise Fail(f"--set {s}: autoReviewLightLines is a whole number of lines, 1 or more.")
            out[k] = int(v)
        elif k == "maxHelpers":
            if v.strip().lower() in ("", "none", "null"):
                out[k] = None
            elif v.strip().isdigit():
                out[k] = int(v)
            else:
                raise Fail(f"--set {s}: maxHelpers is a whole number of helpers, 0 or more, or none.")
        elif k == "preFinish":
            out[k] = None if v.strip().lower() in ("", "none", "null") else v.strip()
        elif k == "briefProfile":
            out[k] = profiles_module().check_name(grove_module(), v, f"--set {s}", allow_none=True)
        elif k == "release":
            try:
                out[k] = sibling_module("grove_release").parse_policy_value(v)
            except ValueError as e:
                raise Fail(f"--set {s}: {e}.") from None
        elif k in ("tracker", "ticketsFolder", "commitRules"):
            try:
                out[k] = (parse_tracker(v) if k == "tracker" else parse_tickets_folder(v) if k == "ticketsFolder"
                          else parse_commit_rules(v))
            except ValueError as e:
                raise Fail(f"--set {s}: {e}.") from None
        elif (v := v.lower() if k == "agentMode" else v) not in POLICY_VALUES[k]:
            raise Fail(f"--set {s}: {k} is one of {', '.join(POLICY_VALUES[k])}.")
        else:
            out[k] = v == "true" if k in BOOL_KEYS else None if v == "none" else v
    return out


def toggle_here(items: list, name: str, legacy: bool, on: bool) -> None:
    """Work with a repo in this environment or not, in config.json's list: by
    its name being listed; an old full entry there (legacy) keeps its entry,
    off with "off": true, until grove policy --init-local moves it."""
    if legacy:
        e = next(x for x in items if isinstance(x, dict) and x.get("name", "").lower() == name.lower())
        e.pop("off", None)
        if not on:
            e["off"] = True
        return
    at = [i for i, x in enumerate(items) if isinstance(x, str) and x.lower() == name.lower()]
    if on and not at:
        items.append(name)
    if not on:
        for i in reversed(at):
            del items[i]


def edit_local_override(name: str, fields: dict, reset: bool = False) -> None:
    """repos.local.json's entry for a repos.json repo: fields set (a value the
    same as repos.json's drops out, being no override), or with reset the whole
    entry gone. An entry left with nothing to override goes too."""
    items = read_json(REPOS_LOCAL_PATH)["repos"] if REPOS_LOCAL_PATH.exists() else []
    committed = find_repo(name, committed_repos())
    at = next((i for i, x in enumerate(items) if isinstance(x, dict) and x.get("name", "").lower() == name.lower()), None)
    entry = {"name": committed["name"]} if at is None or reset else items[at]
    for k, v in fields.items():
        if policy({**committed, k: v})[k] == policy(committed)[k]:
            entry.pop(k, None)
        else:
            entry[k] = v
    keep = len(entry) > 1
    if at is None and keep:
        items.append(entry)
    elif at is not None:
        if keep:
            items[at] = entry
        else:
            del items[at]
    if at is None and not keep:
        print(f"  {committed['name']}: nothing to override; repos.json applies as committed")
        return
    save_repo_list(REPOS_LOCAL_PATH, items)
    ok(f"  saved {REPOS_LOCAL_PATH} (this environment only; repos.json is unchanged)"
       + ("" if keep else f": {committed['name']} is as repos.json has it"))


def save_own_policy(entry: dict, fields: dict) -> None:
    """A repo of your own with fields changed: its entry in repos.local.json
    rewritten; an old entry in config.json moves there, leaving its name."""
    new = {k: v for k, v in entry.items() if not k.startswith("_") and k != "off"}
    new.update(fields)
    save_own_entry(new)
    if entry.get("_local"):
        items = config_items() or []
        how = retire_config_entry(items, entry["name"])
        if how:
            save_repo_list(CONFIG_PATH, items)
            print(f"  {CONFIG_PATH}: {entry['name']}'s entry moved to {REPOS_LOCAL_PATH.name} ({how})")


def change_policy(a) -> None:
    """grove policy <repo> with --set, --reset, --share or --here. A repo of
    your own (in repos.local.json alone) has its entry there edited in place;
    an old entry in config.json moves there with the change. A repos.json repo
    is overridden for this environment in repos.local.json or, with --share,
    changed for everyone (a repos.json PR). --here on|off lists it in
    config.json or not."""
    entry = find_repo(a.repo)
    if not entry:
        raise Fail(f"{a.repo} is in neither {REPOS_LOCAL_PATH} nor {REPOS_PATH}. grove add-repo {a.repo} adds it.")
    name, home = entry["name"], entry_home(entry)
    fields = policy_fields(a.set or [])
    if fields:
        after = policy({**entry, **fields})
        if after["tracker"] == "none" and fields.get("defaultChange") == "ticket":
            raise Fail(f"{name} would have no tracker, so defaultChange ticket cannot apply.")
        if after["tracker"] == "none" and "tracker" in fields:
            fields["defaultChange"] = "quick"
    if fields.get("autoReviewTiers"):
        why = sibling_module("grove_review").record_warning(REVIEW_DIR / "shadow.jsonl", name)
        if why:
            warn(f"autoReviewTiers on for {name}, but {why}. Skipping and light review act on triage's decision: see grove review-record {name}.")
    if (a.share or a.reset) and home:
        raise Fail(f"{name} is your own repo: its policy is its entry in {home}, edited in place with --set. "
                   f"To share it with everyone: grove add-repo {name} --share.")
    if a.share and (a.reset or not fields):
        raise Fail("--share proposes --set's values for everyone (a repos.json PR): give --set, without --reset.")
    if a.here:
        items = config_items()
        if items is None:
            items = [r["name"] for r in known_repos()]
            note(f"  creating the repo list in {CONFIG_PATH}, with every known repo listed so they stay on")
        toggle_here(items, name, bool(entry.get("_local")), a.here == "on")
        save_repo_list(CONFIG_PATH, items)
        cloned = (repo_root(name) / "main" / ".git").exists()
        print(f"  {name}: {a.here} in this environment" + (
            "  (not cloned yet: grove add-repo clones it)" if a.here == "on" and not cloned else
            "  (its base clone stays where it is; nothing is deleted)" if a.here == "off" and cloned else ""))
    if home:
        if fields:
            save_own_policy(entry, fields)
        return
    if a.share:
        what = ", ".join(f"{k} {tracker_label(v) if k == 'tracker' else commit_rules_label(v) if k == 'commitRules' else (v or 'none') if k == 'briefProfile' else str(v).lower()}" for k, v in fields.items())

        def change(items: list[dict]) -> bool:
            e = find_repo(name, items)
            if not e:
                raise Fail(f"main's repos.json no longer lists {name}.")
            before = dict(e)
            e.update(fields)
            if e == before:
                print("  repos.json says that already; nothing to commit.")
                return False
            return True
        if submit_repos_change(f"quick-Policy-{name}", change, f"repos.json: {name} {what}",
                               f"Changes {name}'s policy in repos.json: {what}. Opened by grove policy --share."):
            print(f"  main keeps the old policy until the PR merges. Then: grove remove {pack_repo()} quick-Policy-{name}")
        return
    if fields or a.reset:
        edit_local_override(name, fields, a.reset)


def cmd_policy(a) -> None:
    if a.init_local:
        init_local_repos()
        print()
    if a.set or a.reset or a.share or a.here:
        if not a.repo:
            raise Fail("--set, --reset, --share and --here change one repo: grove policy <repo> --set key=value.")
        change_policy(a)
        print()
    repos = load_repos()
    if not repos:
        raise Fail(f"No repos here: neither {REPOS_LOCAL_PATH} nor {REPOS_PATH} lists one. "
                   f"grove policy --init-local writes {REPOS_LOCAL_PATH.name} from {REPOS_EXAMPLE_PATH.name}; grove add-repo adds one.")
    if a.repo:
        repos = [r for r in repos if r["name"].lower() == a.repo.lower()]
        if not repos:
            raise Fail(f"{a.repo} is in neither {REPOS_LOCAL_PATH} nor {REPOS_PATH}. grove add-repo {a.repo} adds it.")
    rows = [policy(r) for r in repos]
    modes = any(p["agentMode"] for p in rows)  # the column only once a repo sets one: the table as before otherwise
    pres = any(p["preFinish"] for p in rows)
    helps = any(p["maxHelpers"] is not None for p in rows)
    gp = profiles_module()
    bp_defaults = {r["name"]: gp.default_profile_for_repo(grove_module(), r["name"], strict=True)[0] for r in repos}
    bprofs = any(bp_defaults.values())
    cfg = identities_config()
    idents = {r["name"]: identity_for(r, cfg) for r in repos}
    rules = any(p["commitRules"] for p in rows)  # likewise
    posts = any(p["autoReviewPost"] for p in rows)  # likewise
    tiers = any(p["autoReviewTiers"] for p in rows)  # likewise
    head = ["REPO", "FROM", "SCOPE", "TRACKER", "DEFAULT", "DIRECTPUSH", "PROTECTED", "AUTOREVIEW", *(["AUTOREVIEWPOST"] if posts else []), *(["TIERS"] if tiers else []), "TICKETSFOLDER",
            *(["AGENTMODE"] if modes else []), *(["COMMITRULES"] if rules else []), *(["PREFINISH"] if pres else []), *(["MAXHELPERS"] if helps else []), *(["BRIEFPROFILE"] if bprofs else [])]
    body = [[p["repo"], p["from"], p["scope"], p["tracker"], p["defaultChange"], str(p["directPush"]).lower(),
             str(p["protected"]).lower(), str(p["autoReview"]).lower(), *([str(p["autoReviewPost"]).lower()] if posts else []),
             *([f"{str(p['autoReviewTiers']).lower()}/{p['autoReviewLightLines']}"] if tiers else []), p["ticketsFolder"] or "-",
             *([p["agentMode"] or "-"] if modes else []), *([commit_rules_label(p["commitRules"])] if rules else []), *([p["preFinish"] or "-"] if pres else []),
             *(["-" if p["maxHelpers"] is None else str(p["maxHelpers"])] if helps else []),
             *([bp_defaults[p["repo"]] or "-"] if bprofs else [])] for p in rows]
    if cfg:  # identities configured: the email each repo's commits carry, and where it comes from
        head.append("IDENTITY")
        for p, row in zip(rows, body):
            i = idents[p["repo"]]
            row.append(f"{i['email']} ({i['from']})" if i else "-")
    acfg = accounts_config()
    if acfg:  # accounts configured: the account each repo's agents run on, and where it comes from
        head.append("ACCOUNT")
        for p, row, r in zip(rows, body, repos):
            ac = account_for(r, acfg)
            row.append(f"{ac['name']} ({ac['from']})" + (f" via {Path(ac['command'][0]).name}" if ac.get("command") else ""))
    table(head, body)
    over = [r for r in repos if r.get("_overrides")]
    if over:
        print()
        note(f"Overridden in {REPOS_LOCAL_PATH} (this environment only):")
        for r in over:
            print(f"  {r['name']}: " + "; ".join(override_notes(r)))
    forks = [(r["name"], *pr_home(r["name"])) for r in repos]
    forks = [(n, slug, remote) for n, slug, remote in forks if remote != "origin" or slug.lower() != repo_slug(n).lower()]
    if forks:
        print()
        note("PRs not on the repo's URL (worked through a fork): /finish-ticket and /epic push there and pass gh -R:")
        for n, slug, remote in forks:
            print(f"  {n}: PRs on {slug}, pushed through remote {remote}" + (f" (the URL is {repo_slug(n)})" if repo_slug(n) else ""))
    if any((entry_tracker(r) or {}).get("type") == "jira" for r in repos):
        print()
        show_jira()
    gp.show_policy_brief_profiles(grove_module(), repos)
    print()
    show_worktree_setup(repos)


def account_rows() -> list[list[str]]:
    """[account, agent, isolation, signed in, repos(, command)] per account in config.json: the command (its
    program's name, never its arguments) as a last column only when an account has one."""
    cfg = accounts_config()
    repos = load_repos()
    rows = []
    with_command = any(a.get("command") for a in cfg["accounts"].values())
    for name, a in cfg["accounts"].items():
        acct = {"name": name, **a}
        iso = account_isolation(acct)
        signed = "-" if iso is None or acct.get("command") else "yes" if account_signed_in(acct)[0] else "no"
        mine = [r["name"] for r in repos if (account_for(r, cfg) or {}).get("name") == name]
        rows.append([name, a.get("agent") or default_agent(), iso or "none", signed, ", ".join(mine) or "-",
                     *([Path(a["command"][0]).name if a.get("command") else "-"] if with_command else [])])
    return rows


def account_folders(cfg: dict) -> list[dict]:
    """[{"name", "agent", "state"}] per account in cfg (accounts_config): state is the folder its agent
    keeps its own state in, None when that is the person's own."""
    out = []
    for name, a in (cfg.get("accounts") or {}).items():
        acct = {"name": name, **a}
        kind = a.get("agent") or ISOLATIONS.get(account_isolation(acct)) or default_agent()
        folder = account_state_dir(acct, kind)
        out.append({"name": name, "agent": kind, "state": str(folder) if folder else None})
    return out


def cmd_account(a) -> None:
    """grove account [login <account>]: the accounts in config.json, which repos use each and
    whether each is signed in; login signs one in, inside its own isolation.
    --json prints each account's agent and own state folder, for the bridge."""
    cfg = accounts_config()
    if a.json:
        if a.action == "login":
            raise Fail("grove account --json only lists: leave --json out to sign in.")
        print(json.dumps({"accounts": account_folders(cfg)}))
        return
    if not cfg:
        raise Fail(f'{CONFIG_PATH} has no "accounts": every agent grove starts uses the one account its agent CLI is signed in to.')
    if not a.action or a.action == "list":
        rows = account_rows()
        table(["ACCOUNT", "AGENT", "ISOLATION", "SIGNED IN", "REPOS", *(["COMMAND"] if rows and len(rows[0]) > 5 else [])], rows)
        return
    if not a.name:
        raise Fail("grove account login <account>: which account to sign in.")
    if a.name not in cfg["accounts"] and a.name != "default":
        raise Fail(f"No account \"{a.name}\" in {CONFIG_PATH} ({', '.join(cfg['accounts']) or 'none'}).")
    acct = {"name": a.name, **cfg["accounts"].get(a.name, {})}
    iso = account_isolation(acct)
    kind = acct.get("agent") or ISOLATIONS.get(iso) or default_agent()
    if acct.get("command"):
        raise Fail(f"Account {a.name} runs its agent through a command, {Path(acct['command'][0]).name}, which signs in itself: grove has no sign-in of it to run.")
    if iso is None or iso == "env":
        raise Fail(f"Account {a.name} has no sign-in of its own to run: " + ("its environment comes from grove secret." if iso == "env"
                   else f"it uses the one {agent_name_of(kind)} is signed in to."))
    refusal = isolation_refusal(acct, kind)
    if refusal:
        raise Fail(f"Account {a.name}: {refusal}.")
    login = acct.get("login", LOGIN_ARGS.get(kind, []))
    if iso == "claude-config":
        link_shared_claude(acct)
        if not shutil.which("claude"):
            raise Fail("claude is not installed (not on PATH).")
        argv, env = ["claude", *login], {**os.environ, "CLAUDE_CONFIG_DIR": str(account_claude_dir(acct))}
    else:
        agy_shim(acct)  # makes the state folder and the mount point
        argv = bwrap_argv(acct, [real_program("agy") or "agy", *login])
        env = dict(os.environ)
    step(f"sign in account {a.name}: {agent_name_of(kind)} in its own " + ("config folder" if iso == "claude-config" else "isolation"))
    code = subprocess.run(argv, env=env).returncode
    if code:
        raise Fail(f"The sign-in for account {a.name} exited {code}.")
    signed, todo = account_signed_in(acct)
    (ok if signed else warn)(f"Account {a.name}: " + ("signed in." if signed else f"still not signed in ({todo})."))


def show_jira() -> None:
    """The pack's Jira, for grove policy: what the skills read to reach it (the
    site, the cloudId, the MCP's tool prefix) and the status of each role."""
    d = jira_details()
    step(f"Jira (the pack's {PACK_JSON}, \"jira\"" + (", the site from JIRA_SITE" if os.environ.get("JIRA_SITE") else "") + ")")
    print(f"  site     {d['site'] or 'none (grove makes no Jira calls; keys have no links)'}")
    print(f"  cloudId  {d['cloudId'] or 'none (the MCP finds it: getAccessibleAtlassianResources)'}")
    print(f"  MCP      {d['mcp'] + '*' if d['mcp'] else 'none named (the Jira MCP tools this session has)'}")
    print("  statuses " + ", ".join(f'{role} "{name}"' for role, name in d["statuses"].items()))


def show_worktree_setup(repos: list[dict]) -> None:
    """Each repo's worktree setup, one row per setting, and the layer it came from."""
    name, prof, _ = load_profile()
    layers = setup_layers()
    step(f"Worktree setup: built-in, then {f'profile {name} ({prof})' if name else 'no profile'}, then {CONFIG_PATH}'s \"worktree\" section")
    known = {r["name"].lower() for r in repos}
    for where, by_repo in layers[1:]:
        for n in by_repo:
            if n not in known and n != "*":
                warn_once(f"{where} sets up {n}, which is not a repo here, so it applies to nothing.")

    def show(k, v) -> str:
        if isinstance(v, bool):
            return str(v).lower()
        if isinstance(v, list):
            return ", ".join(v) or "-"
        return v

    rows = []
    for r in repos:
        setup = worktree_setup(r["name"], layers)
        for i, k in enumerate(SETUP_DEFAULTS):
            v, where = setup[k]
            rows.append([r["name"] if i == 0 else "", k, show(k, v), where])
    table(["REPO", "SETTING", "VALUE", "FROM"], rows)


def init_local_repos() -> None:
    """Bring repos.local.json up to date as this environment's repo list, and
    say what changed: written from repos.example.json if there is none; an
    entry of a repo repos.json does not list gets the keys it lacks that
    repos.json used to give it (repos.example.json's); config.json's old full
    entries move into it, leaving their names in config.json's list (an "off"
    one leaves nothing, so it stays off). Run again, it changes nothing."""
    committed = committed_repos()
    shared = {r["name"].lower() for r in committed}
    changed = False
    if not REPOS_LOCAL_PATH.exists():
        changed = bool(seed_local_repos(committed))
        if not changed:
            save_repo_list(REPOS_LOCAL_PATH, [])
            ok(f"Wrote {REPOS_LOCAL_PATH} with no repos ({REPOS_EXAMPLE_PATH.name} has none that repos.json does not list): "
               f"grove add-repo adds one.")
            changed = True
    items = read_json(REPOS_LOCAL_PATH)["repos"]
    example = {r["name"].lower(): r for r in example_repos()}
    fill = False
    for i, x in enumerate(items):
        if not isinstance(x, dict) or not x.get("name") or x["name"].lower() in shared:
            continue
        ex = example.get(x["name"].lower())
        gaps = example_gaps(x, ex)
        if gaps:
            # The example's key order, then any keys of the entry's own.
            items[i] = {**{k: x.get(k, gaps.get(k)) for k in ex if k in x or k in gaps}, **x}
            print(f"  {x['name']}: filled in {repo_line(gaps)[2:-2]} from {REPOS_EXAMPLE_PATH.name}")
            fill = True
    config = config_items()
    moved = False
    names = shared | {x["name"].lower() for x in items if isinstance(x, dict) and x.get("name")}
    for x in [x for x in config or [] if isinstance(x, dict) and x.get("name")]:
        if x["name"].lower() in names:
            how = retire_config_entry(config, x["name"])
            print(f"  {x['name']}: {CONFIG_PATH.name}'s entry dropped, as {REPOS_LOCAL_PATH.name} or repos.json has it ({how})")
        else:
            entry = {k: v for k, v in x.items() if k != "off"}
            items.append(entry)
            names.add(x["name"].lower())
            how = retire_config_entry(config, x["name"])
            print(f"  {x['name']}: moved from {CONFIG_PATH.name} to {REPOS_LOCAL_PATH.name} ({how}): {repo_line(entry)}")
        moved = True
    if fill or moved:
        save_repo_list(REPOS_LOCAL_PATH, items)
        ok(f"Saved {REPOS_LOCAL_PATH}.")
    if moved:
        save_repo_list(CONFIG_PATH, config)
        ok(f"Saved {CONFIG_PATH}: its \"repos\" list names the repos worked with here.")
    if not (changed or fill or moved):
        ok(f"{REPOS_LOCAL_PATH} is up to date: nothing to fill in, nothing in {CONFIG_PATH.name} to move.")


# --- setup --------------------------------------------------------------------
# Moves this repo's files between the repo and their live locations, applies the
# global git config, and clones the repos this machine works with. The commands
# above are not copied anywhere: the grove command is an editable install of the
# base clone of grove's repo, so pulling main updates it.

# install backs up a live file only when it has edits that no committed version
# has: into one set per run under BACKUP_ROOT, never beside the file. It keeps
# the BACKUP_KEEP newest sets.
BACKUP_ROOT = Path.home() / ".grove" / "backups"
BACKUP_KEEP = 5
BACKUP_SET_RE = re.compile(r"^\d{8}-\d{6}(-\d+)?$")


SKILLS = ("start-ticket", "finish-ticket", "remove", "epic", "start-review", "review-pr",
          "remove-ticket", "remove-review")  # the last two: older names of remove
CLAUDE_SKILLS = Path.home() / ".claude" / "skills"


def managed_files() -> list[tuple[str, Path]]:
    """(repo path, machine path): each a straight copy, the same on every OS."""
    skills = [(f"claude/skills/{s}/SKILL.md", CLAUDE_SKILLS / s / "SKILL.md") for s in SKILLS]
    return [("dev/CLAUDE.md", DEV_ROOT / "CLAUDE.md"),
            ("desk/CLAUDE.md", DESK_ROOT / "CLAUDE.md"),
            ("dev/.gitignore_global", DEV_ROOT / ".gitignore_global")] + skills


def git_config_wanted() -> list[tuple[str, str]]:
    # core.longpaths: read by Git for Windows (paths over 260 characters), ignored
    # by every other git, so set everywhere.
    # core.autocrlf is the one value that differs by OS, on purpose: true on
    # Windows, input elsewhere. No single value is safe on both. true gives a
    # Linux checkout CRLF files, which breaks its shell scripts. On Windows,
    # false would commit CRLF and show every touched file as rewritten, and
    # input would turn the working files of every existing checkout of a repo
    # without a .gitattributes to LF as git rewrites them (one large repo had
    # none: some 3,000 files are LF in git and CRLF on disk). Once every repo
    # has a .gitattributes ("* text=auto"), this setting can go.
    # submodule.recurse: git pull (and checkout, switch) also moves a repo's
    # submodules to the commits it pins, so pulling a pack's base clone
    # updates the engine it holds as its grove/ submodule.
    # user.name / user.email are personal: only checked, never set.
    return [("init.defaultBranch", "main"), ("core.excludesFile", str(DEV_ROOT / ".gitignore_global")),
            ("core.autocrlf", "true" if os.name == "nt" else "input"), ("core.longpaths", "true"),
            ("pull.ff", "only"), ("fetch.prune", "true"), ("push.autoSetupRemote", "true"),
            ("submodule.recurse", "true")]


def _read_text(p: Path) -> str:
    return p.read_text(encoding="utf-8").replace("\r", "")


def assemble(parts: list[str]) -> str:
    """A file as install wrote it from these repo paths' contents: one is a
    copy; two were a platform part and the shared part (FORMER_SRCS)."""
    if len(parts) == 1:
        return parts[0]
    return parts[0].rstrip() + "\n\n" + FORMER_MARKER + "\n\n" + parts[1].rstrip() + "\n"


# A managed file may be assembled from parts: a line that is exactly an include
# marker, <!-- grove: include <path> -->, is replaced by the text of that file
# in the pack, so the installed file has no marker and reads as one file. The
# engine's dev/CLAUDE.md pulls in the pack's conventions this way
# (dev/conventions.md), kept apart from the practice: the managed file is the
# engine's (ENGINE_DIR), the part the pack's (PACK_DIR). Before the split they
# are one folder. One level: a part's own markers are not expanded. It is not
# Claude Code's @import (README, Changing the setup).
INCLUDE_RE = re.compile(r"^<!-- grove: include (\S+) -->$")


def includes(text: str) -> list[str]:
    """The repo paths text's include markers name, in order."""
    return [m.group(1) for ln in text.split("\n") if (m := INCLUDE_RE.match(ln))]


def expand(text: str, read) -> str:
    """text with each include marker line replaced by read(path), the part's
    text (a final newline added if it has none). read returns None for a part
    that does not exist: KeyError."""
    out = []
    for line in text.splitlines(keepends=True):
        m = INCLUDE_RE.match(line.rstrip("\n"))
        if not m:
            out.append(line)
            continue
        part = read(m.group(1))
        if part is None:
            raise KeyError(m.group(1))
        out.append(part if not part or part.endswith("\n") else part + "\n")
    return "".join(out)


def pack_part(rel: str) -> str | None:
    """An included part's text, from the pack; None when the pack has none."""
    return _read_text(PACK_DIR / rel) if (PACK_DIR / rel).is_file() else None


def repo_content(src: str) -> str:
    """The managed file as install writes it: the engine's src with its includes expanded from the pack."""
    text = _read_text(ENGINE_DIR / src)
    try:
        return expand(text, pack_part)
    except KeyError as e:
        raise Fail(f"{src} includes {e.args[0]}, which is not in the pack, {PACK_DIR}. Add it there (the engine's"
                   f" examples/pack has one to start from), or restore it.")


_committed: dict[str, set[str]] = {}


def git_commits(repo: Path, paths: list[str]) -> list[str]:
    """Every commit in repo's history (HEAD, branches, remotes, tags) that touched
    one of paths (relative to repo, which may be a folder inside its checkout)."""
    return git_out("log", "--format=%H", "HEAD", "--branches", "--remotes", "--tags", "--", *paths, cwd=repo).split()


def git_blobs(repo: Path, specs: list[tuple[str, str]]) -> list[str | None]:
    """The text of each (commit, path) in repo, None where that commit has no
    such file: in one git process. A path is relative to repo."""
    if not specs:
        return []
    spec = "".join(f"{c}:./{p}\n" for c, p in specs).encode()
    out = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"], input=spec,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    i, blobs = 0, []
    while i < len(out) and len(blobs) < len(specs):  # "<sha> blob <size>\n<content>\n", or "<spec> missing\n"
        nl = out.index(b"\n", i)
        head = out[i:nl].split()
        if len(head) == 3 and head[1] == b"blob":
            size = int(head[2])
            blobs.append(out[nl + 1:nl + 1 + size].decode("utf-8", "replace").replace("\r", ""))
            i = nl + 1 + size + 1
        else:
            blobs.append(None)
            i = nl + 1
    return blobs + [None] * (len(specs) - len(blobs))


def committed_versions(src: str) -> set[str]:
    """Every content the managed file has had (HEAD, branches, remotes, tags).
    In the engine's history: at each commit that touched the file or a part any
    version of it includes, the file with its includes expanded from that same
    commit (before the split the parts were the engine repo's too), else from
    the pack as it is now. When the pack is a repo of its own: today's file
    with each committed version of one of its parts in the pack's history."""
    if src in _committed:
        return _committed[src]
    found: set[str] = set()
    template = _read_text(ENGINE_DIR / src) if (ENGINE_DIR / src).is_file() else None
    now = includes(template) if template is not None else []
    # The parts any version of src has included, so a commit that touched only one is seen.
    srcs = [b for b in git_blobs(ENGINE_DIR, [(c, src) for c in git_commits(ENGINE_DIR, [src])]) if b is not None]
    names = sorted(set(now).union(*(includes(b) for b in srcs)))
    for paths in [[src, *names]]:
        commits = git_commits(ENGINE_DIR, paths)
        blobs = git_blobs(ENGINE_DIR, [(c, p) for c in commits for p in paths])
        for n in range(0, len(blobs), len(paths)):
            got = blobs[n:n + len(paths)]
            if got[0] is not None:
                at = dict(zip(paths, got))
                try:
                    found.add(expand(got[0], lambda p, at=at: at[p] if at.get(p) is not None else pack_part(p)))
                except KeyError:  # an include of a part in neither that commit nor the pack
                    pass
    if template is not None and now and os.path.realpath(PACK_DIR) != os.path.realpath(ENGINE_DIR):
        current = {p: pack_part(p) for p in now}
        for p in now:
            for v in git_blobs(PACK_DIR, [(c, p) for c in git_commits(PACK_DIR, [p])]):
                if v is not None:
                    try:
                        found.add(expand(template, {**current, p: v}.get))
                    except KeyError:
                        pass
    _committed[src] = found
    return found


def file_state(src: str, dst: Path) -> str:
    """same; outdated: the live file is a version from the repo's history, so
    install replaces it with nothing to back up; edited: the live file has
    edits no committed version has, so install backs it up first and capture
    would keep them; or missing in repo / on machine / everywhere."""
    se, de = (ENGINE_DIR / src).is_file(), dst.is_file()
    if not se and not de:
        return "missing everywhere"
    if not se:
        return "missing in repo"
    if not de:
        return "missing on machine"
    # Content, not bytes: a Windows checkout has CRLF while the live copy may be LF.
    live = _read_text(dst)
    if repo_content(src) == live:
        return "same"
    return "outdated" if live in committed_versions(src) else "edited"


def backup_relpath(dst: Path) -> Path:
    """Where a live file goes inside a backup set: dev/..., desk/..., home/...,
    or its absolute path without the drive or root."""
    full = dst.resolve()
    for base, label in ((DEV_ROOT, "dev"), (DESK_ROOT, "desk"), (Path.home(), "home")):
        try:
            return Path(label) / full.relative_to(base.resolve())
        except ValueError:
            pass
    return Path(*full.parts[1:])


def new_backup_set() -> Path:
    """A folder name for this run's backups; created only when one is made."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    d, n = BACKUP_ROOT / stamp, 1
    while d.exists():
        d, n = BACKUP_ROOT / f"{stamp}-{n}", n + 1
    return d


def prune_backups() -> None:
    """Remove all but the BACKUP_KEEP newest backup sets under BACKUP_ROOT."""
    if not BACKUP_ROOT.is_dir():
        return
    sets = sorted((d for d in BACKUP_ROOT.iterdir()
                   if d.is_dir() and BACKUP_SET_RE.match(d.name)),
                  key=lambda d: [int(x) for x in d.name.split("-")])
    for d in sets[:-BACKUP_KEEP]:
        shutil.rmtree(d, ignore_errors=True)
        print(f"  pruned     {d}")


def install_file(src: str, dst: Path, backup_set: Path | None = None) -> None:
    """Write the repo's content to dst; with backup_set, copy the live file
    into that set first."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if backup_set and dst.exists():
        bak = backup_set / backup_relpath(dst)
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst, bak)
        print(f"  backed up  {bak}")
    dst.write_bytes(repo_content(src).encode("utf-8"))


class Unplaceable(Exception):
    """A live edit capture cannot assign to one file of an assembled one."""


def _boundary(a: list[str], live: list[str], a2l: dict[int, int], b: int) -> int:
    """Where assembled line b, the first line of a part or the line after it,
    falls in live, the edited lines; a2l maps the unchanged assembled lines to
    live. Unchanged text decides; around an edit, a line goes with the
    paragraph it touches (no blank line between), and blank lines with the
    file that had them. Raises Unplaceable for a paragraph, or a run with no
    blank line, sitting between the two files, which could be either's."""
    before = [i for i in a2l if i < b and a[i].strip()]
    after = [i for i in a2l if i >= b and a[i].strip()]
    al, ar = (max(before) if before else -1), (min(after) if after else len(a))
    lo, hi = (a2l[al] if before else -1), (a2l[ar] if after else len(live))
    gap_a, gap = a[al + 1:ar], live[lo + 1:hi]
    if gap_a == gap:
        return lo + 1 + (b - al - 1)
    blank = [not ln.strip() for ln in gap]
    if not any(blank):
        if gap and before and after:
            raise Unplaceable(lo + 2)
        return lo + 1 if not before else hi
    head = blank.index(True)
    tail = blank[::-1].index(True)
    middle = gap[head:len(gap) - tail]
    if any(ln.strip() for ln in middle):
        raise Unplaceable(lo + 2 + head)
    nb_before = sum(not ln.strip() for ln in a[al + 1:b])
    nb_after = sum(not ln.strip() for ln in a[b:ar])
    n = len(middle)
    if n == nb_before + nb_after:
        k = nb_before
    elif nb_before == 0 and nb_after:
        k = 0
    elif nb_after == 0 and nb_before:
        k = n
    else:
        raise Unplaceable(lo + 2 + head)
    return lo + 1 + head + k


def place_live_edit(src: str, live: str) -> dict[str, str]:
    """The live text of a managed file split back into the repo files it is
    assembled from: {src: the file with its include markers, part: its text}.
    Raises Unplaceable (its argument a live line number) for an edit that
    could belong to either side of an include."""
    template = _read_text(ENGINE_DIR / src)
    paths = includes(template)
    if not paths:
        return {src: live}
    tlines = template.splitlines(keepends=True)
    parts = {p: _read_text(PACK_DIR / p) for p in paths}
    a, spans, markers = [], [], []
    for ln in tlines:
        m = INCLUDE_RE.match(ln.rstrip("\n"))
        if m:
            text = expand(ln, parts.get)
            spans.append((len(a), len(a) + len(text.splitlines())))
            markers.append(ln if ln.endswith("\n") else ln + "\n")
            a.extend(text.splitlines(keepends=True))
        else:
            a.append(ln)
    lv = live.splitlines(keepends=True)
    a2l = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, lv, autojunk=False).get_opcodes():
        if tag == "equal":
            a2l.update((i, j1 + i - i1) for i in range(i1, i2))
    cuts = [p for s, e in spans for p in (_boundary(a, lv, a2l, s), _boundary(a, lv, a2l, e))]
    if cuts != sorted(cuts):
        raise Unplaceable(cuts[0] + 1, "the edit moves text across an include")
    out, new_t, at = {}, [], 0
    for (s, e), marker, p in zip(zip(cuts[::2], cuts[1::2]), markers, paths):
        new_t += lv[at:s] + [marker]
        out[p] = "".join(lv[s:e])
        at = e
    out[src] = "".join(new_t + lv[at:])
    # A marker typed into the live file, or a part left without its final newline, would not assemble back.
    if includes(out[src]) != paths or expand(out[src], out.get) != live:
        raise Unplaceable(cuts[0] + 1, "the split would not assemble back into the live file"
                                       " (an include line typed into it, or a part without its final newline)")
    return out


def write_repo_file(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    # Keep the repo file's line endings (CRLF in a Windows checkout).
    if target.exists() and b"\r\n" in target.read_bytes():
        text = text.replace("\n", "\r\n")
    target.write_bytes(text.encode("utf-8"))


def capture_plan(src: str, dst: Path) -> list[tuple[Path, str, str]]:
    """What capturing the live file writes, (repo folder, path in it, text) per
    file it changes: the managed file into the engine, an assembled one's parts
    into the pack. Raises Unplaceable for an edit it cannot place."""
    live = _read_text(dst)
    files = place_live_edit(src, live) if (ENGINE_DIR / src).is_file() else {src: live}
    out = []
    for p, text in files.items():
        d = ENGINE_DIR if p == src else PACK_DIR
        if not (d / p).is_file() or _read_text(d / p) != text:
            out.append((d, p, text))
    return out


def capture_refusal(folder: Path) -> str:
    """Why capture must not write into folder, "" when it may: a base clone is
    never edited, and neither is the engine inside a pack (its grove/
    submodule): engine changes are PRs to the engine's repo."""
    if folder == ENGINE_DIR and ENGINE_IN_PACK:
        kind = "submodule" if engine_submodule_pin() else "engine checkout"
        return (f"capture writes the managed files into the engine, here {folder}, the pack's {kind}, which is"
                f" never edited: engine changes are PRs to the engine's repo. Run it from a worktree of that repo"
                f" under {DEV_ROOT}, with GROVE_PACK naming this pack: uv run grove setup capture there.")
    base = checkout_base(folder)
    if base and os.path.realpath(folder) == os.path.realpath(base):
        repo = folder.parent.name
        what = "the pack" if folder == PACK_DIR else "the engine"
        return (f"capture writes into {what}, here the base clone {folder}. Run it from a worktree of {repo} instead:"
                f" uv run grove setup capture there (grove new-quick {repo} <ShortName> makes one).")
    return ""


def git_global(key: str) -> str:
    return git_out("config", "--global", "--get", key)


def repo_rows(pending: set[str] = frozenset()) -> list[dict]:
    """One row per repo known here (repos.local.json, repos.json, and
    config.json's old entries), with whether this machine works with it (named
    in config.json's list, or every repo without one) and the state of its
    base clone. pending: lower-case names whose repos.json PR is open, so not
    warned about."""
    known = known_repos()
    legacy = legacy_repos(known)
    repos = known + legacy
    items = config_items()
    names = {r.get("name").lower() for r in repos}
    if items is None:
        selected = {r.get("name") for r in known}
    else:
        selected = {r["name"] for r in legacy if not r.get("off")}
        listed = {n.lower() for n in items if isinstance(n, str)}
        selected |= {r["name"] for r in known if r["name"].lower() in listed}
        for n in items:
            if isinstance(n, str) and n.lower() not in names and n.lower() not in pending:
                warn(f"{CONFIG_PATH}: '{n}' is in neither {REPOS_LOCAL_PATH.name} nor repos.json, skipped. Add it with grove add-repo {n}.")
    rows = []
    for r in repos:
        if not r.get("name") or not r.get("url"):
            warn(f"{entry_home(r) or REPOS_PATH}: entry without name or url skipped: {repo_line(r)}")
            continue
        base = repo_root(r["name"]) / "main"
        state = "cloned" if (base / ".git").exists() else ("not a clone" if base.exists() else "missing")
        rows.append({"state": state, "on": r["name"] in selected, "base": base, "url": r["url"], **policy(r)})
    return rows


def host_selection() -> None:
    print(f"  This environment's repos and their policy: {REPOS_LOCAL_PATH}"
          f"{'' if REPOS_LOCAL_PATH.exists() else ' (none yet: written from ' + REPOS_EXAMPLE_PATH.name + ')'}, over {REPOS_PATH}'s shared entries.")
    if config_items() is not None:
        print(f"  This machine works with the repos named in {CONFIG_PATH}.")
    else:
        print(f"  No repo list in {CONFIG_PATH}, so this machine works with every repo known here.")
    name, path, _ = load_profile()
    print(f"  Worktree setup: {f'profile {name} ({path})' if name else 'no profile'}"
          f"{', plus the worktree section of ' + str(CONFIG_PATH) if config_data().get('worktree') else ''} (grove policy shows it).")


def check_personal() -> None:
    for k in ("user.name", "user.email"):
        if not git_global(k):
            warn(f'git config --global {k} is not set. Set it yourself: git config --global {k} "..."')
    if not gh_exe():
        warn("gh is not installed. /finish-ticket and the merge check need it (see README).")
    helper = " ".join(git_out("config", "--global", "--get-all", "credential.https://github.com.helper").split())
    if not helper:
        warn("No GitHub credential helper. Run: gh auth login, then gh auth setup-git")
    elif "gh-wsl" in helper:
        warn("GitHub credentials come from Windows (gh-wsl helper). This environment logs in on its own: gh auth login && gh auth setup-git")


def managed_rows() -> list[list[str]]:
    """[state, repo path, machine path] per managed file."""
    return [[file_state(s, d), s, str(d)] for s, d in managed_files()]


def git_config_rows() -> list[list[str]]:
    """[state, key, wanted, current] per global git setting."""
    rows = []
    for key, want in git_config_wanted():
        cur = git_global(key)
        rows.append(["unset" if not cur else ("same" if cur == want else "differs"), key, want, cur])
    return rows


def explain_file_states(rows: list[list[str]]) -> None:
    states = {r[0] for r in rows}
    if "edited" in states:
        note(f"  edited: the live file has edits that are in no committed version. capture (from a worktree) would"
             f" keep them in the repo; install backs the live copy up under {BACKUP_ROOT} before replacing it.")
    if "outdated" in states:
        dim("  outdated: the live file is a version from the repo's history; install replaces it without a backup.")


def explain_assembled() -> None:
    for src, _ in managed_files():
        parts = includes(_read_text(ENGINE_DIR / src)) if (ENGINE_DIR / src).is_file() else []
        if parts:
            whose = "" if ENGINE_DIR == PACK_DIR else " (the pack's)"
            dim(f"  {src} is installed with {', '.join(parts)}{whose} in place of its include line; the state compares the result.")


def managed_where() -> str:
    """Where the managed files come from, for a heading."""
    if ENGINE_DIR == PACK_DIR:
        return f"repo: {ENGINE_DIR}"
    return f"engine: {ENGINE_DIR}; the pack's parts: {PACK_DIR}"


def submodule_rows(checkout: Path) -> list[dict]:
    """The submodules of checkout (a pack's base clone holds the engine as
    grove/), each {"path", "pinned", "at", "state": [what is off]}: its
    checkout is not the commit the pack pins (moved), is not checked out
    (not initialised), has changes not committed (dirty), or has commits on
    no remote branch (unpushed: an edit made there, which belongs in a
    worktree of the engine's own repo)."""
    if not (checkout / ".gitmodules").is_file():
        return []
    rows = []
    listed = subprocess.run(["git", "-C", str(checkout), "submodule", "status", "--recursive"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace").stdout
    for line in listed.splitlines():  # " <sha> <path> (<describe>)": not stripped, the first character is the state
        m = re.match(r"^([ +U-])([0-9a-f]+) (\S+)", line)
        if not m:
            continue
        flag, sha, rel = m.groups()
        sub = checkout / rel
        pinned = git_out("rev-parse", f"HEAD:{rel}", cwd=checkout) or sha
        state = []
        if flag == "-":
            state.append("not initialised")
            rows.append({"path": sub, "pinned": pinned, "at": "", "state": state})
            continue
        at = git_out("rev-parse", "HEAD", cwd=sub) or sha
        if flag == "+" or at != pinned:
            state.append("moved")
        if flag == "U":
            state.append("merge conflict")
        if git_out("status", "--porcelain", cwd=sub):
            state.append("dirty")
        if git_out("rev-list", "-n", "1", "HEAD", "--not", "--remotes", cwd=sub) or \
                git_out("rev-list", "-n", "1", "--branches", "--not", "--remotes", cwd=sub):
            state.append("unpushed")
        rows.append({"path": sub, "pinned": pinned, "at": at, "state": state})
    return rows


def pack_checkouts() -> list[Path]:
    """The checkouts of the pack whose submodules setup status reports: its
    base clone (what the installed grove runs) and the pack folder, when that
    is another checkout (a worktree)."""
    out = []
    for d in (PACK_HOME, PACK_DIR):
        if (d / ".git").exists() and all(os.path.realpath(d) != os.path.realpath(o) for o in out):
            out.append(d)
    return out


def explain_submodules() -> None:
    """setup status: the pack's submodules (the engine, as grove/) that are not
    as the pack pins them, with what to do."""
    rows = [(d, r) for d in pack_checkouts() for r in submodule_rows(d)]
    if not rows:
        return
    step("Pack submodules")
    table(["STATE", "SUBMODULE", "PINNED", "CHECKOUT"],
          [[", ".join(r["state"]) or "same", str(r["path"]), r["pinned"][:10], r["at"][:10]] for _, r in rows], "  ")
    states = {s for _, r in rows for s in r["state"]}
    if states & {"moved", "not initialised"}:
        note("  moved / not initialised: the checkout is not the commit the pack pins. In that checkout of the pack:"
             " git submodule update --init (setup install sets submodule.recurse, so git pull does it from then on).")
    if states & {"dirty", "unpushed"}:
        note("  dirty / unpushed: an edit made inside the pack's submodule. The engine is changed by a PR to its own"
             " repo, from a worktree of it under <dev>: move the change there; the pack then bumps its pin.")
    print()


def setup_status() -> None:
    step(f"Managed files  ({managed_where()})")
    rows = managed_rows()
    explain_assembled()
    table(["STATE", "REPO", "MACHINE"], rows, "  ")
    explain_file_states(rows)
    if agy_in_use():
        print()
        step("Antigravity (agy)")
        table(["STATE", "MACHINE"], [[st, str(p)] for st, p in agy_states()], "  ")
        if any(st != "same" for st, _ in agy_states()):
            note("  install writes them: grove's skills and CLAUDE.md for agy.")
    print()
    explain_submodules()
    drift = [*engine_drift(), *([dependency_drift("textual")[2]] if dependency_drift("textual")[2] else [])]
    if PACK_ENGINE["channel"] or PACK_ENGINE["tag"] or drift:
        step("Engine")
        if PACK_ENGINE["channel"]:
            summary = sibling_module("grove_update").status_summary(grove_module())
            ch = summary["channel"]
            rel = summary["current"] or "untagged"
            if summary["newer"]:
                print(f"  {rel} (channel: {ch})")
                note(f"  Newer {ch} release available: {summary['latest']} (run grove update)")
            elif summary["error"]:
                dim(f"  {rel} (channel: {ch}; could not check for newer releases)")
            else:
                print(f"  {rel} (channel: {ch}, up to date)")
        elif PACK_ENGINE["tag"]:
            print(f"  {engine_release() or 'untagged'} (held at {PACK_ENGINE['tag']} in pack.json)")
        for why in drift:
            warn(f"  {why}")
        print()
    step("Global git config")
    table(["STATE", "KEY", "WANTED", "CURRENT"], git_config_rows(), "  ")
    print()
    step("Repos")
    host_selection()
    repos = repo_rows()
    table(["STATE", "REPO", "FROM", "ONMACHINE", "SCOPE", "TRACKER", "DEFAULT", "DIRECTPUSH", "URL"],
          [[r["state"], r["repo"], r["from"], str(r["on"]).lower(), r["scope"], r["tracker"], r["defaultChange"],
            str(r["directPush"]).lower(), r["url"]] for r in repos], "  ")
    if any(r["on"] and r["state"] == "missing" for r in repos):
        note("  install clones the missing base clone(s) this machine works with.")
    print()
    cfg = identities_config()
    if cfg:
        step(f"Commit identities  ({CONFIG_PATH}, \"identities\")")
        irows = identity_rows(cfg)
        table(["STATE", "REPO", "WANTED", "CURRENT", "FROM"], irows, "  ")
        if any(r[0] != "same" for r in irows):
            note("  install sets them in each base clone's own git config (worktrees share it).")
        print()
    check_personal()


def apply_identity_to(row: dict) -> None:
    entry = find_repo(row["repo"])
    if entry:
        apply_identity(entry, row["base"])


def install_repos() -> None:
    step("Cloning repos")
    host_selection()
    rows = repo_rows()
    for r in rows:
        if not r["on"]:
            continue
        if r["state"] == "cloned":
            print(f"  unchanged  {r['base']}")
            apply_identity_to(r)
        elif r["state"] == "missing":
            print(f"  cloning    {r['url']} -> {r['base']}")
            r["base"].parent.mkdir(parents=True, exist_ok=True)
            if git("clone", r["url"], str(r["base"])):
                warn(f"  git clone failed for {r['repo']}. Check 'gh auth status', then re-run install.")
            else:
                r["state"] = "cloned"
                ok(f"  cloned     {r['base']}")
                apply_identity_to(r)
        else:
            warn(f"  {r['base']} exists but is not a git clone - left alone")


# Antigravity (agy) gets what Claude Code gets, from the same files, never a
# copy of them: its global skills.json lists grove's skills where install puts
# them for Claude Code, and one always-on global rule includes <dev>/CLAUDE.md
# and <desk>/CLAUDE.md (agy reads GEMINI.md and AGENTS.md from the working
# folder up to the repo root only, so it would never find them). Both are set
# up only where agy is installed, or config.json's "agent" is agy.
AGY_RULE = AGY_CONFIG / "rules" / "grove.md"
AGY_SKILLS_JSON = AGY_CONFIG / "skills.json"


def agy_in_use() -> bool:
    """agy is installed here, or config.json starts it."""
    try:
        if default_agent() == "agy":
            return True
    except Fail:
        pass
    return bool(shutil.which("agy")) or AGY_HOME.is_dir()


def agy_rule_text() -> str:
    """The global rule that gives agy the launcher's and the desk's CLAUDE.md."""
    dev, desk = DEV_ROOT / "CLAUDE.md", DESK_ROOT / "CLAUDE.md"
    return f"""---
trigger: always_on
---
# grove

Written by grove setup install, which rewrites it: do not edit (the source is dev/CLAUDE.md and desk/CLAUDE.md in grove's pack repo, installed by setup install).

grove's instructions are written for Claude Code. Where they say Claude Code, claude, a claude session or a CLAUDE.md, read this agent (agy), an agy session and these rules. grove's skills ({", ".join(s for s in SKILLS if s not in ("remove-ticket", "remove-review"))}) are this agent's skills too: use them where the instructions name them.

In a session whose working folder is {DEV_ROOT} or a folder under it, follow the first file below. In one whose working folder is {DESK_ROOT} or under it, follow the second. Elsewhere, follow neither. In a repo whose root has a CLAUDE.md and no AGENTS.md or GEMINI.md, read that CLAUDE.md first: it holds the repo's conventions.

@[{dev}]({dev.as_posix()})

@[{desk}]({desk.as_posix()})
"""


def agy_skills_entry() -> dict:
    return {"path": CLAUDE_SKILLS.as_posix(), "include_only": list(SKILLS)}


def _agy_skills_change(data: dict) -> bool:
    """Put grove's entry in skills.json's "entries", keeping any other."""
    entries = data.setdefault("entries", [])
    if not isinstance(entries, list):
        raise ValueError('"entries" is not a list')
    want = agy_skills_entry()
    for i, e in enumerate(entries):
        if isinstance(e, dict) and e.get("path") in (want["path"], "~/.claude/skills"):
            if e == want:
                return False
            entries[i] = want
            return True
    entries.append(want)
    return True


def agy_states() -> list[tuple[str, Path]]:
    """(state, path) for the rule and skills.json: same, missing or outdated."""
    rows = []
    try:
        rule = AGY_RULE.read_text(encoding="utf-8") if AGY_RULE.exists() else None
        rows.append(("same" if rule == agy_rule_text() else "missing on machine" if rule is None else "outdated", AGY_RULE))
    except OSError as e:
        rows.append((f"unreadable: {e}", AGY_RULE))
    try:
        data = json.loads(AGY_SKILLS_JSON.read_text(encoding="utf-8")) if AGY_SKILLS_JSON.exists() else None
        if data is None:
            rows.append(("missing on machine", AGY_SKILLS_JSON))
        else:
            rows.append(("outdated" if _agy_skills_change(data) else "same", AGY_SKILLS_JSON))
    except (OSError, ValueError, AttributeError) as e:
        rows.append((f"unreadable: {e}", AGY_SKILLS_JSON))
    return rows


def install_agy() -> None:
    step("Antigravity (agy): grove's skills and CLAUDE.md")
    try:
        if AGY_RULE.exists() and AGY_RULE.read_text(encoding="utf-8") == agy_rule_text():
            print(f"  unchanged  {AGY_RULE}")
        else:
            made = not AGY_RULE.exists()
            AGY_RULE.parent.mkdir(parents=True, exist_ok=True)
            AGY_RULE.write_text(agy_rule_text(), encoding="utf-8")
            ok(f"  {'created' if made else 'updated'}    {AGY_RULE}  (includes {DEV_ROOT / 'CLAUDE.md'} and {DESK_ROOT / 'CLAUDE.md'})")
    except OSError as e:
        warn(f"  could not write {AGY_RULE}: {e}")
    try:
        if _update_json(AGY_SKILLS_JSON, _agy_skills_change):
            ok(f"  set        {AGY_SKILLS_JSON}: grove's skills from {CLAUDE_SKILLS}")
        else:
            print(f"  unchanged  {AGY_SKILLS_JSON}")
    except (OSError, ValueError) as e:
        warn(f"  could not update {AGY_SKILLS_JSON}: {e}")


def setup_install() -> None:
    step("Installing managed files")
    backup_set, backed_up = new_backup_set(), 0
    for src, dst in managed_files():
        state = file_state(src, dst)
        if state == "same":
            print(f"  unchanged  {dst}")
        elif state == "missing on machine":
            install_file(src, dst)
            ok(f"  created    {dst}")
        elif state == "outdated":
            install_file(src, dst)
            ok(f"  updated    {dst}  (a committed version: no backup needed)")
        elif state == "edited":
            install_file(src, dst, backup_set)
            backed_up += 1
            ok(f"  replaced   {dst}  (it had edits not in the repo: backed up)")
        else:
            warn(f"  {src}: {state} - nothing to install")
    if backed_up:
        note(f"  {backed_up} file(s) with edits not in the repo backed up to {backup_set}"
             f" (install keeps the {BACKUP_KEEP} newest backup sets).")
    prune_backups()

    step("Applying global git config")
    for key, want in git_config_wanted():
        if git_global(key) == want:
            print(f"  unchanged  {key} = {want}")
        else:
            git("config", "--global", key, want)
            ok(f"  set        {key} = {want}")

    agy = agy_in_use()
    if agy:
        install_agy()

    install_repos()
    check_personal()
    print()
    note("Done.")
    print(f"{'Claude Code and Antigravity pick' if agy else 'Claude Code picks'} up the skills, "
          f"{DEV_ROOT / 'CLAUDE.md'} and {DESK_ROOT / 'CLAUDE.md'} on {'their' if agy else 'its'} next session.")


def pack_is_base_clone() -> bool:
    """The pack folder is its repo's base clone (<repo>/main), which is never edited."""
    return os.path.realpath(PACK_DIR) == os.path.realpath(checkout_base(PACK_DIR) or "")


def setup_capture() -> None:
    # The grove command runs a base clone (or the engine inside a pack), which is never edited.
    if (why := capture_refusal(ENGINE_DIR)):
        raise Fail(why)
    step("Capturing machine -> repo")
    plans = []
    for label, dst in managed_files():
        state = file_state(label, dst)
        if state == "same":
            print(f"  unchanged  {label}")
        elif state == "outdated":
            print(f"  unchanged  {label}  (the live file is an older committed version; install updates it)")
        elif state in ("missing in repo", "edited"):
            try:
                plans.append((label, capture_plan(label, dst)))
            except Unplaceable as e:
                parts = " and ".join([label] + includes(_read_text(ENGINE_DIR / label)))
                why = e.args[1] if len(e.args) > 1 else f"it sits where {parts} meet, so it could belong to either file"
                warn(f"  {label}: not captured, nothing written. The live edit near line {e.args[0]} of {dst}: {why}."
                     f" Make that edit in the right file in this worktree by hand; setup status then says same.")
        elif state == "missing on machine":
            warn(f"  {dst} does not exist on this machine - repo copy kept")
        else:
            warn(f"  {label}: {state}")
    # A part goes into the pack: refused, before anything is written, when that is a base clone.
    refused = sorted({why for _, plan in plans for d, _, _ in plan if (why := capture_refusal(d))})
    if refused:
        raise Fail(" ".join(refused) + " Nothing was captured.")
    written = []
    for label, plan in plans:
        for d, p, text in plan:
            write_repo_file(d / p, text)
            written.append(d)
            where = "" if p == label else f"  (part of {label}" + (", in the pack)" if d != ENGINE_DIR else ")")
            ok(f"  updated    {p}{where}")
    print()
    for d in dict.fromkeys(written or [ENGINE_DIR]):
        note(f'Review with:  git -C "{d}" diff')


def cmd_setup(a) -> None:
    {"status": setup_status, "install": setup_install, "capture": setup_capture}[a.action]()


# --- commands: ui -------------------------------------------------------------
# An interactive front end to the commands above: three screens of tables, one
# line of input at a time. Plain input() rather than curses, which the Windows
# Python has no module for: one code path on both platforms, any terminal (a
# herdr pane, ssh), and it can be driven from piped stdin. Every action calls
# what the matching command calls. Policy changes and new repos become a commit
# in a quick worktree of the pack's repo with a PR, never an edit to main;
# config.json is local and is edited in place.

REPOS_PR_PREFIXES = ("quick-Policy-", "quick-AddRepo-")


class UiQuit(Exception):
    """q, or the end of input: leave the ui."""


def ui_ask(prompt: str, default: str = "") -> str:
    try:
        s = input(_c("36", prompt) + (f" [{default}]" if default else "") + ": ").strip().lstrip("\ufeff")  # a BOM from a PowerShell pipe
    except EOFError:
        print()
        raise UiQuit from None
    if not sys.stdin.isatty():
        print(s)  # piped input: show the answer, so the transcript reads like a session
    return s or default


def ui_choice(prompt: str, choices: list[str], default: str = "") -> str:
    while True:
        s = ui_ask(f"{prompt} ({'/'.join(choices)})", default)
        if s in choices:
            return s
        note(f"  One of: {', '.join(choices)}")


def ui_yes(prompt: str, default: bool = False) -> bool:
    return ui_choice(prompt, ["y", "n"], "y" if default else "n") == "y"


def ui_pause() -> None:
    if sys.stdin.isatty():
        ui_ask("Enter to go on")


def ui_run(fn, *args) -> None:
    """One action. A refusal is shown and the ui carries on."""
    print()
    try:
        fn(*args)
    except Fail as e:
        print(_c("31", str(e)))
    except KeyboardInterrupt:
        note("  interrupted")
    ui_pause()


def ui_header(title: str) -> None:
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")
    else:
        print()
    def rel(p: Path) -> str:
        try:
            return str(p.relative_to(DEV_ROOT))
        except ValueError:
            return str(p)

    step(f"grove ui - {title}")
    config = rel(CONFIG_PATH) if config_items() is not None else "no repo list, so every repo"
    local = rel(REPOS_LOCAL_PATH) if REPOS_LOCAL_PATH.exists() else "none"
    dim(f"  {DEV_ROOT}   repos.json: {rel(REPOS_PATH)}   repos.local.json: {local}   config.json: {config}")
    print()


def ui_rows() -> tuple[list[dict], dict[str, list[str]]]:
    """repo_rows() with each repo's open worktrees and the pack repo's quick
    worktrees still changing its repos.json entry (a PR not merged yet). Also
    returns the pending ones for repos repos.json does not list yet."""
    pending: dict[str, list[str]] = {}
    if PACK_REPO and (repo_root(PACK_REPO) / "main" / ".git").exists():
        for path, _ in open_worktrees(PACK_REPO):
            for prefix in REPOS_PR_PREFIXES:
                if path.name.startswith(prefix):
                    pending.setdefault(path.name[len(prefix):].lower(), []).append(path.name)
    rows = repo_rows(set(pending))
    for r in rows:
        r["trees"] = open_worktrees(r["repo"]) if r["state"] == "cloned" else []
        r["pending"] = pending.pop(r["repo"].lower(), [])
    return rows, pending


def ui_unlisted(rows: list[dict], orphans: dict[str, list[str]]) -> list[str]:
    """Base clones under the dev root that no repo known here is, nor an open PR adds."""
    names = {r["repo"].lower() for r in rows} | set(orphans)
    if not DEV_ROOT.is_dir():
        return []
    return sorted(d.name for d in DEV_ROOT.iterdir() if (d / "main" / ".git").exists() and d.name.lower() not in names)


def ui_folder(repo: str, path: Path) -> str:
    return path.name if path.parent == repo_root(repo) else str(path)


def ui_notes(rows: list[dict], orphans: dict[str, list[str]]) -> None:
    for r in rows:
        if r["on"] and r["state"] == "missing":
            note(f"  {r['repo']} is on this machine's list but not cloned: [c] on the up-to-date screen clones it.")
        elif not r["on"] and r["state"] == "cloned":
            dim(f"  {r['repo']} is cloned but not on this machine's list (config.json).")
    for name, branches in sorted(orphans.items()):
        dim(f"  {', '.join(branches)} adds {name} to repos.json (PR not merged yet).")
    unlisted = ui_unlisted(rows, orphans)
    if unlisted:
        dim(f"  Cloned but in neither repos.local.json nor repos.json: {', '.join(unlisted)}. Settings > [a] adds one.")


def ui_home() -> None:
    while True:
        ui_header("repos")
        rows, orphans = ui_rows()
        table(["REPO", "THIS MACHINE", "BASE CLONE", "WORKTREES", "PENDING PR"],
              [[r["repo"], "yes" if r["on"] else "no", r["state"],
                ", ".join(ui_folder(r["repo"], p) for p, _ in r["trees"]) or "-", ", ".join(r["pending"]) or "-"]
               for r in rows], "  ")
        ui_notes(rows, orphans)
        print()
        print("  [u] up to date?   [s] settings   [b] board (herdr, tickets, PRs)   [v] review a PR   [x] remove a review")
        print("  [r] refresh   [q] quit")
        key = ui_ask(">").lower()
        if key == "q":
            raise UiQuit
        if key == "u":
            ui_uptodate()
        elif key == "s":
            ui_settings()
        elif key == "b":
            ui_run(cmd_board, argparse.Namespace(repo=None))
        elif key == "v":
            ui_run(ui_new_review, rows)
        elif key == "x":
            ui_run(ui_remove_review, rows)


def ui_new_review(rows: list[dict]) -> None:
    """new-review: a read-only checkout of someone else's PR (review-PR<N>)."""
    cloned = [r["repo"] for r in rows if r["state"] == "cloned"]
    repo = ui_ask(f"  repo ({', '.join(cloned)}; blank cancels)")
    if not repo:
        return
    pr = ui_ask("  PR number (blank cancels)")
    if pr:
        cmd_new_review(argparse.Namespace(repo=repo, pr=pr))


def ui_remove_review(rows: list[dict]) -> None:
    """remove, picked from the open review checkouts."""
    reviews = [(r["repo"], p) for r in rows for p, _ in r["trees"] if REVIEW_RE.match(p.name)]
    if not reviews:
        print("  No review checkouts are open.")
        return
    table(["#", "REPO", "CHECKOUT"], [[str(i), r, p.name] for i, (r, p) in enumerate(reviews, 1)], "  ")
    pick = ui_ask("  which # (blank cancels)")
    if not pick:
        return
    if not pick.isdigit() or not 1 <= int(pick) <= len(reviews):
        raise Fail(f"No review #{pick}.")
    repo, path = reviews[int(pick) - 1]
    cmd_remove_review(argparse.Namespace(repo=repo, pr=path.name, force=False, close_holders=False))


# --- ui: up to date -------------------------------------------------------------

def ui_fetch(rows: list[dict]) -> None:
    from concurrent.futures import ThreadPoolExecutor
    cloned = [r for r in rows if r["state"] == "cloned"]
    dim(f"  fetching {len(cloned)} base clone(s) ...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda r: git("fetch", "origin", "--prune", "--quiet", cwd=r["base"], quiet=True), cloned))
    for r, code in zip(cloned, codes):
        if code:
            warn(f"git fetch failed for {r['repo']}; its counts are as of the last fetch.")


def ui_base_state(r: dict) -> dict:
    """The base clone's branch, whether it is clean, and main against origin/main
    (as of the last fetch), with what to do about it."""
    if r["state"] != "cloned":
        todo = ("not cloned: [c] clones it" if r["on"] else "not cloned (not on this machine's list)") if r["state"] == "missing" \
            else "exists but is not a git clone"
        return {"branch": "-", "clean": "-", "ahead": "-", "behind": "-", "todo": todo, "pull": False, "ok": not r["on"]}
    b = r["base"]
    branch = git_out("branch", "--show-current", cwd=b) or "(detached)"
    clean = not git_out("status", "--porcelain", cwd=b)
    lr = git_out("rev-list", "--left-right", "--count", "main...origin/main", cwd=b).split()
    ahead, behind = (int(lr[0]), int(lr[1])) if len(lr) == 2 else (None, None)
    if branch != "main":
        todo = "not on main: switch it back by hand"
    elif not clean:
        todo = "uncommitted changes: base clones are never edited"
    elif ahead is None:
        todo = "no origin/main to compare with"
    elif ahead:
        todo = "main has commits origin lacks: move them to a branch"
    elif behind:
        todo = "behind: [p] pulls it"
    else:
        todo = "up to date"
    return {"branch": branch, "clean": "yes" if clean else "no", "ahead": "?" if ahead is None else str(ahead),
            "behind": "?" if behind is None else str(behind), "todo": todo,
            "pull": bool(behind) and branch == "main" and clean and not ahead, "ok": todo == "up to date"}


def ui_pull_all(rows: list[dict]) -> None:
    """git pull --ff-only in every base clone that is on main and clean."""
    for r in rows:
        if r["state"] != "cloned":
            continue
        b = r["base"]
        try:
            assert_base_on_clean_main(b)
        except Fail as e:
            note(f"  skipped {r['repo']}: {e}")
            continue
        if not git_count("main..origin/main", b):
            print(f"  up to date  {r['repo']}")
            continue
        step(f"  git pull  ({b})")
        if git("pull", "--ff-only", cwd=b):
            warn(f"  git pull failed for {r['repo']}")
            continue
        if holds_grove(b):
            note("  grove.py itself was pulled: quit and start grove ui again to run the new version.")


def ui_install() -> None:
    where = "" if pack_is_base_clone() else f" (NOT the base clone: the pack is read from {PACK_DIR})"
    if ui_yes(f"  Install the managed files and git config ({managed_where()}){where}? A file with edits not in the repo is backed up to {BACKUP_ROOT} first"):
        setup_install()


def ui_uptodate() -> None:
    fetch = True
    while True:
        ui_header("up to date?")
        rows = repo_rows()
        if fetch:
            ui_fetch(rows)
            fetch = False
        states = [ui_base_state(r) for r in rows]
        step("Base clones (main against origin/main)")
        table(["REPO", "BRANCH", "CLEAN", "AHEAD", "BEHIND", ""],
              [[r["repo"], s["branch"], s["clean"], s["ahead"], s["behind"], s["todo"]] for r, s in zip(rows, states)], "  ")
        print()

        step("Open worktrees (against origin/main)")
        trees = []
        for r in rows:
            for p, branch in (open_worktrees(r["repo"]) if r["state"] == "cloned" else []):
                folder = ui_folder(r["repo"], p)
                if not p.is_dir():
                    trees.append([r["repo"], folder, "folder missing: git worktree prune", "", ""])
                    continue
                trees.append([r["repo"], tree_label(r["repo"], p, branch),
                              "yes" if git_out("status", "--porcelain", cwd=p) else "-",
                              str(git_count("origin/main..HEAD", p)), str(git_count("HEAD..origin/main", p))])
        if trees:
            table(["REPO", "WORKTREE", "UNCOMMITTED", "AHEAD", "BEHIND"], trees, "  ")
        else:
            print("  none")
        print()

        step(f"Managed files and global git config (repo: {PACK_DIR})")
        files, config = managed_rows(), git_config_rows()
        bad_files, bad_config = [x for x in files if x[0] != "same"], [x for x in config if x[0] != "same"]
        if bad_files:
            table(["STATE", "REPO", "MACHINE"], bad_files, "  ")
            explain_file_states(bad_files)
        else:
            print(f"  all {len(files)} managed files match the repo")
        if bad_config:
            table(["STATE", "KEY", "WANTED", "CURRENT"], bad_config, "  ")
        else:
            print(f"  all {len(config)} global git settings match")
        check_personal()
        print()

        pulls = sum(s["pull"] for s in states)
        missing = sum(r["on"] and r["state"] == "missing" for r in rows)
        if all(s["ok"] for s in states) and not bad_files and not bad_config:
            ok("  Everything is up to date.")
        print(f"  [p] pull all ({pulls} behind)   [c] clone missing ({missing})   "
              f"[i] install ({len(bad_files)} file(s), {len(bad_config)} setting(s))   [f] fetch again   [b] back")
        key = ui_ask(">").lower()
        if key == "b":
            return
        if key == "q":
            raise UiQuit
        if key == "f":
            fetch = True
        elif key == "p":
            ui_run(ui_pull_all, rows)
        elif key == "c":
            ui_run(install_repos)
        elif key == "i":
            ui_run(ui_install)


# --- ui: settings ---------------------------------------------------------------

def ui_picks(args: list[str], rows: list[dict], many: bool) -> list[dict]:
    if not args:
        args = ui_ask("  which #" + (" (several: 1 3)" if many else "")).split()
    picks = []
    for x in args:
        if not x.isdigit() or not 1 <= int(x) <= len(rows):
            raise Fail(f"No repo #{x}.")
        picks.append(rows[int(x) - 1])
    if not many and len(picks) != 1:
        raise Fail("Pick one repo.")
    return picks


def ui_toggle(rows: list[dict], picks: list[dict]) -> None:
    """Turn repos on or off in config.json, which is local: edited in place. A
    repo is on while its name is listed; an old full entry there keeps its
    entry and is off with "off": true."""
    items = config_items()
    if items is None:
        # No repo list means every known repo; keep the rest on.
        items = [r["repo"] for r in rows if r["from"] != FROM_LEGACY]
        note(f"  No repo list in config.json yet (every repo is on): creating it in {CONFIG_PATH}")
    for r in picks:
        on = not r["on"]
        toggle_here(items, r["repo"], r["from"] == FROM_LEGACY, on)
        if on:
            print(f"  {r['repo']}: on" + ("  (not cloned yet: [c] on the up-to-date screen clones it)" if r["state"] == "missing" else ""))
        else:
            print(f"  {r['repo']}: off" + ("  (its base clone stays where it is; nothing is deleted)" if r["state"] == "cloned" else ""))
    save_repo_list(CONFIG_PATH, items)
    ok(f"  saved {CONFIG_PATH}")


def ui_add_repo() -> None:
    name = ui_ask("  repo name (blank cancels)")
    if not name:
        return
    a = argparse.Namespace(name=name, url=None, scope=None, no_tracker=False, tracker=None, default_change=None,
                           direct_push=False, share=False)
    known = find_repo(name)
    if known:
        where = (entry_home(known) or REPOS_PATH).name
        print(f"  {known['name']} is in {where} already: this clones it if needed and lists it in config.json. Its policy is [e].")
    else:
        a.url = ui_ask("  url (blank: the clone's origin" + (f", else {default_url(name)})" if GITHUB_ORG else ")")) or None
        a.scope = ui_choice("  scope", ["work", "personal"], "work")
        a.tracker = ui_tracker(tracker_label(default_policy()["tracker"]))
        a.default_change = "quick" if a.tracker == "none" else ui_choice("  defaultChange", ["ticket", "quick"], default_policy()["defaultChange"])
        a.direct_push = ui_yes("  directPush (a quick change may skip the PR)")
        a.share = ui_yes("  share it: add it to repos.json for everyone (opens a PR)? n keeps it in this environment's repos.local.json")
        if a.share:
            print(f"  This clones it, lists it in config.json, and opens a PR from {repo_root(pack_repo()) / ('quick-AddRepo-' + name)} adding it to repos.json.")
        else:
            print(f"  This clones it, adds it with this policy to {REPOS_LOCAL_PATH} and lists it in config.json. No PR.")
    if ui_yes("  Go ahead", True):
        cmd_add_repo(a)


def ui_tracker(default: str) -> str:
    """Ask for a tracker as tracker_label writes it, until parse_tracker takes it."""
    while True:
        t = ui_ask("  tracker (jira:<PROJECT>, github:<owner>/<name> or none)", default)
        try:
            parse_tracker(t)
            return t
        except ValueError as e:
            note(f"  {e}")


def ui_edit_policy(row: dict) -> None:
    """Edit one repo's policy. A repo of your own has its entry in
    repos.local.json edited in place (an old one in config.json moves there). A
    repos.json repo's change is committed in the pack repo's
    quick-Policy-<repo> worktree with a PR (submit_repos_change), saved as an
    override in repos.local.json (this environment only), or only printed."""
    name = row["repo"]
    known = find_repo(name)
    if not known:
        raise Fail(f"{name} is in neither {REPOS_LOCAL_PATH} nor {REPOS_PATH}.")
    home = entry_home(known)
    local = home is not None
    branch = f"quick-Policy-{name}"
    wt = repo_root(pack_repo()) / branch
    if local:
        entry = {k: v for k, v in known.items() if not k.startswith("_")}
    else:
        src = wt if wt.is_dir() else ticket_base(pack_repo())
        entry = find_repo(name, read_json(src / "repos.json")["repos"])
        if not entry:
            raise Fail(f"{name} is not in {src / 'repos.json'}.")
        if wt.is_dir():
            note(f"  {branch} is open (its PR has not merged): editing on top of it, as one more commit.")
        effective = known
        if effective and effective.get("_overrides"):
            note(f"  {REPOS_LOCAL_PATH} overrides it here: {'; '.join(override_notes(effective))}. The values below start from repos.json.")
    cur = policy(entry)
    print(f"  {name}'s policy ({'your own, in ' + REPOS_LOCAL_PATH.name if local else 'repos.json, changed by PR'}). Enter keeps a value.")
    new = {"scope": ui_choice("  scope", ["work", "personal"], cur["scope"])}
    new["tracker"] = ui_tracker(cur["tracker"])
    if new["tracker"] == "none":
        new["defaultChange"] = "quick"
        print("  defaultChange: quick (no tracker, so no tickets)")
    else:
        new["defaultChange"] = ui_choice("  defaultChange", ["ticket", "quick"], cur["defaultChange"])
    new["directPush"] = ui_choice("  directPush", ["true", "false"], str(cur["directPush"]).lower()) == "true"
    new["autoReview"] = ui_choice("  autoReview (grove tui starts a review of each PR asking yours)", ["true", "false"],
                                  str(cur["autoReview"]).lower()) == "true"
    if new["tracker"] != "none":
        while True:
            try:
                new["ticketsFolder"] = parse_tickets_folder(ui_ask("  ticketsFolder (no-code tickets' notes, e.g. tickets; none: no such tickets)",
                                                                   cur["ticketsFolder"] or "none"))
                break
            except ValueError as e:
                print(f"  {e}")
    changed = {k: v for k, v in new.items() if v != cur[k]}
    if not changed:
        print("  Nothing changed.")
        return
    fields = {k: parse_tracker(v) if k == "tracker" else v for k, v in changed.items()}
    after = {**entry, **fields}
    def show(v) -> str:
        return str(v).lower() if isinstance(v, bool) else str(v)

    what = ", ".join(f"{k} {show(cur[k])} -> {show(v)}" for k, v in changed.items())
    print()
    step(f"  {REPOS_LOCAL_PATH.name if local else 'repos.json'} ({what})")
    print(_c("31", "  - " + repo_line(entry)))
    print(_c("32", "  + " + repo_line(after)))
    print()
    if local:
        if ui_yes(f"  Save it in {REPOS_LOCAL_PATH} (this environment, no PR)", True):
            save_own_policy(known, fields)
        return
    print(f"  [1] commit it in {wt}, push, open the PR   [2] only print the change   [3] cancel")
    print(f"  [4] save it in {REPOS_LOCAL_PATH} only: this environment, no PR, repos.json unchanged")
    pick = ui_choice("  choose", ["1", "2", "3", "4"])
    if pick == "4":
        save_local_override(name, fields)
    elif pick == "2":
        print(f"  As a quick change in {pack_repo()} (grove new-quick {pack_repo()} Policy-{name}), in repos.json replace")
        print("    " + repo_line(entry))
        print("  with")
        print("    " + repo_line(after))
        print("  then commit and /finish-ticket.")
    elif pick == "1":
        def change(items: list[dict]) -> bool:
            e = find_repo(name, items)
            if not e:
                raise Fail(f"main's repos.json no longer lists {name}.")
            before = dict(e)
            e.update(fields)
            if e == before:
                print("  repos.json says that already; nothing to commit.")
                return False
            return True
        body = f"Changes {name}'s policy in repos.json: {what}. Opened by grove ui."
        if submit_repos_change(branch, change, f"repos.json: {name} {what}", body):
            print(f"  main keeps the old policy until the PR merges. Then: grove remove {pack_repo()} quick-Policy-{name}")


def save_local_override(name: str, fields: dict) -> None:
    """Set fields on name's entry in repos.local.json, adding the entry (and the
    file) if there is none."""
    items = read_json(REPOS_LOCAL_PATH)["repos"] if REPOS_LOCAL_PATH.exists() else []
    e = find_repo(name, [x for x in items if isinstance(x, dict) and x.get("name")])
    if e is None:
        items.append({"name": name, **fields})
    else:
        e.update(fields)
    save_repo_list(REPOS_LOCAL_PATH, items)
    ok(f"  saved {REPOS_LOCAL_PATH} (this environment only; repos.json is unchanged)")


def ui_settings() -> None:
    while True:
        ui_header("settings")
        rows, orphans = ui_rows()
        table(["#", "REPO", "FROM", "THIS MACHINE", "SCOPE", "TRACKER", "DEFAULT", "DIRECTPUSH", "PENDING PR"],
              [[str(i), r["repo"], r["from"], "yes" if r["on"] else "no", r["scope"], r["tracker"], r["defaultChange"],
                str(r["directPush"]).lower(), ", ".join(r["pending"]) or "-"]
               for i, r in enumerate(rows, 1)], "  ")
        ui_notes(rows, orphans)
        dim("  THIS MACHINE is config.json's list (local, edited in place). A repo's policy is its entry in repos.local.json")
        dim("  (FROM repos.local.json, edited in place). A repos.json repo's is committed and changed by PR, or overridden for")
        dim("  this environment only in repos.local.json (FROM repos.json+local).")
        print()
        print("  [t #...] toggle THIS MACHINE   [e #] edit policy (repos.local.json; a PR too for a repos.json repo)   [a] add a repo   [b] back")
        key, *args = ui_ask(">").split() or [""]
        key = key.lower()
        if key == "b":
            return
        if key == "q":
            raise UiQuit
        try:
            if key == "t":
                ui_run(ui_toggle, rows, ui_picks(args, rows, True))
            elif key == "e":
                ui_run(ui_edit_policy, ui_picks(args, rows, False)[0])
            elif key == "a":
                ui_run(ui_add_repo)
        except Fail as e:
            print(_c("31", str(e)))
            ui_pause()


def sibling_module(name: str):
    """One of grove's own modules (grove_secret, grove_schedule), imported, or
    loaded from beside this file: an editable install made before the module
    existed does not list it yet."""
    try:
        return importlib.import_module(name)
    except ImportError as e:
        if e.name != name:
            raise
        spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod


def secret_module():
    return sibling_module("grove_secret")


def profiles_module():
    return sibling_module("grove_profiles")


def secrets_hint() -> str:
    """The start prompt's line about grove secret, only where the bridge's secret broker is set up here and grove can
    reach it (its socket exists, or on Windows its loopback file): elsewhere the prompt is as it was."""
    try:
        if not secret_module().reachable():
            return ""
    except Exception:
        return ""
    return " " + SECRETS_HINT


SECRETS_HINT = "Never ask for a secret in chat or echo one: use `grove secret run --env NAME -- <command>` (the user types it on their phone; it is encrypted to that command)."


def notify_module():
    return sibling_module("grove_notify")


def notify_hint() -> str:
    """The start prompt's line about grove notify, only where it can reach the bridge (its notify socket, or on Windows
    its loopback file, is there); the approve sentence only where grove approve can too (elsewhere as before; on Windows when the secrets loopback file is there): elsewhere the prompt is as it was."""
    try:
        if not notify_module().reachable():
            return ""
        return " " + NOTIFY_HINT + (" " + APPROVE_HINT if not notify_module().no_unix_sockets() or secret_module().reachable() else "")
    except Exception:
        return ""


NOTIFY_HINT = ("To reach the user's phone (a long task finished, you need their input, a result): "
               "`grove notify \"<title>\" \"<body>\"`; it never blocks you.")
APPROVE_HINT = ("Before a risky or outward step that needs the user (such as a sudo or a large download; "
                "the user's and the repo's own rules say what else does, or doesn't), ask with "
               "`grove approve \"<what>\" --detail \"<the command, source, size>\" && <step>`; "
               "it waits for Approve on the phone and exits non-zero on deny or timeout.")


def cmd_notify(a) -> None:
    """grove notify: a push notification to the user's phone through the bridge (grove_notify.py)."""
    code = notify_module().main(a)
    if code:
        raise SystemExit(code)


def send_roots() -> list[Path]:
    """The worktrees an agent's `grove send` may send from: the one this herdr pane was opened in, when grove
    knows it (the pane's workspace is that worktree's own); otherwise (outside herdr) every worktree grove made (a base clone's
    main folder, and a repo grove does not know, are never among them)."""
    trees = [(r, p) for r, p, _ in board_trees(board_repos())]
    if os.environ.get("HERDR_ENV") == "1" and os.environ.get("HERDR_PANE_ID"):
        try:
            snap = herdr("api", "snapshot")["snapshot"]
            ws = next((x.get("workspace_id") for x in snap.get("panes", []) if x.get("pane_id") == os.environ["HERDR_PANE_ID"]), None)
            label = next((w.get("label") for w in snap.get("workspaces", []) if w.get("workspace_id") == ws), None)
            mine = [p for r, p in trees if herdr_label(r, p.name) == label]
            tab = next((x.get("tab_id") for x in snap.get("panes", []) if x.get("pane_id") == os.environ["HERDR_PANE_ID"]), None)
            name = next((t.get("label") for t in snap.get("tabs", []) if tab and t.get("tab_id") == tab), "")
            if mine and helper_folder(name):  # a helper's pane: its own worktree, never its leader's
                mine = [p for p in [mine[0].parent / name] if p.is_dir()]
            if mine:
                return mine
        except (HerdrError, KeyError, TypeError, ValueError):
            pass
        return []  # in a pane grove cannot place: no worktree is allowed, never another agent's
    return [p for _, p in trees]


def cmd_feedback(a) -> None:
    """grove feedback: a report with pictures, filed as a GitHub issue (grove_feedback.py)."""
    code = sibling_module("grove_feedback").main(grove_module(), a)
    if code:
        raise SystemExit(code)


def cmd_send(a) -> None:
    """grove send <file> [--to <device>] [--note <text>]: a file to the user's phone with Taildrop (grove_send.py)."""
    send = sibling_module("grove_send")
    config = config_data().get("send")
    config = config if isinstance(config, dict) else {}
    secret = secret_module()
    by_hand = send.is_by_hand()

    def confirm(question: str) -> bool:
        try:
            return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            return False
    try:
        code = send.main(a, config, lambda what, detail, say=None: secret.approve(what, detail, say=say),
                         roots=None if by_hand else send_roots(), confirm=confirm if by_hand else None)
    except secret.SecretError as e:
        print(str(e), file=sys.stderr)
        code = e.code
    if code:
        raise SystemExit(code)


def cmd_approve(a) -> None:
    """grove approve: a yes from a paired device before a risky step (grove_secret.py). Exit 0 approved, 20 denied, 21 expired."""
    code = secret_module().main_approve(a)
    if code:
        sys.exit(code)


def cmd_secret(a) -> None:
    """grove secret run / get: a secret typed on the phone, or a 1Password one, through the bridge (grove_secret.py)."""
    grove_secret = secret_module()
    code = {"run": grove_secret.main_run, "get": grove_secret.main_get, "list": grove_secret.main_list,
            "forget": grove_secret.main_forget, "keep": grove_secret.main_keep,
            "kept": grove_secret.main_kept, "drop": grove_secret.main_drop, "backup": grove_secret.main_backup,
            "pair-browser": grove_secret.main_pair_browser, "passkeys": grove_secret.main_passkeys,
            "unpair-browser": grove_secret.main_unpair_browser}[a.action](a)
    if code:
        raise SystemExit(code)


def cmd_update(a) -> None:
    """grove update [--to <tag>] [--check]: update the engine to the newest release on the pack's channel or its held tag (grove_update.py)."""
    code = sibling_module("grove_update").main(grove_module(), a)
    if code:
        raise SystemExit(code)


def cmd_release(a) -> None:
    """grove release [<repo>] [<version>|patch|minor|major] [--dry-run]: plan a release and open its release PR (grove_release.py)."""
    code = sibling_module("grove_release").main(grove_module(), a)
    if code:
        raise SystemExit(code)


def cmd_schedule(a) -> None:
    """grove schedule add|list|run|pause|resume|remove|runs|approve|deny|tick: work on a timer or an event (grove_schedule.py)."""
    sibling_module("grove_schedule").main(grove_module(), a)


def cmd_device(a) -> None:
    """grove device add|list|remove|take|release: one agent at a time holds a test machine (grove_device.py)."""
    sibling_module("grove_device").main(grove_module(), a)


def cmd_bridge(a) -> None:
    """grove bridge setup|pair|status|logs|restart|uninstall: the bridge run from grove's own checkout, as a service (grove_bridge.py)."""
    sibling_module("grove_bridge").main(grove_module(), a)


def offer_herdr_machine(name: str, address: str) -> None:
    """After linking: ask once whether herdr's sidebar gets the machine too
    (herdr machine add, run here in the user's terminal: it may ask for SSH
    authentication). Silent without herdr or its `machine` command."""
    labels = herdr_machines()
    if labels is None or herdr_machine_of(name, labels):
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        dim(f"  To show it in herdr's sidebar too: herdr machine add --label {name} <ssh target>")
        return
    host = re.sub(r"^\w+://", "", address.strip()).split("/")[0].split(":")[0]
    try:
        answer = input(f"Also add {name} to herdr's sidebar (herdr machine add --label {name} {host}, over SSH)? [y/N] ")
    except EOFError:
        return
    if answer.strip().lower() not in ("y", "yes"):
        return
    code = subprocess.run([herdr_cli(), "machine", "add", "--label", name, host]).returncode
    (ok if code == 0 else warn)(f"{name} is in herdr's sidebar." if code == 0 else
                                f"herdr machine add failed (exit {code}); the bridge link is unaffected.")


def cmd_machine(a) -> None:
    """grove machine add <address> [--name <n>] | list | remove <name>: the machines peers.local.json links."""
    import asyncio
    gp = peers_module()
    path = gp.peers_path(grove_module())
    try:
        if a.action == "add":
            if not a.target:
                raise Fail("grove machine add <address>: paste the machine's tailnet address, e.g. lab.<tailnet>.ts.net")
            url, info = asyncio.run(gp.probe(a.target))
            peer = gp.add_machine(path, a.target, info, url, a.name)
            ok(f"Linked {peer.name} ({peer.url}), bridge protocol {info.get('protocol')}.")
            dim(f"  Saved in {path}; grove tui shows its rows.")
            offer_herdr_machine(peer.name, a.target)
        elif a.action == "remove":
            if not a.target:
                raise Fail("grove machine remove <name>")
            ok(f"Unlinked {gp.remove_machine(path, a.target)}.")
        else:
            peers, errors = gp.load_peers(path)
            for e in errors:
                warn(e)
            if not peers:
                print("No machine is linked. grove machine add <address> links one.")
                return
            seen = asyncio.run(gp.reachable([p for p in peers if p.enabled]))
            labels = herdr_machines()
            for p in peers:
                state = "unlinked (enabled: false)" if not p.enabled else ("reachable" if not seen[p.name] else "not reachable: " + seen[p.name])
                sidebar = "" if labels is None else ("  in herdr's sidebar" if herdr_machine_of(p.name, labels) else "  not in herdr's sidebar")
                print(f"{p.name}  {p.url}  {state}{sidebar}")
    except gp.Refused as e:
        raise Fail(str(e)) from None


def cmd_ui(a) -> None:
    """At a terminal, grove tui on its repos screen (the same, and more, full
    screen); with piped input, or without textual, the line-by-line menu."""
    if not REPOS_PATH.exists():
        raise Fail(f"{REPOS_PATH} not found.")
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            import grove_tui
        except ImportError as e:
            if e.name not in ("textual", "rich"):
                raise
            dim(f"(grove tui needs {e.name}; this is the line-by-line menu. Reinstall grove for the full screen: "
                f'uv tool install --editable --reinstall "{ENGINE_HOME}")')
        else:
            flags_announce()
            grove_tui.run(sys.modules[__name__], None, start="repos", classic=tui_classic(a))
            return
    try:
        ui_home()
    except UiQuit:
        pass


# --- dev-sandbox: this engine against a world of its own ------------------------

# Never passed into the sandbox: whatever points grove, git, gh, Jira, herdr or an agent at this
# machine's real accounts, folders or sessions.
SANDBOX_DROP_PREFIXES = ("GIT_", "GROVE_", "HERDR_", "JIRA_", "GH_", "XDG_")
SANDBOX_DROP = ("GITHUB_TOKEN", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "OneDrive", "OneDriveCommercial", "VIRTUAL_ENV")
SANDBOX_HERDR_STUB = (
    "import json, sys\n"
    "print(json.dumps({'error': {'code': 'server_not_running', 'message': 'grove dev-sandbox: no herdr here'}}), file=sys.stderr)\n"
    "sys.exit(1)\n")


def sandbox_git(env: dict, *args: str, cwd: Path) -> None:
    r = subprocess.run(["git", *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode:
        raise Fail(f"git {' '.join(args)} (building the sandbox): {(r.stderr or r.stdout).strip()}")


def sandbox_rmtree(path: Path) -> None:
    """Remove a sandbox, git's read-only object files on Windows included."""
    def writable(fn, p, exc):
        os.chmod(p, stat.S_IWRITE)
        fn(p)
    shutil.rmtree(path, **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))


def sandbox_build(root: Path) -> dict:
    """The world under root, and the environment to run this engine in. Built once: a kept sandbox
    is reused as it is. Its repos are the engine's example pack's (examples/pack/repos.example.json),
    each a bare origin of its own with one commit and a base clone under <dev>, so no URL is ever
    contacted and no real repo is touched."""
    dev, origin, home, bin_, pack = (root / n for n in ("dev", "origin", "home", "bin", "pack"))
    gitconfig = root / "gitconfig"
    env = {k: v for k, v in os.environ.items() if k not in SANDBOX_DROP and not k.startswith(SANDBOX_DROP_PREFIXES)}
    env.update({"GROVE_PACK": str(pack), "GROVE_DEV_ROOT": str(dev), "GROVE_USER_ENV": "0",
                "HOME": str(home), "USERPROFILE": str(home),
                "GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
                "GH_CONFIG_DIR": str(root / "gh-config"), "GH_NO_UPDATE_NOTIFIER": "1",
                "PATH": str(bin_) + os.pathsep + os.environ.get("PATH", ""), "PYTHONIOENCODING": "utf-8"})
    if not env.get("UV_CACHE_DIR") and (uv := shutil.which("uv")):  # HOME moves, uv's cache stays where it was
        r = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode == 0 and r.stdout.strip():
            env["UV_CACHE_DIR"] = r.stdout.strip()
    if (root / "ready").exists():
        return env
    example = ENGINE_DIR / "examples" / "pack"
    if not (example / "repos.example.json").is_file():
        raise Fail(f"{example} has no repos.example.json: the sandbox's repos are made from it. Run this from a checkout of the engine.")
    for d in (dev, origin, home, bin_):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copytree(example, pack, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "grove"))
    gitconfig.write_text("[user]\n\tname = grove dev-sandbox\n\temail = dev-sandbox@example.invalid\n"
                         "[init]\n\tdefaultBranch = main\n[advice]\n\tdetachedHead = false\n", encoding="utf-8")
    (bin_ / "herdr_stub.py").write_text(SANDBOX_HERDR_STUB, encoding="utf-8")
    if os.name == "nt":
        (bin_ / "herdr.bat").write_text(f'@"{sys.executable}" "%~dp0herdr_stub.py" %*\r\n', encoding="utf-8")
    else:
        (bin_ / "herdr").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/herdr_stub.py" "$@"\n', encoding="utf-8")
        (bin_ / "herdr").chmod(0o755)
    entries = []
    for e in read_json(example / "repos.example.json")["repos"]:
        name, bare, base = e["name"], origin / f"{e['name']}.git", dev / e["name"] / "main"
        sandbox_git(env, "init", "-q", "--bare", str(bare), cwd=root)
        base.parent.mkdir(parents=True, exist_ok=True)
        sandbox_git(env, "clone", "-q", str(bare), str(base), cwd=root)
        (base / "README.md").write_text(f"# {name}\n\nA repo of grove dev-sandbox: nothing here is real.\n", encoding="utf-8")
        (base / ".gitignore").write_text(".venv\n", encoding="utf-8")
        sandbox_git(env, "add", "-A", cwd=base)
        sandbox_git(env, "commit", "-q", "-m", "initial", cwd=base)
        sandbox_git(env, "push", "-q", "-u", "origin", "main", cwd=base)
        entries.append({**e, "url": str(bare)})
    (pack / "repos.json").write_text(json.dumps({"repos": entries}, indent=2) + "\n", encoding="utf-8")
    (root / "ready").write_text("1\n", encoding="utf-8")
    return env


def sandbox_home() -> Path:
    """Where kept sandboxes live: the user's own cache folder, never the shared temporary one, where
    another user could plant a folder of the predictable name."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "grove-dev-sandbox"


def sandbox_safe(path: Path) -> None:
    """Refuse a kept sandbox that is a link, or (POSIX) not this user's own."""
    if path.is_symlink():
        raise Fail(f"{path} is a symlink: not used as a sandbox. Remove it.")
    if path.exists() and hasattr(os, "getuid") and path.stat().st_uid != os.getuid():
        raise Fail(f"{path} is not yours: not used as a sandbox. Remove it.")


def sandbox_root(keep: bool) -> tuple[Path, bool]:
    """(the sandbox's folder, whether it is a kept one that already exists). A kept sandbox sits in
    the user's private cache folder (0700) at a name made from this engine's folder, so the next
    --keep run finds it; without --keep a fresh temporary folder (mkdtemp: private), removed after the run."""
    import hashlib, tempfile  # only this command needs them: not every command's start
    if keep:
        home = sandbox_home()
        sandbox_safe(home)
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        sandbox_safe(home)
        tag = hashlib.sha1(str(ENGINE_DIR).encode("utf-8")).hexdigest()[:8]
        root = home / tag
        sandbox_safe(root)
        return root, (root / "ready").exists()
    return Path(tempfile.mkdtemp(prefix="grove-dev-sandbox-")), False


def cmd_dev_sandbox(a) -> None:
    """Run this engine (the grove.py this is) against a throwaway dev root, state folder, git
    config and herdr, with example repos: the real ~/.grove, repos, git config and herdr session
    are never read or written. The arguments after -- are grove's own (default: info)."""
    root, reused = sandbox_root(a.keep)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    code = 0
    try:
        env = sandbox_build(root)
    except BaseException:
        if not reused:  # half built: it has no "ready" mark, so a kept one would never be reused
            sandbox_rmtree(root)
        raise
    try:
        args = list(a.args or []) or ["info"]
        engine = ENGINE_DIR / Path(__file__).name
        print(f"dev-sandbox: {'reusing' if reused else 'built'} {root}", flush=True)
        for what, where in (("engine", engine), ("pack", root / "pack"), ("dev root", root / "dev"),
                            ("state", root / "home" / ".grove"), ("git config", root / "gitconfig"),
                            ("repos' origins", root / "origin")):
            print(f"  {what + ':':<15}{where}", flush=True)
        print("  herdr:         none (a stub answers that no server runs)", flush=True)
        print(f"  running:       grove {' '.join(args)}", flush=True)
        code = subprocess.run([sys.executable, str(engine), *args], env=env, cwd=root / "dev").returncode
    finally:
        if a.keep:
            print(f"dev-sandbox: kept {root}; the next `grove dev-sandbox --keep` reuses it, and deleting the folder ends it.", flush=True)
        else:
            sandbox_rmtree(root)
    if code:
        sys.exit(code)


# --- arguments ----------------------------------------------------------------

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="grove", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", metavar="<command>")

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_, allow_abbrev=False)
        sp.set_defaults(fn=fn)
        return sp

    base_help = "cut the worktree from this branch (an integration branch, on origin or local) instead of main; recorded, so finish-ticket, publish-quick and remove use it"
    repo_help = "the repo: its folder under <dev>, as in repos.json or config.json"
    jira_help = "leave Jira alone (the skills move the ticket through the Jira MCP); without it, JIRA_EMAIL and JIRA_API_TOKEN move it"
    force_help = "remove it even if unmerged or with uncommitted changes, discarding them"
    holders_help = "stop the processes (or close the herdr panes) holding it open: claude, node, shells and idle ssh tunnels only"
    from_branch_help = ("continue the branch as origin has it, pushed from another machine (grove handoff there), instead of "
                        "cutting a new one; its claude is briefed with the hand-over: its commits, and --note")
    model_help = ("the model its agent starts on (Claude Code: opus, sonnet, haiku, fable, or a full id; OpenCode: provider/model); "
                  "default: config.json's \"model\" for the default agent, else the agent's own")
    agent_help = (f"the agent started in its herdr workspace, one of {', '.join(AGENTS)} or a custom one (\"customAgents\") that this grove offers "
                  "(pack.json's \"agents\"); default: the one started there before, else config.json's \"agent\", "
                  "else the pack's first")
    mode_help = f"the permission mode its agent starts in: {MODE_HELP}; default: the one set there last, else the repo's policy \"agentMode\", else the agent's own"
    profile_help = ("named brief profile from repo .grove/profiles/, pack profiles/ or ~/.config/grove/profiles/: "
                    "prepended ahead of --prompt in ~/.grove/briefs/ with optional safe workspace env defaults; "
                    "default: repo policy \"briefProfile\" or config.json; 'none' disables the default")
    sp = add("new-ticket", cmd_new_ticket, "start a ticket")
    sp.add_argument("repo", help=repo_help)
    sp.add_argument("ticket", help="PROJ-XXXX for a Jira-tracked repo; GH-12, #12 or 12 for a GitHub-tracked one")
    sp.add_argument("shortname", nargs="?", help="2-4 PascalCase words joined by hyphens; for a GitHub issue, made from its title if left out")
    sp.add_argument("--base", metavar="<branch>", help=base_help)
    sp.add_argument("--no-jira", action="store_true", help=jira_help)
    sp.add_argument("--model", metavar="<model>", help=model_help)
    sp.add_argument("--prompt", metavar="<text>", help="the task, added to what its agent is told when it starts (grove schedule uses it)")
    sp.add_argument("--profile", metavar="<name>", help=profile_help)
    sp.add_argument("--mode", metavar="<mode>", choices=MODES, help=mode_help)
    sp.add_argument("--agent", metavar="<agent>", help=agent_help)
    sp.add_argument("--no-code", action="store_true",
                    help="a no-code ticket (configuration, investigation, admin): its notes in the repo's ticketsFolder, "
                         "and its claude briefed to do the work, record it in the ticket and keep a Confluence page current")
    sp.add_argument("--note", metavar="<text>", help="with --no-code: added to its claude's brief; with --from-branch: the hand-over note")
    sp.add_argument("--epic", metavar="<epic>",
                    help="this ticket's branch is the epic's integration branch (recorded as branch.<name>.grove-epic): "
                         "the epic's other children started without --base are cut from it")
    sp.add_argument("--from-branch", action="store_true", help=from_branch_help + "; without a ShortName, origin's one branch for the key")
    machine_args(sp)
    sp = add("new-quick", cmd_new_quick, "start a quick change")
    sp.add_argument("repo", help=repo_help); sp.add_argument("shortname", help="the change's name: the worktree and branch are quick-<shortname>")
    sp.add_argument("--base", metavar="<branch>", help=base_help)
    sp.add_argument("--model", metavar="<model>", help=model_help)
    sp.add_argument("--prompt", metavar="<text>", help="the task, added to what its agent is told when it starts (grove schedule uses it)")
    sp.add_argument("--profile", metavar="<name>", help=profile_help)
    sp.add_argument("--mode", metavar="<mode>", choices=MODES, help=mode_help)
    sp.add_argument("--agent", metavar="<agent>", help=agent_help)
    sp.add_argument("--from-branch", action="store_true", help=from_branch_help)
    sp.add_argument("--note", metavar="<text>", help="with --from-branch: the hand-over note (what is left), in its claude's brief")
    sp.add_argument("--ephemeral", action="store_true",
                    help="mark this quick worktree ephemeral (branch.<name>.grove-ephemeral = true): grove close removes it automatically when clean with no commits ahead of its base, and grove gc cleans it up")
    machine_args(sp)
    sp = add("pins", cmd_pins, "pins and names of the agents here, shared by grove tui and the phone app, and the order by use")
    sp.add_argument("action", nargs="?", default="list", choices=("list", "pin", "unpin", "name", "open", "import"),
                    help="default: list")
    sp.add_argument("repo", nargs="?", help="with pin, unpin, name, open: the worktree's repo (or use --pane)")
    sp.add_argument("folder", nargs="?", help="with a repo: the worktree's folder")
    sp.add_argument("--pane", metavar="<pane>", help="the agent in this herdr pane, instead of <repo> <folder>")
    sp.add_argument("--name", metavar="<text>", help="with name: the name to give; an empty one takes it away")
    sp.add_argument("--items", metavar="<json>", help="with import: a phone's pins and names, a JSON list of {pane, session, name, pinned}; grove's own win")
    sp.add_argument("--json", action="store_true", help="as one JSON document on stdout")
    sp = add("helper", cmd_helper, "helpers of the task you are on: agents doing part of its work, merged into its branch")
    sp.add_argument("action", nargs="?", choices=("start", "list", "stop", "merge", "remove", "limit",
                                                  "ask", "report", "tell", "answer", "messages"), help="default: list")
    sp.add_argument("name", nargs="?", help="the helper's name (start, stop, merge, remove, tell, answer); with limit: a number, "
                                            "or default; with ask, report: the message (- for stdin)")
    sp.add_argument("text", nargs="?", help="with tell, answer: the message (- for stdin)")
    sp.add_argument("--task", metavar="<text>", help="with start: its part of the work")
    sp.add_argument("--task-file", metavar="<file>", help="with start: --task from a file (- for stdin)")
    sp.add_argument("--model", metavar="<model>", help="with start: " + model_help)
    sp.add_argument("--mode", metavar="<mode>", choices=MODES, help="with start: a permission mode no higher than the leader's; default: the leader's")
    sp.add_argument("--profile", metavar="<name>", help="with start: " + profile_help)
    sp.add_argument("--leader", metavar="<repo>/<folder>", help="the task whose helpers; default: the worktree this runs in")
    sp.add_argument("--json", action="store_true", help="with list, messages: as one JSON document")
    sp.add_argument("--force", action="store_true", help="with remove: remove it even with unmerged commits or uncommitted changes, discarding them")
    sp = add("load", cmd_load, "this machine's load (memory available, agents running, CPU) and whether it has room for one more")
    sp.add_argument("--json", action="store_true", help="as one JSON document on stdout, as board --json's \"load\"")
    sp = add("queue", cmd_queue, "the starts waiting for a machine with room: list, run [--watch], remove <id>, clear")
    sp.add_argument("action", nargs="?", choices=("list", "run", "remove", "clear"), help="default: list")
    sp.add_argument("id", nargs="?", help="with remove: the # of the start")
    sp.add_argument("--watch", action="store_true", help="with run: keep going, starting each as room frees up, until the queue is empty")
    sp.add_argument("--json", action="store_true", help="with list: as one JSON document")
    sp = add("handoff", cmd_handoff, "check a change can be continued on another machine (clean, pushed) and print the command for it there")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither argument, the worktree it runs in")
    sp.add_argument("target", nargs="?", metavar="folder", help="PROJ-XXXX[-Name], GH-12[-Name] or quick-<Name>; with this alone, a folder of the repo it runs in")
    sp.add_argument("--note", metavar="<text>", help="what is left: put in the command, as the hand-over note its claude there is briefed with")
    sp.add_argument("--agent", metavar="<agent>", help=f"continue there with this agent ({', '.join(AGENTS)}), its conversation so far carried in the hand-over note")
    sp.add_argument("--budget", type=int, metavar="<chars>", help=f"with --agent: the most characters of conversation carried (default {HANDOFF_BUDGET})")
    sp.add_argument("--json", action="store_true", help="as one JSON document on stdout, a refusal too ({\"ok\": false, \"why\": ...}), for a program such as grove-mobile")
    sp = add("switch-agent", cmd_switch_agent, "stop the agent in a worktree's herdr workspace and start another kind there, briefed with what was done and said")
    sp.add_argument("repo", nargs="?", help=repo_help)
    sp.add_argument("target", nargs="?", metavar="folder", help="PROJ-XXXX[-Name], GH-12[-Name] or quick-<Name>; with neither, the worktree it runs in")
    sp.add_argument("agent", nargs="?", metavar="agent", help=f"the agent to switch to: {', '.join(AGENTS)} (those this grove offers)")
    sp.add_argument("--model", metavar="<model>", help="the new agent's model")
    sp.add_argument("--budget", type=int, metavar="<chars>", help=f"the most characters of conversation in the switch note (default {SWITCH_BUDGET})")
    sp.add_argument("--force", action="store_true", help="switch even while the agent is working or waiting at a prompt")
    sp.add_argument("--note-only", action="store_true", help="write the switch note and print its prompt; stop and start nothing (works outside herdr)")
    sp = add("switch", cmd_switch, "carry a worktree or Desk session across agent providers or accounts with a handoff brief")
    sp.add_argument("target", nargs="?", metavar="worktree|desk",
                    help="the worktree (<repo>/<folder>, unique folder/ticket key, or path) or 'desk'; omitted in single mode: current worktree or desk")
    sp.add_argument("--from", dest="from_agent", metavar="<agent>",
                    help="bulk mode: switch all active sessions currently running this agent")
    sp.add_argument("--to", dest="to_agent", required=True, metavar="<agent>",
                    help="target agent provider (claude, agy, opencode, codex, or customAgents)")
    sp.add_argument("--account", metavar="<name>",
                    help="target account name from config.json \"accounts\" (or \"default\")")
    sp.add_argument("--scope", metavar="<scope>",
                    help="with --from: only repos in this scope (e.g. work, personal)")
    sp.add_argument("--repo", metavar="<repo>",
                    help="with --from: only worktrees of this repo")
    sp.add_argument("--limited", action="store_true",
                    help="with --from: only sessions whose outgoing pane is rate/quota-limited")
    sp.add_argument("--yes", "-y", action="store_true",
                    help="skip cross-scope warning timeout and non-interactive confirmations")
    sp.add_argument("--model", metavar="<model>", help="target agent's model")
    sp.add_argument("--wait", type=float, default=SWITCH_SETTLE_TIMEOUT, metavar="<seconds>",
                    help=f"seconds to wait for active edits to settle before switching (default {int(SWITCH_SETTLE_TIMEOUT)})")
    sp.add_argument("--budget", type=int, metavar="<chars>",
                    help=f"maximum characters of session context / pane tail in handoff.md (default {SWITCH_BUDGET})")
    sp = add("failover", cmd_failover, "opt-in: move sessions whose agent hit a usage limit to the next one in config.json's \"failover\" rules, and back")
    sp.add_argument("--watch", action="store_true", help="keep sweeping, every --interval seconds")
    sp.add_argument("--interval", type=float, default=60.0, metavar="<seconds>", help="with --watch: seconds between sweeps (default 60, at least 5)")
    sp.add_argument("--dry-run", action="store_true", help="say what would move; touch nothing")
    sp.add_argument("--status", action="store_true", help="the open hand-backs and the last failovers (the timeline)")
    sp.add_argument("--json", action="store_true", help="as JSON, for the TUI or Bridge")
    sp = add("state", cmd_state, "the state file the agent that has the work keeps up to date: show, path, or set (replace it from stdin)")
    sp.add_argument("action", nargs="?", choices=["show", "path", "set"], default="show")
    sp.add_argument("--target", metavar="worktree|desk", help="another one than the one this runs in (<repo>/<folder>, path or 'desk')")
    sp = add("timeline", cmd_timeline, "the moves between agents and accounts, one thread per Desk or worktree")
    sp.add_argument("target", nargs="?", metavar="worktree|desk", help="only this one (<repo>/<folder>, unique folder/key, path or 'desk')")
    sp.add_argument("--json", action="store_true", help="as JSON, for the TUI or Bridge")
    sp = add("remove", cmd_remove, "remove a worktree: a ticket's or quick change's after merge, or a review checkout")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither argument, the worktree it runs in")
    sp.add_argument("target", nargs="?", metavar="folder",
                    help="PROJ-XXXX[-Name], GH-12[-Name], quick-<Name> or review-PR<N> (or PR<N>); with this alone, a folder of the repo it runs in")
    sp.add_argument("--force", action="store_true", help=force_help); sp.add_argument("--close-holders", action="store_true", help=holders_help)
    sp.add_argument("--no-jira", action="store_true", help=jira_help)
    for name, fn, what, what_help in (("remove-ticket", cmd_remove_ticket, "ticket", "PROJ-XXXX, GH-12 or quick-<ShortName>"),
                                      ("remove-quick", cmd_remove_quick, "shortname", "the quick change's ShortName")):
        sp = add(name, fn, "the same as remove, by key or ShortName")
        sp.add_argument("repo", help=repo_help); sp.add_argument(what, help=what_help)
        sp.add_argument("--force", action="store_true", help=force_help); sp.add_argument("--close-holders", action="store_true", help=holders_help)
        if name == "remove-ticket":
            sp.add_argument("--no-jira", action="store_true", help=jira_help)
    sp = add("gc", cmd_gc, "find and remove clean, closed worktrees that are merged or ephemeral (dry-run by default; pass --yes to remove)")
    sp.add_argument("repo", nargs="?", help="only this repo (default: every repo under <dev>)")
    sp.add_argument("--dry-run", action="store_true", help="preview what would be removed without changing anything (the default unless --yes is passed)")
    sp.add_argument("--yes", "-y", action="store_true", help="remove the eligible worktrees and their local branches")
    sp.add_argument("--ephemeral-only", action="store_true", help="only consider worktrees marked --ephemeral (branch.<name>.grove-ephemeral = true)")
    skip_pre_help = "do not run the repo's preFinish check (only when the user says so); it is recorded in the PR body"
    anyway_help = "push although a commit is not by the repo's identity (only when the user says so)"
    sp = add("publish", cmd_publish, "push a quick change or a no-code ticket straight to main (or its recorded base), no PR: directPush repos only")
    sp.add_argument("repo", help=repo_help)
    sp.add_argument("folder", help="quick-<Name>, or a no-code ticket's PROJ-XXXX[-Name] / GH-12[-Name]")
    sp.add_argument("--anyway", action="store_true", help=anyway_help)
    sp.add_argument("--skip-pre-finish", action="store_true", help=skip_pre_help)
    sp = add("publish-quick", cmd_publish_quick, "the same as publish, for a quick change by its ShortName")
    sp.add_argument("repo", help=repo_help); sp.add_argument("shortname", help="the quick change's ShortName")
    sp.add_argument("--anyway", action="store_true", help=anyway_help)
    sp.add_argument("--skip-pre-finish", action="store_true", help=skip_pre_help)
    sp = add("pre-finish", cmd_pre_finish, "run the repo's preFinish check (policy) in a worktree before pushing; non-zero when it fails")
    sp.add_argument("path", nargs="?", help="the worktree (default: the current folder's checkout)")
    sp.add_argument("--skip-pre-finish", action="store_true", help=skip_pre_help)
    sp = add("account", cmd_account, "the AI subscription accounts in config.json (\"accounts\"), which repos use each and whether each is signed in; login <account> signs one in")
    sp.add_argument("action", nargs="?", choices=["list", "login"], help="list (the default), or login")
    sp.add_argument("name", nargs="?", help="the account to sign in")
    sp.add_argument("--json", action="store_true", help="each account's agent and own state folder, as JSON")
    sp = add("check-identity", cmd_check_identity, "refuse a branch with a commit whose author or committer email is not its repo's identity (config.json \"identities\"), or that breaks its policy commitRules (sign-off, no AI trailers)")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither argument, the worktree it runs in")
    sp.add_argument("folder", nargs="?", help="the worktree's folder")
    sp.add_argument("--anyway", action="store_true", help=anyway_help)
    sp = add("new-review", cmd_new_review, "check out someone else's PR to review it (again: move it to the PR's new head)")
    sp.add_argument("repo", help=repo_help); sp.add_argument("pr", help="the PR's number: 401, #401 or PR401")
    sp.add_argument("--pr-repo", metavar="<owner>/<name>", help="the GitHub repo the PR is on, when not the repo's PRs' (a fork's, or its upstream)")
    sp.add_argument("--model", metavar="<model>", help=model_help)
    sp.add_argument("--mode", metavar="<mode>", choices=MODES, help=mode_help)
    sp.add_argument("--agent", metavar="<agent>", help=agent_help)
    sp = add("review-press", cmd_review_press, "what pressing Run full review does: label the PR full-review so the watcher queues the full review")
    sp.add_argument("repo", nargs="?", help=repo_help); sp.add_argument("pr", nargs="?", help="the PR's number")
    sp.add_argument("--sha", metavar="<sha>", help="only while the PR is still at this commit")
    sp.add_argument("--webhook", action="store_true", help="read a check_run webhook from stdin instead (the bridge passes it), verified by --signature and GROVE_REVIEW_WEBHOOK_SECRET")
    sp.add_argument("--signature", metavar="sha256=<hex>", help="the webhook's X-Hub-Signature-256")
    sp = add("review-record", cmd_review_record, "per repo: PRs triage would have skipped or light-reviewed, and how many the full review requested changes on")
    sp.add_argument("repo", nargs="?", help="only this repo (default: every repo in the record)")
    sp = add("review", cmd_review, "review a PR in bot mode (autoReview repos): print the verdict, post it only with --post")
    sp.add_argument("repo", help=repo_help); sp.add_argument("pr", help="the PR's number: 401, #401 or PR401")
    sp.add_argument("--post", action="store_true", help="post the review (default: a dry run that prints it): as the GitHub App when config.json has reviewApp, else a plain comment")
    sp.add_argument("--pr-repo", metavar="<owner>/<name>", help="the GitHub repo the PR is on, when not the repo's PRs'")
    sp.add_argument("--expect-head", metavar="<sha>", help="review only if the PR is at this commit (the schedule watcher passes the head its run was queued for)")
    sp.add_argument("--again", action="store_true", help="the schedule watcher's second look: a head whose one review asked for changes while CI was not green, and whose checks have all passed since, gets one more full review")
    sp = add("remove-review", cmd_remove_review, "the same as remove, by PR number")
    sp.add_argument("repo", help=repo_help); sp.add_argument("pr", help="the PR's number")
    sp.add_argument("--force", action="store_true", help=force_help); sp.add_argument("--close-holders", action="store_true", help=holders_help)
    sp = add("add-repo", cmd_add_repo, "work with a repo on this machine")
    sp.add_argument("name", help="the repo's name, its folder under <dev>")
    sp.add_argument("url", nargs="?", help="its clone URL (default: an existing clone's origin"
                    + (f", else https://github.com/{GITHUB_ORG}/<name>.git)" if GITHUB_ORG else ")"))
    sp.add_argument("--scope", choices=["work", "personal"], help="a new repo's scope (default work)")
    sp.add_argument("--no-tracker", action="store_true", help="the same as --tracker none")
    sp.add_argument("--tracker", metavar="jira:<PROJECT>|github:<owner>/<name>|none", help=f"a new repo's ticket tracker (default {tracker_label(default_policy()['tracker'])})")
    sp.add_argument("--default-change", choices=["ticket", "quick"], help="what a change is unless asked otherwise (no tracker: always quick)")
    sp.add_argument("--direct-push", action="store_true", help="a quick change may skip the PR (publish-quick)")
    sp.add_argument("--share", action="store_true", help="add it to repos.json for everyone (opens a PR), not only to repos.local.json")
    sp = add("tickets", cmd_tickets, "list worktrees")
    sp.add_argument("repo", nargs="?", help="only this repo")
    sp = add("board", cmd_board, "worktrees with herdr agent state and ticket / PR status")
    sp.add_argument("repo", nargs="?", help="only this repo")
    sp.add_argument("--json", action="store_true", help="the whole board as one JSON document on stdout (what grove tui reads: "
                                                        "rows, review requests, my PRs), for a program such as grove-mobile")
    sp.add_argument("--local", action="store_true", help="with --json: only worktrees, git and herdr, nothing over the network "
                                                         "(no gh, no Jira): fast, for frequent reads")
    sp = add("epic", cmd_epic, "an epic's steps (its Jira children, or a GitHub epic issue's task list and sub-issues) with status, worktree, agent and PR, and its integration branch; "
                               "--link records that branch, --start / --add / --merge / --done work its steps, --sync-pr mirrors "
                               "the plan in the integration PR")
    sp.add_argument("epic", nargs="?",
                    help="the epic's key, PROJ-10138, or GH-33 for a GitHub-tracked repo's issue (owner/name#33 for one of any repo grove "
                         "knows: its steps may be issues of other repos); left out, the epic of the checkout it runs in (its integration branch or a step)")
    sp.add_argument("--link", nargs="?", const="", metavar="<branch>",
                    help="record <branch> (a worktree's folder, branch or ticket key; default: the checkout it runs in) as the epic's "
                         "integration branch: new-ticket then cuts the epic's other children from it")
    sp.add_argument("--unlink", action="store_true", help="forget the epic's integration branch (the branch itself is untouched)")
    sp.add_argument("--repo", metavar="<repo>", help="the repo the integration branch is in (default: the checkout it runs in; "
                                                     "to show an epic, whichever repo records it)")
    sp.add_argument("--start", nargs="+", metavar=("<step>", "<ShortName>"),
                    help=f"start a step: its worktree cut from the integration branch, Jira {STATUS['start']}, a herdr workspace whose "
                         "claude gets the step's brief (ShortName default: from its summary); refused for a key that is no "
                         "child, the branch ticket, or a step waiting on one not Done; a step started already is focused")
    sp.add_argument("--add", metavar="<summary>",
                    help="add a step: a child Task of the epic created in Jira (Backlog, assigned to you, the epic's labels, "
                         "else a sibling's, the Why / What / Done when template), then the integration PR's Plan updated")
    sp.add_argument("--after", metavar="<step>", help="with --add: the step it comes after: ranked right after it, and a Blocks "
                                                      "link from it (the new step waits on it)")
    sp.add_argument("--why", metavar="<text>", help="with --add: the description's Why (default: a step of the epic)")
    sp.add_argument("--what", metavar="<text>", help="with --add: the description's What, a line per bullet (default: the summary)")
    sp.add_argument("--done-when", metavar="<text>", help="with --add: the description's Done when, a line per bullet; "
                                                          "\"Merged into <the integration branch>.\" is always added")
    sp.add_argument("--label", action="append", metavar="<label>", help="with --add: a label besides the epic's (repeatable); "
                                                                         "needed when neither the epic nor a child carries one")
    sp.add_argument("--merge", metavar="<step>",
                    help="merge the step's PR into the integration branch (a merge commit, its branch kept), pull the branch "
                         "in its worktree, the step to Done, the integration PR's Plan updated; refused for a draft, conflicts, "
                         "failing checks, changes requested, and (without --anyway) not approved or checks running")
    sp.add_argument("--done", metavar="<step>", help="the step to Done in Jira, nothing else: a step done on the integration branch "
                                                     "itself, with no PR of its own")
    sp.add_argument("--sync-pr", action="store_true", help="write the plan (the epic, each step with its status and PR, the merge "
                                                           "order) into the integration PR's body, as its ## Plan section")
    sp.add_argument("--anyway", action="store_true", help="with --start: start a step that waits on one not Done, or is Done; "
                                                          "with --merge: merge one not approved or with checks running; "
                                                          "with --done: a step whose PR is open")
    sp.add_argument("--no-jira", action="store_true", help="with --start: leave the step's Jira status as it is")
    sp.add_argument("--model", metavar="<model>", help="with --start: " + model_help)
    sp.add_argument("--mode", metavar="<mode>", choices=MODES, help="with --start: " + mode_help)
    sp.add_argument("--agent", metavar="<agent>", help="with --start: " + agent_help)
    sp.add_argument("--json", action="store_true", help="the plan as JSON (what grove tui's epic screen reads)")
    sp = add("tui", cmd_tui,"the board, live, for a person at a terminal: worktrees, agents, tickets, PRs; start, open, finish and remove work; repos")
    sp.add_argument("repo", nargs="?", help="only this repo")
    sp.add_argument("--classic", action="store_true", help=CLASSIC_HELP)
    sp.add_argument("--simple", action="store_true", help=SIMPLE_HELP)
    sp = add("flags", cmd_flags, "opt-in changes: see, turn on and off (a screen; list, on, off, auto for scripts)")
    sp.add_argument("action", nargs="?", choices=["list", "on", "off", "auto"], help="list (the default without a terminal), on <key>, off <key>, auto on|off")
    sp.add_argument("target", nargs="?", metavar="key", help="on, off: the flag's key; auto: on or off")
    sp.add_argument("--json", action="store_true", help="list: the flags as JSON (version 1)")
    sp = add("open", cmd_open, "switch to a worktree's herdr workspace, or open one there with claude (inside herdr)")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither argument, the worktree it runs in")
    sp.add_argument("target", nargs="?", metavar="folder", help="the worktree's folder, or a ticket key naming one (PROJ-9756)")
    sp.add_argument("--model", metavar="<model>", help=model_help)
    sp.add_argument("--mode", metavar="<mode>", choices=MODES, help=mode_help)
    sp.add_argument("--agent", metavar="<agent>", help=agent_help)
    sp.add_argument("--no-focus", action="store_true", help="open it without switching to it; one already open is left as it is")
    sp.add_argument("--prompt", metavar="<text>", help="a message for its agent: its first one when it starts, else typed into the idle agent already there")
    sp.add_argument("--prompt-file", metavar="<file>", help="--prompt from a file (- for stdin), for a plugin delivering a resume prompt")
    sp.add_argument("--profile", metavar="<name>", help=profile_help)
    sp.add_argument("--wait", type=int, metavar="<seconds>", default=0, help="with a prompt: wait up to this long for a busy agent to be idle, instead of refusing")
    sp.add_argument("--machine", metavar="<name>", help="the worktree is on a linked machine saved in herdr's sidebar: focus its workspace there (grove machine add offers the link)")
    sp = add("nudge", cmd_nudge, "post a review reminder on one of your PRs (gh pr comment) and record it; grove tui drafts it")
    sp.add_argument("repo", help="the repo: its name here, or <owner>/<name>")
    sp.add_argument("number", type=int, help="the PR's number")
    sp.add_argument("--message", metavar="<text>", help="the comment's text (grove tui drafts it: the reviewers by @login, the wait)")
    sp = add("done", cmd_done, "move Jira tickets to Done once their PR merged, leaving any worktree (needs a Jira token)")
    sp.add_argument("tickets", nargs="+", metavar="ticket", help="a Jira key, PROJ-10145; several at once")
    sp = add("close", cmd_close, "close a worktree's herdr workspace, leaving the worktree: park a change waiting on review (inside herdr)")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither argument, the worktree it runs in")
    sp.add_argument("target", nargs="?", metavar="folder", help="the worktree's folder, or a ticket key naming one (PROJ-9756)")
    sp = add("model", cmd_model, "the model each open worktree's claude runs and the default new ones start on; switch one; set the default")
    sp.add_argument("model", nargs="?", help="switch a claude to this model: /model typed into it (idle only), or a new workspace's claude starts on it")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither, the worktree it runs in")
    sp.add_argument("target", nargs="?", metavar="folder", help="the worktree's folder, or a ticket key naming one (PROJ-9756)")
    sp.add_argument("--default", metavar="<model>|none", help="set config.json's \"model\", what every claude grove starts gets; none drops it")
    sp = add("mode", cmd_mode, "each open worktree's agent and its permission mode; switch one to ask, edits, auto or full")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither, the worktree it runs in")
    sp.add_argument("target", nargs="?", metavar="folder", help="the worktree's folder, or a ticket key naming one (PROJ-9756)")
    sp.add_argument("mode", nargs="?", help=f"the mode to switch its agent to: {MODE_HELP}; "
                                            "left out, the worktrees' agents with their modes and their repos' defaults")
    sp = add("deps", cmd_deps, "apply the worktree setup again to a worktree that exists: its .venv, copies, npm install")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither argument, the worktree it runs in")
    sp.add_argument("target", nargs="?", metavar="folder", help="the worktree's folder, or a ticket key naming one (PROJ-9756)")
    sp = add("task", cmd_task, "run one of this repo's tasks in the checkout it runs in; with no name, list them")
    sp.add_argument("--on", metavar="<machine>", help="run it on a linked machine (peers.local.json) at this checkout's pushed commit: its output streams back, "
                                                     "and the files its sidecar <name>.json lists (\"outputs\") are copied into main's data/remote/<folder>/. Before the name")
    sp.add_argument("name", nargs="?", help="the task: a script <repo>/<name>.<ext> in config.json's \"tasks\" folders or the pack's tasks/")
    sp.add_argument("args", nargs=argparse.REMAINDER, help="passed to the task")
    sp = add("remote-task", cmd_remote_task, "what a linked machine's grove task --on runs here, through the bridge: the task in a checkout of a pushed commit, output and files on stdout")
    sp.add_argument("repo", help="the repo")
    sp.add_argument("commit", help="the full 40-character hash")
    sp.add_argument("name", help="the task")
    sp.add_argument("--output", action="append", default=[], metavar="<path>", help="a file the task makes, sent back when it succeeds (repeatable)")
    sp.add_argument("--branch", metavar="<branch>", help="names the checkout (build-<branch>)")
    sp.add_argument("args", nargs=argparse.REMAINDER, help="passed to the task")
    sp = add("serve", cmd_serve, "start this checkout's app: its serve task, or the repo's own (.wp-env.json, compose file, package.json dev)")
    sp.add_argument("args", nargs=argparse.REMAINDER, help="passed to it")
    sp = add("stop", cmd_stop, "stop what grove task / grove serve runs in a checkout: Ctrl+C in its herdr pane, else its processes ended")
    sp.add_argument("repo", nargs="?", help=repo_help + "; with neither argument, the checkout it runs in")
    sp.add_argument("target", nargs="?", metavar="folder", help="the checkout's folder: a worktree, or main")
    sp.add_argument("--task", metavar="<name>", help="only this task (default: every one running there)")
    sp = add("holders", cmd_holders, "processes holding a folder")
    sp.add_argument("path", help="the folder, e.g. a worktree")
    sp = add("policy", cmd_policy, "each repo's policy (repos.local.json, repos.json) and worktree setup (built-in, profile, config.json); with --set, --reset, --share or --here, change one repo's")
    sp.add_argument("repo", nargs="?", help="only this repo")
    sp.add_argument("--init-local", action="store_true",
                    help="write repos.local.json from repos.example.json if there is none, fill in keys repos.json used to give, "
                         "and move config.json's old repo entries into it")
    sp.add_argument("--set", action="append", metavar="key=value",
                    help="change the repo's scope, tracker, defaultChange, directPush, protected, autoReview, ticketsFolder, agentMode, commitRules, preFinish (a command, or none), briefProfile (a brief profile name, or none) or release (a JSON section, or none) in repos.local.json: its entry, or "
                         "for a repos.json repo an override (this environment only); repeatable")
    sp.add_argument("--reset", action="store_true", help="drop the repo's repos.local.json override: repos.json applies as committed")
    sp.add_argument("--share", action="store_true", help="propose --set's values for everyone instead: a repos.json PR (quick-Policy-<repo>)")
    sp.add_argument("--here", choices=["on", "off"], help="work with the repo in this environment or not (config.json); nothing is cloned or deleted")
    sp = add("setup", cmd_setup, "lay down / inspect / capture this machine's setup")
    sp.add_argument("action", nargs="?", default="status", choices=["status", "install", "capture"],
                    help="status (default): what install would change, writing nothing; install: copy CLAUDE.md, the skills and git config into place and clone missing base clones; capture: copy live edits back into this checkout (from a worktree only)")
    sp = add("info", cmd_info, "who this grove is: its name, environment, machine, pack, version, the JSON it speaks and what it can do here")
    sp.add_argument("--json", action="store_true", help="as one JSON document on stdout (the \"grove\" object board --json and epic --json "
                                                        "carry), for a program such as grove-mobile; no network")
    sp.add_argument("--name", metavar="<text>|none", help="set this grove's display name (config.json's \"name\"); none: the default, "
                                                          "\"<host> (<environment>)\"")
    sp = add("triage", cmd_triage, "when grove misbehaves: gather its state and logs, and start an agent that finds the cause and drafts an issue")
    sp.add_argument("text", nargs="*", help="what went wrong, in your words (optional)")
    sp.add_argument("--no-agent", action="store_true", help="only gather the snapshot (~/.grove/triage/<stamp>/snapshot.md); start no agent")
    sp.add_argument("--json", action="store_true", help="what was made as one JSON document on stdout, for a program such as the bridge")
    sp.add_argument("--model", help=model_help)
    sp.add_argument("--agent", help=agent_help)
    sp = add("feedback", cmd_feedback, "report a problem or suggest something, with pictures, as a public GitHub issue on grove (or the phone app): shows the whole report and asks first")
    sp.add_argument("text", nargs="*", help="what is wrong or what you would like; without it, in a terminal, grove asks")
    sp.add_argument("--title", metavar="<text>", help="the issue's title (default: the text's first line)")
    kind = sp.add_mutually_exclusive_group()
    kind.add_argument("--bug", action="store_true", help="say it is a bug")
    kind.add_argument("--idea", action="store_true", help="say it is an idea")
    sp.add_argument("--app", action="store_true", help="file it for the phone app (bareridge/grove-mobile) instead of grove (bareridge/grove)")
    sp.add_argument("--screenshot", action="append", metavar="<path>", help="a picture to attach (PNG, JPEG or WebP, up to 10 MB); repeatable, at most 6. Sent as a copy without its metadata")
    sp.add_argument("--text-only", action="store_true", help="leave the pictures out")
    sp.add_argument("--dry-run", action="store_true", help="only show the report: nothing is sent")
    sp.add_argument("--yes", action="store_true", help="file it without asking: for a caller that already asked the user")
    sp.add_argument("--check", action="store_true", help="only say whether a report can be sent from here (gh, its login, pictures) and where to")
    sp.add_argument("--json", action="store_true", help="the result as one JSON document on stdout, for a program such as the bridge")
    sp.add_argument("--request", metavar="<id>", help="an id of 8 to 64 letters, digits, _ or -: the same id sent again is not filed twice")
    sp = add("approve", cmd_approve, "ask a paired phone (or desktop passkey) for a yes before a risky step; exits 0 approved, 20 denied, 21 expired")
    sp.add_argument("what", metavar="what", help="what is to be approved, one line (the card's title)")
    sp.add_argument("--detail", metavar="<text>", help="more for the card: the board, the command, what could go wrong")
    sp.add_argument("--reason", metavar="<text>", help="why now")
    sp.add_argument("--timeout", default="10m", metavar="<time>", help="how long to wait for an answer: 90s, 10m, 1h (default 10m, 10s to 1h)")
    sp = add("secret", cmd_secret, "an agent's way to a secret the user types on their phone, end to end encrypted to the asking process; never printed")
    ssub = sp.add_subparsers(dest="action", metavar="run|get|list|forget|keep|kept|drop|backup|pair-browser|passkeys|unpair-browser", required=True)
    reason_help = "what it is for, shown on the phone with the request"
    ssp = ssub.add_parser("run", allow_abbrev=False, help="run a command with secrets in its environment only")
    ssp.add_argument("--env", action="append", metavar="NAME[=label]", help="a variable, and what the phone calls it (or NAME=op://vault/item/field, the 1Password form); repeatable")
    ssp.add_argument("--reason", metavar="<text>", help=reason_help)
    ssp.add_argument("--no-stored", action="store_true", help="always ask for the value to be typed, even where the Grove vault remembers it")
    ssp.add_argument("--file", action="store_true", help="ask the phone for a file (it may still send text); a text file goes in the environment, a binary one is refused (use get --to-file)")
    ssp.add_argument("command", nargs=argparse.REMAINDER, help="after --: the command")
    ssp = ssub.add_parser("get", allow_abbrev=False, help="write one secret to a new file (0600), for a tool that needs a file; never to stdout")
    ssp.add_argument("target", metavar="NAME[=label]", help="what to ask for (or an op://vault/item/field reference, the 1Password form)")
    ssp.add_argument("--to-file", metavar="<path>", help="the file to write (required)")
    ssp.add_argument("--reason", metavar="<text>", help=reason_help)
    ssp.add_argument("--force", action="store_true", help="replace the file if it exists")
    ssp.add_argument("--file", action="store_true", help="ask the phone for a file (up to 64 KiB, written byte for byte); it may still send text")
    ssp.add_argument("--no-stored", action="store_true", help="always ask for the value to be typed, even where the Grove vault remembers it")
    ssub.add_parser("list", allow_abbrev=False, help="the names the Grove vault remembers (never a value)")
    ssp = ssub.add_parser("forget", allow_abbrev=False, help="forget a remembered secret (the phone approves)")
    ssp.add_argument("name", metavar="NAME")
    ssub.add_parser("pair-browser", allow_abbrev=False, help="print a one-time code to register a passkey in a desktop browser, which then approves typed secrets")
    ssub.add_parser("passkeys", allow_abbrev=False, help="the passkeys registered with the bridge (id and name)")
    ssp = ssub.add_parser("unpair-browser", allow_abbrev=False, help="remove a registered passkey")
    ssp.add_argument("id", metavar="ID")
    ssp = ssub.add_parser("keep", allow_abbrev=False, help="keep a review key on this machine, encrypted at rest (systemd-creds); one phone approval now, none per review")
    ssp.add_argument("name", metavar="GROVE_REVIEW_APP_KEY|GROVE_REVIEW_TRIAGE_KEY")
    ssp.add_argument("--for", dest="reason_for", metavar="review", help="what it is kept for (review, the only one)")
    ssub.add_parser("kept", allow_abbrev=False, help="the names kept on this machine and when (never a value)")
    ssp = ssub.add_parser("drop", allow_abbrev=False, help="delete a kept secret")
    ssp.add_argument("name", metavar="NAME")
    ssp = ssub.add_parser("backup", allow_abbrev=False, help="back the vault's key up to 1Password through the desktop op")
    ssp.add_argument("--to-1password", action="store_true", help="required: the only place it goes")
    ssp.add_argument("--vault", default="Private", metavar="<name>", help="the 1Password vault (default Private)")
    ssp.add_argument("--title", default="Grove vault backup key", metavar="<text>", help="the item's title")
    ssp.add_argument("--allow-vault-host", action="store_true", help="allow it on the machine that holds the vault (normally the key belongs elsewhere)")
    sp = add("update", cmd_update, "update the engine to the newest release on the pack's channel (or its held tag), reinstall if needed, run setup install and print release notes")
    sp.add_argument("--to", metavar="<tag>", help="check out a specific release tag (e.g. v1.2.0 to go back)")
    sp.add_argument("--check", action="store_true", help="check whether a newer release is out without changing anything")
    sp = add("release", cmd_release, "cut a release of a repo from its release policy (detected defaults): plan, prepare, the release PR with notes and a test list; +0.0.1 unless asked")
    sp.add_argument("repo", nargs="?", help=repo_help + "; without it, the repo whose folder this is run in")
    sp.add_argument("version", nargs="?", help="patch (the default), minor, major, or an exact X.Y.Z")
    sp.add_argument("--dry-run", action="store_true", help="print the plan (last tag, PRs since, next version) and stop; changes nothing")
    sp.add_argument("--hold", help="PR numbers held out of the test list's blocking boxes (comma separated), behind a flag that ships off")
    sp.add_argument("--restart", action="store_true", help="forget a release in progress and plan again")
    sp.add_argument("--status", action="store_true", help="show each repo's unreleased PRs and a release in progress with its next step; read-only, no network")
    sp.add_argument("--skip-pre-finish", action="store_true", help=skip_pre_help)
    sp.add_argument("--merge", action="store_true", help="after the release PR: ask, merge it, tag the merge commit and publish (the release workflow, or a GitHub release); resumable")
    sp.add_argument("--admin", action="store_true", help="with --merge: merge past a required review (never otherwise)")
    sp.add_argument("--allow-untested", action="store_true", help="with --merge: merge although a box in the test list is unticked")
    sp = add("notify", cmd_notify, "tell the user on their phone (a push through the grove bridge): a task finished, you need their input, a result; never blocks")
    sp.add_argument("title", nargs="?", help="the notification's title (one line, up to 120 characters)")
    sp.add_argument("body", nargs="?", help="more text (up to 1000 characters)")
    sp.add_argument("--priority", choices=["low", "default", "high", "urgent"], help="how loud it is on the phone (default: default)")
    sp.add_argument("--link", metavar="<url>", help="an http(s) address a tap opens, instead of the worktree's chat")
    sp.add_argument("--tag", metavar="<tag>", help="a newer message with the same tag from this worktree replaces the older one")
    sp.add_argument("--hook", nargs="?", const="", metavar="Notification|Stop", help="as an agent hook: read the event's JSON on stdin (never fails the agent)")
    sp.add_argument("--strict", action="store_true", help="exit 22 when the bridge is unreachable and 24 when it refuses, instead of 0 with a warning")
    sp = add("send", cmd_send, "send a file to your phone with Taildrop (Tailscale): a build, a report, a log; the phone is told what arrived")
    sp.add_argument("file", help="the file (inside this worktree unless you run it by hand; never a secret)")
    sp.add_argument("--to", metavar="<device>", help="one of your own tailnet devices (default: config.json send.device, else the only phone)")
    sp.add_argument("--note", metavar="<text>", help="a line for the phone's notification")
    sp = add("schedule", cmd_schedule, "work on a timer or an event: a nightly prompt, a review when one is requested; each run recorded, steps may wait for your approval")
    sp.add_argument("action", nargs="?", choices=["list", "add", "run", "pause", "resume", "remove", "runs", "approve", "deny", "tick"],
                    help="list (default), add <name>, run <name> (now), pause|resume|remove <name>, runs [<name>], approve|deny <run>, tick [--watch] (fire what is due)")
    sp.add_argument("name", nargs="?", help="the schedule (add, run, pause, resume, remove, runs), or the run's number (approve, deny)")
    sp.add_argument("--cron", metavar="'m h dom mon dow'", help="add: fire on this cron line (local time)")
    sp.add_argument("--on", metavar="<event>", help="add: review-requested, issue-labeled:<label>, pr-checks-failed, pr-head (the review bot: new PR heads into main or edge, once CI is done) or console")
    sp.add_argument("--repo", metavar="<repo>", help="add: the repo it works in (review-requested: any here); run: the repo of the event")
    sp.add_argument("--action", dest="action_kind", metavar="quick|ticket|review|review-bot|nudge", help="add: one step to do")
    sp.add_argument("--step", action="append", metavar="do[=text]", help="add: a step of a recipe (quick, ticket, review, review-bot, nudge, wait-pr, ask=<question>); repeatable")
    sp.add_argument("--prompt", metavar="<text>", help="add: the text of the first step (the task its agent is told)")
    sp.add_argument("--ticket", metavar="<key>", help="add: the ticket a ticket step starts; run: the key of the event")
    sp.add_argument("--number", metavar="<n>", help="run: the PR or issue number of the event")
    sp.add_argument("--file", metavar="<path>", help="add --on console: follow this log file")
    sp.add_argument("--device", metavar="<path>", help="add --on console: read this serial device (opened read-only)")
    sp.add_argument("--cmd", metavar="<command>", help="add --on console: read this command's output (run again if it ends)")
    sp.add_argument("--pattern", action="append", metavar="<regex>[=title]", help="add --on console: a line that matches sends a notification with the last lines; repeatable")
    sp.add_argument("--silence", type=float, metavar="<minutes>", help="add --on console: a notification when nothing was written for this long")
    sp.add_argument("--redact", action="append", metavar="<regex>", help="add --on console: text to blank out of the lines sent; repeatable")
    sp.add_argument("--lines", type=int, metavar="<n>", help="add --on console: lines of context in a notification (default 20)")
    sp.add_argument("--share", action="store_true", help="add, remove: the pack's schedules.json (by PR) instead of schedules.local.json")
    sp.add_argument("--watch", action="store_true", help="tick: keep going (what add starts in the background)")
    sp.add_argument("--json", action="store_true", help="list, runs: as JSON, for a program such as grove-mobile (with the approvals waiting for you)")
    sp = add("device", cmd_device, "a test machine one agent at a time holds (opt-in): add, list, remove, take [--for 30m], release")
    sp.add_argument("action", nargs="?", choices=["list", "add", "remove", "take", "release"],
                    help="list (default), add <name> [--status <cmd>], remove <name>, take <name> [--for 30m] [--no-wait], release <name>")
    sp.add_argument("name", nargs="?", help="the device")
    sp.add_argument("--status", metavar="<cmd>", help="add: a command whose output (JSON, or key: value lines) is shown beside the device")
    sp.add_argument("--for", dest="duration", metavar="30m", help="take: how long the lease lasts (default 30m); the holder taking it again renews it")
    sp.add_argument("--no-wait", action="store_true", help="take: exit 24 at once when another agent holds it, instead of waiting")
    sp = add("bridge", cmd_bridge, "run the bridge from this checkout as a service (opt-in): setup, pair, status, logs, restart, uninstall")
    sp.add_argument("action", choices=["setup", "pair", "status", "logs", "restart", "uninstall", "run"],
                    help="setup (check Bun and herdr, bun install, settings, install and start), pair (the QR code and address that add this computer to the phone app), status, logs, restart, uninstall; run is what the service runs")
    sp.add_argument("--allow", metavar="<logins>", help="setup: the Tailscale login(s) allowed to connect, comma-separated (config.json's bridge.allow)")
    sp.add_argument("--dry-run", action="store_true", help="setup: print the settings and the service it would install, change nothing")
    sp.add_argument("-f", "--follow", action="store_true", help="logs: keep following")
    sp = add("machine", cmd_machine, "link another machine's grove by its tailnet address: add, list, remove")
    sp.add_argument("action", nargs="?", default="list", choices=["add", "list", "remove"], help="add <address> (checks its bridge first), list (and whether each answers now), remove <name>")
    sp.add_argument("target", nargs="?", metavar="address|name", help="add: the address as pasted (host, host:port, https://host, wss://host/ws); remove: the machine's name")
    sp.add_argument("--name", metavar="<name>", help="add: what the board calls it (else the bridge's own name, else the host's first label)")
    sp = add("ui", cmd_ui, "interactive: repos, up to date?, settings")
    sp.add_argument("--classic", action="store_true", help=CLASSIC_HELP)
    sp.add_argument("--simple", action="store_true", help=SIMPLE_HELP)
    sp = add("dev-sandbox", cmd_dev_sandbox, "run this engine against a throwaway dev root, state folder and herdr, with example repos (a development build's trial; never your real ones)")
    sp.add_argument("--keep", action="store_true", help="keep the sandbox folder for the next run (a kept one is reused as it is)")
    sp.add_argument("args", nargs="*", help="after --: the grove command to run in it (default: info)")
    # The reaper remove-* starts from inside a worktree (remove on close); no help, so not listed.
    sp = sub.add_parser("_reap", allow_abbrev=False)
    sp.set_defaults(fn=cmd_reap)
    sp.add_argument("job")
    try:  # a plugin's subcommands are listed with grove's own, except one named like a grove command (that runs grove's)
        own = set(sub.choices)
        plugins = pack_plugins()
        counts: dict[str, int] = {}
        for pl in plugins:
            for c in pl.get("commands", {}):
                if c not in own:
                    counts[c] = counts.get(c, 0) + 1
        entries = [
            (f"{pl['id']}:{c}" if counts[c] > 1 else c, h, pl["id"])
            for pl in plugins for c, h in pl.get("commands", {}).items() if c not in own
        ]
        if entries:
            width = max(12, max(len(lbl) + 2 for lbl, _, _ in entries))
            listed = [f"  {lbl:<{width}}{h}  [{pid}]" for lbl, h, pid in entries]
            p.epilog = "\n".join(["plugin commands (grove plugins in the README):", *listed])
    except Fail:
        pass
    return p


def main(argv: list[str] | None = None) -> int:
    """The grove command (pyproject.toml's console script), or python grove.py."""
    p = parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    RAW_ARGV[:] = raw
    if raw and not raw[0].startswith("-"):
        builtin = builtin_commands(p)
        if raw[0] not in builtin:
            try:
                match = plugin_command(raw[0])
                if match:
                    plugin, cmd = match
                    return run_plugin_command(plugin, cmd, raw[1:], invoked=raw[0])
            except Fail as e:
                print(_c("31", str(e)), file=sys.stderr)
                return 1
    if raw == ["--version"]:
        print(f"grove {grove_build_version()}")
        return 0
    # What follows serve, or task <name>, is the task's own, options included:
    # argparse would take a --port for grove's.
    sandbox_args: list[str] | None = None
    if raw[:1] == ["dev-sandbox"] and "--" in raw:  # what follows -- is grove's own, options included
        sandbox_args = raw[raw.index("--") + 1:]
        raw = raw[:raw.index("--")]
    keep = {"serve": 1, "task": 2}.get(raw[0] if raw else "", 0)
    if keep == 2 and raw[1:2] == ["--on"]:
        keep = 4  # task --on <machine> <name>
    elif keep == 2 and raw[1:2] and raw[1].startswith("--on="):
        keep = 3
    passthru = raw[keep:] if keep and len(raw) > keep and raw[1:2] not in (["-h"], ["--help"]) else []
    a = p.parse_args(raw[:keep] if passthru else raw)
    if passthru:
        a.args = passthru
    if sandbox_args is not None:
        a.args = sandbox_args
    if not getattr(a, "fn", None):
        p.print_help()
        return 0
    try:
        if a.fn is cmd_dev_sandbox:
            a.fn(a)  # before the pack checks below: an engine checkout with no pack above it runs this
            return 0
        if a.fn is cmd_feedback:
            a.fn(a)  # a report about grove must go out even when the pack is broken
            return 0
        if a.fn is cmd_triage:
            # triage is for when grove is broken, a broken pack included: it reports
            # what the check below would refuse instead of refusing.
            try:
                default_policy(), ticket_questions("")
            except Fail as e:
                PACK_ERRORS.append(str(e))
            a.fn(a)
            return 0
        default_policy(), ticket_questions("")  # read now, so a malformed one is refused before anything runs
        if PACK_ERRORS:
            raise Fail(PACK_ERRORS[0])
        if not REPOS_PATH.is_file():
            if PACK_SOURCE:
                raise Fail(f"The pack {PACK_SOURCE} names, {PACK_DIR}, has no repos.json: is it a pack?")
            if _pack_found:
                raise Fail(f"The pack above grove.py, {PACK_DIR}, has a {PACK_JSON} but no repos.json: is it a pack?")
            raise Fail(NO_PACK)
        if a.fn is not cmd_queue and (STATE_DIR / "helpers.json").exists():
            # A helper's message that still waits after a restart: its runner again.
            try:
                sibling_module("grove_helper_msg").ensure(grove_module(), asked=False)
            except Exception:  # noqa: BLE001 - never stops the command asked for
                pass
        a.fn(a)
    except Fail as e:
        print(_c("31", str(e)), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
