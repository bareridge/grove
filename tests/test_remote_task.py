"""grove task --on <machine>: a repo's task run on a linked machine, through its
bridge (task.run): the pushed commit's checkout there, the output streamed back,
the files the task's sidecar names copied into main's data folder.

The far side is test_peers' FakeBridge (a real WebSocket server on loopback that
answers from data), and, for `grove remote-task`, the real grove run in a
sandbox: nothing reaches another machine.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from conftest import CHECKOUT
from test_peers import FakeBridge

sys.path.insert(0, str(CHECKOUT))
import grove_peers as gp  # noqa: E402

MARK = "\x1e"
SHA = "0123456789abcdef0123456789abcdef01234567"

# A task that says what it was given, makes a file, and fails when asked.
BUILD = ("import os, sys\n"
         "print('building', sys.argv[1:], os.path.basename(os.getcwd()))\n"
         "print('warning on stderr', file=sys.stderr)\n"
         "os.makedirs('out', exist_ok=True)\n"
         "open('out/Image', 'w').write('kernel ' + ' '.join(sys.argv[1:]))\n"
         "open('built-before', 'a').write('x')\n"
         "sys.exit(3 if 'fail' in sys.argv else 0)\n")


def say(text: str) -> dict:
    return {"t": "task.out", "text": text}


def file_of(path: str, data: bytes, offset: int = 0, last: bool = True) -> dict:
    return {"t": "task.file", "path": path, "offset": offset, "size": len(data), "data": base64.b64encode(data).decode(), "last": last}


def end(ok: bool = True, **kw) -> dict:
    return {"t": "task.end", "ok": ok, **kw}


def peer_of(bridge) -> gp.Peer:
    return gp.Peer(name="Lab", url=bridge.url)


def run_on(task, dest, **fields):
    """gp.run_task against a fake bridge answering with task(msg): (result or exception, output text, the bridge)."""
    text: list[str] = []

    async def go():
        bridge = await FakeBridge(task=task).start()
        try:
            try:
                r = await gp.run_task(peer_of(bridge), {"repo": "app", "commit": SHA, "name": "build", **fields}, text.append, dest)
            except gp.Refused as e:
                r = e
            return r, bridge
        finally:
            await bridge.stop()
    r, bridge = asyncio.run(go())
    return r, "".join(text), bridge


# --- the link: streaming, copy-back, failure, disconnect --------------------------------

def test_the_output_streams_and_the_files_come_back(tmp_path):
    r, out, bridge = run_on(lambda m: [say("CC a.o\n"), say("CC b"), say(".o\n"), file_of("out/Image", b"hel", 0, False),
                                       file_of("out/Image", b"lo", 3, True), file_of("out/dtb/x.dtb", b"dt"), end(code=0)],
                            tmp_path, args=["-j8"], outputs=["out/Image", "out/dtb/x.dtb"], branch="GH-1-X")
    assert out == "CC a.o\nCC b.o\n"
    assert r.ok and r.code == 0 and sorted(r.files) == ["out/Image", "out/dtb/x.dtb"]
    assert (tmp_path / "out/Image").read_bytes() == b"hello" and (tmp_path / "out/dtb/x.dtb").read_bytes() == b"dt"
    assert not list(tmp_path.rglob("*.grove-part"))
    sent = bridge.sent("task.run")[0]
    assert sent["grove"] == "local" and sent["commit"] == SHA and sent["args"] == ["-j8"] and sent["outputs"] == ["out/Image", "out/dtb/x.dtb"]


def test_a_failed_task_copies_nothing_and_says_why(tmp_path):
    r, out, _ = run_on(lambda m: [say("boom\n"), file_of("out/Image", b"half", 0, False), end(False, code=2, message="the task exited 2")], tmp_path,
                       outputs=["out/Image"])
    assert out == "boom\n" and not r.ok and r.code == 2 and r.message == "the task exited 2" and r.files == []
    assert list(tmp_path.rglob("*")) == [] or not any(p.is_file() for p in tmp_path.rglob("*"))


def test_a_task_that_misses_an_output_is_not_ok(tmp_path):
    r, _, _ = run_on(lambda m: [end(False, code=0, missing=["out/Image"], message="The task did not make: out/Image")], tmp_path)
    assert not r.ok and r.missing == ["out/Image"]


def test_a_lost_connection_stops_the_run_and_keeps_no_half_file(tmp_path):
    r, out, _ = run_on(lambda m: [say("CC a.o\n"), file_of("out/Image", b"half", 0, False), "close"], tmp_path)
    assert isinstance(r, gp.Refused) and "stopped" in str(r) and "nothing was copied back" in str(r)
    assert out == "CC a.o\n" and not any(p.is_file() for p in tmp_path.rglob("*"))


def test_a_bridge_without_tasks_is_too_old(tmp_path):
    r, _, _ = run_on(None, tmp_path)  # it answers "unknown message task.run"
    assert isinstance(r, gp.Refused) and "too old to run tasks" in str(r)


def test_a_file_outside_the_checkout_is_refused(tmp_path):
    for bad in ("../x", "/etc/x", "a\\b", "c:x"):
        r, _, _ = run_on(lambda m, bad=bad: [file_of(bad, b"x"), end()], tmp_path / "d")
        assert isinstance(r, gp.Refused) and "refused" in str(r), bad
    assert not (tmp_path / "x").exists() and not (tmp_path / "d" / "x").exists()


def test_a_machine_that_is_away_is_said(tmp_path):
    async def go():
        with pytest.raises(gp.Refused, match="offline"):
            await gp.run_task(gp.Peer(name="Gone", url="ws://127.0.0.1:9/ws"), {"repo": "app"}, print, tmp_path)
    asyncio.run(go())


# --- grove remote-task: what the bridge runs on the far machine --------------------------

def frames(out: str) -> tuple[str, list[dict], dict]:
    """(the task's own output, the files' frames, the end frame) of remote-task's stdout."""
    text, files, last = [], [], {}
    for line in out.split("\n"):  # not splitlines: the mark is a line boundary to it
        line += "\n"
        if line.startswith(MARK + "grove-file "):
            files.append(json.loads(line[len(MARK + "grove-file "):]))
        elif line.startswith(MARK + "grove-end "):
            last = json.loads(line[len(MARK + "grove-end "):])
        else:
            text.append(line)
    return "".join(text), files, last


