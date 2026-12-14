// The schedules extension: it ticks grove's schedules on a clock, leaves a grove that already
// has its own runner alone, tells phones of a run that waits for an answer (once), relays
// approvals as grove words them, and a grove without `grove schedule` costs nothing.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { startBridge } from "../bridge/server";
import { readView, reason, schedules, type ScheduleNotice, type SchedulesExtension } from "../bridge/schedules";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

let fake: FakeHerdr;
beforeAll(async () => void (fake = await startFakeHerdr()));
afterAll(() => fake.close());

const APPROVAL = { run: 7, schedule: "nightly", question: "Open a PR?", since: 1790000000, repo: "acme-web", url: "" };
const ROW = { name: "nightly", repo: "acme-web", trigger: "cron 0 2 * * *", steps: ["quick", "ask=Open a PR?"], defined: "schedules.local.json", paused: false, lastRun: null, error: "", running: 0 };

/** A grove that answers `schedule ...` from a script, and keeps what it was asked. */
function fakeGrove(over: { rows?: unknown[]; approvals?: unknown[]; runner?: boolean; old?: boolean; version?: number } = {}) {
  const calls: string[][] = [];
  const g = { rows: over.rows ?? [ROW], approvals: over.approvals ?? [], runner: over.runner ?? false, old: over.old ?? false, version: over.version ?? 1, refuse: "" };
  const run = async (args: string[]) => {
    if (args[0] !== "schedule") return JSON.stringify(GROVE_DOC);
    calls.push(args);
    if (g.old) throw new Error("Command failed: grove schedule list --json\ngrove: error: argument <command>: invalid choice: 'schedule' (choose from 'new-ticket')");
    if (g.refuse) throw new Error(`Command failed: grove schedule\n${g.refuse}`);
    const [, action] = args;
    if (action === "list") return JSON.stringify({ version: g.version, schedules: g.rows, approvals: g.approvals, runner: g.runner, extra: "ignored" });
    if (action === "runs") return JSON.stringify({ version: 1, runs: [{ id: 7, schedule: "nightly", status: "waiting" }], approvals: g.approvals });
    if (action === "tick") return "nightly: fired (run #8)\n";
    if (action === "approve" || action === "deny") {
      if (args[2] !== "7") throw new Error(`Command failed: grove schedule ${action}\nRun #${args[2]} is not waiting for an answer.`);
      g.approvals = [];
      return `Run #7 ${action}d.`;
    }
    return "";
  };
  return { g, run, calls, ticks: () => calls.filter((c) => c[1] === "tick").length };
}

async function setup(grove: ReturnType<typeof fakeGrove>, cfg: Parameters<typeof schedules>[0] = {}) {
  const notices: ScheduleNotice[] = [];
  const logs: string[] = [];
  const log = console.log;
  console.log = (l: string) => void logs.push(String(l));
  let ext!: SchedulesExtension;
  const make = schedules({ seconds: 3600, notify: (n) => void notices.push(n), ...cfg });
  const b = startBridge({
    host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true,
    runGrove: grove.run,
    extensions: [(host) => (ext = make(host))],
  });
  await b.ready;
  const ws = new WebSocket(`ws://127.0.0.1:${b.server.port}/ws`);
  const msgs: any[] = [];
  ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
  await new Promise((r) => (ws.onopen = r));
  const ask = async (m: any) => {
    ws.send(JSON.stringify(m));
    for (let i = 0; i < 300; i++) {
      const j = msgs.findIndex((x) => x.id === m.id && x.t !== "bridge");
      if (j >= 0) return msgs.splice(j, 1)[0];
      await Bun.sleep(10);
    }
    throw new Error("timed out");
  };
  return { ext, notices, logs, ask, close: () => (ws.close(), b.stop(), (console.log = log)) };
}

describe("reading grove's JSON", () => {
  test("by the fields it knows, and refusing a contract it doesn't", () => {
    expect(readView(JSON.stringify({ version: 1, schedules: [ROW], approvals: [APPROVAL, { nope: 1 }], runner: true, more: 1 }))).toEqual({ schedules: [ROW], approvals: [APPROVAL], runner: true });
    expect(readView("{}")).toEqual({ schedules: [], approvals: [], runner: false });
    expect(readView("not json")).toMatch(/JSON/);
    expect(readView(JSON.stringify({ version: 2 }))).toMatch(/contract/);
  });
  test("a refusal is grove's last line", () => {
    expect(reason(new Error("Command failed: grove schedule approve 3\n\x1b[31mRun #3 is not waiting for an answer.\x1b[0m\n"))).toBe("Run #3 is not waiting for an answer.");
  });
});

