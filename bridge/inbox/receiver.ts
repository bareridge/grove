// The inbox's receiving side: Taildrop's files, taken from `tailscale file get --wait --loop` into
// a folder of the bridge's own, one safe file at a time. No bridge messages here (index.ts has them).
//
// What a received file is: data from outside. Nothing in here opens it, runs it or hands it to an
// agent; it is named safely, made mode 0600 and listed. docs/bridge-protocol.md ("Inbox") is the contract.
import { chmod, link, lstat, mkdir, open, readdir, readFile, rename, rm, stat, statfs, unlink, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { sniff } from "../attachments";
import { safeName } from "../uploads";

export interface InboxConfig {
  /** The inbox folder (`GM_INBOX_DIR`). Tailscale writes into <dir>/.incoming. */
  dir: string;
  /** The tailscale command (`GM_INBOX_TAILSCALE`; tests give a fake). */
  tailscale: string;
  /** Bytes: one file, the whole folder, and the free space below which receiving pauses. */
  maxFile: number;
  maxTotal: number;
  minFree: number;
  /** Days a file is kept. */
  days: number;
  /** How often the incoming folder is looked at, and how long a file must be unchanged to count as arrived (ms). */
  pollMs: number;
  settleMs: number;
  /** How long to wait before looking again after a pause, a failure or another bridge having the inbox (ms). */
  retryMs: number;
}

const MB = 1024 * 1024;

export function inboxConfigFromEnv(env: Record<string, string | undefined> = process.env): InboxConfig {
  const num = (v: string | undefined, def: number, min = 0) => {
    const n = Number(v);
    return Number.isFinite(n) && v?.trim() ? Math.max(min, n) : def;
  };
  return {
    dir: env.GM_INBOX_DIR?.trim() || join(env.HOME || homedir(), ".grove", "inbox"),
    tailscale: env.GM_INBOX_TAILSCALE?.trim() || "tailscale",
    maxFile: Math.floor(num(env.GM_INBOX_MAX_FILE_MB, 100, 1) * MB),
    maxTotal: Math.floor(num(env.GM_INBOX_MAX_MB, 1000, 1) * MB),
    minFree: Math.floor(num(env.GM_INBOX_MIN_FREE_MB, 500) * MB),
    days: num(env.GM_INBOX_DAYS, 14, 1),
    pollMs: 1000,
    settleMs: 2000,
    retryMs: 60_000,
  };
}

export type InboxState = "receiving" | "other-bridge" | "low-disk" | "error";

export interface InboxFile {
  file: string;
  name: string;
  bytes: number;
  type: string;
  image: boolean;
  at: number;
}

/** A file's name in the folder: only these characters, never a leading dot: what a client may name. */
export const FILE_NAME = /^[A-Za-z0-9_-][A-Za-z0-9._-]*$/;
const STAMP = /^\d{14}-[0-9a-f]{4}-/;

/** The name a received file is kept under: a time, 4 random characters, and the sent name made safe. */
export function inboxName(raw: string, now = new Date(), rand: () => string = () => crypto.randomUUID().slice(0, 4)) {
  const at = now.toISOString().replace(/[-:T]/g, "").slice(0, 14);
  return `${at}-${rand()}-${safeName(raw)}`;
}

const alive = (pid: number) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch (e: any) {
    return e?.code === "EPERM"; // exists, not ours to signal
  }
};

export class Receiver {
  state: InboxState = "receiving";
  reason = "";
  onChange: () => void = () => {};
  /** Told of a file taken or turned away: (title, body, tag). */
  say: (title: string, body: string, tag: string) => void = () => {};
  log: (line: string) => void = () => {};

  private child: ReturnType<typeof Bun.spawn> | null = null;
  private poll: ReturnType<typeof setInterval> | null = null;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private clean: ReturnType<typeof setInterval> | null = null;
  private stopped = true;
  private locked = false;
  private seen = new Map<string, string>();
  private types = new Map<string, { type: string; image: boolean }>();
  private scanning = false;
  private backoff = 5000;
  /** Names this receiver in .lock, beside the pid: two bridges are two processes, but a test makes two in one. */
  private token = crypto.randomUUID();

