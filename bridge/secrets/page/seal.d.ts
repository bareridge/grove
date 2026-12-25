// Types for seal.js, which the browser loads as plain JavaScript and the bridge's tests import.
export const VERSION: "grove-input-v1";
export const VERSION_V2: "grove-input-v2";
export const MAX_VALUE: 4096;
export const MAX_FILE: 5242880;
export function b64(bytes: Uint8Array): string;
export function unb64(text: string): Uint8Array;
export function b64url(bytes: Uint8Array): string;
/** Seals `value` (at most 4096 bytes of UTF-8) to the request's X25519 key: base64 of epk || iv || encrypted || tag. */
export function seal(value: string | Uint8Array, pubkeyB64: string, requestId: string, nonce: string): Promise<string>;
/** True when this browser has WebCrypto ML-KEM-768. */
export function canSealV2(): boolean;
/** Seals as `grove-input-v2`: base64 of epk || ML-KEM ciphertext (1088) || iv || encrypted || tag. */
export function sealV2(value: string | Uint8Array, pubkeyB64: string, kemKeyB64: string, requestId: string, nonce: string): Promise<string>;
/** Seals the best way both this browser and the request support; `seal` is "grove-input-v2" or absent (v1). */
export function sealFor(value: string | Uint8Array, req: { id: string; nonce: string; pubkey: string; pubkey2?: string }): Promise<{ ciphertext: string; seal?: "grove-input-v2" }>;
/** The text a device signs for this request and these sealed bytes, and the passkey's challenge (base64url SHA-256 of it). */
export function challengeFor(
  req: { id: string; name?: string; nonce: string; expires: number; fingerprint?: string },
  ciphertextB64: string,
  file?: { filename: string },
  version?: string,
): Promise<{ text: string; challenge: string }>;
