// The vault: a secret a phone typed can be remembered in a sealed OpenBao and read back for
// an agent, each time only by a phone's signed approval, with the bridge and everything else
// carrying on whatever the vault does. The vault here is test/fake-bao.ts, a stand-in that
// speaks the part of bao's HTTP API the bridge uses; one test runs the real `bao` when
// GM_TEST_BAO names a release folder (the fork's package, unpacked). All values are made up.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createCipheriv, createDecipheriv, createHash, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, randomBytes, sign, verify } from "node:crypto";
import { chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { secrets } from "../bridge/secrets";
import { hashOf as inputHash, inputText } from "../bridge/secrets/input";
import { approvalText } from "../bridge/secrets/keys";
import { Bao, checkBinary, ensureDir, paths, renderConfig, VaultError } from "../bridge/secrets/vault/bao";
import { installBao, packageFor, PINNED } from "../bridge/secrets/vault/install";
import { vault } from "../bridge/secrets/vault";
import { fingerprintOf, hashOf, openFor, openSealed, newVaultKey, sealTo, togetherText, vaultText } from "../bridge/secrets/vault/seal";
import * as page from "../bridge/secrets/page/vaultseal.js";
import { winKillOnClose } from "../bridge/secrets/vault/winjob";
import { startBridge } from "../bridge/server";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

// Made up. The fake bao's unseal key is KEY in test/fake-bao.ts.
const UNSEAL_KEY = "ZmFrZS11bnNlYWwta2V5LWZvci10ZXN0cy0xMjM0NTY=";
const VALUE = "sk-test-not-a-real-secret-9f8e7d";
const FAKE = join(import.meta.dir, "fake-bao.ts");
const REAL = process.env.GM_TEST_BAO;

// Windows: the fake bao is a Bun script, which cannot run as bao.exe, so the tests that start it run on POSIX only.
const FAKE_RUNS = process.platform !== "win32";

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-vault-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

const TMPL = `listener "unix" {
  address      = "@VAULT_DIR@/bao.sock"
  socket_mode  = "0600"     # unix-only
  socket_user  = "@USER@"   # unix-only
  socket_group = "@GROUP@"  # unix-only
}
storage "pebbledb" {
  path = "@VAULT_DIR@/data"
}
`;
const sha = (file: string) => createHash("sha256").update(readFileSync(file)).digest("hex");

/** A vault folder with an installed binary: the fake, or (from `real`) the fork's release. */
function installed(vdir: string, real?: string) {
  mkdirSync(join(vdir, "config"), { recursive: true });
  const p = paths(vdir);
  if (real) {
    copyFileSync(join(real, "bao"), p.bin);
    for (const f of ["grove.hcl.tmpl", "grove-bridge-policy.hcl"]) copyFileSync(join(real, "config", f), join(vdir, "config", f));
  } else {
    copyFileSync(FAKE, p.bin);
    writeFileSync(p.tmpl, TMPL);
    writeFileSync(p.policy, 'path "grove/data/*" { capabilities = ["create"] }\n');
  }
  chmodSync(p.bin, 0o755);
  writeFileSync(p.sum, sha(p.bin));
  return p;
}

describe("the seal (grove-vault-v1)", () => {
  // The phone's side, written out on its own from the protocol doc (not from seal.ts).
  const phoneSeal = (plain: Buffer, vaultKey: string, request: string, nonce: string, label = "grove-vault-v1") => {
    const raw = Buffer.from(vaultKey, "base64");
    const eph = generateKeyPairSync("x25519");
    const epk = eph.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
    const pub = createPublicKey({ key: Buffer.concat([Buffer.from("302a300506032b656e032100", "hex"), raw]), format: "der", type: "spki" });
    const key = Buffer.from(hkdfSync("sha256", diffieHellman({ privateKey: eph.privateKey, publicKey: pub }), Buffer.concat([epk, raw]), `${label}\n${request}`, 32));
    const iv = randomBytes(12);
    const c = createCipheriv("aes-256-gcm", key, iv);
    c.setAAD(Buffer.from(`${request}\n${nonce}`));
    const body = Buffer.concat([c.update(plain), c.final()]);
    return Buffer.concat([epk, iv, body, c.getAuthTag()]).toString("base64");
  };

  test("a phone's sealed key opens for its request only", () => {
    const k = newVaultKey();
    const sealed = phoneSeal(Buffer.from(UNSEAL_KEY), k.publicKey, "req-1", "n-1");
    expect(openSealed(sealed, k, "req-1", "n-1")?.toString()).toBe(UNSEAL_KEY);
    expect(openSealed(sealed, k, "req-2", "n-1")).toBeNull();
    expect(openSealed(sealed, k, "req-1", "n-2")).toBeNull();
    expect(openSealed(sealed, newVaultKey(), "req-1", "n-1")).toBeNull();
    const tampered = Buffer.from(sealed, "base64");
    tampered[50] ^= 1;
    expect(openSealed(tampered.toString("base64"), k, "req-1", "n-1")).toBeNull();
    expect(openSealed("not base64!", k, "req-1", "n-1")).toBeNull();
  });

  test("it is not grove-input-v1: a value sealed for typed input doesn't open as a vault key", () => {
    const k = newVaultKey();
    expect(openSealed(phoneSeal(Buffer.from(UNSEAL_KEY), k.publicKey, "r", "n", "grove-input-v1"), k, "r", "n")).toBeNull();
  });

  test("setup seals the new key to the phone's one-time key, and only it opens it", () => {
    const eph = generateKeyPairSync("x25519");
    const pubRaw = eph.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
    const privRaw = eph.privateKey.export({ format: "der", type: "pkcs8" }).subarray(-32);
    const sealed = sealTo(Buffer.from(UNSEAL_KEY), pubRaw, "req-1", "n-1");
    expect(openFor(sealed, privRaw, pubRaw, "req-1", "n-1")?.toString()).toBe(UNSEAL_KEY);
    expect(openFor(sealed, privRaw, pubRaw, "req-2", "n-1")).toBeNull();
    expect(sealed).not.toContain(UNSEAL_KEY);
  });

  test("the signed text covers every field, in order", () => {
    const a = { request: "r", op: "store", name: "TOKEN", nonce: "n", expires: 5, fingerprint: "F", keyHash: "k", valueHash: "v", recipient: "" };
    expect(vaultText(a).split("\n")).toEqual(["grove-vault-v1", "r", "store", "TOKEN", "n", "5", "F", "k", "v", ""]);
    for (const k of Object.keys(a) as (keyof typeof a)[]) expect(vaultText({ ...a, [k]: k === "expires" ? 6 : "x" })).not.toBe(vaultText(a));
  });
});

describe("the runner", () => {
  test("the config is the fork's template, for Linux and for Windows", () => {
    const lin = renderConfig(TMPL, { dir: "/home/u/v", user: "u", group: "g", platform: "linux" });
    expect(lin).toContain('address      = "/home/u/v/bao.sock"');
    expect(lin).toContain('socket_user  = "u"');
    expect(lin).toContain('path = "/home/u/v/data"');
    const win = renderConfig(TMPL.replace(/\n/g, "\r\n"), { dir: "C:\\Users\\u\\vault", user: "u", group: "", platform: "win32" });
    expect(win).toContain('address      = "C:/Users/u/vault/bao.sock"');
    expect(win).toContain('path = "C:/Users/u/vault/data"');
    expect(win).not.toMatch(/socket_(mode|user|group)/);
    expect(win).not.toContain("\\");
    expect(win).not.toContain("@");
  });

  test("Windows paths and packages are Windows ones", () => {
    expect(paths("C:\\v", "win32").bin).toMatch(/bao\.exe$/);
    expect(paths("/v", "linux").bin).toMatch(/bao$/);
    expect(packageFor("win32", "x64")).toBe("bao-windows-amd64.zip");
    expect(packageFor("win32", "arm64")).toBe("bao-windows-arm64.zip");
    expect(packageFor("darwin", "arm64")).toBe("bao-darwin-arm64.tar.gz");
    expect(packageFor("linux", "arm64")).toBe("bao-linux-arm64.tar.gz");
    expect(() => packageFor("freebsd", "x64")).toThrow(/no vault build/);
    // Every package a release has is pinned, so the installer needs nothing from the network but the package.
    for (const p of ["linux", "darwin", "win32"]) for (const a of ["x64", "arm64"]) expect(PINNED["v2.7.3-grove.2"][packageFor(p, a)]).toMatch(/^[0-9a-f]{64}$/);
  });

  test("Windows' job object is only ever tried on Windows", () => {
    expect(winKillOnClose(1234, "linux")).toBe(false);
    expect(winKillOnClose(1234, "darwin")).toBe(false);
  });

  test("a missing binary and a swapped one are refused with their own message", () => {
    expect(() => checkBinary(dir)).toThrow(/isn't installed/);
    installed(dir);
    checkBinary(dir);
    writeFileSync(paths(dir).bin, "#!/bin/sh\necho swapped\n");
    expect(() => checkBinary(dir)).toThrow(/checksum differs/);
    writeFileSync(paths(dir).sum, "nonsense");
    expect(() => checkBinary(dir)).toThrow(/checksum differs/);
  });

  test("the folder is owner-only", () => {
    if (process.platform === "win32") return;
    const d = join(dir, "v");
    ensureDir(d);
    expect(statSync(d).mode & 0o077).toBe(0);
  });
});

describe("installing the binary", () => {
  const pkg = packageFor("linux", "arm64");
  const archive = Buffer.from("pretend this is a tarball");
  const extract = (_a: string, into: string) => {
    mkdirSync(join(into, "bao-linux-arm64", "config"), { recursive: true });
    copyFileSync(FAKE, join(into, "bao-linux-arm64", "bao"));
    writeFileSync(join(into, "bao-linux-arm64", "config", "grove.hcl.tmpl"), TMPL);
    writeFileSync(join(into, "bao-linux-arm64", "config", "grove-bridge-policy.hcl"), "# policy\n");
  };
  const sha256 = createHash("sha256").update(archive).digest("hex");

  test("a package that doesn't match its checksum is not installed", async () => {
    await expect(installBao({ dir, platform: "linux", arch: "arm64", fetch: async () => archive, extract })).rejects.toThrow(/doesn't match/);
    expect(existsSync(paths(dir).bin)).toBe(false);
  });

  test("a release this bridge doesn't know needs a checksum from its owner", async () => {
    await expect(installBao({ dir, tag: "v9.9.9-grove.1", platform: "linux", arch: "arm64", fetch: async () => archive, extract })).rejects.toThrow(/GM_VAULT_SHA256/);
  });

  test.skipIf(!FAKE_RUNS)("a checked package is unpacked, the binary hashed, and nothing is left over", async () => {
    const urls: string[] = [];
    const sum = await installBao({ dir, tag: "v9.9.9-grove.1", sha256, platform: "linux", arch: "arm64", fetch: async (u) => (urls.push(u), archive), extract });
    expect(urls).toEqual([`https://github.com/bareridge/openbao/releases/download/v9.9.9-grove.1/${pkg}`]);
    expect(sum).toBe(sha(paths(dir).bin));
    checkBinary(dir);
    expect(statSync(paths(dir).bin).mode & 0o111).not.toBe(0);
    expect(readdirSync(dir).filter((f) => f.startsWith(".install-"))).toEqual([]);
  });
});

describe.skipIf(!FAKE_RUNS)("the vault runner, against a fake bao", () => {
  const alive = (pid: number) => {
    try {
      process.kill(pid, 0);
      return true;
    } catch {
      return false;
    }
  };

  test("setup, store, read, list and forget; sealed and stopped after each", async () => {
    installed(dir);
    const bao = new Bao({ dir });
    expect(bao.isInstalled).toBe(true);
    expect(bao.isSetUp).toBe(false);
    const key = await bao.setup();
    expect(key).toBe(UNSEAL_KEY);
    expect(bao.isSetUp).toBe(true);
    // The bridge's AppRole credentials are owner-only, and the unseal key is nowhere on disk.
    if (process.platform !== "win32") expect(statSync(paths(dir).approle).mode & 0o077).toBe(0);
    for (const f of readdirSync(dir, { recursive: true }) as string[]) if (!/bao$|^config/.test(f) && statSync(join(dir, f)).isFile()) expect({ f, has: readFileSync(join(dir, f), "utf8").includes(UNSEAL_KEY) }).toEqual({ f, has: false });
    // The root token was revoked during setup.
    expect(JSON.parse(readFileSync(join(dir, "data", "fake-state.json"), "utf8")).revoked).toBe(true);

    await bao.with(key, (a) => a.put("API_TOKEN", VALUE));
    // Stopped: the process is gone (a stopped bao is a sealed one), and so is its socket.
    expect(alive(Number(readFileSync(join(dir, "fake.pid"), "utf8")))).toBe(false);
    expect(existsSync(paths(dir).sock)).toBe(false);
    expect(await bao.with(key, async (a) => [await a.get("API_TOKEN"), await a.list()])).toEqual([VALUE, ["API_TOKEN"]]);
    await bao.with(key, (a) => a.forget("API_TOKEN"));
    expect(await bao.with(key, (a) => a.list())).toEqual([]);
    await expect(bao.with(key, (a) => a.get("API_TOKEN"))).rejects.toThrow(/no secret called/);
  });

  test("a wrong key unseals nothing, and says so without saying more", async () => {
    installed(dir);
    const bao = new Bao({ dir });
    await bao.setup();
    const err = await bao.with("d3Jvbmcta2V5LXdyb25nLWtleS13cm9uZy1rZXk=", async () => 1).catch((e) => e);
    expect(err).toBeInstanceOf(VaultError);
    expect(err.message).toBe("The vault wouldn't unseal with that key.");
  });

  test("setup twice is refused", async () => {
    installed(dir);
    const bao = new Bao({ dir });
    await bao.setup();
    await expect(bao.setup()).rejects.toThrow(/already set up/);
  });

  test("a crash in the middle of a write is an error, and the next operation works", async () => {
    installed(dir);
    const bao = new Bao({ dir });
    const key = await bao.setup();
    const crashing = new Bao({ dir, env: { FAKE_BAO_MODE: "crash-on-put" } });
    await expect(crashing.with(key, (a) => a.put("A_B", VALUE))).rejects.toThrow(VaultError);
    await bao.with(key, (a) => a.put("A_B", VALUE));
    expect(await bao.with(key, (a) => a.get("A_B"))).toBe(VALUE);
  });

  test("a hung vault is killed at the watchdog, and the folder is usable again", async () => {
    installed(dir);
    const key = await new Bao({ dir }).setup();
    const hanging = new Bao({ dir, timeoutMs: 1500, env: { FAKE_BAO_MODE: "hang" } });
    const t = Date.now();
    await expect(hanging.with(key, (a) => a.put("A_B", VALUE))).rejects.toThrow(/too long/);
    expect(Date.now() - t).toBeLessThan(6000);
    expect(alive(Number(readFileSync(join(dir, "fake.pid"), "utf8")))).toBe(false);
    await new Bao({ dir }).with(key, (a) => a.put("A_B", VALUE));
  });

  test("a vault that never comes up, one that answers with garbage and one with corrupt storage each fail cleanly", async () => {
    installed(dir);
    const key = await new Bao({ dir }).setup();
    await new Bao({ dir }).with(key, (a) => a.put("A_B", VALUE));
    const slow = new Bao({ dir, startMs: 700, env: { FAKE_BAO_MODE: "slow-start" } });
    await expect(slow.with(key, async () => 1)).rejects.toThrow(/didn't start/);
    await expect(new Bao({ dir, env: { FAKE_BAO_MODE: "garbage" } }).with(key, (a) => a.get("A_B"))).rejects.toThrow(VaultError);
    writeFileSync(paths(dir).approle, "{ not json");
    await expect(new Bao({ dir }).with(key, async () => 1)).rejects.toThrow(/credentials .* unreadable/);
    // Corrupt storage: the fake can't read its state, and the error is the runner's, not a crash of this process.
    writeFileSync(join(dir, "data", "fake-state.json"), "garbage");
    await expect(new Bao({ dir, startMs: 700 }).with(key, async () => 1)).rejects.toThrow(VaultError);
  });

  test("only one operation runs at a time", async () => {
    installed(dir);
    const bao = new Bao({ dir });
    const key = await bao.setup();
    const order: string[] = [];
    await Promise.all([1, 2, 3].map((n) => bao.with(key, async (a) => (order.push(`start ${n}`), await a.put(`N_${n}`, VALUE), order.push(`end ${n}`)))));
    expect(order).toEqual(["start 1", "end 1", "start 2", "end 2", "start 3", "end 3"]);
  });

  test("the vault's log doesn't hold the key or a value (the bridge sends bodies only on the socket)", async () => {
    installed(dir);
    const bao = new Bao({ dir });
    const key = await bao.setup();
    await bao.with(key, (a) => a.put("A_B", VALUE));
    const log = readFileSync(paths(dir).log, "utf8");
    expect(log).not.toContain(VALUE);
    expect(log).not.toContain(UNSEAL_KEY);
  });
});

// ---- through a real bridge -------------------------------------------------------------

/** A phone: a device key to sign with, and the vault's seals on its side. */
function phone() {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const raw = publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
  const seal = (plain: string | Buffer, vaultKey: string, request: string, nonce: string) => {
    const rawKey = Buffer.from(vaultKey, "base64");
    const eph = generateKeyPairSync("x25519");
    const epk = eph.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
    const pub = createPublicKey({ key: Buffer.concat([Buffer.from("302a300506032b656e032100", "hex"), rawKey]), format: "der", type: "spki" });
    const key = Buffer.from(hkdfSync("sha256", diffieHellman({ privateKey: eph.privateKey, publicKey: pub }), Buffer.concat([epk, rawKey]), `grove-vault-v1\n${request}`, 32));
    const iv = randomBytes(12);
    const c = createCipheriv("aes-256-gcm", key, iv);
    c.setAAD(Buffer.from(`${request}\n${nonce}`));
    return Buffer.concat([epk, iv, c.update(Buffer.from(plain)), c.final(), c.getAuthTag()]).toString("base64");
  };
  /** The one-time key a phone gives for a setup. */
  const recipient = generateKeyPairSync("x25519");
  const recipientPub = recipient.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  const recipientPriv = recipient.privateKey.export({ format: "der", type: "pkcs8" }).subarray(-32);
  /** The signed `vault.unseal` for a request, with whatever it carries. */
  const unseal = (r: any, parts: { key?: string; value?: string | Buffer; recipient?: boolean; file?: { kind: "file"; filename: string } } = {}, over: Partial<Parameters<typeof vaultText>[0]> = {}, signer = privateKey) => {
    const k = parts.key === undefined ? undefined : seal(parts.key, r.vaultKey, r.id, r.nonce);
    const v = parts.value === undefined ? undefined : seal(parts.value, r.vaultKey, r.id, r.nonce);
    const rc = parts.recipient ? recipientPub.toString("base64") : undefined;
    const text = vaultText({
      request: r.id, op: r.op, name: r.name ?? "", nonce: r.nonce, expires: r.expires, fingerprint: r.fingerprint,
      keyHash: k ? hashOf(Buffer.from(k, "base64")) : "", valueHash: v ? hashOf(Buffer.from(v, "base64")) : "", recipient: rc ?? "", file: parts.file ?? null, ...over,
    });
    return { request: r.id, device: "pixel", key: k, value: v, recipient: rc, ...(parts.file ?? {}), signature: sign(null, Buffer.from(text), signer).toString("base64") };
  };
  /** A `store` unseal that also carries the typed input it remembers, under one signature over both texts (or over `signOnly`). */
  const together = (r: any, input: any, parts: { key: string; value: string }, ciphertext: string, signOnly?: "vault" | "input") => {
    const u = unseal(r, parts);
    const vtext = vaultText({ request: r.id, op: r.op, name: r.name ?? "", nonce: r.nonce, expires: r.expires, fingerprint: r.fingerprint, keyHash: hashOf(Buffer.from(u.key!, "base64")), valueHash: hashOf(Buffer.from(u.value!, "base64")), recipient: "" });
    const itext = inputText({ request: input.id, name: input.name, nonce: input.nonce, expires: input.expires, fingerprint: input.fingerprint, ciphertextHash: inputHash(Buffer.from(ciphertext, "base64")) });
    const text = signOnly === "vault" ? vtext : signOnly === "input" ? itext : togetherText(vtext, itext);
    return { request: r.id, device: "pixel", key: u.key, value: u.value, input: { request: input.id, ciphertext }, signature: sign(null, Buffer.from(text), privateKey).toString("base64") };
  };
  const deny = (r: any) => ({ request: r.id, device: "pixel", decision: "deny", scope: "once", signature: sign(null, Buffer.from(approvalText({ request: r.id, ref: "", nonce: r.nonce, expires: r.expires, decision: "deny", scope: "once" })), privateKey).toString("base64") });
  return { raw, unseal, together, deny, privateKey, recipientPub, recipientPriv };
}

const ask = (path: string, msg: unknown) =>
  new Promise<any>((resolve, reject) => {
    const c = connect(path);
    let buf = "";
    c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
    c.on("data", (d) => (buf += d));
    c.on("end", () => resolve(JSON.parse(buf)));
    c.on("error", reject);
  });

/** `ask`, with the answer read slowly (a small read, then a pause): a file at the limit is one line of about 7 MB. */
const slowAsk = (path: string, msg: unknown) =>
  new Promise<any>((resolve, reject) => {
    const c = connect(path);
    const got: Buffer[] = [];
    c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
    c.on("data", (d) => (got.push(d as Buffer), c.pause(), setTimeout(() => c.resume(), 1)));
    c.on("end", () => resolve(JSON.parse(Buffer.concat(got).toString("utf8"))));
    c.on("error", reject);
  });

async function bridgeWith(opts: { sealed?: boolean; vaultDir?: string; fakeEnv?: Record<string, string>; real?: string; vaultOver?: object } = {}) {
  const fake = await startFakeHerdr({ panes: [] });
  const sdir = join(dir, "secrets");
  const vdir = opts.vaultDir ?? join(dir, "vault");
  if (opts.sealed !== false) installed(vdir, opts.real);
  const socketPath = join(dir, "run", "secrets.sock");
  const logs: string[] = [];
  const notices: any[] = [];
  const log = console.log;
  console.log = (l: string) => void logs.push(String(l));
  const b = startBridge({
    host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true,
    runGrove: async () => JSON.stringify(GROVE_DOC),
    extensions: [
      secrets({
        dir: sdir, socketPath, notify: (n) => void notices.push(n),
        peer: (pid) => ({ pid: pid as number, cwd: join("home", "u", "dev", "repo", "GH-5-x"), command: "grove secret run" }),
        sealed: opts.sealed === false ? undefined : vault({ dir: vdir, env: opts.fakeEnv, timeoutMs: 8000, ...opts.vaultOver }),
      }),
    ],
  });
  await b.ready;
  const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
  const msgs: any[] = [];
  ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
  await new Promise((r) => (ws.onopen = r));
  let n = 100;
  const next = async (pred: (m: any) => boolean, ms = 8000) => {
    for (let i = 0; i < ms / 10; i++) {
      const j = msgs.findIndex(pred);
      if (j >= 0) return msgs.splice(j, 1)[0];
      await Bun.sleep(10);
    }
    throw new Error("timed out");
  };
  const call = async (m: object) => {
    const id = ++n;
    ws.send(JSON.stringify({ ...m, id }));
    return await next((r) => r.id === id);
  };
  const p = phone();
  const { code } = await ask(socketPath, { op: "pair" });
  expect(await call({ t: "secrets.register", code, device: "pixel", name: "Pixel", publicKey: p.raw })).toMatchObject({ t: "ok" });
  const pending = async (pred: (r: any) => boolean = () => true) => (await next((m) => m.t === "secrets.pending" && m.requests.some(pred))).requests.find(pred);
  await call({ t: "secrets.watch" });
  return {
    b, ws, p, call, next, socketPath, logs, notices, vdir, pending, msgs,
    close: () => {
      console.log = log;
      ws.close();
      b.stop();
      fake.close();
    },
    sdir,
  };
}

/** Sets a vault up through the phone and returns the unseal key the phone was sent. */
async function setUp(h: Awaited<ReturnType<typeof bridgeWith>>) {
  const r = await h.call({ t: "vault.request", op: "setup" });
  expect(r).toMatchObject({ t: "vault.requested" });
  const out = await h.call({ t: "vault.unseal", ...h.p.unseal(r.request, { recipient: true }) });
  expect(out).toMatchObject({ t: "vault.result", op: "setup", ok: true });
  const key = openFor(out.key, h.p.recipientPriv, h.p.recipientPub, r.request.id, r.request.nonce)!.toString();
  return key;
}

describe.skipIf(!FAKE_RUNS)("the vault through the bridge", () => {
  test("off unless it is set: no messages, no socket ops, not even listed", async () => {
    const h = await bridgeWith({ sealed: false });
    try {
      expect(await h.call({ t: "vault.status" })).toMatchObject({ t: "error", message: "unknown message vault.status" });
      expect(await ask(h.socketPath, { op: "vault-has", name: "A_B", pid: 1 })).toMatchObject({ ok: false, error: expect.stringContaining('op is "ask"') });
      expect(existsSync(join(dir, "vault"))).toBe(false);
    } finally {
      h.close();
    }
  });

  test("on but not installed or not set up: clear messages, nothing started", async () => {
    const h = await bridgeWith({ sealed: true, vaultDir: join(dir, "nothing") });
    rmSync(join(dir, "nothing"), { recursive: true, force: true });
    try {
      expect(await h.call({ t: "vault.status" })).toMatchObject({ t: "vault.status", installed: false, setup: false });
      expect(await h.call({ t: "vault.request", op: "setup" })).toMatchObject({ t: "error", message: expect.stringContaining("isn't installed") });
      installed(join(dir, "nothing"));
      expect(await h.call({ t: "vault.request", op: "store", name: "A_B" })).toMatchObject({ t: "error", message: expect.stringContaining("isn't set up yet") });
      expect(await h.call({ t: "vault.request", op: "read", name: "A_B" })).toMatchObject({ t: "error", message: expect.stringContaining("op is one of") });
      expect(await h.call({ t: "vault.request", op: "store", name: "not a name" })).toMatchObject({ t: "error" });
    } finally {
      h.close();
    }
  });

  test("the whole life: set up, remember, read for an agent, list, forget — each by a signed unseal", async () => {
    const h = await bridgeWith();
    try {
      expect(await h.call({ t: "vault.status" })).toMatchObject({ t: "vault.status", installed: true, setup: false });
      const key = await setUp(h);
      expect(key).toBe(UNSEAL_KEY);
      expect(await h.call({ t: "vault.status" })).toMatchObject({ installed: true, setup: true });
      expect(await h.call({ t: "vault.request", op: "setup" })).toMatchObject({ t: "error", message: expect.stringContaining("already set up") });

      // Remember a secret the phone typed: the request has the bridge's one-time key, and the value goes sealed.
      const store = (await h.call({ t: "vault.request", op: "store", name: "API_TOKEN" })).request;
      expect(store).toMatchObject({ kind: "vault", op: "store", name: "API_TOKEN", ref: "" });
      expect(store.vaultKey).toMatch(/^[A-Za-z0-9+/]{43}=$/);
      expect(store.fingerprint).toBe(fingerprintOf(Buffer.from(store.vaultKey, "base64")));
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(store, { key, value: VALUE }) })).toEqual({ t: "vault.result", id: expect.any(Number), request: store.id, op: "store", ok: true, name: "API_TOKEN" });
      // Spent: a replay of the same answer releases nothing.
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(store, { key, value: VALUE }) })).toMatchObject({ t: "error", message: expect.stringContaining("isn't waiting") });

      // Is it remembered? From the index, without the phone.
      expect(await ask(h.socketPath, { op: "vault-has", name: "API_TOKEN", pid: 1 })).toEqual({ ok: true, setup: true, remembered: true });
      expect(await ask(h.socketPath, { op: "vault-has", name: "OTHER", pid: 1 })).toEqual({ ok: true, setup: true, remembered: false });

      // An agent asks for it: the phone is shown a request and a push, and the value goes to the asker only.
      const answer = ask(h.socketPath, { op: "vault-read", name: "API_TOKEN", reason: "deploy", pid: 4242 });
      const read = await h.pending((r) => r.kind === "vault" && r.op === "read");
      expect(read).toMatchObject({ name: "API_TOKEN", worktree: "repo/GH-5-x", reason: "deploy" });
      expect(h.notices.at(-1)).toMatchObject({ what: "secret requested", body: "An agent wants to unseal the vault to read API_TOKEN" });
      const done = await h.call({ t: "vault.unseal", ...h.p.unseal(read, { key }) });
      expect(done).toMatchObject({ t: "vault.result", op: "read", ok: true, name: "API_TOKEN" });
      expect(JSON.stringify(done)).not.toContain(VALUE);
      expect(await answer).toEqual({ ok: true, value: VALUE });

      // The phone's own list (names only), then forgetting one.
      const list = (await h.call({ t: "vault.request", op: "list" })).request;
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(list, { key }) })).toMatchObject({ ok: true, op: "list", names: ["API_TOKEN"] });
      const forget = (await h.call({ t: "vault.request", op: "forget", name: "API_TOKEN" })).request;
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(forget, { key }) })).toMatchObject({ ok: true, op: "forget", name: "API_TOKEN" });
      expect(await ask(h.socketPath, { op: "vault-has", name: "API_TOKEN", pid: 1 })).toMatchObject({ remembered: false });

      // Nothing secret anywhere it must not be: the audit trail, the bridge's log, the notices, the vault's log, any frame to the phone.
      const audit = readFileSync(join(h.sdir, "audit.log"), "utf8");
      for (const s of [VALUE, UNSEAL_KEY]) {
        expect(audit).not.toContain(s);
        expect(h.logs.join("\n")).not.toContain(s);
        expect(JSON.stringify(h.notices)).not.toContain(s);
        expect(readFileSync(paths(h.vdir).log, "utf8")).not.toContain(s);
        expect(JSON.stringify(h.msgs)).not.toContain(s);
      }
      expect(audit.split("\n").filter(Boolean).map((l) => JSON.parse(l).event)).toEqual(expect.arrayContaining(["requested", "unsealed"]));
      // The root token never survives setup, and the phone's key is the only copy: no file in the vault folder has it.
      for (const f of readdirSync(h.vdir, { recursive: true }) as string[]) if (!/(^|\/)bao$/.test(f) && statSync(join(h.vdir, f)).isFile()) expect({ f, has: readFileSync(join(h.vdir, f), "utf8").includes(UNSEAL_KEY) }).toEqual({ f, has: false });
    } finally {
      h.close();
    }
  });

  test("forged, altered, misdirected and wrong-key answers release nothing", async () => {
    const h = await bridgeWith();
    try {
      const key = await setUp(h);
      const r = (await h.call({ t: "vault.request", op: "store", name: "API_TOKEN" })).request;
      const refused = async (u: object, why: RegExp) => expect(await h.call({ t: "vault.unseal", ...u })).toMatchObject({ t: "error", message: expect.stringMatching(why) });
      await refused(h.p.unseal(r, { key, value: VALUE }, {}, phone().privateKey), /signature/); // another key's signature
      await refused({ ...h.p.unseal(r, { key, value: VALUE }), device: "nobody" }, /isn't registered/);
      await refused(h.p.unseal(r, { key, value: VALUE }, { op: "forget" }), /signature/); // signed for another operation
      await refused(h.p.unseal(r, { key, value: VALUE }, { name: "OTHER" }), /signature/); // another name
      await refused({ ...h.p.unseal(r, { key, value: VALUE }), value: h.p.unseal(r, { value: "swapped" }).value }, /signature/); // a swapped value
      await refused(h.p.unseal(r, { key }), /takes key, value/); // a store without its value
      await refused(h.p.unseal(r, { key, value: VALUE, recipient: true }), /takes key, value/); // a store with a recipient
      await refused({ ...h.p.unseal(r, { key, value: VALUE }), request: "no-such-request" }, /isn't waiting/);
      // Sealed to another request's key: signed right, but it can't be opened.
      const other = (await h.call({ t: "vault.request", op: "list" })).request;
      const wrong = h.p.unseal({ ...r, vaultKey: other.vaultKey }, { key, value: VALUE });
      await refused(wrong, /couldn't be opened/);
      // A "secrets.decide" approve can't unseal, and a signed denial ends it.
      expect(await h.call({ t: "secrets.decide", request: r.id, device: "pixel", decision: "approve", scope: "once", signature: "x" })).toMatchObject({ t: "error" });
      expect(await h.call({ t: "secrets.decide", ...h.p.deny(r) })).toEqual({ t: "ok", id: expect.any(Number) });
      await refused(h.p.unseal(r, { key, value: VALUE }), /isn't waiting/);
      // Nothing was stored.
      const list = (await h.call({ t: "vault.request", op: "list" })).request;
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(list, { key }) })).toMatchObject({ ok: true, names: [] });
      // A wrong unseal key (sealed right, signed right): the vault stays sealed and the error is fixed text.
      const bad = (await h.call({ t: "vault.request", op: "list" })).request;
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(bad, { key: "d3Jvbmcta2V5LXdyb25nLWtleS13cm9uZy1rZXk=" }) })).toMatchObject({ t: "vault.result", ok: false, error: "The vault wouldn't unseal with that key." });
    } finally {
      h.close();
    }
  });

  test("a file: stored as bytes, read back by an agent and revealed to the phone byte for byte, 5 MiB at most", async () => {
    const h = await bridgeWith();
    try {
      expect(await h.call({ t: "vault.status" })).toMatchObject({ files: true, vaultFileMax: 5 * 1024 * 1024 });
      expect(await h.next((m) => m.t === "secrets.pending")).toMatchObject({ files: true, fileMax: 5 * 1024 * 1024 });
      const key = await setUp(h);
      const FILE = Buffer.concat([Buffer.from("-----BEGIN KEY-----\n"), Buffer.from([0, 1, 2, 255, 254]), Buffer.from("\n-----END KEY-----\n")]);
      const file = { kind: "file" as const, filename: "app-key.pem" };
      const store = async () => (await h.call({ t: "vault.request", op: "store", name: "APP_KEY" })).request;

      // Over the limit (and a file's name that isn't a base name) is refused, and nothing is stored.
      let r = await store();
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, value: Buffer.alloc(5 * 1024 * 1024 + 1, 1), file }) })).toMatchObject({ t: "error", message: expect.stringContaining("value") });
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, value: FILE, file: { kind: "file", filename: "a/b" } }) })).toMatchObject({ t: "error", message: expect.stringContaining("base name") });
      // The kind and name are signed: stripped or renamed is refused.
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, value: FILE, file }), filename: "x.pem" })).toMatchObject({ t: "error", message: expect.stringContaining("signature") });
      const stripped: any = h.p.unseal(r, { key, value: FILE, file });
      delete stripped.kind;
      delete stripped.filename;
      expect(await h.call({ t: "vault.unseal", ...stripped })).toMatchObject({ t: "error", message: expect.stringContaining("signature") });
      // A text value over 4096 is still refused.
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, value: "x".repeat(4097) }) })).toMatchObject({ t: "error" });
      expect(await ask(h.socketPath, { op: "vault-has", name: "APP_KEY", pid: 1 })).toMatchObject({ remembered: false });

      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, value: Buffer.alloc(5 * 1024 * 1024, 9), file }) })).toMatchObject({ ok: true, op: "store" });
      // A file at the limit reaches the asker whole through the real socket, even to a slow reader (the socket's write queue).
      const atLimit = slowAsk(h.socketPath, { op: "vault-read", name: "APP_KEY", reason: "deploy", pid: 4242 });
      const limitRead = await h.pending((x) => x.kind === "vault" && x.op === "read");
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(limitRead, { key }) })).toMatchObject({ ok: true });
      const whole = await atLimit;
      expect(whole).toMatchObject({ ok: true, kind: "file", filename: "app-key.pem" });
      expect(Buffer.from(whole.value, "base64").equals(Buffer.alloc(5 * 1024 * 1024, 9))).toBe(true);
      r = await store();
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, value: FILE, file }) })).toMatchObject({ ok: true, op: "store", name: "APP_KEY" });

      // The agent gets the bytes (base64) with the kind and name.
      const answer = ask(h.socketPath, { op: "vault-read", name: "APP_KEY", reason: "deploy", pid: 4242 });
      const read = await h.pending((x) => x.kind === "vault" && x.op === "read");
      const done = await h.call({ t: "vault.unseal", ...h.p.unseal(read, { key }) });
      expect(JSON.stringify(done)).not.toContain(FILE.toString("base64"));
      expect(await answer).toEqual({ ok: true, value: FILE.toString("base64"), kind: "file", filename: "app-key.pem" });

      // The phone reveals it: sealed, with the kind and name beside it.
      const rv = (await h.call({ t: "vault.request", op: "reveal", name: "APP_KEY" })).request;
      const out = await h.call({ t: "vault.unseal", ...h.p.unseal(rv, { key, recipient: true }) });
      expect(out).toMatchObject({ ok: true, op: "reveal", kind: "file", filename: "app-key.pem" });
      expect(openFor(out.value, h.p.recipientPriv, h.p.recipientPub, rv.id, rv.nonce)!.equals(FILE)).toBe(true);

      // No bytes or name in the audit trail, the log or the notices.
      const audit = readFileSync(join(h.sdir, "audit.log"), "utf8");
      for (const x of [FILE.toString("base64"), "app-key"]) {
        expect(audit).not.toContain(x);
        expect(h.logs.join("\n")).not.toContain(x);
        expect(JSON.stringify(h.notices)).not.toContain(x);
      }
    } finally {
      h.close();
    }
  });

  test("reveal: the value comes back only sealed to the phone's one-time key", async () => {
    const h = await bridgeWith();
    try {
      expect(await h.call({ t: "vault.status" })).toMatchObject({ reveal: true });
      const key = await setUp(h);
      const store = (await h.call({ t: "vault.request", op: "store", name: "API_TOKEN" })).request;
      await h.call({ t: "vault.unseal", ...h.p.unseal(store, { key, value: VALUE }) });
      const refused = async (u: object, why: RegExp) => expect(await h.call({ t: "vault.unseal", ...u })).toMatchObject({ t: "error", message: expect.stringMatching(why) });

      // Refused: unsigned or another key's signature, an unregistered device, no recipient, a bad name.
      const r = (await h.call({ t: "vault.request", op: "reveal", name: "API_TOKEN" })).request;
      expect(r).toMatchObject({ kind: "vault", op: "reveal", name: "API_TOKEN" });
      await refused({ ...h.p.unseal(r, { key, recipient: true }), signature: undefined }, /signature/);
      await refused(h.p.unseal(r, { key, recipient: true }, {}, phone().privateKey), /signature/);
      await refused({ ...h.p.unseal(r, { key, recipient: true }), device: "nobody" }, /isn't registered/);
      await refused(h.p.unseal(r, { key }), /takes key, recipient/);
      expect(await h.call({ t: "vault.request", op: "reveal" })).toMatchObject({ t: "error" });

      // Right: the value is in the answer only sealed, and only the phone's private half opens it.
      const out = await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, recipient: true }) });
      expect(out).toMatchObject({ t: "vault.result", op: "reveal", ok: true, name: "API_TOKEN" });
      expect(typeof out.value).toBe("string");
      expect(JSON.stringify(out)).not.toContain(VALUE);
      expect(openFor(out.value, h.p.recipientPriv, h.p.recipientPub, r.id, r.nonce)!.toString()).toBe(VALUE);

      // An unknown name gets the fixed error, with no value.
      const u = (await h.call({ t: "vault.request", op: "reveal", name: "NOPE" })).request;
      const miss = await h.call({ t: "vault.unseal", ...h.p.unseal(u, { key, recipient: true }) });
      expect(miss).toMatchObject({ t: "vault.result", op: "reveal", ok: false, error: expect.stringContaining("no secret called") });
      expect(miss.value).toBeUndefined();

      // Audited as revealed, naming the device; the value is in no log, audit line, notice or frame.
      const audit = readFileSync(join(h.sdir, "audit.log"), "utf8");
      expect(audit.split("\n").filter(Boolean).map((l) => JSON.parse(l)).find((e) => e.event === "revealed")).toMatchObject({ name: "API_TOKEN", device: "pixel" });
      for (const s of [VALUE, UNSEAL_KEY]) {
        expect(audit).not.toContain(s);
        expect(h.logs.join("\n")).not.toContain(s);
        expect(JSON.stringify(h.notices)).not.toContain(s);
        expect(JSON.stringify(h.msgs)).not.toContain(s);
      }
    } finally {
      h.close();
    }
  });

  test("remember and send with one signature: the store runs, then the typed value is handed over", async () => {
    const h = await bridgeWith();
    try {
      expect(await h.call({ t: "vault.status" })).toMatchObject({ together: true });
      const key = await setUp(h);
      const reqKey = generateKeyPairSync("x25519");
      const pubkey = reqKey.publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
      const cipher = randomBytes(80).toString("base64"); // the bridge can't open it: only its shape counts
      const seen = new Set<string>();
      const askInput = () => {
        const asked = ask(h.socketPath, { op: "ask", name: "TOKEN", reason: "r", pubkey, pid: 4242 });
        return { asked, req: h.pending((x) => x.kind === "input" && !seen.has(x.id)).then((x: any) => (seen.add(x.id), x)) };
      };
      const refused = async (u: object, why: RegExp) => expect(await h.call({ t: "vault.unseal", ...u })).toMatchObject({ t: "error", message: expect.stringMatching(why) });
      const names = async () => {
        const l = (await h.call({ t: "vault.request", op: "list" })).request;
        return (await h.call({ t: "vault.unseal", ...h.p.unseal(l, { key }) })).names;
      };

      // A signature over only one of the two texts is refused, and nothing is stored or handed over.
      const a = askInput();
      const input = await a.req;
      let store = (await h.call({ t: "vault.request", op: "store", name: "TOKEN" })).request;
      await refused(h.p.together(store, input, { key, value: VALUE }, cipher, "vault"), /signature/);
      await refused(h.p.together(store, input, { key, value: VALUE }, cipher, "input"), /signature/);
      // An input of a plain store isn't allowed on another op, a malformed ciphertext is refused, and a foreign request isn't waiting.
      await refused({ ...h.p.together(store, input, { key, value: VALUE }, cipher), input: { request: input.id, ciphertext: "nope" } }, /ciphertext/);
      await refused({ ...h.p.together(store, input, { key, value: VALUE }, cipher), input: { request: store.id, ciphertext: cipher } }, /input request isn't waiting/);
      await refused({ ...h.p.together(store, input, { key, value: VALUE }, cipher), input: { request: "no-such", ciphertext: cipher } }, /input request isn't waiting/);
      expect(await names()).toEqual([]);

      // Both texts under one signature: stored, then provided.
      const ok = await h.call({ t: "vault.unseal", ...h.p.together(store, input, { key, value: VALUE }, cipher) });
      expect(ok).toMatchObject({ t: "vault.result", op: "store", ok: true, name: "TOKEN", provided: true });
      expect(await a.asked).toMatchObject({ ok: true, ciphertext: cipher, request: input.id });
      expect(await names()).toEqual(["TOKEN"]);
      expect(readFileSync(join(h.sdir, "audit.log"), "utf8")).toMatch(/"event":"unsealed"[\s\S]*"event":"provided"/);
      // Spent: a replay releases nothing.
      await refused(h.p.together(store, input, { key, value: VALUE }, cipher), /isn't waiting/);

      // A denied (so no longer waiting) input is refused before the store runs.
      const b = askInput();
      const input2 = await b.req;
      expect(await h.call({ t: "secrets.decide", ...h.p.deny(input2) })).toMatchObject({ t: "ok" });
      store = (await h.call({ t: "vault.request", op: "store", name: "OTHER" })).request;
      await refused(h.p.together(store, input2, { key, value: VALUE }, cipher), /input request isn't waiting/);
      expect(await names()).toEqual(["TOKEN"]);
    } finally {
      h.close();
    }
  });

  test("remember and send: a store that fails hands nothing over and leaves the input waiting", async () => {
    const h = await bridgeWith({ fakeEnv: { FAKE_BAO_MODE: "crash-on-put" } });
    try {
      const key = await setUp(h);
      const reqKey = generateKeyPairSync("x25519");
      const pubkey = reqKey.publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
      const cipher = randomBytes(80).toString("base64");
      let settled = false;
      const asked = ask(h.socketPath, { op: "ask", name: "TOKEN", reason: "r", pubkey, pid: 4242 }).then((r) => ((settled = true), r));
      const input = await h.pending((x) => x.kind === "input");
      const store = (await h.call({ t: "vault.request", op: "store", name: "TOKEN" })).request;
      const r = await h.call({ t: "vault.unseal", ...h.p.together(store, input, { key, value: VALUE }, cipher) });
      expect(r).toMatchObject({ t: "vault.result", ok: false });
      expect(r.provided).toBeUndefined();
      await new Promise((res) => setTimeout(res, 50));
      expect(settled).toBe(false);
      expect((await h.pending((x) => x.id === input.id)).id).toBe(input.id);
      // Still answerable on its own: the phone can send it without Remember.
      expect(await h.call({ t: "secrets.decide", ...h.p.deny(input) })).toMatchObject({ t: "ok" });
      expect(await asked).toMatchObject({ ok: false, error: "Denied." });
    } finally {
      h.close();
    }
  });

  test("a request nobody answers lapses, and the asker is told", async () => {
    const h = await bridgeWith({ vaultOver: { ttlMs: 150 } });
    try {
      await setUp(h);
      expect(await ask(h.socketPath, { op: "vault-read", name: "API_TOKEN", pid: 4242 })).toEqual({ ok: false, error: "Nobody approved it in time." });
    } finally {
      h.close();
    }
  });

  test("whatever the vault does, the bridge and secure input without storage carry on", async () => {
    const h = await bridgeWith({ fakeEnv: { FAKE_BAO_MODE: "crash-on-put" } });
    try {
      const key = await setUp(h);
      const r = (await h.call({ t: "vault.request", op: "store", name: "API_TOKEN" })).request;
      // The vault crashes mid-write: that request fails, with a message, and nothing else does.
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(r, { key, value: VALUE }) })).toMatchObject({ t: "vault.result", ok: false, error: expect.stringMatching(/stopped|refused|answering/) });
      h.ws.send(JSON.stringify({ t: "bridge.get" }));
      expect(await h.next((m) => m.t === "bridge")).toMatchObject({ t: "bridge" });
      // Typed input without storage still works end to end: a request to ask, answered by the phone.
      const reqKey = generateKeyPairSync("x25519");
      const pubkey = reqKey.publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
      const asked = ask(h.socketPath, { op: "ask", name: "TOKEN", reason: "r", pid: 4242, pubkey });
      const req = await h.pending((x) => x.kind === "input");
      expect(req).toMatchObject({ name: "TOKEN" });
      expect(await h.call({ t: "secrets.decide", ...h.p.deny(req) })).toMatchObject({ t: "ok" });
      expect(await asked).toMatchObject({ ok: false, error: "Denied." });
      // The binary swapped for another: refused at the next start, the same way.
      writeFileSync(paths(h.vdir).bin, "#!/bin/sh\nexit 0\n");
      const again = (await h.call({ t: "vault.request", op: "list" }));
      expect(again).toMatchObject({ t: "error", message: expect.stringContaining("isn't installed") });
    } finally {
      h.close();
    }
  });

  test("a vault that fails to be made doesn't stop the secrets extension", async () => {
    const fake = await startFakeHerdr({ panes: [] });
    const socketPath = join(dir, "run", "secrets.sock");
    const logs: string[] = [];
    const b = startBridge({
      host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [secrets({ dir: join(dir, "s"), socketPath, sealed: () => { throw new Error("boom"); } })],
    });
    await b.ready;
    try {
      expect(await ask(socketPath, { op: "pair" })).toMatchObject({ ok: true });
    } finally {
      b.stop();
      fake.close();
    }
  });
});

