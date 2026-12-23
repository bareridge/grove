// The Taildrop inbox: receiving, naming, limits, the lock and its messages, all against a fake
// `tailscale` script and a temp folder. Nothing here touches a real Taildrop inbox.
//
// The fake behaves as tailscale 1.106 does, checked against a socket that doesn't exist:
//   `file get --wait --loop <dir>`  never exits, and prints "getting WaitingFiles: Failed to connect..." to STDOUT;
//   `file get --wait <dir>`         exits 1 with that text on STDERR;
//   a target that is not a folder   exits 1 at once, on stderr, with or without --loop.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, statSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { inbox } from "../bridge/inbox";
import { inboxConfigFromEnv, inboxName, Receiver, startOf, type InboxConfig } from "../bridge/inbox/receiver";

const posix = process.platform !== "win32";
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const until = async (what: string, ok: () => boolean | Promise<boolean>, ms = 5000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await ok()) return;
    await sleep(25);
  }
  throw new Error(`timed out waiting for: ${what}`);
};

let root: string;
let calls: string;
beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "gm-inbox-"));
  calls = join(root, "calls.log");
  mkdirSync(join(root, "drop"));
});
afterEach(() => {
  for (const r of live.splice(0)) r.stop();
  rmSync(root, { recursive: true, force: true });
});
const live: Receiver[] = [];

/** A `tailscale` by the rules above. The mode (a file) says what this run does: ok (default), slow, cut, down, denied, full. */
function fakeTailscale(file = "tailscale") {
  const path = join(root, file);
  const drop = join(root, "drop");
  writeFileSync(
    path,
    `#!/bin/sh
echo "$@" >> '${calls}'
loop=0; dir=
for a in "$@"; do [ "$a" = --loop ] && loop=1; dir="$a"; done
if [ ! -d "$dir" ]; then echo "$dir: not a directory" >&2; exit 1; fi
mode=ok; [ -f '${root}/mode' ] && mode=$(cat '${root}/mode')
waitdrop() { while ! ls '${drop}'/* >/dev/null 2>&1; do sleep 0.05; done; }
case "$mode" in
  down)
    msg="getting WaitingFiles: Failed to connect to local Tailscale daemon (not running?)"
    if [ $loop = 1 ]; then while :; do echo "$msg"; sleep 0.2; done; fi
    echo "$msg" >&2; exit 1 ;;
  denied) echo "Access denied: file get: operator" >&2; exit 1 ;;
  full) echo "write: no space left on device" >&2; exit 1 ;;
  cut) printf 'half' > "$dir/cut.bin"; sleep 30 ;;
  slow)
    waitdrop
    for f in '${drop}'/*; do n=$(basename "$f"); head -c 4 "$f" > "$dir/$n"; sleep 0.6; cat "$f" > "$dir/$n"; rm "$f"; done
    exit 0 ;;
  *) waitdrop; mv '${drop}'/* "$dir"/; exit 0 ;;
esac
`,
  );
  chmodSync(path, 0o755);
  return path;
}
const mode = (m: string) => writeFileSync(join(root, "mode"), m);
/** What the phone sends: a file appears in the fake's drop folder, whole. */
const drop = (name: string, data: string | Uint8Array = "hello\n", fmode = 0o644) => {
  writeFileSync(join(root, "drop", `.${name}`), data, { mode: fmode });
  renameSync(join(root, "drop", `.${name}`), join(root, "drop", name));
};

function config(over: Partial<InboxConfig> = {}): InboxConfig {
  return { dir: join(root, "inbox"), tailscale: over.tailscale ?? fakeTailscale(), maxFile: 1_000_000, maxTotal: 10_000_000, minFree: 0, days: 14, pollMs: 30, steadyMs: 150, retryMs: 3_600_000, ...over };
}

async function started(over: Partial<InboxConfig> = {}) {
  const rx = new Receiver(config(over));
  live.push(rx);
  const said: string[][] = [];
  rx.say = (...a) => said.push(a);
  await rx.start();
  return { rx, said };
}
const kept = (rx: Receiver, n: number) => until(`${n} file(s) kept`, async () => (await rx.list()).length >= n);
const callLines = () => (existsSync(calls) ? readFileSync(calls, "utf8").trim().split("\n") : []);

