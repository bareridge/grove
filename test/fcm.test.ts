import { createVerify, generateKeyPairSync } from "node:crypto";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, test } from "bun:test";
import { DEFAULT_FCM_RELAY_URL, dataOf, FcmRelaySender, FcmSender, fcmDelivery, readServiceAccount, relayUrlFromEnv, signAssertion } from "../bridge/mobile/fcm";
import { startBridge } from "../bridge/server";
import { mobile, mobileConfigFromEnv } from "../bridge/mobile";
import { startFakeHerdr } from "./fake-herdr";

const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048, privateKeyEncoding: { type: "pkcs8", format: "pem" }, publicKeyEncoding: { type: "spki", format: "pem" } });
const KEY = { project_id: "demo-project", client_email: "bridge@demo-project.iam.example.test", private_key: privateKey };

/** A made-up Google: a token endpoint and a send endpoint that record what they get. */
function fakeGoogle(sendStatus = 200, sendBody: any = { name: "m1" }) {
  const calls: { url: string; init: any }[] = [];
  let tokens = 0;
  const http = async (url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes("oauth2")) return Response.json({ access_token: `tok-${++tokens}`, expires_in: 3600 });
    return Response.json(sendBody, { status: sendStatus });
  };
  return { http: http as any, calls };
}

describe("FCM sender", () => {
  test("the JWT is signed by the key and names the messaging scope", () => {
    const jwt = signAssertion(KEY, 1000);
    const [h, b, s] = jwt.split(".");
    expect(JSON.parse(Buffer.from(h, "base64url").toString())).toEqual({ alg: "RS256", typ: "JWT" });
    expect(JSON.parse(Buffer.from(b, "base64url").toString())).toMatchObject({ iss: KEY.client_email, scope: "https://www.googleapis.com/auth/firebase.messaging", iat: 1000, exp: 4600 });
    expect(createVerify("RSA-SHA256").update(`${h}.${b}`).verify(publicKey, Buffer.from(s, "base64url"))).toBe(true);
  });

  const notice = { title: "Waiting on you: GH-1-Demo (api)", body: "Fix login bug", tag: "agent:g:r1", open: "/?pane=w1%3Ap1", count: 1 };

  test("a push is one high-priority data message of strings, with none of the notice's words", async () => {
    const g = fakeGoogle();
    expect(await new FcmSender(KEY, g.http).send("device-token-1", notice)).toBe("ok");
    const send = g.calls.find((c) => c.url.includes("fcm.googleapis.com"))!;
    expect(send.url).toBe("https://fcm.googleapis.com/v1/projects/demo-project/messages:send");
    expect(send.init.headers.authorization).toBe("Bearer tok-1");
    expect(JSON.parse(send.init.body)).toEqual({ message: { token: "device-token-1", data: { count: "1", tag: "agent", open: "/?pane=w1%3Ap1" }, android: { priority: "HIGH", ttl: "3600s" } } });
    expect(send.init.body).not.toContain("login");
    // A PR's page isn't a path in the app: it stays on the bridge.
    expect(dataOf({ ...notice, tag: "pr:https://example.test/o/r/pull/7", open: "https://example.test/o/r/pull/7", count: 3 })).toEqual({ count: "3", tag: "pr" });
  });

  test("the access token is reused until a minute before it expires", async () => {
    const g = fakeGoogle();
    let now = 1_000_000;
    const s = new FcmSender(KEY, g.http, () => now);
    await s.send("t", notice);
    await s.send("t", notice);
    expect(g.calls.filter((c) => c.url.includes("oauth2"))).toHaveLength(1);
    now += 3600_000 - 30_000;
    await s.send("t", notice);
    expect(g.calls.filter((c) => c.url.includes("oauth2"))).toHaveLength(2);
  });

  test("a dead token is 'invalid'; any other failure throws", async () => {
    expect(await new FcmSender(KEY, fakeGoogle(404, { error: { status: "NOT_FOUND", details: [{ errorCode: "UNREGISTERED" }] } }).http).send("t", notice)).toBe("invalid");
    await expect(new FcmSender(KEY, fakeGoogle(503, { error: { status: "UNAVAILABLE", message: "try later" } }).http).send("t", notice)).rejects.toThrow("503");
  });

  test("a key Google refuses says so", async () => {
    const http = (async () => Response.json({ error: "invalid_grant", error_description: "bad key" }, { status: 400 })) as any;
    await expect(new FcmSender(KEY, http).send("t", notice)).rejects.toThrow("bad key");
  });

  test("as a Delivery: a token is the target, a dead one is gone, a failure is reported", async () => {
    const d = fcmDelivery(new FcmSender(KEY, fakeGoogle().http), "demo-project");
    expect(d.target({ token: "x".repeat(40) })).toEqual({ token: "x".repeat(40) });
    for (const bad of [null, {}, { token: "short" }, { token: "has space ".repeat(5) }, { token: 5 }]) expect(d.target(bad)).toBeNull();
    expect(d.key({ token: "abc" })).toBe("abc");
    expect(await d.info()).toEqual({ project: "demo-project" });
    expect(await d.send({ token: "t" }, notice)).toEqual({ ok: true });
    const dead = fcmDelivery(new FcmSender(KEY, fakeGoogle(404, { error: { details: [{ errorCode: "UNREGISTERED" }] } }).http), "p");
    expect(await dead.send({ token: "t" }, notice)).toMatchObject({ ok: false, gone: true });
    const down = fcmDelivery(new FcmSender(KEY, fakeGoogle(503, { error: { message: "try later" } }).http), "p");
    expect(await down.send({ token: "t" }, notice)).toMatchObject({ ok: false, error: expect.stringContaining("503") });
  });

  test("GM_FCM_KEY_FILE adds the fcm delivery to a bridge; a bad file is reported and the bridge still runs", async () => {
    const dir = mkdtempSync(join(tmpdir(), "gm-fcm-"));
    const good = join(dir, "key.json");
    writeFileSync(good, JSON.stringify(KEY));
    expect(readServiceAccount(good).project_id).toBe("demo-project");
    expect(mobileConfigFromEnv({ GM_FCM_KEY_FILE: good }).fcmKeyFile).toBe(good);
    expect(mobileConfigFromEnv({}).fcmKeyFile).toBeUndefined();
    const bad = join(dir, "bad.json");
    writeFileSync(bad, "{}");
    expect(() => readServiceAccount(bad)).toThrow("not a service-account key");
    const fake = await startFakeHerdr();
    const run = async (fcmKeyFile: string) => {
      const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify({}), extensions: [mobile({ notifyDir: join(dir, "n"), fcmKeyFile })] });
      await b.ready;
      const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
      const got: any[] = [];
      ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      ws.send(JSON.stringify({ t: "notify.get", id: 1 }));
      for (let i = 0; i < 100 && !got.some((m) => m.id === 1); i++) await Bun.sleep(20);
      ws.close();
      b.stop();
      return got.find((m) => m.id === 1);
    };
    expect((await run(good)).deliveries).toMatchObject({ fcm: { project: "demo-project" }, webpush: {} });
    expect((await run(bad)).deliveries.fcm).toBeUndefined();
    fake.close();
  });
});

