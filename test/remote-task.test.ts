import { describe, expect, test } from "bun:test";
import { Groves, parseGroves } from "../bridge/groves";
import { planTask, RESULT_MARK, streamTask, trackTask, type StreamGrove } from "../bridge/remote-task";

const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const POLICY = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECTPUSH  AUTOREVIEW  TICKETSFOLDER\napp  x  work  none  quick  false  false  -\n";
const file = (o: object) => `${RESULT_MARK}grove-file ${JSON.stringify(o)}\n`;
const end = (o: object) => `${RESULT_MARK}grove-end ${JSON.stringify(o)}\n`;

/** A grove that prints these chunks, then ends the way it is told. */
function fake(chunks: string[], code: number | null = 0, stderr = ""): StreamGrove & { calls: string[][]; killed: number } {
  const f = ((args, on) => {
    f.calls.push(args);
    for (const c of chunks) on.chunk(c);
    return { done: Promise.resolve({ code, stderr }), kill: () => void f.killed++ };
  }) as StreamGrove & { calls: string[][]; killed: number };
  f.calls = [];
  f.killed = 0;
  return f;
}
const flush = () => new Promise((r) => setTimeout(r, 5));

describe("task.run: what is asked", () => {
  test("becomes one grove remote-task, options first, the task's arguments after --", () => {
    expect(planTask({ repo: "app", commit: COMMIT, name: "build", args: ["-j8", "--verbose"], outputs: ["out/Image"], branch: "GH-1-X" })).toEqual({
      args: ["remote-task", "--output=out/Image", "--branch=GH-1-X", "app", COMMIT, "build", "--", "-j8", "--verbose"],
    });
    expect(planTask({ repo: "app", commit: COMMIT, name: "build" })).toEqual({ args: ["remote-task", "app", COMMIT, "build", "--"] });
  });

  test("refuses what does not fit, running nothing", () => {
    const ok = { repo: "app", commit: COMMIT, name: "build" };
    for (const bad of [
      { repo: "../x" }, { commit: "abc" }, { commit: COMMIT.toUpperCase() }, { name: "a b" }, { name: "-rf" },
      { args: "x" }, { args: [1] }, { args: Array(33).fill("x") }, { args: ["a\0b"] },
      { outputs: ["../x"] }, { outputs: ["/etc/passwd"] }, { outputs: ["a\\b"] }, { outputs: ["c:x"] }, { outputs: ["a/../b"] }, { outputs: [""] }, { outputs: Array(33).fill("x") },
      { branch: "a..b" },
    ])
      expect(typeof planTask({ ...ok, ...bad })).toBe("string");
  });
});

describe("task.run: what comes back", () => {
  test("output as it comes, files, then one end", async () => {
    const got: any[] = [];
    const g = fake(["CC a.o\nCC b", ".o\n", file({ path: "out/Image", offset: 0, size: 2, data: "aGk=", last: true }), end({ code: 0, missing: [] })]);
    streamTask("7", g, ["remote-task"], (m) => got.push(m));
    await flush();
    expect(got).toEqual([
      { t: "task.out", id: "7", text: "CC a.o\n" },
      { t: "task.out", id: "7", text: "CC b" }, // a line so far is shown at once
      { t: "task.out", id: "7", text: ".o\n" },
      { t: "task.file", id: "7", path: "out/Image", offset: 0, size: 2, data: "aGk=", last: true },
      { t: "task.end", id: "7", ok: true, code: 0 },
    ]);
  });

  test("a result line split across chunks is read whole", async () => {
    const got: any[] = [];
    const line = file({ path: "x", offset: 0, size: 1, data: "eA==", last: true });
    streamTask("1", fake([line.slice(0, 9), line.slice(9), end({ code: 0 })]), [], (m) => got.push(m));
    await flush();
    expect(got.map((m) => m.t)).toEqual(["task.file", "task.end"]);
  });

  test("a failed task, and an output it did not make, are not ok, with why", async () => {
    const got: any[] = [];
    streamTask("1", fake([end({ code: 2, missing: [] })]), [], (m) => got.push(m));
    streamTask("2", fake([end({ code: 0, missing: ["out/Image"] })]), [], (m) => got.push(m));
    await flush();
    expect(got[0]).toEqual({ t: "task.end", id: "1", ok: false, code: 2 });
    expect(got[1]).toMatchObject({ t: "task.end", id: "2", ok: false, missing: ["out/Image"], message: "The task did not make: out/Image" });
  });

  test("a grove that ends with no result says what it printed on stderr", async () => {
    const got: any[] = [];
    streamTask("1", fake([], 2, "grove: error: argument command: invalid choice: 'remote-task'\n"), [], (m) => got.push(m));
    await flush();
    expect(got).toEqual([{ t: "task.end", id: "1", ok: false, code: 2, message: "grove: error: argument command: invalid choice: 'remote-task'" }]);
  });

  test("stopping kills grove and sends no end", async () => {
    const got: any[] = [];
    const g = fake([]);
    const stop = streamTask("1", g, [], (m) => got.push(m));
    stop();
    await flush();
    expect(g.killed).toBe(1);
    expect(got).toEqual([]);
  });
});

