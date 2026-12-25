// The inbox's receiving side: Taildrop's files, taken from `tailscale file get --wait` into a folder
// of the bridge's own, one safe file at a time. No bridge messages here (index.ts has them).
//
// How it receives: one *round* at a time, never `--loop` (which never exits and prints its errors to
// stdout every few seconds). A round waits for files, copies them into .incoming/ and exits 0 once
// every one is complete: only then are they taken. A round that fails or is stopped may have left a
// file cut short: it is kept, listed, and marked `incomplete`, and the user decides. Nothing is lost
// silently, and nothing here may stop the bridge from starting: every failure becomes `state: "error"`.
//
// What a received file is: data from outside. Nothing in here opens it, runs it or hands it to an
// agent; it is named safely, made mode 0600 and listed. docs/bridge-protocol.md ("Inbox") is the contract.
import { chmod, link, lstat, mkdir, open, readdir, readFile, rename, rm, statfs, unlink, writeFile } from "node:fs/promises";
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
  /** How often free space is looked at while a round runs (ms). */
  pollMs: number;
  /** How long a round must run before an error or low-disk state is replaced by `receiving` (no flipping). */
  steadyMs: number;
  /** How long to wait before looking again after a pause or another bridge having the inbox (ms). */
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
    pollMs: 2000,
    steadyMs: 2000,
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
  /** Set only when true: it was still arriving when receiving stopped, so it may be cut short. */
  incomplete?: boolean;
}

/** A file's name in the folder: only these characters, never a leading dot: what a client may name. */
export const FILE_NAME = /^[A-Za-z0-9_-][A-Za-z0-9._-]*$/;
const STAMP = /^\d{14}-[0-9a-f]{4}-/;

