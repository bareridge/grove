"""grove bridge: run the bridge from grove's own checkout, as a service.

    grove bridge setup --allow you@example.com   check Bun and herdr, bun install, write the settings, install and start the service
    grove bridge status | logs [-f] | restart | uninstall
    grove bridge pair                            the QR code and address that add this computer to the phone app

The settings are a "bridge" section of config.json (allow, name, port, previews, inbox,
vault, channel, groves); a GM_* variable in the environment wins over it. The service runs
`grove bridge run`, which turns the section into variables and keeps `bun bridge/main.ts`
going: it starts it again when it exits, and when grove's checkout moves (a pull, an
update) it restarts it on the new code. That bridge does not update itself.

Opt-in: nothing here runs, and nothing is read, unless the user runs `grove bridge`.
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
import urllib.error
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

HERE = Path(__file__).resolve().parent
NAME = "grove-bridge"
PORT = 7341
# config.json's "bridge" key -> the bridge's variable. A bool is "1"/"0"; a list is joined with commas,
# except "groves" which is serialized as JSON.
SETTINGS = {"allow": "GM_ALLOW_USERS", "name": "GM_NAME", "port": "GM_PORT", "previews": "GM_PREVIEW", "inbox": "GM_INBOX",
            "vault": "GM_VAULT", "channel": "GM_UPDATE_CHANNEL", "groves": "GM_GROVES"}
GROVE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,30}$")
LOG = Path.home() / ".grove" / "bridge.log"
START_WAIT = 10.0  # seconds grove bridge pair gives an installed bridge that is just starting
NO_ADDRESS = 3     # bridge/mobile/pair.ts's exit when it has said there is no address to show


class Problem(Exception):
    pass


def _format_groves(value) -> str:
    """Validate config.json's bridge.groves list and serialize it as compact JSON for GM_GROVES."""
    if not isinstance(value, list) or not value:
        raise Problem('config.json: "bridge.groves" must be a non-empty list of grove objects.')
    seen = set()
    for i, entry in enumerate(value):
        where = f"grove {i + 1}"
        if not isinstance(entry, dict):
            raise Problem(f'config.json: "bridge.groves" {where} must be an object.')
        gid = entry.get("id")
        if not isinstance(gid, str) or not GROVE_ID.match(gid):
            raise Problem(f'config.json: "bridge.groves" {where}: an id is letters, digits, - and _ (up to 31).')
        low = gid.lower()
        if low in seen:
            raise Problem(f'config.json: "bridge.groves": duplicate grove id "{gid}".')
        seen.add(low)
    return json.dumps(value, separators=(",", ":"))


def groves_summary(section: dict, environ) -> str:
    """A short human-readable summary of the effective GM_GROVES, or '' when unset."""
    raw = (bridge_env(section, environ).get("GM_GROVES") or "").strip()
    if not raw:
        return ""
    source = " (from GM_GROVES)" if (environ.get("GM_GROVES") or "").strip() else ""
    try:
        items = json.loads(raw)
        if not isinstance(items, list) or not items:
            return f"invalid{source}"
        parts = []
        for entry in items:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
                return f"invalid{source}"
            label = entry["id"]
            wsl = entry.get("wsl")
            if wsl is True:
                label += " (wsl)"
            elif isinstance(wsl, str) and wsl:
                label += f" (wsl: {wsl})"
            parts.append(label)
        return ", ".join(parts) + source
    except (ValueError, TypeError):
        return f"invalid{source}"


def bridge_env(section: dict, environ) -> dict:
    """The environment the bridge runs with: environ, plus each setting of the section whose
    variable is not set there (so a GM_* variable wins), plus GM_MANAGED=1 (grove updates it)."""
    if not isinstance(section, dict):
        raise Problem('config.json: "bridge" is an object of settings.')
    env = dict(environ)
    for key, value in section.items():
        var = SETTINGS.get(key)
        if var is None:
            raise Problem(f'config.json: "bridge" has no setting "{key}" (it has {", ".join(SETTINGS)}).')
        if var in env:
            continue
        if key == "groves":
            value = _format_groves(value)
        elif isinstance(value, bool):
            value = "1" if value else "0"
        elif isinstance(value, list):
            value = ",".join(str(v) for v in value)
        env[var] = str(value)
    env["GM_MANAGED"] = "1"
    return env


