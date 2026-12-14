// Which TCP ports a worktree's processes listen on, read from Linux's /proc: the listening
// sockets in /proc/net/tcp and tcp6, and the processes whose working directory is the
// worktree (or inside it) holding them. This is a fact about the machine, not a grove rule:
// which worktrees exist, and where, is grove's board; this only says what runs in one.
import { readdir, readFile, readlink } from "node:fs/promises";
import { basename, join } from "node:path";

/** A port one of the worktree's processes listens on. */
export interface PreviewPort {
  port: number;
  /** The address it is bound to, as the kernel says it: `127.0.0.1`, `0.0.0.0`, `::1`, `::`. */
  address: string;
  /** The process that holds it (the lowest pid, when several share it). */
  pid: number;
  /** What it is: the process's name, and its script's file name (`node vite`). Never its arguments. */
  command: string;
}

interface Listener {
  port: number;
  address: string;
  inode: string;
}

const hex4 = (h: string) => [6, 4, 2, 0].map((i) => parseInt(h.slice(i, i + 2), 16));

/** An IPv6 address from /proc's 32 hex digits: four 32-bit words, each in host (little-endian) order. */
function v6(h: string): string {
  const bytes = [0, 8, 16, 24].flatMap((i) => hex4(h.slice(i, i + 8)));
  if (bytes.every((b) => b === 0)) return "::";
  if (bytes.slice(0, 15).every((b) => b === 0) && bytes[15] === 1) return "::1";
  if (bytes.slice(0, 10).every((b) => b === 0) && bytes[10] === 255 && bytes[11] === 255) return `::ffff:${bytes.slice(12).join(".")}`;
  const groups: string[] = [];
  for (let i = 0; i < 16; i += 2) groups.push(((bytes[i] << 8) | bytes[i + 1]).toString(16));
  return groups.join(":");
}

/** The listening sockets in one /proc/net/tcp or tcp6 file. */
export function parseNetTcp(text: string): Listener[] {
  const out: Listener[] = [];
  for (const line of text.split("\n").slice(1)) {
    const f = line.trim().split(/\s+/);
    // sl local_address rem_address st tx:rx tr:when retrnsmt uid timeout inode
    if (f.length < 10 || f[3] !== "0A") continue; // 0A: LISTEN
    const [addr, port] = f[1].split(":");
    if (!addr || !port) continue;
    const address = addr.length === 8 ? hex4(addr).join(".") : addr.length === 32 ? v6(addr) : "";
    if (!address || f[9] === "0") continue;
    out.push({ port: parseInt(port, 16), address, inode: f[9] });
  }
  return out;
}

const norm = (p: string) => p.replace(/\/+$/, "");
const inside = (cwd: string, base: string) => {
  const c = norm(cwd), b = norm(base);
  return !!b && (c === b || c.startsWith(b + "/"));
};

/** What a process is, without its arguments (they can hold anything): `node vite`, `python3 manage.py`. */
async function commandOf(proc: string, pid: string): Promise<string> {
  const comm = (await readFile(join(proc, pid, "comm"), "utf8").catch(() => "")).trim();
  const argv = (await readFile(join(proc, pid, "cmdline"), "utf8").catch(() => "")).split("\0");
  const script = argv[1] && !argv[1].startsWith("-") ? basename(argv[1]) : "";
  return [comm, script && script !== comm ? script : ""].filter(Boolean).join(" ").slice(0, 80);
}

/**
 * The ports the processes in `worktree` listen on, by port and address. Only this user's
 * processes can be read; another user's are skipped. `proc` is /proc (tests give a copy).
 */
export async function listeningPorts(worktree: string, proc = "/proc"): Promise<PreviewPort[]> {
  const listeners = new Map<string, Listener>();
  for (const f of ["tcp", "tcp6"]) {
    const text = await readFile(join(proc, "net", f), "utf8").catch(() => "");
    for (const l of parseNetTcp(text)) listeners.set(l.inode, l);
  }
  if (!listeners.size) return [];
  const found = new Map<string, PreviewPort>();
  const pids = (await readdir(proc).catch(() => [] as string[])).filter((p) => /^\d+$/.test(p));
  for (const pid of pids) {
    const cwd = await readlink(join(proc, pid, "cwd")).catch(() => "");
    if (!cwd || !inside(cwd, worktree)) continue;
    const fds = await readdir(join(proc, pid, "fd")).catch(() => [] as string[]);
    for (const fd of fds) {
      const link = await readlink(join(proc, pid, "fd", fd)).catch(() => "");
      const inode = /^socket:\[(\d+)\]$/.exec(link)?.[1];
      const l = inode ? listeners.get(inode) : undefined;
      if (!l) continue;
      const key = `${l.address} ${l.port}`;
      const had = found.get(key);
      if (had && had.pid <= Number(pid)) continue;
      found.set(key, { port: l.port, address: l.address, pid: Number(pid), command: await commandOf(proc, pid) });
    }
  }
  return [...found.values()].sort((a, b) => a.port - b.port || a.address.localeCompare(b.address));
}

/** Where to connect for a port bound to `address`: a wildcard is reached on loopback. */
export function connectHost(address: string): string {
  if (address === "0.0.0.0") return "127.0.0.1";
  if (address === "::") return "[::1]";
  if (address.startsWith("::ffff:")) return address.slice(7);
  return address.includes(":") ? `[${address}]` : address;
}
