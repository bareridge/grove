"""grove send: a file to the user's own phone (or another of their devices) with Taildrop.

    grove send <file> [--to <device>] [--note <text>]

Taildrop is Tailscale's own file sending: `tailscale file cp <file> <device>:` (no sudo when
the user is the Tailscale operator). Afterwards grove tells the user with `grove notify`
(name, size, which worktree; the bridge adds the agent), so the phone says what arrived.

The device is --to, else config.json's "send": {"device": "<name>"}, else the only phone on
the tailnet. With several candidates grove asks for one and never guesses. Only devices of
the same Tailscale user are ever offered or accepted.

An agent may send a build, a report or a log. grove refuses files that look like
secrets (an agent never gets past that; by hand the user may confirm a suspicious name), and (unless the user runs it by hand, at a terminal) links that leave the worktree
and anything outside it. A file over "send": {"maxMB": 50} asks for a yes first (grove approve).

This is a guard against mistakes, not a wall: a program running as the user can call `tailscale` itself.
"""
from __future__ import annotations

import fnmatch
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

EXIT_FAIL, EXIT_REFUSED = 1, 24
DEFAULT_MAX_MB = 50
PHONE_OS = {"android", "ios"}
NOTE_MAX = 300
# Names that look like secrets or a credential store: matched on the file's name; SECRET_DIRS on every folder above it.
SECRET_NAMES = (".env", ".env.*", "*.env", ".envrc", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*.pem", "*.key", "*.p12", "*.pfx",
                "*.kdbx", "*.keystore", "*.jks", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass", ".git-credentials", ".htpasswd",
                "credentials", "credentials.*", "secrets", "secrets.*", "*.secret", "*.secrets", "token", "token.*", "tokens.*",
                "service-account*.json", "*serviceaccount*.json", "auth.json", "vault*", "keyring*", "login.keychain*", "*.gpg", "*.asc")
SECRET_DIRS = ("secrets", "credentials", ".secrets", ".ssh", ".gnupg", ".aws", ".kube", ".docker", ".grove", ".password-store", ".config/gcloud", ".azure")


class SendError(Exception):
    """Why a file was not sent. Its text is one safe line."""

    def __init__(self, message: str, code: int = EXIT_FAIL):
        super().__init__(message)
        self.code = code


def looks_secret(path: Path) -> str:
    """Why this path looks like a secret ("" when it does not): its name, or a folder it is in."""
    for part in (path.name,):
        low = part.lower()
        if any(fnmatch.fnmatch(low, pat) for pat in SECRET_NAMES):
            return f"{part} looks like a secret or a credential file"
    posix = "/" + "/".join(path.parts[1:]).lower() + "/"
    for d in SECRET_DIRS:
        if f"/{d.lower()}/" in posix:
            return f"it is inside {d}, which holds secrets"
    return ""