  constructor(readonly cfg: InboxConfig) {}

  get incoming() {
    return join(this.cfg.dir, ".incoming");
  }
  private get lockPath() {
    return join(this.cfg.dir, ".lock");
  }

  async start() {
    this.stopped = false;
    if (process.platform === "win32" && this.cfg.tailscale === "tailscale") {
      return this.set("error", "The inbox can't run from Windows's Tailscale command line yet: use grove send, and the Android app's share sheet to a machine that can.");
    }
    await mkdir(this.cfg.dir, { recursive: true, mode: 0o700 });
    await this.begin();
    this.clean = setInterval(() => void this.cleanup().catch(() => {}), 3_600_000);
    void this.cleanup().catch(() => {});
  }

  stop() {
    this.stopped = true;
    for (const t of [this.poll, this.clean]) if (t) clearInterval(t);
    if (this.retry) clearTimeout(this.retry);
    this.poll = this.clean = this.retry = null;
    this.child?.kill();
    this.child = null;
    // Turned off: Taildrop's inbox is whoever's again. The lock goes; the files already here stay.
    if (this.locked) void unlink(this.lockPath).catch(() => {});
    this.locked = false;
  }

  private set(state: InboxState, reason = "") {
    if (this.state === state && this.reason === reason) return;
    this.state = state;
    this.reason = reason;
    this.onChange();
  }

  private later(ms: number) {
    if (this.stopped) return;
    if (this.retry) clearTimeout(this.retry);
    this.retry = setTimeout(() => void this.begin(), ms);
  }

  /** Takes the inbox (one bridge per machine), then starts receiving. */
  private async begin() {
    if (this.stopped) return;
    if (!(await this.lock())) {
      this.set("other-bridge", "Another bridge on this machine has the inbox.");
      return this.later(this.cfg.retryMs);
    }
    const free = await this.free();
    if (free !== null && free < this.cfg.minFree) {
      this.set("low-disk", `Under ${Math.ceil(this.cfg.minFree / MB)} MB free: files wait in Tailscale's own inbox until there is room.`);
      return this.later(this.cfg.retryMs);
    }
    await this.setAside();
    await mkdir(this.incoming, { recursive: true, mode: 0o700 });
    this.spawn();
    this.poll ??= setInterval(() => void this.scan().catch((e) => this.log(`inbox: ${e?.message ?? e}`)), this.cfg.pollMs);
  }

  /** One bridge receives: .lock names its process. Best effort between two starting at once (each checks it won). */
  private async lock(): Promise<boolean> {
    if (this.locked) return true;
    const mine = JSON.stringify({ pid: process.pid, token: this.token, at: Date.now() });
    for (let tries = 0; tries < 2; tries++) {
      try {
        await writeFile(this.lockPath, mine, { flag: "wx", mode: 0o600 });
        await new Promise((r) => setTimeout(r, 50));
        const now = JSON.parse(await readFile(this.lockPath, "utf8").catch(() => "{}"));
        if (now.token !== this.token) return false;
        return (this.locked = true);
      } catch (e: any) {
        if (e?.code !== "EEXIST") throw e;
        const held = JSON.parse(await readFile(this.lockPath, "utf8").catch(() => "{}"));
        if (held.token === this.token) return (this.locked = true);
        if (typeof held.pid === "number" && alive(held.pid)) return false;
        await unlink(this.lockPath).catch(() => {}); // its process is gone
      }
    }
    return false;
  }

  /**
   * What an earlier run left in .incoming is not trusted: a copy cut short by a stop looks like a finished one.
   * It is set aside in .unverified (never listed, never deleted by hand of the bridge before its days are up);
   * the original is still in Tailscale's inbox until a copy is complete, so it is fetched again.
   */
  private async setAside() {
    const left = await readdir(this.incoming).catch(() => [] as string[]);
    if (!left.length) return;
    const to = join(this.cfg.dir, ".unverified");
    await mkdir(to, { recursive: true, mode: 0o700 });
    for (const n of left) await rename(join(this.incoming, n), join(to, `${Date.now()}-${n}`)).catch(() => {});
    this.seen.clear();
  }

