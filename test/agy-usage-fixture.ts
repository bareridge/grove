// A made-up agy conversation database in the real shape: protobuf records in `steps`,
// `gen_metadata` and `trajectory_metadata_blob` (bridge/usage-agy.ts).
import { Database } from "bun:sqlite";

type Field = [number, number | string | Field[]];

const varint = (n: number) => {
  const out: number[] = [];
  while (n >= 128) {
    out.push((n % 128) | 128);
    n = Math.floor(n / 128);
  }
  return [...out, n];
};

export const proto = (fields: Field[]): Uint8Array =>
  new Uint8Array(
    fields.flatMap(([field, value]) => {
      if (typeof value === "number") return [...varint(field * 8), ...varint(value)];
      const b = typeof value === "string" ? new TextEncoder().encode(value) : proto(value);
      return [...varint(field * 8 + 2), ...varint(b.length), ...b];
    }),
  );

export interface AgyCall {
  id: string;
  at: string;
  input?: number;
  cacheRead?: number;
  thinking?: number;
  answer?: number;
  /** The output total, when it shouldn't be thinking + answer. */
  output?: number;
  model?: string;
  number?: number;
  /** A call compacting the conversation has no gen_metadata row. */
  noGen?: boolean;
}

const usage = (c: AgyCall): Field[] => {
  const f: Field[] = [[1, c.number ?? 1467]];
  if (c.input) f.push([2, c.input]);
  const output = c.output ?? (c.thinking ?? 0) + (c.answer ?? 0);
  if (output) f.push([3, output]);
  if (c.cacheRead) f.push([5, c.cacheRead]);
  f.push([6, 24]);
  if (c.thinking) f.push([9, c.thinking]);
  if (c.answer) f.push([10, c.answer]);
  f.push([11, c.id]);
  return f;
};

export function makeAgyDb(path: string, cwd = "file:///home/me/dev/app/GH-1-Thing") {
  const db = new Database(path, { create: true });
  db.exec("PRAGMA journal_mode = WAL");
  db.exec("CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer NOT NULL DEFAULT 0, metadata blob)");
  db.exec("CREATE TABLE gen_metadata (idx integer PRIMARY KEY, data blob, size integer NOT NULL DEFAULT 0)");
  db.exec('CREATE TABLE trajectory_metadata_blob (id text PRIMARY KEY DEFAULT "main", data blob)');
  db.query("INSERT INTO trajectory_metadata_blob (data) VALUES (?)").run(proto([[1, [[1, cwd]]]]));
  return db;
}

export function putCall(db: Database, idx: number, c: AgyCall) {
  const time: Field[] = [[1, Date.parse(c.at) / 1000]];
  db.query("INSERT OR REPLACE INTO steps (idx, step_type, metadata) VALUES (?, ?, ?)").run(idx, c.noGen ? 23 : 15, proto([[1, time], [9, usage(c)]]));
  if (!c.noGen) db.query("INSERT OR REPLACE INTO gen_metadata (idx, data) VALUES (?, ?)").run(idx, proto([[1, [[4, usage(c)], [19, c.model ?? "gemini-4-neon"]]]]));
}