describe("the vault's code stays out of everything else", () => {
  test("only main.ts and the secrets extension's wiring know the vault folder", () => {
    const root = join(import.meta.dir, "..", "bridge");
    const files = [...new Bun.Glob("**/*.ts").scanSync({ cwd: root })].map((f) => f.replaceAll("\\", "/")).filter((f) => !f.startsWith("secrets/vault/"));
    expect(files.length).toBeGreaterThan(20);
    const importers = files.filter((f) => /from "\.{1,2}\/(\.\.\/)*(secrets\/)?vault["/]|import\("\.\/secrets\/vault"\)/.test(readFileSync(join(root, f), "utf8")));
    // socket.ts and index.ts only import its types; main.ts loads it, and only when GM_VAULT is on.
    expect(importers.sort()).toEqual(["main.ts", "secrets/index.ts", "secrets/socket.ts"]);
    for (const f of ["secrets/index.ts", "secrets/socket.ts"]) expect(readFileSync(join(root, f), "utf8")).not.toMatch(/^import (?!type).*vault/m);
    expect(readFileSync(join(root, "main.ts"), "utf8")).toMatch(/GM_VAULT[\s\S]{0,60}await import\("\.\/secrets\/vault"\)/);
  });
});

// The real bao: the fork's release unpacked in GM_TEST_BAO (the folder with `bao` and `config/`).
describe.skipIf(!REAL || process.platform === "win32")("the real bao", () => {
  test("a whole vault life: set up, remember, read, forget, with the policy's limits", async () => {
    const vdir = join(dir, "real");
    installed(vdir, REAL);
    const bao = new Bao({ dir: vdir });
    const key = await bao.setup();
    expect(key).toMatch(/^[A-Za-z0-9+/]{43}=$/);
    await bao.with(key, (a) => a.put("API_TOKEN", VALUE));
    // The vault's own limit (GH-195): a file at 5 MiB is stored and read back whole (it is base64 in the request, so ~7 MB).
    const big = Buffer.alloc(5 * 1024 * 1024, 3).toString("base64");
    await bao.with(key, (a) => a.put("BIG_FILE", big, { kind: "file", filename: "keystore.p12" }));
    expect(await bao.with(key, (a) => a.entry("BIG_FILE"))).toEqual({ value: big, kind: "file", filename: "keystore.p12" });
    await bao.with(key, (a) => a.forget("BIG_FILE"));
    expect(await bao.with(key, async (a) => [await a.get("API_TOKEN"), await a.list()])).toEqual([VALUE, ["API_TOKEN"]]);
    await bao.with(key, (a) => a.forget("API_TOKEN"));
    expect(await bao.with(key, (a) => a.list())).toEqual([]);
    await expect(bao.with("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", async () => 1)).rejects.toThrow(/wouldn't unseal/);
    // The vault's own audit log hashes values; its server log has neither the key nor a value.
    for (const f of ["audit.log", "server.log"]) for (const s of [VALUE, key]) expect(readFileSync(join(vdir, f), "utf8")).not.toContain(s);
    expect(statSync(paths(vdir).approle).mode & 0o077).toBe(0);
  }, 60000);
});

describe("the killer beside bao", () => {
  const script = () => readFileSync(join(import.meta.dir, "..", "bridge", "secrets", "vault", "bao.ts"), "utf8").match(/const KILLER = '([^\n]+)';/)![1];
  const runKiller = async (pid: number) => await Bun.spawn(["sh", "-c", script(), "sh", "1", String(pid)]).exited;

  test("it stops a process called bao at the deadline, and spares any other", async () => {
    if (process.platform === "win32") return;
    // A process called `bao` (a copy of sleep), and one that isn't.
    mkdirSync(join(dir, "x"));
    const sleep = Bun.which("sleep")!;
    copyFileSync(sleep, join(dir, "x", "bao"));
    chmodSync(join(dir, "x", "bao"), 0o755);
    const bao = Bun.spawn([join(dir, "x", "bao"), "30"]);
    const other = Bun.spawn([sleep, "30"]);
    await runKiller(other.pid);
    expect(other.exitCode).toBeNull(); // spared: not a bao
    await runKiller(bao.pid);
    await Promise.race([bao.exited, Bun.sleep(2000)]);
    expect(bao.exitCode !== null || bao.killed || bao.signalCode !== null).toBe(true);
    other.kill(9);
  });
});

// grove-vault-v2: the same boxes made hybrid (X25519 + ML-KEM-768), offered next to v1. The "phone" here is the page's own
// vaultseal.js (WebCrypto), which also speaks v2; v1 is covered above and must not change.
describe.skipIf(!FAKE_RUNS)("grove-vault-v2 through the bridge", () => {
  type H = Awaited<ReturnType<typeof bridgeWith>>;
  /** A phone's signed answer with ML-KEM: inbound boxes (`v2In`) sealed to vaultKey + vaultKey2, a one-time `back` key for what comes out. */
  async function answer(h: H, r: any, parts: { key?: string; value?: string; back?: Awaited<ReturnType<typeof page.newBoxKey>>; v2In?: boolean } = {}, over: { seal?: string; version?: string } = {}) {
    const v2In = parts.v2In ?? (parts.key !== undefined || parts.value !== undefined);
    const seal = async (v: string) => await page.sealTo(new TextEncoder().encode(v), r.vaultKey, r.id, r.nonce, v2In ? r.vaultKey2 : undefined);
    const key = parts.key === undefined ? undefined : await seal(parts.key);
    const value = parts.value === undefined ? undefined : await seal(parts.value);
    const recipient = parts.back?.publicKey;
    const recipient2 = parts.back?.kem?.publicKey;
    const signed = vaultText({
      request: r.id, op: r.op, name: r.name ?? "", nonce: r.nonce, expires: r.expires, fingerprint: r.fingerprint,
      keyHash: key ? hashOf(Buffer.from(key, "base64")) : "", valueHash: value ? hashOf(Buffer.from(value, "base64")) : "", recipient: recipient ?? "",
      ...(v2In ? { version: "grove-vault-v2" } : {}), ...(over.version ? { version: over.version } : {}), ...(recipient2 ? { recipient2 } : {}),
    });
    const sealed = over.seal ?? (v2In ? "grove-vault-v2" : undefined);
    return { t: "vault.unseal", request: r.id, device: "pixel", key, value, recipient, ...(recipient2 ? { recipient2 } : {}), ...(sealed ? { seal: sealed } : {}), signature: sign(null, Buffer.from(signed), h.p.privateKey).toString("base64") };
  }
  const dec = (b: Uint8Array) => new TextDecoder().decode(b);

  test("set up, remember, read and reveal with hybrid boxes both ways", async () => {
    const h = await bridgeWith();
    try {
      const sreq = (await h.call({ t: "vault.request", op: "setup" })).request;
      expect(Buffer.from(sreq.vaultKey2, "base64").length).toBe(1184);
      const back = await page.newBoxKey();
      expect(back.kem).toBeTruthy();
      const set = await h.call(await answer(h, sreq, { back }));
      expect(set).toMatchObject({ t: "vault.result", op: "setup", ok: true, seal: "grove-vault-v2" });
      const key = dec(await page.openBox(set.key, back, sreq.id, sreq.nonce, set.seal));
      expect(key).toBe(UNSEAL_KEY);
      expect(set.key).not.toContain(UNSEAL_KEY);

      const store = (await h.call({ t: "vault.request", op: "store", name: "API_TOKEN" })).request;
      expect(await h.call(await answer(h, store, { key, value: VALUE }))).toMatchObject({ t: "vault.result", op: "store", ok: true, name: "API_TOKEN" });

      const reveal = (await h.call({ t: "vault.request", op: "reveal", name: "API_TOKEN" })).request;
      const rback = await page.newBoxKey();
      const shown = await h.call(await answer(h, reveal, { key, back: rback }));
      expect(shown).toMatchObject({ ok: true, seal: "grove-vault-v2" });
      expect(dec(await page.openBox(shown.value, rback, reveal.id, reveal.nonce, shown.seal))).toBe(VALUE);
      expect(JSON.stringify(shown)).not.toContain(VALUE);

      const read = ask(h.socketPath, { op: "vault-read", name: "API_TOKEN", reason: "deploy", pid: 4242 });
      const rr = await h.pending((r) => r.kind === "vault" && r.op === "read");
      expect(await h.call(await answer(h, rr, { key }))).toMatchObject({ ok: true, op: "read" });
      expect(await read).toEqual({ ok: true, value: VALUE });
    } finally {
      h.close();
    }
  });

  test("a v1 answer to a request that offered v2 still works, and a v1 recipient is answered v1", async () => {
    const h = await bridgeWith();
    try {
      const sreq = (await h.call({ t: "vault.request", op: "setup" })).request;
      expect(sreq.vaultKey2).toBeTruthy();
      const out = await h.call({ t: "vault.unseal", ...h.p.unseal(sreq, { recipient: true }) });
      expect(out).toMatchObject({ ok: true, op: "setup" });
      expect(out.seal).toBeUndefined();
      expect(openFor(out.key, h.p.recipientPriv, h.p.recipientPub, sreq.id, sreq.nonce)?.toString()).toBe(UNSEAL_KEY);
    } finally {
      h.close();
    }
  });

  test("a v2 answer is refused when it isn't signed as v2, is for another seal, or carries a bad key", async () => {
    const h = await bridgeWith();
    try {
      const back = await page.newBoxKey();
      const setup = (await h.call({ t: "vault.request", op: "setup" })).request;
      const key = dec(await page.openBox((await h.call(await answer(h, setup, { back }))).key, back, setup.id, setup.nonce, "grove-vault-v2"));
      const store = (await h.call({ t: "vault.request", op: "store", name: "API_TOKEN" })).request;
      // v2 boxes under a v1-labelled signature, an unknown seal, and a malformed recipient2: each refused, the request still waiting.
      expect(await h.call(await answer(h, store, { key, value: VALUE }, { version: "grove-vault-v1" }))).toMatchObject({ t: "error", message: expect.stringContaining("signature") });
      expect(await h.call(await answer(h, store, { key, value: VALUE }, { seal: "grove-vault-v3" }))).toMatchObject({ t: "error", message: expect.stringContaining("didn't offer") });
      const bad = await answer(h, store, { key, value: VALUE });
      expect(await h.call({ ...bad, recipient2: Buffer.alloc(1184, 1).toString("base64") })).toMatchObject({ t: "error", message: expect.stringContaining("recipient2") });
      // A v2 box presented without `seal` is read as v1 and doesn't open: nothing is stored.
      const noSeal = { ...(await answer(h, store, { key, value: VALUE })), seal: undefined };
      expect((await h.call(noSeal)).t).toBe("error");
      expect(await h.call(await answer(h, store, { key, value: VALUE }))).toMatchObject({ ok: true, op: "store" });
    } finally {
      h.close();
    }
  });

  test("the vector in protocol/v1/vectors matches the bridge and the page byte for byte", async () => {
    const v = JSON.parse(readFileSync(join(import.meta.dir, "..", "protocol", "v1", "vectors", "vault-v2.json"), "utf8"));
    const subtle = crypto.subtle as any;
    const mine = {
      privateKey: await subtle.importKey("pkcs8", Buffer.concat([Buffer.from("302e020100300506032b656e04220420", "hex"), Buffer.from(v.recipientPrivateKey, "base64")]), { name: "X25519" }, false, ["deriveBits"]),
      publicKey: v.recipient,
      kem: { privateKey: await subtle.importKey("raw-seed", Buffer.from(v.recipient2Seed, "base64"), { name: "ML-KEM-768" }, false, ["decapsulateBits"]), publicKey: v.recipient2 },
    };
    expect(new TextDecoder().decode(await page.openBox(v.box, mine, v.request, v.nonce, v.seal))).toBe(v.plaintext);
    expect(fingerprintOf(Buffer.from(v.recipient, "base64"))).toBe(v.fingerprint);
    expect(vaultText({ request: v.request, op: v.op, name: v.name, nonce: v.nonce, expires: v.expires, fingerprint: v.fingerprint, keyHash: "", valueHash: "", recipient: v.recipient, version: v.seal, recipient2: v.recipient2 })).toBe(v.signedText);
    const dev = createPublicKey({ key: Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), Buffer.from(v.devicePublicKey, "base64")]), format: "der", type: "spki" });
    expect(verify(null, Buffer.from(v.signedText), dev, Buffer.from(v.signature, "base64"))).toBe(true);
  });
});
