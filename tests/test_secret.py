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


# --- the Grove vault (V4): opt-in, and nothing differs where there is none ---

@pytest.fixture
def vault(tmp_path):
    """A vault folder with its names index, as the bridge keeps it."""
    d = tmp_path / "vault"
    d.mkdir()
    return d


def remember(d, *names):
    (d / "names.json").write_text(json.dumps(list(names)))


def grove_vault(sb, sockdir, vault_dir, *args, ok=None):
    sb.env["GROVE_VAULT_DIR"] = str(vault_dir)
    return grove_secret(sb, sockdir, *args, ok=ok)


def test_without_a_vault_index_nothing_differs_and_no_vault_op_is_sent(sb, tmp_path, sockdir, bridge, value):
    b = bridge(fake_phone(value))
    r = grove_vault(sb, sockdir, tmp_path / "none", "run", "--env", "TOKEN", "--", sys.executable, "-c", "pass")
    assert r.code == 0, r
    assert [q["op"] for q in b.requests] == ["ask"]
    assert "vault" not in r.err.lower()


def test_a_remembered_name_is_read_from_the_vault_not_asked(sb, tmp_path, sockdir, bridge, vault, value):
    remember(vault, "TOKEN")
    b = bridge(lambda q: [{"ok": True, "value": value}])
    out = tmp_path / "seen.txt"
    r = grove_vault(sb, sockdir, vault, "run", "--env", "TOKEN=the token", "--reason", "deploy", "--",
                    sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['TOKEN'])")
    assert r.code == 0, r
    assert out.read_text() == value and value not in r.out + r.err
    q = b.requests[0]
    assert q["op"] == "vault-read" and q["name"] == "TOKEN" and q["reason"] == "deploy" and len(b.requests) == 1


def test_a_name_not_remembered_is_still_asked_and_no_stored_forces_it(sb, tmp_path, sockdir, bridge, vault, value):
    remember(vault, "OTHER", "TOKEN")
    b = bridge(fake_phone(value))
    assert grove_vault(sb, sockdir, vault, "run", "--env", "NEW", "--", sys.executable, "-c", "pass").code == 0
    assert grove_vault(sb, sockdir, vault, "run", "--no-stored", "--env", "TOKEN", "--", sys.executable, "-c", "pass").code == 0
    assert [q["op"] for q in b.requests] == ["ask", "ask"]


