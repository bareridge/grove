import { afterEach, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { parseAccountFolders, type AccountFolders } from "../bridge/chat/accounts";
import { agyQuota, readAgyQuota, saveStatus, summarize } from "../bridge/status";
import { Usage } from "../bridge/usage";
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
