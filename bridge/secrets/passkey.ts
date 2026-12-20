// Passkeys (WebAuthn) as approvers of a typed secret, for a desktop browser.
//
// A passkey is registered with the bridge (bridge/secrets/keys.ts keeps it as a device of kind
// `passkey`) and later signs one assertion per request. The assertion's challenge is the SHA-256
// of the same `inputText(...)` a phone signs, so it covers the request id, name, nonce, expiry,
// the asker's key fingerprint and the hash of the sealed bytes: an assertion for any other
// request, or over other bytes, doesn't verify.
//
// Nothing here ever sees a value: only the sealed bytes' hash, public keys and signatures.
import { createHash, createPublicKey, verify, type KeyObject } from "node:crypto";

/** COSE algorithm numbers the bridge accepts: ES256 (ECDSA P-256 with SHA-256) and Ed25519. */
export const ALG_ES256 = -7;
export const ALG_EDDSA = -8;

const FLAG_UP = 0x01;
const FLAG_UV = 0x04;
const FLAG_AT = 0x40;

/** The fixed message a failed assertion gets, whatever went wrong (the audit trail says why). */
export const PASSKEY_REFUSED = "The passkey wasn't accepted.";

const b64url = (b: Buffer) => b.toString("base64url");
const sha256 = (b: Buffer | string) => createHash("sha256").update(b).digest();

/** Base64url (or base64) text to bytes, or null when it isn't. Size-limited. */
export function fromB64url(s: unknown, max = 4096): Buffer | null {
  if (typeof s !== "string" || s.length === 0 || s.length > max || !/^[A-Za-z0-9_+/=-]+$/.test(s)) return null;
  return Buffer.from(s, "base64url");
}

/** The WebAuthn challenge for a request: base64url of SHA-256 over the text a phone would sign. */
export function challengeOf(text: string): string {
  return b64url(sha256(text));
}

/** The host of an origin ("https://box.example.ts.net:8443" gives "box.example.ts.net"): the RP ID. */
export function rpIdOf(origin: string): string | null {
  try {
    const u = new URL(origin);
    return u.hostname || null;
  } catch {
    return null;
  }
}

/** The public key object of a stored passkey (SPKI DER, base64), or null when it isn't one of the accepted kinds. */
export function passkeyKey(spkiB64: unknown, alg: unknown): KeyObject | null {
  const der = fromB64url(spkiB64, 512);
  if (!der || (alg !== ALG_ES256 && alg !== ALG_EDDSA)) return null;
  try {
    const key = createPublicKey({ key: der, format: "der", type: "spki" });
    if (alg === ALG_ES256 && !(key.asymmetricKeyType === "ec" && key.asymmetricKeyDetails?.namedCurve === "prime256v1")) return null;
    if (alg === ALG_EDDSA && key.asymmetricKeyType !== "ed25519") return null;
    return key;
  } catch {
    return null;
  }
}

export interface PasskeyRecord {
  /** The credential id, base64url. */
  credentialId: string;
  /** SPKI DER, base64. */
  publicKey: string;
  alg: number;
  /** The highest signature counter seen. */
  counter: number;
}

interface Parts {
  flags: number;
  counter: number;
  rpIdHash: Buffer;
}

function authParts(authData: Buffer): Parts | null {
  if (authData.length < 37) return null;
  return { rpIdHash: authData.subarray(0, 32), flags: authData[32], counter: authData.readUInt32BE(33) };
}

function clientData(raw: Buffer, type: string): { challenge: string; origin: string } | null {
  try {
    const c = JSON.parse(raw.toString("utf8"));
    if (c?.type !== type || typeof c.challenge !== "string" || typeof c.origin !== "string") return null;
    if (c.crossOrigin === true) return null;
    return { challenge: c.challenge, origin: c.origin };
  } catch {
    return null;
  }
}

export type Verdict = { ok: true; counter: number } | { ok: false; why: string };

/**
 * Checks an assertion: the client data is a `webauthn.get` for this challenge and this origin,
 * the authenticator data is for this RP ID with user presence and verification, the counter has
 * moved on, and the signature over `authenticatorData || SHA-256(clientDataJSON)` is the
 * passkey's. `origin` is the address the bridge was reached at, as the bridge itself saw it.
 */
