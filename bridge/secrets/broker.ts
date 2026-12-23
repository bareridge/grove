// The secret broker: an agent asks for a 1Password reference, a paired phone approves with a
// signed answer, and the value goes back to the asking process only.
//
// What it never does: put a value in a log, the audit trail, a message to a client or a
// notification, or keep one longer than it takes to hand it over. Only the reference (a
// path like op://Grove/item/field), never what it holds, appears anywhere but the reply
// to the requester.
import { createHash } from "node:crypto";
import { fileMeta, fingerprint, hashOf, INPUT_VERSION_V2, inputText, NAME, rawKemKey, rawRequesterKey, sealedBytes, type FileMeta } from "./input";
import { approvalText, verifySignature, type DeviceKeys } from "./keys";
import { challengeOf, PASSKEY_REFUSED, verifyAssertion, type PasskeyRecord } from "./passkey";

export type Scope = "once" | "worktree";

/** What a client is told of a request waiting for an answer: no value, and none exists yet. */
export interface PendingRequest {
  id: string;
  /** What is asked for: absent (a bridge before secure input) or `read` for a 1Password reference, `input` for a value the phone's user types. */
  kind?: "read" | "input" | "vault" | "approve" | "pair";
  /** The 1Password reference (`""` for an input or vault request). */
  ref: string;
  /** Input: the environment variable's name, and what to call it on the phone. Vault: the secret's name (`grove/<name>`), when the operation has one. */
  name?: string;
  label?: string;
  /** Input only: the asker's X25519 public key (base64) and its fingerprint, which the asker prints too. */
  pubkey?: string;
  /** Input only, when the asker offers `grove-input-v2`: its ML-KEM-768 encapsulation key (base64). The fingerprint stays the X25519 key's. */
  pubkey2?: string;
  /** Input: the asker's key's fingerprint. Vault: the fingerprint of `vaultKey`. */
  fingerprint?: string;
  /** Input only: the asker wants a file (`want: "file"`): a phone leads with "choose a file". A phone may still send text. */
  want?: "file";
  /** Vault only: what is asked (`setup`, `store`, `read`, `reveal`, `list`, `forget`, or a browser's `enroll`) and the bridge's one-time X25519 key (base64) the phone seals the unseal key to. */
  op?: string;
  vaultKey?: string;
  /** Vault only, where this runtime has ML-KEM: the request's one-time ML-KEM-768 encapsulation key (base64), offered next to `vaultKey` for `grove-vault-v2`. */
  vaultKey2?: string;
  /** Vault `enroll` only: the browser's one-time X25519 public key (base64) the phone seals the unseal key to, and the card's detail (browser and passkey name; the phone derives the match code from `recipient` itself). */
  recipient?: string;
  /** Vault `enroll` only: the browser's ML-KEM-768 encapsulation key (base64), when it offers `grove-vault-v2`. */
  recipient2?: string;
  /** Approve only: what is to be approved (one line) and the asker's detail text. `ref` is `approveRef(what, detail)`, which the phone signs like any ref and may check against both. */
  what?: string;
  detail?: string;
  /** Approve only: true when only a paired phone may approve (desktop passkey approval is refused). */
  phoneOnly?: true;
  reason: string;
  /** What the phone must sign back, with the id and ref. */
  nonce: string;
  /** When it lapses unanswered, which is a denial (ms). */
  expires: number;
  machine: string;
  /** The worktree folder the asking process works in ("" when none is known). */
  worktree: string;
  /** The agent pane's agent and the process's command line, as far as they could be found. */
  agent: string;
  command: string;
}

/**
 * What the asker is told: the value (1Password), the ciphertext only the asker can open
 * (input), or why not.
 */
export type Outcome = { ok: true; value: string } | { ok: true; approved: true; device: string; request: string } | { ok: true; ciphertext: string; fingerprint: string; device: string; request: string; nonce: string; seal?: "grove-input-v2"; kind?: "file"; filename?: string } | { ok: true; value: string; kind: "file"; filename: string } | { ok: false; error: string };

/** One line of the audit trail. It never has a value. */
export interface AuditEntry {
  at: number;
  event: "requested" | "approved" | "provided" | "denied" | "expired" | "refused" | "granted" | "read-failed" | "cancelled" | "unsealed" | "revealed" | "vault-failed" | "paired" | "unpaired";
  request?: string;
  ref?: string;
  /** Input and vault requests: which variable or secret was asked for (never its value). */
  name?: string;
  /** Approval requests: what was to be approved (the asker's words, cut), never anything secret. */
  what?: string;
  /** Approval requests: the detail the card showed; with `ref` (the signed hash of what and detail) it ties a decision to exactly what the person saw. */
  detail?: string;
  /** Vault requests: what was done (`setup`, `store`, `read`, `list`, `forget`). */
  op?: string;
  worktree?: string;
  agent?: string;
  command?: string;
  reason?: string;
  device?: string;
  scope?: Scope;
  note?: string;
}

