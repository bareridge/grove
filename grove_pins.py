"""Pins, given names and use of agents, kept on the machine the agents run on, and the
order they give (`grove pins`, `grove tui`'s used sort, the bridge's pins extension).

One file, ~/.grove/pins.json: {"format": 1, "entries": {key: entry}}. An agent has up
to two keys, and what is said about it is written to each, so whichever still matches
finds it again:

    s:<session id>      its conversation: survives a herdr restart that resumes it
    w:<worktree path>   the worktree it works in: survives a new session there
    p:<pane id>         only for an agent in no worktree: survives a new session there

A pane in a worktree has no p: key: herdr's pane ids can be handed out again, and
another worktree's agent must not inherit a pin that way.

entry: "pin" (bool) and "name" (str, "" for none) once somebody said either, "count" and
"at" (opens, halving every HALF_LIFE, as of "at"), "seen" (when the key was last in use)
and "in" (the w: key it was last written with).

Readers never lock: the file is replaced whole. Writers (the bridge's command and grove
tui, at once) take a file lock around read, change and write. A missing or damaged file
is an empty one; one a newer grove wrote reads as empty and is never rewritten.

Nothing here is sent anywhere: counts and times only.
"""
from __future__ import annotations

import json
import math
import os
import time
from contextlib import contextmanager
from pathlib import Path

import grove_fs

HALF_LIFE = 3 * 86400       # a count of opens halves in this long
OPEN_WINDOW = 10 * 60       # opens this close to the last counted one are that one
DROP_SCORE = 0.05           # a use this faded is forgotten (one open: after about 13 days)
GONE_AFTER = 60 * 86400     # a pin or name of something not there this long is dropped
SEEN_EVERY = 86400          # a list marks what it sees as in use at most this often
NAME_MAX = 60
IMPORT_MAX = 500
LOCK_WAIT = 10.0
JSON_VERSION = 1

#: Time, replaceable in tests.
clock = time.time


def pins_path(g) -> Path:
    return g.STATE_DIR / "pins.json"


def worktree_key(path) -> str:
    return "w:" + os.path.normcase(os.path.realpath(path))


def keys_for(session: str | None, pane: str | None, worktree=None) -> list[str]:
    """An agent's keys, the one that wins first."""
    out = [f"s:{session}"] if session else []
    if worktree:
        out.append(worktree_key(worktree))
    elif pane:
        out.append(f"p:{pane}")
    return out


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _clean(entry) -> dict:
    """One entry as read, only what is well formed."""
    if not isinstance(entry, dict):
        return {}
    out = {}
    if isinstance(entry.get("pin"), bool):
        out["pin"] = entry["pin"]
    if isinstance(entry.get("name"), str):
        out["name"] = entry["name"][:NAME_MAX]
    if _number(entry.get("count")) and entry["count"] > 0 and _number(entry.get("at")):
        out["count"], out["at"] = entry["count"], entry["at"]
    if _number(entry.get("seen")):
        out["seen"] = entry["seen"]
    if isinstance(entry.get("in"), str):
        out["in"] = entry["in"]
    return out


def _read(g) -> dict[str, dict]:
    """The entries; {} for a missing, damaged or newer-format file. An OSError
    is the file being there and not readable now, which says nothing of it."""
    try:
        data = g.read_json(pins_path(g))
        if g.state_newer(pins_path(g), data):
            return {}
        return {str(k): e for k, v in data["entries"].items() if (e := _clean(v))}
    except FileNotFoundError:
        return {}
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}


def load(g) -> dict[str, dict]:
    """_read for a reader: it never fails."""
    try:
        return _read(g)
    except OSError:
        return {}


@contextmanager
def _locked(g):
    path = g.STATE_DIR / "locks" / "pins.lock"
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
        while True:
            try:
                take()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise g.Fail(f"Another grove holds the pins ({path}): try again.") from None
                time.sleep(0.02)
        yield  # closing fd drops the lock
    finally:
        os.close(fd)


