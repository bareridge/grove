// The preview extension: a worktree's listening ports read from /proc, and its dev server
// proxied (HTTP, redirects, cookies, websockets) behind the bridge's login, end to end
// through a real bridge with a stand-in dev server.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { preview, previewConfigFromEnv, type PreviewExtension } from "../bridge/preview";
import { connectHost, listeningPorts, parseNetTcp, type PreviewPort } from "../bridge/preview/ports";
import { COOKIE, rewriteLocation, startPreviewServer } from "../bridge/preview/proxy";
import { startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const TCP = `  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 111 1 0 100 0 0 10 0
   1: 00000000:1435 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 222 1 0 100 0 0 10 0
   2: 0100007F:1F90 0100007F:D431 01 00000000:00000000 00:00000000 00000000  1000        0 333 1 0 20 4 30 10 -1
`;
const TCP6 = `  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000001000000:1645 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 444 1 0 100 0 0 10 0
   1: 00000000000000000000000000000000:0BB8 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 555 1 0 100 0 0 10 0
   2: 0000000000000000FFFF00000100007F:0050 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 666 1 0 100 0 0 10 0
`;

describe("reading /proc", () => {
  test("parses listening IPv4 and IPv6 sockets, and skips connections", () => {
    expect(parseNetTcp(TCP)).toEqual([
      { port: 8080, address: "127.0.0.1", inode: "111" },
      { port: 5173, address: "0.0.0.0", inode: "222" },
    ]);
    expect(parseNetTcp(TCP6)).toEqual([
      { port: 5701, address: "::1", inode: "444" },
      { port: 3000, address: "::", inode: "555" },
      { port: 80, address: "::ffff:127.0.0.1", inode: "666" },
    ]);
  });

  test("connects to a wildcard on loopback", () => {
    expect(connectHost("0.0.0.0")).toBe("127.0.0.1");
    expect(connectHost("::")).toBe("[::1]");
    expect(connectHost("::1")).toBe("[::1]");
    expect(connectHost("::ffff:127.0.0.1")).toBe("127.0.0.1");
    expect(connectHost("127.0.0.1")).toBe("127.0.0.1");
  });

  let dir = "";
  beforeAll(() => {
    dir = mkdtempSync(join(tmpdir(), "gm-preview-"));
    const proc = join(dir, "proc");
    mkdirSync(join(proc, "net"), { recursive: true });
    writeFileSync(join(proc, "net", "tcp"), TCP);
    writeFileSync(join(proc, "net", "tcp6"), TCP6);
    const wt = join(dir, "dev", "demo", "quick-Thing");
    mkdirSync(join(wt, "web"), { recursive: true });
    mkdirSync(join(dir, "dev", "demo", "quick-ThingOther"), { recursive: true });
    const pid = (n: number, cwd: string, comm: string, argv: string[], sockets: string[]) => {
      const p = join(proc, String(n));
      mkdirSync(join(p, "fd"), { recursive: true });
      symlinkSync(cwd, join(p, "cwd"));
      writeFileSync(join(p, "comm"), comm + "\n");
      writeFileSync(join(p, "cmdline"), argv.join("\0") + "\0");
      sockets.forEach((s, i) => symlinkSync(s, join(p, "fd", String(i + 3))));
    };
    // Vite in a folder of the worktree, on 0.0.0.0:5173 and ::1:5701; its child shares the socket.
    pid(200, join(wt, "web"), "node", ["node", "/x/node_modules/.bin/vite", "--port", "5173", "--token=s3cret"], ["socket:[222]", "socket:[444]", "/dev/null"]);
    pid(201, join(wt, "web"), "node", ["node", "/x/node_modules/.bin/vite"], ["socket:[222]"]);
    // A process of a folder whose name starts the same, and one elsewhere: neither counts.
    pid(300, join(dir, "dev", "demo", "quick-ThingOther"), "python3", ["python3", "-m", "http.server"], ["socket:[111]"]);
    pid(301, "/", "sshd", ["sshd"], ["socket:[555]"]);
  });
  afterAll(() => rmSync(dir, { recursive: true, force: true }));

  // Making symlinks on Windows needs a privilege a test can't count on.
  test.if(process.platform !== "win32")("lists the ports the worktree's processes listen on, never their arguments", async () => {
    const ports = await listeningPorts(join(dir, "dev", "demo", "quick-Thing"), join(dir, "proc"));
    expect(ports).toEqual([
      { port: 5173, address: "0.0.0.0", pid: 200, command: "node vite" },
      { port: 5701, address: "::1", pid: 200, command: "node vite" },
    ]);
    expect(JSON.stringify(ports)).not.toContain("s3cret");
  });

  test.if(process.platform === "linux")("finds a port this process listens on in the real /proc", async () => {
    const s = Bun.serve({ hostname: "127.0.0.1", port: 0, fetch: () => new Response("x") });
    try {
      const ports = await listeningPorts(process.cwd());
      expect(ports.some((p) => p.port === s.port && p.address === "127.0.0.1" && p.pid === process.pid)).toBe(true);
    } finally {
      s.stop(true);
    }
  });
});

describe("settings", () => {
  test("defaults, and what doesn't fit is ignored", () => {
    expect(previewConfigFromEnv({})).toEqual({ host: "127.0.0.1", port: 7342, httpsPort: 8443, publicUrl: undefined });
    expect(previewConfigFromEnv({ GM_PREVIEW_PORT: "9000", GM_PREVIEW_HTTPS_PORT: "x", GM_PREVIEW_URL: "https://box.example.test:8443/" })).toEqual({
      host: "127.0.0.1",
      port: 9000,
      httpsPort: 8443,
      publicUrl: "https://box.example.test:8443",
    });
    expect(previewConfigFromEnv({ GM_PREVIEW_URL: "javascript:alert(1)" }).publicUrl).toBeUndefined();
  });

  test("a redirect to the dev server's own address goes back through the proxy", () => {
    expect(rewriteLocation("http://localhost:5173/a?b=1#c", 5173)).toBe("/a?b=1#c");
    expect(rewriteLocation("http://127.0.0.1:5173/", 5173)).toBe("/");
    expect(rewriteLocation("http://127.0.0.1:9999/", 5173)).toBe("http://127.0.0.1:9999/");
    expect(rewriteLocation("https://example.test/", 5173)).toBe("https://example.test/");
    expect(rewriteLocation("/rel", 5173)).toBe("/rel");
  });
});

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

describe("through a bridge", () => {
  let fake: FakeHerdr;
  let dev: ReturnType<typeof Bun.serve>;
  let listening: PreviewPort[] = [];
  const seen: { host: string; origin: string; cookie: string; login: string }[] = [];
  beforeAll(async () => {
    fake = await startFakeHerdr();
    // The stand-in dev server: a page, a redirect to itself, two cookies, a body echo and an HMR-like socket that speaks first.
    dev = Bun.serve<{ proto: string }, {}>({
      hostname: "127.0.0.1",
      port: 0,
      async fetch(req, srv) {
        const u = new URL(req.url);
        seen.push({ host: req.headers.get("host") ?? "", origin: req.headers.get("origin") ?? "", cookie: req.headers.get("cookie") ?? "", login: req.headers.get("tailscale-user-login") ?? "" });
        if (req.headers.get("upgrade") === "websocket") return srv.upgrade(req, { data: { proto: req.headers.get("sec-websocket-protocol") ?? "" }, headers: { "Sec-WebSocket-Protocol": "vite-hmr" } }) ? undefined : new Response("no", { status: 400 });
        if (u.pathname === "/go") return new Response(null, { status: 302, headers: { location: `http://127.0.0.1:${dev.port}/there` } });
        if (u.pathname === "/cookies") {
          const h = new Headers();
          h.append("set-cookie", "a=1; Path=/");
          h.append("set-cookie", "b=2; Path=/");
          return new Response("ok", { headers: h });
        }
        if (req.method === "POST") return new Response(`got ${await req.text()}`);
        return new Response(`<html>dev ${u.pathname}${u.search}</html>`, { headers: { "content-type": "text/html" } });
      },
      websocket: {
        open(ws) {
          ws.send(JSON.stringify({ type: "connected", proto: ws.data.proto }));
        },
        message(ws, m) {
          ws.send(`echo ${m}`);
        },
      },
    });
    listening = [{ port: dev.port!, address: "127.0.0.1", pid: 1, command: "node vite" }];
  });
  afterAll(() => {
    dev.stop(true);
    fake.close();
  });

  const start = (platform = "linux") => {
    const ext = preview({ port: 0, platform, scan: async (p) => (p === "/dev/demo/quick-Thing" ? listening : []) });
    let x: PreviewExtension | null = null;
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [(h) => (x = ext(h))],
    });
    return { b, x: () => x! };
  };

  test("lists, opens and proxies a worktree's dev server, websockets included", async () => {
    const { b, x } = start();
    await b.ready;
    try {
      const c = openWs(b.server.port!);
      await c.opened;
      expect((await c.next((m) => m.t === "bridge")).bridge.extensions).toContain("preview");
      c.ws.send(JSON.stringify({ t: "grove.watch" }));
      await c.next((m) => m.t === "grove" && m.board);

      c.ws.send(JSON.stringify({ t: "preview.list", id: 1, repo: "demo", folder: "quick-Thing" }));
      const list = await c.next((m) => m.t === "preview.ports");
      expect(list).toEqual({ t: "preview.ports", id: 1, grove: "local", repo: "demo", folder: "quick-Thing", ports: listening });

      c.ws.send(JSON.stringify({ t: "preview.list", id: 2, repo: "demo", folder: "quick-Nope" }));
      expect((await c.next((m) => m.id === 2)).message).toBe("That worktree isn't on the board.");
      c.ws.send(JSON.stringify({ t: "preview.open", id: 3, repo: "demo", folder: "quick-Thing", port: 1 }));
      expect((await c.next((m) => m.id === 3)).message).toBe("Nothing in quick-Thing listens on port 1.");

      c.ws.send(JSON.stringify({ t: "preview.open", id: 4, repo: "demo", folder: "quick-Thing", port: dev.port }));
      const open = await c.next((m) => m.t === "preview");
      const pport = x().server!.port;
      expect(open).toMatchObject({ id: 4, grove: "local", repo: "demo", folder: "quick-Thing", port: dev.port, address: "127.0.0.1", httpsPort: 8443 });
      expect(open.path).toMatch(/^\/__grove\/preview\/[0-9a-f]{32}$/);
      expect(open.url).toBe(`http://127.0.0.1:${pport}${open.path}`);
      // Opening it again is the same link.
      c.ws.send(JSON.stringify({ t: "preview.open", id: 5, repo: "demo", folder: "quick-Thing", port: dev.port }));
      expect((await c.next((m) => m.t === "preview")).path).toBe(open.path);

      const base = `http://127.0.0.1:${pport}`;
      // No cookie: nothing to show, and the dev server isn't asked.
      expect((await fetch(base + "/")).status).toBe(404);
      const r = await fetch(open.url + "?to=/app?x=1", { redirect: "manual" });
      expect(r.status).toBe(302);
      expect(r.headers.get("location")).toBe("/app?x=1");
      const cookie = r.headers.get("set-cookie")!;
      expect(cookie).toContain(`${COOKIE}=`);
      expect(cookie).toContain("HttpOnly");
      const jar = { cookie: `${cookie.split(";")[0]}; theirs=1`, origin: "http://example.test" };

      const page = await fetch(base + "/app?x=1", { headers: jar });
      expect(await page.text()).toBe("<html>dev /app?x=1</html>");
      const last = seen[seen.length - 1];
      expect(last.host).toBe(`127.0.0.1:${dev.port}`);
      expect(last.origin).toBe(`http://127.0.0.1:${dev.port}`);
      expect(last.cookie).toBe("theirs=1");

      const go = await fetch(base + "/go", { headers: jar, redirect: "manual" });
      expect(go.headers.get("location")).toBe("/there");
      const cookies = await fetch(base + "/cookies", { headers: jar });
      expect(cookies.headers.getSetCookie()).toEqual(["a=1; Path=/", "b=2; Path=/"]);
      expect(await (await fetch(base + "/save", { method: "POST", body: "hello", headers: jar })).text()).toBe("got hello");

      const ws = new WebSocket(`ws://127.0.0.1:${pport}/?token=t`, { protocols: ["vite-hmr"], headers: jar } as any);
      const got: string[] = [];
      ws.onmessage = (e) => got.push(String(e.data));
      await new Promise((res, rej) => ((ws.onopen = res), (ws.onerror = rej)));
      expect(ws.protocol).toBe("vite-hmr");
      ws.send("ping");
      for (let i = 0; i < 200 && got.length < 2; i++) await Bun.sleep(10);
      expect(JSON.parse(got[0])).toEqual({ type: "connected", proto: "vite-hmr" });
      expect(got[1]).toBe("echo ping");
      ws.close();

      // Closed, the link is gone.
      c.ws.send(JSON.stringify({ t: "preview.close", id: 6, path: open.path }));
      await c.next((m) => m.t === "ok" && m.id === 6);
      expect((await fetch(base + "/", { headers: jar })).status).toBe(404);
      c.ws.close();
    } finally {
      b.stop();
    }
  });

  test("a dev server that stopped answers a page saying so", async () => {
    const down = Bun.serve({ hostname: "127.0.0.1", port: 0, fetch: () => new Response("x") });
    const port = down.port!;
    down.stop(true);
    const before = listening;
    listening = [{ port, address: "127.0.0.1", pid: 1, command: "node vite" }];
    const { b, x } = start();
    await b.ready;
    try {
      const c = openWs(b.server.port!);
      await c.opened;
      c.ws.send(JSON.stringify({ t: "grove.watch" }));
      await c.next((m) => m.t === "grove" && m.board);
      c.ws.send(JSON.stringify({ t: "preview.open", id: 1, repo: "demo", folder: "quick-Thing", port }));
      const open = await c.next((m) => m.t === "preview");
      const r = await fetch(open.url, { redirect: "manual" });
      const res = await fetch(`http://127.0.0.1:${x().server!.port}/`, { headers: { cookie: r.headers.get("set-cookie")!.split(";")[0] } });
      expect(res.status).toBe(502);
      expect(await res.text()).toContain("isn't answering");
      c.ws.close();
    } finally {
      listening = before;
      b.stop();
    }
  });
});

