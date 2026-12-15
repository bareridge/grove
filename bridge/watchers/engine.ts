// 24/7 watcher evaluation engine: checks GitHub PRs, workflows, branches, and HTTP endpoints
// against their last recorded state and emits alerts on state transitions.
import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import type {
  GithubBranchMonitor,
  GithubPrMonitor,
  GithubWorkflowMonitor,
  HttpPingMonitor,
  Monitor,
  MonitorState,
  WatchersState,
} from "./store";

export type AlertPriority = "low" | "default" | "high" | "urgent";
export type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

export interface Alert {
  monitorId: string;
  title: string;
  body: string;
  priority: AlertPriority;
  link?: string;
  tag: string;
  worktree?: string;
}

/** Shape of a mobile `Notice` (kept local so core never imports bridge/mobile/). */
export interface WatcherNotice {
  id: string;
  kind: "agent";
  what: string;
  grove: string;
  groveName: string;
  title: string;
  body: string;
  tag: string;
  url?: string;
  at: number;
  priority: AlertPriority;
  machine: string;
  worktree: string;
  agent: string;
}

export interface CheckOptions {
  fetch?: Fetch;
  githubToken?: string;
  timeoutMs?: number;
  alert?: (a: Alert) => void | Promise<void>;
  log?: (line: string) => void;
  now?: () => Date;
}

export interface CheckResult {
  state: MonitorState;
  alerts: Alert[];
}

export interface CycleResult {
  state: WatchersState;
  alerts: Alert[];
  checked: number;
  errors: Array<{ id: string; error: string }>;
}

const DEFAULT_TIMEOUT_MS = 15000;