/** A passkey a check can use: its stored key and counter, the one origin its assertion must be for, and where its counter is kept. */
export interface PasskeyFound {
  id: string;
  key: PasskeyRecord;
  origin: string;
  setCounter: (counter: number) => Promise<void>;
  /** The audit note: `passkey`, or `linked passkey`. */
  note: string;
}

export interface Asker {
  ref: string;
  reason: string;
  worktree: string;
  agent: string;
  command: string;
}

/** What the card says when a linked bridge asks to have a passkey trusted. */
export const LINK_TRUST_WHAT = "trust a passkey from a linked bridge";
export const APPROVE_WHAT_MAX = 120;
export const APPROVE_DETAIL_MAX = 600;

/** An agent's request for a person's yes before a risky step. */
export interface ApproveAsker {
  what: string;
  detail: string;
  reason: string;
  /** How long it waits (ms): clamped to 10 s .. 1 h, default 10 minutes. */
  timeoutMs?: number;
  /** True when only a paired phone may approve (desktop passkeys cannot answer or approve it). */
  phoneOnly?: boolean;
  worktree: string;
  agent: string;
  command: string;
}

/** The `ref` an approval request carries and a device signs: binds the signature to what the card shows. */
export function approveRef(what: string, detail: string): string {
  return "approve:" + createHash("sha256").update(`${what}\n${detail}`).digest("hex");
}

/** An agent's request for a value the phone's user types. */
export interface InputAsker {
  name: string;
  label: string;
  reason: string;
  /** The asker's X25519 public key, base64. */
  pubkey: string;
  /** The asker's ML-KEM-768 encapsulation key (base64), to offer `grove-input-v2`. */
  pubkey2?: unknown;
  /** `"file"`: the asker wants a file (a hint for the phone's screen, nothing more). */
  want?: unknown;
  worktree: string;
  agent: string;
  command: string;
}

export interface BrokerOptions {
  keys: DeviceKeys;
  machine: string;
  /** Reads one reference (`op read`). Its result goes to the requester and nowhere else. */
  readSecret: (ref: string) => Promise<string>;
  audit: (e: AuditEntry) => void;
  /** Told whenever the set of waiting requests changes. */
  onChange: (pending: PendingRequest[], added?: PendingRequest) => void;
  /** Only this vault's references may be asked for. */
  vault: string;
  /** A request waits this long for an answer (default 2 minutes). */
  ttlMs?: number;
  /** A worktree-scope approval lasts this long (default 30 minutes). */
  grantMs?: number;
  now?: () => number;
  enabled?: () => boolean;
  /** Whether the 1Password source answers (`GM_SECRETS_OP`). Absent: it does. */
  op?: () => boolean;
  /** An input request waits this long (default 5 minutes). */
  inputTtlMs?: number;
  /** An approval request waits this long unless its asker says otherwise (default 10 minutes). */
  approveTtlMs?: number;
}

interface Waiting {
  req: PendingRequest;
  worktree: string;
  settle: (o: Outcome) => void;
  timer: ReturnType<typeof setTimeout>;
}

const REF = /^op:\/\/([^/\s]{1,100})\/([^/\s]{1,100})(\/[^/\s]{1,100}){1,2}$/;

/** The refusal for a deny whose signature doesn't check out: the request is untouched and still waiting. */
export const DENY_UNSIGNED = "That deny's signature is missing or doesn't fit this request, so the request is still waiting. Deny it again from the card.";

export class Broker {
  private waiting = new Map<string, Waiting>();
  /** `ref\0worktree` to when the approval for it runs out. Holds no value: a grant lets a fresh read through. */
  private grants = new Map<string, number>();
  private ttl: number;
  private inputTtl: number;
  private approveTtl: number;
  private grantMs: number;
  private now: () => number;

  constructor(private o: BrokerOptions) {
    this.ttl = o.ttlMs ?? 120000;
    this.inputTtl = o.inputTtlMs ?? 300000;
    this.approveTtl = o.approveTtlMs ?? 600000;
    this.grantMs = o.grantMs ?? 30 * 60000;
    this.now = o.now ?? Date.now;
  }

  pending(): PendingRequest[] {
    return [...this.waiting.values()].map((w) => w.req);
  }

  /** Checks a reference: this vault only, item and field named. Returns the reason it's refused, or null. */
  refError(ref: unknown): string | null {
    if (typeof ref !== "string") return "No reference given.";
    const m = REF.exec(ref);
    if (!m) return "A reference looks like op://<vault>/<item>/<field>.";
    if (m[1] !== this.o.vault) return `This bridge only gives out secrets from the ${this.o.vault} vault.`;
    return null;
  }