def port_of(section: dict, environ) -> int:
    try:
        return int(bridge_env(section, environ).get("GM_PORT") or PORT)
    except ValueError:
        return PORT


def kind() -> str:
    return "windows" if os.name == "nt" else "mac" if sys.platform == "darwin" else "linux"


def unit_path() -> Path:
    return {"linux": Path.home() / ".config/systemd/user/grove-bridge.service",
            "mac": Path.home() / "Library/LaunchAgents/com.bareridge.grove-bridge.plist"}.get(kind(), Path(NAME))


def command() -> list[str]:
    return [sys.executable, str(HERE / "grove.py"), "bridge", "run"]


def service_path(environ=os.environ) -> str:
    """PATH for the service: systemd and launchd start it with a minimal one, without ~/.bun/bin or
    ~/.local/bin, where Bun and herdr usually are. So the folders they are in now come first, then this PATH."""
    first = [str(Path(w).parent) for w in (shutil.which("bun"), shutil.which("herdr")) if w]
    seen, out = set(), []
    for d in first + environ.get("PATH", "").split(os.pathsep):
        if d and d not in seen:
            seen.add(d)
            out.append(d)
    return os.pathsep.join(out)


def is_admin() -> bool:
    """Whether this Windows process is elevated (Administrator)."""
    if kind() != "windows":
        return True
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def windows_user(environ=os.environ) -> str:
    """DOMAIN\\user for the Windows scheduled task's trigger and principal, or '' when unset."""
    user = environ.get("USERNAME", "").strip()
    domain = environ.get("USERDOMAIN", "").strip()
    return f"{domain}\\{user}" if user and domain else user


def service_text() -> str:
    """The systemd user unit, the launchd agent, or the scheduled task XML, for this machine."""
    cmd = command()
    if kind() == "linux":
        quoted = " ".join('"' + c.replace('"', '\\"') + '"' for c in cmd)
        path = service_path().replace('"', '\\"')
        return (f"[Unit]\nDescription=Grove bridge\nAfter=network-online.target\n\n[Service]\nExecStart={quoted}\n"
                f'Environment="PATH={path}"\n'
                f"Restart=on-failure\nRestartSec=3\n\n[Install]\nWantedBy=default.target\n")
    if kind() == "mac":
        args = "".join(f"    <string>{c}</string>\n" for c in cmd)
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>\n'
                f"  <key>Label</key><string>com.bareridge.{NAME}</string>\n  <key>ProgramArguments</key>\n  <array>\n{args}  </array>\n"
                f"  <key>EnvironmentVariables</key>\n  <dict><key>PATH</key><string>{service_path()}</string></dict>\n"
                "  <key>RunAtLoad</key><true/>\n  <key>KeepAlive</key><true/>\n</dict></plist>\n")
    # no console window: conhost --headless, as the old install script did
    args = "--headless " + " ".join(f'"{c}"' for c in cmd)
    user = windows_user()
    user_xml = f"      <UserId>{xml_escape(user)}</UserId>\n" if user else ""
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <RegistrationInfo>\n"
        "    <Description>Grove bridge</Description>\n"
        "  </RegistrationInfo>\n"
        "  <Triggers>\n"
        "    <LogonTrigger>\n"
        "      <Enabled>true</Enabled>\n"
        f"{user_xml}"
        "    </LogonTrigger>\n"
        "  </Triggers>\n"
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        f"{user_xml}"
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\n"
        "    <StartWhenAvailable>false</StartWhenAvailable>\n"
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>false</Hidden>\n"
        "    <RunOnlyIfIdle>false</RunOnlyIfIdle>\n"
        "    <WakeToRun>false</WakeToRun>\n"
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n"
        "    <RestartOnFailure>\n"
        "      <Interval>PT1M</Interval>\n"
        "      <Count>3</Count>\n"
        "    </RestartOnFailure>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        "      <Command>conhost.exe</Command>\n"
        f"      <Arguments>{xml_escape(args)}</Arguments>\n"
        f"      <WorkingDirectory>{xml_escape(str(HERE))}</WorkingDirectory>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def run(args: list[str], check=True) -> subprocess.CompletedProcess:
    r = subprocess.run(args, capture_output=True, text=True)
    if check and r.returncode:
        raise Problem(f"{' '.join(args)} failed: {(r.stderr or r.stdout).strip()}")
    return r


