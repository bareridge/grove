// The secret broker: a request waits for a signed approval from a paired phone, and the value
// reaches only the asking process. Forged, replayed, late and altered approvals are refused,
// and no value appears in the audit trail, the log or what phones are sent.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createCipheriv, createDecipheriv, createHash, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, randomBytes, sign, verify, type KeyObject } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync, chmodSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Broker, DENY_UNSIGNED, type AuditEntry, type PendingRequest } from "../bridge/secrets/broker";
import { fingerprint, hashOf, inputText } from "../bridge/secrets/input";
import { approvalText, DeviceKeys } from "../bridge/secrets/keys";
import { opReader } from "../bridge/secrets/op";
import { startBridge } from "../bridge/server";
import { secrets } from "../bridge/secrets";
import { listenSecrets, peerOf } from "../bridge/secrets/socket";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const SECRET = "hunter2-not-a-real-secret";
const REF = "op://Grove/github/token";

/** A phone: an Ed25519 key pair whose public half is registered. */
function phone() {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const raw = publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
  const answer = (r: PendingRequest, decision = "approve", scope = "once", over: Partial<Parameters<typeof approvalText>[0]> = {}, key: KeyObject = privateKey) => ({
    request: r.id,
    decision,
    scope,
    signature: sign(null, Buffer.from(approvalText({ request: r.id, ref: r.ref, nonce: r.nonce, expires: r.expires, decision, scope, ...over })), key).toString("base64"),
  });
  return { raw, answer, privateKey };
}

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-secrets-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

async function setup(over: { ttlMs?: number; grantMs?: number; inputTtlMs?: number } = {}) {
  let t = 1_000_000;
  const keys = new DeviceKeys(join(dir, "devices.json"), () => t);
  const p = phone();
  const { code } = keys.newCode();
  expect(await keys.register({ code, device: "pixel", name: "Pixel", publicKey: p.raw })).toBeNull();
  const audit: AuditEntry[] = [];
  const changes: PendingRequest[][] = [];
  const reads: string[] = [];
  const broker = new Broker({
    keys,
    machine: "node",
    vault: "Grove",
    now: () => t,
    audit: (e) => void audit.push(e),
    onChange: (pending) => void changes.push(pending),
    readSecret: async (ref) => (reads.push(ref), SECRET),
    ...over,
  });
  const ask = (worktree = "repo/GH-5-x", ref = REF) => broker.request({ ref, reason: "deploy", worktree, agent: "claude", command: "claude" });
  return { keys, p, broker, audit, changes, reads, ask, advance: (ms: number) => void (t += ms), phoneKeys: p };
}

describe("device keys", () => {
  test("a pairing code works once, and only before it lapses", async () => {
    let t = 0;
    const keys = new DeviceKeys(join(dir, "d.json"), () => t);
    const p = phone();
    expect(await keys.register({ code: "00000000", device: "a", publicKey: p.raw })).toMatch(/pairing code/);
    const { code } = keys.newCode();
    expect(await keys.register({ code, device: "a", publicKey: "not a key" })).toMatch(/Ed25519/);
    // The bad key spent the code.
    expect(await keys.register({ code, device: "a", publicKey: p.raw })).toMatch(/pairing code/);
    const second = keys.newCode();
    t += 6 * 60000;
    expect(await keys.register({ code: second.code, device: "a", publicKey: p.raw })).toMatch(/pairing code/);
    const third = keys.newCode();
    expect(await keys.register({ code: third.code, device: "a", publicKey: p.raw })).toBeNull();
    expect(keys.newCode() && (await keys.register({ code: keys.newCode().code, device: "a", publicKey: p.raw }))).toMatch(/already registered/);
  });

  test("keeps public keys only, in a file that loads again", async () => {
    const keys = new DeviceKeys(join(dir, "d.json"));
    const p = phone();
    await keys.register({ code: keys.newCode().code, device: "a", name: "A", publicKey: p.raw });
    const again = new DeviceKeys(join(dir, "d.json"));
    await again.load();
    expect(again.list.map((d) => d.id)).toEqual(["a"]);
    expect(readFileSync(join(dir, "d.json"), "utf8")).not.toContain("PRIVATE");
    if (process.platform !== "win32") expect(statSync(join(dir, "d.json")).mode & 0o077).toBe(0);
  });
});

