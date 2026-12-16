// Who is asking on a local socket, and where: shared by the extensions that take requests
// from this machine's processes (secrets/, mobile/'s agent messages). Nothing here is an
// extension; the core doesn't use it.
//
// A local socket is in a folder only this user can open and is itself 0600, so only
// processes of this user reach it. A message names its process (`pid`), which is checked
// against /proc: it must be this user's, and its working directory and command line are
// read from there, not taken from the message.
import { chmodSync, existsSync, mkdirSync, readFileSync, readlinkSync, unlinkSync } from "node:fs";
import { dirname, sep } from "node:path";
import type { PaneView } from "./state";

export interface Peer {
  pid: number;
  cwd: string;
  command: string;
}

/** What /proc says of a process of this user; null when it isn't one (or there is no /proc). */
export function peerOf(pid: unknown, claimedCwd: unknown): Peer | null {
  if (!Number.isInteger(pid) || (pid as number) <= 0) return null;
  const p = pid as number;
  const uid = typeof process.getuid === "function" ? process.getuid() : undefined;
  try {
    const status = readFileSync(`/proc/${p}/status`, "utf8");
    const owner = /^Uid:\s+(\d+)/m.exec(status)?.[1];
    if (uid !== undefined && owner !== String(uid)) return null;
    const cwd = readlinkSync(`/proc/${p}/cwd`);
    const command = readFileSync(`/proc/${p}/cmdline`, "utf8").split("\0").filter(Boolean).join(" ");
    return { pid: p, cwd, command };
  } catch {
    // No /proc (not Linux), or the process is gone: the message's own cwd is all there is.
    if (process.platform === "linux") return null;
    return typeof claimedCwd === "string" ? { pid: p, cwd: claimedCwd, command: "" } : null;
  }
}

/** "repo/folder": the last two parts of a path, which names a worktree (`<dev>/<repo>/<folder>`). */
export const worktreeName = (path: string) => path.split(/[\\/]/).filter(Boolean).slice(-2).join("/");

export interface Where {
  worktree: string;
  agent: string;
  /** The agent pane whose directory holds the process, when there is one. */
  pane?: PaneView;
}

/** The worktree and agent for a process's directory: the agent pane whose directory holds it (the deepest one). */
export function locate(panes: PaneView[], cwd: string): Where {
  // Either separator: on Windows a path may come with "/" (herdr's, a message's own cwd).
  const inside = (base: string) => {
    const b = base.replace(/[\\/]+$/, "");
    return cwd === base || cwd === b || cwd.startsWith(b + "/") || cwd.startsWith(b + sep);
  };
  let best: PaneView | null = null;
  for (const p of panes) if (p.cwd && p.agent && inside(p.cwd) && (!best || p.cwd.length > best.cwd!.length)) best = p;
  return { worktree: worktreeName(best?.cwd ?? cwd), agent: best?.agent ?? "", pane: best ?? undefined };
}

export interface LineSocketOptions {
  path: string;
  /** One request line to its answer. `cancelOn` is called with what to do if the asker goes away first. */
  handle: (line: string, cancelOn: (fn: () => void) => void, notify: (line: unknown) => void) => Promise<unknown>;
  /** What the log calls it ("secrets", "notify"). */
  name: string;
  log?: (line: string) => void;
  maxLine?: number;
}

/**
 * A Unix socket that takes one JSON line and answers one, then closes: in a 0700 folder,
 * itself 0600. On Windows (Unix sockets, no mode bits) the folder under the user's
 * profile is the guard.
 */
export function listenLines(o: LineSocketOptions): { stop(): void } {
  const max = o.maxLine ?? 8192;
  mkdirSync(dirname(o.path), { recursive: true, mode: 0o700 });
  chmodSync(dirname(o.path), 0o700);
  if (existsSync(o.path)) unlinkSync(o.path);
  const server = Bun.listen<{ buf: string; cancel?: () => void }>({
    unix: o.path,
    socket: {
      open(s) {
        s.data = { buf: "" };
      },
      data(s, chunk) {
        s.data.buf += chunk.toString();
        if (s.data.buf.length > max) {
          s.write(JSON.stringify({ ok: false, error: "That line is too long." }) + "\n");
          return void s.end();
        }
        const nl = s.data.buf.indexOf("\n");
        if (nl < 0) return;
        const line = s.data.buf.slice(0, nl);
        s.data.buf = "";
        void o
          .handle(line, (fn) => (s.data.cancel = fn), (m) => void s.write(JSON.stringify(m) + "\n"))
          .catch((e: any) => ({ ok: false, error: String(e?.message ?? e) }))
          .then((out) => {
            s.write(JSON.stringify(out) + "\n");
            s.end();
          });
      },
      close(s) {
        s.data?.cancel?.(); // the asker went away: drop its request
      },
      error(_s, e) {
        o.log?.(`${o.name}: socket error: ${e.message}`);
      },
    },
  });
  try {
    chmodSync(o.path, 0o600);
  } catch {}
  return {
    stop() {
      server.stop(true);
      try {
        unlinkSync(o.path);
      } catch {}
    },
  };
}
