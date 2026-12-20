// grove-input-v2: hybrid X25519 + ML-KEM-768 sealing, offered next to v1. The bridge only checks size, shape and
// the signed text; the browser page's seal.js makes the box and the asker's side (here, WebCrypto) opens it, so the
// pieces agree byte for byte with each other and with the shared vector in protocol/v1/vectors/input-v2.json.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createDecipheriv, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, sign, verify, type KeyObject } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Broker, type PendingRequest } from "../bridge/secrets/broker";
import { fingerprint, hashOf, inputText, KEM_CT, KEM_KEY, sealedBytes } from "../bridge/secrets/input";
import { DeviceKeys } from "../bridge/secrets/keys";
import { canSealV2, challengeFor, seal, sealFor, sealV2 } from "../bridge/secrets/page/seal.js";

const SPKI_X25519 = Buffer.from("302a300506032b656e032100", "hex");
const PKCS8_X25519 = Buffer.from("302e020100300506032b656e04220420", "hex");
const VALUE = "not-a-real-token-v2-4242";
const KEM = { name: "ML-KEM-768" };
// The installed DOM types predate WebCrypto's ML-KEM: the runtime has it, the types do not.
const subtle = crypto.subtle as any;

/** What an asker holds for one request, as grove_secret.py does: an X25519 pair and an ML-KEM-768 pair. */
async function asker(seed?: Buffer, x?: Buffer) {
  const xp = generateKeyPairSync("x25519");
  const priv = x ?? xp.privateKey.export({ format: "der", type: "pkcs8" }).subarray(-32);
  const privateKey = createPrivateKey({ key: Buffer.concat([PKCS8_X25519, priv]), format: "der", type: "pkcs8" });
  const pub = createPublicKey(privateKey).export({ format: "der", type: "spki" }).subarray(-32);
  let kemPriv: any, ek: Buffer;
  if (seed) {
    kemPriv = await subtle.importKey("raw-seed", seed, KEM, true, ["decapsulateBits"]);
    ek = Buffer.from(await subtle.getPublicKey(kemPriv, ["encapsulateBits"]).then((k: any) => subtle.exportKey("raw-public", k)));
  } else {
    const pair = await subtle.generateKey(KEM, true, ["encapsulateBits", "decapsulateBits"]);
    kemPriv = pair.privateKey;
    ek = Buffer.from(await subtle.exportKey("raw-public", pair.publicKey));
  }
  return {
    pub, ek, pubkey: Buffer.from(pub).toString("base64"), pubkey2: ek.toString("base64"),
    async openV2(r: { id: string; nonce: string }, ciphertext: string): Promise<Buffer> {
      const b = Buffer.from(ciphertext, "base64");
      const epk = b.subarray(0, 32), ct = b.subarray(32, 32 + KEM_CT), iv = b.subarray(32 + KEM_CT, 44 + KEM_CT), sealed = b.subarray(44 + KEM_CT);
      const ss1 = diffieHellman({ privateKey, publicKey: createPublicKey({ key: Buffer.concat([SPKI_X25519, epk]), format: "der", type: "spki" }) });
      const ss2 = Buffer.from(await subtle.decapsulateBits(KEM, kemPriv, ct));
      const key = Buffer.from(hkdfSync("sha256", Buffer.concat([ss1, ss2]), Buffer.concat([epk, pub, ek, ct]), `grove-input-v2\n${r.id}`, 32));
      const d = createDecipheriv("aes-256-gcm", key, iv);
      d.setAAD(Buffer.from(`${r.id}\n${r.nonce}`));
      d.setAuthTag(sealed.subarray(-16));
      return Buffer.concat([d.update(sealed.subarray(0, -16)), d.final()]);
    },
  };
}

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-v2-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

