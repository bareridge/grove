"""grove helper (GH-257): a task's agent, the leader, starts helper agents that
do part of its work and report to it, not to the user.

A helper is an ordinary grove worktree, helper-<leader folder>.<name>, on a
branch of that name cut from the leader's, with its agent in a tab of the
leader's herdr workspace labelled like the folder. That label is how the rest
of grove and the bridge tell a helper's pane from the task's own (HELPER_RE in
grove.py). The link to the leader is the folder's name and a record in
~/.grove/helpers.json, both of which outlive a restart. Nothing here runs
until someone asks for a helper.

The commands: start, list, stop, merge (the helper's branch into the leader's),
remove (its worktree, by hand) and limit (this task's); and ask, report, tell,
answer and messages (grove_helper_msg). Without being asked, the queue runner
removes a helper whose work is merged, and starts again the helpers a restart
of herdr brought back bare. Every function takes g, the grove module."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

DEFAULT_MAX = 3                     # helpers open at once per task, unless a setting says otherwise
MAX_KEY = "grove-max-helpers"       # git config branch.<leader>.grove-max-helpers: one task's limit
ENV = "GROVE_HELPER"                # set in a helper's tab: grove refuses it the helper commands that change anything
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,30}$")  # no dot: the folder is helper-<leader>.<name>
VERSION = 1                         # of grove helper list --json
LOCK_WAIT = 180.0                   # a start holds the lock while its agent comes up
CAP_WAIT = 8.0                      # for the pane's shell to move into its scope
LIVE = ("starting", "working", "blocked", "idle", "done", "unknown")  # states that hold one of the task's slots
CAP_SHELLS = ("bash", "zsh", "fish", "sh", "dash", "ksh")
HOLD_WAIT = 5.0                     # for a closed tab's processes to leave the worktree
RESUME_FOR = 600.0                  # how long a resume that fails for a passing reason is tried again
TASK_SHOWN = 2000                   # characters of a helper's part that a board row carries


# --- the records --------------------------------------------------------------

def records_path(g) -> Path:
    return g.STATE_DIR / "helpers.json"


def read(g) -> dict:
    try:
        data = json.loads(g.grove_fs.read_text(records_path(g)))
        if g.state_newer(records_path(g), data):
            return {"next": 1, "helpers": []}
        if isinstance(data, dict) and isinstance(data.get("helpers"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"next": 1, "helpers": []}


def write(g, data: dict) -> None:
    path = records_path(g)
    if g.state_newer(path):
        raise g.Fail(f"{path} was written by a newer grove: it is left as it is.")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(g.stamped(data), indent=2), encoding="utf-8")
    g.grove_fs.replace(tmp, path)


@contextmanager
def locked(g, or_not: bool = False):
    """One grove at a time changes the helpers: two starts never count the same
    free slot. Yields True; after LOCK_WAIT a Fail, or with or_not, False."""
    path = g.STATE_DIR / "locks" / "helpers.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            import fcntl  # noqa: PLC0415

            def take():
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            import msvcrt  # noqa: PLC0415

            def take():
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        deadline = time.monotonic() + LOCK_WAIT
        held = False
        while not held:
            try:
                take()
                held = True
            except OSError:
                if time.monotonic() >= deadline:
                    if or_not:
                        break
                    raise g.Fail(f"Another grove is busy with the helpers ({path}): try again.") from None
                time.sleep(0.1)
        yield held  # closing fd drops the lock
    finally:
        os.close(fd)


def folder_of(leader: str, name: str) -> str:
    return f"helper-{leader}.{name}"


def leader_path(g, rec: dict) -> Path:
    return g.repo_root(rec["repo"]) / rec["leader"]


def helper_path(g, rec: dict) -> Path:
    return g.repo_root(rec["repo"]) / rec["folder"]


def of_leader(data: dict, repo: str, leader: str) -> list[dict]:
    return [r for r in data["helpers"] if r["repo"] == repo and r["leader"] == leader]


def find(g, data: dict, repo: str, leader: str, name: str) -> dict:
    mine = of_leader(data, repo, leader)
    rec = next((r for r in mine if r["name"].lower() == name.lower()), None)
    if rec is None:
        raise g.Fail(f"{leader} has no helper '{name}' (it has: {', '.join(r['name'] for r in mine) or 'none'}).")
    return rec


def prune(g, data: dict) -> None:
    """Drop the records of helpers whose worktree and branch are gone (removed by
    hand): while the branch is there, it may hold work nobody merged."""
    data["helpers"] = [r for r in data["helpers"] if r["state"] in ("queued", "starting") or helper_path(g, r).is_dir()
                       or g.git_out("branch", "--list", r["folder"], cwd=g.repo_root(r["repo"]) / "main")]


# --- what a helper is doing ----------------------------------------------------

def herdr_now(g) -> tuple[list[dict], list[dict]]:
    if not g.herdr_cli():
        raise g.Fail("grove helper works through herdr, which is not here.")
    spaces, panes, why = g.herdr_state()
    if panes is None:
        raise g.Fail(f"grove helper works through herdr: {why}.")
    return spaces, panes


def tab_panes(g, panes: list[dict], rec: dict) -> list[dict]:
    """The helper's panes: its tab, in its own leader's workspace or working in
    its own worktree (the workspace may be renamed). The tab label names no repo,
    and two repos may each have a leader and a helper so named."""
    space, root = g.herdr_label(rec["repo"], rec["leader"]), os.path.realpath(helper_path(g, rec))
    return [p for p in panes if p.get("tab") == rec["folder"]
            and (p.get("workspace") == space or any(g._inside(c, root) for c in p.get("cwds") or []))]


def state_of(g, rec: dict, panes: list[dict] | None, queued: list[dict]) -> tuple[str, str]:
    """(state, pane id or ""): queued, failed, starting, stopped, or its agent's
    state in herdr (working, blocked, idle, done, unknown; unknown too when
    herdr cannot be read)."""
    if rec["state"] == "queued":
        item = next((i for i in queued if i["id"] == rec.get("queue")), None)
        return ("stopped" if item is None else "failed" if item.get("error") else "queued"), ""
    if panes is None:
        return ("starting" if rec["state"] == "starting" else "unknown"), ""
    retrying = rec.get("retry") and rec["state"] == "running"  # being brought back after a restart
    agents = [p for p in tab_panes(g, panes, rec) if p.get("agent")]
    if agents:
        rank = g.AGENT_RANK
        top = min(agents, key=lambda p: rank.index(p["status"]) if p["status"] in rank else len(rank))
        # A bare pane that is still open is not the helper at rest.
        return "starting" if retrying and top["status"] != "blocked" else top["status"], top["pane_id"]
    if retrying:
        return "starting", ""  # it keeps its slot
    # A start that died half way leaves "starting" behind: it stops counting after a while.
    if rec["state"] == "starting" and time.time() - rec.get("at", 0) < 600:
        return "starting", ""
    return "stopped", ""


def stage_of(g, rec: dict, state: str, msgs: dict) -> str:
    """Where a helper stands, for someone watching its task: queued, working,
    waiting_leader (it asked, and rests), waiting_user (at a prompt), done or
    stopped. state is state_of's."""
    if state == "queued":
        return "queued"
    if state == "blocked":
        return "waiting_user"
    if state in ("stopped", "failed"):
        return "stopped"
    if state not in ("idle", "done"):
        return "working"
    mm = msg(g)
    mine = [m for m in msgs["messages"] if m["helperId"] == rec["id"]]
    if any(mm.open_question(m) for m in mine):
        return "waiting_leader"
    turn = rec.get("turn")
    # More work is on its way to it, or was just typed and no turn has shown yet.
    if any(m["to"] == "helper" and m["state"] in ("waiting", "sending") for m in mine) \
            or (turn and not turn.get("worked") and time.time() - turn["at"] < mm.UNSEEN):
        return "working"
    return "done"