def is_by_hand() -> bool:
    """The user at a terminal, not an agent's tool call (no terminal on its stdin or stdout)."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def worktree_root(cwd: Path) -> Path:
    """The git top level of cwd, else cwd itself (only for naming the worktree in a note)."""
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return cwd.resolve()


def inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def check_file(arg: str, cwd: Path, by_hand: bool, roots: list[Path] | None = None, confirm=None) -> tuple[Path, int]:
    """The file to send (its real path) and its size, or a SendError for what grove will not send.

    Unless the user runs it by hand, the file must be inside one of `roots`: the worktrees the caller allows
    (the one this agent's pane was opened in, else worktrees grove made). Where the shell happens to be
    (cd into another repo, or a folder with no git) decides nothing. By hand, a suspicious name is
    refused unless `confirm(question)` says yes; an agent never gets that choice."""
    given = Path(arg).expanduser()
    given = given if given.is_absolute() else cwd / given
    if not given.exists():
        raise SendError(f"{arg}: no such file.")
    real = given.resolve()
    if not real.is_file():
        raise SendError(f"{arg} is not a regular file. Send one file; zip a folder first.")
    try:
        with open(real, "rb"):
            pass
    except OSError as e:
        raise SendError(f"{arg} cannot be read here ({e.strerror or type(e).__name__}); nothing was sent.") from None
    for p in dict.fromkeys((given, real)):  # a link and its target are each asked about
        why = looks_secret(p)
        if why:
            if by_hand and confirm is not None and confirm(f"{why}. Send it anyway?"):
                continue
            raise SendError(f"Not sent: {why}. Secrets go through grove secret, never as a file."
                            + (" Only the user may send it, by hand." if not by_hand else ""), EXIT_REFUSED)
    if not by_hand:
        resolved = [r.resolve() for r in (roots or [])]
        if not any(inside(real, r) for r in resolved):
            # the path as typed is inside a root, but where it resolves to is not: a link leaving it
            leaves = any(inside(Path(os.path.abspath(given)), r) for r in resolved)
            what = "a link that leaves" if leaves else "a file outside"
            where = f"the worktree ({resolved[0]})" if len(resolved) == 1 else "the worktrees grove made"
            raise SendError(f"Not sent: {what} {where}. Only the user may send that, by hand.", EXIT_REFUSED)
    return real, real.stat().st_size


def human(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def tailscale(args: list[str], timeout: float = 600) -> subprocess.CompletedProcess:
    exe = shutil.which("tailscale")  # PATHEXT-aware on Windows (tailscale.exe, a .bat in a test)
    if not exe:
        raise SendError("Tailscale is not installed here (no `tailscale` command). grove send uses Taildrop.")
    try:
        return subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise SendError("Tailscale is not installed here (no `tailscale` command). grove send uses Taildrop.") from None
    except subprocess.TimeoutExpired:
        raise SendError("Tailscale did not answer in time (is the device asleep or the file very large?).") from None
    except OSError as e:
        raise SendError(f"Tailscale could not be run ({e.strerror or type(e).__name__}).") from None


def tailnet_status() -> dict:
    out = tailscale(["status", "--json"], 30)
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict) or not data.get("Self"):
        why = (out.stderr or out.stdout or "").strip().splitlines()
        raise SendError("Tailscale is not running or not logged in here" + (f" ({why[0][:120]})." if why else "."))
    if data.get("BackendState") not in (None, "Running"):
        raise SendError(f"Tailscale is {data.get('BackendState')}, not running: start it (tailscale up).")
    return data


def short(peer: dict) -> str:
    return str(peer.get("HostName") or str(peer.get("DNSName") or "").split(".")[0])


def own_devices(status: dict) -> list[dict]:
    me = status["Self"].get("UserID")
    return [p for p in (status.get("Peer") or {}).values() if isinstance(p, dict) and p.get("UserID") == me and me is not None]


def pick_device(status: dict, wanted: str = "") -> dict:
    """The device to send to: the one asked for (--to, then config), else the only phone. SendError otherwise."""
    mine = own_devices(status)
    if wanted:
        w = wanted.strip().lower().rstrip(".")
        hits = [p for p in mine if w in (short(p).lower(), str(p.get("DNSName") or "").lower().rstrip("."), str(p.get("DNSName") or "").split(".")[0].lower())]
        if not hits:
            names = ", ".join(short(p) for p in mine) or "none"
            raise SendError(f"No device of yours named {wanted!r} on the tailnet (yours: {names}). Only your own devices can be sent to.")
        if len(hits) > 1:
            raise SendError(f"{wanted!r} names {len(hits)} of your devices; use its full name (tailscale status).")
        return hits[0]
    phones = [p for p in mine if str(p.get("OS") or "").lower() in PHONE_OS]
    if len(phones) == 1:
        return phones[0]
    if not phones:
        raise SendError("No phone of yours is on the tailnet. Name a device with --to <device>, or set it in config.json: \"send\": {\"device\": \"<name>\"}.")
    raise SendError("More than one phone of yours is on the tailnet: " + ", ".join(short(p) for p in phones)
                    + ". Say which with --to <device> or config.json \"send\": {\"device\": \"<name>\"}.")


def explain(stderr: str, device: str) -> str:
    low = stderr.lower()
    if "access denied" in low or "operator" in low:
        return "Tailscale refused: this user is not the Tailscale operator. Once, as root: sudo tailscale set --operator=$USER"
    if "file sharing" in low or "taildrop" in low and ("disabled" in low or "off" in low or "not enabled" in low):
        return "File sending (Taildrop) is turned off in this tailnet's admin settings."
    if "offline" in low or "no route" in low or "timed out" in low or "not reachable" in low or "unreachable" in low:
        return f"{device} is offline or asleep. Try again when it is on the tailnet."
    return "Tailscale could not send the file: " + (stderr.strip().splitlines() or ["no reason given"])[-1][:200]


def notify(name: str, size: int, device: str, note: str, root: Path) -> None:
    """Tells the user's phone what was sent. Never fails the send."""
    try:
        import grove_notify
        body = f"{human(size)} to {device}, from {root.name}" + (f". {note}" if note else "")
        grove_notify.send(grove_notify.build_message(f"Sent {name}", body, tag="send"))
    except Exception:  # noqa: BLE001 - the file is sent; the note is a courtesy
        pass


def send_file(arg: str, config: dict, to: str = "", note: str = "", approve=None, by_hand: bool | None = None, cwd: Path | None = None,
              say=None, roots: list[Path] | None = None, confirm=None) -> str:
    """Sends one file; the device's name. `approve(what, detail, say=)` is asked before a file over the size limit."""
    cwd = cwd or Path.cwd()
    hand = is_by_hand() if by_hand is None else by_hand
    note = " ".join((note or "").split())[:NOTE_MAX]
    real, size = check_file(arg, cwd, hand, roots, confirm)
    if not size:
        raise SendError(f"{arg} is empty.")
    status = tailnet_status()
    device = pick_device(status, to or str(config.get("device") or ""))
    name = short(device)
    if device.get("Online") is False:
        raise SendError(f"{name} is offline. Try again when it is on the tailnet.")
    if device.get("TaildropTarget") not in (None, 0) and device.get("NoFileSharingReason"):
        raise SendError(f"{name} cannot receive files: {device['NoFileSharingReason']}")
    try:
        limit = int(config.get("maxMB", DEFAULT_MAX_MB)) * 1024 * 1024
    except (TypeError, ValueError):
        limit = DEFAULT_MAX_MB * 1024 * 1024
    if size > limit:
        if approve is None:
            raise SendError(f"{real.name} is {human(size)}, over the {human(limit)} limit.", EXIT_REFUSED)
        if say:
            say(f"{real.name} is {human(size)}, over the {human(limit)} limit: waiting for your approval.")
        # The file's name stays in the detail: the title has a length limit and a name can be long.
        detail = f"{real.name}: tailscale file cp {real} {name}:"
        approve(f"Send a {human(size)} file to {name}", detail if len(detail) <= 500 else detail[:499] + "…", say=say)
    if say:
        say(f"Sending {real.name} ({human(size)}) to {name}...")
    out = tailscale(["file", "cp", str(real), f"{device.get('DNSName') or name}:"])
    if out.returncode != 0:
        raise SendError(explain(out.stderr or out.stdout or "", name))
    notify(real.name, size, name, note, worktree_root(real.parent))
    return name


def main(a, config: dict, approve=None, roots: list[Path] | None = None, confirm=None) -> int:
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    try:
        name = send_file(a.file, config, a.to or "", a.note or "", approve, say=say, roots=roots, confirm=confirm,
                         by_hand=roots is None)
    except SendError as e:
        say(f"grove send: {e}")
        return e.code
    print(f"Sent {Path(a.file).name} to {name}.")
    return 0
