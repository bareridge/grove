"""grove-input-v2 on the asker's side: hybrid X25519 + ML-KEM-768, offered next to v1 and used only when the answer says so."""

import base64
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import CHECKOUT
from test_secret import FakeBridge

sys.path.insert(0, str(CHECKOUT))
import grove_secret as gs  # noqa: E402

pytestmark = pytest.mark.skipif(not gs.pq_available(), reason="this cryptography has no ML-KEM")

VECTOR = json.loads((CHECKOUT / "protocol" / "v1" / "vectors" / "input-v2.json").read_text())
b64 = base64.b64decode


@pytest.fixture
def sock():
    if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
        pytest.skip("the bridge's local socket is a Unix socket")
    d = Path(tempfile.mkdtemp(prefix="gs", dir="/tmp"))
    yield d / "s.sock"
    shutil.rmtree(d, ignore_errors=True)


def test_the_shared_vector_opens_here_byte_for_byte():
    from cryptography.hazmat.primitives.asymmetric import mlkem, x25519
    from cryptography.hazmat.primitives import serialization as s
    kem = mlkem.MLKEM768PrivateKey.from_seed_bytes(b64(VECTOR["kemSeed"]))
    priv = x25519.X25519PrivateKey.from_private_bytes(b64(VECTOR["askerPrivateKey"]))
    pub = priv.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)
    ek = kem.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)
    assert base64.b64encode(pub).decode() == VECTOR["askerPublicKey"] and base64.b64encode(ek).decode() == VECTOR["pubkey2"]
    assert gs.fingerprint(pub) == VECTOR["fingerprint"]
    blob = b64(VECTOR["ciphertext"])
    assert gs.unseal_bytes_v2(blob, priv, kem, pub, ek, VECTOR["request"], VECTOR["nonce"]).decode() == VECTOR["plaintext"]
    key = gs._box_key_v2(b64(VECTOR["sharedSecretX25519"]), b64(VECTOR["sharedSecretKem"]), b64(VECTOR["phoneEphemeralPublicKey"]), pub, ek, b64(VECTOR["kemCiphertext"]), VECTOR["request"])
    assert key == b64(VECTOR["key"])


def keys():
    from cryptography.hazmat.primitives.asymmetric import mlkem, x25519
    from cryptography.hazmat.primitives import serialization as s
    priv, kem = x25519.X25519PrivateKey.generate(), mlkem.MLKEM768PrivateKey.generate()
    raw = lambda k: k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)  # noqa: E731
    return priv, kem, raw(priv), raw(kem)


def test_a_v2_box_binds_the_request_nonce_and_every_part():
    priv, kem, pub, ek = keys()
    blob = gs.seal_v2("v", pub, ek, "r1", "n1")
    assert len(blob) == 32 + gs.KEM_CT_LEN + 12 + 1 + 16
    assert gs.unseal_bytes_v2(blob, priv, kem, pub, ek, "r1", "n1") == b"v"
    for bad in (("r2", "n1"), ("r1", "n2")):
        with pytest.raises(gs.SecretError):
            gs.unseal_bytes_v2(blob, priv, kem, pub, ek, *bad)
    flipped = bytearray(blob)
    flipped[40] ^= 1  # inside the ML-KEM ciphertext
    with pytest.raises(gs.SecretError):
        gs.unseal_bytes_v2(bytes(flipped), priv, kem, pub, ek, "r1", "n1")
    with pytest.raises(gs.SecretError):
        gs.unseal_bytes_v2(blob[:40], priv, kem, pub, ek, "r1", "n1")


def test_ask_offers_pubkey2_and_opens_a_v2_answer(sock):
    def phone(q):
        assert len(b64(q["pubkey"])) == 32 and len(b64(q["pubkey2"])) == gs.KEM_EK_LEN
        blob = gs.seal_v2("typed-value", b64(q["pubkey"]), b64(q["pubkey2"]), "req-1", "non-1")
        return [{"ok": True, "ciphertext": base64.b64encode(blob).decode(), "seal": "grove-input-v2", "request": "req-1", "nonce": "non-1"}]
    b = FakeBridge(sock, phone)
    try:
        assert gs.ask("TOKEN", sock=sock) == "typed-value"
    finally:
        b.close()


def test_ask_still_opens_a_v1_answer_though_it_offered_v2(sock):
    def phone(q):
        blob = gs.seal("typed-value", b64(q["pubkey"]), "req-1", "non-1")
        return [{"ok": True, "ciphertext": base64.b64encode(blob).decode(), "request": "req-1", "nonce": "non-1"}]
    b = FakeBridge(sock, phone)
    try:
        assert gs.ask("TOKEN", sock=sock) == "typed-value"
        assert "pubkey2" in b.requests[0]
    finally:
        b.close()


def test_ask_does_not_offer_v2_when_switched_off(sock, monkeypatch):
    monkeypatch.setenv("GROVE_NO_PQ", "1")
    seen = []

    def phone(q):
        seen.append(q)
        blob = gs.seal("typed-value", b64(q["pubkey"]), "req-1", "non-1")
        return [{"ok": True, "ciphertext": base64.b64encode(blob).decode(), "request": "req-1", "nonce": "non-1"}]
    b = FakeBridge(sock, phone)
    try:
        assert gs.ask("TOKEN", sock=sock) == "typed-value"
        assert "pubkey2" not in seen[0]
    finally:
        b.close()


def test_ask_falls_back_to_v1_when_ml_kem_keys_cannot_be_made(sock, monkeypatch):
    """GH-188: an OpenSSL without ML-KEM imports fine and fails at key generation."""
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives.asymmetric import mlkem

    def boom():
        raise UnsupportedAlgorithm("no ML-KEM in this OpenSSL")
    monkeypatch.setattr(mlkem.MLKEM768PrivateKey, "generate", staticmethod(boom))
    assert not gs.pq_available()
    seen = []

    def phone(q):
        seen.append(q)
        blob = gs.seal("typed-value", b64(q["pubkey"]), "req-1", "non-1")
        return [{"ok": True, "ciphertext": base64.b64encode(blob).decode(), "request": "req-1", "nonce": "non-1"}]
    b = FakeBridge(sock, phone)
    try:
        assert gs.ask("TOKEN", sock=sock) == "typed-value"
        assert "pubkey2" not in seen[0]
    finally:
        b.close()


def test_a_v2_answer_to_an_ask_that_did_not_offer_it_is_refused(sock, monkeypatch):
    monkeypatch.setenv("GROVE_NO_PQ", "1")
    _, _, pub, ek = keys()
    b = FakeBridge(sock, lambda q: [{"ok": True, "ciphertext": base64.b64encode(gs.seal_v2("x", b64(q["pubkey"]), ek, "r", "n")).decode(), "seal": "grove-input-v2", "request": "r", "nonce": "n"}])
    try:
        with pytest.raises(gs.SecretError, match="did not offer"):
            gs.ask("TOKEN", sock=sock)
    finally:
        b.close()


def test_ask_refuses_a_v2_box_sealed_to_another_ml_kem_key(sock):
    _, _, _, other_ek = keys()
    b = FakeBridge(sock, lambda q: [{"ok": True, "ciphertext": base64.b64encode(gs.seal_v2("x", b64(q["pubkey"]), other_ek, "r", "n")).decode(), "seal": "grove-input-v2", "request": "r", "nonce": "n"}])
    try:
        with pytest.raises(gs.SecretError, match="not sealed to this request's key"):
            gs.ask("TOKEN", sock=sock)
    finally:
        b.close()
