// What the desktop page does with a value, as a module the bridge's tests load too: seal it to
// the request's X25519 key as `grove-input-v1` (bridge/secrets/input.ts and docs/bridge-protocol.md
// describe the box), and work out what the passkey must sign. No network, no DOM, no logging:
// the plain value goes in, sealed bytes come out, and nothing else holds it.
const enc = new TextEncoder();
export const VERSION = "grove-input-v1";
export const VERSION_V2 = "grove-input-v2";
export const MAX_VALUE = 4096;
export const MAX_FILE = 5 * 1024 * 1024;

export function b64(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}
export function unb64(text) {
  const t = text.replace(/-/g, "+").replace(/_/g, "/");
  const s = atob(t + "=".repeat((4 - (t.length % 4)) % 4));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}
export const b64url = (bytes) => b64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const concat = (...parts) => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) (out.set(p, at), (at += p.length));
  return out;
};
const hex = (bytes) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
const sha256 = async (bytes) => new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));

/**
 * Seals `value` to the request's key: base64 of epk || iv || encrypted || tag. Text is at most 4096 bytes of UTF-8;
 * a file (`value` is the Uint8Array of its bytes) is 1 to 5242880 bytes (5 MiB).
 */
export async function seal(value, pubkeyB64, requestId, nonce) {
  const plain = typeof value === "string" ? enc.encode(value) : value;
  if (plain.length === 0 || plain.length > (typeof value === "string" ? MAX_VALUE : MAX_FILE)) throw new Error("size");
  const pub = unb64(pubkeyB64);
  const eph = await crypto.subtle.generateKey({ name: "X25519" }, true, ["deriveBits"]);
  const epk = new Uint8Array(await crypto.subtle.exportKey("raw", eph.publicKey));
  const peer = await crypto.subtle.importKey("raw", pub, { name: "X25519" }, false, []);
  const shared = await crypto.subtle.deriveBits({ name: "X25519", public: peer }, eph.privateKey, 256);
  const base = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: concat(epk, pub), info: enc.encode(`${VERSION}\n${requestId}`) },
    base,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt"],
  );
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc.encode(`${requestId}\n${nonce}`) }, key, plain));
  return b64(concat(epk, iv, sealed));
}

/** True when this browser has WebCrypto ML-KEM-768 (no library is bundled: a browser without it keeps sealing v1). */
export function canSealV2() {
  return typeof crypto !== "undefined" && !!crypto.subtle && typeof crypto.subtle.encapsulateBits === "function" && typeof crypto.subtle.importKey === "function";
}

/** Seals as `grove-input-v2` (hybrid X25519 + ML-KEM-768): base64 of epk || kem ciphertext (1088) || iv || encrypted || tag. */
export async function sealV2(value, pubkeyB64, kemKeyB64, requestId, nonce) {
  const plain = typeof value === "string" ? enc.encode(value) : value;
  if (plain.length === 0 || plain.length > (typeof value === "string" ? MAX_VALUE : MAX_FILE)) throw new Error("size");
  const pub = unb64(pubkeyB64);
  const kemPub = unb64(kemKeyB64);
  const eph = await crypto.subtle.generateKey({ name: "X25519" }, true, ["deriveBits"]);
  const epk = new Uint8Array(await crypto.subtle.exportKey("raw", eph.publicKey));
  const peer = await crypto.subtle.importKey("raw", pub, { name: "X25519" }, false, []);
  const shared = new Uint8Array(await crypto.subtle.deriveBits({ name: "X25519", public: peer }, eph.privateKey, 256));
  const kemKey = await crypto.subtle.importKey("raw-public", kemPub, { name: "ML-KEM-768" }, false, ["encapsulateBits"]);
  const { sharedKey, ciphertext } = await crypto.subtle.encapsulateBits({ name: "ML-KEM-768" }, kemKey);
  const kemCt = new Uint8Array(ciphertext);
  const base = await crypto.subtle.importKey("raw", concat(shared, new Uint8Array(sharedKey)), "HKDF", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: concat(epk, pub, kemPub, kemCt), info: enc.encode(`${VERSION_V2}\n${requestId}`) },
    base,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt"],
  );
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc.encode(`${requestId}\n${nonce}`) }, key, plain));
  return b64(concat(epk, kemCt, iv, sealed));
}

/** Seals to a request the best way this browser and the request both support: `{ ciphertext, seal }`, `seal` being "grove-input-v2" or absent (v1). */
export async function sealFor(value, req) {
  if (req.pubkey2 && canSealV2()) {
    try {
      return { ciphertext: await sealV2(value, req.pubkey, req.pubkey2, req.id, req.nonce), seal: VERSION_V2 };
    } catch (e) {
      if (e && e.message === "size") throw e;
      // A key the browser can't use: v1 still works.
    }
  }
  return { ciphertext: await seal(value, req.pubkey, req.id, req.nonce) };
}

/** The text a device signs for this request and these sealed bytes (bridge/secrets/input.ts `inputText`), and the passkey's challenge: base64url SHA-256 of it. */
export async function challengeFor(req, ciphertextB64, file, version = VERSION) {
  const hash = hex(await sha256(unb64(ciphertextB64)));
  // A file adds its kind and name, as for a phone (docs/bridge-protocol.md, "Files as secrets").
  const text = [version === VERSION_V2 ? VERSION_V2 : VERSION, req.id, req.name, req.nonce, String(req.expires), req.fingerprint, hash, ...(file ? ["file", file.filename] : [])].join("\n");
  return { text, challenge: b64url(await sha256(enc.encode(text))) };
}
