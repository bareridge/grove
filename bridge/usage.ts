// Usage across agents: tokens, cache hits and an API-equivalent cost, read from the
// transcripts the agents already write (Claude Code's JSONL files, OpenCode's database,
// Antigravity's conversation databases: usage-agy.ts).
// A transcript file keeps the offset it was read to, and only the bytes after it are read
// (of a changed Antigravity database the recent rows are read, and all of it now and then);
// the counts (one row per day, agent, model, worktree and account) and those places are kept
// in one file, so a restart picks up where it left off.
//
// A count belongs to the account whose state folder it was read from (chat/accounts.ts),
// else to the agent's own sign-in.
import { Database } from "bun:sqlite";
import { mkdirSync, renameSync, writeFileSync } from "node:fs";
import { mkdir, open, readdir, readFile, rename, stat, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { AccountFolders } from "./chat/accounts";
import { agyRoots } from "./chat/agy";
import { claudeProjectsDirs } from "./chat/claude";
import { openCodeDb } from "./chat/opencode";
import { agyConversations, readAgyConversation, type AgyCache } from "./usage-agy";
import { priceFor, type Prices } from "./usage-prices";
import { readAccountLimits, readAgyQuota, readLive, statusDir, type AccountLimits, type LiveStatus } from "./status";

/** How many days of counts are kept, and the most a summary can ask for. */
export const RETENTION_DAYS = 90;
/** The least time between two writes of the state file. */
export const SAVE_EVERY_MS = 60_000;
/** The longest an Antigravity conversation goes on recent rows alone before all of it is read again. */
export const AGY_FULL_EVERY_MS = 600_000;
/** The account name of an agent's own sign-in. */
export const OWN_ACCOUNT = "default";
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
  /** A configured account's name; left out for the agent's own sign-in. */
  account?: string;
}

type Row = Counts & { day: string; agent: string; model: string; repo: string; worktree: string; account?: string };

interface FileState {
  offset: number;
  cwd?: string;
  /** Whose folder the file is in ("" the agent's own); absent in a state saved before accounts were told apart. */
  account?: string;
  /** The last response counted from this file: its lines repeat while it streams, so a repeat replaces it. */
  last?: Sample;
}

