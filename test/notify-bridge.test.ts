// The notification messages over the bridge's WebSocket: the contract a client (the web
// app today, a native app later) subscribes, sets its switches and listens with.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { startBridge } from "../bridge/server";
import { mobile, type MobileExtension } from "../bridge/mobile";
import type { Delivery, Payload } from "../bridge/mobile/notify";
import { unb64url } from "../bridge/mobile/webpush";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const notifierOf = (b: { extensions: unknown[] }) => (b.extensions[0] as MobileExtension).notifier;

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
  /** Sends a request and waits for its ok or error. */
  const ask = (m: object) => {
    const n = id++;
    ws.send(JSON.stringify({ ...m, id: n }));
    return next((r) => r.id === n && (r.t === "ok" || r.t === "error"));
  };
  return { ws, next, ask, opened: new Promise((r) => (ws.onopen = r)) };
}

const target = { endpoint: "https://push.example.test/device-1", keys: { p256dh: "made-up", auth: "made-up" } };

describe("notifications over the bridge's WebSocket", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let base: string;
  const sent: { target: any; payload: Payload }[] = [];
  const delivery: Delivery = {
    target: (t: any) => (t?.endpoint?.startsWith("https://") ? t : null),
    key: (t) => t.endpoint,
    info: async () => ({ publicKey: "made-up-key" }),
    send: async (t, payload) => (sent.push({ target: t, payload }), { ok: true }),
  };

  beforeAll(async () => {
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      runGrove: async (args) => JSON.stringify({ ...GROVE_DOC, remote_read: !args.includes("--local") }),
      extensions: [mobile({ deliveries: { webpush: delivery }, notifyDir: mkdtempSync(join(tmpdir(), "gm-notify-bridge-")), notifyBatchMs: 50 })],
    });
    await bridge.ready;
    base = `127.0.0.1:${bridge.server.port}`;
  });
  afterAll(() => {
    bridge.stop();
    fake.close();
  });

  test("subscribe, look up, switches, a test, the notices event, unsubscribe", async () => {
    const c = openWs(base);
    await c.opened;

    const info = await c.ask({ t: "notify.get", delivery: "webpush", target });
    expect(info).toMatchObject({ t: "ok", kinds: ["waiting", "finished", "pr", "review", "agent"], deliveries: { webpush: { publicKey: "made-up-key" } }, subscription: null });

    expect(await c.ask({ t: "notify.subscribe", delivery: "webpush", target: { endpoint: "http://insecure.test/" } })).toMatchObject({ t: "error" });
    const sub = await c.ask({ t: "notify.subscribe", delivery: "webpush", target, label: "Made-up phone", prefs: { kinds: { pr: false } } });
    expect(sub.subscription).toMatchObject({ delivery: "webpush", label: "Made-up phone", prefs: { kinds: { waiting: true, finished: true, pr: false, review: true, agent: true }, groves: {}, worktrees: {}, quietHours: null, quiet: false } });
    expect(sub.subscription.target).toBeUndefined(); // a device's keys never go back out
    const id = sub.subscription.id;
    expect((await c.ask({ t: "notify.get", delivery: "webpush", target })).subscription.id).toBe(id);

    expect((await c.ask({ t: "notify.prefs", sub: id, prefs: { kinds: { finished: false } } })).subscription.prefs.kinds).toEqual({ waiting: true, finished: false, pr: false, review: true, agent: true });
    expect(await c.ask({ t: "notify.prefs", sub: "nope", prefs: {} })).toMatchObject({ t: "error" });

    expect(await c.ask({ t: "notify.test", sub: id })).toMatchObject({ t: "ok" });
    expect(sent.at(-1)!.payload).toMatchObject({ title: "Test notification", count: 1 });

    // Another client listens to the event: every notice, whatever a device's switches say.
    const listener = openWs(base);
    await listener.opened;
    listener.ws.send(JSON.stringify({ t: "notices.watch" }));
    await Bun.sleep(200); // the first read, silent
    const before = sent.length;
    fake.setStatus("w1:p1", "working");
    fake.push({ event: "pane.agent_status_changed", data: { pane_id: "w1:p1" } });
    await Bun.sleep(300);
    fake.setStatus("w1:p1", "done");
    fake.push({ event: "pane.agent_status_changed", data: { pane_id: "w1:p1" } });
    const ev = await listener.next((m) => m.t === "notices");
    expect(ev.notices).toHaveLength(1);
    expect(ev.notices[0]).toMatchObject({ kind: "finished", what: "finished", grove: "local", pane: "w1:p1", tag: "agent:herdr:w1:p1", title: "Finished: api (grove)" });
    expect(typeof ev.notices[0].id).toBe("string");
    expect(typeof ev.notices[0].at).toBe("number");
    await Bun.sleep(100);
    expect(sent.length).toBe(before); // this device switched "finished" off

    // An app woken by a push has no words: it asks for what it missed with `since`.
    const woken = openWs(base);
    await woken.opened;
    woken.ws.send(JSON.stringify({ t: "notices.watch", since: Date.now() - 60000 }));
    const replay = await woken.next((m) => m.t === "notices");
    expect(replay.notices).toHaveLength(1);
    expect(replay.notices[0]).toMatchObject({ kind: "finished", id: ev.notices[0].id });
    woken.ws.close();
    // A time after the notice replays nothing; a plain watch never replays.
    const late = openWs(base);
    await late.opened;
    late.ws.send(JSON.stringify({ t: "notices.watch", since: Date.now() + 1000 }));
    await expect(late.next((m) => m.t === "notices", 300)).rejects.toThrow("timed out");
    late.ws.close();
    // Woken with its subscription named, it gets only what its switches let through: "finished" is off here.
    const own = openWs(base);
    await own.opened;
    own.ws.send(JSON.stringify({ t: "notices.watch", since: Date.now() - 60000, sub: id }));
    await expect(own.next((m) => m.t === "notices", 300)).rejects.toThrow("timed out");
    own.ws.close();
    // Its grove muted and finished back on: still nothing; the grove on again: the notice.
    await c.ask({ t: "notify.prefs", sub: id, prefs: { kinds: { finished: true }, groves: { local: false } } });
    const muted = openWs(base);
    await muted.opened;
    muted.ws.send(JSON.stringify({ t: "notices.watch", since: Date.now() - 60000, sub: id }));
    await expect(muted.next((m) => m.t === "notices", 300)).rejects.toThrow("timed out");
    muted.ws.close();
    expect((await c.ask({ t: "notify.prefs", sub: id, prefs: { groves: {} } })).subscription.prefs.groves).toEqual({});
    const back = openWs(base);
    await back.opened;
    back.ws.send(JSON.stringify({ t: "notices.watch", since: Date.now() - 60000, sub: id }));
    expect((await back.next((m) => m.t === "notices")).notices.map((n: any) => n.id)).toEqual([ev.notices[0].id]);
    back.ws.close();

    expect(await c.ask({ t: "notify.unsubscribe", sub: id })).toMatchObject({ t: "ok" });
    expect(notifierOf(bridge).subs.list).toEqual([]);
    listener.ws.send(JSON.stringify({ t: "notices.unwatch" }));
    await Bun.sleep(50);
    expect(notifierOf(bridge).reading).toBe(false);
    c.ws.close();
    listener.ws.close();
  });
});

describe("the bridge's own Web Push keys", () => {
  test("are made in the notify folder the first time a device asks, and the public key is a P-256 point", async () => {
    const fake = await startFakeHerdr();
    const dir = mkdtempSync(join(tmpdir(), "gm-notify-keys-"));
    const bridge = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(GROVE_DOC), extensions: [mobile({ notifyDir: dir })] });
    await bridge.ready;
    expect(existsSync(join(dir, "vapid.json"))).toBe(false);
    const c = openWs(`127.0.0.1:${bridge.server.port}`);
    await c.opened;
    const info = await c.ask({ t: "notify.get" });
    expect(unb64url(info.deliveries.webpush.publicKey).length).toBe(65);
    expect(existsSync(join(dir, "vapid.json"))).toBe(true);
    c.ws.close();
    bridge.stop();
    fake.close();
  });
});
