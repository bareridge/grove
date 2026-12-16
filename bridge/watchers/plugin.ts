// Grove plugin contract 1 implementation for the 24/7 watchers.
// Exposes info, status (rows, panel, actions), and actions (list, sub, unsub, check, add, remove, command).
import { alertViaGroveNotify, runCycle, type Alert, type CheckOptions } from "./engine";
import {
  findMonitor,
  loadMonitors,
  loadState,
  monitorSummary,
  monitorUrl,
  parseMonitor,
  saveMonitors,
  saveState,
  type Monitor,
  type MonitorState,
  type WatchersState,
} from "./store";

export const PLUGIN_CONTRACT = 1;

export class PluginError extends Error {
  constructor(
    message: string,
    public readonly code = "plugin_error",
  ) {
    super(message);
    this.name = "PluginError";
  }
}

export interface PluginActionContext {
  monitorsFile: string;
  stateFile: string;
  checkOpts?: CheckOptions;
  groveBin?: string;
}

export function pluginInfo(version = "1.0.0") {
  return {
    id: "watchers",
    name: "Watchers",
    contract: PLUGIN_CONTRACT,
    version,
  };
}

function rowTone(m: Monitor, st?: MonitorState): "info" | "attention" | "warn" {
  if (m.enabled === false) return "info";
  if (m.type === "github_workflow" && st?.conclusion === "failure") return "warn";
  if (m.type === "http_ping" && typeof st?.status_code === "number" && st.status_code !== (m.expected_status ?? 200)) {
    return "warn";
  }
  if (m.type === "github_pr" && (st?.merged || st?.state === "closed")) return "attention";
  return "info";
}

function rowBadgeText(m: Monitor, st?: MonitorState): string {
  const prefix = m.enabled === false ? "muted" : "watch";
  switch (m.type) {
    case "github_pr":
      return `${prefix}: PR #${m.pr}`;
    case "github_workflow":
      return `${prefix}: ${typeof st?.conclusion === "string" && st.conclusion ? st.conclusion : m.workflow}`;
    case "github_branch":
      return `${prefix}: ${m.branch}`;
    case "http_ping":
      return `${prefix}: ${typeof st?.status_code === "number" ? `HTTP ${st.status_code}` : "ping"}`;
  }
}

export function pluginStatus(monitors: Monitor[], state: WatchersState) {
  const rows: Record<string, { badges: Array<{ text: string; tone: "info" | "attention" | "warn" }>; links: Array<{ label: string; url: string }> }> = {};
  const items: Array<{ title: string; subtitle: string; url: string; actions: string[] }> = [];

  const allIds = monitors.map((m) => m.id);
  const activeIds = monitors.filter((m) => m.enabled !== false).map((m) => m.id);
  const mutedIds = monitors.filter((m) => m.enabled === false).map((m) => m.id);

  for (const m of monitors) {
    const st = state.monitors[m.id];
    const url = monitorUrl(m, st);
    const active = m.enabled !== false;
    items.push({
      title: m.name || m.id,
      subtitle: `${active ? "Active" : "Muted"} · ${m.id} · ${monitorSummary(m, st)}`,
      url,
      actions: [active ? "unsub" : "sub", "remove"],
    });

    if (m.worktree) {
      const existing = rows[m.worktree] ?? { badges: [], links: [] };
      existing.badges.push({ text: rowBadgeText(m, st), tone: rowTone(m, st) });
      existing.links.push({ label: m.name || m.id, url });
      rows[m.worktree] = existing;
    }
  }

  const actions: Array<Record<string, unknown>> = [
    { id: "list", label: "List monitors", scope: "global", args: [] },
    { id: "check", label: "Check now", scope: "global", args: [] },
    {
      id: "command",
      label: "Run command",
      scope: "global",
      args: [
        {
          name: "text",
          label: "Command (sub, unsub, list, help)",
          type: "string",
          required: true,
        },
      ],
    },
    {
      id: "add",
      label: "Add monitor",
      scope: "global",
      args: [
        { name: "id", label: "Monitor ID", type: "string", required: true },
        {
          name: "type",
          label: "Type",
          type: "enum",
          options: ["github_pr", "github_workflow", "github_branch", "http_ping"],
          required: true,
        },
        {
          name: "target",
          label: "Target (owner/repo#123, owner/repo:file.yml@branch, owner/repo@branch, or URL)",
          type: "string",
          required: true,
        },
        { name: "name", label: "Display name", type: "string", required: false },
      ],
    },
  ];

  if (mutedIds.length > 0) {
    actions.push({
      id: "sub",
      label: "Subscribe (resume)",
      scope: "panel",
      args: [{ name: "target", label: "Monitor", type: "enum", options: mutedIds, required: true }],
    });
  }
  if (activeIds.length > 0) {
    actions.push({
      id: "unsub",
      label: "Unsubscribe (mute)",
      scope: "panel",
      args: [{ name: "target", label: "Monitor", type: "enum", options: activeIds, required: true }],
    });
  }
  if (allIds.length > 0) {
    actions.push({
      id: "remove",
      label: "Remove monitor",
      scope: "panel",
      confirm: "Remove this monitor from watchers?",
      args: [{ name: "target", label: "Monitor", type: "enum", options: allIds, required: true }],
    });
  }

  return {
    rows,
    panel: {
      title: "Watchers",
      items,
    },
    actions,
  };
}

