// The local request API: a Unix socket an agent's process asks on. One JSON line in, one
// JSON line out, the answer held until the phone has answered (or the request lapses).
//
//   -> {"op":"read","ref":"op://Grove/item/field","reason":"why","pid":1234,"cwd":"/path"}
//   <- {"ok":true,"value":"..."}  or  {"ok":false,"error":"..."}
//   -> {"op":"ask","name":"TOKEN","label":"API token","reason":"why","pid":1234,"cwd":"/path","pubkey":"<X25519, base64>"}
//   <- {"ok":true,"ciphertext":"<base64>","fingerprint":"A1B2-C3D4-E5F6-0789","device":"pixel","request":"<id>","nonce":"<nonce>"}  (only the asker can open it)
//   -> {"op":"pair"}   <- {"ok":true,"code":"12345678","expires":<ms>}   (a code for a phone's secrets.register)
//
// Who may ask: the socket is in a folder only this user can open and is itself 0600, so only
// processes of this user reach it. `pid` is checked against /proc: it must be this user's, and
// its working directory and command line are read from there, not taken from the message
// (bridge/peer.ts, shared with the agent-message socket).
import { listenLines, peerOf, type Where } from "../peer";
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
  log?: (line: string) => void;
}

export function listenSecrets(o: SocketOptions): { stop(): void } {
  const peerFor = o.peer ?? peerOf;
  const handle = async (line: string, cancelOn: (fn: () => void) => void): Promise<unknown> => {
    let m: any;
    try {
      m = JSON.parse(line);
    } catch {
      return { ok: false, error: "Send one JSON object per line." };
    }
    if (m?.op === "pair") return { ok: true, ...o.keys.newCode() };
    const extra = typeof m?.op === "string" && o.ops && Object.hasOwn(o.ops, m.op) ? o.ops[m.op] : undefined;
    if (m?.op !== "read" && m?.op !== "ask" && !extra) return { ok: false, error: 'op is "ask", "read" or "pair".' };
    const peer = peerFor(m.pid, m.cwd);
    if (!peer) return { ok: false, error: "That pid isn't a process of this user." };
    // The asker may go away while its place is looked up: note it now, and ask nothing of the phone for a process that has gone.
    let gone = false;
    cancelOn(() => (gone = true));
    const where = await o.locate(peer);
    if (gone) return { ok: false, error: "The asker went away." };
    if (extra) return await extra(m, { worktree: where.worktree, agent: where.agent, command: peer.command, reason: "" }, cancelOn);
    if (m.op === "ask") {
      const text = (v: unknown, n: number) => (typeof v === "string" ? v.slice(0, n) : "");
      const r = o.broker.ask({ name: m.name, label: text(m.label, 60), reason: text(m.reason, 300), pubkey: m.pubkey, worktree: where.worktree, agent: where.agent, command: peer.command });
      cancelOn(r.cancel);
      return await r.done;
    }
    const r = o.broker.request({ ref: m.ref, reason: typeof m.reason === "string" ? m.reason : "", worktree: where.worktree, agent: where.agent, command: peer.command });
    cancelOn(r.cancel);
    return await r.done;
  };
  return listenLines({ path: o.path, handle, name: "secrets", log: o.log });
}
