"""The reaper stops one kind of holder on its own, an orphaned, idle ssh
tunnel, and waits for everything else; grove tui says what a pending removal
waits on, and x on it offers --close-holders. Processes are faked here (a
stand-in with an ssh's command line, parent and connections): no test stops a
real process."""
import os
import sys
import time
from collections import namedtuple
from pathlib import Path

import psutil
import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui_actions import confirm, drive, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import grove_tui  # noqa: E402

Addr = namedtuple("Addr", "ip port")
Conn = namedtuple("Conn", "laddr raddr status")
TUNNEL = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
          "-L", "127.0.0.1:14101:db.example.invalid:5432", "-L", "127.0.0.1:14100:app.example.invalid:5000", "services"]


def listening(*ports):
    return [Conn(Addr("127.0.0.1", p), (), psutil.CONN_LISTEN) for p in ports]


def connected(port):
    """A client on the tunnel's local port: the accepted side, as the ssh sees it."""
    return Conn(Addr("127.0.0.1", port), Addr("127.0.0.1", 50123), psutil.CONN_ESTABLISHED)


def gone_pid() -> int:
    """A pid no process has."""
    taken = set(psutil.pids())
    return next(p for p in range(4_000_000, 4_100_000, 4) if p not in taken)


class FakeProc:
    """Stands in for a psutil.Process holding the folder; records being stopped."""

    def __init__(self, cmdline=TUNNEL, ppid=None, conns=None, created=None, deny=False):
        self._cmdline, self._ppid = cmdline, gone_pid() if ppid is None else ppid
        self._conns = listening(14100, 14101) if conns is None else conns
        self._created, self.deny, self.stopped = created or time.time(), deny, False

    def cmdline(self):
        if self.deny:
            raise psutil.AccessDenied(1)
        return self._cmdline

    def ppid(self):
        return self._ppid

    def create_time(self):
        return self._created

    def net_connections(self, kind="tcp"):
        if self.deny:
            raise psutil.AccessDenied(1)
        return self._conns

    def send_signal(self, sig):
        self.stopped = True

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return 0


def holder(proc, pid=49072, name="ssh"):
    return {"pid": pid, "ppid": proc.ppid(), "name": name, "started": "", "created": proc.create_time(), "cwd": "x",
            "yours": False, "proc": proc}


# --- which ssh is an orphaned, idle tunnel -------------------------------------------

@pytest.mark.parametrize("argv, forward_only", [
    (TUNNEL, True),
    (["ssh", "-fNT", "-L", "5432:db:5432", "host"], True),
    (["ssh.exe", "-NL", "5432:db:5432", "host"], True),
    (["ssh", "host", "tail", "-f", "/var/log/x"], False),
    (["ssh", "-L", "5432:db:5432", "host"], False),        # a shell on the far side: someone's session
    (["ssh", "-o", "N", "host"], False),
    (["ssh", "-LN:db:1", "host"], False),                 # N inside -L's value
])
def test_forward_only_is_ssh_with_N(grove_mod, argv, forward_only):
    assert grove_mod.ssh_forward_only(argv) is forward_only


def test_an_orphaned_idle_tunnel_is_stopped_by_its_ports(grove_mod):
    assert grove_mod.orphan_tunnel(holder(FakeProc())) == [14100, 14101]


def test_a_tunnel_with_a_live_parent_is_left(grove_mod):
    me = psutil.Process()
    assert grove_mod.orphan_tunnel(holder(FakeProc(ppid=me.pid))) == []  # this pytest: alive, started before it


def test_a_parent_pid_taken_by_a_later_process_counts_as_gone(grove_mod):
    me = psutil.Process()
    old = FakeProc(ppid=me.pid, created=me.create_time() - 3600)  # started before its "parent": that pid was reused
    assert grove_mod.orphan_tunnel(holder(old)) == [14100, 14101]


def test_a_tunnel_handed_to_init_is_an_orphan(grove_mod):
    assert grove_mod.orphan_tunnel(holder(FakeProc(ppid=1))) == [14100, 14101]


def test_a_tunnel_with_a_client_connected_is_left(grove_mod):
    busy = FakeProc(conns=listening(14100, 14101) + [connected(14101)])
    assert grove_mod.orphan_tunnel(holder(busy)) == []


