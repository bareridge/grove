// The core bridge runs without bridge/mobile/, and extensions plug messages into it.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ExtensionFactory } from "../bridge/extension";
import { startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

function openWs(port: number) {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
  const msgs: any[] = [];
  ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
  const next = async (pred: (m: any) => boolean, ms = 3000) => {
    for (let waited = 0; waited < ms; waited += 10) {
      const i = msgs.findIndex(pred);
      if (i >= 0) return msgs.splice(i, 1)[0];
      await Bun.sleep(10);
    }
    throw new Error("timed out waiting for message");
  };
  const opened = new Promise((r) => (ws.onopen = r));
  return { ws, next, opened };
}

let fake: FakeHerdr;
beforeAll(async () => {
  fake = await startFakeHerdr();
});
afterAll(() => fake.close());

const base = () => ({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC) });

describe("the core bridge", () => {
  test("lists no extensions and refuses mobile messages as unknown", async () => {
    const b = startBridge(base());
    await b.ready;
    try {
      const c = openWs(b.server.port!);
      await c.opened;
      expect((await c.next((m) => m.t === "bridge")).bridge.extensions).toEqual([]);
      c.ws.send(JSON.stringify({ t: "notify.get", id: 1 }));
      expect(await c.next((m) => m.id === 1)).toEqual({ t: "error", id: 1, message: "unknown message notify.get" });
      c.ws.close();
      expect((await (await fetch(`http://127.0.0.1:${b.server.port}/info`)).json()).extensions).toEqual([]);
    } finally {
      b.stop();
    }
  });

  test("imports nothing from bridge/mobile/", () => {
    const dir = join(import.meta.dir, "..", "bridge");
    const core = [...new Bun.Glob("**/*.ts").scanSync({ cwd: dir })].filter((f) => !f.startsWith("mobile/") && f !== "main.ts");
    expect(core.length).toBeGreaterThan(10);
    for (const f of core) expect({ f, mobile: /from "\.{1,2}\/(\.\.\/)*mobile/.test(readFileSync(join(dir, f), "utf8")) }).toEqual({ f, mobile: false });
  });
});

describe("an extension", () => {
  const events: string[] = [];
  const echo: ExtensionFactory = (host) => ({
    name: "echo",
    messages: {
      "echo.say": (conn, m) => {
        conn.data.said = ((conn.data.said as number) ?? 0) + 1;
        conn.send({ t: "echo", id: m.id, text: m.text, user: conn.user, said: conn.data.said, groves: host.groves.info().length });
      },
      // A core message: the core's handler wins.
      "bridge.get": (conn) => conn.send({ t: "hijacked" }),
      "echo.fail": () => {
        throw new Error("echo broke");
      },
    },
    http: {
      "/echo": (req, { url, user }) => (req.method === "GET" ? Response.json({ q: url.searchParams.get("q"), user, channel: host.channel }) : null),
      // A core path: the core's handler wins.
      "/info": () => Response.json({ hijacked: true }),
    },
    start: () => void events.push("start"),
    stop: () => void events.push("stop"),
    close: (conn) => void events.push(`close ${conn.data.said ?? 0}`),
  });

  test("is listed, handles its messages and HTTP routes, can't take over the core's, and is started, closed and stopped", async () => {
    const b = startBridge({ ...base(), channel: "edge", extensions: [echo] });
    await b.ready;
    expect(events).toEqual(["start"]);
    const c = openWs(b.server.port!);
    await c.opened;
    expect((await c.next((m) => m.t === "bridge")).bridge.extensions).toEqual(["echo"]);
    c.ws.send(JSON.stringify({ t: "echo.say", id: 1, text: "hi" }));
    expect(await c.next((m) => m.id === 1)).toEqual({ t: "echo", id: 1, text: "hi", user: "local", said: 1, groves: 1 });
    c.ws.send(JSON.stringify({ t: "echo.say", id: 2, text: "again" }));
    expect((await c.next((m) => m.id === 2)).said).toBe(2);
    c.ws.send(JSON.stringify({ t: "bridge.get" }));
    expect((await c.next((m) => m.t === "bridge" || m.t === "hijacked")).t).toBe("bridge");
    c.ws.send(JSON.stringify({ t: "echo.fail", id: 3 }));
    expect(await c.next((m) => m.id === 3)).toEqual({ t: "error", id: 3, message: "echo broke" });
    const httpBase = `http://127.0.0.1:${b.server.port}`;
    expect(await (await fetch(`${httpBase}/echo?q=hi`)).json()).toEqual({ q: "hi", user: "local", channel: "edge" });
    expect((await fetch(`${httpBase}/echo`, { method: "POST" })).status).toBe(404);
    expect((await (await fetch(`${httpBase}/info`)).json()).hijacked).toBeUndefined();
    c.ws.close();
    for (let i = 0; i < 100 && !events.includes("close 2"); i++) await Bun.sleep(10);
    b.stop();
    expect(events).toEqual(["start", "close 2", "stop"]);
  });
});
