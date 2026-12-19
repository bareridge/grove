// What the vault page does with keys, as a module the bridge's tests load too. WebCrypto only (X25519, Ed25519,
// HKDF-SHA256, AES-256-GCM, SHA-256): no other cryptography is written here. No network, no DOM, no storage, no logging.
//
//   - sealTo / openBox: the `grove-vault-v1` box (bridge/secrets/vault/seal.ts), to the request's key and back from the phone.
//   - wrap / unwrap: the page's copy of the vault's unseal key, locked under the WebAuthn PRF output of one passkey.
//   - the texts a passkey and an ephemeral key sign, which are exactly those of bridge/secrets/vault/seal.ts and passkey.ts.
import { b64, b64url, unb64 } from "./seal.js";

const enc = new TextEncoder();
const dec = new TextDecoder();
export const VAULT_VERSION = "grove-vault-v1";
export const WRAP_VERSION = "grove-vault-wrap-v1";
export const MATCH_VERSION = "grove-vault-match-v1";
/** The PRF salt: fixed, public, and the same for every passkey (the authenticator mixes in its own secret). */
export const PRF_SALT = enc.encode("grove-vault-prf-v1");

const concat = (...parts) => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) (out.set(p, at), (at += p.length));
  return out;
};
const hex = (bytes) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
const sha256 = async (bytes) => new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));

async function boxKey(shared, epk, pub, requestId, usage) {
  const base = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({ name: "HKDF", hash: "SHA-256", salt: concat(epk, pub), info: enc.encode(`${VAULT_VERSION}\n${requestId}`) }, base, { name: "AES-GCM", length: 256 }, false, [usage]);
}

/** A one-time X25519 key pair for a box coming back to this page: the private half can't be exported. */
export async function newBoxKey() {
  const pair = await crypto.subtle.generateKey({ name: "X25519" }, false, ["deriveBits"]);
  return { privateKey: pair.privateKey, publicKey: b64(new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey))) };
}

/** Seals bytes to a raw X25519 public key (base64): base64 of epk || iv || encrypted || tag, with `<request id>\n<nonce>` as additional data. */
export async function sealTo(plain, pubB64, requestId, nonce) {
  const pub = unb64(pubB64);
  const eph = await crypto.subtle.generateKey({ name: "X25519" }, true, ["deriveBits"]);
  const epk = new Uint8Array(await crypto.subtle.exportKey("raw", eph.publicKey));
  const peer = await crypto.subtle.importKey("raw", pub, { name: "X25519" }, false, []);
  const shared = await crypto.subtle.deriveBits({ name: "X25519", public: peer }, eph.privateKey, 256);
  const key = await boxKey(shared, epk, pub, requestId, "encrypt");
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc.encode(`${requestId}\n${nonce}`) }, key, plain));
  return b64(concat(epk, iv, sealed));
}

/** Opens a box sealed to this page's one-time key (`newBoxKey`); throws when it isn't this request's or was altered. */
export async function openBox(boxB64, mine, requestId, nonce) {
  const bytes = unb64(boxB64);
  if (bytes.length < 32 + 12 + 16) throw new Error("box");
  const epk = bytes.slice(0, 32);
  const iv = bytes.slice(32, 44);
  const peer = await crypto.subtle.importKey("raw", epk, { name: "X25519" }, false, []);
  const shared = await crypto.subtle.deriveBits({ name: "X25519", public: peer }, mine.privateKey, 256);
  const key = await boxKey(shared, epk, unb64(mine.publicKey), requestId, "decrypt");
  return new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv, additionalData: enc.encode(`${requestId}\n${nonce}`) }, key, bytes.slice(44)));
}

async function wrapKeyFrom(prf, credentialId) {
  const base = await crypto.subtle.importKey("raw", prf, "HKDF", false, ["deriveKey"]);
  return (usage) => crypto.subtle.deriveKey({ name: "HKDF", hash: "SHA-256", salt: unb64(credentialId), info: enc.encode(WRAP_VERSION) }, base, { name: "AES-GCM", length: 256 }, false, [usage]);
}
const wrapAad = (credentialId, origin) => enc.encode(`${WRAP_VERSION}\n${origin}\n${credentialId}`);

/** Locks the unseal key (text) under a passkey's PRF output (32 bytes): {iv, ct} in base64, for this origin and credential only. */
export async function wrap(unsealKey, prf, credentialId, origin) {
  if (!prf || prf.byteLength !== 32) throw new Error("prf");
  const key = await (await wrapKeyFrom(new Uint8Array(prf), credentialId))("encrypt");
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: wrapAad(credentialId, origin) }, key, enc.encode(unsealKey)));
  return { iv: b64(iv), ct: b64(ct) };
}

