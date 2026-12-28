// The feedback extension: what a client may name, how grove is asked, and one request filed once.
// grove is a stand-in here (tests/test_feedback.py covers `grove feedback` itself); nothing reaches GitHub.
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { realpath } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { feedback, feedbackConfigFromEnv, intoWsl, uploaded } from "../bridge/feedback";
import { startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const POSIX = process.platform !== "win32";

describe("feedback", () => {
  let root: string;
  let uploads: string;
  let picture: string;
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let ws: WebSocket;
  const got: any[] = [];
  const calls: string[][] = [];
  let answer: (args: string[]) => Promise<string>;
  const doc = (body: object) => JSON.stringify({ version: 1, ...body });
  const filed = { ok: true, target: "grove", repo: "bareridge/grove", url: "https://github.com/bareridge/grove/issues/1", pictures: 0 };

  const ask = async (m: Record<string, unknown>) => {
    ws.send(JSON.stringify(m));
    for (let i = 0; i < 300; i++) {
      const at = got.findIndex((x) => x.id === m.id);
      if (at >= 0) return got.splice(at, 1)[0];
      await Bun.sleep(10);
    }
    throw new Error("no answer");
  };
  const report = (id: number, extra: Record<string, unknown> = {}) => ({ t: "feedback.send", id, request: `request-${id}`, target: "grove", text: "It broke", ...extra });

  beforeAll(async () => {
    root = await realpath(mkdtempSync(join(tmpdir(), "gm-feedback-")));
    uploads = join(root, "uploads");
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      uploadDir: uploads,
      runGrove: async (args) => (args[0] === "feedback" ? (calls.push(args), answer(args)) : JSON.stringify(GROVE_DOC)),
      extensions: [feedback()],
    });
    await bridge.ready;
    const up = await fetch(`http://127.0.0.1:${bridge.server.port}/upload`, { method: "POST", headers: { "x-filename": "screen.png" }, body: "png bytes" });
    picture = ((await up.json()) as any).path;
    ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
    ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
    await new Promise((r) => (ws.onopen = r));
  });
  afterAll(() => {
    ws.close();
    bridge.stop();
    fake.close();
    rmSync(root, { recursive: true, force: true });
  });

  test("is on unless GM_FEEDBACK is off", () => {
    expect(feedbackConfigFromEnv({}).enabled).toBe(true);
    expect(feedbackConfigFromEnv({ GM_FEEDBACK: "off" }).enabled).toBe(false);
  });

  test("check relays what grove says", async () => {
    answer = async () => doc({ ok: true, ready: true, attach: true, login: "octo-dev", repos: [], footer: "f", limits: {} });
    const m = await ask({ t: "feedback.check", id: 1 });
    expect(m).toEqual({ t: "feedback.status", id: 1, grove: expect.any(String), ready: true, attach: true, login: "octo-dev", repos: [], footer: "f", limits: {} });
    expect(calls.at(-1)).toEqual(["feedback", "--check", "--json"]);
  });

  test("an older grove is said", async () => {
    answer = async () => {
      throw new Error("Command failed: grove feedback\ngrove: error: argument command: invalid choice: 'feedback'");
    };
    expect(await ask({ t: "feedback.check", id: 2 })).toMatchObject({ ready: false, attach: false, reason: "old-grove" });
  });

  test("a report reaches grove with the uploaded picture, the text last", async () => {
    answer = async () => doc(filed);
    const m = await ask(report(3, { target: "app", kind: "bug", title: "-t", text: "--yes and more", pictures: [picture] }));
    expect(m).toEqual({ t: "feedback.sent", id: 3, request: "request-3", ...filed });
    expect(calls.at(-1)).toEqual(["feedback", "--yes", "--json", "--request=request-3", "--app", "--bug", "--title=-t", `--screenshot=${await realpath(picture)}`, "--", "--yes and more"]);
  });

  test("grove's refusal, with a failing exit, is relayed as it says it", async () => {
    const refusal = { ok: false, reason: "gh-too-old", message: "too old" };
    answer = async () => {
      throw Object.assign(new Error("exit 1"), { stdout: doc(refusal), stderr: "too old" });
    };
    expect(await ask(report(4))).toEqual({ t: "feedback.sent", id: 4, request: "request-4", ...refusal });
  });

  test("a slow check says nothing was sent; a slow send may have filed it, whatever its text says", async () => {
    answer = async () => {
      throw Object.assign(new Error("Command failed: grove feedback -- unrecognized arguments"), { killed: true, signal: "SIGTERM" });
    };
    const check = await ask({ t: "feedback.check", id: 20 });
    expect(check).toMatchObject({ ready: false, reason: "failed" });
    expect(check.message).toContain("Nothing was sent");
    expect(await ask(report(21, { text: "unrecognized arguments" }))).toMatchObject({ ok: false, reason: "unknown" });
  });

  test("the same request while it runs files once", async () => {
    let done!: (s: string) => void;
    answer = () => new Promise((r) => (done = r));
    const before = calls.length;
    const first = ask(report(5));
    const second = ask({ ...report(5), id: 6 });
    await Bun.sleep(100);
    done(doc(filed));
    expect((await first).duplicate).toBeUndefined();
    expect(await second).toMatchObject({ ok: true, duplicate: true, url: filed.url });
    expect(calls.length).toBe(before + 1);
  });

  test("refuses a picture that wasn't uploaded here, another target and a bad request id", async () => {
    answer = async () => doc(filed);
    const outside = join(root, "outside.png");
    writeFileSync(outside, "x");
    const before = calls.length;
    let id = 10;
    for (const extra of [{ pictures: [outside] }, { pictures: [join(uploads, "..", "outside.png")] }, { pictures: "x" }, { target: "someone/else" }, { text: " " }, { request: "../x" }]) {
      expect(await ask(report(id++, extra))).toMatchObject({ t: "feedback.sent", ok: false, reason: "bad-input" });
    }
    expect(calls.length).toBe(before);
    if (POSIX) {
      const link = join(uploads, "link.png");
      symlinkSync(outside, link);
      expect(await uploaded(uploads, link)).toBeNull();
    }
  });
});

