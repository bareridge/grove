import { afterEach, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { parseAccountFolders, type AccountFolders } from "../bridge/chat/accounts";
import { agyQuota, readAgyQuota, saveStatus, summarize } from "../bridge/status";
import { AGY_FULL_EVERY_MS, Usage } from "../bridge/usage";
import { readAgyConversation, RECENT_ROWS } from "../bridge/usage-agy";
import { makeAgyDb, putCall } from "./agy-usage-fixture";

const NOW = Date.parse("2026-12-13T12:00:00Z");
const dirs: string[] = [];
const tmp = () => {
  const d = mkdtempSync(join(tmpdir(), "gb-usage-acct-"));
  dirs.push(d);
  return d;
};
afterEach(() => dirs.splice(0).forEach((d) => rmSync(d, { recursive: true, force: true })));

function setup() {
  const home = tmp();
  const agy = join(home, ".gemini", "antigravity-cli");
  const work = join(home, "accounts", "work", "antigravity-cli");
  const claudeWork = join(home, "accounts", "work", "claude");
  for (const d of [join(agy, "conversations"), join(work, "conversations")]) mkdirSync(d, { recursive: true });
  const env = { HOME: home, XDG_DATA_HOME: join(home, "data"), GM_STATUS_DIR: join(home, "status") };
  const folders: AccountFolders = { agy: [work], claude: [claudeWork], names: { [work]: "work", [claudeWork]: "work" } };
  const usage = (accounts: AccountFolders = folders) => new Usage({ env, devRoot: "/home/me/dev", dir: join(home, "usage"), now: () => NOW, accounts: async () => accounts });
  const db = (root: string, name = "c1") => makeAgyDb(join(root, "conversations", `${name}.db`));
  return { home, agy, work, claudeWork, env, folders, usage, db };
}

const claudeLine = (id: string, input: number) =>
  JSON.stringify({ type: "assistant", timestamp: "2026-12-13T09:00:00Z", cwd: "/home/me/dev/app/GH-1-Thing", message: { id, model: "claude-sonnet-5-5", content: [], usage: { input_tokens: input, output_tokens: 1 } } }) + "\n";

function claudeFile(dir: string, name: string, text: string) {
  const project = join(dir, "projects", "-home-me-dev-app-GH-1-Thing");
  mkdirSync(project, { recursive: true });
  appendFileSync(join(project, name), text);
}

describe("Antigravity usage", () => {
  test("counts each response once, on its day, with its model and worktree, the compacting calls too", async () => {
    const { agy, usage, db } = setup();
    const c = db(agy);
    putCall(c, 0, { id: "r1", at: "2026-12-12T23:00:00Z", input: 100, cacheRead: 1000, thinking: 20, answer: 30 });
    putCall(c, 1, { id: "r2", at: "2026-12-13T09:00:00Z", input: 10, answer: 5, model: "some-alias", number: 1537 });
    putCall(c, 2, { id: "r3", at: "2026-12-13T09:01:00Z", input: 7, answer: 1, noGen: true });
    putCall(c, 3, { id: "failed", at: "2026-12-13T09:02:00Z" });
    const s = await usage().summary({ force: true });
    expect(s.total).toMatchObject({ input: 117, output: 56, cacheRead: 1000, cacheCreate: 0, responses: 3 });
    expect(s.today.responses).toBe(2);
    expect(s.byAgent).toMatchObject([{ agent: "agy", responses: 3 }]);
    expect(s.byModel.map((m) => [m.model, m.responses])).toEqual([["gemini-4-neon", 2], ["some-alias", 1]]);
    expect(s.byWorktree).toMatchObject([{ worktree: "app/GH-1-Thing", repo: "app" }]);
    expect(s.unpriced).toEqual(["some-alias"]);
    expect(s.total.costUsd).toBeCloseTo((107 * 3 + 51 * 15 + 1000 * 0.15) / 1e6, 9);
    expect(s.byAccount).toBeUndefined();
    c.close();
  });

  test("a rewritten record replaces its numbers, a copied conversation adds nothing, across restarts", async () => {
    const { agy, usage, db } = setup();
    const c = db(agy);
    putCall(c, 0, { id: "r1", at: "2026-12-13T09:00:00Z", input: 100, answer: 1 });
    const u = usage();
    expect((await u.summary({ force: true })).total).toMatchObject({ input: 100, output: 1, responses: 1 });
    // agy is still writing: the database stays open, and the row changes.
    putCall(c, 0, { id: "r1", at: "2026-12-13T09:00:00Z", input: 100, answer: 500 });
    expect((await u.summary({ force: true })).total).toMatchObject({ input: 100, output: 500, responses: 1 });
    const copy = db(agy, "c2");
    putCall(copy, 0, { id: "r1", at: "2026-12-13T09:00:00Z", input: 100, answer: 500 });
    u.flushSync();
    expect((await usage().summary({ force: true })).total).toMatchObject({ input: 100, output: 500, responses: 1 });
    c.close();
    copy.close();
  });

  test("what doesn't look as expected is skipped, never guessed", async () => {
    const { agy, usage, db } = setup();
    const c = db(agy);
    putCall(c, 0, { id: "odd", at: "2026-12-13T09:00:00Z", input: 100, thinking: 2, answer: 3, output: 9 });
    c.query("INSERT INTO steps (idx, metadata) VALUES (1, ?)").run(new Uint8Array([0xff, 0xff, 0xff]));
    writeFileSync(join(agy, "conversations", "broken.db"), "not a database");
    expect((await usage().summary({ force: true })).total.responses).toBe(0);
    c.close();
  });
});

describe("reading only what is new in a conversation", () => {
  const at = "2026-12-13T09:00:00Z";
  const filled = () => {
    const x = setup();
    const c = x.db(x.agy);
    // In one transaction: a commit for each row takes seconds on Windows.
    c.transaction(() => {
      for (let i = 0; i < RECENT_ROWS * 3; i++) putCall(c, i, { id: `r${i}`, at, input: 1, answer: 1 });
    })();
    return { ...x, c, path: join(x.agy, "conversations", "c1.db") };
  };

  test("gives what a full read gives after added, late, rewritten and removed rows", () => {
    const { c, path } = filled();
    let cache = readAgyConversation(path)!.cache;
    const check = (full = false) => {
      const read = readAgyConversation(path, cache)!;
      expect(read.full).toBe(full);
      expect(read.responses).toEqual(readAgyConversation(path)!.responses);
      cache = read.cache;
      return read.responses;
    };
    const n = RECENT_ROWS * 3;
    // A call under way has no counts yet; they come to the same row. It has no gen_metadata row.
    putCall(c, n, { id: "new", at, noGen: true });
    expect(check()).toHaveLength(n);
    putCall(c, n, { id: "new", at, input: 5, noGen: true });
    expect(check().at(-1)).toMatchObject({ id: "new", input: 5, model: "gemini-4-neon" });
    // A second name for the same model number: which one the compacting call had is no longer known.
    putCall(c, n + 1, { id: "other", at, input: 2, model: "gemini-4-helium" });
    expect(check().find((r) => r.id === "new")!.model).toBe("unknown");
    putCall(c, n - 3, { id: `r${n - 3}`, at, input: 1, answer: 900 });
    expect(check().find((r) => r.id === `r${n - 3}`)!.output).toBe(900);
    c.query("DELETE FROM steps WHERE idx > ?").run(n - 10);
    c.query("DELETE FROM gen_metadata WHERE idx > ?").run(n - 10);
    expect(check(true)).toHaveLength(n - 9);
    // Taken back a long way and grown past where it was, between two reads.
    c.transaction(() => {
      for (let i = 100; i < n + 5; i++) putCall(c, i, { id: `again${i}`, at: "2026-12-13T10:00:00Z", input: 3 });
    })();
    expect(check(true)).toHaveLength(n + 5);
    c.close();
  });

  test("reads only the recent rows of both tables", () => {
    const { c, path } = filled();
    const { cache } = readAgyConversation(path)!;
    // Changes no partial read should see: the first response's counts and its model's name.
    putCall(c, 0, { id: "r0", at, input: 50, answer: 1, model: "gemini-4-helium", number: 7 });
    const [partial, full] = [readAgyConversation(path, cache)!, readAgyConversation(path)!];
    expect(partial.full).toBe(false);
    expect(partial.responses[0]).toMatchObject({ input: 1, model: "gemini-4-neon" });
    expect(full.responses[0]).toMatchObject({ input: 50, model: "gemini-4-helium" });
    c.close();
  });

  test("all of it is read again in time, so a change to an old row isn't missed for good", async () => {
    const { home, env, folders, c } = filled();
    let now = NOW;
    const usage = () => new Usage({ env, devRoot: "/home/me/dev", dir: join(home, "usage"), now: () => now, accounts: async () => folders });
    const u = usage();
    const n = RECENT_ROWS * 3;
    expect((await u.summary({ force: true })).total.output).toBe(n);
    putCall(c, n, { id: "new", at, answer: 1 });
    await u.summary({ force: true });
    putCall(c, 0, { id: "r0", at, input: 1, answer: 11 });
    expect((await u.summary({ force: true })).total.output).toBe(n + 1);
    // Read in part only, so a bridge started now reads all of it.
    u.flushSync();
    expect((await usage().summary({ force: true })).total.output).toBe(n + 11);
    now += AGY_FULL_EVERY_MS;
    expect((await u.summary({ force: true })).total.output).toBe(n + 11);
    c.close();
  });

  test("a cleanly closed database, with no WAL file, is read", async () => {
    const { agy, usage, db } = setup();
    const c = db(agy);
    putCall(c, 0, { id: "r1", at, input: 10 });
    c.close();
    expect(existsSync(join(agy, "conversations", "c1.db-wal"))).toBe(false);
    const u = usage();
    expect((await u.summary({ force: true })).total.input).toBe(10);
    expect((await u.summary({ force: true })).total.input).toBe(10);
  });

  test("a deleted conversation is forgotten, and what it counted stays", async () => {
    const { home, agy, usage, db } = setup();
    const c = db(agy);
    putCall(c, 0, { id: "r1", at, input: 10 });
    c.close();
    const u = usage();
    await u.summary({ force: true });
    rmSync(join(agy, "conversations", "c1.db"));
    expect((await u.summary({ force: true })).total.input).toBe(10);
    u.flushSync();
    const saved = JSON.parse(readFileSync(join(home, "usage", "usage.json"), "utf8"));
    expect(saved.agy.dbs).toEqual({});
  });
});

describe("usage per account", () => {
  test("is told for an agent used on more than one, with each one's limits, and the totals keep their meaning", async () => {
    const { home, agy, work, claudeWork, env, usage, db } = setup();
    const mine = db(agy);
    putCall(mine, 0, { id: "a", at: "2026-12-13T09:00:00Z", input: 10, answer: 1 });
    const theirs = db(work);
    putCall(theirs, 0, { id: "b", at: "2026-12-12T09:00:00Z", input: 1000, answer: 1 });
    claudeFile(join(home, ".claude"), "s1.jsonl", claudeLine("own", 5));
    await saveStatus(env.GM_STATUS_DIR, "session-1", summarize({ rate_limits: { five_hour: { used_percentage: 40, resets_at: 1797000000 } } }, NOW), claudeWork);
    let s = await usage().summary({ force: true });
    expect(s.total.input).toBe(1015);
    // Claude Code was used on one account only, so it isn't split.
    expect(s.byAccount).toMatchObject([
      { agent: "agy", account: "work", name: "work", input: 1000, today: { input: 0 } },
      { agent: "agy", account: "default", name: "Default", input: 10, today: { input: 10 } },
    ]);
    claudeFile(claudeWork, "s2.jsonl", claudeLine("works", 7));
    s = await usage().summary({ force: true });
    expect(s.byAccount!.filter((a) => a.agent === "claude")).toMatchObject([
      { account: "work", input: 7, limits: { at: NOW, windows: [{ id: "fiveHour", pct: 40, resetsAt: 1797000000 }] } },
      { account: "default", input: 5 },
    ]);
    expect(s.byAccount!.find((a) => a.account === "default" && a.agent === "claude")!.limits).toBeUndefined();
    mine.close();
    theirs.close();
  });

  test("an account whose folder is gone keeps its counts", async () => {
    const { agy, work, usage, db } = setup();
    const mine = db(agy);
    putCall(mine, 0, { id: "a", at: "2026-12-13T09:00:00Z", input: 10 });
    const theirs = db(work);
    putCall(theirs, 0, { id: "b", at: "2026-12-13T09:00:00Z", input: 20 });
    const u = usage();
    await u.summary({ force: true });
    u.flushSync();
    mine.close();
    theirs.close();
    rmSync(work, { recursive: true });
    const s = await usage({ agy: [], claude: [] }).summary({ force: true });
    expect(s.byAccount!.map((a) => [a.account, a.input])).toEqual([["work", 20], ["default", 10]]);
  });

  test("counts saved before accounts were told apart move to the folder they were read from", async () => {
    const { home, claudeWork, usage } = setup();
    claudeFile(join(home, ".claude"), "s1.jsonl", claudeLine("own", 5));
    claudeFile(claudeWork, "s2.jsonl", claudeLine("works", 7));
    // As a bridge from before this saved it: no accounts anywhere.
    const before = usage();
    await before.summary({ force: true });
    before.flushSync();
    const path = join(home, "usage", "usage.json");
    const state = JSON.parse(readFileSync(path, "utf8"));
    const rows = [...state.rows, ...state.accountRows].map(({ account, ...r }) => r);
    const merged = { ...rows[0], input: rows[0].input + rows[1].input, output: 2, responses: 2 };
    for (const f of Object.values<any>(state.files)) {
      delete f.account;
      delete f.last.account;
    }
    delete state.accountRows;
    writeFileSync(path, JSON.stringify({ ...state, rows: [merged] }));
    const after = usage();
    const s = await after.summary({ force: true });
    expect(s.total).toMatchObject({ input: 12, responses: 2 });
    expect(s.byAccount!.map((a) => [a.account, a.input, a.responses])).toEqual([["work", 7, 1], ["default", 5, 1]]);
    after.flushSync();
    expect((await usage().summary({ force: true })).byAccount!.map((a) => a.input)).toEqual([7, 5]);
  });

  test.each(["another account's", "the own"])("a transcript copied to an account's and %s folder is moved once at the upgrade, and stays there", async (where) => {
    const { home, claudeWork, usage } = setup();
    const own = where === "the own";
    const other = own ? join(home, ".claude") : join(home, "accounts", "other", "claude");
    const both: AccountFolders = { agy: [], claude: own ? [claudeWork] : [claudeWork, other], names: { [claudeWork]: "work", [other]: "other" } };
    claudeFile(join(home, ".claude"), "s0.jsonl", claudeLine("own", 5));
    claudeFile(other, "s1.jsonl", claudeLine("copied", 7));
    claudeFile(claudeWork, "s1.jsonl", claudeLine("copied", 7));
    // The copy read first is the one that counts it; the upgrade reads the other first.
    const before = usage({ ...both, claude: [other, claudeWork] });
    await before.summary({ force: true });
    before.flushSync();
    // As a bridge from before this saved it: no accounts anywhere.
    const path = join(home, "usage", "usage.json");
    const state = JSON.parse(readFileSync(path, "utf8"));
    const rows = [...state.rows, ...state.accountRows];
    const merged = { ...rows[0], input: 12, output: 2, responses: 2 };
    delete merged.account;
    for (const f of Object.values<any>(state.files)) {
      delete f.account;
      delete f.last?.account;
    }
    delete state.accountRows;
    writeFileSync(path, JSON.stringify({ ...state, rows: [merged] }));
    const after = usage(both);
    const split = async () => (await after.summary({ force: true })).byAccount!.map((a) => [a.account, a.input, a.responses]);
    expect(await split()).toEqual([["work", 7, 1], ["default", 5, 1]]);
    // Still streaming, in the folder that didn't get it.
    claudeFile(other, "s1.jsonl", claudeLine("copied", 9));
    expect(await split()).toEqual([["work", 9, 1], ["default", 5, 1]]);
  });

  test("agy's status line quota is kept in the state folder it ran in", async () => {
    const { work } = setup();
    const payload = { email: "someone@example.com", transcript_path: join(work, "brain", "c1", "t.jsonl"), quota: { "gemini-weekly": { remaining_fraction: 0.75, reset_time: "2026-12-20T00:00:00Z" }, off: { remaining_fraction: 0, disabled: true }, amount: { remaining_amount: 5 } } };
    expect(agyQuota(payload, NOW).windows).toEqual([{ id: "gemini-weekly", pct: 25, resetsAt: Date.parse("2026-12-20T00:00:00Z") / 1000 }]);
    const run = spawnSync(process.execPath, [join(import.meta.dir, "..", "scripts", "agy-statusline.ts")], { input: JSON.stringify(payload) });
    expect(run.status).toBe(0);
    expect((await readAgyQuota(work))!.windows[0]).toMatchObject({ id: "gemini-weekly", pct: 25 });
    expect(readFileSync(join(work, "grove-quota.json"), "utf8")).not.toContain("someone");
  });

  test("grove's account list names each folder", () => {
    const out = JSON.stringify({ accounts: [{ name: "work", agent: "agy", state: "/a" }, { name: "default", agent: "agy", state: null }] });
    expect(parseAccountFolders(out)).toEqual({ agy: ["/a"], claude: [], names: { "/a": "work" } });
  });
});
