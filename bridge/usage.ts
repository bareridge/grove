// Usage across agents: tokens, cache hits and an API-equivalent cost, read from the
// transcripts the agents already write (Claude Code's JSONL files, OpenCode's database).
// Nothing is rescanned: each file keeps the offset it was read to, and only the bytes
// after it are read; the counts (one row per day, agent, model and worktree) and those
// offsets are kept in one small file, so a restart picks up where it left off.
//
// agy writes no token counts anywhere, so it has no rows here.
import { Database } from "bun:sqlite";
import { mkdirSync, renameSync, writeFileSync } from "node:fs";
import { mkdir, open, readdir, readFile, rename, stat, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { AccountFolders } from "./chat/accounts";
import { claudeProjectsDirs } from "./chat/claude";
import { openCodeDb } from "./chat/opencode";
import { priceFor, type Prices } from "./usage-prices";
import { readLive, statusDir, type LiveStatus } from "./status";

/** How many days of counts are kept, and the most a summary can ask for. */
export const RETENTION_DAYS = 90;
/** The least time between two writes of the state file. */
export const SAVE_EVERY_MS = 60_000;
const CHUNK = 1 << 20;
const DAY_MS = 86_400_000;

export interface Counts {
  input: number;
  output: number;
  cacheRead: number;
  cacheCreate: number;
  responses: number;
}

/** One model response, as an agent recorded it. */
export interface Sample {
  id: string;
  /** UTC day, YYYY-MM-DD. */
  day: string;
  agent: string;
  model: string;
  repo: string;
  /** `<repo>/<folder>`, or the folder's name for a place outside the dev folder. */
  worktree: string;
  input: number;
  output: number;
  cacheRead: number;
  cacheCreate: number;
}

type Row = Counts & { day: string; agent: string; model: string; repo: string; worktree: string };

interface FileState {
  offset: number;
  cwd?: string;
  /** The last response counted from this file: its lines repeat while it streams, so a repeat replaces it. */
  last?: Sample;
}

interface Saved {
  v: 1;
  rows: Row[];
  files: Record<string, FileState>;
  seen: Record<string, string>;
  openCode?: { since: number; msgs: Record<string, Sample> };
}

const zero = (): Counts => ({ input: 0, output: 0, cacheRead: 0, cacheCreate: 0, responses: 0 });
const dayOf = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : 0);
const str = (v: unknown) => (typeof v === "string" ? v : "");

export const usageDir = (env: Record<string, string | undefined> = process.env) =>
  env.GM_USAGE_DIR || join(env.HOME || homedir(), ".cache", "grove-mobile", "usage");

/** Where a folder is in grove's layout: `<dev>/<repo>/<folder>`. */
export function placeOf(cwd: string | undefined, devRoot: string): { repo: string; worktree: string } {
  if (!cwd) return { repo: "other", worktree: "" };
  const norm = cwd.replace(/\\/g, "/").replace(/\/+$/, "");
  const root = devRoot.replace(/\\/g, "/").replace(/\/+$/, "");
  if (norm.toLowerCase().startsWith(root.toLowerCase() + "/")) {
    const [repo, folder] = norm.slice(root.length + 1).split("/");
    if (repo) return { repo, worktree: folder ? `${repo}/${folder}` : repo };
  }
  return { repo: "other", worktree: norm.split("/").pop() || "" };
}

export interface UsageOptions {
  env?: Record<string, string | undefined>;
  /** The folder holding grove's repos (GROVE_DEV_ROOT, else ~/dev). */
  devRoot?: string;
  dir?: string;
  now?: () => number;
  prices?: Prices;
  /** The accounts' own folders (chat/accounts.ts); none when not given. */
  accounts?: () => Promise<AccountFolders>;
}

export class Usage {
  private rows = new Map<string, Row>();
  private files = new Map<string, FileState>();
  private seen = new Map<string, string>();
  private ocSince = 0;
  private ocMsgs = new Map<string, Sample>();
  private loaded: Promise<void> | null = null;
  private scanning: Promise<void> | null = null;
  private lastScan = 0;
  private lastSave = 0;
  private dirty = false;
  private readonly env: Record<string, string | undefined>;
  private readonly devRoot: string;
  private readonly dir: string;
  private readonly now: () => number;
  private readonly prices?: Prices;
  private readonly accounts?: () => Promise<AccountFolders>;

  constructor(o: UsageOptions = {}) {
    this.env = o.env ?? process.env;
    this.devRoot = o.devRoot ?? this.env.GROVE_DEV_ROOT ?? join(this.env.HOME || homedir(), "dev");
    this.dir = o.dir ?? usageDir(this.env);
    this.now = o.now ?? Date.now;
    this.prices = o.prices;
    this.accounts = o.accounts;
  }

