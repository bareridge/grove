// The vault part of the secrets extension: a secret a phone typed can be remembered in a
// sealed OpenBao vault on this machine, and read back for an agent, each time only by a
// phone's approval. See docs/vault.md for why and how, and docs/bridge-protocol.md
// ("The vault") for the messages.
//
// How an operation goes: a request is opened (an agent's `vault-read` on the secrets
// socket, or a phone's `vault.request`), the bridge makes a one-time X25519 key for it and
// phones are told (the request is in `secrets.pending`, with the key's public half). The
// phone, after its user's fingerprint, seals the unseal key (and, to remember a secret, the
// value) to that key and sends `vault.unseal`, signed with its device key. Only then is
// `bao` started, unsealed, asked to do the one thing, sealed and stopped (bao.ts).
//
// Never: the unseal key or a value in a log, the audit trail, a notification or a message
// to a client other than the asking process; the unseal key on disk; the vault touched by
// anything but an approved request. Off unless GM_VAULT=on, and then still inert until set up.
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { randomBytes, timingSafeEqual, verify as verifyEd } from "node:crypto";
import type { Handler } from "../../extension";
import type { Broker, Outcome, PendingRequest } from "../broker";
import type { BrowserVault } from "../browser-vault";
import { fileMeta, hashOf as inputHash, INPUT_VERSION_V2, inputText, NAME, sealedBytes as inputSealed, type FileMeta } from "../input";
import { parsePublicKey, verifySignature } from "../keys";
import { challengeOf, PASSKEY_REFUSED, verifyAssertion } from "../passkey";
import { Bao, defaultVaultDir, VaultError } from "./bao";
import { fingerprintOf, hashOf, newVaultKey, openSealed, openSealedV2, passkeyVaultText, rawKem, rawKey, sealedBytes, sealTo, sealToV2, togetherText, VAULT_MAX_FILE, VAULT_VERSION_V2, vaultText, type VaultKey, type VaultOp } from "./seal";

export interface VaultConfig {
  /** The vault folder (GM_VAULT_DIR). */
  dir?: string;
  /** Tests give their own runner. */
  bao?: Bao;
  /** A request waits this long for the phone (default 5 minutes). */
  ttlMs?: number;
  /** One operation, start to stop, may take this long (default 30 s). */
  timeoutMs?: number;
  platform?: string;
  env?: Record<string, string | undefined>;
}

const on = (v: string | undefined) => /^(1|on|true|yes)$/i.test(v ?? "");

/** Whether this machine turned the vault on: GM_VAULT=on. Off by default. */
export const vaultEnabled = (env: Record<string, string | undefined>) => on(env.GM_VAULT);

export function vaultConfigFromEnv(env: Record<string, string | undefined> = process.env): VaultConfig {
  const secs = Number(env.GM_VAULT_TIMEOUT_SECONDS);
  return { dir: defaultVaultDir(env), timeoutMs: Number.isFinite(secs) && secs >= 5 && secs <= 300 ? secs * 1000 : undefined };
}

/** Who asked, when it is a process on this machine. */
export interface Who {
  worktree: string;
  agent: string;
  command: string;
  reason: string;
}

export interface VaultPart {
  /** Messages the secrets extension adds to its own. */
  messages: Record<string, Handler>;
  /** Ops of the secrets socket, beside `read`, `ask` and `pair`. */
  socketOps: Record<string, (m: any, who: Who, cancelOn: (fn: () => void) => void) => Promise<unknown>>;
  /** What the desktop pages (bridge/secrets/web.ts) may ask of the vault. */
  browser: BrowserVault;
  stop(): void;
}

export type VaultFactory = (ctx: { broker: Broker; log: (line: string) => void }) => VaultPart;

const OPS: readonly VaultOp[] = ["setup", "store", "read", "reveal", "list", "forget", "enroll"];
/** What a phone may start by itself. A read is an agent's: the value goes to the asking process. A reveal is the phone's own: the value goes back to it, sealed. */
const CLIENT_OPS: readonly VaultOp[] = ["setup", "store", "reveal", "list", "forget"];
const UNSEAL_KEY = /^[A-Za-z0-9+/]{20,200}={0,2}$/;

const oneLine = (s: unknown, n: number) => String(s ?? "").replace(/[\r\n]+/g, " ").slice(0, n);