async function fetchJson(url: string, opts: CheckOptions): Promise<any> {
  const fn = opts.fetch ?? fetch;
  const headers: Record<string, string> = {
    "User-Agent": "grove-watchers/1.0",
    Accept: "application/vnd.github+json",
  };
  if (opts.githubToken && url.startsWith("https://api.github.com/")) {
    headers.Authorization = `Bearer ${opts.githubToken}`;
  }
  const res = await fn(url, {
    headers,
    signal: AbortSignal.timeout(opts.timeoutMs ?? DEFAULT_TIMEOUT_MS),
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status} ${res.statusText || ""}`.trim());
  }
  return await res.json();
}

export async function checkGithubPr(
  m: GithubPrMonitor,
  prev: MonitorState,
  opts: CheckOptions = {},
): Promise<CheckResult> {
  const url = `https://api.github.com/repos/${m.repo}/pulls/${m.pr}`;
  const data = await fetchJson(url, opts);
  const currState = typeof data?.state === "string" ? data.state : "open";
  const currMerged = Boolean(data?.merged);
  const currComments = typeof data?.comments === "number" ? data.comments : 0;
  const currTitle = typeof data?.title === "string" && data.title ? data.title : `PR #${m.pr}`;
  const htmlUrl = typeof data?.html_url === "string" ? data.html_url : `https://github.com/${m.repo}/pull/${m.pr}`;

  const hasPrev = typeof prev.state === "string" || typeof prev.merged === "boolean";
  const prevMerged = Boolean(prev.merged);
  const prevState = typeof prev.state === "string" ? prev.state : "open";
  const prevComments = typeof prev.comments === "number" ? prev.comments : 0;

  const alerts: Alert[] = [];
  if (hasPrev) {
    if (!prevMerged && currMerged) {
      alerts.push({
        monitorId: m.id,
        title: `PR #${m.pr} merged`,
        body: `'${currTitle}' was merged in ${m.repo}.`,
        priority: "urgent",
        link: htmlUrl,
        tag: `watcher:${m.id}`,
        ...(m.worktree ? { worktree: m.worktree } : {}),
      });
    } else if (prevState === "open" && currState === "closed" && !currMerged) {
      alerts.push({
        monitorId: m.id,
        title: `PR #${m.pr} closed`,
        body: `'${currTitle}' in ${m.repo} was closed without merge.`,
        priority: "high",
        link: htmlUrl,
        tag: `watcher:${m.id}`,
        ...(m.worktree ? { worktree: m.worktree } : {}),
      });
    } else if (currComments > prevComments) {
      const added = currComments - prevComments;
      alerts.push({
        monitorId: m.id,
        title: `New comment on PR #${m.pr}`,
        body: `'${currTitle}' in ${m.repo} has ${added} new comment(s) (total: ${currComments}).`,
        priority: "high",
        link: htmlUrl,
        tag: `watcher:${m.id}`,
        ...(m.worktree ? { worktree: m.worktree } : {}),
      });
    }
  }

  return {
    state: {
      state: currState,
      merged: currMerged,
      comments: currComments,
      title: currTitle,
      html_url: htmlUrl,
    },
    alerts,
  };
}

export async function checkGithubWorkflow(
  m: GithubWorkflowMonitor,
  prev: MonitorState,
  opts: CheckOptions = {},
): Promise<CheckResult> {
  let url = `https://api.github.com/repos/${m.repo}/actions/workflows/${encodeURIComponent(m.workflow)}/runs?per_page=1`;
  if (m.branch) url += `&branch=${encodeURIComponent(m.branch)}`;

  const data = await fetchJson(url, opts);
  const runs = Array.isArray(data?.workflow_runs) ? data.workflow_runs : [];
  if (!runs.length) {
    return { state: prev, alerts: [] };
  }

  const latest = runs[0];
  const runId = latest?.id;
  const currConclusion = String(latest?.conclusion || latest?.status || "");
  const htmlUrl =
    typeof latest?.html_url === "string"
      ? latest.html_url
      : `https://github.com/${m.repo}/actions/workflows/${encodeURIComponent(m.workflow)}`;
  const runName = m.name || `${m.workflow} (${m.branch || "default"})`;

  const prevConclusion = typeof prev.conclusion === "string" ? prev.conclusion : "";
  const alerts: Alert[] = [];

  if (prevConclusion && currConclusion && currConclusion !== prevConclusion) {
    if (currConclusion === "success") {
      alerts.push({
        monitorId: m.id,
        title: `${runName} passed`,
        body: `Workflow run #${runId ?? "?"} succeeded in ${m.repo}.`,
        priority: "high",
        link: htmlUrl,
        tag: `watcher:${m.id}`,
        ...(m.worktree ? { worktree: m.worktree } : {}),
      });
    } else if (currConclusion === "failure") {
      alerts.push({
        monitorId: m.id,
        title: `${runName} failed`,
        body: `Workflow run #${runId ?? "?"} failed on ${m.branch || "default"} in ${m.repo}.`,
        priority: "high",
        link: htmlUrl,
        tag: `watcher:${m.id}`,
        ...(m.worktree ? { worktree: m.worktree } : {}),
      });
    }
  }

  return {
    state: {
      run_id: runId,
      conclusion: currConclusion,
      html_url: htmlUrl,
    },
    alerts,
  };
}

export async function checkGithubBranch(
  m: GithubBranchMonitor,
  prev: MonitorState,
  opts: CheckOptions = {},
): Promise<CheckResult> {
  const url = `https://api.github.com/repos/${m.repo}/commits/${encodeURIComponent(m.branch)}`;
  const data = await fetchJson(url, opts);
  const currSha = typeof data?.sha === "string" ? data.sha : "";
  if (!currSha) return { state: prev, alerts: [] };

  const rawMsg = typeof data?.commit?.message === "string" ? data.commit.message : "";
  const commitMsg = rawMsg.split(/\r?\n/)[0] || "(no commit message)";
  const htmlUrl =
    typeof data?.html_url === "string" ? data.html_url : `https://github.com/${m.repo}/commits/${encodeURIComponent(m.branch)}`;

  const prevSha = typeof prev.sha === "string" ? prev.sha : "";
  const alerts: Alert[] = [];

  if (prevSha && currSha !== prevSha) {
    alerts.push({
      monitorId: m.id,
      title: `New commit on ${m.branch}`,
      body: `${commitMsg} (${currSha.slice(0, 8)}) in ${m.repo}`,
      priority: "default",
      link: htmlUrl,
      tag: `watcher:${m.id}`,
      ...(m.worktree ? { worktree: m.worktree } : {}),
    });
  }

  return {
    state: {
      sha: currSha,
      message: commitMsg,
      html_url: htmlUrl,
    },
    alerts,
  };
}

export async function checkHttpPing(
  m: HttpPingMonitor,
  prev: MonitorState,
  opts: CheckOptions = {},
): Promise<CheckResult> {
  const fn = opts.fetch ?? fetch;
  const expected = m.expected_status ?? 200;
  const label = m.name || m.url;

  let statusCode = 0;
  try {
    const res = await fn(m.url, {
      headers: { "User-Agent": "grove-watchers/1.0" },
      signal: AbortSignal.timeout(opts.timeoutMs ?? DEFAULT_TIMEOUT_MS),
    });
    statusCode = res.status;
  } catch {
    statusCode = 0;
  }

  const prevStatus = typeof prev.status_code === "number" ? prev.status_code : undefined;
  const alerts: Alert[] = [];

  if (prevStatus !== undefined && statusCode !== prevStatus) {
    if (statusCode === expected) {
      alerts.push({
        monitorId: m.id,
        title: `${label} recovered`,
        body: `Service is back up with HTTP ${statusCode}.`,
        priority: "high",
        link: m.url,
        tag: `watcher:${m.id}`,
        ...(m.worktree ? { worktree: m.worktree } : {}),
      });
    } else {
      alerts.push({
        monitorId: m.id,
        title: `${label} down or changed`,
        body: `Expected HTTP ${expected}, received ${statusCode}.`,
        priority: "high",
        link: m.url,
        tag: `watcher:${m.id}`,
        ...(m.worktree ? { worktree: m.worktree } : {}),
      });
    }
  }

  return {
    state: {
      status_code: statusCode,
      html_url: m.url,
    },
    alerts,
  };
}

async function evaluateMonitor(m: Monitor, prev: MonitorState, opts: CheckOptions): Promise<CheckResult> {
  switch (m.type) {
    case "github_pr":
      return checkGithubPr(m, prev, opts);
    case "github_workflow":
      return checkGithubWorkflow(m, prev, opts);
    case "github_branch":
      return checkGithubBranch(m, prev, opts);
    case "http_ping":
      return checkHttpPing(m, prev, opts);
  }
}

export async function runCycle(
  monitors: Monitor[],
  state: WatchersState,
  opts: CheckOptions = {},
): Promise<CycleResult> {
  const nextMonitorsState: Record<string, MonitorState> = { ...state.monitors };
  const alerts: Alert[] = [];
  const errors: Array<{ id: string; error: string }> = [];
  let checked = 0;

  for (const m of monitors) {
    if (m.enabled === false) continue;
    checked++;
    const prev = nextMonitorsState[m.id] ?? {};
    try {
      const res = await evaluateMonitor(m, prev, opts);
      nextMonitorsState[m.id] = res.state;
      for (const a of res.alerts) {
        alerts.push(a);
        if (opts.alert) {
          try {
            await opts.alert(a);
          } catch (err: any) {
            opts.log?.(`watchers: alert delivery failed for ${m.id}: ${err?.message ?? err}`);
          }
        }
      }
    } catch (err: any) {
      const msg = err?.message ? String(err.message) : String(err);
      errors.push({ id: m.id, error: msg });
      opts.log?.(`watchers: ${m.id}: ${msg}`);
    }
  }

  const now = (opts.now ?? (() => new Date()))();
  return {
    state: {
      monitors: nextMonitorsState,
      last_checked: now.toISOString(),
    },
    alerts,
    checked,
    errors,
  };
}

export function alertToNotice(alert: Alert, machine: string, now = Date.now(), id = `msg:${randomUUID()}`): WatcherNotice {
  const n: WatcherNotice = {
    id,
    kind: "agent",
    what: "watcher",
    grove: "",
    groveName: "",
    title: alert.title,
    body: alert.body,
    tag: alert.tag || `watcher:${alert.monitorId}`,
    at: now,
    priority: alert.priority,
    machine,
    worktree: alert.worktree ?? "",
    agent: "watchers",
  };
  if (alert.link) n.url = alert.link;
  return n;
}

export interface GroveNotifyOptions {
  groveBin?: string;
  timeoutMs?: number;
  log?: (line: string) => void;
}

/** Best-effort delivery through `grove notify`; never throws. */
export async function alertViaGroveNotify(alert: Alert, opts: GroveNotifyOptions = {}): Promise<boolean> {
  const bin = opts.groveBin || "grove";
  const argv = [
    "notify",
    alert.title,
    alert.body,
    "--priority",
    alert.priority,
    "--tag",
    alert.tag || `watcher:${alert.monitorId}`,
  ];
  if (alert.link) argv.push("--link", alert.link);

  return await new Promise<boolean>((resolve) => {
    try {
      const child = execFile(bin, argv, { timeout: opts.timeoutMs ?? 10000 }, (err) => {
        if (err) {
          opts.log?.(`watchers: grove notify failed: ${err.message}`);
          resolve(false);
          return;
        }
        resolve(true);
      });
      child.stdin?.end();
    } catch (err: any) {
      opts.log?.(`watchers: grove notify failed: ${err?.message ?? err}`);
      resolve(false);
    }
  });
}
