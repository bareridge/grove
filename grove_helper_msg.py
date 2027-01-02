"""Messages between a task's agent (the leader) and its helpers (GH-260).

A message is kept in ~/.grove/helper-messages.json until it is typed into its
receiver, so a restart of grove, the bridge or herdr loses none. It is typed
only into an idle agent whose input box grove can see is empty: never into a
turn, a permission prompt or text the user is typing.

Who delivers: the command that sends a message tries at once, and after that
grove's queue runner (grove queue run --watch), which already runs only while
there is something to wait for. It also watches the helpers: one that finishes
without reporting is reported for it, one that waits at a prompt is named to its
leader, and the user is told once (grove notify) of a leader that stopped or a
question left unanswered. Any grove command starts the runner again when
something waits, so no service of its own is needed. Every function takes g, the
grove module, and most take h, grove_helpers."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

SETTLE = float(os.environ.get("GROVE_HELPER_SETTLE") or 5.0)  # seconds; the other waits are multiples of it
COOLDOWN = 2 * SETTLE       # between two messages to one agent: herdr may not yet show the first turn
UNSEEN = 12 * SETTLE        # a turn never seen working counts as over after this
GONE = 12 * SETTLE          # a leader without an agent this long has stopped (switching agents takes a moment)
POLL = 2 * SETTLE           # the runner's look while something waits
SLOW = 6 * POLL             # while herdr is away, or only stopped helpers are watched
AWAY = False                # the last look could not read herdr
MAX_TEXT = 8000
KEPT = 200                  # finished messages kept for grove helper messages
ANSWER_MINUTES = 30         # config.json's "helperAnswerMinutes"; 0: never tell the user
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # an escape sequence in a message would be typed as keys
SGR = re.compile(r"\x1b\[([0-9;:]*)m")
ESCAPE = re.compile(r"\x1b(?:\[[0-9;?:]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
RULE = re.compile(r"^\s*[─━╭╰]{3}")
# agy's dialogs (permission, question, folder trust) end in a row of key hints; its footer mid-turn starts "esc to cancel".
# "enter Select" with "tab Complete" is the slash menu, which opens as you type.
AGY_DIALOG = re.compile(r"^\s*↑/↓ Navigate\b.*(?:tab Amend|esc Skip|enter Confirm|enter Select\b(?!.*tab Complete))")
AGY_WORKING = re.compile(r"^\s*(?:─{3,}\s*)?esc to cancel\b")
PROMPTS = {"claude": "❯", "agy": ">", "codex": "›"}  # what starts each agent's input box


# --- the messages -------------------------------------------------------------

def path_of(g):
    return g.STATE_DIR / "helper-messages.json"


def read(g) -> dict:
    empty = {"next": 1, "messages": [], "leaders": {}}
    try:
        data = json.loads(g.grove_fs.read_text(path_of(g)))
        if g.state_newer(path_of(g), data):
            return empty
        if isinstance(data, dict) and isinstance(data.get("messages"), list):
            data.setdefault("leaders", {})
            return data
    except (OSError, ValueError):
        pass
    return empty


def write(g, data: dict) -> None:
    path = path_of(g)
    if g.state_newer(path):
        raise g.Fail(f"{path} was written by a newer grove: it is left as it is.")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(g.stamped(data), indent=2), encoding="utf-8")
    g.grove_fs.replace(tmp, path)


def add(data: dict, rec: dict, to: str, kind: str, text: str) -> dict:
    m = {"id": data["next"], "repo": rec["repo"], "leader": rec["leader"], "helper": rec["name"], "helperId": rec["id"],
         "to": to, "kind": kind, "text": text, "at": time.time(), "state": "waiting"}
    data["next"] += 1
    data["messages"].append(m)
    return m


def trimmed(messages: list[dict]) -> list[dict]:
    """All that still matter, and the last KEPT of those that are done."""
    done = [m for m in messages if m["state"] in ("delivered", "dropped", "answered") and not open_question(m)]
    old = {m["id"] for m in done[:-KEPT]}
    return [m for m in messages if m["id"] not in old]


def open_question(m: dict) -> bool:
    return m["kind"] == "ask" and m["state"] not in ("answered", "dropped")


def drop(data: dict, helper_id: int, kinds: tuple = (), to: str = "") -> None:
    """Messages that no longer mean anything are never typed (they stay listed)."""
    for m in data["messages"]:
        if m["helperId"] == helper_id and m["state"] == "waiting" and (not kinds or m["kind"] in kinds) and (not to or m["to"] == to):
            m["state"] = "dropped"


def clean(g, text: str) -> str:
    text = CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not text:
        raise g.Fail("The message is empty.")
    if len(text) > MAX_TEXT:
        raise g.Fail(f"The message is {len(text)} characters, at most {MAX_TEXT}: say it shorter, or commit a file and name it.")
    return text


def typed(m: dict) -> str:
    """What is typed into the receiver. It starts with "[grove]", so no message runs as a command of the agent."""
    name, text = m["helper"], m["text"]
    if m["to"] == "helper":
        return f"[grove] Your leader {'answers' if m['kind'] == 'answer' else 'says'}:\n{text}"
    if m["kind"] == "ask":
        return (f"[grove] Helper {name} asks:\n{text}\n\nAnswer with: grove helper answer {name} \"<answer>\". "
                "If only the user can decide this, first ask them yourself, here, as your own question.")
    if m["kind"] == "report":
        return f"[grove] Helper {name} reports:\n{text}"
    return f"[grove] Helper {name} {text}"


# --- the input box --------------------------------------------------------------

def visible(line: str) -> str:
    """The line's text without what is drawn dim or grey: an empty box's placeholder."""
    out, dim, grey, at = [], False, False, 0
    for m in SGR.finditer(line):
        if not (dim or grey):
            out.append(line[at:m.start()])
        at = m.end()
        params = m.group(1).split(";")
        codes = [int(c) if c.isdigit() else 0 for c in params]
        i = 0
        while i < len(codes):
            c = codes[i]
            if ":" in params[i]:  # one code with its own arguments: 4:2, 38:2::r:g:b
                sub = params[i].split(":")
                if sub[0] == "38":
                    grey = sub[1:] == ["5", "8"]
                i += 1
                continue
            if c in (38, 48, 58):  # a colour: its arguments are not attributes
                if c == 38:
                    grey = codes[i + 1:i + 3] == [5, 8]  # agy's; a colour never ends "dim"
                i += 3 if codes[i + 1:i + 2] == [5] else 5
                continue
            if c == 2:
                dim = True
            elif c == 90:
                grey = True
            elif c == 22:
                dim = False
            elif c == 39:
                grey = False
            elif c == 0:
                dim = grey = False
            i += 1
    if not (dim or grey):
        out.append(line[at:])
    return ESCAPE.sub("", "".join(out))


def box_empty(agent: str, screen: str) -> bool:
    """True only when the agent's input box is on screen and holds nothing. An
    agent whose box grove does not know, or a screen showing something else (a
    menu, a sign-in), is False: the message waits."""
    lines = screen.split("\n")
    plain = [ESCAPE.sub("", x) for x in lines]
    if agent == "opencode":
        end = next((i for i in range(len(plain) - 1, -1, -1) if plain[i].lstrip().startswith("╹")), None)
        if end is None:
            return False
        box = []
        for x in reversed(plain[:end]):
            if not x.lstrip().startswith("┃"):
                break
            box.append(x.lstrip()[1:].strip())
        # The lowest line names the mode and model; an empty box is blank, or shows its placeholder.
        return bool(box) and all(not x or x.startswith("Ask anything") for x in box[1:])
    mark = PROMPTS.get(agent)
    if not mark:
        return False
    start = next((i for i in range(len(plain) - 1, -1, -1) if plain[i].lstrip(" │┃").startswith(mark)), None)
    if start is None:
        return False
    first = visible(lines[start])
    if mark not in first or first.split(mark, 1)[1].strip(" \xa0│┃"):
        return False
    for i in range(start + 1, len(lines)):
        if RULE.match(plain[i]) or (agent == "codex" and not plain[i].strip()):
            break
        if visible(lines[i]).strip(" \xa0│┃"):
            return False
    return True


def agy_shows(screen: str) -> str:
    """What the bottom of an Antigravity screen says: "blocked" at a dialog,
    "working" in a turn, "" otherwise. herdr looks only at the last two lines,
    so a status line under agy's footer (grove's own is one) hides both from
    it, and the pane reads as idle."""
    last = [t for t in (ESCAPE.sub("", x) for x in screen.split("\n")) if t.strip()][-6:]
    if any(AGY_DIALOG.match(t) for t in last):
        return "blocked"
    return "working" if any(AGY_WORKING.match(t) for t in last) else ""


def corrected(g, snap: dict) -> None:
    """A snapshot's Antigravity panes get the status their screens show, where herdr reads them as at rest."""
    for p in snap.get("panes", []):
        if p.get("agent") == "agy" and p.get("agent_status") not in ("working", "blocked"):
            if shows := agy_shows(screen_of(g, p["pane_id"])):
                p["agent_status"] = shows


