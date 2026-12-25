// The bridge's failover timer: it asks grove, it does not decide. A grove with no "failover" costs one
// status read; one already sweeping is left alone; a sweep is never cut short; a failing grove is said once.
import { describe, expect, test } from "bun:test";
import { failoverConfigFromEnv, launchSweep, scopeArgs, startFailover, type Launch } from "../bridge/failover";

type Script = { rules?: unknown[]; running?: boolean; status?: string; sweep?: string | Error };
function fakeGrove(s: Script = {}) {
  const calls: { args: string[]; opts?: { timeoutMs?: number } }[] = [];
  const run = async (args: string[], opts?: { timeoutMs?: number }) => {
    calls.push({ args, opts });
    if (args.includes("--status")) {
      if (s.status !== undefined) return s.status;
      return JSON.stringify({ rules: s.rules ?? [{ from: "claude", to: "agy" }], worktrees: {}, timeline: [], sweep: { running: s.running ?? false } });
    }
    if (s.sweep instanceof Error) throw s.sweep;
    return s.sweep ?? JSON.stringify({ failedOver: [], handedBack: [], stopped: [], unclear: [], errors: [] });
  };
  return { s, run, calls, sweeps: () => calls.filter((c) => !c.args.includes("--status")) };
}

// The sweep goes through the grove's own run here (the real launcher uses systemd-run where there is one).
const viaRun: Launch = (e, args) => e.run(args, { timeoutMs: 60 * 60_000 });

function start(g: ReturnType<typeof fakeGrove>[], cfg = { seconds: 3600 }) {
  const logs: string[] = [];
  const t = startFailover({ entries: g.map((x, i) => ({ spec: { id: `g${i}`, command: ["grove"] }, run: x.run }) as any) }, cfg, (l) => logs.push(l), viaRun);
  return { t, logs };
}

describe("the failover timer", () => {
  test("sweeps a grove whose config has failover, once per look", async () => {
    const g = fakeGrove({ sweep: JSON.stringify({ failedOver: ["demo/PROJ-5-Thing"], handedBack: [], stopped: [], errors: [] }) });
    const { t, logs } = start([g]);
    await t.look();
    t.stop();
    expect(g.sweeps().map((c) => c.args)).toEqual([["failover", "--json"]]);
    expect(logs.some((l) => l.includes("failed over: demo/PROJ-5-Thing"))).toBe(true);
  });

  test("a grove with no failover is asked its status and nothing more", async () => {
    const g = fakeGrove({ rules: [] });
    const { t, logs } = start([g]);
    await t.look();
    await t.look();
    t.stop();
    expect(g.sweeps()).toEqual([]);
    expect(logs.filter((l) => !l.includes("sweeping every"))).toEqual([]);
  });

  test("a grove that is already being swept is left alone", async () => {
    const g = fakeGrove({ running: true });
    const { t } = start([g]);
    await t.look();
    t.stop();
    expect(g.sweeps()).toEqual([]);
  });

  test("a sweep gets a long time and is never shorter than a sweep of several sessions", async () => {
    const g = fakeGrove();
    const { t } = start([g]);
    await t.look();
    t.stop();
    expect(g.sweeps()[0].opts?.timeoutMs).toBeGreaterThanOrEqual(10 * 60_000);
  });

  test("a failing grove is said once, then again when the reason changes; a good sweep clears it", async () => {
    const g = fakeGrove({ sweep: new Error("Command failed: grove failover\nherdr: unreadable") });
    const { t, logs } = start([g]);
    await t.look();
    await t.look();
    expect(logs.filter((l) => l.includes("herdr: unreadable")).length).toBe(1);
    g.s.sweep = new Error("Command failed: grove failover\nsomething else");
    await t.look();
    expect(logs.filter((l) => l.includes("something else")).length).toBe(1);
    g.s.sweep = undefined;
    await t.look();
    g.s.sweep = new Error("Command failed: grove failover\nsomething else");
    await t.look();
    t.stop();
    expect(logs.filter((l) => l.includes("something else")).length).toBe(2);
  });

  test("an old grove, or one that answers nonsense, costs a line and never stops the others", async () => {
    const old = fakeGrove({ status: "not json" });
    const good = fakeGrove();
    const { t, logs } = start([old, good]);
    await t.look();
    t.stop();
    expect(logs.some((l) => l.includes("g0") && l.includes("didn't answer JSON"))).toBe(true);
    expect(good.sweeps().length).toBe(1);
    const odd = fakeGrove({ status: JSON.stringify({ version: 9 }) });
    const r = start([odd]);
    await r.t.look();
    r.t.stop();
    expect(odd.sweeps()).toEqual([]);
  });

  test("a look still sweeping is not started again, and stop() cuts nothing short", async () => {
    let release!: () => void;
    const held = new Promise<void>((r) => (release = r));
    const g = fakeGrove();
    const run = g.run;
    g.run = (async (args: string[], opts?: any) => {
      if (!args.includes("--status")) await held;
      return run(args, opts);
    }) as any;
    const { t } = start([g]);
    const first = t.look();
    await new Promise((r) => setTimeout(r, 10));
    await t.look(); // returns at once: the first is still in its sweep
    t.stop();
    expect(g.calls.filter((c) => c.args.includes("--status")).length).toBe(1); // the second look never asked
    release();
    await first;
    expect(g.sweeps().length).toBe(1);
  });

  test("a sweep is started in a scope outside the caller's cgroup, with the grove's own command", () => {
    expect(scopeArgs(["grove", "failover", "--json"])).toEqual(["--user", "--scope", "--quiet", "--collect", "--", "grove", "failover", "--json"]);
    expect(scopeArgs(["uv", "run", "grove", "failover"]).slice(4)).toEqual(["--", "uv", "run", "grove", "failover"]);
  });

  test("a grove reached through wsl.exe is swept by its own run, never in a scope of this machine", async () => {
    const seen: { args: string[]; opts: any }[] = [];
    const e = { spec: { command: ["wsl.exe", "grove"] }, run: async (args: string[], opts: any) => (seen.push({ args, opts }), "swept") } as any;
    expect(await launchSweep(e, ["failover", "--json"])).toBe("swept");
    expect(seen.length).toBe(1);
    expect(seen[0].args).toEqual(["failover", "--json"]);
    expect(seen[0].opts.timeoutMs).toBeGreaterThan(0);
  });

  test("off by GM_FAILOVER=off, and never faster than every 15 seconds", async () => {
    expect(failoverConfigFromEnv({ GM_FAILOVER: "off" }).enabled).toBe(false);
    expect(failoverConfigFromEnv({}).seconds).toBe(60);
    expect(failoverConfigFromEnv({ GM_FAILOVER_SECONDS: "1" }).seconds).toBe(15);
    const g = fakeGrove();
    const { t, logs } = start([g], { seconds: 3600, enabled: false } as any);
    t.stop();
    expect(logs).toEqual([]);
  });
});