export function verifyAssertion(
  pk: PasskeyRecord,
  a: { origin: string; challenge: string; authenticatorData: unknown; clientDataJSON: unknown; signature: unknown },
): Verdict {
  const no = (why: string): Verdict => ({ ok: false, why });
  const key = passkeyKey(pk.publicKey, pk.alg);
  if (!key) return no("the stored key isn't usable");
  const authData = fromB64url(a.authenticatorData, 1024);
  const cdj = fromB64url(a.clientDataJSON, 2048);
  const sig = fromB64url(a.signature, 512);
  if (!authData || !cdj || !sig) return no("malformed assertion");
  const cd = clientData(cdj, "webauthn.get");
  if (!cd) return no("the client data isn't a webauthn.get");
  if (cd.challenge !== a.challenge) return no("the challenge isn't this request's");
  if (cd.origin !== a.origin) return no("the origin isn't this bridge's");
  const rp = rpIdOf(a.origin);
  const parts = authParts(authData);
  if (!rp || !parts) return no("malformed authenticator data");
  if (!parts.rpIdHash.equals(sha256(rp))) return no("the RP ID isn't this bridge's");
  if (!(parts.flags & FLAG_UP)) return no("no user presence");
  if (!(parts.flags & FLAG_UV)) return no("no user verification");
  // Some authenticators keep the counter at 0 always; otherwise it must grow.
  if ((parts.counter > 0 || pk.counter > 0) && parts.counter <= pk.counter) return no("the signature counter didn't move on");
  let good = false;
  try {
    const signed = Buffer.concat([authData, sha256(cdj)]);
    good = pk.alg === ALG_ES256 ? verify("sha256", signed, key, sig) : verify(null, signed, key, sig);
  } catch {
    good = false;
  }
  return good ? { ok: true, counter: parts.counter } : no("the signature doesn't match");
}

export interface Registration {
  credentialId: string;
  publicKey: string;
  alg: number;
  counter: number;
}

/**
 * Checks a new passkey's registration: the client data is a `webauthn.create` for the pairing
 * challenge and this origin, the authenticator data is for this RP ID with presence and
 * verification, and the public key is an accepted kind. The page sends what the browser's
 * `getPublicKey()` and `getAuthenticatorData()` give, so no CBOR is read here.
 */
export function checkRegistration(
  a: { origin: string; challenge: string; credentialId: unknown; publicKey: unknown; alg: unknown; authenticatorData: unknown; clientDataJSON: unknown },
): { ok: true; passkey: Registration } | { ok: false; why: string } {
  const no = (why: string) => ({ ok: false as const, why });
  const id = fromB64url(a.credentialId, 1400);
  const cdj = fromB64url(a.clientDataJSON, 2048);
  const authData = fromB64url(a.authenticatorData, 4096);
  if (!id || !cdj || !authData) return no("malformed registration");
  if (!passkeyKey(a.publicKey, a.alg)) return no("that kind of key isn't accepted (ES256 or Ed25519)");
  const cd = clientData(cdj, "webauthn.create");
  if (!cd) return no("the client data isn't a webauthn.create");
  if (cd.challenge !== a.challenge) return no("the challenge isn't this pairing's");
  if (cd.origin !== a.origin) return no("the origin isn't this bridge's");
  const rp = rpIdOf(a.origin);
  const parts = authParts(authData);
  if (!rp || !parts) return no("malformed authenticator data");
  if (!parts.rpIdHash.equals(sha256(rp))) return no("the RP ID isn't this bridge's");
  if (!(parts.flags & FLAG_UP) || !(parts.flags & FLAG_UV)) return no("user presence and verification are required");
  if (!(parts.flags & FLAG_AT)) return no("no credential in the authenticator data");
  return { ok: true, passkey: { credentialId: b64url(id), publicKey: Buffer.from(fromB64url(a.publicKey, 512)!).toString("base64"), alg: a.alg as number, counter: parts.counter } };
}

export const ENROLL_VERSION = "grove-vault-enroll-v1";

/** What a passkey's assertion signs to ask for the vault in its browser: the passkey, the bridge's one-time challenge and the page's one-time X25519 key (base64). */
export function enrollText(a: { credentialId: string; challenge: string; recipient: string; recipient2?: string }): string {
  return [ENROLL_VERSION, a.credentialId, a.challenge, a.recipient, ...(a.recipient2 ? ["recipient2", a.recipient2] : [])].join("\n");
}
