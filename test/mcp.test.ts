// The MCP extension: Streamable HTTP at /mcp, a connection's permission level, the read
// and act tools, events, and stdio. All made-up data, in the real shapes.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { mcp, requestedAccess } from "../bridge/mcp";
import { EventLog } from "../bridge/mcp/events";
import { McpServer } from "../bridge/mcp/rpc";
import { runStdio } from "../bridge/mcp/stdio";
import { startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

let fake: FakeHerdr;
beforeAll(async () => {
  fake = await startFakeHerdr();
});
afterAll(() => fake.close());

// The fake herdr's agent pane is in /home/me/api: give that worktree to the board.
const DOC = { ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], path: "/home/me/api", folder: "quick-Thing" }] };
const POLICY = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECT  AUTO\ndemo  local  work  none  quick  false  false\n";

function fakeGrove() {
  const ran: string[][] = [];
  const run = async (args: string[]) => {
    ran.push(args);
    if (args[0] === "policy") return POLICY;
    if (args[0] === "new-quick") return "Started quick-Made.";
    return JSON.stringify(DOC);
  };
  return { ran, run };
}

async function start(extra: Parameters<typeof mcp>[0] = {}) {
  const g = fakeGrove();
  const m = mcp(extra);
  const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: g.run, extensions: [m] });
  await b.ready;
  const url = (q = "") => `http://127.0.0.1:${b.server.port}/mcp${q}`;
  return { b, g, url };
}

/** A minimal MCP client over Streamable HTTP. */
async function connect(url: string) {
  let n = 0;
  const post = (body: unknown, sid?: string) =>
    fetch(url, { method: "POST", headers: { "content-type": "application/json", accept: "application/json, text/event-stream", ...(sid ? { "mcp-session-id": sid } : {}) }, body: JSON.stringify(body) });
  const r = await post({ jsonrpc: "2.0", id: ++n, method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "test", version: "0" } } });
  if (!r.ok) return { status: r.status, text: await r.text() };
  const sid = r.headers.get("mcp-session-id")!;
  await post({ jsonrpc: "2.0", method: "notifications/initialized" }, sid);
  const call = async (method: string, params?: unknown) => (await (await post({ jsonrpc: "2.0", id: ++n, method, params }, sid)).json()) as any;
  const tool = async (name: string, args: Record<string, unknown> = {}) => {
    const res = (await call("tools/call", { name, arguments: args })).result;
    const text: string = res.content[0].text;
    let data: any = text;
    try { data = JSON.parse(text); } catch {}
    return { isError: !!res.isError, text, data };
  };
  return { status: 200, sid, init: (await r.json()) as any, call, tool, post };
}

/** A connection that must succeed. */
async function open(url: string) {
  const c = await connect(url);
  if (!c.sid) throw new Error(`no session: ${c.status} ${c.text}`);
  return c as Required<typeof c>;
}