describe("FCM relay", () => {
  const notice = { title: "Waiting: secret-repo", body: "agent words", tag: "pr:r1", open: "/?pane=w1%3Ap1", count: 2, kind: "pr" as const, priority: "high" as const };
  const relay = (status = 200, headers: Record<string, string> = {}, body: any = {}) => {
    const calls: { url: string; init: any }[] = [];
    const http = (async (url: string, init?: any) => (calls.push({ url, init }), Response.json(body, { status, headers }))) as any;
    return { http, calls };
  };

  test("posts only the token and the wake-up data", async () => {
    const r = relay();
    expect(await new FcmRelaySender("https://relay.test/push", r.http).send("tok", notice)).toBe("ok");
    expect(r.calls[0].url).toBe("https://relay.test/push");
    expect(r.calls[0].init.headers.authorization).toBeUndefined();
    expect(JSON.parse(r.calls[0].init.body)).toEqual({ token: "tok", data: dataOf(notice) });
    expect(r.calls[0].init.body).not.toContain("secret-repo");
    expect(r.calls[0].init.body).not.toContain("agent words");
  });

  test("as a Delivery: 2xx ok, 404/410 gone, 429 and other errors keep the subscription", async () => {
    const via = (r: ReturnType<typeof relay>) => fcmDelivery(new FcmRelaySender("https://relay.test/", r.http), "relay", { relay: true });
    expect(await via(relay()).info()).toEqual({ project: "relay", relay: true });
    expect(await via(relay()).send({ token: "t" }, notice)).toEqual({ ok: true });
    for (const st of [404, 410]) expect(await via(relay(st)).send({ token: "t" }, notice)).toMatchObject({ ok: false, gone: true });
    const limited = await via(relay(429, { "retry-after": "30" })).send({ token: "t" }, notice);
    expect(limited).toMatchObject({ ok: false, error: expect.stringContaining("30") });
    expect((limited as any).gone).toBeUndefined();
    for (const st of [400, 500, 503]) {
      const res = await via(relay(st, {}, { error: "nope" })).send({ token: "t" }, notice);
      expect(res).toMatchObject({ ok: false, error: expect.stringContaining(String(st)) });
      expect((res as any).gone).toBeUndefined();
    }
  });

  test("GM_FCM_RELAY_URL: default, off, custom, and bad values", () => {
    expect(relayUrlFromEnv({})).toBe(DEFAULT_FCM_RELAY_URL);
    for (const off of ["off", "0", "false", "none"]) expect(relayUrlFromEnv({ GM_FCM_RELAY_URL: off })).toBeNull();
    expect(relayUrlFromEnv({ GM_FCM_RELAY_URL: "https://my.relay/send" })).toBe("https://my.relay/send");
    expect(relayUrlFromEnv({ GM_FCM_RELAY_URL: "http://127.0.0.1:8787/send" })).toBe("http://127.0.0.1:8787/send");
    expect(() => relayUrlFromEnv({ GM_FCM_RELAY_URL: "http://evil.test/" })).toThrow("https");
    expect(() => relayUrlFromEnv({ GM_FCM_RELAY_URL: "nonsense" })).toThrow("not a URL");
  });

  test("a bad GM_FCM_RELAY_URL is said in the log and turns the relay off; the bridge still starts", async () => {
    for (const bad of ["nonsense", "http://evil.test/"]) {
      const cfg = mobileConfigFromEnv({ GM_FCM_RELAY_URL: bad });
      expect(cfg.fcmRelayUrl).toBeNull(); // not the default relay: another was asked for
      expect(cfg.fcmRelayProblem).toContain("GM_FCM_RELAY_URL");
    }
    expect(mobileConfigFromEnv({})).toMatchObject({ fcmRelayUrl: DEFAULT_FCM_RELAY_URL });
    expect(mobileConfigFromEnv({}).fcmRelayProblem).toBeUndefined();
    const dir = mkdtempSync(join(tmpdir(), "gm-fcm-bad-relay-"));
    const fake = await startFakeHerdr();
    const { fcmRelayUrl, fcmRelayProblem } = mobileConfigFromEnv({ GM_FCM_RELAY_URL: "nonsense" });
    const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify({}), extensions: [mobile({ notifyDir: join(dir, "n"), fcmRelayUrl, fcmRelayProblem })] });
    await b.ready;
    expect((await fetch(`http://127.0.0.1:${b.server.port}/`)).status).toBeLessThan(500);
    b.stop();
    fake.close();
  });

  test("a bridge advertises fcm by relay, by key file (which wins), or not at all", async () => {
    const dir = mkdtempSync(join(tmpdir(), "gm-fcm-relay-"));
    const good = join(dir, "key.json");
    writeFileSync(good, JSON.stringify(KEY));
    const fake = await startFakeHerdr();
    const run = async (cfg: any) => {
      const b = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify({}), extensions: [mobile({ notifyDir: join(dir, "n"), ...cfg })] });
      await b.ready;
      const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
      const got: any[] = [];
      ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      ws.send(JSON.stringify({ t: "notify.get", id: 1 }));
      for (let i = 0; i < 100 && !got.some((m) => m.id === 1); i++) await Bun.sleep(20);
      ws.close();
      b.stop();
      return got.find((m) => m.id === 1);
    };
    expect((await run({ fcmRelayUrl: "https://relay.test/" })).deliveries.fcm).toMatchObject({ relay: true });
    expect((await run({ fcmRelayUrl: "https://relay.test/", fcmKeyFile: good })).deliveries.fcm).toEqual({ project: "demo-project" });
    expect((await run({ fcmRelayUrl: null })).deliveries.fcm).toBeUndefined();
    fake.close();
  });
});