@pytest.fixture
def far(sb, repo):
    """A repo with a build task (and its sidecar) as the far machine has it."""
    (sb.tool / "tasks" / "demo").mkdir(parents=True)
    (sb.tool / "tasks" / "demo" / "build.py").write_text(BUILD, encoding="utf-8")
    return sb.git("rev-parse", "HEAD", cwd=repo)


def test_remote_task_runs_in_a_checkout_of_the_commit_and_sends_the_files(sb, far):
    r = sb.grove("remote-task", "--output=out/Image", "--branch=GH-1-Kernel", "demo", far, "build", "--", "-j8")
    text, files, last = frames(r.out)
    assert "building ['-j8'] build-GH-1-Kernel" in text and "warning on stderr" in text
    assert last == {"code": 0, "missing": []}
    assert b"".join(base64.b64decode(f["data"]) for f in files) == b"kernel -j8"
    assert [f["path"] for f in files] == ["out/Image"] and files[-1]["last"] is True and files[-1]["size"] == 10
    wt = sb.dev / "demo" / "build-GH-1-Kernel"
    assert (wt / ".git").exists() and sb.git("rev-parse", "HEAD", cwd=wt) == far
    assert sb.git("branch", "--show-current", cwd=wt) == ""  # detached: the branch is the other machine's

    # The next run reuses it, so what the build left behind is still there (an incremental build).
    sb.grove("remote-task", "--branch=GH-1-Kernel", "demo", far, "build")
    assert (wt / "built-before").read_text() == "xx"


def test_a_big_file_comes_in_pieces_in_order(sb, far):
    (sb.tool / "tasks" / "demo" / "big.py").write_text("open('big.bin', 'wb').write(bytes(range(256)) * 2000)\n", encoding="utf-8")
    _, files, last = frames(sb.grove("remote-task", "--output=big.bin", "demo", far, "big").out)
    assert len(files) == 3 and [f["offset"] for f in files] == [0, 192 * 1024, 384 * 1024] and [f["last"] for f in files] == [False, False, True]
    assert b"".join(base64.b64decode(f["data"]) for f in files) == bytes(range(256)) * 2000 and last["code"] == 0