describe("the MCP server over HTTP", () => {
  test("is listed as an extension, and refuses a request with no session", async () => {
    const { b, url } = await start();
    try {
      expect((await (await fetch(`http://127.0.0.1:${b.server.port}/info`)).json()).extensions).toContain("mcp");
      const r = await fetch(url(), { method: "POST", body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) });
      expect(r.status).toBe(400);
      const bad = await fetch(url(), { method: "POST", headers: { "mcp-session-id": "nope" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) });
      expect(bad.status).toBe(404);
      expect((await fetch(url(), { method: "PUT" })).status).toBe(405);
      expect((await fetch(url("?access=root"), { method: "POST", body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} }) })).status).toBe(400);
    } finally {
      b.stop();
    }
  });

  test("a read-only connection sees no act tools and is refused them", async () => {
    const { b, g, url } = await start();
    try {
      const c = await open(url());
      expect(c.init.result.protocolVersion).toBe("2025-06-18");
      const names = (await c.call("tools/list")).result.tools.map((t: any) => t.name);
      expect(names).toContain("grove_board");
      expect(names.filter((n: string) => /start|prompt|answer|finish|nudge/.test(n))).toEqual([]);
      const r = await c.tool("grove_start_quick", { repo: "demo", name: "Nope" });
      expect(r.isError).toBe(true);
      expect(r.text).toContain("read-only");
      expect(g.ran.some((a) => a[0] === "new-quick")).toBe(false);
      // a tool that doesn't exist is a protocol error, not a refusal
      expect((await c.call("tools/call", { name: "grove_remove", arguments: {} })).error.code).toBe(-32602);
    } finally {
      b.stop();
    }
  });

  test("reads the board, a worktree with its blocked agent's question, and tickets", async () => {
    const { b, url } = await start();
    try {
      fake.setScreen("w1:p1", "Do you want to proceed?\n❯ 1. Yes\n  2. No\n");
      const c = await open(url());
      const board = await c.tool("grove_board");
      expect(board.data.worktrees).toHaveLength(1);
      expect(board.data.worktrees[0]).toMatchObject({ repo: "demo", folder: "quick-Thing", needsYou: true, pane: "w1:p1", pr: { number: 7 } });
      const w = await c.tool("grove_worktree", { repo: "demo", folder: "quick-Thing" });
      expect(w.data.agentPane).toMatchObject({ pane: "w1:p1", status: "blocked" });
      expect(w.data.question.options.map((o: any) => o.label)).toEqual(["Yes", "No"]);
      const none = await c.tool("grove_worktree", { repo: "demo", folder: "nope" });
      expect(none).toMatchObject({ isError: true });
      expect((await c.tool("grove_worktree", { repo: "demo" })).text).toContain("folder is needed");
      expect((await c.tool("grove_tickets")).data.tickets).toEqual([]);
    } finally {
      b.stop();
    }
  });

  test("an act connection starts a quick change through grove, answers and prompts the agent", async () => {
    const { b, g, url } = await start();
    try {
      const c = await open(url("?access=act"));
      expect((await c.call("tools/list")).result.tools.map((t: any) => t.name)).toContain("grove_start_quick");
      const made = await c.tool("grove_start_quick", { repo: "demo", name: "Made" });
      expect(made).toMatchObject({ isError: false, text: "Started quick-Made." });
      expect(g.ran.find((a) => a[0] === "new-quick")).toEqual(["new-quick", "demo", "Made"]);
      // grove's checks apply: a bad name is refused before grove is asked
      expect((await c.tool("grove_start_quick", { repo: "demo", name: "no spaces" })).isError).toBe(true);
      expect((await c.tool("grove_start_quick", { repo: "ghost", name: "X" })).text).toBe("Unknown repo.");

      // the agent is blocked: a prompt is refused, an answer is typed as keys
      fake.setScreen("w1:p1", "Do you want to proceed?\n❯ 1. Yes\n  2. No\n");
      const before = fake.calls.length;
      expect((await c.tool("grove_prompt", { repo: "demo", folder: "quick-Thing", text: "hello" })).text).toContain("waiting on a question");
      expect((await c.tool("grove_answer", { repo: "demo", folder: "quick-Thing", index: 1, label: "Yes" })).text).toContain("changed");
      expect((await c.tool("grove_answer", { repo: "demo", folder: "quick-Thing", index: 1, label: "No" })).text).toBe('Chose "No".');
      const keys = fake.calls.slice(before).filter((x) => x.method === "pane.send_keys");
      expect(keys.map((k) => k.params.keys)).toEqual([["down", "enter"]]);
      expect(fake.calls.slice(before).some((x) => x.method === "pane.send_text")).toBe(false);

      // a finished agent is prompted: text, then enter
      fake.setStatus("w1:p1", "idle");
      await b.herdrs.refresh();
      const n = fake.calls.length;
      expect((await c.tool("grove_prompt", { repo: "demo", folder: "quick-Thing", text: "also add a test" })).isError).toBe(false);
      const sent = fake.calls.slice(n);
      expect(sent.find((x) => x.method === "pane.send_text")?.params.text).toBe("also add a test");
      expect(sent.at(-1)).toMatchObject({ method: "pane.send_keys", params: { keys: ["enter"] } });
      expect((await c.tool("grove_finish", { repo: "demo", folder: "quick-Thing" })).isError).toBe(false);
      expect(fake.calls.slice(n).filter((x) => x.method === "pane.send_text").map((x) => x.params.text)).toEqual(["also add a test", "/finish-ticket"]);
      // nothing in the tools removes or forces
      const names: string[] = (await c.call("tools/list")).result.tools.map((t: any) => t.name);
      expect(names.filter((x) => /remove|force|prune|delete|publish/.test(x))).toEqual([]);
      expect(g.ran.some((a) => a[0] === "remove")).toBe(false);
    } finally {
      fake.setStatus("w1:p1", "blocked");
      b.stop();
    }
  });

  test("GM_MCP_ACCESS=read refuses an act connection at connect time", async () => {
    const { b, url } = await start({ maxAccess: "read" });
    try {
      const c = await connect(url("?access=act"));
      expect(c).toMatchObject({ status: 403 });
      expect((await connect(url())).status).toBe(200);
    } finally {
      b.stop();
    }
  });

  test("tells an agent finishing and waiting, as events and as notifications on the stream", async () => {
    const { b, url } = await start({ maxAccess: "act" });
    try {
      fake.setStatus("w1:p1", "working");
      await b.herdrs.refresh();
      const c = await open(url());
      const last = (await c.tool("grove_events")).data.last;
      const res = await fetch(url(), { headers: { accept: "text/event-stream", "mcp-session-id": c.sid } });
      expect(res.headers.get("content-type")).toContain("text/event-stream");
      const reader = res.body!.getReader();
      fake.setStatus("w1:p1", "done");
      await b.herdrs.refresh();
      const ev = (await c.tool("grove_events", { since: last, wait_seconds: 5 })).data;
      expect(ev.events).toHaveLength(1);
      expect(ev.events[0]).toMatchObject({ event: "agent.finished", pane: "w1:p1", status: "done", repo: "demo", folder: "quick-Thing" });
      let seen = "";
      const dec = new TextDecoder();
      for (let i = 0; i < 20 && !seen.includes("agent.finished"); i++) seen += dec.decode((await reader.read()).value);
      const note = JSON.parse(seen.split("\n").find((l) => l.startsWith("data: "))!.slice(6));
      expect(note).toMatchObject({ method: "notifications/message", params: { logger: "grove", data: { event: "agent.finished" } } });
      await reader.cancel();
      expect((await fetch(url(), { method: "DELETE", headers: { "mcp-session-id": c.sid } })).status).toBe(200);
      expect((await c.post({ jsonrpc: "2.0", id: 9, method: "ping" }, c.sid)).status).toBe(404);
    } finally {
      fake.setStatus("w1:p1", "blocked");
      b.stop();
    }
  });

  test("a secret request is an event with no value", async () => {
    const { b, url } = await start();
    try {
      const c = await open(url());
      const ext = b.extensions.find((x) => x.name === "mcp") as any;
      ext.announceSecret({ id: "secret:1", kind: "waiting", what: "secret requested", grove: "", groveName: "", title: "Secret requested: demo/quick-Thing", body: "claude wants op://Grove/x/y", tag: "t", at: 1 });
      const ev = (await c.tool("grove_events", { since: 0 })).data.events;
      expect(ev.at(-1)).toMatchObject({ event: "secret.requested", title: "Secret requested: demo/quick-Thing" });
    } finally {
      b.stop();
    }
  });
});