  /**
   * An agent asks. Resolves with the value once approved, or an error: denied, expired,
   * refused, or cancelled. `cancel` (the asker went away) drops it from the phone's list.
   */
  request(a: Asker): { id: string; done: Promise<Outcome>; cancel: () => void } {
    const none = (error: string) => this.none(error, a);
    if (this.o.enabled && !this.o.enabled()) return none("Secrets are switched off on this bridge.");
    if (this.o.op && !this.o.op()) return none("The 1Password source is off on this bridge (GM_SECRETS_OP=on turns it on). Ask for a typed value instead: grove secret run.");
    const bad = this.refError(a.ref);
    if (bad) return none(bad);
    if (!this.o.keys.phones.length) return none("No phone is paired to approve secrets on this bridge.");

    const key = `${a.ref}\0${a.worktree}`;
    const granted = a.worktree && (this.grants.get(key) ?? 0) > this.now();
    if (a.worktree && !granted) this.grants.delete(key);
    if (granted) {
      this.o.audit({ at: this.now(), event: "granted", ref: a.ref, worktree: a.worktree, agent: a.agent, command: a.command, reason: a.reason, scope: "worktree", note: "an earlier approval for this worktree still holds" });
      return { id: "", done: this.read(a.ref, undefined), cancel() {} };
    }
    return this.enqueue({ kind: "read", ref: a.ref, reason: a.reason, worktree: a.worktree, agent: a.agent, command: a.command }, this.ttl);
  }

  /**
   * An agent asks for a value the phone's user will type. Resolves with the ciphertext (only
   * the asker's private key opens it), or an error: denied, expired, refused or cancelled.
   */
  ask(a: InputAsker): { id: string; done: Promise<Outcome>; cancel: () => void } {
    const none = (error: string) => this.none(error, { ...a, ref: "" });
    if (this.o.enabled && !this.o.enabled()) return none("Secrets are switched off on this bridge.");
    if (typeof a.name !== "string" || !NAME.test(a.name)) return none("The name is an environment variable's: letters, digits and _, not starting with a digit.");
    const raw = rawRequesterKey(a.pubkey);
    if (!raw) return none("The public key is an X25519 key: 32 raw bytes, base64.");
    // `pubkey2` is optional: an asker that doesn't know v2 sends none. One that does and sends something malformed is refused, not downgraded.
    const kem = a.pubkey2 === undefined ? null : rawKemKey(a.pubkey2);
    if (a.pubkey2 !== undefined && !kem) return none("pubkey2 is an ML-KEM-768 encapsulation key: 1184 raw bytes, base64.");
    if (!this.o.keys.list.length) return none("No phone is paired to approve secrets on this bridge.");
    return this.enqueue(
      { kind: "input", ref: "", name: a.name, label: (typeof a.label === "string" && a.label.trim() ? a.label : a.name).slice(0, 60), pubkey: a.pubkey, ...(kem ? { pubkey2: a.pubkey2 as string } : {}), fingerprint: fingerprint(raw), ...(a.want === "file" ? { want: "file" as const } : {}), reason: a.reason, worktree: a.worktree, agent: a.agent, command: a.command },
      this.inputTtl,
    );
  }

  /**
   * An agent asks for a yes before a risky step. Resolves `{ok:true, approved:true}` once a registered
   * device signs an approval (`decide`, or a desktop passkey), or an error: denied, expired, refused or cancelled.
   */
  approve(a: ApproveAsker): { id: string; done: Promise<Outcome>; cancel: () => void } {
    const clean = (v: unknown) => (typeof v === "string" ? v.replace(/[\u0000-\u0008\u000b-\u000c\u000e-\u001f\u007f]/g, " ").trim() : "");
    const what = clean(a.what).replace(/\s+/g, " ");
    const detail = clean(a.detail);
    const none = (error: string) => this.none(error, { ...a, what: what.slice(0, 120), ref: "" });
    if (this.o.enabled && !this.o.enabled()) return none("Secrets are switched off on this bridge.");
    if (!what) return none("Say what is to be approved.");
    // Never cut: an approval covers exactly what the card shows.
    if (what.length > APPROVE_WHAT_MAX) return none(`What is to be approved is at most ${APPROVE_WHAT_MAX} characters; this is ${what.length}. Shorten it and put the rest in the detail.`);
    if (detail.length > APPROVE_DETAIL_MAX) return none(`The detail is at most ${APPROVE_DETAIL_MAX} characters; this is ${detail.length}.`);
    if (!(a.phoneOnly ? this.o.keys.phones.length : this.o.keys.list.length)) return none("No phone is paired to approve on this bridge.");
    const ms = typeof a.timeoutMs === "number" && Number.isFinite(a.timeoutMs) ? Math.min(3600000, Math.max(10000, a.timeoutMs)) : this.approveTtl;
    return this.enqueue({ kind: "approve", ref: approveRef(what, detail), what, detail, ...(a.phoneOnly ? { phoneOnly: true as const } : {}), reason: a.reason, worktree: a.worktree, agent: a.agent, command: a.command }, ms);
  }