def screen_of(g, pane: str) -> str:
    try:
        r = subprocess.run([g.herdr_cli() or "herdr", "pane", "read", pane, "--source", "visible", "--format", "ansi"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.decode("utf-8", "replace").replace("\r", "") if r.returncode == 0 else ""


# --- who receives ---------------------------------------------------------------

def leader_panes(g, panes: list[dict], repo: str, leader: str) -> list[dict]:
    """The leader's agents: in its workspace, or working in its worktree (a renamed workspace)."""
    label, root = g.herdr_label(repo, leader), os.path.realpath(g.repo_root(repo) / leader)
    mine = [p for p in panes if p.get("agent") and not g.helper_pane(p)]
    return [p for p in mine if p.get("workspace") == label] or [p for p in mine if any(g._inside(c, root) for c in p["cwds"])]


def receiver(g, h, records: list[dict], panes: list[dict], m: dict) -> dict | None:
    """The pane a message goes to, whatever its state; None while there is none."""
    rec = next((r for r in records if r["id"] == m["helperId"]), None)
    if m["to"] == "helper":
        found = [p for p in h.tab_panes(g, panes, rec) if p.get("agent")] if rec else []
    else:
        found = leader_panes(g, panes, m["repo"], m["leader"])
        started = [p for p in found if rec and p["pane_id"] == rec.get("leaderPane")]
        found = started or found
    rank = g.AGENT_RANK
    found.sort(key=lambda p: rank.index(p["status"]) if p["status"] in rank else len(rank))
    return found[-1] if found else None  # the one that least needs you


# --- delivery -------------------------------------------------------------------

def send(g, pane: str, text: str) -> str:
    """Type it and press Enter: "delivered", "waiting" (nothing was typed) or "unsure"."""
    try:
        g.herdr("pane", "send-text", pane, text)
    except g.HerdrError as e:
        return "unsure" if e.code == "cli" else "waiting"
    try:
        g.herdr("pane", "send-keys", pane, "Enter")
    except g.HerdrError:
        return "unsure"
    return "delivered"


def deliver(g, h, records: list[dict], data: dict, panes: list[dict]) -> None:
    """One waiting message to each receiver that can take one now. The caller holds the lock."""
    for m in data["messages"]:
        if m["state"] == "sending":  # a grove that died while typing: it may be there, so never again
            m["state"] = "unsure"
    now = time.time()
    busy = {m.get("pane") for m in data["messages"] if now - m.get("delivered", 0) < COOLDOWN}
    for m in data["messages"]:
        if m["state"] != "waiting":
            continue
        p = receiver(g, h, records, panes, m)
        if not p or p["pane_id"] in busy or p["pane_id"] == os.environ.get("HERDR_PANE_ID"):
            continue  # the pane this runs in is in the middle of its turn, whatever herdr says
        if p["status"] not in ("idle", "done") or not box_empty(p["agent"], screen_of(g, p["pane_id"])):
            continue
        m["state"], m["pane"] = "sending", p["pane_id"]
        write(g, data)
        m["state"] = send(g, p["pane_id"], typed(m))
        if m["state"] != "waiting":  # one that could not be typed does not hold up the next
            m["delivered"] = time.time()
            busy.add(p["pane_id"])
            rec = next((r for r in records if r["id"] == m["helperId"]), None)
            if rec is not None and m["to"] == "helper":
                rec["turn"] = {"at": time.time()}
        write(g, data)


# --- watching the helpers -------------------------------------------------------

READ_SAID = ("claude", "agy")  # the agents whose last message grove can read


def claude_said(row: dict) -> str:
    if row.get("type") != "assistant" or row.get("isSidechain"):
        return ""
    return "\n".join(c["text"] for c in row["message"]["content"] if c.get("type") == "text")


def agy_said(row: dict) -> str:
    if row.get("source") != "MODEL" or row.get("type") != "PLANNER_RESPONSE":
        return ""
    return row.get("content") or ""


def agy_transcript(g, session: str | None):
    """The transcript of an Antigravity conversation, in the user's own state folder or an account's."""
    if not session or not g.AGY_CONVERSATION.fullmatch(session):
        return None
    found = (root / "brain" / session / ".system_generated" / "logs" / "transcript.jsonl" for root in g.agy_state_roots())
    return next((f for f in found if f.is_file()), None)


def last_said(g, rec: dict, session: str | None) -> str:
    """A helper's last words, from its transcript; "" for an agent grove cannot read (READ_SAID)."""
    agent = rec.get("agent")
    if agent not in READ_SAID:
        return ""
    try:
        path = (g.claude_transcript_any(g.repo_root(rec["repo"]) / rec["folder"], session) if agent == "claude"
                else agy_transcript(g, session or rec.get("session")))
        if not path:
            return ""
        with open(path, "rb") as f:
            f.seek(max(0, path.stat().st_size - 200_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
        for line in reversed(lines):
            try:
                said = (claude_said if agent == "claude" else agy_said)(json.loads(line)).strip()
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if said:
                return CONTROL.sub("", said)[-3000:]
    except OSError:
        pass
    return ""


def asks(said: str) -> bool:
    """Whether a last message is a question for the leader: it starts "QUESTION:", as an
    agy helper's brief asks, or its last line ends with a question mark."""
    lines = [x.strip(" \t*_#>`") for x in said.split("\n")]
    lines = [x for x in lines if x]
    return bool(lines) and (lines[0].upper().startswith("QUESTION:") or lines[-1].endswith("?"))


def work_line(g, h, rec: dict) -> str:
    try:
        branch = g.git_out("branch", "--show-current", cwd=h.leader_path(g, rec))
        s = h.git_state(g, rec, branch)
    except (g.Fail, OSError):
        return ""
    return f"It has {s['ahead']} commit(s) you have not merged and {s['dirty']} uncommitted file(s)."


def finished(g, h, data: dict, rec: dict, session: str | None = None) -> None:
    """A helper's turn is over: report it unless the helper did so itself."""
    since = rec.pop("turn")["at"]
    if any(m["helperId"] == rec["id"] and m["to"] == "leader" and m["kind"] in ("ask", "report") and m["at"] >= since
           for m in data["messages"]):
        return
    agy = rec.get("agent") == "agy"
    # agy has no other way to ask (its sandbox cannot run grove): its question stays open until answered,
    # which keeps the helper from being removed and reminds the user.
    if agy and asks(said := last_said(g, rec, session)):
        add(data, rec, "leader", "ask", f"{said}\n\n{work_line(g, h, rec)}".strip())
        return
    # Its brief tells an agy helper to report this way.
    reply = f", or grove helper answer {rec['name']} \"<answer>\" if it asks you something" if agy else ""
    report_end(g, h, data, rec, "has finished its turn" if agy else "has finished its turn without reporting", session,
               f"{reply}, or grove helper tell {rec['name']} \"<more>\"")
    data["messages"][-1]["turnEnd"] = True


def ended_unanswered(data: dict, rec: dict) -> bool:
    """An agy helper asks by ending its turn, which grove cannot always tell from a
    report: its end-of-turn notice, given to the leader with nothing sent to the
    helper since, may be answered."""
    if rec.get("agent") != "agy" or rec["state"] != "running" or rec.get("retry"):
        return False
    mine = [m for m in data["messages"] if m["helperId"] == rec["id"]]
    last = next((m for m in reversed(mine) if m["to"] == "leader"), None)
    return bool(last and last.get("turnEnd") and last["state"] == "delivered") and not any(
        m["to"] == "helper" and (m["id"] > last["id"] or m["state"] in ("waiting", "sending")) for m in mine)


def report_end(g, h, data: dict, rec: dict, how: str, session: str | None, then: str = "") -> None:
    said = last_said(g, rec, session)
    asked = "".join(f"\nIts unanswered question: {m['text']}" for m in data["messages"]
                    if m["helperId"] == rec["id"] and open_question(m)) if not then else ""
    add(data, rec, "leader", "done",
        f"{how}. {work_line(g, h, rec)}{asked}" + (f"\nIts last message:\n{said}" if said else "")
        + f"\nSee its work, then grove helper merge {rec['name']}{then}.")


def watch(g, h, records: list[dict], data: dict, panes: list[dict]) -> None:
    now = time.time()
    for rec in records:
        if rec["state"] != "running":
            continue
        state, pane = h.state_of(g, rec, panes, [])
        if state != "stopped":
            rec.pop("closed", None)
        if state == "blocked":
            rec.get("turn", {}).pop("quiet", None)
            if not rec.get("blocked"):
                rec["blocked"] = True
                add(data, rec, "leader", "permission",
                    f"is waiting at a prompt in tab {rec['folder']} (a permission request, or a question on its screen). "
                    "Only the user can answer it: do not try to. Tell them if it holds up your work.")
            continue
        if state != "unknown" and rec.pop("blocked", None):
            drop(data, rec["id"], ("permission",))
        if state == "stopped":
            # Its leader may be waiting for it, turn or no turn, whatever it sent before: say so, once.
            # Not at once: an agent being switched or restored is away for a moment.
            if not rec.get("gone") and now - rec.setdefault("away", now) >= GONE:
                rec.pop("turn", None)
                report_end(g, h, data, rec, "has stopped running", None)
                rec["gone"] = True
            # Its tab may get an agent again by hand: watched while there is one.
            if rec.get("gone") and not h.tab_panes(g, panes, rec):
                rec["closed"] = True
            continue
        rec.pop("away", None)
        rec.pop("gone", None)
        turn = rec.get("turn")
        if state == "working":
            rec["turn"] = {"at": turn["at"] if turn else now, "worked": True}
        elif turn and state in ("idle", "done"):
            if not turn.get("worked") and now - turn["at"] < UNSEEN:
                continue
            if "quiet" not in turn:
                turn["quiet"] = now
            if now - turn["quiet"] >= SETTLE:
                session = next((p["session"] for p in panes if p["pane_id"] == pane), None)
                finished(g, h, data, rec, session)


# --- telling the user -----------------------------------------------------------

def tell_user(g, repo: str, leader: str, title: str, body: str) -> bool:
    """A push through grove notify; False when it did not get there (tried again later)."""
    try:
        gn = g.notify_module()
        msg = gn.build_message(title, body, "high")
        where = g.repo_root(repo) / leader
        if where.is_dir():
            msg["cwd"] = str(where)  # the bridge files it under the task
        gn.send(msg)
    except Exception:  # noqa: BLE001 - not set up, or away: nothing here may stop delivery
        return False
    return True


def answer_minutes(g) -> int:
    n = g.config_data().get("helperAnswerMinutes")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else ANSWER_MINUTES


def overdue(g, h, records: list[dict], data: dict, panes: list[dict]) -> None:
    """Tell the user once of a stopped leader something waits on, of a question
    left unanswered, and of a message grove cannot be sure it typed."""
    now, minutes = time.time(), answer_minutes(g)
    tasks: dict[tuple[str, str], list[str]] = {}
    for m in data["messages"]:
        if m["to"] == "leader" and (m["state"] == "waiting" or open_question(m)):
            tasks.setdefault((m["repo"], m["leader"]), []).append(m["helper"])
    for r in records:
        if r["state"] == "running" and r.get("turn"):
            tasks.setdefault((r["repo"], r["leader"]), []).append(r["name"])
    for (repo, leader), names in tasks.items():
        key = f"{repo}/{leader}"
        if leader_panes(g, panes, repo, leader):
            data["leaders"].pop(key, None)
            continue
        state = data["leaders"].setdefault(key, {"since": now})
        if now - state["since"] >= GONE and not state.get("told"):
            state["told"] = tell_user(g, repo, leader, f"{leader}: its agent has stopped",
                                      f"Helper(s) {', '.join(sorted(set(names)))} of {key} are waiting on it "
                                      f"(grove open {repo} {leader}).")
    gone = {r["id"] for r in records if r.get("gone")}  # reported as stopped: nobody can answer it
    for m in data["messages"]:
        if m.get("told"):
            continue
        if open_question(m) and m["helperId"] not in gone and minutes and now - m["at"] >= minutes * 60:
            m["told"] = tell_user(g, m["repo"], m["leader"], f"{m['leader']}: a helper's question is unanswered",
                                  f"Helper {m['helper']} asked {int((now - m['at']) // 60)} min ago: {m['text']}")
        elif m["state"] == "unsure":
            m["told"] = tell_user(g, m["repo"], m["leader"], f"{m['leader']}: check a helper message",
                                  f"Message #{m['id']} {'to' if m['to'] == 'helper' else 'from'} helper {m['helper']} "
                                  "may or may not have been typed; grove does not type it again (grove helper messages).")


def waiting(g) -> bool:
    """Whether the runner has anything to do: files alone, no herdr and no git."""
    if not (g.STATE_DIR / "helpers.json").exists():
        return False
    records = g.sibling_module("grove_helpers").read(g)["helpers"]
    # A running helper is watched while it has a tab, idle or not.
    if any(r["state"] == "running" and not r.get("closed") for r in records):
        return True
    ids = {r["id"] for r in records if not r.get("gone")}
    notify = None  # whether a notice could get there: without grove notify the runner does not wait to send one
    for m in read(g)["messages"]:
        if not (g.repo_root(m["repo"]) / m["leader"]).is_dir():
            continue
        if m["state"] in ("sending",) or (m["state"] == "waiting" and (m["to"] == "leader" or m["helperId"] in ids)):
            return True
        due = m["state"] == "unsure" or (open_question(m) and m["helperId"] in ids and answer_minutes(g))
        if due and not m.get("told"):
            if notify is None:
                notify = g.notify_module().reachable()
            if notify:
                return True
    return False


def tick(g, h) -> None:
    """Watch the helpers, deliver what can be delivered and tell the user what waits too long."""
    global AWAY
    with h.locked(g, or_not=True) as held:
        if not held or not g.herdr_cli():
            return
        _, panes, _ = g.herdr_state()
        AWAY = panes is None
        if AWAY:  # everything waits
            return
        records, data = h.read(g), read(g)
        before = json.dumps(records), json.dumps(data)
        # A task whose worktree was removed has nobody to write to.
        data["messages"] = trimmed([m for m in data["messages"] if (g.repo_root(m["repo"]) / m["leader"]).is_dir()])
        # A restarted helper is put right first: this look's panes no longer say what it is.
        restored = h.restore(g, records, data, panes)
        watch(g, h, [r for r in records["helpers"] if r["id"] not in restored], data, panes)
        h.tidy(g, records, data, panes, restored)
        deliver(g, h, [r for r in records["helpers"] if r["id"] not in restored], data, panes)
        overdue(g, h, records["helpers"], data, panes)
        if json.dumps(data) != before[1]:
            write(g, data)
        if json.dumps(records) != before[0]:
            h.write(g, records)


def pause(g) -> float:
    """How long the runner may wait before its next look."""
    if AWAY:
        return SLOW
    records = g.sibling_module("grove_helpers").read(g)["helpers"]
    if any(r["state"] == "running" and not r.get("gone") for r in records) or any(
            m["state"] in ("waiting", "sending") for m in read(g)["messages"]):
        return POLL
    return SLOW


# --- the commands ---------------------------------------------------------------

def helper_record(g, h) -> dict:
    """The record of the helper this runs in."""
    try:
        parts = g.Path(os.path.realpath(os.getcwd())).relative_to(os.path.realpath(g.DEV_ROOT)).parts
    except ValueError:
        parts = ()
    repo, folder = (parts[0], parts[1]) if len(parts) > 1 and g.helper_folder(parts[1]) else (None, None)
    folder = os.environ.get(h.ENV) or folder
    found = [r for r in h.read(g)["helpers"] if r["folder"] == folder and repo in (None, r["repo"])]
    if len(found) != 1:
        raise g.Fail("Only a helper asks or reports: run it in the helper's worktree. A leader uses grove helper tell or answer.")
    return found[0]


def text_of(g, value: str | None) -> str:
    if value is None:
        raise g.Fail("Give the message (or - to read it from stdin).")
    return clean(g, sys.stdin.read() if value == "-" else value)


def after_send(g, h, m: dict) -> None:
    tick(g, h)
    now = next((x for x in read(g)["messages"] if x["id"] == m["id"]), m)
    said = {"delivered": "delivered.", "unsure": "may or may not have been typed: grove does not type it again. Look in the receiver's tab."}
    g.ok(f"Message #{m['id']} " + said.get(now["state"], "kept: it is typed when the receiver is idle."))
    ensure(g)


def cmd(g, h, a) -> None:
    action = a.action
    if action == "messages":
        show(g, h, a)
        return
    if action in ("ask", "report"):
        rec = helper_record(g, h)
        text = text_of(g, a.name)
        with h.locked(g):
            data = read(g)
            m = add(data, rec, "leader", action, text)
            write(g, data)
        after_send(g, h, m)
        return
    h.refuse_helper(g)
    repo, leader, _, _ = h.leader_of(g, a.leader)
    if not a.name:
        raise g.Fail(f"grove helper {action} <name> \"<message>\".")
    text = text_of(g, a.text)
    with h.locked(g):
        records = h.read(g)
        rec = h.find(g, records, repo, leader, a.name)
        data = read(g)
        asked = [m for m in data["messages"] if m["helperId"] == rec["id"] and open_question(m)]
        ended = action == "answer" and not asked and ended_unanswered(data, rec)
        if ended:  # only with its agent seen running
            panes = g.herdr_state()[1] if g.herdr_cli() else None
            ended = any(p.get("agent") for p in h.tab_panes(g, panes or [], rec))
        if action == "answer" and not asked and not ended:
            raise g.Fail(f"Helper {rec['name']} has no open question: grove helper tell {rec['name']} \"...\" sends it something else.")
        if rec["state"] == "stopped":
            raise g.Fail(f"Helper {rec['name']} is stopped: nobody would read it.")
        if rec["state"] == "running" and not rec.get("retry") and g.herdr_cli():
            panes = g.herdr_state()[1]  # None, herdr not readable: the message is kept
            if panes is not None and not any(p.get("agent") for p in h.tab_panes(g, panes, rec)):
                raise g.Fail(f"Helper {rec['name']} has no agent running: nobody would read it. Its work is in {rec['folder']}.")
        # A tell replies to a question the leader has been given; one still on its way stays open.
        for q in asked if action == "answer" else [q for q in asked if q["state"] == "delivered"]:
            q["state"], q["answered"] = "answered", time.time()
        m = add(data, rec, "helper", action, text)
        write(g, data)
    after_send(g, h, m)


def show(g, h, a) -> None:
    try:
        rec = helper_record(g, h) if not a.leader else None
    except g.Fail:
        rec = None
    if rec:
        mine = [m for m in read(g)["messages"] if m["helperId"] == rec["id"]]
    else:
        repo, leader, _, _ = h.leader_of(g, a.leader)
        mine = [m for m in read(g)["messages"] if m["repo"] == repo and m["leader"] == leader]
    if a.json:
        print(json.dumps({"version": h.VERSION, "messages": mine}))
        return
    if not mine:
        print("No messages.")
        return
    g.table(["#", "HELPER", "TO", "KIND", "STATE", "AGE", "MESSAGE"],
            [[str(m["id"]), m["helper"], m["to"], m["kind"], m["state"], f"{int(time.time() - m['at']) // 60} min",
              m["text"].replace("\n", " ")[:100]] for m in mine])


def ensure(g, asked: bool = True) -> None:
    """Start the runner when something waits and none runs. asked: False for
    the look any grove command takes, which without psutil (no telling whether
    one runs) would start one more each time."""
    if (asked or g.psutil is not None) and waiting(g):
        g.queue_ensure_runner(quiet=True)


def leader_text(rec: dict) -> str:
    agy = ("- Antigravity's sandbox cannot run grove, and a helper's sandbox stays fenced from git in its worktree: those ask the user to "
           "approve running outside it.\n"
           "- A helper ends its turn to report or to ask. If its last message asks you something, grove helper answer <name> \"<answer>\" "
           "(before you merge its work: grove keeps a helper only while it can tell that it asked).\n") if rec.get("agent") == "agy" else ""
    return f"""# Leading helpers ({rec['leader']})

- Your helpers' questions and reports arrive here as messages starting with "[grove]", when you are idle. So end your turn rather than waiting or polling.
- Answer a question: grove helper answer <name> "<answer>". Correct one or give it more: grove helper tell <name> "<text>". For a long text use - and pipe it in.
- A question that is the user's to decide, ask the user yourself, in this session, as your own question; then answer the helper.
- A helper waiting at a permission prompt is the user's to answer. You cannot approve it and must not try.
- grove helper list, messages, merge <name>, stop <name>: see and take their work.
- A helper whose work you merged, with nothing left unsaved, is removed by grove once it is idle.
{agy}"""


def leader_brief(g, rec: dict) -> str:
    text = leader_text(rec)
    path = g.write_grove_brief(f"{rec['repo']}-{rec['leader']}-helpers", text)
    return f"{text}\n(Also in {path}.)"