def test_its_own_session_to_the_host_does_not_count_as_a_client(grove_mod):
    out = Conn(Addr("10.0.0.5", 50999), Addr("10.0.0.9", 22), psutil.CONN_ESTABLISHED)
    assert grove_mod.orphan_tunnel(holder(FakeProc(conns=listening(14100) + [out]))) == [14100]


@pytest.mark.parametrize("h", [
    lambda: holder(FakeProc(cmdline=["ssh", "host"])),          # an interactive ssh, not -N
    lambda: holder(FakeProc(conns=[])),                          # forwards nothing it listens for (-R only): cannot tell
    lambda: holder(FakeProc(deny=True)),                         # cannot read it
    lambda: holder(FakeProc(), name="node"),                     # not ssh at all
    lambda: {**holder(FakeProc()), "yours": True},               # this command's own
])
def test_anything_else_is_left(grove_mod, h):
    assert grove_mod.orphan_tunnel(h()) == []


# --- the reaper ------------------------------------------------------------------------

def test_reaper_stops_only_the_orphan_and_logs_no_remote_host(grove_mod, capsys):
    orphan, live, shell = FakeProc(), FakeProc(ppid=os.getpid()), FakeProc(cmdline=["bash"])
    held = [holder(orphan), holder(live, pid=49073), holder(shell, pid=49074, name="bash")]
    tried = set()
    assert grove_mod.stop_orphan_tunnels(held, tried) is True
    assert orphan.stopped and not live.stopped and not shell.stopped
    out = capsys.readouterr().out
    assert "stopped ssh tunnel (pid 49072), local ports 14100, 14101: its parent is gone and nothing is connected" in out
    assert "example.invalid" not in out and "services" not in out and "49263" not in out
    # Tried once only: still there next poll, it is waited for like any holder.
    assert grove_mod.stop_orphan_tunnels(held, tried) is False


def test_holders_are_named_for_the_log(grove_mod):
    assert grove_mod.holder_text(holder(FakeProc())) == "ssh tunnel (pid 49072)"
    assert grove_mod.holder_text(holder(FakeProc(cmdline=["ssh", "host"]))) == "ssh (pid 49072)"
    assert grove_mod.holder_text(holder(FakeProc(), pid=7, name="claude")) == "claude (pid 7)"


def reap_job(sb, grove_mod, name):
    sb.grove("new-quick", "demo", name)
    wt = sb.dev / "demo" / f"quick-{name}"
    return wt, {"repo": "demo", "base": str(sb.dev / "demo" / "main"), "path": str(wt), "herdr": None, "force": False,
                "head": sb.git("rev-parse", "HEAD", cwd=wt), "branch": f"quick-{name}", "again": "grove remove demo x"}


def test_reaper_stops_an_orphaned_tunnel_and_removes(sb, repo, grove_mod, monkeypatch, capsys):
    wt, job = reap_job(sb, grove_mod, "Tunnel")
    tunnel = FakeProc()
    monkeypatch.setattr(grove_mod, "holders", lambda path: [] if tunnel.stopped else [holder(tunnel)])
    grove_mod.reap(job)
    out = capsys.readouterr().out
    assert tunnel.stopped and not wt.exists()
    assert "stopped ssh tunnel (pid 49072)" in out and "held by" not in out and f"removed {wt}" in out
    assert "quick-Tunnel" not in sb.branches(repo)


def test_reaper_waits_out_a_passing_git_without_naming_it(sb, repo, grove_mod, monkeypatch, capsys):
    wt, job = reap_job(sb, grove_mod, "Status")
    reads = iter([[holder(FakeProc(cmdline=["git", "status"]), pid=7800, name="git")]] * 2)
    monkeypatch.setattr(grove_mod, "holders", lambda path: next(reads, []))
    grove_mod.reap(job)
    out = capsys.readouterr().out
    assert not wt.exists() and "held by" not in out and "git" not in out.replace(f"removed {wt}", "")


