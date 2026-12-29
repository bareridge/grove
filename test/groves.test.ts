import { describe, expect, test } from "bun:test";
import { execGrove, type RunGrove, type RunOptions } from "../bridge/grove";
import { Groves, grovesFromEnv, parseGroves, wslCommand, type GroveSpec, type GroveUpdate } from "../bridge/groves";
import { ASSUMED } from "../bridge/grove";
import { GROVE_DOC, GROVE_DOC_B, GROVE_SELF, GROVE_SELF_BARE } from "./grove-fixture";

const POLICY = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECTPUSH  AUTOREVIEW  TICKETSFOLDER\ndemo  x  work  github:me/demo  quick  false  false  -\n";
const SPECS: GroveSpec[] = parseGroves([
  { id: "a", name: "Desk" },
  { id: "b", name: "Box", wsl: true },
]);

/** Two fake groves: each answers its reads and records every other call as its own. */
function two(o: { failB?: string } = {}) {
  const calls: { grove: string; args: string[]; opts?: RunOptions }[] = [];
  const run = (spec: GroveSpec): RunGrove => async (args, opts) => {
    if (args[0] === "board") {
      if (spec.id === "b" && o.failB) throw new Error(o.failB);
      return JSON.stringify(spec.id === "a" ? GROVE_DOC : GROVE_DOC_B);
    }
    if (args[0] === "policy" && args.length === 1) return POLICY;
    calls.push({ grove: spec.id, args, opts });
    return "done\n";
  };
  const groves = new Groves(SPECS, { run, gh: async () => "[]", localMs: 10000, fullMs: 10000 });
  return { groves, calls };
}

/** Subscribes, waits for both groves to answer, and returns the merged update. */
async function watch(groves: Groves): Promise<{ last: GroveUpdate; stop: () => void }> {
  let last: GroveUpdate | null = null;
  const stop = groves.subscribe((u) => (last = u));
  for (let i = 0; i < 50 && !(last && (last as GroveUpdate).groves.every((g) => g.read || g.error)); i++) await Bun.sleep(10);
  return { last: last!, stop };
}

describe("the groves setting", () => {
  test("unset, it is one grove, the local grove command (or GM_GROVE), as before", () => {
    expect(grovesFromEnv({})).toEqual({ specs: [{ id: "local", name: "", command: ["grove"], herdr: "bridge", wsl: null, color: "" }], error: "" });
    expect(grovesFromEnv({ GM_GROVE: "/opt/grove" }).specs[0].command).toEqual(["/opt/grove"]);
  });

  test("a JSON list: ids, names, a command, and WSL's grove started in its home with grove on PATH", () => {
    const { specs, error } = grovesFromEnv({ GM_GROVES: '[{"id":"windows","name":"Windows"},{"id":"wsl","name":"WSL","wsl":true},{"id":"x","command":["/usr/bin/grove2"],"color":"#112233"}]' });
    expect(error).toBe("");
    expect(specs.map((s) => [s.id, s.name, s.herdr, s.wsl, s.color])).toEqual([["windows", "Windows", "bridge", null, ""], ["wsl", "WSL", "wsl", "", ""], ["x", "", "bridge", null, "#112233"]]);
    expect(specs[1].command).toEqual(["wsl.exe", "--cd", "~", "-e", "bash", "-lc", 'exec grove "$@"', "grove"]);
    expect(wslCommand("Ubuntu").slice(0, 3)).toEqual(["wsl.exe", "-d", "Ubuntu"]);
    // A WSL grove that does share the bridge's herdr can say so, or that it has none to show.
    expect(parseGroves([{ id: "w", wsl: true, herdr: true }])[0].herdr).toBe("bridge");
    expect(parseGroves([{ id: "w", wsl: "Debian", herdr: false }])[0]).toMatchObject({ herdr: "none", wsl: "Debian" });
    expect(parseGroves([{ id: "w", wsl: "Debian", herdr: "wsl" }])[0]).toMatchObject({ herdr: "wsl", wsl: "Debian" });
  });

  test("a bad setting is ignored with its reason, and the bridge keeps its one local grove", () => {
    for (const bad of ["not json", "[]", '[{"id":"a"},{"id":"A"}]', '[{"id":"a b"}]', '[{"id":"a","wsl":true,"command":["x"]}]', '[{"id":"a","command":"grove"}]', '[{"id":"a","wsl":"bad name;"}]', '[{"id":"a","herdr":"wsl"}]', '[{"id":"a","wsl":true,"herdr":"ssh"}]']) {
      const r = grovesFromEnv({ GM_GROVES: bad });
      expect(r.specs.map((s) => s.id)).toEqual(["local"]);
      expect(r.error).toStartWith("GM_GROVES ignored:");
    }
  });
});

