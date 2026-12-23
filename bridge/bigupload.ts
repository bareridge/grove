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

/**
 * What one upload is doing right now. An upload with no entry is idle: its record and bytes sit
 * on disk, and any call may begin. Entries are made only by `begin` and ended only by `end`: every
 * change of state is in those two, so the bytes, the record and "busy" can't disagree.
 *
 *   idle ──begin──▶ chunk (writing, then saving the record) ──end──▶ idle
 *   idle ──begin──▶ finish (hashing, placing)               ──end──▶ idle
 *   idle ──begin──▶ remove (a cancel, a prune that found it expired) ──end──▶ removed
 *   chunk | finish ──cancel──▶ cancelled ──end──▶ removed   (end removes the files, then answers the cancels)
 *
 * A second call while one runs is refused (a chunk, a cancel waits instead), except a repeated
 * finish, which joins the running one. `end` always runs, and always answers the waiting cancels,
 * even when removing fails: a cancel that fails is better than one that hangs.
 */
interface Run {
  kind: "chunk" | "finish" | "remove";
  cancelled: boolean;
  /** end() removes the files: a cancel, or a prune of an expired upload. */
  drop: boolean;
  /** The chunk's reader: a cancel stops it at once, even while it waits for the client's bytes. */
  reader: ReadableStreamDefaultReader<Uint8Array> | null;
  /** A finish's result, for a repeated finish to join. */
  result: Promise<Placed> | null;
  settle: { resolve: (p: Placed) => void; reject: (e: unknown) => void } | null;
  /** The cancels waiting for this run to end. */
  waiters: Array<(err?: Error) => void>;
}

export class BigUploads {
  /** The staging folder: <uploads>/.big */
  readonly dir: string;
  private runs = new Map<string, Run>();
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

  /**
   * Starts a run on upload `id` for `user`, or refuses: 404 (not theirs, gone, or being cancelled),
   * 409 (another run is on it). The check and the entry are one step with no await between, and the
   * record is read again under the run, so a call that waited on the disk can't act on an upload
   * that was removed meanwhile.
   */
  private async begin(user: string, id: string, kind: Run["kind"]): Promise<{ run: Run; m: Meta }> {
    await this.load(id, user);
    const run = this.enter(id, kind);
    try {
      return { run, m: await this.load(id, user) };
    } catch (e) {
      await this.end(id);
      throw e;
    }
  }

  /** The one place a run is made: refused (404 when it is being cancelled, else 409) if one is on `id`. A finish's result exists from the start, for a repeated finish to join. */
  private enter(id: string, kind: Run["kind"]): Run {
    const busy = this.runs.get(id);
    if (busy) {
      if (busy.cancelled) throw new BigError(404, NOT_FOUND);
      throw new BigError(409, busy.kind === "finish" ? "That upload is being finished." : "Another chunk of this upload is still being written.");
    }
    const run: Run = { kind, cancelled: false, drop: false, reader: null, result: null, settle: null, waiters: [] };
    if (kind === "finish") {
      run.result = new Promise<Placed>((resolve, reject) => (run.settle = { resolve, reject }));
      run.result.catch(() => {});
    }
    this.runs.set(id, run);
    return run;
  }

  /** Ends the run on `id`: removes the files if it was cancelled or dropped, then answers the cancels waiting, whatever happened. Answers what went wrong in removing, if anything. */
  private async end(id: string): Promise<Error | undefined> {
    const run = this.runs.get(id);
    if (!run) return;
    let err: Error | undefined;
    try {
      if (run.cancelled || run.drop) await this.remove(id);
    } catch (e: any) {
      err = e instanceof Error ? e : new Error(String(e));
    } finally {
      this.runs.delete(id);
      for (const w of run.waiters) w(err);
    }
    return err;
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
    if (this.runs.get(id)?.cancelled) throw new BigError(404, NOT_FOUND);
    return this.state(m, m.result ? m.size : await this.offsetOf(id));
  }