describe("the pieces", () => {
  test("the access a URL asks for", () => {
    expect(requestedAccess(new URL("http://x/mcp"))).toBe("read");
    expect(requestedAccess(new URL("http://x/mcp?access=ACT"))).toBe("act");
    expect(requestedAccess(new URL("http://x/mcp?access=admin"))).toBe(null);
  });

  test("an event log numbers events, keeps the last ones and wakes a waiter", async () => {
    const log = new EventLog();
    expect(log.last).toBe(0);
    const w = log.wait(0, 1000);
    log.push({ event: "agent.waiting" });
    expect((await w).map((e) => e.id)).toEqual([1]);
    expect(await log.wait(1, 20)).toEqual([]);
    for (let i = 0; i < 250; i++) log.push({ event: "agent.finished" });
    expect(log.since(0, 1000)).toHaveLength(200);
  });

  test("a PR changing is told, a first read is not", () => {
    const log = new EventLog();
    const doc = (state: string, failed: number) => ({ board: { remote: true, rows: [{ id: "r", repo: "demo", folder: "f", kind: "quick", pr: { url: "u", number: 1, state, decision: "", checks: { failed } } }] } }) as any;
    log.board("g", doc("OPEN", 0));
    expect(log.last).toBe(0);
    log.board("g", doc("OPEN", 2));
    log.board("g", doc("MERGED", 2));
    expect(log.since(0).map((e) => e.changed)).toEqual([{ checks: "failing" }, { state: ["OPEN", "MERGED"] }]);
  });

  test("JSON-RPC: junk and unknown methods", async () => {
    const s = new McpServer([], { name: "t", version: "1" });
    expect(await s.handle({ jsonrpc: "2.0", method: "notifications/initialized" }, "read")).toBe(null);
    expect(await s.handle({ jsonrpc: "2.0", id: 1, method: "nope" }, "read")).toMatchObject({ error: { code: -32601 } });
    expect(await s.handle({ jsonrpc: "2.0", id: 2, method: "tools/call", params: { name: "x", arguments: [] } }, "read")).toMatchObject({ error: { code: -32602 } });
    expect(s.initialize({ protocolVersion: "1999-01-01" }).protocolVersion).toBe("2025-06-18");
    expect(s.initialize({ protocolVersion: "2024-11-05" }).protocolVersion).toBe("2024-11-05");
  });
});

