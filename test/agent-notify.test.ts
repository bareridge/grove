// Agent messages (`grove notify`): checked, limited, told once, kept, and forwarded to
// linked bridges; on the local socket and over the WebSocket, through real bridges.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { startBridge } from "../bridge/server";
import { mobile, mobileConfigFromEnv, notifySocketPath } from "../bridge/mobile";
import { AgentGate, RateLimit, agentNotice, cleanMessage, forwardedNotice, type AgentMessage } from "../bridge/mobile/agent";
import { dataOf } from "../bridge/mobile/fcm";
import { forwardOnce, forwardTargets, forwardUrl } from "../bridge/mobile/forward";
import { Notifier, cleanPrefs, defaultPrefs, forPrefs, payloadFor, type Delivery, type Payload } from "../bridge/mobile/notify";
import { locate } from "../bridge/peer";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const sender = { machine: "desk", worktree: "api/GH-7-Thing", agent: "claude" };
const msg = (m: Partial<AgentMessage> = {}): AgentMessage => ({ title: "Build done", body: "All green", priority: "default", ...m });

describe("what a sender may send", () => {
  test("a title is needed; text is trimmed, cut and made one line (a body keeps its lines)", () => {
    expect(cleanMessage({})).toBe("Give the message a title.");
    expect(cleanMessage({ title: "  \n " })).toBe("Give the message a title.");
    const m = cleanMessage({ title: ` a\tb\u0007${"x".repeat(300)}`, body: "line 1\nline 2\u0000" }) as AgentMessage;
    expect(m.title.startsWith("a b ")).toBe(true);
    expect(m.title.length).toBe(120);
    expect(m.body).toBe("line 1\nline 2");
    expect(m.priority).toBe("default");
    expect((cleanMessage({ title: "t", body: "y".repeat(5000) }) as AgentMessage).body.length).toBe(1000);
  });

  test("priority, link and tag are checked", () => {
    expect(cleanMessage({ title: "t", priority: "urgent" })).toMatchObject({ priority: "urgent" });
    expect(cleanMessage({ title: "t", priority: "max" })).toBe("priority is one of low, default, high, urgent.");
    expect(cleanMessage({ title: "t", link: "https://example.test/pr/1" })).toMatchObject({ link: "https://example.test/pr/1" });
    expect(cleanMessage({ title: "t", link: "javascript:alert(1)" })).toBe("link is an http or https URL.");
    expect(cleanMessage({ title: "t", link: "not a url" })).toBe("link is an http or https URL.");
    expect(cleanMessage({ title: "t", tag: "build:api" })).toMatchObject({ tag: "build:api" });
    expect(cleanMessage({ title: "t", tag: "has space" })).toMatch(/^tag is/);
    expect(cleanMessage({ title: "t", tag: "x".repeat(65) })).toMatch(/^tag is/);
    expect(cleanMessage({ title: "t", link: "", tag: "", priority: "" })).toEqual({ title: "t", body: "", priority: "default" });
  });
});

