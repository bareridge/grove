// Web Push, the standard way a server reaches an installed web app that isn't open:
// the bridge POSTs an encrypted message to the push service the browser picked
// (Google's for Chrome, Apple's for Safari, Mozilla's for Firefox), and the browser
// wakes the app's service worker with it. No account with any of them is needed:
// the bridge signs each request with its own VAPID key (RFC 8292), and encrypts the
// payload for that one browser (RFC 8291, aes128gcm), so the push service can't read
// it. Everything here is WebCrypto, so the bridge still installs nothing.
import { chmod, mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { join } from "node:path";

const enc = new TextEncoder();

export const b64url = (b: Uint8Array) => Buffer.from(b).toString("base64url");
export const unb64url = (s: string) => new Uint8Array(Buffer.from(s, "base64url"));

const concat = (...parts: Uint8Array[]) => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let i = 0;
  for (const p of parts) out.set(p, (i += p.length) - p.length);
  return out;
};

async function hmac(key: Uint8Array, data: Uint8Array) {
  const k = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", k, data));
}

/** The bridge's VAPID key pair: the public half goes to browsers, the private half never leaves this machine. */
export interface VapidKeys {
  /** The public key, uncompressed P-256 point, base64url: the app's applicationServerKey. */
  publicKey: string;
  /** The private key as a JWK. */
  privateJwk: JsonWebKey;
}

export async function generateVapid(): Promise<VapidKeys> {
  const pair = (await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"])) as CryptoKeyPair;
  return {
    publicKey: b64url(new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey))),
    privateJwk: await crypto.subtle.exportKey("jwk", pair.privateKey),
  };
}

/** The keys in `dir/vapid.json`, made the first time they're needed (readable by this user only). */
export async function loadVapid(dir: string): Promise<VapidKeys> {
  const path = join(dir, "vapid.json");
  try {
    const k = JSON.parse(await readFile(path, "utf8"));
    if (typeof k?.publicKey === "string" && k?.privateJwk?.d) return k;
  } catch {}
  const keys = await generateVapid();
  await mkdir(dir, { recursive: true, mode: 0o700 });
  const tmp = `${path}.${process.pid}.tmp`;
  await writeFile(tmp, JSON.stringify(keys), { mode: 0o600 });
  await rename(tmp, path);
  await chmod(path, 0o600).catch(() => {});
  return keys;
}

/** The VAPID Authorization header for one push service (its origin is the token's audience). */
export async function vapidAuth(endpoint: string, keys: VapidKeys, contact: string, now = Date.now()) {
  const header = b64url(enc.encode(JSON.stringify({ typ: "JWT", alg: "ES256" })));
  const claims = b64url(enc.encode(JSON.stringify({ aud: new URL(endpoint).origin, exp: Math.floor(now / 1000) + 12 * 3600, sub: contact })));
  const key = await crypto.subtle.importKey("jwk", keys.privateJwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  // WebCrypto's ECDSA signature is r || s, which is what JWS's ES256 wants.
  const sig = new Uint8Array(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, enc.encode(`${header}.${claims}`)));
  return `vapid t=${header}.${claims}.${b64url(sig)}, k=${keys.publicKey}`;
}

