"""grove notify: an agent or a script tells the user something, as a push notification on their phone.

    grove notify "<title>" ["<body>"] [--priority low|default|high|urgent] [--link <url>] [--tag <tag>]
    grove notify --hook [Notification|Stop]        (an agent hook: the event's JSON on stdin)

For "a long task finished", "I need your input", a result. It goes to the local grove
bridge's notify socket, which knows the sender's worktree and agent from the process, pushes
the message to the user's subscribed devices and keeps it in their history.

It never blocks an agent and never fails one: with the bridge missing, off, slow or refusing
(a rate limit), it prints one line to stderr and exits 0. `--strict` is for a script that
wants to know: 22 the bridge is unreachable, 24 refused (rate limit, bad message), 1 other.

The local request API is grove-bridge's notify socket (docs/bridge-protocol.md there,
"Agent messages"): a Unix socket, one JSON line in and one out, answered as soon as the
message is taken (a sender never waits on a push service):

    grove  -> {"op": "notify", "title": "Tests pass", "body": "42 of 42", "priority": "high",
               "link": "https://...", "tag": "ci", "pid": 123, "cwd": "/path"}
    bridge -> {"ok": true, "id": "msg:...", "devices": 1}      (duplicate: true when it was told already)
           or {"ok": false, "error": "...", "retryAfter": 25}

The socket is GROVE_NOTIFY_SOCKET or GM_NOTIFY_SOCKET (the bridge's own name for it), else
$XDG_RUNTIME_DIR/grove-bridge/notify.sock, else <GM_NOTIFY_DIR, default
~/.cache/grove-mobile/notify>/notify.sock: the bridge's own defaults.
"""
from __future__ import annotations

import json
import os
import re
import socket
import sys
from pathlib import Path

EXIT_FAIL, EXIT_UNREACHABLE, EXIT_REFUSED = 1, 22, 24
ANSWER_LIMIT = 8.0  # the bridge answers when it has taken the message; this only keeps a stuck one from holding an agent
PRIORITIES = ("low", "default", "high", "urgent")
TITLE_MAX, BODY_MAX = 120, 1000  # the bridge cuts longer ones; grove cuts them first so the message is still sent
TAG_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
HOOK_EVENTS = {"Notification": "Needs your input", "Stop": "Finished"}


class NotifyError(Exception):
    """Why a message was not sent. Its text is one safe line."""

    def __init__(self, message: str, code: int = EXIT_FAIL):
        super().__init__(message)
        self.code = code


def socket_path() -> Path:
    """Where the bridge listens: its own rules (bridge/mobile/index.ts), plus GROVE_NOTIFY_SOCKET."""
    env = os.environ
    named = env.get("GROVE_NOTIFY_SOCKET") or env.get("GM_NOTIFY_SOCKET")
    if named:
        return Path(named)
    if env.get("XDG_RUNTIME_DIR"):
        return Path(env["XDG_RUNTIME_DIR"]) / "grove-bridge" / "notify.sock"
    home = env.get("HOME") or str(Path.home())
    return Path(env.get("GM_NOTIFY_DIR") or Path(home) / ".cache" / "grove-mobile" / "notify") / "notify.sock"


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def build_message(title: str, body: str = "", priority: str = "", link: str = "", tag: str = "") -> dict:
    """The request line's fields, checked: a NotifyError for what the bridge would refuse, so it is said here."""
    title = " ".join((title or "").split())  # one line
    if not title:
        raise NotifyError("A notification needs a title.")
    if priority and priority not in PRIORITIES:
        raise NotifyError(f"--priority is one of {', '.join(PRIORITIES)}, got {priority!r}.")
    if link and not re.match(r"^https?://\S+$", link):
        raise NotifyError(f"--link is an http or https URL, got {link[:60]!r}.")
    if tag and not TAG_RE.match(tag):
        raise NotifyError("--tag is 1-64 letters, digits, '.', '_', ':' or '-'.")
    msg: dict = {"op": "notify", "title": cut(title, TITLE_MAX)}
    if body and body.strip():
        msg["body"] = cut(body.strip(), BODY_MAX)
    for key, value in (("priority", priority), ("link", link), ("tag", tag)):
        if value:
            msg[key] = value
    msg["pid"] = os.getpid()
    msg["cwd"] = os.getcwd()
    return msg


