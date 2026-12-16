import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { realpath } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { diff } from "../bridge/diff";
import { startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const sh = (cwd: string, ...args: string[]) => {
  const r = Bun.spawnSync(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", ...args], { cwd });
  if (r.exitCode !== 0) throw new Error(`git ${args.join(" ")}: ${r.stderr}`);
};
const lines = (n: number, tag = "x") => Array.from({ length: n }, (_, i) => `${tag} line ${i}`).join("\n") + "\n";
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

describe("diff.get", () => {
  let root: string;
  let wt: string;
  let plain: string;
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let base: string;

  beforeAll(async () => {
    root = await realpath(mkdtempSync(join(tmpdir(), "gm-diff-")));
    wt = join(root, "wt");
    plain = join(root, "plain");
    mkdirSync(wt);
    mkdirSync(plain);
    sh(wt, "init", "-q", "-b", "main");
    writeFileSync(join(wt, ".gitignore"), "ignored.log\n");
    writeFileSync(join(wt, "keep.txt"), "keep\n");
    writeFileSync(join(wt, "edit.txt"), "one\ntwo\nthree\n");
    writeFileSync(join(wt, "gone.txt"), "bye\n");
    writeFileSync(join(wt, "moved.txt"), lines(20, "mv"));
    writeFileSync(join(wt, "bun.lock"), "lock\n");
    sh(wt, "add", "-A");
    sh(wt, "commit", "-q", "-m", "base");
    sh(wt, "checkout", "-q", "-b", "GH-1-Work");
    // A commit on the branch before the turn: part of the branch view, not the turn's.
    writeFileSync(join(wt, "before.txt"), "committed before the turn\n");
    sh(wt, "add", "-A");
    sh(wt, "commit", "-q", "-m", "before");

    fake = await startFakeHerdr({
      workspaces: [
        { workspace_id: "w1", number: 1, label: "wt", focused: true, pane_count: 1, tab_count: 1, active_tab_id: "w1:t1", agent_status: "idle" },
        { workspace_id: "w2", number: 2, label: "plain", focused: false, pane_count: 1, tab_count: 1, active_tab_id: "w2:t1", agent_status: "idle" },
        { workspace_id: "w3", number: 3, label: "none", focused: false, pane_count: 1, tab_count: 1, active_tab_id: "w3:t1", agent_status: "idle" },
      ],
      panes: [
        { pane_id: "w1:p1", terminal_id: "t1", workspace_id: "w1", tab_id: "w1:t1", title: "claude", cwd: wt, focused: true, agent: "claude", agent_id: "claude", status: "idle" },
        { pane_id: "w2:p1", terminal_id: "t2", workspace_id: "w2", tab_id: "w2:t1", title: "claude", cwd: plain, focused: false, agent: "claude", agent_id: "claude", status: "idle" },
        { pane_id: "w3:p1", terminal_id: "t3", workspace_id: "w3", tab_id: "w3:t1", title: "claude", cwd: root, focused: false, agent: "claude", agent_id: "claude", status: "idle" },
      ],
    });
    const boardDoc = {
      ...GROVE_DOC,
      rows: [
        { ...GROVE_DOC.rows[0], id: "demo\0" + wt, path: wt, folder: "wt", workspace: "w1" },
        { ...GROVE_DOC.rows[0], id: "demo\0" + plain, path: plain, folder: "plain", workspace: "w2" },
      ],
    };
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      env: {},
      runGrove: async () => JSON.stringify(boardDoc),
      extensions: [diff({})],
    });
    await bridge.ready;
    base = `127.0.0.1:${bridge.server.port}`;
  });

  afterAll(() => {
    bridge.stop();
    fake.close();
    rmSync(root, { recursive: true, force: true });
  });

  /** Sends one diff.get and returns the diff answer. */
  async function ask(m: Record<string, unknown>): Promise<any> {
    const ws = new WebSocket(`ws://${base}/ws`);
    const got = new Promise<any>((resolve, reject) => {
      const t = setTimeout(() => reject(new Error("timed out")), 5000);
      ws.onmessage = (e) => {
        const x = JSON.parse(String(e.data));
        if (x.t === "diff") (clearTimeout(t), resolve(x));
      };
    });
    await new Promise((r) => (ws.onopen = r));
    ws.send(JSON.stringify({ t: "diff.get", ...m }));
    try {
      return await got;
    } finally {
      ws.close();
    }
  }

  test("the bridge lists the extension", async () => {
    expect(bridge.extensions.map((x) => x.name)).toContain("diff");
  });

  test("without a turn start it answers the branch diff and says so", async () => {
    const r = await ask({ id: "a", pane: "w1:p1" });
    expect(r).toMatchObject({ id: "a", pane: "w1:p1", base: "branch", ref: "main", note: "No turn baseline yet: showing the branch diff." });
    expect(r.files.map((f: any) => f.path)).toEqual(["before.txt"]);
  });

  test("a turn's diff: modified, added, deleted, renamed, binary, collapsed; ignored files left out", async () => {
    fake.setStatus("w1:p1", "working");
    fake.push({ type: "pane.agent_status_changed", pane_id: "w1:p1" });
    // The turn start is noted when the bridge sees the status; wait for it.
    let r: any;
    for (let i = 0; i < 50; i++) {
      r = await ask({ pane: "w1:p1" });
      if (r.base === "turn") break;
      await sleep(100);
    }
    expect(r).toMatchObject({ base: "turn", ref: "turn start", files: [], stats: { files: 0, added: 0, deleted: 0 }, truncated: false });

    writeFileSync(join(wt, "edit.txt"), "one\nTWO\nthree\nfour\n");
    writeFileSync(join(wt, "new.txt"), "fresh\n");
    rmSync(join(wt, "gone.txt"));
    renameSync(join(wt, "moved.txt"), join(wt, "renamed.txt"));
    writeFileSync(join(wt, "logo.png"), new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0, 1, 2, 3]));
    writeFileSync(join(wt, "bun.lock"), "lock\nmore\n");
    writeFileSync(join(wt, ".env"), "SECRET=1\n");
    writeFileSync(join(wt, "ignored.log"), "noise\n");

    r = await ask({ id: "t", pane: "w1:p1", base: "turn" });
    const by = Object.fromEntries(r.files.map((f: any) => [f.path, f]));
    expect(Object.keys(by).sort()).toEqual([".env", "bun.lock", "edit.txt", "gone.txt", "logo.png", "new.txt", "renamed.txt"]);
    expect(by["edit.txt"]).toMatchObject({ status: "modified", added: 2, deleted: 1, binary: false, collapsed: false, cut: null });
    expect(by["edit.txt"].diff.startsWith("@@")).toBe(true);
    expect(by["edit.txt"].diff).toContain("-two\n+TWO");
    expect(by["new.txt"]).toMatchObject({ status: "added", added: 1, deleted: 0 });
    expect(by["gone.txt"]).toMatchObject({ status: "deleted", added: 0, deleted: 1 });
    expect(by["renamed.txt"]).toMatchObject({ status: "renamed", oldPath: "moved.txt", added: 0, deleted: 0 });
    expect(by["logo.png"]).toMatchObject({ status: "added", added: null, deleted: null, binary: true, diff: "" });
    expect(by["bun.lock"]).toMatchObject({ status: "modified", collapsed: true, diff: "", added: 1, deleted: 0 });
    expect(by[".env"]).toMatchObject({ collapsed: true, diff: "" });
    expect(r.stats).toEqual({ files: 7, added: 5, deleted: 2 });
    expect(r.truncated).toBe(true); // collapsed files are content that was left out
    expect(r.id).toBe("t");

    // The same turn from the branch's side also shows what was committed before it.
    const b = await ask({ pane: "w1:p1", base: "branch" });
    expect(b).toMatchObject({ base: "branch", ref: "main" });
    expect(b.files.map((f: any) => f.path)).toContain("before.txt");
  });

  test("the repo's own index, refs and files are left alone", async () => {
    const status = Bun.spawnSync(["git", "status", "--porcelain"], { cwd: wt }).stdout.toString();
    // Nothing was staged by the snapshots: every change is still unstaged or untracked.
    expect(status.split("\n").filter(Boolean).every((l) => l[0] === " " || l.startsWith("??"))).toBe(true);
  });

  test("a big file is cut at maxFile, and the answer at maxTotal", async () => {
    writeFileSync(join(wt, "big1.txt"), lines(2000, "aaaaaaaaaa"));
    writeFileSync(join(wt, "big2.txt"), lines(2000, "bbbbbbbbbb"));
    const r = await ask({ pane: "w1:p1", maxFile: 1000, maxTotal: 10000 });
    const f1 = r.files.find((f: any) => f.path === "big1.txt");
    expect(f1.cut).toBe("file");
    expect(Buffer.byteLength(f1.diff)).toBeLessThan(1300);
    expect(f1.diff).toContain("more bytes not shown");
    expect(f1.added).toBe(2000); // counts are of the whole file
    const total = r.files.reduce((n: number, f: any) => n + Buffer.byteLength(f.diff), 0);
    expect(total).toBeLessThanOrEqual(10000 + 200);
    expect(r.truncated).toBe(true);
    const many = await ask({ pane: "w1:p1", maxFile: 100000, maxTotal: 10000 });
    expect(many.files.some((f: any) => f.cut === "total")).toBe(true);
  });

  test("errors: unknown pane, a pane off the board, a folder that isn't a git worktree", async () => {
    expect(await ask({ pane: "nope" })).toMatchObject({ pane: "nope", error: "no such pane" });
    expect(await ask({ pane: "w3:p1" })).toMatchObject({ error: "That pane isn't in a worktree." });
    expect(await ask({ pane: "w2:p1" })).toMatchObject({ error: "Not a git worktree." });
    expect(await ask({})).toMatchObject({ pane: "", error: "no such pane" });
  });

  test("a symlink in the worktree is a change of the link, never its target's content", async () => {
    symlinkSync(join(root, "plain"), join(wt, "link-out"));
    const r = await ask({ pane: "w1:p1" });
    const f = r.files.find((x: any) => x.path === "link-out");
    expect(f?.diff ?? "").not.toContain("keep");
  });
});
