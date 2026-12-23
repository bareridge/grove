// listenLines, the one-line-in, one-line-out Unix socket the secrets and notify sockets share: small answers are as they
// always were, and a big one (a 5 MiB file is a line of about 7 MB, GH-195) arrives whole at a slow reader, with the lines
// sent before it (a pending notice) first and the socket closed only after the last byte.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, rmSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { listenLines } from "../bridge/peer";

let dir: string;
let stop: (() => void) | undefined;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-lines-"))));
afterEach(() => (stop?.(), (stop = undefined), rmSync(dir, { recursive: true, force: true })));

const serve = (handle: Parameters<typeof listenLines>[0]["handle"], maxLine?: number) => {
  const path = join(dir, "s.sock");
  stop = listenLines({ path, handle, name: "t", maxLine }).stop;
  return path;
};

/** Writes `req`, reads everything until the server closes; `slow` reads a little at a time. */
const exchange = (path: string, req: string, slow = false) =>
  new Promise<{ text: string; closed: boolean }>((resolve, reject) => {
    const c = connect(path);
    const got: Buffer[] = [];
    c.on("connect", () => c.write(req));
    c.on("data", (d) => {
      got.push(d as Buffer);
      if (slow) (c.pause(), setTimeout(() => c.resume(), 1));
    });
    c.on("end", () => resolve({ text: Buffer.concat(got).toString("utf8"), closed: true }));
    c.on("error", reject);
  });

describe("listenLines", () => {
  test("a small answer is one line, then the socket closes", async () => {
    const path = serve(async (l) => ({ ok: true, echo: l }));
    expect(await exchange(path, '{"op":"x"}\n')).toEqual({ text: '{"ok":true,"echo":"{\\"op\\":\\"x\\"}"}\n', closed: true });
  });

  test("a failing handler answers its message; a line that is too long is refused", async () => {
    const path = serve(async () => Promise.reject(new Error("boom")), 64);
    expect((await exchange(path, '{"op":"x"}\n')).text).toBe('{"ok":false,"error":"boom"}\n');
    expect((await exchange(path, "x".repeat(200))).text).toBe('{"ok":false,"error":"That line is too long."}\n');
  });

  test("lines sent before the answer come first, in order, and a 7 MB answer arrives whole at a slow reader", async () => {
    const big = "A".repeat(7_000_000);
    const path = serve(async (_l, _cancel, notify) => {
      notify({ pending: true, id: "r1" });
      notify({ pending: true, id: "r2", pad: "B".repeat(300_000) }); // already past what the kernel takes at once
      return { ok: true, value: big };
    });
    const { text, closed } = await exchange(path, '{"op":"ask"}\n', true);
    expect(closed).toBe(true);
    const lines = text.split("\n");
    expect(lines.pop()).toBe("");
    expect(lines).toHaveLength(3);
    expect(JSON.parse(lines[0])).toEqual({ pending: true, id: "r1" });
    expect(JSON.parse(lines[1]).id).toBe("r2");
    expect(JSON.parse(lines[2]).value).toBe(big);
  }, 60000);

  test("an asker that goes away mid-answer is dropped without an error, and the next one is served", async () => {
    let n = 0;
    const path = serve(async () => ({ ok: true, value: "C".repeat(4_000_000), n: ++n }));
    await new Promise<void>((resolve) => {
      const c = connect(path);
      c.on("connect", () => c.write('{"op":"a"}\n'));
      c.once("data", () => (c.destroy(), resolve()));
    });
    expect(JSON.parse((await exchange(path, '{"op":"b"}\n')).text).n).toBe(2);
  }, 60000);
});
