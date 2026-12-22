// The vault from a desktop browser with a passkey (WebAuthn PRF): a phone enables it once for a passkey (the unseal key sealed
// to the browser's one-time key, which the bridge can't open), the browser keeps it wrapped under the passkey's PRF output, and
// later a passkey prompt answers a vault request. The page's own vaultseal.js is loaded here and talks to a real bridge with
// the fake bao; the authenticator is test/passkey-fixture.ts plus a PRF of its own. Everything is made up.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createCipheriv, createHmac, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, randomBytes, sign } from "node:crypto";
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { secrets } from "../bridge/secrets";
import { DeviceKeys } from "../bridge/secrets/keys";
import { challengeOf, enrollText } from "../bridge/secrets/passkey";
import { hashOf, openSealed, newVaultKey, passkeyVaultText, sealTo as bridgeSealTo, vaultText } from "../bridge/secrets/vault/seal";
import { vault } from "../bridge/secrets/vault";
import { paths } from "../bridge/secrets/vault/bao";
import { startBridge } from "../bridge/server";
import * as page from "../bridge/secrets/page/vaultseal.js";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";
import { authenticator } from "./passkey-fixture";

const UNSEAL_KEY = "ZmFrZS11bnNlYWwta2V5LWZvci10ZXN0cy0xMjM0NTY=";
const VALUE = "sk-test-not-a-real-secret-9f8e7d";
const FAKE = join(import.meta.dir, "fake-bao.ts");
const FAKE_RUNS = process.platform !== "win32";
const TMPL = `listener "unix" {
  address      = "@VAULT_DIR@/bao.sock"
  socket_mode  = "0600"
  socket_user  = "@USER@"
  socket_group = "@GROUP@"
}
storage "pebbledb" {
  path = "@VAULT_DIR@/data"
}
`;
const sha = (b: Buffer | string) => require("node:crypto").createHash("sha256").update(b).digest("hex");

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-vb-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

const b64 = (b: Uint8Array) => Buffer.from(b).toString("base64");

describe("the page's seals and texts agree with the bridge's", () => {
  test("a box the page seals opens at the bridge, and a box the bridge seals opens in the page", async () => {
    const k = newVaultKey();
    const sealed = await page.sealTo(new TextEncoder().encode(UNSEAL_KEY), k.publicKey, "req-1", "n-1");
    expect(openSealed(sealed, k, "req-1", "n-1")?.toString()).toBe(UNSEAL_KEY);
    expect(openSealed(sealed, k, "req-2", "n-1")).toBeNull();

    const mine = await page.newBoxKey();
    const box = bridgeSealTo(Buffer.from(VALUE), Buffer.from(mine.publicKey, "base64"), "req-1", "n-1");
    expect(new TextDecoder().decode(await page.openBox(box, mine, "req-1", "n-1"))).toBe(VALUE);
    await expect(page.openBox(box, mine, "req-2", "n-1")).rejects.toThrow();
    await expect(page.openBox(box, mine, "req-1", "n-2")).rejects.toThrow();
    await expect(page.openBox(box, await page.newBoxKey(), "req-1", "n-1")).rejects.toThrow();
  });

  test("the texts are byte for byte the bridge's", async () => {
    const req = { id: "r", op: "store", name: "TOKEN", nonce: "n", expires: 5, fingerprint: "F" };
    const key = b64(randomBytes(60));
    const value = b64(randomBytes(70));
    expect(await page.vaultText(req, { key, value, recipient: "" })).toBe(
      vaultText({ request: "r", op: "store", name: "TOKEN", nonce: "n", expires: 5, fingerprint: "F", keyHash: hashOf(Buffer.from(key, "base64")), valueHash: hashOf(Buffer.from(value, "base64")), recipient: "" }),
    );
    expect(page.passkeyVaultText(req, "R", "E")).toBe(passkeyVaultText({ request: "r", op: "store", name: "TOKEN", nonce: "n", expires: 5, fingerprint: "F", recipient: "R", ephemeral: "E" }));
    expect(page.enrollText("cred", "chal", "R")).toBe(enrollText({ credentialId: "cred", challenge: "chal", recipient: "R" }));
    expect(await page.challengeOf("x")).toBe(challengeOf("x"));
    // every field of the passkey's text matters
    const a = { request: "r", op: "store", name: "T", nonce: "n", expires: 5, fingerprint: "F", recipient: "", ephemeral: "E" };
    for (const k of Object.keys(a) as (keyof typeof a)[]) expect(passkeyVaultText({ ...a, [k]: k === "expires" ? 6 : "x" })).not.toBe(passkeyVaultText(a));
  });

  test("the wrapped copy opens only with the same PRF output, credential and origin", async () => {
    const prf = randomBytes(32);
    const w = await page.wrap(UNSEAL_KEY, prf, "cred-1", "https://box.example.ts.net");
    expect(JSON.stringify(w)).not.toContain(UNSEAL_KEY);
    expect(await page.unwrap(w, prf, "cred-1", "https://box.example.ts.net")).toBe(UNSEAL_KEY);
    await expect(page.unwrap(w, randomBytes(32), "cred-1", "https://box.example.ts.net")).rejects.toThrow();
    await expect(page.unwrap(w, prf, "cred-2", "https://box.example.ts.net")).rejects.toThrow();
    await expect(page.unwrap(w, prf, "cred-1", "https://other.example.ts.net")).rejects.toThrow();
    const ct = Buffer.from(w.ct, "base64");
    ct[3] ^= 1;
    await expect(page.unwrap({ ...w, ct: ct.toString("base64") }, prf, "cred-1", "https://box.example.ts.net")).rejects.toThrow();
    // Only a 32-byte PRF output is taken.
    await expect(page.wrap(UNSEAL_KEY, randomBytes(16), "cred-1", "o")).rejects.toThrow();
  });

  test("the match code is the same for the same key and differs otherwise", async () => {
    const a = await page.newBoxKey();
    expect(await page.matchCode(a.publicKey)).toMatch(/^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$/);
    expect(await page.matchCode(a.publicKey)).toBe(await page.matchCode(a.publicKey));
    expect(await page.matchCode((await page.newBoxKey()).publicKey)).not.toBe(await page.matchCode(a.publicKey));
  });
});

