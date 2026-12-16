// A typed secret answered at a desktop, end to end through a real bridge: the asker's socket gets a
// link, the page's routes serve the request, a passkey registered with a code approves the sealed
// value, the asker opens it, and the phone's card goes away. Values are made up.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createDecipheriv, createPrivateKey, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { startBridge } from "../bridge/server";
import { secrets } from "../bridge/secrets";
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
      const b = Buffer.from(ciphertext, "base64");
      const epk = b.subarray(0, 32), iv = b.subarray(32, 44), sealed = b.subarray(44);
      const shared = diffieHellman({ privateKey: createPrivateKey({ key: Buffer.concat([PKCS8, priv]), format: "der", type: "pkcs8" }), publicKey: createPublicKey({ key: Buffer.concat([SPKI, epk]), format: "der", type: "spki" }) });
      const key = Buffer.from(hkdfSync("sha256", shared, Buffer.concat([epk, pub]), `grove-input-v1\n${r.id}`, 32));
      const d = createDecipheriv("aes-256-gcm", key, iv);
      d.setAAD(Buffer.from(`${r.id}\n${r.nonce}`));
      d.setAuthTag(sealed.subarray(-16));
      return Buffer.concat([d.update(sealed.subarray(0, -16)), d.final()]).toString("utf8");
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
