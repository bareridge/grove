// Attachments (bridge/attachments.ts, files.upload): a file from the phone saved in the agent's
// worktree, in .grove/attachments/, checked by size and by what its bytes are, and gone with
// the worktree. The worktrees here are made-up folders in a temp directory.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { spawn, spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { attachmentName, attachmentPath, MAX_ATTACHMENT, saveAttachment, sniff, wslWriteCommand, writeLocal, writeWsl } from "../bridge/attachments";
import { startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13]);
const b64 = (b: Uint8Array | string) => Buffer.from(b).toString("base64");
const tmp = (p: string) => mkdtempSync(join(tmpdir(), p));
const posixOnly = process.platform === "win32" ? test.skip : test;

describe("what may be attached", () => {
  test("images, PDFs and UTF-8 text, by their bytes", () => {
    expect(sniff(PNG)).toEqual({ type: "image/png", ext: ".png", image: true });
    expect(sniff(new Uint8Array([0xff, 0xd8, 0xff, 0xe0]))).toMatchObject({ type: "image/jpeg", image: true });
    expect(sniff(new TextEncoder().encode("GIF89a..."))).toMatchObject({ type: "image/gif" });
    expect(sniff(new TextEncoder().encode("RIFF\0\0\0\0WEBPVP8 "))).toMatchObject({ type: "image/webp" });
    expect(sniff(new TextEncoder().encode("%PDF-1.7\n"))).toEqual({ type: "application/pdf", ext: ".pdf", image: false });
    expect(sniff(new TextEncoder().encode("Error: boom\n  at x (é)\n"))).toEqual({ type: "text/plain", ext: "", image: false });
  });

  test("anything else is refused with a reason", () => {
    expect(sniff(new Uint8Array([0x7f, 0x45, 0x4c, 0x46, 2, 1, 1, 0]))).toContain("Only images");
    expect(sniff(new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0, 0]))).toContain("Only images");
    expect(sniff(new Uint8Array([0xc3, 0x28]))).toContain("Only images"); // not UTF-8
    expect(sniff(new TextEncoder().encode("text\0with a NUL"))).toContain("Only images");
    expect(sniff(new Uint8Array([0, 0, 0, 24, ...new TextEncoder().encode("ftypheic")]))).toContain("JPEG or PNG");
  });

  test("names: made safe, stamped, with the extension the bytes call for", () => {
    const at = new Date("2026-12-13T09:30:00Z");
    const png = { type: "image/png", ext: ".png", image: true };
    expect(attachmentName("../../shot one.jpg", png, at)).toMatch(/^20261213093000-[0-9a-f]{4}-shot_one\.png$/);
    expect(attachmentName("screen", png, at)).toMatch(/-screen\.png$/);
    expect(attachmentName("a.PNG", png, at)).toMatch(/-a\.PNG$/);
    expect(attachmentName("p.jpeg", { type: "image/jpeg", ext: ".jpg", image: true }, at)).toMatch(/-p\.jpeg$/);
    const text = { type: "text/plain", ext: "", image: false };
    expect(attachmentName("build.log", text, at)).toMatch(/-build\.log$/);
    expect(attachmentName("notes", text, at)).toMatch(/-notes\.txt$/);
  });

  test("size: empty, over the limit, not base64", async () => {
    const save = (data: unknown) => saveAttachment({ worktree: "/nowhere", wsl: false, write: async () => {}, name: "x", data });
    await expect(save("")).rejects.toThrow("No file was sent");
    await expect(save(undefined)).rejects.toThrow("No file was sent");
    await expect(save("A".repeat(Math.ceil(MAX_ATTACHMENT / 3) * 4 + 8))).rejects.toThrow("over 10 MB");
    await expect(save("not base64!")).rejects.toThrow("isn't base64");
    await expect(save(b64(new Uint8Array(MAX_ATTACHMENT + 1).fill(97)))).rejects.toThrow("over 10 MB");
  });
});

