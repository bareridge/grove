import { describe, expect, test } from "bun:test";
import { unifiedPushDelivery, validEndpoint } from "../bridge/mobile/unifiedpush";

const notice = { title: "Waiting on you: GH-1-Demo (api)", body: "Fix login bug", tag: "agent:g:r1", open: "/?pane=w1%3Ap1", count: 2, kind: "waiting" as const };
const EP = "https://ntfy.example.test/upABC123";

describe("UnifiedPush endpoint validation", () => {
  test("accepts https endpoints", () => expect(validEndpoint(EP)).toBe(true));
  test("rejects malformed, non-https, credentialed and oversized", () => {
    for (const e of ["", "nope", "http://ntfy.example.test/x", "ftp://a.test/x", "https://u:p@a.test/x", `https://a.test/${"x".repeat(2000)}`, 5, null]) expect(validEndpoint(e)).toBe(false);
  });
  test("rejects private, loopback and link-local targets unless allowed", () => {
    for (const e of ["https://localhost/x", "https://127.0.0.1/x", "https://10.0.0.5/x", "https://192.168.1.2/x", "https://172.16.0.1/x", "https://169.254.169.254/x", "https://[::1]/x", "https://[fd00::1]/x", "https://[fe80::1]/x", "https://[::ffff:127.0.0.1]/x", "https://nas.local/x"]) {
      expect(validEndpoint(e)).toBe(false);
      expect(validEndpoint(e, { allowPrivate: true })).toBe(true);
    }
  });
});

describe("UnifiedPush delivery", () => {
  const fake = (status: number, body = "") => {
    const calls: { url: string; init: any }[] = [];
    return { calls, http: (async (url: string, init: any) => (calls.push({ url, init }), new Response(body, { status }))) as any };
  };

  test("target keeps only the endpoint; key is the endpoint; info is empty", async () => {
    const d = unifiedPushDelivery();
    expect(d.target({ endpoint: EP, extra: 1 })).toEqual({ endpoint: EP });
    expect(d.target({ endpoint: "http://x.test" })).toBeNull();
    expect(d.target(null)).toBeNull();
    expect(d.key({ endpoint: EP })).toBe(EP);
    expect(await d.info()).toEqual({});
  });

  test("a wake-up is one POST of the data only, with none of the notice's words", async () => {
    const f = fake(201);
    expect(await unifiedPushDelivery({ http: f.http }).send({ endpoint: EP }, notice)).toEqual({ ok: true });
    expect(f.calls).toHaveLength(1);
    expect(f.calls[0].url).toBe(EP);
    expect(f.calls[0].init.method).toBe("POST");
    expect(JSON.parse(f.calls[0].init.body)).toEqual({ count: "2", tag: "agent", open: "/?pane=w1%3Ap1", kind: "waiting" });
    expect(f.calls[0].init.body).not.toContain("login");
  });

  test("404 and 410 mean gone; other failures are errors", async () => {
    for (const s of [404, 410]) expect(await unifiedPushDelivery({ http: fake(s).http }).send({ endpoint: EP }, notice)).toMatchObject({ ok: false, gone: true });
    const r = await unifiedPushDelivery({ http: fake(500, "boom").http }).send({ endpoint: EP }, notice);
    expect(r.ok).toBe(false);
    expect(r.gone).toBeUndefined();
    expect(r.error).toContain("500");
    const t = await unifiedPushDelivery({ http: (async () => { throw new Error("down"); }) as any }).send({ endpoint: EP }, notice);
    expect(t).toMatchObject({ ok: false, error: expect.stringContaining("down") });
  });
});

async function withBridge<T>(o: { channel?: "stable" | "edge"; env?: Record<string, string>; dir?: string; log?: (l: string) => void }, fn: (ask: (m: any) => Promise<any>, dir: string) => Promise<T>): Promise<T> {
  const { mkdtempSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const { join } = await import("node:path");
  const { startBridge } = await import("../bridge/server");
  const { mobile, mobileConfigFromEnv } = await import("../bridge/mobile");
  const { startFakeHerdr } = await import("./fake-herdr");
  const dir = o.dir ?? mkdtempSync(join(tmpdir(), "gm-up-"));
  const fake = await startFakeHerdr();
  // As main.ts builds it: the channel is read first and goes into the config.
  const cfg = { ...mobileConfigFromEnv(o.env ?? {}, o.channel), notifyDir: dir, notifyLocalMs: 0, notifyBatchMs: 20, notifySocket: undefined };
  const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify({}), channel: o.channel, extensions: [mobile(cfg)] });
  await b.ready;
  const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
  const got: any[] = [];
  let n = 100;
  ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
  await new Promise((r) => (ws.onopen = r));
  const ask = async (m: any) => {
    m.id = ++n;
    ws.send(JSON.stringify(m));
    // A busy CI machine can take seconds: waited well past that, and a silence is said as one.
    for (let i = 0; i < 500 && !got.some((x) => x.id === m.id); i++) await Bun.sleep(20);
    const reply = got.find((x) => x.id === m.id);
    if (!reply) throw new Error(`no reply to ${m.t} within 10 s`);
    return reply;
  };
  try {
    return await fn(ask, dir);
  } finally {
    ws.close();
    b.stop();
    fake.close();
  }
}

