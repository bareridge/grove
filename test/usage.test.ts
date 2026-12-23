import { afterEach, describe, expect, test } from "bun:test";
import { appendFileSync, mkdirSync, readFileSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Usage, placeOf } from "../bridge/usage";
import { priceFor } from "../bridge/usage-prices";
import { makeOpenCodeDb, putMessage } from "./opencode-fixture";
import { startBridge } from "../bridge/server";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const NOW = Date.parse("2026-12-13T12:00:00Z");
const dirs: string[] = [];
const tmp = () => {
  const d = mkdtempSync(join(tmpdir(), "gb-usage-"));
  dirs.push(d);
  return d;
};
afterEach(() => dirs.splice(0).forEach((d) => rmSync(d, { recursive: true, force: true })));

const line = (id: string, ts: string, u: Partial<Record<string, number>>, o: { cwd?: string; model?: string; uuid?: string } = {}) =>
  JSON.stringify({
    type: "assistant",
    uuid: o.uuid ?? `u-${Math.random()}`,
    timestamp: ts,
    cwd: o.cwd ?? "/home/me/dev/app/GH-1-Thing",
    message: { id, model: o.model ?? "claude-sonnet-5-5", content: [], usage: { input_tokens: 0, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0, ...u } },
  }) + "\n";

function setup() {
  const home = tmp();
  const proj = join(home, ".claude", "projects", "-home-me-dev-app-GH-1-Thing");
  mkdirSync(proj, { recursive: true });
  const env = { HOME: home, XDG_DATA_HOME: join(home, "data"), GM_STATUS_DIR: join(home, "status") };
  const usage = () => new Usage({ env, devRoot: "/home/me/dev", dir: join(home, "usage"), now: () => NOW });
  return { home, proj, env, usage };
}

