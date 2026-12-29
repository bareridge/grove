import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { join } from "node:path";
import { HerdrClient, resolveSocketPath, socketAddress } from "../bridge/herdr";
import { authorize, configFromEnv, startBridge, validKey, type BridgeConfig } from "../bridge/server";
import { toView } from "../bridge/state";
import { snapshotFor, startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";

/** A made-up web app for the bridge to serve. */
const WEB = mkdtempSync(join(tmpdir(), "gb-web-"));
writeFileSync(join(WEB, "index.html"), "<!doctype html><title>Made-up app</title>");

describe("socket path", () => {
  test("follows herdr's resolution order", () => {
    expect(resolveSocketPath({ HOME: "/h", HERDR_SOCKET_PATH: "/x.sock", HERDR_SESSION: "s" }, "linux")).toBe("/x.sock");
    expect(resolveSocketPath({ HOME: "/h", HERDR_SESSION: "s" }, "linux")).toBe("/h/.config/herdr/sessions/s/herdr.sock");
    expect(resolveSocketPath({ HOME: "/h" }, "darwin")).toBe("/h/.config/herdr/herdr.sock");
    expect(resolveSocketPath({ HOME: "/h", XDG_CONFIG_HOME: "/c" }, "linux")).toBe("/c/herdr/herdr.sock");
  });
  test("on Windows, under %APPDATA% unless XDG_CONFIG_HOME is set", () => {
    const env = { APPDATA: "C:\\Users\\me\\AppData\\Roaming", USERPROFILE: "C:\\Users\\me" };
    expect(resolveSocketPath(env, "win32")).toBe("C:\\Users\\me\\AppData\\Roaming\\herdr\\herdr.sock");
    expect(resolveSocketPath({ ...env, HERDR_SESSION: "s" }, "win32")).toBe("C:\\Users\\me\\AppData\\Roaming\\herdr\\sessions\\s\\herdr.sock");
    expect(resolveSocketPath({ USERPROFILE: "C:\\Users\\me" }, "win32")).toBe("C:\\Users\\me\\AppData\\Roaming\\herdr\\herdr.sock");
    expect(resolveSocketPath({ ...env, XDG_CONFIG_HOME: "C:\\xdg" }, "win32")).toBe("C:\\xdg\\herdr\\herdr.sock");
  });
  test("connects to the named pipe on Windows, the path elsewhere", () => {
    const p = "C:\\Users\\me\\AppData\\Roaming\\herdr\\herdr.sock";
    expect(socketAddress(p, "win32")).toBe("\\\\.\\pipe\\" + p);
    expect(socketAddress("\\\\.\\pipe\\" + p, "win32")).toBe("\\\\.\\pipe\\" + p);
    expect(socketAddress("/h/.config/herdr/herdr.sock", "linux")).toBe("/h/.config/herdr/herdr.sock");
  });
});

describe("herdr client", () => {
  test("back-to-back requests work when herdr closes the socket after each answer", async () => {
    const fake = await startFakeHerdr();
    const client = new HerdrClient(fake.socketPath);
    for (let i = 0; i < 5; i++) {
      await client.readPane("w1:p1");
      await client.sendKeys("w1:p1", ["enter"]);
    }
    expect((await client.snapshot()).panes.length).toBeGreaterThan(0);
    await fake.close();
  });
});

describe("session view", () => {
  test("agents first, blocked first, sizes from layout", () => {
    const v = toView(
      snapshotFor([
        { pane_id: "w1:p2", terminal_id: "t2", workspace_id: "w1", tab_id: "w1:t1", focused: false, agent_status: "unknown" },
        { pane_id: "w1:p1", terminal_id: "t1", workspace_id: "w1", tab_id: "w1:t1", focused: true, agent: "claude", agent_status: "blocked" },
      ]) as any,
    );
    expect(v.panes.map((p) => p.pane_id)).toEqual(["w1:p1", "w1:p2"]);
    expect(v.panes[0]).toMatchObject({ name: "claude", workspace: "api (grove)", tab: "main", cols: 100, rows: 40 });
  });
});

describe("helper panes", () => {
  test("are left out while they work, and listed while they wait at a prompt", () => {
    const snap = snapshotFor([
      { pane_id: "w1:p1", terminal_id: "t1", workspace_id: "w1", tab_id: "w1:t1", focused: true, agent: "claude", agent_status: "working" },
      { pane_id: "w1:p2", terminal_id: "t2", workspace_id: "w1", tab_id: "w1:t2", focused: false, agent: "claude", agent_status: "idle" },
      { pane_id: "w1:p3", terminal_id: "t3", workspace_id: "w1", tab_id: "w1:t3", focused: false, agent: "claude", agent_status: "blocked" },
    ]) as any;
    snap.tabs.push(
      { tab_id: "w1:t2", workspace_id: "w1", number: 2, label: "helper-PROJ-1-Task.one", agent_status: "idle" },
      { tab_id: "w1:t3", workspace_id: "w1", number: 3, label: "helper-PROJ-1-Task.two", agent_status: "blocked" },
    );
    expect(toView(snap).panes.map((p) => p.pane_id).sort()).toEqual(["w1:p1", "w1:p3"]);
  });

  test("a left-out one is still opened by its pane, without appearing in the session", async () => {
    const pane = (n: number, status: string) => ({ pane_id: `w1:p${n}`, terminal_id: `t${n}`, workspace_id: "w1", tab_id: `w1:t${n}`, focused: false, agent: "claude", agent_status: status, cwd: "/nowhere" });
    const fake = await startFakeHerdr({ panes: [pane(1, "working"), pane(2, "working")] });
    const original = HerdrClient.prototype.snapshot;
    HerdrClient.prototype.snapshot = async function (this: HerdrClient) {
      const s = await original.call(this);
      return { ...s, tabs: [...s.tabs, { ...s.tabs[0], tab_id: "w1:t2", label: "helper-PROJ-1-Task.one" }] };
    };
    const bridge = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC) });
    try {
      await bridge.ready;
      expect(bridge.herdrs.view.panes.map((p) => p.pane_id)).toEqual(["w1:p1"]);
      expect(bridge.herdrs.pane("w1:p2")?.pane).toMatchObject({ tab: "helper-PROJ-1-Task.one", chat: true });
      const ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
      const msgs: any[] = [];
      ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      ws.send(JSON.stringify({ t: "keys", id: 1, pane: "w1:p2", keys: ["enter"] }));
      for (let i = 0; i < 100 && !msgs.some((m) => m.id === 1); i++) await Bun.sleep(20);
      expect(msgs.find((m) => m.id === 1)).toMatchObject({ t: "ok" });
      expect(msgs.find((m) => m.t === "session").view.panes.map((p: any) => p.pane_id)).toEqual(["w1:p1"]);
      ws.close();
    } finally {
      HerdrClient.prototype.snapshot = original;
      bridge.stop();
      await fake.close();
    }
  });
});