def test_reaper_names_a_tunnel_it_leaves(sb, repo, grove_mod, monkeypatch, capsys):
    wt, job = reap_job(sb, grove_mod, "Live")
    live = FakeProc(ppid=os.getpid())
    reads = iter([[holder(live)]] * 3)
    monkeypatch.setattr(grove_mod, "holders", lambda path: next(reads, []))
    grove_mod.reap(job)
    out = capsys.readouterr().out
    assert not live.stopped and "held by ssh tunnel (pid 49072)" in out and not wt.exists()


# --- what grove tui shows ------------------------------------------------------------------

def test_pending_why_is_the_reapers_latest_line(grove_mod, tmp_path):
    log = tmp_path / "demo-quick-X.log"
    log.write_text("--- 2026-11-05 09:00:00 reaper pid 1: remove x once nothing holds it\n"
                   "2026-11-05 09:00:01 held by claude (pid 3)\n"
                   "--- 2026-11-06 10:00:00 reaper pid 2: remove x once nothing holds it\n"
                   "2026-11-06 10:00:01 held by git (pid 7800), ssh tunnel (pid 49072)\n"
                   "2026-11-06 10:00:09 held by ssh tunnel (pid 49072)\n", encoding="utf-8")
    me = psutil.Process()
    job = {"pid": me.pid, "started": me.create_time(), "log": str(log)}
    assert grove_mod.pending_why(job) == "held by ssh tunnel (pid 49072)"
    log.write_text("--- 2026-11-06 10:00:00 reaper pid 2: remove x once nothing holds it\n", encoding="utf-8")
    assert grove_mod.pending_why(job) == ""
    assert "not running" in grove_mod.pending_why({**job, "pid": gone_pid()})


def test_a_pending_row_says_what_it_waits_on():
    row = {"repo": "demo", "folder": "PROJ-9-Feature", "path": Path("PROJ-9-Feature"), "elsewhere": False, "pending": True,
           "pending_why": "held by ssh tunnel (pid 49072)"}
    assert grove_tui.folder_cell(row, True).plain == "  PROJ-9-Feature  removal pending · held by ssh tunnel (pid 49072)"
    assert grove_tui.pending_cell({**row, "pending_why": ""}) == "removal pending"


def test_x_on_a_pending_row_offers_close_holders(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    wt = sb.dev / "demo" / "PROJ-9-Feature"
    monkeypatch.setattr(grove_mod, "pending_job", lambda r, p: {"pid": 1} if Path(p) == wt else None)
    monkeypatch.setattr(grove_mod, "pending_why", lambda job: "held by ssh tunnel (pid 49072)")
    real, gits = grove_mod.trees_git, []
    monkeypatch.setattr(grove_mod, "trees_git", lambda trees: gits.extend(Path(p) for _, p, _ in trees) or real(trees))
    seen = {}

    async def go(app, pilot):
        row = next(r for r in app.board.rows() if r["path"] == wt)
        seen["state"], seen["cell"] = row["state"], grove_tui.folder_cell(row, True).plain
        select(app, "PROJ-9-Feature")
        await pilot.press("x")
        seen["confirm"] = await confirm(app, pilot)

    ran = drive(grove_mod, [go])
    assert seen["state"] == "removing" and seen["cell"].endswith("removal pending · held by ssh tunnel (pid 49072)")
    assert "held by ssh tunnel (pid 49072)" in seen["confirm"] and "--close-holders" in seen["confirm"]
    assert ran.argv == [["remove", "demo", "PROJ-9-Feature", "--close-holders"]]
    assert wt not in gits and gits  # the others' git was read; never the pending one's


def test_x_on_a_pending_row_does_nothing_when_declined(sb, repo, grove_mod, fakes, monkeypatch):
    board_world(sb, repo, fakes)
    wt = sb.dev / "demo" / "PROJ-9-Feature"
    monkeypatch.setattr(grove_mod, "pending_job", lambda r, p: {"pid": 1} if Path(p) == wt else None)
    monkeypatch.setattr(grove_mod, "pending_why", lambda job: "held by claude (pid 7)")

    async def go(app, pilot):
        select(app, "PROJ-9-Feature")
        await pilot.press("x")
        await confirm(app, pilot, yes=False)

    assert drive(grove_mod, [go]).argv == []
