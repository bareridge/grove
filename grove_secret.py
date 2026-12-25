"""grove secret: an agent asks for a secret the user types on their phone, through the local bridge.

The agent's output is its transcript, so a secret must never pass through it. The user
types or pastes the secret on the paired phone; it is encrypted there to a key made for
this one request, so only this process can read it. The bridge relays the ciphertext and
cannot open it; nothing stores the value. grove's side is this module:

    grove secret run --env TOKEN[=label] [--env ...] [--reason TEXT] -- <command>
    grove secret get NAME[=label] --to-file <path> [--file]

`run` asks for each secret, waits for the phone, and runs the command with the values in its
environment only. `get` writes one value to a new file (mode 0600) for a tool that needs a
file, and refuses stdout. The value is never printed, logged or put in a message of grove's,
an error included. The older 1Password form stays: `--env TOKEN=op://vault/item/field` (and
`get op://...`) asks the bridge to read it with `op`, which the bridge only does when its op
setting is on.

The local request API is grove-bridge's secrets socket: a Unix socket, one JSON line in and
one out, the answer held until the phone has decided:

    grove  -> {"op": "ask", "name": "TOKEN", "label": "...", "reason": "...", "pid": 123, "cwd": "/path",
               "pubkey": "<base64 of the 32-byte X25519 public key made for this request>"}
    bridge -> {"ok": true, "ciphertext": "<base64>", "fingerprint": "A1B2-...", "device": "pixel",
               "request": "<id>", "nonce": "<nonce>"}   granted: sealed to that key, see seal()/unseal()
           or {"ok": false, "error": "..."}            refused; told denied, expired and off by its words
    grove  -> {"op": "read", "ref": "op://Grove/item/field", ...}   the 1Password form, answered {"ok": true, "value"}

grove prints the key's fingerprint (4 groups of 4 hex) in the agent's terminal; the phone shows
the same one, so the user sees the request on the phone is this process's. The sealed value is
an ephemeral-static X25519 box ("grove-input-v1"): ciphertext = ephemeral public key (32) || iv (12) ||
AES-256-GCM(value, tag), the key being HKDF-SHA256 of the shared secret, salted with ephemeral ||
recipient public keys, info "grove-input-v1\n<request id>", the associated data "<request id>\n<nonce>".
docs/bridge-protocol.md in grove-bridge carries the same text.

Where the cryptography package has ML-KEM, the ask also carries "pubkey2" (the 1184-byte ML-KEM-768 encapsulation
key, base64); the fingerprint stays the X25519 key's. A phone or browser that knows "grove-input-v2" (hybrid
X25519 + ML-KEM-768, see docs/bridge-protocol.md) seals to both and the answer says "seal": "grove-input-v2";
any other answers v1 exactly as before. GROVE_NO_PQ=1 turns the offer off.

The socket is GROVE_SECRETS_SOCKET or GM_SECRETS_SOCKET (the bridge's own name for it), else
$XDG_RUNTIME_DIR/grove-bridge/secrets.sock, else <GM_SECRETS_DIR, default
~/.config/grove-bridge/secrets>/secrets.sock: the bridge's own defaults.

Exit codes (a program, an agent, tells them apart): 0 done (run: the command's own
code), 1 any other failure, 20 denied, 21 expired (no answer), 22 the bridge is
unreachable, 23 secrets are off on the bridge.

The vault (opt-in; the bridge's GM_VAULT=on, set up from the phone): a secret the user let the phone
remember is kept in a sealed OpenBao vault on the bridge's machine. Where the bridge's index of
remembered names (names.json in its vault folder, names only) lists NAME, `run` and `get` ask the bridge
to read it ({"op": "vault-read", "name", "reason", "pid", "cwd"}: still a phone approval, the value
comes back to this process only) instead of asking for it to be typed; any other failure of the vault
says one line and asks for the value to be typed as before. Where there is no such index (no vault
here) nothing differs from before: no extra request is made.

    grove secret list                    the remembered names (never a value)
    grove secret forget NAME             the bridge forgets NAME (a phone approval)
    grove secret backup --to-1password   the vault's key, from the phone, into the user's 1Password with the desktop `op`

Typing at a desktop: with "link": true on an ask the bridge first sends {"pending": true, "id", "url"} and grove
prints the link (https://<bridge>/secret/<id>): a page where the value is sealed in the browser and approved with a
passkey, whichever answers first (the phone's card or the page) winning. grove never sees a value but the one it opens.

    grove secret pair-browser            a one-time code, and the page, to register a passkey in a browser
    grove secret passkeys                the registered passkeys (id and name; `vault` if it may use the vault)
    grove secret unpair-browser ID       remove one
    grove secret keep NAME [--for review]  keep a review key on this machine, encrypted (systemd-creds): one phone approval now, none per review
    grove secret kept                    the kept names and when (never a value)
    grove secret drop NAME               delete a kept one

Not protected against: a process of the same user on this machine, which can read the
running command's environment.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EXIT_FAIL, EXIT_DENIED, EXIT_EXPIRED, EXIT_UNREACHABLE, EXIT_OFF = 1, 20, 21, 22, 23
# The bridge expires a request after 2 minutes (the op form) or 5 (typed input); these only keep a bridge that never answers from hanging us.
WAIT_LIMIT = 150.0
ASK_WAIT_LIMIT = 330.0
SEAL_VERSION = "grove-input-v1"
SEAL_VERSION_V2 = "grove-input-v2"  # hybrid X25519 + ML-KEM-768, offered next to v1 where this install supports it
KEM_EK_LEN, KEM_CT_LEN = 1184, 1088

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
LABEL_MAX = 100
REF_RE = re.compile(r"^op://[^/\s]{1,100}/[^/\s]{1,100}(/[^/\s]{1,100}){1,2}$")  # the broker's own check


class SecretError(Exception):
    """Why a secret was not given. Its text is safe to print: it never holds a value."""

    def __init__(self, message: str, code: int = EXIT_FAIL, unpaired: bool = False):
        super().__init__(message)
        self.code = code
        self.unpaired = unpaired  # the bridge answered, in its own words, that no phone is paired to approve


def socket_path() -> Path:
    """Where the bridge listens: its own rules (bridge/secrets/index.ts), plus GROVE_SECRETS_SOCKET."""
    env = os.environ
    named = env.get("GROVE_SECRETS_SOCKET") or env.get("GM_SECRETS_SOCKET")
    if named:
        return Path(named)
    if env.get("XDG_RUNTIME_DIR"):
        return Path(env["XDG_RUNTIME_DIR"]) / "grove-bridge" / "secrets.sock"
    home = env.get("HOME") or str(Path.home())
    return Path(env.get("GM_SECRETS_DIR") or Path(home) / ".config" / "grove-bridge" / "secrets") / "secrets.sock"


def _notify():
    """grove_notify, which holds the loopback client both commands share (loaded from beside this file on an editable install made before it existed)."""
    try:
        import grove_notify  # noqa: PLC0415
        return grove_notify
    except ImportError as e:
        if e.name != "grove_notify":
            raise
        import importlib.util  # noqa: PLC0415
        spec = importlib.util.spec_from_file_location("grove_notify", Path(__file__).with_name("grove_notify.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["grove_notify"] = mod
        spec.loader.exec_module(mod)
        return mod


def reachable(path: Path | None = None) -> bool:
    """Whether a request could connect from here, as far as a file can say: the loopback file where Python has no Unix sockets, else the socket."""
    path = path or socket_path()
    n = _notify()
    return n.loopback_file(path).exists() if n.use_loopback() else hasattr(socket, "AF_UNIX") and path.exists()


NOT_PAIRED = "No phone is paired to approve on this bridge."  # broker.ts, for an approve request


def refusal(error: str, what: str) -> SecretError:
    """The broker's refusal as an exit: its sentences (broker.ts) say denied, lapsed or off."""
    low = error.lower()
    if error.strip() == NOT_PAIRED:
        return SecretError(f"The bridge refused: {error[:300]}", EXIT_FAIL, unpaired=True)
    if low.startswith("denied"):
        return SecretError(f"Denied: the request for {what} was not approved.", EXIT_DENIED)
    if "in time" in low:
        return SecretError(f"Expired: nobody approved the request for {what}.", EXIT_EXPIRED)
    if "switched off" in low:
        return SecretError("Secrets are off on this bridge (GM_SECRETS=off).", EXIT_OFF)
    return SecretError(f"The bridge refused: {error[:300] or 'no reason given'}")


