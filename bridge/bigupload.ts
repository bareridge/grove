// Big uploads: a file from the phone too large for POST /upload, sent in chunks that can stop
// and continue (docs/bridge-protocol.md, POST /upload/big). Bytes go straight to a staging file
// on disk, never held in memory; the file appears under its name only at finish, after its size
// and (when given) its SHA-256 were checked.
//
// Everything a client sends is untrusted on every call: the id (32 hex, only the login that
// started the upload may use it), the offset (must be exactly where the file is), the size of a
// chunk (bounded by the chunk limit and by what is left), and the destination (stored when the
// upload starts, resolved again at finish, never taken from a chunk's request).
import { createReadStream } from "node:fs";
import { chmod, copyFile, link, mkdir, open, readdir, readFile, rename, rm, stat, statfs, unlink, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { safeName } from "./uploads";

const GiB = 1024 ** 3;
const MiB = 1024 ** 2;
const DAY = 24 * 3600 * 1000;
const ID = /^[0-9a-f]{32}$/;
const IMAGE = /\.(png|jpe?g|gif|webp|heic|heif|bmp)$/i;

export interface BigLimits {
  /** The largest file, in bytes. 0 turns big uploads off. */
  max: number;
  /** All unfinished uploads together (their declared sizes). */
  total: number;
  /** Free disk space an upload may not use. */
  reserve: number;
  /** The most bytes one chunk may carry. */
  chunk: number;
}

export function limitsFromEnv(env: Record<string, string | undefined>): BigLimits {
  const num = (k: string, d: number) => {
    const v = env[k];
    if (v === undefined || v.trim() === "") return d;
    const n = Number(v);
    return Number.isFinite(n) && n >= 0 ? Math.floor(n) : d;
  };
  return { max: num("GM_BIG_UPLOAD_MAX", GiB), total: num("GM_BIG_UPLOAD_TOTAL", 4 * GiB), reserve: num("GM_BIG_UPLOAD_RESERVE", GiB), chunk: 32 * MiB };
}

/** Where an upload goes, as the client named it at the start. */
export interface Target {
  pane?: string;
  grove?: string;
  repo?: string;
  folder?: string;
}

/** What `finish` answers; a worktree's also has relative, grove, repo and folder. */
export interface Placed {
  path: string;
  name: string;
  bytes: number;
  image: boolean;
  relative?: string;
  grove?: string;
  repo?: string;
  folder?: string;
}

interface Meta {
  id: string;
  user: string;
  name: string;
  size: number;
  sha256: string;
  target: Target | null;
  expires: number;
  /** The answer, once finished. */
  result?: Placed;
}

export class BigError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly offset?: number,
  ) {
    super(message);
  }
}

export interface State {
  id: string;
  name: string;
  size: number;
  offset: number;
  chunk: number;
  expires: number;
  done: boolean;
}

export const human = (n: number) => (n % GiB === 0 ? `${n / GiB} GiB` : n % MiB === 0 ? `${n / MiB} MiB` : `${n} bytes`);

const NOT_FOUND = "No such upload (it may have expired).";

export interface BigDeps {
  now?: () => number;
  /** Free bytes on the disk holding `dir`; throws when it can't be told (the check is then skipped). */
  free?: (dir: string) => Promise<number>;
  /** Puts the finished staging file `src` where `target` says and answers where; the bridge's, as it knows worktrees. */
  place: (m: { name: string; size: number; target: Target | null; src: string }) => Promise<Placed>;
  /** Whether the destination may be used now (a worktree on the board): throws BigError with why. */
  check: (target: Target | null) => Promise<void>;
}

const defaultFree = async (dir: string) => {
  const s = await statfs(dir);
  return Number(s.bavail) * Number(s.bsize);
};