  private none(error: string, a: { ref?: unknown; name?: string; what?: string; worktree: string; agent: string; command: string; reason: string }) {
    this.o.audit({ at: this.now(), event: "refused", ref: typeof a.ref === "string" && a.ref ? a.ref : undefined, name: typeof a.name === "string" ? a.name.slice(0, 64) : undefined, what: a.what, worktree: a.worktree, agent: a.agent, command: a.command, reason: a.reason, note: error });
    return { id: "", done: Promise.resolve<Outcome>({ ok: false, error }), cancel() {} };
  }

  /** Opens a pending request for the phones to answer. */
  private enqueue(b: Pick<PendingRequest, "kind" | "ref" | "name" | "label" | "pubkey" | "pubkey2" | "fingerprint" | "want" | "what" | "detail" | "phoneOnly" | "op" | "vaultKey" | "vaultKey2" | "recipient" | "recipient2" | "reason" | "worktree" | "agent" | "command">, ttl: number, tell = true) {
    const id = crypto.randomUUID();
    const req: PendingRequest = {
      id,
      ...b,
      reason: b.reason.slice(0, 300),
      nonce: crypto.randomUUID(),
      expires: this.now() + ttl,
      machine: this.o.machine,
      agent: b.agent.slice(0, 80),
      command: b.command.slice(0, 200),
    };
    let settle!: (o: Outcome) => void;
    const done = new Promise<Outcome>((r) => (settle = r));
    const timer = setTimeout(() => {
      if (!this.waiting.has(id)) return;
      this.drop(id);
      this.o.audit({ at: this.now(), event: "expired", request: id, ref: req.ref || undefined, name: req.name, what: req.what, detail: req.detail, worktree: req.worktree });
      settle({ ok: false, error: "Nobody approved it in time." });
    }, ttl);
    this.waiting.set(id, { req, worktree: b.worktree, settle, timer });
    this.o.audit({ at: this.now(), event: "requested", request: id, ref: req.ref || undefined, name: req.name, what: req.what, detail: req.detail, op: req.op, worktree: req.worktree, agent: req.agent, command: req.command, reason: req.reason });
    this.o.onChange(this.pending(), tell ? req : undefined);
    return {
      id,
      done,
      cancel: () => {
        const w = this.waiting.get(id);
        if (!w) return;
        this.drop(id);
        this.o.audit({ at: this.now(), event: "cancelled", request: id, ref: req.ref || undefined, name: req.name, what: req.what, detail: req.detail, worktree: req.worktree });
        w.settle({ ok: false, error: "The request was cancelled." });
      },
    };
  }

  private drop(id: string) {
    const w = this.waiting.get(id);
    if (!w) return;
    clearTimeout(w.timer);
    this.waiting.delete(id);
    this.o.onChange(this.pending());
  }

  private async read(ref: string, request: string | undefined): Promise<Outcome> {
    try {
      return { ok: true, value: await this.o.readSecret(ref) };
    } catch (e: any) {
      // The reason may name the reference; it never has a value.
      const note = String(e?.message ?? "read failed").slice(0, 200);
      this.o.audit({ at: this.now(), event: "read-failed", request, ref, note });
      return { ok: false, error: `1Password couldn't read that: ${note}` };
    }
  }

