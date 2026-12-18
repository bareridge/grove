"""grove device: one agent at a time holds a test machine (opt-in).

A device is a name in devices.local.json beside repos.local.json (never committed;
GROVE_DEVICES names another file). Nothing here runs, and nothing is shown, until
one is added:

    {"devices": [{"name": "bench", "status": "bench-status --json"}]}

`status` is optional: a command whose output (a JSON object, or `key: value` lines)
is shown beside the device (a watchdog timer, a tether state).

grove device add <name> [--status <cmd>] | list | remove <name>
grove device take <name> [--for 30m] [--no-wait]     one holder at a time
grove device release <name>

A lease is a file in ~/.grove/devices/, made atomically. It belongs to the worktree
(the folder grove device runs in) and to the agent that took it: the lease lapses when
that agent's process ends, or when its time runs out. Taking it again as the holder
renews it. A second taker waits (a line says who holds it), or with --no-wait exits 24.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

try:
    import grove_fs
except ImportError:  # an editable install made before grove_fs existed does not list it: load it from beside this file
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("grove_fs", Path(__file__).with_name("grove_fs.py"))
    grove_fs = _ilu.module_from_spec(_spec)
    sys.modules["grove_fs"] = grove_fs
    _spec.loader.exec_module(grove_fs)

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
DEVICES_FILE = "devices.local.json"
DEFAULT_FOR = 30 * 60      # seconds a lease lasts when --for is not given
MAX_FOR = 7 * 86400
POLL = float(os.environ.get("GROVE_DEVICE_POLL") or 2.0)  # seconds between a waiting taker's looks
STATUS_TIMEOUT = 5.0
STATUS_AGE = 30.0          # the tui asks a device's status command at most this often
EXIT_BUSY = 24             # --no-wait, and the device is held
AGENTS = ("claude", "codex", "opencode", "agy", "gemini")


class DeviceError(Exception):
    """A message for the user; grove prints it and exits 1."""


# --- where things live ----------------------------------------------------------
WINDOWS = sys.platform == "win32"


def devices_path(g) -> Path:
    named = os.environ.get("GROVE_DEVICES", "").strip()
    return Path(named).expanduser() if named else Path(g.PACK_HOME) / DEVICES_FILE


def lease_dir(g) -> Path:
    return g.STATE_DIR / "devices"


def read_devices(path: Path) -> list[dict]:
    """The devices listed: a missing or unreadable file is no devices, never an error."""
    try:
        items = json.loads(grove_fs.read_text(path)).get("devices", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [d for d in items if isinstance(d, dict) and isinstance(d.get("name"), str) and NAME_RE.match(d["name"])]


def write_atomic(path: Path, text: str) -> None:
    """The whole file or none of it, through a temporary file of this writer's own."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    grove_fs.replace(tmp, path)  # Windows refuses to replace a file a reader has open: it is a moment


def write_devices(path: Path, devices: list[dict]) -> None:
    write_atomic(path, json.dumps({"devices": devices}, indent=2) + "\n")


