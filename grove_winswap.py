"""Replacing grove's own tool environment on Windows (GH-223).

Windows does not delete a program that is running, and `uv tool install --reinstall` removes the
tool's environment first. grove update runs from that environment, and so does the bridge service,
so the reinstall failed halfway and left `grove` unusable. This module does it the safe way:

  1. grove update (grove_update.py) finds what runs from the environment, refuses when it is
     something of the person's (a `grove tui`, a second shell's grove), stops only the bridge
     service grove set up, and hands over to a helper: this file, copied outside the environment
     and run by the base Python, detached.
  2. The helper waits for grove update to exit, moves the environment aside, installs a fresh one at
     the same path, checks it runs, and only then deletes the old one. Any step failing puts the old
     environment back, so the old version keeps working. Then it runs `grove setup install`, settles
     the pending-update record and starts the bridge service again if grove stopped it.

The helper only uses the standard library and writes to a log; nothing here runs on Linux or macOS
except the tests, which drive run_job() with a fake uv.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TASK = "grove-bridge"
BRIDGE_RE = re.compile(r"""\bbridge["']?\s+["']?run\b""")
# the Windows creation flags, spelled out so this imports anywhere
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p.replace("\\", os.sep))) if p else ""


def under(path: str, root: str) -> bool:
    p, r = _norm(path), _norm(root)
    return bool(p and r) and (p == r or p.startswith(r.rstrip("\\/") + os.sep))


def processes() -> list[dict]:
    """Every process: pid, ppid, name, exe, cmd (Windows PowerShell 5.1 and 7 both have Get-CimInstance)."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_Process | "
              "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine)")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                       timeout=60)
    if r.returncode != 0 or not r.stdout.strip():
        raise OSError(f"could not list the running programs: {(r.stderr or r.stdout).strip()[:200]}")
    rows = json.loads(r.stdout)
    if isinstance(rows, dict):
        rows = [rows]
    return [{"pid": int(x["ProcessId"]), "ppid": int(x.get("ParentProcessId") or 0), "name": x.get("Name") or "",
             "exe": x.get("ExecutablePath") or "", "cmd": x.get("CommandLine") or ""} for x in rows]


def classify(procs: list[dict], env_dir: str, shims: list[str], self_pid: int, task_installed: bool) -> dict:
    """What holds the environment: `mine` (this grove update and the grove.exe that started it: they
    exit before the swap), `bridge` (the bridge service, when grove set one up, and what it started),
    `others` (anything else: the person's)."""
    by_pid = {p["pid"]: p for p in procs}
    shim_set = {_norm(s) for s in shims}
    locked = {p["pid"] for p in procs if under(p["exe"], env_dir) or _norm(p["exe"]) in shim_set}
    mine, pid, seen = set(), self_pid, set()
    while pid in by_pid and pid not in seen:
        seen.add(pid)
        if pid == self_pid or (pid in locked and re.search(r"\bupdate\b", by_pid[pid]["cmd"])):
            mine.add(pid)   # this command and what launched it (grove.exe, the venv's python launcher): they exit first
        else:
            break           # anything above that, a `grove tui` that ran this, is the person's
        pid = by_pid[pid]["ppid"]
    rest = locked - mine
    bridge = {i for i in rest if task_installed and BRIDGE_RE.search(by_pid[i]["cmd"])}
    grew = True
    while grew:  # what the bridge started is the bridge's
        grew = False
        for i in rest - bridge:
            if by_pid[i]["ppid"] in bridge:
                bridge.add(i)
                grew = True
    above, pid, seen = [], by_pid.get(self_pid, {}).get("ppid"), set()
    while pid in by_pid and pid not in seen:   # a bridge above this command (it started the shell or agent we run in)
        seen.add(pid)
        if pid in bridge:
            above.append(by_pid[pid])
        pid = by_pid[pid]["ppid"]
    return {"mine": sorted(mine), "bridge": [by_pid[i] for i in sorted(bridge)], "bridge_above": above,
            "others": [by_pid[i] for i in sorted(rest - bridge)]}


def describe(p: dict) -> str:
    cmd = " ".join(p["cmd"].split())
    return f"{p['name']} (pid {p['pid']})" + (f": {cmd[:110]}" if cmd else "")


def task_installed() -> bool:
    return subprocess.run(["schtasks", "/Query", "/TN", TASK], capture_output=True).returncode == 0


def stop_bridge(env_dir: str, shims: list[str], engine: str, self_pid: int, wait: float = 10.0) -> list[dict]:
    """Stop the bridge service and what it started. Returns what still runs from the environment and is
    not this grove update (empty when the way is clear)."""
    subprocess.run(["schtasks", "/End", "/TN", TASK], capture_output=True)
    deadline = time.time() + wait
    plan = classify(processes(), env_dir, shims, self_pid, True)
    while plan["bridge"] and time.time() < deadline:
        time.sleep(1)
        plan = classify(processes(), env_dir, shims, self_pid, True)
    for p in reversed(plan["bridge"]):  # the task did not end it (started by hand): end it here
        subprocess.run(["taskkill", "/F", "/PID", str(p["pid"])], capture_output=True)
    # the bridge's Bun child is not in the environment but keeps the bridge's port: it goes with its bridge
    root = _norm(engine)
    for p in processes():
        if "main.ts" in p["cmd"] and "bridge" in p["cmd"].lower() and root in _norm(p["cmd"].replace("/", os.sep)):
            subprocess.run(["taskkill", "/F", "/PID", str(p["pid"])], capture_output=True)
    time.sleep(1)
    plan = classify(processes(), env_dir, shims, self_pid, True)
    return plan["bridge"] + plan["others"]


def start_bridge() -> tuple[bool, str]:
    r = subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True, text=True, errors="replace")
    return r.returncode == 0, (r.stderr or r.stdout).strip()


