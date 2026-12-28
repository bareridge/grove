// The pins extension: it names the grove and pane an ask is for and passes it to `grove pins`.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { pins } from "../bridge/pins";
import { startBridge } from "../bridge/server";
import { slimRow } from "../bridge/grove";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const AGENT = { repo: "demo", folder: "quick-Thing", name: "Login page", pinned: true, use: 6912.585 };

describe("pins", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let ws: WebSocket;
  const ran: string[][] = [];
  const msgs: any[] = [];
  let old = false;

  beforeAll(async () => {
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      env: {},
      runGrove: async (args) => {
        if (args[0] !== "pins") return JSON.stringify(GROVE_DOC);
        if (old) throw Object.assign(new Error("failed"), { stderr: "grove: error: argument <command>: invalid choice: 'pins' (choose from ...)" });
        ran.push(args);
        if (args[1] === "list") return JSON.stringify({ version: 1, agents: [{ pane: "w1:p1", ...AGENT }], worktrees: [] });
        return JSON.stringify({ version: 1, ok: true, agent: AGENT, imported: 1 });
      },
      extensions: [pins()],
    });
    await bridge.ready;
    ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
    ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
    await new Promise((r) => (ws.onopen = r));
  });
  afterAll(() => {
    ws.close();
    bridge.stop();
    fake.close();
  });

  const ask = async (m: Record<string, unknown>) => {
    ws.send(JSON.stringify(m));
    for (let i = 0; i < 300; i++) {
      const at = msgs.findIndex((x) => x.id === m.id);
      if (at >= 0) return msgs.splice(at, 1)[0];
      await Bun.sleep(10);
    }
    throw new Error("no answer");
  };

  test("lists every agent pane", async () => {
    expect(await ask({ t: "pins.get", id: 1 })).toEqual({ t: "pins", id: 1, agents: [{ grove: "local", pane: "w1:p1", ...AGENT }], errors: [] });
  });

  test("changes an agent by pane or by worktree, as one grove command each", async () => {
    ran.length = 0;
    expect(await ask({ t: "pins.pin", id: 2, pane: "w1:p1", pinned: true })).toEqual({ t: "pins.result", id: 2, ok: true, agent: { grove: "local", pane: "w1:p1", ...AGENT } });
    await ask({ t: "pins.pin", id: 3, repo: "demo", folder: "quick-Thing", pinned: false });
    await ask({ t: "pins.name", id: 4, pane: "w1:p1", name: "--force" });
    await ask({ t: "pins.open", id: 5, pane: "w1:p1" });
    expect(ran).toEqual([
      ["pins", "pin", "--pane=w1:p1", "--json"],
      ["pins", "unpin", "demo", "quick-Thing", "--json"],
      ["pins", "name", "--pane=w1:p1", "--name=--force", "--json"],
      ["pins", "open", "--pane=w1:p1", "--json"],
    ]);
  });

  test("refuses what names no agent, and runs nothing", async () => {
    ran.length = 0;
    expect((await ask({ t: "pins.pin", id: 6, pane: "w9:p9", pinned: true })).error).toBe("no such pane");
    expect((await ask({ t: "pins.open", id: 7, repo: "--json", folder: "x" })).ok).toBe(false);
    expect((await ask({ t: "pins.open", id: 8 })).ok).toBe(false);
    expect((await ask({ t: "pins.import", id: 9, items: "all" })).ok).toBe(false);
    expect(ran).toEqual([]);
  });

  test("imports a phone's book with each live pane named as grove knows it", async () => {
    ran.length = 0;
    expect(await ask({ t: "pins.import", id: 10, items: [{ pane: "w1:p1", name: " Mine ", pinned: true }, { session: "gone", pinned: true }] })).toEqual({ t: "pins.result", id: 10, ok: true });
    expect(ran.length).toBe(1);
    expect(JSON.parse(ran[0][2].slice("--items=".length))).toEqual([{ name: "Mine", pinned: true, pane: "w1:p1" }, { session: "gone", pinned: true }]);
  });

  test("says an older grove has none", async () => {
    old = true;
    expect((await ask({ t: "pins.pin", id: 11, pane: "w1:p1", pinned: true })).error).toBe("This grove is older than grove pins: update grove.");
    expect((await ask({ t: "pins.get", id: 12 })).errors).toEqual(["This grove is older than grove pins: update grove."]);
    old = false;
  });

  test("a board row carries pins only when grove sends them", () => {
    expect(slimRow({ pinned: true, name: "Mine", use: 1.5 })).toMatchObject({ pinned: true, name: "Mine", use: 1.5 });
    expect("pinned" in slimRow({})).toBe(false);
  });
});
