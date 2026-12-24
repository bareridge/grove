import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { GroveActions } from "../bridge/grove-actions";
import { GroveBoard, slimBoard, type RunGrove } from "../bridge/grove";
import { slimTimeline } from "../bridge/switch";
import { GROVE_DOC } from "./grove-fixture";

const POLICY = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECTPUSH  AUTOREVIEW  TICKETSFOLDER\ndemo  x  work  github:me/demo  quick  false  false  -\n\nWorktree setup\nREPO  SETTING  VALUE  FROM\ndemo  copy  .env  built-in\n";
const vector = JSON.parse(readFileSync(join(import.meta.dir, "..", "protocol", "v1", "vectors", "switch-timeline.json"), "utf8"));

function setup(timeline: unknown = vector.grove) {
  const calls: { args: string[]; env?: Record<string, string> }[] = [];
  const run: RunGrove = async (args, opts) => {
    if (args[0] === "policy" && args.length === 1) return POLICY;
    if (args[0] === "timeline") return JSON.stringify(timeline);
    if (args[0] === "board") return JSON.stringify(GROVE_DOC);
    // An action is followed by a reread of the board: only what grove was asked to switch is recorded.
    if (args[0] === "switch") calls.push({ args, env: opts?.env });
    return "done\n";
  };
  const board = new GroveBoard({ run });
  (board as any).latest = slimBoard(GROVE_DOC) && { board: slimBoard(GROVE_DOC) };
  return { calls, actions: new GroveActions(run, board), row: GROVE_DOC.rows[0] };
}

describe("the switch timeline", () => {
  test("the shared vector: grove's output reads as the message's threads, byte for byte", () => {
    expect(slimTimeline(vector.grove)).toEqual(vector.threads);
  });

  test("anything else grove might send is read without throwing", () => {
    for (const doc of [null, undefined, 3, "x", {}, { timeline: "x" }, { timeline: [null, 1, {}, { target: "a", events: "x" }] }]) {
      expect(() => slimTimeline(doc)).not.toThrow();
    }
    expect(slimTimeline({ timeline: [{ target: "a", events: "x" }] })).toEqual([{ target: "a", owner: "", phase: "", events: [] }]);
  });

  test("GroveActions.timeline asks grove for `timeline --json`", async () => {
    const { actions } = setup();
    expect(await actions.timeline()).toEqual(vector.threads);
  });
});

describe("switch and switch-bulk", () => {
  test("switch runs grove switch for a worktree on the board, with herdr's env, never --yes", async () => {
    const { actions, calls, row } = setup();
    expect((await actions.perform({ action: "switch", repo: row.repo, folder: row.folder, to: "agy", yes: true, force: true })).ok).toBe(true);
    expect(calls[0].args).toEqual(["switch", `${row.repo}/${row.folder}`, "--to", "agy"]);
    expect(calls[0].env?.HERDR_ENV).toBe("1");
    await actions.perform({ action: "switch", repo: row.repo, folder: row.folder, to: "claude", account: "second", model: "opus" });
    expect(calls[1].args).toEqual(["switch", `${row.repo}/${row.folder}`, "--to", "claude", "--account", "second", "--model", "opus"]);
  });

  test("switch for the Desk", async () => {
    const { actions, calls } = setup();
    expect((await actions.perform({ action: "switch", desk: true, to: "agy" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["switch", "desk", "--to", "agy"]);
  });

  test("switch refuses what isn't a worktree, an agent, an account or a model, without running grove", async () => {
    const { actions, calls, row } = setup();
    const go = (o: object) => actions.perform({ action: "switch", repo: row.repo, folder: row.folder, to: "agy", ...o });
    for (const bad of [{ folder: "nothing-here" }, { repo: "nope" }, { to: "--force" }, { to: "" }, { account: "a b" }, { account: "--yes" }, { model: "a;b" }]) {
      expect((await go(bad)).ok).toBe(false);
    }
    expect((await actions.perform({ action: "switch", desk: true, to: "x y" })).ok).toBe(false);
    expect(calls.length).toBe(0);
  });

  test("switch-bulk: only limited sessions unless asked otherwise, with checked filters", async () => {
    const { actions, calls } = setup();
    expect((await actions.perform({ action: "switch-bulk", from: "claude", to: "agy" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["switch", "--from", "claude", "--to", "agy", "--limited"]);
    await actions.perform({ action: "switch-bulk", from: "claude", to: "agy", limited: false, scope: "work", repo: "demo", account: "second" });
    expect(calls[1].args).toEqual(["switch", "--from", "claude", "--to", "agy", "--scope", "work", "--repo", "demo", "--account", "second"]);
    expect(calls[1].env?.HERDR_ENV).toBe("1");
    for (const bad of [{ from: "" }, { to: "--yes" }, { scope: "a b" }, { repo: "nope" }, { account: "x;y" }]) {
      expect((await actions.perform({ action: "switch-bulk", from: "claude", to: "agy", ...bad })).ok).toBe(false);
    }
    expect(calls.length).toBe(2);
  });
});
