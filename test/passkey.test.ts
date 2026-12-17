// A passkey approves a typed secret: refusals first. Whatever is wrong with an assertion (another
// request's text, other sealed bytes, a wrong origin or RP ID, no user verification, a counter
// that didn't move, a lapsed or answered request, an unregistered or phone key) nothing is handed
// over, and the answer is one fixed message. Values are made up and never appear in an answer.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { generateKeyPairSync, randomBytes } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Broker, type AuditEntry, type PendingRequest } from "../bridge/secrets/broker";
import { hashOf, inputText } from "../bridge/secrets/input";
import { DeviceKeys } from "../bridge/secrets/keys";
import { checkRegistration, challengeOf, PASSKEY_REFUSED } from "../bridge/secrets/passkey";
import { authenticator, ORIGIN } from "./passkey-fixture";

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-passkey-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

const sealed = () => randomBytes(32 + 12 + 5 + 16).toString("base64");
const pubkey = () => (generateKeyPairSync("x25519").publicKey.export({ format: "der", type: "spki" }) as Buffer).subarray(-32).toString("base64");

async function setup(alg: -7 | -8 = -7) {
  let t = 1_000_000;
  const keys = new DeviceKeys(join(dir, "devices.json"), () => t);
  const auth = authenticator(alg);
  expect(await keys.addPasskey({ credentialId: auth.credentialId, publicKey: auth.publicKey, alg, counter: 0, name: "Laptop" })).toBeNull();
  const audit: AuditEntry[] = [];
  const broker = new Broker({ keys, machine: "node", vault: "Grove", now: () => t, audit: (e) => void audit.push(e), onChange: () => {}, readSecret: async () => "unused" });
  const ask = () => broker.ask({ name: "TOKEN", label: "Token", reason: "deploy", pubkey: pubkey(), worktree: "repo/GH-5-x", agent: "claude", command: "claude" });
  const textOf = (r: PendingRequest, ct: string) =>
    inputText({ request: r.id, name: r.name!, nonce: r.nonce, expires: r.expires, fingerprint: r.fingerprint!, ciphertextHash: hashOf(Buffer.from(ct, "base64")) });
  return { keys, auth, broker, audit, ask, textOf, advance: (ms: number) => void (t += ms) };
}

/** Whether the asker was handed anything yet. */
const settled = (p: Promise<unknown>) => Promise.race([p.then(() => true), new Promise((r) => setTimeout(() => r(false), 20))]);

