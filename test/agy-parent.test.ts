// An Antigravity subagent's conversation is followed up to the one that started it
// (bridge/chat/agyparent.ts), against made-up databases of agy's shape.
import { afterEach, beforeEach, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { agyTranscriptPath, locateAgy } from "../bridge/chat/agy";
import { AGY_PARENT_TTL_MS, agyConversation, agyTopSession } from "../bridge/chat/agyparent";

let home: string;
let root: string;
const id = (name: string) => `${name}-0000-4000-8000`;
const TOP = id("top");
const SUB = id("sub");
const NESTED = id("nested");

/** A state folder whose database has these [conversation, parent] rows. */
function summaries(folder: string, rows: [string, string][]) {
  mkdirSync(folder, { recursive: true });
  const db = new Database(join(folder, "conversation_summaries.db"));
  db.exec("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id text PRIMARY KEY, parent_conversation_id text NOT NULL DEFAULT '')");
  const add = db.prepare("INSERT INTO conversation_summaries VALUES (?, ?)");
  for (const r of rows) add.run(...r);
  add.finalize();
  db.close();
}

function transcript(folder: string, conversation: string) {
  const path = agyTranscriptPath(folder, conversation);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, "");
  return path;
}

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "agy-parent-"));
  root = join(home, ".gemini", "antigravity-cli");
});
afterEach(() => rmSync(home, { recursive: true, force: true }));

test("a subagent, a nested one and a top-level one", () => {
  summaries(root, [[TOP, ""], [SUB, TOP], [NESTED, SUB]]);
  for (const c of [TOP, SUB, NESTED]) expect(agyConversation([root], c)?.top).toBe(TOP);
});

test("no database, a broken one, another layout, no row and a loop change nothing", () => {
  expect(agyConversation([join(home, "none")], SUB)).toBeNull();
  const broken = join(home, "broken");
  mkdirSync(broken);
  writeFileSync(join(broken, "conversation_summaries.db"), "not a database");
  expect(agyConversation([broken], SUB)).toBeNull();
  const other = join(home, "other");
  mkdirSync(other);
  const db = new Database(join(other, "conversation_summaries.db"));
  db.exec("CREATE TABLE conversation_summaries (conversation_id text)");
  db.close();
  expect(agyConversation([other], SUB)).toBeNull();
  summaries(root, [[SUB, NESTED], [NESTED, SUB]]);
  expect(agyConversation([root], SUB)).toBeNull();
  expect(agyConversation([root], TOP)).toBeNull();
});

test("a row written late is found once the short cache passes", () => {
  summaries(root, []);
  expect(agyConversation([root], SUB, 0)).toBeNull();
  summaries(root, [[SUB, TOP]]);
  expect(agyConversation([root], SUB, 1)).toBeNull();
  expect(agyConversation([root], SUB, AGY_PARENT_TTL_MS)?.top).toBe(TOP);
});

test("the chat reads the parent's transcript, by id and by path, in each account's folder", async () => {
  const account = join(home, "account", "antigravity-cli");
  summaries(account, [[TOP, ""], [SUB, TOP]]);
  const want = transcript(account, TOP);
  const sub = transcript(account, SUB);
  const env = { HOME: home };
  const accounts = { agy: [account], claude: [] };
  expect((await locateAgy({ sessionId: SUB, env, accounts }))?.path).toBe(want);
  expect((await locateAgy({ sessionPath: sub, env, accounts }))?.path).toBe(want);
  // Under bwrap the path herdr gives is the sandbox's, in the person's own folder.
  expect((await locateAgy({ sessionPath: agyTranscriptPath(root, SUB), env, accounts }))?.path).toBe(want);
});

test("without the parent's transcript the reported conversation is shown", async () => {
  summaries(root, [[TOP, ""], [SUB, TOP]]);
  const sub = transcript(root, SUB);
  expect((await locateAgy({ sessionId: SUB, env: { HOME: home } }))?.path).toBe(sub);
});

test("a pane's session is the top-level conversation", async () => {
  summaries(root, [[TOP, ""], [SUB, TOP]]);
  const session = { source: "herdr:agy", agent: "agy", kind: "id" as const, value: SUB };
  let asked = 0;
  const accounts = async () => (asked++, []);
  expect((await agyTopSession(session, [root], accounts)).value).toBe(TOP);
  expect(asked).toBe(0);
  const path = { ...session, kind: "path" as const, value: agyTranscriptPath(root, SUB) };
  expect((await agyTopSession(path, [root], accounts)).value).toBe(agyTranscriptPath(root, TOP));
});