describe("the notice an agent message becomes", () => {
  test("kind agent, its sender, a tag the same on every bridge", () => {
    const n = agentNotice(msg({ priority: "high", link: "https://example.test/x", tag: "build" }), { ...sender, pane: "w1:p1", grove: { id: "local", name: "Desk" } }, 1000, "msg:abc");
    expect(n).toEqual({
      id: "msg:abc",
      kind: "agent",
      what: "message",
      grove: "local",
      groveName: "Desk",
      title: "Build done",
      body: "All green",
      tag: "msg:desk:api/GH-7-Thing:build",
      at: 1000,
      priority: "high",
      machine: "desk",
      worktree: "api/GH-7-Thing",
      agent: "claude",
      pane: "w1:p1",
      url: "https://example.test/x",
    });
    // No tag of its own: a tag of its own id, so it replaces nothing.
    expect(agentNotice(msg(), { ...sender, worktree: "" }, 1, "msg:x").tag).toBe("msg:desk:-:msg:x");
  });

  test("a forwarded one is rebuilt from what it may carry", () => {
    const n = agentNotice(msg({ link: "https://example.test/x", tag: "t1" }), { ...sender, pane: "w1:p1", grove: { id: "local", name: "Desk" } }, Date.now(), "msg:5b0c3a1e-7f2d");
    const f = forwardedNotice({ ...n, extra: "ignored", grove: "evil" }) as any;
    expect(f).toMatchObject({ id: n.id, kind: "agent", title: n.title, body: n.body, tag: n.tag, url: n.url, machine: "desk", worktree: "api/GH-7-Thing", agent: "claude", priority: "default", at: n.at });
    expect(f.pane).toBeUndefined(); // a pane of another machine means nothing here
    expect(f.grove).toBe("");
    expect(f.extra).toBeUndefined();
    expect(forwardedNotice({ ...n, kind: "waiting" })).toBe("Only agent messages are forwarded.");
    expect(forwardedNotice({ ...n, machine: "" })).toBe("A forwarded message names its machine.");
    expect(forwardedNotice({ ...n, id: "../x" })).toBe("A forwarded message keeps its id.");
    expect(forwardedNotice({ ...n, title: "" })).toBe("Give the message a title.");
    // A tag that isn't its machine's, or a time far off, is made again.
    expect((forwardedNotice({ ...n, tag: "pr:https://x" }) as any).tag).toBe(`msg:desk:api/GH-7-Thing:${n.id}`);
    expect((forwardedNotice({ ...n, at: 1 }) as any).at).toBeGreaterThan(n.at - 1000);
  });

  test("its push: kind and priority, and who sent it when there are no words", () => {
    const n = agentNotice(msg({ body: "", priority: "urgent" }), { ...sender, pane: "w1:p1" }, 1, "msg:a");
    const p = payloadFor([n], false)!;
    expect(p).toMatchObject({ title: "Build done", body: "api/GH-7-Thing · claude", open: "/?pane=w1%3Ap1", kind: "agent", priority: "urgent", count: 1 });
    expect(payloadFor([agentNotice(msg({ link: "https://example.test/x" }), sender, 1, "msg:b")], false)!.open).toBe("https://example.test/x");
    // Several: the highest priority; one kind only when all are.
    const two = payloadFor([agentNotice(msg({ priority: "low" }), sender, 1, "msg:c"), agentNotice(msg({ priority: "high", title: "Other" }), sender, 2, "msg:d")], false)!;
    expect(two).toMatchObject({ count: 2, kind: "agent", priority: "high" });
    const mixed = payloadFor([agentNotice(msg(), sender, 1, "msg:e"), { ...agentNotice(msg(), sender, 1, "msg:f"), kind: "waiting", priority: undefined }], false)!;
    expect(mixed.kind).toBeUndefined();
    // FCM carries the kind and priority, still no words.
    expect(dataOf(p)).toEqual({ count: "1", tag: "msg", open: "/?pane=w1%3Ap1", kind: "agent", priority: "urgent" });
  });

  test("a device's switches: the agent kind, and a muted worktree", () => {
    const n = agentNotice(msg(), sender, Date.now(), "msg:a");
    expect(forPrefs([n], defaultPrefs())).toHaveLength(1);
    expect(forPrefs([n], cleanPrefs({ kinds: { agent: false } }))).toHaveLength(0);
    const muted = cleanPrefs({ worktrees: { "api/GH-7-Thing": false, "bad name!": false } });
    expect(muted.worktrees).toEqual({ "api/GH-7-Thing": false });
    expect(forPrefs([n], muted)).toHaveLength(0);
    expect(forPrefs([{ ...n, worktree: "api/other" }], muted)).toHaveLength(1);
    // Other prefs leave the list alone; given, it replaces it.
    expect(cleanPrefs({ quiet: false }, muted).worktrees).toEqual({ "api/GH-7-Thing": false });
    expect(cleanPrefs({ worktrees: {} }, muted).worktrees).toEqual({});
  });

  test("a subscription saved before the agent kind gets it on", () => {
    const old = cleanPrefs({}, { kinds: { waiting: true, finished: false, pr: true, review: true }, groves: {}, quietHours: null, quiet: false } as any);
    expect(old.kinds).toEqual({ waiting: true, finished: false, pr: true, review: true, agent: true });
    expect(old.worktrees).toEqual({});
  });
});