describe("keys and auth", () => {
  test("key allowlist", () => {
    for (const k of ["enter", "esc", "shift+tab", "ctrl+c", "up", "y", "1", "f5"]) expect(validKey(k)).toBe(true);
    for (const k of ["prefix+q", "rm -rf", "", "ctrl+", 5]) expect(validKey(k)).toBe(false);
  });
  test("needs a tailscale identity unless local mode", () => {
    const cfg = { ...configFromEnv({}), allowLocal: false } as BridgeConfig;
    expect(authorize(new Request("http://x/"), cfg).ok).toBe(false);
    const req = new Request("http://x/", { headers: { "Tailscale-User-Login": "Me@Example.com" } });
    expect(authorize(req, cfg)).toEqual({ ok: true, user: "me@example.com" });
    expect(authorize(req, { ...cfg, allowUsers: ["other@example.com"] })).toEqual({ ok: false, status: 403, login: "me@example.com" });
  });
});

describe("bridge end to end", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let base: string;

  beforeAll(async () => {
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      webRoot: WEB,
      allowUsers: [],
      allowLocal: true,
      runGrove: async (args) => JSON.stringify({ ...GROVE_DOC, remote_read: !args.includes("--local") }),
    });
    await bridge.ready;
    base = `127.0.0.1:${bridge.server.port}`;
  });
  afterAll(() => {
    bridge.stop();
    fake.close();
  });

  function openWs() {
    const ws = new WebSocket(`ws://${base}/ws`);
    const msgs: any[] = [];
    const waiters: [(m: any) => boolean, (m: any) => void][] = [];
    ws.onmessage = (e) => {
      const m = JSON.parse(String(e.data));
      msgs.push(m);
      for (const w of [...waiters]) if (w[0](m)) {
        waiters.splice(waiters.indexOf(w), 1);
        w[1](m);
      }
    };
    const next = (pred: (m: any) => boolean, ms = 3000) =>
      new Promise<any>((resolve, reject) => {
        const hit = msgs.find(pred);
        if (hit) {
          msgs.splice(msgs.indexOf(hit), 1);
          return resolve(hit);
        }
        const t = setTimeout(() => reject(new Error("timed out waiting for message")), ms);
        waiters.push([pred, (m) => (clearTimeout(t), msgs.splice(msgs.indexOf(m), 1), resolve(m))]);
      });
    const opened = new Promise((r) => (ws.onopen = r));
    return { ws, next, opened };
  }

  test("the Grove tab's board is pushed to a watcher and stops with it", async () => {
    const c = openWs();
    await c.opened;
    c.ws.send(JSON.stringify({ t: "grove.watch" }));
    const g = await c.next((m) => m.t === "grove");
    expect(g.board.rows[0]).toMatchObject({ repo: "demo", folder: "quick-Thing", workspace: "w1", needsYou: true, state: "in review", ahead: 2, dirty: 1, model: "sonnet-5.5" });
    expect(g.board.rows[0].pr).toMatchObject({ number: 7, checks: { passed: 0, failed: 1, pending: 0 } });
    c.ws.send(JSON.stringify({ t: "grove.unwatch" }));
    c.ws.close();
  });

  test("serves only the API when GM_SERVE_WEB=0", async () => {
    const off = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, webRoot: WEB, serveWeb: false, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC) });
    try {
      expect((await fetch(`http://127.0.0.1:${off.server.port}/`)).status).toBe(404);
      expect(await (await fetch(`http://127.0.0.1:${off.server.port}/healthz`)).json()).toMatchObject({ ok: true });
    } finally {
      off.stop();
    }
    expect(configFromEnv({}).webRoot).toBeUndefined(); // no web app unless GM_WEB_ROOT names one
    expect(configFromEnv({ GM_WEB_ROOT: "/srv/app" }).webRoot).toBe("/srv/app");
    expect(configFromEnv({}).serveWeb).toBe(true); // a webRoot is served unless turned off
    expect(configFromEnv({ GM_SERVE_WEB: "1" }).serveWeb).toBe(true);
    expect(configFromEnv({ GM_SERVE_WEB: "0" }).serveWeb).toBe(false);
  });

  test("serves the web app in its webRoot, and nothing outside it", async () => {
    const res = await fetch(`http://${base}/`);
    expect(res.status).toBe(200);
    expect(await res.text()).toContain("Made-up app");
    expect((await fetch(`http://${base}/../package.json`)).status).toBe(404);
  });

  test("with no webRoot, serves the API only", async () => {
    const api = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC) });
    try {
      expect((await fetch(`http://127.0.0.1:${api.server.port}/`)).status).toBe(404);
      expect((await fetch(`http://127.0.0.1:${api.server.port}/info`)).status).toBe(200);
    } finally {
      api.stop();
    }
  });

  test("sends the session, streams a pane and types into it", async () => {
    const c = openWs();
    await c.opened;
    const s = await c.next((m) => m.t === "session" && m.view.connected);
    expect(s.view.panes[0]).toMatchObject({ pane_id: "w1:p1", status: "blocked" });

    c.ws.send(JSON.stringify({ t: "watch", pane: "w1:p1" }));
    const first = await c.next((m) => m.t === "frame");
    expect(first.full).toBe(true);
    expect(Buffer.from(first.bytes, "base64").toString()).toContain("hello from");
    const second = await c.next((m) => m.t === "frame");
    expect(Buffer.from(second.bytes, "base64").toString()).toBe("w1:p1"); // observed the right pane

    c.ws.send(JSON.stringify({ t: "send", id: 1, pane: "w1:p1", text: "yes, go ahead", submit: true }));
    await c.next((m) => m.t === "ok" && m.id === 1);
    const sent = fake.calls.filter((x) => x.method.startsWith("pane.send"));
    expect(sent).toEqual([
      { method: "pane.send_text", params: { pane_id: "w1:p1", text: "yes, go ahead" } },
      { method: "pane.send_keys", params: { pane_id: "w1:p1", keys: ["enter"] } },
    ]);

    // A command can ask for the input box to be emptied first, so a draft doesn't run into it.
    const before = fake.calls.length;
    c.ws.send(JSON.stringify({ t: "send", id: 20, pane: "w1:p1", text: "/usage", submit: true, clear: true }));
    await c.next((m) => m.t === "ok" && m.id === 20);
    const seq = fake.calls.slice(before).map((x) => (x.method === "pane.send_keys" ? x.params.keys.length : x.params.text ?? "?"));
    expect(seq).toEqual([24, "/usage", 1]);

    // A queued prompt resent with the same `once` key (after a reconnect) is typed once.
    const typed = () => fake.calls.filter((x) => x.method === "pane.send_text" && x.params.text === "queued prompt").length;
    c.ws.send(JSON.stringify({ t: "send", id: 21, pane: "w1:p1", text: "queued prompt", submit: true, once: "k-1" }));
    expect((await c.next((m) => m.id === 21)).duplicate).toBeUndefined();
    const again = openWs();
    await again.opened;
    await again.next((m) => m.t === "session" && m.view.connected);
    again.ws.send(JSON.stringify({ t: "send", id: 22, pane: "w1:p1", text: "queued prompt", submit: true, once: "k-1" }));
    expect(await again.next((m) => m.id === 22)).toMatchObject({ t: "ok", duplicate: true });
    again.ws.close();
    expect(typed()).toBe(1);

    c.ws.send(JSON.stringify({ t: "keys", id: 2, pane: "w1:p1", keys: ["prefix+q"] }));
    expect((await c.next((m) => m.id === 2)).t).toBe("error");
    c.ws.send(JSON.stringify({ t: "keys", id: 3, pane: "w9:p9", keys: ["enter"] }));
    expect((await c.next((m) => m.id === 3)).message).toBe("no such pane");
    c.ws.close();
  });

  test("types a connection's keys into the pane in the order they were sent", async () => {
    // Direct typing sends a message per keystroke. herdr takes each request on its own socket,
    // so without waiting for one to land before the next, "ls" could arrive as "sl".
    const c = openWs();
    await c.opened;
    await c.next((m) => m.t === "session" && m.view.connected);
    fake.setTypingDelay(30);
    const before = fake.calls.length;
    const overlapBefore = fake.typingOverlap.length;
    try {
      c.ws.send(JSON.stringify({ t: "send", id: 40, pane: "w1:p1", text: "l", submit: false }));
      c.ws.send(JSON.stringify({ t: "keys", id: 41, pane: "w1:p1", keys: ["s"] }));
      c.ws.send(JSON.stringify({ t: "send", id: 42, pane: "w1:p1", text: " -la", submit: true }));
      await c.next((m) => m.t === "ok" && m.id === 42);
    } finally {
      fake.setTypingDelay(0);
    }
    const seq = fake.calls.slice(before).map((x) => (x.method === "pane.send_text" ? x.params.text : x.params.keys.join(",")));
    expect(seq).toEqual(["l", "s", " -la", "enter"]);
    expect(fake.typingOverlap.slice(overlapBefore)).toEqual([0, 0, 0, 0]); // each waited for the one before
    c.ws.close();
  });

  test("creates, renames and closes a space", async () => {
    const c = openWs();
    await c.opened;
    await c.next((m) => m.t === "session" && m.view.connected);
    c.ws.send(JSON.stringify({ t: "space.create", id: 10, label: "  scratch  ", cwd: "/tmp" }));
    await c.next((m) => m.t === "ok" && m.id === 10);
    c.ws.send(JSON.stringify({ t: "space.create", id: 11, label: "x", cwd: "relative/dir" }));
    expect((await c.next((m) => m.id === 11)).t).toBe("error");
    c.ws.send(JSON.stringify({ t: "space.create", id: 12, label: "   " }));
    expect((await c.next((m) => m.id === 12)).t).toBe("error");
    c.ws.send(JSON.stringify({ t: "space.rename", id: 13, space: "w1", label: "renamed" }));
    await c.next((m) => m.t === "ok" && m.id === 13);
    c.ws.send(JSON.stringify({ t: "space.close", id: 14, space: "w9" }));
    expect((await c.next((m) => m.id === 14)).message).toBe("no such space");
    c.ws.send(JSON.stringify({ t: "space.close", id: 15, space: "w1" }));
    await c.next((m) => m.t === "ok" && m.id === 15);
    const ws = fake.calls.filter((x) => x.method.startsWith("workspace."));
    expect(ws).toEqual([
      { method: "workspace.create", params: { label: "scratch", cwd: "/tmp" } },
      { method: "workspace.rename", params: { workspace_id: "w1", label: "renamed" } },
      { method: "workspace.close", params: { workspace_id: "w1" } },
    ]);
    c.ws.close();
  });

  test("an event pushes fresh state to the phone", async () => {
    const c = openWs();
    await c.opened;
    await c.next((m) => m.t === "session" && m.view.connected);
    fake.setStatus("w1:p1", "done");
    fake.push({ event: "pane.agent_status_changed", data: { pane_id: "w1:p1", agent_status: "done" } });
    const s = await c.next((m) => m.t === "session" && m.view.panes.find((p: any) => p.pane_id === "w1:p1")?.status === "done", 2000);
    expect(s.view.connected).toBe(true);
    c.ws.close();
  });
});

