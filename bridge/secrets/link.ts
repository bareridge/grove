// One passkey for linked machines, the side that holds the request (the "peer", P).
//
// A person registers a passkey on the bridge whose page they use (L). P can answer with it only if
//   - P's owner listed L's origin in GM_SECRETS_TRUST, and
//   - P's own paired phone approved that very passkey ("trust a passkey from a linked bridge").
// Nothing here trusts L's say-so about who may answer: L forwards sealed bytes and an assertion, and P
// checks the assertion itself (bridge/secrets/broker.ts `provideLinked`): the challenge covers the
// hash of the sealed bytes P received, and the origin and RP ID are the ones the phone approved.
//
// Linked passkeys are kept in their own file (`linked-passkeys.json`), never in `devices.json`, so no
// other code path (a phone's approval, the vault, a passkey of this bridge's own origin) can see them.
import { createHash } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import type { Conn, Handler } from "../extension";
import type { Broker, PendingRequest } from "./broker";
import { fromB64url, passkeyKey, PASSKEY_REFUSED } from "./passkey";

/** An origin from what a user wrote (`https://host[:port]` or a bare `host[:port]`), or null. Only https: a passkey needs a secure context. */
export function linkOrigin(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const s = raw.trim();
  if (!s || s.length > 200) return null;
  try {
    const u = new URL(/^https:\/\//i.test(s) ? s : s.includes("://") ? "x:" : `https://${s}`);
    if (u.protocol !== "https:" || u.username || u.password || !u.hostname || (u.pathname !== "/" && u.pathname !== "") || u.search || u.hash) return null;
    return u.origin;
  } catch {
    return null;
  }
}

/** GM_SECRETS_TRUST: comma-separated origins. What isn't one is listed under `bad`. */
export function trustList(raw: string | undefined): { origins: string[]; bad: string[] } {
  const origins: string[] = [];
  const bad: string[] = [];
  for (const part of (raw ?? "").split(",").map((x) => x.trim()).filter(Boolean)) {
    const o = linkOrigin(part);
    if (o) {
      if (!origins.includes(o)) origins.push(o);
    } else bad.push(part);
  }
  return { origins, bad };
}

/** A short code for a passkey (`XXXX-XXXX`), derived from its credential id and public key: the page that registered it shows the same one. */
export function matchCode(credentialId: string, publicKey: string): string {
  const h = createHash("sha256").update(`grove-link-match-v1\n${credentialId}\n${publicKey}`).digest("hex").slice(0, 8).toUpperCase();
  return `${h.slice(0, 4)}-${h.slice(4)}`;
}

export interface LinkedPasskey {
  id: string;
  name: string;
  /** The origin the phone approved it for: the only one its assertions may be for. */
  origin: string;
  credentialId: string;
  /** SPKI DER, base64. */
  publicKey: string;
  alg: number;
  counter: number;
  created: number;
}

/** What a linked bridge's page is told of a waiting typed-input request: what a phone sees, and nothing that holds a value (none exists yet). */
export function linkView(r: PendingRequest) {
  return { id: r.id, name: r.name ?? "", label: r.label ?? "", reason: r.reason, worktree: r.worktree, agent: r.agent, machine: r.machine, pubkey: r.pubkey ?? "", ...(r.pubkey2 ? { pubkey2: r.pubkey2 } : {}), fingerprint: r.fingerprint ?? "", nonce: r.nonce, expires: r.expires };
}

/** The trusted origins and the passkeys this bridge's phone approved for them. */
export class LinkTrust {
  list: LinkedPasskey[] = [];
  constructor(private file: string, readonly origins: string[], private now: () => number = Date.now) {}

  async load() {
    try {
      const saved = JSON.parse(await readFile(this.file, "utf8"));
      this.list = Array.isArray(saved)
        ? saved.filter((d) => d && typeof d.id === "string" && typeof d.credentialId === "string" && typeof d.origin === "string" && linkOrigin(d.origin) === d.origin && passkeyKey(d.publicKey, d.alg))
        : [];
    } catch {
      this.list = [];
    }
  }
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

  /** Whether the owner listed this origin (GM_SECRETS_TRUST). */
  trusts(origin: unknown): origin is string {
    return typeof origin === "string" && this.origins.includes(origin);
  }
  /** The approved passkey with this credential id, for this origin only (and only while the origin is still listed). */
  find(origin: unknown, credentialId: unknown): LinkedPasskey | undefined {
    if (!this.trusts(origin) || typeof credentialId !== "string") return undefined;
    return this.list.find((d) => d.origin === origin && d.credentialId === credentialId);
  }
  credentialsFor(origin: string): string[] {
    return this.list.filter((d) => d.origin === origin).map((d) => d.credentialId);
  }
  async add(p: { origin: string; credentialId: string; publicKey: string; alg: number; name: string }): Promise<void> {
    if (this.find(p.origin, p.credentialId)) return;
    const id = `linked-${p.credentialId.slice(0, 8).replace(/[^A-Za-z0-9_-]/g, "x")}-${Math.floor(this.now() / 1000).toString(36)}`;
    this.list.push({ id, name: p.name.slice(0, 60) || "Passkey", origin: p.origin, credentialId: p.credentialId, publicKey: p.publicKey, alg: p.alg, counter: 0, created: this.now() });
    await this.save();
  }
  /** Records the counter in memory at once (so a replay is refused), then on disk. */
  async setCounter(id: string, counter: number) {
    const d = this.list.find((x) => x.id === id);
    if (!d) return;
    d.counter = counter;
    await this.save();
  }
  has(id: unknown) {
    return this.list.some((d) => d.id === id);
  }
  async remove(id: unknown): Promise<boolean> {
    const n = this.list.length;
    this.list = this.list.filter((d) => d.id !== id);
    if (n === this.list.length) return false;
    await this.save();
    return true;
  }
  /** What a client may list: no key material. */
  summary() {
    return this.list.map((d) => ({ id: d.id, name: d.name, created: d.created, origin: d.origin }));
  }
}

const REFUSED_LINK = "This bridge doesn't trust that link.";
const ASKS = 5;
const ASK_WINDOW = 5 * 60000;

type AskState = "waiting" | "trusted" | "denied" | "expired";
interface Ask {
  request: string;
  state: AskState;
  match: string;
  expires: number;
  error?: string;
}

/** The messages a linked bridge sends this one, and the watchers they set up. Built only when GM_SECRETS_TRUST names an origin. */
export function linkMessages(o: { trust: LinkTrust; broker: Broker; now?: () => number }) {
  const now = o.now ?? Date.now;
  const watchers = new Map<Conn, string>();
  const asks = new Map<string, Ask>();
  let askTimes: number[] = [];

  const snapshot = (origin: string) => ({ t: "secrets.link.pending", requests: o.broker.waitingInputs().map(linkView), credentials: o.trust.credentialsFor(origin) });
  const refuse = (conn: Conn, m: any, message: string) => conn.send({ t: "error", id: m?.id, message });
  /** The origin a message speaks for, if this bridge trusts it. */
  const trusted = (conn: Conn, m: any): string | null => {
    if (o.trust.trusts(m?.origin)) return m.origin;
    refuse(conn, m, REFUSED_LINK);
    return null;
  };

  const api = {
    messages: {
      "secrets.link.watch": (conn, m) => {
        const origin = trusted(conn, m);
        if (!origin) return;
        watchers.set(conn, origin);
        conn.send(snapshot(origin));
        conn.send({ t: "ok", id: m.id });
      },

      // Asks this bridge's paired phone to trust a passkey registered at the linked bridge. Asking again polls.
      "secrets.link.trust": (conn, m) => {
        const origin = trusted(conn, m);
        if (!origin) return;
        const credId = fromB64url(m.credentialId, 1400) ? (m.credentialId as string) : null;
        const alg = m.alg;
        if (!credId || !passkeyKey(m.publicKey, alg) || typeof m.publicKey !== "string") return refuse(conn, m, "That isn't a passkey this bridge can use (ES256 or Ed25519).");
        const reply = (a: { state: AskState | "trusted"; match: string; expires?: number; error?: string }) => conn.send({ t: "secrets.link.trust", id: m.id, ...a });
        const match = matchCode(credId, m.publicKey);
        if (o.trust.find(origin, credId)) return reply({ state: "trusted", match });
        const key = `${origin}\0${credId}`;
        const prior = asks.get(key);
        if (prior && prior.state === "waiting" && prior.expires > now()) return reply({ state: "waiting", match, expires: prior.expires });
        if (prior && prior.state !== "waiting" && prior.expires > now() && prior.error) {
          // A denial or lapse is answered once, then a new ask is allowed.
          asks.delete(key);
          return reply({ state: prior.state, match, error: prior.error });
        }
        askTimes = askTimes.filter((t) => t > now() - ASK_WINDOW);
        if (askTimes.length >= ASKS) return refuse(conn, m, "Too many asks. Wait a few minutes.");
        const name = typeof m.name === "string" ? m.name.trim().slice(0, 60) : "";
        const r = o.broker.linkTrustRequest({ origin, name, match });
        if (!r.id) {
          return void r.done.then((out) => reply({ state: "denied", match, error: out.ok ? "Not asked." : out.error }));
        }
        askTimes.push(now());
        const ask: Ask = { request: r.id, state: "waiting", match, expires: r.expires };
        asks.set(key, ask);
        const add = { origin, credentialId: credId, publicKey: m.publicKey, alg: alg as number, name };
        void r.done.then(async (out) => {
          if (out.ok) {
            await o.trust.add(add);
            ask.state = "trusted";
            // The page of every watcher for this origin learns the new credential.
            for (const [c, org] of watchers) if (org === origin) c.send(snapshot(origin));
          } else {
            ask.state = /in time/.test(out.error) ? "expired" : "denied";
            ask.error = out.error;
            ask.expires = now() + 60000;
          }
        });
        reply({ state: "waiting", match, expires: r.expires });
      },

      // The linked bridge dropped a passkey: stop trusting it here at once (this bridge's own removal works too).
      "secrets.link.untrust": async (conn, m) => {
        const origin = trusted(conn, m);
        if (!origin) return;
        const d = o.trust.find(origin, m.credentialId);
        if (d) await o.trust.remove(d.id);
        conn.send({ t: "ok", id: m.id });
      },

      // The sealed bytes and the assertion, as the person's browser made them. Checked here, never taken on the linked bridge's word.
      "secrets.link.provide": async (conn, m) => {
        const origin = trusted(conn, m);
        if (!origin) return;
        const err = await o.broker.provideLinked(m, (cred) => {
          const d = o.trust.find(origin, cred);
          return d && { id: d.id, key: { credentialId: d.credentialId, publicKey: d.publicKey, alg: d.alg, counter: d.counter }, origin: d.origin, setCounter: (c) => o.trust.setCounter(d.id, c), note: "linked passkey" };
        });
        conn.send(err ? { t: "error", id: m.id, message: err === PASSKEY_REFUSED ? err : PASSKEY_REFUSED } : { t: "ok", id: m.id });
      },
    } as Record<string, Handler>,
    /** The waiting requests changed: tell the linked bridges that watch. */
    changed() {
      for (const [c, origin] of watchers) c.send(snapshot(origin));
    },
    close(conn: Conn) {
      watchers.delete(conn);
    },
  };
  return api;
}