def test_a_failing_task_sends_no_files(sb, far):
    r = sb.grove("remote-task", "--output=out/Image", "demo", far, "build", "fail")
    _, files, last = frames(r.out)
    assert files == [] and last == {"code": 3, "missing": []}


def test_an_output_the_task_did_not_make_is_missing(sb, far):
    _, files, last = frames(sb.grove("remote-task", "--output=out/Image", "--output=nope.bin", "demo", far, "build").out)
    assert [f["path"] for f in files] == ["out/Image"] and last == {"code": 0, "missing": ["nope.bin"]}


def test_remote_task_refuses_what_it_should_not_run(sb, far):
    assert "not on origin" in sb.grove("remote-task", "demo", "f" * 40, "build", ok=False).err
    assert "not a path inside the checkout" in sb.grove("remote-task", "--output=../x", "demo", far, "build", ok=False).err
    assert "has no task 'nope'" in sb.grove("remote-task", "demo", far, "nope", ok=False).err
    assert "no base clone" in sb.grove("remote-task", "gone", far, "build", ok=False).err
    assert "40-character" in sb.grove("remote-task", "demo", "abc", "build", ok=False).err


# --- grove task --on ---------------------------------------------------------------------

class Lab:
    """A fake bridge in its own thread (grove runs as a subprocess and connects to it)."""

    def __init__(self, task):
        self.task, self.box = task, {}
        self.ready, self.stop_ = threading.Event(), threading.Event()

    def __enter__(self):
        def serve():
            async def go():
                bridge = await FakeBridge(task=self.task).start()
                self.box["url"], self.box["bridge"] = bridge.url, bridge
                self.ready.set()
                while not self.stop_.is_set():
                    await asyncio.sleep(0.05)
                await bridge.stop()
            asyncio.run(go())
        self.thread = threading.Thread(target=serve)
        self.thread.start()
        assert self.ready.wait(10)
        return self

    def __exit__(self, *exc):
        self.stop_.set()
        self.thread.join()

    @property
    def sent(self):
        return self.box["bridge"].sent("task.run")


@pytest.fixture
def change(sb, repo):
    """A pushed quick change with a build task, whose sidecar names out/Image."""
    (sb.tool / "tasks" / "demo").mkdir(parents=True)
    (sb.tool / "tasks" / "demo" / "build.py").write_text(BUILD, encoding="utf-8")
    (sb.tool / "tasks" / "demo" / "build.json").write_text(json.dumps({"outputs": ["out/Image"]}), encoding="utf-8")
    sb.grove("new-quick", "demo", "Kernel")
    wt = sb.dev / "demo" / "quick-Kernel"
    sb.commit(wt, {"a.txt": "a\n"}, "a change")
    sb.git("push", "-q", "-u", "origin", "quick-Kernel", cwd=wt)
    return wt


def link(sb, lab) -> None:
    peers = sb.root / "peers.json"
    peers.write_text(json.dumps({"peers": [{"name": "Lab", "url": lab.box["url"]}]}), encoding="utf-8")
    sb.env["GROVE_PEERS"] = str(peers)


def test_task_on_runs_it_there_and_copies_the_outputs_into_main(sb, change):
    with Lab(lambda m: [say("CC a.o\n"), file_of("out/Image", b"kernel -j8"), end(code=0)]) as lab:
        link(sb, lab)
        r = sb.grove("task", "--on", "lab", "build", "-j8", cwd=change)
    assert "CC a.o" in r.out and "build ran on Lab; copied back" in r.out
    sent = lab.sent[0]
    assert sent["repo"] == "demo" and sent["name"] == "build" and sent["args"] == ["-j8"] and sent["outputs"] == ["out/Image"]
    assert sent["commit"] == sb.git("rev-parse", "HEAD", cwd=change) and sent["branch"] == "quick-Kernel"
    # Data lives once: in main's data folder, not in the worktree.
    assert (sb.dev / "demo" / "main" / "data" / "remote" / "quick-Kernel" / "out" / "Image").read_bytes() == b"kernel -j8"
    assert not (change / "out").exists()