  /**
   * A phone's answer. It counts only if a registered device signed (request id, ref, nonce,
   * expiry, decision, scope) as this request states them; an answer for an unknown, spent
   * or lapsed request, or with any of that changed, is refused. Returns the refusal, or null.
   */
  async decide(m: { request?: unknown; device?: unknown; decision?: unknown; scope?: unknown; signature?: unknown }): Promise<string | null> {
    const refuse = (why: string, w?: Waiting, device?: string) => {
      this.o.audit({ at: this.now(), event: "refused", request: typeof m.request === "string" ? m.request : undefined, ref: w?.req.ref, device, note: why });
      return why;
    };
    const w = typeof m.request === "string" ? this.waiting.get(m.request) : undefined;
    if (!w) return refuse("That request isn't waiting: it was answered, has lapsed, or never existed.");
    if (w.req.expires <= this.now()) return refuse("That request has lapsed.", w);
    const device = this.o.keys.get(m.device);
    if (!device) return refuse("That device isn't registered.", w);
    if (m.decision !== "approve" && m.decision !== "deny") return refuse("The decision is approve or deny.", w, device.id);
    const scope: Scope = m.scope === "worktree" ? "worktree" : m.scope === "once" || m.scope === undefined ? "once" : ("bad" as Scope);
    if ((scope as string) === "bad") return refuse("The scope is once or worktree.", w, device.id);
    const text = approvalText({ request: w.req.id, ref: w.req.ref, nonce: w.req.nonce, expires: w.req.expires, decision: m.decision, scope });
    if (!verifySignature(device, text, m.signature)) {
      // A deny still has to be signed (an unsigned one settles nothing), but the note says what a person can do.
      return refuse(m.decision === "deny" ? DENY_UNSIGNED : "The signature doesn't match this request.", w, device.id);
    }
    if (m.decision === "approve" && w.req.kind === "input") return refuse("That request wants a typed value: answer it with secrets.provide.", w, device.id);
    if (m.decision === "approve" && w.req.kind === "vault") return refuse("That request unseals the vault: answer it with vault.unseal.", w, device.id);
    if (m.decision === "approve" && (w.req.kind === "approve" || w.req.kind === "pair") && scope !== "once") return refuse("An approval is for this request only: the scope is once.", w, device.id);
    if (m.decision === "approve" && scope === "worktree" && !w.worktree) return refuse("This request has no worktree to scope an approval to.", w, device.id);

    this.drop(w.req.id);
    if (m.decision === "deny") {
      this.o.audit({ at: this.now(), event: "denied", request: w.req.id, ref: w.req.ref || undefined, name: w.req.name, what: w.req.what, detail: w.req.detail, worktree: w.worktree, device: device.id });
      w.settle({ ok: false, error: "Denied." });
      return null;
    }
    if (w.req.kind === "approve" || w.req.kind === "pair") {
      this.o.audit({ at: this.now(), event: "approved", request: w.req.id, ref: w.req.ref, what: w.req.what, detail: w.req.detail, worktree: w.worktree, agent: w.req.agent, command: w.req.command, device: device.id, scope });
      w.settle({ ok: true, approved: true, device: device.id, request: w.req.id });
      return null;
    }
    this.o.audit({ at: this.now(), event: "approved", request: w.req.id, ref: w.req.ref, worktree: w.worktree, device: device.id, scope });
    if (scope === "worktree") this.grants.set(`${w.req.ref}\0${w.worktree}`, this.now() + this.grantMs);
    w.settle(await this.read(w.req.ref, w.req.id));
    return null;
  }

  /**
   * A phone provides the value it sealed to the asker. It counts only if a registered device
   * signed (request id, name, nonce, expiry, the asker's key fingerprint, the ciphertext's
   * hash) as this request states them. The ciphertext goes to the asker as it came: the
   * bridge can't open it and keeps nothing of it. Returns the refusal, or null.
   */
  provide(m: { request?: unknown; device?: unknown; ciphertext?: unknown; signature?: unknown; kind?: unknown; filename?: unknown; seal?: unknown }): string | null {
    const refuse = (why: string, w?: Waiting, device?: string) => {
      this.o.audit({ at: this.now(), event: "refused", request: typeof m.request === "string" ? m.request : undefined, name: w?.req.name, device, note: why });
      return why;
    };
    const w = typeof m.request === "string" ? this.waiting.get(m.request) : undefined;
    if (!w) return refuse("That request isn't waiting: it was answered, has lapsed, or never existed.");
    if (w.req.kind !== "input") return refuse("That request is for a 1Password reference: answer it with secrets.decide.", w);
    if (w.req.expires <= this.now()) return refuse("That request has lapsed.", w);
    const device = this.o.keys.get(m.device);
    if (!device) return refuse("That device isn't registered.", w);
    const file = fileMeta(m);
    if (typeof file === "string") return refuse(file, w, device.id);
    const v2 = m.seal === undefined ? false : m.seal === INPUT_VERSION_V2 && !!w.req.pubkey2;
    if (m.seal !== undefined && !v2) return refuse("That request didn't offer that seal.", w, device.id);
    const bytes = sealedBytes(m.ciphertext, !!file, v2);
    if (!bytes) return refuse(file ? "The ciphertext isn't a sealed file (base64 of the phone's key, iv and AES-GCM output, a file of at most 64 KiB)." : "The ciphertext isn't a sealed value (base64 of the phone's key, iv and AES-GCM output).", w, device.id);
    const text = inputText({ request: w.req.id, name: w.req.name ?? "", nonce: w.req.nonce, expires: w.req.expires, fingerprint: w.req.fingerprint ?? "", ciphertextHash: hashOf(bytes), file, version: v2 ? INPUT_VERSION_V2 : undefined });
    if (!verifySignature(device, text, m.signature)) return refuse("The signature doesn't match this request.", w, device.id);

    this.drop(w.req.id);
    this.o.audit({ at: this.now(), event: "provided", request: w.req.id, name: w.req.name, worktree: w.worktree, device: device.id });
    w.settle({ ok: true, ciphertext: m.ciphertext as string, fingerprint: w.req.fingerprint ?? "", device: device.id, request: w.req.id, nonce: w.req.nonce, ...(v2 ? { seal: INPUT_VERSION_V2 } : {}), ...(file ? { ...file } : {}) });
    return null;
  }

