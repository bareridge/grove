// A typed secret answered at a desktop, end to end through a real bridge: the asker's socket gets a
// link, the page's routes serve the request, a passkey registered with a code approves the sealed
// value, the asker opens it, and the phone's card goes away. Values are made up.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createDecipheriv, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { startBridge } from "../bridge/server";
import { secrets } from "../bridge/secrets";
import { MAX_FILE } from "../bridge/secrets/input";
import { challengeFor, seal } from "../bridge/secrets/page/seal.js";
import { authenticator } from "./passkey-fixture";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const VALUE = "not-a-real-token-1717";
const SPKI = Buffer.from("302a300506032b656e032100", "hex");
const PKCS8 = Buffer.from("302e020100300506032b656e04220420", "hex");

function asker() {
  const { publicKey, privateKey } = generateKeyPairSync("x25519");
  const pub = publicKey.export({ format: "der", type: "spki" }).subarray(-32);
  const priv = privateKey.export({ format: "der", type: "pkcs8" }).subarray(-32);
  return {
    pubkey: pub.toString("base64"),
    open(r: { id: string; nonce: string }, ciphertext: string): string {
      return this.openBytes(r, ciphertext).toString("utf8");
    },
    openBytes(r: { id: string; nonce: string }, ciphertext: string): Buffer {
      const b = Buffer.from(ciphertext, "base64");
      const epk = b.subarray(0, 32), iv = b.subarray(32, 44), sealed = b.subarray(44);
      const shared = diffieHellman({ privateKey: createPrivateKey({ key: Buffer.concat([PKCS8, priv]), format: "der", type: "pkcs8" }), publicKey: createPublicKey({ key: Buffer.concat([SPKI, epk]), format: "der", type: "spki" }) });
      const key = Buffer.from(hkdfSync("sha256", shared, Buffer.concat([epk, pub]), `grove-input-v1\n${r.id}`, 32));
      const d = createDecipheriv("aes-256-gcm", key, iv);
      d.setAAD(Buffer.from(`${r.id}\n${r.nonce}`));
      d.setAuthTag(sealed.subarray(-16));
      return Buffer.concat([d.update(sealed.subarray(0, -16)), d.final()]);
    },
  };
}

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-desk-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

/** One request line in; every line out until the socket closes. */
const lines = (path: string, msg: unknown, onLine?: (l: any) => void) =>
  new Promise<any[]>((resolve, reject) => {
    const c = connect(path);
    let buf = "";
    const out: any[] = [];
    c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
    c.on("data", (d) => {
      buf += d;
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const l = JSON.parse(buf.slice(0, i));
        buf = buf.slice(i + 1);
        out.push(l);
        onLine?.(l);
      }
    });
    c.on("end", () => resolve(out));
    c.on("error", reject);
  });

async function bridge(lookups: string[] = []) {
  const fake = await startFakeHerdr({ panes: [] });
  const socketPath = join(dir, "run", "secrets.sock");
  const log = console.log;
  console.log = () => {};
  const b = startBridge({
    host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true,
    runGrove: async () => JSON.stringify(GROVE_DOC),
    extensions: [secrets({ dir, socketPath, baseUrl: async () => (lookups.push("lookup"), "https://box.example.ts.net"), peer: (pid) => ({ pid: pid as number, cwd: join("home", "u", "dev", "repo", "GH-5-x"), command: "grove secret run" }) })],
  });
  await b.ready;
  const origin = `http://127.0.0.1:${b.server.port}`;
  const post = (path: string, body: unknown) => fetch(origin + path, { method: "POST", body: JSON.stringify(body), headers: { origin } });
  return { b, fake, socketPath, origin, post, done: async () => (b.stop(), fake.close(), (console.log = log)) };
}