describe("stdio", () => {
  test("serves read tools to a local client, and only reads unless started with act", async () => {
    const input = new PassThrough();
    const lines: any[] = [];
    let buf = "";
    const output = { write: (s: string) => { buf += s; for (let i; (i = buf.indexOf("\n")) >= 0; ) { lines.push(JSON.parse(buf.slice(0, i))); buf = buf.slice(i + 1); } } };
    const env = { ...process.env, HERDR_SOCKET_PATH: fake.socketPath, GM_GROVE: "true" } as Record<string, string | undefined>;
    const done = runStdio(input, output, "read", env);
    const ask = async (msg: any) => {
      input.write(JSON.stringify(msg) + "\n");
      for (let i = 0; i < 200 && !lines.some((l) => l.id === msg.id); i++) await Bun.sleep(10);
      return lines.find((l) => l.id === msg.id);
    };
    expect((await ask({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18" } })).result.serverInfo.name).toBe("grove-bridge");
    const names = (await ask({ jsonrpc: "2.0", id: 2, method: "tools/list" })).result.tools.map((t: any) => t.name);
    expect(names).toContain("grove_board");
    expect(names).not.toContain("grove_start_quick");
    const refused = (await ask({ jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "grove_start_quick", arguments: { repo: "demo", name: "X" } } })).result;
    expect(refused.isError).toBe(true);
    input.end();
    await done;
  });
});

describe("the core stays core", () => {
  test("nothing outside bridge/mcp/ and main.ts imports it", () => {
    const dir = join(import.meta.dir, "..", "bridge");
    const files = [...new Bun.Glob("**/*.ts").scanSync({ cwd: dir })].filter((f) => !f.startsWith("mcp/") && f !== "main.ts");
    expect(files.length).toBeGreaterThan(10);
    for (const f of files) expect({ f, mcp: /from "\.{1,2}\/(\.\.\/)*mcp/.test(readFileSync(join(dir, f), "utf8")) }).toEqual({ f, mcp: false });
  });
});