describe("the broker", () => {
  test("a signed approval releases the value to the asker, once", async () => {
    const s = await setup();
    const r = s.ask();
    const [req] = s.broker.pending();
    expect(req).toMatchObject({ ref: REF, worktree: "repo/GH-5-x", agent: "claude", machine: "node", expires: 1_000_000 + 120000 });
    expect(JSON.stringify(req)).not.toContain(SECRET);
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req) })).toBeNull();
    expect(await r.done).toEqual({ ok: true, value: SECRET });
    expect(s.reads).toEqual([REF]);
    expect(s.broker.pending()).toEqual([]);
    // The same answer again is a replay: the request is spent.
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req) })).toMatch(/isn't waiting/);
    expect(s.reads.length).toBe(1);
    // Asking again asks again.
    s.ask();
    expect(s.broker.pending().length).toBe(1);
  });

  test("a forged approval is refused: wrong key, altered fields, unknown device, unsigned", async () => {
    const s = await setup();
    const r = s.ask();
    const [req] = s.broker.pending();
    const other = phone();
    const cases: [string, any][] = [
      ["wrong key", { device: "pixel", ...s.p.answer(req, "approve", "once", {}, other.privateKey) }],
      ["other ref signed", { device: "pixel", ...s.p.answer(req, "approve", "once", { ref: "op://Grove/other/field" }) }],
      ["other nonce signed", { device: "pixel", ...s.p.answer(req, "approve", "once", { nonce: "x" }) }],
      ["other expiry signed", { device: "pixel", ...s.p.answer(req, "approve", "once", { expires: req.expires + 1 }) }],
      ["signed deny, sent approve", { device: "pixel", ...s.p.answer(req, "deny"), decision: "approve" }],
      ["signed once, sent worktree", { device: "pixel", ...s.p.answer(req, "approve", "once"), scope: "worktree" }],
      ["unknown device", { device: "nobody", ...s.p.answer(req) }],
      ["no signature", { device: "pixel", request: req.id, decision: "approve" }],
      ["junk signature", { device: "pixel", request: req.id, decision: "approve", signature: "AAAA" }],
    ];
    for (const [name, m] of cases) expect({ name, err: await s.broker.decide(m) }).toEqual({ name, err: expect.any(String) });
    expect(s.reads).toEqual([]);
    expect(s.broker.pending().length).toBe(1);
    // The right answer still works after all that.
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req) })).toBeNull();
    expect((await r.done).ok).toBe(true);
  });

  test("an answer for another request's id, or for a lapsed one, is refused", async () => {
    const s = await setup();
    const a = s.ask("repo/a");
    const b = s.ask("repo/b");
    const [ra, rb] = s.broker.pending();
    // a's signature, sent for b's id.
    const wrong = { ...s.p.answer(ra), request: rb.id };
    expect(await s.broker.decide({ device: "pixel", ...wrong })).toMatch(/signature/);
    // Past the expiry the answer is late, even from the right phone.
    s.advance(121000);
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(ra) })).toMatch(/lapsed/);
    expect(s.reads).toEqual([]);
    void a;
    void b;
  });

  test("no answer is a denial", async () => {
    const s = await setup({ ttlMs: 30 });
    const r = s.ask();
    expect(await r.done).toEqual({ ok: false, error: "Nobody approved it in time." });
    expect(s.broker.pending()).toEqual([]);
    expect(s.audit.map((e) => e.event)).toEqual(["requested", "expired"]);
    expect(s.reads).toEqual([]);
  });

  test("a signed denial denies", async () => {
    const s = await setup();
    const r = s.ask();
    const [req] = s.broker.pending();
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req, "deny") })).toBeNull();
    expect(await r.done).toEqual({ ok: false, error: "Denied." });
    expect(s.reads).toEqual([]);
  });

  test("a deny with a missing or wrong signature says it is still waiting, and a signed one settles it", async () => {
    const s = await setup();
    const r = s.ask();
    const [req] = s.broker.pending();
    const other = phone();
    const bad = [{ ...s.p.answer(req, "deny"), signature: undefined }, s.p.answer(req, "deny", "once", {}, other.privateKey), s.p.answer(req, "deny", "once", { ref: "op://Grove/other" })];
    for (const m of bad) {
      const err = await s.broker.decide({ device: "pixel", ...m });
      expect(err).toBe(DENY_UNSIGNED);
      expect(err).not.toMatch(/doesn.t match/);
      expect(err).toMatch(/signature/); // grove-mobile retries a deny with a signature when the refusal says "signature"
    }
    expect(s.broker.pending()).toHaveLength(1);
    // An approve with a bad signature keeps the plain wording.
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req, "approve", "once", {}, other.privateKey) })).toMatch(/signature doesn't match/);
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req, "deny") })).toBeNull();
    expect(await r.done).toEqual({ ok: false, error: "Denied." });
  });

  test("a worktree-scope approval lets that ref through for that worktree only, until it lapses", async () => {
    const s = await setup({ grantMs: 1000 });
    const r = s.ask("repo/a");
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(s.broker.pending()[0], "approve", "worktree") })).toBeNull();
    expect((await r.done).ok).toBe(true);
    const again = s.ask("repo/a");
    expect(await again.done).toEqual({ ok: true, value: SECRET });
    expect(s.broker.pending()).toEqual([]);
    expect(s.audit.at(-1)?.event).toBe("granted");
    s.ask("repo/b"); // another worktree
    s.ask("repo/a", "op://Grove/github/other"); // another ref
    expect(s.broker.pending().length).toBe(2);
    s.advance(1500);
    s.ask("repo/a"); // the grant ran out
    expect(s.broker.pending().length).toBe(3);
  });

  test("a worktree scope with no worktree is refused", async () => {
    const s = await setup();
    s.ask("");
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(s.broker.pending()[0], "approve", "worktree") })).toMatch(/no worktree/);
  });

  test("refuses a reference outside the vault, a malformed one, and any ask with no phone paired or when off", async () => {
    const s = await setup();
    expect(await s.ask("repo/a", "op://Other/x/y").done).toEqual({ ok: false, error: expect.stringContaining("Grove vault") });
    expect(await s.ask("repo/a", "op://Grove/x").done).toEqual({ ok: false, error: expect.stringContaining("op://<vault>") });
    expect(await s.ask("repo/a", "$(rm -rf /)").done).toMatchObject({ ok: false });
    expect(await s.ask("repo/a", "op://Grove/a b/c").done).toMatchObject({ ok: false });
    const empty = new Broker({ keys: new DeviceKeys(join(dir, "none.json")), machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => SECRET });
    expect(await empty.request({ ref: REF, reason: "", worktree: "", agent: "", command: "" }).done).toEqual({ ok: false, error: expect.stringContaining("No phone is paired") });
    const off = new Broker({ keys: s.keys, machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => SECRET, enabled: () => false });
    expect(await off.request({ ref: REF, reason: "", worktree: "", agent: "", command: "" }).done).toEqual({ ok: false, error: expect.stringContaining("switched off") });
    expect(s.reads).toEqual([]);
  });

  test("a request whose asker went away is dropped", async () => {
    const s = await setup();
    const r = s.ask();
    r.cancel();
    expect(await r.done).toMatchObject({ ok: false });
    expect(s.broker.pending()).toEqual([]);
  });

  test("a failed read says so without a value, and the audit trail never holds one", async () => {
    const s = await setup();
    const failing = new Broker({
      keys: s.keys, machine: "n", vault: "Grove", audit: (e) => void s.audit.push(e), onChange: () => {},
      readSecret: async () => { throw new Error("item not found"); },
    });
    const r = failing.request({ ref: REF, reason: "x", worktree: "w/x", agent: "claude", command: "c" });
    expect(await failing.decide({ device: "pixel", ...s.p.answer(failing.pending()[0]) })).toBeNull();
    expect(await r.done).toEqual({ ok: false, error: "1Password couldn't read that: item not found" });
    // A good flow too, then look at everything recorded.
    const ok = s.ask();
    await s.broker.decide({ device: "pixel", ...s.p.answer(s.broker.pending()[0]) });
    await ok.done;
    expect(JSON.stringify(s.audit)).not.toContain(SECRET);
    expect(JSON.stringify(s.changes)).not.toContain(SECRET);
    expect(s.audit.map((e) => e.event)).toContain("approved");
    expect(s.audit.find((e) => e.event === "approved")?.device).toBe("pixel");
  });
});

