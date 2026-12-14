// A grove with its own herdr (WSL's, on a Windows PC): the bridge reads it through a relay,
// keys its panes by grove, and sends every ask about a pane to the herdr that has it.
// Two fake herdrs here number their panes the same ("w1:p1" in both), as two real ones do.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { claudeProjectFolder } from "../bridge/chat/claude";
import { HerdrClient } from "../bridge/herdr";
import { scopedId, unscope, wslHome } from "../bridge/herdrs";
import { Relay } from "../bridge/relay";
import { startBridge } from "../bridge/server";
import { parseGroves, type GroveSpec } from "../bridge/groves";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC, GROVE_DOC_B } from "./grove-fixture";

const SID = "5b0c3a1e-7f2d-4c11-9a8e-1f2e3d4c5b6a";
const SPECS: GroveSpec[] = parseGroves([
  { id: "a", name: "Desk" },
  { id: "b", name: "Box", wsl: true },
]);
const runGroveFor = (spec: GroveSpec) => async () => JSON.stringify(spec.id === "a" ? GROVE_DOC : GROVE_DOC_B);
const fakeRelay = (fake: FakeHerdr, home: string) => [process.execPath, join(import.meta.dir, "fake-relay.ts"), fake.socketPath, fake.herdrBin, home];

/** The second herdr's panes: the same "w1:p1" as the first's, and a "w1:p3" only it has. */
const PANES_B = [
  {
    pane_id: "w1:p1",
    terminal_id: "term_b1",
    workspace_id: "w1",
    tab_id: "w1:t1",
    focused: true,
    agent: "claude",
    agent_status: "blocked",
    terminal_title_stripped: "Port the parser",
    cwd: "/home/me/api",
    agent_session: { source: "herdr:claude", agent: "claude", kind: "id", value: SID },
  },
  { pane_id: "w1:p3", terminal_id: "term_b3", workspace_id: "w1", tab_id: "w1:t1", focused: false, agent_status: "unknown", cwd: "/home/me" },
];

function client(port: number) {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
  const msgs: any[] = [];
  ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
  const wait = async (pred: (m: any) => boolean, ms = 4000) => {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      const i = msgs.findIndex(pred);
      if (i >= 0) return msgs.splice(i, 1)[0];
      await Bun.sleep(20);
    }
    throw new Error("timed out");
  };
  const opened = new Promise((r) => (ws.onopen = r));
  return { ws, wait, opened, send: (m: unknown) => ws.send(JSON.stringify(m)) };
}

describe("pane keys", () => {
  test("a grove's own herdr's ids get the grove in front; the bridge's own keep theirs", () => {
    expect(scopedId("", "w1:p1")).toBe("w1:p1");
    expect(scopedId("wsl", "w1:p1")).toBe("wsl/w1:p1");
    expect(unscope("wsl/w1:p1")).toEqual({ host: "wsl", id: "w1:p1" });
    expect(unscope("w1:p1")).toEqual({ host: "", id: "w1:p1" });
  });
  test("WSL's home, as Windows reaches it", () => {
    expect(wslHome({ socket: "", home: "/home/me", distro: "Ubuntu" }, "win32")).toBe("\\\\wsl.localhost\\Ubuntu\\home\\me");
    expect(wslHome({ socket: "", home: "/home/me", distro: "Ubuntu" }, "linux")).toBe("/home/me");
    expect(wslHome({ socket: "", home: "/tmp/x", distro: "" }, "win32")).toBe("/tmp/x");
  });
});