/** The name a received file is kept under: a time, 4 random characters, and the sent name made safe. */
export function inboxName(raw: string, now = new Date(), rand: () => string = () => crypto.randomUUID().slice(0, 4)) {
  const at = now.toISOString().replace(/[-:T]/g, "").slice(0, 14);
  return `${at}-${rand()}-${safeName(raw)}`;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** When the process with this pid started (Linux: /proc), so a pid reused after a reboot is not taken for the old holder. */
export async function startOf(pid: number): Promise<string | null> {
  try {
    const stat = await readFile(`/proc/${pid}/stat`, "utf8");
    // Fields after the ")" that ends the command name: state is the first (field 3), start time the 20th (field 22).
    return stat.slice(stat.lastIndexOf(")") + 2).split(" ")[19] ?? null;
  } catch {
    return null;
  }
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
  private retry: ReturnType<typeof setTimeout> | null = null;
  private clean: ReturnType<typeof setInterval> | null = null;
  private stopped = true;
  private locked = false;
  private types = new Map<string, { type: string; image: boolean }>();
  private marks = new Set<string>();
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
  private get marksPath() {
    return join(this.cfg.dir, ".incomplete.json");
  }

  /** Starts receiving. Never throws, and never waits for Tailscale: a failure is the state, and it is tried again. */
  async start() {
    this.stopped = false;
    if (process.platform === "win32" && this.cfg.tailscale === "tailscale") {
      return this.set("error", "The inbox can't run from Windows's Tailscale command line yet: use grove send, and the Android app's share sheet to a machine that can.");
    }
    this.clean = setInterval(() => void this.cleanup().catch(() => {}), 3_600_000);
    await this.begin();
    void this.cleanup().catch(() => {});
  }

  stop() {
    this.stopped = true;
    if (this.clean) clearInterval(this.clean);
    if (this.retry) clearTimeout(this.retry);
    this.clean = this.retry = null;
    this.child?.kill();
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

  /** A failure as a state: a full disk or an exceeded quota is `low-disk`, anything else `error`. */
  private fail(e: any, what: string) {
    if (e?.code === "ENOSPC" || e?.code === "EDQUOT") this.set("low-disk", "The disk is full or over its quota: files wait in Tailscale's own inbox, or stay unlisted here, until there is room.");
    else this.set("error", `${what}: ${String(e?.message ?? e).slice(0, 160)}.`);
  }

  /** Takes the inbox (one bridge per machine) and starts the first round. Whatever goes wrong is the state, then a retry. */
  private async begin() {
    if (this.stopped || this.child) return;
    try {
      await mkdir(this.cfg.dir, { recursive: true, mode: 0o700 });
      if (!(await this.lock())) {
        this.set("other-bridge", "Another bridge on this machine has the inbox.");
        return this.later(this.cfg.retryMs);
      }
      await this.loadMarks();
      const free = await this.free();
      if (free !== null && free < this.cfg.minFree) {
        this.set("low-disk", `Under ${Math.ceil(this.cfg.minFree / MB)} MB free: files wait in Tailscale's own inbox until there is room.`);
        return this.later(this.cfg.retryMs);
      }
      await mkdir(this.incoming, { recursive: true, mode: 0o700 });
      await this.takeAll(true); // what an earlier run left: no round is running, so it may be cut short
      void this.round();
    } catch (e: any) {
      this.fail(e, "The inbox can't start");
      this.later(this.cfg.retryMs);
    }
  }

  /** One bridge receives: .lock names its process (and when it started). Best effort between two starting at once. */
  private async lock(): Promise<boolean> {
    if (this.locked) return true;
    const start = await startOf(process.pid);
    const mine = JSON.stringify({ pid: process.pid, start, token: this.token, at: Date.now() });
    for (let tries = 0; tries < 3; tries++) {
      try {
        await writeFile(this.lockPath, mine, { flag: "wx", mode: 0o600 });
        await sleep(50);
        const now = await this.readLock();
        return (this.locked = now?.token === this.token);
      } catch (e: any) {
        if (e?.code !== "EEXIST") throw e;
      }
      let held = await this.readLock();
      if (!held) {
        // Empty or cut short: another bridge may be writing it this moment, or it is what a crash left.
        await sleep(300);
        held = await this.readLock();
      }
      if (held?.token === this.token) return (this.locked = true);
      if (held && typeof held.pid === "number" && alive(held.pid)) {
        const now = await startOf(held.pid);
        if (!held.start || !now || held.start === now) return false; // the holder (a reused pid has another start time)
      }
      await unlink(this.lockPath).catch(() => {}); // unreadable, or its process is gone
    }
    return false;
  }

  private async readLock(): Promise<{ pid?: number; start?: string | null; token?: string } | null> {
    try {
      const v = JSON.parse(await readFile(this.lockPath, "utf8"));
      return v && typeof v === "object" ? v : null;
    } catch {
      return null;
    }
  }

  /** One round of `tailscale file get --wait`: waits for files, copies them, exits 0 when every one is complete. */
  private async round() {
    if (this.stopped || this.child) return;
    // Whole only if this round started with the folder empty and tailscale exits 0: anything already there is of unknown state.
    const clean = ((await readdir(this.incoming).catch(() => [])) as string[]).length === 0;
    let child: ReturnType<typeof Bun.spawn>;
    try {
      child = Bun.spawn([this.cfg.tailscale, "file", "get", "--wait", "--conflict=rename", this.incoming], { stdout: "pipe", stderr: "pipe", stdin: "ignore" });
    } catch {
      this.set("error", "Tailscale's command line isn't here (no `tailscale` command), so the inbox can't receive.");
      return this.later(this.cfg.retryMs);
    }
    this.child = child;
    // An error or low-disk state is kept until the round has survived a moment: a failing Tailscale doesn't flip it back and forth.
    let steady: ReturnType<typeof setTimeout> | null = null;
    if (this.state === "error" || this.state === "low-disk") steady = setTimeout(() => this.child === child && this.set("receiving"), this.cfg.steadyMs);
    else this.set("receiving");
    let lowDisk = false;
    const watch = setInterval(async () => {
      const free = await this.free();
      if (free !== null && free < this.cfg.minFree && !lowDisk) {
        lowDisk = true;
        child.kill(); // the copy in progress is cut short: the exit below sets it aside
      }
    }, this.cfg.pollMs);
    let out = "";
    let err = "";
    let code = 1;
    try {
      // The exit code first: a grandchild may hold the pipes open after tailscale is gone, so what it said is read with a limit.
      const said = Promise.all([new Response(child.stdout as ReadableStream).text(), new Response(child.stderr as ReadableStream).text()]);
      code = await child.exited;
      [out, err] = await Promise.race([said, sleep(500).then(() => ["", ""])]);
    } catch {
      // the pipes closed under us: treated as a failed round
    }
    clearInterval(watch);
    if (steady) clearTimeout(steady);
    if (this.child === child) this.child = null;
    try {
      if (code === 0 && !lowDisk && !this.stopped) {
        await this.takeAll(!clean);
        this.backoff = 5000; // a healthy round: the next failure waits the short time again
        return void setTimeout(() => void this.round(), 100);
      }
      await this.takeAll(true); // whatever the round left may be cut short
      if (this.stopped) return;
      const text = `${err}\n${out}`.toLowerCase();
      if (lowDisk || text.includes("no space") || text.includes("disk quota")) {
        this.set("low-disk", "The disk is full or nearly: files wait in Tailscale's own inbox until there is room.");
        return this.later(this.cfg.retryMs);
      }
      if (text.includes("access denied") || text.includes("operator")) this.set("error", "This user is not the Tailscale operator: once, as root, `tailscale set --operator=$USER`.");
      else if (text.includes("failed to connect") || text.includes("not running") || text.includes("logged out") || text.includes("stopped")) this.set("error", "Tailscale isn't running or is logged out.");
      else this.set("error", `Tailscale's file receiving stopped: ${(err.trim() || out.trim()).split("\n").pop()?.slice(0, 160) || "no reason given"}.`);
      const wait = this.backoff;
      this.backoff = Math.min(this.backoff * 2, 60_000);
      this.later(wait);
    } catch (e: any) {
      this.fail(e, "The inbox stopped");
      this.later(this.cfg.retryMs);
    }
  }

  private async free(): Promise<number | null> {
    try {
      const s = await statfs(this.cfg.dir);
      return Number(s.bavail) * Number(s.bsize);
    } catch {
      return null;
    }
  }

  /** Everything in .incoming becomes a kept file: complete after a clean round, `incomplete` otherwise. */
  private async takeAll(incomplete: boolean) {
    const names = await readdir(this.incoming).catch(() => [] as string[]);
    let any = false;
    for (const n of names) {
      const path = join(this.incoming, n);
      const st = await lstat(path).catch(() => null);
      if (!st) continue;
      if (!st.isFile()) {
        await rm(path, { recursive: true, force: true }).catch(() => {}); // a link, folder or device is not a file to take
        continue;
      }
      if (await this.take(n, path, st.size, incomplete)) any = true;
    }
    if (any) this.onChange();
  }

  private async take(sent: string, path: string, size: number, incomplete: boolean): Promise<boolean> {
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
    // The mark is saved before the file is linked in: if it can't be (a full disk), this throws and the file stays in
    // .incoming, unlisted, instead of being listed as whole. A crash between the two leaves a mark for no file, which is harmless.
    if (incomplete) await this.mark(final, true);
    try {
      // link, then unlink: it fails rather than replace a file that is already there, and needs no space.
      await link(path, join(this.cfg.dir, final));
    } catch (e: any) {
      if (incomplete) await this.mark(final, false).catch(() => {});
      this.log(`inbox: couldn't keep ${shown}: ${e?.message ?? e}`);
      return false; // left in .incoming: the next round or start finds it again, and takes it as incomplete
    }
    await unlink(path).catch(() => {});
    await chmod(join(this.cfg.dir, final), 0o600).catch(() => {}); // never executable
    if (incomplete) this.say(`File may be incomplete: ${shown}`, `${human(size)}; receiving stopped before it was known to be whole. Check it before using it.`, `inbox:${final}`);
    else this.say(`File received: ${shown}`, human(size), `inbox:${final}`);
    return true;
  }

  private async loadMarks() {
    try {
      const v = JSON.parse(await readFile(this.marksPath, "utf8"));
      this.marks = new Set(Array.isArray(v?.files) ? v.files.filter((f: unknown) => typeof f === "string") : []);
    } catch {
      this.marks = new Set();
    }
  }

  private async mark(file: string, on: boolean) {
    if (on === this.marks.has(file)) return;
    on ? this.marks.add(file) : this.marks.delete(file);
    const tmp = `${this.marksPath}.${process.pid}`;
    await writeFile(tmp, JSON.stringify({ files: [...this.marks] }), { mode: 0o600 });
    await rename(tmp, this.marksPath);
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
      out.push({ file, name: file.replace(STAMP, ""), bytes: st.size, type: kind.type, image: kind.image, at: Math.floor(st.mtimeMs), ...(this.marks.has(file) ? { incomplete: true } : {}) });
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
    await this.mark(file, false).catch(() => {});
    this.onChange();
    return true;
  }

  /** Deletes what is older than the days a file is kept. Only while the inbox is on. */
  async cleanup(now = Date.now()) {
    const limit = this.cfg.days * 86_400_000;
    let any = false;
    for (const f of await this.list()) {
      if (now - f.at > limit) {
        await rm(join(this.cfg.dir, f.file), { force: true }).catch(() => {});
        this.types.delete(f.file);
        await this.mark(f.file, false).catch(() => {});
        any = true;
      }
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
