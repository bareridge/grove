"""grove secret: run and get (asked on the phone, and the 1Password form), against a fake bridge on a Unix socket.

The bridge here answers with made-up values (generated per test); no real op, no real
secret. What matters: the value reaches only the command's environment or a 0600 file,
and appears in neither stdout nor stderr of grove, and each refusal has its own exit.
"""
import json
import os
import secrets as rnd
import shutil
import socket
import stat
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from conftest import CHECKOUT

pytestmark = pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or os.name == "nt", reason="the bridge's local socket is a Unix socket")

REF = "op://Grove/item/credential"


class FakeBridge:
    """Answers each request with replies(request) lines; keeps what it was asked."""

    def __init__(self, path, replies):
        self.path, self.replies, self.requests = path, replies, []
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
        self.srv.listen(4)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                req = json.loads(data)
                self.requests.append(req)
                for line in self.replies(req):
                    conn.sendall((json.dumps(line) + "\n").encode())

    def close(self):
        self.srv.close()


@pytest.fixture
def sockdir():
    """A short folder for the socket: a Unix socket's path holds 104 bytes on macOS, and tmp_path there is longer."""
    d = Path(tempfile.mkdtemp(prefix="gs", dir="/tmp"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def bridge(sockdir):
    made = []

    def make(replies):
        b = FakeBridge(sockdir / "s.sock", replies)
        made.append(b)
        return b
    yield make
    for b in made:
        b.close()


@pytest.fixture
def value():
    return "fake-" + rnd.token_hex(12)


def grove_secret(sb, sockdir, *args, ok=None):
    sb.env["GROVE_SECRETS_SOCKET"] = str(sockdir / "s.sock")
    return sb.grove("secret", *args, ok=ok)


def test_run_gives_the_command_the_value_and_prints_none(sb, tmp_path, sockdir, bridge, value):
    b = bridge(lambda q: [{"ok": True, "value": value}])
    out = tmp_path / "seen.txt"
    r = grove_secret(sb, sockdir, "run", "--env", f"TOKEN={REF}", "--reason", "deploy", "--",
                     sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['TOKEN'])")
    assert r.code == 0, r
    assert out.read_text() == value
    assert value not in r.out and value not in r.err
    assert b.requests[0]["op"] == "read" and b.requests[0]["ref"] == REF and b.requests[0]["reason"] == "deploy"
    assert isinstance(b.requests[0]["pid"], int) and b.requests[0]["cwd"]


def test_run_passes_the_commands_exit_code_and_asks_once_per_ref(sb, tmp_path, sockdir, bridge, value):
    b = bridge(lambda q: [{"ok": True, "value": value}])
    r = grove_secret(sb, sockdir, "run", "--env", f"A={REF}", "--env", "B=op://Grove/other/password", "--",
                     sys.executable, "-c", "import os, sys; sys.exit(7 if os.environ['A'] == os.environ['B'] else 1)")
    assert r.code == 7
    assert [q["ref"] for q in b.requests] == [REF, "op://Grove/other/password"]


@pytest.mark.parametrize("reply,code", [({"ok": False, "error": "Denied."}, 20), ({"ok": False, "error": "Nobody approved it in time."}, 21),
                                         ({"ok": False, "error": "Secrets are switched off on this bridge."}, 23),
                                         ({"ok": False, "error": "1Password couldn't read that: no such item"}, 1)])
def test_each_refusal_has_its_exit_and_the_command_never_runs(sb, tmp_path, sockdir, bridge, reply, code):
    bridge(lambda q: [reply])
    marker = tmp_path / "ran"
    r = grove_secret(sb, sockdir, "run", "--env", f"T={REF}", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert r.code == code, r
    assert not marker.exists()


def test_the_socket_is_found_the_way_the_bridge_finds_it(monkeypatch, tmp_path):
    sys.path.insert(0, str(CHECKOUT))
    import grove_secret
    for k in ("GROVE_SECRETS_SOCKET", "GM_SECRETS_SOCKET", "XDG_RUNTIME_DIR", "GM_SECRETS_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert grove_secret.socket_path() == tmp_path / ".config/grove-bridge/secrets/secrets.sock"
    monkeypatch.setenv("GM_SECRETS_DIR", str(tmp_path / "d"))
    assert grove_secret.socket_path() == tmp_path / "d/secrets.sock"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    assert grove_secret.socket_path() == tmp_path / "run/grove-bridge/secrets.sock"
    monkeypatch.setenv("GM_SECRETS_SOCKET", "/a.sock")
    assert str(grove_secret.socket_path()) == "/a.sock"
    monkeypatch.setenv("GROVE_SECRETS_SOCKET", "/b.sock")
    assert str(grove_secret.socket_path()) == "/b.sock"


def test_bridge_unreachable(sb, tmp_path, sockdir):
    r = grove_secret(sb, sockdir, "run", "--env", f"T={REF}", "--", sys.executable, "-c", "pass")
    assert r.code == 22 and "not reachable" in r.err


def test_bad_arguments_are_refused_before_asking(sb, tmp_path, sockdir, bridge):
    b = bridge(lambda q: [{"ok": True, "value": "x"}])
    assert grove_secret(sb, sockdir, "run", "--env", "T=op://bad", "--", "true").code == 1
    assert grove_secret(sb, sockdir, "run", "--env", f"1BAD={REF}", "--", "true").code == 1
    assert grove_secret(sb, sockdir, "run", "--", "true").code == 1
    assert grove_secret(sb, sockdir, "run", "--env", f"T={REF}").code == 1
    assert b.requests == []


def test_get_writes_a_0600_file_and_prints_nothing_of_it(sb, tmp_path, sockdir, bridge, value):
    bridge(lambda q: [{"ok": True, "value": value}])
    dest = tmp_path / "key.pem"
    r = grove_secret(sb, sockdir, "get", REF, "--to-file", str(dest))
    assert r.code == 0, r
    assert dest.read_text() == value
    assert stat.S_IMODE(dest.stat().st_mode) == 0o600
    assert value not in r.out and value not in r.err


def test_get_refuses_stdout_an_existing_file_and_a_terminal(sb, tmp_path, sockdir, bridge, value):
    b = bridge(lambda q: [{"ok": True, "value": value}])
    for args in ([REF], [REF, "--to-file", "-"], [REF, "--to-file", "/dev/stdout"]):
        r = grove_secret(sb, sockdir, "get", *args)
        assert r.code == 1 and value not in r.out + r.err
    dest = tmp_path / "there"
    dest.write_text("old")
    assert grove_secret(sb, sockdir, "get", REF, "--to-file", str(dest)).code == 1
    assert dest.read_text() == "old"
    assert grove_secret(sb, sockdir, "get", REF, "--to-file", str(dest), "--force").code == 0
    assert dest.read_text() == value and stat.S_IMODE(dest.stat().st_mode) == 0o600
    assert len(b.requests) == 1  # every refusal came before asking


def test_a_denied_get_leaves_no_file(sb, tmp_path, sockdir, bridge):
    bridge(lambda q: [{"ok": False, "error": "Denied."}])
    dest = tmp_path / "key"
    assert grove_secret(sb, sockdir, "get", REF, "--to-file", str(dest)).code == 20
    assert not dest.exists()


def test_a_too_long_socket_path_is_said_so(sb, tmp_path):
    sb.env["GROVE_SECRETS_SOCKET"] = str(tmp_path / ("d" * 120) / "s.sock")
    r = sb.grove("secret", "run", "--env", f"T={REF}", "--", sys.executable, "-c", "pass", ok=None)
    assert r.code == 22 and "too long" in r.err and "GROVE_SECRETS_SOCKET" in r.err


# --- the secret typed on the phone: sealed to the process that asked ---

def fake_phone(value):
    """What the phone does: seals the value to the request's public key from the ask. Returns replies(request)."""
    sys.path.insert(0, str(CHECKOUT))
    import base64

    import grove_secret

    def replies(q):
        assert q["op"] == "ask"
        return [{"ok": True, "ciphertext": base64.b64encode(grove_secret.seal(value, base64.b64decode(q["pubkey"]), "req-1", "non-1")).decode(), "request": "req-1", "nonce": "non-1"}]
    return replies


def test_ask_sends_a_public_key_and_decrypts_the_phones_answer(sb, tmp_path, sockdir, bridge, value):
    b = bridge(fake_phone(value))
    out = tmp_path / "seen.txt"
    r = grove_secret(sb, sockdir, "run", "--env", "TOKEN=the deploy token", "--reason", "deploy", "--",
                     sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['TOKEN'])")
    assert r.code == 0, r
    assert out.read_text() == value
    assert value not in r.out and value not in r.err
    q = b.requests[0]
    assert q["op"] == "ask" and q["name"] == "TOKEN" and q["label"] == "the deploy token" and q["reason"] == "deploy"
    assert isinstance(q["pid"], int) and q["cwd"] and "ref" not in q
    import base64
    assert len(base64.b64decode(q["pubkey"])) == 32
    assert "the request's key fingerprint is" in r.err


def test_the_fingerprint_printed_is_the_keys_and_each_ask_has_its_own_key(sb, tmp_path, sockdir, bridge, value):
    sys.path.insert(0, str(CHECKOUT))
    import base64

    import grove_secret as gs
    b = bridge(fake_phone(value))
    r = grove_secret(sb, sockdir, "run", "--env", "A", "--env", "B", "--", sys.executable, "-c", "pass")
    assert r.code == 0, r
    keys = [base64.b64decode(q["pubkey"]) for q in b.requests]
    assert len(keys) == 2 and keys[0] != keys[1]
    for k in keys:
        fp = gs.fingerprint(k)
        assert len(fp.split('-')) == 4 and all(len(g) == 4 for g in fp.split('-')) and fp == fp.upper()
        assert fp in r.err


def test_an_answer_sealed_to_another_key_is_refused_and_nothing_runs(sb, tmp_path, sockdir, bridge, value):
    sys.path.insert(0, str(CHECKOUT))
    import base64

    import grove_secret as gs
    other = gs._crypto()[2].generate()
    other_pub = other.public_key().public_bytes(gs._crypto()[1].Encoding.Raw, gs._crypto()[1].PublicFormat.Raw)
    bridge(lambda q: [{"ok": True, "ciphertext": base64.b64encode(gs.seal(value, other_pub, "req-1", "non-1")).decode(), "request": "req-1", "nonce": "non-1"}])
    marker = tmp_path / "ran"
    r = grove_secret(sb, sockdir, "run", "--env", "T", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert r.code == 1 and "not sealed to this request's key" in r.err
    assert not marker.exists() and value not in r.out + r.err


@pytest.mark.parametrize("reply", [{"ok": True}, {"ok": True, "ciphertext": "not base64!"}, {"ok": True, "ciphertext": "AAAA"}])
def test_a_missing_or_garbled_ciphertext_is_refused(sb, tmp_path, sockdir, bridge, reply):
    bridge(lambda q: [reply])
    r = grove_secret(sb, sockdir, "run", "--env", "T", "--", "true")
    assert r.code == 1 and "Traceback" not in r.err


def test_a_flipped_bit_in_the_ciphertext_is_refused(sb, tmp_path, sockdir, bridge, value):
    import base64
    good = fake_phone(value)

    def tampered(q):
        raw = bytearray(base64.b64decode(good(q)[0]["ciphertext"]))
        raw[-1] ^= 1
        return [{"ok": True, "ciphertext": base64.b64encode(bytes(raw)).decode(), "request": "req-1", "nonce": "non-1"}]
    bridge(tampered)
    r = grove_secret(sb, sockdir, "run", "--env", "T", "--", "true")
    assert r.code == 1 and value not in r.out + r.err


@pytest.mark.parametrize("error,code", [("Denied by the phone.", 20), ("Nobody approved it in time.", 21), ("Secrets are switched off on this bridge.", 23),
                                         ("The signature did not match a paired device.", 1), ("That request was already answered.", 1)])
def test_ask_refusals_have_their_exits_and_nothing_runs(sb, tmp_path, sockdir, bridge, error, code):
    bridge(lambda q: [{"ok": False, "error": error}])
    marker = tmp_path / "ran"
    r = grove_secret(sb, sockdir, "run", "--env", "T", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert r.code == code, r
    assert not marker.exists()


def test_get_asks_for_a_name_and_writes_a_0600_file(sb, tmp_path, sockdir, bridge, value):
    bridge(fake_phone(value))
    dest = tmp_path / "key.pem"
    r = grove_secret(sb, sockdir, "get", "KEY=the signing key", "--to-file", str(dest))
    assert r.code == 0, r
    assert dest.read_text() == value and stat.S_IMODE(dest.stat().st_mode) == 0o600
    assert value not in r.out + r.err


def test_a_denied_ask_get_leaves_no_file(sb, tmp_path, sockdir, bridge):
    bridge(lambda q: [{"ok": False, "error": "Denied."}])
    dest = tmp_path / "key"
    assert grove_secret(sb, sockdir, "get", "KEY", "--to-file", str(dest)).code == 20
    assert not dest.exists()


def test_bad_names_and_labels_are_refused_before_asking(sb, tmp_path, sockdir, bridge):
    b = bridge(lambda q: [{"ok": False, "error": "x"}])
    assert grove_secret(sb, sockdir, "run", "--env", "1BAD", "--", "true").code == 1
    assert grove_secret(sb, sockdir, "run", "--env", "A", "--env", "A=again", "--", "true").code == 1
    assert grove_secret(sb, sockdir, "run", "--env", "A=" + "x" * 101, "--", "true").code == 1
    assert grove_secret(sb, sockdir, "get", "not a name", "--to-file", str(tmp_path / "f")).code == 1
    assert b.requests == []


def test_ask_and_op_can_be_mixed_in_one_run(sb, tmp_path, sockdir, bridge, value):
    phone = fake_phone(value)
    b = bridge(lambda q: phone(q) if q["op"] == "ask" else [{"ok": True, "value": "fake-op"}])
    out = tmp_path / "seen.txt"
    r = grove_secret(sb, sockdir, "run", "--env", "A", "--env", f"B={REF}", "--", sys.executable, "-c",
                     f"import os; open({str(out)!r}, 'w').write(os.environ['A'] + ',' + os.environ['B'])")
    assert r.code == 0, r
    assert out.read_text() == f"{value},fake-op" and [q["op"] for q in b.requests] == ["ask", "read"]


def test_an_answer_without_its_request_id_is_refused(sb, tmp_path, sockdir, bridge, value):
    good = fake_phone(value)
    bridge(lambda q: [{k: v for k, v in good(q)[0].items() if k != "nonce"}])
    r = grove_secret(sb, sockdir, "run", "--env", "T", "--", "true")
    assert r.code == 1 and "no request id" in r.err


def test_an_answer_for_another_fingerprint_is_refused(sb, tmp_path, sockdir, bridge, value):
    good = fake_phone(value)
    bridge(lambda q: [{**good(q)[0], "fingerprint": "0000-0000-0000-0000"}])
    r = grove_secret(sb, sockdir, "run", "--env", "T", "--", "true")
    assert r.code == 1 and "another key" in r.err


def test_the_seal_binds_the_request_id_and_nonce():
    sys.path.insert(0, str(CHECKOUT))
    import grove_secret as gs
    hashes, ser, X, _, _, _ = gs._crypto()
    k = X.generate()
    pub = k.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)
    blob = gs.seal("v", pub, "r1", "n1")
    assert gs.unseal(blob, k, pub, "r1", "n1") == "v"
    for bad in (("r2", "n1"), ("r1", "n2")):
        with pytest.raises(gs.SecretError):
            gs.unseal(blob, k, pub, *bad)


def test_the_op_form_behaves_as_before_and_needs_no_cryptography(sb, tmp_path, sockdir, bridge, value):
    """The 1Password form must not need the new dependency, nor change its checks or its wait."""
    sys.path.insert(0, str(CHECKOUT))
    import grove_secret as gs
    assert gs.WAIT_LIMIT == 150.0
    b = bridge(lambda q: [{"ok": True, "value": value}])
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "cryptography.py").write_text("raise ImportError('blocked for this test')\n")
    sb.env["PYTHONPATH"] = str(shim) + os.pathsep + sb.env.get("PYTHONPATH", "")
    out = tmp_path / "seen.txt"
    r = grove_secret(sb, sockdir, "run", "--env", f"TOKEN={REF}", "--", sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['TOKEN'])")
    assert r.code == 0, r
    assert out.read_text() == value and b.requests[0]["op"] == "read"
    # a typed-input ask without the package says so, and exits 1
    r = grove_secret(sb, sockdir, "run", "--env", "TOKEN", "--", "true")
    assert r.code == 1 and "cryptography package is missing" in r.err


@pytest.mark.parametrize("bad", ["op:/x", "op:x", "http://x", "Grove/item/field://", "op://only/two"])
def test_anything_reference_shaped_is_still_checked_as_one(sb, tmp_path, sockdir, bridge, bad):
    b = bridge(lambda q: [{"ok": True, "value": "x"}])
    assert grove_secret(sb, sockdir, "run", "--env", f"T={bad}", "--", "true").code == 1
    assert b.requests == []
