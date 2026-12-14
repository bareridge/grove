import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { join } from "node:path";
import { corsHeaders, normalizeOrigin, originAllowed, trustedOriginsFromEnv } from "../bridge/origins";
import { configFromEnv, PROTOCOL, startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const OWN = "box.example.ts.net";
const req = (headers: Record<string, string>) => new Request(`http://127.0.0.1:7341/ws`, { headers });
const viaServe = (origin?: string) => req({ host: OWN, "tailscale-user-login": "me@example.com", ...(origin ? { origin } : {}) });

describe("Origin check", () => {
  test("the bridge's own origin is accepted, through tailscale serve", () => {
    expect(originAllowed(viaServe(`https://${OWN}`), [])).toBe(true);
  });
  test("a trusted origin is accepted, exactly", () => {
    const trusted = ["https://desk.example.ts.net"];
    expect(originAllowed(viaServe("https://desk.example.ts.net"), trusted)).toBe(true);
    expect(originAllowed(viaServe("https://DESK.example.ts.net"), trusted)).toBe(true);
    expect(originAllowed(viaServe("http://desk.example.ts.net"), trusted)).toBe(false);
    expect(originAllowed(viaServe("https://desk.example.ts.net:8443"), trusted)).toBe(false);
  });
  test("any other origin is refused", () => {
    for (const o of ["https://evil.example", "https://desk.example.ts.net", "null", "not a url"]) expect(originAllowed(viaServe(o), [])).toBe(false);
  });
  test("no Origin is not a browser page, so it is accepted (the login rules still apply)", () => {
    expect(originAllowed(viaServe(), [])).toBe(true);
  });
  test("a page on a rebinding name is not the bridge's own, even when Host matches", () => {
    // DNS rebinding: evil.example made to resolve to the bridge, so Host and Origin agree.
    expect(originAllowed(req({ host: "evil.example:7341", origin: "http://evil.example:7341" }), [])).toBe(false);
    expect(originAllowed(req({ host: "127.0.0.1:7341", origin: "http://127.0.0.1:7341" }), [])).toBe(true);
    expect(originAllowed(req({ host: "localhost:7341", origin: "http://localhost:7341" }), [])).toBe(true);
    // Another port on the same machine is another origin.
    expect(originAllowed(req({ host: "127.0.0.1:7341", origin: "http://127.0.0.1:7342" }), [])).toBe(false);
  });
  test("GM_TRUSTED_ORIGINS: origins or bare hosts (https), and what isn't one is named", () => {
    expect(trustedOriginsFromEnv({ GM_TRUSTED_ORIGINS: " https://Desk.example.ts.net/ , box.example.ts.net,http://127.0.0.1:7342, ftp://x, https://a/path ," })).toEqual({
      origins: ["https://desk.example.ts.net", "https://box.example.ts.net", "http://127.0.0.1:7342"],
      bad: ["ftp://x", "https://a/path"],
    });
    expect(trustedOriginsFromEnv({})).toEqual({ origins: [], bad: [] });
    expect(configFromEnv({ GM_TRUSTED_ORIGINS: "desk.example.ts.net" }).trustedOrigins).toEqual(["https://desk.example.ts.net"]);
    expect(normalizeOrigin("")).toBeNull();
  });
  test("CORS headers only for a trusted origin", () => {
    expect(corsHeaders(viaServe("https://desk.example.ts.net"), ["https://desk.example.ts.net"])["access-control-allow-origin"]).toBe("https://desk.example.ts.net");
    expect(corsHeaders(viaServe("https://evil.example"), ["https://desk.example.ts.net"])).toEqual({});
    expect(corsHeaders(viaServe(), ["https://desk.example.ts.net"])).toEqual({});
  });
});

describe("a bridge's Origin check and info, over the wire", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let host: string;
  const TRUSTED = "http://127.0.0.1:1";

  beforeAll(async () => {
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      trustedOrigins: [TRUSTED],
      name: "Test bridge",
      runGrove: async () => JSON.stringify({ ...GROVE_DOC, grove: { name: "Desk", grove_version: "9.9.9", contracts: { board: 1, epic: 1 } } }),
    });
    await bridge.ready;
    host = `127.0.0.1:${bridge.server.port}`;
  });
  afterAll(() => {
    bridge.stop();
    fake.close();
  });

  /** Opens /ws with an Origin (or none) and says whether it opened, with its first message. */
  const tryWs = (origin?: string) =>
    new Promise<{ open: boolean; first?: any }>((resolve) => {
      const ws = new (WebSocket as any)(`ws://${host}/ws`, origin ? { headers: { origin } } : undefined) as WebSocket;
      ws.onmessage = (e) => (resolve({ open: true, first: JSON.parse(String(e.data)) }), ws.close());
      ws.onerror = () => resolve({ open: false });
      ws.onclose = () => resolve({ open: false });
    });

  test("its own origin, a trusted one and none are accepted; any other is refused", async () => {
    expect((await tryWs(`http://${host}`)).open).toBe(true);
    expect((await tryWs(TRUSTED)).open).toBe(true);
    expect((await tryWs()).open).toBe(true);
    expect((await tryWs("http://127.0.0.1:2")).open).toBe(false);
    expect((await tryWs("https://evil.example")).open).toBe(false);
  });

  test("an upload from another origin is refused, and a trusted one gets CORS", async () => {
    const up = (origin: string, method = "POST") => fetch(`http://${host}/upload`, { method, headers: { origin, "x-filename": "a.txt" }, body: method === "POST" ? "hi" : undefined });
    expect((await up("https://evil.example")).status).toBe(403);
    const pre = await up(TRUSTED, "OPTIONS");
    expect(pre.status).toBe(204);
    expect(pre.headers.get("access-control-allow-headers")).toContain("x-filename");
  });

  test("the first message says who the bridge is; bridge.get and /info say it again, with each grove's health", async () => {
    const { first } = await tryWs();
    expect(first).toMatchObject({ t: "bridge", bridge: { protocol: PROTOCOL, name: "Test bridge", herdr: { connected: true } } });
    expect(first.bridge.groves).toEqual([expect.objectContaining({ id: "local", read: false, error: "" })]);
    expect(typeof first.bridge.machine).toBe("string");
    const info = await (await fetch(`http://${host}/info`)).json();
    expect(info).toMatchObject({ protocol: PROTOCOL, name: "Test bridge", channel: "stable" }); // no channel given: stable
    // Once its board has been read (someone watches), a grove's version and contracts show.
    const ws = new WebSocket(`ws://${host}/ws`);
    const got = new Promise<any>((resolve) => {
      ws.onmessage = (e) => {
        const m = JSON.parse(String(e.data));
        if (m.t === "grove" && m.board) ws.send(JSON.stringify({ t: "bridge.get" }));
        if (m.t === "bridge" && m.bridge.groves[0].read) resolve(m.bridge);
      };
    });
    ws.onopen = () => ws.send(JSON.stringify({ t: "grove.watch" }));
    const b = await got;
    ws.close();
    expect(b.groves[0]).toMatchObject({ id: "local", name: "Desk", read: true, version: "9.9.9", contracts: { board: 1, epic: 1 } });
  });
});
