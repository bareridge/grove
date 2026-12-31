// What keeps a paired phone asleep (#273): pushes that name their subscription, routine
// notices grouped, none pushed to an app on screen (and none lost), less sent to an open one.
import { describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { constants, deflateRawSync, inflateRawSync } from "node:zlib";
import type { RunGrove } from "../bridge/grove";
import { Groves, parseGroves } from "../bridge/groves";
import { dataOf, FcmRelaySender, FcmSender } from "../bridge/mobile/fcm";
import { mobile } from "../bridge/mobile";
import { cleanPrefs, defaultPrefs, Notifier, type Delivery, type Notice, type Payload, type PushOptions } from "../bridge/mobile/notify";
import { startBridge } from "../bridge/server";
import type { SessionView } from "../bridge/state";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const tmp = () => mkdtempSync(join(tmpdir(), "gm-battery-"));
const until = async (cond: () => boolean, ms = 3000) => {
  for (const end = Date.now() + ms; Date.now() < end; await Bun.sleep(5)) if (cond()) return;
  throw new Error("timed out");
};

let seq = 0;
const note = (o: Partial<Notice> = {}): Notice => {
  const n = ++seq;
  return { id: `n${n}`, kind: "finished", what: "finished", grove: "", groveName: "", title: `T${n}`, body: "", tag: `tag:${n}`, at: Date.now(), ...o };
};

// ---- the push itself --------------------------------------------------------------

const payload: Payload = { title: "secret words", body: "more", tag: "msg:1", open: "/", count: 1, kind: "agent", priority: "low" };

describe("the push", () => {
  test("names its subscription, and nothing without one", () => {
    expect(dataOf(payload, { sub: "abc" })).toMatchObject({ sub: "abc" });
    expect(dataOf(payload)).not.toHaveProperty("sub");
  });

  test("only low agent messages go at normal priority", async () => {
    const sent: any[] = [];
    const http = (async (url: string, init: any) =>
      url.includes("token") ? Response.json({ access_token: "a", expires_in: 3600 }) : (sent.push(JSON.parse(init.body)), Response.json({}))) as any;
    const { generateKeyPairSync } = await import("node:crypto");
    const private_key = generateKeyPairSync("rsa", { modulusLength: 2048 }).privateKey.export({ type: "pkcs8", format: "pem" }) as string;
    const s = new FcmSender({ project_id: "p", client_email: "c@example.test", private_key, token_uri: "https://token.example.test" }, http);
    await s.send("t", payload, { sub: "abc" });
    await s.send("t", { ...payload, priority: "default" });
    // A batch that also holds something waiting has no kind: it stays high.
    await s.send("t", { ...payload, kind: undefined });
    expect(sent.map((m) => m.message.android.priority)).toEqual(["NORMAL", "HIGH", "HIGH"]);
    expect(sent[0].message.data.sub).toBe("abc");
  });

  test("a relay that doesn't know `sub` still gets the push, and isn't sent it again for an hour", async () => {
    let now = 0;
    const bodies: any[] = [];
    const http = (async (_: string, init: any) => {
      const body = JSON.parse(init.body);
      bodies.push(body.data);
      return body.data.sub ? Response.json({ error: 'unknown data field "sub"' }, { status: 400 }) : Response.json({ ok: true });
    }) as any;
    const relay = new FcmRelaySender("https://relay.example.test/push", http, () => now);
    expect(await relay.send("t", payload, { sub: "abc" })).toBe("ok");
    expect(bodies.map((b) => b.sub)).toEqual(["abc", undefined]);
    expect(await relay.send("t", payload, { sub: "abc" })).toBe("ok");
    expect(bodies.length).toBe(3);
    now = 3600_001;
    await relay.send("t", payload, { sub: "abc" });
    expect(bodies.length).toBe(5);
  });
});

// ---- grouping and live connections ------------------------------------------------

function rig(dir = tmp(), o: { groupMs?: number; liveMs?: number } = {}) {
  const run: RunGrove = async () => JSON.stringify({ version: 1, at: 1, rows: [] });
  const groves = new Groves(parseGroves([{ id: "desk", name: "Desk" }]), { run: () => run, localMs: 100000, fullMs: 100000 });
  const view: SessionView = { connected: true, panes: [] };
  const sent: { sub: string; payload: Payload }[] = [];
  const fake: Delivery = {
    target: (t: any) => (t?.endpoint ? t : null),
    key: (t: any) => t.endpoint,
    info: async () => ({}),
    send: async (_t, p, options?: PushOptions) => (sent.push({ sub: options!.sub!, payload: p }), { ok: true }),
  };
  const notifier = new Notifier({ dir, groves, herdrs: { view, onChange: () => () => {} }, deliveries: { fake }, batchMs: 1, groupMs: o.groupMs ?? 200, liveMs: o.liveMs });
  const subscribe = async (n: number, prefs: object = { group: true }) => (await notifier.subscribe({ delivery: "fake", target: { endpoint: `e${n}` }, prefs }, "me")) as { id: string };
  /** Announces and waits for the batch to be handled. */
  const say = async (...ns: Notice[]) => {
    for (const n of ns) notifier.announce(n);
    await notifier.flush();
  };
  const titles = () => sent.map((s) => s.payload.title);
  return { dir, notifier, sent, subscribe, say, titles };
}

describe("grouping", () => {
  test("absent, nothing is held, and the Prefs look as before", async () => {
    const r = rig();
    await r.notifier.start();
    const sub = await r.subscribe(1, {});
    await r.say(note({ title: "one" }));
    await r.say(note({ title: "two" }));
    expect(r.titles()).toEqual(["one", "two"]);
    expect(r.notifier.subs.get(sub.id)!.prefs).toEqual(defaultPrefs());
    expect(cleanPrefs({ group: "yes" })).toEqual(defaultPrefs());
    expect(existsSync(join(r.dir, "held.json"))).toBe(false);
    r.notifier.stop();
  });

  test("the first goes at once, the next are held and go together when the time is up", async () => {
    const r = rig();
    await r.notifier.start();
    await r.subscribe(1);
    await r.say(note({ title: "one" }));
    await r.say(note({ title: "two" }));
    await r.say(note({ title: "three" }));
    expect(r.titles()).toEqual(["one"]);
    await until(() => r.sent.length === 2);
    expect(r.sent[1].payload).toMatchObject({ title: "2 updates", count: 2 });
    await Bun.sleep(250);
    expect(r.sent.length).toBe(2);
    r.notifier.stop();
  });

  for (const [name, urgent] of [
    ["something waiting", { kind: "waiting", what: "waiting" }],
    ["a high agent message", { kind: "agent", priority: "high" }],
    ["an urgent agent message", { kind: "agent", priority: "urgent" }],
  ] as const)
    test(`${name} is never held, and takes what was held with it`, async () => {
      const r = rig(tmp(), { groupMs: 60000 });
      await r.notifier.start();
      await r.subscribe(1);
      await r.say(note({ title: "one" }));
      await r.say(note({ title: "held" }));
      await r.say(note({ title: "now", ...urgent }));
      expect(r.sent.length).toBe(2);
      expect(r.sent[1].payload.count).toBe(2);
      expect(r.sent[1].payload.body.split("\n")).toEqual(["now", "held"]);
      r.notifier.stop();
    });

  test("a low or default agent message is routine", async () => {
    const r = rig(tmp(), { groupMs: 60000 });
    await r.notifier.start();
    await r.subscribe(1);
    await r.say(note({ kind: "agent", priority: "default" }));
    await r.say(note({ kind: "agent", priority: "low" }));
    await r.say(note({ kind: "agent", priority: "default" }));
    expect(r.sent.length).toBe(1);
    r.notifier.stop();
  });

  test("held notices survive a restart and are sent after it", async () => {
    const r = rig(tmp(), { groupMs: 300 });
    await r.notifier.start();
    await r.subscribe(1);
    await r.say(note({ title: "one" }));
    await r.say(note({ title: "kept" }));
    expect(JSON.parse(readFileSync(join(r.dir, "held.json"), "utf8")).v).toBe(1);
    r.notifier.stop();
    await Bun.sleep(350);
    expect(r.titles()).toEqual(["one"]); // nothing is sent by a stopped bridge

    const again = rig(r.dir, { groupMs: 300 });
    await again.notifier.start();
    await until(() => again.sent.length === 1);
    expect(again.titles()).toEqual(["kept"]);
    expect(again.notifier.history().map((n) => n.title)).toContain("kept");
    again.notifier.stop();
  });

  test("quiet hours and switches still decide, also for what was held", async () => {
    const r = rig(tmp(), { groupMs: 100 });
    await r.notifier.start();
    const sub = await r.subscribe(1);
    const minute = new Date().getUTCHours() * 60 + new Date().getUTCMinutes();
    const quietHours = { from: (minute + 1439) % 1440, to: (minute + 10) % 1440, tz: "UTC" };
    await r.say(note({ title: "one" }));
    await r.say(note({ title: "held" }));
    await r.notifier.setPrefs(sub.id, { quietHours });
    await Bun.sleep(200);
    await r.say(note({ title: "in quiet hours", kind: "waiting" }));
    expect(r.titles()).toEqual(["one"]);

    await r.notifier.setPrefs(sub.id, { quietHours: null });
    await r.say(note({ title: "two" }));
    await r.say(note({ title: "switched off", kind: "pr" }));
    await r.notifier.setPrefs(sub.id, { kinds: { pr: false } });
    await Bun.sleep(200);
    expect(r.titles()).toEqual(["one", "two"]);
    r.notifier.stop();
  });

  test("turned off, what was held goes now", async () => {
    const r = rig(tmp(), { groupMs: 60000 });
    await r.notifier.start();
    const sub = await r.subscribe(1);
    await r.say(note({ title: "one" }));
    await r.say(note({ title: "held" }));
    await r.notifier.setPrefs(sub.id, { group: false });
    await until(() => r.sent.length === 2);
    // Subscribing again with it off does the same.
    await r.notifier.setPrefs(sub.id, { group: true });
    await r.say(note({ title: "held again" }));
    await r.subscribe(1, { group: false });
    await until(() => r.sent.length === 3);
    r.notifier.stop();
  });
});

describe("a live connection", () => {
  test("isn't also pushed to; others are; a connection without live changes nothing", async () => {
    const r = rig(tmp(), { liveMs: 100 });
    await r.notifier.start();
    const a = await r.subscribe(1, {});
    const b = await r.subscribe(2, {});
    const got: string[] = [];
    r.notifier.listen((ns) => got.push(...ns.map((n) => n.title)), undefined, b.id); // a wake connection
    const stop = r.notifier.listen((ns) => got.push(...ns.map((n) => n.title)), undefined, a.id, true);
    await r.say(note({ title: "one" }));
    expect(got).toEqual(["one", "one"]);
    expect(r.sent.map((s) => s.sub)).toEqual([b.id]);
    await Bun.sleep(150);
    stop();
    await Bun.sleep(20);
    expect(r.sent.length).toBe(1); // sent long enough before the end: it arrived
    r.notifier.stop();
  });

  test("ending soon after a notice, the notice is pushed after all", async () => {
    const r = rig();
    await r.notifier.start();
    const a = await r.subscribe(1, {});
    const stop = r.notifier.listen(() => {}, undefined, a.id, true);
    await r.say(note({ title: "maybe lost" }));
    expect(r.sent).toEqual([]);
    stop();
    stop();
    await until(() => r.sent.length === 1);
    expect(r.titles()).toEqual(["maybe lost"]);
    r.notifier.stop();
  });

  test("watching again before the old one ends is not the app leaving", async () => {
    const r = rig();
    await r.notifier.start();
    const a = await r.subscribe(1, {});
    const old = r.notifier.listen(() => {}, undefined, a.id, true);
    await r.say(note());
    const next = r.notifier.listen(() => {}, undefined, a.id, true);
    old();
    await Bun.sleep(20);
    expect(r.sent).toEqual([]);
    next();
    await until(() => r.sent.length === 1);
    r.notifier.stop();
  });

  test("what was held reaches the app as it comes on screen, and isn't pushed later", async () => {
    const r = rig(tmp(), { groupMs: 150, liveMs: 50 });
    await r.notifier.start();
    const a = await r.subscribe(1);
    await r.say(note({ title: "one" }));
    await r.say(note({ title: "held" }));
    const got: string[] = [];
    const stop = r.notifier.listen((ns) => got.push(...ns.map((n) => n.title)), 0, a.id, true);
    expect(got).toEqual(["one", "held"]);
    await Bun.sleep(100);
    stop();
    await Bun.sleep(150);
    expect(r.titles()).toEqual(["one"]);
    r.notifier.stop();
  });

  test("what was held comes over the live connection even when the app asks from later on", async () => {
    const r = rig(tmp(), { groupMs: 60000, liveMs: 5000 });
    await r.notifier.start();
    const a = await r.subscribe(1);
    await r.say(note({ title: "one" }));
    await r.say(note({ title: "held" }));
    const got: string[] = [];
    const stop = r.notifier.listen((ns) => got.push(...ns.map((n) => n.title)), Date.now() + 1000, a.id, true);
    expect(got).toEqual(["held"]);
    stop(); // gone at once: it is pushed after all, grouped as any routine notice
    expect(JSON.parse(readFileSync(join(r.dir, "held.json"), "utf8")).subs[a.id].held.map((n: Notice) => n.title)).toEqual(["held"]);
    r.notifier.stop();
  });

  test("a bridge that stops just after sending to one pushes after it starts again", async () => {
    const r = rig();
    await r.notifier.start();
    const a = await r.subscribe(1, {});
    r.notifier.listen(() => {}, undefined, a.id, true);
    await r.say(note({ title: "at the restart" }));
    r.notifier.stop();
    const again = rig(r.dir);
    await again.notifier.start();
    await until(() => again.sent.length === 1);
    expect(again.titles()).toEqual(["at the restart"]);
    again.notifier.stop();
  });
});

// ---- over the WebSocket -----------------------------------------------------------

/** A WebSocket client over a bare socket: it can offer compression, and never answers a ping. */
async function rawClient(port: number, deflate: boolean) {
  const sock = connect(port, "127.0.0.1");
  let buf = Buffer.alloc(0);
  let upgraded = "";
  const frames: { opcode: number; compressed: boolean; payload: Buffer }[] = [];
  let closed = false;
  sock.on("close", () => (closed = true));
  sock.on("error", () => (closed = true));
  sock.on("data", (d: Buffer) => {
    buf = Buffer.concat([buf, d]);
    if (!upgraded) {
      const end = buf.indexOf("\r\n\r\n");
      if (end < 0) return;
      upgraded = buf.subarray(0, end).toString();
      buf = buf.subarray(end + 4);
    }
    while (buf.length >= 2) {
      let len = buf[1] & 0x7f;
      let at = 2;
      if (len === 126) (len = buf.length >= 4 ? buf.readUInt16BE(2) : Infinity), (at = 4);
      else if (len === 127) (len = buf.length >= 10 ? Number(buf.readBigUInt64BE(2)) : Infinity), (at = 10);
      if (buf.length < at + len) return;
      frames.push({ opcode: buf[0] & 0x0f, compressed: !!(buf[0] & 0x40), payload: Buffer.from(buf.subarray(at, at + len)) });
      buf = buf.subarray(at + len);
    }
  });
  sock.write(
    `GET /ws HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n${deflate ? "Sec-WebSocket-Extensions: permessage-deflate; client_no_context_takeover; server_no_context_takeover\r\n" : ""}\r\n`,
  );
  await until(() => !!upgraded);
  const send = (obj: unknown, compress = false) => {
    let data = Buffer.from(JSON.stringify(obj));
    if (compress) data = deflateRawSync(data, { finishFlush: constants.Z_SYNC_FLUSH }).subarray(0, -4);
    const first = compress ? 0xc1 : 0x81;
    let head: Buffer;
    if (data.length < 126) head = Buffer.from([first, 0x80 | data.length]);
    else if (data.length < 65536) head = Buffer.from([first, 0xfe, data.length >> 8, data.length & 255]);
    else (head = Buffer.alloc(10)), (head[0] = first), (head[1] = 0xff), head.writeBigUInt64BE(BigInt(data.length), 2);
    sock.write(Buffer.concat([head, Buffer.alloc(4), data])); // a zero mask leaves the bytes as they are
  };
  const text = (f: (typeof frames)[number]) => (f.compressed ? inflateRawSync(Buffer.concat([f.payload, Buffer.from([0, 0, 0xff, 0xff])]), { finishFlush: constants.Z_SYNC_FLUSH }) : f.payload).toString();
  return { headers: upgraded, frames, send, text, closed: () => closed, end: () => sock.destroy() };
}

async function bridge(extensions: any[] = [], board: () => unknown = () => GROVE_DOC) {
  const fake = await startFakeHerdr();
  const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(board()), extensions });
  await b.ready;
  return { b, port: b.server.port!, stop: () => (b.stop(), fake.close()) };
}

