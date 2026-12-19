// Device keys: the phones allowed to approve a secret. A phone makes an Ed25519 key pair,
// keeps the private half, and registers the public half at pairing (with a one-time code
// shown on the bridge's own machine). An approval counts only when it carries a signature
// by a registered key over the exact request it answers.
import { createPublicKey, randomInt, verify, type KeyObject } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import { passkeyKey } from "./passkey";

export interface Device {
  id: string;
  name: string;
  /** A phone: the raw 32-byte Ed25519 public key, base64. A passkey: the SPKI DER, base64. */
  publicKey: string;
  created: number;
  /** Absent for a phone. A `passkey` approves typed input from a desktop browser (bridge/secrets/passkey.ts) and signs nothing else. */
  kind?: "passkey";
  /** Passkey only: the credential id (base64url), the COSE algorithm, and the highest signature counter seen. */
  credentialId?: string;
  alg?: number;
  counter?: number;
  /** Passkey only: a paired phone approved this passkey to use the vault from its browser (a copy of the unseal key wrapped with its PRF output lives there). Absent: not enabled. */
  vault?: true;
}

// The DER prefix of an Ed25519 SubjectPublicKeyInfo; the raw key follows it.
const SPKI_ED25519 = Buffer.from("302a300506032b6570032100", "hex");

/** The key object for a raw base64 Ed25519 public key, or null when it isn't one. */
export function parsePublicKey(b64: unknown): KeyObject | null {
  if (typeof b64 !== "string" || !/^[A-Za-z0-9+/_-]+={0,2}$/.test(b64)) return null;
  const raw = Buffer.from(b64, "base64");
  if (raw.length !== 32) return null;
  try {
    return createPublicKey({ key: Buffer.concat([SPKI_ED25519, raw]), format: "der", type: "spki" });
  } catch {
    return null;
  }
}

/** What a device signs: every field that makes an approval this one's. */
export function approvalText(a: { request: string; ref: string; nonce: string; expires: number; decision: string; scope: string }): string {
  return ["grove-secret-v1", a.request, a.ref, a.nonce, String(a.expires), a.decision, a.scope].join("\n");
}

/** Whether `signature` (base64) is `device`'s Ed25519 signature over `text`. */
export function verifySignature(device: Device, text: string, signature: unknown): boolean {
  if (device.kind) return false; // a passkey signs WebAuthn assertions only, never these texts
  if (typeof signature !== "string" || signature.length > 200) return false;
  const key = parsePublicKey(device.publicKey);
  if (!key) return false;
  try {
    return verify(null, Buffer.from(text), key, Buffer.from(signature, "base64"));
  } catch {
    return false;
  }
}

const CODE_MS = 5 * 60000;

/** The registered devices, kept in `file` (public keys only), and the pairing codes that let one in. */
export class DeviceKeys {
  list: Device[] = [];
  private codes = new Map<string, number>();
  constructor(private file: string, private now: () => number = Date.now) {}

  async load() {
    try {
      const saved = JSON.parse(await readFile(this.file, "utf8"));
      this.list = Array.isArray(saved) ? saved.filter((d) => d && typeof d.id === "string" && (d.kind === "passkey" ? typeof d.credentialId === "string" && passkeyKey(d.publicKey, d.alg) : !d.kind && parsePublicKey(d.publicKey))) : [];
    } catch {
      this.list = [];
    }
  }
  /** The last write queued: writes share one temporary file, so each finishes before the next starts. */
  private writing: Promise<unknown> = Promise.resolve();
  private save(): Promise<void> {
    const run = this.writing.then(() => this.write());
    this.writing = run.catch(() => {});
    return run;
  }
  private async write() {
    await mkdir(dirname(this.file), { recursive: true, mode: 0o700 });
    const tmp = `${this.file}.${process.pid}.tmp`;
    await writeFile(tmp, JSON.stringify(this.list), { mode: 0o600 });
    await rename(tmp, this.file);
  }
  get(id: unknown) {
    return this.list.find((d) => d.id === id);
  }
  /** The phones: the devices that sign approvals, as opposed to passkeys. */
  get phones() {
    return this.list.filter((d) => !d.kind);
  }
  passkeyByCredential(id: unknown) {
    return typeof id === "string" ? this.list.find((d) => d.kind === "passkey" && d.credentialId === id) : undefined;
  }