describe("reading with op", () => {
  test("hands the token to op through its environment, never its arguments", async () => {
    const file = join(dir, "token");
    writeFileSync(file, "ops_faketoken\n", { mode: 0o600 });
    const seen: { args: string[]; env: Record<string, string> }[] = [];
    const read = opReader(file, async (args, env) => (seen.push({ args, env }), SECRET));
    expect(await read(REF)).toBe(SECRET);
    expect(seen).toEqual([{ args: ["read", "--no-newline", REF], env: { OP_SERVICE_ACCOUNT_TOKEN: "ops_faketoken" } }]);
  });

  test("says what is missing: no token file, an empty one, one other users can read", async () => {
    const run = async () => SECRET;
    await expect(opReader(join(dir, "nope"), run)(REF)).rejects.toThrow(/no 1Password service account token/);
    const file = join(dir, "token");
    writeFileSync(file, "\n", { mode: 0o600 });
    await expect(opReader(file, run)(REF)).rejects.toThrow(/empty/);
    if (process.platform !== "win32") {
      writeFileSync(file, "ops_x", { mode: 0o600 });
      chmodSync(file, 0o644);
      await expect(opReader(file, run)(REF)).rejects.toThrow(/chmod 600/);
    }
  });
});

describe("the request socket", () => {
  const ask = (path: string, msg: unknown) =>
    new Promise<any>((resolve, reject) => {
      const c = connect(path);
      let buf = "";
      c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
      c.on("data", (d) => (buf += d));
      c.on("end", () => resolve(JSON.parse(buf)));
      c.on("error", reject);
    });

  test("peerOf reads this process from /proc, and refuses a bad pid", () => {
    if (process.platform !== "linux") return;
    expect(peerOf(process.pid, "/ignored")).toMatchObject({ pid: process.pid, cwd: process.cwd() });
    expect(peerOf(0, "/")).toBeNull();
    expect(peerOf("1", "/")).toBeNull();
    expect(peerOf(1, "/")).toBeNull(); // init isn't this user's (unless this test runs as root)
  });

  test("end to end through a real bridge: request on the socket, pending and a push for the phone, signed approval, value back", async () => {
    const fake = await startFakeHerdr({ panes: [] });
    const p = phone();
    const notices: any[] = [];
    const logs: string[] = [];
    const log = console.log;
    console.log = (l: string) => void logs.push(String(l));
    const socketPath = join(dir, "run", "secrets.sock");
    const b = startBridge({
      host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [secrets({ dir, socketPath, op: true, notify: (n) => void notices.push(n), readSecret: async () => SECRET, peer: (pid) => ({ pid: pid as number, cwd: join("home", "u", "dev", "repo", "GH-5-x"), command: "claude" }) })],
    });
    await b.ready;
    try {
      const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
      const msgs: any[] = [];
      ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      const next = async (pred: (m: any) => boolean) => {
        for (let i = 0; i < 300; i++) {
          const j = msgs.findIndex(pred);
          if (j >= 0) return msgs.splice(j, 1)[0];
          await Bun.sleep(10);
        }
        throw new Error("timed out");
      };
      expect((await next((m) => m.t === "bridge")).bridge.extensions).toEqual(["secrets"]);
      // Windows can't stat a socket file (EACCES) and has no mode bits: its folder under the user's profile is the guard there.
      if (process.platform !== "win32") expect(statSync(socketPath).mode & 0o077).toBe(0);

      // Nobody is paired yet: refused.
      expect(await ask(socketPath, { op: "read", ref: REF, reason: "r", pid: 4242 })).toMatchObject({ ok: false, error: expect.stringContaining("No phone is paired") });

      // Pair the phone: a code from the socket, registered over the WebSocket. A wrong code fails.
      const { code } = await ask(socketPath, { op: "pair" });
      ws.send(JSON.stringify({ t: "secrets.register", id: 1, code: "99999999", device: "pixel", publicKey: p.raw }));
      expect((await next((m) => m.id === 1)).t).toBe("error");
      ws.send(JSON.stringify({ t: "secrets.register", id: 2, code, device: "pixel", name: "Pixel", publicKey: p.raw }));
      expect(await next((m) => m.id === 2)).toEqual({ t: "ok", id: 2 });

      ws.send(JSON.stringify({ t: "secrets.watch", id: 3 }));
      expect((await next((m) => m.t === "secrets.pending")).requests).toEqual([]);
      expect((await next((m) => m.id === 3)).t).toBe("ok");

      const answer = ask(socketPath, { op: "read", ref: REF, reason: "needs the token", pid: 4242 });
      const pending = (await next((m) => m.t === "secrets.pending" && m.requests.length === 1)).requests[0];
      expect(pending).toMatchObject({ ref: REF, reason: "needs the token", worktree: "repo/GH-5-x", command: "claude" });
      expect(notices).toHaveLength(1);
      expect(notices[0]).toMatchObject({ kind: "waiting", what: "secret requested", title: "Secret requested: repo/GH-5-x" });
      expect(JSON.stringify(notices)).not.toContain("needs the token");

      // A forged answer first, then the real one.
      const bad = p.answer(pending, "approve", "once", {}, phone().privateKey);
      ws.send(JSON.stringify({ t: "secrets.decide", id: 4, device: "pixel", ...bad }));
      expect((await next((m) => m.id === 4)).t).toBe("error");
      ws.send(JSON.stringify({ t: "secrets.decide", id: 5, device: "pixel", ...p.answer(pending) }));
      expect(await next((m) => m.id === 5)).toEqual({ t: "ok", id: 5 });
      expect(await answer).toEqual({ ok: true, value: SECRET });
      expect((await next((m) => m.t === "secrets.pending" && m.requests.length === 0)).requests).toEqual([]);

      // The value went to the asker only: not to the phone's connection, the notices, the log or the audit trail.
      expect(JSON.stringify(msgs)).not.toContain(SECRET);
      expect(JSON.stringify(notices)).not.toContain(SECRET);
      expect(logs.join("\n")).not.toContain(SECRET);
      expect(readFileSync(join(dir, "audit.log"), "utf8")).not.toContain(SECRET);
      expect(readFileSync(join(dir, "audit.log"), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l).event)).toContain("approved");
      ws.close();
    } finally {
      console.log = log;
      b.stop();
      fake.close();
    }
    expect(existsSync(socketPath)).toBe(false);
  });
});


