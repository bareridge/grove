"""grove notify where Python has no Unix sockets (Windows): the bridge's loopback listener, forced here with
GM_LOOPBACK=on. A fake listener speaks the handshake of bridge/peer.ts listenLoopback. What matters: the client
proves the bridge knows the token before it sends a word, never sends the token, and a missing, old, stale,
silent or squatted bridge is a plain error (exit 22 with --strict), never a hang or a leak."""
import hashlib
import hmac
import json
import os
import socket
import threading
import time

import grove_notify
import pytest

TOKEN = "ab" * 32


def mac(token, *parts):
    return hmac.new(token.encode(), "\n".join(parts).encode(), hashlib.sha256).hexdigest()


class Loopback:
    """A loopback listener: `token` is what it signs with, `hold` makes it silent."""

    def __init__(self, token=TOKEN, hold=False, answer=None, signing="good"):
        self.token, self.hold, self.seen, self.sns = token, hold, [], set()
        self.answer, self.signing = answer or (lambda req: {"ok": True, "id": "msg:1", "devices": 1}), signing
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                self.seen.append(data.decode())
                if self.hold:
                    time.sleep(3)
                    continue
                m = json.loads(data)
                if m.get("op") == "hello":
                    sn = os.urandom(8).hex()
                    self.sns.add(sn)
                    out = {"ok": True, "sn": sn, "proof": mac(self.token, "server", m["cn"], sn)}
                elif m.get("sn") in self.sns and hmac.compare_digest(m["mac"], mac(self.token, "client", m["sn"], m["req"])):
                    out = self.answer(json.loads(m["req"]))
                    if m.get("sign") and self.signing != "none":
                        lines = out if isinstance(out, list) else [out]
                        sent = []
                        for x in lines:
                            rep = json.dumps(x)
                            sig = mac(self.token if self.signing == "good" else "ee" * 32, "reply", m["sn"], rep)
                            sent.append(json.dumps({"rep": rep, "mac": sig}))
                        conn.sendall(("\n".join(sent) + "\n").encode())
                        continue
                    out = out[-1] if isinstance(out, list) else out
                else:
                    out = {"ok": False, "error": "Not authorized"}
                conn.sendall((json.dumps(out) + "\n").encode())

    def close(self):
        self.srv.close()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GM_LOOPBACK", "on")
    sock = tmp_path / "notify.sock"
    monkeypatch.setenv("GROVE_NOTIFY_SOCKET", str(sock))
    return sock


def publish(sock, bridge, token=TOKEN):
    (sock.parent / (sock.name + ".tcp")).write_text(json.dumps({"port": bridge.port, "token": token}))


def test_a_message_goes_through_the_handshake_and_the_token_is_never_sent(home):
    b = Loopback()
    publish(home, b)
    try:
        assert grove_notify.send({"op": "notify", "title": "t"})["id"] == "msg:1"
    finally:
        b.close()
    assert len(b.seen) == 2 and "hello" in b.seen[0]
    assert all(TOKEN not in s for s in b.seen)
    assert json.loads(json.loads(b.seen[1])["req"])["title"] == "t"


def test_a_listener_that_cannot_sign_gets_nothing(home):
    b = Loopback(token="cd" * 32)  # a squatter: it does not know the token
    publish(home, b)
    try:
        with pytest.raises(grove_notify.NotifyError, match="not prove") as e:
            grove_notify.send({"op": "notify", "title": "secret title"})
    finally:
        b.close()
    assert e.value.code == grove_notify.EXIT_UNREACHABLE
    assert len(b.seen) == 1 and "secret title" not in b.seen[0]  # only the hello


def test_no_file_is_an_old_or_stopped_bridge_said_plainly(home):
    with pytest.raises(grove_notify.NotifyError, match="restart") as e:
        grove_notify.send({"op": "notify", "title": "t"})
    assert e.value.code == grove_notify.EXIT_UNREACHABLE


def test_a_stale_file_and_a_garbled_one_are_plain_errors(home):
    b = Loopback()
    publish(home, b)
    b.close()  # its port now refuses
    with pytest.raises(grove_notify.NotifyError, match="not reachable"):
        grove_notify.send({"op": "notify", "title": "t"})
    (home.parent / "notify.sock.tcp").write_text("{nope")
    with pytest.raises(grove_notify.NotifyError, match="restart"):
        grove_notify.send({"op": "notify", "title": "t"})


def test_a_silent_listener_times_out(home):
    b = Loopback(hold=True)
    publish(home, b)
    try:
        t = time.monotonic()
        with pytest.raises(grove_notify.NotifyError) as e:
            grove_notify.send({"op": "notify", "title": "t"}, wait=0.5)
    finally:
        b.close()
    assert time.monotonic() - t < 2.5 and e.value.code == grove_notify.EXIT_UNREACHABLE