def check_ref(ref: str) -> str:
    if not REF_RE.match(ref):
        raise SecretError(f"Not a 1Password reference: {ref!r}. Use op://<vault>/<item>/<field>.")
    return ref


Source = tuple  # ("op", ref) or ("ask", label)

BACKUP_TITLE = "Grove vault backup key"
KEY_RE = re.compile(r"^[A-Za-z0-9+/]{32,128}={0,2}$")  # the unseal key OpenBao prints: base64, 44 characters today


def vault_dir() -> Path:
    """The bridge's vault folder (bridge/secrets/vault/bao.ts defaultVaultDir): GM_VAULT_DIR, else under the user's home."""
    env = os.environ
    named = env.get("GROVE_VAULT_DIR") or env.get("GM_VAULT_DIR")
    if named:
        return Path(named)
    home = env.get("HOME") or env.get("USERPROFILE") or str(Path.home())
    return Path(home) / ".local" / "share" / "grove-bridge" / "vault"


def remembered_names() -> list[str] | None:
    """The names the vault remembers, from the bridge's own index (names only, never a value); None when there is no vault
    index here or it cannot be read. Never raises: a vault problem must not reach any other command."""
    try:
        data = json.loads((vault_dir() / "names.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    return sorted(n for n in data if isinstance(n, str) and NAME_RE.match(n))


def parse_source(text: str) -> Source:
    """What an --env value or a get argument names: an op:// reference, or a label the phone shows."""
    if text.startswith("op:") or "://" in text:  # anything that looks like a reference is checked as one, as before
        return ("op", check_ref(text))
    label = text.strip()
    if len(label) > LABEL_MAX or any(ord(c) < 32 for c in label):
        raise SecretError(f"A label is plain text up to {LABEL_MAX} characters, got {text[:40]!r}.")
    return ("ask", label)


def parse_env(items: list[str]) -> list[tuple[str, Source]]:
    """--env NAME[=label] and NAME=op://... items, checked; a name twice is refused."""
    out: list[tuple[str, Source]] = []
    for item in items:
        name, _, rest = item.partition("=")
        if not NAME_RE.match(name):
            raise SecretError(f"--env wants NAME, NAME=label or NAME=op://<vault>/<item>/<field>, got {item!r}.")
        if any(name == n for n, _ in out):
            raise SecretError(f"--env names {name} twice.")
        out.append((name, parse_source(rest) if rest else ("ask", "")))
    return out


def fingerprint(pubkey: bytes) -> str:
    """Four groups of four hex (A1B2-C3D4-E5F6-0789), from the public key: the bridge and the phone show the same."""
    h = hashlib.sha256(pubkey).hexdigest()[:16].upper()
    return "-".join(h[i:i + 4] for i in range(0, 16, 4))


def _crypto():
    try:
        from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey  # noqa: PLC0415
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: PLC0415
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF  # noqa: PLC0415
    except ImportError:
        raise SecretError("The cryptography package is missing: reinstall grove (uv tool install --editable ...).") from None
    return hashes, serialization, X25519PrivateKey, X25519PublicKey, AESGCM, HKDF


def _box_key(shared: bytes, eph: bytes, recipient: bytes, request: str) -> bytes:
    hashes, _, _, _, _, HKDF = _crypto()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=eph + recipient, info=f"{SEAL_VERSION}\n{request}".encode()).derive(shared)


def pq_available() -> bool:
    """True when this install can do ML-KEM-768 (the cryptography package's own; nothing is written here):
    a build against an OpenSSL without it imports fine but fails to make a key, and then v1 is used."""
    if os.environ.get("GROVE_NO_PQ"):
        return False
    try:
        from cryptography.hazmat.primitives.asymmetric import mlkem  # noqa: PLC0415
        mlkem.MLKEM768PrivateKey.generate()
    except Exception:  # noqa: BLE001
        return False
    return True


def _box_key_v2(shared: bytes, kem_shared: bytes, eph: bytes, recipient: bytes, kem_pub: bytes, kem_ct: bytes, request: str) -> bytes:
    hashes, _, _, _, _, HKDF = _crypto()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=eph + recipient + kem_pub + kem_ct, info=f"{SEAL_VERSION_V2}\n{request}".encode()).derive(shared + kem_shared)