def update(g, change, now: float | None = None) -> dict[str, dict]:
    """Read, change(entries, now), forget what is gone and write, under the lock.
    Nothing is written when nothing changed."""
    now = clock() if now is None else now
    with _locked(g):
        path = pins_path(g)
        if g.state_newer(path):
            raise g.Fail(f"{path} was written by a newer grove: left as it is. Update grove.")
        try:
            entries = _read(g)  # writing over a file that could not be read would lose it
        except OSError as e:
            raise g.Fail(f"Cannot read {path} ({e}): nothing changed. Try again.") from None
        before = json.dumps(entries, sort_keys=True)
        change(entries, now)
        prune(entries, now)
        if json.dumps(entries, sort_keys=True) != before:
            tmp = path.with_suffix(f".{os.getpid()}.{os.urandom(4).hex()}.tmp")
            tmp.write_text(json.dumps(g.stamped({"entries": entries}), indent=2) + "\n", encoding="utf-8")
            try:
                grove_fs.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
        return entries


def score(entry: dict, now: float) -> float:
    if not entry.get("count"):
        return 0.0
    return entry["count"] * 0.5 ** (max(0.0, now - entry["at"]) / HALF_LIFE)


def use_value(entry: dict, now: float) -> float:
    """What orders by use: the higher, the more used; 0 for never (or long ago).
    It is log2 of the decayed count as it would be at time zero, so comparing two
    says the same at any moment, on any machine, and it changes only when the
    agent is opened: a board that carries it does not change as time passes."""
    if score(entry, now) < DROP_SCORE:
        return 0.0
    return round(entry["at"] / HALF_LIFE + math.log2(entry["count"]), 4)


def look(entries: dict, keys: list[str], now: float) -> dict:
    """{"name", "pinned", "use"} of the agent with these keys: the first key that
    was told a name or a pin answers for it."""
    found = [entries[k] for k in keys if k in entries]
    return {"name": next((e["name"] for e in found if "name" in e), ""),
            "pinned": next((e["pin"] for e in found if "pin" in e), False),
            "use": max((use_value(e, now) for e in found), default=0.0)}


def prune(entries: dict, now: float) -> None:
    for key in list(entries):
        e = entries[key]
        if "count" in e and score(e, now) < DROP_SCORE:
            del e["count"], e["at"]
        if key.startswith("w:") and now - e.get("seen", 0) > SEEN_EVERY and os.path.isdir(key[2:]):
            e["seen"] = now
        if now - e.get("seen", 0) > GONE_AFTER:
            e.pop("pin", None)
            e.pop("name", None)
        if not ("pin" in e or "name" in e or "count" in e):
            del entries[key]


def _worktree_of(keys: list[str]) -> str:
    return next((k for k in keys if k.startswith("w:")), "")


def _targets(entries: dict, keys: list[str]) -> list[str]:
    """The keys, and every other one last written with the same worktree: an
    earlier session's there must not bring back what was just undone."""
    w = _worktree_of(keys)
    return list(dict.fromkeys([*keys, *(k for k, e in entries.items() if w and e.get("in") == w)]))


def _touch(entries: dict, key: str, w: str, now: float) -> dict:
    e = entries.setdefault(key, {})
    e["seen"] = now
    if w:
        e["in"] = w
    return e


def set_entry(entries: dict, keys: list[str], now: float, pin: bool | None = None, name: str | None = None) -> None:
    w = _worktree_of(keys)
    for key in _targets(entries, keys):
        e = _touch(entries, key, w, now)
        if pin is not None:
            e["pin"] = pin
        if name is not None:
            e["name"] = name.strip()[:NAME_MAX].strip()


def open_entry(entries: dict, keys: list[str], now: float) -> None:
    """One open. Within OPEN_WINDOW of the last counted one it adds nothing."""
    w = _worktree_of(keys)
    for key in keys:
        e = _touch(entries, key, w, now)
        if "count" in e and now - e["at"] < OPEN_WINDOW:
            continue
        e["count"], e["at"] = round(score(e, now) + 1, 6), now


def import_entry(entries: dict, keys: list[str], now: float, pin: bool = False, name: str = "") -> None:
    """A phone's own pin or name, only where grove was never told either way."""
    found = [entries[k] for k in _targets(entries, keys) if k in entries]
    set_entry(entries, keys, now,
              pin=True if pin and not any("pin" in e for e in found) else None,
              name=name if name.strip() and not any("name" in e for e in found) else None)


# --- the order ------------------------------------------------------------------

