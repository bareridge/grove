// The local request API: a Unix socket an agent's process asks on. One JSON line in, one
// JSON line out, the answer held until the phone has answered (or the request lapses).
//
//   -> {"op":"read","ref":"op://Grove/item/field","reason":"why","pid":1234,"cwd":"/path"}
//   <- {"ok":true,"value":"..."}  or  {"ok":false,"error":"..."}
//   -> {"op":"ask","name":"TOKEN","label":"API token","reason":"why","pid":1234,"cwd":"/path","pubkey":"<X25519, base64>"}
//   <- {"ok":true,"ciphertext":"<base64>","fingerprint":"A1B2-C3D4-E5F6-0789","device":"pixel","request":"<id>","nonce":"<nonce>"}  (only the asker can open it; a file adds "kind":"file","filename":"<base name">; an ask may add "want":"file")
//   An ask with "link":true is first answered with one line {"pending":true,"id":"<request id>","url":"https://<bridge>/secret/<id>"} (the url only
//   when the bridge knows its address), then the answer above; a client that doesn't send it sees one line, as before.
//   -> {"op":"approve","what":"boot a test kernel","detail":"...","reason":"why","timeoutMs":600000,"phoneOnly":true,"pid":1234,"cwd":"/path"}  ("phoneOnly" optional: only a paired phone may approve; no desktop link is offered)
//   <- {"ok":true,"approved":true,"device":"pixel","request":"<id>"}  or  {"ok":false,"error":"..."}  (a yes from a paired device, nothing else; no value)
//   -> {"op":"pair"}   <- {"ok":true,"code":"12345678","expires":<ms>}   (a code for a phone's secrets.register)
//   -> {"op":"passkeys"}   <- {"ok":true,"passkeys":[{"id","name","created"}]}      -> {"op":"passkey-remove","id":"<passkey id>"}   <- {"ok":true}
//   -> {"op":"pending"}   <- {"ok":true,"requests":[{"id","name","label","worktree","agent","expires","url"?}]}   (typed requests waiting, for grove tui; never a value)
//      With GM_SECRETS_LINKS set, a linked peer's waiting requests are listed too, each with "machine", "linked":true and the url of the page on THIS bridge
//      (https://<bridge>/secret/link/<peer>/<id>); with GM_SECRETS_TRUST set, "passkeys" also lists the passkeys this bridge's phone trusts for linked bridges
//      (each with "origin"), and "passkey-remove" removes one of those too.
//   -> {"op":"pair-browser"}   <- {"ok":true,"code":"12345678","expires":<ms>,"url":"https://<bridge>/secret/pair"}   (a code to register a passkey in a browser)
//
// Who may ask: the socket is in a folder only this user can open and is itself 0600, so only
// processes of this user reach it. `pid` is checked against /proc: it must be this user's, and
// its working directory and command line are read from there, not taken from the message
// (bridge/peer.ts, shared with the agent-message socket).
import { listenLines, peerOf, type LineSocketOptions, type Where } from "../peer";
import type { Broker } from "./broker";
import type { DeviceKeys } from "./keys";
import type { VaultPart } from "./vault";

export { peerOf, type Peer, type Where } from "../peer";

export interface SocketOptions {
  path: string;
  broker: Broker;
  keys: DeviceKeys;
  /** The worktree and agent for a process's working directory (the herdr pane it is in). */
  locate: (peer: { pid: number; cwd: string }) => Where | Promise<Where>;
  peer?: typeof peerOf;
  /** More ops, when the vault is on (`vault-read`, `vault-has`). */
  ops?: VaultPart["socketOps"];
  /** This bridge's address for links (`https://<name>`), or null when it has none. */
  baseUrl?: () => Promise<string | null>;
  /** Linked peers' waiting requests, by the key their page address names them by (GM_SECRETS_LINKS). */
  linkPending?: () => { key: string; requests: { id: string; name: string; label: string; worktree: string; agent: string; machine: string; expires: number }[] }[];
  /** Passkeys of linked bridges this bridge's phone approved (GM_SECRETS_TRUST), and removing one. */
  linkedPasskeys?: () => { id: string; name: string; created: number; origin: string }[];
  removeLinked?: (id: unknown) => Promise<boolean>;
  /** A passkey of this bridge was removed (by its credential id): tell the linked peers that trusted it. */
  passkeyRemoved?: (credentialId: string) => void;
  log?: (line: string) => void;
}

export function listenSecrets(o: SocketOptions): { stop(): void } {
  return listenLines({ path: o.path, handle: secretsHandle(o), name: "secrets", log: o.log });
}