describe("two groves behind one bridge", () => {
  test("the boards merge: rows carry their grove, ids are unique across groves, and each grove has its name", async () => {
    const { groves } = two();
    const { last, stop } = await watch(groves);
    stop();
    const rows = last.board!.rows;
    expect(rows.map((r) => [r.grove, r.repo, r.folder])).toEqual([["a", "demo", "quick-Thing"], ["b", "demo", "quick-Other"]]);
    expect(new Set(rows.map((r) => r.id)).size).toBe(2);
    expect(rows[0].id).toStartWith("a\0");
    // The second grove names itself in its board; the first has only the configured name.
    expect(last.groves.map((g) => [g.id, g.name, g.error])).toEqual([["a", "Desk", ""], ["b", "Linux box", ""]]);
    // b has its own herdr: its "w1" is not the bridge's "w1", so it is keyed by its grove, as
    // that herdr's panes are (herdrs.ts). a's shares the bridge's herdr and keeps its id.
    expect(rows.map((r) => r.workspace)).toEqual(["w1", "b/w1"]);
    expect(last.groves.map((g) => [g.id, g.herdr, g.herdrError])).toEqual([["a", true, ""], ["b", true, ""]]);
    expect(last.board!.reviews.map((r) => [r.grove, r.number])).toEqual([["b", 3]]);
  });

  test("a helper's pane is named as its grove's panes are", async () => {
    const helpers = [{ name: "one", agent: "claude", pane: "w1:p3" }];
    const doc = { ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], helpers }] };
    const groves = new Groves(SPECS, { run: () => async () => JSON.stringify(doc), gh: async () => "[]", localMs: 10000, fullMs: 10000 });
    const { last, stop } = await watch(groves);
    stop();
    expect(last.board!.rows.map((r) => r.helpers![0].pane)).toEqual(["w1:p3", "b/w1:p3"]);
  });

  test("the same row id in both groves stays two rows", async () => {
    const run = (spec: GroveSpec): RunGrove => async () => JSON.stringify({ ...GROVE_DOC, grove: { name: spec.id.toUpperCase() } });
    const groves = new Groves(SPECS, { run, localMs: 10000, fullMs: 10000 });
    const { last, stop } = await watch(groves);
    stop();
    expect(last.board!.rows.map((r) => r.id)).toEqual([`a\0${GROVE_DOC.rows[0].id}`, `b\0${GROVE_DOC.rows[0].id}`]);
  });

  test("worktreePaths follows the background reads, with no phone watching", async () => {
    const { groves } = two();
    expect(groves.worktreePaths()).toBeNull(); // nothing read yet
    const stop = groves.watch(() => {}, { fullMs: 10000, localMs: 0 });
    for (let i = 0; i < 50 && !groves.worktreePaths(); i++) await Bun.sleep(10);
    stop();
    expect(groves.worktreePaths()).toEqual([...GROVE_DOC.rows, ...GROVE_DOC_B.rows].map((r) => r.path));
  });

  test("a grove that can't be read shows as unavailable with its reason, and the other keeps working", async () => {
    const { groves, calls } = two({ failB: "wsl.exe: no distro" });
    const { last, stop } = await watch(groves);
    expect(last.board!.rows.map((r) => r.grove)).toEqual(["a"]);
    expect(last.groves[1]).toMatchObject({ id: "b", name: "Box", read: false });
    expect(last.groves[1].error).toContain("wsl.exe: no distro");
    expect(last.error).toBeUndefined();
    expect((await groves.perform({ action: "close", grove: "a", repo: "demo", folder: "quick-Thing" })).ok).toBe(true);
    expect(calls.map((c) => c.grove)).toEqual(["a"]);
    stop();
  });

  test("when no grove can be read, the error names each", async () => {
    const run = (spec: GroveSpec): RunGrove => async () => {
      throw new Error(`${spec.id} broke`);
    };
    const groves = new Groves(SPECS, { run, localMs: 10000, fullMs: 10000 });
    const { last, stop } = await watch(groves);
    stop();
    expect(last.board).toBeNull();
    expect(last.error).toContain("Desk: grove board failed: a broke");
    expect(last.error).toContain("Box: grove board failed: b broke");
  });

  test("an action on a grove-B row runs grove B; a folder only grove A has is refused for grove B", async () => {
    const { groves, calls } = two();
    const { stop } = await watch(groves);
    expect((await groves.perform({ action: "remove", grove: "b", repo: "demo", folder: "quick-Other" })).ok).toBe(true);
    expect(calls.at(-1)).toMatchObject({ grove: "b", args: ["remove", "demo", "quick-Other"] });
    const refused = await groves.perform({ action: "remove", grove: "b", repo: "demo", folder: "quick-Thing" });
    expect(refused).toEqual({ ok: false, out: "That worktree isn't on the board." });
    expect((await groves.perform({ action: "open", grove: "a", repo: "demo", folder: "quick-Thing" })).ok).toBe(true);
    expect(calls.map((c) => c.grove)).toEqual(["b", "a"]);
    stop();
  });

  test("with more than one grove, an action must say which; an unknown grove is refused", async () => {
    const { groves, calls } = two();
    const { stop } = await watch(groves);
    expect((await groves.perform({ action: "new-quick", repo: "demo", name: "X" })).out).toStartWith("Which grove?");
    expect((await groves.perform({ action: "new-quick", grove: "zzz", repo: "demo", name: "X" })).ok).toBe(false);
    expect((await groves.perform({ action: "new-quick", grove: "b", repo: "demo", name: "X" })).ok).toBe(true);
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ grove: "b", args: ["new-quick", "demo", "X"] });
    stop();
  });

  test("Clean up with no grove named runs in each grove, and says which said what", async () => {
    const run = (spec: GroveSpec): RunGrove => async (args) => (args[0] === "board" ? JSON.stringify({ ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], state: "done" }] }) : "");
    const groves = new Groves(SPECS, { run, localMs: 10000, fullMs: 10000 });
    const { stop } = await watch(groves);
    const r = await groves.perform({ action: "prune" });
    stop();
    expect(r.out).toBe("Desk: Removed 1 of 1.\nBox: Removed 1 of 1.");
  });

  test("tickets and repos are tagged with their grove; a single grove needs no grove named", async () => {
    const { groves } = two();
    const repos = await groves.repos(false);
    expect(repos.repos.map((r) => [r.grove, r.name])).toEqual([["a", "demo"], ["b", "demo"]]);
    expect((await groves.repos(false, "b")).repos.map((r) => r.grove)).toEqual(["b"]);
    const t = await groves.tickets(false);
    expect(t.repos).toEqual([{ grove: "a", name: "demo" }, { grove: "b", name: "demo" }]);

    const one = new Groves([SPECS[0]], { run: () => async (args) => (args[0] === "policy" ? POLICY : JSON.stringify(GROVE_DOC)) });
    expect(one.pick(undefined)).not.toBeTypeOf("string");
  });
});

