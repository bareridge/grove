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

/** The model of each response, and the name each model number stands for where the database has only one. */
function models(db: Database) {
  const byId = new Map<string, string>();
  const byNumber = new Map<number, Set<string>>();
  try {
    for (const row of db.query("SELECT data FROM gen_metadata").iterate() as Iterable<{ data: unknown }>) {
      if (!(row.data instanceof Uint8Array)) continue;
      try {
        const gen = message(protoFields(row.data), 1);
        const usage = gen && message(gen, 4);
        const name = gen ? text(gen, 19) : "";
        if (!usage || !MODEL.test(name)) continue;
        byId.set(text(usage, 11), name);
        const n = count(usage, 1);
        byNumber.set(n, (byNumber.get(n) ?? new Set()).add(name));
      } catch {}
    }
  } catch {}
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

/** A conversation's model calls; null when the database couldn't be read (it is tried again). */
export function readAgyConversation(path: string): { cwd?: string; responses: AgyResponse[] } | null {
  let db: Database | null = null;
  try {
    db = new Database(path, { readonly: true });
    db.exec("PRAGMA busy_timeout = 500");
    const steps: Step[] = [];
    for (const row of db.query("SELECT metadata FROM steps ORDER BY idx").iterate() as Iterable<{ metadata: unknown }>) {
      if (!(row.metadata instanceof Uint8Array)) continue;
      try {
        const s = stepUsage(row.metadata);
        if (s) steps.push(s);
      } catch {}
    }
    if (!steps.length) return { responses: [] };
    const modelOf = models(db);
    return { cwd: workspace(db), responses: steps.map(({ number, ...s }) => ({ ...s, model: modelOf({ ...s, number }) })) };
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
