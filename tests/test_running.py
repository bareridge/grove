"""While grove task / grove serve runs, ~/.grove/running says so (with the ports
it listens on); grove task lists it, grove tui shows it, and grove stop ends it.
Outside herdr (the sandbox drops HERDR_*) grove stop ends its processes."""
import json
import os
import subprocess
import sys
import time

from test_board import grove_mod  # noqa: F401 (fixture)

# A task that listens on a free port, says which, and waits to be stopped.
LISTEN = ("import socket, sys, time\n"
          "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\n"
          "print('PORT', s.getsockname()[1], flush=True)\n"
          "time.sleep(600)\n")


def start_task(sb, repo, name: str) -> tuple[subprocess.Popen, int]:
    (sb.tool / "tasks" / "demo").mkdir(parents=True, exist_ok=True)
    (sb.tool / "tasks" / "demo" / f"{name}.py").write_text(LISTEN, encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(sb.tool / "grove.py"), "task", name], cwd=repo, env=sb.env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    port = None
    deadline = time.time() + 30
    while time.time() < deadline and port is None:
        line = proc.stdout.readline()
        if line.startswith("PORT "):
            port = int(line.split()[1])
    assert port, "the task never said its port"
    running = sb.home / ".grove" / "running"
    while time.time() < deadline and not list(running.glob("*.json")):
        time.sleep(0.1)
    assert list(running.glob("*.json")), "no running record"
    return proc, port


def test_a_running_task_is_listed_with_its_port_and_grove_stop_ends_it(sb, repo):
    proc, port = start_task(sb, repo, "listen")
    try:
        rec = json.loads(next((sb.home / ".grove" / "running").glob("*.json")).read_text(encoding="utf-8"))
        assert rec["repo"] == "demo" and rec["task"] == "listen" and rec["pane"] is None
        assert os.path.realpath(rec["checkout"]) == os.path.realpath(repo)

        deadline = time.time() + 15
        while True:  # the port shows once the listener is up
            r = sb.grove("task", cwd=repo)
            if f":{port}" in r.out or time.time() > deadline:
                break
            time.sleep(0.3)
        assert "running: listen" in r.out and f":{port}" in r.out, r

        r = sb.grove("stop", cwd=repo)
        assert "Stopped listen" in r.out and "not in a herdr pane" in r.out, r
        proc.wait(15)
        assert not list((sb.home / ".grove" / "running").glob("*.json"))
        assert "running:" not in sb.grove("task", cwd=repo).out
    finally:
        if proc.poll() is None:
            proc.kill()


def test_stop_by_name_and_task(sb, repo):
    proc, _ = start_task(sb, repo, "listen")
    try:
        assert "Nothing grove started" in sb.grove("stop", "demo", "main", "--task", "other", ok=False).err
        sb.grove("stop", "demo", "main", "--task", "listen")
        proc.wait(15)
    finally:
        if proc.poll() is None:
            proc.kill()


def test_nothing_running_and_a_stale_record_is_ignored(sb, repo):
    assert "Nothing grove started is running" in sb.grove("stop", ok=False, cwd=repo).err
    running = sb.home / ".grove" / "running"
    running.mkdir(parents=True)
    # A grove that was killed: its pid is gone (or reused, by a process started later).
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (running / "demo--main--serve--1.json").write_text(json.dumps(
        {"repo": "demo", "checkout": str(repo), "task": "serve", "pid": dead.pid, "created": 1.0, "child": dead.pid,
         "started": 1.0, "pane": None}), encoding="utf-8")
    assert "running:" not in sb.grove("task", cwd=repo).out
    assert "Nothing grove started is running" in sb.grove("stop", ok=False, cwd=repo).err


def test_probe_tells_a_web_server_from_other_listeners_and_a_closed_port(grove_mod):
    import http.server
    import socket
    import threading

    class Quiet(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=web.serve_forever, daemon=True).start()

    def listener(answer: bytes | None):
        """A port that answers a connection with these bytes and closes, or (None) says nothing."""
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen()

        def serve():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                if answer is not None:
                    c.sendall(answer)
                    c.close()
                else:
                    held.append(c)
        held = []
        threading.Thread(target=serve, daemon=True).start()
        return s

    banner = listener(b"SSH-2.0-OpenSSH_9.6\r\n")  # a server that speaks first, not HTTP
    silent = listener(None)                          # one that never answers
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    closed_port = closed.getsockname()[1]
    closed.close()                                   # nothing listens there now
    try:
        web_port = web.server_address[1]
        assert grove_mod.probe_web(web_port) == "http"
        assert grove_mod.probe_web(banner.getsockname()[1]) is None
        assert grove_mod.probe_web(closed_port) is None
        assert grove_mod.probe_web(silent.getsockname()[1], timeout=0.2) == ""

        assert grove_mod.web_url(1, web_port) == f"http://localhost:{web_port}/"
        assert grove_mod.web_url(1, closed_port) is None
        assert grove_mod.web_urls({"child": 1, "ports": [web_port, closed_port]}) == {web_port: f"http://localhost:{web_port}/"}

        # Kept per pid and port: the web server gone, pid 1's answer stands; pid 2's is asked afresh.
        web.shutdown()
        web.server_close()
        assert grove_mod.web_url(1, web_port) == f"http://localhost:{web_port}/"
        assert grove_mod.web_url(2, web_port) is None

        # No answer in time is asked again, WEB_TRIES times, then taken as not a web server.
        quiet = silent.getsockname()[1]
        asked = []
        real = grove_mod.probe_web
        grove_mod.probe_web = lambda port, timeout=0.2: asked.append(port) or real(port, timeout)
        for _ in range(grove_mod.WEB_TRIES + 2):
            assert grove_mod.web_url(1, quiet) is None
        assert len(asked) == grove_mod.WEB_TRIES
    finally:
        banner.close()
        silent.close()


def test_probe_finds_an_https_server(grove_mod, tmp_path):
    import http.server
    import shutil
    import ssl
    import threading

    import pytest
    if not shutil.which("openssl"):
        pytest.skip("no openssl to make a certificate")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost", "-days", "1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)

    class Quiet(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        assert grove_mod.probe_web(port, timeout=2) == "https"
    finally:
        server.shutdown()
        server.server_close()
