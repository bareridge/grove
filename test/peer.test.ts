// Which pane and worktree an asking process belongs to (bridge/peer.ts), for secret requests and agent messages.
import { describe, expect, test } from "bun:test";
import { ancestry, locate, locateAsker, parentOf } from "../bridge/peer";

const ROOT = "/home/me/dev";
// One claude and two agy panes share the dev root, as they do when several agents are started from it.
const panes: any[] = [
  { pane_id: "w1:p1", agent: "agy", cwd: ROOT },
  { pane_id: "w2:p1", agent: "claude", cwd: ROOT },
  { pane_id: "w3:p1", agent: "agy", cwd: ROOT },
  { pane_id: "w4:p1", agent: "claude", cwd: `${ROOT}/api/GH-7-Thing` },
];
const worktrees = [`${ROOT}/api/GH-7-Thing`, `${ROOT}/api/quick-Fix`];

// Each pane's shell and foreground pids, and a process tree: 100 (claude) > 101 (grove secret run), 200 (agy) > 201 (shell).
const pids: Record<string, number[]> = { "w1:p1": [10, 200], "w2:p1": [20, 100], "w3:p1": [30, 300] };
const tree: Record<number, number> = { 101: 100, 100: 20, 20: 1, 201: 200 };
const o = { panePids: async (p: any) => pids[p.pane_id] ?? [], parent: (pid: number) => tree[pid] ?? null, worktrees };

describe("the pane that asked", () => {
  test("several agent panes in one directory: the one whose process is an ancestor of the asker", async () => {
    const claude = await locateAsker(panes, { pid: 101, cwd: ROOT }, o);
    expect(claude).toMatchObject({ agent: "claude", pane: { pane_id: "w2:p1" } });
    const agy = await locateAsker(panes, { pid: 201, cwd: ROOT }, o);
    expect(agy).toMatchObject({ agent: "agy", pane: { pane_id: "w1:p1" } });
  });

  test("no ancestor found, no pane pids, or herdr failing: the first pane, as before", async () => {
    const first = { agent: "agy", pane: { pane_id: "w1:p1" } };
    expect(await locateAsker(panes, { pid: 999, cwd: ROOT }, o)).toMatchObject(first);
    expect(await locateAsker(panes, { pid: 101, cwd: ROOT }, { ...o, panePids: undefined })).toMatchObject(first);
    expect(await locateAsker(panes, { pid: 101, cwd: ROOT }, { ...o, panePids: async () => Promise.reject(new Error("down")) })).toMatchObject(first);
    expect(await locateAsker(panes, { pid: 101, cwd: ROOT }, { ...o, parent: () => null })).toMatchObject(first); // no /proc
    expect(locate(panes, ROOT)).toMatchObject(first);
  });

  test("a deeper pane still wins over ancestry, and one pane needs no pids", async () => {
    let asked = 0;
    const counting = { ...o, panePids: async (p: any) => (asked++, pids[p.pane_id] ?? []) };
    expect(await locateAsker(panes, { pid: 101, cwd: `${ROOT}/api/GH-7-Thing/sub` }, counting)).toMatchObject({ worktree: "api/GH-7-Thing", pane: { pane_id: "w4:p1" } });
    expect(asked).toBe(0);
  });
});

describe("naming a worktree", () => {
  test("a pane at the dev root names no worktree, though its path has two parts", async () => {
    expect(locate(panes, ROOT)).toMatchObject({ worktree: "me/dev" }); // the old guess, with no board
    expect(await locateAsker(panes, { pid: 101, cwd: ROOT }, o)).toMatchObject({ worktree: "", agent: "claude" });
    expect(locate(panes, ROOT, { worktrees })).toMatchObject({ worktree: "" });
  });

  test("a pane in, or below, a worktree grove knows names it", () => {
    expect(locate(panes, `${ROOT}/api/GH-7-Thing`, { worktrees })).toMatchObject({ worktree: "api/GH-7-Thing", agent: "claude" });
    expect(locate(panes, `${ROOT}/api/GH-7-Thing/src/deep`, { worktrees })).toMatchObject({ worktree: "api/GH-7-Thing" });
  });

  test("no pane: the asker's own directory, named only when it is a known worktree", () => {
    expect(locate([], `${ROOT}/api/quick-Fix/x`, { worktrees })).toEqual({ worktree: "api/quick-Fix", agent: "", pane: undefined });
    expect(locate([], `${ROOT}/elsewhere/thing`, { worktrees })).toEqual({ worktree: "", agent: "", pane: undefined });
    expect(locate([], `${ROOT}/api/GH-7-Thing-other`, { worktrees })).toMatchObject({ worktree: "" }); // not a prefix match
  });
});

describe("/proc", () => {
  test("parentOf reads a process's parent, whatever its name holds", () => {
    if (process.platform !== "linux") return;
    expect(parentOf(process.pid)).toBe(process.ppid);
    expect(parentOf(2 ** 22 + 12345)).toBeNull();
    expect(ancestry(process.pid)[0]).toBe(process.pid);
    expect(ancestry(process.pid)).toContain(process.ppid);
  });

  test("ancestry stops at a loop or a missing parent", () => {
    expect(ancestry(5, (p) => ({ 5: 4, 4: 5 })[p as 4 | 5] ?? null)).toEqual([5, 4]);
    expect(ancestry(7, () => null)).toEqual([7]);
  });
});