def board_list(g, repo: str, leader: str, panes: list[dict] | None) -> list[dict]:
    """A leader's helpers for its board row: the records, the messages, and for
    each started helper whether its work is merged."""
    mine = of_leader(read(g), repo, leader)
    if not mine:
        return []
    queued = g.queue_read()["items"]
    msgs = msg(g).read(g)
    out = []
    for r in mine:
        if r["state"] != "queued" and not helper_path(g, r).is_dir():
            continue
        state, pane = state_of(g, r, panes, queued)
        out.append({"name": r["name"], "folder": r["folder"], "path": str(helper_path(g, r)), "branch": r["folder"],
                    "state": state, "pane": pane, "agent": r.get("agent") or "",
                    "task": (r.get("task") or "")[:TASK_SHOWN], "stage": stage_of(g, r, state, msgs),
                    "merged": r["state"] != "queued" and has_work(g, r) and lacking(g, r)[0] == 0})
    return out


# --- settings -----------------------------------------------------------------

def whole(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def max_helpers(g, repo: str, branch: str) -> tuple[int, str]:
    """(the most helpers this task may have open, where that comes from): the
    task's own, else the repo's policy, else config.json's, else 3."""
    own = g.git_out("config", "--get", f"branch.{branch}.{MAX_KEY}", cwd=g.repo_root(repo) / "main")
    if own.isdigit():
        return int(own), "this task's"
    entry = g.find_repo(repo)
    if entry and (n := whole(entry.get("maxHelpers"))) is not None:
        return n, "the repo's maxHelpers"
    if (n := whole(g.config_data().get("maxHelpers"))) is not None:
        return n, "config.json's maxHelpers"
    return DEFAULT_MAX, "the default"


def helper_limits(g) -> dict:
    """What helpers may use, from the machine's size, each changed by
    config.json's "helperLimits": maxAgents and minFreeMemory (MB) and maxLoad
    (load average, percent of the cores) gate a start; tasksMax (processes and
    threads) and cpuPercent (of the whole machine) cap each helper; 0 turns
    maxLoad, tasksMax or cpuPercent off. config.json's own maxAgents and
    minFreeMemory apply to helpers as well."""
    cores = os.cpu_count() or 1
    total = int(g.psutil.virtual_memory().total // (1024 * 1024)) if g.psutil else 8192
    out = {"maxAgents": max(4, min(cores, total // 2048)), "minFreeMemory": max(1024, min(4096, total // 8)),
           "maxLoad": 100, "tasksMax": max(512, cores * 100), "cpuPercent": 50}
    own = g.config_data().get("helperLimits")
    for k, v in (own.items() if isinstance(own, dict) else []):
        if k in out and whole(v) is not None:
            out[k] = v
        else:
            g.warn_once(f'{g.CONFIG_PATH}: helperLimits "{k}": {json.dumps(v)} is ignored (one of {", ".join(out)}, a whole number).')
    return out


def no_room(g, data: dict, rec: dict, branch: str, panes: list[dict]) -> str:
    """Why this helper cannot start now ("" when it can): the task's limit, then the whole machine's room."""
    limit, where = max_helpers(g, rec["repo"], branch)
    queued = g.queue_read()["items"]
    live = [r for r in of_leader(data, rec["repo"], rec["leader"])
            if r["id"] != rec["id"] and r["state"] != "queued" and state_of(g, r, panes, queued)[0] in LIVE]
    if len(live) >= limit:
        return f"{len(live)} helper(s) of this task are open and the limit is {limit} ({where}); grove helper stop <name> frees one"
    try:
        load = g.machine_load(lenient=True, panes=panes)
    except Exception as e:  # noqa: BLE001 - no psutil, an OS without the data: start, as grove's other starts do
        g.dim(f"  Load not measured ({e}).")
        return ""
    if not load["room"]:
        return load["why"]
    lim = helper_limits(g)
    if load["agents"] >= lim["maxAgents"]:
        return f"{load['agents']} agents running, helpers stop at {lim['maxAgents']}"
    if load["freeMemoryMB"] < lim["minFreeMemory"]:
        return f"{load['freeMemoryMB']} MB available, helpers need {lim['minFreeMemory']}"
    if lim["maxLoad"] and load["cpuPercent"] is not None and load["cpuPercent"] > lim["maxLoad"]:
        return f"the processor load is {load['cpuPercent']}%, helpers wait above {lim['maxLoad']}%"
    return ""


# --- cleanup --------------------------------------------------------------------

def cleanup_on(g) -> bool:
    """config.json's "helperCleanup": false turns the removal after a merge off."""
    return g.config_data().get("helperCleanup") is not False


def git_read(g, cwd: Path, *args: str) -> str | None:
    """git's output, or None when it failed: never an empty answer read as "clean"."""
    r = subprocess.run(["git", "-C", str(cwd), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       text=True, encoding="utf-8", errors="replace")
    return r.stdout.strip() if r.returncode == 0 else None


def has_work(g, rec: dict) -> bool:
    """The helper committed something of its own: a new one, or one that only
    followed its leader, is an ancestor of the leader's branch too."""
    log = git_read(g, g.repo_root(rec["repo"]) / "main", "reflog", "show", "--format=%gs", f"refs/heads/{rec['folder']}")
    return any(x.startswith(("commit", "cherry-pick", "revert")) for x in (log or "").splitlines())


def cut_from(g, rec: dict) -> str:
    """The leader's branch the helper was cut from, as grove recorded it for the
    helper's branch; "" when it is not there. Read each time: the runner is
    long-lived."""
    return git_read(g, g.repo_root(rec["repo"]) / "main", "config", "--get", f"branch.{rec['folder']}.{g.BASE_KEY}") or ""


def lacking(g, rec: dict) -> tuple[int | None, str, str]:
    """(how many of its commits the branch it was cut from lacks, or None when
    unreadable; why unreadable; its commit). Not the branch the leader has
    checked out: a trial merge on a scratch branch is no merge."""
    base, branch = g.repo_root(rec["repo"]) / "main", cut_from(g, rec)
    tip = git_read(g, base, "rev-parse", "--verify", "--quiet", f"refs/heads/{rec['folder']}")
    if not tip:
        return None, "git could not read its branch", ""
    if not branch or not git_read(g, base, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
        return None, f"git could not read the branch it was cut from{f' ({branch})' if branch else ''}", tip
    n = git_read(g, base, "rev-list", "--count", f"refs/heads/{branch}..{tip}")
    if n is None or not n.isdigit():
        return None, f"git could not compare its branch with {branch}", tip
    return int(n), "", tip


def unsaved(g, rec: dict) -> tuple[bool | None, str, str]:
    """(all its commits are in the branch it was cut from, or None when
    unreadable; why removing it would lose something, or ""; the commit checked)."""
    path, lpath = helper_path(g, rec), leader_path(g, rec)
    n, why, tip = lacking(g, rec)
    if n is None:
        return None, why, tip
    if n:
        return False, f"{n} commit(s) of it are not in {cut_from(g, rec)}", tip
    # A leader in the middle of a rebase (detached) may still drop what it merged.
    if lpath.is_dir() and not git_read(g, lpath, "symbolic-ref", "--short", "HEAD"):
        return True, "git could not read the leader's branch", tip
    if not path.is_dir():
        return True, "", tip
    if git_read(g, path, "symbolic-ref", "HEAD") != f"refs/heads/{rec['folder']}":
        return True, f"its worktree is not on its branch {rec['folder']}", tip
    status = git_read(g, path, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none")
    if status is None:
        return True, "git could not read its worktree", tip
    if status:
        return True, f"it has {len(status.splitlines())} uncommitted or untracked file(s)", tip
    try:
        subs = g.submodule_changes(path)
    except OSError as e:
        subs = [str(e)]
    if subs:
        return True, f"it has changes in a submodule ({'; '.join(subs)})", tip
    return True, "", tip


def resting(g, rec: dict, msgs: dict, panes: list[dict]) -> bool:
    """Its agent is idle or gone, and nothing is on the way to or from it."""
    state, _ = state_of(g, rec, panes, [])
    if state == "stopped":
        return rec["state"] == "stopped" or bool(rec.get("gone"))
    if state not in ("idle", "done"):
        return False
    mm = msg(g)
    mine = [m for m in msgs["messages"] if m["helperId"] == rec["id"]]
    if any(mm.open_question(m) or (m["to"] == "helper" and m["state"] in ("waiting", "sending")) for m in mine):
        return False
    turn = rec.get("turn")
    if not turn or any(m["to"] == "leader" and m["kind"] == "report" and m["at"] >= turn["at"] for m in mine):
        return True
    # An agy helper's turn may have ended in a question: watch() reads it first.
    if rec.get("agent") == "agy":
        return False
    # A message just typed may not show as a turn yet; one that was seen ends in watch().
    return not turn.get("worked") and time.time() - turn["at"] >= mm.UNSEEN


def tab_why(g, rec: dict, tabs: list[dict]) -> str:
    """Why grove may not close the helper's tab for a removal, or ""."""
    root = os.path.realpath(leader_path(g, rec))
    if len(tabs) > 1:
        return "its tab has other panes"
    if any(p["pane_id"] == os.environ.get("HERDR_PANE_ID") or any(g._inside(c, root) for c in p["cwds"]) for p in tabs):
        return f"the pane in tab {rec['folder']} is not the helper's own"
    return ""


def remove_merged(g, data: dict, msgs: dict, rec: dict, panes: list[dict]) -> str:
    """Close the helper's tab and remove its worktree and branch, checking again
    once the tab is closed. "" when done, else why it is kept. Never forced; the
    branch goes only if it is still at the commit checked. The caller holds the lock."""
    base, path = g.repo_root(rec["repo"]) / "main", helper_path(g, rec)
    merged, why, tip = unsaved(g, rec)
    if why or not merged:
        return why
    tabs = tab_panes(g, panes, rec)
    if why := tab_why(g, rec, tabs):
        return why
    for p in tabs:
        try:
            g.herdr("pane", "close", p["pane_id"])
        except g.HerdrError as e:
            return f"its tab could not be closed (herdr: {e})"
        rec["state"] = "stopped"
        rec.pop("turn", None)
    if path.is_dir() and g.psutil:
        deadline = time.monotonic() + HOLD_WAIT
        while (held := g.holders(path)) and time.monotonic() < deadline:
            time.sleep(0.2)
        if held:
            return f"processes still work in it ({', '.join(sorted({h['name'] for h in held}))})"
    merged, why, now = unsaved(g, rec)
    if why or not merged or now != tip:
        return why or "it got a new commit while grove was removing it"
    try:
        if path.is_dir():
            g.remove_worktree(base, path, False)
        g.git("worktree", "prune", cwd=base)
    except g.Fail as e:
        return str(e)
    # Only from the commit checked: one made since keeps the branch.
    if git_read(g, base, "update-ref", "-d", f"refs/heads/{rec['folder']}", tip) is None:
        return f"its branch {rec['folder']} changed while grove was removing it, so the branch is kept"
    git_read(g, base, "config", "--remove-section", f"branch.{rec['folder']}")
    data["helpers"] = [r for r in data["helpers"] if r["id"] != rec["id"]]
    drop_from(g, msgs, rec)
    return ""


def tidy_one(g, data: dict, msgs: dict, rec: dict, panes: list[dict]) -> str | None:
    """Remove one helper whose work is merged: "" when removed, why when it is
    kept and the leader should know, None when it is not time."""
    if rec["state"] == "queued" or not helper_path(g, rec).is_dir() or not resting(g, rec, msgs, panes) or not has_work(g, rec):
        return None
    merged, why, _ = unsaved(g, rec)
    if merged:
        rec["merged"] = True
    elif not rec.get("merged"):
        return None  # nothing of it was merged (as far as git can tell): its reports say what it holds
    return why or remove_merged(g, data, msgs, rec, panes)


def tidy(g, data: dict, msgs: dict, panes: list[dict], held: set[int]) -> None:
    """The runner's cleanup after a merge: a kept helper's reason is told to its leader once."""
    if not cleanup_on(g):
        return
    for rec in list(data["helpers"]):
        if rec["id"] in held:
            continue
        why = tidy_one(g, data, msgs, rec, panes)
        if why == "":
            g.ok(f"Helper {rec['name']} of {rec['leader']} removed: its work is merged.")
        elif why and why != rec.get("kept"):
            rec["kept"] = why
            msg(g).add(msgs, rec, "leader", "done", f"is kept, not removed: {why}. Its work is in {rec['folder']}.")


def tidy_now(g, data: dict, rec: dict) -> str | None:
    """tidy_one for a command that holds the lock: reads and writes what it needs."""
    if not cleanup_on(g):
        return None
    _, panes, _ = g.herdr_state()
    if panes is None:
        return None
    mm = msg(g)
    msgs = mm.read(g)
    before = json.dumps(msgs)
    why = tidy_one(g, data, msgs, rec, panes)
    if why:
        rec["kept"] = why
    if json.dumps(msgs) != before:
        mm.write(g, msgs)
    write(g, data)
    return why


def split_helpers(g, data: dict, repo: str, leader: str) -> tuple[list, list, list, list | None]:
    """A leader's started helpers, for its removal: (those that go with it,
    (record, why) of those that would lose something, records of starts that
    made nothing, herdr's panes). The caller holds the lock."""
    prune(g, data)
    panes = g.herdr_state()[1] if g.herdr_cli() else None
    go, stay, empty = [], [], []
    for rec in of_leader(data, repo, leader):
        if rec["state"] == "queued":
            continue
        # A start that died before it made anything leaves a record alone: nothing to lose.
        if not helper_path(g, rec).is_dir() and git_read(g, g.repo_root(repo) / "main", "branch", "--list", rec["folder"]) == "":
            empty.append(rec)
            continue
        if panes is None:
            why = "herdr cannot be read"
        else:
            state, _ = state_of(g, rec, panes, [])
            why = (f"its agent is {state}" if state not in ("idle", "done", "stopped")
                   else unsaved(g, rec)[1] or tab_why(g, rec, tab_panes(g, panes, rec)))
        (stay.append((rec, why)) if why else go.append(rec))
    return go, stay, empty, panes


def leader_check(g, repo: str, leader: str, force: bool) -> list[int]:
    """grove remove of a task that has helpers: refuses, with nothing changed,
    while one of them holds work that would be left behind (not with force).
    Returns the ids of those that may go with it."""
    with locked(g):
        go, stay, _, _ = split_helpers(g, read(g), repo, leader)
    if stay and not force:
        raise g.Fail(f"{leader} has helper(s) with work that would be left behind: "
                     + "; ".join(f"{r['name']} ({why})" for r, why in stay)
                     + ". Merge them or grove helper remove <name>, or re-run with --force (it keeps their worktrees).")
    return [r["id"] for r in go]


def leader_leaves(g, repo: str, leader: str, may_go: list[int]) -> None:
    """The leader's worktree is gone: the merged and clean helpers (and those
    never started) go with it, any other is left as it is. Only now, so that a
    removal of the leader that is refused takes none. may_go is leader_check's:
    closing the leader's workspace since closed the helpers' tabs, so one that
    was working looks stopped now. Never raises: the leader's removal goes on."""
    try:
        with locked(g):
            data = read(g)
            go, stay, empty, panes = split_helpers(g, data, repo, leader)
            mine = of_leader(data, repo, leader)
            if not mine:
                return
            stay += [(r, "it was not merged and at rest when the removal was checked") for r in go if r["id"] not in may_go]
            go = [r for r in go if r["id"] in may_go]
            mm = msg(g)
            msgs = mm.read(g)
            data["helpers"] = [r for r in data["helpers"] if r not in empty]
            write(g, data)
            for rec in [r for r in mine if r["state"] == "queued"]:
                drop_queued(g, data, rec)
                write(g, data)
                drop_from(g, msgs, rec)
                g.note(f"  Helper {rec['name']} is out of the queue: it never started.")
            for rec in go:
                why = remove_merged(g, data, msgs, rec, panes)
                write(g, data)
                if why:
                    stay.append((rec, why))
                else:
                    g.note(f"  Helper {rec['name']} removed with it: {rec['folder']} and its branch.")
            if msgs["messages"]:
                mm.write(g, msgs)
            if stay:
                left = ", ".join(f"{r['folder']} ({why})" for r, why in stay)
                g.note(f"{leader}'s helper(s) stay: {left}. grove helper remove <name> --leader {repo}/{leader} removes one.")
    except (g.Fail, OSError) as e:
        g.warn(f"{leader}'s helpers were not looked at: {e}")


# --- who is asking, and what the helper may do ---------------------------------

def refuse_helper(g) -> None:
    """Helpers cannot start, stop or merge helpers."""
    here = Path(os.path.realpath(os.getcwd()))
    try:
        parts = here.relative_to(os.path.realpath(g.DEV_ROOT)).parts
    except ValueError:
        parts = ()
    inside = os.environ.get(ENV) or (len(parts) > 1 and g.helper_folder(parts[1]))
    if not inside and os.environ.get("HERDR_PANE_ID") and g.herdr_cli():
        _, panes, _ = g.herdr_state()
        inside = any(p["pane_id"] == os.environ["HERDR_PANE_ID"] and g.helper_pane(p) for p in panes or [])
    if inside:
        raise g.Fail("A helper cannot start, stop, merge or remove helpers: say what you need in your last message, "
                     "and your leader reads it.")


def leader_of(g, asked: str | None) -> tuple[str, str, Path, str]:
    """(repo, folder, path, branch) of the task the helpers belong to: --leader, else the worktree this runs in."""
    how = "run it in the task's worktree, or give --leader <repo>/<folder>"
    if asked:
        repo, _, folder = asked.replace("\\", "/").partition("/")
    else:
        try:
            repo, folder = g.worktree_args(None, None, "helper")
        except g.Fail:
            raise g.Fail(f"grove helper belongs to a task: {how}.") from None
    path = g.repo_root(repo) / folder
    if not repo or not folder or folder == "main" or not path.is_dir():
        raise g.Fail(f"No task's worktree there: {how}.")
    if g.REVIEW_RE.match(folder) or g.helper_folder(folder):
        raise g.Fail(f"{folder} is {'a review checkout' if g.REVIEW_RE.match(folder) else 'a helper'}: it has no helpers.")
    branch = g.git_out("branch", "--show-current", cwd=path)
    if not branch:
        raise g.Fail(f"{path} has no branch checked out: a helper is cut from the leader's branch.")
    return repo, folder, path, branch


def leader_agent(g, repo: str, path: Path, spaces: list[dict], panes: list[dict]) -> tuple[str, str, str | None]:
    """(the leader's workspace id, its agent's kind, the permission mode no
    helper may exceed, or None when grove does not know the leader's)."""
    label = g.herdr_label(repo, path.name)
    own = [w["workspace_id"] for w in spaces if w.get("label") == label]
    if not own:  # renamed: the one whose agent works in the leader's worktree
        root = os.path.realpath(path)
        own = [p["workspace_id"] for p in panes if p.get("agent") and not g.helper_pane(p)
               and any(g._inside(c, root) for c in p.get("cwds") or [])][:1]
    if not own:
        raise g.Fail(f"No herdr workspace \"{label}\" is open: a helper opens as a tab in the leader's (grove open {repo} {path.name}).")
    agents = [p for p in panes if p["workspace_id"] in own and p.get("agent") and not g.helper_pane(p)]
    mine = [p for p in agents if p["pane_id"] == os.environ.get("HERDR_PANE_ID")]
    agents = mine or agents
    recorded = g.recorded_agent(path)
    kind = agents[0]["agent"] if agents else None
    if recorded and (kind is None or g.herdr_start_kind(recorded) == kind):
        kind = recorded
    kind = kind or g.worktree_agent(path)
    try:
        sessions = g.tui_module("helper").Sessions(extra=g.claude_homes()[1:])
    except Exception:  # noqa: BLE001 - no textual: the mode grove set, not the transcript's
        sessions = None
    modes = [g.pane_mode(path, p, sessions)["mode"] for p in agents] or [g.recorded_mode(path) or g.policy_mode(repo)]
    if any(m is None for m in modes):
        return own[0], kind, None
    # Claude Code's own "plan" and the like have no place in grove's order: the safest one.
    ceiling = min((m if m in g.MODES else g.MODES[0] for m in modes), key=g.MODES.index)
    return own[0], kind, ceiling


def helper_mode(g, asked: str | None, ceiling: str | None, kind: str) -> str | None:
    """The mode the helper starts in: the leader's, or a safer one asked for."""
    if ceiling is None:
        if asked not in (None, g.MODES[0]):
            raise g.Fail(f"The leader's permission mode is not known, so a helper can only be given --mode {g.MODES[0]} "
                         "or the agent's own default.")
        return asked
    want = asked or ceiling
    if g.MODES.index(want) > g.MODES.index(ceiling):
        raise g.Fail(f"The leader is in {ceiling}: a helper cannot be given {want}, which allows more.")
    if "custom" in g.agent_specs()[kind] and want != "full":
        raise g.Fail(f"grove cannot set {g.agent_name_of(kind)}'s permission mode, so it cannot hold a helper to {want}.")
    return want


# --- the process and processor cap ---------------------------------------------

def shell_of(pid: int) -> str:
    """The program a pane's shell runs. From inside a user namespace (an account
    wrapper around the leader) a process outside it shows no exe link: its name
    and command line are still readable."""
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except PermissionError:
        name = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
        first = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[0].decode("utf-8", "replace")
        return first if os.path.isabs(first) and os.path.basename(first) == name else name


def cap_pane(g, pane: str, folder: str, limits: dict) -> str:
    """Move the pane's shell into a systemd user scope of its own with the cap,
    so the agent started there and everything it starts are inside it. "" when
    done, else why the helper starts without one."""
    props = []
    if limits["tasksMax"]:
        props += ["-p", f"TasksMax={limits['tasksMax']}"]
    if limits["cpuPercent"]:
        props += ["-p", f"CPUQuota={max(1, (os.cpu_count() or 1) * min(100, limits['cpuPercent']))}%"]
    if not props:
        return "helperLimits turns both caps off"
    if not sys.platform.startswith("linux"):
        return "caps need Linux's systemd scopes"
    run = shutil.which("systemd-run")
    if not run:
        return "systemd-run is not installed"
    probe = [run, "--user", "--scope", "--quiet", "--collect"]
    try:
        r = subprocess.run([*probe, *props, "--", "true"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"systemd-run failed: {e}"
    if r.returncode:
        lines = (r.stderr or "").strip().splitlines()
        return f"systemd-run failed: {lines[-1] if lines else f'exit {r.returncode}'}"
    try:
        pid = g.herdr("pane", "process-info", "--pane", pane)["process_info"]["shell_pid"]
        shell = shell_of(pid)
    except (g.HerdrError, KeyError, OSError) as e:
        return f"the pane's shell could not be read ({e})"
    if Path(shell).name not in CAP_SHELLS:
        return f"the pane's shell, {Path(shell).name}, is not one grove moves"
    unit = f"grove-{re.sub(r'[^A-Za-z0-9_.-]', '-', folder)[:80]}-{os.urandom(3).hex()}.scope"
    words = [*probe, f"--unit={unit}", *props, "--", shell, "-i"]
    try:
        g.herdr("pane", "run", pane, "exec " + g.shell_line(words))
    except g.HerdrError as e:
        return f"herdr: {e}"
    deadline = time.monotonic() + CAP_WAIT
    while time.monotonic() < deadline:
        try:
            if unit in Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8"):
                return ""
        except OSError:
            break
        time.sleep(0.2)
    return "the pane's shell did not move into the scope"


def msg(g):
    return g.sibling_module("grove_helper_msg")


# --- start --------------------------------------------------------------------

def brief_text(g, rec: dict, branch: str, sha: str, profile: dict | None = None) -> str:
    kind = rec.get("agent")
    ask = 'ask your leader: grove helper ask "<question>", then end your turn'
    report = ('send a short report: grove helper report "<what you changed, what you tested, what is left>". '
              "For a long text use - and pipe it in.")
    refused = "If those commands are refused, say the same in your last message and stop: "
    if kind == "agy":
        ask = 'end your turn with a last message whose first line is "QUESTION: <your question>"'
        report = "end your turn with a short report as your last message: what you changed, what you tested, what is left."
        refused = ("grove passes your last message to your leader. Antigravity's sandbox cannot run git or grove in this "
                   "worktree. For git, ask to run outside the sandbox: the user approves it. Do without grove helper ask and "
                   "report, which would ask the same.")
    elif kind in msg(g).READ_SAID:
        refused += "your leader gets it."
    else:
        refused += "your leader is told that you finished, and looks in your tab."
    text = f"""# Helper {rec['name']} of {rec['leader']} ({rec['repo']})

You are a helper. Your leader is the agent working on {rec['leader']} (branch {branch}); you do one part of its work and report to it, not to the user.

## Your part

{rec['task'].strip()}

## Rules

- Work only in this worktree. Its branch, {rec['folder']}, was cut from the leader's at {sha}.
- Commit your work here as you go; your leader merges this branch into its own. Do not push it, open a pull request, or merge it anywhere.
- Do not start helpers or other agents.
- Do not notify or message the user. If you cannot go on, or need a decision, {ask}. The answer arrives as your next message, starting with "[grove]".
- When you are done, leave nothing uncommitted and {report}
- {refused}
"""
    return g.profiles_module().compose_brief(profile, text) if profile else text


def discard(g, rec: dict, pane: str | None) -> None:
    """A start that failed: its pane, and a worktree with nothing in it."""
    if pane:
        try:
            g.herdr("pane", "close", pane)
        except g.HerdrError as e:
            g.warn(f"herdr: {e}: close pane {pane} yourself.")
    path, base = helper_path(g, rec), g.repo_root(rec["repo"]) / "main"
    if not path.is_dir() or g.git_out("status", "--porcelain", cwd=path):
        return
    if g.git_count(f"{g.base_branch(base, rec['folder'])}..{rec['folder']}", base):
        return  # an agent that did start committed something: kept
    try:
        g.remove_worktree(base, path, False)
        g.git("branch", "-D", rec["folder"], cwd=base, quiet=True)  # nothing of its own on it
    except g.Fail as e:
        g.warn(str(e))


def launch(g, data: dict, rec: dict, spaces: list[dict], panes: list[dict]) -> None:
    """The worktree, the tab, the cap and the agent. The caller holds the lock
    and has checked there is room. A failure leaves nothing behind and raises."""
    repo, path, lpath = rec["repo"], helper_path(g, rec), leader_path(g, rec)
    _, leader, _, branch = leader_of(g, f"{repo}/{rec['leader']}")
    wid, kind, ceiling = leader_agent(g, repo, lpath, spaces, panes)
    mode = rec.get("mode")
    if mode and ceiling and g.MODES.index(mode) > g.MODES.index(ceiling):
        mode = ceiling  # the leader was turned down since it asked
    mode = helper_mode(g, mode, ceiling, kind)
    model = rec.get("model") if rec.get("agent") in (None, kind) else None
    model = model or (g.default_model() if kind == g.default_agent() else None)
    if not g.herdr_start_kind(kind):
        raise g.Fail(f"herdr knows no kind for {g.agent_name_of(kind)}, so grove cannot follow it as a helper.")
    entry = g.find_repo(repo) if g.accounts_config() else None
    account = g.account_env(entry, kind) if entry else []  # refuses an account that is not signed in
    if g.git_out("status", "--porcelain", cwd=lpath):
        g.note(f"  {leader} has uncommitted changes: the helper starts from its last commit, without them.")
    if any(p["pane_id"] == os.environ.get("HERDR_PANE_ID") and not g.helper_pane(p) for p in panes):
        rec["leaderPane"] = os.environ["HERDR_PANE_ID"]
    rec.update(state="starting", at=int(time.time()), agent=kind, mode=mode)
    rec.pop("queue", None)
    write(g, data)
    pane = None
    profile = None
    try:
        g.add_change_worktree(repo, rec["folder"], 3, branch, cut_from=branch)
        if rec.get("profile"):
            gp = g.profiles_module()
            profile = gp.resolve_profile(g, rec["profile"], repo, path)
            gp.record_profile(g, path, profile["name"])
        brief = g.write_grove_brief(
            f"{repo}-{rec['folder']}",
            brief_text(g, rec, branch, g.git_out("rev-parse", "--short", "HEAD", cwd=path), profile=profile),
        )
        g.trust_for_account(path, kind, g.account_for(entry) if entry else None)
        pane = new_tab(g, rec, wid, account, kind, model, g.brief_prompt(brief), mode, profile=profile)
        start_agent(g, rec, pane, kind, mode)
    except (g.Fail, Later, g.HerdrError, OSError) as e:
        discard(g, rec, pane and pane["pane_id"])
        data["helpers"] = [r for r in data["helpers"] if r["id"] != rec["id"]]
        write(g, data)
        raise g.Fail(f"Helper {rec['name']} did not start: {e}") from None
    rec.update(state="running", turn={"at": time.time()})
    write(g, data)
    g.ok(f"Helper {rec['name']} started: {g.agent_name_of(kind)}" + (f", mode {mode}" if mode else "")
         + (f", profile {profile['name']}" if profile else "")
         + f", in tab {rec['folder']}. grove helper list shows it; grove helper merge {rec['name']} takes its work.")


def new_tab(g, rec: dict, wid: str, account: list[str], kind: str, model: str | None, prompt: str | None,
            mode: str | None, resume: list[str] | None = None, profile: dict | None = None) -> dict:
    """The helper's tab in its leader's workspace, its pane marked as the
    helper's: {"pane_id", "args": the agent's}. Its terminal's id goes in the
    record, so that a restart of herdr shows."""
    # Helpers stay fenced (GH-266 / PR #267): never pass path / --add-dir for shared .git data.
    args, env = g.agent_command(kind, model, prompt, mode, resume)
    reserved = [*account, *env, f"{ENV}={rec['folder']}"]
    prof_env = g.profiles_module().profile_env_list(profile, reserved) if profile else []
    env = [*prof_env, *reserved]
    made = g.herdr("tab", "create", "--workspace", wid, "--cwd", str(helper_path(g, rec)), "--label", rec["folder"], "--no-focus",
                   *[x for kv in env for x in ("--env", kv)])
    rec["term"] = made["root_pane"].get("terminal_id")
    return {"pane_id": made["root_pane"]["pane_id"], "args": args, "account": account}


def start_agent(g, rec: dict, pane: dict, kind: str, mode: str | None) -> None:
    """Cap the pane's shell and start the helper's agent there."""
    path, pane, args, account = helper_path(g, rec), pane["pane_id"], pane["args"], pane["account"]
    why = cap_pane(g, pane, rec["folder"], helper_limits(g))
    if why:
        g.note(f"  No cap on its processes or processor share: {why}.")
    if why := g.pane_refusal(pane, account, g.herdr_start_kind(kind)):   # after the cap: that is the shell the agent gets
        raise Later(why) if isinstance(why, g.PaneSlow) else g.Fail(why)
    g.record_agent(path, kind)
    g.record_mode(path, mode)
    entry = g.find_repo(rec["repo"]) if g.accounts_config() else None
    g.record_account(path, kind, g.account_for(entry)["name"] if entry else None)
    spec = g.agent_specs()[kind]
    if "custom" in spec:
        args = [*spec["custom"]["command"][1:], *args]
    name = g.agent_name(rec["folder"], {x.get("name") for x in g.herdr("agent", "list")["agents"]})
    since = time.time()
    try:
        g.herdr("agent", "start", name, "--kind", g.herdr_start_kind(kind), "--pane", pane,
                *(["--", *args] if args else []), timeout=60)
        if g.herdr_start_kind(kind) == "agy":
            g.agy_begin(pane, args, since)
    except g.HerdrError as e:
        if e.code != "agent_not_ready" and not g.herdr_pane_runs_agent(pane):
            raise
        g.note(f"  herdr: {e}: look at tab {rec['folder']} if it does not get going.")


# --- after a restart of herdr or the machine ------------------------------------

def started_by_grove(g, p: dict, folder: str) -> bool | None:
    """Whether a process of the pane carries the helper's mark, which only the
    tab grove made has: herdr brings a pane back without it. None: not readable."""
    seen = None
    for pid in p.get("pids") or ():
        try:
            if g.psutil.Process(pid).environ().get(ENV) == folder:
                return True
            seen = False
        except Exception:  # noqa: BLE001 - no psutil, gone, or not ours to read
            continue
    return seen


def restore(g, data: dict, msgs: dict, panes: list[dict]) -> set[int]:
    """herdr brings a helper's tab back with a bare resume of its agent: no
    permission mode, model, account, mark or cap. Such a helper is started again
    in its tab with its own session and all of those; one that cannot be is
    closed and reported to its leader. Returns the ids nothing may be typed to
    in this look. The caller holds the lock."""
    held = set()
    for rec in data["helpers"]:
        if rec["state"] != "running" or rec.get("gone"):
            continue
        tabs = [p for p in tab_panes(g, panes, rec) if p.get("terminal")]
        # A resume that is being tried again: nothing of grove's runs there yet.
        again = rec.get("retry") and not any(p.get("agent") and started_by_grove(g, p, rec["folder"]) for p in tabs)
        if again:
            held.add(rec["id"])
            if not any(p["pane_id"] == os.environ.get("HERDR_PANE_ID") for p in tabs):
                relaunch(g, data, msgs, rec, tabs, panes)
            continue
        rec.pop("retry", None)
        if not tabs:
            continue
        mine = next((p for p in tabs if p["terminal"] == rec.get("term")), None)
        if mine is None:
            marks = [(p, started_by_grove(g, p, rec["folder"])) for p in tabs]
            mine = next((p for p, m in marks if m), None)
            if mine is None:
                held.add(rec["id"])
                # Unreadable: left as it is, and looked at again. Never the pane this runs in.
                if all(m is False for _, m in marks) and not any(p["pane_id"] == os.environ.get("HERDR_PANE_ID") for p in tabs):
                    relaunch(g, data, msgs, rec, tabs, panes)
                continue
            rec["term"] = mine["terminal"]
        if mine.get("agent") and mine.get("session"):
            rec["session"] = mine["session"]
    return held


def resume_args(g, rec: dict, session: str | None, kind: str, entry: dict | None) -> list[str]:
    """The arguments that continue the helper's own session, as for any agent grove restarts."""
    account = g.account_for(entry) if entry else None
    if why := g.resume_unsafe(account, kind):
        raise g.Fail(why)
    if kind == "claude":
        if not session and (newest := g.claude_transcript_any(helper_path(g, rec), None)):
            session = newest.stem  # restarted before a look recorded it: only the helper works in that folder
        if not session or not g.claude_session_there(session, account):
            raise g.Fail("its session was not found")
        return ["--resume", session]
    if kind == "codex":
        return ["resume", "--last"]  # the newest of this folder, which only the helper works in
    if kind in ("opencode", "agy"):
        return ["--continue"]
    raise g.Fail(f"grove cannot resume {g.agent_name_of(kind)}")


class Later(Exception):
    """A resume failed for a reason that may pass."""


def close_panes(g, ids: list[str]) -> list[str]:
    """Closes them; the ids of those still open."""
    left = []
    for pane_id in ids:
        try:
            g.herdr("pane", "close", pane_id)
        except g.HerdrError as e:
            if not str(e.code).endswith("not_found"):
                g.warn(f"herdr: {e}: pane {pane_id} is still open.")
                left.append(pane_id)
    return left


def relaunch(g, data: dict, msgs: dict, rec: dict, old: list[dict], panes: list[dict]) -> None:
    """Start the helper again in a new tab, and close the bare one. What may
    pass (herdr's errors, a leader's workspace that is not found) is tried again
    at the next looks, for RESUME_FOR."""
    repo, pane, leftover = rec["repo"], None, [p["pane_id"] for p in old]
    session = next((p["session"] for p in old if p.get("session")), rec.get("session"))
    try:
        if not helper_path(g, rec).is_dir():
            raise g.Fail("its worktree is gone")
        spaces, _, why = g.herdr_state()
        if why:
            raise Later(why)
        try:
            wid, _, ceiling = leader_agent(g, repo, leader_path(g, rec), spaces, panes)
        except g.Fail as e:
            raise Later(str(e)) from None
        kind, mode = rec["agent"], rec.get("mode")
        if ceiling is None and mode:
            mode = g.MODES[0]  # the leader's mode cannot be told (not back yet, say): the safest
        elif mode and g.MODES.index(mode) > g.MODES.index(ceiling):
            mode = ceiling
        mode = helper_mode(g, mode, ceiling, kind)
        entry = g.find_repo(repo) if g.accounts_config() else None
        account = g.account_env(entry, kind) if entry else []
        resume = resume_args(g, rec, session, kind, entry)
        if session:
            rec["session"] = session  # kept for another try, once the bare pane is closed
        model = rec.get("model") or (g.default_model() if kind == g.default_agent() else None)
        profile = None
        if rec.get("profile"):
            try:
                profile = g.profiles_module().resolve_profile(g, rec["profile"], repo, helper_path(g, rec))
            except g.Fail as e:
                g.warn(f"Helper {rec['name']}: brief profile \"{rec['profile']}\" could not be loaded on resume ({e}).")
        # The new tab first: closing the old one first could close the workspace.
        pane = new_tab(g, rec, wid, account, kind, model, None, mode, resume, profile=profile)
        leftover = close_panes(g, leftover)
        if leftover:
            raise Later("its old pane could not be closed")  # two agents must not share a session
        start_agent(g, rec, pane, kind, mode)
    except (Later, g.HerdrError) as e:
        if pane:
            close_panes(g, [pane["pane_id"]])
        retry = rec.setdefault("retry", {"since": time.time()})
        if time.time() - retry["since"] < RESUME_FOR:
            if retry.get("why") != str(e):
                retry["why"] = str(e)
                g.warn(f"Helper {rec['name']} of {rec['leader']} is not resumed yet ({e}): trying again.")
            return
        give_up(g, msgs, rec, leftover, str(e))
        return
    except (g.Fail, OSError) as e:
        give_up(g, msgs, rec, leftover + ([pane["pane_id"]] if pane else []), str(e))
        return
    rec.pop("retry", None)
    rec["mode"] = mode
    rec.pop("blocked", None)
    if "turn" in rec:
        rec["turn"] = {"at": time.time()}  # its turn was cut off: reported if it does not go on
    g.ok(f"Helper {rec['name']} of {rec['leader']} resumed after a restart.")


def give_up(g, msgs: dict, rec: dict, open_ids: list[str], why: str) -> None:
    """Close its panes and tell its leader. A pane that will not close runs
    without grove's mode and limit, so the helper is not marked stopped: the
    next look tries again."""
    if left := close_panes(g, open_ids):
        retry = rec.setdefault("retry", {"since": time.time()})
        if not retry.get("told"):
            retry["told"] = True
            msg(g).add(msgs, rec, "leader", "done",
                       f"could not be resumed after a restart ({why}), and its pane {', '.join(left)} could not be closed. "
                       "It runs without its permission mode and limits: tell the user to close it. grove keeps trying.")
        return
    rec["state"] = "stopped"
    rec.pop("turn", None)
    rec.pop("retry", None)
    msg(g).add(msgs, rec, "leader", "done",
               f"could not be resumed after a restart ({why}). It was not started again. {msg(g).work_line(g, sys.modules[__name__], rec)}\n"
               f"Its work is in {rec['folder']}: grove helper merge {rec['name']}, or grove helper remove {rec['name']}.")


def start(g, a) -> None:
    refuse_helper(g)
    repo, leader, path, branch = leader_of(g, a.leader)
    name = a.name or ""
    if not NAME_RE.match(name):
        raise g.Fail("Give the helper a name: letters, digits and '-' (grove helper start <name> --task \"...\").")
    if a.task and a.task_file:
        raise g.Fail("Give --task or --task-file, not both.")
    try:
        task = sys.stdin.read() if a.task_file == "-" else Path(a.task_file).read_text(encoding="utf-8") if a.task_file else a.task or ""
    except OSError as e:
        raise g.Fail(f"--task-file {a.task_file}: {e}") from None
    if not task.strip():
        raise g.Fail("Give the helper its part of the work: --task \"...\" or --task-file <file>.")
    gp = g.profiles_module()
    asked_profile = getattr(a, "profile", None)
    prof_name = gp.effective_profile_name(g, repo, asked_profile, path, use_recorded=True, strict=True)
    if prof_name:
        gp.resolve_profile(g, prof_name, repo, path)
    with locked(g):
        data = read(g)
        prune(g, data)
        queued = g.queue_read()["items"]
        spaces, panes = herdr_now(g)
        for old in of_leader(data, repo, leader):
            if old["name"].lower() != name.lower():
                continue
            if old["state"] == "queued" and state_of(g, old, panes, queued)[0] in ("stopped", "failed"):
                drop_queued(g, data, old)  # taken out of the queue, or it failed there: ask again
            else:
                raise g.Fail(f"{leader} has a helper '{old['name']}' already: another name, or grove helper remove {old['name']}.")
        folder = folder_of(leader, name)
        base = g.repo_root(repo) / "main"
        if (g.repo_root(repo) / folder).exists() or g.git_out("branch", "--list", folder, cwd=base):
            raise g.Fail(f"A worktree or branch {folder} exists already: give the helper another name.")
        limit, where = max_helpers(g, repo, branch)
        if limit == 0:
            raise g.Fail(f"This task may have no helpers: the limit is 0 ({where}).")
        _, kind, ceiling = leader_agent(g, repo, path, spaces, panes)
        rec = {"id": data["next"], "repo": repo, "leader": leader, "name": name, "folder": folder, "task": task.strip(),
               "model": a.model, "mode": helper_mode(g, a.mode, ceiling, kind), "agent": kind, "state": "queued",
               "at": int(time.time()), **({"profile": prof_name} if prof_name else {})}
        data["next"] += 1
        data["helpers"].append(rec)
        why = no_room(g, data, rec, branch, panes)
        if not why:
            launch(g, data, rec, spaces, panes)
            brief_leader(g, data, rec)
            msg(g).ensure(g)
            return
        item = g.queue_add(a, argv=["helper", "start", name, "--leader", f"{repo}/{leader}"], helper=rec["id"])
        rec["queue"] = item["id"]
        write(g, data)
    g.ok(f"Helper {name} waits ({why}): queued as #{item['id']}. It starts by itself when there is room (grove helper list).")
    brief_leader(g, data, rec)  # here, not at the start itself: the runner's output is a log
    g.queue_ensure_runner()


def brief_leader(g, data: dict, rec: dict) -> None:
    """How to lead, said to the leader with its first helper."""
    if len(of_leader(data, rec["repo"], rec["leader"])) == 1:
        print(msg(g).leader_brief(g, rec))


def start_queued(g, item: dict) -> bool:
    """The queue runner's turn for a waiting helper: False while there is no
    room for it (or another grove holds the helpers: the next look tries again),
    True once it started or nothing is left to start. A start that fails raises,
    and the queue keeps the item with its error."""
    with locked(g, or_not=True) as held:
        if not held:
            return False
        data = read(g)
        rec = next((r for r in data["helpers"] if r["id"] == item["helper"]), None)
        if rec is None or rec["state"] != "queued":
            return True
        _, _, _, branch = leader_of(g, f"{rec['repo']}/{rec['leader']}")
        spaces, panes, _ = g.herdr_state()
        if panes is None or no_room(g, data, rec, branch, panes):  # herdr away for a moment: it waits
            return False
        try:
            launch(g, data, rec, spaces, panes)
        except g.Fail:
            # launch drops the record of a start that left nothing: keep it, so list says why.
            if not any(r["id"] == rec["id"] for r in data["helpers"]):
                data["helpers"].append({**rec, "state": "queued", "queue": item["id"]})
                write(g, data)
            raise
    return True


def drop_queued(g, data: dict, rec: dict) -> None:
    q = g.queue_read()
    q["items"] = [i for i in q["items"] if i["id"] != rec.get("queue")]
    g.queue_write(q)
    data["helpers"] = [r for r in data["helpers"] if r["id"] != rec["id"]]


# --- list, stop, merge, remove, limit ------------------------------------------

def git_state(g, rec: dict, branch: str) -> dict:
    path = helper_path(g, rec)
    if not path.is_dir():
        return {"ahead": 0, "dirty": 0}
    status = g.git_out("status", "--porcelain", cwd=path)
    return {"ahead": g.git_count(f"{branch}..{rec['folder']}", g.repo_root(rec["repo"]) / "main"),
            "dirty": len(status.splitlines())}


def show(g, a) -> None:
    repo, leader, _, branch = leader_of(g, a.leader)
    with locked(g):
        data = read(g)
        before = len(data["helpers"])
        prune(g, data)
        if len(data["helpers"]) != before:
            write(g, data)
    mine = of_leader(data, repo, leader)
    panes = g.herdr_state()[1] if g.herdr_cli() else None
    queued = g.queue_read()["items"]
    rows = []
    for r in mine:
        state, pane = state_of(g, r, panes, queued)
        error = next((i.get("error") for i in queued if i["id"] == r.get("queue")), None) if r["state"] == "queued" else None
        rows.append({"name": r["name"], "state": state, "agent": r.get("agent") or "", "mode": r.get("mode") or "",
                     "folder": r["folder"], "path": str(helper_path(g, r)), "branch": r["folder"], "pane": pane,
                     "error": error or "", **git_state(g, r, branch)})
    limit, where = max_helpers(g, repo, branch)
    if a.json:
        print(json.dumps({"version": VERSION, "repo": repo, "leader": leader, "max": limit, "helpers": rows}))
        return
    if not rows:
        print(f"{leader} has no helpers (limit {limit}, {where}).")
        return
    g.table(["HELPER", "STATE", "AGENT", "MODE", "COMMITS", "UNCOMMITTED", "FOLDER"],
            [[r["name"], r["state"] + (f": {r['error']}" if r["error"] else ""), r["agent"] or "-", r["mode"] or "-",
              str(r["ahead"]), str(r["dirty"]), r["folder"]] for r in rows])
    g.dim(f"Limit {limit} open at once ({where}). COMMITS: not yet in {branch}.")


def stop(g, a) -> None:
    refuse_helper(g)
    repo, leader, lpath, _ = leader_of(g, a.leader)
    with locked(g):
        data = read(g)
        rec = find(g, data, repo, leader, a.name or "")
        if rec["state"] == "queued":
            drop_queued(g, data, rec)
            write(g, data)
            g.ok(f"Helper {rec['name']} is out of the queue: it never started.")
            return
        _, panes = herdr_now(g)
        root = os.path.realpath(lpath)
        closed = 0
        for p in tab_panes(g, panes, rec):
            # Never the pane this runs in, nor one working in the leader's worktree, whatever tab it was moved to.
            if p["pane_id"] == os.environ.get("HERDR_PANE_ID") or any(g._inside(c, root) for c in p["cwds"]):
                g.warn(f"pane {p['pane_id']} in tab {rec['folder']} is not the helper's own: left open.")
                continue
            try:
                g.herdr("pane", "close", p["pane_id"])
                closed += 1
            except g.HerdrError as e:
                raise g.Fail(f"herdr: {e}: pane {p['pane_id']} is still open.") from None
        rec["state"] = "stopped"
        rec.pop("turn", None)
        rec.pop("blocked", None)
        rec.pop("retry", None)
        write(g, data)
        drop_messages(g, rec)
        why = tidy_now(g, data, rec)
    said = f"Helper {rec['name']} {'stopped' if closed else 'was not running'}."
    if why == "":
        g.ok(f"{said} Its work is merged and nothing in it is unsaved: {rec['folder']} and its branch are removed.")
    else:
        g.ok(f"{said} Its worktree and branch stay ({rec['folder']}{f': {why}' if why else ''}).")


def drop_messages(g, rec: dict) -> None:
    """Nothing more is typed to a helper that is stopped or removed, and its open
    questions need no answer; its reports to the leader still arrive."""
    mm = msg(g)
    data = mm.read(g)
    drop_from(g, data, rec)
    if data["messages"]:
        mm.write(g, data)


def drop_from(g, data: dict, rec: dict) -> None:
    mm = msg(g)
    mm.drop(data, rec["id"], to="helper")
    mm.drop(data, rec["id"], ("permission",))
    for m in data["messages"]:
        if m["helperId"] == rec["id"] and m["kind"] == "ask" and m["state"] in ("waiting", "delivered"):
            m["state"] = "dropped"


def require_quiet(g, rec: dict, what: str) -> None:
    """Refuse to take or remove the work of a helper that may still be making it."""
    if rec["state"] == "queued":
        raise g.Fail(f"Helper {rec['name']} has not started yet: nothing to {what}.")
    _, panes = herdr_now(g)
    state, _ = state_of(g, rec, panes, [])
    if state in ("starting", "working", "blocked", "unknown"):
        raise g.Fail(f"Helper {rec['name']} is {'waiting at a prompt' if state == 'blocked' else state}: let it finish, "
                     f"or grove helper stop {rec['name']}, then {what} it.")


def merge(g, a) -> None:
    refuse_helper(g)
    repo, leader, lpath, branch = leader_of(g, a.leader)
    with locked(g):
        data = read(g)
        rec = find(g, data, repo, leader, a.name or "")
        require_quiet(g, rec, "merge")
        path = helper_path(g, rec)
        if not path.is_dir():
            raise g.Fail(f"{path} is gone: there is nothing to merge.")
        if dirty := g.git_out("status", "--porcelain", cwd=path):
            raise g.Fail(f"Helper {rec['name']} has {len(dirty.splitlines())} uncommitted file(s) in {path}: "
                         "have it commit them first. Nothing was merged.")
        if subs := g.submodule_changes(path):
            raise g.Fail(f"Helper {rec['name']} has changes in a submodule ({'; '.join(subs)}). Nothing was merged.")
        if g.git_ok("rev-parse", "--verify", "--quiet", "MERGE_HEAD", cwd=lpath):
            raise g.Fail(f"{leader} is in the middle of a merge: finish it first. Nothing was merged.")
        if g.git_out("status", "--porcelain", "--untracked-files=no", cwd=lpath):
            raise g.Fail(f"{leader} has uncommitted changes: commit them before merging a helper. Nothing was merged.")
        base = g.repo_root(repo) / "main"
        n = g.git_count(f"{branch}..{rec['folder']}", base)
        if not n:
            g.note(f"Helper {rec['name']} has no commits {branch} lacks: nothing to merge.")
            after_merge(g, data, rec)
            return
        r = subprocess.run(["git", "-C", str(lpath), "merge", "--no-edit", rec["folder"]],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            clashes = g.git_out("diff", "--name-only", "--diff-filter=U", cwd=lpath).splitlines()
            if g.git_ok("rev-parse", "--verify", "--quiet", "MERGE_HEAD", cwd=lpath):
                g.git("merge", "--abort", cwd=lpath, check=True)
            if clashes:
                raise g.Fail(f"Helper {rec['name']}'s work conflicts with {branch} in {', '.join(clashes)}. Nothing was changed: "
                             f"have it merge {branch} into its branch and resolve them, or merge {rec['folder']} by hand.")
            raise g.Fail(f"git merge {rec['folder']} failed, and nothing was changed:\n{(r.stdout or '').strip()}")
        g.ok(f"Merged {n} commit(s) of helper {rec['name']} into {branch}.")
        if branch == cut_from(g, rec):
            rec["merged"] = True
            write(g, data)
        after_merge(g, data, rec)


def after_merge(g, data: dict, rec: dict) -> None:
    """Say what becomes of a helper whose work is in the leader's branch."""
    if not cleanup_on(g):
        g.dim(f"  grove helper stop {rec['name']} frees its slot.")
        return
    if (into := cut_from(g, rec)) and lacking(g, rec)[0]:
        g.note(f"  Helper {rec['name']} is kept: its work is not in {into}, the branch it was cut from.")
        return
    why = tidy_now(g, data, rec)
    if why == "":
        g.ok(f"Helper {rec['name']} removed: its tab, {rec['folder']} and its branch.")
    elif why:
        g.note(f"  Helper {rec['name']} is kept: {why}.")
    elif has_work(g, rec):
        g.dim(f"  grove removes it once its agent is idle and nothing is on the way to it.")


def remove(g, a) -> None:
    refuse_helper(g)
    repo, leader, _, _ = leader_of_record(g, a)
    with locked(g):
        data = read(g)
        rec = find(g, data, repo, leader, a.name or "")
        if rec["state"] == "queued":
            drop_queued(g, data, rec)
            write(g, data)
            g.ok(f"Helper {rec['name']} is out of the queue: it never started.")
            return
        panes = g.herdr_state()[1] if g.herdr_cli() else None
        if panes is None and not a.force:
            raise g.Fail(f"herdr cannot be read, so whether helper {rec['name']}'s tab is open is not known: "
                         "try again, or --force to remove it anyway.")
        if panes and tab_panes(g, panes, rec):
            raise g.Fail(f"Helper {rec['name']}'s tab is open: grove helper stop {rec['name']} first.")
        path, base = helper_path(g, rec), g.repo_root(repo) / "main"
        # The branch outlives a worktree removed by hand: its commits are checked with or without one.
        has_branch = bool(g.git_out("branch", "--list", rec["folder"], cwd=base))
        if not a.force:
            into = cut_from(g, rec)
            if has_branch and not any(b and g.git_ok("merge-base", "--is-ancestor", rec["folder"], b, cwd=base)
                                      for b in (into, "main", "origin/main")):
                raise g.Fail(f"Helper {rec['name']}'s commits are not in {into or 'main'}: merge them, or --force to discard them.")
            if path.is_dir() and g.git_out("status", "--porcelain", cwd=path):
                raise g.Fail(f"{path} has uncommitted changes: commit and merge them, or --force to discard them.")
        if path.is_dir():
            g.remove_worktree(base, path, a.force)
        g.git("worktree", "prune", cwd=base)  # also forgets one deleted by hand, which would keep the branch
        if has_branch:
            g.git("branch", "-D", rec["folder"], cwd=base, quiet=True)
        data["helpers"] = [r for r in data["helpers"] if r["id"] != rec["id"]]
        write(g, data)
        drop_messages(g, rec)
    g.ok(f"Helper {rec['name']} removed: {rec['folder']} and its branch.")


def leader_of_record(g, a) -> tuple[str, str, Path, str]:
    """leader_of, but a leader whose worktree was removed can still have its helpers removed (--leader)."""
    if a.leader:
        repo, _, folder = a.leader.replace("\\", "/").partition("/")
        if folder and not (g.repo_root(repo) / folder).is_dir():
            return repo, folder, g.repo_root(repo) / folder, ""
    return leader_of(g, a.leader)


def limit(g, a) -> None:
    repo, leader, _, branch = leader_of(g, a.leader)
    base = g.repo_root(repo) / "main"
    value = a.name
    if value is not None:
        refuse_helper(g)
        if value == "default":
            g.git("config", "--unset", f"branch.{branch}.{MAX_KEY}", cwd=base, quiet=True)
        elif value.isdigit():
            g.git("config", f"branch.{branch}.{MAX_KEY}", value, cwd=base, check=True)
        else:
            raise g.Fail("grove helper limit [<number> | default]")
    n, where = max_helpers(g, repo, branch)
    print(f"{leader}: at most {n} helper(s) open at once ({where}).")


def lead_note(g, repo: str, leader: str) -> str:
    """For an agent that takes over a task with helpers: how to lead them; else ""."""
    mine = of_leader(read(g), repo, leader)
    if not mine:
        return ""
    path = g.write_grove_brief(f"{repo}-{leader}-helpers", msg(g).leader_text(mine[0]))
    return f" This task leads helper agents ({', '.join(r['name'] for r in mine)}): read {path}."


def cmd_helper(g, a) -> None:
    action = a.action or "list"
    if action in ("ask", "report", "tell", "answer", "messages"):
        msg(g).cmd(g, sys.modules[__name__], a)
        return
    if a.text is not None:
        raise g.Fail(f"grove helper {action} takes no second argument: {a.text}")
    if action in ("stop", "merge", "remove") and not a.name:
        raise g.Fail(f"grove helper {action} <name> (grove helper list names them).")
    {"start": start, "list": show, "stop": stop, "merge": merge, "remove": remove, "limit": limit}[action](g, a)
