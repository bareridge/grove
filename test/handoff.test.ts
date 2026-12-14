import { describe, expect, test } from "bun:test";
import { continueArgs, GroveActions, slimHandoff } from "../bridge/grove-actions";
import { GroveBoard, slimBoard, slimSelf, type RunGrove } from "../bridge/grove";
import { Groves, parseGroves, type GroveSpec, type GroveUpdate } from "../bridge/groves";
import { GROVE_DOC, GROVE_SELF } from "./grove-fixture";
import { GROVE_SELF_HANDOFF, HANDOFF_DIRTY, HANDOFF_OK, HANDOFF_OK_QUICK, HANDOFF_UNPUSHED } from "./handoff-fixture";

const POLICY = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECTPUSH  AUTOREVIEW  TICKETSFOLDER\ndemo  x  work  github:me/demo  quick  false  false  -\n";

/** One grove's actions; `handoff` is what `grove handoff` prints, or an error to throw (grove exits 1). */
function actions(answer: { out?: string; fail?: { stdout: string; stderr: string } }) {
  const calls: { args: string[]; env?: Record<string, string> }[] = [];
  const run: RunGrove = async (args, opts) => {
    if (args[0] === "policy" && args.length === 1) return POLICY;
    if (args[0] === "board") return JSON.stringify(GROVE_DOC);
    calls.push({ args, env: opts?.env });
    if (args[0] === "handoff") {
      if (answer.fail) throw Object.assign(new Error("exit 1"), answer.fail);
      return answer.out ?? "";
    }
    return "done\n";
  };
  const board = new GroveBoard({ run });
  (board as any).latest = { board: slimBoard(GROVE_DOC) };
  return { calls, a: new GroveActions(run, board, async () => "[]") };
}
const row = GROVE_DOC.rows[0];

describe("handoff: the feature", () => {
  test("absent means off, for a grove with features and for one too old to list any", () => {
    expect(slimSelf(GROVE_SELF)!.features.handoff.available).toBe(false);
    expect(slimSelf({ name: "Old" })!.features.handoff.available).toBe(false);
    expect(slimSelf(GROVE_SELF_HANDOFF)!.features.handoff).toEqual({ available: true, why: "" });
  });

  test("a handoff contract other than ours turns it off, with why", () => {
    const f = slimSelf({ ...GROVE_SELF_HANDOFF, contracts: { ...GROVE_SELF_HANDOFF.contracts, handoff: 2 } })!.features.handoff;
    expect(f).toEqual({ available: false, why: "grove's handoff JSON is version 2, and this app reads version 1" });
    expect(slimSelf({ ...GROVE_SELF_HANDOFF, features: { ...GROVE_SELF_HANDOFF.features, handoff: { available: false, why: "no git" } } })!.features.handoff).toEqual({ available: false, why: "no git" });
  });
});

describe("handoff: on the machine the work was done on", () => {
  test("runs grove handoff --json for a worktree on the board, the note as one --note= option", async () => {
    const { a, calls } = actions({ out: JSON.stringify(HANDOFF_OK) + "\n" });
    const r = await a.perform({ action: "handoff", repo: row.repo, folder: row.folder, note: "-starts with a dash" });
    expect(calls[0].args).toEqual(["handoff", row.repo, row.folder, "--json", "--note=-starts with a dash"]);
    expect(r.ok).toBe(true);
    expect(r.handoff).toEqual(slimHandoff(HANDOFF_OK)!);
    expect(r.handoff!.command).toEqual(HANDOFF_OK.command);
    expect(r.out).toContain("GH-12-Widget is on origin and its worktree is clean");
    expect(r.out).toContain("At 0123456789 Draw the widget's first frame.");
  });

  test("says when origin is ahead, and the base when it isn't main", async () => {
    const { a } = actions({ out: JSON.stringify(HANDOFF_OK_QUICK) });
    const r = await a.perform({ action: "handoff", repo: row.repo, folder: row.folder });
    expect(r.out).toContain("(base PROJ-1-Platform)");
    expect(r.out).toContain("origin has 2 commit(s)");
  });

  test("a refusal (dirty or unpushed) is shown as grove printed it, and never a document", async () => {
    for (const doc of [HANDOFF_DIRTY, HANDOFF_UNPUSHED]) {
      const { a } = actions({ fail: { stdout: JSON.stringify(doc) + "\n", stderr: "✗ " + doc.why } });
      const r = await a.perform({ action: "handoff", repo: row.repo, folder: row.folder });
      expect(r).toEqual({ ok: false, out: doc.why });
    }
  });

  test("a worktree not on the board, an unknown repo or a long note never reaches grove", async () => {
    const { a, calls } = actions({ out: JSON.stringify(HANDOFF_OK) });
    expect((await a.perform({ action: "handoff", repo: row.repo, folder: "nope" })).ok).toBe(false);
    expect((await a.perform({ action: "handoff", repo: "zzz", folder: row.folder })).ok).toBe(false);
    expect((await a.perform({ action: "handoff", repo: row.repo, folder: row.folder, note: "x".repeat(2001) })).ok).toBe(false);
    expect(calls).toEqual([]);
  });

  test("an answer in a shape it doesn't read is refused, not guessed", async () => {
    const { a } = actions({ out: JSON.stringify({ ...HANDOFF_OK, version: 2 }) });
    expect((await a.perform({ action: "handoff", repo: row.repo, folder: row.folder })).out).toContain("handoff JSON version 1");
  });
});

