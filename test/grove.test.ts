import { describe, expect, test } from "bun:test";
import { ASSUMED, countChecks, GroveBoard, overlay, slimBoard, slimRow, slimSelf, type BoardUpdate } from "../bridge/grove";
import { GROVE_DOC, GROVE_SELF, GROVE_SELF_BARE } from "./grove-fixture";

describe("grove board", () => {
  test("counts a PR's checks from gh's rollup", () => {
    expect(
      countChecks([
        { __typename: "CheckRun", status: "COMPLETED", conclusion: "SUCCESS" },
        { __typename: "CheckRun", status: "COMPLETED", conclusion: "SKIPPED" },
        { __typename: "CheckRun", status: "COMPLETED", conclusion: "FAILURE" },
        { __typename: "CheckRun", status: "IN_PROGRESS" },
        { __typename: "StatusContext", state: "SUCCESS" },
        { __typename: "StatusContext", state: "PENDING" },
      ]),
    ).toEqual({ passed: 3, failed: 1, pending: 2 });
    expect(countChecks(undefined)).toEqual({ passed: 0, failed: 0, pending: 0 });
  });

  test("a review checkout's status line becomes a PR state", () => {
    const row = slimRow({ repo: "demo", path: "/p", kind: "review", pr: { number: 9, review: "PR open, approved" } });
    expect(row.pr).toMatchObject({ number: 9, state: "OPEN", decision: "APPROVED" });
    expect(slimRow({ repo: "demo", path: "/p", kind: "review", pr: { number: 9, review: "PR merged" } }).pr?.state).toBe("MERGED");
  });

  test("a fresh local read keeps the last full read's PR, and a busy agent is active", () => {
    const full = slimBoard({ ...GROVE_DOC, remote_read: true });
    const local = slimBoard({ ...GROVE_DOC, remote_read: false, rows: [{ ...GROVE_DOC.rows[0], pr: null, state: "", status: "", agent_top: "working" }] });
    const merged = overlay(local, full);
    expect(merged.rows[0].pr?.number).toBe(7);
    expect(merged.rows[0].state).toBe("active");
    expect(merged.remote).toBe(true);
    expect(overlay(local, null)).toBe(local);
  });

  test("polls while someone watches, sends only changes, and stops after the last one leaves", async () => {
    let calls = 0;
    const quiet = { ...GROVE_DOC.rows[0], agent: "idle", agent_top: "idle", needs_you: false, pr: { ...GROVE_DOC.rows[0].pr, statusCheckRollup: [{ __typename: "CheckRun", status: "COMPLETED", conclusion: "SUCCESS" }] } };
    const idle = { ...GROVE_DOC, rows: [quiet] };
    const board = new GroveBoard({ run: async (args) => (calls++, JSON.stringify({ ...idle, remote_read: !args.includes("--local") })), localMs: 20, fullMs: 40 });
    const seen: BoardUpdate[] = [];
    const stop = board.subscribe((u) => seen.push(u));
    await Bun.sleep(150);
    stop();
    const after = calls;
    await Bun.sleep(100);
    expect(calls).toBe(after); // no one watching: no reads
    expect(after).toBeGreaterThan(2);
    expect(seen.length).toBe(1); // the same board again isn't sent again
    expect("board" in seen[0]).toBe(true);
  });

  test("a missing grove command is an error the app can show", async () => {
    const board = new GroveBoard({
      run: async () => {
        throw Object.assign(new Error("spawn grove ENOENT"), { code: "ENOENT" });
      },
    });
    const seen: BoardUpdate[] = [];
    const stop = board.subscribe((u) => seen.push(u));
    await Bun.sleep(30);
    stop();
    expect(seen[0]).toEqual({ error: "The grove command isn't installed on this machine." });
  });
});