  /** Whether `code` is a live pairing code (it stays valid: `spendCode` uses it up). */
  codeValid(code: unknown): boolean {
    const exp = typeof code === "string" ? this.codes.get(code) : undefined;
    return !!exp && exp > this.now();
  }
  /** Uses a code up; false when it wasn't live. */
  spendCode(code: unknown): boolean {
    const ok = this.codeValid(code);
    if (ok) this.codes.delete(code as string);
    return ok;
  }

  /** Keeps a registered passkey as a device. */
  async addPasskey(p: { credentialId: string; publicKey: string; alg: number; counter: number; name?: string }): Promise<string | null> {
    if (this.passkeyByCredential(p.credentialId)) return "That passkey is already registered.";
    const id = `passkey-${p.credentialId.slice(0, 8).replace(/[^A-Za-z0-9_-]/g, "x")}-${Math.floor(this.now() / 1000).toString(36)}`;
    this.list.push({ id, name: (p.name ?? "").slice(0, 60) || "Passkey", publicKey: p.publicKey, created: this.now(), kind: "passkey", credentialId: p.credentialId, alg: p.alg, counter: p.counter });
    await this.save();
    return null;
  }
  /** Records a passkey's counter in memory at once (so a replay is refused), then on disk. */
  async setCounter(id: string, counter: number) {
    const d = this.get(id);
    if (!d || d.kind !== "passkey") return;
    d.counter = counter;
    await this.save();
  }

  /** A one-time code, good for five minutes, for the machine's owner to give the phone being paired. */
  newCode(): { code: string; expires: number } {
    for (const [c, t] of this.codes) if (t <= this.now()) this.codes.delete(c);
    const code = String(randomInt(0, 100_000_000)).padStart(8, "0");
    const expires = this.now() + CODE_MS;
    this.codes.set(code, expires);
    return { code, expires };
  }

  /** Registers a device with a valid code (spent either way it's right); returns an error message or null. */
  async register(m: { code?: unknown; device?: unknown; name?: unknown; publicKey?: unknown }): Promise<string | null> {
    const code = typeof m.code === "string" ? m.code : "";
    const exp = this.codes.get(code);
    if (!exp || exp <= this.now()) return "That pairing code isn't valid. Ask the bridge's machine for a new one.";
    this.codes.delete(code);
    if (typeof m.device !== "string" || !/^[A-Za-z0-9_-]{1,64}$/.test(m.device)) return "A device id is 1-64 letters, digits, - or _.";
    if (!parsePublicKey(m.publicKey)) return "That isn't an Ed25519 public key (32 raw bytes, base64).";
    if (this.get(m.device)) return "That device id is already registered.";
    const name = typeof m.name === "string" ? m.name.slice(0, 60) : "";
    this.list.push({ id: m.device, name, publicKey: m.publicKey as string, created: this.now() });
    await this.save();
    return null;
  }

  /** The registered passkeys, as a client may list them (no key material). */
  passkeyList() {
    return this.list.filter((d) => d.kind === "passkey").map((d) => ({ id: d.id, name: d.name, created: d.created, ...(d.vault ? { vault: true as const } : {}) }));
  }

  /** Turns "uses the vault from its browser" on or off for a passkey; false when there is no such passkey. */
  async setVault(id: unknown, on: boolean): Promise<boolean> {
    const d = this.get(id);
    if (!d || d.kind !== "passkey") return false;
    if (on) d.vault = true;
    else delete d.vault;
    await this.save();
    return true;
  }

  /** Removes a passkey by its device id; true when there was one. A phone is never removed by this. */
  async removePasskey(id: unknown): Promise<boolean> {
    if (this.get(id)?.kind !== "passkey") return false;
    await this.remove(id as string);
    return true;
  }

  async remove(id: string) {
    const n = this.list.length;
    this.list = this.list.filter((d) => d.id !== id);
    if (n !== this.list.length) await this.save();
  }
}