/** A browser's push subscription: where to send, and the keys to encrypt for it. */
export interface PushTarget {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

/**
 * Encrypts a payload for one browser (RFC 8291, one aes128gcm record). Tests pass the
 * sender's key pair and salt to check against the RFC's own example; otherwise both
 * are new for every message.
 */
export async function encrypt(target: PushTarget, plaintext: Uint8Array, fixed?: { senderPrivate: JsonWebKey; salt: Uint8Array }) {
  const uaPublic = unb64url(target.keys.p256dh);
  const authSecret = unb64url(target.keys.auth);
  let senderPriv: CryptoKey;
  let senderPublic: Uint8Array;
  if (fixed) {
    senderPriv = await crypto.subtle.importKey("jwk", fixed.senderPrivate, { name: "ECDH", namedCurve: "P-256" }, false, ["deriveBits"]);
    senderPublic = concat(new Uint8Array([4]), unb64url(fixed.senderPrivate.x!), unb64url(fixed.senderPrivate.y!));
  } else {
    const pair = (await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"])) as CryptoKeyPair;
    senderPriv = pair.privateKey;
    senderPublic = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  }
  const uaKey = await crypto.subtle.importKey("raw", uaPublic, { name: "ECDH", namedCurve: "P-256" }, false, []);
  const ecdh = new Uint8Array(await crypto.subtle.deriveBits({ name: "ECDH", public: uaKey } as any, senderPriv, 256));
  const salt = fixed?.salt ?? crypto.getRandomValues(new Uint8Array(16));

  const prkKey = await hmac(authSecret, ecdh);
  const ikm = await hmac(prkKey, concat(enc.encode("WebPush: info\0"), uaPublic, senderPublic, new Uint8Array([1])));
  const prk = await hmac(salt, ikm);
  const cek = (await hmac(prk, enc.encode("Content-Encoding: aes128gcm\0\x01"))).slice(0, 16);
  const nonce = (await hmac(prk, enc.encode("Content-Encoding: nonce\0\x01"))).slice(0, 12);

  const aes = await crypto.subtle.importKey("raw", cek, "AES-GCM", false, ["encrypt"]);
  // One record: the payload, then 0x02 (the last record's delimiter), no padding.
  const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce }, aes, concat(plaintext, new Uint8Array([2]))));
  const rs = new Uint8Array(4);
  new DataView(rs.buffer).setUint32(0, 4096);
  return concat(salt, rs, new Uint8Array([senderPublic.length]), senderPublic, sealed);
}

export type PushFetch = (url: string, init: RequestInit) => Promise<Response>;

export interface PushResult {
  ok: boolean;
  /** The push service says this subscription no longer exists: forget it. */
  gone?: boolean;
  error?: string;
}

/** Sends one message. TTL: how long the push service keeps it for a phone that's offline. */
export async function sendWebPush(target: PushTarget, payload: string, keys: VapidKeys, o: { contact: string; ttl?: number; fetch?: PushFetch }): Promise<PushResult> {
  try {
    const body = await encrypt(target, enc.encode(payload));
    const res = await (o.fetch ?? fetch)(target.endpoint, {
      method: "POST",
      headers: {
        authorization: await vapidAuth(target.endpoint, keys, o.contact),
        "content-encoding": "aes128gcm",
        "content-type": "application/octet-stream",
        ttl: String(o.ttl ?? 12 * 3600),
        // These are things that need you: a phone dozing gets them now, not at its next wake-up.
        urgency: "high",
      },
      body,
    });
    if (res.ok) return { ok: true };
    const text = (await res.text().catch(() => "")).trim().slice(0, 200);
    return { ok: false, gone: res.status === 404 || res.status === 410, error: `push service answered ${res.status}${text ? `: ${text}` : ""}` };
  } catch (e: any) {
    return { ok: false, error: `push failed: ${e?.message ?? e}` };
  }
}

/** A target the bridge will send to: an https endpoint and the two keys, all of sane size. */
export function validTarget(t: any): t is PushTarget {
  if (!t || typeof t !== "object" || typeof t.endpoint !== "string" || t.endpoint.length > 2000) return false;
  try {
    if (new URL(t.endpoint).protocol !== "https:") return false;
  } catch {
    return false;
  }
  const k = t.keys;
  return !!k && typeof k.p256dh === "string" && typeof k.auth === "string" && unb64url(k.p256dh).length === 65 && unb64url(k.auth).length === 16;
}

/**
 * Web Push as one of the notifier's deliveries. `keys` loads (or makes) the bridge's
 * keys the first time a device asks for them, so a bridge nobody subscribes to never
 * writes any.
 */
export function webPushDelivery(keys: () => Promise<VapidKeys>, o: { contact: string; fetch?: PushFetch }) {
  return {
    target: (t: unknown) => (validTarget(t) ? { endpoint: t.endpoint, keys: { p256dh: t.keys.p256dh, auth: t.keys.auth } } : null),
    key: (t: PushTarget) => t.endpoint,
    info: async () => ({ publicKey: (await keys()).publicKey }),
    async send(target: PushTarget, payload: unknown): Promise<PushResult> {
      return sendWebPush(target, JSON.stringify(payload), await keys(), o);
    },
  };
}
