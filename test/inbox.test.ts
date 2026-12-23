// The Taildrop inbox: receiving, naming, limits, the lock and its messages, all against a fake
// `tailscale` script and a temp folder. Nothing here touches a real Taildrop inbox.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { inbox } from "../bridge/inbox";
import { inboxConfigFromEnv, inboxName, Receiver, type InboxConfig } from "../bridge/inbox/receiver";

const posix = process.platform !== "win32";
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

let root: string;
let calls: string;
beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "gm-inbox-"));
  calls = join(root, "calls.log");
});
afterEach(() => rmSync(root, { recursive: true, force: true }));

/** A `tailscale` that records its arguments and then runs `body` (default: waits, as `file get --loop` does). */
function fakeTailscale(body = "exec sleep 30", file = "tailscale") {
  const path = join(root, file);
  writeFileSync(path, `#!/bin/sh\necho "$@" >> '${calls}'\n${body}\n`);
  chmodSync(path, 0o755);
  return path;
}

function config(over: Partial<InboxConfig> = {}): InboxConfig {
  return { dir: join(root, "inbox"), tailscale: over.tailscale ?? fakeTailscale(), maxFile: 1_000_000, maxTotal: 10_000_000, minFree: 0, days: 14, pollMs: 3_600_000, settleMs: 0, retryMs: 3_600_000, ...over };
}

/** A receiver that has started (its fake tailscale running), polling only when the test asks. */
async function started(over: Partial<InboxConfig> = {}) {
  const rx = new Receiver(config(over));
  const said: string[][] = [];
  rx.say = (...a) => said.push(a);
  await rx.start();
  return { rx, said };
}

/** What `tailscale file get` does: puts a file in the incoming folder. */
const arrive = (rx: Receiver, name: string, data: string | Uint8Array = "hello\n", mode = 0o644) => {
  mkdirSync(rx.incoming, { recursive: true });
  writeFileSync(join(rx.incoming, name), data, { mode });
};
/** Two looks: the first sees a file, the second sees it unchanged and takes it. */
const settle = async (rx: Receiver) => {
  await rx.scan();
  await rx.scan();
};

