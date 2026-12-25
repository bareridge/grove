// `grove failover` on a timer, so the bridge is the one thing that keeps it running: no second service.
// grove decides everything (whether failover is on, whether another sweep runs, what moves); the bridge
// only keeps the clock. A grove without "failover" in its config.json is asked once per look and left
// alone. A sweep is never stopped from here: a bridge that stops or restarts leaves a running one to
// finish (grove's lock keeps the next one away), and grove settles a move cut short from the panes.
import type { Groves } from "./groves";

export interface FailoverConfig {
  /** `GM_FAILOVER=off` turns it off. */
  enabled?: boolean;
  /** Seconds between sweeps (GM_FAILOVER_SECONDS, default 60, never under 15: each one runs a grove process). */
  seconds?: number;
}

export function failoverConfigFromEnv(env: Record<string, string | undefined> = process.env): FailoverConfig {
  const n = Number(env.GM_FAILOVER_SECONDS);
  return {
    enabled: !/^(off|0|false|no)$/i.test(env.GM_FAILOVER ?? ""),
    seconds: Number.isFinite(n) && n > 0 ? Math.max(15, n) : 60,
  };
}

/** A sweep may switch several sessions, each waiting for its agent to settle: it gets time, but not forever. */
const SWEEP_MS = 15 * 60_000;

function why(e: unknown): string {
  const lines = String((e as any)?.stderr || (e as any)?.message || e)
    .replace(/\x1b\[[0-9;]*m/g, "")
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l && !/^Command failed:/.test(l));
  return (lines[lines.length - 1] || "grove failed").slice(0, 300);
}

export interface FailoverTimer {
  /** One look at every grove, as the timer takes it (tests call it). */
  look(): Promise<void>;
  stop(): void;
}

export function startFailover(groves: Pick<Groves, "entries">, cfg: FailoverConfig, log: (line: string) => void): FailoverTimer {
  const every = (cfg.seconds ?? 60) * 1000;
  const said = new Map<string, string>();
  const say = (id: string, line: string) => {
    if (said.get(id) === line) return; // a problem that stays is said once
    said.set(id, line);
    log(`failover: ${id}: ${line}`);
  };
  let looking = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let stopped = false;

  const look = async () => {
    if (looking) return; // the last look is still sweeping
    looking = true;
    try {
      for (const e of groves.entries) {
        const id = e.spec.id;
        try {
          let status: any;
          try {
            status = JSON.parse(await e.run(["failover", "--status", "--json"]));
          } catch (err) {
            if (!(err instanceof SyntaxError)) throw err;
            say(id, "grove failover --status --json didn't answer JSON");
            continue;
          }
          // Off (no "failover" in config.json) or not a grove with failover: nothing to do, nothing to say.
          if (!Array.isArray(status?.rules) || status.rules.length === 0) continue;
          // Someone else is sweeping now (a `grove failover --watch`, or the last look): the lock would say the same.
          if (status.sweep?.running === true) continue;
          const out = await e.run(["failover", "--json"], { timeoutMs: SWEEP_MS });
          said.delete(id);
          let res: any = {};
          try {
            res = JSON.parse(out.trim().split("\n").pop() || "{}");
          } catch {}
          for (const [key, text] of [["failedOver", "failed over"], ["handedBack", "handed back"], ["stopped", "limited again, left alone"]] as const)
            if (Array.isArray(res[key]) && res[key].length) log(`failover: ${id}: ${text}: ${res[key].join(", ")}`);
        } catch (err) {
          say(id, why(err));
        }
      }
    } finally {
      looking = false;
    }
  };

  const loop = () => {
    if (stopped) return;
    timer = setTimeout(() => void look().finally(loop), every);
    timer.unref?.();
  };
  if (cfg.enabled !== false) {
    log(`failover: sweeping every ${Math.round(every / 1000)} s when config.json has "failover"`);
    // The first look is soon, not at once: the bridge is still starting.
    timer = setTimeout(() => void look().finally(loop), Math.min(every, 20_000));
    timer.unref?.();
  }
  return {
    look,
    stop: () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      timer = null;
    },
  };
}
