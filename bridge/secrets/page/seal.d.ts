// Types for seal.js, which the browser loads as plain JavaScript and the bridge's tests import.
export const VERSION: "grove-input-v1";
export const MAX_VALUE: 4096;
export const MAX_FILE: 65536;
export function b64(bytes: Uint8Array): string;
export function unb64(text: string): Uint8Array;
export function b64url(bytes: Uint8Array): string;
/** Seals `value` (at most 4096 bytes of UTF-8) to the request's X25519 key: base64 of epk || iv || encrypted || tag. */
export function seal(value: string | Uint8Array, pubkeyB64: string, requestId: string, nonce: string): Promise<string>;
/** The text a device signs for this request and these sealed bytes, and the passkey's challenge (base64url SHA-256 of it). */
export function challengeFor(
  req: { id: string; name?: string; nonce: string; expires: number; fingerprint?: string },
  ciphertextB64: string,
  file?: { filename: string },
): Promise<{ text: string; challenge: string }>;