describe("the clock", () => {
  test("ticks a grove with schedules, once per look, and says what fired", async () => {
    const grove = fakeGrove();
    const s = await setup(grove);
    try {
      await s.ext.look();
      expect(grove.ticks()).toBe(1);
      expect(s.logs.join("\n")).toContain("nightly: fired (run #8)");
      await s.ext.look();
      expect(grove.ticks()).toBe(2);
    } finally {
      s.close();
    }
  });

  test("doesn't tick a grove with no schedules, or one with its own runner", async () => {
    const none = fakeGrove({ rows: [] });
    const s1 = await setup(none);
    await s1.ext.look();
    s1.close();
    expect(none.ticks()).toBe(0);
    const watched = fakeGrove({ runner: true });
    const s2 = await setup(watched);
    await s2.ext.look();
    s2.close();
    expect(watched.ticks()).toBe(0);
  });

  test("an old grove without `schedule` is asked once, then left alone for a while", async () => {
    const old = fakeGrove({ old: true });
    const s = await setup(old);
    try {
      await s.ext.look();
      await s.ext.look();
      expect(old.calls.length).toBe(1);
      expect(s.logs.filter((l) => l.includes("no schedules yet")).length).toBe(1);
      const r = await s.ask({ t: "schedules.list", id: 1 });
      // An explicit ask always looks again, and says why it can't.
      expect(r.groves[0]).toMatchObject({ supported: false, error: expect.stringContaining("no schedules yet"), schedules: [], approvals: [] });
    } finally {
      s.close();
    }
  });

  test("a failing grove is told in the answer, not ticked, and doesn't stop the next look", async () => {
    const grove = fakeGrove();
    grove.g.refuse = "grove exploded";
    const s = await setup(grove);
    try {
      await s.ext.look();
      expect(grove.ticks()).toBe(0);
      expect((await s.ask({ t: "schedules.list", id: 2 })).groves[0].error).toBe("grove exploded");
      grove.g.refuse = "";
      await s.ext.look();
      expect(grove.ticks()).toBe(1);
    } finally {
      s.close();
    }
  });
});

describe("approvals", () => {
  test("a run waiting for an answer is told to phones once, and again if it comes back", async () => {
    const grove = fakeGrove({ approvals: [APPROVAL] });
    const s = await setup(grove);
    try {
      await s.ext.look();
      await s.ext.look();
      expect(s.notices.length).toBe(1);
      expect(s.notices[0]).toMatchObject({ kind: "waiting", what: "approval requested", grove: "local", title: "Approval needed: nightly", body: "Open a PR?", tag: "schedule:local:7" });
      grove.g.approvals = [];
      await s.ext.look();
      grove.g.approvals = [APPROVAL];
      await s.ext.look();
      expect(s.notices.length).toBe(2);
    } finally {
      s.close();
    }
  });

  test("lists schedules with their approvals, and runs", async () => {
    const grove = fakeGrove({ approvals: [APPROVAL] });
    const s = await setup(grove);
    try {
      const l = await s.ask({ t: "schedules.list", id: 3 });
      expect(l).toMatchObject({ t: "schedules", groves: [{ grove: "local", supported: true, error: "", runner: false, schedules: [ROW], approvals: [APPROVAL] }] });
      const r = await s.ask({ t: "schedules.runs", id: 4, name: "nightly" });
      expect(r).toMatchObject({ t: "schedules.runs", grove: "local", runs: [{ id: 7 }], approvals: [APPROVAL] });
      expect(grove.calls.find((c) => c[1] === "runs")).toEqual(["schedule", "runs", "nightly", "--json"]);
    } finally {
      s.close();
    }
  });

  test("approve and deny run grove's command; its refusal is passed on as it is", async () => {
    const grove = fakeGrove({ approvals: [APPROVAL] });
    const s = await setup(grove);
    try {
      expect(await s.ask({ t: "schedules.approve", id: 5, run: 9 })).toEqual({ t: "error", id: 5, message: "Run #9 is not waiting for an answer." });
      expect(await s.ask({ t: "schedules.approve", id: 6, run: 7, decision: "deny" })).toEqual({ t: "ok", id: 6 });
      expect(grove.calls.some((c) => c[1] === "deny" && c[2] === "7")).toBe(true);
      expect((await s.ask({ t: "schedules.list", id: 7 })).groves[0].approvals).toEqual([]);
    } finally {
      s.close();
    }
  });

  test("a bad ask is refused before grove is run", async () => {
    const grove = fakeGrove();
    const s = await setup(grove);
    try {
      for (const bad of [{ run: "7" }, { run: 0 }, { run: 1.5 }, { run: 7, decision: "maybe" }, { run: 7, grove: "other" }]) {
        const r = await s.ask({ t: "schedules.approve", id: 8, ...bad });
        expect(r.t).toBe("error");
      }
      expect((await s.ask({ t: "schedules.runs", id: 9, name: "" })).t).toBe("error");
      expect(grove.calls.filter((c) => ["approve", "deny"].includes(c[1])).length).toBe(0);
    } finally {
      s.close();
    }
  });
});