/** wsl.exe stood in for: what it was run with, what it was fed, and how it ends. */
function fakeWsl(code: number, out: string) {
  const runs: { args: string[]; fed: Buffer[] }[] = [];
  const run = ((_cmd: string, args: string[]) => {
    const child = Object.assign(new EventEmitter(), { stdin: new PassThrough(), stdout: new PassThrough() });
    const fed: Buffer[] = [];
    child.stdin.on("data", (d) => fed.push(d));
    child.stdin.on("end", () => {
      child.stdout.end(out);
      child.stdout.on("end", () => child.emit("close", code));
    });
    runs.push({ args, fed });
    return child;
  }) as any;
  return { runs, run };
}

describe("feedback: a picture into WSL", () => {
  test("the bytes are piped into a folder of their own, which remove() deletes", async () => {
    const { runs, run } = fakeWsl(0, "/tmp/tmp.abc/picture\n");
    const copy = await intoWsl("Ubuntu", new TextEncoder().encode("png bytes"), run);
    expect(copy.path).toBe("/tmp/tmp.abc/picture");
    expect(runs[0]!.args.slice(0, 5)).toEqual(["-d", "Ubuntu", "-e", "sh", "-c"]);
    expect(String(Buffer.concat(runs[0]!.fed))).toBe("png bytes");
    copy.remove();
    expect(runs[1]!.args.slice(-2)).toEqual(["sh", "/tmp/tmp.abc"]);
  });

  test("a copy that fails is an error", async () => {
    for (const [code, out] of [[1, "/tmp/tmp.abc/picture"], [0, ""]] as const) {
      await expect(intoWsl("", new Uint8Array(1), fakeWsl(code, out).run)).rejects.toThrow("WSL");
    }
  });
});