#: After the pinned and the ones that need you, everything else by use; these last.
LAST_STATES = {"parked": 3, "stale": 4, "done": 5, "reviewed": 6, "removing": 7}


def order_key(pinned: bool, needs_you: bool, state: str, use: float) -> tuple[int, float]:
    """Sort by this, ties kept in the order they were in: pinned, needs you,
    the rest by use, then parked, stale, done, reviewed, removing."""
    tier = 0 if pinned else 1 if needs_you else LAST_STATES.get(state, 2)
    return tier, -use


# --- the agents here ------------------------------------------------------------

class Here:
    """The worktrees of this machine's repos and herdr's agent panes, each pane
    placed in its worktree (grove's own workspace for it, else its folder)."""

    def __init__(self, g):
        self.g = g
        spaces, panes, self.why = g.herdr_state()
        self.herdr_read = panes is not None
        self.trees = [(r, p) for r, p, _ in g.board_trees(g.board_repos(None))]
        # A helper is part of its leader's task: no pin, name or place of its own.
        self.panes = {q["pane_id"]: q for q in panes or [] if not g.helper_pane(q)}
        self.tree_of = place(g, spaces, panes, self.trees)
        self.in_tree: dict[tuple[str, Path], list[dict]] = {}
        for pane, tree in self.tree_of.items():
            self.in_tree.setdefault(tree, []).append(self.panes[pane])

    def pane_keys(self, pane_id: str) -> list[str]:
        q = self.panes[pane_id]
        tree = self.tree_of.get(pane_id)
        return keys_for(q.get("session"), pane_id, tree and tree[1])

    def tree_keys(self, tree: tuple[str, Path]) -> list[str]:
        return tree_keys(tree[1], self.in_tree.get(tree, []))


def tree_keys(path: Path, panes: list[dict]) -> list[str]:
    """A worktree's keys: its agents' sessions, then itself."""
    sessions = [f"s:{q['session']}" for q in panes if q.get("agent") and q.get("session")]
    return [*dict.fromkeys(sessions), worktree_key(path)]


def place(g, spaces: list[dict] | None, panes: list[dict] | None, trees: list[tuple[str, Path]]) -> dict[str, tuple[str, Path]]:
    """{pane id: its worktree}: each pane in one at most, the one whose grove
    workspace it is in, else the deepest it works inside."""
    deepest = sorted(trees, key=lambda t: len(str(t[1])), reverse=True)
    owner = {w["workspace_id"]: t for t in deepest for w in spaces or []
             if w.get("label") == g.herdr_label(t[0], t[1].name)}
    out = {}
    for q in panes or []:
        if getattr(g, "helper_pane", lambda _: False)(q):  # its leader's, not placed on its own
            continue
        if tree := owner.get(q["workspace_id"]) or next((t for t in deepest if g.panes_in([q], t[1], [])), None):
            out[q["pane_id"]] = tree
    return out


def agent_doc(here: Here, entries: dict, pane_id: str, now: float) -> dict:
    q, tree = here.panes[pane_id], here.tree_of.get(pane_id)
    return {"pane": pane_id, "session": q.get("session") or "", "repo": tree[0] if tree else "",
            "folder": tree[1].name if tree else "", **look(entries, here.pane_keys(pane_id), now)}


def tree_doc(here: Here, entries: dict, tree: tuple[str, Path], now: float) -> dict:
    return {"repo": tree[0], "folder": tree[1].name, "path": str(tree[1]), **look(entries, here.tree_keys(tree), now)}


def list_doc(g, now: float | None = None) -> dict:
    """grove pins --json: every agent pane and every open worktree with its name,
    pin and use. What it sees is marked as in use (at most once a day)."""
    now = clock() if now is None else now
    here = Here(g)
    agents = [p for p, q in here.panes.items() if q.get("agent")]
    entries = load(g)
    stale = [k for p in agents for k in here.pane_keys(p)
             if k in entries and now - entries[k].get("seen", 0) > SEEN_EVERY]
    if stale:
        def mark(found, at):
            for k in stale:
                if k in found:
                    found[k]["seen"] = at
        try:
            entries = update(g, mark, now)
        except (g.Fail, OSError):
            pass  # a list still lists
    return {"version": JSON_VERSION, "at": int(now), "herdr": {"read": here.herdr_read, "why": here.why},
            "agents": [agent_doc(here, entries, p, now) for p in agents],
            "worktrees": [tree_doc(here, entries, t, now) for t in here.trees]}


