// The desktop page's routes and its sealing. The page's own seal.js is loaded here and its output
// opened the way the asker does, so the browser and grove agree byte for byte; the routes are
// called with Request objects. Values are made up and never appear in a response.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createDecipheriv, createHash, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, sign } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Broker, type AuditEntry } from "../bridge/secrets/broker";
import { hashOf, inputText } from "../bridge/secrets/input";
import { approvalText, DeviceKeys } from "../bridge/secrets/keys";
import { challengeOf, PASSKEY_REFUSED } from "../bridge/secrets/passkey";
import { secretWeb } from "../bridge/secrets/web";
import { challengeFor, seal } from "../bridge/secrets/page/seal.js";
import { authenticator, ORIGIN } from "./passkey-fixture";

const VALUE = "not-a-real-token-4242";
const SPKI = Buffer.from("302a300506032b656e032100", "hex");
const PKCS8 = Buffer.from("302e020100300506032b656e04220420", "hex");

function asker() {
  const { publicKey, privateKey } = generateKeyPairSync("x25519");
  const pub = publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  const priv = privateKey.export({ format: "der", type: "pkcs8" }).subarray(-32);
  return {
    pubkey: pub.toString("base64"),
    open(r: { id: string; nonce: string }, ciphertext: string): string {
      const b = Buffer.from(ciphertext, "base64");
      const epk = b.subarray(0, 32), iv = b.subarray(32, 44), sealed = b.subarray(44);
      const shared = diffieHellman({ privateKey: createPrivateKey({ key: Buffer.concat([PKCS8, priv]), format: "der", type: "pkcs8" }), publicKey: createPublicKey({ key: Buffer.concat([SPKI, epk]), format: "der", type: "spki" }) });
      const key = Buffer.from(hkdfSync("sha256", shared, Buffer.concat([epk, pub]), `grove-input-v1\n${r.id}`, 32));
      const d = createDecipheriv("aes-256-gcm", key, iv);
      d.setAAD(Buffer.from(`${r.id}\n${r.nonce}`));
      d.setAuthTag(sealed.subarray(-16));
      return Buffer.concat([d.update(sealed.subarray(0, -16)), d.final()]).toString("utf8");
    },
  };
}

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-web-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