// ---- through a real bridge ------------------------------------------------------------------------------------------------

function installed(vdir: string) {
  mkdirSync(join(vdir, "config"), { recursive: true });
  const p = paths(vdir);
  copyFileSync(FAKE, p.bin);
  writeFileSync(p.tmpl, TMPL);
  writeFileSync(p.policy, 'path "grove/data/*" { capabilities = ["create"] }\n');
  chmodSync(p.bin, 0o755);
  writeFileSync(p.sum, sha(readFileSync(p.bin)));
}

/** The phone: a device key, and the vault box sealed to a raw X25519 key. */
function phone() {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const raw = publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
  const seal = (plain: string, to: string, request: string, nonce: string) => {
    const rawKey = Buffer.from(to, "base64");
    const eph = generateKeyPairSync("x25519");
    const epk = eph.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
    const pub = createPublicKey({ key: Buffer.concat([Buffer.from("302a300506032b656e032100", "hex"), rawKey]), format: "der", type: "spki" });
    const key = Buffer.from(hkdfSync("sha256", diffieHellman({ privateKey: eph.privateKey, publicKey: pub }), Buffer.concat([epk, rawKey]), `grove-vault-v1\n${request}`, 32));
    const iv = randomBytes(12);
    const c = createCipheriv("aes-256-gcm", key, iv);
    c.setAAD(Buffer.from(`${request}\n${nonce}`));
    return Buffer.concat([epk, iv, c.update(Buffer.from(plain)), c.final(), c.getAuthTag()]).toString("base64");
  };
  const setupRecipient = generateKeyPairSync("x25519");
  const setupPub = setupRecipient.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  /** A signed `vault.unseal`: `key` sealed to `keyTo` (the request's key, or for an enroll the browser's), with whatever else it carries. */
  const unseal = (r: any, parts: { key?: string; keyTo?: string; value?: string; recipient?: string } = {}) => {
    const k = parts.key === undefined ? undefined : seal(parts.key, parts.keyTo ?? r.vaultKey, r.id, r.nonce);
    const v = parts.value === undefined ? undefined : seal(parts.value, r.vaultKey, r.id, r.nonce);
    const text = vaultText({ request: r.id, op: r.op, name: r.name ?? "", nonce: r.nonce, expires: r.expires, fingerprint: r.fingerprint, keyHash: k ? hashOf(Buffer.from(k, "base64")) : "", valueHash: v ? hashOf(Buffer.from(v, "base64")) : "", recipient: parts.recipient ?? "" });
    return { request: r.id, device: "pixel", key: k, value: v, recipient: parts.recipient, signature: sign(null, Buffer.from(text), privateKey).toString("base64") };
  };
  return { raw, unseal, setupPub: setupPub.toString("base64"), privateKey };
}

const socketAsk = (path: string, msg: unknown) =>
  new Promise<any>((resolve, reject) => {
    const c = connect(path);
    let buf = "";
    c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
    c.on("data", (d) => (buf += d));
    c.on("end", () => resolve(JSON.parse(buf.trim().split("\n").pop()!)));
    c.on("error", reject);
  });