  /**
   * A desktop browser provides the value it sealed, approved by a passkey. It counts only if the
   * passkey is registered, its assertion is for this bridge's origin and RP ID with user
   * verification and a counter that moved on, and its challenge is the SHA-256 of this request's
   * input text over these very sealed bytes. Whatever fails, the answer is one fixed message
   * (the audit trail says which check) and nothing is handed over. Returns the refusal, or null.
   */
  async providePasskey(
    m: { request?: unknown; credentialId?: unknown; ciphertext?: unknown; seal?: unknown; kind?: unknown; filename?: unknown; authenticatorData?: unknown; clientDataJSON?: unknown; signature?: unknown },
    origin: string,
  ): Promise<string | null> {
    return this.providePasskeyFor(m, (id) => {
      const device = this.o.keys.passkeyByCredential(id);
      return device && { id: device.id, key: { credentialId: device.credentialId!, publicKey: device.publicKey, alg: device.alg!, counter: device.counter ?? 0 }, origin, setCounter: (c) => this.o.keys.setCounter(device.id, c), note: "passkey" };
    });
  }

  /**
   * The same check for a passkey that was registered through a linked bridge (bridge/secrets/link.ts) and
   * approved on a paired phone here. `find` gives only passkeys this bridge approved, each with the origin
   * it was approved for: the assertion must be for that origin, never one the message names.
   */
  async provideLinked(
    m: { request?: unknown; credentialId?: unknown; ciphertext?: unknown; seal?: unknown; kind?: unknown; filename?: unknown; authenticatorData?: unknown; clientDataJSON?: unknown; signature?: unknown },
    find: (credentialId: unknown) => PasskeyFound | undefined,
  ): Promise<string | null> {
    return this.providePasskeyFor(m, find);
  }

  private async providePasskeyFor(
    m: { request?: unknown; credentialId?: unknown; ciphertext?: unknown; seal?: unknown; kind?: unknown; filename?: unknown; authenticatorData?: unknown; clientDataJSON?: unknown; signature?: unknown },
    find: (credentialId: unknown) => PasskeyFound | undefined,
  ): Promise<string | null> {
    const refuse = (why: string, w?: Waiting, device?: string) => {
      this.o.audit({ at: this.now(), event: "refused", request: typeof m.request === "string" ? m.request : undefined, name: w?.req.name, device, note: `passkey: ${why}` });
      return PASSKEY_REFUSED;
    };
    const w = typeof m.request === "string" ? this.waiting.get(m.request) : undefined;
    if (!w) return refuse("that request isn't waiting");
    if (w.req.kind !== "input") return refuse("that request isn't a typed input", w);
    if (w.req.expires <= this.now()) return refuse("that request has lapsed", w);
    const device = find(m.credentialId);
    if (!device) return refuse("that passkey isn't registered", w);
    const file = fileMeta(m);
    if (typeof file === "string") return refuse("the file's kind or name isn't well formed", w, device.id);
    const v2 = m.seal === undefined ? false : m.seal === INPUT_VERSION_V2 && !!w.req.pubkey2;
    if (m.seal !== undefined && !v2) return refuse("that request didn't offer that seal", w, device.id);
    const bytes = sealedBytes(m.ciphertext, !!file, v2);
    if (!bytes) return refuse("the ciphertext isn't a sealed value", w, device.id);
    const text = inputText({ request: w.req.id, name: w.req.name ?? "", nonce: w.req.nonce, expires: w.req.expires, fingerprint: w.req.fingerprint ?? "", ciphertextHash: hashOf(bytes), file, version: v2 ? INPUT_VERSION_V2 : undefined });
    const v = verifyAssertion(device.key, { origin: device.origin, challenge: challengeOf(text), authenticatorData: m.authenticatorData, clientDataJSON: m.clientDataJSON, signature: m.signature });
    if (!v.ok) return refuse(v.why, w, device.id);

    this.drop(w.req.id);
    // The counter moves in memory before anything awaits, so a replay of this assertion is refused at once.
    const saved = device.setCounter(v.counter);
    this.o.audit({ at: this.now(), event: "provided", request: w.req.id, name: w.req.name, worktree: w.worktree, device: device.id, note: device.note });
    w.settle({ ok: true, ciphertext: m.ciphertext as string, fingerprint: w.req.fingerprint ?? "", device: device.id, request: w.req.id, nonce: w.req.nonce, ...(v2 ? { seal: INPUT_VERSION_V2 } : {}), ...(file ? { ...file } : {}) });
    await saved.catch(() => {});
    return null;
  }

