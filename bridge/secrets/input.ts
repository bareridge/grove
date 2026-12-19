// Secure secret input: a value typed on the phone, encrypted there to the one process that
// asked, passed along by the bridge as ciphertext it cannot read.
//
// The scheme ("grove-input-v1"), which docs/bridge-protocol.md describes for the other sides:
//   - The asker makes a fresh X25519 key pair for this one request and sends the raw 32-byte
//     public key (base64). Its fingerprint is what the phone shows and the asker prints.
//   - The phone makes an ephemeral X25519 pair, derives
//       key = HKDF-SHA256(ikm = X25519(esk, pubkey), salt = epk || pubkey, info = "grove-input-v1\n" + request id, 32 bytes)
//     and seals the value with AES-256-GCM (random 12-byte iv, the request id and nonce as AAD).
//   - The ciphertext on the wire is base64(epk (32) || iv (12) || sealed value || tag (16)).
//   - The phone's device key signs `inputText(...)`, which holds the SHA-256 of those bytes.
// The bridge checks the signature and hands the ciphertext on. This file has no decrypt:
// the bridge has no way to open it.
import { createHash } from "node:crypto";

export const INPUT_VERSION = "grove-input-v1";
/** The longest value (bytes) that may be sealed. */
export const MAX_VALUE = 4096;
/** The longest file (bytes) that may be sealed as a value of `kind: "file"`. */
export const MAX_FILE = 64 * 1024;
const MIN_SEALED = 32 + 12 + 16;
const MAX_SEALED = 32 + 12 + MAX_VALUE + 16;
const MAX_SEALED_FILE = 32 + 12 + MAX_FILE + 16;
/** The longest file name (bytes) a file value may carry. */
export const MAX_FILENAME = 255;

/** A file value's metadata, sent next to its ciphertext: `kind: "file"` and a base name, signed with the rest. */
export interface FileMeta {
  kind: "file";
  filename: string;
}

/**
 * The file metadata of a message: `null` for a text value (no `kind`), the metadata for a file, or a string saying
 * why it can't be one. The name is a base name only (no path, no control characters, at most 255 bytes): it is
 * shown, never used as a path. It is never put in a log, an audit line or an error.
 */
export function fileMeta(m: { kind?: unknown; filename?: unknown }): FileMeta | null | string {
  if (m.kind === undefined && m.filename === undefined) return null;
  if (m.kind !== "file") return 'kind is "file" or absent.';
  const f = m.filename;
  if (typeof f !== "string" || !f || Buffer.byteLength(f) > MAX_FILENAME || f === "." || f === ".." || /[\u0000-\u001f\u007f/\\]/.test(f)) return "A file's name is a base name: at most 255 bytes, no path.";
  return { kind: "file", filename: f };
}

/** The environment variable a value is for: what a shell would accept as a name. */
export const NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

const B64 = /^[A-Za-z0-9+/]+={0,2}$/;

/** The raw 32 bytes of a base64 X25519 public key, or null when it isn't one. */
export function rawRequesterKey(b64: unknown): Buffer | null {
  if (typeof b64 !== "string" || b64.length > 64 || !B64.test(b64)) return null;
  const raw = Buffer.from(b64, "base64");
  return raw.length === 32 && raw.some((b) => b !== 0) ? raw : null;
}

/** A short code for a public key, four groups of four hex digits (`A1B2-C3D4-E5F6-0789`): the phone and the asker both show it. */
export function fingerprint(raw: Buffer): string {
  const hex = createHash("sha256").update(raw).digest("hex").slice(0, 16).toUpperCase();
  return hex.match(/.{4}/g)!.join("-");
}

/** The bytes of a sealed value if `b64` could be one (size and shape only; the bridge can't open it), else null. */
export function sealedBytes(b64: unknown, file = false): Buffer | null {
  const max = file ? MAX_SEALED_FILE : MAX_SEALED;
  if (typeof b64 !== "string" || b64.length > Math.ceil((max * 4) / 3) + 4 || !B64.test(b64) || b64.length % 4 !== 0) return null;
  const raw = Buffer.from(b64, "base64");
  return raw.length >= MIN_SEALED && raw.length <= max ? raw : null;
}

/** What a device signs to provide a value: every field that makes it this request's, and a hash of the ciphertext. */
export function inputText(a: { request: string; name: string; nonce: string; expires: number; fingerprint: string; ciphertextHash: string; file?: FileMeta | null }): string {
  // A text value's text is exactly what it always was; a file adds its kind and name, so a relay can't turn one into the other.
  return [INPUT_VERSION, a.request, a.name, a.nonce, String(a.expires), a.fingerprint, a.ciphertextHash, ...(a.file ? [a.file.kind, a.file.filename] : [])].join("\n");
}

export const hashOf = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