export class BigUploads {
  /** The staging folder: <uploads>/.big */
  readonly dir: string;
  private busy = new Set<string>();
  /** Uploads whose cancel came while a chunk or a finish was running: removed when it ends. */
  private cancelled = new Set<string>();
  /** Finishes running now: a repeated finish waits for the same one. */
  private finishing = new Map<string, Promise<Placed>>();
  /** Cancels waiting for a running chunk or finish to end. */
  /** The reader of each chunk being written: a cancel stops it at once, even while it waits for the client's bytes. */
  private readers = new Map<string, ReadableStreamDefaultReader<Uint8Array>>();
  private waiting = new Map<string, Array<() => void>>();
  private timer: ReturnType<typeof setInterval> | null = null;
  private gate: Promise<unknown> = Promise.resolve();
  private now: () => number;
  private free: (dir: string) => Promise<number>;

  constructor(
    uploads: string,
    readonly limits: BigLimits,
    private deps: BigDeps,
  ) {
    this.dir = join(uploads, ".big");
    this.now = deps.now ?? Date.now;
    this.free = deps.free ?? defaultFree;
  }

  /** Removes what expired every hour, for a bridge that runs for weeks. */
  startTimer() {
    this.timer ??= setInterval(() => void this.prune().catch(() => {}), 3600 * 1000);
    this.timer.unref?.();
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  get enabled() {
    return this.limits.max > 0;
  }

  private meta = (id: string) => join(this.dir, `${id}.json`);
  private part = (id: string) => join(this.dir, `${id}.part`);

  /** The upload `id` of `user`, or 404: a malformed id, an unknown one and another login's look the same. */
  private async load(id: string, user: string): Promise<Meta> {
    if (!ID.test(id)) throw new BigError(404, NOT_FOUND);
    let m: Meta;
    try {
      m = JSON.parse(await readFile(this.meta(id), "utf8"));
    } catch {
      throw new BigError(404, NOT_FOUND);
    }
    if (m.id !== id || m.user !== user || m.expires < this.now()) throw new BigError(404, NOT_FOUND);
    return m;
  }

  private async save(m: Meta) {
    const tmp = this.meta(m.id) + ".tmp";
    await writeFile(tmp, JSON.stringify(m), { mode: 0o600 });
    await rename(tmp, this.meta(m.id));
  }

  private async offsetOf(id: string) {
    try {
      return (await stat(this.part(id))).size;
    } catch {
      return 0;
    }
  }

  private state(m: Meta, offset: number): State {
    return { id: m.id, name: m.name, size: m.size, offset, chunk: this.limits.chunk, expires: m.expires, done: !!m.result };
  }

  /** Runs one start at a time: the limits are read from what exists, and two starts must not both fit in the same room. */
  private serial<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.gate.then(fn, fn);
    this.gate = run.catch(() => {});
    return run;
  }

  async start(user: string, body: unknown): Promise<State> {
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new BigError(400, "That isn't a JSON object.");
    const b = body as Record<string, unknown>;
    if (typeof b.name !== "string") throw new BigError(400, "name is a text.");
    if (typeof b.size !== "number" || !Number.isSafeInteger(b.size) || b.size < 1) throw new BigError(400, "size is a whole number of bytes, at least 1.");
    if (b.sha256 !== undefined && (typeof b.sha256 !== "string" || !/^[0-9a-fA-F]{64}$/.test(b.sha256))) throw new BigError(400, "sha256 is 64 hex characters.");
    if (b.size > this.limits.max) throw new BigError(413, `That file is over ${human(this.limits.max)}.`);
    const target: Target = {};
    for (const k of ["pane", "grove", "repo", "folder"] as const) {
      const v = b[k];
      if (v === undefined) continue;
      if (typeof v !== "string") throw new BigError(400, `${k} is a text.`);
      target[k] = v;
    }
    const to = Object.keys(target).length ? target : null;
    await this.deps.check(to);
    const size = b.size;
    return this.serial(async () => {
      await mkdir(this.dir, { recursive: true, mode: 0o700 });
      await this.prune();
      const open_ = await this.unfinished();
      const held = open_.reduce((n, u) => n + u.size, 0);
      if (held + size > this.limits.total) throw new BigError(429, "Too many unfinished uploads: finish or cancel one.");
      // What the unfinished uploads will still write counts against the disk too.
      const owed = (await Promise.all(open_.map(async (u) => Math.max(0, u.size - (await this.offsetOf(u.id)))))).reduce((a, c) => a + c, 0);
      let free = Infinity;
      try {
        free = await this.free(this.dir);
      } catch {}
      if (free - owed - size < this.limits.reserve) throw new BigError(507, "Not enough free disk space for that file.");
      const id = crypto.randomUUID().replace(/-/g, "");
      const m: Meta = { id, user, name: safeName(b.name as string), size, sha256: typeof b.sha256 === "string" ? b.sha256.toLowerCase() : "", target: to, expires: this.now() + DAY };
      await writeFile(this.part(id), "", { mode: 0o600, flag: "wx" });
      await this.save(m);
      return this.state(m, 0);
    });
  }