async function rig() {
  const fake = await startFakeHerdr({ panes: [] });
  const sdir = join(dir, "secrets");
  const vdir = join(dir, "vault");
  installed(vdir);
  const socketPath = join(dir, "run", "secrets.sock");
  const log = console.log;
  console.log = () => {};
  const b = startBridge({
    host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true,
    runGrove: async () => JSON.stringify(GROVE_DOC),
    extensions: [secrets({ dir: sdir, socketPath, peer: (pid) => ({ pid: pid as number, cwd: join("home", "u", "dev", "repo", "GH-5-x"), command: "grove secret run" }), sealed: vault({ dir: vdir, timeoutMs: 8000 }) })],
  });
  await b.ready;
  const origin = `http://127.0.0.1:${b.server.port}`;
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
  const { code } = await socketAsk(socketPath, { op: "pair" });
  expect(await call({ t: "secrets.register", code, device: "pixel", name: "Pixel", publicKey: p.raw })).toMatchObject({ t: "ok" });
  await call({ t: "secrets.watch" });
  /** The latest waiting request that matches. */
  const pending = async (pred: (r: any) => boolean) => (await next((m) => m.t === "secrets.pending" && m.requests.some(pred))).requests.find(pred);
  const post = (path: string, body: unknown) => fetch(origin + path, { method: "POST", body: JSON.stringify(body), headers: { origin } });
  const get = (path: string) => fetch(origin + path);

  // The vault, set up through the phone.
  const setup = (await call({ t: "vault.request", op: "setup" })).request;
  expect(await call({ t: "vault.unseal", ...p.unseal(setup, { recipient: p.setupPub }) })).toMatchObject({ ok: true });

  // A passkey registered with a code, with a PRF of its own.
  const auth = authenticator();
  const prfSecret = randomBytes(32);
  const prfOf = (salt: Uint8Array) => new Uint8Array(createHmac("sha256", prfSecret).update(Buffer.concat([Buffer.from("WebAuthn PRF\0"), salt])).digest());
  const pair = await socketAsk(socketPath, { op: "pair-browser" });
  const begin = await (await post("/secret/pair/begin", { code: pair.code })).json();
  expect((await post("/secret/pair/finish", { code: pair.code, name: "Desk", ...auth.register(begin.challenge, { origin }) })).status).toBe(200);
  let counter = 0;
  const assert = (text: string, o: { challenge?: string; counter?: number } = {}) => auth.assert(text, { origin, challenge: o.challenge, counter: o.counter ?? ++counter });

  return {
    b, ws, p, call, next, pending, post, get, origin, socketPath, sdir, auth, prfOf, assert, vdir,
    close: () => (console.log = log, ws.close(), b.stop(), fake.close()),
  };
}
type Rig = Awaited<ReturnType<typeof rig>>;

/** What a phone computes from a request's `recipient` alone (docs/bridge-protocol.md): 12 hex digits of SHA-256("grove-vault-match-v1\n" + the key's raw bytes). */
const phoneMatch = (recipient: string) => {
  const h = require("node:crypto").createHash("sha256").update("grove-vault-match-v1\n").update(Buffer.from(recipient, "base64")).digest("hex").slice(0, 12).toUpperCase();
  return `${h.slice(0, 4)}-${h.slice(4, 8)}-${h.slice(8)}`;
};
/** The page's last step: it holds its wrapped copy, so the bridge may enable the passkey. */
const confirm = async (h: Rig, ask: { id: string; claim: string }) => (await h.post(`/secret/vault/enroll/${ask.id}/confirm`, { claim: ask.claim })).status;

/** What the page does to turn the vault on for the passkey: returns the wrapped copy it would keep. */
async function enable(h: Rig, opts: { approve?: boolean } = {}) {
  const cred = h.auth.credentialId;
  const mine = await page.newBoxKey();
  const { challenge } = await (await h.post("/secret/vault/enroll/begin", { credentialId: cred })).json();
  const text = page.enrollText(cred, challenge, mine.publicKey);
  const proof = h.assert(text, { challenge: await page.challengeOf(text) });
  const res = await h.post("/secret/vault/enroll", { credentialId: cred, recipient: mine.publicKey, authenticatorData: proof.authenticatorData, clientDataJSON: proof.clientDataJSON, signature: proof.signature });
  return { mine, res, cred, challenge };
}

