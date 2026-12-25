// `grove failover` on a timer, so the bridge is the one thing that keeps it running: no second service.
// grove decides everything (whether failover is on, whether another sweep runs, what moves); the bridge
// only keeps the clock. A grove without "failover" in its config.json is asked once per look and left
// alone. The bridge never stops a sweep itself. Under systemd, though, a restart of the bridge's unit
// kills every process in its cgroup (KillMode=control-group, and every update restarts it), so on Linux
// with a user manager a sweep is started in a scope of its own (`systemd-run --user --scope`), outside
// the unit. Elsewhere (no systemd; Windows; macOS) a sweep is a plain child process: see the README.
// A move cut short anyway is settled, or restarted once, by grove's next sweep from the panes.
import { execFile } from "node:child_process";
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

/** A sweep may switch several sessions, each waiting for its agent to settle: it gets time, but not forever (a hung herdr). */
const SWEEP_MS = 60 * 60_000;

/** The systemd-run arguments that start `command` in a transient scope of the user manager, outside the caller's cgroup. */
export function scopeArgs(command: string[]): string[] {
  return ["--user", "--scope", "--quiet", "--collect", "--", ...command];
}

const execOut = (bin: string, args: string[], timeout: number) =>
  new Promise<string>((resolve, reject) => {
    const child = execFile(bin, args, { timeout, maxBuffer: 16 * 1024 * 1024 }, (err, stdout, stderr) => (err ? reject(Object.assign(err, { stdout, stderr })) : resolve(stdout)));
    child.stdin?.end();
  });

let scopeProbe: Promise<boolean> | null = null;
/** Whether a sweep can be started in its own scope here: Linux, systemd-run, and a user manager that answers (probed once). */
export function scopeAvailable(): Promise<boolean> {
  if (process.platform !== "linux") return Promise.resolve(false);
  return (scopeProbe ??= execOut("systemd-run", scopeArgs(["true"]), 15_000).then(() => true, () => false));
}

type Entry = Groves["entries"][number];
/** Starts one sweep of a grove and answers its output. Tests give their own. */
export type Launch = (e: Entry, args: string[]) => Promise<string>;

export const launchSweep: Launch = async (e, args) => {
  // A grove reached through another program (wsl.exe) is not on this machine's systemd.
  const direct = e.spec.command[0] !== "wsl.exe";
  if (direct && (await scopeAvailable())) return execOut("systemd-run", scopeArgs([...e.spec.command, ...args]), SWEEP_MS);
  return e.run(args, { timeoutMs: SWEEP_MS });
};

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

export function startFailover(groves: Pick<Groves, "entries">, cfg: FailoverConfig, log: (line: string) => void, launch: Launch = launchSweep): FailoverTimer {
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
          const out = await launch(e, ["failover", "--json"]);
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