def service(action: str) -> None:
    """start / restart / stop / install / remove the service."""
    k = kind()
    if k == "linux":
        if action == "install":
            unit_path().parent.mkdir(parents=True, exist_ok=True)
            unit_path().write_text(service_text(), encoding="utf-8")
            run(["systemctl", "--user", "daemon-reload"])
            run(["systemctl", "--user", "enable", "--now", NAME + ".service"])
            run(["systemctl", "--user", "restart", NAME + ".service"])
        elif action == "restart":
            run(["systemctl", "--user", "restart", NAME + ".service"])
        else:
            run(["systemctl", "--user", "disable", "--now", NAME + ".service"], check=False)
            unit_path().unlink(missing_ok=True)
            run(["systemctl", "--user", "daemon-reload"], check=False)
    elif k == "mac":
        target = f"gui/{os.getuid()}"
        run(["launchctl", "bootout", target, str(unit_path())], check=False)
        if action in ("install", "restart"):
            if action == "install":
                unit_path().parent.mkdir(parents=True, exist_ok=True)
                unit_path().write_text(service_text(), encoding="utf-8")
            run(["launchctl", "bootstrap", target, str(unit_path())])
        else:
            unit_path().unlink(missing_ok=True)
    else:
        if action == "install" and not is_admin():
            raise Problem("Creating the Windows logon task requires an elevated shell (Run as administrator).")
        if action == "remove" and installed() and not is_admin():
            raise Problem("Removing the Windows logon task requires an elevated shell (Run as administrator).")
        run(["schtasks", "/End", "/TN", NAME], check=False)
        if action in ("install", "restart"):
            if action == "install":
                with tempfile.NamedTemporaryFile("w", suffix=".xml", encoding="utf-16", delete=False) as f:
                    f.write(service_text())
                    xml_path = f.name
                try:
                    run(["schtasks", "/Create", "/F", "/TN", NAME, "/XML", xml_path])
                finally:
                    Path(xml_path).unlink(missing_ok=True)
            run(["schtasks", "/Run", "/TN", NAME])
        else:
            run(["schtasks", "/Delete", "/F", "/TN", NAME], check=False)


def installed() -> bool:
    if kind() == "windows":
        return run(["schtasks", "/Query", "/TN", NAME], check=False).returncode == 0
    return unit_path().exists()


def healthy(port: int) -> dict | None:
    """What the bridge on this port says about itself; {} when it answers but will not say (a bridge asks for
    the Tailscale login that tailscale serve adds, so a call from this machine is refused with 401: it is
    running all the same); None when nothing answers."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {} if e.code in (401, 403) else None
    except Exception:  # noqa: BLE001
        return None


def old_way(port: int) -> str:
    """What answers on the bridge's port, or is set up, that this service did not start."""
    if installed():
        return ""
    if healthy(port) is not None:
        return f"a bridge is already running on port {port} (started another way: its own clone, a script, or the older Windows task)"
    if kind() == "windows" and (Path.home() / ".grove" / "grove-bridge.cmd").exists():
        return "the older Windows task's launcher, ~/.grove/grove-bridge.cmd, is there"
    return ""


def serve_hint(port: int) -> str:
    """How to reach the bridge over the tailnet. Only on its own port (--https=<port>), so it never takes over
    443, which may already serve something else; nothing to do when the port is served already."""
    try:
        served = run(["tailscale", "serve", "status"], check=False).stdout
    except OSError:
        served = ""
    if re.search(rf"127\.0\.0\.1:{port}\b|localhost:{port}\b", served):
        return f"tailscale already serves the bridge (port {port}): phones and linked machines can reach it"
    if re.search(r"^https://[^\s:/]+ \(", served, re.M):
        # 443 already serves something else: give the bridge its own port rather than replace it
        return (f"Then let your phone and other machines in (tailnet only): tailscale serve --bg --https={port} {port}"
                f"   (port 443 already serves something else; the address is https://<this machine's tailnet name>:{port})")
    return f"Then let your phone and other machines in (tailnet only): tailscale serve --bg {port}"


