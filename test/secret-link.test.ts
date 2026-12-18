// One passkey for linked machines, end to end through two real bridges: L serves the page and forwards,
// P holds the request and checks the assertion itself. The authenticator and every value are made up.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createDecipheriv, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, sign } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { startBridge } from "../bridge/server";
import { secrets, type SecretsExtension } from "../bridge/secrets";
import { PASSKEY_REFUSED } from "../bridge/secrets/passkey";
import { approvalText } from "../bridge/secrets/keys";
import { linkOrigin, matchCode, trustList } from "../bridge/secrets/link";
import { LinkPeer, linkTargets, linkUrl } from "../bridge/secrets/link-client";
import { challengeFor, seal } from "../bridge/secrets/page/seal.js";
import { authenticator, ORIGIN } from "./passkey-fixture";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const VALUE = "not-a-real-token-8080";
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

const phone = () => {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  return { raw: publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64"), privateKey };
};

const sockAsk = (path: string, msg: unknown, hold = false) =>
  new Promise<any>((resolve) => {
    const c = connect(path);
    let buf = "";
    c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
    c.on("data", (d) => {
      buf += d;
      if (hold && buf.includes("\n")) resolve(JSON.parse(buf.split("\n")[0]));
    });
    // A request still waiting when a test ends is closed with the bridge: that is an answer of "nothing", not an error.
    c.on("end", () => !hold && resolve(buf.trim() ? JSON.parse(buf.trim().split("\n").pop()!) : { ok: false, error: "closed" }));
    c.on("error", () => resolve({ ok: false, error: "closed" }));
  });

const until = async <T>(fn: () => T | Promise<T>, what = "condition") => {
  for (let i = 0; i < 300; i++) {
    const v = await fn();
    if (v) return v;
    await Bun.sleep(10);
  }
  throw new Error(`timed out waiting for ${what}`);
};

let dir: string;
const stops: (() => void)[] = [];
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-link-"))));
afterEach(() => {
  for (const s of stops.splice(0)) s();
  rmSync(dir, { recursive: true, force: true });
});

/** P holds the request, L serves the page. `trust` is what P lists (default: L's origin); `links` false leaves L unlinked. */
async function setup(o: { trust?: string[]; links?: boolean; phone?: boolean } = {}) {
  const fake = await startFakeHerdr({ panes: [] });
  const peer = () => ({ pid: 4242, cwd: join("home", "u", "dev", "repo", "GH-5-x"), command: "claude" });
  const dirP = join(dir, "p"), dirL = join(dir, "l");
  const sockP = join(dirP, "s.sock"), sockL = join(dirL, "s.sock");
  const start = (ext: ReturnType<typeof secrets>) => startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC), extensions: [ext] });
  const P = start(secrets({ dir: dirP, socketPath: sockP, trust: o.trust ?? [ORIGIN], peer }));
  await P.ready;
  const L = start(secrets({ dir: dirL, socketPath: sockL, links: o.links === false ? [] : [`ws://127.0.0.1:${P.server.port}/ws`], baseUrl: async () => ORIGIN, peer }));
  await L.ready;
  stops.push(() => (P.stop?.(), L.stop?.()));
  const px = P.extensions[0] as SecretsExtension;
  const lx = L.extensions[0] as SecretsExtension;
  // P's phone is paired; L's passkey is registered on L only.
  const ph = phone();
  if (o.phone !== false) {
    const { code } = px.keys.newCode();
    expect(await px.keys.register({ code, device: "pixel", name: "Pixel", publicKey: ph.raw })).toBeNull();
  }
  const auth = authenticator();
  await lx.keys.addPasskey({ credentialId: auth.credentialId, publicKey: auth.publicKey, alg: -7, counter: 0, name: "Desk" });
  const callL = async (method: string, path: string, body?: unknown, origin = ORIGIN) => {
    const req = new Request(`${origin}${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body) });
    return (await lx.httpPrefix!["/secret/"](req, { url: new URL(req.url), user: "u", cors: {}, origin }))!;
  };
  /** The phone of P decides a waiting request. */
  const decide = (r: { id: string; ref: string; nonce: string; expires: number }, decision = "approve") =>
    px.broker.decide({ request: r.id, device: "pixel", decision, scope: "once", signature: sign(null, Buffer.from(approvalText({ request: r.id, ref: r.ref, nonce: r.nonce, expires: r.expires, decision, scope: "once" })), ph.privateKey).toString("base64") });
  /** An agent on P asks for a typed value (with no phone paired it is refused, but a typed ask only needs a paired device of any kind). */
  const a = asker();
  const asked = sockAsk(sockP, { op: "ask", name: "TOKEN", label: "API token", reason: "deploy", pubkey: a.pubkey, pid: 4242, cwd: "/x" });
  const req = o.phone === false ? ({ id: "" } as any) : await until(() => px.broker.pending().find((r) => r.kind === "input"), "the request on P");
  const ws = async (url: string) => {
    const s = new WebSocket(url);
    const msgs: any[] = [];
    s.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
    await new Promise((r) => (s.onopen = r));
    return { s, next: (pred: (m: any) => boolean) => until(() => msgs.find(pred), "a message") };
  };
  return { P, L, px, lx, ph, auth, a, asked, req, callL, decide, sockP, sockL, dirP, dirL, ws, wsP: () => ws(`ws://127.0.0.1:${P.server.port}/ws`), wsL: () => ws(`ws://127.0.0.1:${L.server.port}/ws`) };
}
type S = Awaited<ReturnType<typeof setup>>;

/** Trusts L's passkey on P as a person would: ask from the page, approve on P's phone. */
async function trustIt(s: S) {
  await until(async () => (await s.callL("GET", `/secret/link/${await keyOf(s)}/${s.req.id}/info`)).status === 200, "L to see the request");
  const key = await keyOf(s);
  const first = await (await s.callL("POST", `/secret/link/${key}/trust`, { credentialId: s.auth.credentialId })).json();
  expect(first.state).toBe("waiting");
  const card = await until(() => s.px.broker.pending().find((r) => r.kind === "pair"), "the card on P's phone");
  expect(await s.decide(card)).toBeNull();
  await until(async () => (await (await s.callL("POST", `/secret/link/${key}/trust`, { credentialId: s.auth.credentialId })).json()).state === "trusted", "P to trust it");
  await until(async () => (await (await s.callL("GET", `/secret/link/${key}/${s.req.id}/info`)).json()).credentials.includes(s.auth.credentialId), "L to learn it");
  return { key, card, first };
}
/** The key L's page address names P by: read from what grove tui is told. */
async function keyOf(s: S): Promise<string> {
  const r = await until(async () => (await sockAsk(s.sockL, { op: "pending" })).requests.find((x: any) => x.linked), "L to list the request");
  return r.url.split("/")[5];
}

/** What the page does: seal, sign the challenge with the passkey, post. */
async function answer(s: S, key: string, o: { value?: string; counter?: number; sealedFor?: string } = {}) {
  const info = await (await s.callL("GET", `/secret/link/${key}/${s.req.id}/info`)).json();
  const ct = await seal(o.value ?? VALUE, info.pubkey, info.id, info.nonce);
  const { text } = await challengeFor(info, o.sealedFor ?? ct);
  const asr = s.auth.assert(text, { counter: o.counter ?? 1 });
  return { ct, asr, post: (body: Record<string, unknown>) => s.callL("POST", `/secret/link/${key}/${s.req.id}/provide`, body) };
}

describe("one passkey for linked machines", () => {
  test("a passkey P's phone trusted answers a request on P, through L, and P's agent opens the value", async () => {
    const s = await setup();
    const { key, card } = await trustIt(s);
    // The card is the phone's: it names L's origin and the passkey, and carries a code derived from the key.
    expect(card.what).toBe("trust a passkey from a linked bridge");
    expect(card.detail).toBe(`Linked bridge: ${ORIGIN}\nPasskey name: Desk\nMatch code: ${matchCode(s.auth.credentialId, s.auth.publicKey)}`);

    const { ct, asr, post } = await answer(s, key);
    const res = await post({ credentialId: asr.credentialId, ciphertext: ct, authenticatorData: asr.authenticatorData, clientDataJSON: asr.clientDataJSON, signature: asr.signature });
    expect(res.status).toBe(200);
    const out = await s.asked;
    expect(out).toMatchObject({ ok: true, device: expect.stringMatching(/^linked-/), request: s.req.id });
    expect(s.a.open(s.req, out.ciphertext)).toBe(VALUE);
    expect(JSON.stringify(out)).not.toContain(VALUE);
    const audit = readFileSync(join(s.dirP, "audit.log"), "utf8");
    expect(audit).toContain('"event":"provided"');
    expect(audit).toContain('"note":"linked passkey"');
    expect(audit).not.toContain(VALUE);
    // The counter is kept on P, in its own file.
    expect(JSON.parse(readFileSync(join(s.dirP, "linked-passkeys.json"), "utf8"))[0]).toMatchObject({ origin: ORIGIN, counter: 1 });
    expect(existsSync(join(s.dirL, "linked-passkeys.json"))).toBe(false);
    // Linked passkeys never appear among P's own devices.
    expect(readFileSync(join(s.dirP, "devices.json"), "utf8")).not.toContain(s.auth.credentialId);
  });

  test("L lists the peer's request for grove tui with the page on its own bridge", async () => {
    const s = await setup();
    await until(async () => (await sockAsk(s.sockL, { op: "pending" })).requests.length === 1, "the request on L");
    const [r] = (await sockAsk(s.sockL, { op: "pending" })).requests;
    expect(r).toMatchObject({ id: s.req.id, name: "TOKEN", label: "API token", worktree: "repo/GH-5-x", linked: true, machine: expect.any(String), url: expect.stringMatching(new RegExp(`^${ORIGIN}/secret/link/[0-9a-f]{8}/${s.req.id}$`)) });
    expect(Object.keys(r).sort()).toEqual(["agent", "expires", "id", "label", "linked", "machine", "name", "url", "worktree"]);
    // The page itself, and what it is told: the request as a phone sees it, no value.
    const key = await keyOf(s);
    const page = await s.callL("GET", `/secret/link/${key}/${s.req.id}`);
    expect(page.status).toBe(200);
    expect(page.headers.get("content-security-policy")).toContain("script-src 'self'");
    const info = await (await s.callL("GET", `/secret/link/${key}/${s.req.id}/info`)).json();
    expect(info).toMatchObject({ id: s.req.id, fingerprint: s.req.fingerprint, pubkey: s.req.pubkey, nonce: s.req.nonce, credentials: [], untrusted: [{ credentialId: s.auth.credentialId, name: "Desk" }], peer: expect.stringContaining("127.0.0.1") });
  });

  test("L can't change the sealed value: an assertion over other bytes is refused by P, and the request still waits", async () => {
    const s = await setup();
    const { key } = await trustIt(s);
    const good = await answer(s, key);
    const other = await seal("another-made-up-value", s.req.pubkey!, s.req.id, s.req.nonce);
    const res = await good.post({ credentialId: good.asr.credentialId, ciphertext: other, authenticatorData: good.asr.authenticatorData, clientDataJSON: good.asr.clientDataJSON, signature: good.asr.signature });
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: PASSKEY_REFUSED });
    expect(s.px.broker.pending().some((r) => r.id === s.req.id)).toBe(true);
    expect(readFileSync(join(s.dirP, "audit.log"), "utf8")).toContain("the challenge isn't this request's");
    // The unchanged bytes still go through.
    expect((await good.post({ credentialId: good.asr.credentialId, ciphertext: good.ct, authenticatorData: good.asr.authenticatorData, clientDataJSON: good.asr.clientDataJSON, signature: good.asr.signature })).status).toBe(200);
    expect(s.a.open(s.req, (await s.asked).ciphertext)).toBe(VALUE);
  });

  test("an assertion can't be replayed: the request is spent, and a later request needs a newer counter", async () => {
    const s = await setup();
    const { key } = await trustIt(s);
    const a1 = await answer(s, key);
    const body = { credentialId: a1.asr.credentialId, ciphertext: a1.ct, authenticatorData: a1.asr.authenticatorData, clientDataJSON: a1.asr.clientDataJSON, signature: a1.asr.signature };
    expect((await a1.post(body)).status).toBe(200);
    await s.asked;
    expect(await (await a1.post(body)).json()).toEqual({ error: PASSKEY_REFUSED });

    // A second request on P: an assertion with the counter already used is refused by P, whatever L forwards.
    const b = asker();
    void sockAsk(s.sockP, { op: "ask", name: "TOKEN2", label: "", reason: "", pubkey: b.pubkey, pid: 4242, cwd: "/x" });
    const req2 = await until(() => s.px.broker.pending().find((r) => r.kind === "input" && r.name === "TOKEN2"), "the second request");
    await until(async () => (await s.callL("GET", `/secret/link/${key}/${req2.id}/info`)).status === 200, "L to see it");
    const info = await (await s.callL("GET", `/secret/link/${key}/${req2.id}/info`)).json();
    const ct = await seal(VALUE, info.pubkey, info.id, info.nonce);
    const { text } = await challengeFor(info, ct);
    const stale = s.auth.assert(text, { counter: 1 });
    const post = (asr: typeof stale) => s.callL("POST", `/secret/link/${key}/${req2.id}/provide`, { credentialId: asr.credentialId, ciphertext: ct, authenticatorData: asr.authenticatorData, clientDataJSON: asr.clientDataJSON, signature: asr.signature });
    expect((await post(stale)).status).toBe(400);
    expect((await post(s.auth.assert(text, { counter: 2 }))).status).toBe(200);
  });

  test("P checks the origin and the RP ID it approved, not the ones in the message", async () => {
    const s = await setup();
    const { key } = await trustIt(s);
    const info = await (await s.callL("GET", `/secret/link/${key}/${s.req.id}/info`)).json();
    const ct = await seal(VALUE, info.pubkey, info.id, info.nonce);
    const { text } = await challengeFor(info, ct);
    // An assertion made for P's own address (a passkey of another origin, or a look-alike page) is not L's.
    const wrong = s.auth.assert(text, { origin: "https://p.example.ts.net" });
    const res = await s.callL("POST", `/secret/link/${key}/${s.req.id}/provide`, { credentialId: wrong.credentialId, ciphertext: ct, authenticatorData: wrong.authenticatorData, clientDataJSON: wrong.clientDataJSON, signature: wrong.signature });
    expect(res.status).toBe(400);
    expect(readFileSync(join(s.dirP, "audit.log"), "utf8")).toMatch(/the origin isn't this bridge's|the RP ID isn't this bridge's/);
    // No user verification: refused.
    const noUv = s.auth.assert(text, { flags: 0x01 });
    const auditBefore = readFileSync(join(s.dirP, "audit.log"), "utf8");
    expect((await s.callL("POST", `/secret/link/${key}/${s.req.id}/provide`, { credentialId: noUv.credentialId, ciphertext: ct, authenticatorData: noUv.authenticatorData, clientDataJSON: noUv.clientDataJSON, signature: noUv.signature })).status).toBe(400);
    // The reason is P's: it is in P's audit trail (the caller only ever sees the one fixed message).
    expect(readFileSync(join(s.dirP, "audit.log"), "utf8").slice(auditBefore.length)).toContain("no user verification");
    expect(s.px.broker.pending().some((r) => r.id === s.req.id)).toBe(true);
  });

  test("a passkey P's phone never approved can't answer, even sent straight to P", async () => {
    const s = await setup();
    await until(async () => (await sockAsk(s.sockL, { op: "pending" })).requests.length === 1, "the request on L");
    const key = await keyOf(s);
    const { ct, asr, post } = await answer(s, key);
    // Through L: not in the peer's list.
    expect((await post({ credentialId: asr.credentialId, ciphertext: ct, authenticatorData: asr.authenticatorData, clientDataJSON: asr.clientDataJSON, signature: asr.signature })).status).toBe(400);
    // Straight to P, as a rogue client on the tailnet would (a trusted origin, an unapproved passkey).
    const c = await s.wsP();
    c.s.send(JSON.stringify({ t: "secrets.link.provide", id: 7, origin: ORIGIN, request: s.req.id, credentialId: asr.credentialId, ciphertext: ct, authenticatorData: asr.authenticatorData, clientDataJSON: asr.clientDataJSON, signature: asr.signature }));
    expect(await c.next((m) => m.id === 7)).toMatchObject({ t: "error", message: PASSKEY_REFUSED });
    expect(s.px.broker.pending().some((r) => r.id === s.req.id)).toBe(true);
    c.s.close();
  });

  test("P refuses a link it isn't set up to trust", async () => {
    const s = await setup({ trust: ["https://elsewhere.example.ts.net"] });
    const c = await s.wsP();
    for (const t of ["secrets.link.watch", "secrets.link.trust", "secrets.link.provide", "secrets.link.untrust"]) {
      c.s.send(JSON.stringify({ t, id: t, origin: ORIGIN, request: s.req.id, credentialId: s.auth.credentialId, publicKey: s.auth.publicKey, alg: -7 }));
      expect(await c.next((m) => m.id === t)).toMatchObject({ t: "error", message: "This bridge doesn't trust that link." });
    }
    c.s.close();
    // L, listing P, can't get its watch accepted: it sees nothing of P.
    await Bun.sleep(200);
    expect((await sockAsk(s.sockL, { op: "pending" })).requests).toEqual([]);
    expect((await s.callL("GET", `/secret/link/${linkKey(s)}/${s.req.id}/info`)).status).toBe(409); // the link never came up
  });

  test("with no phone paired on P nothing is trusted: the ask is denied and no card is made", async () => {
    const s = await setup({ phone: false });
    // A passkey on P itself stands in for a paired device so that an ask can be made at all; it is not a phone.
    const pk = authenticator();
    await s.px.keys.addPasskey({ credentialId: pk.credentialId, publicKey: pk.publicKey, alg: -7, counter: 0, name: "P" });
    const b = asker();
    void sockAsk(s.sockP, { op: "ask", name: "T", label: "", reason: "", pubkey: b.pubkey, pid: 4242, cwd: "/x" });
    const req = await until(() => s.px.broker.pending().find((r) => r.kind === "input"), "a request on P");
    const key = await keyOf(s);
    await until(async () => (await s.callL("GET", `/secret/link/${key}/${req.id}/info`)).status === 200, "L to see it");
    const r = await (await s.callL("POST", `/secret/link/${key}/trust`, { credentialId: s.auth.credentialId })).json();
    expect(r).toMatchObject({ state: "denied", error: expect.stringContaining("No phone is paired") });
    expect(s.px.broker.pending().some((x) => x.kind === "pair")).toBe(false);
  });

  test("a bridge without the settings has none of it: link messages are unknown and the page routes are not there", async () => {
    const s = await setup({ links: false });
    const c = await s.wsL();
    c.s.send(JSON.stringify({ t: "secrets.link.watch", id: 1, origin: ORIGIN }));
    expect(await c.next((m) => m.id === 1)).toMatchObject({ t: "error", message: expect.stringContaining("unknown message") });
    expect((await s.callL("GET", `/secret/link/abcdef01/${s.req.id}`)).status).toBe(404);
    expect((await sockAsk(s.sockL, { op: "pending" })).requests).toEqual([]);
    expect((await sockAsk(s.sockL, { op: "passkeys" })).passkeys.every((p: any) => !p.origin)).toBe(true);
    c.s.close();
  });

  test("the page must be opened at the address L told P; another name can't use the passkey", async () => {
    const s = await setup();
    const key = await keyOf(s);
    const res = await s.callL("GET", `/secret/link/${key}/${s.req.id}/info`, undefined, "https://other-name.example.ts.net");
    expect(res.status).toBe(409);
    expect((await s.callL("POST", `/secret/link/${key}/trust`, { credentialId: s.auth.credentialId }, "https://other-name.example.ts.net")).status).toBe(409);
    expect((await s.callL("GET", `/secret/link/00000000/${s.req.id}/info`)).status).toBe(404);
  });

  test("P's phone can deny a passkey, and removing it on P (or on L) stops it at once", async () => {
    const s = await setup();
    const key = await keyOf(s);
    const post = () => s.callL("POST", `/secret/link/${key}/trust`, { credentialId: s.auth.credentialId });
    expect((await (await post()).json()).state).toBe("waiting");
    const card = await until(() => s.px.broker.pending().find((r) => r.kind === "pair"), "the card");
    expect(await s.decide(card, "deny")).toBeNull();
    await until(async () => (await (await post()).json()).state === "denied", "the denial");
    // Trusted this time; P removes it by id.
    const t = await trustIt(s);
    const c = await s.wsP();
    c.s.send(JSON.stringify({ t: "secrets.passkeys", id: 1 }));
    const list = await c.next((m) => m.id === 1 && m.t === "secrets.passkeys");
    expect(list.passkeys).toEqual([{ id: expect.stringMatching(/^linked-/), name: "Desk", created: expect.any(Number), origin: ORIGIN }]);
    c.s.send(JSON.stringify({ t: "secrets.passkey.remove", id: 2, device: list.passkeys[0].id }));
    expect((await c.next((m) => m.id === 2)).t).toBe("ok");
    const ct = await seal(VALUE, s.req.pubkey!, s.req.id, s.req.nonce);
    const { text } = await challengeFor(s.req, ct);
    const asr = s.auth.assert(text);
    c.s.send(JSON.stringify({ t: "secrets.link.provide", id: 3, origin: ORIGIN, request: s.req.id, credentialId: asr.credentialId, ciphertext: ct, authenticatorData: asr.authenticatorData, clientDataJSON: asr.clientDataJSON, signature: asr.signature }));
    expect(await c.next((m) => m.id === 3)).toMatchObject({ t: "error", message: PASSKEY_REFUSED });
    expect(t.key).toBe(key);
    // L's page stops offering it, and offers to ask again.
    await until(async () => {
      const info = await (await s.callL("GET", `/secret/link/${key}/${s.req.id}/info`)).json();
      return info.credentials.length === 0 && info.untrusted.length === 1;
    }, "L's page to drop the removed passkey");
    c.s.close();
  });

  test("the page polling for P's phone is never rate limited by L; P limits new asks itself", async () => {
    const s = await setup();
    const key = await keyOf(s);
    const post = async () => (await s.callL("POST", `/secret/link/${key}/trust`, { credentialId: s.auth.credentialId })).status;
    for (let i = 0; i < 40; i++) expect(await post()).toBe(200);
    expect(s.px.broker.pending().filter((r) => r.kind === "pair")).toHaveLength(1); // polls didn't make more cards
  });

  test("grove secret unpair-browser on L (the socket) tells P too", async () => {
    const s = await setup();
    await trustIt(s);
    const id = s.lx.keys.list.find((d) => d.kind === "passkey")!.id;
    expect(await sockAsk(s.sockL, { op: "passkey-remove", id })).toEqual({ ok: true });
    await until(() => JSON.parse(readFileSync(join(s.dirP, "linked-passkeys.json"), "utf8")).length === 0, "P to drop it");
  });

  test("a peer stopped while its address is looked up never connects", async () => {
    let opened = 0;
    class FakeWS { constructor() { opened++; } close() {} }
    let release!: (v: string) => void;
    const peer = new LinkPeer("ws://127.0.0.1:9/ws", { origin: () => new Promise((r) => (release = r)), log: () => {}, WS: FakeWS as unknown as typeof WebSocket });
    peer.start();
    peer.stop();
    release(ORIGIN);
    await Bun.sleep(20);
    expect(opened).toBe(0);
  });

  test("removing the passkey on L tells P to stop trusting it", async () => {
    const s = await setup();
    await trustIt(s);
    expect(JSON.parse(readFileSync(join(s.dirP, "linked-passkeys.json"), "utf8"))).toHaveLength(1);
    const id = s.lx.keys.list.find((d) => d.kind === "passkey")!.id;
    const c = await s.wsL();
    c.s.send(JSON.stringify({ t: "secrets.passkey.remove", id: 1, device: id }));
    expect((await c.next((m) => m.id === 1)).t).toBe("ok");
    await until(() => JSON.parse(readFileSync(join(s.dirP, "linked-passkeys.json"), "utf8")).length === 0, "P to drop it");
    c.s.close();
  });
});