describe("two herdrs behind one bridge", () => {
  let fakeA: FakeHerdr;
  let fakeB: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let port: number;

  beforeAll(async () => {
    // b's agents keep their transcripts in b's home, which the relay reports.
    const homeB = mkdtempSync(join(tmpdir(), "gm-home-b-"));
    const dir = join(homeB, ".claude", "projects", claudeProjectFolder("/home/me/api"));
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, `${SID}.jsonl`), JSON.stringify({ type: "user", uuid: "u1", message: { content: "from the second herdr" } }) + "\n");
    fakeA = await startFakeHerdr();
    fakeB = await startFakeHerdr({ panes: PANES_B });
    fakeB.setScreen("w1:p1", "Do you want to proceed?\n❯ 1. Yes\n  2. No (esc)\n");
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fakeA.socketPath,
      herdrBin: fakeA.herdrBin,
      allowUsers: [],
      allowLocal: true,
      env: { HOME: mkdtempSync(join(tmpdir(), "gm-home-a-")) },
      groves: SPECS,
      runGroveFor,
      relayFor: () => fakeRelay(fakeB, homeB),
      jira: null,
    });
    await bridge.ready;
    port = bridge.server.port!;
  });
  afterAll(() => {
    bridge.stop();
    fakeA.close();
    fakeB.close();
  });

  test("the session has both herdrs' panes, the second's keyed by its grove, and says which grove each is", async () => {
    const c = client(port);
    const s = await c.wait((m) => m.t === "session" && m.view.panes.length === 4);
    const ids = s.view.panes.map((p: any) => [p.pane_id, p.workspace_id, p.herdr, p.grove]);
    expect(ids).toContainEqual(["w1:p1", "w1", "", "a"]);
    expect(ids).toContainEqual(["b/w1:p1", "b/w1", "b", "b"]);
    expect(ids).toContainEqual(["b/w1:p3", "b/w1", "b", "b"]);
    expect(s.view.connected).toBe(true);
    expect(s.view.herdrs.map((h: any) => [h.id, h.grove, h.connected])).toEqual([["", "a", true], ["b", "b", true]]);
    c.ws.close();
  });

  test("a grove's rows name workspaces the way its herdr's panes do", async () => {
    const c = client(port);
    await c.opened;
    c.send({ t: "grove.watch" });
    const g = await c.wait((m) => m.t === "grove" && m.board?.rows.length === 2);
    expect(g.board.rows.map((r: any) => [r.grove, r.workspace])).toEqual([["a", "w1"], ["b", "b/w1"]]);
    expect(g.groves.map((x: any) => [x.id, x.herdr, x.herdrError])).toEqual([["a", true, ""], ["b", true, ""]]);
    c.ws.close();
  });

  test("typing goes to the herdr whose pane it is, never the other one with the same id", async () => {
    const c = client(port);
    await c.opened;
    const before = { a: fakeA.calls.length, b: fakeB.calls.length };
    c.send({ t: "send", id: 1, pane: "b/w1:p1", text: "hi", submit: true });
    await c.wait((m) => m.t === "ok" && m.id === 1);
    c.send({ t: "keys", id: 2, pane: "b/w1:p1", keys: ["esc"] });
    await c.wait((m) => m.t === "ok" && m.id === 2);
    const typed = (calls: FakeHerdr["calls"], from: number) => calls.slice(from).filter((x) => x.method.startsWith("pane.send"));
    expect(typed(fakeB.calls, before.b).map((x) => [x.method, x.params.pane_id])).toEqual([
      ["pane.send_text", "w1:p1"],
      ["pane.send_keys", "w1:p1"],
      ["pane.send_keys", "w1:p1"],
    ]);
    expect(typed(fakeA.calls, before.a)).toEqual([]);

    c.send({ t: "keys", id: 3, pane: "w1:p1", keys: ["enter"] });
    await c.wait((m) => m.t === "ok" && m.id === 3);
    expect(typed(fakeA.calls, before.a).map((x) => x.params.pane_id)).toEqual(["w1:p1"]);
    expect(typed(fakeB.calls, before.b).length).toBe(3);
    c.ws.close();
  });

  test("the live view observes the pane in its own herdr; an unkeyed id is not the other herdr's", async () => {
    const c = client(port);
    await c.opened;
    c.send({ t: "watch", pane: "b/w1:p3", cols: 80, rows: 24 });
    const f = await c.wait((m) => m.t === "frame" && !m.full);
    expect(f.pane).toBe("b/w1:p3");
    expect(Buffer.from(f.bytes, "base64").toString()).toBe("w1:p3"); // the fake observer echoes the id it was given
    c.send({ t: "unwatch" });
    c.send({ t: "watch", pane: "w1:p3", cols: 80, rows: 24 });
    expect((await c.wait((m) => m.t === "closed")).reason).toBe("no such pane");
    c.ws.close();
  });

  test("the chat view reads the transcript from that herdr's home, and its dialog from its screen", async () => {
    const c = client(port);
    await c.opened;
    c.send({ t: "chat", pane: "b/w1:p1" });
    const chat = await c.wait((m) => m.t === "chat" && m.reset);
    expect(chat.pane).toBe("b/w1:p1");
    expect(chat.items.map((i: any) => i.text)).toEqual(["from the second herdr"]);
    const prompt = await c.wait((m) => m.t === "prompt" && m.prompt);
    expect(prompt.prompt.options.map((o: any) => o.label)).toEqual(["Yes", "No (esc)"]);
    c.send({ t: "choose", id: 4, pane: "b/w1:p1", index: 1, label: "No (esc)" });
    await c.wait((m) => m.t === "ok" && m.id === 4);
    expect(fakeB.calls.filter((x) => x.method === "pane.read").length).toBeGreaterThan(0);
    expect(fakeA.calls.filter((x) => x.method === "pane.read").length).toBe(0);
    c.send({ t: "unchat" });
    c.ws.close();
  });

  test("a space of the second herdr is renamed there", async () => {
    const c = client(port);
    await c.opened;
    c.send({ t: "space.rename", id: 5, space: "b/w1", label: "renamed" });
    await c.wait((m) => m.t === "ok" && m.id === 5);
    expect(fakeB.calls.filter((x) => x.method === "workspace.rename").map((x) => x.params)).toEqual([{ workspace_id: "w1", label: "renamed" }]);
    expect(fakeA.calls.filter((x) => x.method === "workspace.rename")).toEqual([]);
    c.ws.close();
  });
});

