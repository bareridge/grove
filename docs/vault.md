# The Grove vault

A secret typed on the phone (secure secret input) can be stored, if the user allows it
for that secret, in a sealed secrets vault on the bridge's machine. The user keeps every
secret in 1Password as well: the vault is a convenience copy. This page records which
vault Grove uses and why (step V1 of the Canopy epic), the fork it is built from, and
how the bridge runs it. The bridge code that does this is step V2
(`bridge/secrets/vault/`): it is off unless the machine sets `GM_VAULT=on`, and when it is
off none of it is loaded and nothing starts a vault.

Two rules come first. **Security before reliability:** if a choice makes the vault
safer but less available, it is the right one. **Failure is contained:** a missing,
sealed, corrupt or crashed vault never stops the bridge, the board, agents,
notifications or secure secret input without storage. It shows up only as a clear
message on the request that wanted it.

## The choice: OpenBao

| | OpenBao | HashiCorp Vault | Infisical | CyberArk Conjur OSS | SOPS + age |
| --- | --- | --- | --- | --- | --- |
| License | MPL-2.0 (Linux Foundation) | BSL 1.1 since 1.15: not open source | MIT core, enterprise parts proprietary | LGPL-3.0 | MPL-2.0 / BSD |
| Sealed at rest, unsealed by a key held elsewhere | Yes: Shamir unseal, the key never stored by the server | Yes | No: the root key sits in the server's env or a KMS | No: the data key sits on the server | No server: a file encrypted to keys on disk |
| Local Unix socket only | Yes (`listener "unix"`) | Yes | No: HTTP service | No: HTTP service | n/a |
| Audit log that hashes values | Yes: file device, HMAC-SHA256, declared in config | Yes | Yes (paid tiers for some) | Yes | No |
| Policy limited to one path | Yes (ACL policies, AppRole) | Yes | Yes (projects, roles) | Yes | No |
| Runs on a small ARM board | One static Go binary: ~110 MB (a 33 MB download) without the UI, ~75 MB RSS sealed, nothing running between requests | Same, but the license | Node + PostgreSQL + Redis | Ruby + PostgreSQL (containers) | Yes |

**OpenBao** is the only one that is open source, sealed by default with the key held off
the machine, reachable only on a local socket, audited with hashed values, and small
enough to start for one request on the Pi. It is the community fork of Vault, so its
security model, documentation and review history are Vault's, under a license that
stays open. Infisical and Conjur keep their master key on the server and need a
database service; SOPS has no seal, no audit and no policy; Vault itself is no longer
open source. (Checked against OpenBao v2.7.3, December 2026.)

## The fork: bareridge/openbao

[bareridge/openbao](https://github.com/bareridge/openbao), branch `grove` (its default branch),
is an upstream release tag plus one folder, `grove/`, and two workflows. **No change to
OpenBao's code**: crypto, storage, seal and audit are upstream's as released. A code
change Grove needs goes upstream as a PR first.

- `grove/config/grove.hcl.tmpl`: the server configuration (below).
- `grove/config/grove-bridge-policy.hcl`: the `grove-bridge` policy (below).
- `grove/scripts/build.sh`: builds `bao` without the web UI, versioned `X.Y.Z+grove.N`.
- `grove/scripts/smoke-test.sh <bao>`: a whole vault life with made-up values: init,
  setup, a store and a read, sealed after each and after a restart, the root token
  revoked, the policy's limits, and no value, key or credential in the logs.
- **Grove CI** builds linux/amd64 and linux/arm64 on native GitHub runners and runs the
  smoke test on each. A tag `vX.Y.Z-grove.N` publishes a release with
  `bao-linux-{amd64,arm64}.tar.gz` (binary, LICENSE, `config/`) and `SHA256SUMS`.
  Nothing is built on the Pi.
- **Grove upstream sync** checks every week for a newer stable upstream release. When
  there is one, it merges it into `sync/vX.Y.Z`, runs Grove CI and opens a PR into
  `grove`. A person merges it and tags `vX.Y.Z-grove.1`. Upstream's own workflows are
  disabled in the fork.

## Windows and macOS

Upstream publishes no Windows builds. The fork's CI builds upstream's code, unchanged,
for Windows and macOS (amd64 and arm64 each), as well as Linux. It smoke-tests each
package on a native GitHub runner of its own OS and architecture: `windows-latest`,
`windows-11-arm`, `macos-15`, `macos-15-intel`, `ubuntu-24.04` and `ubuntu-24.04-arm`.
Releases from `v2.7.3-grove.2` carry all six: `.tar.gz` for Linux and macOS, `.zip` for
Windows. On Windows:

- **Listener: the same Unix socket.** OpenBao's `unix` listener works on Windows (AF_UNIX,
  Windows 10 1803 and later), and so does the CLI with `BAO_ADDR=unix://C:/.../bao.sock`.
  No TCP or TLS fallback is needed. The config drops the three `# unix-only` lines
  (`socket_mode`, `socket_user`, `socket_group`): Windows has no Unix owners, and
  OpenBao's chown would fail there.
