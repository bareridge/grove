"""The sandbox every test runs grove in.

Each test gets its own scratch world under tmp_path, and nothing outside it is
read or written:

  tool/        a copy of this checkout's grove.py and the fixture pack's
               pack.json (tests/pack) with its own repos.json (and dev/ and
               claude/ for setup): the pack is the folder grove.py runs from
               (no GROVE_PACK, no ~/.grove/pack in the sandbox's HOME), so no
               real pack ever applies
  dev/         GROVE_DEV_ROOT: <repo>/main base clones and their worktrees
  origin/      one bare repo per repo, standing in for GitHub
  home/        HOME and USERPROFILE (setup writes ~/.claude there)
  gitconfig    GIT_CONFIG_GLOBAL (system config off): this machine's or the
               runner's own git config is never read or changed
  bin/         first on PATH: a gh stub that answers `gh pr view` from
               bin/prs.json, and `gh search prs`, `gh issue list` and `gh pr list`
               from bin/search.json, issues.json and pr-list.json, and refuses everything else, so no test reaches
               GitHub, and an npm stub that only logs its arguments, so no
               test reaches the registry; Jira and herdr stay off (their
               variables are unset, and GROVE_USER_ENV=0 keeps grove from
               reading the Windows user environment's Jira token)

grove runs as a subprocess, `python tool/grove.py ...`, the way the installed
command runs it: its module-level settings (GROVE_DEV_ROOT, HOME) are read at
start, from the sandbox's environment.

What takes time is launching git and python, not the tests themselves ("Process
launches are the cost", below), so a repo (add_repo) and a whole world of
repos and worktrees (Sandbox.world, test_board's board_world) are built once
per test process and copied into every later sandbox that asks for the same,
and grove tui's tests run on a world that is data (fake_board), with no git.
"""
from __future__ import annotations

import atexit
import contextlib
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

CHECKOUT = Path(__file__).resolve().parents[1]
# The fixture pack the tests run grove with: a made-up team's (tests/pack/README.md).
PACK = CHECKOUT / "tests" / "pack"
WINDOWS = os.name == "nt"

# Never passed on to grove, git, gh or uv: whatever points them at real
# accounts, real config or another environment.
DROP = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GH_HOST", "GH_CONFIG_DIR", "JIRA_EMAIL", "JIRA_API_TOKEN",
        "JIRA_SITE", "VIRTUAL_ENV", "OneDrive", "OneDriveCommercial", "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")  # else ~/.cache etc. are the real ones, not the sandbox HOME's
DROP_PREFIXES = ("GIT_", "GROVE_", "HERDR_", "UV_", "GM_")  # GROVE_REAP_* is set again below; GM_* would point at the real bridge

GH_STUB = r'''
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "gh-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\n")
if args[:2] == ["pr", "view"] and len(args) > 2:
    prs = json.loads((here / "prs.json").read_text(encoding="utf-8")) if (here / "prs.json").exists() else {}
    if args[2] in prs:
        print(json.dumps(prs[args[2]]))
        sys.exit(0)
    print(f"GraphQL: Could not resolve to a PullRequest with the number of {args[2]}.", file=sys.stderr)
    sys.exit(1)
if args[:2] == ["pr", "review"] and "--body-file" in args:
    (here / "posted.md").write_text(pathlib.Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8"), encoding="utf-8")
    sys.exit(0)
if args[:2] == ["api", "-X"] and "/labels" in args[3]:  # the review bot's label calls: a label is new until it is created
    if args[2] == "GET" and "/issues/" not in args[3]:
        print("gh: Not Found (HTTP 404)", file=sys.stderr)
        sys.exit(1)
    print("{}")
    sys.exit(0)
if args[0] == "api" and "/actions/jobs/" in args[1] and (here / "jobs.json").exists():  # one Actions job, by id
    jobs = json.loads((here / "jobs.json").read_text(encoding="utf-8"))
    if args[1].rsplit("/", 1)[1] in jobs:
        print(json.dumps(jobs[args[1].rsplit("/", 1)[1]]))
        sys.exit(0)
if args[:2] == ["api", "user"] and (here / "gh-user.txt").exists():
    print(json.dumps({"login": (here / "gh-user.txt").read_text(encoding="utf-8").strip()}))
    sys.exit(0)
if args[:2] == ["pr", "diff"] and (here / "pr-diff.txt").exists():
    print((here / "pr-diff.txt").read_text(encoding="utf-8"), end="")
    sys.exit(0)
if args[:2] == ["pr", "comment"] and "--body-file" in args:
    body = pathlib.Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
    if body.startswith("No review at"):
        (here / "commented.md").write_text(body, encoding="utf-8")
        sys.exit(0)
lists = {"search prs": "search.json", "issue list": "issues.json", "pr list": "pr-list.json"}
key = " ".join(args[:2])
if key in lists and (here / lists[key]).exists():
    print((here / lists[key]).read_text(encoding="utf-8"))
    sys.exit(0)
print("gh stub: tests never reach GitHub", file=sys.stderr)
sys.exit(1)
'''