describe("over the WebSocket", () => {
  test("big messages are compressed for a client that offers it, small ones and other clients as before", async () => {
    const x = await bridge();
    const packed = await rawClient(x.port, true);
    const plain = await rawClient(x.port, false);
    expect(packed.headers.toLowerCase()).toContain("permessage-deflate");
    expect(plain.headers.toLowerCase()).not.toContain("permessage-deflate");
    for (const c of [packed, plain]) {
      c.send({ t: "grove.watch" });
      await until(() => c.frames.some((f) => c.text(f).includes('"t":"grove"')));
      c.send({ t: "nonsense", id: 1 });
      await until(() => c.frames.some((f) => c.text(f).includes("unknown message")));
    }
    const board = packed.frames.find((f) => packed.text(f).includes('"t":"grove"'))!;
    expect(board.compressed).toBe(true);
    expect(board.payload.length).toBeLessThan(packed.text(board).length / 2);
    expect(packed.frames.find((f) => packed.text(f).includes("unknown message"))!.compressed).toBe(false);
    expect(plain.frames.every((f) => !f.compressed)).toBe(true);
    packed.end();
    plain.end();
    x.stop();
  });

  test("a big compressed message from a client, like a file from the app, is taken", async () => {
    const x = await bridge();
    const c = await rawClient(x.port, true);
    const { randomBytes } = await import("node:crypto");
    c.send({ t: "files.upload", id: "big", pane: "w9:p9", name: "a.txt", data: randomBytes(7_000_000).toString("base64") }, true);
    await until(() => c.frames.some((f) => f.opcode === 1 && c.text(f).includes('"id":"big"')));
    expect(c.closed()).toBe(false);
    c.end();
    x.stop();
  });

  test("a live connection that stops answering is dropped, and its notice pushed", async () => {
    const sent: Payload[] = [];
    const delivery: Delivery = { target: (t: any) => t, key: (t: any) => t.endpoint, info: async () => ({}), send: async (_, p) => (sent.push(p), { ok: true }) };
    const x = await bridge([mobile({ notifyDir: tmp(), deliveries: { fake: delivery }, notifyBatchMs: 5, liveProbeMs: 100 })]);
    const notifier = (x.b.extensions[0] as any).notifier as Notifier;
    const sub = (await notifier.subscribe({ delivery: "fake", target: { endpoint: "e" } }, "local")) as { id: string };
    const c = await rawClient(x.port, false); // answers no ping: a phone that lost its network
    c.send({ t: "notices.watch", sub: sub.id, live: true });
    await Bun.sleep(50);
    notifier.announce(note({ title: "for a dead phone" }));
    await until(() => sent.some((p) => p.title === "for a dead phone"));
    expect(c.closed()).toBe(true);
    x.stop();
  });

  test("a live connection that answers stays", async () => {
    const delivery: Delivery = { target: (t: any) => t, key: (t: any) => t.endpoint, info: async () => ({}), send: async () => ({ ok: true }) };
    const x = await bridge([mobile({ notifyDir: tmp(), deliveries: { fake: delivery }, notifyBatchMs: 5, liveProbeMs: 100 })]);
    const notifier = (x.b.extensions[0] as any).notifier as Notifier;
    const sub = (await notifier.subscribe({ delivery: "fake", target: { endpoint: "e" } }, "local")) as { id: string };
    const ws = new WebSocket(`ws://127.0.0.1:${x.port}/ws`);
    const got: any[] = [];
    ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
    await new Promise((r) => (ws.onopen = r));
    ws.send(JSON.stringify({ t: "notices.watch", sub: sub.id, live: true }));
    await Bun.sleep(50);
    notifier.announce(note());
    await until(() => got.some((m) => m.t === "notices"));
    await Bun.sleep(250);
    expect(ws.readyState).toBe(WebSocket.OPEN);
    ws.close();
    x.stop();
  });
});