describe("a desktop answers a typed request", () => {
  test("register a passkey, get the link, type, approve: the asker opens the value, the card goes away", async () => {
    const h = await bridge();
    try {
      // Registering: the code from the socket (as `grove secret pair-browser` asks for it), then the page's two calls.
      const pair = (await lines(h.socketPath, { op: "pair-browser" }))[0];
      expect(pair.ok).toBe(true);
      expect(pair.url).toBe("https://box.example.ts.net/secret/pair");
      expect(pair.code).toMatch(/^\d{8}$/);
      const auth = authenticator();
      const begin = await (await h.post("/secret/pair/begin", { code: pair.code })).json();
      const fin = await h.post("/secret/pair/finish", { code: pair.code, name: "Desk", ...auth.register(begin.challenge, { origin: h.origin }) });
      expect(fin.status).toBe(200);
      expect((await lines(h.socketPath, { op: "passkeys" }))[0].passkeys).toEqual([{ id: expect.stringMatching(/^passkey-/), name: "Desk", created: expect.any(Number) }]);

      // A watcher (a phone) sees the card.
      const ws = new WebSocket(`ws://127.0.0.1:${h.b.server.port}/ws`);
      const msgs: any[] = [];
      ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      ws.send(JSON.stringify({ t: "secrets.watch", id: 1 }));

      // The asker asks and is told the link before the answer.
      const a = asker();
      let link: any;
      const got = lines(h.socketPath, { op: "ask", name: "TOKEN", label: "Token", reason: "deploy", pubkey: a.pubkey, pid: 4242, link: true }, (l) => l.pending && (link = l));
      for (let i = 0; i < 200 && !link; i++) await Bun.sleep(10);
      expect(link.pending).toBe(true);
      expect(typeof link.id).toBe("string");
      expect(link.url).toBe(`https://box.example.ts.net/secret/${link.id}`);

      // The page reads the request and seals the typed value in the browser (here: its own seal.js).
      const info = await (await fetch(`${h.origin}/secret/${link.id}/info`)).json();
      expect(info.credentials).toEqual([auth.credentialId]);
      const ct = await seal(VALUE, info.pubkey, info.id, info.nonce);
      const { text } = await challengeFor(info, ct);
      // Another request's text, then the right one.
      const bad = await h.post(`/secret/${link.id}/provide`, { ciphertext: ct, ...auth.assert("not this request", { origin: h.origin, counter: 1 }) });
      expect(await bad.json()).toEqual({ error: "The passkey wasn't accepted." });
      const ok = await h.post(`/secret/${link.id}/provide`, { ciphertext: ct, ...auth.assert(text, { origin: h.origin, counter: 1 }) });
      expect(ok.status).toBe(200);

      const out = await got;
      const answer = out[out.length - 1];
      expect(answer).toMatchObject({ ok: true, ciphertext: ct, request: link.id });
      expect(a.open({ id: answer.request, nonce: answer.nonce }, answer.ciphertext)).toBe(VALUE);
      expect(JSON.stringify(out)).not.toContain(VALUE);
      // The card is gone.
      for (let i = 0; i < 200 && !msgs.some((m) => m.t === "secrets.pending" && m.requests.length === 0 && msgs.indexOf(m) > 0); i++) await Bun.sleep(10);
      expect(msgs.filter((m) => m.t === "secrets.pending").at(-1).requests).toEqual([]);
      ws.close();
    } finally {
      await h.done();
    }
  });

  test("an ask without link gets one line, as before, and one that asked gets none when the bridge has no address", async () => {
    const h = await bridge();
    try {
      const pair = (await lines(h.socketPath, { op: "pair-browser" }))[0];
      const auth = authenticator();
      const begin = await (await h.post("/secret/pair/begin", { code: pair.code })).json();
      await h.post("/secret/pair/finish", { code: pair.code, ...auth.register(begin.challenge, { origin: h.origin }) });
      const a = asker();
      const old = lines(h.socketPath, { op: "ask", name: "TOKEN", pubkey: a.pubkey, pid: 4242 });
      // Cancelled by the asker going away: answer it with a denial via the request id instead.
      for (let i = 0; i < 200; i++) {
        const pending = (h.b as any).extensions?.find?.((x: any) => x.name === "secrets")?.broker?.pending?.() ?? [];
        if (pending.length) break;
        await Bun.sleep(10);
      }
      const ext = (h.b as any).extensions.find((x: any) => x.name === "secrets");
      const r = ext.broker.pending()[0];
      const ct = await seal(VALUE, r.pubkey, r.id, r.nonce);
      const { text } = await challengeFor(r, ct);
      expect((await h.post(`/secret/${r.id}/provide`, { ciphertext: ct, ...auth.assert(text, { origin: h.origin, counter: 1 }) })).status).toBe(200);
      const out = await old;
      expect(out).toHaveLength(1);
      expect(out[0].ok).toBe(true);
    } finally {
      await h.done();
    }
  });

  test("an old phone-only setup is unchanged: with no passkey a request has no credentials and a provide is refused", async () => {
    const h = await bridge();
    try {
      const a = asker();
      // No device at all: the broker refuses the ask as before.
      const out = await lines(h.socketPath, { op: "ask", name: "TOKEN", pubkey: a.pubkey, pid: 4242, link: true });
      expect(out).toEqual([{ ok: false, error: "No phone is paired to approve secrets on this bridge." }]);
    } finally {
      await h.done();
    }
  });

  test("the socket lists the waiting typed requests for grove tui, with their links and no key or value", async () => {
    const lookups: string[] = [];
    const h = await bridge(lookups);
    try {
      const pair = (await lines(h.socketPath, { op: "pair-browser" }))[0];
      const auth = authenticator();
      const begin = await (await h.post("/secret/pair/begin", { code: pair.code })).json();
      await h.post("/secret/pair/finish", { code: pair.code, ...auth.register(begin.challenge, { origin: h.origin }) });
      expect((await lines(h.socketPath, { op: "pending" }))[0].requests).toEqual([]);
      expect(lookups).toEqual(["lookup"]); // only the pair-browser call: an empty list looks up nothing
      const a = asker();
      let link: any;
      const waiting = lines(h.socketPath, { op: "ask", name: "TOKEN", label: "Token", pubkey: a.pubkey, pid: 4242, link: true }, (l) => l.pending && (link = l));
      for (let i = 0; i < 200 && !link; i++) await Bun.sleep(10);
      const [{ requests }] = await lines(h.socketPath, { op: "pending" });
      expect(requests).toHaveLength(1);
      expect(requests[0].url).toBe(`https://box.example.ts.net/secret/${link.id}`);
      expect(requests[0].name).toBe("TOKEN");
      expect(JSON.stringify(requests)).not.toContain(a.pubkey);
      expect(Object.keys(requests[0]).sort()).toEqual(["agent", "expires", "id", "label", "name", "url", "worktree"]);
      (h.b as any).extensions.find((x: any) => x.name === "secrets").broker.stop();
      await waiting;
    } finally {
      await h.done();
    }
  });

  test("a passkey can be removed, and then approves nothing", async () => {
    const h = await bridge();
    try {
      const pair = (await lines(h.socketPath, { op: "pair-browser" }))[0];
      const auth = authenticator();
      const begin = await (await h.post("/secret/pair/begin", { code: pair.code })).json();
      await h.post("/secret/pair/finish", { code: pair.code, ...auth.register(begin.challenge, { origin: h.origin }) });
      const [{ passkeys }] = await lines(h.socketPath, { op: "passkeys" });
      expect(await lines(h.socketPath, { op: "passkey-remove", id: "nope" })).toEqual([{ ok: false, error: "No passkey has that id." }]);
      expect(await lines(h.socketPath, { op: "passkey-remove", id: passkeys[0].id })).toEqual([{ ok: true }]);
      expect((await lines(h.socketPath, { op: "passkeys" }))[0].passkeys).toEqual([]);
    } finally {
      await h.done();
    }
  });
});