describe("limits", () => {
  test("a token bucket: a burst, then one each interval", () => {
    const r = new RateLimit(2, 1000);
    expect(r.take("a", 0)).toBe(0);
    expect(r.take("a", 0)).toBe(0);
    expect(r.take("a", 0)).toBe(1000);
    expect(r.take("b", 0)).toBe(0); // its own bucket
    expect(r.take("a", 500)).toBe(500);
    expect(r.take("a", 1000)).toBe(0);
  });

  test("the same message is told once; a sender over its rate waits; others go on", () => {
    const g = new AgentGate({ senderBurst: 2, senderEveryMs: 60000, allBurst: 3, allEveryMs: 60000, dedupMs: 1000 });
    const a = agentNotice(msg(), sender, 0, "msg:1");
    expect(g.pass(a, 0)).toEqual({ notice: a });
    // The same words again, with a new id: a duplicate of the first, which costs nothing.
    expect(g.pass(agentNotice(msg(), sender, 0, "msg:2"), 0)).toEqual({ duplicate: a });
    // The same id again (a forwarded one coming back): a duplicate.
    expect("duplicate" in g.pass({ ...a, title: "changed" }, 0)).toBe(true);
    expect("notice" in g.pass(agentNotice(msg({ title: "Two" }), sender, 0, "msg:3"), 0)).toBe(true);
    expect(g.pass(agentNotice(msg({ title: "Three" }), sender, 0, "msg:4"), 0)).toMatchObject({ error: "Too many messages: try again in 60 s.", retryAfter: 60 });
    // Another worktree has its own rate, but the bridge's as a whole runs out.
    const other = { ...sender, worktree: "api/other" };
    expect("notice" in g.pass(agentNotice(msg(), other, 0, "msg:5"), 0)).toBe(true);
    expect(g.pass(agentNotice(msg({ title: "x" }), other, 0, "msg:6"), 0)).toMatchObject({ error: expect.stringContaining("Too many") });
    // After the de-dup window, the same words are a new message.
    const later = new AgentGate({ dedupMs: 1000 });
    expect("notice" in later.pass(agentNotice(msg(), sender, 0, "msg:7"), 0)).toBe(true);
    expect("notice" in later.pass(agentNotice(msg(), sender, 2000, "msg:8"), 2000)).toBe(true);
  });
});

describe("where it comes from", () => {
  test("the agent pane whose directory holds the process, the deepest one", () => {
    const panes: any[] = [
      { pane_id: "w1:p1", agent: "claude", cwd: "/home/me/dev/api" },
      { pane_id: "w2:p1", agent: "opencode", cwd: "/home/me/dev/api/GH-7-Thing" },
      { pane_id: "w3:p1", cwd: "/home/me/dev/api/GH-7-Thing/sub" }, // no agent
    ];
    expect(locate(panes, "/home/me/dev/api/GH-7-Thing/sub/deeper")).toMatchObject({ worktree: "api/GH-7-Thing", agent: "opencode", pane: { pane_id: "w2:p1" } });
    expect(locate(panes, "/home/me/dev/api-other")).toEqual({ worktree: "dev/api-other", agent: "", pane: undefined });
  });

  test("the socket's default place, and the off switch", () => {
    expect(notifySocketPath({ XDG_RUNTIME_DIR: "/run/user/1000" })).toBe(join("/run/user/1000", "grove-bridge", "notify.sock"));
    expect(notifySocketPath({ GM_NOTIFY_DIR: "/x/notify" })).toBe(join("/x/notify", "notify.sock"));
    expect(notifySocketPath({ GM_NOTIFY_SOCKET: "/y.sock" })).toBe("/y.sock");
    expect(mobileConfigFromEnv({ GM_AGENT_NOTIFY: "off", HOME: "/h" }).notifySocket).toBeUndefined();
    expect(mobileConfigFromEnv({ HOME: "/h", GM_NOTIFY_FORWARD: "lab.example.ts.net, nope://x" }).forward).toEqual(["wss://lab.example.ts.net/ws"]);
  });

  test("linked bridges' addresses", () => {
    expect(forwardUrl("lab.example.ts.net")).toBe("wss://lab.example.ts.net/ws");
    expect(forwardUrl("lab.example.ts.net:8443")).toBe("wss://lab.example.ts.net:8443/ws");
    expect(forwardUrl("https://lab.example.ts.net/")).toBe("wss://lab.example.ts.net/ws");
    expect(forwardUrl("wss://lab.example.ts.net/ws")).toBe("wss://lab.example.ts.net/ws");
    expect(forwardUrl("wss://lab.example.ts.net")).toBe("wss://lab.example.ts.net/ws");
    expect(forwardUrl("ws://127.0.0.1:7341/ws")).toBe("ws://127.0.0.1:7341/ws");
    expect(forwardUrl("ws://lab.example.ts.net/ws")).toBeNull(); // plain ws only on loopback
    expect(forwardUrl("http://lab.example.ts.net")).toBeNull();
    expect(forwardTargets(" a.test , ,a.test,ftp://b ")).toEqual({ urls: ["wss://a.test/ws"], bad: ["ftp://b"] });
    expect(forwardTargets(undefined)).toEqual({ urls: [], bad: [] });
  });
});