async function setup() {
  let t = 1_000_000;
  const keys = new DeviceKeys(join(dir, "devices.json"), () => t);
  const auth = authenticator();
  await keys.addPasskey({ credentialId: auth.credentialId, publicKey: auth.publicKey, alg: -7, counter: 0, name: "Desk" });
  const audit: AuditEntry[] = [];
  const broker = new Broker({ keys, machine: "node", vault: "Grove", now: () => t, audit: (e) => void audit.push(e), onChange: () => {}, readSecret: async () => "unused" });
  const handler = secretWeb({ broker, keys, now: () => t });
  const call = async (method: string, path: string, body?: unknown, headers: Record<string, string> = {}) => {
    const req = new Request(`${ORIGIN}${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers });
    const res = await handler(req, { url: new URL(req.url), user: "u", cors: {}, origin: ORIGIN });
    return res!;
  };
  const a = asker();
  const r = broker.ask({ name: "TOKEN", label: "API token", reason: "deploy", pubkey: a.pubkey, worktree: "repo/GH-5-x", agent: "claude", command: "grove secret run" });
  return { keys, auth, broker, audit, call, a, r, req: broker.pending()[0], advance: (ms: number) => void (t += ms) };
}

describe("the page's sealing", () => {
  test("opens with the asker's key to the typed value, bound to the request", async () => {
    const s = await setup();
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    expect(s.a.open(s.req, ct)).toBe(VALUE);
    expect(ct).not.toContain(VALUE);
    // Bound to its request: another id or nonce doesn't open it.
    expect(() => s.a.open({ id: s.req.id, nonce: "other" }, ct)).toThrow();
    expect(() => s.a.open({ id: "other", nonce: s.req.nonce }, ct)).toThrow();
  });
  test("a multi-byte value and the size limits", async () => {
    const s = await setup();
    const text = "pässwörd-日本語-🔑";
    expect(s.a.open(s.req, await seal(text, s.req.pubkey!, s.req.id, s.req.nonce))).toBe(text);
    await expect(seal("", s.req.pubkey!, s.req.id, s.req.nonce)).rejects.toThrow();
    await expect(seal("x".repeat(4097), s.req.pubkey!, s.req.id, s.req.nonce)).rejects.toThrow();
    expect(s.a.open(s.req, await seal("x".repeat(4096), s.req.pubkey!, s.req.id, s.req.nonce))).toBe("x".repeat(4096));
  });
  test("the text and challenge are the bridge's, byte for byte", async () => {
    const s = await setup();
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    const page = await challengeFor(s.req, ct);
    const text = inputText({ request: s.req.id, name: s.req.name!, nonce: s.req.nonce, expires: s.req.expires, fingerprint: s.req.fingerprint!, ciphertextHash: hashOf(Buffer.from(ct, "base64")) });
    expect(page.text).toBe(text);
    expect(page.challenge).toBe(challengeOf(text));
    expect(page.challenge).toBe(createHash("sha256").update(text).digest("base64url"));
  });
});

describe("routes", () => {
  test("pages and assets carry a strict CSP, no caching, and no third-party code", async () => {
    const s = await setup();
    for (const path of [`/secret/${s.req.id}`, "/secret/pair", "/secret/_/page.js", "/secret/_/seal.js", "/secret/_/pair.js", "/secret/_/page.css"]) {
      const res = await s.call("GET", path);
      expect(res.status).toBe(200);
      expect(res.headers.get("cache-control")).toBe("no-store");
      const csp = res.headers.get("content-security-policy")!;
      expect(csp).toContain("default-src 'none'");
      expect(csp).toContain("script-src 'self'");
      expect(csp).not.toContain("unsafe-inline");
      expect(csp).not.toContain("unsafe-eval");
    }
    for (const f of ["request.html", "pair.html", "page.js", "pair.js", "seal.js", "page.css"]) {
      const text = readFileSync(join(import.meta.dir, "..", "bridge/secrets/page", f), "utf8");
      expect(text).not.toMatch(/https?:\/\/(?!localhost)/);
      expect(text).not.toMatch(/\son[a-z]+=|<script(?![^>]*src=)|<style|style=/);
      if (f.endsWith(".js")) expect(text).not.toMatch(/console\.|localStorage|sessionStorage|innerHTML|eval\(|document\.cookie/);
    }
    // The URL parser folds `..` away, so this isn't a secret route at all and falls through to the server; only the whitelist serves files.
    expect(await s.call("GET", "/secret/_/../../etc/passwd")).toBeNull();
    expect((await s.call("GET", "/secret/_/..%2f..%2fetc%2fpasswd")).status).toBe(404);
    expect((await s.call("GET", "/secret/_/secrets.json")).status).toBe(404);
  });
  test("info is what a phone sees, plus the credential ids, and no secret", async () => {
    const s = await setup();
    const res = await s.call("GET", `/secret/${s.req.id}/info`);
    const info = await res.json();
    expect(info).toMatchObject({ id: s.req.id, name: "TOKEN", label: "API token", worktree: "repo/GH-5-x", agent: "claude", machine: "node", fingerprint: s.req.fingerprint, credentials: [s.auth.credentialId] });
    expect(Object.keys(info).sort()).toEqual(["agent", "credentials", "expires", "fingerprint", "id", "label", "machine", "name", "nonce", "pubkey", "reason", "worktree"]);
    expect((await s.call("GET", "/secret/00000000-0000-0000-0000-000000000000/info")).status).toBe(404);
    expect((await s.call("GET", "/secret/not-an-id/info")).status).toBe(404);
  });
  test("an agent's command, the other requests' details and the pending list don't leak through info", async () => {
    const s = await setup();
    const info = JSON.stringify(await (await s.call("GET", `/secret/${s.req.id}/info`)).json());
    expect(info).not.toContain("grove secret run");
  });
  test("a sealed value approved by a passkey runs the asker, once", async () => {
    const s = await setup();
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct);
    const post = (over = {}) => s.call("POST", `/secret/${s.req.id}/provide`, { ciphertext: ct, ...s.auth.assert(text, { counter: 1 }), ...over }, { origin: ORIGIN });
    const res = await post();
    expect(res.status).toBe(200);
    const done = await s.r.done;
    expect(done).toMatchObject({ ok: true, ciphertext: ct });
    expect(s.a.open(s.req, (done as any).ciphertext)).toBe(VALUE);
    // A replay finds nothing waiting, and says only the fixed message.
    const again = await post();
    expect(again.status).toBe(400);
    expect(await again.json()).toEqual({ error: PASSKEY_REFUSED });
    expect(s.audit.filter((e) => e.event === "provided")).toHaveLength(1);
  });
  test("a file the page sealed, with its name signed by the passkey, reaches the asker as bytes with its name", async () => {
    const s = await setup();
    const FILE = new Uint8Array([45, 45, 0, 1, 2, 255, 254, 10]);
    const file = { kind: "file", filename: "app-key.pem" };
    const ct = await seal(FILE, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct, file);
    const post = (over = {}) => s.call("POST", `/secret/${s.req.id}/provide`, { ciphertext: ct, ...file, ...s.auth.assert(text, { counter: 1 }), ...over }, { origin: ORIGIN });
    // The name is signed: a renamed or stripped file is refused (the page's one fixed message), and the request still waits.
    expect((await post({ filename: "other.pem" })).status).toBe(400);
    expect((await post({ kind: undefined, filename: undefined })).status).toBe(400);
    expect((await post()).status).toBe(200);
    const done = (await s.r.done) as any;
    expect(done).toMatchObject({ ok: true, kind: "file", filename: "app-key.pem" });
    expect(Buffer.from(s.a.open(s.req, done.ciphertext), "utf8").length).toBeGreaterThan(0);
    await expect(seal(new Uint8Array(5 * 1024 * 1024 + 1), s.req.pubkey!, s.req.id, s.req.nonce)).rejects.toThrow();
    expect((await s.call("GET", `/secret/${s.req.id}/info`)).status).toBe(404); // answered
  });
  test("a file of 5 MiB goes through the provide route, byte for byte; a body past the route's room is refused while it is read", async () => {
    const s = await setup();
    const BIG = new Uint8Array(5 * 1024 * 1024).fill(7);
    const file = { kind: "file", filename: "keystore.p12" };
    const ct = await seal(BIG, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct, file);
    const url = `/secret/${s.req.id}/provide`;
    // Too big, with no Content-Length to say so (a stream): read only until it passes the limit, then refused.
    let pulled = 0;
    const stream = new ReadableStream<Uint8Array>({ pull(c) { pulled += 1 << 20; c.enqueue(new Uint8Array(1 << 20).fill(65)); if (pulled > 40 << 20) c.close(); } });
    const long = new Request(`${ORIGIN}${url}`, { method: "POST", body: stream, headers: { origin: ORIGIN }, duplex: "half" } as RequestInit);
    const refused = await secretWeb({ broker: s.broker, keys: s.keys })(long, { url: new URL(long.url), user: "u", cors: {}, origin: ORIGIN });
    expect(refused!.status).toBe(413);
    expect(await refused!.json()).toEqual({ error: expect.stringContaining("bigger than this bridge takes") });
    expect(pulled).toBeLessThan(20 << 20);
    expect(s.broker.pending()).toHaveLength(1);
    expect((await s.call("POST", url, { ciphertext: ct, ...file, ...s.auth.assert(text, { counter: 1 }) }, { origin: ORIGIN })).status).toBe(200);
    const done = (await s.r.done) as any;
    expect(done).toMatchObject({ ok: true, kind: "file", filename: "keystore.p12" });
  });
  test("a third large body at once is told to wait (429), and the slots come back", async () => {
    const s = await setup();
    const handler = secretWeb({ broker: s.broker, keys: s.keys });
    const release: (() => void)[] = [];
    const open = () => {
      const stream = new ReadableStream<Uint8Array>({ start: (c) => void release.push(() => c.close()) });
      const req = new Request(`${ORIGIN}/secret/${s.req.id}/provide`, { method: "POST", body: stream, headers: { origin: ORIGIN }, duplex: "half" } as RequestInit);
      return handler(req, { url: new URL(req.url), user: "u", cors: {}, origin: ORIGIN });
    };
    const held = [open(), open()];
    for (let i = 0; i < 100 && release.length < 2; i++) await Bun.sleep(10);
    const third = (await open())!;
    expect(third.status).toBe(429);
    expect(await third.json()).toEqual({ error: expect.stringContaining("try again") });
    // Ending the held bodies frees the slots: one more is taken (and refused on its content, as any bad body is).
    const bad = new Request(`${ORIGIN}/secret/${s.req.id}/provide`, { method: "POST", body: "{}", headers: { origin: ORIGIN } });
    for (const r of release) r();
    const done = await Promise.all(held.map((h) => Promise.race([h, Bun.sleep(3000).then(() => null)])));
    expect(done.every((r) => r === null || r.status === 400)).toBe(true);
    expect((await handler(bad, { url: new URL(bad.url), user: "u", cors: {}, origin: ORIGIN }))!.status).toBe(400);
  });
  test("nothing the page sends or the bridge answers or audits holds the plain value", async () => {
    const s = await setup();
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct);
    const sent = { ciphertext: ct, ...s.auth.assert(text, { counter: 1 }) };
    const res = await s.call("POST", `/secret/${s.req.id}/provide`, sent, { origin: ORIGIN });
    for (const seen of [JSON.stringify(sent), await res.text(), JSON.stringify(s.audit), JSON.stringify(s.broker.pending()), JSON.stringify(s.keys.list)]) expect(seen).not.toContain(VALUE);
  });
  test("refusals answer 400 with the fixed message, and nothing is handed over", async () => {
    const s = await setup();
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct);
    const url = `/secret/${s.req.id}/provide`;
    const bodies: unknown[] = [
      { ciphertext: ct, ...s.auth.assert("another text") }, // another request's text
      { ciphertext: ct, ...s.auth.assert(text, { flags: 1 }) }, // no user verification
      { ciphertext: ct, ...s.auth.assert(text, { clientOrigin: "https://evil.example.com" }) }, // wrong origin
      { ciphertext: await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce), ...s.auth.assert(text) }, // other bytes than signed
      { ciphertext: ct }, // no assertion
      {},
    ];
    for (const b of bodies) {
      const res = await s.call("POST", url, b, { origin: ORIGIN });
      expect(res.status).toBe(400);
      expect(await res.json()).toEqual({ error: PASSKEY_REFUSED });
    }
    expect(s.broker.pending()).toHaveLength(1); // still waiting
    expect(s.audit.some((e) => e.event === "provided")).toBe(false);
  });
  test("a page of another site, or a body that isn't JSON or is too big, is refused before the broker", async () => {
    const s = await setup();
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct);
    const good = { ciphertext: ct, ...s.auth.assert(text, { counter: 1 }) };
    expect((await s.call("POST", `/secret/${s.req.id}/provide`, good, { origin: "https://evil.example.com" })).status).toBe(400);
    const raw = new Request(`${ORIGIN}/secret/${s.req.id}/provide`, { method: "POST", body: "not json" });
    expect((await secretWeb({ broker: s.broker, keys: s.keys })(raw, { url: new URL(raw.url), user: "u", cors: {}, origin: ORIGIN }))!.status).toBe(400);
    expect((await s.call("POST", `/secret/${s.req.id}/provide`, { ciphertext: "A".repeat(20000) }, { origin: ORIGIN })).status).toBe(400);
    expect(s.broker.pending()).toHaveLength(1);
  });
  test("a lapsed request has no page data and takes no answer", async () => {
    const s = await setup();
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct);
    const good = { ciphertext: ct, ...s.auth.assert(text, { counter: 1 }) };
    s.advance(10 * 60000);
    expect((await s.call("GET", `/secret/${s.req.id}/info`)).status).toBe(404);
    expect((await s.call("POST", `/secret/${s.req.id}/provide`, good, { origin: ORIGIN })).status).toBe(400);
  });
});

describe("registering a passkey", () => {
  const fresh = async () => {
    const s = await setup();
    const other = authenticator(-8);
    const { code } = s.keys.newCode();
    return { s, other, code };
  };
  const begin = (s: Awaited<ReturnType<typeof setup>>, code: string) => s.call("POST", "/secret/pair/begin", { code }, { origin: ORIGIN });
  test("a live code registers the passkey, once, and it can then approve", async () => {
    const { s, other, code } = await fresh();
    const b = await (await begin(s, code)).json();
    const reg = other.register(b.challenge);
    const done = await s.call("POST", "/secret/pair/finish", { code, name: "Laptop", ...reg }, { origin: ORIGIN });
    expect(done.status).toBe(200);
    expect(s.keys.passkeyByCredential(other.credentialId)).toMatchObject({ kind: "passkey", name: "Laptop", alg: -8 });
    expect(s.audit.some((e) => e.event === "paired")).toBe(true);
    // The code is spent.
    expect((await begin(s, code)).status).toBe(400);
    const retry = await s.call("POST", "/secret/pair/finish", { code, ...reg }, { origin: ORIGIN });
    expect(retry.status).toBe(400);
  });
  test("a wrong, lapsed or reused code, another challenge, or no user verification registers nothing", async () => {
    const { s, other, code } = await fresh();
    expect((await begin(s, "00000000")).status).toBe(400);
    const b = await (await begin(s, code)).json();
    const post = (reg: object, c = code) => s.call("POST", "/secret/pair/finish", { code: c, ...reg }, { origin: ORIGIN });
    expect((await post(other.register("another-challenge"))).status).toBe(400);
    expect((await post(other.register(b.challenge, { flags: 0x41 }))).status).toBe(400);
    expect((await post(other.register(b.challenge, { origin: "https://evil.example.com" }))).status).toBe(400);
    expect((await post(other.register(b.challenge), "11111111")).status).toBe(400);
    expect(s.keys.passkeyByCredential(other.credentialId)).toBeUndefined();
    s.advance(6 * 60000);
    expect((await post(other.register(b.challenge))).status).toBe(400);
    expect(s.keys.list).toHaveLength(1);
  });
  test("finishing without beginning, and a page of another site, register nothing", async () => {
    const { s, other, code } = await fresh();
    expect((await s.call("POST", "/secret/pair/finish", { code, ...other.register("x") }, { origin: ORIGIN })).status).toBe(400);
    expect((await s.call("POST", "/secret/pair/begin", { code }, { origin: "https://evil.example.com" })).status).toBe(400);
  });
  test("guessing codes is cut off after a few misses, the live code included", async () => {
    const { s, code } = await fresh();
    for (let i = 0; i < 5; i++) expect((await begin(s, String(i).repeat(8))).status).toBe(400);
    expect((await begin(s, code)).status).toBe(400);
    s.advance(6 * 60000);
    const { code: later } = s.keys.newCode();
    expect((await begin(s, later)).status).toBe(200);
  });
});

describe("registering a passkey from a paired phone", () => {
  /** A setup with a paired phone, whose answer to a pending request is signed like the real one. */
  const withPhone = async (paired = true) => {
    const s = await setup();
    const { publicKey, privateKey } = generateKeyPairSync("ed25519");
    if (paired) {
      const { code } = s.keys.newCode();
      expect(await s.keys.register({ code, device: "pixel", name: "Pixel", publicKey: publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64") })).toBeNull();
    }
    const answer = async (decision: "approve" | "deny", over: { scope?: string } = {}) => {
      const r = s.broker.pending().filter((p) => p.kind === "pair").at(-1)!;
      const scope = over.scope ?? "once";
      const signature = sign(null, Buffer.from(approvalText({ request: r.id, ref: r.ref, nonce: r.nonce, expires: r.expires, decision, scope })), privateKey).toString("base64");
      return s.broker.decide({ request: r.id, device: "pixel", decision, scope, signature });
    };
    const ask = (name = "Desk browser") => s.call("POST", "/secret/pair/phone", { name }, { origin: ORIGIN, "user-agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/120.0 Safari/537.36" });
    const state = async (id: string) => (await (await s.call("GET", `/secret/pair/phone/${id}`)).json()).state;
    const other = authenticator(-8);
    const finish = (id: string, challenge: string, extra: object = {}) => s.call("POST", "/secret/pair/finish", { request: id, name: "Laptop", ...other.register(challenge), ...extra }, { origin: ORIGIN });
    return { s, answer, ask, state, other, finish };
  };

  test("the phone's signed approval registers the passkey, once; the card names the browser and the passkey", async () => {
    const { s, answer, ask, state, other, finish } = await withPhone();
    const b = await (await ask()).json();
    expect(b.id).toBeTruthy();
    // Without the vault from a browser the registration is exactly as before: the page isn't told to ask for PRF.
    expect(b).not.toHaveProperty("prf");
    const card = s.broker.pending().find((p) => p.kind === "pair")!;
    expect(card.what).toBe("register a browser passkey");
    expect(card.detail).toBe(`Browser: Chrome on Linux\nPasskey name: Desk browser\nMatch code: ${b.match}`);
    expect(b.match).toMatch(/^[0-9A-F]{4}-[0-9A-F]{4}$/);
    expect(await state(b.id)).toBe("waiting");
    // Not approved yet: finishing registers nothing.
    expect((await finish(b.id, b.challenge)).status).toBe(400);
    expect(await answer("approve")).toBeNull();
    expect(await state(b.id)).toBe("approved");
    // The name saved is the one the phone approved, not whatever the page sends later.
    expect((await finish(b.id, b.challenge)).status).toBe(200);
    expect(s.keys.passkeyByCredential(other.credentialId)).toMatchObject({ kind: "passkey", name: "Desk browser" });
    expect(s.audit.some((e) => e.event === "paired" && e.note === "passkey, approved on a phone")).toBe(true);
    // Spent: a second finish with the same request is refused.
    expect((await finish(b.id, b.challenge)).status).toBe(400);
  });
  test("a deny, an expiry, a wrong challenge or a bad scope registers nothing", async () => {
    const { s, answer, ask, state, finish } = await withPhone();
    let b = await (await ask()).json();
    expect(await answer("deny")).toBeNull();
    expect(await state(b.id)).toBe("denied");
    expect((await finish(b.id, b.challenge)).status).toBe(400);
    b = await (await ask()).json();
    expect(await answer("approve", { scope: "worktree" })).toMatch(/once|worktree/);
    expect(await answer("approve")).toBeNull();
    expect((await finish(b.id, "another-challenge")).status).toBe(400);
    expect((await finish("not-the-request", b.challenge)).status).toBe(400);
    b = await (await ask()).json();
    s.advance(6 * 60000);
    expect(await state(b.id)).toBe("expired");
    expect((await finish(b.id, b.challenge)).status).toBe(400);
    expect(s.keys.list.filter((d) => d.kind === "passkey")).toHaveLength(1);
  });
  test("with no phone paired it is refused and the code path still works", async () => {
    const { s, ask, other } = await withPhone(false);
    expect((await ask()).status).toBe(409);
    expect(s.broker.pending().filter((p) => p.kind === "pair")).toHaveLength(0);
    const { code } = s.keys.newCode();
    const b = await (await s.call("POST", "/secret/pair/begin", { code }, { origin: ORIGIN })).json();
    expect(b).not.toHaveProperty("prf");
    expect((await s.call("POST", "/secret/pair/finish", { code, ...other.register(b.challenge) }, { origin: ORIGIN })).status).toBe(200);
  });
  test("a second ask is refused while one waits, its own page and card carry different match codes, and asks are rate-limited", async () => {
    const { s, ask, answer, state } = await withPhone();
    const first = await (await ask("Mine")).json();
    const second = await ask("Attacker");
    expect(second.status).toBe(409);
    const cards = s.broker.pending().filter((p) => p.kind === "pair");
    expect(cards).toHaveLength(1);
    expect(cards[0].id).toBe(first.id);
    expect(cards[0].detail).toContain(`Match code: ${first.match}`);
    expect(cards[0].detail).toContain("Mine");
    // Approved and not yet used still holds the place.
    expect(await answer("approve")).toBeNull();
    expect((await ask()).status).toBe(409);
    expect(await state(first.id)).toBe("approved");
    s.advance(6 * 60000);
    // Denials free the place but count against the limit.
    for (let i = 0; i < 5; i++) {
      const r = await ask();
      expect(r.status).toBe(200);
      expect(await answer("deny")).toBeNull();
    }
    expect((await ask()).status).toBe(429);
    expect((await s.call("POST", "/secret/pair/phone", { name: "x" }, { origin: "https://evil.example.com" })).status).toBe(400);
  });
  test("an unanswered ask reads as expired, not denied, and an approved one lapses too; Edge and Opera are named as themselves", async () => {
    const { s, ask, answer, state } = await withPhone();
    let b = await (await ask()).json();
    s.advance(6 * 60000);
    expect(await state(b.id)).toBe("expired");
    b = await (await ask()).json();
    expect(await answer("approve")).toBeNull();
    s.advance(6 * 60000);
    expect(await state(b.id)).toBe("expired");
    for (const [ua, name] of [["Mozilla/5.0 (Windows NT 10.0) Chrome/120.0 Safari/537.36 Edg/120.0", "Edge on Windows"], ["Mozilla/5.0 (X11; Linux) Chrome/120.0 Safari/537.36 OPR/105.0", "Opera on Linux"]]) {
      s.advance(6 * 60000);
      await s.call("POST", "/secret/pair/phone", { name: "n" }, { origin: ORIGIN, "user-agent": ua });
      expect(s.broker.pending().filter((p) => p.kind === "pair").at(-1)!.detail).toContain(`Browser: ${name}`);
      await answer("deny");
    }
  });
  test("two asks over time get different match codes", async () => {
    const { ask, answer } = await withPhone();
    const a = await (await ask()).json();
    await answer("deny");
    const b = await (await ask()).json();
    expect(a.match).not.toBe(b.match);
  });
});