def seal_v2(value: str | bytes, recipient: bytes, kem_pub: bytes, request: str, nonce: str) -> bytes:
    """What a v2-capable phone does: `grove-input-v2`, ciphertext = epk (32) || ML-KEM ciphertext (1088) || iv (12) || sealed || tag."""
    from cryptography.hazmat.primitives.asymmetric import mlkem  # noqa: PLC0415
    _, serialization, X25519PrivateKey, X25519PublicKey, AESGCM, _ = _crypto()
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    kem_shared, kem_ct = mlkem.MLKEM768PublicKey.from_public_bytes(kem_pub).encapsulate()
    key = _box_key_v2(eph.exchange(X25519PublicKey.from_public_bytes(recipient)), kem_shared, eph_pub, recipient, kem_pub, kem_ct, request)
    iv = os.urandom(12)
    return eph_pub + kem_ct + iv + AESGCM(key).encrypt(iv, value if isinstance(value, bytes) else value.encode("utf-8"), f"{request}\n{nonce}".encode())


def unseal_bytes_v2(blob: bytes, private, kem_private, recipient: bytes, kem_pub: bytes, request: str, nonce: str) -> bytes:
    """`unseal_bytes` for `grove-input-v2`; a SecretError, with no detail, when it does not open."""
    _, _, _, X25519PublicKey, AESGCM, _ = _crypto()
    try:
        if len(blob) < 32 + KEM_CT_LEN + 12 + 16:
            raise ValueError
        eph_pub, kem_ct = blob[:32], blob[32:32 + KEM_CT_LEN]
        iv, body = blob[32 + KEM_CT_LEN:44 + KEM_CT_LEN], blob[44 + KEM_CT_LEN:]
        key = _box_key_v2(private.exchange(X25519PublicKey.from_public_bytes(eph_pub)), kem_private.decapsulate(kem_ct), eph_pub, recipient, kem_pub, kem_ct, request)
        return AESGCM(key).decrypt(iv, body, f"{request}\n{nonce}".encode())
    except Exception:  # noqa: BLE001 - whatever the failure, say nothing of the bytes
        raise SecretError("The answer was not sealed to this request's key; nothing was released.") from None


def seal(value: str | bytes, recipient: bytes, request: str, nonce: str) -> bytes:
    """What the phone does: encrypts a value to a request's public key. Here for tests and the docs."""
    _, serialization, X25519PrivateKey, X25519PublicKey, AESGCM, _ = _crypto()
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key = _box_key(eph.exchange(X25519PublicKey.from_public_bytes(recipient)), eph_pub, recipient, request)
    iv = os.urandom(12)
    return eph_pub + iv + AESGCM(key).encrypt(iv, value if isinstance(value, bytes) else value.encode("utf-8"), f"{request}\n{nonce}".encode())


def unseal(blob: bytes, private, recipient: bytes, request: str, nonce: str) -> str:
    """Decrypts what the phone sealed to this request's key; a SecretError, with no detail, when it does not open."""
    try:
        return unseal_bytes(blob, private, recipient, request, nonce).decode("utf-8")
    except UnicodeDecodeError:
        raise SecretError("The answer was not sealed to this request's key; nothing was released.") from None


def unseal_bytes(blob: bytes, private, recipient: bytes, request: str, nonce: str) -> bytes:
    """`unseal`, as the exact bytes: a file's content is not necessarily text."""
    _, _, _, X25519PublicKey, AESGCM, _ = _crypto()
    try:
        eph_pub, iv, body = blob[:32], blob[32:44], blob[44:]
        if len(blob) < 44 + 16:
            raise ValueError
        key = _box_key(private.exchange(X25519PublicKey.from_public_bytes(eph_pub)), eph_pub, recipient, request)
        return AESGCM(key).decrypt(iv, body, f"{request}\n{nonce}".encode())
    except Exception:  # noqa: BLE001 - whatever the failure, say nothing of the bytes
        raise SecretError("The answer was not sealed to this request's key; nothing was released.") from None


FILE_MAX = 5 * 1024 * 1024  # a file as a secret: the bridge's limit too (a text value is at most 4096 bytes)
ENV_FILE_MAX = 64 * 1024  # a text file put in an environment variable: it can't hold megabytes everywhere