// ---- through real bridges ----------------------------------------------------------

function openWs(base: string) {
  const ws = new WebSocket(`ws://${base}/ws`);
  const msgs: any[] = [];
  let id = 1;
  ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
  const next = async (pred: (m: any) => boolean, ms = 3000) => {
    for (const end = Date.now() + ms; Date.now() < end; await Bun.sleep(10)) {
      const hit = msgs.find(pred);
      if (hit) return msgs.splice(msgs.indexOf(hit), 1)[0];
    }
    throw new Error("timed out waiting for a message");
  };
  const ask = (m: object) => {
    const n = id++;
    ws.send(JSON.stringify({ ...m, id: n }));
    return next((r) => r.id === n && (r.t === "ok" || r.t === "error"));
  };
  return { ws, next, ask, opened: new Promise((r) => (ws.onopen = r)) };
}

const ask = (path: string, m: unknown) =>
  new Promise<any>((resolve, reject) => {
    const c = connect(path);
    let buf = "";
    c.on("connect", () => c.write(JSON.stringify(m) + "\n"));
    c.on("data", (d) => (buf += d));
    c.on("end", () => resolve(JSON.parse(buf)));
    c.on("error", reject);
  });

const until = async (ok: () => boolean, ms = 3000) => {
  for (const end = Date.now() + ms; Date.now() < end; await Bun.sleep(10)) if (ok()) return;
  throw new Error("timed out");
};

const target = { endpoint: "https://push.example.test/device-1", keys: { p256dh: "made-up", auth: "made-up" } };
const fakeDelivery = (sent: Payload[]): Delivery => ({
  target: (t: any) => (t?.endpoint?.startsWith("https://") ? t : null),
  key: (t) => t.endpoint,
  info: async () => ({ publicKey: "made-up-key" }),
  send: async (_t, payload) => (sent.push(payload), { ok: true }),
});

