// The schedules extension: grove's schedules (`grove schedule`) need something that runs all
// the time to fire them and to watch GitHub for their triggers, and the bridge already does.
// Every interval it asks each grove `grove schedule tick`, which fires what is due, polls the
// triggers and advances the runs; grove decides all of it, the bridge only keeps the clock and
// relays: `schedules.list`, `schedules.runs` and `schedules.approve` are `grove schedule
// list|runs|approve|deny --json` as they are, and a run that waits for the user's answer is
// told to paired phones like an agent that waits.
// See docs/bridge-protocol.md ("Schedules"). Nothing in the core imports this folder;
// bridge/main.ts adds it unless GM_SCHEDULES=off.
import type { BridgeExtension, BridgeHost, Conn } from "../extension";

/** What a phone's push needs to know of a run waiting for an answer: the shape of a mobile `Notice`. */
export interface ScheduleNotice {
  id: string;
  kind: "waiting";
  what: "approval requested";
  grove: string;
  groveName: string;
  title: string;
  body: string;
  tag: string;
  at: number;
}

export interface SchedulesConfig {
  /** `GM_SCHEDULES=off` turns it all off. */
  enabled?: boolean;
  /** Seconds between looks (GM_SCHEDULES_SECONDS, default 120: grove's own polling of GitHub). */
  seconds?: number;
  /** How long to wait before looking again at a grove that has no schedules command (default 30 minutes). */
  unsupportedSeconds?: number;
  /** How a notice reaches paired devices: the mobile extension's notifier, given by main.ts. */
  notify?: (n: ScheduleNotice) => void;
}

export function schedulesConfigFromEnv(env: Record<string, string | undefined> = process.env): SchedulesConfig {
  const n = Number(env.GM_SCHEDULES_SECONDS);
  return {
    enabled: !/^(off|0|false|no)$/i.test(env.GM_SCHEDULES ?? ""),
    // Never faster than every 15 s: each look runs a grove process, on a Pi among other agents.
    seconds: Number.isFinite(n) && n > 0 ? Math.max(15, n) : 120,
  };
}

/** One grove's schedules as last read: grove's `schedule list --json`, whatever else it says kept as it is. */
interface View {
  schedules: unknown[];
  approvals: Approval[];
  runner: boolean;
}

interface Approval {
  run: number;
  schedule?: string;
  question?: string;
  repo?: string;
  url?: string;
  since?: number;
}

interface GroveState {
  /** null: not asked yet. */
  supported: boolean | null;
  error: string;
  view: View;
  /** The approvals already told to phones. */
  told: Set<number>;
  /** When an unsupported grove is next asked about (ms). */
  retryAt: number;
}

const EMPTY: View = { schedules: [], approvals: [], runner: false };
const UNSUPPORTED = "This grove has no schedules yet (grove schedule): update grove.";
/** A tick may start agents; it gets time, but not forever. */
const TICK_MS = 5 * 60_000;

/** grove's one-line reason out of what a failed run says (its refusals go to stderr). */
export function reason(e: unknown): string {
  const text = String((e as any)?.stderr || (e as any)?.message || e)
    .replace(/\x1b\[[0-9;]*m/g, "")
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l && !/^Command failed:/.test(l));
  return (text[text.length - 1] || "grove failed").slice(0, 300);
}

/** Only an old grove lacks the command: argparse says "invalid choice". Anything else is an error to show, not a reason to stop. */
const noCommand = (why: string) => /invalid choice|unrecognized arguments|unknown command/i.test(why);

/** What grove's JSON says, read by the fields known; a document in another contract is refused. */
export function readView(out: string): View | string {
  let doc: any;
  try {
    doc = JSON.parse(out);
  } catch {
    return "grove schedule list --json didn't answer JSON.";
  }
  if (!doc || typeof doc !== "object" || (doc.version !== undefined && doc.version !== 1)) return "grove schedule answered in a contract this bridge doesn't read: update the bridge.";
  const approvals = (Array.isArray(doc.approvals) ? doc.approvals : []).filter((a: any) => a && Number.isInteger(a.run));
  return { schedules: Array.isArray(doc.schedules) ? doc.schedules : [], approvals, runner: doc.runner === true };
}

export interface SchedulesExtension extends BridgeExtension {
  /** One look at every grove, as the timer takes it (tests call it). */
  look(): Promise<void>;
}

