// The vault's seal: how the phone's unseal key (and a value to remember) reach the bridge
// for one operation, and how the bridge's answer reaches the phone. Same shape as secure
// secret input (bridge/secrets/input.ts, "grove-input-v1"), under its own label so a
// ciphertext of one can never be taken for the other.
//
// "grove-vault-v1":
//   - For each vault request the bridge makes a fresh X25519 key pair and tells the phone the
//     public half (`vaultKey`). The private half lives in this process's memory until the
//     request ends, and is never written anywhere.
//   - The phone makes an ephemeral X25519 pair and derives
//       key = HKDF-SHA256(ikm = X25519(esk, vaultKey), salt = epk || vaultKey, info = "grove-vault-v1\n" + request id, 32 bytes)
//     and seals with AES-256-GCM (random 12-byte iv, "<request id>\n<nonce>" as AAD).
//   - The ciphertext on the wire is base64(epk (32) || iv (12) || sealed || tag (16)).
//   - Setup and reveal run the other way: the phone gives a one-time public key (`recipient`), and the
//     bridge seals the new unseal key to it, the same way.
// "grove-vault-v2" is the same box made hybrid (X25519 + ML-KEM-768, FIPS 203), used only where both sides offer it:
//   - The bridge also makes a one-time ML-KEM-768 pair per request and tells the phone its encapsulation key (`vaultKey2`).
//     A phone that knows v2 encapsulates to it, derives
//       key = HKDF-SHA256(ikm = X25519(esk, vaultKey) || ss2, salt = epk || vaultKey || vaultKey2 || ct, info = "grove-vault-v2\n" + request id, 32 bytes)
//     and the box is base64(epk (32) || ct (1088) || iv (12) || sealed || tag (16)); its message says `seal: "grove-vault-v2"`.
//   - Going the other way, a phone or browser that gives a one-time `recipient` may also give `recipient2` (its ML-KEM-768
//     encapsulation key): the bridge then seals the same way, to both, and says `seal: "grove-vault-v2"` on its answer.
//   - A side that sends neither is answered exactly as before.
// The phone's device key signs `vaultText(...)`, which holds the SHA-256 of each ciphertext.
import { createCipheriv, createDecipheriv, createHash, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, randomBytes, type KeyObject } from "node:crypto";
import { KEM_CT, KEM_KEY } from "../input";

export const VAULT_VERSION = "grove-vault-v1";
export const VAULT_VERSION_V2 = "grove-vault-v2";
const KEM = { name: "ML-KEM-768" };
// The installed DOM types predate WebCrypto's ML-KEM (runtimes have it): the one place that needs the looser type.
const subtle = crypto.subtle as any;
/** The longest thing (bytes) that may be sealed: a value to remember (the same bound as typed input). */
export const MAX_SEALED_VALUE = 4096;
const MIN_SEALED = 32 + 12 + 16;
const MAX_SEALED = 32 + 12 + MAX_SEALED_VALUE + 16;
/**
 * The longest file (bytes) the vault remembers: 5 MiB, told to the phone as `vaultFileMax`. Measured on the vault's own
 * build (PebbleDB, KV v2, this config) it stores and reads back 8 MiB with no limit hit (its request limit is 32 MiB, and
 * a file is base64 in the request), so this has room to spare. It is its own constant: the vault's limit may be lower than a
 * one-off file's, never assumed equal.
 */
export const VAULT_MAX_FILE = 5 * 1024 * 1024;
const MAX_SEALED_FILE = 32 + 12 + VAULT_MAX_FILE + 16;
const B64 = /^[A-Za-z0-9+/]+={0,2}$/;

// The DER prefixes of an X25519 SubjectPublicKeyInfo and PKCS#8 private key; the raw key follows.
const SPKI_X25519 = Buffer.from("302a300506032b656e032100", "hex");
const PKCS8_X25519 = Buffer.from("302e020100300506032b656e04220420", "hex");

export interface VaultKey {
  /** The raw 32-byte public key, base64: what the phone is told. */
  publicKey: string;
  /** The private half, in memory only. */
  privateKey: KeyObject;
  /** The one-time ML-KEM-768 pair for `grove-vault-v2`: the encapsulation key (raw, base64) and the private half, in memory only. Absent where the runtime has no ML-KEM. */
  kem?: { publicKey: string; privateKey: KeyObject };
}

