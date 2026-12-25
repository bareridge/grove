// The loopback listener (bridge/peer.ts listenLoopback): what Python on Windows, with no Unix sockets, connects to.
// It runs everywhere (GM_LOOPBACK=on forces it off Windows); the Windows job checks the token file's ACL too.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { createHmac } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { listenLoopback, loopbackFile, loopbackWanted, restrictToUser } from "../bridge/peer";

const mac = (token: string, ...parts: string[]) => createHmac("sha256", token).update(parts.join("\n")).digest("hex");

/** One line in, the answer lines out, like a client. */
function line(port: number, text: string): Promise<any> {
  return new Promise((resolve, reject) => {
    let buf = "";
    const c = connect(port, "127.0.0.1", () => c.write(text + "\n"));
    c.on("data", (d) => {
      buf += d;
      if (buf.includes("\n")) resolve(JSON.parse(buf.split("\n")[0]));
    });
    c.on("error", reject);
    c.on("close", () => buf || reject(new Error("closed without an answer")));
  });
}

let root: string;
let file: string;
let seen: string[];
let l: { stop(): void };
let info: { port: number; token: string };
beforeAll(() => {
  root = mkdtempSync(join(tmpdir(), "gm-loop-"));
  file = loopbackFile(join(root, "notify", "notify.sock"));
  seen = [];
  l = listenLoopback({ file, name: "notify", handle: async (text) => (seen.push(text), { ok: true, echo: text }) });
  info = JSON.parse(readFileSync(file, "utf8"));
});
afterAll(() => {
  l.stop();
  rmSync(root, { recursive: true, force: true });
});

describe("the loopback listener", () => {
  test("it is on by default only on Windows; GM_LOOPBACK decides otherwise", () => {
    expect(loopbackWanted({}, "win32")).toBe(true);
    expect(loopbackWanted({}, "linux")).toBe(false);
    expect(loopbackWanted({ GM_LOOPBACK: "on" }, "linux")).toBe(true);
    expect(loopbackWanted({ GM_LOOPBACK: "off" }, "win32")).toBe(false);
  });

  test("its file names the port and a token, and nobody else can read it", () => {
    expect(file.endsWith("notify.sock.tcp")).toBe(true);
    expect(info.port).toBeGreaterThan(0);
    expect(info.token).toMatch(/^[0-9a-f]{64}$/);
    if (process.platform !== "win32") expect(statSync(file).mode & 0o077).toBe(0);
  });

  test("the bridge proves it knows the token before a client sends anything", async () => {
    const cn = "c0ffee00c0ffee00";
    const r = await line(info.port, JSON.stringify({ op: "hello", cn }));
    expect(r.ok).toBe(true);
    expect(r.proof).toBe(mac(info.token, "server", cn, r.sn));
    expect(JSON.stringify(r)).not.toContain(info.token);
    expect(seen).toEqual([]);
  });

  test("a request with the right proof goes through, once", async () => {
    const { sn } = await line(info.port, JSON.stringify({ op: "hello", cn: "aa00aa00aa00aa00" }));
    const req = JSON.stringify({ op: "notify", title: "t" });
    const framed = JSON.stringify({ sn, mac: mac(info.token, "client", sn, req), req });
    expect(await line(info.port, framed)).toEqual({ ok: true, echo: req });
    expect(await line(info.port, framed)).toMatchObject({ ok: false }); // a challenge is used once
    expect(seen).toEqual([req]);
  });

  test("a request without the token's proof, or with a made-up challenge, is refused and never handled", async () => {
    seen.length = 0;
    const req = JSON.stringify({ op: "notify", title: "t" });
    const { sn } = await line(info.port, JSON.stringify({ op: "hello", cn: "bb00bb00bb00bb00" }));
    expect(await line(info.port, JSON.stringify({ sn, mac: mac("wrong", "client", sn, req), req }))).toMatchObject({ ok: false });
    expect(await line(info.port, JSON.stringify({ sn: "nope", mac: "x", req }))).toMatchObject({ ok: false });
    expect(await line(info.port, req)).toMatchObject({ ok: false }); // a bare request, as the Unix socket takes
    expect(await line(info.port, "not json")).toMatchObject({ ok: false });
    expect(seen).toEqual([]);
  });

  test("a client that asks for signed replies gets every line signed, the pending notice too", async () => {
    const lines: any[] = [];
    const two = listenLoopback({
      file: loopbackFile(join(root, "signed", "s.sock")),
      name: "s",
      handle: async (text, _c, notify) => (notify({ pending: true, id: "r1" }), { ok: true, value: "answer:" + text }),
    });
    try {
      const i = JSON.parse(readFileSync(loopbackFile(join(root, "signed", "s.sock")), "utf8"));
      const { sn } = await line(i.port, JSON.stringify({ op: "hello", cn: "dd00dd00dd00dd00" }));
      const req = JSON.stringify({ op: "read" });
      const text: string = await new Promise((resolve) => {
        let buf = "";
        const c = connect(i.port, "127.0.0.1", () => c.write(JSON.stringify({ sn, mac: mac(i.token, "client", sn, req), req, sign: true }) + "\n"));
        c.on("data", (d) => (buf += d));
        c.on("end", () => resolve(buf));
      });
      for (const l of text.split("\n").filter(Boolean)) lines.push(JSON.parse(l));
      expect(lines.length).toBe(2);
      for (const l of lines) expect(l.mac).toBe(mac(i.token, "reply", sn, l.rep));
      expect(lines.map((l) => JSON.parse(l.rep))).toEqual([{ pending: true, id: "r1" }, { ok: true, value: "answer:" + req }]);
    } finally {
      two.stop();
    }
  });

  test("restrictToUser leaves a file the user can still read", () => {
    restrictToUser(file);
    expect(JSON.parse(readFileSync(file, "utf8")).port).toBe(info.port);
  });

  test("when the file cannot be locked down there is no listener and no file: never a weaker way in", async () => {
    const f = loopbackFile(join(root, "unlocked", "u.sock"));
    expect(() =>
      listenLoopback({
        file: f,
        name: "u",
        handle: async () => ({ ok: true }),
        lock: () => {
          throw new Error("icacls failed: made up");
        },
      }),
    ).toThrow("icacls failed");
    expect(() => readFileSync(f)).toThrow();
  });

  test("stopping removes the file", () => {
    const f = loopbackFile(join(root, "other", "x.sock"));
    const o = listenLoopback({ file: f, name: "x", handle: async () => ({ ok: true }) });
    o.stop();
    expect(() => readFileSync(f)).toThrow();
  });
});