interface Saved {
  v: 1;
  rows: Row[];
  /** The rows of configured accounts, apart so that a bridge from before them can't mix them into `rows`. */
  accountRows?: Row[];
  files: Record<string, FileState>;
  seen: Record<string, string>;
  openCode?: { since: number; msgs: Record<string, Sample> };
  agy?: { dbs: Record<string, string>; msgs: Record<string, Sample> };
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
  /** Antigravity: what each database looked like when last read, and every response counted. */
  private agyDbs = new Map<string, string>();
  private agyMsgs = new Map<string, Sample>();
  /** The databases read since this bridge started; `partial` since the time all of one was last read. */
  private agyReads = new Map<string, { cache: AgyCache; fullAt: number; partial: boolean }>();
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
        for (const r of [...s.rows, ...(s.accountRows ?? [])]) this.rows.set(this.key(r), r);
        for (const [p, f] of Object.entries(s.files)) this.files.set(p, f);
        for (const [id, day] of Object.entries(s.seen)) this.seen.set(id, day);
        this.ocSince = s.openCode?.since ?? 0;
        for (const [id, m] of Object.entries(s.openCode?.msgs ?? {})) this.ocMsgs.set(id, m);
        for (const [p, sig] of Object.entries(s.agy?.dbs ?? {})) this.agyDbs.set(p, sig);
        for (const [id, m] of Object.entries(s.agy?.msgs ?? {})) this.agyMsgs.set(id, m);
      } catch {}
    })());
  }

  /** The state as it is saved, with what fell out of retention dropped. */
  private snapshot(): string {
    const cutoff = dayOf(this.now() - RETENTION_DAYS * DAY_MS);
    for (const [k, r] of this.rows) if (r.day < cutoff) this.rows.delete(k);
    for (const [id, d] of this.seen) if (d < cutoff) this.seen.delete(id);
    for (const [id, m] of this.ocMsgs) if (m.day < cutoff) this.ocMsgs.delete(id);
    for (const [id, m] of this.agyMsgs) if (m.day < cutoff) this.agyMsgs.delete(id);
    const rows = [...this.rows.values()];
    const saved: Saved = {
      v: 1,
      rows: rows.filter((r) => !r.account),
      accountRows: rows.filter((r) => r.account),
      files: Object.fromEntries(this.files),
      seen: Object.fromEntries(this.seen),
      openCode: { since: this.ocSince, msgs: Object.fromEntries(this.ocMsgs) },
      // One read only in part isn't remembered as read: after a restart all of it is read.
      agy: { dbs: Object.fromEntries([...this.agyDbs].filter(([p]) => !this.agyReads.get(p)?.partial)), msgs: Object.fromEntries(this.agyMsgs) },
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

  private key = (r: { day: string; agent: string; model: string; worktree: string; account?: string }) => `${r.day}|${r.agent}|${r.model}|${r.worktree}|${r.account ?? ""}`;

  private add(s: Sample, sign: 1 | -1) {
    const k = this.key(s);
    const row = this.rows.get(k) ?? { day: s.day, agent: s.agent, model: s.model, repo: s.repo, worktree: s.worktree, ...(s.account ? { account: s.account } : {}), ...zero() };
    row.input += sign * s.input;
    row.output += sign * s.output;
    row.cacheRead += sign * s.cacheRead;
    row.cacheCreate += sign * s.cacheCreate;
    row.responses += sign;
    if (row.responses || row.input || row.output || row.cacheRead || row.cacheCreate) this.rows.set(k, row);
    else this.rows.delete(k);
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
      // It stays on the account it is counted on.
      const merged = { ...s, account: prev.account, input: Math.max(prev.input, s.input), output: Math.max(prev.output, s.output), cacheRead: Math.max(prev.cacheRead, s.cacheRead), cacheCreate: Math.max(prev.cacheCreate, s.cacheCreate) };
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

  private async readFile(path: string, mtime: number, account: string) {
    let state = this.files.get(path);
    const size = (await stat(path)).size;
    if (!state) {
      // A file untouched for longer than the window has nothing to count.
      if (this.tooOld(dayOf(mtime))) return;
      state = { offset: 0, account };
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
          if (s) this.countFromFile(state, state.account ? { ...s, account: state.account } : s);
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

  /**
   * A file in an account's folder that was read before accounts were told apart: what it
   * counted moves from the agent's own rows to the account's. What files since deleted
   * counted stays where it is, since nothing says whose it was.
   */
  private async reattribute(path: string, state: FileState, account: string, mtime: number, moved: Map<string, string>) {
    const found = new Map<string, Sample>();
    const read: FileState = { offset: 0 };
    const text = (await readFile(path)).subarray(0, state.offset).toString("utf8");
    for (const l of text.split("\n")) {
      if (!l.includes('"usage"') && !l.includes('"cwd"')) continue;
      let line: any;
      try {
        line = JSON.parse(l);
      } catch {
        continue;
      }
      const s = this.claudeSample(line, read, mtime);
      if (!s) continue;
      const prev = found.get(s.id);
      if (!prev) found.set(s.id, s);
      else for (const k of ["input", "output", "cacheRead", "cacheCreate"] as const) prev[k] = Math.max(prev[k], s[k]);
    }
    for (const s of found.values()) {
      if (moved.has(s.id) || !this.seen.has(s.id)) continue;
      const own = this.rows.get(this.key(s));
      if (!own || own.responses <= 0) continue;
      moved.set(s.id, account);
      const part = { ...s, input: Math.min(s.input, own.input), output: Math.min(s.output, own.output), cacheRead: Math.min(s.cacheRead, own.cacheRead), cacheCreate: Math.min(s.cacheCreate, own.cacheCreate) };
      this.add(part, -1);
      this.add({ ...part, account }, 1);
    }
    // A file whose last response moved says so, in this folder or another (a copied transcript);
    // one that didn't move stays where it was.
    for (const { last } of this.files.values()) {
      const to = last && moved.get(last.id);
      if (to) last!.account = to;
    }
  }

  private async scanClaude(accounts: AccountFolders | undefined) {
    const own = new Set(claudeProjectsDirs(this.env));
    const names = new Map((accounts?.claude ?? []).map((dir) => [join(dir, "projects"), accounts?.names?.[dir] ?? ""]));
    const moved = new Map<string, string>();
    for (const root of claudeProjectsDirs(this.env, accounts)) {
      const account = own.has(root) ? "" : ownName(names.get(root));
      for (const f of await this.claudeFiles(root)) {
        const known = this.files.get(f.path);
        try {
          if (known && known.account === undefined) {
            if (account && known.offset > 0) await this.reattribute(f.path, known, account, f.mtime, moved);
            known.account = account;
            this.dirty = true;
          }
          // Unchanged since it was last read: nothing to open.
          if (known && f.mtime < this.lastScan - 2000 && known.offset > 0) continue;
          await this.readFile(f.path, f.mtime, account);
        } catch {}
      }
    }
  }

  private async scanAgy(accounts: AccountFolders | undefined) {
    const roots = new Map<string, string>();
    for (const root of agyRoots(this.env)) roots.set(root, "");
    for (const root of accounts?.agy ?? []) if (!roots.has(root)) roots.set(root, ownName(accounts?.names?.[root]));
    const found = new Set<string>();
    for (const [root, account] of roots) {
      for (const f of await agyConversations(root)) {
        found.add(f.path);
        const read = this.agyReads.get(f.path);
        const due = !!read && this.now() - read.fullAt >= AGY_FULL_EVERY_MS;
        if ((this.agyDbs.get(f.path) === f.sig && !(due && read.partial)) || this.tooOld(dayOf(f.mtime))) {
          // Its next read is a full one anyway, so what was parsed needn't be kept.
          if (due && !read.partial) this.agyReads.delete(f.path);
          continue;
        }
        // Let what else the bridge is doing run: the first read goes through every conversation.
        await new Promise((r) => setImmediate(r));
        const conversation = readAgyConversation(f.path, due ? undefined : read?.cache);
        if (!conversation) continue;
        const { cache, full } = conversation;
        this.agyReads.set(f.path, { cache, fullAt: full ? this.now() : read!.fullAt, partial: !full });
        const place = placeOf(conversation.cwd, this.devRoot);
        for (const { at, ...r } of conversation.responses) {
          // A response already counted keeps its day, place and account (a copied conversation
          // is not counted again); a rewritten record replaces its numbers.
          const prev = this.agyMsgs.get(r.id);
          const s: Sample = prev
            ? { ...prev, model: r.model, input: r.input, output: r.output, cacheRead: r.cacheRead }
            : { ...r, day: dayOf(at), agent: "agy", ...place, cacheCreate: 0, ...(account ? { account } : {}) };
          if (this.tooOld(s.day)) continue;
          if (prev) {
            if (prev.model === s.model && prev.input === s.input && prev.output === s.output && prev.cacheRead === s.cacheRead) continue;
            this.add(prev, -1);
          }
          this.add(s, 1);
          this.agyMsgs.set(s.id, s);
        }
        this.agyDbs.set(f.path, f.sig);
        this.dirty = true;
      }
    }
    // Deleted conversations are forgotten; what they counted stays (`agyMsgs`).
    for (const path of this.agyDbs.keys()) {
      if (found.has(path)) continue;
      this.agyDbs.delete(path);
      this.agyReads.delete(path);
      this.dirty = true;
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
      const accounts = await this.accounts?.();
      await this.scanClaude(accounts);
      this.scanOpenCode();
      await this.scanAgy(accounts);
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
    const byAccount = await this.byAccount(inWindow, today, bucket);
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
      ...(byAccount.length ? { byAccount } : {}),
    };
  }

  /** Per agent and account, for the agents used on more than one account in the window. */
  private async byAccount(rows: Row[], today: string, bucket: (rows: Row[]) => Bucket): Promise<AccountUsage[]> {
    const agents = new Map<string, Map<string, Row[]>>();
    for (const r of rows) {
      const accounts = agents.get(r.agent) ?? new Map<string, Row[]>();
      const account = r.account ?? OWN_ACCOUNT;
      accounts.set(account, [...(accounts.get(account) ?? []), r]);
      agents.set(r.agent, accounts);
    }
    const split = [...agents].filter(([, accounts]) => accounts.size > 1);
    if (!split.length) return [];
    const folders = await this.accounts?.();
    const out: AccountUsage[] = [];
    for (const [agent, accounts] of split) {
      for (const [account, mine] of accounts) {
        const limits = await this.accountLimits(agent, account, folders);
        out.push({ agent, account, name: account === OWN_ACCOUNT ? "Default" : account, ...bucket(mine), today: bucket(mine.filter((r) => r.day === today)), ...(limits ? { limits } : {}) });
      }
    }
    const tokens = (b: Counts) => b.input + b.output + b.cacheRead + b.cacheCreate;
    return out.sort((a, b) => a.agent.localeCompare(b.agent) || tokens(b) - tokens(a));
  }

  /** An account's plan limits, as far as its agent's status line has saved them. */
  private async accountLimits(agent: string, account: string, folders: AccountFolders | undefined): Promise<AccountLimits | undefined> {
    if (agent !== "claude" && agent !== "agy") return undefined;
    const home = this.env.HOME || homedir();
    const dirs =
      account === OWN_ACCOUNT
        ? agent === "agy" ? agyRoots(this.env) : [this.env.CLAUDE_CONFIG_DIR || join(home, ".claude")]
        : (folders?.[agent] ?? []).filter((d) => folders?.names?.[d] === account);
    for (const dir of dirs) {
      const limits = agent === "agy" ? await readAgyQuota(dir) : await readAccountLimits(statusDir(this.env), dir);
      if (limits) return limits;
    }
    return undefined;
  }
}

/** A configured account's name, "" for one that stands for the agent's own sign-in. */
const ownName = (name: string | undefined) => (!name || name === OWN_ACCOUNT ? "" : name);

export interface Bucket extends Counts {
  /** What the same tokens would cost at the API's list prices: an estimate, not a bill. */
  costUsd: number;
}

export type AccountUsage = { agent: string; account: string; name: string; today: Bucket; limits?: AccountLimits } & Bucket;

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
  /** Only for agents used on more than one account in the window. */
  byAccount?: AccountUsage[];
}

function limitsOf(status: LiveStatus | null): UsageSummary["limits"] {
  const l = status?.limits;
  if (!l || !(l.fiveHour || l.sevenDay || l.spend)) return undefined;
  return { ...l, ...(status?.at ? { at: status.at } : {}) };
}