def change(g, action: str, pane: str | None = None, repo: str | None = None, folder: str | None = None,
           name: str | None = None, now: float | None = None) -> dict:
    """pin, unpin, name or open one agent, named by its pane or by its worktree."""
    now = clock() if now is None else now
    if bool(pane) == bool(repo or folder) or bool(repo) != bool(folder):
        raise g.Fail(f"grove pins {action} takes one agent: --pane <id>, or <repo> <folder>.")
    if action == "name" and name is None:
        raise g.Fail("grove pins name takes --name <text> (an empty one takes the name away).")
    here = Here(g)
    if pane:
        if pane not in here.panes:
            raise g.Fail(f"herdr has no pane {pane}" + (f" ({here.why})." if here.why else "."))
        keys, doc = here.pane_keys(pane), lambda found: agent_doc(here, found, pane, now)
    else:
        tree = next((t for t in here.trees if t[0] == repo and t[1].name == folder), None)
        if not tree:
            raise g.Fail(f"{repo}/{folder} is not an open worktree.")
        keys, doc = here.tree_keys(tree), lambda found: tree_doc(here, found, tree, now)

    def apply(entries, at):
        if action == "open":
            open_entry(entries, keys, at)
        else:
            set_entry(entries, keys, at, pin={"pin": True, "unpin": False}.get(action),
                      name=name if action == "name" else None)
    return {"version": JSON_VERSION, "ok": True, "agent": doc(update(g, apply, now))}


def import_items(g, text: str, now: float | None = None) -> dict:
    """A phone's pins and names, once: [{"pane"?, "session"?, "name"?, "pinned"?}].
    Grove's own win; an item with nothing to say or nowhere to put it is skipped."""
    try:
        items = json.loads(text)
        assert isinstance(items, list)
    except (ValueError, AssertionError):
        raise g.Fail("--items is a JSON list of {pane, session, name, pinned}.") from None
    if len(items) > IMPORT_MAX:
        raise g.Fail(f"--items takes at most {IMPORT_MAX} at once.")
    here = Here(g)
    by_session = {q["session"]: p for p, q in here.panes.items() if q.get("session")}
    wanted = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pane, session, name = (item.get(f) if isinstance(item.get(f), str) else "" for f in ("pane", "session", "name"))
        pin = item.get("pinned") is True
        if session:
            # A session that is not running is kept under itself alone: herdr may
            # have given its old pane's id to another worktree's agent since.
            live = by_session.get(session)
            keys = here.pane_keys(live) if live else keys_for(session, None)
        else:
            keys = here.pane_keys(pane) if pane in here.panes else keys_for(None, pane)
        if keys and (pin or name.strip()):
            wanted.append((keys, pin, name))

    def apply(entries, at):
        for keys, pin, name in wanted:
            import_entry(entries, keys, at, pin=pin, name=name)
    update(g, apply, now)
    return {"version": JSON_VERSION, "ok": True, "imported": len(wanted)}


def cmd_pins(g, a) -> None:
    if a.action == "list":
        doc = list_doc(g)
        if a.json:
            print(json.dumps(doc))
            return
        rows = [["★" if r["pinned"] else "", r["repo"], r["folder"], r["name"] or "-"]
                for r in doc["worktrees"] if r["pinned"] or r["name"]]
        if not rows:
            print("Nothing is pinned or named. grove pins pin <repo> <folder>, or grove tui's actions menu.")
            return
        g.table(["PIN", "REPO", "WORKTREE", "NAME"], rows)
        return
    if a.action == "import":
        if a.items is None:
            raise g.Fail("grove pins import takes --items <json>.")
        doc = import_items(g, a.items)
    else:
        doc = change(g, a.action, pane=a.pane, repo=a.repo, folder=a.folder, name=a.name)
    if a.json:
        print(json.dumps(doc))
    elif a.action == "import":
        print(f"Imported {doc['imported']}.")
    else:
        r = doc["agent"]
        print(f"{r.get('folder') or r.get('pane')}: " + ("pinned" if r["pinned"] else "not pinned")
              + (f', named "{r["name"]}"' if r["name"] else ""))