/** What the secrets socket does with one request line: the Unix socket's, and the loopback listener's behind its handshake. */
export function secretsHandle(o: SocketOptions): LineSocketOptions["handle"] {
  const peerFor = o.peer ?? peerOf;
  const handle = async (line: string, cancelOn: (fn: () => void) => void, notify: (line: unknown) => void): Promise<unknown> => {
    let m: any;
    try {
      m = JSON.parse(line);
    } catch {
      return { ok: false, error: "Send one JSON object per line." };
    }
    if (m?.op === "pair") return { ok: true, ...o.keys.newCode() };
    if (m?.op === "pair-browser") {
      const base = await o.baseUrl?.().catch(() => null);
      return { ok: true, ...o.keys.newCode(), ...(base ? { url: `${base}/secret/pair` } : {}) };
    }
    if (m?.op === "pending") {
      const waiting = o.broker.pending().filter((r) => r.kind === "input");
      const peers = o.linkPending?.() ?? [];
      // grove tui asks every few seconds: the address is looked up only when something is waiting.
      const base = waiting.length || peers.some((p) => p.requests.length) ? await o.baseUrl?.().catch(() => null) : null;
      const requests: unknown[] = waiting.map((r) => ({ id: r.id, name: r.name, label: r.label, worktree: r.worktree, agent: r.agent, expires: r.expires, ...(base ? { url: `${base}/secret/${r.id}` } : {}) }));
      // A linked peer's request can be answered here, but only when this bridge knows its own address (the passkey is bound to it).
      if (base) for (const p of peers) for (const r of p.requests) requests.push({ id: r.id, name: r.name, label: r.label, worktree: r.worktree, agent: r.agent, expires: r.expires, machine: r.machine, linked: true, url: `${base}/secret/link/${p.key}/${r.id}` });
      return { ok: true, requests };
    }
    if (m?.op === "passkeys") return { ok: true, passkeys: [...o.keys.passkeyList(), ...(o.linkedPasskeys?.() ?? [])] };
    if (m?.op === "passkey-remove") {
      if (await o.removeLinked?.(m.id)) {
        o.broker.record({ event: "unpaired", device: m.id, note: "linked passkey" });
        return { ok: true };
      }
      const credentialId = o.keys.get(m.id)?.credentialId;
      if (!(await o.keys.removePasskey(m.id))) return { ok: false, error: "No passkey has that id." };
      o.broker.record({ event: "unpaired", device: m.id, note: "passkey" });
      if (credentialId) o.passkeyRemoved?.(credentialId);
      return { ok: true };
    }
    const extra = typeof m?.op === "string" && o.ops && Object.hasOwn(o.ops, m.op) ? o.ops[m.op] : undefined;
    if (m?.op !== "read" && m?.op !== "ask" && m?.op !== "approve" && !extra) return { ok: false, error: 'op is "ask", "read", "approve", "pair", "pair-browser", "pending", "passkeys" or "passkey-remove".' };
    const peer = peerFor(m.pid, m.cwd);
    if (!peer) return { ok: false, error: "That pid isn't a process of this user." };
    // The asker may go away while its place is looked up: note it now, and ask nothing of the phone for a process that has gone.
    let gone = false;
    cancelOn(() => (gone = true));
    const where = await o.locate(peer);
    if (gone) return { ok: false, error: "The asker went away." };
    if (extra) return await extra(m, { worktree: where.worktree, agent: where.agent, command: peer.command, reason: "" }, cancelOn);
    if (m.op === "approve") {
      const text = (v: unknown, n: number) => (typeof v === "string" ? v.slice(0, n) : "");
      const phoneOnly = m.phoneOnly === true;
      const r = o.broker.approve({ what: text(m.what, 4000), detail: text(m.detail, 4000), reason: text(m.reason, 300), timeoutMs: typeof m.timeoutMs === "number" ? m.timeoutMs : undefined, ...(phoneOnly ? { phoneOnly: true } : {}), worktree: where.worktree, agent: where.agent, command: peer.command });
      cancelOn(r.cancel);
      if (m.link === true && !phoneOnly && r.id) {
        const base = await o.baseUrl?.().catch(() => null);
        notify({ pending: true, id: r.id, ...(base ? { url: `${base}/secret/${r.id}` } : {}) });
      }
      return await r.done;
    }
    if (m.op === "ask") {
      const text = (v: unknown, n: number) => (typeof v === "string" ? v.slice(0, n) : "");
      const r = o.broker.ask({ name: m.name, label: text(m.label, 60), reason: text(m.reason, 300), pubkey: m.pubkey, pubkey2: m.pubkey2, want: m.want, worktree: where.worktree, agent: where.agent, command: peer.command });
      cancelOn(r.cancel);
      if (m.link === true && r.id) {
        const base = await o.baseUrl?.().catch(() => null);
        notify({ pending: true, id: r.id, ...(base ? { url: `${base}/secret/${r.id}` } : {}) });
      }
      return await r.done;
    }
    const r = o.broker.request({ ref: m.ref, reason: typeof m.reason === "string" ? m.reason : "", worktree: where.worktree, agent: where.agent, command: peer.command });
    cancelOn(r.cancel);
    return await r.done;
  };
  return handle;
}