// ---- Secure input: a value typed on the phone, sealed to the asker, relayed as ciphertext ----

const SPKI_X25519 = Buffer.from("302a300506032b656e032100", "hex");
const PKCS8_X25519 = Buffer.from("302e020100300506032b656e04220420", "hex");

/** The asking process (grove): a fresh X25519 pair; it alone can open what the phone seals. */
function asker() {
  const { publicKey, privateKey } = generateKeyPairSync("x25519");
  const pub = publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  const priv = privateKey.export({ format: "der", type: "pkcs8" }).subarray(-32);
  return {
    pubkey: pub.toString("base64"),
    open(r: { id: string; nonce: string }, ciphertext: string): string {
      return this.openRaw(r, ciphertext).toString("utf8");
    },
    openRaw(r: { id: string; nonce: string }, ciphertext: string): Buffer {
      const b = Buffer.from(ciphertext, "base64");
      const epk = b.subarray(0, 32), iv = b.subarray(32, 44), sealed = b.subarray(44);
      const shared = diffieHellman({ privateKey: createPrivateKey({ key: Buffer.concat([PKCS8_X25519, priv]), format: "der", type: "pkcs8" }), publicKey: createPublicKey({ key: Buffer.concat([SPKI_X25519, epk]), format: "der", type: "spki" }) });
      const key = Buffer.from(hkdfSync("sha256", shared, Buffer.concat([epk, pub]), `grove-input-v1\n${r.id}`, 32));
      const d = createDecipheriv("aes-256-gcm", key, iv);
      d.setAAD(Buffer.from(`${r.id}\n${r.nonce}`));
      d.setAuthTag(sealed.subarray(-16));
      return Buffer.concat([d.update(sealed.subarray(0, -16)), d.final()]);
    },
  };
}