class Secret:
    """What was obtained: the exact bytes, and, for a file, its name (shown, never used as a path). Never printed or put in an error."""

    __slots__ = ("data", "filename", "is_file")

    def __init__(self, data: bytes, filename: str | None = None, is_file: bool = False):
        self.data, self.filename, self.is_file = data, filename, is_file

    def text(self) -> str:
        try:
            return self.data.decode("utf-8")
        except UnicodeDecodeError:
            raise SecretError("The secret is not text: use grove secret get NAME --to-file <path> for a file.") from None

    def env_text(self, name: str) -> str:
        """The value for an environment variable: a file only when it is text (no NUL byte, valid UTF-8) and at most 64 KiB."""
        if self.is_file and len(self.data) > ENV_FILE_MAX:
            raise SecretError(f"{name} is a file of more than 64 KiB, which is too big for an environment variable: use grove secret get {name} --to-file <path>.")
        if self.is_file and b"\x00" in self.data:
            raise SecretError(f"{name} is a binary file, which cannot go in an environment variable: use grove secret get {name} --to-file <path>.")
        if self.is_file:
            try:
                return self.data.decode("utf-8")
            except UnicodeDecodeError:
                raise SecretError(f"{name} is a binary file, which cannot go in an environment variable: use grove secret get {name} --to-file <path>.") from None
        return self.text()


def _file_of(reply: dict) -> tuple[bool, str | None]:
    """Whether the bridge says the value is a file (`kind: "file"`), and the name it gave."""
    if reply.get("kind") != "file":
        return False, None
    name = reply.get("filename")
    return True, name if isinstance(name, str) else None


def _exchange(msg: dict, what: str, sock: Path | None, wait: float, say, on_pending=None) -> dict:
    """Sends one request line, waits for the answer line: the reply, or a SecretError. A bridge that was asked for
    it (`"link": true`) may first send `{"pending": true, "id", "url"}`: on_pending gets it, and the wait goes on."""
    path = sock or socket_path()
    notify = _notify()
    session = None
    if notify.use_loopback():
        # Python has no Unix sockets here: the bridge's loopback port, once it has proved it knows the token. Its
        # answers are signed too, so a secret or an approval is never taken from a line anything else could write.
        try:
            session = notify.loopback_session(path, 10)
            s = socket.create_connection(("127.0.0.1", session.port), timeout=10)
        except notify.NotifyError as e:
            raise SecretError(str(e), e.code) from None
        except OSError as e:
            raise SecretError(f"The grove bridge is not reachable (127.0.0.1:{session.port}: {e.strerror or type(e).__name__}). Is it running, with secrets set up?", EXIT_UNREACHABLE) from None
        wire = session.frame(json.dumps(msg), sign=True)
    else:
        if not hasattr(socket, "AF_UNIX"):
            raise SecretError("This machine cannot reach the bridge's local socket (no Unix sockets here, and GM_LOOPBACK is off).", EXIT_UNREACHABLE)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        wire = json.dumps(msg)
    try:
        s.settimeout(10)
        if session is None:
            try:
                s.connect(str(path))
            except OSError as e:
                if e.errno is None and "too long" in str(e):  # AF_UNIX paths hold ~104 bytes (macOS) to 108 (Linux)
                    raise SecretError(f"The socket path is too long for a Unix socket ({len(os.fsencode(path))} bytes): {path}. "
                                      "Set GROVE_SECRETS_SOCKET (and the bridge's GM_SECRETS_SOCKET) to a shorter one.", EXIT_UNREACHABLE) from None
                raise SecretError(f"The grove bridge is not reachable ({path}: {e.strerror or type(e).__name__}). "
                                  "Is it running, with secrets set up?", EXIT_UNREACHABLE) from None
        s.sendall((wire + "\n").encode("utf-8"))
        if say:
            say("Waiting for the phone...")
        deadline = time.monotonic() + wait
        buf = b""
        while True:
            while b"\n" not in buf:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise SecretError("No answer from the bridge in time; nothing was released.", EXIT_EXPIRED)
                s.settimeout(left)
                try:
                    chunk = s.recv(1 << 20)
                except socket.timeout:
                    raise SecretError("No answer from the bridge in time; nothing was released.", EXIT_EXPIRED) from None
                except OSError as e:
                    raise SecretError(f"The bridge's connection failed: {e.strerror or type(e).__name__}.", EXIT_UNREACHABLE) from None
                if not chunk:
                    break
                buf += chunk
            try:
                reply = json.loads(buf.split(b"\n", 1)[0])
            except ValueError:
                raise SecretError("The bridge closed the connection without an answer it could give." if not buf.strip()
                                  else "The bridge sent an answer grove cannot read.", EXIT_UNREACHABLE if not buf.strip() else EXIT_FAIL) from None
            if not isinstance(reply, dict):
                raise SecretError("The bridge sent an answer grove cannot read.")
            if session is not None:  # whatever it said, only a line signed with the token is believed
                try:
                    reply = session.open(reply)
                except notify.NotifyError as e:
                    raise SecretError(str(e), e.code) from None
            if reply.get("pending") is True and on_pending is not None and b"\n" in buf:
                on_pending(reply)
                buf = buf.split(b"\n", 1)[1]
                continue
            break
        if reply.get("ok") is not True:
            raise refusal(str(reply.get("error") or ""), what)
        return reply
    finally:
        s.close()


def request(ref: str, reason: str = "", sock: Path | None = None, wait: float = WAIT_LIMIT, say=None) -> str:
    """The 1Password form: asks the bridge to read one reference, waits for the decision: its value, or a SecretError."""
    reply = _exchange({"op": "read", "ref": ref, "reason": reason, "pid": os.getpid(), "cwd": os.getcwd()}, ref, sock, wait, say)
    value = reply.get("value")
    if not isinstance(value, str):
        raise SecretError("The bridge's answer had no value.")
    return value


def ask(name: str, label: str = "", reason: str = "", sock: Path | None = None, wait: float = ASK_WAIT_LIMIT, say=None) -> str:
    """Asks for a secret typed on the phone: a key pair for this request alone, the public half sent, the answer
    decrypted in memory. Its value, or a SecretError."""
    return ask_secret(name, label, reason, sock, wait, say).text()