def test_task_on_exits_non_zero_when_the_task_failed(sb, change):
    with Lab(lambda m: [say("boom\n"), end(False, code=3, message="the task exited 3")]) as lab:
        link(sb, lab)
        r = sb.grove("task", "--on", "Lab", "build", ok=False, cwd=change)
    assert "build on Lab did not succeed: the task exited 3" in r.err
    assert not (sb.dev / "demo" / "main" / "data").exists()


def test_task_on_refuses_before_sending_anything(sb, change):
    with Lab(lambda m: [end()]) as lab:
        link(sb, lab)
        assert 'No linked machine is called "Nope"' in sb.grove("task", "--on", "Nope", "build", ok=False, cwd=change).err
        assert "has no task 'zip'" in sb.grove("task", "--on", "Lab", "zip", ok=False, cwd=change).err
        (change / "dirty.txt").write_text("x")
        assert "uncommitted changes" in sb.grove("task", "--on", "Lab", "build", ok=False, cwd=change).err
        (change / "dirty.txt").unlink()
        sb.commit(change, {"b.txt": "b\n"}, "not pushed")
        assert "is not on origin" in sb.grove("task", "--on", "Lab", "build", ok=False, cwd=change).err
    assert lab.sent == []


def test_a_sidecar_that_names_a_path_outside_is_refused(sb, change):
    (sb.tool / "tasks" / "demo" / "build.json").write_text(json.dumps({"outputs": ["../x"]}), encoding="utf-8")
    with Lab(lambda m: [end()]) as lab:
        link(sb, lab)
        assert "relative, no" in sb.grove("task", "--on", "Lab", "build", ok=False, cwd=change).err
    assert lab.sent == []


def test_task_without_on_is_as_it_was(sb, change):
    # The args, --on among them, still go to the task when --on is not before its name.
    r = sb.grove("task", "build", "--on", "x", cwd=change)
    assert "building ['--on', 'x']" in r.out
    assert (change / "out" / "Image").read_text() == "kernel --on x"


# --- review fixes -------------------------------------------------------------------------

posix = pytest.mark.skipif(os.name == "nt", reason="process groups and flock")


def start_remote_task(sb, *args) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, str(sb.tool / "grove.py"), "remote-task", *args], cwd=sb.root, env=sb.env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def wait_for(path, seconds=30):
    deadline = time.time() + seconds
    while not path.exists():
        assert time.time() < deadline, f"{path} never appeared"
        time.sleep(0.05)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


# A task that starts a child of its own (as a shell script running make does) and waits.
HANG = ("import os, subprocess, sys, time\n"
        "kid = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
        "open(os.environ['GROVE_BASE'] + '/../hang.pids', 'w').write(f'{os.getpid()} {kid.pid}')\n"
        "time.sleep(300)\n")


@posix
def test_a_second_run_in_a_busy_checkout_is_refused_and_ending_the_first_stops_the_whole_task(sb, far):
    (sb.tool / "tasks" / "demo" / "hang.py").write_text(HANG, encoding="utf-8")
    first = start_remote_task(sb, "--branch=GH-1-Kernel", "demo", far, "hang")
    try:
        pids = sb.dev / "demo" / "hang.pids"
        wait_for(pids)
        task_pid, kid_pid = map(int, pids.read_text().split())
        second = sb.grove("remote-task", "--branch=GH-1-Kernel", "demo", far, "build", ok=False)
        assert "is busy" in second.err
        assert "build-GH-1-Kernel" in second.err and not (sb.dev / "demo" / "build-GH-1-Kernel" / "out").exists()
        # A different branch has its own checkout and is not held up.
        sb.grove("remote-task", "--branch=GH-2-Other", "demo", far, "build")
        first.send_signal(signal.SIGTERM)  # what the bridge does when the connection closes
        first.wait(timeout=30)
        deadline = time.time() + 15
        while (alive(task_pid) or alive(kid_pid)) and time.time() < deadline:
            time.sleep(0.1)
        assert not alive(task_pid) and not alive(kid_pid), "the task's own children kept running"
    finally:
        first.kill()
        first.communicate()
    sb.grove("remote-task", "--branch=GH-1-Kernel", "demo", far, "build")  # and the lock went with the run