describe("UnifiedPush over the bridge", () => {
  test("on edge: notify.get advertises it with no secrets; notify.subscribe stores and updates by endpoint", async () => {
    await withBridge({ channel: "edge" }, async (ask) => {
      expect((await ask({ t: "notify.get" })).deliveries.unifiedpush).toEqual({});
      const target = { endpoint: EP };
      expect((await ask({ t: "notify.get", delivery: "unifiedpush", target })).subscription).toBeNull();
      const sub = await ask({ t: "notify.subscribe", delivery: "unifiedpush", target, label: "Pixel" });
      expect(sub.subscription).toMatchObject({ delivery: "unifiedpush", label: "Pixel" });
      expect(JSON.stringify(sub)).not.toContain("ntfy.example.test");
      expect((await ask({ t: "notify.get", delivery: "unifiedpush", target })).subscription.id).toBe(sub.subscription.id);
      expect((await ask({ t: "notify.subscribe", delivery: "unifiedpush", target: { endpoint: "https://127.0.0.1/x" } })).t).toBe("error");
    });
  });

  test("on stable: not listed, and a new subscription is a clear error", async () => {
    await withBridge({ channel: "stable" }, async (ask) => {
      const got = await ask({ t: "notify.get" });
      expect(got.deliveries).not.toHaveProperty("unifiedpush");
      expect(got.deliveries.webpush).toBeDefined();
      const r = await ask({ t: "notify.subscribe", delivery: "unifiedpush", target: { endpoint: EP } });
      expect(r.t).toBe("error");
      expect(JSON.stringify(r)).toContain("can't deliver by unifiedpush");
    });
  });

  test("with no channel given at all the bridge counts as stable", async () => {
    await withBridge({}, async (ask) => expect((await ask({ t: "notify.get" })).deliveries).not.toHaveProperty("unifiedpush"));
  });

  test("GM_UNIFIEDPUSH overrides the channel both ways", async () => {
    await withBridge({ channel: "stable", env: { GM_UNIFIEDPUSH: "on" } }, async (ask) => expect((await ask({ t: "notify.get" })).deliveries.unifiedpush).toEqual({}));
    await withBridge({ channel: "edge", env: { GM_UNIFIEDPUSH: "off" } }, async (ask) => expect((await ask({ t: "notify.get" })).deliveries).not.toHaveProperty("unifiedpush"));
    await withBridge({ channel: "edge", env: { GM_UNIFIEDPUSH: "" } }, async (ask) => expect((await ask({ t: "notify.get" })).deliveries.unifiedpush).toEqual({}));
  });

  test("mobileConfigFromEnv sees the channel and the setting", async () => {
    const { mobileConfigFromEnv } = await import("../bridge/mobile");
    expect(mobileConfigFromEnv({}, "edge").unifiedPush).toBe(true);
    expect(mobileConfigFromEnv({}, "stable").unifiedPush).toBe(false);
    expect(mobileConfigFromEnv({ GM_UNIFIEDPUSH: "1" }, "stable").unifiedPush).toBe(true);
    expect(mobileConfigFromEnv({ GM_UNIFIEDPUSH: "0" }, "edge").unifiedPush).toBe(false);
    expect(mobileConfigFromEnv({}).unifiedPush).toBeUndefined();
  });

  test("an old unifiedpush subscription survives on stable: kept, skipped, logged once", async () => {
    const { mkdtempSync, writeFileSync, readFileSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    const { join } = await import("node:path");
    const { Notifier } = await import("../bridge/mobile/notify");
    const dir = mkdtempSync(join(tmpdir(), "gm-up-old-"));
    const old = { id: "s1", delivery: "unifiedpush", target: { endpoint: EP }, user: "local", label: "Pixel", prefs: {}, created: 1 };
    writeFileSync(join(dir, "subscriptions.json"), JSON.stringify([old]));
    const logs: string[] = [];
    const n = new Notifier({ dir, groves: { entries: [], nameOf: () => "", watch: () => () => {} } as any, herdrs: { view: { panes: [] }, onChange: () => () => {} } as any, deliveries: {}, fullMs: 60000, localMs: 0, batchMs: 5, log: (l) => logs.push(l) });
    await n.start();
    for (let i = 0; i < 3; i++) {
      n.announce({ title: "t", body: "b", tag: `agent:g:${i}`, open: "/", count: 1, kind: "waiting", at: Date.now() } as any);
      await Bun.sleep(60);
    }
    n.stop?.();
    expect(logs.filter((l) => l.includes("unifiedpush"))).toHaveLength(1);
    expect(n.subs.list.map((s) => s.id)).toEqual(["s1"]);
    expect(JSON.parse(readFileSync(join(dir, "subscriptions.json"), "utf8"))).toHaveLength(1);
    // Back on edge, the same subscription is a normal one again.
    await withBridge({ channel: "edge", dir }, async (ask) => {
      const r = await ask({ t: "notify.get", delivery: "unifiedpush", target: { endpoint: EP } });
      expect(r.subscription?.id).toBe("s1");
    });
  }, 20_000);
});