describe("saving into a worktree", () => {
  test("in .grove/attachments/, hidden from git by .grove/.gitignore, never overwritten", async () => {
    const wt = tmp("gb-wt-");
    const saved = await saveAttachment({ worktree: wt, wsl: false, write: writeLocal, name: "shot.png", data: b64(PNG) });
    expect(saved).toMatchObject({ bytes: PNG.length, type: "image/png", image: true });
    expect(saved.path).toBe(join(wt, ".grove", "attachments", saved.name));
    expect(saved.relative).toBe(`.grove/attachments/${saved.name}`);
    expect([...readFileSync(saved.path)]).toEqual([...PNG]);
    expect(readFileSync(join(wt, ".grove", ".gitignore"), "utf8")).toBe("*\n");
    // A .gitignore already there is left as it is.
    writeFileSync(join(wt, ".grove", ".gitignore"), "*\n# mine\n");
    await writeLocal(wt, "b.txt", new Uint8Array([104, 105]));
    expect(readFileSync(join(wt, ".grove", ".gitignore"), "utf8")).toBe("*\n# mine\n");
    await expect(writeLocal(wt, "b.txt", new Uint8Array([1]))).rejects.toThrow();
    expect(readFileSync(join(wt, ".grove", "attachments", "b.txt"), "utf8")).toBe("hi");
  });

  test("never makes the worktree, or follows a .grove that isn't a folder", async () => {
    const gone = join(tmp("gb-wt-"), "removed");
    await expect(writeLocal(gone, "a.txt", new Uint8Array([1]))).rejects.toThrow("isn't there");
    expect(existsSync(gone)).toBe(false);
    const wt = tmp("gb-wt-");
    writeFileSync(join(wt, ".grove"), "a file");
    await expect(writeLocal(wt, "a.txt", new Uint8Array([1]))).rejects.toThrow("isn't a folder");
  });

  posixOnly("a .grove that is a link is not followed", async () => {
    const wt = tmp("gb-wt-");
    const elsewhere = tmp("gb-else-");
    symlinkSync(elsewhere, join(wt, ".grove"));
    await expect(writeLocal(wt, "a.txt", new Uint8Array([1]))).rejects.toThrow("isn't a folder");
    expect(readdirSync(elsewhere)).toEqual([]);
  });

  test("git status stays clean, and git worktree remove (grove remove's step) takes them away", async () => {
    const root = tmp("gb-git-");
    const git = (...args: string[]) => {
      const r = spawnSync("git", ["-c", "user.name=Test", "-c", "user.email=test@example.com", ...args], { cwd: join(root, "main"), encoding: "utf8" });
      if (r.status !== 0) throw new Error(r.stderr);
      return r.stdout;
    };
    mkdirSync(join(root, "main"));
    git("init", "-q");
    git("commit", "-q", "--allow-empty", "-m", "init");
    git("worktree", "add", "-q", join(root, "quick-Thing"), "-b", "quick-Thing");
    const wt = join(root, "quick-Thing");
    await saveAttachment({ worktree: wt, wsl: false, write: writeLocal, name: "shot.png", data: b64(PNG) });
    expect(spawnSync("git", ["status", "--porcelain"], { cwd: wt, encoding: "utf8" }).stdout).toBe("");
    git("worktree", "remove", wt); // no --force: grove removes only a clean worktree
    expect(existsSync(wt)).toBe(false);
  });
});

describe("a WSL grove's worktree", () => {
  test("is written through wsl.exe, in its distro, and named by its Linux path", async () => {
    expect(wslWriteCommand("Ubuntu", "/home/me/dev/demo/quick-Thing", "a.png").slice(0, 6)).toEqual(["wsl.exe", "-d", "Ubuntu", "-e", "sh", "-c"]);
    expect(wslWriteCommand("", "/w", "a.png").slice(0, 4)).toEqual(["wsl.exe", "-e", "sh", "-c"]);
    expect(wslWriteCommand("", "/w", "a.png").slice(-3)).toEqual(["sh", "/w", "a.png"]);
    const saved = await saveAttachment({ worktree: "/home/me/dev/demo/quick-Thing", wsl: true, write: async () => {}, name: "a.png", data: b64(PNG) });
    expect(saved.path).toBe(`/home/me/dev/demo/quick-Thing/.grove/attachments/${saved.name}`);
  });

  test("a Windows grove's path is a Windows path; a WSL grove's stays Linux on Windows", () => {
    expect(attachmentPath("C:\\dev\\demo\\quick-Thing", "a.png", false, "win32")).toBe("C:\\dev\\demo\\quick-Thing\\.grove\\attachments\\a.png");
    expect(attachmentPath("/home/me/dev/demo/quick-Thing", "a.png", true, "win32")).toBe("/home/me/dev/demo/quick-Thing/.grove/attachments/a.png");
    expect(attachmentPath("/home/me/dev/demo/quick-Thing", "a.png", false, "linux")).toBe("/home/me/dev/demo/quick-Thing/.grove/attachments/a.png");
  });

  // The script wsl.exe runs, run here by sh itself: the same checks and the same files as writeLocal.
  posixOnly("its script does what writeLocal does", async () => {
    const viaSh = writeWsl("", ((_bin: string, args: string[], opts: any) => spawn("sh", args.slice(2), opts)) as any);
    const wt = tmp("gb-wsl-");
    await viaSh(wt, "a.png", PNG);
    expect([...readFileSync(join(wt, ".grove", "attachments", "a.png"))]).toEqual([...PNG]);
    expect(readFileSync(join(wt, ".grove", ".gitignore"), "utf8")).toBe("*\n");
    await expect(viaSh(wt, "a.png", PNG)).rejects.toThrow();
    await expect(viaSh(join(wt, "gone"), "a.png", PNG)).rejects.toThrow("isn't there");
    expect(existsSync(join(wt, "gone"))).toBe(false);
    const linked = tmp("gb-wsl-");
    symlinkSync(tmp("gb-else-"), join(linked, ".grove"));
    await expect(viaSh(linked, "a.png", PNG)).rejects.toThrow("isn't a folder");
  });
});