- **Permissions: an owner-only NTFS ACL** on the vault directory, not mode 0700/0600:
  inheritance off, full control for the bridge's user only, inherited by the data, the
  socket and the audit log (`icacls <dir> /inheritance:r /grant:r "%USERNAME%:(OI)(CI)F"`).
  Windows checks the socket file's ACL on connect. The test creates a second local user,
  and Windows refuses its connection ("An attempt was made to access a socket in a way
  forbidden by its access permissions"). An administrator can still take ownership,
  as root can on Linux.
- **mlock:** none, as on every OS (above). Use BitLocker on the system drive, or an
  encrypted paging file (`fsutil behavior set EncryptPagingFile 1`).
- **Supervision:** the bridge keeps bao in a Job Object with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, so bao stops when the bridge dies. The test
  checks this, and checks the vault restarts sealed after being killed. Bun can create
  the Job Object through `bun:ffi` on kernel32. The bridge's watchdog bounds a run while
  the bridge is alive.
- **On Linux and macOS** the hard bound is a POSIX `sh` that runs bao next to a killer
  process (`sleep <deadline>; kill -9`). That killer outlives a dead bridge, so it still
  stops bao at the deadline. The smoke test checks it, and checks a restart after
  `kill -9`.
- **Off unless set up.** The bridge (V2) and grove (V4) must not touch the vault or need
  `bao` for a user who never set one up, on Windows or anywhere (never break
  userspace).

What the tests do not cover: macOS binaries are ad-hoc signed and not notarised. That
does not matter for a binary the bridge downloads itself, which gets no quarantine
flag, but a browser download needs `xattr -d com.apple.quarantine`. Nothing tests a
bridge as a Windows service under another account, and the bridge's own Windows code is
V2's work.

## How Grove runs it

### Files

Everything lives in one directory, created `0700`, owned by the bridge's user
(`GM_VAULT_DIR`, default `~/.local/share/grove-bridge/vault`):

| Path | What it is |
| --- | --- |
| `bao` | The release binary for this machine. `bun run vault:install` checks the package against a SHA-256 written in the bridge's code (not read from the release), and records the binary's own hash in `bao.sha256`, which the bridge checks again at **every** start: a swapped binary is not started |
| `config/` | The fork's `grove.hcl.tmpl` and `grove-bridge-policy.hcl`, from the same package |
| `grove.hcl` | `grove.hcl.tmpl` rendered at each start: `@VAULT_DIR@`, `@USER@`, `@GROUP@` filled in (on Windows, forward slashes, and the lines the template marks `# unix-only` dropped) |
| `server.log` | `bao`'s own output, rewritten at each start, `0600`; it has no key and no value (the tests check) |
| `names.json` | The names the bridge has stored (never a value), so a process can ask whether one is remembered without the phone; `store`, `forget` and `list` keep it |
| `bao.sock` | The only listener: a Unix socket, `0600` |
| `data/` | PebbleDB storage, encrypted by OpenBao's barrier |
| `audit.log` | The audit device, `0600`, values HMAC'd |
| `approle` | The bridge's AppRole `role_id` and `secret_id`, `0600` (see Tokens) |

The unseal key is **never** written here, or anywhere on the bridge's machine.

### The configuration

```hcl
ui = false

listener "unix" {
  address      = "@VAULT_DIR@/bao.sock"
  socket_mode  = "0600"
  socket_user  = "@USER@"
  socket_group = "@GROUP@"
}

storage "pebbledb" {
  path = "@VAULT_DIR@/data"
}

audit "file" "grove" {
  options {
    file_path = "@VAULT_DIR@/audit.log"
    mode      = "0600"
  }
}

```

(The fork's template is the source; this copy is for reading.) Why each choice:

- **Unix socket only, no TCP, no UI.** Nothing on the network can reach the vault, and
  only the bridge's user can open the socket. OpenBao applies `socket_mode` only when
  `socket_user` and `socket_group` are set as well (an upstream quirk the smoke test
  caught), so all three are set, and the `0700` directory guards the socket even where
  they would not be.
- **PebbleDB, not `file`.** The design called for file storage. OpenBao has deprecated
  the `file` backend, and PebbleDB is its single-server replacement.
- **A declared audit device.** OpenBao refuses audit devices created through the API
  unless `unsafe_allow_api_audit_creation` is set, and Grove never sets it. The device
  comes from the config, so no token can turn it off. Every request is logged, and its
  values are HMAC-SHA256'd.
- **No mlock, on any OS.** OpenBao removed mlock (2.0, GH-363), and `disable_mlock` is
  obsolete, so the config does not set it. Vault memory can reach swap: keep swap
  encrypted (zram or encrypted swap on Linux; macOS always encrypts it; on Windows,
  BitLocker on the system drive or an encrypted paging file). The vault runs for seconds
  per request.
- **Shamir seal, no auto-unseal.** Nothing on the machine can unseal the vault on its
  own.
- **Unauthenticated `generate-root` and `rekey` endpoints are off.** That has been
  OpenBao's default since 2.5. Grove relies on it and must not turn them back on.

Start the server with a minimal environment (`PATH`, `HOME`): it logs the names of the
environment variables it inherits, and needs none of the bridge's.

### Running only for an approved request

The vault does not run between requests. For each approved operation the bridge:

1. starts `bao server -config=grove.hcl` (it starts **sealed**) and waits for the socket;
2. unseals it with the key the phone sent for this request (`sys/unseal`, the key on
   stdin or in the request body, never in argv);
3. logs in with the AppRole and gets a `grove-bridge` token (TTL 60 s);
4. does the one store or read under `grove/`;
5. seals (`sys/seal`, with the same token) and stops the process.

A watchdog stops the process after a short timeout (30 s, `GM_VAULT_TIMEOUT_SECONDS`) whatever state it
is in, and a bound that outlives the bridge stops it too (Windows and macOS, above). Stopping the process seals the vault, because nothing is kept unsealed across a
restart, so a crash or a hang ends sealed. Running only on demand also means no
listening socket and no memory used on the Pi between requests. Starting takes a second
or two.

### Setup (once, from the phone)

1. Start the server and `sys/init` with `secret_shares=1, secret_threshold=1`. The key
   goes straight to the phone (encrypted to its key) and is never stored on the bridge's
   machine.
2. Unseal. With the root token: enable KV v2 at `grove/`, write the `grove-bridge`
   policy, enable AppRole and create the role `grove-bridge` (`token_policies=grove-bridge`,
   `token_ttl=60s`, `token_max_ttl=120s`), and store its `role_id` and `secret_id` in
   `approle`.
3. Revoke the root token (`auth/token/revoke-self`), seal and stop.
4. The phone keeps the key behind a biometric Android Keystore key (V3). A **backup copy**
   goes to the user's 1Password (V4), through the desktop `op` with 1Password's own
   approval, or shown once for the user to save by hand.

**One key, two copies.** The design asked for two Shamir shares with a threshold of one,
so the phone and the backup would hold different shares. OpenBao refuses that
("threshold must be greater than one for multiple shares"). Grove uses one 1-of-1 key,
held by the phone with a copy in 1Password. Either copy unseals the vault alone, which
is what the two shares would have given. With a threshold of two, the phone could no
longer unseal alone.

Grove keeps no root token and no token with `sudo` beyond `sys/seal`. To get a root
token later (to change the policy, for instance), the user runs the vault once with
`disable_unauthed_generate_root_endpoints = false` on its listener. They unseal it, then
generate the token with the unseal key through the legacy `sys/generate-root/attempt`
and `sys/generate-root/update` endpoints. (`bao operator generate-root` uses the
authenticated endpoint, which needs a token.) The result is the root token XOR'd with
their OTP. They revoke the root token when done, and put the setting back. The socket is
still the only way in throughout. Tested on v2.7.3. Setting the vault up again also
works.

### The policy

```hcl
path "grove/data/*"     { capabilities = ["create", "read", "update"] }
path "grove/metadata/*" { capabilities = ["read", "list", "delete"] }
path "grove/metadata"   { capabilities = ["list"] }
path "sys/seal"         { capabilities = ["update", "sudo"] }
```

The bridge's token can use secrets under `grove/` and seal the vault, nothing else. It
cannot write outside `grove/`, read or change policies, turn off the audit device,
enable an auth method or create a child token. The smoke test checks each of these.

### Tokens

The bridge logs in with an AppRole whose `role_id` and `secret_id` sit in `approle` on
the bridge's machine. While the vault is sealed (always, except during an approved
operation), that credential opens nothing: the vault is unreachable until the key
arrives from the phone, and gone again seconds later. A process that could use it in
that window runs as the bridge's user and could read the bridge's memory anyway, which
is the same limit the 1Password broker has. If that is ever not enough, the phone can
carry the `secret_id` next to the key, so nothing usable is stored on the machine. That
needs no change to the vault.

The token is not revoked separately: the seal follows at once, and the 60 s TTL expires
it.

### What agents get

Agents still get a value only through `grove secret run`, in the command's environment.
It never reaches a transcript, a log or the audit trail: the vault's audit log HMACs
request and response values, and the bridge's own audit records the request, not the
value.

### Failure

| What fails | What happens |
| --- | --- |
| No `bao` binary, or a checksum mismatch | Storing is not offered; secure secret input works without storage |
| The server does not start or unseal in time | The request fails with a message saying so; the process is stopped |
| A wrong or old key | Unseal fails, the vault stays sealed, the request says so |
| Corrupt storage | Same as a server that does not start; the 1Password copy is the user's source |
| A crash or hang mid-operation | The watchdog stops the process; it starts sealed next time |

No Grove feature waits on the vault. Behind the bridge it is one more "secret source",
next to `op` (`readSecret` in `bridge/secrets/broker.ts`), so a 1Password service
account can replace it later without changing anything above that seam.

## What the bridge does (V2)

The code is `bridge/secrets/vault/`, part of the secrets extension, and the messages are
in [the protocol](bridge-protocol.md#the-vault). In short: a request (a phone's `setup`,
`store`, `list` or `forget`, or an agent's `vault-read` on the secrets socket) gets a
one-time X25519 key; the phone seals the unseal key (and a value to remember) to it and
signs `vault.unseal` with its device key; the bridge then runs the five steps above. The
tests run it against a stand-in `bao` (`test/fake-bao.ts`: kill it mid-write, hang it,
corrupt its answers, swap its binary) and, with `GM_TEST_BAO` naming the fork's release
unpacked, against the real one.

Not covered by tests, and for a real machine to confirm: the Windows Job Object
(`winjob.ts`, through `bun:ffi`), `icacls` making the folder owner-only, and Bun's `fetch`
over `bao`'s AF_UNIX socket on Windows (everything else about Windows paths and packages is
tested by forcing them on Linux).

## The vault from a desktop browser (opt-in)

With a passkey and a browser that support the WebAuthn PRF extension, a paired phone can
enable the vault for that passkey, once. The unseal key is sealed by the phone to a
one-time key the browser made, so the bridge relays a box it cannot open. The phone shows
a match code that it derives itself from that key (never one the bridge supplies), the page
shows the same code from its own key, and the person approves only when they agree, so a
bridge can't swap in its own key unnoticed. The browser wraps it under the passkey's PRF output (AES-256-GCM from HKDF-SHA256, WebCrypto only)
and keeps it in IndexedDB, and only when it tells the bridge it holds that copy does the bridge enable the passkey (an approval nobody finishes enables nothing). After that, remembering, revealing, listing or forgetting a
secret at `/secret/vault`, or answering an agent's `vault-read` there, is one passkey
prompt. The bridge still starts `bao` for one operation and seals it again; it still never
stores the key. `setup` stays on the phone. Without PRF, or for a passkey nobody enabled,
nothing changes. The messages are in
[the protocol](bridge-protocol.md#the-vault-from-a-desktop-browser).

What each party gets:

- **A stolen browser profile, without the authenticator:** the wrapped copy only. Its key
  is derived from 256 bits that never leave the authenticator, so there is nothing to
  guess offline.
- **The profile and the authenticator (and the PIN or biometric it asks for):** the
  vault, like a stolen unlocked phone. Removing the passkey makes the bridge refuse it at
  once, but does not rotate the key itself: re-key the vault if both were taken.
- **A malicious script on the same origin:** IndexedDB belongs to the origin, not a page,
  so it can read the wrapped copy and ask for a passkey assertion with PRF. Each use still
  needs a user-verified touch, and the prompt names only the site. The `/secret/` pages
  run under a strict CSP with no third-party code; do not serve untrusted content from the
  bridge's origin.
- **A compromised bridge:** it never holds the key at rest, cannot enable a passkey (that
  takes a phone's signature and the page's confirmation), cannot open the enabling box, and
  cannot change what a passkey approved. It could put its own key in an enabling request,
  but the phone derives the match code from the key it is asked to seal to, so the code on
  the card then differs from the one on the person's page: approve only when they agree. It serves the page, though, so it can serve a hostile one and take the
  key when the person next uses it; a phone's approval already hands it the key for each
  operation.

## For the next steps
- **V3 (phone):** keep the key under a biometric Keystore key, take part in setup, offer
  to remember a secret.
- **V4 (grove):** `grove secret` uses stored secrets, and backs the key up to 1Password.
  A 1Password service account is not needed for the backup. It goes through the
  desktop `op` with the user's own approval. A service account (read access to one
  vault) would be needed only to have the bridge read 1Password directly, which is on
  hold.