describe("usage", () => {
  test("matches a hand count: a response written as several lines counts once, with its final numbers", async () => {
    const { proj, usage } = setup();
    writeFileSync(
      join(proj, "s1.jsonl"),
      // r1 streams as three lines (output grows), r2 is one line; a user line and a synthetic model add nothing.
      line("r1", "2026-12-13T09:00:00Z", { input_tokens: 10, output_tokens: 1, cache_read_input_tokens: 1000, cache_creation_input_tokens: 200 }) +
        line("r1", "2026-12-13T09:00:01Z", { input_tokens: 10, output_tokens: 50, cache_read_input_tokens: 1000, cache_creation_input_tokens: 200 }) +
        line("r1", "2026-12-13T09:00:02Z", { input_tokens: 10, output_tokens: 80, cache_read_input_tokens: 1000, cache_creation_input_tokens: 200 }) +
        line("r2", "2026-12-12T23:59:00Z", { input_tokens: 5, output_tokens: 20, cache_read_input_tokens: 2000 }) +
        line("r3", "2026-12-13T10:00:00Z", { input_tokens: 99, output_tokens: 99 }, { model: "<synthetic>" }) +
        JSON.stringify({ type: "user", message: { content: "hi" } }) + "\n",
    );
    const s = await usage().summary({ days: 7 });
    expect(s.total).toMatchObject({ input: 15, output: 100, cacheRead: 3000, cacheCreate: 200, responses: 2 });
    expect(s.today).toMatchObject({ input: 10, output: 80, cacheRead: 1000, cacheCreate: 200, responses: 1 });
    expect(s.byDay.map((d) => d.day)).toEqual(["2026-12-12", "2026-12-13"]);
    expect(s.byAgent[0].agent).toBe("claude");
    expect(s.byRepo).toMatchObject([{ repo: "app", responses: 2 }]);
    expect(s.byWorktree[0]).toMatchObject({ worktree: "app/GH-1-Thing", repo: "app" });
    // sonnet 5.5: $2 in, $10 out, $0.10 cache read, $2.50 cache write per MTok
    expect(s.total.costUsd).toBeCloseTo((15 * 2 + 100 * 10 + 3000 * 0.1 + 200 * 2.5) / 1e6, 9);
    expect(s.unpriced).toEqual([]);
  });

  test("reads only what was added, and keeps its place across a restart", async () => {
    const { proj, usage } = setup();
    const f = join(proj, "s1.jsonl");
    writeFileSync(f, line("a", "2026-12-13T09:00:00Z", { input_tokens: 1, output_tokens: 1 }));
    const first = usage();
    expect((await first.summary({ force: true })).total.responses).toBe(1);
    // A half-written line waits for its newline.
    const whole = line("b", "2026-12-13T09:05:00Z", { input_tokens: 2, output_tokens: 2 });
    appendFileSync(f, whole.slice(0, 30));
    expect((await first.summary({ force: true })).total.responses).toBe(1);
    appendFileSync(f, whole.slice(30));
    expect((await first.summary({ force: true })).total).toMatchObject({ responses: 2, input: 3 });
    // A new Usage over the same state file doesn't count anything twice.
    const second = usage();
    expect((await second.summary({ force: true })).total).toMatchObject({ responses: 2, input: 3 });
    appendFileSync(f, line("c", "2026-12-13T09:06:00Z", { input_tokens: 4 }));
    expect((await second.summary({ force: true })).total).toMatchObject({ responses: 3, input: 7 });
  });

  test("saves at most once a minute, and flushSync writes the rest, with nothing counted twice", async () => {
    const { home, env, proj } = setup();
    const f = join(proj, "s1.jsonl");
    let t = NOW;
    const mk = () => new Usage({ env, devRoot: "/home/me/dev", dir: join(home, "usage"), now: () => t });
    const first = mk();
    writeFileSync(f, line("a", "2026-12-13T09:00:00Z", { input_tokens: 1 }));
    await first.summary({ force: true });
    const statePath = join(home, "usage", "usage.json");
    const saved = readFileSync(statePath, "utf8");
    appendFileSync(f, line("b", "2026-12-13T09:01:00Z", { input_tokens: 2 }));
    t += 10_000;
    await first.summary({ force: true });
    expect(readFileSync(statePath, "utf8")).toBe(saved); // too soon: not rewritten
    // A restart that lost the unsaved part reads it again, once.
    expect((await mk().summary({ force: true })).total).toMatchObject({ responses: 2, input: 3 });
    first.flushSync();
    expect(readFileSync(statePath, "utf8")).not.toBe(saved);
    expect((await mk().summary({ force: true })).total).toMatchObject({ responses: 2, input: 3 });
  });

  test("a resumed session's copied history is not counted twice", async () => {
    const { proj, usage } = setup();
    const a = line("a", "2026-12-13T09:00:00Z", { input_tokens: 7, output_tokens: 3 });
    writeFileSync(join(proj, "s1.jsonl"), a);
    writeFileSync(join(proj, "s2.jsonl"), a + line("b", "2026-12-13T09:10:00Z", { input_tokens: 1 }));
    expect((await usage().summary()).total).toMatchObject({ responses: 2, input: 8, output: 3 });
  });

  test("subagent transcripts count, and the window and a model with no price are honoured", async () => {
    const { proj, usage } = setup();
    mkdirSync(join(proj, "s1", "subagents"), { recursive: true });
    writeFileSync(join(proj, "s1", "subagents", "agent-x.jsonl"), line("sub", "2026-12-13T09:00:00Z", { input_tokens: 4 }, { model: "some-new-model" }));
    writeFileSync(join(proj, "s1.jsonl"), line("old", "2026-12-01T09:00:00Z", { input_tokens: 1000 }) + line("now", "2026-12-13T09:00:00Z", { input_tokens: 1 }));
    const u = usage();
    const week = await u.summary({ days: 7 });
    expect(week.total.input).toBe(5);
    expect(week.unpriced).toEqual(["some-new-model"]);
    expect((await u.summary({ days: 30 })).total.input).toBe(1005);
    expect((await u.summary({ days: 1 })).byDay).toHaveLength(1);
  });

  test("places a worktree by grove's layout, anything else as other", () => {
    expect(placeOf("/home/me/dev/app/GH-1-Thing/src", "/home/me/dev")).toEqual({ repo: "app", worktree: "app/GH-1-Thing" });
    expect(placeOf("/home/me/dev/app", "/home/me/dev")).toEqual({ repo: "app", worktree: "app" });
    expect(placeOf("C:\\dev\\app\\main", "C:\\dev")).toEqual({ repo: "app", worktree: "app/main" });
    expect(placeOf("/srv/other", "/home/me/dev")).toEqual({ repo: "other", worktree: "other" });
    expect(placeOf(undefined, "/home/me/dev")).toEqual({ repo: "other", worktree: "" });
  });

  test("OpenCode's rows count once, and a message rewritten as it streams replaces its earlier count", async () => {
    const { home, usage } = setup();
    const dbPath = join(home, "data", "opencode", "opencode.db");
    mkdirSync(join(home, "data", "opencode"), { recursive: true });
    const db = makeOpenCodeDb(dbPath);
    const at = Date.parse("2026-12-13T08:00:00Z");
    const msg = (out: number) => ({ time: { created: at }, model: { id: "claude-haiku-4-5", providerID: "anthropic" }, content: [], tokens: { input: 100, output: out, reasoning: 5, cache: { read: 400, write: 50 } } });
    putMessage(db, "msg_x1", "assistant", 10, msg(1), at);
    const u = usage();
    // The fixture's own (2025) assistant message is outside the window and ignored.
    expect((await u.summary({ force: true })).total).toMatchObject({ input: 100, output: 6, cacheRead: 400, cacheCreate: 50, responses: 1 });
    putMessage(db, "msg_x1", "assistant", 10, msg(70), at + 1000);
    putMessage(db, "msg_x2", "assistant", 11, msg(10), at + 2000);
    const s = await u.summary({ force: true });
    expect(s.total).toMatchObject({ input: 200, output: 75 + 15, responses: 2 });
    expect(s.byAgent).toMatchObject([{ agent: "opencode", responses: 2 }]);
    expect(s.byRepo[0].repo).toBe("other"); // the fixture's session is in /home/me/api, outside the dev folder
    db.close();
  });

  test("prices: the longest matching model id, dates and dots allowed", () => {
    expect(priceFor("claude-opus-5-5-20260101")?.input).toBe(4);
    expect(priceFor("claude-opus-5")?.input).toBe(5);
    expect(priceFor("Claude-Sonnet-4.6")?.input).toBe(3);
    expect(priceFor("anthropic/claude-haiku-4-5")?.output).toBe(5);
    expect(priceFor("gpt-x")).toBeUndefined();
    expect(priceFor("claude-opus-50")).toBeUndefined();
  });
});