  async status(user: string, id: string): Promise<State> {
    const m = await this.load(id, user);
    return this.state(m, m.result ? m.size : await this.offsetOf(id));
  }

  /**
   * Writes one chunk at `offset`, which must be where the file is. `length` is the declared
   * Content-Length; the bytes read are counted too, and a body longer than it said is cut off.
   */
  async chunk(user: string, id: string, offset: number, length: number, body: ReadableStream<Uint8Array> | null): Promise<{ offset: number }> {
    const m = await this.load(id, user);
    if (m.result) throw new BigError(410, "That upload is finished.");
    if (this.finishing.has(id)) throw new BigError(409, "That upload is being finished.", await this.offsetOf(id));
    if (this.busy.has(id)) throw new BigError(409, "Another chunk of this upload is still being written.", await this.offsetOf(id));
    this.busy.add(id);
    let written = 0;
    try {
      const at = await this.offsetOf(id);
      if (offset !== at) throw new BigError(409, "That chunk doesn't start where the upload is.", at);
      if (length > this.limits.chunk) throw new BigError(413, `That chunk is over ${this.limits.chunk} bytes.`);
      if (at + length > m.size) throw new BigError(413, "That chunk goes past the end of the file.");
      if (!body || length === 0) return { offset: at };
      const fh = await open(this.part(id), "r+");
      try {
        const reader = body.getReader();
        this.readers.set(id, reader);
        for (;;) {
          if (this.cancelled.has(id)) {
            await reader.cancel().catch(() => {});
            throw new BigError(404, NOT_FOUND);
          }
          const { done, value } = await reader.read();
          if (done) {
            if (this.cancelled.has(id)) throw new BigError(404, NOT_FOUND);
            break;
          }
          if (written + value.byteLength > length) {
            await reader.cancel().catch(() => {});
            throw new BigError(400, "The chunk is longer than its Content-Length.");
          }
          await fh.write(value, 0, value.byteLength, at + written);
          written += value.byteLength;
        }
      } finally {
        this.readers.delete(id);
        await fh.close();
      }
      return { offset: at + written };
    } finally {
      this.busy.delete(id);
      if (this.cancelled.delete(id)) await this.remove(id);
      else if (written > 0) {
        // Bytes that arrived keep the upload alive, even when the chunk was cut short.
        m.expires = this.now() + DAY;
        await this.save(m).catch(() => {});
      }
      this.ended(id);
    }
  }

  async finish(user: string, id: string): Promise<Placed> {
    const m = await this.load(id, user);
    if (m.result) return m.result;
    const running = this.finishing.get(id);
    if (running) return running;
    if (this.busy.has(id)) throw new BigError(409, "Another chunk of this upload is still being written.", await this.offsetOf(id));
    this.busy.add(id);
    const run = this.doFinish(m).finally(async () => {
      this.finishing.delete(id);
      this.busy.delete(id);
      if (this.cancelled.delete(id)) await this.remove(id);
      this.ended(id);
    });
    this.finishing.set(id, run);
    return run;
  }

  private async doFinish(m: Meta): Promise<Placed> {
    const id = m.id;
    const at = await this.offsetOf(id);
    if (at !== m.size) throw new BigError(409, "That upload isn't all there yet.", at);
    if (m.sha256 && (await sha256File(this.part(id))) !== m.sha256) {
      await this.remove(id);
      throw new BigError(422, "That file's SHA-256 isn't the one it was started with.");
    }
    if (this.cancelled.has(id)) throw new BigError(404, NOT_FOUND);
    await this.deps.check(m.target);
    const placed = await this.deps.place({ name: m.name, size: m.size, target: m.target, src: this.part(id) });
    await rm(this.part(id), { force: true });
    m.result = placed;
    m.expires = this.now() + DAY;
    await this.save(m);
    return placed;
  }