describe("continue: on the other machine", () => {
  test("the printed command is checked and rebuilt, the note as one option", () => {
    expect(continueArgs(HANDOFF_OK.command)).toEqual({ repo: "demo", args: ["new-ticket", "demo", "GH-12", "Widget", "--from-branch", "--note=Tests for the empty state are left."] });
    expect(continueArgs(HANDOFF_OK_QUICK.command)).toEqual({ repo: "demo", args: ["new-quick", "demo", "Tidy", "--from-branch", "--base", "PROJ-1-Platform"] });
    expect(continueArgs([...HANDOFF_OK_QUICK.command, "--agent", "opencode"])).toEqual({ repo: "demo", args: ["new-quick", "demo", "Tidy", "--from-branch", "--base", "PROJ-1-Platform", "--agent", "opencode"] });
    expect(continueArgs(["grove", "new-ticket", "demo", "PROJ-7", "--from-branch", "--note=a"])).toEqual({ repo: "demo", args: ["new-ticket", "demo", "PROJ-7", "--from-branch", "--note=a"] });
  });

  test("anything that isn't a hand-over is refused, never passed through", () => {
    const refused = [
      ["grove", "remove", "demo", "GH-12-Widget", "--force"],
      ["grove", "new-quick", "demo", "Tidy"], // no --from-branch
      ["grove", "new-quick", "demo", "Tidy", "--from-branch", "--close-holders"],
      ["grove", "new-quick", "demo", "a b", "--from-branch"],
      ["grove", "new-quick", "demo", "Tidy", "--from-branch", "--base", "../x"],
      ["grove", "new-quick", "demo", "Tidy", "--from-branch", "--agent", "sh -c x"],
      ["grove", "new-ticket", "demo", "x;y", "--from-branch"],
      ["sh", "-c", "x"],
      "grove new-quick demo Tidy --from-branch",
      [1, 2],
    ];
    for (const c of refused) expect(typeof continueArgs(c)).toBe("string");
  });

  test("runs in the grove only for a repo it has, inside herdr", async () => {
    const { a, calls } = actions({});
    const r = await a.perform({ action: "continue", command: HANDOFF_OK.command });
    expect(r.ok).toBe(true);
    expect(calls[0]).toEqual({ args: ["new-ticket", "demo", "GH-12", "Widget", "--from-branch", "--note=Tests for the empty state are left."], env: { HERDR_ENV: "1" } });
    const other = await a.perform({ action: "continue", command: ["grove", "new-quick", "elsewhere", "Tidy", "--from-branch"] });
    expect(other).toEqual({ ok: false, out: "elsewhere isn't a repo of this grove: add it here first (grove add-repo), then continue." });
    expect(calls.length).toBe(1);
  });
});

describe("handoff and continue light up per grove", () => {
  const SPECS: GroveSpec[] = parseGroves([{ id: "a", name: "Desk" }, { id: "b", name: "Box" }]);
  test("a grove without handoff refuses both before grove runs; one with it runs them", async () => {
    const calls: { grove: string; args: string[] }[] = [];
    const run = (spec: GroveSpec): RunGrove => async (args) => {
      if (args[0] === "board") return JSON.stringify({ ...GROVE_DOC, grove: spec.id === "a" ? GROVE_SELF_HANDOFF : GROVE_SELF });
      if (args[0] === "policy" && args.length === 1) return POLICY;
      calls.push({ grove: spec.id, args });
      return args[0] === "handoff" ? JSON.stringify(HANDOFF_OK) : "done\n";
    };
    const groves = new Groves(SPECS, { run, gh: async () => "[]", localMs: 10000, fullMs: 10000 });
    let last: GroveUpdate | null = null;
    const stop = groves.subscribe((u) => (last = u));
    for (let i = 0; i < 50 && !(last && (last as GroveUpdate).groves.every((g) => g.read || g.error)); i++) await Bun.sleep(10);
    stop();
    expect(last!.groves.map((g) => g.features.handoff.available)).toEqual([true, false]);
    const no = await groves.perform({ action: "continue", grove: "b", command: HANDOFF_OK.command });
    expect(no.ok).toBe(false);
    expect(no.out).toStartWith("Continuing work on another machine isn't available in Desk PC:");
    expect((await groves.perform({ action: "handoff", grove: "b", repo: row.repo, folder: row.folder })).ok).toBe(false);
    expect(calls).toEqual([]);
    const yes = await groves.perform({ action: "handoff", grove: "a", repo: row.repo, folder: row.folder });
    expect(yes.ok).toBe(true);
    expect(yes.handoff?.branch).toBe("GH-12-Widget");
  });
});