describe.skipIf(!posix)("receiving", () => {
  test("starts `tailscale file get --wait --loop` into its own folder, and nothing else", async () => {
    const { rx } = await started();
    await sleep(100);
    expect(readFileSync(calls, "utf8").trim().split("\n")).toEqual([`file get --wait --loop --conflict=rename ${rx.incoming}`]);
    expect(rx.state).toBe("receiving");
    rx.stop();
  });

  test("a file is taken once it is unchanged, as 0600, and the phone is told", async () => {
    const { rx, said } = await started();
    arrive(rx, "report.pdf", "%PDF-1.4 x", 0o755);
    await rx.scan();
    expect(await rx.list()).toEqual([]); // seen once: it may still be growing
    await rx.scan();
    const [f] = await rx.list();
    expect(f.name).toBe("report.pdf");
    expect(f.file).toMatch(/^\d{14}-[0-9a-f]{4}-report\.pdf$/);
    expect(f.type).toBe("application/pdf");
    expect(statSync(join(rx.cfg.dir, f.file)).mode & 0o777).toBe(0o600); // never executable
    expect(readdirSync(rx.incoming)).toEqual([]);
    expect(said).toEqual([["File received: report.pdf", "10 B", `inbox:${f.file}`]]);
    rx.stop();
  });

  test("a file still arriving is not taken until it stops changing", async () => {
    const { rx } = await started({ settleMs: 5000 });
    arrive(rx, "big.bin", "part");
    await rx.scan();
    await rx.scan();
    expect(await rx.list()).toEqual([]); // changed less than settleMs ago
    const old = new Date(Date.now() - 60_000);
    utimesSync(join(rx.incoming, "big.bin"), old, old);
    await rx.scan(); // its mtime changed: seen again
    await rx.scan();
    expect((await rx.list()).length).toBe(1);
    rx.stop();
  });

  test("names that clash get names of their own; nothing is replaced", async () => {
    const { rx } = await started();
    arrive(rx, "a.txt", "one");
    await settle(rx);
    arrive(rx, "a.txt", "two");
    await settle(rx);
    const files = await rx.list();
    expect(files.length).toBe(2);
    expect(new Set(files.map((f) => f.file)).size).toBe(2);
    expect(files.map((f) => readFileSync(join(rx.cfg.dir, f.file), "utf8")).sort()).toEqual(["one", "two"]);
    rx.stop();
  });

  test("a name that tries to leave the folder, or is dotted, is made safe", () => {
    for (const raw of ["../../etc/passwd", "..\\..\\x", ".bashrc", "..", "", "a/b/c.txt", "ñ\u0000x", "x".repeat(300)]) {
      const n = inboxName(raw);
      expect(n).toMatch(/^\d{14}-[0-9a-f]{4}-[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}$/);
      expect(n).not.toContain("/");
      expect(n).not.toContain("..");
    }
    expect(inboxName("../../etc/passwd")).toMatch(/-passwd$/);
    expect(inboxName("")).toMatch(/-file$/);
  });

  test("a link, a folder or a device in the incoming folder is deleted, not followed or kept", async () => {
    const { rx } = await started();
    const outside = join(root, "outside.txt");
    writeFileSync(outside, "mine");
    mkdirSync(rx.incoming, { recursive: true });
    symlinkSync(outside, join(rx.incoming, "link.txt"));
    mkdirSync(join(rx.incoming, "dir"));
    await settle(rx);
    expect(readdirSync(rx.incoming)).toEqual([]);
    expect(await rx.list()).toEqual([]);
    expect(readFileSync(outside, "utf8")).toBe("mine");
    rx.stop();
  });

  test("a file over the limit, or one that would overfill the folder, is turned away and the phone told", async () => {
    const { rx, said } = await started({ maxFile: 100, maxTotal: 150 });
    arrive(rx, "huge.bin", "x".repeat(101));
    await settle(rx);
    arrive(rx, "a.txt", "x".repeat(90));
    await settle(rx);
    arrive(rx, "b.txt", "x".repeat(90));
    await settle(rx);
    expect((await rx.list()).map((f) => f.name)).toEqual(["a.txt"]);
    expect(said.map((s) => s[0])).toEqual(["File not kept: huge.bin", "File received: a.txt", "File not kept: b.txt"]);
    expect(readdirSync(rx.incoming)).toEqual([]);
    rx.stop();
  });

  test("what an earlier run left half-copied is set aside, never listed", async () => {
    const dir = join(root, "inbox");
    mkdirSync(join(dir, ".incoming"), { recursive: true });
    writeFileSync(join(dir, ".incoming", "cut.bin"), "half");
    const { rx } = await started();
    await settle(rx);
    expect(await rx.list()).toEqual([]);
    expect(readdirSync(join(dir, ".unverified")).some((n) => n.endsWith("cut.bin"))).toBe(true);
    rx.stop();
  });

  test("a low disk pauses receiving without running tailscale", async () => {
    const { rx } = await started({ minFree: 2 ** 60 });
    expect(rx.state).toBe("low-disk");
    expect(existsSync(calls)).toBe(false);
    rx.stop();
  });

  test("a failing tailscale is said plainly, and tried again later", async () => {
    const ts = fakeTailscale('echo "Access denied: checking target" >&2; exit 1', "ts-denied");
    const { rx } = await started({ tailscale: ts });
    await sleep(300);
    expect(rx.state).toBe("error");
    expect(rx.reason).toContain("operator");
    rx.stop();
    const full = fakeTailscale('echo "write: no space left on device" >&2; exit 1', "ts-full");
    const b = await started({ tailscale: full, dir: join(root, "inbox2") });
    await sleep(300);
    expect(b.rx.state).toBe("low-disk");
    b.rx.stop();
  });

  test("with no tailscale command, it says so", async () => {
    const { rx } = await started({ tailscale: join(root, "nope") });
    expect(rx.state).toBe("error");
    expect(rx.reason).toContain("no `tailscale` command");
    rx.stop();
  });

  test("two bridges on one machine: the second does not receive; a dead one's lock is taken over", async () => {
    const first = await started();
    const second = new Receiver(config());
    await second.start();
    expect(second.state).toBe("other-bridge");
    await sleep(150);
    expect(readFileSync(calls, "utf8").trim().split("\n").length).toBe(1); // tailscale ran once
    second.stop();
    first.rx.stop(); // lets go of the lock
    await sleep(100);
    expect(existsSync(join(root, "inbox", ".lock"))).toBe(false);
    const dir = join(root, "inbox");
    writeFileSync(join(dir, ".lock"), JSON.stringify({ pid: 2 ** 22 + 12345, at: 0 })); // a process that is gone
    const third = new Receiver(config());
    await third.start();
    expect(third.state).toBe("receiving");
    third.stop();
  });

  test("old files are deleted while it is on; turning it off deletes nothing", async () => {
    const { rx } = await started({ days: 1 });
    arrive(rx, "old.txt");
    await settle(rx);
    const [f] = await rx.list();
    rx.stop();
    expect((await rx.list()).length).toBe(1); // off: still there
    const old = new Date(Date.now() - 3 * 86_400_000);
    utimesSync(join(rx.cfg.dir, f.file), old, old);
    await rx.cleanup();
    expect(await rx.list()).toEqual([]);
  });

  test("settings: off by default values, and bad numbers fall back", () => {
    const c = inboxConfigFromEnv({ HOME: "/h", GM_INBOX_MAX_FILE_MB: "abc", GM_INBOX_DAYS: "0" });
    expect(c.dir).toBe("/h/.grove/inbox");
    expect(c.maxFile).toBe(100 * 1024 * 1024);
    expect(c.days).toBe(1);
  });
});