def send(msg: dict, sock: Path | None = None, wait: float = ANSWER_LIMIT) -> dict:
    """One request line, one answer line: the bridge's reply, or a NotifyError."""
    path = sock or socket_path()
    if not hasattr(socket, "AF_UNIX"):
        raise NotifyError("This machine cannot reach the bridge's local socket (no Unix sockets here).", EXIT_UNREACHABLE)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(wait)
        try:
            s.connect(str(path))
        except OSError as e:
            if e.errno is None and "too long" in str(e):
                raise NotifyError(f"The socket path is too long for a Unix socket: {path}. Set GROVE_NOTIFY_SOCKET (and the bridge's GM_NOTIFY_SOCKET) to a shorter one.", EXIT_UNREACHABLE) from None
            raise NotifyError(f"The grove bridge is not reachable ({path}: {e.strerror or type(e).__name__}). Is it running, with agent messages on?", EXIT_UNREACHABLE) from None
        try:
            s.sendall((json.dumps(msg) + "\n").encode("utf-8"))
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        except (socket.timeout, OSError) as e:
            raise NotifyError(f"The bridge did not answer ({getattr(e, 'strerror', None) or type(e).__name__}).", EXIT_UNREACHABLE) from None
    finally:
        s.close()
    try:
        reply = json.loads(buf.split(b"\n", 1)[0])
    except ValueError:
        raise NotifyError("The bridge closed the connection without an answer grove can read.", EXIT_UNREACHABLE) from None
    if not isinstance(reply, dict):
        raise NotifyError("The bridge sent an answer grove cannot read.")
    if reply.get("ok") is not True:
        error = str(reply.get("error") or "no reason given")[:300]
        raise NotifyError(f"The bridge refused the message: {error}", EXIT_REFUSED)
    return reply


def hook_message(event_hint: str, raw: str) -> tuple[str, str]:
    """A Claude Code hook's JSON on stdin as (title, body): its message (Notification) and the event's name pick them. Never raises."""
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    event = event_hint or str(data.get("hook_event_name") or "")
    title = HOOK_EVENTS.get(event, "Agent message")
    folder = Path(str(data.get("cwd") or os.getcwd())).name
    body = str(data.get("message") or "")
    return title, (f"{folder}: {body}" if body and folder else body or folder)


def main(a) -> int:
    """grove notify. Exit 0 whatever the bridge does, unless --strict (or a usage mistake in the message itself)."""
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    strict = bool(getattr(a, "strict", False))
    try:
        if getattr(a, "hook", None) is not None:
            raw = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read(65536)
            title, body = hook_message(a.hook, raw)
            msg = build_message(title, body, a.priority or "", a.link or "", a.tag or "")
        else:
            if not a.title:
                raise NotifyError("grove notify \"<title>\" [\"<body>\"]: a notification needs a title.")
            msg = build_message(a.title, a.body or "", a.priority or "", a.link or "", a.tag or "")
    except NotifyError as e:
        say(str(e))
        return 0 if getattr(a, "hook", None) is not None else 2  # a usage mistake is 2, as argparse says it; a hook never fails the agent
    try:
        reply = send(msg)
    except NotifyError as e:
        say(f"grove notify: not sent. {e}")
        return e.code if strict else 0
    except Exception as e:  # noqa: BLE001 - nothing here may stop an agent
        say(f"grove notify: not sent ({type(e).__name__}).")
        return EXIT_FAIL if strict else 0
    if reply.get("duplicate"):
        print("Already sent a moment ago; not sent again.")
    elif reply.get("devices") == 0:
        print("Sent to the bridge, but no phone is subscribed to agent messages yet.")
    else:
        print("Sent.")
    return 0