  /**
   * Writes one chunk at `offset`, which must be where the file is. `length` is the declared
   * Content-Length; the bytes read are counted too, and a body longer than it said is cut off.
   * The record is saved while the run is still held, so a cancel can't land between.
   */
  async chunk(user: string, id: string, offset: number, length: number, body: ReadableStream<Uint8Array> | null): Promise<{ offset: number }> {
    const { run, m } = await this.begin(user, id, "chunk").catch(async (e) => {
      throw e instanceof BigError && e.status === 409 ? new BigError(409, e.message, await this.offsetOf(id)) : e;
    });
    let written = 0;
    try {
      if (m.result) throw new BigError(410, "That upload is finished.");
      const at = await this.offsetOf(id);
      if (offset !== at) throw new BigError(409, "That chunk doesn't start where the upload is.", at);
      if (length > this.limits.chunk) throw new BigError(413, `That chunk is over ${this.limits.chunk} bytes.`);
      if (at + length > m.size) throw new BigError(413, "That chunk goes past the end of the file.");
      if (!body || length === 0) return { offset: at };
      const fh = await open(this.part(id), "r+");
      try {
        const reader = body.getReader();
        run.reader = reader;
        for (;;) {
          if (run.cancelled) {
            await reader.cancel().catch(() => {});
            throw new BigError(404, NOT_FOUND);
          }
          const { done, value } = await reader.read();
          if (done) {
            if (run.cancelled) throw new BigError(404, NOT_FOUND);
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
        run.reader = null;
        await fh.close();
      }
      return { offset: at + written };
    } finally {
      try {
        // Bytes that arrived keep the upload alive, even when the chunk was cut short.
        if (written > 0 && !run.cancelled) {
          m.expires = this.now() + DAY;
          await this.save(m).catch(() => {});
        }
      } finally {
        await this.end(id);
      }
    }
  }

  /** Checks and places a finished upload. A repeated finish while one runs gets the same answer. */
  async finish(user: string, id: string): Promise<Placed> {
    const m0 = await this.load(id, user);
    if (m0.result) return m0.result;
    const join = () => {
      const running = this.runs.get(id);
      return running?.kind === "finish" && !running.cancelled ? running.result : null;
    };
    const joined = join();
    if (joined) return joined;
    let started: { run: Run; m: Meta };
    try {
      started = await this.begin(user, id, "finish");
    } catch (e) {
      // Another finish got in between the check above and here: its answer is ours.
      const again = join();
      if (again) return again;
      if (e instanceof BigError && e.status === 409) throw new BigError(409, e.message, await this.offsetOf(id));
      throw e;
    }
    const { run, m } = started;
    if (m.result) {
      await this.end(id);
      run.settle!.resolve(m.result);
      return m.result;
    }
    this.doFinish(m, run).then(
      (r) => this.end(id).then(() => run.settle!.resolve(r)),
      (e) => this.end(id).then(() => run.settle!.reject(e)),
    );
    return run.result!;
  }

  private async doFinish(m: Meta, run: Run): Promise<Placed> {
    const id = m.id;
    const at = await this.offsetOf(id);
    if (at !== m.size) throw new BigError(409, "That upload isn't all there yet.", at);
    if (m.sha256) {
      const got = await sha256File(this.part(id), () => run.cancelled);
      if (run.cancelled) throw new BigError(404, NOT_FOUND);
      if (got !== m.sha256) {
        await this.remove(id);
        throw new BigError(422, "That file's SHA-256 isn't the one it was started with.");
      }
    }
    await this.deps.check(m.target);
    if (run.cancelled) throw new BigError(404, NOT_FOUND);
    const placed = await this.deps.place({ name: m.name, size: m.size, target: m.target, src: this.part(id) });
    await rm(this.part(id), { force: true });
    m.result = placed;
    m.expires = this.now() + DAY;
    // Saved while the run is held; a cancel that came during the placing removes the record when the run ends (the placed file stays).
    await this.save(m);
    return placed;
  }

  /**
   * Cancels an upload and answers when its bytes are gone. A running chunk is stopped at once; a
   * running finish stops where it can (between hashing and placing) and otherwise ends first.
   */
  async cancel(user: string, id: string): Promise<void> {
    try {
      await this.load(id, user);
    } catch {
      return;
    }
    const run = this.runs.get(id);
    if (run) {
      run.cancelled = true;
      void run.reader?.cancel().catch(() => {});
      const err = await new Promise<Error | undefined>((r) => run.waiters.push(r));
      if (err) throw new BigError(500, "The upload couldn't be removed: " + err.message);
      return;
    }
    try {
      const { run: r } = await this.begin(user, id, "remove");
      r.drop = true;
    } catch (e) {
      // Another call got in first: it is cancelled now, if it still runs.
      if (e instanceof BigError && e.status === 409) return this.cancel(user, id);
      return;
    }
    const err = await this.end(id);
    if (err) throw new BigError(500, "The upload couldn't be removed: " + err.message);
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

  /** Removes what expired: unfinished uploads a day after their last chunk, finished records a day after, stray files. An upload with a run on it is left alone. */
  async prune(): Promise<number> {
    let n = 0;
    const ids = new Set<string>();
    for (const f of await readdir(this.dir).catch(() => [] as string[])) {
      const id = f.replace(/\.(json|part|json\.tmp)$/, "");
      if (ID.test(id)) ids.add(id);
    }
    for (const id of ids) {
      // Through a run, like every other change: a call that begins meanwhile is refused, and one that runs is left alone.
      let run: Run;
      try {
        run = this.enter(id, "remove");
      } catch {
        continue;
      }
      try {
        let old: boolean;
        try {
          old = (JSON.parse(await readFile(this.meta(id), "utf8")) as Meta).expires < this.now();
        } catch {
          // No readable record: what is left of it goes once a day old.
          old = false;
          for (const p of [this.part(id), this.meta(id) + ".tmp", this.meta(id)]) {
            try {
              if (this.now() - (await stat(p)).mtimeMs > DAY) old = true;
            } catch {}
          }
        }
        run.drop = old;
      } finally {
        const err = await this.end(id);
        if (run.drop && !err) n++;
      }
    }
    return n;
  }
}

/** SHA-256 of a file, hex, read in pieces. */
export async function sha256File(path: string, stop: () => boolean = () => false): Promise<string> {
  const h = new Bun.CryptoHasher("sha256");
  for await (const part of createReadStream(path)) {
    if (stop()) break;
    h.update(part as Uint8Array);
  }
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