function formatMonitorList(monitors: Monitor[], state: WatchersState): string {
  if (!monitors.length) return "No monitors configured.";
  return monitors
    .map((m) => {
      const badge = m.enabled === false ? "[Muted]" : "[Active]";
      return `${badge} ${m.id}: ${monitorSummary(m, state.monitors[m.id])}`;
    })
    .join("\n");
}

function buildMonitorFromAdd(args: Record<string, string>): Monitor {
  const id = (args.id ?? "").trim();
  const type = (args.type ?? "").trim();
  const target = (args.target ?? "").trim();
  const name = (args.name ?? "").trim() || undefined;
  if (!id || !type || !target) {
    throw new PluginError("id, type, and target are required", "bad_args");
  }

  let candidate: Record<string, unknown>;
  if (type === "github_pr") {
    const m = /^([^#\s]+)#(\d+)$/.exec(target);
    if (!m) throw new PluginError("github_pr target must be <owner>/<repo>#<pr>", "bad_args");
    candidate = { id, ...(name ? { name } : {}), type, repo: m[1], pr: Number(m[2]), enabled: true };
  } else if (type === "github_workflow") {
    const m = /^([^:\s]+):([^@\s]+)(?:@(.+))?$/.exec(target);
    if (!m) throw new PluginError("github_workflow target must be <owner>/<repo>:<workflow>[@<branch>]", "bad_args");
    candidate = {
      id,
      ...(name ? { name } : {}),
      type,
      repo: m[1],
      workflow: m[2],
      ...(m[3] ? { branch: m[3] } : {}),
      enabled: true,
    };
  } else if (type === "github_branch") {
    const m = /^([^@\s]+)@(.+)$/.exec(target);
    if (!m) throw new PluginError("github_branch target must be <owner>/<repo>@<branch>", "bad_args");
    candidate = { id, ...(name ? { name } : {}), type, repo: m[1], branch: m[2], enabled: true };
  } else if (type === "http_ping") {
    candidate = { id, ...(name ? { name } : {}), type, url: target, enabled: true };
  } else {
    throw new PluginError(`unsupported monitor type: ${type}`, "bad_args");
  }

  const parsed = parseMonitor(candidate);
  if (typeof parsed === "string") throw new PluginError(parsed, "bad_args");
  return parsed;
}

async function setMonitorEnabled(
  monitors: Monitor[],
  query: string,
  enabled: boolean,
  monitorsFile: string,
): Promise<{ ok: true; message: string; url: string }> {
  if (!query.trim()) {
    throw new PluginError(`Specify which monitor to ${enabled ? "subscribe to" : "unsubscribe from"}.`, "bad_args");
  }
  const target = findMonitor(monitors, query);
  if (!target) {
    const available = monitors.map((m) => m.id).join(", ") || "none";
    throw new PluginError(`Could not find monitor '${query}'. Available: ${available}`, "not_found");
  }
  target.enabled = enabled;
  await saveMonitors(monitorsFile, monitors);
  const verb = enabled ? "Subscribed to" : "Unsubscribed from";
  return {
    ok: true,
    message: `${verb} ${target.id} (${target.name || target.id}).`,
    url: monitorUrl(target),
  };
}

export async function pluginAction(
  actionId: string,
  args: Record<string, string>,
  ctx: PluginActionContext,
): Promise<{ ok: true; message: string; url?: string; alerts?: Alert[] }> {
  const { monitors } = await loadMonitors(ctx.monitorsFile);
  const state = await loadState(ctx.stateFile);

  switch (actionId) {
    case "list":
      return { ok: true, message: formatMonitorList(monitors, state) };

    case "sub":
      return setMonitorEnabled(monitors, args.target ?? "", true, ctx.monitorsFile);

    case "unsub":
      return setMonitorEnabled(monitors, args.target ?? "", false, ctx.monitorsFile);

    case "remove": {
      const q = (args.target ?? "").trim();
      if (!q) throw new PluginError("target is required", "bad_args");
      const target = findMonitor(monitors, q);
      if (!target) throw new PluginError(`Could not find monitor '${q}'.`, "not_found");
      const remaining = monitors.filter((m) => m.id !== target.id);
      await saveMonitors(ctx.monitorsFile, remaining);
      return { ok: true, message: `Removed monitor ${target.id}.` };
    }

    case "add": {
      const created = buildMonitorFromAdd(args);
      if (monitors.some((m) => m.id.toLowerCase() === created.id.toLowerCase())) {
        throw new PluginError(`Monitor '${created.id}' already exists.`, "conflict");
      }
      monitors.push(created);
      await saveMonitors(ctx.monitorsFile, monitors);
      return {
        ok: true,
        message: `Added monitor ${created.id}: ${monitorSummary(created)}.`,
        url: monitorUrl(created),
      };
    }

    case "check": {
      const checkOpts: CheckOptions = {
        ...ctx.checkOpts,
        alert:
          ctx.checkOpts?.alert ??
          (async (a) => {
            await alertViaGroveNotify(a, { groveBin: ctx.groveBin, log: ctx.checkOpts?.log });
          }),
      };
      const res = await runCycle(monitors, state, checkOpts);
      await saveState(ctx.stateFile, res.state);
      const errSuffix = res.errors.length ? ` (${res.errors.length} error(s))` : "";
      return {
        ok: true,
        message: `Checked ${res.checked} active monitor(s); ${res.alerts.length} alert(s)${errSuffix}.`,
        alerts: res.alerts,
      };
    }

    case "command": {
      const raw = (args.text ?? "").trim();
      if (!raw) throw new PluginError("text is required", "bad_args");
      const lower = raw.toLowerCase();

      const unsub = /^(?:unsubscribe|unsub|stop|mute|disable)\b\s*(.*)$/.exec(lower);
      if (unsub) {
        return setMonitorEnabled(monitors, unsub[1] ?? "", false, ctx.monitorsFile);
      }

      const sub = /^(?:subscribe|sub|start|resume|unmute|enable)\b\s*(.*)$/.exec(lower);
      if (sub) {
        return setMonitorEnabled(monitors, sub[1] ?? "", true, ctx.monitorsFile);
      }

      if (/^(?:status|list|monitors|ls)$/.test(lower)) {
        return { ok: true, message: formatMonitorList(monitors, state) };
      }

      if (/^(?:help|\?)$/.test(lower)) {
        return {
          ok: true,
          message: "Commands: 'sub <id>', 'unsub <id>', 'list', 'help'",
        };
      }

      throw new PluginError(`Unknown command '${raw}'. Try 'sub <id>', 'unsub <id>', 'list', or 'help'.`, "bad_args");
    }

    default:
      throw new PluginError(`Unknown action '${actionId}'.`, "unknown_action");
  }
}