describe("refusals", () => {
  test("an assertion over another request's text releases nothing", async () => {
    const s = await setup();
    const a = s.ask();
    const b = s.ask();
    const ct = sealed();
    const r = s.broker.pending().find((x) => x.id === b.id)!;
    const other = s.broker.pending().find((x) => x.id === a.id)!;
    expect(await s.broker.providePasskey({ request: b.id, ciphertext: ct, ...s.auth.assert(s.textOf(other, ct)) }, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(await settled(b.done)).toBe(false);
    expect(r.id).toBe(b.id);
  });
  test("other sealed bytes than the ones signed release nothing", async () => {
    const s = await setup();
    const a = s.ask();
    const r = s.broker.pending()[0];
    const signedOver = sealed();
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: sealed(), ...s.auth.assert(s.textOf(r, signedOver)) }, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(await settled(a.done)).toBe(false);
  });
  const cases: [string, (text: string, auth: ReturnType<typeof authenticator>) => ReturnType<ReturnType<typeof authenticator>["assert"]>, string?][] = [
    ["a wrong origin in the client data", (t, a) => a.assert(t, { clientOrigin: "https://evil.example.com" })],
    ["an RP ID that isn't the bridge's", (t, a) => a.assert(t, { origin: "https://evil.example.com", clientOrigin: ORIGIN })],
    ["no user verification", (t, a) => a.assert(t, { flags: 0x01 })],
    ["no user presence", (t, a) => a.assert(t, { flags: 0x04 })],
    ["a challenge that isn't the request's", (t, a) => a.assert(t, { challenge: challengeOf("something else") })],
    ["a create where a get is needed", (t, a) => a.assert(t, { type: "webauthn.create" })],
    ["a signature by another key", (t, a) => a.assert(t, { key: generateKeyPairSync("ec", { namedCurve: "P-256" }).privateKey }), "ec"],
  ];
  for (const [name, make] of cases) {
    test(name, async () => {
      const s = await setup();
      const a = s.ask();
      const r = s.broker.pending()[0];
      const ct = sealed();
      const bad = make(s.textOf(r, ct), s.auth);
      expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...bad }, ORIGIN)).toBe(PASSKEY_REFUSED);
      expect(await settled(a.done)).toBe(false);
      expect(s.audit.filter((e) => e.event === "provided")).toHaveLength(0);
    });
  }
  test("a request reached at another origin than the one signed refuses", async () => {
    const s = await setup();
    const a = s.ask();
    const ct = sealed();
    const good = s.auth.assert(s.textOf(s.broker.pending()[0], ct));
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...good }, "https://other.example.ts.net")).toBe(PASSKEY_REFUSED);
    expect(await settled(a.done)).toBe(false);
  });
  test("a replayed counter is refused, and the first answer stands", async () => {
    const s = await setup();
    const a = s.ask();
    const ct = sealed();
    const ok = s.auth.assert(s.textOf(s.broker.pending()[0], ct), { counter: 5 });
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...ok }, ORIGIN)).toBeNull();
    expect(s.keys.passkeyByCredential(s.auth.credentialId)!.counter).toBe(5);
    // A second request answered with a counter that didn't move on.
    const b = s.ask();
    const ct2 = sealed();
    const old = s.auth.assert(s.textOf(s.broker.pending()[0], ct2), { counter: 5 });
    expect(await s.broker.providePasskey({ request: b.id, ciphertext: ct2, ...old }, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(await settled(b.done)).toBe(false);
  });
  test("the counter is kept on disk", async () => {
    const s = await setup();
    const a = s.ask();
    const ct = sealed();
    await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...s.auth.assert(s.textOf(s.broker.pending()[0], ct), { counter: 9 }) }, ORIGIN);
    const again = new DeviceKeys(join(dir, "devices.json"));
    await again.load();
    expect(again.passkeyByCredential(s.auth.credentialId)!.counter).toBe(9);
  });
  test("overlapping saves of the device list never damage it", async () => {
    const s = await setup();
    const id = s.keys.passkeyByCredential(s.auth.credentialId)!.id;
    const more = Array.from({ length: 8 }, (_, i) => authenticator());
    await Promise.all([
      ...Array.from({ length: 20 }, (_, i) => s.keys.setCounter(id, i + 1)),
      ...more.map((m) => s.keys.addPasskey({ credentialId: m.credentialId, publicKey: m.publicKey, alg: -7, counter: 0 })),
      s.keys.removePasskey("nope"),
    ]);
    const again = new DeviceKeys(join(dir, "devices.json"));
    await again.load();
    expect(again.list).toHaveLength(9);
    expect(again.passkeyByCredential(s.auth.credentialId)!.counter).toBe(20);
  });
  test("a lapsed request refuses", async () => {
    const s = await setup();
    const a = s.ask();
    const r = s.broker.pending()[0];
    const ct = sealed();
    const good = s.auth.assert(s.textOf(r, ct));
    s.advance(10 * 60000);
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...good }, ORIGIN)).toBe(PASSKEY_REFUSED);
  });
  test("an answered request refuses a second answer", async () => {
    const s = await setup();
    const a = s.ask();
    const ct = sealed();
    const good = s.auth.assert(s.textOf(s.broker.pending()[0], ct), { counter: 1 });
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...good }, ORIGIN)).toBeNull();
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...good }, ORIGIN)).toBe(PASSKEY_REFUSED);
  });
  test("an unregistered passkey, a malformed ciphertext and an unknown request refuse", async () => {
    const s = await setup();
    const a = s.ask();
    const r = s.broker.pending()[0];
    const ct = sealed();
    const stranger = authenticator();
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...stranger.assert(s.textOf(r, ct)) }, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: "AAAA", ...s.auth.assert(s.textOf(r, ct)) }, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(await s.broker.providePasskey({ request: "nope", ciphertext: ct, ...s.auth.assert(s.textOf(r, ct)) }, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(await s.broker.providePasskey({}, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(await settled(a.done)).toBe(false);
  });
  test("a passkey never counts as a phone: it can't decide or provide with a phone signature", async () => {
    const s = await setup();
    const a = s.ask();
    const dev = s.keys.passkeyByCredential(s.auth.credentialId)!;
    expect(s.broker.provide({ request: a.id, device: dev.id, ciphertext: sealed(), signature: "AAAA" })).not.toBeNull();
    expect(await s.broker.decide({ request: a.id, device: dev.id, decision: "deny", signature: "AAAA" })).not.toBeNull();
    expect(s.keys.phones).toHaveLength(0);
    expect(s.broker.request({ ref: "op://Grove/a/b", reason: "", worktree: "", agent: "", command: "" }).done).resolves.toMatchObject({ ok: false, error: expect.stringContaining("No phone") });
  });
  test("the audit trail says why, with no value and no key material", async () => {
    const s = await setup();
    const a = s.ask();
    const ct = sealed();
    await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...s.auth.assert(s.textOf(s.broker.pending()[0], ct), { flags: 1 }) }, ORIGIN);
    const refused = s.audit.find((e) => e.event === "refused")!;
    expect(refused.note).toContain("user verification");
    expect(JSON.stringify(s.audit)).not.toContain(ct);
  });
});