/** The phone side of an input: seals `value` to the request's key and signs it with its device key. */
function provide(p: ReturnType<typeof phone>, r: PendingRequest, value: string | Buffer, over: { key?: KeyObject; hashOf?: string; nonce?: string; file?: { kind: "file"; filename: string }; signedFile?: { kind: "file"; filename: string } | null } = {}) {
  const raw = Buffer.from(r.pubkey!, "base64");
  const e = generateKeyPairSync("x25519");
  const epk = e.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  const shared = diffieHellman({ privateKey: e.privateKey, publicKey: createPublicKey({ key: Buffer.concat([SPKI_X25519, raw]), format: "der", type: "spki" }) });
  const key = Buffer.from(hkdfSync("sha256", shared, Buffer.concat([epk, raw]), `grove-input-v1\n${r.id}`, 32));
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", key, iv);
  c.setAAD(Buffer.from(`${r.id}\n${r.nonce}`));
  const bytes = Buffer.concat([epk, iv, c.update(typeof value === "string" ? Buffer.from(value, "utf8") : value), c.final(), c.getAuthTag()]);
  const text = inputText({ request: r.id, name: r.name!, nonce: over.nonce ?? r.nonce, expires: r.expires, fingerprint: r.fingerprint!, ciphertextHash: over.hashOf ?? hashOf(bytes), file: over.signedFile === undefined ? (over.file ?? null) : over.signedFile });
  return { request: r.id, ciphertext: bytes.toString("base64"), ...(over.file ?? {}), signature: sign(null, Buffer.from(text), over.key ?? p.privateKey).toString("base64") };
}

describe("files as secrets", () => {
  const FILE = Buffer.concat([Buffer.from("-----BEGIN KEY-----\n"), Buffer.from([0, 1, 2, 255, 254]), Buffer.from("\n-----END KEY-----\n")]);
  const meta = { kind: "file" as const, filename: "app-key.pem" };
  const input = async (want?: string) => {
    const s = await setup();
    const a = asker();
    const r = s.broker.ask({ name: "APP_KEY", label: "App key", reason: "deploy", pubkey: a.pubkey, want, worktree: "repo/GH-5-x", agent: "claude", command: "grove secret run" });
    return { ...s, a, r, req: s.broker.pending()[0] };
  };

  test("a binary file round trips byte for byte, with its name, and the bridge never holds it", async () => {
    const s = await input();
    const msg = provide(s.p, s.req, FILE, { file: meta });
    expect(s.broker.provide({ device: "pixel", ...msg })).toBeNull();
    const out = (await s.r.done) as any;
    expect(out).toMatchObject({ ok: true, kind: "file", filename: "app-key.pem" });
    expect(s.a.openRaw(s.req, out.ciphertext).equals(FILE)).toBe(true);
    // No file name or byte in the audit trail or what phones see.
    expect(JSON.stringify(s.audit)).not.toContain("app-key");
    expect(JSON.stringify(s.changes)).not.toContain("app-key");
  });

  test("a text file sealed as a file also round trips; text without kind is as before", async () => {
    const s = await input();
    expect(s.broker.provide({ device: "pixel", ...provide(s.p, s.req, "plain text\n", { file: meta }) })).toBeNull();
    const out = (await s.r.done) as any;
    expect(s.a.open(s.req, out.ciphertext)).toBe("plain text\n");
    const t = await input();
    expect(t.broker.provide({ device: "pixel", ...provide(t.p, t.req, SECRET) })).toBeNull();
    expect(await t.r.done).not.toHaveProperty("kind");
  });

  test("the 5 MiB limit: a file at the limit is taken, one byte over is refused; a text value stays at 4096", async () => {
    const s = await input();
    expect(s.broker.provide({ device: "pixel", ...provide(s.p, s.req, Buffer.alloc(5 * 1024 * 1024 + 1, 7), { file: meta }) })).toMatch(/at most 5 MiB/);
    expect(s.broker.provide({ device: "pixel", ...provide(s.p, s.req, Buffer.alloc(5 * 1024 * 1024, 7), { file: meta }) })).toBeNull();
    const t = await input();
    expect(t.broker.provide({ device: "pixel", ...provide(t.p, t.req, "x".repeat(4097)) })).toMatch(/isn't a sealed value/);
    expect(t.broker.provide({ device: "pixel", ...provide(t.p, t.req, "x".repeat(4096)) })).toBeNull();
  });

  test("kind and name are signed: a relay can't turn text into a file, strip it, or rename it", async () => {
    const s = await input();
    const good = provide(s.p, s.req, FILE, { file: meta });
    expect(s.broker.provide({ device: "pixel", ...good, filename: "other.pem" })).toMatch(/signature/);
    const { kind: _k, filename: _f, ...stripped } = good as any;
    expect(s.broker.provide({ device: "pixel", ...stripped })).toMatch(/signature/);
    const text = provide(s.p, s.req, "text");
    expect(s.broker.provide({ device: "pixel", ...text, ...meta })).toMatch(/signature/);
    expect(s.broker.pending().length).toBe(1);
  });

  test("bad kinds and names are refused", async () => {
    const s = await input();
    for (const f of ["", "a/b", "..", ".", "a\\b", "bad\u0000", "x".repeat(256)]) expect(s.broker.provide({ device: "pixel", ...provide(s.p, s.req, FILE, { file: { kind: "file", filename: f } }) })).toMatch(/base name/);
    expect(s.broker.provide({ device: "pixel", ...provide(s.p, s.req, FILE), kind: "dir", filename: "a" })).toMatch(/kind is "file"/);
    expect(s.broker.provide({ device: "pixel", ...provide(s.p, s.req, FILE), filename: "a" })).toMatch(/kind is "file"/);
  });

  test("an asker's want: file is shown to phones", async () => {
    expect((await input("file")).req.want).toBe("file");
    expect((await input()).req.want).toBeUndefined();
    expect((await input("other")).req.want).toBeUndefined();
  });

  test("the vector in protocol/v1/vectors matches the bridge byte for byte", () => {
    const v = JSON.parse(readFileSync(join(import.meta.dir, "..", "protocol", "v1", "vectors", "secret-file.json"), "utf8"));
    const ct = Buffer.from(v.ciphertext, "base64");
    expect(hashOf(ct)).toBe(v.ciphertextSha256);
    expect(inputText({ request: v.request, name: v.name, nonce: v.nonce, expires: v.expires, fingerprint: v.fingerprint, ciphertextHash: v.ciphertextSha256, file: { kind: "file", filename: v.filename } })).toBe(v.signedText);
    const pub = createPublicKey({ key: Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), Buffer.from(v.devicePublicKey, "base64")]), format: "der", type: "spki" });
    expect(verify(null, Buffer.from(v.signedText), pub, Buffer.from(v.signature, "base64"))).toBe(true);
    const a = Buffer.from(v.askerPrivateKey, "base64"), askerPub = Buffer.from(v.askerPublicKey, "base64");
    const shared = diffieHellman({ privateKey: createPrivateKey({ key: Buffer.concat([PKCS8_X25519, a]), format: "der", type: "pkcs8" }), publicKey: createPublicKey({ key: Buffer.concat([SPKI_X25519, ct.subarray(0, 32)]), format: "der", type: "spki" }) });
    const key = Buffer.from(hkdfSync("sha256", shared, Buffer.concat([ct.subarray(0, 32), askerPub]), `grove-input-v1\n${v.request}`, 32));
    const d = createDecipheriv("aes-256-gcm", key, ct.subarray(32, 44));
    d.setAAD(Buffer.from(`${v.request}\n${v.nonce}`));
    d.setAuthTag(ct.subarray(-16));
    expect(Buffer.concat([d.update(ct.subarray(44, -16)), d.final()]).toString("base64")).toBe(v.fileBase64);
  });
});