describe("on Windows and macOS", () => {
  test("a bridge without /proc refuses with the reason, and never scans", async () => {
    const fake = await startFakeHerdr();
    let scanned = 0;
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [preview({ port: 0, platform: "win32", scan: async () => (scanned++, []) })],
    });
    await b.ready;
    try {
      const c = openWs(b.server.port!);
      await c.opened;
      c.ws.send(JSON.stringify({ t: "grove.watch" }));
      await c.next((m) => m.t === "grove" && m.board);
      for (const [id, t] of [[1, "preview.list"], [2, "preview.open"]] as const) {
        c.ws.send(JSON.stringify({ t, id, repo: "demo", folder: "quick-Thing", port: 5173 }));
        expect((await c.next((m) => m.id === id)).message).toBe("Previews need Linux's /proc: this bridge runs on win32.");
      }
      expect(scanned).toBe(0);
      c.ws.close();
    } finally {
      b.stop();
      fake.close();
    }
  });

});

describe("the preview listener's login", () => {
  test("needs the Tailscale login, and the one that opened the preview", async () => {
    const target = { token: "a".repeat(32), user: "me@example.test", port: 1, address: "127.0.0.1", folder: "quick-Thing" };
    const s = startPreviewServer({
      host: "127.0.0.1",
      port: 0,
      authorize: (req) => {
        const login = req.headers.get("tailscale-user-login");
        return login ? { ok: true, user: login } : { ok: false, status: 401 };
      },
      lookup: (t) => (t === target.token ? target : null),
      verify: async () => true,
    });
    try {
      const open = `http://127.0.0.1:${s.port}/__grove/preview/${target.token}`;
      expect((await fetch(open, { redirect: "manual" })).status).toBe(401);
      expect((await fetch(open, { redirect: "manual", headers: { "tailscale-user-login": "other@example.test" } })).status).toBe(404);
      const r = await fetch(open, { redirect: "manual", headers: { "tailscale-user-login": "me@example.test" } });
      expect(r.status).toBe(302);
      expect(r.headers.get("set-cookie")).toContain("Secure");
      // Another login with the cookie still gets nothing.
      const res = await fetch(`http://127.0.0.1:${s.port}/`, { headers: { "tailscale-user-login": "other@example.test", cookie: `${COOKIE}=${target.token}` } });
      expect(res.status).toBe(404);
    } finally {
      s.stop(true);
    }
  });
});
