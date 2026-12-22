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

describe("UnifiedPush over the bridge", () => {
  test("notify.get advertises it with no secrets; notify.subscribe stores and updates by endpoint", async () => {
    const { mkdtempSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    const { join } = await import("node:path");
    const { startBridge } = await import("../bridge/server");
    const { mobile } = await import("../bridge/mobile");
    const { startFakeHerdr } = await import("./fake-herdr");
    const dir = mkdtempSync(join(tmpdir(), "gm-up-"));
    const fake = await startFakeHerdr();
    const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify({}), extensions: [mobile({ notifyDir: dir })] });
    await b.ready;
    const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
    const got: any[] = [];
    ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
    await new Promise((r) => (ws.onopen = r));
    const ask = async (m: any) => {
      ws.send(JSON.stringify(m));
      for (let i = 0; i < 100 && !got.some((x) => x.id === m.id); i++) await Bun.sleep(20);
      return got.find((x) => x.id === m.id);
    };
    expect((await ask({ t: "notify.get", id: 1 })).deliveries.unifiedpush).toEqual({});
    const target = { endpoint: EP };
    expect((await ask({ t: "notify.get", id: 2, delivery: "unifiedpush", target })).subscription).toBeNull();
    const sub = await ask({ t: "notify.subscribe", id: 3, delivery: "unifiedpush", target, label: "Pixel" });
    expect(sub.subscription).toMatchObject({ delivery: "unifiedpush", label: "Pixel" });
    expect(JSON.stringify(sub)).not.toContain("ntfy.example.test");
    expect((await ask({ t: "notify.get", id: 4, delivery: "unifiedpush", target })).subscription.id).toBe(sub.subscription.id);
    expect((await ask({ t: "notify.subscribe", id: 5, delivery: "unifiedpush", target: { endpoint: "https://127.0.0.1/x" } })).t).toBe("error");
    ws.close();
    b.stop();
    fake.close();
  });
});