export function schedules(cfg: SchedulesConfig = {}) {
  return (host: BridgeHost): SchedulesExtension => {
    const every = (cfg.seconds ?? 120) * 1000;
    const states = new Map<string, GroveState>();
    const stateOf = (id: string) => {
      let s = states.get(id);
      if (!s) states.set(id, (s = { supported: null, error: "", view: EMPTY, told: new Set(), retryAt: 0 }));
      return s;
    };
    // One grove command at a time per bridge: the timer's tick, a phone's answer and a refresh all write grove's runs.
    let chain: Promise<unknown> = Promise.resolve();
    const exclusive = <T>(fn: () => Promise<T>): Promise<T> => {
      const next = chain.then(fn, fn);
      chain = next.catch(() => {});
      return next;
    };
    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;

    /** Reads `grove schedule list --json` into the grove's state and tells phones of a new question. */
    const refresh = async (e: (typeof host.groves.entries)[number]): Promise<GroveState> => {
      const st = stateOf(e.spec.id);
      let out: string;
      try {
        out = await e.run(["schedule", "list", "--json"]);
      } catch (err) {
        const why = reason(err);
        if (noCommand(why)) {
          if (st.supported !== false) host.log(`schedules: ${e.spec.id}: ${UNSUPPORTED}`);
          Object.assign(st, { supported: false, error: UNSUPPORTED, view: EMPTY, retryAt: Date.now() + (cfg.unsupportedSeconds ?? 1800) * 1000 });
        } else {
          if (st.error !== why) host.log(`schedules: ${e.spec.id}: ${why}`);
          st.error = why;
        }
        return st;
      }
      const view = readView(out);
      if (typeof view === "string") {
        if (st.error !== view) host.log(`schedules: ${e.spec.id}: ${view}`);
        st.error = view;
        return st;
      }
      Object.assign(st, { supported: true, error: "", view });
      // A run waiting for an answer is told once; a restart tells it again, which a phone shows as the same notice (same tag).
      const open = new Set(view.approvals.map((a) => a.run));
      for (const a of view.approvals) {
        if (st.told.has(a.run)) continue;
        st.told.add(a.run);
        const name = host.groves.nameOf(e);
        cfg.notify?.({
          id: `schedule:${e.spec.id}:${a.run}`,
          kind: "waiting",
          what: "approval requested",
          grove: e.spec.id,
          groveName: name,
          title: `Approval needed: ${a.schedule || "a schedule"}`,
          body: String(a.question || "A scheduled run is waiting for your answer.").slice(0, 300),
          tag: `schedule:${e.spec.id}:${a.run}`,
          at: Date.now(),
        });
      }
      for (const r of [...st.told]) if (!open.has(r)) st.told.delete(r);
      return st;
    };

    /** One grove: look, and tick unless something else already does. */
    const lookAt = async (e: (typeof host.groves.entries)[number]) => {
      const st = stateOf(e.spec.id);
      if (st.supported === false && Date.now() < st.retryAt) return;
      await refresh(e);
      // Nothing to fire, or a `grove schedule tick --watch` of grove's own is running: don't both.
      if (!st.supported || st.error || !st.view.schedules.length || st.view.runner) return;
      try {
        const out = await e.run(["schedule", "tick"], { timeoutMs: TICK_MS });
        for (const line of out.split("\n")) if (line.trim() && !/^Nothing due/.test(line.trim())) host.log(`schedules: ${e.spec.id}: ${line.trim()}`);
      } catch (err) {
        host.log(`schedules: ${e.spec.id}: tick failed: ${reason(err)}`);
        return;
      }
      await refresh(e);
    };

    const look = () =>
      exclusive(async () => {
        for (const e of host.groves.entries) {
          try {
            await lookAt(e);
          } catch (err) {
            host.log(`schedules: ${e.spec.id}: ${reason(err)}`);
          }
        }
      });

    const loop = () => {
      if (stopped) return;
      timer = setTimeout(() => void look().finally(loop), every);
      timer.unref?.();
    };

    /** The groves an ask is for, or the reason it can't be picked. */
    const groves = (id: unknown) => {
      if (typeof id === "string" && id) {
        const e = host.groves.pick(id);
        return typeof e === "string" ? e : [e];
      }
      return host.groves.entries;
    };
    const fail = (conn: Conn, m: any, message: string) => conn.send({ t: "error", id: m.id, message });

    return {
      name: "schedules",
      look,
      // The messages are described in docs/bridge-protocol.md ("Schedules").
      messages: {
        "schedules.list": async (conn, m) => {
          const picked = groves(m.grove);
          if (typeof picked === "string") return fail(conn, m, picked);
          const rows = await exclusive(async () => {
            const out = [];
            for (const e of picked) {
              const st = await refresh(e);
              out.push({ grove: e.spec.id, name: host.groves.nameOf(e), supported: st.supported !== false, error: st.error, runner: st.view.runner, schedules: st.view.schedules, approvals: st.view.approvals });
            }
            return out;
          });
          conn.send({ t: "schedules", id: m.id, groves: rows });
        },
        "schedules.runs": async (conn, m) => {
          const e = host.groves.pick(m.grove);
          if (typeof e === "string") return fail(conn, m, e);
          if (m.name !== undefined && (typeof m.name !== "string" || !m.name)) return fail(conn, m, "name is a schedule's name");
          try {
            const out = await exclusive(() => e.run(["schedule", "runs", ...(m.name ? [m.name] : []), "--json"]));
            const doc = JSON.parse(out);
            conn.send({ t: "schedules.runs", id: m.id, grove: e.spec.id, runs: Array.isArray(doc?.runs) ? doc.runs : [], approvals: Array.isArray(doc?.approvals) ? doc.approvals : [] });
          } catch (err) {
            fail(conn, m, noCommand(reason(err)) ? UNSUPPORTED : reason(err));
          }
        },
        "schedules.approve": async (conn, m) => {
          const e = host.groves.pick(m.grove);
          if (typeof e === "string") return fail(conn, m, e);
          if (!Number.isInteger(m.run) || m.run < 1) return fail(conn, m, "run is the run's number");
          const decision = m.decision ?? "approve";
          if (decision !== "approve" && decision !== "deny") return fail(conn, m, 'decision is "approve" or "deny"');
          try {
            // grove checks the run is waiting; its refusal ("Run #3 is not waiting for an answer.") is passed on as it is.
            await exclusive(() => e.run(["schedule", decision, String(m.run)], { timeoutMs: TICK_MS }));
          } catch (err) {
            return fail(conn, m, noCommand(reason(err)) ? UNSUPPORTED : reason(err));
          }
          conn.send({ t: "ok", id: m.id });
          void exclusive(() => refresh(e)).catch(() => {});
        },
      },
      start: () => {
        if (cfg.enabled === false) return;
        host.log(`schedules: looking every ${Math.round(every / 1000)} s`);
        // The first look is soon, not at once: the bridge is still starting.
        timer = setTimeout(() => void look().finally(loop), Math.min(every, 10_000));
        timer.unref?.();
      },
      stop: () => {
        stopped = true;
        if (timer) clearTimeout(timer);
        timer = null;
      },
    };
  };
}