  /** The waiting typed-input requests, with what a linked bridge's page needs and nothing else (no value exists yet). */
  waitingInputs(): PendingRequest[] {
    return [...this.waiting.values()].filter((w) => w.req.kind === "input" && w.req.expires > this.now()).map((w) => w.req);
  }

  /** A waiting approval request, as the desktop page shows it (null once answered, lapsed, unknown, or phone-only). */
  waitingApprove(id: unknown): PendingRequest | null {
    const w = typeof id === "string" ? this.waiting.get(id) : undefined;
    return w && w.req.kind === "approve" && !w.req.phoneOnly && w.req.expires > this.now() ? w.req : null;
  }

  /** The text a device signs to approve this request (a passkey signs its SHA-256 as the WebAuthn challenge). */
  approveText(r: PendingRequest): string {
    return approvalText({ request: r.id, ref: r.ref, nonce: r.nonce, expires: r.expires, decision: "approve", scope: "once" });
  }

  /**
   * A desktop browser approves, with a passkey whose assertion's challenge is the SHA-256 of this
   * request's approval text (checked as `providePasskey` checks). Fixed message on any failure.
   */
  async approvePasskey(
    m: { request?: unknown; credentialId?: unknown; authenticatorData?: unknown; clientDataJSON?: unknown; signature?: unknown },
    origin: string,
  ): Promise<string | null> {
    const refuse = (why: string, w?: Waiting, device?: string) => {
      this.o.audit({ at: this.now(), event: "refused", request: typeof m.request === "string" ? m.request : undefined, what: w?.req.what, device, note: `passkey: ${why}` });
      return PASSKEY_REFUSED;
    };
    const raw = typeof m.request === "string" ? this.waiting.get(m.request) : undefined;
    if (raw && raw.req.kind === "approve" && raw.req.phoneOnly) return refuse("that request requires a phone", raw);
    const r = this.waitingApprove(m.request);
    const w = r ? this.waiting.get(r.id) : undefined;
    if (!r || !w) return refuse("that request isn't a waiting approval");
    const device = this.o.keys.passkeyByCredential(m.credentialId);
    if (!device) return refuse("that passkey isn't registered", w);
    const v = verifyAssertion(
      { credentialId: device.credentialId!, publicKey: device.publicKey, alg: device.alg!, counter: device.counter ?? 0 },
      { origin, challenge: challengeOf(this.approveText(r)), authenticatorData: m.authenticatorData, clientDataJSON: m.clientDataJSON, signature: m.signature },
    );
    if (!v.ok) return refuse(v.why, w, device.id);
    this.drop(r.id);
    const saved = this.o.keys.setCounter(device.id, v.counter);
    this.o.audit({ at: this.now(), event: "approved", request: r.id, ref: r.ref, what: r.what, detail: r.detail, worktree: w.worktree, agent: r.agent, command: r.command, device: device.id, scope: "once", note: "passkey" });
    w.settle({ ok: true, approved: true, device: device.id, request: r.id });
    await saved.catch(() => {});
    return null;
  }

  /**
   * The vault part's way in: opens a request of kind `vault`, which only a signed `vault.unseal`
   * (checked by the vault part, which holds the one-time key) or a signed denial answers.
   * `tell: false` for a request the phone itself made: no push for what it just did.
   */
  openVault(b: { op: string; name?: string; vaultKey: string; vaultKey2?: string; fingerprint: string; detail?: string; recipient?: string; recipient2?: string; reason: string; worktree: string; agent: string; command: string }, ttl: number, tell: boolean) {
    if (this.o.enabled && !this.o.enabled()) return this.none("Secrets are switched off on this bridge.", { ...b, ref: "" });
    if (!this.o.keys.phones.length) return this.none("No phone is paired to approve secrets on this bridge.", { ...b, ref: "" });
    return this.enqueue({ kind: "vault", ref: "", ...b }, ttl, tell);
  }