async function setup() {
  const t = 1_000_000;
  const keys = new DeviceKeys(join(dir, "devices.json"), () => t);
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const { code } = keys.newCode();
  expect(await keys.register({ code, device: "pixel", name: "Pixel", publicKey: publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64") })).toBeNull();
  const broker = new Broker({ keys, machine: "node", vault: "Grove", now: () => t, audit: () => {}, onChange: () => {}, readSecret: async () => "unused" });
  return { broker, privateKey };
}

const ask = (broker: Broker, a: { pubkey: string }, pubkey2?: unknown) =>
  broker.ask({ name: "TOKEN", label: "API token", reason: "deploy", pubkey: a.pubkey, pubkey2, worktree: "repo/GH-155-x", agent: "claude", command: "grove secret run" });

/** The phone side: signs the text for this ciphertext and version, as a device does. */
function answer(privateKey: KeyObject, r: PendingRequest, ciphertext: string, seal?: string, version = seal === "grove-input-v2" ? "grove-input-v2" : undefined) {
  const text = inputText({ request: r.id, name: r.name!, nonce: r.nonce, expires: r.expires, fingerprint: r.fingerprint!, ciphertextHash: hashOf(Buffer.from(ciphertext, "base64")), version });
  return { device: "pixel", request: r.id, ciphertext, ...(seal ? { seal } : {}), signature: sign(null, Buffer.from(text), privateKey).toString("base64") };
}

describe("grove-input-v2", () => {
  test("the vector in protocol/v1/vectors matches the bridge, the page and the asker's side byte for byte", async () => {
    const v = JSON.parse(readFileSync(join(import.meta.dir, "..", "protocol", "v1", "vectors", "input-v2.json"), "utf8"));
    const ct = Buffer.from(v.ciphertext, "base64");
    expect(ct.length).toBe(32 + KEM_CT + 12 + Buffer.byteLength(v.plaintext) + 16);
    expect(hashOf(ct)).toBe(v.ciphertextSha256);
    expect(sealedBytes(v.ciphertext, false, true)?.length).toBe(ct.length);
    const a = await asker(Buffer.from(v.kemSeed, "base64"), Buffer.from(v.askerPrivateKey, "base64"));
    expect(a.pubkey).toBe(v.askerPublicKey);
    expect(a.pubkey2).toBe(v.pubkey2);
    expect(fingerprint(a.pub)).toBe(v.fingerprint);
    expect(inputText({ request: v.request, name: v.name, nonce: v.nonce, expires: v.expires, fingerprint: v.fingerprint, ciphertextHash: v.ciphertextSha256, version: v.seal })).toBe(v.signedText);
    const dev = createPublicKey({ key: Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), Buffer.from(v.devicePublicKey, "base64")]), format: "der", type: "spki" });
    expect(verify(null, Buffer.from(v.signedText), dev, Buffer.from(v.signature, "base64"))).toBe(true);
    expect((await a.openV2({ id: v.request, nonce: v.nonce }, v.ciphertext)).toString("utf8")).toBe(v.plaintext);
    // The KDF in isolation.
    const ss2 = Buffer.from(await subtle.decapsulateBits(KEM, await subtle.importKey("raw-seed", Buffer.from(v.kemSeed, "base64"), KEM, false, ["decapsulateBits"]), Buffer.from(v.kemCiphertext, "base64")));
    expect(ss2.toString("base64")).toBe(v.sharedSecretKem);
    const key = Buffer.from(hkdfSync("sha256", Buffer.concat([Buffer.from(v.sharedSecretX25519, "base64"), ss2]), Buffer.concat([Buffer.from(v.phoneEphemeralPublicKey, "base64"), a.pub, a.ek, Buffer.from(v.kemCiphertext, "base64")]), `grove-input-v2\n${v.request}`, 32));
    expect(key.toString("base64")).toBe(v.key);
  });

  test("this runtime can do ML-KEM through WebCrypto, which the page feature-detects", () => {
    expect(canSealV2()).toBe(true);
  });

  test("the page seals v2 to an ask that offers it, the bridge passes it on, and only the asker opens it", async () => {
    const s = await setup();
    const a = await asker();
    const r = ask(s.broker, a, a.pubkey2);
    const [req] = s.broker.pending();
    expect(req.pubkey2).toBe(a.pubkey2);
    expect(req.fingerprint).toBe(fingerprint(a.pub));
    const sealed = await sealFor(VALUE, req as any);
    expect(sealed.seal).toBe("grove-input-v2");
    expect(Buffer.from(sealed.ciphertext, "base64").length).toBe(32 + KEM_CT + 12 + VALUE.length + 16);
    // The page's challenge is the text the bridge checks.
    const { text } = await challengeFor(req as any, sealed.ciphertext, undefined, sealed.seal);
    expect(text.startsWith("grove-input-v2\n")).toBe(true);
    expect(s.broker.provide(answer(s.privateKey, req, sealed.ciphertext, sealed.seal))).toBeNull();
    const out = (await r.done) as any;
    expect(out).toMatchObject({ ok: true, seal: "grove-input-v2", fingerprint: req.fingerprint });
    expect((await a.openV2(req, out.ciphertext)).toString("utf8")).toBe(VALUE);
    expect(JSON.stringify(out)).not.toContain(VALUE);
  });

  test("a v1 answer to a request that offered v2 still works (a phone or browser that doesn't know v2)", async () => {
    const s = await setup();
    const a = await asker();
    const r = ask(s.broker, a, a.pubkey2);
    const [req] = s.broker.pending();
    const ct = await seal(VALUE, req.pubkey!, req.id, req.nonce);
    expect(s.broker.provide(answer(s.privateKey, req, ct))).toBeNull();
    const out = (await r.done) as any;
    expect(out.seal).toBeUndefined();
    const b = Buffer.from(out.ciphertext, "base64");
    expect(b.length).toBe(32 + 12 + VALUE.length + 16);
  });

  test("a request with no pubkey2 is exactly v1: no new fields, a v1 fingerprint, v2 refused", async () => {
    const s = await setup();
    const a = await asker();
    ask(s.broker, a);
    const [req] = s.broker.pending();
    expect(req.pubkey2).toBeUndefined();
    expect(req.fingerprint).toBe(fingerprint(a.pub));
    expect((await sealFor(VALUE, req as any)).seal).toBeUndefined();
    const ct = await sealV2(VALUE, a.pubkey, a.pubkey2, req.id, req.nonce);
    expect(s.broker.provide(answer(s.privateKey, req, ct, "grove-input-v2"))).toMatch(/didn't offer/);
    expect(s.broker.pending().length).toBe(1);
  });

  test("a malformed pubkey2 is refused, never quietly downgraded", async () => {
    const s = await setup();
    const a = await asker();
    for (const bad of ["", "AAAA", Buffer.alloc(KEM_KEY).toString("base64"), Buffer.alloc(KEM_KEY - 1, 1).toString("base64"), 7]) {
      const r = ask(s.broker, a, bad);
      expect(await r.done).toMatchObject({ ok: false, error: expect.stringMatching(/ML-KEM-768/) });
    }
    expect(s.broker.pending().length).toBe(0);
  });

  test("v2 must be signed as v2, and a signature over another ciphertext or version is refused", async () => {
    const s = await setup();
    const a = await asker();
    ask(s.broker, a, a.pubkey2);
    const [req] = s.broker.pending();
    const ct = await sealV2(VALUE, a.pubkey, a.pubkey2, req.id, req.nonce);
    expect(s.broker.provide(answer(s.privateKey, req, ct, "grove-input-v2", "grove-input-v1"))).toMatch(/signature/);
    expect(s.broker.provide({ ...answer(s.privateKey, req, ct, "grove-input-v2"), seal: "grove-input-v3" })).toMatch(/didn't offer/);
    expect(s.broker.pending().length).toBe(1);
    expect(s.broker.provide(answer(s.privateKey, req, ct, "grove-input-v2"))).toBeNull();
  });

  test("a v2 box opened with the wrong request, nonce or a flipped bit does not open", async () => {
    const a = await asker();
    const ct = await sealV2(VALUE, a.pubkey, a.pubkey2, "req-1", "nonce-1");
    expect((await a.openV2({ id: "req-1", nonce: "nonce-1" }, ct)).toString()).toBe(VALUE);
    await expect(a.openV2({ id: "req-2", nonce: "nonce-1" }, ct)).rejects.toThrow();
    await expect(a.openV2({ id: "req-1", nonce: "nonce-2" }, ct)).rejects.toThrow();
    const b = Buffer.from(ct, "base64");
    b[40] ^= 1; // inside the ML-KEM ciphertext
    await expect(a.openV2({ id: "req-1", nonce: "nonce-1" }, b.toString("base64"))).rejects.toThrow();
  });
});
