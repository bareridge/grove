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
import type { BridgeHost } from "./extension";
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

export interface LocateOptions {
  /** Paths of the worktrees grove knows (its board's rows). Given, a worktree is named only when one holds the directory, else it is "". */
  worktrees?: string[];
}

const dirHolds = (base: string, dir: string) => {
  // Either separator: on Windows a path may come with "/" (herdr's, a message's own cwd).
  const b = base.replace(/[\\/]+$/, "");
  return dir === base || dir === b || dir.startsWith(b + "/") || dir.startsWith(b + sep);
};

/** The agent panes whose directory holds `cwd`: the deepest directory's, several when they share it. */
function holders(panes: PaneView[], cwd: string): PaneView[] {
  let best: PaneView[] = [];
  for (const p of panes) {
    if (!p.cwd || !p.agent || !dirHolds(p.cwd, cwd)) continue;
    if (!best.length || p.cwd.length > best[0].cwd!.length) best = [p];
    else if (p.cwd.length === best[0].cwd!.length) best.push(p);
  }
  return best;
}

function whereOf(pane: PaneView | undefined, cwd: string, o: LocateOptions): Where {
  const dir = pane?.cwd ?? cwd;
  let worktree = worktreeName(dir);
  if (o.worktrees) {
    const known = o.worktrees.filter((w) => dirHolds(w, dir)).sort((a, b) => b.length - a.length)[0];
    worktree = known ? worktreeName(known) : "";
  }
  return { worktree, agent: pane?.agent ?? "", pane };
}

/** The worktree and agent for a process's directory: the agent pane whose directory holds it (the deepest one; the first when several share it). */
export function locate(panes: PaneView[], cwd: string, o: LocateOptions = {}): Where {
  return whereOf(holders(panes, cwd)[0], cwd, o);
}

/** The parent of a process, from /proc/<pid>/stat; null when there is none to read. */
export function parentOf(pid: number): number | null {
  try {
    const stat = readFileSync(`/proc/${pid}/stat`, "utf8");
    // "pid (comm) S ppid ...": comm may hold spaces and parentheses, so read after the last ")".
    const ppid = Number(stat.slice(stat.lastIndexOf(")") + 2).split(" ")[1]);
    return Number.isInteger(ppid) && ppid > 0 ? ppid : null;
  } catch {
    return null;
  }
}

/** The process and its ancestors, nearest first. */
export function ancestry(pid: number, parent: (pid: number) => number | null = parentOf): number[] {
  const out: number[] = [];
  for (let p: number | null = pid; p && !out.includes(p) && out.length < 64; p = parent(p)) out.push(p);
  return out;
}

export interface LocateAskerOptions extends LocateOptions {
  /** The pids of a pane's own processes (its shell and what runs in front): herdr's `pane.process_info`. */
  panePids?: (pane: PaneView) => Promise<number[]>;
  /** Tests give their own view of /proc. */
  parent?: (pid: number) => number | null;
}

/**
 * `locate` for a process: when several agent panes share its directory (a claude and two agy at the dev
 * root), the one whose process is an ancestor of the asker. Without /proc, or the pane's pids, the first
 * pane, as `locate` does.
 */
export async function locateAsker(panes: PaneView[], peer: { pid: number; cwd: string }, o: LocateAskerOptions = {}): Promise<Where> {
  const tied = holders(panes, peer.cwd);
  let pick = tied[0];
  if (tied.length > 1 && o.panePids) {
    const chain = new Set(ancestry(peer.pid, o.parent));
    if (chain.size > 1) {
      for (const p of tied) {
        const pids = await o.panePids(p).catch(() => [] as number[]);
        if (pids.some((x) => chain.has(x))) {
          pick = p;
          break;
        }
      }
    }
  }
  return whereOf(pick, peer.cwd, o);
}

/** Where an asking process is, as the host sees it: its panes, the worktrees on grove's board and herdr's pane pids. */
export function locateOnHost(host: BridgeHost, peer: { pid: number; cwd: string }): Promise<Where> {
  // Until a board is read nothing says which folders are worktrees, so a worktree is named from the path as before.
  return locateAsker(host.herdrs.view.panes, peer, {
    worktrees: host.groves.worktreePaths() ?? undefined,
    panePids: (p) => host.herdrs.panePids(p.pane_id),
  });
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
  /** What a socket still has to write, in order: Bun's `write` takes only what the kernel will, and says how much. */
  type Out = { buf: string; cancel?: () => void; out: Buffer[]; endAfter: boolean };
  const flush = (s: { write(b: Buffer): number; end(): void; data: Out }) => {
    const d = s.data;
    while (d.out.length) {
      const head = d.out[0];
      const n = s.write(head);
      if (n < head.length) {
        d.out[0] = head.subarray(Math.max(n, 0)); // the rest goes on in `drain`
        return;
      }
      d.out.shift();
    }
    if (d.endAfter) s.end();
  };
  const send = (s: Parameters<typeof flush>[0], line: string, end = false) => {
    s.data.out.push(Buffer.from(line));
    if (end) s.data.endAfter = true;
    flush(s);
  };
  const server = Bun.listen<Out>({
    unix: o.path,
    socket: {
      open(s) {
        s.data = { buf: "", out: [], endAfter: false };
      },
      data(s, chunk) {
        s.data.buf += chunk.toString();
        if (s.data.buf.length > max) {
          return void send(s, JSON.stringify({ ok: false, error: "That line is too long." }) + "\n", true);
        }
        const nl = s.data.buf.indexOf("\n");
        if (nl < 0) return;
        const line = s.data.buf.slice(0, nl);
        s.data.buf = "";
        void o
          .handle(line, (fn) => (s.data.cancel = fn), (m) => void send(s, JSON.stringify(m) + "\n"))
          .catch((e: any) => ({ ok: false, error: String(e?.message ?? e) }))
          .then((out) => {
            send(s, JSON.stringify(out) + "\n", true);
          });
      },
      drain(s) {
        flush(s);
      },
      close(s) {
        s.data?.cancel?.(); // the asker went away: drop its request
        if (s.data) s.data.out = [];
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