  /**
   * A desktop browser asks for its passkey registration to be approved from a paired phone
   * (the page at /secret/pair). The phone's signed approval is the same as a valid pairing code.
   * `browser` and `name` are the page's own claims; `match` is a short code the page shows too, so a person approves only the card that carries the code on their own page. None is a secret. With no phone paired the
   * answer is an immediate refusal, and the page keeps the code path.
   */
  pairRequest(a: { browser: string; name: string; match: string; ttlMs?: number }): { id: string; expires: number; done: Promise<Outcome>; cancel: () => void } {
    const none = { worktree: "", agent: "", command: "", reason: "" };
    const what = "register a browser passkey";
    if (this.o.enabled && !this.o.enabled()) return { ...this.none("Secrets are switched off on this bridge.", { ...none, what }), expires: 0 };
    if (!this.o.keys.phones.length) return { ...this.none("No phone is paired to approve on this bridge.", { ...none, what }), expires: 0 };
    const detail = `Browser: ${a.browser.slice(0, 60) || "unknown"}\nPasskey name: ${a.name.slice(0, 60) || "Passkey"}\nMatch code: ${a.match.slice(0, 20)}`;
    const r = this.enqueue({ kind: "pair", ref: approveRef(what, detail), what, detail, ...none }, a.ttlMs ?? this.inputTtl);
    return { ...r, expires: this.waiting.get(r.id)!.req.expires };
  }

  /**
   * A linked bridge asks this bridge to trust a passkey registered there (bridge/secrets/link.ts). Only a
   * paired phone's signed approval counts, as for a browser's registration. `origin`, `name` and the passkey's
   * `match` code are the asking bridge's claims, shown on the card so the person approves what they just did.
   */
  linkTrustRequest(a: { origin: string; name: string; match: string; ttlMs?: number }): { id: string; expires: number; done: Promise<Outcome>; cancel: () => void } {
    const none = { worktree: "", agent: "", command: "", reason: "" };
    const what = LINK_TRUST_WHAT;
    if (this.o.enabled && !this.o.enabled()) return { ...this.none("Secrets are switched off on this bridge.", { ...none, what }), expires: 0 };
    if (!this.o.keys.phones.length) return { ...this.none("No phone is paired to approve on this bridge.", { ...none, what }), expires: 0 };
    const detail = `Linked bridge: ${a.origin.slice(0, 100)}\nPasskey name: ${a.name.slice(0, 60) || "Passkey"}\nMatch code: ${a.match.slice(0, 20)}`;
    const r = this.enqueue({ kind: "pair", ref: approveRef(what, detail), what, detail, ...none }, a.ttlMs ?? this.inputTtl);
    return { ...r, expires: this.waiting.get(r.id)!.req.expires };
  }

  /** A waiting request, as the vault part checks it (null once answered, lapsed or unknown). */
  waitingVault(id: unknown): PendingRequest | null {
    const w = typeof id === "string" ? this.waiting.get(id) : undefined;
    return w && w.req.kind === "vault" && w.req.expires > this.now() ? w.req : null;
  }

  /** Takes a waiting vault request out of the list, so nothing else can answer it; `settle` gives the asker its outcome. */
  takeVault(id: string): ((o: Outcome) => void) | null {
    const w = this.waiting.get(id);
    if (!w || w.req.kind !== "vault") return null;
    this.drop(id);
    return w.settle;
  }

  /** A waiting typed-input request, as the vault part checks it for a together `store` (null once answered, lapsed or unknown). */
  waitingInput(id: unknown): PendingRequest | null {
    const w = typeof id === "string" ? this.waiting.get(id) : undefined;
    return w && w.req.kind === "input" && w.req.expires > this.now() ? w.req : null;
  }

  /**
   * Hands a sealed value to the asker of a waiting input request, as `provide` does, once the
   * vault part has checked the device's signature over it. False when it is no longer waiting.
   */
  handOver(id: string, ciphertext: string, device: string, file: FileMeta | null = null, seal?: "grove-input-v2"): boolean {
    const w = this.waiting.get(id);
    if (!w || w.req.kind !== "input" || w.req.expires <= this.now()) return false;
    this.drop(id);
    this.o.audit({ at: this.now(), event: "provided", request: w.req.id, name: w.req.name, worktree: w.worktree, device });
    w.settle({ ok: true, ciphertext, fingerprint: w.req.fingerprint ?? "", device, request: w.req.id, nonce: w.req.nonce, ...(seal ? { seal } : {}), ...(file ? { ...file } : {}) });
    return true;
  }

  /** The audit trail, for the vault part (it too never has a value). */
  record(e: Omit<AuditEntry, "at">) {
    this.o.audit({ at: this.now(), ...e });
  }

  /** The devices' signatures are checked by the vault part with these. */
  get keys() {
    return this.o.keys;
  }

  /** Denies everything waiting and forgets every grant (the kill switch, shutdown). */
  stop() {
    for (const w of [...this.waiting.values()]) {
      this.drop(w.req.id);
      w.settle({ ok: false, error: "The bridge is stopping." });
    }
    this.grants.clear();
  }
}