def spawn_helper(job: dict) -> Path:
    """Copy this file outside the environment and run it, detached, with the base Python."""
    work = Path(tempfile.mkdtemp(prefix="grove-swap-"))
    script = work / "grove_winswap.py"
    shutil.copy2(__file__, script)
    (work / "job.json").write_text(json.dumps(job), encoding="utf-8")
    cmd = [job["python"], "-I", str(script), str(work / "job.json")]
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(cmd, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:  # the job object does not allow breakaway
        subprocess.Popen(cmd, creationflags=flags, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return work


# --- the helper -------------------------------------------------------------------------------

class _Log:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, msg: str) -> None:
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def _alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def _rmtree(path: Path, tries: int = 10) -> bool:
    for _ in range(tries):
        if not path.exists():
            return True
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        time.sleep(1)
    return not path.exists()


def _run(cmd: list[str], log: _Log, cwd: str | None = None) -> int:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL)
    except OSError as e:  # a program that cannot start (missing, blocked) is a failed step, not a crash
        log(f"$ {' '.join(cmd)}  -> could not run: {e}")
        return 127
    tail = [ln for ln in (r.stdout + r.stderr).splitlines() if ln.strip()][-12:]
    log(f"$ {' '.join(cmd)}  -> exit {r.returncode}" + "".join(f"\n    {ln}" for ln in tail))
    return r.returncode


def _settle_pending(job: dict, log: _Log) -> None:
    path = job.get("pending")
    if not path or not Path(path).is_file():
        return
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        data.update({"reinstall": False, "reinstall_reasons": [], "installed_sha": job.get("to_sha") or data.get("installed_sha")})
        Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as e:
        log(f"could not update the pending record {path}: {e}")


def _verify(job: dict, log: _Log) -> int:
    """The environment runs grove and has its packages (a venv killed before uv installed them does neither)."""
    rc = _run(job["verify"], log, cwd=job.get("cwd"))
    if rc == 0 and job.get("imports"):
        rc = _run([job["verify"][0], "-c", "import " + ", ".join(job["imports"])], log, cwd=job.get("cwd"))
    return rc


def _restore_engine(job: dict, log: _Log) -> None:
    """The engine checkout back at the release the old environment was built for."""
    sha = job.get("restore_sha")
    if sha and _run(["git", "checkout", "--detach", sha], log, cwd=job.get("cwd")) == 0:
        log(f"the engine is back at {sha[:7]}")
        if job.get("pending") and Path(job["pending"]).exists():
            Path(job["pending"]).unlink()