@pytest.mark.parametrize("error,code", [("Denied.", 20), ("Nobody approved it in time.", 21)])
def test_a_refused_vault_read_is_final_and_does_not_ask_again(sb, tmp_path, sockdir, bridge, vault, error, code):
    remember(vault, "TOKEN")
    b = bridge(lambda q: [{"ok": False, "error": error}])
    marker = tmp_path / "ran"
    r = grove_vault(sb, sockdir, vault, "run", "--env", "TOKEN", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert r.code == code and not marker.exists()
    assert [q["op"] for q in b.requests] == ["vault-read"]


def test_a_failing_vault_falls_back_to_typed_input_with_one_line(sb, tmp_path, sockdir, bridge, vault, value):
    remember(vault, "TOKEN")
    phone = fake_phone(value)
    b = bridge(lambda q: [{"ok": False, "error": "The vault didn't start."}] if q["op"] == "vault-read" else phone(q))
    out = tmp_path / "seen.txt"
    r = grove_vault(sb, sockdir, vault, "run", "--env", "TOKEN", "--", sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['TOKEN'])")
    assert r.code == 0, r
    assert out.read_text() == value
    assert [q["op"] for q in b.requests] == ["vault-read", "ask"]
    assert "Asking for it to be typed instead" in r.err


def test_a_bridge_without_the_vault_falls_back_too(sb, tmp_path, sockdir, bridge, vault, value):
    remember(vault, "TOKEN")
    phone = fake_phone(value)
    bridge(lambda q: [{"ok": False, "error": 'op is "ask", "read" or "pair".'}] if q["op"] == "vault-read" else phone(q))
    assert grove_vault(sb, sockdir, vault, "run", "--env", "TOKEN", "--", sys.executable, "-c", "pass").code == 0


def test_get_reads_a_remembered_name_into_a_0600_file(sb, tmp_path, sockdir, bridge, vault, value):
    remember(vault, "KEY")
    bridge(lambda q: [{"ok": True, "value": value}])
    dest = tmp_path / "key"
    r = grove_vault(sb, sockdir, vault, "get", "KEY", "--to-file", str(dest))
    assert r.code == 0 and dest.read_text() == value and stat.S_IMODE(dest.stat().st_mode) == 0o600
    assert value not in r.out + r.err


def test_a_damaged_index_is_ignored(sb, tmp_path, sockdir, bridge, vault, value):
    (vault / "names.json").write_text("{not json")
    b = bridge(fake_phone(value))
    assert grove_vault(sb, sockdir, vault, "run", "--env", "TOKEN", "--", sys.executable, "-c", "pass").code == 0
    assert [q["op"] for q in b.requests] == ["ask"]


def test_the_vault_folder_is_found_the_way_the_bridge_finds_it(monkeypatch, tmp_path):
    sys.path.insert(0, str(CHECKOUT))
    import grove_secret as gs
    for k in ("GROVE_VAULT_DIR", "GM_VAULT_DIR", "HOME", "USERPROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "win"))  # a Windows profile: no HOME
    assert gs.vault_dir() == tmp_path / "win" / ".local" / "share" / "grove-bridge" / "vault"
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    assert gs.vault_dir() == tmp_path / "h" / ".local" / "share" / "grove-bridge" / "vault"
    monkeypatch.setenv("GM_VAULT_DIR", "/v")
    assert str(gs.vault_dir()) == "/v"
    monkeypatch.setenv("GROVE_VAULT_DIR", "/w")
    assert str(gs.vault_dir()) == "/w"


def test_list_prints_names_only_and_says_so_when_there_is_no_vault(sb, tmp_path, vault):
    sb.env["GROVE_VAULT_DIR"] = str(vault)
    remember(vault, "B_TOKEN", "A_TOKEN", "bad name")
    r = sb.grove("secret", "list")
    assert r.code == 0 and r.out.split() == ["A_TOKEN", "B_TOKEN"]
    sb.env["GROVE_VAULT_DIR"] = str(tmp_path / "none")
    r = sb.grove("secret", "list")
    assert r.code == 0 and r.out == "" and "No Grove vault" in r.err


def test_forget_asks_the_bridge_and_a_bridge_without_it_says_where(sb, tmp_path, sockdir, bridge):
    b = bridge(lambda q: [{"ok": True}])
    r = grove_secret(sb, sockdir, "forget", "TOKEN")
    assert r.code == 0 and b.requests[0]["op"] == "vault-forget" and b.requests[0]["name"] == "TOKEN"
    b.replies = lambda q: [{"ok": False, "error": 'op is "ask", "read" or "pair".'}]
    r = grove_secret(sb, sockdir, "forget", "TOKEN")
    assert r.code == 1 and "forget it in the app" in r.err
    assert grove_secret(sb, sockdir, "forget", "1bad").code == 1


FAKE_OP = '''#!{py}
import json, os, sys
log = os.environ["FAKE_OP_LOG"]
if sys.argv[1:3] == ["item", "get"]:
    sys.exit(0 if os.environ.get("FAKE_OP_EXISTS") else 1)
if sys.argv[1:3] == ["item", "create"]:
    body = sys.stdin.read()
    open(log, "w").write(json.dumps({{"argv": sys.argv[1:], "stdin": json.loads(body)}}))
    if os.environ.get("FAKE_OP_FAIL"):
        sys.stderr.write("op: denied, key was " + json.loads(body)["fields"][0]["value"])
        sys.exit(1)
    sys.exit(0)
sys.exit(2)
'''


@pytest.fixture
def fake_op(tmp_path, sb):
    op = tmp_path / "fakeop"
    op.write_text(FAKE_OP.format(py=sys.executable))
    op.chmod(0o755)
    sb.env["GROVE_OP"] = str(op)
    sb.env["FAKE_OP_LOG"] = str(tmp_path / "op.log")
    sb.env["GROVE_VAULT_DIR"] = str(tmp_path / "no-vault-here")
    return tmp_path / "op.log"


KEY = "k" * 43 + "="


def test_backup_puts_the_key_into_1password_on_stdin_and_prints_none(sb, tmp_path, sockdir, bridge, fake_op):
    b = bridge(fake_phone(KEY))
    r = grove_secret(sb, sockdir, "backup", "--to-1password")
    assert r.code == 0, r
    assert KEY not in r.out + r.err
    seen = json.loads(fake_op.read_text())
    assert KEY not in json.dumps(seen["argv"]) and seen["stdin"]["fields"][0]["value"] == KEY
    assert seen["argv"] == ["item", "create", "--vault=Private"] and seen["stdin"]["title"] == "Grove vault backup key"
    assert b.requests[0]["op"] == "ask" and b.requests[0]["name"] == "GROVE_VAULT_KEY"


def test_backup_refuses_an_existing_item_the_vault_host_a_missing_op_and_no_flag(sb, tmp_path, sockdir, bridge, fake_op):
    b = bridge(fake_phone(KEY))
    sb.env["FAKE_OP_EXISTS"] = "1"
    r = grove_secret(sb, sockdir, "backup", "--to-1password")
    assert r.code == 1 and "already has" in r.err and not b.requests
    del sb.env["FAKE_OP_EXISTS"]
    host = tmp_path / "host"
    host.mkdir()
    (host / "bao").write_text("x")
    r = grove_vault(sb, sockdir, host, "backup", "--to-1password")
    assert r.code == 1 and "lives on this machine" in r.err and not b.requests
    assert grove_vault(sb, sockdir, host, "backup", "--to-1password", "--allow-vault-host").code == 0
    assert grove_secret(sb, sockdir, "backup").code == 1
    sb.env["GROVE_OP"] = ""
    sb.env["PATH"] = str(tmp_path / "nopath")
    r = grove_secret(sb, sockdir, "backup", "--to-1password")
    assert r.code == 1 and "not installed" in r.err


def test_backup_refuses_what_is_not_a_key_and_never_echoes_the_key_when_op_fails(sb, tmp_path, sockdir, bridge, fake_op):
    b = bridge(fake_phone("not a key!"))
    r = grove_secret(sb, sockdir, "backup", "--to-1password")
    assert r.code == 1 and "not a vault key" in r.err and not fake_op.exists()
    b.replies = fake_phone(KEY)
    sb.env["FAKE_OP_FAIL"] = "1"
    r = grove_secret(sb, sockdir, "backup", "--to-1password")
    assert r.code == 1 and "1Password did not save" in r.err and KEY not in r.out + r.err


def test_the_old_forms_are_untouched_by_the_new_subcommands(sb):
    r = sb.grove("secret", "--help")
    assert r.code == 0 and "run" in r.out and "get" in r.out


# --- the link to type it on a desktop, and registering a passkey there ---

LINK = "https://box.example.ts.net/secret/0b3c1f9e-6a41-4c52-9a5e-1d2f3a4b5c6d"


def with_link(value, url=LINK):
    """A bridge that sends the link first (as it does for an ask with "link": true), then the phone's sealed answer."""
    answer = fake_phone(value)
    return lambda q: ([{"pending": True, "id": "req-1", **({"url": url} if url else {})}] if q.get("link") is True else []) + answer(q)


def test_ask_prints_the_link_and_still_runs_with_the_value(sb, tmp_path, sockdir, bridge, value):
    b = bridge(with_link(value))
    out = tmp_path / "seen.txt"
    r = grove_secret(sb, sockdir, "run", "--env", "TOKEN", "--", sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['TOKEN'])")
    assert r.code == 0, r
    assert out.read_text() == value
    assert b.requests[0]["link"] is True
    assert LINK in r.err and value not in r.out and value not in r.err
    assert "the request's key fingerprint is" in r.err


def test_a_bridge_that_sends_no_link_changes_nothing(sb, tmp_path, sockdir, bridge, value):
    bridge(with_link(value, url=""))  # pending with no address, then the answer
    r = grove_secret(sb, sockdir, "run", "--env", "TOKEN", "--", sys.executable, "-c", "pass")
    assert r.code == 0, r
    assert "/secret/" not in r.err


@pytest.mark.parametrize("url", ["http://box.example.ts.net/secret/0b3c1f9e-6a41-4c52-9a5e-1d2f3a4b5c6d",
                                 "https://box.example.ts.net/secret/x?next=https://evil.example.com",
                                 "https://box.example.ts.net/secret/0b3c1f9e-6a41-4c52-9a5e-1d2f3a4b5c6d\x1b[2J",
                                 "javascript:alert(1)"])
def test_a_link_that_is_not_this_shape_is_never_printed(sb, tmp_path, sockdir, bridge, value, url):
    bridge(with_link(value, url=url))
    r = grove_secret(sb, sockdir, "run", "--env", "TOKEN", "--", sys.executable, "-c", "pass")
    assert r.code == 0, r
    assert "/secret/" not in r.err and "\x1b" not in r.err


def test_a_denial_after_the_link_still_exits_as_before(sb, tmp_path, sockdir, bridge):
    bridge(lambda q: [{"pending": True, "id": "r", "url": LINK}, {"ok": False, "error": "Denied."}])
    marker = tmp_path / "ran"
    r = grove_secret(sb, sockdir, "run", "--env", "TOKEN", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert r.code == 20 and not marker.exists()


def test_pair_browser_prints_the_code_and_the_page(sb, sockdir, bridge):
    b = bridge(lambda q: [{"ok": True, "code": "12345678", "expires": 1, "url": "https://box.example.ts.net/secret/pair"}])
    r = grove_secret(sb, sockdir, "pair-browser")
    assert r.code == 0, r
    assert b.requests[0]["op"] == "pair-browser"
    assert "12345678" in r.out and "https://box.example.ts.net/secret/pair" in r.out


def test_pair_browser_on_an_older_bridge_says_so(sb, sockdir, bridge):
    bridge(lambda q: [{"ok": False, "error": 'op is "ask", "read" or "pair".'}])
    r = grove_secret(sb, sockdir, "pair-browser", ok=None)
    assert r.code == 1 and "older than passkeys" in r.err


def test_passkeys_lists_and_unpair_removes(sb, sockdir, bridge):
    b = bridge(lambda q: [{"ok": True, "passkeys": [{"id": "passkey-ab12", "name": "Desk", "created": 1}]}] if q["op"] == "passkeys" else [{"ok": True}])
    r = grove_secret(sb, sockdir, "passkeys")
    assert r.code == 0 and "passkey-ab12" in r.out and "Desk" in r.out
    r = grove_secret(sb, sockdir, "unpair-browser", "passkey-ab12")
    assert r.code == 0 and b.requests[-1] == {"op": "passkey-remove", "id": "passkey-ab12"}


def test_passkeys_marks_only_the_ones_that_use_the_vault(sb, sockdir, bridge):
    bridge(lambda q: [{"ok": True, "passkeys": [{"id": "passkey-ab12", "name": "Desk", "created": 1, "vault": True}, {"id": "passkey-cd34", "name": "Laptop", "created": 2}]}])
    r = grove_secret(sb, sockdir, "passkeys")
    assert r.code == 0
    assert r.out.splitlines() == ["passkey-ab12\tDesk\tvault", "passkey-cd34\tLaptop"]


# --- grove approve: a yes before a risky step --------------------------------------------------

def test_approve_asks_with_what_detail_and_timeout_and_exits_0_on_a_yes(sb, sockdir, bridge):
    b = bridge(lambda q: [{"ok": True, "approved": True, "device": "pixel", "request": "r1"}])
    r = grove_secret_approve(sb, sockdir, "boot a test kernel", "--detail", "bench board", "--reason", "stage 1", "--timeout", "2m")
    assert r.code == 0, r
    assert "Approved by pixel: boot a test kernel" in r.out
    q = b.requests[0]
    assert q["op"] == "approve" and q["what"] == "boot a test kernel" and q["detail"] == "bench board" and q["reason"] == "stage 1"
    assert q["timeoutMs"] == 120000 and isinstance(q["pid"], int) and q["cwd"]


@pytest.mark.parametrize("reply,code", [({"ok": False, "error": "Denied."}, 20), ({"ok": False, "error": "Nobody approved it in time."}, 21),
                                         ({"ok": False, "error": "Secrets are switched off on this bridge."}, 23),
                                         ({"ok": False, "error": "No phone is paired to approve on this bridge."}, 1),
                                         ({"ok": True}, 1), ({"ok": True, "approved": False}, 1)])
def test_approve_exits_20_denied_21_expired_and_never_0_without_a_yes(sb, sockdir, bridge, reply, code):
    bridge(lambda q: [reply])
    r = grove_secret_approve(sb, sockdir, "flash firmware")
    assert r.code == code, r
    assert "Approved" not in r.out


def test_approve_prints_the_desktop_link_the_bridge_offers(sb, sockdir, bridge):
    url = "https://box.example.ts.net/secret/" + "0123abcd-0123-4abc-8def-0123456789ab"
    bridge(lambda q: [{"pending": True, "id": "x", "url": url}, {"ok": True, "approved": True, "device": "desk"}])
    r = grove_secret_approve(sb, sockdir, "write device registers")
    assert r.code == 0 and url in r.err


def test_approve_phone_only_requests_phone_and_hides_desktop_link(sockdir, bridge):
    sys.path.insert(0, str(CHECKOUT))
    import grove_secret
    url = "https://box.example.ts.net/secret/" + "0123abcd-0123-4abc-8def-0123456789ab"
    b = bridge(lambda q: [{"pending": True, "id": "x", "url": url}, {"ok": True, "approved": True, "device": "pixel"}])
    said = []
    dev = grove_secret.approve("release v1", "detail", "reason", sock=sockdir / "s.sock", say=said.append, phone_only=True)
    assert dev == "pixel"
    [q] = b.requests
    assert q.get("phoneOnly") is True and "link" not in q
    assert not any(url in line for line in said)


@pytest.mark.parametrize("args", [["  "], ["x", "--timeout", "soon"], ["x", "--timeout", "5s"], ["x", "--timeout", "2h"]])
def test_approve_bad_arguments_are_refused_before_asking(sb, sockdir, bridge, args):
    b = bridge(lambda q: [{"ok": True, "approved": True}])
    r = grove_secret_approve(sb, sockdir, *args)
    assert r.code == 1 and b.requests == []


def test_approve_refuses_text_the_card_could_not_show_whole_before_asking(sb, sockdir, bridge):
    b = bridge(lambda q: [{"ok": True, "approved": True}])
    assert grove_secret_approve(sb, sockdir, "w" * 121).code == 1
    assert grove_secret_approve(sb, sockdir, "x", "--detail", "d" * 601).code == 1
    assert b.requests == []
    assert grove_secret_approve(sb, sockdir, "w" * 120, "--detail", "d" * 600).code == 0


def test_approve_with_no_bridge_is_unreachable(sb, sockdir):
    assert grove_secret_approve(sb, sockdir, "x").code == 22


def grove_secret_approve(sb, sockdir, *args):
    sb.env["GROVE_SECRETS_SOCKET"] = str(sockdir / "s.sock")
    return sb.grove("approve", *args, ok=None)


def test_parse_timeout():
    sys.path.insert(0, str(CHECKOUT))
    import grove_secret
    assert [grove_secret.parse_timeout(t) for t in ("90", "90s", "10m", "1h", " 15 M ")] == [90, 90, 600, 3600, 900]


# --- files as secrets (GH-113): kind "file" beside the ciphertext, up to 5 MiB, exact bytes ---

BINARY = b"-----BEGIN KEY-----\n\x00\x01\x02\xff\xfe\n-----END KEY-----\n"


def file_phone(data, filename="app-key.pem", kind="file"):
    """A phone that sends a file: sealed raw bytes, `kind` and `filename` beside the ciphertext."""
    sys.path.insert(0, str(CHECKOUT))
    import base64

    import grove_secret

    def replies(q):
        assert q["op"] == "ask"
        reply = {"ok": True, "ciphertext": base64.b64encode(grove_secret.seal(data, base64.b64decode(q["pubkey"]), "req-1", "non-1")).decode(), "request": "req-1", "nonce": "non-1"}
        if kind:
            reply.update(kind=kind, filename=filename)
        return [reply]
    return replies


def test_get_to_file_writes_a_binary_file_byte_for_byte(sb, tmp_path, sockdir, bridge):
    b = bridge(file_phone(BINARY))
    dest = tmp_path / "out.bin"
    r = grove_secret(sb, sockdir, "get", "APP_KEY", "--file", "--to-file", str(dest))
    assert r.code == 0, r
    assert dest.read_bytes() == BINARY and stat.S_IMODE(dest.stat().st_mode) == 0o600
    assert b.requests[0]["want"] == "file"
    assert "app-key" not in r.out + r.err and "BEGIN KEY" not in r.out + r.err


def test_a_plain_ask_does_not_say_want(sb, tmp_path, sockdir, bridge, value):
    b = bridge(fake_phone(value))
    assert grove_secret(sb, sockdir, "run", "--env", "TOKEN", "--", sys.executable, "-c", "pass").code == 0
    assert "want" not in b.requests[0]


def test_run_puts_a_text_file_in_the_environment_and_refuses_a_binary_one(sb, tmp_path, sockdir, bridge):
    text = b"line one\nline two\n"
    cur = [file_phone(text)]
    bridge(lambda q: cur[0](q))
    out = tmp_path / "seen"
    r = grove_secret(sb, sockdir, "run", "--env", "APP_KEY", "--file", "--", sys.executable, "-c", f"import os; open({str(out)!r}, 'wb').write(os.environ['APP_KEY'].encode())")
    assert r.code == 0, r
    assert out.read_bytes() == text
    cur[0] = file_phone(BINARY)
    marker = tmp_path / "ran"
    r = grove_secret(sb, sockdir, "run", "--env", "APP_KEY", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert r.code == 1 and "binary file" in r.err and "get APP_KEY --to-file" in r.err
    assert not marker.exists() and "BEGIN KEY" not in r.out + r.err


def test_a_file_over_5_mib_is_refused(sb, tmp_path, sockdir, bridge):
    dest = tmp_path / "big"
    cur = [file_phone(b"x" * (5 * 1024 * 1024))]
    bridge(lambda q: cur[0](q))
    assert grove_secret(sb, sockdir, "get", "BIG", "--file", "--to-file", str(dest)).code == 0
    assert len(dest.read_bytes()) == 5 * 1024 * 1024
    dest2 = tmp_path / "bigger"
    cur[0] = file_phone(b"x" * (5 * 1024 * 1024 + 1))
    r = grove_secret(sb, sockdir, "get", "BIG", "--file", "--to-file", str(dest2))
    assert r.code == 1 and "5 MiB" in r.err and not dest2.exists()


def test_run_puts_a_text_file_in_the_environment_only_up_to_64_kib(sb, tmp_path, sockdir, bridge):
    cur = [file_phone(b"x" * (64 * 1024))]
    bridge(lambda q: cur[0](q))
    out = tmp_path / "seen"
    cmd = ("run", "--env", "APP_KEY", "--file", "--", sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(str(len(os.environ['APP_KEY'])))")
    assert grove_secret(sb, sockdir, *cmd).code == 0 and out.read_text() == str(64 * 1024)
    cur[0] = file_phone(b"x" * (64 * 1024 + 1))
    marker = tmp_path / "ran"
    r = grove_secret(sb, sockdir, "run", "--env", "APP_KEY", "--file", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert r.code == 1 and "64 KiB" in r.err and "get APP_KEY --to-file" in r.err and not marker.exists()


def test_get_reads_a_remembered_file_from_the_vault_byte_for_byte(sb, tmp_path, sockdir, bridge, vault):
    import base64
    remember(vault, "APP_KEY")
    reply = [{"ok": True, "value": base64.b64encode(BINARY).decode(), "kind": "file", "filename": "app-key.pem"}]
    bridge(lambda q: reply)
    dest = tmp_path / "k"
    r = grove_vault(sb, sockdir, vault, "get", "APP_KEY", "--to-file", str(dest))
    assert r.code == 0, r
    assert dest.read_bytes() == BINARY
    # as a text file it goes in the environment; as binary it is refused
    out = tmp_path / "seen"
    reply[0] = {"ok": True, "value": base64.b64encode(b"hello\n").decode(), "kind": "file", "filename": "n.txt"}
    r = grove_vault(sb, sockdir, vault, "run", "--env", "APP_KEY", "--", sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['APP_KEY'])")
    assert r.code == 0 and out.read_text() == "hello\n"
    reply[0] = {"ok": True, "value": base64.b64encode(BINARY).decode(), "kind": "file", "filename": "k"}
    assert grove_vault(sb, sockdir, vault, "run", "--env", "APP_KEY", "--", "true").code == 1