def detect_wsl_grove() -> dict | None:
    """On Windows, return a WSL grove entry if wsl.exe has grove on its login shell PATH."""
    if kind() != "windows" or not shutil.which("wsl.exe"):
        return None
    try:
        r = subprocess.run(
            ["wsl.exe", "--cd", "~", "-e", "bash", "-lc", "command -v grove"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return {"id": "wsl", "name": "WSL", "wsl": True}


def setup(g, a) -> None:
    if kind() == "windows" and not a.dry_run and not is_admin():
        raise Problem("Creating the Windows logon task requires an elevated shell (Run as administrator).\n"
                      "  Re-run this command from an Administrator terminal (or pass --dry-run to preview without admin).")
    for tool, need in (("bun", True), ("herdr", False)):
        if not shutil.which(tool):
            if need:
                raise Problem("Bun is not installed (https://bun.sh); the bridge runs on it.")
            print("  herdr is not on PATH: the bridge starts, but shows no agents until herdr is installed.")
    section = g.config_data().get("bridge", {})
    section = dict(section) if isinstance(section, dict) else {}
    if a.allow:
        section["allow"] = [x.strip() for x in a.allow.split(",") if x.strip()]
    if not section.get("allow"):
        try:  # Windows calls its null device a terminal: no answer is the same as no terminal
            answer = input("Tailscale login(s) allowed to connect, comma-separated: ") if sys.stdin.isatty() else ""
        except EOFError:
            answer = ""
        section["allow"] = [x.strip() for x in answer.split(",") if x.strip()]
        if not section["allow"]:
            raise Problem("Who may connect? Pass --allow you@example.com (your Tailscale login, comma-separated for more).")
    if "groves" not in section and kind() == "windows":
        wsl_grove = detect_wsl_grove()
        if wsl_grove is not None:
            win_grove: dict = {"id": "windows", "name": "Windows"}
            if gm_grove := (os.environ.get("GM_GROVE") or "").strip():
                win_grove["command"] = [gm_grove]
            both = [win_grove, wsl_grove]
            try:  # Windows calls its null device a terminal: EOFError means non-interactive
                answer = input("Found grove in WSL. Serve both Windows and WSL groves? [Y/n]: ") if sys.stdin.isatty() else None
            except EOFError:
                answer = None
            if answer is None:
                print(f'Found grove in WSL. To serve both groves, add to config.json "bridge": "groves": {json.dumps(both)}')
            elif answer.strip().lower() in ("", "y", "yes"):
                section["groves"] = both
    bridge_env(section, {})  # refuses an unknown setting
    port = port_of(section, os.environ)
    found = old_way(port)
    if found:
        raise Problem(f"Found {found}. grove bridge setup would run a second one beside it, so nothing was changed.\n"
                      "  To move over: stop that bridge (its terminal, or the task: schtasks /Delete /TN grove-bridge), "
                      "run this again, and copy its GM_* settings into config.json's \"bridge\" section "
                      f"({', '.join(SETTINGS)}; the README lists them).")
    if a.dry_run:
        print(f'config.json "bridge": {json.dumps(section)}\n\n{service_text()}')
        return
    print("bun install")
    subprocess.run(["bun", "install"], cwd=HERE, check=True)
    g.save_config_value("bridge", section)
    service("install")
    print(f"The bridge runs as the {NAME} service from {HERE}. Check it with: grove bridge status")
    print(serve_hint(port))
    print("Then pair the phone app: grove bridge pair")


def find_bun() -> str | None:
    """Bun on PATH, else where its installer puts it (a shell that has not read the profile misses that)."""
    home = Path.home() / ".bun" / "bin" / ("bun.exe" if kind() == "windows" else "bun")
    return shutil.which("bun") or (str(home) if home.is_file() else None)


def answers_within(port: int, seconds: float) -> bool:
    until = time.monotonic() + seconds
    while healthy(port) is None:
        if time.monotonic() >= until:
            return False
        time.sleep(0.5)
    return True


def pair(g, a) -> None:
    """What `bun run pair` prints, from any folder, with the settings `grove bridge run` gives the bridge."""
    section = g.config_data().get("bridge")
    env = bridge_env({} if section is None else section, os.environ)
    port = port_of(section or {}, os.environ)
    service_here = installed()
    if not answers_within(port, START_WAIT if service_here else 0):
        if service_here:
            raise Problem(f"The bridge is not answering on port {port}: grove bridge restart (grove bridge logs says why it stopped).")
        wsl = "\n  If it runs on Windows, run this there." if os.environ.get("WSL_DISTRO_NAME") else ""
        raise Problem(f"The bridge is not set up or not running here (nothing answers on port {port}): "
                      f"grove bridge setup --allow <tailscale login>{wsl}")
    bun = find_bun()
    if not bun:
        raise Problem("Bun is not installed or not on PATH (https://bun.sh); the QR code is made with it.")
    sys.stdout.flush()
    try:  # stdout is left to Bun, which knows the terminal's width and draws on Windows consoles
        r = subprocess.run([bun, "bridge/mobile/pair.ts", "--grove"], cwd=HERE, env=env, stderr=subprocess.PIPE,
                           text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem(f"Bun could not show the code: {e}")
    if r.returncode == NO_ADDRESS:
        raise SystemExit(1)
    if r.returncode:
        said = [line.strip() for line in r.stderr.splitlines() if line.strip()]
        why = next((line for line in said if line.startswith("error:")), said[-1] if said else f"exit {r.returncode}")
        raise Problem(f"Bun could not show the code: {why}")


def status(g, a) -> None:
    section = g.config_data().get("bridge")
    if section is None and not installed():
        print("The bridge is not set up here: grove bridge setup --allow <tailscale login>")
        return
    port = port_of(section or {}, os.environ)
    h = healthy(port)
    print(f"service: {'installed' if installed() else 'not installed'}")
    herdr = "" if not h else ", herdr connected" if h.get("herdr") else ", herdr not connected"
    print(f"bridge:  {'running on port ' + str(port) + herdr if h is not None else 'not answering on port ' + str(port)}")
    groves = groves_summary(section or {}, os.environ)
    if groves:
        print(f"groves:  {groves}")
    print(f"log:     {LOG}")
    if h is None:
        raise SystemExit(1)


def logs(g, a) -> None:
    if not LOG.exists():
        raise Problem(f"No log yet: {LOG}")
    with LOG.open("rb") as f:
        f.seek(max(0, LOG.stat().st_size - 20000))
        sys.stdout.write(f.read().decode("utf-8", "replace").split("\n", 1)[-1])
        while a.follow:
            if LOG.stat().st_size < f.tell():  # rotated: the file starts over
                f.seek(0)
            sys.stdout.write(f.read().decode("utf-8", "replace"))
            sys.stdout.flush()
            time.sleep(1)


def head() -> str:
    r = subprocess.run(["git", "-C", str(HERE), "rev-parse", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip()


def run_bridge(g, a) -> None:
    """What the service runs: the bridge from this checkout, the section's settings as its environment,
    started again when it exits, and restarted on the new code when the checkout moves."""
    env = bridge_env(g.config_data().get("bridge", {}), os.environ)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    while True:
        at = head()
        g.rotate_log(LOG)
        with g.open_log_append(LOG) as out:
            subprocess.run(["bun", "install", "--frozen-lockfile"], cwd=HERE, stdout=out, stderr=out)
            p = subprocess.Popen(["bun", "bridge/main.ts"], cwd=HERE, env=env, stdout=out, stderr=out)
            while p.poll() is None and head() == at:
                time.sleep(15)
                g.rotate_log(LOG)
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
        time.sleep(3)


def main(g, a) -> None:
    try:
        {"setup": setup, "pair": pair, "status": status, "logs": logs, "run": run_bridge,
         "restart": lambda g, a: service("restart"), "uninstall": lambda g, a: service("remove")}[a.action](g, a)
    except Problem as e:
        raise g.Fail(str(e))