# No herdr server, whatever runs on this machine: a test that wants one writes its own stub.
HERDR_STUB = r'''
import json, sys
print(json.dumps({"error": {"code": "server_not_running", "message": "no server"}}), file=sys.stderr)
sys.exit(1)
'''

NPM_STUB = r'''
import pathlib, sys
with open(pathlib.Path(__file__).resolve().parent / "npm-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
'''


class Run:
    def __init__(self, r: subprocess.CompletedProcess):
        self.code, self.out, self.err = r.returncode, r.stdout, r.stderr
        self.text = r.stdout + r.stderr

    def __repr__(self) -> str:
        return f"exit {self.code}\n--- stdout\n{self.out}\n--- stderr\n{self.err}"


# git may write and remove a *.lock (maintenance.lock) in a repo while it is copied: never part of a template.
NO_LOCKS = shutil.ignore_patterns("*.lock")

class Sandbox:
    def __init__(self, root: Path):
        self.root = root
        self.tool, self.dev, self.origin, self.home, self.bin = (root / n for n in ("tool", "dev", "origin", "home", "bin"))
        for d in (self.tool, self.dev, self.origin, self.home, self.bin):
            d.mkdir()
        self.gitconfig = root / "gitconfig"
        self.gitconfig.write_text("[user]\n\tname = grove tests\n\temail = tests@example.invalid\n"
                                  "[init]\n\tdefaultBranch = main\n[advice]\n\tdetachedHead = false\n"
                                  "[gc]\n\tauto = 0\n[maintenance]\n\tauto = false\n", encoding="utf-8")
        shutil.copy2(CHECKOUT / "grove.py", self.tool / "grove.py")
        shutil.copy2(CHECKOUT / "grove_secret.py", self.tool / "grove_secret.py")
        shutil.copy2(CHECKOUT / "grove_notify.py", self.tool / "grove_notify.py")
        shutil.copy2(CHECKOUT / "grove_send.py", self.tool / "grove_send.py")
        shutil.copy2(CHECKOUT / "grove_schedule.py", self.tool / "grove_schedule.py")
        shutil.copy2(CHECKOUT / "grove_bridge.py", self.tool / "grove_bridge.py")
        shutil.copy2(CHECKOUT / "grove_device.py", self.tool / "grove_device.py")
        shutil.copy2(CHECKOUT / "grove_review.py", self.tool / "grove_review.py")
        shutil.copy2(CHECKOUT / "grove_fs.py", self.tool / "grove_fs.py")
        shutil.copy2(CHECKOUT / "grove_release.py", self.tool / "grove_release.py")
        shutil.copy2(CHECKOUT / "grove_update.py", self.tool / "grove_update.py")
        shutil.copy2(CHECKOUT / "grove_winswap.py", self.tool / "grove_winswap.py")
        shutil.copy2(CHECKOUT / "grove_limits.py", self.tool / "grove_limits.py")
        shutil.copy2(CHECKOUT / "grove_pins.py", self.tool / "grove_pins.py")
        shutil.copy2(CHECKOUT / "grove_helpers.py", self.tool / "grove_helpers.py")
        shutil.copy2(CHECKOUT / "grove_helper_msg.py", self.tool / "grove_helper_msg.py")
        shutil.copy2(CHECKOUT / "grove_feedback.py", self.tool / "grove_feedback.py")
        shutil.copy2(CHECKOUT / "grove_profiles.py", self.tool / "grove_profiles.py")
        # The fixture pack's pack.json (tests/pack: a made-up team's), beside
        # grove.py as a checkout had it before the engine split from its first
        # pack: the sandbox's grove has a team's settings (jira:PROJ by default,
        # its Jira site and GitHub org). test_pack runs it without one, and as
        # a pack holding the engine as its grove/ submodule.
        shutil.copy2(PACK / "pack.json", self.tool / "pack.json")
        self.repos: list[dict] = []
        self.save_repos()
        self._stub("gh", GH_STUB)
        self._stub("npm", NPM_STUB)
        self._stub("herdr", HERDR_STUB)

        env = {k: v for k, v in os.environ.items() if k not in DROP and not k.startswith(DROP_PREFIXES)}
        env.update({
            "GROVE_DEV_ROOT": str(self.dev),
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "GIT_CONFIG_GLOBAL": str(self.gitconfig), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "GH_CONFIG_DIR": str(root / "gh-config"), "GH_NO_UPDATE_NOTIFIER": "1",
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "PYTHONIOENCODING": "utf-8",
            # uv builds worktree venvs with this Python, offline, and ignores
            # this machine's uv.toml: no download in a test.
            "UV_PYTHON": sys.executable, "UV_PYTHON_DOWNLOADS": "never", "UV_OFFLINE": "1", "UV_NO_CONFIG": "1",
            # The remove-on-close reaper checks every 0.2 s, not every second, and settles in 1 s.
            "GROVE_REAP_POLL": "0.2", "GROVE_REAP_SETTLE": "1",
            # Never this machine's own Jira token from the Windows user environment.
            "GROVE_USER_ENV": "0",
            # An agy that shows no sign of its prompt is typed it at once, not after 15 s.
            "GROVE_AGY_BEGIN_WAIT": "0",
            # Ephemeral grove close does not wait 5 s for stubbed herdr processes to exit.
            "GROVE_CLOSE_WAIT": "0",
        })
        if not WINDOWS:
            # The bridge's sockets default to $XDG_RUNTIME_DIR/grove-bridge/: this machine's own would reach
            # its real bridge, and a secret or approval request would go to the owner's phone.
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700, exist_ok=True)
            env["XDG_RUNTIME_DIR"] = str(runtime)
        self.env = env

    def _stub(self, name: str, script: str) -> None:
        (self.bin / f"{name}_stub.py").write_text(script, encoding="utf-8")
        if WINDOWS:
            (self.bin / f"{name}.bat").write_text(f'@"{sys.executable}" "%~dp0{name}_stub.py" %*\r\n', encoding="utf-8")
        else:
            cmd = self.bin / name
            cmd.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/{name}_stub.py" "$@"\n', encoding="utf-8")
            cmd.chmod(cmd.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def calls(self, name: str) -> list[str]:
        """The argument lines a stub (gh, npm) was called with, in order."""
        log = self.bin / f"{name}-calls.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def gh_calls(self) -> list[str]:
        return self.calls("gh")

    def set_pr(self, n: int, **pr) -> None:
        """What gh pr view <n> answers."""
        path = self.bin / "prs.json"
        prs = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        prs[str(n)] = {"number": n, "title": f"PR {n}", "state": "OPEN", "isDraft": False, "reviewDecision": "",
                       "headRefName": f"feature-{n}", "url": f"https://example.invalid/pull/{n}", **pr}
        path.write_text(json.dumps(prs), encoding="utf-8")

    # --- running things -------------------------------------------------------

    def grove(self, *args: str, ok: bool | None = True, cwd: Path | None = None, input: str | None = None) -> Run:
        """grove <args> from the sandbox root (or cwd). ok=True asserts exit 0, False exit 1."""
        r = Run(subprocess.run([sys.executable, str(self.tool / "grove.py"), *args], cwd=cwd or self.root, env=self.env,
                               stdin=subprocess.DEVNULL if input is None else None, input=input,
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=180))
        if ok is not None:
            assert r.code == (0 if ok else 1), r
        return r

    def git(self, *args: str, cwd: Path) -> str:
        r = subprocess.run(["git", *args], cwd=cwd, env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        assert r.returncode == 0, f"git {' '.join(args)}: {r.stdout}{r.stderr}"
        return r.stdout.strip()

    def commit(self, cwd: Path, files: dict[str, str], msg: str = "change") -> str:
        for name, text in files.items():
            (cwd / name).parent.mkdir(parents=True, exist_ok=True)
            (cwd / name).write_text(text, encoding="utf-8")
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-q", "-m", msg, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    # --- repos ----------------------------------------------------------------

    def save_repos(self) -> None:
        (self.tool / "repos.json").write_text(json.dumps({"repos": self.repos}, indent=2), encoding="utf-8")

    def add_repo(self, name: str = "demo", files: dict[str, str] | None = None, clone: bool = True, **policy) -> Path:
        """A repo in repos.json: a bare origin with one commit on main and its
        base clone, <dev>/<name>/main (clone=False: the origin only, as
        before setup install). Returns the base clone's path.

        Built with git the first time a test process asks for this exact repo
        (name, files, clone, policy), then kept as a template and copied for
        every later sandbox: a copy is a few file writes where the build is
        eight git launches (see "Process launches are the cost")."""
        bare = self.origin / f"{name}.git"
        base = self.dev / name / "main"
        seed = base if clone else self.root / f"seed-{name}"
        tpl = template("repo", [name, files, clone, policy])
        if tpl is None:
            self.git("init", "-q", "--bare", str(bare), cwd=self.root)
            seed.parent.mkdir(exist_ok=True)
            self.git("clone", "-q", str(bare), str(seed), cwd=self.root)
            self.commit(seed, {"README.md": f"# {name}\n", ".gitignore": ".venv\n", **(files or {})}, "initial")
            self.git("push", "-q", "-u", "origin", "main", cwd=seed)
            keep_template("repo", [name, files, clone, policy], {"origin.git": bare, "seed": seed})
        else:
            shutil.copytree(tpl / "origin.git", bare, ignore=NO_LOCKS)
            seed.parent.mkdir(exist_ok=True)
            shutil.copytree(tpl / "seed", seed, ignore=NO_LOCKS)
            self.git("remote", "set-url", "origin", str(bare), cwd=seed)
        self.repos.append({"name": name, "url": str(bare), "scope": "work", "tracker": {"type": "jira", "project": "PROJ"},
                           "defaultChange": "ticket", "directPush": False, **policy})
        self.save_repos()
        return base

    def world(self, name: str, build) -> None:
        """Everything build() makes on disk (repos, worktrees, home, gh's
        prs.json), built once per test process and copied into every later
        sandbox that asks for the same world, with the paths git and
        repos.json keep made right again (git remote set-url, git worktree
        repair): a copy is ~3 git launches where test_board's board_world is
        ~100. build() runs in this sandbox, against its repos as they are (the
        repo fixture's); fakes and anything in memory are the caller's to set
        up each time, after."""
        tpl = template("world", name)
        rec = sys.modules.get("recorder")  # the execution map's recorder (.github/scripts/testmap/), only while recording:
        if rec:  # a world's build is recorded once, for the world, and credited to every test that uses it
            rec.use_template(f"world:{name}")
        if tpl is None:
            with rec.template_build(f"world:{name}") if rec else contextlib.nullcontext():
                build()
            keep_template("world", name, {"dev": self.dev, "origin": self.origin, "home": self.home, "tool": self.tool,
                                           "bin": self.bin}, root=self.root)
            return
        # The template's repos replace this sandbox's of the same name (the repo
        # fixture's demo, built from the same template) and join what else a
        # test made before asking for the world; home and gh's prs.json merge.
        old_root = (tpl / "root.txt").read_text(encoding="utf-8")
        for src in (tpl / "dev").iterdir():
            if (self.dev / src.name).exists():
                rmtree(self.dev / src.name)
            shutil.copytree(src, self.dev / src.name, ignore=NO_LOCKS)
        for src in (tpl / "origin").iterdir():
            if (self.origin / src.name).exists():
                rmtree(self.origin / src.name)
            shutil.copytree(src, self.origin / src.name, ignore=NO_LOCKS)
        shutil.copytree(tpl / "home", self.home, dirs_exist_ok=True, ignore=NO_LOCKS)
        if (tpl / "bin" / "prs.json").exists():
            prs = json.loads((self.bin / "prs.json").read_text(encoding="utf-8")) if (self.bin / "prs.json").exists() else {}
            prs.update(json.loads((tpl / "bin" / "prs.json").read_text(encoding="utf-8")))
            (self.bin / "prs.json").write_text(json.dumps(prs), encoding="utf-8")
        for log in self.bin.glob("*-calls.log"):  # the template's own calls are not this test's
            log.unlink()
        data = json.loads((tpl / "tool" / "repos.json").read_text(encoding="utf-8"))
        by_name = {r["name"]: r for r in data["repos"]}
        for r in by_name.values():
            r["url"] = r["url"].replace(old_root, str(self.root))
        self.repos = [by_name.pop(r["name"], r) for r in self.repos] + list(by_name.values())
        self.save_repos()
        for name_ in sorted(p.name for p in (tpl / "dev").iterdir()):
            base = self.dev / name_ / "main"
            if not (base / ".git").exists():
                continue
            self.git("remote", "set-url", "origin", str(self.origin / f"{name_}.git"), cwd=base)
            trees = [p for p in base.parent.iterdir() if p.name != "main" and (p / ".git").exists()]
            # A copied worktree's .git file still names the template's admin dir, which exists.
            # Older git (2.47; 2.56 is fine) follows it, so `repair` fixes the template instead of this copy and
            # the copy lists the template's paths. Point each at this copy first, on every git.
            # Git on Windows writes the path with forward slashes, and hides .git: "w" is refused on a hidden
            # file there, so it is rewritten in place ("r+").
            for tree in trees:
                if (tree / ".git").is_file():
                    with open(tree / ".git", "r+", encoding="utf-8", newline="") as f:
                        dot_git = f.read()
                        fixed = dot_git.replace(old_root, str(self.root)).replace(old_root.replace("\\", "/"), str(self.root).replace("\\", "/"))
                        if fixed != dot_git:
                            f.seek(0)
                            f.write(fixed)
                            f.truncate()
            trees = [str(p) for p in trees]
            if trees:
                self.git("worktree", "repair", *trees, cwd=base)

    def branches(self, base: Path) -> list[str]:
        return self.git("branch", "--format=%(refname:short)", cwd=base).split()


# --- Process launches are the cost ----------------------------------------------
# A test's time is its git and python launches: a TUI test makes ~230 (grove
# runs git a dozen times per command), and on a Windows PC with real-time
# antivirus every launch of git.exe or python.exe is scanned, which caps the
# whole machine at a few dozen launches a second however many pytest workers
# run (measured 2026-11-24: 4 workers no faster than 1 for the TUI tests, 24
# workers only added timeouts). So: worlds are built once per process and
# copied (template / keep_template, Sandbox.add_repo and Sandbox.world), the
# workers are capped where throughput peaks (pytest_xdist_auto_num_workers),
# and every wait in a TUI test is a deadline long enough for a loaded machine
# (until, wait_for), never a count of polls. An antivirus exclusion for git
# and uv's python raised raw launch throughput 2-3x and did not shorten the
# suite (8 workers x grove's 16-thread git pools contend in git itself). The
# real cut was grove tui's tests on a world that is data (fake_board: no
# repos, no git), which took them from a minute each under load to seconds.

TEMPLATES = Path(tempfile.mkdtemp(prefix="grove-tests-"))  # this process's templates (each xdist worker has its own)
atexit.register(shutil.rmtree, TEMPLATES, True)
MAX_WORKERS = 8


def rmtree(path: Path) -> None:
    """shutil.rmtree that takes git's read-only object files on Windows."""
    def writable(fn, p, exc):
        os.chmod(p, stat.S_IWRITE)
        fn(p)
    shutil.rmtree(path, **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))


def _template_dir(kind: str, key) -> Path:
    digest = hashlib.sha1(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return TEMPLATES / f"{kind}-{digest}"


def template(kind: str, key) -> Path | None:
    """The template kept for (kind, key) in this process, or None: build it and keep_template it."""
    tpl = _template_dir(kind, key)
    return tpl if (tpl / "root.txt").exists() else None


def keep_template(kind: str, key, parts: dict[str, Path], root: Path | None = None) -> None:
    """Copy parts (name -> folder in the sandbox) into the template for (kind,
    key), with the sandbox root they were built under, so a copy can be
    re-pathed. Written whole before it counts (root.txt last)."""
    tpl = _template_dir(kind, key)
    if tpl.exists():
        rmtree(tpl)
    tpl.mkdir()
    for name, src in parts.items():
        if src.is_dir():
            shutil.copytree(src, tpl / name)
    (tpl / "root.txt").write_text(str(root or ""), encoding="utf-8")


def pytest_xdist_auto_num_workers(config) -> int:
    """-n auto: one worker per core, up to MAX_WORKERS: past that the launch
    cap above makes more workers slower, not faster."""
    return max(1, min(os.cpu_count() or 1, MAX_WORKERS))


async def until(pilot, test, what: str = "", seconds: float = 60.0):
    """Wait for test() to be true, polling the app: a deadline, long enough
    for a machine running the whole suite, never a count of polls (a passing
    test returns as soon as it is true, so a long deadline costs nothing)."""
    deadline = time.monotonic() + seconds
    while True:
        await pilot.pause(0.02)
        if test():
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {seconds:g}s waiting for {what or test}")


async def wait_for(pilot, test, what: str = "", seconds: float = 60.0):
    """until, polling less often (every 50 ms): for the app's first read and other reads that take a while."""
    deadline = time.monotonic() + seconds
    while not test():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {seconds:g}s waiting for {what or test}")
        await pilot.pause(0.05)


@pytest.fixture
def sb(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path.resolve())


@pytest.fixture
def repo(sb: Sandbox) -> Path:
    """The base clone of "demo", a Jira PROJ repo like work-app."""
    return sb.add_repo("demo")