describe("a grove says who it is and what it can do", () => {
  test("an older grove with no grove object: no identity, and the app assumes everything as before", () => {
    const doc = slimBoard(GROVE_DOC);
    expect(doc.self).toBeNull();
    expect(doc.groveName).toBe("");
    expect(slimSelf(undefined)).toBeNull();
    expect(slimSelf("grove")).toBeNull();
    expect(slimSelf([])).toBeNull();
  });

  test("a grove that names itself but says nothing of its features has everything", () => {
    expect(slimSelf({ name: "Box" })).toMatchObject({ name: "Box", unsupported: "", features: ASSUMED });
  });

  test("its features as it says them: trackers, and each feature available or not with why", () => {
    const full = slimBoard({ ...GROVE_DOC, grove: GROVE_SELF }).self!;
    expect(full).toMatchObject({ name: "Desk PC", environment: "windows", host: "DESK-01", version: "1.0.0+abc1234", unsupported: "" });
    expect(full.features).toEqual({ trackers: ["github", "jira", "none"], epics: { available: true, why: "" }, herdr: { available: true, why: "" }, tasks: { available: true, why: "" }, serve: { available: true, why: "" }, handoff: { available: false, why: "this grove is older than grove handoff: update grove to continue its work on another machine" } });
    const bare = slimSelf(GROVE_SELF_BARE)!;
    expect(bare.features.trackers).toEqual(["github", "none"]);
    expect(bare.features.epics).toEqual({ available: false, why: "no JIRA_EMAIL / JIRA_API_TOKEN" });
    expect(bare.features.serve.available).toBe(false);
    expect(bare.features.herdr.available).toBe(true);
  });

  test("a feature a features object leaves out is one the grove doesn't have; trackers left out stay open", () => {
    const f = slimSelf({ ...GROVE_SELF, features: { herdr: { available: true, why: "" } } })!.features;
    expect(f.epics.available).toBe(false);
    expect(f.epics.why).toContain("epics");
    expect(f.herdr.available).toBe(true);
    expect(f.trackers).toBeNull();
  });

  test("a board contract this bridge doesn't read makes the grove unsupported, with the reason", () => {
    expect(slimSelf({ ...GROVE_SELF, contracts: { board: 2, epic: 1 } })!.unsupported).toStartWith("grove's board JSON is version 2, and this app reads version 1");
    expect(slimSelf({ ...GROVE_SELF, contracts: { info: 1 } })!.unsupported).toContain("doesn't list the board JSON");
    // No contracts at all: nothing to check, as before.
    expect(slimSelf({ ...GROVE_SELF, contracts: undefined })!.unsupported).toBe("");
  });

  test("an epic contract it doesn't read turns epics off, and says why", () => {
    const f = slimSelf({ ...GROVE_SELF, contracts: { board: 1, epic: 2 } })!;
    expect(f.unsupported).toBe("");
    expect(f.features.epics).toEqual({ available: false, why: "grove's epic JSON is version 2, and this app reads version 1" });
  });

  test("the poller shows an unsupported board as an error, never its rows, and keeps the grove's name", async () => {
    const board = new GroveBoard({ run: async () => JSON.stringify({ ...GROVE_DOC, grove: { ...GROVE_SELF, contracts: { board: 2 } } }), localMs: 10000, fullMs: 10000 });
    let last: BoardUpdate | null = null;
    const stop = board.subscribe((u) => (last = u));
    for (let i = 0; i < 50 && !last; i++) await Bun.sleep(5);
    stop();
    expect(last).toMatchObject({ unsupported: true, groveName: "Desk PC" });
    expect((last as any).error).toContain("board JSON is version 2");
    expect(last).not.toHaveProperty("board");
  });

  test("a local read keeps the identity the full read had", () => {
    const full = slimBoard({ ...GROVE_DOC, grove: GROVE_SELF });
    const local = slimBoard(GROVE_DOC);
    expect(overlay(local, full).self?.name).toBe("Desk PC");
  });
});

