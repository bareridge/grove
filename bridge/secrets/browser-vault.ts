// What the desktop pages (web.ts) may ask of the vault part. Types only: the vault itself (bridge/secrets/vault/) is
// loaded only when GM_VAULT=on, and nothing outside it imports it.
import type { PendingRequest } from "./broker";

/** The vault as a desktop browser reaches it: only through a passkey a phone enabled, and never `setup`. */
export interface BrowserVault {
  status(): { installed: boolean; setup: boolean };
  /** A waiting vault request a browser may answer (never `setup` or `enroll`), or null. */
  info(id: unknown): PendingRequest | null;
  pending(): PendingRequest[];
  /** A browser starts a `store`, `reveal`, `list` or `forget` of its own: no push to the phones. */
  open(op: string, name: string | undefined): Promise<{ id: string; expires: number } | { error: string }>;
  /** A browser asks a phone to approve a copy of the unseal key behind `device`'s passkey, sealed to `recipient`. */
  enroll(a: { device: string; recipient: string; detail: string }): Promise<{ id: string; expires: number; nonce: string } | { error: string }>;
  enrollState(id: string): { state: "waiting" | "ready" | "denied" | "expired" | "done"; key?: string };
  /** Switches a passkey's vault copy off. False when it wasn't on. */
  off(credentialId: unknown): Promise<boolean>;
  unseal(m: Record<string, unknown>, origin: string): Promise<{ status: number; body: unknown }>;
}
