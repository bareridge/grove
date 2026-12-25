// The inbox extension: files shared to this machine with Taildrop, received into a folder of the
// bridge's own (receiver.ts), listed to the phones, and copied into a worktree as an attachment
// only when the user picks one. Off unless GM_INBOX=1. Messages: docs/bridge-protocol.md ("Inbox").
import { readFile, stat } from "node:fs/promises";
import { MAX_ATTACHMENT, saveAttachment, writeLocal, writeWsl } from "../attachments";
import type { BridgeExtension, Conn, ExtensionFactory } from "../extension";
import { inboxConfigFromEnv, Receiver, type InboxConfig } from "./receiver";

export { inboxConfigFromEnv, type InboxConfig };

/** What a phone's push needs to know of a received file: the shape of a mobile `Notice` (an agent message). */
export interface InboxNotice {
  id: string;
  kind: "agent";
  what: string;
  grove: string;
  groveName: string;
  title: string;
  body: string;
  tag: string;
  at: number;
  priority: "default";
  machine?: string;
}

export interface InboxExtensionConfig extends InboxConfig {
  /** How a notice reaches paired devices: the mobile extension's notifier, given by main.ts. */
  notify?: (n: InboxNotice) => void;
}

const NOT_FOUND = "No such file in the inbox.";

export function inbox(cfg: InboxExtensionConfig): ExtensionFactory {
  return (host): BridgeExtension => {
    const rx = new Receiver(cfg);
    const watchers = new Set<Conn>();
    rx.log = host.log;
    rx.say = (title, body, tag) =>
      cfg.notify?.({ id: `${tag}:${Date.now()}`, kind: "agent", what: "file received", grove: "", groveName: "", title, body, tag, at: Date.now(), priority: "default", machine: host.name });

    const view = async (id?: unknown) => {
      const files = await rx.list();
      return {
        t: "inbox",
        ...(id !== undefined ? { id } : {}),
        state: rx.state,
        ...(rx.state !== "receiving" && rx.reason ? { reason: rx.reason } : {}),
        files,
        bytes: files.reduce((n, f) => n + f.bytes, 0),
        limit: cfg.maxTotal,
        maxFile: cfg.maxFile,
      };
    };
    let pending: ReturnType<typeof setTimeout> | null = null;
    rx.onChange = () => {
      if (!watchers.size || pending) return;
      pending = setTimeout(async () => {
        pending = null;
        const msg = await view();
        for (const c of watchers) c.send(msg);
      }, 100);
    };
    const fail = (conn: Conn, m: any, message: string) => conn.send({ t: "error", id: m.id, message });

    return {
      name: "inbox",
      messages: {
        "inbox.watch": async (conn, m) => {
          watchers.add(conn);
          conn.send(await view(m.id));
        },
        "inbox.unwatch": (conn, m) => {
          watchers.delete(conn);
          conn.send({ t: "ok", id: m.id });
        },
        "inbox.remove": async (conn, m) => {
          if (!(await rx.remove(m.file))) return fail(conn, m, NOT_FOUND);
          conn.send({ t: "ok", id: m.id });
        },
        // The user's choice of worktree: the only way a received file reaches an agent.
        "inbox.assign": async (conn, m) => {
          const path = rx.pathOf(m.file);
          const st = path ? await stat(path).catch(() => null) : null;
          if (!path || !st?.isFile()) return fail(conn, m, NOT_FOUND);
          if (st.size > MAX_ATTACHMENT) return fail(conn, m, `That file is over ${MAX_ATTACHMENT / 1024 / 1024} MB.`);
          const wt = await host.groves.worktree({ grove: m.grove, repo: m.repo, folder: m.folder });
          if (typeof wt === "string") return fail(conn, m, wt);
          const data = (await readFile(path)).toString("base64");
          const name = String(m.file).replace(/^\d{14}-[0-9a-f]{4}-/, "");
          const wsl = wt.spec.wsl !== null;
          let saved;
          try {
            saved = await saveAttachment({ worktree: wt.path, wsl, write: wsl ? writeWsl(wt.spec.wsl!) : writeLocal, name, data });
          } catch (e: any) {
            return fail(conn, m, e?.message ?? "That file can't be attached."); // its type, size or the worktree's folder
          }
          conn.send({ t: "inbox.assigned", id: m.id, file: m.file, grove: wt.spec.id, repo: wt.repo, folder: wt.folder, ...saved });
        },
      },
      // Never keeps the bridge from starting: a failure is the inbox's `state`, and it is tried again.
      start: () => rx.start().catch((e) => host.log(`inbox: ${e?.message ?? e}`)),
      stop: () => rx.stop(),
      close: (conn) => void watchers.delete(conn),
    };
  };
}