  private get statePath() {
    return join(this.dir, "usage.json");
  }

  private load() {
    return (this.loaded ??= (async () => {
      try {
        const s: Saved = JSON.parse(await readFile(this.statePath, "utf8"));
        if (s?.v !== 1) return;
        for (const r of s.rows) this.rows.set(this.key(r), r);
        for (const [p, f] of Object.entries(s.files)) this.files.set(p, f);
        for (const [id, day] of Object.entries(s.seen)) this.seen.set(id, day);
        this.ocSince = s.openCode?.since ?? 0;
        for (const [id, m] of Object.entries(s.openCode?.msgs ?? {})) this.ocMsgs.set(id, m);
      } catch {}
    })());
  }

  /** The state as it is saved, with what fell out of retention dropped. */
  private snapshot(): string {
    const cutoff = dayOf(this.now() - RETENTION_DAYS * DAY_MS);
    for (const [k, r] of this.rows) if (r.day < cutoff) this.rows.delete(k);
    for (const [id, d] of this.seen) if (d < cutoff) this.seen.delete(id);
    for (const [id, m] of this.ocMsgs) if (m.day < cutoff) this.ocMsgs.delete(id);
    const saved: Saved = {
      v: 1,
      rows: [...this.rows.values()],
      files: Object.fromEntries(this.files),
      seen: Object.fromEntries(this.seen),
      openCode: { since: this.ocSince, msgs: Object.fromEntries(this.ocMsgs) },
    };
    return JSON.stringify(saved);
  }

  /**
   * Writes the state if it changed, at most once per SAVE_EVERY_MS (a poll every few seconds
   * would otherwise rewrite the whole file each time). Rows, file offsets and seen ids are
   * written together, so a restart after a skipped save re-reads from the older offsets and
   * counts the same samples once.
   */
  private async save(force = false) {
    if (!this.dirty) return;
    if (!force && this.now() - this.lastSave < SAVE_EVERY_MS) return;
    this.dirty = false;
    this.lastSave = this.now();
    const json = this.snapshot();
    try {
      await mkdir(this.dir, { recursive: true, mode: 0o700 });
      const tmp = `${this.statePath}.${process.pid}.tmp`;
      await writeFile(tmp, json, { mode: 0o600 });
      await rename(tmp, this.statePath);
    } catch {
      this.dirty = true;
    }
  }

  /** Writes any unsaved state now and waits for it; for shutdown, which can't wait for the next save. */
  flushSync() {
    if (!this.dirty) return;
    try {
      const json = this.snapshot();
      mkdirSync(this.dir, { recursive: true, mode: 0o700 });
      const tmp = `${this.statePath}.${process.pid}.tmp`;
      writeFileSync(tmp, json, { mode: 0o600 });
      renameSync(tmp, this.statePath);
      this.dirty = false;
    } catch {}
  }

  private key = (r: { day: string; agent: string; model: string; worktree: string }) => `${r.day}|${r.agent}|${r.model}|${r.worktree}`;

  private add(s: Sample, sign: 1 | -1) {
    const k = this.key(s);
    const row = this.rows.get(k) ?? { day: s.day, agent: s.agent, model: s.model, repo: s.repo, worktree: s.worktree, ...zero() };
    row.input += sign * s.input;
    row.output += sign * s.output;
    row.cacheRead += sign * s.cacheRead;
    row.cacheCreate += sign * s.cacheCreate;
    row.responses += sign;
    this.rows.set(k, row);
    this.dirty = true;
  }

  private tooOld(day: string) {
    return day < dayOf(this.now() - RETENTION_DAYS * DAY_MS);
  }

  /** Counts a response from a file; a repeat of the file's last response replaces it, one seen in another file is skipped. */
  private countFromFile(state: FileState, s: Sample) {
    if (this.tooOld(s.day)) return;
    if (state.last?.id === s.id) {
      const prev = state.last;
      const merged = { ...s, input: Math.max(prev.input, s.input), output: Math.max(prev.output, s.output), cacheRead: Math.max(prev.cacheRead, s.cacheRead), cacheCreate: Math.max(prev.cacheCreate, s.cacheCreate) };
      this.add(prev, -1);
      this.add(merged, 1);
      state.last = merged;
      return;
    }
    // A resumed session copies its history into a new file: those responses are counted already.
    if (this.seen.has(s.id)) return;
    this.seen.set(s.id, s.day);
    this.add(s, 1);
    state.last = s;
  }