/** Two fake groves whose boards carry the given `grove` objects (undefined: none, an older grove). */
function withSelves(a: unknown, b: unknown, epicRows = true) {
  const calls: { grove: string; args: string[] }[] = [];
  // Each grove has an epic's integration branch on its board.
  const epicRow = { ...GROVE_DOC.rows[0], id: "demo\0/dev/demo/PROJ-2-Branch", folder: "PROJ-2-Branch", epic: "PROJ-1", epic_branch: true };
  const doc = (self: unknown) => ({ ...GROVE_DOC, ...(self === undefined ? {} : { grove: self }), rows: epicRows ? [epicRow] : GROVE_DOC.rows });
  const run = (spec: GroveSpec): RunGrove => async (args) => {
    if (args[0] === "board") return JSON.stringify(doc(spec.id === "a" ? a : b));
    if (args[0] === "policy" && args.length === 1) return POLICY;
    calls.push({ grove: spec.id, args });
    if (args[0] === "epic" && args.includes("--json")) return JSON.stringify({ epic: "PROJ-1", rows: [{ key: "PROJ-3", status: "Backlog", worktrees: [] }], open: ["PROJ-3"] });
    return "done\n";
  };
  return { groves: new Groves(SPECS, { run, gh: async () => "[]", localMs: 10000, fullMs: 10000 }), calls };
}

