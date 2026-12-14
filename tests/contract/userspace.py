"""The userspace contract's sandbox: tests/conftest.py's Sandbox, plus fakes
for everything grove reaches outside the sandbox, each one a file the test can
read back.

  Jira    https://jira.example.invalid (the fixture pack's site), answered by a
          sitecustomize.py on PYTHONPATH from fakes/jira.json: issues with a
          summary, a status and a parent, every status's transition, myself.
          Every request is logged to fakes/jira-calls.log.
  herdr   a herdr CLI stub (fakes/herdr_stub.py) over fakes/herdr.json:
          workspace list/create/focus/close, agent list/start, api snapshot,
          pane process-info/close/send-keys/send-text/run. Logged to
          fakes/herdr-calls.log. Off unless a test calls herdr_on().
  gh      tests/conftest.py's stub (gh pr view from prs.json, search prs,
          issue list, pr list), plus `gh issue view` from issues/<n>.json.

And the switches that take a dependency away, so a test can show a command
works without it: hide("psutil"), hide("herdr"), hide("bun"), no_network();
and no_loadavg(), an OS with no load average (Windows), so a shape pinned on
one OS covers what grove gives on the others.
Hiding a tool makes shutil.which miss it (and so grove's lookups); hiding
psutil makes it unimportable; no_network refuses every connection that is not
to this machine. By default herdr and bun are hidden: this machine's own herdr
server is never read.

Nothing here changes grove.py: grove runs as `python tool/grove.py`, as the
installed command does, and the fakes are on the far side of the wire.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

from conftest import CHECKOUT, WINDOWS, Sandbox
from shapes import broken, merge, shape

HERE = Path(__file__).resolve().parent
PINNED = HERE / "pinned"  # what today's grove gives, as data: README.md, "Changing the contract"
JIRA_SITE = "jira.example.invalid"

SITECUSTOMIZE = r'''
# The userspace contract's fakes (tests/contract/userspace.py), loaded into
# every Python grove starts in this sandbox. Inert unless fakes.json says so.
import json, os, pathlib, sys
_here = pathlib.Path(__file__).resolve().parent
try:
    _cfg = json.loads((_here / "fakes.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    _cfg = {}

def _log(name, line):
    with open(_here / name, "a", encoding="utf-8") as f:
        f.write(line + "\n")

_hidden = set(_cfg.get("hide") or [])
if "psutil" in _hidden:
    sys.modules["psutil"] = None  # importlib.util.find_spec("psutil") is None, import psutil fails
_tools = _hidden - {"psutil"}
if _tools:
    import shutil
    _which = shutil.which
    def _which_hiding(cmd, mode=os.F_OK | os.X_OK, path=None):
        stem = os.path.splitext(os.path.basename(str(cmd)))[0].lower()
        if stem in _tools:
            _log("hidden-calls.log", stem)
            return None
        return _which(cmd, mode, path)
    shutil.which = _which_hiding

if _cfg.get("no_loadavg") and hasattr(os, "getloadavg"):
    del os.getloadavg  # an OS with no load average, as Windows is

if _cfg.get("no_network"):
    import socket
    _local = {"127.0.0.1", "::1", "localhost"}
    _connect, _connect_ex, _getaddrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
    def _refuse(addr):
        host = addr[0] if isinstance(addr, tuple) else None
        if host is not None and str(host) not in _local:
            _log("network-calls.log", str(host))
            raise OSError(101, "Network is unreachable (contract test: no network)")
    def _connect_local(self, addr):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            _refuse(addr)
        return _connect(self, addr)
    def _connect_ex_local(self, addr):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            _refuse(addr)
        return _connect_ex(self, addr)
    def _getaddrinfo_local(host, *a, **kw):
        if host is not None and str(host) not in _local and not str(host).replace(".", "").isdigit():
            _log("network-calls.log", str(host))
            raise socket.gaierror(-3, "Temporary failure in name resolution (contract test: no network)")
        return _getaddrinfo(host, *a, **kw)
    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = _connect_local, _connect_ex_local, _getaddrinfo_local

if _cfg.get("jira"):
    import io, urllib.error, urllib.request, urllib.response
    from email.message import Message
    _urlopen = urllib.request.urlopen
    _site = "https://" + _cfg["jira"] + "/rest/"

    def _answer(url, code, doc):
        body = b"" if doc is None else json.dumps(doc).encode()
        if code >= 400:
            raise urllib.error.HTTPError(url, code, "fake Jira", Message(), io.BytesIO(body))
        return urllib.response.addinfourl(io.BytesIO(body), Message(), url, code)

    def _jira(req, url):
        state_file = _here / "jira.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        method = req.get_method() if isinstance(req, urllib.request.Request) else "GET"
        data = req.data if isinstance(req, urllib.request.Request) else None
        rest = url[len(_site):]
        path, _, query = rest.partition("?")
        _log("jira-calls.log", f"{method} {path}" + (f" {data.decode()}" if data else ""))
        if not (req.get_header("Authorization") or "").startswith("Basic "):
            return _answer(url, 401, {"errorMessages": ["not signed in"]})
        parts = path.split("/")
        issues = state.setdefault("issues", {})
        if parts[:2] == ["api", "3"] and parts[2:] == ["myself"]:
            return _answer(url, 200, {"accountId": "fake-account", "displayName": "Fake User"})
        if parts[:3] == ["api", "3", "issue"] and len(parts) >= 4:
            key = parts[3]
            if key not in issues:
                return _answer(url, 404, {"errorMessages": ["Issue does not exist"]})
            issue = issues[key]
            if parts[4:] == ["transitions"]:
                names = state.get("statuses") or []
                if method == "POST":
                    tid = json.loads(data or b"{}")["transition"]["id"]
                    issue["status"] = names[int(tid) - 1]
                    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
                    return _answer(url, 204, None)
                return _answer(url, 200, {"transitions": [{"id": str(i + 1), "name": n, "to": {"name": n}}
                                                          for i, n in enumerate(names) if n != issue["status"]]})
            if parts[4:] == []:
                fields = {"summary": issue.get("summary", ""), "status": {"name": issue["status"]},
                          "issuetype": {"name": issue.get("type", "Task")}, "labels": issue.get("labels", []),
                          "issuelinks": []}
                if issue.get("parent"):
                    fields["parent"] = {"key": issue["parent"]}
                return _answer(url, 200, {"key": key, "fields": fields})
        if parts[:3] == ["api", "3", "search"]:
            return _answer(url, 200, {"issues": []})
        return _answer(url, 404, {"errorMessages": [f"fake Jira has no {method} {path}"]})

    def _urlopen_faked(req, *a, **kw):
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        if url.startswith(_site):
            return _jira(req, url)
        return _urlopen(req, *a, **kw)
    urllib.request.urlopen = _urlopen_faked
'''

# herdr 0.9.5's CLI as grove calls it: JSON {"result": ...} on stdout, errors as
# JSON {"error": {code, message}} on stderr, the silent pane commands print nothing.
HERDR_STUB = r'''
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "herdr-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\n")
state_file = here / "herdr.json"
state = json.loads(state_file.read_text(encoding="utf-8"))

def ok(result):
    print(json.dumps({"result": result}))
    sys.exit(0)

def fail(code, message):
    print(json.dumps({"error": {"code": code, "message": message}}), file=sys.stderr)
    sys.exit(1)

def save():
    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default

if not state.get("running", True):
    fail("server_not_running", "herdr server is not running")
spaces, panes, agents = state.setdefault("workspaces", []), state.setdefault("panes", []), state.setdefault("agents", [])
verb = tuple(args[:2])
if verb == ("workspace", "list"):
    ok({"workspaces": spaces})
if verb == ("workspace", "create"):
    n = state.get("next", 1)
    state["next"] = n + 1
    w = {"workspace_id": f"w{n}", "label": opt("--label", "")}
    p = {"pane_id": f"w{n}:p1", "workspace_id": w["workspace_id"], "tab_id": f"w{n}:t1", "cwd": opt("--cwd"),
         "agent": None, "agent_status": None, "fg": [{"pid": 4000 + n, "cwd": opt("--cwd")}]}
    spaces.append(w)
    panes.append(p)
    save()
    ok({"workspace": w, "root_pane": {"pane_id": p["pane_id"]}})
if verb in (("workspace", "focus"), ("workspace", "close")):
    w = next((w for w in spaces if w["workspace_id"] == args[2]), None)
    if not w:
        fail("workspace_not_found", f"no workspace {args[2]}")
    if verb[1] == "close":
        spaces.remove(w)
        panes[:] = [p for p in panes if p["workspace_id"] != w["workspace_id"]]
        save()
    ok({"workspace": w})
if verb == ("agent", "list"):
    ok({"agents": agents})
if verb == ("agent", "start"):
    pane = opt("--pane")
    for p in panes:
        if p["pane_id"] == pane:
            p["agent"], p["agent_status"] = opt("--kind", "claude"), state.get("agent_status", "idle")
    agents.append({"name": args[2], "pane_id": pane})
    save()
    ok({"agent": {"name": args[2], "pane_id": pane}})
if verb == ("api", "snapshot"):
    tabs = [{"tab_id": p["tab_id"], "label": "main"} for p in panes]
    ok({"snapshot": {"workspaces": spaces, "tabs": tabs, "agents": agents,
                     "panes": [{k: v for k, v in p.items() if k != "fg"} for p in panes]}})
if verb == ("pane", "process-info"):
    p = next((p for p in panes if p["pane_id"] == opt("--pane")), None)
    if not p:
        fail("pane_not_found", "no such pane")
    ok({"process_info": {"shell_pid": 3000, "foreground_processes": p.get("fg", [])}})
if verb == ("pane", "close"):
    panes[:] = [p for p in panes if p["pane_id"] != args[2]]
    save()
    ok({})
if verb in (("pane", "send-text"), ("pane", "send-keys"), ("pane", "run")):
    sys.exit(0)
fail("unknown_command", "herdr stub: no " + " ".join(args))
'''

# gh issue view <n> from issues/<n>.json, and gh api graphql's viewer query
# (grove board's "my PRs") from viewer.json, before tests/conftest.py's stub.
GH_ISSUE_VIEW = r'''
if args[:2] == ["api", "graphql"] and "viewer" in " ".join(args) and (here / "viewer.json").exists():
    print((here / "viewer.json").read_text(encoding="utf-8"))
    sys.exit(0)
if args[:2] == ["issue", "view"] and len(args) > 2:
    f = here / "issues" / (args[2].lstrip("#") + ".json")
    if f.exists():
        print(f.read_text(encoding="utf-8"))
        sys.exit(0)
    print(f"GraphQL: Could not resolve to an issue or pull request with the number of {args[2]}.", file=sys.stderr)
    sys.exit(1)
'''


class Contract(Sandbox):
    """A Sandbox with the fakes above wired in (Jira, herdr, gh issue view)
    and the dependency switches."""

    def __init__(self, root: Path):
        super().__init__(root)
        self.fakes = root / "fakes"
        self.fakes.mkdir()
        (self.fakes / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
        self.cfg: dict = {"hide": ["herdr", "bun"]}
        self._save_cfg()
        (self.fakes / "jira.json").write_text(json.dumps(
            {"statuses": ["To Do", "In Progress", "Awaiting Review", "Done", "Declined"], "issues": {}}), encoding="utf-8")
        self.env["PYTHONPATH"] = str(self.fakes) + (os.pathsep + self.env["PYTHONPATH"] if self.env.get("PYTHONPATH") else "")
        gh = self.bin / "gh_stub.py"
        src = gh.read_text(encoding="utf-8")
        marker = 'if args[:2] == ["pr", "view"]'
        gh.write_text(src.replace(marker, GH_ISSUE_VIEW.strip() + "\n" + marker, 1), encoding="utf-8")
        (self.bin / "issues").mkdir()

    def _save_cfg(self) -> None:
        (self.fakes / "fakes.json").write_text(json.dumps(self.cfg), encoding="utf-8")

    # --- switches -------------------------------------------------------------

    def hide(self, *names: str) -> None:
        self.cfg["hide"] = sorted(set(self.cfg["hide"]) | set(names))
        self._save_cfg()

    def no_network(self) -> None:
        self.cfg["no_network"] = True
        self._save_cfg()

    def no_loadavg(self, on: bool = True) -> None:
        """os.getloadavg gone, as on Windows: board --json's load.cpuPercent is null there."""
        self.cfg["no_loadavg"] = on
        self._save_cfg()

    def hidden_calls(self) -> list[str]:
        f = self.fakes / "hidden-calls.log"
        return f.read_text(encoding="utf-8").split() if f.exists() else []

    def network_calls(self) -> list[str]:
        f = self.fakes / "network-calls.log"
        return f.read_text(encoding="utf-8").split() if f.exists() else []

    # --- Jira -----------------------------------------------------------------

    def jira_on(self, **issues: dict) -> None:
        """Jira credentials set and the fake answering for the pack's site,
        with these issues (key -> {summary, status, parent?})."""
        self.cfg["jira"] = JIRA_SITE
        self._save_cfg()
        doc = self.jira_state()
        doc["issues"].update(issues)
        (self.fakes / "jira.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
        self.env.update({"JIRA_EMAIL": "fake@example.invalid", "JIRA_API_TOKEN": "fake-token"})

    def jira_state(self) -> dict:
        return json.loads((self.fakes / "jira.json").read_text(encoding="utf-8"))

    def jira_calls(self) -> list[str]:
        f = self.fakes / "jira-calls.log"
        return f.read_text(encoding="utf-8").splitlines() if f.exists() else []

    # --- herdr ----------------------------------------------------------------

    def herdr_on(self, inside: bool = True, running: bool = True, **state) -> None:
        """The herdr stub as herdr, its server running (or not), and this
        command run inside one of its panes (HERDR_ENV=1) unless inside=False."""
        self.cfg["hide"] = [n for n in self.cfg["hide"] if n != "herdr"]
        self._save_cfg()
        (self.fakes / "herdr.json").write_text(json.dumps({"running": running, **state}), encoding="utf-8")
        (self.fakes / "herdr_stub.py").write_text(HERDR_STUB, encoding="utf-8")
        if WINDOWS:
            cmd = self.fakes / "herdr.bat"
            cmd.write_text(f'@"{sys.executable}" "%~dp0herdr_stub.py" %*\r\n', encoding="utf-8")
        else:
            cmd = self.fakes / "herdr"
            cmd.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/herdr_stub.py" "$@"\n', encoding="utf-8")
            cmd.chmod(cmd.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.env["HERDR_BIN_PATH"] = str(cmd)
        if inside:
            self.env.update({"HERDR_ENV": "1", "HERDR_WORKSPACE_ID": "w0", "HERDR_PANE_ID": "w0:p1"})

    def herdr_state(self) -> dict:
        return json.loads((self.fakes / "herdr.json").read_text(encoding="utf-8"))

    def herdr_calls(self) -> list[str]:
        f = self.fakes / "herdr-calls.log"
        return f.read_text(encoding="utf-8").splitlines() if f.exists() else []

    # --- gh -------------------------------------------------------------------

    def set_issue(self, n: int, **issue) -> None:
        """What gh issue view <n> answers."""
        doc = {"number": n, "title": f"Issue {n}", "state": "OPEN", "url": f"https://github.com/acme/tool/issues/{n}",
               "body": "", "labels": [], **issue}
        (self.bin / "issues" / f"{n}.json").write_text(json.dumps(doc), encoding="utf-8")

    def push_pr(self, repo: str, n: int, files: dict[str, str], **pr) -> str:
        """A PR #n on repo's origin: a commit on refs/pull/<n>/head, and gh pr view answering for it."""
        base = self.dev / repo / "main"
        self.git("checkout", "-q", "-b", f"pr-src-{n}", cwd=base)
        sha = self.commit(base, files, f"PR {n}")
        self.git("push", "-q", "origin", f"+HEAD:refs/pull/{n}/head", cwd=base)
        self.git("checkout", "-q", "main", cwd=base)
        self.git("branch", "-q", "-D", f"pr-src-{n}", cwd=base)
        self.set_pr(n, headRefOid=sha, **pr)
        return sha

    # --- reading output -------------------------------------------------------

    def plain(self, text: str) -> str:
        """text with this sandbox's root as <root> and \\ as /, so one
        expectation holds on every OS."""
        for root in (str(self.root), str(self.root).replace("\\", "/")):
            text = text.replace(root, "<root>")
        return text.replace("\\", "/")


@pytest.fixture
def cs(tmp_path: Path) -> Contract:
    return Contract(tmp_path.resolve())


# --- pinned shapes: shapes.py -------------------------------------------------

def table(text: str) -> list[dict[str, str]]:
    """The first table in text (grove's table(): a header, its columns two or
    more spaces apart, then a row per line up to a blank one), as a dict per
    row, by column name. A test reads the cells it pins by name, so a column
    added anywhere is an addition, not a break."""
    lines = text.splitlines()
    start = next(i for i, x in enumerate(lines) if x.strip())
    cols = [(m.start(), m.group()) for m in re.finditer(r"\S+(?: \S+)*", lines[start])]
    rows = []
    for line in lines[start + 1:]:
        if not line.strip():
            break
        ends = [c[0] for c in cols[1:]] + [None]
        rows.append({name: line[at:end].strip() for (at, name), end in zip(cols, ends)})
    return rows


def cells(row: dict[str, str], want: dict[str, str]) -> dict[str, str | None]:
    """row's cells for want's columns (None for a column gone), to compare with want."""
    return {k: row.get(k) for k in want}


def check_pinned(name: str, *docs) -> None:
    """The shape of docs (one document, or several of the same kind merged:
    a field null in one and set in another is pinned as both) against
    pinned/<name>.json. GROVE_CONTRACT_WRITE=1 writes it instead (README.md:
    only in a commit that says why, a userspace change)."""
    path = PINNED / f"{name}.json"
    now = None
    for doc in docs:
        now = merge(now, shape(doc))
    if os.environ.get("GROVE_CONTRACT_WRITE") == "1":
        PINNED.mkdir(exist_ok=True)
        path.write_text(json.dumps(now, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return
    assert path.exists(), f"{path.name} is not pinned yet: GROVE_CONTRACT_WRITE=1 (tests/contract/README.md)"
    gone = broken(json.loads(path.read_text(encoding="utf-8")), now)
    assert not gone, f"{name}: userspace broken (tests/contract/README.md):\n  " + "\n  ".join(gone)


def check_lines(name: str, lines: list[str]) -> None:
    """Every line pinned in pinned/<name>.txt is still among lines (more may be added)."""
    path = PINNED / f"{name}.txt"
    if os.environ.get("GROVE_CONTRACT_WRITE") == "1":
        PINNED.mkdir(exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return
    assert path.exists(), f"{path.name} is not pinned yet: GROVE_CONTRACT_WRITE=1 (tests/contract/README.md)"
    have = set(lines)
    gone = [x for x in path.read_text(encoding="utf-8").splitlines() if x and x not in have]
    assert not gone, f"{name}: userspace broken (tests/contract/README.md), gone:\n  " + "\n  ".join(gone)


__all__ = ["CHECKOUT", "PINNED", "Contract", "cs", "check_pinned", "check_lines", "shape", "broken", "merge", "table", "cells"]