describe("secure input", () => {
  const input = async (over: { inputTtlMs?: number } = {}) => {
    const s = await setup(over);
    const a = asker();
    const ask = (name = "TOKEN", pubkey = a.pubkey) => s.broker.ask({ name, label: "API token", reason: "deploy", pubkey, worktree: "repo/GH-5-x", agent: "claude", command: "grove secret run" });
    return { ...s, a, ask };
  };

  test("the phone's value reaches the asker sealed, and the bridge never holds it", async () => {
    const s = await input();
    const r = s.ask();
    const [req] = s.broker.pending();
    expect(req).toMatchObject({ kind: "input", ref: "", name: "TOKEN", label: "API token", pubkey: s.a.pubkey, fingerprint: fingerprint(Buffer.from(s.a.pubkey, "base64")), expires: 1_000_000 + 300000 });
    expect(req.fingerprint).toMatch(/^[0-9A-F]{4}(-[0-9A-F]{4}){3}$/);
    const msg = provide(s.p, req, SECRET);
    // Nothing the bridge was given carries the plaintext.
    expect(JSON.stringify(msg)).not.toContain(SECRET);
    expect(s.broker.provide({ device: "pixel", ...msg })).toBeNull();
    const out = await r.done;
    expect(out).toMatchObject({ ok: true, device: "pixel", fingerprint: req.fingerprint, request: req.id, nonce: req.nonce });
    expect(s.a.open(req, (out as any).ciphertext)).toBe(SECRET);
    expect(JSON.stringify(out)).not.toContain(SECRET);
    expect(JSON.stringify(s.audit)).not.toContain(SECRET);
    expect(JSON.stringify(s.changes)).not.toContain(SECRET);
    expect(s.audit.map((e) => e.event)).toEqual(["requested", "provided"]);
    expect(s.audit[1]).toMatchObject({ name: "TOKEN", device: "pixel" });
    expect(s.broker.pending()).toEqual([]);
    expect(s.reads).toEqual([]); // 1Password was never asked
  });

  test("another process's key can't open it", async () => {
    const s = await input();
    const r = s.ask();
    const [req] = s.broker.pending();
    s.broker.provide({ device: "pixel", ...provide(s.p, req, SECRET) });
    const { ciphertext } = (await r.done) as any;
    expect(() => asker().open(req, ciphertext)).toThrow();
  });

  test("a replayed provide, or one for a spent or unknown request, is refused", async () => {
    const s = await input();
    const r = s.ask();
    const [req] = s.broker.pending();
    const msg = provide(s.p, req, SECRET);
    expect(s.broker.provide({ device: "pixel", ...msg })).toBeNull();
    await r.done;
    expect(s.broker.provide({ device: "pixel", ...msg })).toMatch(/isn't waiting/);
    expect(s.broker.provide({ device: "pixel", ...msg, request: "nope" })).toMatch(/isn't waiting/);
  });

  test("a wrong signature is refused: wrong key, altered ciphertext, other nonce, other request's, unknown device, none", async () => {
    const s = await input();
    const r = s.ask();
    s.ask("OTHER");
    const [req, other] = s.broker.pending();
    const good = provide(s.p, req, SECRET);
    const swapped = provide(s.p, req, "different value");
    const cases: [string, any][] = [
      ["wrong key", { device: "pixel", ...provide(s.p, req, SECRET, { key: phone().privateKey }) }],
      ["ciphertext swapped after signing", { device: "pixel", ...good, ciphertext: swapped.ciphertext }],
      ["other nonce signed", { device: "pixel", ...provide(s.p, req, SECRET, { nonce: "x" }) }],
      ["hash of other bytes", { device: "pixel", ...provide(s.p, req, SECRET, { hashOf: "0".repeat(64) }) }],
      ["signed for the other request", { device: "pixel", ...good, request: other.id }],
      ["unknown device", { device: "nobody", ...good }],
      ["no signature", { device: "pixel", request: req.id, ciphertext: good.ciphertext }],
      ["not a ciphertext", { device: "pixel", ...good, ciphertext: "AAAA" }],
      ["not base64", { device: "pixel", ...good, ciphertext: "!!!" + good.ciphertext }],
      ["not a string", { device: "pixel", ...good, ciphertext: 7 }],
    ];
    for (const [name, m] of cases) expect({ name, err: s.broker.provide(m) }).toEqual({ name, err: expect.any(String) });
    expect(s.broker.pending().length).toBe(2);
    expect(s.broker.provide({ device: "pixel", ...good })).toBeNull();
    expect((await r.done).ok).toBe(true);
  });

  test("a late provide is refused, and no answer is a denial", async () => {
    const s = await input();
    const r = s.ask();
    const [req] = s.broker.pending();
    s.advance(300001);
    expect(s.broker.provide({ device: "pixel", ...provide(s.p, req, SECRET) })).toMatch(/lapsed/);
    const t = await input({ inputTtlMs: 30 });
    const late = t.ask();
    expect(await late.done).toEqual({ ok: false, error: "Nobody approved it in time." });
    expect(t.audit.map((e) => e.event)).toEqual(["requested", "expired"]);
    s.broker.stop();
    expect(await r.done).toMatchObject({ ok: false });
  });

  test("a signed denial denies; an approve without a value, or a provide to a 1Password request, is refused", async () => {
    const s = await input();
    const r = s.ask();
    const [req] = s.broker.pending();
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req, "approve") })).toMatch(/secrets\.provide/);
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req, "deny") })).toBeNull();
    expect(await r.done).toEqual({ ok: false, error: "Denied." });
    expect(s.audit.find((e) => e.event === "denied")).toMatchObject({ name: "TOKEN", device: "pixel" });
  });

  test("a deny of an input request with a missing or wrong signature says it is still waiting", async () => {
    const s = await input();
    const r = s.ask();
    const [req] = s.broker.pending();
    const other = phone();
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req, "deny", "once", {}, other.privateKey) })).toBe(DENY_UNSIGNED);
    expect(await s.broker.decide({ device: "pixel", request: req.id, decision: "deny" })).toBe(DENY_UNSIGNED);
    expect(s.broker.pending()).toHaveLength(1);
    expect(await s.broker.decide({ device: "pixel", ...s.p.answer(req, "deny") })).toBeNull();
    expect(await r.done).toEqual({ ok: false, error: "Denied." });
  });

  test("a bad name, a bad key, no phone or switched off are refused at once", async () => {
    const s = await input();
    for (const name of ["", "1X", "A B", "A=B", "$(x)", "X".repeat(65)]) expect({ name, ok: (await s.ask(name).done).ok }).toEqual({ name, ok: false });
    expect(await s.ask("TOKEN", "short").done).toMatchObject({ ok: false, error: expect.stringContaining("X25519") });
    expect(await s.ask("TOKEN", Buffer.alloc(32).toString("base64")).done).toMatchObject({ ok: false });
    expect(s.broker.pending()).toEqual([]);
    const empty = new Broker({ keys: new DeviceKeys(join(dir, "none.json")), machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => SECRET });
    expect(await empty.ask({ name: "T", label: "", reason: "", pubkey: s.a.pubkey, worktree: "", agent: "", command: "" }).done).toMatchObject({ ok: false, error: expect.stringContaining("No phone is paired") });
    const off = new Broker({ keys: s.keys, machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => SECRET, enabled: () => false });
    expect(await off.ask({ name: "T", label: "", reason: "", pubkey: s.a.pubkey, worktree: "", agent: "", command: "" }).done).toMatchObject({ ok: false, error: expect.stringContaining("switched off") });
  });

  test("the 1Password source answers only when it is on", async () => {
    const s = await setup();
    const off = new Broker({ keys: s.keys, machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => SECRET, op: () => false });
    expect(await off.request({ ref: REF, reason: "", worktree: "w/x", agent: "", command: "" }).done).toMatchObject({ ok: false, error: expect.stringContaining("GM_SECRETS_OP=on") });
    expect(off.pending()).toEqual([]);
    // An input request needs no 1Password.
    expect(off.ask({ name: "T", label: "", reason: "", pubkey: asker().pubkey, worktree: "", agent: "", command: "" }).id).not.toBe("");
    off.stop();
  });

  test("fingerprints are stable, and differ by key", () => {
    const k = Buffer.alloc(32, 7);
    expect(fingerprint(k)).toBe(fingerprint(Buffer.from(k)));
    expect(fingerprint(k)).not.toBe(fingerprint(Buffer.alloc(32, 8)));
    expect(createHash("sha256").update(k).digest("hex").slice(0, 4).toUpperCase()).toBe(fingerprint(k).slice(0, 4));
  });

  test("end to end through a real bridge: ask on the socket, the phone provides, only the asker opens it", async () => {
    const fake = await startFakeHerdr({ panes: [] });
    const p = phone();
    const a = asker();
    const notices: any[] = [];
    const logs: string[] = [];
    const log = console.log;
    console.log = (l: string) => void logs.push(String(l));
    const socketPath = join(dir, "run", "secrets.sock");
    const b = startBridge({
      host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      // The 1Password source stays off (the default): input needs none.
      extensions: [secrets({ dir, socketPath, notify: (n) => void notices.push(n), peer: (pid) => ({ pid: pid as number, cwd: join("home", "u", "dev", "repo", "GH-5-x"), command: "grove secret run" }) })],
    });
    await b.ready;
    const sock = (msg: unknown) =>
      new Promise<any>((resolve, reject) => {
        const c = connect(socketPath);
        let buf = "";
        c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
        c.on("data", (d) => (buf += d));
        c.on("end", () => resolve(JSON.parse(buf)));
        c.on("error", reject);
      });
    try {
      const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
      const msgs: any[] = [];
      ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      const next = async (pred: (m: any) => boolean) => {
        for (let i = 0; i < 300; i++) {
          const j = msgs.findIndex(pred);
          if (j >= 0) return msgs.splice(j, 1)[0];
          await Bun.sleep(10);
        }
        throw new Error("timed out");
      };
      const { code } = await sock({ op: "pair" });
      ws.send(JSON.stringify({ t: "secrets.register", id: 1, code, device: "pixel", publicKey: p.raw }));
      expect(await next((m) => m.id === 1)).toEqual({ t: "ok", id: 1 });
      ws.send(JSON.stringify({ t: "secrets.watch", id: 2 }));
      await next((m) => m.id === 2);

      // The 1Password source is off by default.
      expect(await sock({ op: "read", ref: REF, pid: 4242 })).toMatchObject({ ok: false, error: expect.stringContaining("GM_SECRETS_OP=on") });
      expect(await sock({ op: "ask", name: "1BAD", pubkey: a.pubkey, pid: 4242 })).toMatchObject({ ok: false });

      const answer = sock({ op: "ask", name: "TOKEN", label: "Deploy token", reason: "needs it", pubkey: a.pubkey, pid: 4242 });
      const pending = (await next((m) => m.t === "secrets.pending" && m.requests.length === 1)).requests[0];
      expect(pending).toMatchObject({ kind: "input", name: "TOKEN", label: "Deploy token", pubkey: a.pubkey, fingerprint: fingerprint(Buffer.from(a.pubkey, "base64")), worktree: "repo/GH-5-x", command: "grove secret run" });
      expect(notices).toHaveLength(1);
      expect(notices[0]).toMatchObject({ what: "secret requested", body: "An agent wants a value for TOKEN" });

      ws.send(JSON.stringify({ t: "secrets.provide", id: 3, device: "pixel", ...provide(p, pending, SECRET, { key: phone().privateKey }) }));
      expect((await next((m) => m.id === 3)).t).toBe("error");
      const msg = JSON.stringify({ t: "secrets.provide", id: 4, device: "pixel", ...provide(p, pending, SECRET) });
      expect(msg).not.toContain(SECRET);
      ws.send(msg);
      expect(await next((m) => m.id === 4)).toEqual({ t: "ok", id: 4 });
      const out = await answer;
      expect(out).toMatchObject({ ok: true, fingerprint: pending.fingerprint, device: "pixel", request: pending.id, nonce: pending.nonce });
      expect(a.open(pending, out.ciphertext)).toBe(SECRET);
      // A replay of the same message releases nothing.
      ws.send(msg.replace('"id":4', '"id":5'));
      expect((await next((m) => m.id === 5)).t).toBe("error");

      expect(JSON.stringify(msgs)).not.toContain(SECRET);
      expect(JSON.stringify(notices)).not.toContain(SECRET);
      expect(logs.join("\n")).not.toContain(SECRET);
      const audit = readFileSync(join(dir, "audit.log"), "utf8");
      expect(audit).not.toContain(SECRET);
      expect(audit.split("\n").filter(Boolean).map((l) => JSON.parse(l).event)).toContain("provided");
      ws.close();
    } finally {
      console.log = log;
      b.stop();
      fake.close();
    }
  });
});

describe("the request socket", () => {
  test("an asker that goes away while its place is looked up leaves no request on the phone", async () => {
    const s = await setup();
    const sock = join(dir, "ask.sock");
    let release!: () => void;
    const slow = new Promise<void>((r) => (release = r));
    const l = listenSecrets({ path: sock, broker: s.broker, keys: s.keys, peer: (pid) => ({ pid: pid as number, cwd: "/x", command: "c" }), locate: async () => (await slow, { worktree: "", agent: "" }) });
    try {
      const c = connect(sock);
      await new Promise((r) => c.once("connect", r));
      c.write(JSON.stringify({ op: "read", ref: REF, reason: "t", pid: process.pid, cwd: "/x" }) + "\n");
      await Bun.sleep(50);
      c.destroy(); // the command was stopped (ctrl-c) while the lookup waits
      await Bun.sleep(50);
      release();
      await Bun.sleep(100);
      expect(s.broker.pending()).toEqual([]);
    } finally {
      l.stop();
    }
  });
});
