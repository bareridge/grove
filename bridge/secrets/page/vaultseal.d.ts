export const VAULT_VERSION: string;
export const VAULT_VERSION_V2: string;
export const WRAP_VERSION: string;
export const PRF_SALT: Uint8Array;
export interface BoxKey {
  privateKey: CryptoKey;
  /** The raw X25519 public key, base64. */
  publicKey: string;
  /** The one-time ML-KEM-768 pair for `grove-vault-v2`, where this browser has it. */
  kem?: { privateKey: CryptoKey; publicKey: string };
}
export interface Ephemeral {
  /** The raw Ed25519 public key, base64. */
  publicKey: string;
  sign(text: string): Promise<string>;
}
export interface Wrapped {
  iv: string;
  ct: string;
}
export interface VaultRequest {
  id: string;
  op: string;
  name?: string;
  nonce: string;
  expires: number;
  fingerprint: string;
  vaultKey?: string;
  /** The request's ML-KEM-768 encapsulation key, when it offers `grove-vault-v2`. */
  vaultKey2?: string;
}
export interface Answer {
  ephemeral: Ephemeral;
  back: BoxKey | null;
  recipient: string;
  recipient2: string;
  challenge: string;
}
export function newBoxKey(): Promise<BoxKey>;
export function sealTo(plain: Uint8Array, pubB64: string, requestId: string, nonce: string, kemB64?: string): Promise<string>;
export function openBox(boxB64: string, mine: BoxKey, requestId: string, nonce: string, seal?: string): Promise<Uint8Array>;
export function wrap(unsealKey: string, prf: Uint8Array, credentialId: string, origin: string): Promise<Wrapped>;
export function unwrap(w: Wrapped, prf: Uint8Array, credentialId: string, origin: string): Promise<string>;
export function newEphemeral(): Promise<Ephemeral>;
export function hashOfB64(c: string | undefined): Promise<string>;
export function vaultText(req: VaultRequest, parts: { key?: string; value?: string; recipient?: string }, file?: { filename: string }, v2?: boolean, recipient2?: string): Promise<string>;
export function passkeyVaultText(req: VaultRequest, recipient: string, ephemeral: string, recipient2?: string): string;
export function enrollText(credentialId: string, challenge: string, recipient: string, recipient2?: string): string;
export function challengeOf(text: string): Promise<string>;
export function matchCode(recipient: string): Promise<string>;
export function beginAnswer(req: VaultRequest): Promise<Answer>;
export function finishAnswer(req: VaultRequest, step: Answer, unsealKey: string, value?: string | Uint8Array, file?: { filename: string }): Promise<{ key: string; value?: string; recipient?: string; recipient2?: string; seal?: "grove-vault-v2"; kind?: "file"; filename?: string; ephemeral: string; ephemeralSignature: string }>;