describe("usage.summary over the bridge", () => {
  test("answers for this machine, with the plan limits its status line saved, and says why when it can't", async () => {
    const { home, proj } = setup();
    writeFileSync(join(proj, "s1.jsonl"), line("a", new Date().toISOString(), { input_tokens: 3, output_tokens: 4, cache_read_input_tokens: 90, cache_creation_input_tokens: 7 }));
    mkdirSync(join(home, "status"), { recursive: true });
    writeFileSync(join(home, "status", "account.json"), JSON.stringify({ fiveHour: { pct: 42, resetsAt: 1796000000 }, sevenDay: { pct: 18 } }));
    const fake = await startFakeHerdr();
    const bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      name: "workshop",
      env: { HOME: home, GM_STATUS_DIR: join(home, "status"), GM_USAGE_DIR: join(home, "usage"), XDG_DATA_HOME: join(home, "data") },
      runGrove: async () => JSON.stringify(GROVE_DOC),
    });
    await bridge.ready;
    const ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
    const got = new Promise<any>((resolve) => (ws.onmessage = (e) => JSON.parse(String(e.data)).t === "usage" && resolve(JSON.parse(String(e.data)))));
    await new Promise((r) => (ws.onopen = r));
    ws.send(JSON.stringify({ t: "usage.summary", id: "u1", days: 3 }));
    const u = await got;
    expect(u).toMatchObject({ id: "u1", machine: "workshop", days: 3, total: { input: 3, output: 4, cacheRead: 90, cacheCreate: 7, responses: 1 } });
    expect(u.limits).toMatchObject({ fiveHour: { pct: 42 }, sevenDay: { pct: 18 } });
    ws.close();
    bridge.stop();
    await fake.close();
  });
});