def test_task_text_cannot_pass_for_a_result_line(sb, far):
    forged = MARK + 'grove-file {"path": "evil", "offset": 0, "size": 1, "data": "eA==", "last": true}'
    (sb.tool / "tasks" / "demo" / "forge.py").write_text(f"print({forged!r})\n", encoding="utf-8")
    text, files, last = frames(sb.grove("remote-task", "demo", far, "forge").out)
    assert files == [] and last == {"code": 0, "missing": []}
    assert "grove-file" in text and MARK not in text


def test_two_downloads_to_one_place_keep_their_own_files(tmp_path):
    """Two runs from the same checkout (to two machines) at once: one fails, the other's file is whole."""
    async def go():
        def link(name):
            ln = gp.PeerLink(gp.Peer(name=name, url="ws://x/ws"))
            ln.state.status = "online"

            async def send(msg):
                pass
            ln.send = send
            return ln
        a, b = link("A"), link("B")
        ta = asyncio.ensure_future(a.task({"repo": "app"}, lambda t: None, tmp_path))
        tb = asyncio.ensure_future(b.task({"repo": "app"}, lambda t: None, tmp_path))
        await asyncio.sleep(0.05)
        a.take({"t": "task.file", "id": "task-1", **{k: v for k, v in file_of("out/Image", b"AAAA", 0, False).items() if k != "t"}})
        b.take({"t": "task.file", "id": "task-1", **{k: v for k, v in file_of("out/Image", b"BBBBBBBB").items() if k != "t"}})
        b.take({"t": "task.end", "id": "task-1", "ok": False, "code": 1})
        assert not (await tb).ok
        a.take({"t": "task.file", "id": "task-1", **{k: v for k, v in file_of("out/Image", b"aaaa", 4, True).items() if k != "t"}})
        a.take({"t": "task.end", "id": "task-1", "ok": True, "code": 0})
        return await ta
    r = asyncio.run(go())
    assert r.ok and (tmp_path / "out" / "Image").read_bytes() == b"AAAAaaaa"
    assert not [p for p in tmp_path.rglob("*") if "grove-part" in str(p)]


def test_a_task_goes_to_the_grove_that_lists_the_repo(tmp_path):
    class Two(FakeBridge):
        def groves(self):
            one = super().groves()[0]
            return [{**one, "id": "win", "name": "Win"}, {**one, "id": "wsl", "name": "WSL"}]

        def repos_listed(self):
            return [{"grove": "wsl", "name": "app"}, {"grove": "win", "name": "other"}]

    async def go():
        bridge = await Two(task=lambda m: [end(code=0)]).start()
        try:
            r = await gp.run_task(peer_of(bridge), {"repo": "app", "commit": SHA, "name": "build"}, print, tmp_path)
            assert r.ok and bridge.sent("task.run")[0]["grove"] == "wsl"
            with pytest.raises(gp.Refused, match="none of Lab's groves lists the repo nope"):
                await gp.run_task(peer_of(bridge), {"repo": "nope", "commit": SHA, "name": "build"}, print, tmp_path)
        finally:
            await bridge.stop()
    asyncio.run(go())


def test_a_commit_only_on_another_remote_is_not_on_origin(sb, change):
    other = sb.root / "other.git"
    sb.git("init", "-q", "--bare", str(other), cwd=sb.root)
    sb.git("remote", "add", "other", str(other), cwd=change)
    sb.commit(change, {"c.txt": "c\n"}, "pushed to the wrong place")
    sb.git("push", "-q", "other", "quick-Kernel", cwd=change)
    sb.git("fetch", "-q", "other", cwd=change)
    with Lab(lambda m: [end()]) as lab:
        link(sb, lab)
        assert "is not on origin" in sb.grove("task", "--on", "Lab", "build", ok=False, cwd=change).err
    assert lab.sent == []