  private spawn() {
    if (this.stopped || this.child) return;
    let child: ReturnType<typeof Bun.spawn>;
    try {
      child = Bun.spawn([this.cfg.tailscale, "file", "get", "--wait", "--loop", "--conflict=rename", this.incoming], { stdout: "ignore", stderr: "pipe", stdin: "ignore" });
    } catch (e: any) {
      this.set("error", "Tailscale's command line isn't here (no `tailscale` command), so the inbox can't receive.");
      return this.later(this.cfg.retryMs);
    }
    this.child = child;
    this.set("receiving");
    void (async () => {
      const err = await new Response(child.stderr as ReadableStream).text().catch(() => "");
      await child.exited;
      if (this.child !== child) return; // stopped, or replaced
      this.child = null;
      if (this.stopped) return;
      const low = err.toLowerCase();
      if (low.includes("no space") || low.includes("disk quota")) this.set("low-disk", "The disk is full: files wait in Tailscale's own inbox until there is room.");
      else if (low.includes("access denied") || low.includes("operator")) this.set("error", "This user is not the Tailscale operator: once, as root, `tailscale set --operator=$USER`.");
      else if (low.includes("not running") || low.includes("logged out") || low.includes("stopped")) this.set("error", "Tailscale isn't running or is logged out.");
      else this.set("error", `Tailscale's file receiving stopped: ${err.trim().split("\n").pop()?.slice(0, 160) || "no reason given"}.`);
      const wait = this.state === "low-disk" ? this.cfg.retryMs : this.backoff;
      this.backoff = Math.min(this.backoff * 2, 60_000);
      this.later(wait);
    })();
  }

  private async free(): Promise<number | null> {
    try {
      const s = await statfs(this.cfg.dir);
      return Number(s.bavail) * Number(s.bsize);
    } catch {
      return null;
    }
  }

  /** One look at .incoming: a file unchanged since the last look, and not touched for settleMs, has arrived. */
  async scan() {
    if (this.scanning || this.stopped) return;
    this.scanning = true;
    try {
      const free = await this.free();
      if (free !== null && free < this.cfg.minFree && this.child) {
        this.child.kill(); // the exit handler would call it a failure
        this.child = null;
        this.set("low-disk", `Under ${Math.ceil(this.cfg.minFree / MB)} MB free: files wait in Tailscale's own inbox until there is room.`);
        this.later(this.cfg.retryMs);
      }
      const names = await readdir(this.incoming).catch(() => [] as string[]);
      const now = Date.now();
      let taken = false;
      for (const n of names) {
        const path = join(this.incoming, n);
        const st = await lstat(path).catch(() => null);
        if (!st) continue;
        if (!st.isFile()) {
          await rm(path, { recursive: true, force: true }).catch(() => {}); // a link, folder or device is not a file to take
          continue;
        }
        const key = `${st.size}:${st.mtimeMs}`;
        const same = this.seen.get(n) === key;
        this.seen.set(n, key);
        // A time more than a second ahead (clock skew) says nothing about being written: only an unchanged file counts.
        const age = now - st.mtimeMs;
        if (!same || (this.cfg.settleMs > 0 && age > -1000 && age < this.cfg.settleMs)) continue;
        this.seen.delete(n);
        if (await this.take(n, path, st.size)) taken = true;
      }
      for (const n of [...this.seen.keys()]) if (!names.includes(n)) this.seen.delete(n);
      if (taken) this.onChange();
    } finally {
      this.scanning = false;
    }
  }