const linkKey = (s: S) => new LinkPeer(`ws://127.0.0.1:${s.P.server.port}/ws`, { origin: async () => null, log: () => {} }).key;

describe("the settings", () => {
  test("GM_SECRETS_TRUST takes https origins only, GM_SECRETS_LINKS bridge addresses", () => {
    expect(linkOrigin("box.example.ts.net")).toBe("https://box.example.ts.net");
    expect(linkOrigin("https://box.example.ts.net:8443/")).toBe("https://box.example.ts.net:8443");
    expect(linkOrigin("http://box.example.ts.net")).toBeNull();
    expect(linkOrigin("https://box.example.ts.net/path")).toBeNull();
    expect(linkOrigin("https://u:p@box.example.ts.net")).toBeNull();
    expect(trustList(" https://a.example.ts.net, nope://x, a.example.ts.net ,b.example.ts.net")).toEqual({ origins: ["https://a.example.ts.net", "https://b.example.ts.net"], bad: ["nope://x"] });
    expect(trustList(undefined)).toEqual({ origins: [], bad: [] });
    expect(linkUrl("box.example.ts.net")).toBe("wss://box.example.ts.net/ws");
    expect(linkUrl("ws://box.example.ts.net/ws")).toBeNull();
    expect(linkUrl("ws://127.0.0.1:9/ws")).toBe("ws://127.0.0.1:9/ws");
    expect(linkTargets("a.example.ts.net,https://a.example.ts.net,ftp://x")).toEqual({ urls: ["wss://a.example.ts.net/ws"], bad: ["ftp://x"] });
  });
  test("both are off unless set", async () => {
    const { secretsConfigFromEnv } = await import("../bridge/secrets");
    expect(secretsConfigFromEnv({})).toMatchObject({ links: [], trust: [] });
    expect(secretsConfigFromEnv({ GM_SECRETS_LINKS: "a.example.ts.net", GM_SECRETS_TRUST: "b.example.ts.net" })).toMatchObject({ links: ["wss://a.example.ts.net/ws"], trust: ["https://b.example.ts.net"] });
  });
});