/** A fresh one-time key pair for one request. */
export function newVaultKey(): VaultKey {
  const { publicKey, privateKey } = generateKeyPairSync("x25519");
  const key: VaultKey = { publicKey: publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64"), privateKey };
  try {
    const k = generateKeyPairSync("ml-kem-768" as any) as unknown as { publicKey: KeyObject; privateKey: KeyObject };
    key.kem = { publicKey: k.publicKey.export({ format: "raw-public" } as any).toString("base64"), privateKey: k.privateKey };
  } catch {
    // This runtime has no ML-KEM: the request is v1 only.
  }
  return key;
}

/** The raw 32 bytes of a base64 X25519 public key, or null when it isn't one. */
export function rawKey(b64: unknown): Buffer | null {
  if (typeof b64 !== "string" || b64.length > 64 || !B64.test(b64)) return null;
  const raw = Buffer.from(b64, "base64");
  return raw.length === 32 && raw.some((b) => b !== 0) ? raw : null;
}

/** True when this process can make `grove-vault-v2` boxes (WebCrypto ML-KEM-768). */
export const canSealV2 = () => typeof subtle?.encapsulateBits === "function";

const spki = (raw: Buffer) => createPublicKey({ key: Buffer.concat([SPKI_X25519, raw]), format: "der", type: "spki" });
const derive = (shared: Buffer, epk: Buffer, pub: Buffer, request: string) =>
  Buffer.from(hkdfSync("sha256", shared, Buffer.concat([epk, pub]), `${VAULT_VERSION}\n${request}`, 32));

/** Seals `plain` to a public key (the bridge answering a phone at setup); the phone opens it with its private key. */
export function sealTo(plain: Buffer, recipient: Buffer, request: string, nonce: string): string {
  const eph = generateKeyPairSync("x25519");
  const epk = eph.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  const key = derive(diffieHellman({ privateKey: eph.privateKey, publicKey: spki(recipient) }), epk, recipient, request);
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", key, iv);
  c.setAAD(Buffer.from(`${request}\n${nonce}`));
  const body = Buffer.concat([c.update(plain), c.final()]);
  return Buffer.concat([epk, iv, body, c.getAuthTag()]).toString("base64");
}

const deriveV2 = (x: Buffer, kem: Buffer, epk: Buffer, pub: Buffer, ek: Buffer, ct: Buffer, request: string) =>
  Buffer.from(hkdfSync("sha256", Buffer.concat([x, kem]), Buffer.concat([epk, pub, ek, ct]), `${VAULT_VERSION_V2}\n${request}`, 32));

/** `sealTo` for `grove-vault-v2`: to an X25519 public key and an ML-KEM-768 encapsulation key. Throws when the keys aren't usable. */
export async function sealToV2(plain: Buffer, recipient: Buffer, recipient2: Buffer, request: string, nonce: string): Promise<string> {
  const eph = generateKeyPairSync("x25519");
  const epk = eph.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  const ek = await subtle.importKey("raw-public", recipient2, KEM, false, ["encapsulateBits"]);
  const { sharedKey, ciphertext } = await subtle.encapsulateBits(KEM, ek);
  const ct = Buffer.from(ciphertext);
  const key = deriveV2(diffieHellman({ privateKey: eph.privateKey, publicKey: spki(recipient) }), Buffer.from(sharedKey), epk, recipient, recipient2, ct, request);
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", key, iv);
  c.setAAD(Buffer.from(`${request}\n${nonce}`));
  const body = Buffer.concat([c.update(plain), c.final()]);
  return Buffer.concat([epk, ct, iv, body, c.getAuthTag()]).toString("base64");
}

/** `openSealed` for `grove-vault-v2`: null when it isn't this request's, was altered, or this request has no ML-KEM key. */
export async function openSealedV2(b64: unknown, key: VaultKey, request: string, nonce: string, file = false): Promise<Buffer | null> {
  const bytes = sealedBytes(b64, file, true);
  if (!bytes || !key.kem) return null;
  try {
    const epk = bytes.subarray(0, 32);
    const ct = bytes.subarray(32, 32 + KEM_CT);
    const iv = bytes.subarray(32 + KEM_CT, 44 + KEM_CT);
    const tag = bytes.subarray(bytes.length - 16);
    const body = bytes.subarray(44 + KEM_CT, bytes.length - 16);
    const priv = await subtle.importKey("pkcs8", key.kem.privateKey.export({ format: "der", type: "pkcs8" }), KEM, false, ["decapsulateBits"]);
    const kemShared = Buffer.from(await subtle.decapsulateBits(KEM, priv, ct));
    const pub = Buffer.from(key.publicKey, "base64");
    const k = deriveV2(diffieHellman({ privateKey: key.privateKey, publicKey: spki(epk) }), kemShared, epk, pub, Buffer.from(key.kem.publicKey, "base64"), ct, request);
    const d = createDecipheriv("aes-256-gcm", k, iv);
    d.setAAD(Buffer.from(`${request}\n${nonce}`));
    d.setAuthTag(tag);
    return Buffer.concat([d.update(body), d.final()]);
  } catch {
    return null;
  }
}

/** The raw bytes of a base64 ML-KEM-768 encapsulation key (1184), or null. */
export function rawKem(b64: unknown): Buffer | null {
  if (typeof b64 !== "string" || b64.length > Math.ceil((KEM_KEY * 4) / 3) + 4 || !B64.test(b64) || b64.length % 4 !== 0) return null;
  const raw = Buffer.from(b64, "base64");
  return raw.length === KEM_KEY && raw.some((b) => b !== 0) ? raw : null;
}

/** The bytes of a sealed value if `b64` could be one (size and shape only), else null. `v2` is a `grove-vault-v2` box (an ML-KEM ciphertext longer). */
export function sealedBytes(b64: unknown, file = false, v2 = false): Buffer | null {
  const max = (file ? MAX_SEALED_FILE : MAX_SEALED) + (v2 ? KEM_CT : 0);
  if (typeof b64 !== "string" || b64.length > Math.ceil((max * 4) / 3) + 4 || !B64.test(b64) || b64.length % 4 !== 0) return null;
  const raw = Buffer.from(b64, "base64");
  return raw.length >= MIN_SEALED + (v2 ? KEM_CT : 0) && raw.length <= max ? raw : null;
}

/** Opens what a phone sealed to this request's key; null when it isn't this request's, or was altered. */
export function openSealed(b64: unknown, key: VaultKey, request: string, nonce: string, file = false): Buffer | null {
  const bytes = sealedBytes(b64, file);
  if (!bytes) return null;
  try {
    const epk = bytes.subarray(0, 32);
    const iv = bytes.subarray(32, 44);
    const tag = bytes.subarray(bytes.length - 16);
    const body = bytes.subarray(44, bytes.length - 16);
    const pub = Buffer.from(key.publicKey, "base64");
    const k = derive(diffieHellman({ privateKey: key.privateKey, publicKey: spki(epk) }), epk, pub, request);
    const d = createDecipheriv("aes-256-gcm", k, iv);
    d.setAAD(Buffer.from(`${request}\n${nonce}`));
    d.setAuthTag(tag);
    return Buffer.concat([d.update(body), d.final()]);
  } catch {
    return null;
  }
}

/** For a phone's side, and tests: opens what the bridge sealed to the phone's one-time private key (raw 32 bytes). */
export function openFor(b64: string, privateRaw: Buffer, publicRaw: Buffer, request: string, nonce: string): Buffer | null {
  const privateKey = createPrivateKey({ key: Buffer.concat([PKCS8_X25519, privateRaw]), format: "der", type: "pkcs8" });
  return openSealed(b64, { publicKey: publicRaw.toString("base64"), privateKey }, request, nonce);
}

export const hashOf = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");

/** A short code for a public key (`A1B2-C3D4-E5F6-0789`): the phone shows it, so the request it answers is the one it saw. */
export function fingerprintOf(raw: Buffer): string {
  const hex = createHash("sha256").update(raw).digest("hex").slice(0, 16).toUpperCase();
  return hex.match(/.{4}/g)!.join("-");
}

export type VaultOp = "setup" | "store" | "read" | "reveal" | "list" | "forget" | "enroll";

/** What a device signs to unseal for one request: every field that makes it this request's, and a hash of each ciphertext. */
export function vaultText(a: { request: string; op: string; name: string; nonce: string; expires: number; fingerprint: string; keyHash: string; valueHash: string; recipient: string; file?: { kind: "file"; filename: string } | null; version?: string; recipient2?: string }): string {
  // A text value's text is what it always was; a stored file adds its kind and name.
  return [a.version === VAULT_VERSION_V2 ? VAULT_VERSION_V2 : VAULT_VERSION, a.request, a.op, a.name, a.nonce, String(a.expires), a.fingerprint, a.keyHash, a.valueHash, a.recipient, ...(a.file ? [a.file.kind, a.file.filename] : []), ...(a.recipient2 ? ["recipient2", a.recipient2] : [])].join("\n");
}

export const TOGETHER_VERSION = "grove-together-v1";

/** What a device signs to remember a typed value and hand it to its asker in one go: the vault text and the input text, as each is built alone. */
export function togetherText(vault: string, input: string): string {
  return [TOGETHER_VERSION, vault, input].join("\n");
}

export const PASSKEY_VAULT_VERSION = "grove-vault-passkey-v1";

/**
 * What a vault-enabled passkey's assertion signs (its challenge is the SHA-256 of this): the request's own fields and the
 * public key of an ephemeral Ed25519 key the page made. The same assertion also releases the PRF output that opens the
 * page's copy of the unseal key, so the ciphertexts don't exist yet when the passkey signs; the ephemeral key then signs
 * `vaultText` (the hashes of each ciphertext), and the passkey vouched for that key.
 */
export function passkeyVaultText(a: { request: string; op: string; name: string; nonce: string; expires: number; fingerprint: string; recipient: string; ephemeral: string; recipient2?: string }): string {
  return [PASSKEY_VAULT_VERSION, a.request, a.op, a.name, a.nonce, String(a.expires), a.fingerprint, a.recipient, a.ephemeral, ...(a.recipient2 ? ["recipient2", a.recipient2] : [])].join("\n");
}
