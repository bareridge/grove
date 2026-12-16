"""grove device (GH-51): a test machine one agent at a time holds. Opt-in: with no device added
nothing is shown and nothing changes; the lease lapses with its holder's process or its time."""
from __future__ import annotations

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