describe("task.run: in a grove", () => {
  const groves = (stream: StreamGrove) => new Groves(parseGroves([{ id: "local" }]), { run: () => async (args) => (args[0] === "policy" ? POLICY : "{}"), stream: () => stream });

  test("runs for a repo the grove lists, and a repo it doesn't is refused", async () => {
    const g = fake([end({ code: 0 })]);
    const got: any[] = [];
    groves(g).startTask({ id: "1", repo: "app", commit: COMMIT, name: "build" }, (m) => got.push(m));
    groves(g).startTask({ id: "2", repo: "other", commit: COMMIT, name: "build" }, (m) => got.push(m));
    await flush();
    expect(g.calls).toEqual([["remote-task", "app", COMMIT, "build", "--"]]);
    expect(got.sort((a, b) => a.id.localeCompare(b.id))).toEqual([{ t: "task.end", id: "1", ok: true, code: 0 }, { t: "task.end", id: "2", ok: false, message: "Unknown repo." }]);
  });

  test("refuses a field that doesn't fit, and a third at once; stopping frees its place", async () => {
    const hung: StreamGrove = () => ({ done: new Promise(() => {}), kill: () => {} });
    const gr = groves(hung);
    const got: any[] = [];
    const emit = (m: object) => got.push(m);
    gr.startTask({ id: "0", repo: "app", commit: "nope", name: "build" }, emit);
    const a = gr.startTask({ id: "1", repo: "app", commit: COMMIT, name: "build" }, emit);
    gr.startTask({ id: "2", repo: "app", commit: COMMIT, name: "build" }, emit);
    gr.startTask({ id: "3", repo: "app", commit: COMMIT, name: "build" }, emit);
    await flush();
    expect(got.map((m) => [m.id, m.ok])).toEqual([["0", false], ["3", false]]);
    expect(got[1].message).toContain("2 tasks");
    a();
    gr.startTask({ id: "4", repo: "app", commit: COMMIT, name: "build" }, emit);
    await flush();
    expect(got.length).toBe(2); // 4 is running, not refused
  });
});

describe("task.run: what a connection keeps", () => {
  test("a run's stop function is kept only while it runs, a refusal's never", () => {
    const tasks = new Set<() => void>();
    const sent: any[] = [];
    let finish: () => void = () => {};
    trackTask(tasks, (emit) => { finish = () => emit({ t: "task.end", id: "1", ok: true }); return () => {}; }, (m) => sent.push(m));
    expect(tasks.size).toBe(1);
    finish();
    expect(tasks.size).toBe(0);
    trackTask(tasks, (emit) => { emit({ t: "task.end", id: "2", ok: false, message: "no" }); return () => {}; }, (m) => sent.push(m));
    expect(tasks.size).toBe(0);
    expect(sent.map((m) => m.id)).toEqual(["1", "2"]);
  });
});