  private async take(sent: string, path: string, size: number): Promise<boolean> {
    const shown = safeName(sent);
    const turn = async (why: string) => {
      await rm(path, { force: true }).catch(() => {});
      this.say(`File not kept: ${shown}`, why, `inbox:${shown}`);
      return false;
    };
    if (size > this.cfg.maxFile) return turn(`It is over the ${Math.round(this.cfg.maxFile / MB)} MB limit for one file; the sender still has it.`);
    const used = (await this.list()).reduce((n, f) => n + f.bytes, 0);
    if (used + size > this.cfg.maxTotal) return turn(`The inbox is full (${Math.round(this.cfg.maxTotal / MB)} MB); delete some files and send it again.`);
    const final = inboxName(sent);
    try {
      // link, then unlink: it fails rather than replace a file that is already there.
      await link(path, join(this.cfg.dir, final));
    } catch (e: any) {
      if (e?.code === "ENOSPC" || e?.code === "EDQUOT") {
        this.set("low-disk", "The disk is full: files wait until there is room.");
        return false; // left in .incoming for the next look
      }
      this.log(`inbox: couldn't keep ${shown}: ${e?.message ?? e}`);
      return false;
    }
    await unlink(path).catch(() => {});
    await chmod(join(this.cfg.dir, final), 0o600).catch(() => {}); // never executable
    this.say(`File received: ${shown}`, human(size), `inbox:${final}`);
    return true;
  }

  /** The files kept, newest first. */
  async list(): Promise<InboxFile[]> {
    const names = await readdir(this.cfg.dir).catch(() => [] as string[]);
    const out: InboxFile[] = [];
    for (const file of names) {
      if (file.startsWith(".") || !FILE_NAME.test(file)) continue;
      const st = await lstat(join(this.cfg.dir, file)).catch(() => null);
      if (!st?.isFile()) continue;
      let kind = this.types.get(file);
      if (!kind) {
        kind = await this.kindOf(join(this.cfg.dir, file), st.size);
        this.types.set(file, kind);
      }
      out.push({ file, name: file.replace(STAMP, ""), bytes: st.size, type: kind.type, image: kind.image, at: Math.floor(st.mtimeMs) });
    }
    return out.sort((a, b) => b.at - a.at || (a.file < b.file ? 1 : -1));
  }

  /** What a file's first bytes say it is (never its name). Reads at most 8 KB, and only to say so in a list. */
  private async kindOf(path: string, size: number): Promise<{ type: string; image: boolean }> {
    try {
      const fh = await open(path, "r");
      try {
        const buf = new Uint8Array(Math.min(size, 8192));
        const { bytesRead } = await fh.read(buf, 0, buf.length, 0);
        const head = buf.subarray(0, bytesRead);
        // A text file cut at 8 KB may end inside a character: when cut, judge it without its last 3 bytes.
        const s = sniff(size > head.length ? head.subarray(0, Math.max(0, head.length - 3)) : head);
        return typeof s === "string" ? { type: "application/octet-stream", image: false } : { type: s.type, image: s.image };
      } finally {
        await fh.close();
      }
    } catch {
      return { type: "application/octet-stream", image: false };
    }
  }

  /** A kept file's path, only for a name the folder could hold (never one that reaches outside it). */
  pathOf(file: unknown): string | null {
    return typeof file === "string" && FILE_NAME.test(file) && file.length <= 255 ? join(this.cfg.dir, file) : null;
  }

  async remove(file: string): Promise<boolean> {
    const p = this.pathOf(file);
    if (!p) return false;
    const st = await lstat(p).catch(() => null);
    if (st && st.isFile()) await rm(p, { force: true });
    this.types.delete(file);
    this.onChange();
    return true;
  }

  /** Deletes what is older than the days a file is kept (and what was set aside for as long). Only while the inbox is on. */
  async cleanup(now = Date.now()) {
    const limit = this.cfg.days * 86_400_000;
    let any = false;
    for (const f of await this.list()) {
      if (now - f.at > limit) {
        await rm(join(this.cfg.dir, f.file), { force: true }).catch(() => {});
        this.types.delete(f.file);
        any = true;
      }
    }
    const aside = join(this.cfg.dir, ".unverified");
    for (const n of await readdir(aside).catch(() => [] as string[])) {
      const st = await stat(join(aside, n)).catch(() => null);
      if (st && now - st.mtimeMs > limit) await rm(join(aside, n), { recursive: true, force: true }).catch(() => {});
    }
    if (any) this.onChange();
  }
}

export function human(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < MB) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * MB) return `${(n / MB).toFixed(1)} MB`;
  return `${(n / MB / 1024).toFixed(1)} GB`;
}
