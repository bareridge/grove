// Antigravity's token counts, read (read-only) from its conversation databases:
// <root>/conversations/<id>.db. Google doesn't document them; what is read here was checked
// against real ones, and a record that doesn't look as expected is skipped, never guessed.
//
//   steps.metadata          a protobuf per step; a model call's carries
//     1.1                   when the step was created (Unix seconds)
//     9                     that call's usage: 2 input not from the cache, 3 output,
//                           5 input from the cache, 9 thinking and 10 answer (3 = 9 + 10),
//                           11 the response's id
//   gen_metadata.data       per response: 1.4 the same usage, 1.19 the model's name
//   trajectory_metadata_blob  1.1 the workspace, a file:// URI
//
// The steps are read for the counts because they have the time, and also the calls
// gen_metadata has no row for (compacting a conversation).
import { Database } from "bun:sqlite";
import { statSync } from "node:fs";
import { readdir, stat } from "node:fs/promises";
import { join } from "node:path";

export interface AgyResponse {
  id: string;
  /** Milliseconds. */
  at: number;
  model: string;
  input: number;
  output: number;
  cacheRead: number;
}

type Value = number | Uint8Array;

/** A protobuf message's fields by number; fixed-width ones are passed over. Throws on anything else. */
export function protoFields(buf: Uint8Array): Map<number, Value[]> {
  const out = new Map<number, Value[]>();
  let i = 0;
  const varint = () => {
    let x = 0;
    for (let shift = 0; shift < 70; shift += 7) {
      if (i >= buf.length) break;
      const c = buf[i++];
      x += (c & 127) * 2 ** shift;
      if (c < 128) return x;
    }
    throw new Error("bad varint");
  };
  while (i < buf.length) {
    const key = varint();
    const field = Math.floor(key / 8);
    const wire = key % 8;
    let value: Value | undefined;
    if (wire === 0) value = varint();
    else if (wire === 1) i += 8;
    else if (wire === 5) i += 4;
    else if (wire === 2) {
      const n = varint();
      value = buf.subarray(i, i + n);
      i += n;
    } else throw new Error("unknown wire type");
    if (!field || i > buf.length) throw new Error("not a message");
    if (value !== undefined) out.get(field)?.push(value) ?? out.set(field, [value]);
  }
  return out;
}

const bytes = (m: Map<number, Value[]>, f: number) => {
  const v = m.get(f)?.[0];
  return v instanceof Uint8Array ? v : undefined;
};
const message = (m: Map<number, Value[]>, f: number) => {
  const b = bytes(m, f);
  return b && protoFields(b);
};
const text = (m: Map<number, Value[]>, f: number) => {
  const b = bytes(m, f);
  return b ? new TextDecoder().decode(b) : "";
};
/** A count: absent is 0 (protobuf leaves zeros out), another type is not a count. */
const count = (m: Map<number, Value[]>, f: number) => {
  const v = m.get(f)?.[0];
  if (v === undefined) return 0;
  if (typeof v !== "number" || !Number.isSafeInteger(v)) throw new Error("not a count");
  return v;
};

interface Step {
  id: string;
  at: number;
  number: number;
  input: number;
  output: number;
  cacheRead: number;
}

function stepUsage(metadata: Uint8Array): Step | null {
  const m = protoFields(metadata);
  const u = message(m, 9);
  if (!u) return null;
  const id = text(u, 11);
  const input = count(u, 2);
  const output = count(u, 3);
  const cacheRead = count(u, 5);
  // A call that failed has no counts.
  if (!id || !(input || output || cacheRead)) return null;
  // Output is thinking plus answer in every record seen; where it isn't, these fields mean something else now.
  if (output !== count(u, 9) + count(u, 10)) return null;
  const time = message(m, 1);
  const at = time ? count(time, 1) * 1000 : 0;
  if (at < Date.UTC(2024, 0, 1)) return null;
  return { id, at, number: count(u, 1), input, output, cacheRead };
}

const MODEL = /^[\w.:/-]{1,100}$/;

interface Gen {
  id: string;
  number: number;
  name: string;
}

function genModel(data: Uint8Array): Gen | null {
  const gen = message(protoFields(data), 1);
  const usage = gen && message(gen, 4);
  const name = gen ? text(gen, 19) : "";
  if (!usage || !MODEL.test(name)) return null;
  return { id: text(usage, 11), number: count(usage, 1), name };
}

/** The model of each response, and the name each model number stands for where the database has only one. */
function models(gens: Iterable<Gen>) {
  const byId = new Map<string, string>();
  const byNumber = new Map<number, Set<string>>();
  for (const g of gens) {
    byId.set(g.id, g.name);
    byNumber.set(g.number, (byNumber.get(g.number) ?? new Set()).add(g.name));
  }
  return (s: Step) => {
    const names = byNumber.get(s.number);
    return byId.get(s.id) ?? (names?.size === 1 ? [...names][0] : "unknown");
  };
}