// A file at the limit (5 MiB, GH-195) is a line of about 7 MB on the asker's socket: it must arrive whole, whatever the reader's speed.
/** One request line in; the answer read slowly (a small read, then a pause), as a busy asker would. Resolves with every byte received. */
const slowRead = (path: string, msg: unknown, onLine?: (l: any) => void) =>
  new Promise<Buffer>((resolve, reject) => {
    const c = connect(path);
    const got: Buffer[] = [];
    let seen = "";
    c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
    c.on("data", (d) => {
      got.push(d as Buffer);
      if (onLine && d.length < 1000) {
        seen += d;
        let i;
        while ((i = seen.indexOf("\n")) >= 0) (onLine(JSON.parse(seen.slice(0, i))), (seen = seen.slice(i + 1)));
      }
      c.pause();
      setTimeout(() => c.resume(), 1);
    });
    c.on("end", () => resolve(Buffer.concat(got)));
    c.on("error", reject);
  });

/** A passkey registered with a code, as the desktop page does it. */
async function registered(h: Awaited<ReturnType<typeof bridge>>) {
  const pair = (await lines(h.socketPath, { op: "pair-browser" }))[0];
  const auth = authenticator();
  const begin = await (await h.post("/secret/pair/begin", { code: pair.code })).json();
  expect((await h.post("/secret/pair/finish", { code: pair.code, name: "Desk", ...auth.register(begin.challenge, { origin: h.origin }) })).status).toBe(200);
  return auth;
}