def test_the_hint_names_notify_only_where_it_can_connect(home, monkeypatch):
    import grove as g  # noqa: PLC0415
    monkeypatch.delattr(socket, "AF_UNIX", raising=False)  # as on Windows
    assert g.notify_hint() == ""
    b = Loopback()
    publish(home, b)
    try:
        hint = g.notify_hint()
        assert "grove notify" in hint and "grove approve" not in hint  # approve goes over the secrets listener: not here yet
        monkeypatch.setenv("GROVE_SECRETS_SOCKET", str(home.parent / "secrets.sock"))
        assert g.secrets_hint() == ""
        (home.parent / "secrets.sock.tcp").write_text("")
        assert "grove secret run" in g.secrets_hint() and "grove approve" in g.notify_hint()
    finally:
        b.close()


# ---- grove secret and grove approve over the same listener ----

VALUE = "hunter2-not-a-real-secret"


@pytest.fixture
def secrets_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GM_LOOPBACK", "on")
    sock = tmp_path / "secrets.sock"
    monkeypatch.setenv("GROVE_SECRETS_SOCKET", str(sock))
    return sock


def test_a_secret_read_is_signed_both_ways_and_never_on_the_wire_before_the_bridge_proved_itself(secrets_home):
    import grove_secret  # noqa: PLC0415
    b = Loopback(answer=lambda req: {"ok": True, "value": VALUE})
    publish(secrets_home, b)
    try:
        assert grove_secret.request("op://Grove/item/field", "why") == VALUE
    finally:
        b.close()
    assert "hello" in b.seen[0] and TOKEN not in "".join(b.seen) and VALUE not in "".join(b.seen)
    assert json.loads(b.seen[1])["sign"] is True


def test_an_unsigned_or_wrongly_signed_answer_is_never_believed(secrets_home):
    import grove_secret  # noqa: PLC0415
    for signing in ("none", "bad"):
        b = Loopback(answer=lambda req: {"ok": True, "value": VALUE}, signing=signing)
        publish(secrets_home, b)
        try:
            with pytest.raises(grove_secret.SecretError) as e:
                grove_secret.request("op://Grove/item/field")
        finally:
            b.close()
        # a bridge that does not sign (an older one) is a plain error too, never an unsigned value or approval
        assert VALUE not in str(e.value) and e.value.code == grove_secret.EXIT_UNREACHABLE and "not signed" in str(e.value)


def test_an_approval_over_the_listener_and_a_listener_that_cannot_sign_gets_nothing(secrets_home):
    import grove_secret  # noqa: PLC0415
    b = Loopback(answer=lambda req: {"ok": True, "approved": True, "device": "pixel"})
    publish(secrets_home, b)
    try:
        assert grove_secret.approve("do a thing", "the command") == "pixel"
    finally:
        b.close()
    squatter = Loopback(token="cd" * 32)
    publish(secrets_home, squatter)
    try:
        with pytest.raises(grove_secret.SecretError, match="not prove"):
            grove_secret.approve("do a thing", "rm -rf secret-detail")
    finally:
        squatter.close()
    assert len(squatter.seen) == 1 and "secret-detail" not in squatter.seen[0]


def test_no_secrets_file_says_to_restart_the_bridge(secrets_home):
    import grove_secret  # noqa: PLC0415
    with pytest.raises(grove_secret.SecretError, match="restart") as e:
        grove_secret.request("op://Grove/item/field")
    assert e.value.code == grove_secret.EXIT_UNREACHABLE


def test_with_no_unix_sockets_and_the_loopback_off_both_say_so_and_exit_22(secrets_home, monkeypatch):
    import grove_secret  # noqa: PLC0415
    monkeypatch.delattr(socket, "AF_UNIX", raising=False)
    monkeypatch.setenv("GM_LOOPBACK", "off")
    with pytest.raises(grove_secret.SecretError, match="GM_LOOPBACK is off") as e:
        grove_secret.request("op://Grove/item/field")
    assert e.value.code == grove_secret.EXIT_UNREACHABLE
    with pytest.raises(grove_notify.NotifyError, match="GM_LOOPBACK is off") as n:
        grove_notify.send({"op": "notify", "title": "t"})
    assert n.value.code == grove_notify.EXIT_UNREACHABLE


def test_a_big_signed_answer_comes_through(secrets_home):
    import grove_secret  # noqa: PLC0415
    big = "x" * (3 * 1024 * 1024)  # a file as a secret may be 5 MiB sealed, so base64 of that
    b = Loopback(answer=lambda req: {"ok": True, "value": big})
    publish(secrets_home, b)
    try:
        assert grove_secret.request("op://Grove/item/field") == big
    finally:
        b.close()