/** The folder a conversation runs in. */
function workspace(db: Database): string | undefined {
  try {
    const row = db.query("SELECT data FROM trajectory_metadata_blob LIMIT 1").get() as { data: unknown } | null;
    if (!(row?.data instanceof Uint8Array)) return undefined;
    const first = message(protoFields(row.data), 1);
    const uri = first ? text(first, 1) : "";
    if (!uri.startsWith("file://")) return undefined;
    // "file:///C:/dev/..." on Windows.
    return decodeURIComponent(uri.slice("file://".length)).replace(/^\/([A-Za-z]:)/, "$1");
  } catch {
    return undefined;
  }
}

/**
 * How many of the last rows are read again. A call's counts are written when it ends, on a row
 * near the end; agy also rewrites older rows, but not their counts (seen on a live one).
 */
export const RECENT_ROWS = 256;

/** What was read of a conversation, so that the next read only has to look at its end. */
export interface AgyCache {
  /** The file: another one in its place is read from the start. */
  ino: number;
  steps: Map<number, Step>;
  gens: Map<number, Gen>;
  /** The last row of each table. */
  lastStep: number;
  lastGen: number;
  /** When the step row the next read starts at was made: another one there means the history was rewritten. */
  anchor: string;
}

/** What says a step row is still the one it was: its type and when it was made. */
function identity(db: Database, idx: number): string {
  const row = db.query("SELECT step_type AS type, metadata FROM steps WHERE idx = ?").get(idx) as { type: number; metadata: unknown } | null;
  if (!(row?.metadata instanceof Uint8Array)) return "";
  try {
    const time = bytes(protoFields(row.metadata), 1);
    return time ? `${row.type}:${Buffer.from(time).toString("hex")}` : "";
  } catch {
    return "";
  }
}

const lastRow = (db: Database, table: "steps" | "gen_metadata") => (db.query(`SELECT max(idx) AS n FROM ${table}`).get() as { n: number | null }).n ?? -1;

/** `rows` with everything from `from` on replaced by what the table now holds there. */
function reread<T>(old: Map<number, T> | undefined, db: Database, sql: string, from: number, parse: (data: Uint8Array) => T | null) {
  const rows = old ? new Map(old) : new Map<number, T>();
  for (const idx of rows.keys()) if (idx >= from) rows.delete(idx);
  for (const row of db.query(sql).iterate(from) as Iterable<{ idx: number; data: unknown }>) {
    if (!(row.data instanceof Uint8Array)) continue;
    try {
      const v = parse(row.data);
      if (v) rows.set(row.idx, v);
    } catch {}
  }
  return rows;
}

/**
 * A conversation's model calls; null when the database couldn't be read (it is tried again).
 * With the `cache` of an earlier read, only the recent rows are read, unless the history under
 * them is no longer what it was; `full` says that every row was read.
 */
export function readAgyConversation(path: string, cache?: AgyCache): { cwd?: string; responses: AgyResponse[]; cache: AgyCache; full: boolean } | null {
  let db: Database | null = null;
  try {
    const { ino } = statSync(path);
    db = new Database(path, { readonly: true });
    db.exec("PRAGMA busy_timeout = 500");
    // One view of the database for all the reads, while agy writes to it.
    db.exec("BEGIN");
    const lastStep = lastRow(db, "steps");
    const from = cache ? Math.max(0, cache.lastStep - RECENT_ROWS) : 0;
    const known = cache && cache.ino === ino && lastStep >= cache.lastStep && cache.anchor && identity(db, from) === cache.anchor ? cache : undefined;
    const steps = reread(known?.steps, db, "SELECT idx, metadata AS data FROM steps WHERE idx >= ? ORDER BY idx", known ? from : 0, stepUsage);
    let gens = new Map<number, Gen>();
    let lastGen = -1;
    try {
      const last = lastRow(db, "gen_metadata");
      gens = reread(known?.gens, db, "SELECT idx, data FROM gen_metadata WHERE idx >= ? ORDER BY idx", known ? Math.max(0, Math.min(known.lastGen, lastGen) - RECENT_ROWS) : 0, genModel);
      lastGen = last; // only once they were read: else the next read starts at the beginning
    } catch {}
    const modelOf = models(gens.values());
    return {
      cwd: steps.size ? workspace(db) : undefined,
      responses: [...steps.values()].map((s) => ({ id: s.id, at: s.at, model: modelOf(s), input: s.input, output: s.output, cacheRead: s.cacheRead })),
      cache: { ino, steps, gens, lastStep, lastGen, anchor: identity(db, Math.max(0, lastStep - RECENT_ROWS)) },
      full: !known,
    };
  } catch {
    return null;
  } finally {
    db?.close();
  }
}

/** The conversation databases under a state folder, each with what changes when agy writes to it. */
export async function agyConversations(root: string): Promise<{ path: string; mtime: number; sig: string }[]> {
  const dir = join(root, "conversations");
  let names: string[] = [];
  try {
    names = await readdir(dir);
  } catch {
    return [];
  }
  const out = [];
  for (const n of names) {
    if (!n.endsWith(".db")) continue;
    const path = join(dir, n);
    try {
      const db = await stat(path);
      const wal = await stat(`${path}-wal`).catch(() => null);
      out.push({ path, mtime: Math.max(db.mtimeMs, wal?.mtimeMs ?? 0), sig: `${db.mtimeMs}:${db.size}:${wal?.mtimeMs ?? 0}:${wal?.size ?? 0}` });
    } catch {}
  }
  return out;
}