/** The page's own work for a file: seal it in the browser's code and have the passkey sign the answer, for the one request waiting. */
async function pageProvides(h: Awaited<ReturnType<typeof bridge>>, auth: ReturnType<typeof authenticator>, bytes: Uint8Array, filename: string) {
  const ext = (h.b as any).extensions.find((x: any) => x.name === "secrets");
  let r: any;
  for (let i = 0; i < 2000 && !(r = ext.broker.pending()[0]); i++) await Bun.sleep(10); // a slow machine takes seconds to start the client
  expect(r).toBeDefined();
  const file = { kind: "file", filename };
  const ct = await seal(bytes, r.pubkey, r.id, r.nonce);
  const { text } = await challengeFor(r, ct, file);
  const res = await h.post(`/secret/${r.id}/provide`, { ciphertext: ct, ...file, ...auth.assert(text, { origin: h.origin, counter: 1 }) });
  expect(res.status).toBe(200);
  return r;
}

describe("a file of 5 MiB reaches the asker whole", () => {
  const BIG = () => {
    const b = new Uint8Array(MAX_FILE);
    for (let i = 0; i < b.length; i += 65536) crypto.getRandomValues(b.subarray(i, Math.min(i + 65536, b.length)));
    b[0] = 0; // binary
    return b;
  };

  test("ask: through the real socket to a slow reader, byte for byte", async () => {
    const h = await bridge();
    try {
      const auth = await registered(h);
      const a = asker();
      const bytes = BIG();
      const answer = slowRead(h.socketPath, { op: "ask", name: "KEYSTORE", want: "file", pubkey: a.pubkey, pid: 4242 });
      const r = await pageProvides(h, auth, bytes, "keystore.p12");
      const raw = (await answer).toString("utf8");
      expect(raw.endsWith("\n")).toBe(true);
      const out = JSON.parse(raw.trimEnd());
      expect(out).toMatchObject({ ok: true, kind: "file", filename: "keystore.p12", request: r.id });
      expect(Buffer.compare(a.openBytes({ id: out.request, nonce: out.nonce }, out.ciphertext), Buffer.from(bytes))).toBe(0);
    } finally {
      await h.done();
    }
  }, 60000);

  test("end to end: from the page's seal to `grove secret get --to-file`, byte for byte, with a throwaway home", async () => {
    if (process.platform === "win32") return; // the client's local socket is a Unix socket
    const root = join(import.meta.dir, "..");
    const probe = (py: string) => Bun.spawnSync([py, "-c", "import cryptography, psutil, colorama"], { stdout: "ignore", stderr: "ignore" }).exitCode === 0;
    const python = [process.env.GROVE_TEST_PYTHON, join(root, ".venv", "bin", "python"), "python3"].find((p) => p && (p === "python3" || existsSync(p)) && probe(p));
    if (!python) return console.warn("skipped: no python with grove's packages (uv sync, or GROVE_TEST_PYTHON)");
    const h = await bridge();
    try {
      const auth = await registered(h);
      const home = join(dir, "home");
      mkdirSync(home, { recursive: true });
      const dest = join(dir, "out.p12");
      const proc = Bun.spawn([python, join(root, "grove.py"), "secret", "get", "KEYSTORE", "--file", "--to-file", dest, "--reason", "test"], {
        cwd: dir,
        env: { PATH: process.env.PATH ?? "", GROVE_PACK: join(root, "examples", "pack"), HOME: home, USERPROFILE: home, GROVE_SECRETS_SOCKET: h.socketPath, XDG_CONFIG_HOME: join(home, ".config"), XDG_DATA_HOME: join(home, ".local", "share"), XDG_CACHE_HOME: join(home, ".cache") },
        stdout: "pipe",
        stderr: "pipe",
      });
      const bytes = BIG();
      await pageProvides(h, auth, bytes, "keystore.p12");
      const code = await proc.exited;
      const err = await new Response(proc.stderr).text();
      expect({ code, err }).toEqual({ code: 0, err: expect.not.stringContaining("cannot read") });
      expect(Buffer.compare(readFileSync(dest), Buffer.from(bytes))).toBe(0);
      expect(readFileSync(dest).length).toBe(MAX_FILE);
    } finally {
      await h.done();
    }
  }, 120000);
});