describe.skipIf(!posix)("messages", () => {
  const host = (wt: string) =>
    ({ name: "box", log: () => {}, groves: { worktree: async (m: any) => (m.repo === "demo" ? { path: wt, repo: "demo", folder: "quick-Thing", spec: { id: "local", wsl: null } } : "That worktree isn't on the board.") } }) as any;
  const conn = () => {
    const sent: any[] = [];
    return { sent, user: "local", origin: "", data: {}, send: (m: unknown) => sent.push(m) } as any;
  };

  test("watch lists the folder; assign copies one file as an attachment, only when asked; remove deletes", async () => {
    const wt = join(root, "wt");
    mkdirSync(wt);
    const told: any[] = [];
    const ext = inbox({ ...config({ pollMs: 30 }), notify: (n) => told.push(n) })(host(wt));
    await ext.start!();
    const c = conn();
    await ext.messages["inbox.watch"](c, { t: "inbox.watch", id: 1 });
    expect(c.sent[0]).toMatchObject({ t: "inbox", id: 1, state: "receiving", files: [], bytes: 0 });
    writeFileSync(join(root, "inbox", ".incoming", "notes.txt"), "from the phone\n");
    writeFileSync(join(root, "inbox", ".incoming", "tool.bin"), new Uint8Array([0x7f, 0x45, 0x4c, 0x46, 0, 1, 2]));
    for (let i = 0; i < 100 && c.sent.filter((m: any) => m.files?.length === 2).length === 0; i++) await sleep(30);
    const update = c.sent.find((m: any) => m.files?.length === 2);
    expect(update).toBeTruthy();
    expect(update.id).toBeUndefined(); // an update, not an answer
    expect(told.map((n) => n.title).sort()).toEqual(["File received: notes.txt", "File received: tool.bin"]);
    expect(told[0]).toMatchObject({ kind: "agent", machine: "box" });
    // nothing reached the worktree on its own
    expect(existsSync(join(wt, ".grove"))).toBe(false);

    const notes = update.files.find((f: any) => f.name === "notes.txt");
    const bin = update.files.find((f: any) => f.name === "tool.bin");
    expect(bin.type).toBe("application/octet-stream");
    await ext.messages["inbox.assign"](c, { t: "inbox.assign", id: 2, file: notes.file, repo: "demo", folder: "quick-Thing" });
    const done = c.sent.find((m: any) => m.t === "inbox.assigned");
    expect(done).toMatchObject({ id: 2, file: notes.file, grove: "local", repo: "demo", folder: "quick-Thing", type: "text/plain" });
    expect(readFileSync(done.path, "utf8")).toBe("from the phone\n");
    // the inbox keeps its own copy; a binary is refused as an attachment, and stays
    await ext.messages["inbox.assign"](c, { t: "inbox.assign", id: 3, file: bin.file, repo: "demo", folder: "quick-Thing" });
    expect(c.sent.at(-1)).toMatchObject({ t: "error", id: 3 });
    expect(existsSync(join(root, "inbox", bin.file))).toBe(true);
    await ext.messages["inbox.assign"](c, { t: "inbox.assign", id: 4, file: notes.file, repo: "other", folder: "x" });
    expect(c.sent.at(-1)).toMatchObject({ t: "error", id: 4, message: "That worktree isn't on the board." });

    await ext.messages["inbox.remove"](c, { t: "inbox.remove", id: 5, file: notes.file });
    expect(c.sent.at(-1)).toEqual({ t: "ok", id: 5 });
    expect(existsSync(join(root, "inbox", notes.file))).toBe(false);
    ext.close!(c);
    ext.stop!();
  });

  test("assign and remove refuse names that are not inbox files, and unknown worktrees", async () => {
    const wt = join(root, "wt");
    mkdirSync(wt);
    const ext = inbox({ ...config(), notify: () => {} })(host(wt));
    const c = conn();
    for (const file of ["../../etc/passwd", "a/b", ".lock", "nope.txt", 5]) {
      await ext.messages["inbox.assign"](c, { t: "inbox.assign", id: 1, file, repo: "demo", folder: "x" });
      await ext.messages["inbox.remove"](c, { t: "inbox.remove", id: 2, file });
    }
    const errors = c.sent.filter((m: any) => m.t === "error");
    expect(errors.every((m: any) => m.message === "No such file in the inbox.")).toBe(true);
    expect(errors.length).toBe(9); // every one but removing a well-formed name that is already gone, which is ok
  });
});
