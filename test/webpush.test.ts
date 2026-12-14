import { describe, expect, test } from "bun:test";
import { mkdtempSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { b64url, encrypt, generateVapid, loadVapid, sendWebPush, unb64url, validTarget, vapidAuth, type PushTarget } from "../bridge/mobile/webpush";

const dec = new TextDecoder();

/** What a browser does with a message: the receiving side of RFC 8291, to check ours against. */
async function decrypt(body: Uint8Array, uaPrivate: CryptoKey, uaPublic: Uint8Array, auth: Uint8Array) {
  const hmac = async (key: Uint8Array, data: Uint8Array) => new Uint8Array(await crypto.subtle.sign("HMAC", await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]), data));
  const cat = (...p: Uint8Array[]) => new Uint8Array(p.flatMap((x) => [...x]));
  const te = new TextEncoder();
  const salt = body.slice(0, 16);
  const idlen = body[20];
  const senderPublic = body.slice(21, 21 + idlen);
  const sealed = body.slice(21 + idlen);
  const senderKey = await crypto.subtle.importKey("raw", senderPublic, { name: "ECDH", namedCurve: "P-256" }, false, []);
  const ecdh = new Uint8Array(await crypto.subtle.deriveBits({ name: "ECDH", public: senderKey } as any, uaPrivate, 256));
  const ikm = await hmac(await hmac(auth, ecdh), cat(te.encode("WebPush: info\0"), uaPublic, senderPublic, new Uint8Array([1])));
  const prk = await hmac(salt, ikm);
  const cek = (await hmac(prk, te.encode("Content-Encoding: aes128gcm\0\x01"))).slice(0, 16);
  const nonce = (await hmac(prk, te.encode("Content-Encoding: nonce\0\x01"))).slice(0, 12);
  const plain = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: nonce }, await crypto.subtle.importKey("raw", cek, "AES-GCM", false, ["decrypt"]), sealed));
  expect(plain[plain.length - 1]).toBe(2); // the last record's delimiter
  return dec.decode(plain.slice(0, -1));
}

async function browser() {
  const pair = (await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"])) as CryptoKeyPair;
  const pub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  const auth = crypto.getRandomValues(new Uint8Array(16));
  const target: PushTarget = { endpoint: "https://push.example.test/send/abc", keys: { p256dh: b64url(pub), auth: b64url(auth) } };
  return { target, priv: pair.privateKey, pub, auth };
}

describe("Web Push encryption (RFC 8291)", () => {
  test("matches the RFC's own worked example, byte for byte", async () => {
    const asPublic = unb64url("BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8");
    const body = await encrypt(
      { endpoint: "https://push.example.test/", keys: { p256dh: "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", auth: "BTBZMqHH6r4Tts7J_aSIgg" } },
      new TextEncoder().encode("When I grow up, I want to be a watermelon"),
      { senderPrivate: { kty: "EC", crv: "P-256", d: "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw", x: b64url(asPublic.slice(1, 33)), y: b64url(asPublic.slice(33)) }, salt: unb64url("DGv6ra1nlYgDCS1FRnbzlw") },
    );
    expect(b64url(body)).toBe("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN");
  });

  test("a browser holding the subscription's private key reads the message; each message is encrypted afresh", async () => {
    const b = await browser();
    const msg = JSON.stringify({ title: "Waiting on you: made-up", body: "claude" });
    const one = await encrypt(b.target, new TextEncoder().encode(msg));
    const two = await encrypt(b.target, new TextEncoder().encode(msg));
    expect(b64url(one)).not.toBe(b64url(two));
    expect(await decrypt(one, b.priv, b.pub, b.auth)).toBe(msg);
  });
});

describe("VAPID", () => {
  test("the token is for the push service's origin and verifies with the bridge's public key", async () => {
    const keys = await generateVapid();
    const header = await vapidAuth("https://push.example.test/send/abc", keys, "https://example.test/contact", 1_700_000_000_000);
    const m = /^vapid t=([^.]+)\.([^.]+)\.([^,]+), k=(.+)$/.exec(header)!;
    expect(m[4]).toBe(keys.publicKey);
    expect(JSON.parse(dec.decode(unb64url(m[2])))).toEqual({ aud: "https://push.example.test", exp: 1_700_000_000 + 12 * 3600, sub: "https://example.test/contact" });
    const pub = await crypto.subtle.importKey("raw", unb64url(keys.publicKey), { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
    expect(await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, pub, unb64url(m[3]), new TextEncoder().encode(`${m[1]}.${m[2]}`))).toBe(true);
  });

  test("the keys are made once and kept on this machine, readable by this user only", async () => {
    const dir = mkdtempSync(join(tmpdir(), "gm-vapid-"));
    const a = await loadVapid(dir);
    const b = await loadVapid(dir);
    expect(b).toEqual(a);
    expect(unb64url(a.publicKey).length).toBe(65);
    if (process.platform !== "win32") expect(statSync(join(dir, "vapid.json")).mode & 0o077).toBe(0);
  });
});

describe("sending", () => {
  test("posts the encrypted message with the headers push services want", async () => {
    const b = await browser();
    const keys = await generateVapid();
    let seen: { url: string; init: RequestInit } | null = null;
    const r = await sendWebPush(b.target, '{"title":"hi"}', keys, { contact: "https://example.test", fetch: async (url, init) => ((seen = { url, init }), new Response("", { status: 201 })) });
    expect(r).toEqual({ ok: true });
    const h = seen!.init.headers as Record<string, string>;
    expect(seen!.url).toBe(b.target.endpoint);
    expect(h["content-encoding"]).toBe("aes128gcm");
    expect(h.authorization).toStartWith("vapid t=");
    expect(Number(h.ttl)).toBeGreaterThan(0);
    expect(await decrypt(seen!.init.body as Uint8Array, b.priv, b.pub, b.auth)).toBe('{"title":"hi"}');
  });

  test("a subscription the service says is gone (404, 410) is reported gone; other failures are errors", async () => {
    const b = await browser();
    const keys = await generateVapid();
    const answer = (status: number) => sendWebPush(b.target, "{}", keys, { contact: "x", fetch: async () => new Response("nope", { status }) });
    expect(await answer(410)).toMatchObject({ ok: false, gone: true });
    expect(await answer(404)).toMatchObject({ ok: false, gone: true });
    expect(await answer(429)).toMatchObject({ ok: false, gone: false, error: "push service answered 429: nope" });
    expect(await sendWebPush(b.target, "{}", keys, { contact: "x", fetch: async () => Promise.reject(new Error("offline")) })).toMatchObject({ ok: false, error: "push failed: offline" });
  });

  test("only a well-formed https subscription is accepted", async () => {
    const { target } = await browser();
    expect(validTarget(target)).toBe(true);
    expect(validTarget({ ...target, endpoint: "http://push.example.test/x" })).toBe(false);
    expect(validTarget({ ...target, endpoint: "not a url" })).toBe(false);
    expect(validTarget({ ...target, keys: { p256dh: "short", auth: target.keys.auth } })).toBe(false);
    expect(validTarget(null)).toBe(false);
  });
});