def ask_secret(name: str, label: str = "", reason: str = "", sock: Path | None = None, wait: float = ASK_WAIT_LIMIT, say=None, want_file: bool = False) -> Secret:
    """`ask`, giving the exact bytes and whether it is a file. `want_file` tells the phone a file is wanted (it may still send text)."""
    _, serialization, X25519PrivateKey, _, _, _ = _crypto()
    private = X25519PrivateKey.generate()
    pub = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    kem_private = kem_pub = None
    if pq_available():
        from cryptography.hazmat.primitives.asymmetric import mlkem  # noqa: PLC0415
        kem_private = mlkem.MLKEM768PrivateKey.generate()
        kem_pub = kem_private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    shown = fingerprint(pub)  # the X25519 key's, as ever: v2 adds a key to it and changes nothing the phone shows
    if say:
        say(f"Asking for {name}{f' ({label})' if label else ''}: the request's key fingerprint is {shown}; "
            "check the phone shows the same before sending.")
    msg = {"op": "ask", "name": name, "label": label, "reason": reason, "pid": os.getpid(), "cwd": os.getcwd(),
           "pubkey": base64.b64encode(pub).decode("ascii"), "link": True}
    if kem_pub:
        msg["pubkey2"] = base64.b64encode(kem_pub).decode("ascii")  # offered next to the X25519 key: a phone that knows v2 uses both
    if want_file:
        msg["want"] = "file"

    def pending(note: dict) -> None:
        url = note.get("url")
        if say and isinstance(url, str) and LINK_SHAPE.fullmatch(url):
            say(f"Or type it on this desktop (approved with a passkey): {url}")

    reply = _exchange(msg, name, sock, wait, say, pending)
    try:
        blob = base64.b64decode(reply.get("ciphertext") or "", validate=True)
    except (ValueError, TypeError):
        raise SecretError("The bridge's answer had no sealed value.") from None
    request, nonce = reply.get("request"), reply.get("nonce")
    if not isinstance(request, str) or not isinstance(nonce, str) or not request or not nonce:
        raise SecretError("The bridge's answer had no request id and nonce, which the sealed value is bound to.")
    if reply.get("fingerprint") not in (None, shown):
        raise SecretError("The bridge answered for another key than this request's; nothing was released.")
    is_file, filename = _file_of(reply)
    if reply.get("seal") == SEAL_VERSION_V2:
        if not kem_private:
            raise SecretError("The answer was sealed with a scheme this request did not offer; nothing was released.")
        data = unseal_bytes_v2(blob, private, kem_private, pub, kem_pub, request, nonce)
    else:
        data = unseal_bytes(blob, private, pub, request, nonce)
    if is_file and len(data) > FILE_MAX:
        raise SecretError("The file is bigger than 5 MiB; nothing was released.")
    return Secret(data, filename, is_file)


TIMEOUT_RE = re.compile(r"^(\d+)\s*(s|m|h)?$", re.I)
APPROVE_WHAT_MAX, APPROVE_DETAIL_MAX = 120, 600  # what the card holds: longer is refused, never cut
APPROVE_DEFAULT, APPROVE_MIN, APPROVE_MAX = 600, 10, 3600  # seconds: the bridge clamps to the same range


def parse_timeout(text: str) -> int:
    """`90`, `90s`, `10m` or `1h` as seconds, within what the bridge allows (10 s to 1 h)."""
    m = TIMEOUT_RE.match((text or "").strip())
    if not m:
        raise SecretError(f"Not a timeout: {text!r}. Use 90s, 10m or 1h.")
    seconds = int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[(m.group(2) or "s").lower()]
    if not APPROVE_MIN <= seconds <= APPROVE_MAX:
        raise SecretError(f"The timeout is {APPROVE_MIN} seconds to 1 hour, got {text!r}.")
    return seconds


def approve(what: str, detail: str = "", reason: str = "", timeout: int = APPROVE_DEFAULT, sock: Path | None = None, say=None, phone_only: bool = False) -> str:
    """Asks a paired device for a yes before a risky step and waits: the approving device's id, or a SecretError
    (denied: EXIT_DENIED, nobody answered: EXIT_EXPIRED). Nothing secret is sent or returned. With phone_only, only
    a paired phone may approve and no desktop passkey link is requested or shown."""
    what = " ".join((what or "").split())
    if not what:
        raise SecretError("Say what is to be approved: grove approve \"<what>\".")
    if len(what) > APPROVE_WHAT_MAX:
        raise SecretError(f"What is to be approved is at most {APPROVE_WHAT_MAX} characters, got {len(what)}: shorten it and put the rest in --detail.")
    if len(detail or "") > APPROVE_DETAIL_MAX:
        raise SecretError(f"--detail is at most {APPROVE_DETAIL_MAX} characters, got {len(detail)}.")
    if say:
        say(f"Asking for approval: {what}")
    msg = {"op": "approve", "what": what, "detail": detail or "", "reason": reason or "", "timeoutMs": timeout * 1000,
           "pid": os.getpid(), "cwd": os.getcwd()}
    if phone_only:
        msg["phoneOnly"] = True
    else:
        msg["link"] = True

    def pending(note: dict) -> None:
        if phone_only:
            return
        url = note.get("url")
        if say and isinstance(url, str) and LINK_SHAPE.fullmatch(url):
            say(f"Or approve it on this desktop (with a passkey): {url}")

    reply = _exchange(msg, what, sock, timeout + 20.0, say, pending)
    if reply.get("approved") is not True:
        raise SecretError("The bridge's answer was not an approval; going ahead is not allowed.")
    return str(reply.get("device") or "")


def main_approve(a) -> int:
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    try:
        device = approve(a.what, a.detail or "", a.reason or "", parse_timeout(a.timeout), say=say)
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code
    print(f"Approved{f' by {device}' if device else ''}: {' '.join(a.what.split())}")
    return 0