describe("agent messages through a bridge", () => {
  let fake: FakeHerdr;
  let root: string;
  beforeAll(async () => {
    fake = await startFakeHerdr();
    root = mkdtempSync(join(tmpdir(), "gm-agent-"));
  });
  afterAll(() => {
    fake.close();
    rmSync(root, { recursive: true, force: true });
  });

  const bridgeWith = (name: string, o: { dir: string; socket?: string; sent: Payload[]; forward?: string[]; limits?: object }) =>
    startBridge({
      host: "127.0.0.1",
      port: 0,
      name,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      // grove lists /home/me/api as a worktree, so the pane there names it.
      runGrove: async () => JSON.stringify({ ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], path: "/home/me/api" }] }),
      extensions: [
        mobile({
          deliveries: { webpush: fakeDelivery(o.sent) },
          notifyDir: o.dir,
          notifyBatchMs: 30,
          notifySocket: o.socket,
          forward: o.forward,
          agentLimits: { senderBurst: 3, senderEveryMs: 60000, ...(o.limits ?? {}) },
          // The fake herdr's agent pane is in /home/me/api: a process there is that pane's.
          peer: (pid) => (pid === 4242 ? { pid, cwd: "/home/me/api/src", command: "grove notify" } : null),
        }),
      ],
    });

  test("send on the socket: checked, pushed, listened to, kept, told once, limited; ping", async () => {
    const dir = join(root, "a");
    const socket = join(root, "a-run", "notify.sock");
    const sent: Payload[] = [];
    let b = bridgeWith("desk", { dir, socket, sent });
    await b.ready;
    try {
      expect(existsSync(socket)).toBe(true);
      const c = openWs(`127.0.0.1:${b.server.port}`);
      await c.opened;
      expect(await ask(socket, { op: "ping" })).toEqual({ ok: true, machine: "desk", devices: 0 });
      // No device yet: taken, and the sender is told nobody gets it.
      expect(await ask(socket, { op: "notify", title: "Nobody hears", pid: 4242 })).toMatchObject({ ok: true, devices: 0 });
      await Bun.sleep(100); // its batch goes out (to nobody) before a device subscribes

      await c.ask({ t: "notify.subscribe", delivery: "webpush", target, label: "Made-up phone" });
      c.ws.send(JSON.stringify({ t: "notices.watch" }));
      expect(await ask(socket, { op: "ping" })).toMatchObject({ devices: 1 });

      // What isn't right is refused, with why.
      expect(await ask(socket, "x")).toEqual({ ok: false, error: 'op is "notify" or "ping".' });
      expect(await ask(socket, { op: "notify", title: "t", pid: 1 })).toEqual({ ok: false, error: "That pid isn't a process of this user." });
      expect(await ask(socket, { op: "notify", pid: 4242 })).toEqual({ ok: false, error: "Give the message a title." });

      const r = await ask(socket, { op: "notify", title: "Tests pass", body: "42 of 42", priority: "high", link: "https://example.test/run/1", tag: "ci", pid: 4242, cwd: "/ignored" });
      expect(r).toMatchObject({ ok: true, devices: 1 });
      expect(r.id).toMatch(/^msg:/);
      const ev = await c.next((m) => m.t === "notices" && m.notices.some((n: any) => n.id === r.id));
      const n = ev.notices.find((x: any) => x.id === r.id);
      expect(n).toMatchObject({ kind: "agent", what: "message", title: "Tests pass", body: "42 of 42", priority: "high", url: "https://example.test/run/1", machine: "desk", worktree: "me/api", agent: "claude", pane: "w1:p1", grove: "local", tag: "msg:desk:me/api:ci" });
      await until(() => sent.some((p) => p.title === "Tests pass"));
      expect(sent.find((p) => p.title === "Tests pass")).toMatchObject({ kind: "agent", priority: "high", open: "/?pane=w1%3Ap1", count: 1 });

      // The same again: told once.
      const again = await ask(socket, { op: "notify", title: "Tests pass", body: "42 of 42", priority: "high", link: "https://example.test/run/1", tag: "ci", pid: 4242 });
      expect(again).toEqual({ ok: true, id: r.id, duplicate: true, devices: 1 });
      // Over the sender's rate (3 at once in this test: "Nobody hears", "Tests pass", one more).
      expect(await ask(socket, { op: "notify", title: "Third", pid: 4242 })).toMatchObject({ ok: true });
      expect(await ask(socket, { op: "notify", title: "Fourth", pid: 4242 })).toMatchObject({ ok: false, error: expect.stringContaining("Too many messages"), retryAfter: expect.any(Number) });

      // The app's list: agent messages, oldest first.
      await until(() => sent.some((p) => p.title === "Third" || p.body.includes("Third")));
      const h = await c.ask({ t: "notices.history", kind: "agent" });
      expect(h.notices.map((x: any) => x.title)).toEqual(["Nobody hears", "Tests pass", "Third"]);
      expect((await c.ask({ t: "notices.history", kind: "agent", limit: 1 })).notices.map((x: any) => x.title)).toEqual(["Third"]);
      expect((await c.ask({ t: "notices.history", kind: "agent", before: n.at })).notices.map((x: any) => x.title)).toEqual(["Nobody hears"]);
      expect((await c.ask({ t: "notices.history", kind: "pr" })).notices).toEqual([]);
      // Woken with `since`, the agent messages come back too.
      const woken = openWs(`127.0.0.1:${b.server.port}`);
      await woken.opened;
      woken.ws.send(JSON.stringify({ t: "notices.watch", since: n.at - 1 }));
      expect((await woken.next((m) => m.t === "notices")).notices.map((x: any) => x.title)).toEqual(["Tests pass", "Third"]);
      woken.ws.close();
      c.ws.close();
    } finally {
      b.stop();
    }
    expect(existsSync(socket)).toBe(false);

    // A restart keeps the list.
    b = bridgeWith("desk", { dir, sent });
    await b.ready;
    try {
      const c = openWs(`127.0.0.1:${b.server.port}`);
      await c.opened;
      expect((await c.ask({ t: "notices.history" })).notices.map((x: any) => x.title)).toEqual(["Nobody hears", "Tests pass", "Third"]);
      c.ws.close();
    } finally {
      b.stop();
    }
  });

  test("forwarded to a linked bridge, which tells its devices and doesn't forward it back", async () => {
    const sentA: Payload[] = [];
    const sentB: Payload[] = [];
    const b = bridgeWith("lab", { dir: join(root, "b"), sent: sentB, forward: ["ws://127.0.0.1:1/ws"] }); // its own forward goes nowhere: it must not be used
    await b.ready;
    const socket = join(root, "f-run", "notify.sock");
    const a = bridgeWith("desk", { dir: join(root, "fa"), socket, sent: sentA, forward: [`ws://127.0.0.1:${b.server.port}/ws`] });
    await a.ready;
    try {
      const cb = openWs(`127.0.0.1:${b.server.port}`);
      await cb.opened;
      await cb.ask({ t: "notify.subscribe", delivery: "webpush", target, label: "Phone on lab" });
      cb.ws.send(JSON.stringify({ t: "notices.watch" }));

      const r = await ask(socket, { op: "notify", title: "Deploy finished", tag: "deploy", pid: 4242 });
      expect(r).toMatchObject({ ok: true, devices: 0 }); // nobody subscribed on desk itself
      const ev = await cb.next((m) => m.t === "notices");
      expect(ev.notices[0]).toMatchObject({ id: r.id, kind: "agent", title: "Deploy finished", machine: "desk", worktree: "me/api", tag: "msg:desk:me/api:deploy", grove: "" });
      expect(ev.notices[0].pane).toBeUndefined();
      await until(() => sentB.length === 1);
      expect(sentB[0]).toMatchObject({ title: "Deploy finished", kind: "agent", tag: "msg:desk:me/api:deploy" });
      expect((await cb.ask({ t: "notices.history", kind: "agent" })).notices.map((x: any) => x.id)).toEqual([r.id]);

      // The same notice forwarded again is told once; anything but an agent message is refused.
      const n = ev.notices[0];
      expect(await cb.ask({ t: "notify.forward", notice: n })).toMatchObject({ t: "ok", duplicate: true });
      expect(await cb.ask({ t: "notify.forward", notice: { ...n, kind: "pr" } })).toMatchObject({ t: "error", message: "Only agent messages are forwarded." });
      await Bun.sleep(100);
      expect(sentB).toHaveLength(1);
      cb.ws.close();
    } finally {
      a.stop();
      b.stop();
    }
  });

  test("forwarding says why it couldn't: nothing listening, no mobile extension", async () => {
    const n = agentNotice(msg(), sender, Date.now(), "msg:z");
    expect(await forwardOnce(2000)("ws://127.0.0.1:1/ws", n)).toBeTruthy();
    const core = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC) });
    await core.ready;
    try {
      expect(await forwardOnce(2000)(`ws://127.0.0.1:${core.server.port}/ws`, n)).toBe("that bridge has no mobile extension");
    } finally {
      core.stop();
    }
  });

  test("a socket that can't be made leaves the rest of the bridge running", async () => {
    const blocker = join(root, "file-not-dir");
    await Bun.write(blocker, "x");
    const b = bridgeWith("desk", { dir: join(root, "c"), socket: join(blocker, "notify.sock"), sent: [] });
    await b.ready;
    try {
      const c = openWs(`127.0.0.1:${b.server.port}`);
      await c.opened;
      expect((await c.next((m) => m.t === "bridge")).bridge.extensions).toContain("mobile");
      expect(await c.ask({ t: "notices.history" })).toMatchObject({ t: "ok", notices: [] });
      c.ws.close();
    } finally {
      b.stop();
    }
  });

  test("stopping with a save still waiting loses no message: a restart finds the last one", async () => {
    const dir = join(root, "stop-save");
    const make = () => new Notifier({ dir, groves: { entries: [], nameOf: () => "", multi: false, watch: () => () => {} } as any, herdrs: { view: { panes: [] }, onChange: () => () => {} } as any, deliveries: {}, fullMs: 60000, localMs: 0, batchMs: 5 });
    const a = make();
    await a.start();
    for (const t of ["First", "Last"]) a.announce({ id: `i-${t}`, kind: "agent", what: "message", grove: "", groveName: "", title: t, body: "", tag: `agent:${t}`, open: "/", count: 1, at: Date.now() } as any);
    await a.flush(); // the save is queued, not yet written
    a.stop();
    expect(existsSync(join(dir, "messages.json"))).toBe(true); // written by stop(), not left to the save that was waiting
    const b = make();
    await b.start();
    expect(b.history({ kind: "agent" }).map((n) => n.title)).toEqual(["First", "Last"]);
    b.stop();
  });
});