describe.skipIf(!FAKE_RUNS)("the vault from a browser, through the bridge", () => {
  test("off without the vault: none of these routes exist", async () => {
    const fake = await startFakeHerdr({ panes: [] });
    const log = console.log;
    console.log = () => {};
    const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC), extensions: [secrets({ dir: join(dir, "s"), socketPath: join(dir, "r", "s.sock") })] });
    try {
      await b.ready;
      const o = `http://127.0.0.1:${b.server.port}`;
      for (const [m, p] of [["GET", "/secret/vault"], ["GET", "/secret/vault/state"], ["POST", "/secret/vault/request"], ["POST", "/secret/vault/enroll"]] as const) {
        const r = await fetch(o + p, { method: m, body: m === "POST" ? "{}" : undefined, headers: { origin: o } });
        expect(r.status).toBe(404);
      }
    } finally {
      b.stop();
      fake.close();
      console.log = log;
    }
  });

  test("turning it on: the phone seals the key to the browser's key, the bridge can't open it, and the box is handed over once", async () => {
    const h = await rig();
    try {
      // Nothing is enabled yet: the passkey can't answer, and the page can't open requests.
      expect((await h.post("/secret/vault/request", { op: "list" })).status).toBe(409);
      const { mine, res, cred } = await enable(h);
      expect(res.status).toBe(200);
      const ask = await res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      expect(card).toMatchObject({ recipient: mine.publicKey });
      expect(card.detail).toContain("Passkey name: Desk");
      // The card and the answer carry no match code: a phone derives it from `recipient`, so the page's code is the one to compare.
      expect(card.detail).not.toMatch(/match/i);
      expect(ask).not.toHaveProperty("match");
      expect(await page.matchCode(mine.publicKey)).toBe(phoneMatch(card.recipient));
      expect(JSON.parse(await Bun.file(join(h.sdir, "devices.json")).text()).find((d: any) => d.kind === "passkey").vault).toBeUndefined();

      expect((await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).state).toBe("waiting");
      // A phone seals the unseal key to the browser's key, and signs it with that key in the text.
      const out = await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: mine.publicKey, recipient: mine.publicKey }) });
      expect(out).toMatchObject({ t: "vault.result", op: "enroll", ok: true });
      const got = await (await h.get(`/secret/vault/enroll/${ask.id}`)).json();
      expect(got.state).toBe("ready");
      expect(new TextDecoder().decode(await page.openBox(got.key, mine, ask.id, ask.nonce))).toBe(UNSEAL_KEY);
      // The page has its copy: only now is the passkey enabled, and the bridge keeps nothing of the box.
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();
      expect(await confirm(h, ask)).toBe(200);
      expect(await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).toEqual({ state: "done" });

      const listed = await h.call({ t: "secrets.passkeys" });
      expect(listed.passkeys).toEqual([{ id: expect.stringMatching(/^passkey-/), name: "Desk", created: expect.any(Number), vault: true }]);
      expect(JSON.parse(await Bun.file(join(h.sdir, "devices.json")).text()).find((d: any) => d.kind === "passkey").vault).toBe(true);
      expect(((await (await h.get("/secret/vault/state")).json()) as any).passkeys).toEqual([{ credentialId: cred, name: "Desk", vault: true }]);
      // The unseal key is in no file the bridge wrote.
      for (const f of ["audit.log", "devices.json"]) expect(readFileSync(join(h.sdir, f), "utf8")).not.toContain(UNSEAL_KEY);
    } finally {
      h.close();
    }
  });

  test("a bridge that swaps in its own recipient key can't make the phone's code match the page's", async () => {
    const h = await rig();
    try {
      const { mine, res } = await enable(h);
      expect(res.status).toBe(200);
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      const theirs = (await page.newBoxKey()).publicKey; // what a hostile bridge would put in the card instead
      const code = await page.matchCode(mine.publicKey);
      expect(code).toMatch(/^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$/); // 48 bits
      expect(phoneMatch(card.recipient)).toBe(code);
      expect(phoneMatch(theirs)).not.toBe(code);
      // Padding variants of one key are one key; a different key is a different code.
      expect(await page.matchCode(mine.publicKey.replace(/=+$/, ""))).toBe(code);
    } finally {
      h.close();
    }
  });

  test("the passkey is enabled only when the page confirms its copy: a lost poll or another client changes nothing", async () => {
    const h = await rig();
    try {
      const { mine, res, cred } = await enable(h);
      const ask = await res.json();
      expect(ask.claim).toMatch(/^[A-Za-z0-9_-]{40,}$/);
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: mine.publicKey, recipient: mine.publicKey }) });
      // The phone approved, but the page hasn't confirmed: nothing is enabled yet.
      const flagged = async () => (await h.call({ t: "secrets.passkeys" })).passkeys[0].vault;
      expect(await flagged()).toBeUndefined();
      // A poll whose answer was lost, or another client polling first, doesn't use the box up.
      const first = await (await h.get(`/secret/vault/enroll/${ask.id}`)).json();
      const second = await (await h.get(`/secret/vault/enroll/${ask.id}`)).json();
      expect(second).toEqual(first);
      expect(new TextDecoder().decode(await page.openBox(second.key, mine, ask.id, ask.nonce))).toBe(UNSEAL_KEY);
      expect(await flagged()).toBeUndefined();
      expect((await h.post("/secret/vault/request", { op: "list" })).status).toBe(409);
      // Only the asker (who holds the claim) can confirm.
      expect((await h.post(`/secret/vault/enroll/${ask.id}/confirm`, {})).status).toBe(400);
      expect((await h.post(`/secret/vault/enroll/${ask.id}/confirm`, { claim: "x".repeat(ask.claim.length) })).status).toBe(400);
      expect((await h.post(`/secret/vault/enroll/${"0".repeat(8)}-0000-4000-8000-000000000000/confirm`, { claim: ask.claim })).status).toBe(400);
      expect(await flagged()).toBeUndefined();
      expect(await confirm(h, ask)).toBe(200);
      expect(await flagged()).toBe(true);
      expect(((await (await h.get("/secret/vault/state")).json()) as any).passkeys).toEqual([{ credentialId: cred, name: "Desk", vault: true }]);
      // Done: the box is gone, and a second confirm is refused.
      expect(await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).toEqual({ state: "done" });
      expect(await confirm(h, ask)).toBe(400);
    } finally {
      h.close();
    }
  });

  test("switching the vault off cancels an enrollment still on its way: its later confirm enables nothing", async () => {
    const h = await rig();
    try {
      const first = await enable(h);
      const askFirst = await first.res.json();
      const cardFirst = await h.pending((r) => r.kind === "vault" && r.op === "enroll" && r.id === askFirst.id);
      await h.call({ t: "vault.unseal", ...h.p.unseal(cardFirst, { key: UNSEAL_KEY, keyTo: first.mine.publicKey, recipient: first.mine.publicKey }) });
      await h.get(`/secret/vault/enroll/${askFirst.id}`);
      expect(await confirm(h, askFirst)).toBe(200);
      // Another browser starts enabling, and the phone approves it ...
      const later = await enable(h);
      const ask = await later.res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll" && r.id === ask.id);
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: later.mine.publicKey, recipient: later.mine.publicKey }) });
      // ... but the vault is switched off before that browser confirms.
      expect((await h.post("/secret/vault/off", { credentialId: first.cred })).status).toBe(200);
      expect(await confirm(h, ask)).toBe(400);
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();
      expect((await h.post("/secret/vault/request", { op: "list" })).status).toBe(409);
    } finally {
      h.close();
    }
  });

  test("a confirm that arrives while the switch-off is being saved enables nothing", async () => {
    const h = await rig();
    try {
      const first = await enable(h);
      const askFirst = await first.res.json();
      const cardFirst = await h.pending((r) => r.kind === "vault" && r.op === "enroll" && r.id === askFirst.id);
      await h.call({ t: "vault.unseal", ...h.p.unseal(cardFirst, { key: UNSEAL_KEY, keyTo: first.mine.publicKey, recipient: first.mine.publicKey }) });
      await h.get(`/secret/vault/enroll/${askFirst.id}`);
      expect(await confirm(h, askFirst)).toBe(200);
      // Another browser's enrollment is approved and ready; it confirms while the vault is being switched off.
      const later = await enable(h);
      const ask = await later.res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll" && r.id === ask.id);
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: later.mine.publicKey, recipient: later.mine.publicKey }) });
      await h.get(`/secret/vault/enroll/${ask.id}`);
      // Hold the switch-off's save open, confirm while it is held, then let the save finish.
      const proto = DeviceKeys.prototype as any; // save is private: the test reaches it to hold it open
      const save = proto.save;
      let held: () => void = () => {};
      let reached: () => void = () => {};
      const atSave = new Promise<void>((r) => (reached = r));
      let first_ = true;
      proto.save = async function (this: DeviceKeys, ...a: any[]) {
        if (first_) {
          first_ = false;
          reached();
          await new Promise<void>((r) => (held = r));
        }
        return save.apply(this, a);
      };
      try {
        const off = h.post("/secret/vault/off", { credentialId: first.cred });
        await atSave;
        expect(await confirm(h, ask)).toBe(400);
        held();
        expect((await off).status).toBe(200);
      } finally {
        proto.save = save;
      }
      // The switch-off wins.
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();
      expect((await h.post("/secret/vault/request", { op: "list" })).status).toBe(409);
    } finally {
      h.close();
    }
  });

  test("switching the vault off before the phone approves a waiting enrollment: the late approval enables nothing", async () => {
    const h = await rig();
    try {
      const first = await enable(h);
      const askFirst = await first.res.json();
      const cardFirst = await h.pending((r) => r.kind === "vault" && r.op === "enroll" && r.id === askFirst.id);
      await h.call({ t: "vault.unseal", ...h.p.unseal(cardFirst, { key: UNSEAL_KEY, keyTo: first.mine.publicKey, recipient: first.mine.publicKey }) });
      await h.get(`/secret/vault/enroll/${askFirst.id}`);
      expect(await confirm(h, askFirst)).toBe(200);
      // Another browser starts enabling; the vault is switched off while it is still waiting for the phone.
      const later = await enable(h);
      const ask = await later.res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll" && r.id === ask.id);
      expect((await h.post("/secret/vault/off", { credentialId: first.cred })).status).toBe(200);
      // The phone answers late: whatever it is told, the enrollment stays denied.
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: later.mine.publicKey, recipient: later.mine.publicKey }) }).catch(() => {});
      expect(await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).toEqual({ state: "denied" });
      expect(await confirm(h, ask)).toBe(400);
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();
      expect((await h.post("/secret/vault/request", { op: "list" })).status).toBe(409);
    } finally {
      h.close();
    }
  });

  test("an approval the page never confirms lapses: the box is dropped and the passkey stays off", async () => {
    const h = await rig();
    const real = Date.now;
    try {
      const { mine, res } = await enable(h);
      const ask = await res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: mine.publicKey, recipient: mine.publicKey }) });
      expect((await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).state).toBe("ready");
      Date.now = () => real() + 10 * 60_000;
      expect(await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).toEqual({ state: "expired" });
      expect(await confirm(h, ask)).toBe(400);
      Date.now = real;
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();
    } finally {
      Date.now = real;
      h.close();
    }
  });

  test("with the vault on, registration is told to ask for PRF", async () => {
    const h = await rig();
    try {
      const code = (await socketAsk(h.socketPath, { op: "pair-browser" })).code;
      expect((await (await h.post("/secret/pair/begin", { code })).json()).prf).toBe(true);
      expect((await (await h.post("/secret/pair/phone", { name: "Laptop" })).json()).prf).toBe(true);
    } finally {
      h.close();
    }
  });

  test("an enrol the phone doesn't approve enables nothing, and a wrong key, recipient or signature is refused", async () => {
    const h = await rig();
    try {
      const a = await enable(h);
      const ask = await a.res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      // One at a time.
      expect((await enable(h)).res.status).toBe(409);
      const refused = async (u: object, why: RegExp) => expect(await h.call({ t: "vault.unseal", ...u })).toMatchObject({ t: "error", message: expect.stringMatching(why) });
      const other = (await page.newBoxKey()).publicKey;
      await refused(h.p.unseal(card, { key: UNSEAL_KEY, keyTo: other, recipient: other }), /recipient isn't the key this request was made for/);
      await refused(h.p.unseal(card, { key: UNSEAL_KEY, keyTo: a.mine.publicKey }), /takes key, recipient/);
      await refused({ ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: a.mine.publicKey, recipient: a.mine.publicKey }), signature: Buffer.alloc(64).toString("base64") }, /signature doesn't match/);
      // A key swapped after signing: the signature covers the box's hash.
      const good = h.p.unseal(card, { key: UNSEAL_KEY, keyTo: a.mine.publicKey, recipient: a.mine.publicKey });
      await refused({ ...good, key: h.p.unseal(card, { key: UNSEAL_KEY, keyTo: a.mine.publicKey, recipient: a.mine.publicKey }).key }, /signature doesn't match/);
      expect((await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).state).toBe("waiting");
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();
      // Denied by the phone: enabled nothing.
      const signed = sign(null, Buffer.from(["grove-secret-v1", card.id, "", card.nonce, String(card.expires), "deny", "once"].join("\n")), h.p.privateKey).toString("base64");
      expect(await h.call({ t: "secrets.decide", request: card.id, device: "pixel", decision: "deny", scope: "once", signature: signed })).toMatchObject({ t: "ok" });
      expect((await (await h.get(`/secret/vault/enroll/${ask.id}`)).json()).state).toBe("denied");
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();
      // Whatever a phone might send later, a denied ask can't be answered.
      await refused(h.p.unseal(card, { key: UNSEAL_KEY, keyTo: a.mine.publicKey, recipient: a.mine.publicKey }), /isn't waiting/);
    } finally {
      h.close();
    }
  });

  test("asking needs the passkey's own assertion over a live challenge, the page's key and a fresh counter", async () => {
    const h = await rig();
    try {
      const cred = h.auth.credentialId;
      const mine = await page.newBoxKey();
      const begin = async () => (await (await h.post("/secret/vault/enroll/begin", { credentialId: cred })).json()).challenge as string;
      const send = (c: string, proof: any, recipient = mine.publicKey) => h.post("/secret/vault/enroll", { credentialId: cred, recipient, ...proof });
      const proofFor = async (c: string, o: { recipient?: string; credential?: string; counter?: number } = {}) => {
        const text = page.enrollText(o.credential ?? cred, c, o.recipient ?? mine.publicKey);
        const p = h.assert(text, { challenge: await page.challengeOf(text), counter: o.counter });
        return { authenticatorData: p.authenticatorData, clientDataJSON: p.clientDataJSON, signature: p.signature };
      };
      // An unregistered passkey gets no challenge; an unknown one no ask.
      expect((await h.post("/secret/vault/enroll/begin", { credentialId: "AAAA" })).status).toBe(400);
      // No challenge was given.
      expect((await send("x", await proofFor("x"))).status).toBe(400);
      // A challenge is one use: the second try with it fails even with a good proof.
      let c = await begin();
      expect((await send(c, await proofFor(c, { recipient: (await page.newBoxKey()).publicKey }))).status).toBe(400); // proof for another key
      expect((await send(c, await proofFor(c))).status).toBe(400);
      // A proof for a different challenge.
      c = await begin();
      expect((await send(c, await proofFor("not-it"))).status).toBe(400);
      // A fresh good one passes.
      c = await begin();
      expect((await send(c, await proofFor(c))).status).toBe(200);
      // An assertion whose counter hasn't moved on (a replay, or a cloned authenticator) is refused, and so is a passkey's second ask while the first waits.
      c = await begin();
      expect((await send(c, await proofFor(c, { counter: 1 }))).status).toBe(400);
      const refusals = (await Bun.file(join(h.sdir, "audit.log")).text()).split("\n").filter((l) => l.includes("vault in a browser"));
      expect(refusals.length).toBeGreaterThanOrEqual(3);
      expect(refusals.join("\n")).not.toContain(UNSEAL_KEY);
    } finally {
      h.close();
    }
  });

  test("with it on: remember, read for an agent, reveal, list and forget are each one passkey answer", async () => {
    const h = await rig();
    try {
      const e = await enable(h);
      const ask = await e.res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: e.mine.publicKey, recipient: e.mine.publicKey }) });
      const st = await (await h.get(`/secret/vault/enroll/${ask.id}`)).json();
      expect(await confirm(h, ask)).toBe(200);
      // What the page keeps: the unseal key wrapped under the passkey's PRF output.
      const prf = h.prfOf(page.PRF_SALT);
      const copy = await page.wrap(new TextDecoder().decode(await page.openBox(st.key, e.mine, ask.id, ask.nonce)), prf, e.cred, h.origin);

      /** One answer from the page, as vault.js makes it; `tweak` breaks one thing. */
      const answer = async (id: string, value?: string, tweak: (body: any, req: any) => void = () => {}) => {
        const info = await (await h.get(`/secret/${id}/info`)).json();
        expect(info.kind).toBe("vault");
        const step = await page.beginAnswer(info);
        const proof = h.assert("", { challenge: step.challenge });
        const key = await page.unwrap(copy, prf, e.cred, h.origin);
        const parts = await page.finishAnswer(info, step, key, value);
        const body: any = { credentialId: e.cred, ...parts, authenticatorData: proof.authenticatorData, clientDataJSON: proof.clientDataJSON, signature: proof.signature };
        tweak(body, info);
        const res = await h.post(`/secret/${id}/unseal`, body);
        return { res, json: (await res.json()) as any, step, info };
      };
      const open = async (op: string, name?: string) => (await (await h.post("/secret/vault/request", { op, name })).json()) as { id: string; expires: number };

      // Remember.
      const store = await open("store", "API_TOKEN");
      // A store needs a value the page's own form holds, so the page's waiting list is never offered one.
      expect(((await (await h.get("/secret/vault/state")).json()) as any).pending.map((x: any) => x.id)).not.toContain(store.id);
      const a = await answer(store.id, VALUE);
      expect(a.json).toEqual({ ok: true, name: "API_TOKEN" });
      expect(await socketAsk(h.socketPath, { op: "vault-has", name: "API_TOKEN", pid: 1 })).toEqual({ ok: true, setup: true, remembered: true });
      // Spent: the same request can't be answered again.
      expect((await h.get(`/secret/${store.id}/info`)).status).toBe(404);

      // Reveal: the value comes back sealed to the page's one-time key.
      const rev = await open("reveal", "API_TOKEN");
      const r = await answer(rev.id);
      expect(r.json.ok).toBe(true);
      expect(JSON.stringify(r.json)).not.toContain(VALUE);
      expect(new TextDecoder().decode(await page.openBox(r.json.value, r.step.back!, rev.id, r.info.nonce, r.json.seal))).toBe(VALUE);

      // List and forget.
      expect((await answer((await open("list")).id)).json).toEqual({ ok: true, names: ["API_TOKEN"] });
      expect((await answer((await open("forget", "API_TOKEN")).id)).json).toEqual({ ok: true, name: "API_TOKEN" });
      expect((await answer((await open("list")).id)).json).toEqual({ ok: true, names: [] });

      // An agent's read: it waits for the passkey, and the value goes to its process only.
      await answer((await open("store", "OTHER_TOKEN")).id, VALUE);
      const reading = socketAsk(h.socketPath, { op: "vault-read", name: "OTHER_TOKEN", reason: "deploy", pid: 4242 });
      const wait = await h.pending((x) => x.kind === "vault" && x.op === "read");
      const st2 = await (await h.get("/secret/vault/state")).json();
      expect(st2.pending).toEqual([expect.objectContaining({ id: wait.id, op: "read", name: "OTHER_TOKEN", worktree: expect.any(String) })]);
      expect((await answer(wait.id)).json).toEqual({ ok: true, name: "OTHER_TOKEN" });
      expect(await reading).toEqual({ ok: true, value: VALUE });

      // The trail: who, what, how: never a key or a value.
      const log = readFileSync(join(h.sdir, "audit.log"), "utf8");
      expect(log).toContain('"note":"passkey"');
      expect(log).not.toContain(UNSEAL_KEY);
      expect(log).not.toContain(VALUE);
    } finally {
      h.close();
    }
  });

  test("a browser answer is refused unless every check holds, with the one fixed message", async () => {
    const h = await rig();
    try {
      const e = await enable(h);
      const ask = await e.res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: e.mine.publicKey, recipient: e.mine.publicKey }) });
      await h.get(`/secret/vault/enroll/${ask.id}`);
      expect(await confirm(h, ask)).toBe(200);
      const open = async (name = "API_TOKEN") => (await (await h.post("/secret/vault/request", { op: "store", name })).json()) as { id: string };
      const build = async (id: string, o: { value?: string; counter?: number; text?: string; challenge?: string; unsealKey?: string } = {}) => {
        const info = await (await h.get(`/secret/${id}/info`)).json();
        const step = await page.beginAnswer(info);
        const proof = h.assert("", { challenge: o.challenge ?? step.challenge, counter: o.counter });
        const parts = await page.finishAnswer(info, step, o.unsealKey ?? UNSEAL_KEY, o.value ?? VALUE);
        return { info, step, body: { credentialId: e.cred, ...parts, authenticatorData: proof.authenticatorData, clientDataJSON: proof.clientDataJSON, signature: proof.signature } as any };
      };
      const refused = async (id: string, body: any) => {
        const res = await h.post(`/secret/${id}/unseal`, body);
        expect(res.status).toBe(400);
        expect(await res.json()).toEqual({ error: "The passkey wasn't accepted." });
      };
      const waiting = async (id: string) => expect((await h.get(`/secret/${id}/info`)).status).toBe(200);

      const id = (await open()).id;
      // The assertion's challenge is for another request or text.
      let b = await build(id, { challenge: await page.challengeOf("something else") });
      await refused(id, b.body);
      // A ciphertext swapped after the ephemeral key signed it.
      b = await build(id);
      const other = await build(id);
      await refused(id, { ...b.body, value: other.body.value });
      await refused(id, { ...b.body, key: other.body.key });
      // Signed by another ephemeral key than the passkey vouched for.
      await refused(id, { ...b.body, ephemeral: other.body.ephemeral });
      await refused(id, { ...b.body, ephemeralSignature: other.body.ephemeralSignature });
      await refused(id, { ...b.body, ephemeralSignature: undefined });
      // A key that isn't the vault's, sealed to this request: the vault refuses to open it.
      await refused(id, (await build(id, { unsealKey: "not an unseal key" })).body);
      // A passkey that isn't registered, one that is registered but not enabled, and a counter that didn't move.
      await refused(id, { ...b.body, credentialId: "AAAAAAAAAAAAAAAAAAAAAA" });
      await refused(id, (await build(id, { counter: 1 })).body);
      await waiting(id);
      // After all that, the real answer still goes through, once.
      b = await build(id);
      expect((await h.post(`/secret/${id}/unseal`, b.body)).status).toBe(200);
      expect((await h.post(`/secret/${id}/unseal`, b.body)).status).toBe(400);

      // `setup` and `enroll` are never answered by a passkey, and a made-up id isn't a request.
      await refused("00000000-0000-0000-0000-000000000000", b.body);
      const enrollAgain = await enable(h);
      const ask2 = await enrollAgain.res.json();
      await refused(ask2.id, b.body);
      const log = readFileSync(join(h.sdir, "audit.log"), "utf8");
      expect(log).toContain("passkey: ");
      expect(log).not.toContain(UNSEAL_KEY);
    } finally {
      h.close();
    }
  });

  test("a passkey a phone didn't enable can't answer, and removing or switching it off ends it at once", async () => {
    const h = await rig();
    try {
      // Registered but not enabled: a request the phone opened can't be answered by it.
      const phoneStore = (await h.call({ t: "vault.request", op: "store", name: "A_B" })).request;
      const info = await (await h.get(`/secret/${phoneStore.id}/info`)).json();
      expect(info.credentials).toEqual([]);
      const step = await page.beginAnswer(info);
      const proof = h.assert("", { challenge: step.challenge });
      const parts = await page.finishAnswer(info, step, UNSEAL_KEY, VALUE);
      const res = await h.post(`/secret/${phoneStore.id}/unseal`, { credentialId: h.auth.credentialId, ...parts, ...{ authenticatorData: proof.authenticatorData, clientDataJSON: proof.clientDataJSON, signature: proof.signature } });
      expect(res.status).toBe(400);
      expect(await res.json()).toEqual({ error: "The passkey wasn't accepted." });
      const open = async () => (await (await h.post("/secret/vault/request", { op: "list" })).json()) as { id: string };
      expect((await h.post("/secret/vault/request", { op: "list" })).status).toBe(409);
      const e = await enable(h);
      const ask = await e.res.json();
      const card = await h.pending((r) => r.kind === "vault" && r.op === "enroll");
      await h.call({ t: "vault.unseal", ...h.p.unseal(card, { key: UNSEAL_KEY, keyTo: e.mine.publicKey, recipient: e.mine.publicKey }) });
      await h.get(`/secret/vault/enroll/${ask.id}`);
      expect(await confirm(h, ask)).toBe(200);
      expect((await open()).id).toBeTruthy();
      // Switching off: the request page refuses, and the flag is gone.
      expect((await h.post("/secret/vault/off", { credentialId: "AAAA" })).status).toBe(400);
      expect((await h.post("/secret/vault/off", { credentialId: e.cred })).status).toBe(200);
      expect((await h.post("/secret/vault/off", { credentialId: e.cred })).status).toBe(400);
      expect((await h.post("/secret/vault/request", { op: "list" })).status).toBe(409);
      expect((await h.call({ t: "secrets.passkeys" })).passkeys[0].vault).toBeUndefined();

      // Enabled again, then the passkey is removed (grove secret unpair-browser, or the phone): nothing of it remains.
      const e2 = await enable(h);
      const ask2 = await e2.res.json();
      const card2 = await h.pending((r) => r.kind === "vault" && r.op === "enroll" && r.id === ask2.id);
      await h.call({ t: "vault.unseal", ...h.p.unseal(card2, { key: UNSEAL_KEY, keyTo: e2.mine.publicKey, recipient: e2.mine.publicKey }) });
      const id = (await h.call({ t: "secrets.passkeys" })).passkeys[0].id;
      expect(await h.call({ t: "secrets.passkey.remove", device: id })).toMatchObject({ t: "ok" });
      expect(((await (await h.get("/secret/vault/state")).json()) as any).passkeys).toEqual([]);
      const gone = (await (await h.post("/secret/vault/request", { op: "list" })).json()) as any;
      expect(gone.error).toMatch(/No passkey is enabled/);
    } finally {
      h.close();
    }
  });

  test("setup stays on the phone and the vault's own phone flow is unchanged", async () => {
    const h = await rig();
    try {
      const e = await enable(h);
      await e.res.json();
      expect((await h.post("/secret/vault/request", { op: "setup" })).status).toBe(409);
      const r = await h.post("/secret/vault/request", { op: "read", name: "A_B" });
      expect(r.status).toBe(409);
      // (a phone's own store still works, as before)
      const store = (await h.call({ t: "vault.request", op: "store", name: "PHONE_TOKEN" })).request;
      expect(store).toMatchObject({ kind: "vault", op: "store" });
      expect(await h.call({ t: "vault.unseal", ...h.p.unseal(store, { key: UNSEAL_KEY, value: VALUE }) })).toMatchObject({ ok: true, op: "store", name: "PHONE_TOKEN" });
    } finally {
      h.close();
    }
  });
});