describe.skipIf(!posix)("receiving", () => {
  test("runs rounds of `tailscale file get --wait` into its own folder: never --loop", async () => {
    const { rx } = await started();
    await until("a call", () => callLines().length > 0);
    expect(callLines()[0]).toBe(`file get --wait --conflict=rename ${rx.incoming}`);
    expect(callLines().some((l) => l.includes("--loop"))).toBe(false);
    expect(rx.state).toBe("receiving");
  });

  test("a file is taken after a clean round, as 0600, the phone is told, and the next round starts", async () => {
    const { rx, said } = await started();
    drop("report.pdf", "%PDF-1.4 x", 0o755);
    await kept(rx, 1);
    const [f] = await rx.list();
    expect(f.name).toBe("report.pdf");
    expect(f.file).toMatch(/^\d{14}-[0-9a-f]{4}-report\.pdf$/);
    expect(f.type).toBe("application/pdf");
    expect(f.incomplete).toBeUndefined();
    expect(statSync(join(rx.cfg.dir, f.file)).mode & 0o777).toBe(0o600); // never executable
    expect(readdirSync(rx.incoming)).toEqual([]);
    expect(said).toEqual([["File received: report.pdf", "10 B", `inbox:${f.file}`]]);
    await until("the next round", () => callLines().length >= 2);
  });

  test("a file still being copied is not listed until the round ends", async () => {
    mode("slow");
    const { rx } = await started();
    drop("big.txt", "the whole file\n");
    await until("the partial copy", () => existsSync(join(rx.incoming, "big.txt")));
    expect(await rx.list()).toEqual([]); // cut short at 4 bytes right now: not offered
    await kept(rx, 1);
    const [f] = await rx.list();
    expect(readFileSync(join(rx.cfg.dir, f.file), "utf8")).toBe("the whole file\n");
    expect(f.incomplete).toBeUndefined();
  });

  test("names that clash get names of their own; nothing is replaced", async () => {
    const { rx } = await started();
    drop("a.txt", "one");
    await kept(rx, 1);
    drop("a.txt", "two");
    await kept(rx, 2);
    const files = await rx.list();
    expect(new Set(files.map((f) => f.file)).size).toBe(2);
    expect(files.map((f) => readFileSync(join(rx.cfg.dir, f.file), "utf8")).sort()).toEqual(["one", "two"]);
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

  test("a link or a folder in the incoming folder is deleted, never followed or kept", async () => {
    const outside = join(root, "outside.txt");
    writeFileSync(outside, "mine");
    mkdirSync(join(root, "inbox", ".incoming"), { recursive: true });
    symlinkSync(outside, join(root, "inbox", ".incoming", "link.txt"));
    mkdirSync(join(root, "inbox", ".incoming", "dir"));
    const { rx } = await started();
    await sleep(100);
    expect(readdirSync(rx.incoming)).toEqual([]);
    expect(await rx.list()).toEqual([]);
    expect(readFileSync(outside, "utf8")).toBe("mine");
  });

  test("a file over the limit, or one that would overfill the folder, is turned away and the phone told", async () => {
    const { rx, said } = await started({ maxFile: 100, maxTotal: 150 });
    drop("huge.bin", "x".repeat(101));
    await until("told", () => said.length >= 1);
    drop("a.txt", "x".repeat(90));
    await kept(rx, 1);
    drop("b.txt", "x".repeat(90));
    await until("told", () => said.length >= 3);
    expect((await rx.list()).map((f) => f.name)).toEqual(["a.txt"]);
    expect(said.map((s) => s[0])).toEqual(["File not kept: huge.bin", "File received: a.txt", "File not kept: b.txt"]);
    expect(readdirSync(rx.incoming)).toEqual([]);
  });
});

describe.skipIf(!posix)("a round that does not finish", () => {
  test("a file cut short by a stop is listed, marked incomplete, announced, and stays marked after a restart", async () => {
    mode("cut");
    const { rx, said } = await started();
    await until("the partial copy", () => existsSync(join(rx.incoming, "cut.bin")));
    expect(await rx.list()).toEqual([]); // while the round runs, nothing is offered
    rx.stop();
    await kept(rx, 1);
    const [f] = await rx.list();
    expect(f).toMatchObject({ name: "cut.bin", bytes: 4, incomplete: true });
    expect(said.map((s) => s[0])).toEqual(["File may be incomplete: cut.bin"]);
    const again = new Receiver(config());
    live.push(again);
    mode("ok");
    await again.start();
    expect((await again.list())[0].incomplete).toBe(true); // the mark is kept on disk
    expect(await again.remove(f.file)).toBe(true); // the user decides
    expect(await again.list()).toEqual([]);
  });

  test("a low disk in the middle of a copy stops the round, and what is cut is shown, not dropped", async () => {
    mode("cut");
    const { rx } = await started();
    await until("the partial copy", () => existsSync(join(rx.incoming, "cut.bin")));
    rx.cfg.minFree = 2 ** 60;
    await until("low-disk", () => rx.state === "low-disk");
    await kept(rx, 1);
    expect((await rx.list())[0]).toMatchObject({ name: "cut.bin", incomplete: true });
  });

  test("what an earlier run left in the incoming folder is shown as possibly incomplete, not dropped", async () => {
    mkdirSync(join(root, "inbox", ".incoming"), { recursive: true });
    writeFileSync(join(root, "inbox", ".incoming", "left.bin"), "who knows");
    const { rx, said } = await started();
    await kept(rx, 1);
    expect((await rx.list())[0]).toMatchObject({ name: "left.bin", incomplete: true });
    expect(said[0][0]).toBe("File may be incomplete: left.bin");
  });

  test("a low disk at the start pauses receiving without running tailscale", async () => {
    const { rx } = await started({ minFree: 2 ** 60 });
    expect(rx.state).toBe("low-disk");
    expect(existsSync(calls)).toBe(false);
  });
});

describe.skipIf(!posix)("a mark that can't be saved", () => {
  const leftover = (name = "left.bin") => {
    mkdirSync(join(root, "inbox", ".incoming"), { recursive: true });
    writeFileSync(join(root, "inbox", ".incoming", name), "who knows");
  };

  test("the file stays in .incoming, unlisted, and the state says so; it is never linked in unmarked", async () => {
    leftover();
    mkdirSync(join(root, "inbox", `.incomplete.json.${process.pid}`)); // writing the mark fails
    const { rx, said } = await started();
    expect(rx.state).toBe("error");
    expect(await rx.list()).toEqual([]);
    expect(readdirSync(rx.incoming)).toEqual(["left.bin"]);
    expect(readdirSync(rx.cfg.dir).filter((f) => !f.startsWith("."))).toEqual([]); // no unmarked copy
    expect(said).toEqual([]);
  });

  test("a full disk or quota while saving it is low-disk", async () => {
    leftover();
    const rx = new Receiver(config());
    live.push(rx);
    (rx as any).mark = async () => {
      throw Object.assign(new Error("no space"), { code: "ENOSPC" });
    };
    await rx.start();
    expect(rx.state).toBe("low-disk");
    expect(await rx.list()).toEqual([]);
    expect(readdirSync(rx.incoming)).toEqual(["left.bin"]);
  });

  test("a round that starts with something already in .incoming takes everything as incomplete, even on exit 0", async () => {
    leftover();
    drop("new.txt", "whole");
    const rx = new Receiver(config());
    live.push(rx);
    (rx as any).stopped = false; // a round alone, as after a leftover that could not be linked
    await (rx as any).round();
    await kept(rx, 2);
    expect((await rx.list()).every((f) => f.incomplete)).toBe(true);
  });
});

describe.skipIf(!posix)("tailscale's errors reach the state", () => {
  test.each([
    ["down", "error", "isn't running"],
    ["denied", "error", "operator"],
    ["full", "low-disk", "disk"],
  ])("%s", async (m, state, text) => {
    mode(m);
    const { rx } = await started({ dir: join(root, `inbox-${m}`) });
    await until("the state", () => rx.state === state);
    expect(rx.reason.toLowerCase()).toContain(text);
    expect(callLines().some((l) => l.includes("--loop"))).toBe(false); // with --loop the error would only be on stdout, for ever
  });

  test("the fake is faithful: --loop prints to stdout and never exits, a plain round exits 1 on stderr, a bad target exits 1 at once", async () => {
    mode("down");
    const ts = fakeTailscale();
    const plain = Bun.spawn([ts, "file", "get", "--wait", root], { stdout: "pipe", stderr: "pipe" });
    expect(await plain.exited).toBe(1);
    expect(await new Response(plain.stderr as ReadableStream).text()).toContain("Failed to connect");
    expect(await new Response(plain.stdout as ReadableStream).text()).toBe("");
    const notDir = Bun.spawn([ts, "file", "get", "--wait", "--loop", join(root, "nothing")], { stdout: "pipe", stderr: "pipe" });
    expect(await notDir.exited).toBe(1);
    expect(await new Response(notDir.stderr as ReadableStream).text()).toContain("not a directory");
    const loop = Bun.spawn([ts, "file", "get", "--wait", "--loop", root], { stdout: "pipe", stderr: "pipe" });
    await sleep(500);
    expect(loop.exitCode).toBeNull();
    loop.kill();
    const out = await new Response(loop.stdout as ReadableStream).text();
    expect(out).toContain("Failed to connect");
    expect(await new Response(loop.stderr as ReadableStream).text()).toBe("");
  });

  test("with no tailscale command, it says so", async () => {
    const { rx } = await started({ tailscale: join(root, "nope") });
    await until("error", () => rx.state === "error");
    expect(rx.reason).toContain("no `tailscale` command");
  });

  test("an error stays until a round has run a moment: no flipping at each retry", async () => {
    mode("down");
    const { rx } = await started();
    await until("error", () => rx.state === "error");
    const seen: string[] = [];
    rx.onChange = () => seen.push(rx.state);
    await (rx as any).begin();
    await sleep(100);
    expect(rx.state).toBe("error");
    expect(seen).not.toContain("receiving");
    mode("ok");
    await (rx as any).begin();
    await until("steady", () => rx.state === "receiving"); // after steadyMs of a running round
  });

  test("a healthy round makes the next failure wait the short time again", async () => {
    mode("down");
    const { rx } = await started();
    await until("error", () => rx.state === "error");
    expect((rx as any).backoff).toBe(10_000); // doubled after the failure
    mode("ok");
    await (rx as any).begin();
    drop("a.txt");
    await kept(rx, 1);
    await until("reset", () => (rx as any).backoff === 5000);
  });
});

describe.skipIf(!posix)("nothing keeps the bridge from starting", () => {
  test("an inbox folder that can't be made is the state, not an error thrown", async () => {
    writeFileSync(join(root, "inbox"), "a file where the folder should be");
    const rx = new Receiver(config());
    live.push(rx);
    await rx.start(); // resolves
    expect(rx.state).toBe("error");
    expect(rx.reason).toContain("can't start");
  });

  test("an empty or cut-short .lock is a stale lock, old or just written", async () => {
    mkdirSync(join(root, "inbox"), { recursive: true });
    const lock = join(root, "inbox", ".lock");
    writeFileSync(lock, "");
    const old = new Date(Date.now() - 3600_000);
    utimesSync(lock, old, old);
    const a = await started();
    expect(a.rx.state).toBe("receiving");
    a.rx.stop();
    await sleep(100);
    writeFileSync(lock, '{"pid":12'); // cut short, just now
    const b = await started();
    expect(b.rx.state).toBe("receiving");
  });

  test("the extension's start resolves even when the inbox can't", async () => {
    writeFileSync(join(root, "inbox"), "x");
    const ext = inbox(config())({ name: "box", log: () => {}, groves: {} } as any);
    await ext.start!();
    ext.stop!();
  });
});

describe.skipIf(!posix)("one bridge receives", () => {
  test("a second bridge on the machine does not; a dead one's lock, or a reused pid's, is taken over", async () => {
    const first = await started();
    const second = new Receiver(config());
    live.push(second);
    await second.start();
    expect(second.state).toBe("other-bridge");
    await until("one tailscale call", () => callLines().length === 1);
    second.stop();
    first.rx.stop(); // lets go of the lock
    await sleep(100);
    expect(existsSync(join(root, "inbox", ".lock"))).toBe(false);
    const lock = join(root, "inbox", ".lock");
    writeFileSync(lock, JSON.stringify({ pid: 2 ** 22 + 12345, at: 0 })); // a process that is gone
    const third = await started();
    expect(third.rx.state).toBe("receiving");
    third.rx.stop();
    await sleep(100);
    if (await startOf(process.pid)) {
      // this very pid is alive, but it did not start when the lock says: a pid reused after a reboot
      writeFileSync(lock, JSON.stringify({ pid: process.pid, start: "1", token: "other", at: 0 }));
      const fourth = await started();
      expect(fourth.rx.state).toBe("receiving");
      fourth.rx.stop();
      await sleep(100);
      // ... and with the start time it really has, it is the holder
      writeFileSync(lock, JSON.stringify({ pid: process.pid, start: await startOf(process.pid), token: "other", at: 0 }));
      const fifth = new Receiver(config());
      live.push(fifth);
      await fifth.start();
      expect(fifth.state).toBe("other-bridge");
    }
  });
});

describe.skipIf(!posix)("keeping and settings", () => {
  test("old files are deleted while it is on; turning it off deletes nothing", async () => {
    const { rx } = await started({ days: 1 });
    drop("old.txt");
    await kept(rx, 1);
    const [f] = await rx.list();
    rx.stop();
    expect((await rx.list()).length).toBe(1); // off: still there
    const old = new Date(Date.now() - 3 * 86_400_000);
    utimesSync(join(rx.cfg.dir, f.file), old, old);
    await rx.cleanup();
    expect(await rx.list()).toEqual([]);
  });

  test("settings: defaults, and bad numbers fall back", () => {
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
    const ext = inbox({ ...config(), notify: (n) => told.push(n) })(host(wt));
    await ext.start!();
    const c = conn();
    await ext.messages["inbox.watch"](c, { t: "inbox.watch", id: 1 });
    expect(c.sent[0]).toMatchObject({ t: "inbox", id: 1, state: "receiving", files: [], bytes: 0 });
    drop("notes.txt", "from the phone\n");
    drop("tool.bin", new Uint8Array([0x7f, 0x45, 0x4c, 0x46, 0, 1, 2]));
    await until("both listed", () => c.sent.some((m: any) => m.files?.length === 2));
    const update = c.sent.find((m: any) => m.files?.length === 2);
    expect(update.id).toBeUndefined(); // an update, not an answer
    expect(told.map((n) => n.title).sort()).toEqual(["File received: notes.txt", "File received: tool.bin"]);
    expect(told[0]).toMatchObject({ kind: "agent", machine: "box" });
    expect(existsSync(join(wt, ".grove"))).toBe(false); // nothing reached the worktree on its own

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

  test("assign and remove refuse names that are not inbox files", async () => {
    const wt = join(root, "wt");
    mkdirSync(wt);
    const ext = inbox({ ...config(), notify: () => {} })(host(wt));
    const c = conn();
    for (const file of ["../../etc/passwd", "a/b", ".lock", ".incomplete.json", "nope.txt", 5]) {
      await ext.messages["inbox.assign"](c, { t: "inbox.assign", id: 1, file, repo: "demo", folder: "x" });
      await ext.messages["inbox.remove"](c, { t: "inbox.remove", id: 2, file });
    }
    const errors = c.sent.filter((m: any) => m.t === "error");
    expect(errors.every((m: any) => m.message === "No such file in the inbox.")).toBe(true);
    expect(errors.length).toBe(11); // every one but removing a well-formed name that is already gone, which is ok
  });
});