@contextmanager
def locked(path: Path, wait: float = 60.0, stale: float = 30.0):
    """One at a time across processes: a directory made beside path (mkdir is atomic).
    A lock older than `stale` seconds is its owner's crash and is broken."""
    lock = path.with_name(path.name + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    end = time.time() + wait
    while True:
        refused = None
        try:
            lock.mkdir()
            break
        except FileExistsError:
            pass
        except PermissionError as e:
            if not WINDOWS:  # a real permission problem (a read-only folder): nothing to wait for
                raise
            refused = e  # Windows refuses mkdir for a moment while another process removes the lock
        try:
            if time.time() - lock.stat().st_mtime > stale:
                lock.rmdir()
                continue
        except OSError:
            pass
        if time.time() > end:
            if refused is not None:  # still refused at the deadline: say why, not "held by another"
                raise refused
            raise DeviceError(f"{lock} is held by another grove device; remove it if none is running.")
        time.sleep(0.02)
    try:
        yield
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass


def change_devices(path: Path, change) -> None:
    """Read, change and write the device list as one step: change(devices) returns the new list."""
    with locked(path):
        write_devices(path, change(read_devices(path)))


def find(devices: list[dict], name: str) -> dict:
    for d in devices:
        if d["name"].lower() == name.lower():
            return d
    raise DeviceError(f"no device {name}. grove device add {name} adds it.")


# --- time and processes ---------------------------------------------------------

def parse_duration(text: str) -> int:
    """30m, 2h, 90s, 1d, or a bare number of minutes: seconds."""
    m = re.fullmatch(r"\s*(\d+)\s*([smhd]?)\s*", text or "")
    if not m or int(m.group(1)) == 0:
        raise DeviceError(f"--for {text}: give a time such as 30m, 2h or 90s.")
    secs = int(m.group(1)) * {"s": 1, "": 60, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    if secs > MAX_FOR:
        raise DeviceError("--for: a lease lasts a week at most.")
    return secs


def left_text(secs: float) -> str:
    secs = max(0, int(secs))
    if secs >= 3600:
        return f"{secs // 3600}h{secs % 3600 // 60:02d}m"
    return f"{secs // 60}m" if secs >= 60 else f"{secs}s"


def started_at(pid: int) -> float | None:
    """When the process began (psutil), to tell it from a later one that got its pid; None when unknown."""
    try:
        import psutil
        return psutil.Process(pid).create_time()
    except Exception:  # noqa: BLE001 - no psutil, or a process we may not look at
        return None


def alive(pid: int, started: float | None = None) -> bool:
    """The process runs; with `started`, and it is still the one that began then (a pid is reused)."""
    if pid <= 0:
        return False
    try:
        import psutil
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            return False
        return started is None or abs(psutil.Process(pid).create_time() - started) < 2
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - a process we may not look at: as if gone is wrong, so ask the OS below
        pass
    if os.name == "nt":
        return True  # no psutil on Windows: the lease then lapses by its time only
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def agent_pid() -> int:
    """The process the lease lives and dies with: the agent running this command
    (the nearest ancestor named like one), else GROVE_DEVICE_PID, else the parent."""
    if os.environ.get("GROVE_DEVICE_PID", "").isdigit():
        return int(os.environ["GROVE_DEVICE_PID"])
    try:
        import psutil
        p = psutil.Process().parent()
        while p is not None:
            if any(a in p.name().lower() for a in AGENTS):
                return p.pid
            p = p.parent()
    except Exception:  # noqa: BLE001 - no psutil, or a process we cannot read: the parent
        pass
    return os.getppid()


def worktree_here() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return os.path.realpath(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.realpath(os.getcwd())


# --- the lease ------------------------------------------------------------------

def lease_file(g, name: str) -> Path:
    return lease_dir(g) / f"{name.lower()}.lease"


def read_lease(g, name: str, now: float | None = None) -> dict | None:
    """The live lease on a device, or None: one whose time ran out or whose holder's
    process is gone is no lease (the next taker replaces it). Only looks, never deletes."""
    now = now if now is not None else time.time()
    try:
        text = grove_fs.read_text(lease_file(g, name))  # a replace in progress on Windows briefly denies a read
        lease = json.loads(text)
        if float(lease["until"]) > now and alive(int(lease["pid"]), lease.get("started")):
            return lease
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def try_take(g, name: str, secs: int, pid: int, tree: str, now: float | None = None) -> dict | None:
    """Make the lease, or renew the caller's own. None, or the lease of whoever holds it.
    Read and write happen under the device's lock, the file is written whole."""
    now = now if now is not None else time.time()
    path = lease_file(g, name)
    with locked(path):
        held = read_lease(g, name, now)
        if held and (held["pid"] != pid or held["worktree"] != tree):
            return held
        since = held.get("since", now) if held else now
        write_atomic(path, json.dumps({"device": name, "worktree": tree, "agent": pid, "pid": pid, "started": started_at(pid),
                                       "since": since, "until": now + secs}))
    return None


def drop_lease(g, name: str, only_pid: int | None = None, only_tree: str | None = None) -> bool:
    """Remove the lease, under the lock, and only if it is still the one meant (its holder's)."""
    path = lease_file(g, name)
    with locked(path):
        held = read_lease(g, name)
        if held and only_pid is not None and (held["pid"] != only_pid or held["worktree"] != only_tree):
            return False
        path.unlink(missing_ok=True)
    return True


def holder_text(lease: dict, now: float | None = None) -> str:
    now = now if now is not None else time.time()
    return f"{lease['worktree']} (pid {lease['pid']}), {left_text(float(lease['until']) - now)} left"


# --- status ---------------------------------------------------------------------

def parse_status(text: str) -> dict:
    """A JSON object, or `key: value` lines, as {key: text}."""
    text = text.strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except ValueError:
        pass
    out = {}
    for line in text.splitlines():
        k, sep, v = line.partition(":")
        if sep and k.strip():
            out[k.strip()] = v.strip()
    return out


def read_status(device: dict) -> dict:
    """The device's status command's fields; {} with no command, or "error" when it fails (never raises)."""
    cmd = device.get("status")
    if not isinstance(cmd, str) or not cmd.strip():
        return {}
    posix = os.name != "nt"
    try:
        proc = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                start_new_session=posix)
    except OSError as e:
        return {"status": f"error: {e}"}
    try:
        stdout, _ = proc.communicate(timeout=STATUS_TIMEOUT)
    except subprocess.TimeoutExpired:
        try:  # the shell and whatever it started: its own process group
            os.killpg(proc.pid, signal.SIGKILL) if posix else proc.kill()
        except OSError:
            pass
        proc.communicate()
        return {"status": "no answer"}
    if proc.returncode != 0:
        return {"status": f"error: exit {proc.returncode}"}
    return parse_status(stdout)


_cache: dict[str, tuple[float, dict]] = {}


def cached_status(device: dict) -> dict:
    """What the tui shows: the last answer, with a fresh one asked for in the
    background when it is old, so a slow device never holds the screen."""
    name, now = device["name"], time.time()
    at, fields = _cache.get(name, (0.0, {}))
    if now - at > STATUS_AGE and device.get("status"):
        _cache[name] = (now, fields)

        def refresh() -> None:
            _cache[name] = (time.time(), read_status(device))
        threading.Thread(target=refresh, daemon=True).start()
    return fields


def device_rows(g, with_status: bool = True, cached: bool = False) -> list[dict]:
    """One dict per device listed (none: no devices): name, holder (or None) and left seconds, and status fields."""
    now = time.time()
    rows = []
    for d in read_devices(devices_path(g)):
        lease = read_lease(g, d["name"], now)
        fields = (cached_status(d) if cached else read_status(d)) if with_status else {}
        rows.append({"name": d["name"], "holder": lease["worktree"] if lease else None,
                     "pid": lease["pid"] if lease else None,
                     "left": max(0, int(float(lease["until"]) - now)) if lease else None, "status": fields})
    return rows


def summary(row: dict) -> str:
    held = f"held by {row['holder']}, {left_text(row['left'])} left" if row["holder"] else "free"
    extra = "".join(f", {k} {v}" for k, v in row["status"].items())
    return f"{row['name']}: {held}{extra}"


# --- the command ----------------------------------------------------------------

def main(g, a) -> None:
    path = devices_path(g)
    action = a.action or "list"
    try:
        if action == "add":
            if not a.name or not NAME_RE.match(a.name):
                raise DeviceError("grove device add <name>: letters, digits, '.', '_' and '-', 40 at most.")
            entry = {"name": a.name}
            if a.status:
                entry["status"] = a.status

            def add(devices: list[dict]) -> list[dict]:
                if any(d["name"].lower() == a.name.lower() for d in devices):
                    raise DeviceError(f"{a.name} is already added.")
                return devices + [entry]
            change_devices(path, add)
            g.ok(f"Added {a.name}. grove device take {a.name} holds it for one agent.")
            g.dim(f"  Saved in {path}")
        elif action == "remove":
            d = find(read_devices(path), a.name or "")
            with locked(lease_file(g, d["name"])):  # a lease taken now is seen, one that ends now is not kept out
                held = read_lease(g, d["name"])
                if held:
                    raise DeviceError(f"{d['name']} is held by {holder_text(held)}; it can be removed once released or lapsed.")
                change_devices(path, lambda devices: [x for x in devices if x["name"].lower() != d["name"].lower()])
                lease_file(g, d["name"]).unlink(missing_ok=True)
            g.ok(f"Removed {d['name']}.")
        elif action == "list":
            rows = device_rows(g)
            if not rows:
                print("No device is added. grove device add <name> adds one.")
            for r in rows:
                print(summary(r))
        elif action == "take":
            take(g, find(read_devices(path), a.name or ""), a)
        elif action == "release":
            release(g, find(read_devices(path), a.name or ""))
        else:
            raise DeviceError(f"grove device {action}: add, list, remove, take or release.")
    except DeviceError as e:
        raise g.Fail(str(e)) from None


def take(g, device: dict, a) -> None:
    name = device["name"]
    secs = parse_duration(a.duration) if a.duration else DEFAULT_FOR
    pid, tree = agent_pid(), worktree_here()
    told = None
    while True:
        held = try_take(g, name, secs, pid, tree)
        if held is None:
            until = time.time() + secs
            g.ok(f"{name} is yours until {time.strftime('%H:%M', time.localtime(until))} ({left_text(secs)}); "
                 f"grove device release {name} when done.")
            return
        if a.no_wait:
            print(f"{name} is held by {holder_text(held)}.", file=sys.stderr)
            raise SystemExit(EXIT_BUSY)
        if told != held["pid"]:
            told = held["pid"]
            print(f"{name} is held by {holder_text(held)}; waiting (Ctrl-C to stop).", flush=True)
        time.sleep(POLL)


def release(g, device: dict) -> None:
    name = device["name"]
    held = read_lease(g, name)
    if held is None:
        print(f"{name} is not held.")
        return
    if not drop_lease(g, name, agent_pid(), worktree_here()):
        raise DeviceError(f"{name} is held by {holder_text(held)}, not by this agent.")
    g.ok(f"Released {name}.")