// ---- an unchanged board -------------------------------------------------------------

describe("the board", () => {
  const load = { version: 1, machine: "box", at: 1, freeMemoryMB: 8000, cpuPercent: 12, agents: 1, room: true, why: "" };

  test("isn't sent again for the load's measurements alone, until the refresh or a real change", async () => {
    let doc: any = { ...GROVE_DOC, load };
    const groves = new Groves(parseGroves([{ id: "desk", name: "Desk" }]), { run: () => async () => JSON.stringify(doc), localMs: 5, fullMs: 100000, refreshMs: 400 });
    const got: any[] = [];
    const stop = groves.subscribe((u) => got.push(u));
    await Bun.sleep(100); // the local read, then the full one
    const first = got.length;
    let n = 1;
    const jitter = setInterval(() => (doc = { ...doc, at: ++n, load: { ...doc.load, at: n, cpuPercent: n, freeMemoryMB: 8000 - n } }), 5);
    await Bun.sleep(100);
    expect(got.length).toBe(first);
    await until(() => got.length === first + 1, 1000); // the slow refresh
    expect(got[first].board.load.cpuPercent).toBeGreaterThan(12);

    doc = { ...doc, load: { ...doc.load, room: false, why: "full" } };
    await until(() => got.at(-1).board.load.room === false, 200);
    // A full machine's "why" counts its free memory: that alone is no news either.
    let free = 400;
    clearInterval(jitter);
    doc = { ...doc, load: { ...doc.load, why: `${free} MB available, below 500` } };
    await until(() => got.at(-1).board.load.why.startsWith("400"), 1000);
    const full = got.length;
    doc = { ...doc, load: { ...doc.load, at: 9999, why: `${--free} MB available, below 500` } };
    await Bun.sleep(100);
    expect(got.length).toBe(full);

    const before = got.length;
    groves.refresh(); // asked for: sent even though only the load moved
    await until(() => got.length > before, 200);
    stop();
  });
});
