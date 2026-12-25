// Who is asking on a local socket, and where: shared by the extensions that take requests
// from this machine's processes (secrets/, mobile/'s agent messages). Nothing here is an
// extension; the core doesn't use it.
//
// A local socket is in a folder only this user can open and is itself 0600, so only
// processes of this user reach it. A message names its process (`pid`), which is checked
// against /proc: it must be this user's, and its working directory and command line are
// read from there, not taken from the message.
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, readFileSync, readlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { userInfo } from "node:os";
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
  mkdirSync(dirname(o.path), { recursive: true, mode: 0o700 });
  chmodSync(dirname(o.path), 0o700);
  if (existsSync(o.path)) unlinkSync(o.path);
  const server = serveLines(o, { unix: o.path });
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

/** The line server itself, on a Unix socket or a TCP address. */
function serveLines(o: Pick<LineSocketOptions, "handle" | "name" | "log" | "maxLine">, bind: { unix: string } | { hostname: string; port: number }): { stop(force?: boolean): void; port: number } {
  const max = o.maxLine ?? 8192;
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
  return Bun.listen<Out>({
    ...(bind as { unix: string }), // or the TCP address: Bun takes either, its types only one at a time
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
  }) as unknown as { stop(force?: boolean): void; port: number };
}

/** Where a socket's loopback twin writes its port and token. */
export const loopbackFile = (socketPath: string) => `${socketPath}.tcp`;

/**
 * Python on Windows has no Unix sockets, so there the bridge also listens on 127.0.0.1 (a port of its own, which
 * `tailscale serve` never forwards to). On elsewhere only when asked (GM_LOOPBACK=on); GM_LOOPBACK=off turns it off.
 */
export const loopbackWanted = (env: Record<string, string | undefined>, platform: string = process.platform) =>
  env.GM_LOOPBACK ? !/^(off|0|false|no)$/i.test(env.GM_LOOPBACK) : platform === "win32";

/** The file readable by this user alone. chmod does nothing on Windows: there the inherited ACL is cut and only this user is granted. */
export function restrictToUser(path: string) {
  if (process.platform !== "win32") return void chmodSync(path, 0o600);
  const who = `${process.env.USERDOMAIN ? process.env.USERDOMAIN + "\\" : ""}${userInfo().username}`;
  const r = Bun.spawnSync(["icacls", path, "/inheritance:r", "/grant:r", `${who}:(F)`]);
  if (r.exitCode !== 0) throw new Error(`icacls failed: ${String(r.stderr ?? "").trim() || String(r.stdout ?? "").trim()}`);
}

/**
 * The same one-line requests on 127.0.0.1, behind a handshake, for a client that can't open the Unix socket. The
 * port is any free one, written with a token to `file` (this user only). Anyone can connect to a loopback port, and
 * a stale file can point at a port something else took, so neither side takes the other's word:
 *   -> {"op":"hello","cn":"<client nonce>"}   <- {"ok":true,"sn":"<server nonce>","proof":HMAC(token,"server\ncn\nsn")}
 *   -> {"sn","req":"<the request line>","mac":HMAC(token,"client\nsn\nreq")}   <- the request's answer
 * The client checks `proof` before it sends a request; the token itself is never sent; a challenge works once, for 10 s.
 * A request may add `"sign":true`: every line answered is then `{"rep":"<the line as a string>","mac":HMAC(token,"reply\nsn\nrep")}`, so a
 * client that cannot afford a forged answer (an approval, a secret) checks it too. Without it the lines are as the Unix socket's.
 */
export function listenLoopback(o: Pick<LineSocketOptions, "handle" | "name" | "log" | "maxLine"> & { file: string; /** Tests make locking the file down fail. */ lock?: (path: string) => void }): { stop(): void } {
  const token = randomBytes(32).toString("hex");
  const mac = (...parts: string[]) => createHmac("sha256", token).update(parts.join("\n")).digest("hex");
  const same = (a: unknown, b: string) => typeof a === "string" && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));
  const open = new Map<string, number>();
  const refuse = (error: string) => ({ ok: false, error });
  const handle: LineSocketOptions["handle"] = async (text, cancelOn, notify) => {
    let m: any;
    try {
      m = JSON.parse(text);
    } catch {
      return refuse("Send one JSON object per line.");
    }
    const now = Date.now();
    for (const [k, t] of open) if (t < now) open.delete(k);
    if (m?.op === "hello") {
      if (typeof m.cn !== "string" || !/^[0-9a-f]{8,64}$/i.test(m.cn) || open.size >= 64) return refuse("Say hello with a hex nonce `cn`.");
      const sn = randomBytes(16).toString("hex");
      open.set(sn, now + 10_000);
      return { ok: true, sn, proof: mac("server", m.cn, sn) };
    }
    const sn = typeof m?.sn === "string" ? m.sn : "";
    const valid = open.delete(sn) && typeof m.req === "string" && same(m.mac, mac("client", sn, m.req));
    if (!valid) return refuse("Not authorized: start with hello, and sign the request with the token in the bridge's .tcp file.");
    if (m.sign !== true) return o.handle(m.req, cancelOn, notify);
    const signed = (x: unknown) => {
      const rep = JSON.stringify(x);
      return { rep, mac: mac("reply", sn, rep) };
    };
    return signed(await o.handle(m.req, cancelOn, (x) => notify(signed(x))));
  };
  mkdirSync(dirname(o.file), { recursive: true, mode: 0o700 });
  chmodSync(dirname(o.file), 0o700);
  const server = serveLines({ ...o, handle, maxLine: (o.maxLine ?? 8192) * 2 }, { hostname: "127.0.0.1", port: 0 });
  try {
    writeFileSync(o.file, "", { mode: 0o600 });
    (o.lock ?? restrictToUser)(o.file); // the token goes in only once nobody else can read the file; if that fails there is no listener at all
    writeFileSync(o.file, JSON.stringify({ port: server.port, token, pid: process.pid }));
  } catch (e) {
    server.stop(true);
    try {
      unlinkSync(o.file); // never leave a file that says "listening" for a listener that is not
    } catch {}
    throw e;
  }
  return {
    stop() {
      server.stop(true);
      try {
        unlinkSync(o.file);
      } catch {}
    },
  };
}