def vault_read(name: str, reason: str = "", sock: Path | None = None, wait: float = ASK_WAIT_LIMIT, say=None) -> str:
    """A remembered secret: the bridge asks the phone to unseal the vault for this one read. Its value, or a SecretError."""
    return vault_read_secret(name, reason, sock, wait, say).text()


def vault_read_secret(name: str, reason: str = "", sock: Path | None = None, wait: float = ASK_WAIT_LIMIT, say=None) -> Secret:
    """`vault_read`, with a remembered file as its exact bytes (the bridge sends it base64 beside `kind: "file"`)."""
    reply = _exchange({"op": "vault-read", "name": name, "reason": reason, "pid": os.getpid(), "cwd": os.getcwd()}, name, sock, wait, say)
    value = reply.get("value")
    if not isinstance(value, str):
        raise SecretError("The bridge's answer had no value.")
    is_file, filename = _file_of(reply)
    if not is_file:
        return Secret(value.encode("utf-8"))
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        raise SecretError("The bridge's answer was not a file it could give.") from None
    return Secret(data, filename, True)


def obtain(name: str, source: Source, reason: str, sock: Path | None, say, stored: bool = True) -> str:
    return obtain_secret(name, source, reason, sock, say, stored).text()


def obtain_secret(name: str, source: Source, reason: str, sock: Path | None, say, stored: bool = True, want_file: bool = False) -> Secret:
    if source[0] == "op":
        return Secret(request(source[1], reason, sock, say=say).encode("utf-8"))
    if stored and name and name in (remembered_names() or ()):
        if say:
            say(f"{name} is remembered in the Grove vault: asking the phone to approve reading it.")
        try:
            return vault_read_secret(name, reason, sock, say=say)
        except SecretError as e:
            if e.code != EXIT_FAIL:  # denied, no answer, bridge unreachable or secrets off: as for any request, no second ask
                raise
            if say:
                say(f"The vault could not give {name} ({e}) Asking for it to be typed instead.")
    return ask_secret(name, source[1], reason, sock, say=say, want_file=want_file)


def run(env_items: list[str], command: list[str], reason: str = "", sock: Path | None = None, say=None, stored: bool = True, want_file: bool = False) -> int:
    """Runs the command with the secrets in its environment only; its exit code. A secret that is a text file goes in
    as its text; a binary one is refused (`get --to-file` is for that), before anything runs."""
    pairs = parse_env(env_items)
    if not pairs:
        raise SecretError("Give at least one --env NAME[=label].")
    if not command:
        raise SecretError("Give the command to run after --, e.g. grove secret run --env TOKEN -- some-cli")
    env = dict(os.environ)
    for name, source in pairs:
        env[name] = obtain_secret(name, source, reason, sock, say, stored, want_file).env_text(name)
    try:
        return subprocess.run(command, env=env).returncode
    except FileNotFoundError:
        raise SecretError(f"Command not found: {command[0]}") from None
    except OSError as e:
        raise SecretError(f"Could not run {command[0]}: {e.strerror or type(e).__name__}") from None


def get_to_file(target: str, to_file: str, reason: str = "", force: bool = False, sock: Path | None = None, say=None, stored: bool = True, want_file: bool = False) -> Path:
    """One secret (NAME[=label], or an op:// reference) into a new file, mode 0600, its exact bytes (a file's too).
    Never stdout: that is the agent's transcript."""
    if target.startswith("op:") or "://" in target:
        name, source = "", parse_source(target)
    else:
        name, _, rest = target.partition("=")
        if not NAME_RE.match(name):
            raise SecretError(f"grove secret get wants NAME, NAME=label or op://<vault>/<item>/<field>, got {target!r}.")
        source = parse_source(rest) if rest else ("ask", "")
    if to_file in ("", "-"):
        raise SecretError("grove secret get never prints a secret: give --to-file <path>.")
    path = Path(to_file)
    try:
        existing = os.stat(path)
    except OSError:
        existing = None
    if existing is not None and (stat.S_ISCHR(existing.st_mode) or stat.S_ISFIFO(existing.st_mode) or stat.S_ISSOCK(existing.st_mode)):
        raise SecretError(f"{path} is a terminal, pipe or socket, where the value would be printed: give a file.")
    if existing is not None and not force:
        raise SecretError(f"{path} exists; --force replaces it.")
    if not path.parent.is_dir():
        raise SecretError(f"{path.parent} is not a folder.")
    value = obtain_secret(name, source, reason, sock, say, stored, want_file).data
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | (os.O_TRUNC if force else os.O_EXCL)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as e:
        raise SecretError(f"Could not write {path}: {e.strerror or type(e).__name__}") from None
    with os.fdopen(fd, "wb") as f:
        if force and hasattr(os, "fchmod"):
            os.fchmod(f.fileno(), 0o600)  # --force reuses a file that may have had a wider mode
        f.write(value)
    return path


def main_run(a) -> int:
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    try:
        command = list(a.command)
        if command[:1] == ["--"]:
            command = command[1:]
        return run(a.env or [], command, a.reason or "", say=say, stored=not getattr(a, "no_stored", False), want_file=getattr(a, "file", False))
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code


# --- kept secrets (GH-121): the review bot's keys, encrypted at rest on the machine that runs reviews ---
# systemd-creds --user, bound to this machine's credential host key and the user: a copied disk or backup
# cannot open them. Not protected against a process of the same user here, which can ask systemd-creds
# the same way (as with `run`, which can read the running command's environment). Only the names below.

KEPT_NAMES = ("GROVE_REVIEW_APP_KEY", "GROVE_REVIEW_TRIAGE_KEY")
CRED_MIN_SYSTEMD = 256
CRED_SETUP = "sudo systemd-creds setup"


def creds_dir() -> Path:
    home = os.environ.get("HOME") or str(Path.home())
    return Path(home) / ".config" / "grove" / "credentials"


def host_key_path() -> Path:
    return Path(os.environ.get("GROVE_CRED_HOST_KEY") or "/var/lib/systemd/credential.secret")