export function vault(cfg: VaultConfig = {}): VaultFactory {
  return ({ broker, log }): VaultPart => {
    const dir = cfg.dir ?? defaultVaultDir(cfg.env ?? process.env);
    const bao = cfg.bao ?? new Bao({ dir, timeoutMs: cfg.timeoutMs, platform: cfg.platform, env: cfg.env });
    const ttl = cfg.ttlMs ?? 300000;
    /** The one-time key of each waiting request: in memory only, gone when the request ends. */
    const oneTime = new Map<string, VaultKey>();

    // The names this bridge has stored, so a process can ask "is X remembered?" without
    // bothering the phone. Names only, never a value; a list from the phone refreshes it.
    const indexFile = join(dir, "names.json");
    const names = (): string[] => {
      try {
        const v = JSON.parse(readFileSync(indexFile, "utf8"));
        return Array.isArray(v) ? v.filter((n): n is string => typeof n === "string" && NAME.test(n)) : [];
      } catch {
        return [];
      }
    };
    const saveNames = (list: string[]) => {
      try {
        mkdirSync(dirname(indexFile), { recursive: true, mode: 0o700 });
        const tmp = `${indexFile}.${process.pid}.tmp`;
        writeFileSync(tmp, JSON.stringify([...new Set(list)].sort()), { mode: 0o600 });
        renameSync(tmp, indexFile);
      } catch (e: any) {
        log(`vault: couldn't write the names index: ${oneLine(e?.message, 100)}`);
      }
    };

    /** Why an operation can't even be asked for, or null. */
    const precheck = (op: string, name: unknown): string | null => {
      if (!OPS.includes(op as VaultOp)) return `op is one of ${OPS.join(", ")}.`;
      if ((op === "store" || op === "read" || op === "reveal" || op === "forget") && (typeof name !== "string" || !NAME.test(name))) return "A secret's name is an environment variable's: letters, digits and _, not starting with a digit.";
      if (!bao.isInstalled) return "The vault isn't installed on this machine (run: bun run vault:install).";
      if (op === "setup" && bao.isSetUp) return "The vault is already set up.";
      if (op !== "setup" && !bao.isSetUp) return "The vault isn't set up yet: set it up from the phone first.";
      return null;
    };

    /** Opens a request; returns what the broker gives, or the refusal. */
    const begin = (op: string, name: string | undefined, who: Who, tell: boolean, extra?: { detail?: string; recipient?: string; recipient2?: string }) => {
      const bad = precheck(op, name);
      if (bad) return { error: bad };
      const key = newVaultKey();
      const r = broker.openVault(
        { op, name, vaultKey: key.publicKey, ...(key.kem ? { vaultKey2: key.kem.publicKey } : {}), fingerprint: fingerprintOf(Buffer.from(key.publicKey, "base64")), reason: oneLine(who.reason, 300), worktree: who.worktree, agent: who.agent, command: who.command, ...extra },
        ttl,
        tell,
      );
      if (!r.id) return { error: "refused", refused: r.done };
      oneTime.set(r.id, key);
      void r.done.finally(() => oneTime.delete(r.id));
      return { ...r, key };
    };

    const refuse = (conn: { send(m: unknown): void }, m: any, why: string, device?: string) => {
      broker.record({ event: "refused", request: typeof m?.request === "string" ? m.request : undefined, device, note: why });
      conn.send({ t: "error", id: m?.id, message: why });
    };

    /** What a request's answer must carry, checked for shape only: the same for a phone and for a browser's passkey. */
    interface Parts {
      op: VaultOp;
      name: string;
      keyBytes: Buffer | null;
      valueBytes: Buffer | null;
      recipient: Buffer | null;
      /** `grove-vault-v2`: the boxes this answer carries (`key`, `value`) are hybrid, to the request's `vaultKey` and `vaultKey2`. */
      v2: boolean;
      /** The answer's own ML-KEM-768 key for what the bridge seals back (setup, reveal): present when the phone or browser offers v2 there. */
      recipient2: Buffer | null;
      /** A `store`'s value is a file (its kind and name), or null for text. */
      file: FileMeta | null;
      /** What a device signs (`vaultText`). */
      text: string;
    }
    const shape = (req: PendingRequest, m: any): Parts | string => {
      const op = req.op as VaultOp;
      const name = req.name ?? "";
      // What each operation takes: setup a key to seal the new unseal key to; store the unseal key and the value; enroll the unseal key (sealed to the browser's key, so the bridge can't open it) and that key; the rest the unseal key.
      const wantKey = op !== "setup";
      const wantValue = op === "store";
      const wantRecipient = op === "setup" || op === "reveal" || op === "enroll";
      const file = fileMeta(m);
      if (typeof file === "string") return file;
      if (file && op !== "store") return "Only a store takes a file.";
      // `seal` says the boxes this answer carries are v2; only a request that offered `vaultKey2` may be answered so.
      if (m.seal !== undefined && (m.seal !== VAULT_VERSION_V2 || !(op === "enroll" ? req.recipient2 : req.vaultKey2))) return "That request didn't offer that seal.";
      const v2 = m.seal === VAULT_VERSION_V2;
      const keyBytes = sealedBytes(m.key, false, v2);
      const valueBytes = sealedBytes(m.value, !!file, v2);
      const recipient = rawKey(m.recipient);
      const recipient2 = m.recipient2 === undefined ? null : rawKem(m.recipient2);
      if (m.recipient2 !== undefined && (!wantRecipient || !recipient2)) return "recipient2 is an ML-KEM-768 encapsulation key (1184 raw bytes, base64), given with a recipient.";
      if (wantKey !== (m.key !== undefined) || wantValue !== (m.value !== undefined) || wantRecipient !== (m.recipient !== undefined)) return `A ${op} takes ${[wantKey && "key", wantValue && "value", wantRecipient && "recipient"].filter(Boolean).join(", ")}, and nothing else.`;
      if ((wantKey && !keyBytes) || (wantValue && !valueBytes) || (wantRecipient && !recipient)) return "The key, value or recipient isn't what it should be (sealed bytes, or a raw X25519 public key, base64).";
      if (op === "enroll" && (m.recipient !== req.recipient || m.recipient2 !== req.recipient2)) return "The recipient isn't the key this request was made for.";
      const text = vaultText({ request: req.id, op, name, nonce: req.nonce, expires: req.expires, fingerprint: req.fingerprint ?? "", keyHash: keyBytes ? hashOf(keyBytes) : "", valueHash: valueBytes ? hashOf(valueBytes) : "", recipient: wantRecipient ? (m.recipient as string) : "", file, ...(v2 ? { version: VAULT_VERSION_V2 } : {}), ...(recipient2 ? { recipient2: m.recipient2 as string } : {}) });
      return { op, name, keyBytes, valueBytes, recipient, v2, recipient2, file, text };
    };

    /** Opens what was sealed to this request's key, before the request is taken (a key that isn't this request's wastes nothing). */
    const openParts = async (req: PendingRequest, key: VaultKey, p: Parts, m: any): Promise<{ unsealKey: string; value: string; file: FileMeta | null } | string> => {
      const open = (c: unknown, file: boolean) => (p.v2 ? openSealedV2(c, key, req.id, req.nonce, file) : Promise.resolve(openSealed(c, key, req.id, req.nonce, file)));
      let unsealKey = "";
      let value = "";
      if (p.keyBytes && p.op !== "enroll") {
        const k = (await open(m.key, false))?.toString("utf8") ?? "";
        if (!UNSEAL_KEY.test(k)) return "The key couldn't be opened: it wasn't sealed to this request.";
        unsealKey = k;
      }
      if (p.valueBytes) {
        // A file is kept as base64 of its exact bytes; a text value as the UTF-8 text it is.
        const raw = await open(m.value, !!p.file);
        const v = raw ? (p.file ? raw.toString("base64") : raw.toString("utf8")) : "";
        if (!v) return "The value couldn't be opened: it wasn't sealed to this request.";
        value = v;
      }
      return { unsealKey, value, file: p.file };
    };

    /** Seals what leaves the vault to the phone's or browser's one-time key: hybrid (and `seal` says so on the answer) when it gave `recipient2`, else as ever. */
    const sealBack = async (plain: Buffer, p: Parts, req: PendingRequest, out: Record<string, unknown>): Promise<string> => {
      if (!p.recipient2) return sealTo(plain, p.recipient!, req.id, req.nonce);
      const box = await sealToV2(plain, p.recipient!, p.recipient2, req.id, req.nonce);
      out.seal = VAULT_VERSION_V2;
      return box;
    };

    /** A browser's ask to use the vault: the box the phone sealed to the browser's key, once it has, until the page fetches it. */
    const enrolls = new Map<string, { device: string; claim: string; state: "waiting" | "ready" | "denied" | "expired" | "done"; cipher?: string; seal?: string; expires: number; keepUntil: number; cancel?: () => void }>();
    /** How long an approved box waits for the page to fetch it and confirm (a lost response or a reload shouldn't cost a phone approval). */
    const KEEP_BOX_MS = 5 * 60_000;

    /**
     * Takes the request and does the one thing it asks. `out` is what the caller sends back (a reveal's sealed value, a list's
     * names...); an agent's `read` gets its value through `settle`. Null when the request is no longer waiting. Nothing here
     * ever puts a key or a value in a log, the audit trail or an error.
     */
    const run = async (req: PendingRequest, p: Parts, opened: { unsealKey: string; value: string; file: FileMeta | null }, device: { id: string }, m: any, note?: string): Promise<{ ok: true; out: Record<string, unknown> } | { ok: false; error: string } | null> => {
      const { op, name } = p;
      const settle = broker.takeVault(req.id);
      if (!settle) return null;
      oneTime.delete(req.id);
      broker.record({ event: "unsealed", request: req.id, op, name: name || undefined, worktree: req.worktree || undefined, device: device.id, ...(note ? { note } : {}) });
      try {
        const out: Record<string, unknown> = {};
        let outcome: Outcome = { ok: true, value: "" };
        if (op === "enroll") {
          // The box is sealed to the browser's key: the bridge can't open it. It holds the box, and enables the passkey only when
          // the page confirms it has its wrapped copy (`enrollConfirm`), so an approval whose answer never arrived enables nothing.
          const e = enrolls.get(req.id);
          // Only one still waiting: an enrollment that was switched off (denied) meanwhile is never revived by a late approval.
          if (e && e.state === "waiting") {
            e.cipher = m.key as string;
            e.seal = m.seal === VAULT_VERSION_V2 ? VAULT_VERSION_V2 : undefined;
            e.state = "ready";
            e.keepUntil = Date.now() + KEEP_BOX_MS;
          }
        } else if (op === "setup") {
          const k = await bao.setup();
          out.key = await sealBack(Buffer.from(k, "utf8"), p, req, out);
          saveNames([]);
        } else if (op === "store") {
          await bao.with(opened.unsealKey, (a) => a.put(name, opened.value, opened.file ?? undefined));
          saveNames([...names(), name]);
        } else if (op === "read") {
          const e = await bao.with(opened.unsealKey, (a) => a.entry(name));
          outcome = e.kind === "file" ? { ok: true, value: e.value, kind: "file", filename: e.filename! } : { ok: true, value: e.value };
        } else if (op === "reveal") {
          // The value leaves only sealed to the one-time key of the phone (or browser) that asked; it is in no log, audit line or error.
          const e = await bao.with(opened.unsealKey, (a) => a.entry(name));
          if (e.kind === "file") {
            out.value = await sealBack(Buffer.from(e.value, "base64"), p, req, out);
            out.kind = "file";
            out.filename = e.filename;
          } else out.value = await sealBack(Buffer.from(e.value, "utf8"), p, req, out);
          broker.record({ event: "revealed", request: req.id, op, name, device: device.id });
        } else if (op === "list") {
          const list = await bao.with(opened.unsealKey, (a) => a.list());
          out.names = list;
          saveNames(list);
        } else if (op === "forget") {
          await bao.with(opened.unsealKey, (a) => a.forget(name));
          saveNames(names().filter((n) => n !== name));
        }
        settle(outcome);
        return { ok: true, out };
      } catch (e: any) {
        // A VaultError's message is fixed text; anything else may carry a path or a value's neighbour: say nothing of it.
        const error = e instanceof VaultError ? e.message : "The vault failed.";
        broker.record({ event: "vault-failed", request: req.id, op, name: name || undefined, note: error });
        log(`vault: ${op} failed: ${e instanceof VaultError ? e.code : "unexpected"}`);
        settle({ ok: false, error });
        return { ok: false, error };
      }
    };

    const socketOps: VaultPart["socketOps"] = {
      // An agent asks for a remembered secret: the phone is asked to unseal, and the value comes back to this process only.
      "vault-read": async (m, who, cancelOn) => {
        const r = begin("read", typeof m.name === "string" ? m.name : undefined, { ...who, reason: oneLine(m.reason, 300) }, true);
        if ("error" in r) return { ok: false, error: r.error === "refused" ? ((await r.refused) as { error?: string }).error ?? "Refused." : r.error };
        cancelOn(r.cancel);
        return await r.done;
      },
      // Whether a name is remembered, from the bridge's own index: no approval, no value, nothing unsealed.
      "vault-has": async (m) => {
        const name = typeof m.name === "string" ? m.name : "";
        if (!NAME.test(name)) return { ok: false, error: "A secret's name is an environment variable's: letters, digits and _, not starting with a digit." };
        return { ok: true, setup: bao.isSetUp, remembered: bao.isSetUp && names().includes(name) };
      },
    };

    const BROWSER_OPS: readonly VaultOp[] = ["store", "reveal", "list", "forget"];
    const noWho = { worktree: "", agent: "", command: "", reason: "" };
    const errorOf = async (r: any): Promise<string> => (r.error === "refused" ? (((await r.refused) as { error?: string }).error ?? "Refused.") : String(r.error));

    /** What a desktop browser may do (bridge/secrets/web.ts calls it): only with a passkey a phone enabled, and never `setup`. */
    const browser: BrowserVault = {
      status: () => ({ installed: bao.isInstalled, setup: bao.isSetUp }),
      info: (id) => {
        const r = broker.waitingVault(id);
        return r && r.op !== "enroll" && r.op !== "setup" ? r : null;
      },
      // What the page may list to answer: not a setup or enroll (a phone's), nor a store (its value is typed in the page's own form).
      pending: () => broker.pending().filter((r) => r.kind === "vault" && r.op !== "enroll" && r.op !== "setup" && r.op !== "store" && broker.waitingVault(r.id)),

      open: async (op, name) => {
        if (!BROWSER_OPS.includes(op as VaultOp)) return { error: `op is one of ${BROWSER_OPS.join(", ")} (a read is an agent's).` };
        const r = begin(op, name, noWho, false);
        if ("error" in r) return { error: await errorOf(r) };
        return { id: r.id, expires: broker.waitingVault(r.id)?.expires ?? 0 };
      },

      // A browser asks a phone to put a copy of the unseal key behind one of its passkeys (the phone seals it to `recipient`).
      enroll: async (a) => {
        for (const [id, e] of enrolls) if (Math.max(e.expires + 60000, e.keepUntil) < Date.now()) enrolls.delete(id);
        if ([...enrolls.values()].some((e) => e.state === "waiting" && e.expires > Date.now())) return { error: "Another browser is waiting for a phone to approve. Finish or wait for it, then try again." };
        const r = begin("enroll", undefined, noWho, true, { detail: a.detail, recipient: a.recipient, ...(a.recipient2 ? { recipient2: a.recipient2 } : {}) });
        if ("error" in r) return { error: await errorOf(r) };
        const expires = broker.waitingVault(r.id)?.expires ?? 0;
        const claim = randomBytes(32).toString("base64url");
        const e = { device: a.device, claim, state: "waiting" as "waiting" | "ready" | "denied" | "expired" | "done", cipher: undefined as string | undefined, expires, keepUntil: 0, cancel: r.cancel };
        enrolls.set(r.id, e);
        void r.done.then((out) => {
          if (e.state === "waiting") e.state = out.ok ? "ready" : /in time/.test(out.error) ? "expired" : "denied";
        });
        return { id: r.id, expires, nonce: broker.waitingVault(r.id)?.nonce ?? "", claim };
      },
      enrollState: (id) => {
        const e = enrolls.get(id);
        if (!e) return { state: "expired" };
        if (e.state === "waiting" && e.expires <= Date.now()) return { state: "expired" };
        if (e.state === "ready") {
          // Kept (not handed over once) until the page confirms: a poll whose answer was lost, or a second tab, can ask again.
          if (!e.cipher || Date.now() > e.keepUntil) {
            e.cipher = undefined;
            e.state = "expired";
            return { state: "expired" };
          }
          return { state: "ready", key: e.cipher, ...(e.seal ? { seal: e.seal } : {}) };
        }
        return { state: e.state };
      },
      enrollConfirm: async (id, claim) => {
        const e = enrolls.get(id);
        if (!e || e.state !== "ready" || !e.cipher || Date.now() > e.keepUntil) return false;
        if (typeof claim !== "string" || claim.length !== e.claim.length || !timingSafeEqual(Buffer.from(claim), Buffer.from(e.claim))) return false;
        if (!(await broker.keys.setVault(e.device, true))) return false;
        e.cipher = undefined; // the bridge keeps nothing of the box once the page has its copy
        e.state = "done";
        broker.record({ event: "paired", device: e.device, request: id, note: "passkey's vault copy enabled in a browser" });
        return true;
      },
      off: async (credentialId) => {
        const d = broker.keys.passkeyByCredential(credentialId);
        if (!d?.vault) return false;
        // An enrollment still waiting (or ready, unconfirmed) would turn it back on at its confirm: switching off cancels them,
        // before the first await, so no confirm can slip in while the switch-off is being saved.
        for (const e of enrolls.values()) {
          if (e.device !== d.id || (e.state !== "waiting" && e.state !== "ready")) continue;
          e.state = "denied";
          e.cipher = undefined;
          e.cancel?.(); // and the phone's card for it goes away
        }
        await broker.keys.setVault(d.id, false);
        broker.record({ event: "unpaired", device: d.id, note: "passkey's vault copy switched off" });
        return true;
      },

      // A passkey answers a waiting vault request: the assertion (whose challenge covers the request and an ephemeral key) vouches for that key, and the key signs the same text a phone signs.
      unseal: async (m, origin) => {
        const request = typeof m.request === "string" ? m.request : undefined;
        const fail = (why: string, device?: string) => {
          broker.record({ event: "refused", request, device, note: `passkey: ${why}` });
          return { status: 400, body: { error: PASSKEY_REFUSED } };
        };
        const req = broker.waitingVault(m.request);
        if (!req || req.op === "enroll" || req.op === "setup") return fail("that request isn't a waiting vault request a browser may answer");
        const key = oneTime.get(req.id);
        if (!key) return fail("that request isn't waiting");
        const device = broker.keys.passkeyByCredential(m.credentialId);
        if (!device) return fail("that passkey isn't registered");
        if (!device.vault) return fail("that passkey isn't enabled for the vault", device.id);
        const p = shape(req, m);
        if (typeof p === "string") return fail(p, device.id);
        const ephemeral = parsePublicKey(m.ephemeral);
        if (!ephemeral || typeof m.ephemeralSignature !== "string" || m.ephemeralSignature.length > 200) return fail("the ephemeral key or its signature is missing", device.id);
        const challenge = challengeOf(passkeyVaultText({ request: req.id, op: p.op, name: p.name, nonce: req.nonce, expires: req.expires, fingerprint: req.fingerprint ?? "", recipient: typeof m.recipient === "string" ? m.recipient : "", ephemeral: m.ephemeral as string, ...(p.recipient2 ? { recipient2: m.recipient2 as string } : {}) }));
        const v = verifyAssertion({ credentialId: device.credentialId!, publicKey: device.publicKey, alg: device.alg!, counter: device.counter ?? 0 }, { origin, challenge, authenticatorData: m.authenticatorData, clientDataJSON: m.clientDataJSON, signature: m.signature });
        if (!v.ok) return fail(v.why, device.id);
        let sigOk = false;
        try {
          sigOk = verifyEd(null, Buffer.from(p.text), ephemeral, Buffer.from(m.ephemeralSignature, "base64"));
        } catch {
          sigOk = false;
        }
        if (!sigOk) return fail("the ephemeral key's signature doesn't match the ciphertexts", device.id);
        const opened = await openParts(req, key, p, m);
        if (typeof opened === "string") return fail(opened, device.id);
        // The counter moves in memory before anything awaits, so a replay of this assertion is refused at once.
        const saved = broker.keys.setCounter(device.id, v.counter);
        const r = await run(req, p, opened, device, m, "passkey");
        await saved.catch(() => {});
        if (!r) return fail("that request isn't waiting", device.id);
        if (!r.ok) return { status: 200, body: { ok: false, error: r.error } };
        return { status: 200, body: { ok: true, ...(p.name && p.op !== "list" ? { name: p.name } : {}), ...r.out } };
      },
    };

    const part: VaultPart = {
      messages: {
        "vault.status": (conn, m) => {
          conn.send({ t: "vault.status", id: m.id, installed: bao.isInstalled, setup: bao.isSetUp, together: true, reveal: true, files: true, vaultFileMax: VAULT_MAX_FILE });
        },

        "vault.request": async (conn, m) => {
          try {
            if (!CLIENT_OPS.includes(m.op)) return void conn.send({ t: "error", id: m.id, message: `op is one of ${CLIENT_OPS.join(", ")} (a read is an agent's).` });
            const r = begin(m.op, typeof m.name === "string" ? m.name : undefined, { worktree: "", agent: "", command: "", reason: "" }, false);
            if ("error" in r) return void conn.send({ t: "error", id: m.id, message: r.error === "refused" ? ((await r.refused) as { error?: string }).error ?? "Refused." : r.error });
            const req = broker.pending().find((p) => p.id === r.id);
            conn.send({ t: "vault.requested", id: m.id, request: req });
          } catch (e: any) {
            log(`vault: request failed: ${oneLine(e?.message, 100)}`);
            conn.send({ t: "error", id: m.id, message: "The vault request failed." });
          }
        },

        "vault.unseal": async (conn, m) => {
          const req = broker.waitingVault(m.request);
          if (!req) return refuse(conn, m, "That request isn't waiting: it was answered, has lapsed, or never existed.");
          const key = oneTime.get(req.id);
          const device = broker.keys.get(m.device);
          if (!key) return refuse(conn, m, "That request isn't waiting: it was answered, has lapsed, or never existed.");
          if (!device) return refuse(conn, m, "That device isn't registered.");
          const p = shape(req, m);
          if (typeof p === "string") return refuse(conn, m, p, device.id);
          // A `store` may carry the typed input it remembers: one signature then covers both, and everything is checked before anything runs.
          let signed = p.text;
          let together: { request: string; ciphertext: string; file: FileMeta | null; seal?: "grove-input-v2" } | null = null;
          if (m.input !== undefined) {
            if (p.op !== "store") return refuse(conn, m, "Only a store takes an input.", device.id);
            const inp = m.input;
            if (!inp || typeof inp !== "object" || typeof inp.request !== "string" || typeof inp.ciphertext !== "string") return refuse(conn, m, "The input is { request, ciphertext }.", device.id);
            const ifile = fileMeta(inp);
            if (typeof ifile === "string") return refuse(conn, m, ifile, device.id);
            const ireq = broker.waitingInput(inp.request);
            if (!ireq) return refuse(conn, m, "The input request isn't waiting: it was answered, has lapsed, or never existed.", device.id);
            // An input that offered `grove-input-v2` may be answered with it here too: `input.seal` says so.
            const iv2 = inp.seal === undefined ? false : inp.seal === INPUT_VERSION_V2 && !!ireq.pubkey2;
            if (inp.seal !== undefined && !iv2) return refuse(conn, m, "That input request didn't offer that seal.", device.id);
            const ibytes = inputSealed(inp.ciphertext, !!ifile, iv2);
            if (!ibytes) return refuse(conn, m, "The input's ciphertext isn't a sealed value (base64 of the phone's key, iv and AES-GCM output).", device.id);
            signed = togetherText(p.text, inputText({ request: ireq.id, name: ireq.name ?? "", nonce: ireq.nonce, expires: ireq.expires, fingerprint: ireq.fingerprint ?? "", ciphertextHash: inputHash(ibytes), file: ifile, version: iv2 ? INPUT_VERSION_V2 : undefined }));
            together = { request: ireq.id, ciphertext: inp.ciphertext, file: ifile, seal: iv2 ? (INPUT_VERSION_V2 as "grove-input-v2") : undefined };
          }
          if (!verifySignature(device, signed, m.signature)) return refuse(conn, m, "The signature doesn't match this request.", device.id);
          const opened = await openParts(req, key, p, m);
          if (typeof opened === "string") return refuse(conn, m, opened, device.id);
          const r = await run(req, p, opened, device, m);
          if (!r) return refuse(conn, m, "That request isn't waiting: it was answered, has lapsed, or never existed.", device.id);
          if (!r.ok) return void conn.send({ t: "vault.result", id: m.id, request: req.id, op: p.op, ok: false, error: r.error });
          // Only a store that succeeded hands the typed value on; if the input lapsed meanwhile, `provided` stays off.
          const provided = together ? broker.handOver(together.request, together.ciphertext, device.id, together.file, together.seal) : false;
          conn.send({ t: "vault.result", id: m.id, request: req.id, op: p.op, ok: true, ...(p.name && p.op !== "setup" && p.op !== "list" ? { name: p.name } : {}), ...r.out, ...(provided ? { provided: true } : {}) });
        },
      },
      socketOps,
      browser,
      stop: () => oneTime.clear(),
    };
    return part;
  };
}

export { Bao, VaultError } from "./bao";
export { installBao } from "./install";