describe("a grove whose own herdr can't be reached", () => {
  let fakeA: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;

  beforeAll(async () => {
    fakeA = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fakeA.socketPath,
      herdrBin: fakeA.herdrBin,
      allowUsers: [],
      allowLocal: true,
      groves: SPECS,
      runGroveFor,
      // As when WSL has no python3: the relay says why on stderr and exits.
      relayFor: () => [process.execPath, "-e", "console.error('bash: python3: command not found'); process.exit(127)"],
      jira: null,
    });
    await bridge.ready;
  });
  afterAll(() => {
    bridge.stop();
    fakeA.close();
  });

  test("its rows still show with the reason, the bridge's own panes work, and its keys are refused", async () => {
    const c = client(bridge.server.port!);
    const s = await c.wait((m) => m.t === "session" && m.view.herdrs?.[1]?.error);
    expect(s.view.panes.map((p: any) => p.pane_id).sort()).toEqual(["w1:p1", "w1:p2"]);
    expect(s.view.herdrs[1]).toMatchObject({ id: "b", grove: "b", connected: false });
    expect(s.view.herdrs[1].error).toContain("python3: command not found");
    c.send({ t: "grove.watch" });
    const g = await c.wait((m) => m.t === "grove" && m.board?.rows.length === 2 && m.groves[1].herdrError);
    expect(g.groves[1].herdrError).toContain("python3");
    expect(g.groves[0].herdrError).toBe("");
    c.send({ t: "keys", id: 1, pane: "b/w1:p1", keys: ["enter"] });
    expect((await c.wait((m) => m.t === "error" && m.id === 1)).message).toBe("no such pane");
    c.send({ t: "keys", id: 2, pane: "w1:p1", keys: ["enter"] });
    await c.wait((m) => m.t === "ok" && m.id === 2);
    c.ws.close();
  });
});

// The real relay, on a machine that can run it against a fake herdr's Unix socket.
const python = process.platform === "win32" ? null : Bun.which("python3");
describe.skipIf(!python)("wsl-relay.py", () => {
  test("carries requests, events and an observer for herdr, each on its own channel", async () => {
    const fake = await startFakeHerdr();
    const cmd = ["env", `HERDR_SOCKET_PATH=${fake.socketPath}`, `HERDR_BIN=${fake.herdrBin}`, python!, "-u", join(import.meta.dir, "..", "bridge", "wsl-relay.py")];
    let info: any = null;
    const relay = new Relay(cmd, (i) => (info = i));
    const c = new HerdrClient(relay.dial);
    const [snap, read] = await Promise.all([c.snapshot(), c.readPane("w1:p1")]);
    expect(snap.panes.map((p) => p.pane_id)).toEqual(["w1:p1", "w1:p2"]);
    expect(read).toBe("");
    await c.sendKeys("w1:p1", ["enter"]);
    expect(info.socket).toBe(fake.socketPath);
    const frames: string[] = [];
    await new Promise<void>((done) => {
      const link = relay.observe("w1:p2", 80, 24, {
        line: (l) => {
          frames.push(JSON.parse(l).type);
          if (frames.length === 2) (link.close(), done());
        },
        close: () => done(),
      });
    });
    expect(frames).toEqual(["terminal.frame", "terminal.frame"]);
    await expect(c.request("no.such")).rejects.toThrow("no.such");
    relay.stop();
    fake.close();
  });
});