/** The unseal key (text) from what `wrap` made; throws for another PRF output, credential or origin, or altered bytes. */
export async function unwrap(w, prf, credentialId, origin) {
  if (!prf || prf.byteLength !== 32) throw new Error("prf");
  const key = await (await wrapKeyFrom(new Uint8Array(prf), credentialId))("decrypt");
  return dec.decode(await crypto.subtle.decrypt({ name: "AES-GCM", iv: unb64(w.iv), additionalData: wrapAad(credentialId, origin) }, key, unb64(w.ct)));
}

/** An ephemeral Ed25519 key: its raw public key (base64) goes in the passkey's challenge, and it signs the ciphertexts' hashes. */
export async function newEphemeral() {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, false, ["sign"]);
  const publicKey = b64(new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey)));
  return { publicKey, sign: async (text) => b64(new Uint8Array(await crypto.subtle.sign("Ed25519", pair.privateKey, enc.encode(text)))) };
}

/** The lowercase hex SHA-256 of a base64 ciphertext's bytes (`""` for none), as `vaultText` holds it. */
export const hashOfB64 = async (c) => (c === undefined ? "" : hex(await sha256(unb64(c))));

/** What a device signs to unseal for one request (bridge/secrets/vault/seal.ts `vaultText`). */
export async function vaultText(req, parts, file) {
  // A stored file adds its kind and name to what is signed (docs/bridge-protocol.md, "Files as secrets").
  return [VAULT_VERSION, req.id, req.op, req.name || "", req.nonce, String(req.expires), req.fingerprint, await hashOfB64(parts.key), await hashOfB64(parts.value), parts.recipient || "", ...(file ? ["file", file.filename] : [])].join("\n");
}

/** What the passkey's assertion signs, as its challenge's source (bridge/secrets/vault/seal.ts `passkeyVaultText`). */
export function passkeyVaultText(req, recipient, ephemeral) {
  return ["grove-vault-passkey-v1", req.id, req.op, req.name || "", req.nonce, String(req.expires), req.fingerprint, recipient || "", ephemeral].join("\n");
}

/** What the passkey's assertion signs to ask for the vault in this browser (bridge/secrets/passkey.ts `enrollText`). */
export const enrollText = (credentialId, challenge, recipient) => ["grove-vault-enroll-v1", credentialId, challenge, recipient].join("\n");

/** The WebAuthn challenge for a text: base64url SHA-256 of it. */
export async function challengeOf(text) {
  return b64url(await sha256(enc.encode(text)));
}

/**
 * The code a person compares to approve their own ask: this page shows it for its one-time key, and the phone derives it itself
 * from the request's `recipient` (never from text the bridge sends), so a bridge that swaps in its own key can't also make the
 * two codes agree. 48 bits: the first 12 hex digits (uppercase, as `XXXX-XXXX-XXXX`) of SHA-256 over
 * `grove-vault-match-v1\n` and the key's 32 raw bytes.
 */
export async function matchCode(recipient) {
  const h = hex(await sha256(concat(enc.encode(`${MATCH_VERSION}\n`), unb64(recipient)))).slice(0, 12).toUpperCase();
  return `${h.slice(0, 4)}-${h.slice(4, 8)}-${h.slice(8)}`;
}

/** Step one of answering a vault request: the ephemeral key (and, for a reveal, the one-time key the value comes back to) and the passkey's challenge. */
export async function beginAnswer(req) {
  const ephemeral = await newEphemeral();
  const back = req.op === "reveal" ? await newBoxKey() : null;
  const recipient = back ? back.publicKey : "";
  return { ephemeral, back, recipient, challenge: await challengeOf(passkeyVaultText(req, recipient, ephemeral.publicKey)) };
}

/** Step two, once the passkey has released the unseal key: the boxes sealed to the request's key, and the ephemeral key's signature over their hashes. */
export async function finishAnswer(req, step, unsealKey, value, file) {
  const parts = { key: await sealTo(enc.encode(unsealKey), req.vaultKey, req.id, req.nonce) };
  // A value is text, or (with `file`: { filename }) the bytes of a file of at most 64 KiB.
  if (value !== undefined) parts.value = await sealTo(typeof value === "string" ? enc.encode(value) : value, req.vaultKey, req.id, req.nonce);
  if (step.back) parts.recipient = step.recipient;
  return { ...parts, ...(file ? { kind: "file", filename: file.filename } : {}), ephemeral: step.ephemeral.publicKey, ephemeralSignature: await step.ephemeral.sign(await vaultText(req, parts, file)) };
}
