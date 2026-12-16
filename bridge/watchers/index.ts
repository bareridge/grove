// The watchers extension: runs agent-notify's 24/7 watchers (GitHub PR, workflow,
// branch, and HTTP health checks) on the bridge's machine instead of GitHub Actions,
// delivering alerts through the mobile notifier (or grove notify) and exposing a
// grove plugin (contract 1) for status and sub/unsub/list/check/add/remove/command.
// Nothing in the core imports this folder; bridge/main.ts adds it unless GM_WATCHERS=off.
import { hostname } from "node:os";
import type { BridgeExtension, BridgeHost } from "../extension";
import { alertToNotice, alertViaGroveNotify, runCycle, type Alert, type Fetch, type WatcherNotice } from "./engine";
import { loadMonitors, loadState, saveState, watchersPaths } from "./store";

export * from "./store";
export * from "./engine";
export * from "./plugin";

export interface WatchersConfig {
  /** `GM_WATCHERS=off` turns it off. */
  enabled?: boolean;
  /** Path to monitors.json (GM_WATCHERS_FILE or GM_WATCHERS_DIR/monitors.json). */
  monitorsFile?: string;
  /** Path to state.json (GM_WATCHERS_STATE or GM_WATCHERS_DIR/state.json). */
  stateFile?: string;
  /** Seconds between checks (GM_WATCHERS_SECONDS, default 900, min 30). */
  seconds?: number;
  /** GitHub API token (GITHUB_TOKEN or GH_TOKEN). */
  githubToken?: string;
  /** Custom fetch for testing. */
  fetch?: Fetch;
  /** How a notice reaches paired devices: the mobile extension's notifier, given by main.ts. */
  notify?: (n: WatcherNotice) => void;
  /** Fall back to `grove notify` when `notify` is not provided. */
  useGroveNotify?: boolean;
  /** Custom grove binary for `useGroveNotify`. */
  groveBin?: string;
}

export function watchersConfigFromEnv(env: Record<string, string | undefined> = process.env): WatchersConfig {
  const paths = watchersPaths(env);
  const n = Number(env.GM_WATCHERS_SECONDS);
  return {
    enabled: !/^(off|0|false|no)$/i.test(env.GM_WATCHERS ?? ""),
    monitorsFile: paths.monitorsFile,
    stateFile: paths.stateFile,
    seconds: Number.isFinite(n) && n > 0 ? Math.max(30, n) : 900,
    githubToken: env.GITHUB_TOKEN || env.GH_TOKEN || "",
  };
}

export interface WatchersExtension extends BridgeExtension {
  /** Run one watcher evaluation cycle (exposed for tests). */
  tick(): Promise<Alert[]>;
}

export function watchers(cfg: WatchersConfig = {}) {
  return (host: BridgeHost): WatchersExtension => {
    const defaults = watchersPaths(host.env);
    const monitorsFile = cfg.monitorsFile ?? defaults.monitorsFile;
    const stateFile = cfg.stateFile ?? defaults.stateFile;
    const everyMs = (cfg.seconds ?? 900) * 1000;
    const machine = host.name || host.env.GM_NAME || hostname();
    const fetchFn = cfg.fetch ?? host.http;

    let chain: Promise<unknown> = Promise.resolve();
    const exclusive = <T>(fn: () => Promise<T>): Promise<T> => {
      const next = chain.then(fn, fn);
      chain = next.catch(() => {});
      return next;
    };

    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;
    let lastError = "";

    const logOnce = (msg: string) => {
      if (lastError !== msg) {
        lastError = msg;
        host.log(msg);
      }
    };

    const deliverAlert = async (a: Alert) => {
      if (cfg.notify) {
        cfg.notify(alertToNotice(a, machine));
        return;
      }
      if (cfg.useGroveNotify) {
        await alertViaGroveNotify(a, { groveBin: cfg.groveBin, log: host.log });
      }
    };

    const tick = (): Promise<Alert[]> =>
      exclusive(async () => {
        try {
          const { monitors, warnings } = await loadMonitors(monitorsFile);
          for (const w of warnings) host.log(`watchers: ${w}`);
          if (!monitors.length) {
            lastError = "";
            return [];
          }

          const state = await loadState(stateFile);
          const res = await runCycle(monitors, state, {
            fetch: fetchFn,
            githubToken: cfg.githubToken ?? (host.env.GITHUB_TOKEN || host.env.GH_TOKEN || ""),
            alert: deliverAlert,
            log: host.log,
          });

          if (res.checked > 0) {
            await saveState(stateFile, res.state);
          }
          lastError = "";
          return res.alerts;
        } catch (err: any) {
          logOnce(`watchers: ${err?.message ?? err}`);
          return [];
        }
      });

    const loop = () => {
      if (stopped) return;
      timer = setTimeout(() => void tick().finally(loop), everyMs);
      timer.unref?.();
    };

    return {
      name: "watchers",
      messages: {},
      tick,
      start: () => {
        stopped = false;
        loop();
      },
      stop: () => {
        stopped = true;
        if (timer) clearTimeout(timer);
        timer = null;
      },
    };
  };
}
