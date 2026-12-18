"""grove device (GH-51): a test machine one agent at a time holds. Opt-in: with no device added
nothing is shown and nothing changes; the lease lapses with its holder's process or its time."""
from __future__ import annotations

from pathlib import Path
import json
import subprocess
import sys
import time

import pytest

from conftest import CHECKOUT

sys.path.insert(0, str(CHECKOUT))
import grove_device as gd  # noqa: E402


@pytest.fixture
def holder(sb):
    """A process standing for the holding agent: it lives until the test ends."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    yield p
    p.kill()
    p.wait()


def take(sb, pid: int, *args: str, **kw):
    sb.env["GROVE_DEVICE_PID"] = str(pid)
    return sb.grove("device", "take", *args, **kw)


def test_nothing_without_a_device(sb):
    assert "No device is added" in sb.grove("device", "list").out
    assert "device" not in sb.grove("board").out
    assert not (sb.home / ".grove" / "devices").exists()


def test_add_list_remove(sb):
    sb.grove("device", "add", "bench")
    sb.grove("device", "add", "bench", ok=False)
    sb.grove("device", "add", "bad name", ok=False)
    assert sb.grove("device", "list").out.strip() == "bench: free"
    sb.grove("device", "remove", "bench")
    sb.grove("device", "remove", "bench", ok=False)
    assert "No device" in sb.grove("device", "list").out


def test_take_holds_and_a_second_taker_is_refused(sb, holder):
    sb.grove("device", "add", "bench")
    take(sb, holder.pid, "bench", "--for", "10m")
    other = take(sb, 1, "bench", "--no-wait", ok=None)
    assert other.code == 24 and "held by" in other.err
    assert "held by" in sb.grove("device", "list").out
    sb.env["GROVE_DEVICE_PID"] = str(holder.pid)
    sb.grove("device", "release", "bench")
    take(sb, 1, "bench", "--no-wait", ok=None)


def test_the_holder_renews_and_only_it_releases(sb, holder):
    sb.grove("device", "add", "bench")
    take(sb, holder.pid, "bench", "--for", "1m")
    take(sb, holder.pid, "bench", "--for", "2h")
    left = json.loads(sb.grove("board", "--json", "--local").out)["devices"][0]["left"]
    assert left > 3600
    sb.env["GROVE_DEVICE_PID"] = "1"
    sb.grove("device", "release", "bench", ok=False)


def test_the_lease_lapses_when_its_process_ends(sb):
    sb.grove("device", "add", "bench")
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    take(sb, p.pid, "bench")  # the holder is already gone: the next taker is not kept out
    assert take(sb, 1, "bench", "--no-wait", ok=None).code == 0


def test_the_lease_lapses_with_its_time(sb, holder):
    sb.grove("device", "add", "bench")
    take(sb, holder.pid, "bench", "--for", "1s")
    time.sleep(1.5)
    assert take(sb, 1, "bench", "--no-wait", ok=None).code == 0


def test_a_waiting_taker_gets_it_when_it_is_released(sb, holder):
    sb.grove("device", "add", "bench")
    take(sb, holder.pid, "bench")
    env = {**sb.env, "GROVE_DEVICE_PID": "1", "GROVE_DEVICE_POLL": "0.2"}
    waiter = subprocess.Popen([sys.executable, str(sb.tool / "grove.py"), "device", "take", "bench"], env=env,
                              stdout=subprocess.PIPE, text=True)
    time.sleep(1)
    assert waiter.poll() is None  # still waiting
    sb.env["GROVE_DEVICE_PID"] = str(holder.pid)
    sb.grove("device", "release", "bench")
    assert waiter.wait(20) == 0


def test_status_fields_on_the_board(sb):
    cmd = f'{sys.executable} -c "print(\'watchdog: 42s\')"'
    sb.grove("device", "add", "bench", "--status", cmd)
    assert "bench: free, watchdog 42s" in sb.grove("device", "list").out
    assert "device bench: free, watchdog 42s" in sb.grove("board").out
    doc = json.loads(sb.grove("board", "--json").out)
    assert doc["devices"][0]["name"] == "bench" and doc["devices"][0]["status"] == {"watchdog": "42s"}
    local = json.loads(sb.grove("board", "--json", "--local").out)
    assert local["devices"][0]["status"] == {}  # --local runs nothing


def test_a_failing_status_command_never_stops_the_list(sb):
    sb.grove("device", "add", "bench", "--status", f"{sys.executable} -c \"raise SystemExit(3)\"")
    assert "error: exit 3" in sb.grove("device", "list").out


def test_board_json_has_no_devices_key_without_one(sb):
    assert "devices" not in json.loads(sb.grove("board", "--json", "--local").out)


def test_durations():
    assert gd.parse_duration("30m") == 1800 and gd.parse_duration("2h") == 7200 and gd.parse_duration("90s") == 90
    for bad in ("", "0m", "x", "99d"):
        with pytest.raises(gd.DeviceError):
            gd.parse_duration(bad)


# --- review fixes: races, remove, pid reuse, status children ---------------------

@pytest.fixture
def g_mod(sb):
    class G:  # what grove_device asks of grove: where state lives
        STATE_DIR = sb.home / ".grove"
        PACK_HOME = sb.tool
    return G


def test_concurrent_takers_one_wins(g_mod):
    import threading
    procs = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) for _ in range(8)]
    try:
        results, barrier = [], threading.Barrier(len(procs))

        def go(p):
            barrier.wait()
            results.append(gd.try_take(g_mod, "bench", 600, p.pid, f"/tree/{p.pid}"))
        threads = [threading.Thread(target=go, args=(p,)) for p in procs]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert results.count(None) == 1
    finally:
        for p in procs:
            p.kill()
            p.wait()


def test_a_reader_never_sees_half_a_lease(g_mod, holder):
    import threading
    stop, seen = threading.Event(), []

    def look():
        while not stop.is_set():
            f = gd.lease_file(g_mod, "bench")
            if f.exists():
                try:
                    seen.append(gd.grove_fs.read_text(f))  # the same retry the real readers have
                except FileNotFoundError:
                    pass
    t = threading.Thread(target=look)
    t.start()
    for i in range(500):  # many rounds: on Windows the race is a matter of timing
        gd.try_take(g_mod, "bench", 600 + i, holder.pid, "/tree")
    stop.set()
    t.join()
    assert seen and all(json.loads(x)["pid"] == holder.pid for x in seen)


def test_remove_refuses_a_held_device(sb, holder):
    sb.grove("device", "add", "bench")
    take(sb, holder.pid, "bench")
    r = sb.grove("device", "remove", "bench", ok=False)
    assert "held by" in r.text
    assert "bench" in sb.grove("device", "list").out
    sb.env["GROVE_DEVICE_PID"] = str(holder.pid)
    sb.grove("device", "release", "bench")
    sb.grove("device", "remove", "bench")


def test_concurrent_adds_all_land(sb):
    ps = [subprocess.Popen([sys.executable, str(sb.tool / "grove.py"), "device", "add", f"d{i}"], env=sb.env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) for i in range(6)]
    outs = [p.communicate(timeout=120)[1] for p in ps]  # a failure then says why it failed
    assert [p.returncode for p in ps] == [0] * 6, outs
    assert len(sb.grove("device", "list").out.strip().splitlines()) == 6


def test_a_reused_pid_is_not_the_holder(g_mod, holder):
    psutil = pytest.importorskip("psutil")
    gd.try_take(g_mod, "bench", 600, holder.pid, "/tree")
    f = gd.lease_file(g_mod, "bench")
    lease = json.loads(f.read_text(encoding="utf-8"))
    assert lease["started"] == pytest.approx(psutil.Process(holder.pid).create_time())
    lease["started"] -= 3600  # the pid is alive, but it began long before: not the process that took it
    f.write_text(json.dumps(lease), encoding="utf-8")
    assert gd.read_lease(g_mod, "bench") is None


def test_a_timed_out_status_command_leaves_no_child(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("process groups are POSIX")
    monkeypatch.setattr(gd, "STATUS_TIMEOUT", 1.0)
    pidfile = tmp_path / "child.pid"
    cmd = f"{sys.executable} -c \"import os,time; open(r'{pidfile}','w').write(str(os.getpid())); time.sleep(60)\" & wait"
    assert gd.read_status({"name": "x", "status": cmd}) == {"status": "no answer"}
    pid = int(pidfile.read_text())
    time.sleep(0.5)
    assert not gd.alive(pid)


def test_a_sharing_violation_is_retried_then_reported(tmp_path, monkeypatch):
    import grove_fs
    calls = []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "sharing violation")
    monkeypatch.setattr(grove_fs.os, "replace", flaky)
    monkeypatch.setattr(grove_fs, "WAIT", 0)
    grove_fs.replace("a", "b")
    assert len(calls) == 3

    def always(a, b):
        raise PermissionError(13, "sharing violation")
    monkeypatch.setattr(grove_fs.os, "replace", always)
    with pytest.raises(PermissionError):
        grove_fs.replace("a", "b")


def test_a_denied_read_is_retried_then_reported(tmp_path, monkeypatch):
    import grove_fs
    f = tmp_path / "x.lease"
    f.write_text("{}", encoding="utf-8")
    real, calls = Path.read_text, []

    def flaky(self, *a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "sharing violation")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", flaky)
    monkeypatch.setattr(grove_fs, "WAIT", 0)
    assert grove_fs.read_text(f) == "{}"
    assert len(calls) == 3

    def always(self, *a, **k):
        raise PermissionError(13, "sharing violation")
    monkeypatch.setattr(Path, "read_text", always)
    with pytest.raises(PermissionError):
        grove_fs.read_text(f)


def test_read_lease_survives_a_denied_read(g_mod, holder, monkeypatch):
    gd.try_take(g_mod, "bench", 600, holder.pid, "/tree")
    real, calls = Path.read_text, []

    def flaky(self, *a, **k):
        if self.suffix == ".lease":
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(13, "sharing violation")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", flaky)
    assert gd.read_lease(g_mod, "bench")["pid"] == holder.pid
    assert len(calls) == 3


def _lock_mkdir_fails(monkeypatch, tmp_path, failures):
    """The lock's mkdir raises PermissionError `failures` times (None: always), then works; the clock and sleep are fake."""
    real, calls, now = Path.mkdir, [], [1000.0]

    def mkdir(self, *a, **k):
        if self.name.endswith(".lock"):
            calls.append(1)
            if failures is None or len(calls) <= failures:
                raise PermissionError(13, "Access is denied")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "mkdir", mkdir)
    monkeypatch.setattr(gd.time, "time", lambda: now[0])
    monkeypatch.setattr(gd.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    return calls


def test_windows_refusing_the_lock_for_a_moment_is_waited_out(tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "WINDOWS", True)
    calls = _lock_mkdir_fails(monkeypatch, tmp_path, 3)
    with gd.locked(tmp_path / "devices.json"):
        pass
    assert len(calls) == 4


def test_windows_refusing_the_lock_for_good_reports_the_permission_error(tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "WINDOWS", True)
    _lock_mkdir_fails(monkeypatch, tmp_path, None)
    with pytest.raises(PermissionError):
        with gd.locked(tmp_path / "devices.json", wait=1.0):
            pass


def test_a_permission_error_off_windows_surfaces_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "WINDOWS", False)
    calls = _lock_mkdir_fails(monkeypatch, tmp_path, None)
    with pytest.raises(PermissionError):
        with gd.locked(tmp_path / "devices.json"):
            pass
    assert len(calls) == 1