def kept_path(name: str) -> Path:
    return creds_dir() / f"{name}.cred"


def check_kept_name(name: str) -> str:
    if name not in KEPT_NAMES:
        raise SecretError(f"{name!r} cannot be kept: only {', '.join(KEPT_NAMES)} can. Other secrets are asked on the phone each time.")
    return name


def _on_linux() -> bool:
    return sys.platform.startswith("linux")


def creds_ready() -> str:
    """The systemd-creds program's path, or raise saying exactly what is missing. Nothing is stored on a refusal."""
    if not _on_linux():
        raise SecretError("Keeping a secret needs systemd on Linux: here, reviews keep asking the phone.")
    prog = shutil.which("systemd-creds")
    if not prog:
        raise SecretError("systemd-creds is not installed (systemd 256 or later): reviews keep asking the phone.")
    try:
        out = subprocess.run([prog, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        raise SecretError("systemd-creds could not be run: reviews keep asking the phone.") from None
    m = re.search(r"systemd\s+(\d+)", out)
    if not m or int(m.group(1)) < CRED_MIN_SYSTEMD:
        raise SecretError(f"Keeping a secret needs systemd {CRED_MIN_SYSTEMD} or later (found {m.group(1) if m else 'none'}).")
    if not host_key_path().exists():
        raise SecretError(f"This machine has no credential host key ({host_key_path()}). Run once: {CRED_SETUP}\nNothing was stored.")
    return prog


def keep(name: str, reason: str = "", sock: Path | None = None, say=None) -> Path:
    """Asks for NAME once (the usual phone approval), then stores it encrypted. The value is never printed."""
    check_kept_name(name)
    prog = creds_ready()  # before asking the phone: a machine that cannot keep it should not ask
    value = obtain(name, ("ask", name), reason or "kept on this machine for the review bot", sock, say)
    d = creds_dir()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(d, 0o700)
    final = kept_path(name)
    work = Path(tempfile.mkdtemp(prefix=f".{name}.", dir=d))  # its own, inside the 0700 folder: two keeps never share a temp file
    try:
        tmp = work / "new.cred"
        r = subprocess.run([prog, "--user", "encrypt", f"--name={name}", "-", str(tmp)], input=value.encode(), capture_output=True, timeout=60)
        if r.returncode != 0 or not tmp.exists():
            raise SecretError("systemd-creds could not encrypt it; nothing was stored.")
        os.chmod(tmp, 0o600)
        os.replace(tmp, final)
    except (OSError, subprocess.SubprocessError):
        raise SecretError("systemd-creds could not encrypt it; nothing was stored.") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return final


def kept_value(name: str, say=None) -> str:
    """The kept secret decrypted to a pipe (never a file), or "" when none is kept or it cannot be opened (then the caller asks the phone)."""
    if name not in KEPT_NAMES or not kept_path(name).is_file():
        return ""
    prog = shutil.which("systemd-creds")
    if not prog:
        return ""
    try:
        r = subprocess.run([prog, "--user", "decrypt", f"--name={name}", str(kept_path(name)), "-"], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is None or r.returncode != 0:
        if say:
            say(f"The kept {name} could not be opened on this machine. To replace it: grove secret drop {name}, then grove secret keep {name}.")
        return ""
    return r.stdout.decode("utf-8", "replace")


def kept_list() -> list[tuple[str, float]]:
    out = []
    for n in KEPT_NAMES:
        try:
            out.append((n, kept_path(n).stat().st_mtime))
        except OSError:
            pass
    return out


def drop(name: str) -> bool:
    check_kept_name(name)
    p = kept_path(name)
    if not p.is_file():
        return False
    p.unlink()
    return True


def main_keep(a) -> int:
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    try:
        if a.reason_for not in (None, "review"):
            raise SecretError("--for takes review.")
        keep(a.name, say=say)
        print(f"Kept {a.name} on this machine, encrypted (grove review uses it without asking the phone).")
        return 0
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code


def main_kept(a) -> int:
    rows = kept_list()
    if not rows:
        print("No secret is kept on this machine.")
    for n, t in rows:
        print(f"{n}  kept {time.strftime('%Y-%m-%d %H:%M', time.localtime(t))}")
    return 0


def main_drop(a) -> int:
    try:
        print(f"Dropped {a.name}." if drop(a.name) else f"{a.name} was not kept.")
        return 0
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code


def main_get(a) -> int:
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    try:
        path = get_to_file(a.target, a.to_file or "", a.reason or "", a.force, say=say, stored=not getattr(a, "no_stored", False), want_file=getattr(a, "file", False))
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code
    print(f"Wrote {path} (0600).")
    return 0


def forget(name: str, sock: Path | None = None, say=None) -> None:
    """Asks the bridge to forget a remembered secret (the phone approves). A bridge that cannot do this from the desktop says so."""
    if not NAME_RE.match(name):
        raise SecretError(f"grove secret forget wants a NAME (letters, digits, _), got {name[:40]!r}.")
    try:
        _exchange({"op": "vault-forget", "name": name, "pid": os.getpid(), "cwd": os.getcwd()}, name, sock, ASK_WAIT_LIMIT, say)
    except SecretError as e:
        if e.code == EXIT_FAIL and "op is" in str(e):  # the bridge's reply to an op it has not got
            raise SecretError(f"This bridge cannot forget {name} from the desktop yet: forget it in the app (Settings, Grove vault).") from None
        raise


def _simple(op: str, extra: dict | None = None, sock: Path | None = None) -> dict:
    return _exchange({"op": op, **(extra or {})}, op, sock, 15, None)


def pair_browser(sock: Path | None = None) -> tuple[str, str]:
    """A one-time code (5 minutes) to register a passkey in a browser, and the page to type it on ("" when the bridge has no address)."""
    r = _simple("pair-browser", sock=sock)
    code = r.get("code")
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{8}", code):
        raise SecretError("The bridge's answer had no pairing code.")
    url = r.get("url")
    return code, url if isinstance(url, str) and url.startswith("https://") else ""


# A request on this bridge, or (with GM_SECRETS_LINKS) a linked peer's, answered on this bridge's own page.
LINK_SHAPE = re.compile(r"https://[A-Za-z0-9.:_-]+/secret/(?:link/[0-9a-f]{8}/)?[0-9a-f-]{36}")


def pending_requests(sock: Path | None = None) -> list[dict]:
    """The typed requests waiting on this machine's bridge that have a link to type them on (for grove tui);
    [] when there are none, no bridge, or an older one. Never a value: the bridge has none."""
    try:
        r = _exchange({"op": "pending"}, "pending", sock, 5, None)
    except SecretError:
        return []
    out = []
    for q in r.get("requests") if isinstance(r.get("requests"), list) else []:
        if isinstance(q, dict) and isinstance(q.get("url"), str) and LINK_SHAPE.fullmatch(q["url"]) and isinstance(q.get("name"), str):
            row = {k: q.get(k) for k in ("id", "name", "label", "worktree", "agent", "expires", "url")}
            if q.get("linked") is True:
                # A linked peer's request: the page is on this bridge, the request is on that machine.
                row["linked"] = True
                row["machine"] = q.get("machine") if isinstance(q.get("machine"), str) else ""
            out.append(row)
    return out


def main_pair_browser(a) -> int:
    try:
        code, url = pair_browser()
    except SecretError as e:
        print(str(e), file=sys.stderr)
        if e.code == EXIT_FAIL and "op is" in str(e):
            print("This bridge is older than passkeys: update it.", file=sys.stderr)
        return e.code
    print(f"Open {url or 'https://<this machine>/secret/pair'} in a browser and type this code (5 minutes, once): {code}")
    return 0


def main_passkeys(a) -> int:
    try:
        r = _simple("passkeys")
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code
    keys = r.get("passkeys") if isinstance(r.get("passkeys"), list) else []
    for k in keys:
        if isinstance(k, dict):
            # `vault` only for a passkey a phone enabled to use the vault from its browser; the line is as it was for every other.
            # `origin` only for a passkey of a linked bridge that this bridge's phone approved.
            print(f"{k.get('id')}\t{k.get('name') or ''}" + ("\tvault" if k.get("vault") is True else "") + (f"\tlinked {k['origin']}" if isinstance(k.get("origin"), str) else ""))
    if not keys:
        print("No passkey is registered: grove secret pair-browser.", file=sys.stderr)
    return 0


def main_unpair_browser(a) -> int:
    try:
        _simple("passkey-remove", {"id": a.id})
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code
    print(f"Removed {a.id}.")
    return 0


def main_list(a) -> int:
    names = remembered_names()
    if names is None:
        print("No Grove vault is set up on this machine (no remembered names found).", file=sys.stderr)
        return 0
    for n in names:
        print(n)
    if not names:
        print("The vault remembers no secrets.", file=sys.stderr)
    return 0


def main_forget(a) -> int:
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    try:
        forget(a.name, say=say)
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code
    print(f"Forgot {a.name}.")
    return 0


def _clean(text: str, key: str) -> str:
    return text.replace(key, "<key>")[:300].strip()


def backup_to_1password(vault: str = "Private", title: str = BACKUP_TITLE, allow_host: bool = False, sock: Path | None = None, say=None) -> str:
    """The vault's unseal key, typed-input style from the phone (sealed to this process), into 1Password as one item,
    through the desktop `op` (1Password's own approval). The key goes to `op` on stdin, never argv. Returns the item's title."""
    op = os.environ.get("GROVE_OP") or shutil.which("op")
    if not op:
        raise SecretError("The 1Password CLI (`op`) is not installed here. Install it on your desktop, or save the key by hand from the phone.")
    d = vault_dir()
    if not allow_host and d.is_dir() and any(d.iterdir()):
        raise SecretError(f"The vault itself lives on this machine ({d}); a backup key belongs on another one. Run this on your desktop, "
                          "or pass --allow-vault-host to put it here anyway.")
    taken = subprocess.run([op, "item", "get", title, f"--vault={vault}"], capture_output=True, text=True)
    if taken.returncode == 0:
        raise SecretError(f'1Password already has "{title}" in {vault}; nothing was changed. Pass --title for another name.')
    key = ask("GROVE_VAULT_KEY", "Grove vault backup key", "back the vault's key up to 1Password", sock, say=say)
    key = key.strip()
    if not KEY_RE.match(key):
        raise SecretError("What the phone sent is not a vault key; nothing was saved.")
    item = {"title": title, "category": "PASSWORD",
            "fields": [{"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "label": "unseal key", "value": key},
                       {"id": "notesPlain", "type": "STRING", "purpose": "NOTES", "label": "notesPlain",
                        "value": "Backup of the Grove vault's unseal key (the phone holds the other copy). Either unseals the vault alone."}]}
    try:
        made = subprocess.run([op, "item", "create", f"--vault={vault}"], input=json.dumps(item), capture_output=True, text=True)
    except OSError as e:
        raise SecretError(f"Could not run op: {e.strerror or type(e).__name__}") from None
    if made.returncode != 0:
        raise SecretError(f"1Password did not save the key: {_clean(made.stderr, key) or 'op failed'}")
    return title


def main_backup(a) -> int:
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    if not a.to_1password:
        print("grove secret backup needs --to-1password.", file=sys.stderr)
        return 1
    try:
        title = backup_to_1password(a.vault, a.title, a.allow_vault_host, say=say)
    except SecretError as e:
        print(str(e), file=sys.stderr)
        return e.code
    print(f'Saved "{title}" in 1Password ({a.vault}). Check it opens in the app before relying on it.')
    return 0
