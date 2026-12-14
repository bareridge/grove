// OpenCode 2.x session rows in the real shape (session_message: id, type, seq,
// time_updated, data = the message without id and type), with made-up content.
import { Database } from "bun:sqlite";

export const OC_SESSION = "ses_fixtureAAAAAAAAAAAAAAAAAA";

export const ocMessages: { id: string; type: string; seq: number; data: any }[] = [
  { id: "msg_0001aaaaaaaaaaaaaaaaaaaaaa", type: "user", seq: 1, data: { time: { created: 1764900000000 }, text: "List the files" } },
  {
    id: "msg_0002aaaaaaaaaaaaaaaaaaaaaa",
    type: "assistant",
    seq: 2,
    data: {
      time: { created: 1764900001000, completed: 1764900002000 },
      agent: "build",
      model: { id: "example-model", providerID: "example" },
      content: [
        { type: "reasoning", text: "I should run ls", time: { created: 1764900001000 } },
        { type: "text", text: "Let me look." },
        {
          type: "tool",
          id: "call_1",
          name: "bash",
          state: { status: "completed", input: { command: "ls", description: "List files" }, content: [{ type: "text", text: "a.txt\nb.txt" }], metadata: { exit: 0 } },
          time: { created: 1764900001500, completed: 1764900001800 },
        },
        {
          type: "tool",
          id: "call_2",
          name: "edit",
          state: { status: "error", input: { filePath: "src/a.ts", oldString: "x", newString: "y" }, error: { type: "tool", message: "File not found" } },
          time: { created: 1764900001900 },
        },
      ],
      finish: "tool-calls",
      cost: 0.01,
      tokens: { input: 100, output: 20, reasoning: 5, cache: { read: 1000, write: 50 } },
    },
  },
  {
    id: "msg_0003aaaaaaaaaaaaaaaaaaaaaa",
    type: "shell",
    seq: 3,
    data: { time: { created: 1764900003000, completed: 1764900003500 }, shellID: "sh_1", command: "echo hi", status: "exited", exit: 0, output: { output: "hi\n", cursor: 3, size: 3, truncated: false } },
  },
  {
    id: "msg_0004aaaaaaaaaaaaaaaaaaaaaa",
    type: "synthetic",
    seq: 4,
    data: { metadata: { source: "shell", shellID: "sh_1" }, time: { created: 1764900003600 }, text: "The following shell command was executed by the user: …" },
  },
  { id: "msg_0005aaaaaaaaaaaaaaaaaaaaaa", type: "idle", seq: 5, data: { time: { created: 1764900004000 }, outcome: "failed", error: { type: "provider.no-route", message: "Model unavailable" } } },
];

/** A database with OpenCode's tables (the columns the bridge reads) and the fixture session. */
export function makeOpenCodeDb(path: string) {
  const db = new Database(path, { create: true });
  db.exec("PRAGMA journal_mode = WAL");
  db.exec(`CREATE TABLE session_v2 (id text PRIMARY KEY, directory text NOT NULL);
    CREATE TABLE session_message (id text PRIMARY KEY, session_id text NOT NULL, type text NOT NULL, seq integer NOT NULL, time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
    CREATE TABLE session_part (message_id text NOT NULL, session_id text NOT NULL, ordinal integer NOT NULL, type text NOT NULL, call_id text, time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL, PRIMARY KEY (message_id, ordinal));
    CREATE TABLE session_inbox (id text PRIMARY KEY, session_id text NOT NULL, type text NOT NULL, payload text NOT NULL, delivery text NOT NULL, wake_on_restart integer DEFAULT 0 NOT NULL, enqueued_seq integer NOT NULL, time_created integer NOT NULL);`);
  db.query("INSERT INTO session_v2 VALUES (?, ?)").run(OC_SESSION, "/home/me/api");
  for (const m of ocMessages) putMessage(db, m.id, m.type, m.seq, m.data, m.data.time.created);
  return db;
}

export function putMessage(db: Database, id: string, type: string, seq: number, data: any, updated: number) {
  db.query("INSERT OR REPLACE INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)").run(id, OC_SESSION, type, seq, data.time?.created ?? updated, updated, JSON.stringify(data));
}