  private claudeSample(line: any, state: FileState, mtime: number): Sample | null {
    if (typeof line?.cwd === "string") state.cwd = line.cwd;
    if (line?.type !== "assistant") return null;
    const msg = line.message;
    const u = msg?.usage;
    const model = str(msg?.model);
    if (!u || typeof u !== "object" || !model || model.startsWith("<")) return null;
    const at = Date.parse(str(line.timestamp));
    const place = placeOf(state.cwd, this.devRoot);
    return {
      id: str(msg.id) || str(line.uuid),
      day: dayOf(Number.isFinite(at) ? at : mtime),
      agent: "claude",
      model,
      ...place,
      input: num(u.input_tokens),
      output: num(u.output_tokens),
      cacheRead: num(u.cache_read_input_tokens),
      cacheCreate: num(u.cache_creation_input_tokens),
    };
  }

  private async readFile(path: string, mtime: number) {
    let state = this.files.get(path);
    const size = (await stat(path)).size;
    if (!state) {
      // A file untouched for longer than the window has nothing to count.
      if (this.tooOld(dayOf(mtime))) return;
      state = { offset: 0 };
      this.files.set(path, state);
    } else if (size < state.offset) {
      state.offset = 0; // rewritten: read it again; what was counted is in `seen`
    }
    if (size <= state.offset) return;
    const fh = await open(path, "r");
    try {
      let carry: Buffer = Buffer.alloc(0);
      let pos = state.offset;
      while (pos < size) {
        const buf = Buffer.alloc(Math.min(CHUNK, size - pos));
        const { bytesRead } = await fh.read(buf, 0, buf.length, pos);
        if (!bytesRead) break;
        pos += bytesRead;
        const data = Buffer.concat([carry, buf.subarray(0, bytesRead)]);
        const nl = data.lastIndexOf(10);
        if (nl < 0) {
          carry = data;
          continue;
        }
        // The offset only moves past whole lines, so a half-written one is read again.
        carry = data.subarray(nl + 1);
        state.offset = pos - carry.length;
        for (const l of data.subarray(0, nl).toString("utf8").split("\n")) {
          if (!l.includes('"usage"') && !l.includes('"cwd"')) continue;
          let line: any;
          try {
            line = JSON.parse(l);
          } catch {
            continue;
          }
          const s = this.claudeSample(line, state, mtime);
          if (s) this.countFromFile(state, s);
        }
      }
    } finally {
      await fh.close();
    }
    this.dirty = true;
  }

  private async claudeFiles(dir: string, depth = 0): Promise<{ path: string; mtime: number }[]> {
    let entries: import("node:fs").Dirent[] = [];
    try {
      entries = await readdir(dir, { withFileTypes: true });
    } catch {
      return [];
    }
    const out: { path: string; mtime: number }[] = [];
    for (const e of entries) {
      const p = join(dir, e.name);
      if (e.isDirectory() && depth < 3) out.push(...(await this.claudeFiles(p, depth + 1)));
      else if (e.isFile() && e.name.endsWith(".jsonl")) {
        try {
          out.push({ path: p, mtime: (await stat(p)).mtimeMs });
        } catch {}
      }
    }
    return out;
  }

  private async scanClaude() {
    for (const root of claudeProjectsDirs(this.env, await this.accounts?.())) {
      for (const f of await this.claudeFiles(root)) {
        const known = this.files.get(f.path);
        // Unchanged since it was last read: nothing to open.
        if (known && f.mtime < this.lastScan - 2000 && known.offset > 0) continue;
        try {
          await this.readFile(f.path, f.mtime);
        } catch {}
      }
    }
  }

  private scanOpenCode() {
    const path = openCodeDb(this.env);
    let db: Database | null = null;
    try {
      db = new Database(path, { readonly: true });
      db.exec("PRAGMA busy_timeout = 2000");
      const rows = db
        .query(
          "SELECT m.id, m.time_updated AS t, m.data, s.directory AS dir FROM session_message m LEFT JOIN session_v2 s ON s.id = m.session_id WHERE m.type = 'assistant' AND m.time_updated >= ? ORDER BY m.time_updated",
        )
        .iterate(this.ocSince) as Iterable<any>;
      for (const r of rows) {
        this.ocSince = Math.max(this.ocSince, num(r.t));
        let d: any;
        try {
          d = JSON.parse(r.data);
        } catch {
          continue;
        }
        const t = d?.tokens;
        if (!t || typeof t !== "object") continue;
        const at = num(d?.time?.created) || num(r.t);
        const s: Sample = {
          id: String(r.id),
          day: dayOf(at),
          agent: "opencode",
          model: str(d?.model?.id) || "unknown",
          ...placeOf(typeof r.dir === "string" ? r.dir : undefined, this.devRoot),
          input: num(t.input),
          output: num(t.output) + num(t.reasoning),
          cacheRead: num(t.cache?.read),
          cacheCreate: num(t.cache?.write),
        };
        if (this.tooOld(s.day) || !(s.input || s.output || s.cacheRead || s.cacheCreate)) continue;
        // A message is rewritten as it streams: the latest row replaces what was counted.
        const prev = this.ocMsgs.get(s.id);
        if (prev) this.add(prev, -1);
        this.add(s, 1);
        this.ocMsgs.set(s.id, s);
      }
    } catch {
      // No database, or none with these tables: no OpenCode here.
    } finally {
      db?.close();
    }
  }