describe("when the board is read", () => {
  test("nobody: never; a background reader: slowly, full reads only; a phone: every few seconds; back to slow when it leaves", async () => {
    const reads: string[] = [];
    const board = new GroveBoard({ run: async (args) => (reads.push(args.includes("--local") ? "local" : "full"), JSON.stringify(GROVE_DOC)), localMs: 20, fullMs: 1000 });
    await Bun.sleep(60);
    expect(reads).toEqual([]);
    const stopBg = board.watch(() => {}, { fullMs: 1000, localMs: 0 });
    await Bun.sleep(80);
    expect(reads).toEqual(["full"]);
    const stopPhone = board.subscribe(() => {});
    await Bun.sleep(80);
    expect(reads.filter((r) => r === "local").length).toBeGreaterThan(1);
    stopPhone();
    const n = reads.length;
    await Bun.sleep(80);
    expect(reads.length).toBe(n); // no extra read on the way back, and no local reads
    stopBg();
  });
});

describe("a row's modes", () => {
  test("grove's modes pass through as strings, and are absent when grove sends none", () => {
    const modes = [{ agent: "claude", mode: "auto", native: "auto", from: "grove" }, { agent: "opencode", mode: "plan", native: "plan", from: "transcript", extra: 1 }];
    expect(slimRow({ repo: "demo", path: "/p", modes }).modes).toEqual([modes[0], { agent: "opencode", mode: "plan", native: "plan", from: "transcript" }]);
    expect(slimRow({ repo: "demo", path: "/p", modes: [null, 3, { agent: "x" }] }).modes).toEqual([{ agent: "x", mode: "", native: "", from: "" }]);
    for (const none of [undefined, [], "auto", {}, null]) expect("modes" in slimRow({ repo: "demo", path: "/p", modes: none })).toBe(false);
  });
});

describe("the machine's load", () => {
  const LOAD = { version: 1, machine: "lab", freeMemoryMB: 4096, totalMemoryMB: 8192, agents: 1, room: true, why: "", maxAgents: null };
  test("is passed on from grove's board, for other machines to balance work", () => {
    expect(slimBoard({ ...GROVE_DOC, load: LOAD }).load).toEqual(LOAD);
  });
  test("keeps only plain values", () => {
    expect(slimBoard({ ...GROVE_DOC, load: { ...LOAD, nested: { a: 1 }, list: [1] } }).load).toEqual(LOAD);
  });
  test("is absent from a grove that doesn't send it", () => {
    expect("load" in slimBoard(GROVE_DOC)).toBe(false);
    expect("load" in slimBoard({ ...GROVE_DOC, load: [1, 2] })).toBe(false);
  });
  test("stays the local read's, the freshest, over the last full read", () => {
    const full = slimBoard({ ...GROVE_DOC, remote_read: true, load: { ...LOAD, freeMemoryMB: 1 } });
    const local = slimBoard({ ...GROVE_DOC, remote_read: false, load: LOAD });
    expect(overlay(local, full).load).toEqual(LOAD);
  });
});

describe("a task's helpers", () => {
  test("come with its row, and a task with none looks as before", () => {
    expect(slimRow({ repo: "demo", path: "/p" })).not.toHaveProperty("helpers");
    expect(slimRow({ repo: "demo", path: "/p", helpers: [] })).not.toHaveProperty("helperCount");
    const row = slimRow({ repo: "demo", path: "/p", helpers: [{ name: "one", task: "do it", stage: "waiting_user", merged: false, agent: "claude", pane: "w1:p3", folder: "x" }, { name: "two", state: "queued", agent: "codex", pane: "" }] });
    expect(row.helperCount).toBe(2);
    expect(row.helpers).toEqual([
      { name: "one", task: "do it", stage: "waiting_user", merged: false, agent: "claude", pane: "w1:p3", chat: true },
      { name: "two", task: "", stage: "", merged: false, agent: "codex", pane: "", chat: false },
    ]);
  });
});