describe("files.upload over the WebSocket", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let ws: WebSocket;
  const got: any[] = [];
  const wt = tmp("gb-wt-");
  const doc = { ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], path: wt }] };

  beforeAll(async () => {
    fake = await startFakeHerdr();
    bridge = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, runGrove: async () => JSON.stringify(doc) });
    await bridge.ready;
    ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
    ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
    await new Promise((r) => (ws.onopen = r));
  });
  afterAll(() => {
    ws.close();
    bridge.stop();
    fake.close();
    rmSync(wt, { recursive: true, force: true });
  });

  const ask = async (m: any) => {
    ws.send(JSON.stringify(m));
    for (let i = 0; i < 300; i++) {
      const a = got.find((x) => x.id === m.id);
      if (a) return a;
      await Bun.sleep(10);
    }
    throw new Error(`no answer to ${m.id}`);
  };

  test("by pane: saved in the worktree whose workspace the pane is in", async () => {
    const a = await ask({ t: "files.upload", id: "f1", pane: "w1:p1", name: "shot.png", data: b64(PNG) });
    expect(a).toMatchObject({ t: "files.uploaded", id: "f1", grove: "local", repo: "demo", folder: "quick-Thing", type: "image/png", image: true, bytes: PNG.length });
    expect(a.path).toBe(join(wt, ".grove", "attachments", a.name));
    expect([...readFileSync(a.path)]).toEqual([...PNG]);
  });

  test("by row, as grove.do names one", async () => {
    const a = await ask({ t: "files.upload", id: "f2", repo: "demo", folder: "quick-Thing", name: "trace.log", data: b64("line 1\n") });
    expect(a).toMatchObject({ t: "files.uploaded", type: "text/plain", image: false });
    expect(readFileSync(a.path, "utf8")).toBe("line 1\n");
  });

  test("refusals come back as error, with nothing saved", async () => {
    const before = readdirSync(join(wt, ".grove", "attachments")).length;
    expect(await ask({ t: "files.upload", id: "f3", repo: "demo", folder: "nope", name: "a.png", data: b64(PNG) })).toEqual({ t: "error", id: "f3", message: "That worktree isn't on the board." });
    expect(await ask({ t: "files.upload", id: "f4", pane: "w9:p9", name: "a.png", data: b64(PNG) })).toEqual({ t: "error", id: "f4", message: "no such pane" });
    expect((await ask({ t: "files.upload", id: "f5", pane: "w1:p1", name: "a.exe", data: b64(new Uint8Array([0x4d, 0x5a, 0x90, 0])) })).message).toContain("Only images");
    expect(readdirSync(join(wt, ".grove", "attachments")).length).toBe(before);
  });
});

// A Windows bridge serving a WSL grove: the grove's board gives a Linux path, and the file is
// written by wsl.exe. Here wsl.exe is a stand-in on PATH that runs what follows its -e, so the
// whole route (row lookup, writer choice, the script, the answer) runs on Linux.
describe("files.upload for a WSL grove", () => {
  const posixOnlyDescribe = process.platform === "win32" ? describe.skip : describe;
  posixOnlyDescribe("through wsl.exe", () => {
    let fake: FakeHerdr;
    let bridge: ReturnType<typeof startBridge>;
    const bin = tmp("gb-bin-");
    const wt = tmp("gb-wslwt-");
    const log = join(bin, "calls");
    const path = process.env.PATH;
    const doc = { ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], path: wt }] };

    beforeAll(async () => {
      writeFileSync(join(bin, "wsl.exe"), `#!/bin/sh\necho "$@" | cut -c1-20 >> "${log}"\nwhile [ "$1" != "-e" ]; do shift; done\nshift\nexec "$@"\n`);
      chmodSync(join(bin, "wsl.exe"), 0o755);
      process.env.PATH = `${bin}:${path}`;
      fake = await startFakeHerdr();
      bridge = startBridge({
        host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true,
        groves: [{ id: "wsl", name: "", command: ["grove"], herdr: "none", wsl: "Ubuntu", color: "" }],
        runGroveFor: () => async () => JSON.stringify(doc),
      });
      await bridge.ready;
    });
    afterAll(() => {
      process.env.PATH = path;
      bridge.stop();
      fake.close();
    });

    test("is written by wsl.exe in the grove's distro, and answered with the Linux path", async () => {
      const ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
      const got: any[] = [];
      ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      ws.send(JSON.stringify({ t: "files.upload", id: "w1", grove: "wsl", repo: "demo", folder: "quick-Thing", name: "shot.png", data: b64(PNG) }));
      for (let i = 0; i < 300 && !got.some((m) => m.id === "w1"); i++) await Bun.sleep(10);
      ws.close();
      const a = got.find((m) => m.id === "w1");
      expect(a).toMatchObject({ t: "files.uploaded", grove: "wsl", type: "image/png" });
      expect(a.path).toBe(`${wt}/.grove/attachments/${a.name}`);
      expect([...readFileSync(a.path)]).toEqual([...PNG]);
      expect(readFileSync(log, "utf8")).toStartWith("-d Ubuntu -e sh -c");
    });
  });
});