def _put_back(env: Path, backup: Path, job: dict, log: _Log) -> None:
    """The old environment (and the engine it was built for) back in place of whatever is there."""
    try:
        if env.exists() and not _rmtree(env):
            log(f"COULD NOT PUT BACK: {env} cannot be removed; the old environment is {backup}: rename it to {env} by hand")
            return
        os.rename(backup, env)
        log("the old environment is back")
    except OSError as e:
        log(f"COULD NOT PUT BACK {backup}: {e}; rename it to {env} by hand")
        return
    _restore_engine(job, log)


def run_job(job: dict, restart=start_bridge) -> bool:
    """The swap. True when the new environment is in place (setup install is then tried: its failure leaves
    the pending record for the next grove update, it does not undo the install)."""
    log = _Log(job["log"])
    env, backup = Path(job["env"]), Path(job["env"] + ".old")
    log(f"grove update: replacing {env} (the old one is kept at {backup} until the new one works)")
    swapped = False
    try:
        if not env.exists() and backup.exists():  # an earlier run died between the two renames
            os.rename(backup, env)
            log("put back the environment an earlier run had moved aside")
        deadline = time.time() + job.get("wait", 180)
        while any(_alive(p) for p in job.get("wait_pids", [])) and time.time() < deadline:
            time.sleep(0.5)
        if any(_alive(p) for p in job.get("wait_pids", [])):
            _restore_engine(job, log)
            log("FAILED: grove update did not exit in time; the install was not touched, the old version keeps working")
            return False
        if env.exists() and backup.exists():  # an earlier run died while installing: keep whichever one works
            if _verify(job, log) == 0:
                log("the environment an earlier run built works: the one it moved aside is not needed")
            else:
                log("the environment an earlier run was building does not work: putting the old one back")
                if not _rmtree(env):
                    log(f"FAILED: {env} cannot be removed; nothing was changed")
                    return False
                os.rename(backup, env)
        if backup.exists() and not _rmtree(backup):
            log(f"FAILED: {backup} from an earlier run cannot be removed; nothing was changed")
            return False
        while True:  # renaming a folder that holds a running program fails: it is the lock test
            try:
                os.rename(env, backup)
                break
            except OSError as e:
                if time.time() > deadline:
                    _restore_engine(job, log)
                    log(f"FAILED: {env} is still in use ({e}); the install was not touched, the old version keeps working")
                    return False
                time.sleep(1)
        ok = False
        for attempt in range(3):  # the shim grove.exe can outlive the python behind it by a moment
            if attempt:
                time.sleep(3)
            _rmtree(env)
            if _run(job["uv"], log, cwd=job.get("cwd")) == 0 and _verify(job, log) == 0:
                ok = True
                break
        if not ok:
            _put_back(env, backup, job, log)
            log("FAILED: the new environment did not install or did not run; the old one is back. "
                "Fix what the lines above show and run `grove update` again.")
            return False
        swapped = True
        if not _rmtree(backup):
            log(f"note: {backup} could not be removed; it is removed by the next run or by hand")
        _settle_pending(job, log)
        if _run(job["setup"], log, cwd=job.get("cwd")) == 0:
            if job.get("pending") and Path(job["pending"]).exists():
                Path(job["pending"]).unlink()
            log("done: grove is updated")
        else:
            log("grove is reinstalled, but `grove setup install` failed: run `grove update` again to finish it")
        return True
    except Exception as e:  # noqa: BLE001  whatever happens, the old version must come back
        log(f"FAILED: {type(e).__name__}: {e}")
        if not swapped and backup.exists():
            _put_back(env, backup, job, log)
        return swapped
    finally:
        if job.get("restart_bridge"):
            ok, out = restart()
            log("the bridge service is started again" if ok else
                f"could not start the bridge service ({out}): run `grove bridge restart`")


def main(argv: list[str]) -> int:
    job = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    ok = run_job(job)
    shutil.rmtree(Path(argv[1]).parent, ignore_errors=True)  # this helper's own copy
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