describe("an accepted assertion", () => {
  for (const alg of [-7, -8] as const) {
    test(`hands the sealed bytes to the asker as they came (${alg === -7 ? "ES256" : "Ed25519"})`, async () => {
      const s = await setup(alg);
      const a = s.ask();
      const ct = sealed();
      const r = s.broker.pending()[0];
      expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...s.auth.assert(s.textOf(r, ct)) }, ORIGIN)).toBeNull();
      expect(await a.done).toMatchObject({ ok: true, ciphertext: ct, request: a.id, nonce: r.nonce, device: expect.stringMatching(/^passkey-/) });
      expect(s.broker.pending()).toHaveLength(0);
      expect(s.audit.find((e) => e.event === "provided")).toMatchObject({ note: "passkey", name: "TOKEN" });
    });
  }
  test("a counter that stays 0 is accepted when it always was", async () => {
    const s = await setup();
    const a = s.ask();
    const ct = sealed();
    expect(await s.broker.providePasskey({ request: a.id, ciphertext: ct, ...s.auth.assert(s.textOf(s.broker.pending()[0], ct), { counter: 0 }) }, ORIGIN)).toBeNull();
  });
});

describe("registration", () => {
  const challenge = Buffer.from("pairing-challenge").toString("base64url");
  const fields = (auth: ReturnType<typeof authenticator>, o = {}) => ({ origin: ORIGIN, challenge, ...auth.register(challenge, o) });
  test("a good registration is accepted", () => {
    for (const alg of [-7, -8] as const) {
      const r = checkRegistration(fields(authenticator(alg)));
      expect(r.ok).toBe(true);
    }
  });
  const bad: [string, object][] = [
    ["no user verification", { flags: 0x41 }],
    ["no credential data", { flags: 0x05 }],
    ["a get instead of a create", { type: "webauthn.get" }],
    ["another origin", { origin: "https://evil.example.com" }],
  ];
  for (const [name, o] of bad)
    test(`refuses ${name}`, () => {
      const auth = authenticator();
      const reg = auth.register(challenge, o);
      const r = checkRegistration({ origin: ORIGIN, challenge, ...reg });
      expect(r.ok).toBe(false);
    });
  test("refuses another challenge and an unaccepted key", () => {
    const auth = authenticator();
    expect(checkRegistration({ origin: ORIGIN, challenge: "other", ...auth.register(challenge) }).ok).toBe(false);
    const rsa = generateKeyPairSync("rsa", { modulusLength: 2048 }).publicKey.export({ format: "der", type: "spki" }).toString("base64url");
    expect(checkRegistration({ origin: ORIGIN, challenge, ...auth.register(challenge), publicKey: rsa, alg: -257 }).ok).toBe(false);
  });
  test("a pairing code is checked, then spent once", async () => {
    let t = 0;
    const keys = new DeviceKeys(join(dir, "d.json"), () => t);
    const { code } = keys.newCode();
    expect(keys.codeValid(code)).toBe(true);
    expect(keys.spendCode(code)).toBe(true);
    expect(keys.spendCode(code)).toBe(false);
    const again = keys.newCode();
    t += 6 * 60000;
    expect(keys.codeValid(again.code)).toBe(false);
  });
  test("passkeys are kept in devices.json beside phones, and load back", async () => {
    const keys = new DeviceKeys(join(dir, "d.json"));
    const auth = authenticator();
    await keys.addPasskey({ credentialId: auth.credentialId, publicKey: auth.publicKey, alg: -7, counter: 0, name: "Desk" });
    expect(await keys.addPasskey({ credentialId: auth.credentialId, publicKey: auth.publicKey, alg: -7, counter: 0 })).toContain("already");
    const again = new DeviceKeys(join(dir, "d.json"));
    await again.load();
    expect(again.list).toHaveLength(1);
    expect(again.list[0]).toMatchObject({ kind: "passkey", name: "Desk", credentialId: auth.credentialId });
    expect(readFileSync(join(dir, "d.json"), "utf8")).not.toContain("PRIVATE");
  });
});
