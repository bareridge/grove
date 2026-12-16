// A fake authenticator for the passkey tests: a key pair, a credential id, a counter, and the
// WebAuthn bytes a browser would hand back. Made-up keys only.
import { createHash, generateKeyPairSync, randomBytes, sign, type KeyObject } from "node:crypto";
import { challengeOf, rpIdOf } from "../bridge/secrets/passkey";

export const ORIGIN = "https://box.example.ts.net";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest();

export function authenticator(alg: -7 | -8 = -7) {
  const pair = alg === -7 ? generateKeyPairSync("ec", { namedCurve: "P-256" }) : generateKeyPairSync("ed25519");
  const credentialId = randomBytes(16).toString("base64url");
  const publicKey = (pair.publicKey as KeyObject).export({ format: "der", type: "spki" }).toString("base64");
  const authData = (o: { origin: string; flags: number; counter: number }) => {
    const c = Buffer.alloc(4);
    c.writeUInt32BE(o.counter);
    return Buffer.concat([sha(rpIdOf(o.origin)!), Buffer.from([o.flags]), c]);
  };
  /** What `navigator.credentials.get` returns for `text` (the input text), with knobs to break one thing at a time. */
  const assert = (text: string, o: { origin?: string; clientOrigin?: string; flags?: number; counter?: number; challenge?: string; type?: string; key?: KeyObject } = {}) => {
    const origin = o.origin ?? ORIGIN;
    const ad = authData({ origin, flags: o.flags ?? 0x05, counter: o.counter ?? 1 });
    const cdj = Buffer.from(JSON.stringify({ type: o.type ?? "webauthn.get", challenge: o.challenge ?? challengeOf(text), origin: o.clientOrigin ?? origin }));
    const signed = Buffer.concat([ad, sha(cdj)]);
    const key = o.key ?? (pair.privateKey as KeyObject);
    const signature = alg === -7 ? sign("sha256", signed, key) : sign(null, signed, key);
    return { credentialId, authenticatorData: ad.toString("base64url"), clientDataJSON: cdj.toString("base64url"), signature: signature.toString("base64url") };
  };
  /** What a registration hands over for `challenge`. */
  const register = (challenge: string, o: { origin?: string; flags?: number; type?: string } = {}) => {
    const origin = o.origin ?? ORIGIN;
    const ad = Buffer.concat([authData({ origin, flags: o.flags ?? 0x45, counter: 0 })]);
    const cdj = Buffer.from(JSON.stringify({ type: o.type ?? "webauthn.create", challenge, origin }));
    return { credentialId, publicKey: Buffer.from(publicKey, "base64").toString("base64url"), alg, authenticatorData: ad.toString("base64url"), clientDataJSON: cdj.toString("base64url") };
  };
  return { alg, credentialId, publicKey, pair, assert, register };
}