  async cancel(user: string, id: string): Promise<void> {
    let m: Meta;
    try {
      m = await this.load(id, user);
    } catch {
      return;
    }
    // A chunk or a finish is running: it stops (a chunk between two reads) and removes the files as it ends; the answer waits for that.
    if (this.busy.has(id)) {
      this.cancelled.add(id);
      void this.readers.get(id)?.cancel().catch(() => {});
      await new Promise<void>((r) => this.waiting.set(id, [...(this.waiting.get(id) ?? []), r]));
      return;
    }
    await this.remove(m.id);
  }

  private ended(id: string) {
    for (const r of this.waiting.get(id) ?? []) r();
    this.waiting.delete(id);
  }

  private async remove(id: string) {
    await rm(this.part(id), { force: true });
    await rm(this.meta(id), { force: true });
  }

  private async unfinished(): Promise<Meta[]> {
    const out: Meta[] = [];
    for (const f of await readdir(this.dir).catch(() => [] as string[])) {
      if (!f.endsWith(".json")) continue;
      try {
        const m: Meta = JSON.parse(await readFile(join(this.dir, f), "utf8"));
        if (!m.result && m.expires >= this.now()) out.push(m);
      } catch {}
    }
    return out;
  }

  /** Removes what expired: unfinished uploads a day after their last chunk, finished records a day after, stray files. */
  async prune(): Promise<number> {
    let n = 0;
    const ids = new Set<string>();
    for (const f of await readdir(this.dir).catch(() => [] as string[])) {
      const id = f.replace(/\.(json|part|json\.tmp)$/, "");
      if (ID.test(id)) ids.add(id);
    }
    for (const id of ids) {
      try {
        const m: Meta = JSON.parse(await readFile(this.meta(id), "utf8"));
        if (m.expires < this.now()) {
          await this.remove(id);
          n++;
        }
      } catch {
        // No readable record: what is left of it is removed once a day old.
        for (const p of [this.part(id), this.meta(id) + ".tmp", this.meta(id)]) {
          try {
            if (this.now() - (await stat(p)).mtimeMs > DAY) {
              await rm(p, { force: true });
              n++;
            }
          } catch {}
        }
      }
    }
    return n;
  }
}

/** SHA-256 of a file, hex, read in pieces. */
export async function sha256File(path: string): Promise<string> {
  const h = new Bun.CryptoHasher("sha256");
  for await (const part of createReadStream(path)) h.update(part as Uint8Array);
  return h.digest("hex");
}

/** The saved name: a timestamp and 4 random characters before the safe name, as for every upload. */
export function bigName(raw: string, stamp = new Date()) {
  const at = stamp.toISOString().replace(/[-:T]/g, "").slice(0, 14);
  return `${at}-${crypto.randomUUID().slice(0, 4)}-${safeName(raw)}`;
}

/** Moves `src` to `dest` without ever replacing a file: a hard link, else (another disk) a copy that fails if `dest` exists. Mode 0600. */
export async function moveNoClobber(src: string, dest: string) {
  try {
    await link(src, dest);
  } catch (e: any) {
    if (e?.code === "EEXIST") throw e;
    try {
      await copyFile(src, dest, 1 /* COPYFILE_EXCL */);
    } catch (err: any) {
      // Never remove a file this call didn't make.
      if (err?.code !== "EEXIST") await unlink(dest).catch(() => {});
      throw err;
    }
  }
  await chmod(dest, 0o600);
  await unlink(src);
}

/** Into the upload folder, as POST /upload does. */
export async function placeInUploads(dir: string, name: string, size: number, src: string): Promise<Placed> {
  await mkdir(dir, { recursive: true, mode: 0o700 });
  const saved = bigName(name);
  const path = join(dir, saved);
  await moveNoClobber(src, path);
  return { path, name: saved, bytes: size, image: IMAGE.test(name) };
}