describe("features light up per grove", () => {
  test("each grove's features reach the app with its row of groves", async () => {
    const { groves } = withSelves(GROVE_SELF, GROVE_SELF_BARE);
    const { last, stop } = await watch(groves);
    stop();
    const [a, b] = last.groves;
    expect(a.features.epics.available).toBe(true);
    expect(a.features.trackers).toEqual(["github", "jira", "none"]);
    expect(b.features.epics).toEqual({ available: false, why: "no JIRA_EMAIL / JIRA_API_TOKEN" });
    expect(b.features.trackers).toEqual(["github", "none"]);
    expect(b.features.serve.available).toBe(false);
    // The grove's own name, from its grove object.
    expect(last.groves.map((g) => g.name)).toEqual(["Desk PC", "Linux box"]);
  });

  test("an older grove with no grove object: everything assumed, exactly as before", async () => {
    const { groves, calls } = withSelves(undefined, GROVE_SELF_BARE);
    const { last, stop } = await watch(groves);
    expect(last.groves[0]).toMatchObject({ name: "Desk", error: "", unsupported: false, features: ASSUMED });
    // Its epic reads and moves as before.
    expect((await groves.epic("a", "PROJ-1", 0)).epic).toBe("PROJ-1");
    expect((await groves.perform({ action: "epic-start", grove: "a", epic: "PROJ-1", key: "PROJ-3" })).ok).toBe(true);
    expect(calls.map((c) => [c.grove, c.args[0]])).toEqual([["a", "epic"], ["a", "epic"]]);
    stop();
  });

  test("a grove without epics: its epic isn't read and its steps aren't moved, with grove's reason; the other grove's are", async () => {
    const { groves, calls } = withSelves(GROVE_SELF, GROVE_SELF_BARE);
    const { stop } = await watch(groves);
    await expect(groves.epic("b", "PROJ-1", 0)).rejects.toThrow("Epics aren't available in Linux box: no JIRA_EMAIL / JIRA_API_TOKEN");
    expect(await groves.perform({ action: "epic-start", grove: "b", epic: "PROJ-1", key: "PROJ-3" })).toEqual({ ok: false, out: "Epics aren't available in Linux box: no JIRA_EMAIL / JIRA_API_TOKEN" });
    expect(calls.filter((c) => c.grove === "b")).toEqual([]);
    expect((await groves.epic("a", "PROJ-1", 0)).epic).toBe("PROJ-1");
    expect((await groves.perform({ action: "epic-start", grove: "a", epic: "PROJ-1", key: "PROJ-3" })).ok).toBe(true);
    // Everything else still runs in the grove without epics.
    expect((await groves.perform({ action: "close", grove: "b", repo: "demo", folder: "PROJ-2-Branch" })).ok).toBe(true);
    stop();
  });

  test("a grove speaking a board contract the bridge doesn't read is unsupported: its reason shows, its rows, tickets and actions don't", async () => {
    const { groves, calls } = withSelves(GROVE_SELF, { ...GROVE_SELF_BARE, contracts: { board: 2, epic: 1, info: 1 } }, false);
    const { last, stop } = await watch(groves);
    expect(last.board!.rows.map((r) => r.grove)).toEqual(["a"]);
    expect(last.groves[1]).toMatchObject({ id: "b", name: "Linux box", read: false, unsupported: true });
    expect(last.groves[1].error).toStartWith("grove's board JSON is version 2, and this app reads version 1");
    const t = await groves.tickets(false);
    expect(t.repos.map((r) => r.grove)).toEqual(["a"]);
    expect(t.errors.join()).toContain("Linux box: grove's board JSON is version 2");
    expect((await groves.repos(false)).repos.map((r) => r.grove)).toEqual(["a"]);
    expect((await groves.perform({ action: "new-quick", grove: "b", repo: "demo", name: "X" })).ok).toBe(false);
    expect(calls).toEqual([]);
    stop();
  });
});

describe("running a grove", () => {
  test("its command comes first, every argument reaches it as is, and stdin is closed (wsl.exe waits for that)", async () => {
    const run = execGrove(["sh", "-c", 'cat; printf "%s|" "$@"', "grove"]);
    expect(await run(["a b", 'c"d', "$HOME", "--x=1; ls"])).toBe('a b|c"d|$HOME|--x=1; ls|');
  });
});