  /** Reads what the transcripts gained since the last read. Calls close together share one read. */
  async refresh(force = false) {
    await this.load();
    if (this.scanning) return this.scanning;
    if (!force && this.now() - this.lastScan < 5000) return;
    const startedAt = this.now();
    this.scanning = (async () => {
      await this.scanClaude();
      this.scanOpenCode();
      this.lastScan = startedAt;
      await this.save();
    })().finally(() => (this.scanning = null));
    return this.scanning;
  }

  /** The numbers for the last `days` days (today included), by day, agent, model and worktree. */
  async summary(opts: { days?: number; force?: boolean; machine?: string } = {}): Promise<UsageSummary> {
    await this.refresh(opts.force);
    const days = Math.max(1, Math.min(RETENTION_DAYS, Math.floor(opts.days ?? 7)));
    const now = this.now();
    const today = dayOf(now);
    const since = dayOf(now - (days - 1) * DAY_MS);
    const inWindow = [...this.rows.values()].filter((r) => r.day >= since && r.day <= today);
    const unpriced = new Set<string>();
    const cost = (r: Row) => {
      const p = priceFor(r.model, this.prices);
      if (!p) {
        unpriced.add(r.model);
        return 0;
      }
      return (r.input * p.input + r.output * p.output + r.cacheRead * p.cacheRead + r.cacheCreate * p.cacheWrite) / 1e6;
    };
    const bucket = (rows: Row[]): Bucket => {
      const b: Bucket = { ...zero(), costUsd: 0 };
      for (const r of rows) {
        b.input += r.input;
        b.output += r.output;
        b.cacheRead += r.cacheRead;
        b.cacheCreate += r.cacheCreate;
        b.responses += r.responses;
        b.costUsd += cost(r);
      }
      b.costUsd = Math.round(b.costUsd * 1e6) / 1e6;
      return b;
    };
    const group = <K extends string, E extends object = {}>(by: (r: Row) => string, name: K, extra?: (r: Row) => E) => {
      const m = new Map<string, Row[]>();
      for (const r of inWindow) m.set(by(r), [...(m.get(by(r)) ?? []), r]);
      return [...m.entries()]
        .map(([k, rs]) => ({ [name]: k, ...(extra?.(rs[0]) ?? {}), ...bucket(rs) }) as { [P in K]: string } & E & Bucket)
        .sort((a, b) => b.input + b.output + b.cacheRead + b.cacheCreate - (a.input + a.output + a.cacheRead + a.cacheCreate));
    };
    const byDay = group((r) => r.day, "day").sort((a, b) => a.day.localeCompare(b.day));
    const status = await readLive(statusDir(this.env), undefined).catch(() => null);
    const total = bucket(inWindow);
    return {
      machine: opts.machine,
      at: new Date(now).toISOString(),
      days,
      since,
      today: bucket(inWindow.filter((r) => r.day === today)),
      total,
      byDay,
      byAgent: group((r) => r.agent, "agent"),
      byModel: group((r) => `${r.agent}|${r.model}`, "model", (r) => ({ agent: r.agent })).map((m) => ({ ...m, model: m.model.slice(m.model.indexOf("|") + 1) })),
      byRepo: group((r) => r.repo, "repo"),
      byWorktree: group((r) => r.worktree, "worktree", (r) => ({ repo: r.repo })).slice(0, 50),
      unpriced: [...unpriced].sort(),
      limits: limitsOf(status),
    };
  }
}

export interface Bucket extends Counts {
  /** What the same tokens would cost at the API's list prices: an estimate, not a bill. */
  costUsd: number;
}

export interface UsageSummary {
  machine?: string;
  at: string;
  days: number;
  since: string;
  today: Bucket;
  total: Bucket;
  byDay: ({ day: string } & Bucket)[];
  byAgent: ({ agent: string } & Bucket)[];
  byModel: ({ model: string; agent: string } & Bucket)[];
  byRepo: ({ repo: string } & Bucket)[];
  byWorktree: ({ worktree: string; repo: string } & Bucket)[];
  /** Models with no known price: their tokens are counted, their cost is not. */
  unpriced: string[];
  /** Claude Code's plan limit windows, as its status line last reported them. */
  limits?: LiveStatus["limits"] & { at?: number };
}

function limitsOf(status: LiveStatus | null): UsageSummary["limits"] {
  const l = status?.limits;
  if (!l || !(l.fiveHour || l.sevenDay || l.spend)) return undefined;
  return { ...l, ...(status?.at ? { at: status.at } : {}) };
}