describe("uploads and commands", () => {
  test("safe names, saved files, size limits", async () => {
    const { safeName, saveUpload, pruneUploads } = await import("../bridge/uploads");
    const { mkdtempSync, readFileSync, utimesSync, readdirSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    expect(safeName("../../etc/passwd")).toBe("passwd");
    expect(safeName("My Photo (1).JPG")).toBe("My_Photo_1_.JPG");
    expect(safeName("...")).toBe("file");
    const dir = mkdtempSync(join(tmpdir(), "gm-up-"));
    const saved = await saveUpload(dir, "shot one.png", new Uint8Array([1, 2, 3]));
    expect(saved).toMatchObject({ name: "shot_one.png", bytes: 3, image: true });
    expect([...readFileSync(saved.path)]).toEqual([1, 2, 3]);
    await expect(saveUpload(dir, "x.txt", new Uint8Array())).rejects.toThrow("empty");
    utimesSync(saved.path, new Date(2020, 1, 1), new Date(2020, 1, 1));
    expect(await pruneUploads(dir)).toBe(1);
    expect(readdirSync(dir)).toEqual([]);
  });

  test("slash commands: built-ins plus custom commands and skills, Claude only", async () => {
    const { listCommands, frontmatter } = await import("../bridge/chat/commands");
    const { mkdtempSync, mkdirSync, writeFileSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    expect(frontmatter("---\nname: deploy\ndescription: \"Ship it\"\n---\nbody")).toEqual({ name: "deploy", description: "Ship it" });
    const home = mkdtempSync(join(tmpdir(), "gm-home-"));
    mkdirSync(join(home, ".claude", "commands"), { recursive: true });
    writeFileSync(join(home, ".claude", "commands", "standup.md"), "---\ndescription: Write the standup\n---\n");
    mkdirSync(join(home, ".claude", "skills", "tidy"), { recursive: true });
    writeFileSync(join(home, ".claude", "skills", "tidy", "SKILL.md"), "---\nname: tidy\ndescription: Clean up\n---\n");
    const list = await listCommands("claude", undefined, { HOME: home });
    expect(list.find((c) => c.name === "model")).toMatchObject({ kind: "builtin" });
    expect(list.find((c) => c.name === "standup")).toMatchObject({ kind: "command", description: "Write the standup" });
    expect(list.find((c) => c.name === "tidy")).toMatchObject({ kind: "skill" });
    const agy = await listCommands("agy", undefined, { HOME: home });
    expect(agy.find((c) => c.name === "model")?.kind).toBe("builtin");
    expect(agy.find((c) => c.name === "review")).toBeUndefined(); // that one is Claude's
    expect(await listCommands("gemini", undefined, { HOME: home })).toEqual([]);
  });
});

describe("status line data", () => {
  const input = {
    session_id: "abc-123",
    model: { id: "claude-sonnet-5-5", display_name: "Sonnet" },
    cost: { total_cost_usd: 0.5 },
    context_window: { context_window_size: 200000, used_percentage: 8 },
    rate_limits: { five_hour: { used_percentage: 23.5, resets_at: 1738425600 }, seven_day: { used_percentage: 41.2, resets_at: 1738857600 } },
  };

  test("keeps what the phone needs and nothing else", async () => {
    const { summarize } = await import("../bridge/status");
    expect(summarize(input, 5)).toEqual({
      at: 5,
      model: "claude-sonnet-5-5",
      modelName: "Sonnet",
      costUsd: 0.5,
      context: { size: 200000, pct: 8 },
      limits: { fiveHour: { pct: 23.5, resetsAt: 1738425600 }, sevenDay: { pct: 41.2, resetsAt: 1738857600 }, spend: undefined },
    });
    expect(summarize({}).limits).toEqual({ fiveHour: undefined, sevenDay: undefined, spend: undefined });
  });

  test("a session reads its own file; plan limits fall back to the account's", async () => {
    const { summarize, saveStatus, readLive } = await import("../bridge/status");
    const { mkdtempSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    const dir = mkdtempSync(join(tmpdir(), "gm-status-"));
    expect(await readLive(dir, "abc-123")).toBeNull();
    await saveStatus(dir, "abc-123", summarize(input, 1));
    // Another session that has no limits yet still gets the account's.
    await saveStatus(dir, "other-1", summarize({ session_id: "other-1", model: { id: "claude-opus-5-5" } }, 2));
    expect((await readLive(dir, "abc-123"))?.limits.fiveHour?.pct).toBe(23.5);
    const other = await readLive(dir, "other-1");
    expect(other?.model).toBe("claude-opus-5-5");
    expect(other?.limits.sevenDay?.pct).toBe(41.2);
    // A hostile session id never reaches the filesystem.
    expect((await readLive(dir, "../../etc/passwd"))?.limits.fiveHour?.pct).toBe(23.5);
    expect((await readLive(dir, "../../etc/passwd"))?.model).toBeUndefined();
  });

  test("a session of an account with its own command never shows or leaves the person's plan limits", async () => {
    const { readLive } = await import("../bridge/status");
    const { mkdtempSync, existsSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    const dir = mkdtempSync(join(tmpdir(), "gm-status-"));
    const run = async (sid: string, extra: Record<string, string>) => {
      const p = Bun.spawn(["bun", join(import.meta.dir, "..", "scripts", "statusline.ts")], {
        stdin: new TextEncoder().encode(JSON.stringify({ ...input, session_id: sid })),
        env: { ...process.env, GROVE_ACCOUNT_COMMAND: "", ...extra, GM_STATUS_DIR: dir },
        stdout: "pipe",
      });
      return await new Response(p.stdout).text();
    };
    // grove's start script sets GROVE_ACCOUNT_COMMAND: the gateway's session saves no limits, and prints none.
    const line = await run("gate-1", { GROVE_ACCOUNT_COMMAND: "client" });
    expect(line).not.toContain("5h");
    expect(existsSync(join(dir, "account.json"))).toBe(false);
    const gate = await readLive(dir, "gate-1");
    expect(gate?.gateway).toBe(true);
    expect(gate?.limits).toEqual({});
    // The person's own session saves them, and the gateway's still gets none of the account's.
    expect(await run("own-1", {})).toContain("5h 24%");
    expect((await readLive(dir, "own-1"))?.limits.fiveHour?.pct).toBe(23.5);
    expect((await readLive(dir, "gate-1"))?.limits).toEqual({});
  });
});

test("agy's model and effort are read from the last lines of its screen", async () => {
  const { parseAgyStatus } = await import("../bridge/chat/agystatus");
  const screen = "> \n────\n? for shortcuts" + " ".repeat(60) + "auto · Gemini 4 Carbon · medium\n";
  expect(parseAgyStatus(screen)).toEqual({ mode: "auto", model: "Gemini 4 Carbon", effort: "medium" });
  expect(parseAgyStatus("nothing useful here\n")).toBeNull();
  // text in the middle of the screen is not the status line
  expect(parseAgyStatus("x · Gemini 4 Neon · high\n" + "\n".repeat(10) + "done")).toBeNull();
});
