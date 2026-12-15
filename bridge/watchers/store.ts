// Monitor configuration and state storage for the watchers module.
// Reads and writes monitors.json and state.json atomically, with strict validation.
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

export type MonitorType = "github_pr" | "github_workflow" | "github_branch" | "http_ping";

interface BaseMonitor {
  id: string;
  name?: string;
  enabled?: boolean;
  worktree?: string;
}

export interface GithubPrMonitor extends BaseMonitor {
  type: "github_pr";
  repo: string;
  pr: number;
}

export interface GithubWorkflowMonitor extends BaseMonitor {
  type: "github_workflow";
  repo: string;
  workflow: string;
  branch?: string;
}

export interface GithubBranchMonitor extends BaseMonitor {
  type: "github_branch";
  repo: string;
  branch: string;
}

export interface HttpPingMonitor extends BaseMonitor {
  type: "http_ping";
  url: string;
  expected_status?: number;
}

export type Monitor = GithubPrMonitor | GithubWorkflowMonitor | GithubBranchMonitor | HttpPingMonitor;

export type MonitorState = Record<string, unknown>;

export interface WatchersState {
  monitors: Record<string, MonitorState>;
  last_checked?: string;
}

export interface WatchersPaths {
  dir: string;
  monitorsFile: string;
  stateFile: string;
}

export interface LoadMonitorsResult {
  monitors: Monitor[];
  warnings: string[];
}

export const ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
export const REPO_RE = /^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/;
export const WORKTREE_RE = /^[^/\s]+\/[^/\s]+$/;

export function watchersPaths(env: Record<string, string | undefined> = process.env): WatchersPaths {
  const home = env.HOME || homedir();
  const dir = env.GM_WATCHERS_DIR || join(home, ".config", "grove-bridge", "watchers");
  const monitorsFile = env.GM_WATCHERS_FILE || join(dir, "monitors.json");
  const stateFile =
    env.GM_WATCHERS_STATE ||
    (env.GM_WATCHERS_FILE && !env.GM_WATCHERS_DIR ? join(dirname(monitorsFile), "state.json") : join(dir, "state.json"));
  return { dir, monitorsFile, stateFile };
}

function cleanStr(v: unknown, max: number): string {
  return typeof v === "string" ? v.replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, max) : "";
}

export function httpUrl(v: unknown): string {
  const s = typeof v === "string" ? v.trim() : "";
  if (!s || s.length > 2000) return "";
  try {
    const u = new URL(s);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
  } catch {
    return "";
  }
}

/** Validates and normalizes one monitor entry, returning the Monitor or an error reason. */
export function parseMonitor(raw: unknown): Monitor | string {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return "monitor must be an object";
  const o = raw as Record<string, unknown>;
  const id = typeof o.id === "string" ? o.id.trim() : "";
  if (!ID_RE.test(id)) return "monitor id must be 1-64 alphanumeric, '.', '_', or '-' characters starting with alphanumeric";
  const name = cleanStr(o.name, 120) || undefined;
  const enabled = typeof o.enabled === "boolean" ? o.enabled : true;
  let worktree: string | undefined;
  if (o.worktree !== undefined && o.worktree !== null && o.worktree !== "") {
    if (typeof o.worktree !== "string" || !WORKTREE_RE.test(o.worktree.trim()) || o.worktree.length > 200) {
      return `monitor ${id}: worktree must be <repo>/<folder>`;
    }
    worktree = o.worktree.trim();
  }
  const base: BaseMonitor = { id, ...(name ? { name } : {}), enabled, ...(worktree ? { worktree } : {}) };

  switch (o.type) {
    case "github_pr": {
      const repo = typeof o.repo === "string" ? o.repo.trim() : "";
      if (!REPO_RE.test(repo)) return `monitor ${id}: repo must be owner/name`;
      const pr = typeof o.pr === "number" ? o.pr : Number(o.pr);
      if (!Number.isInteger(pr) || pr < 1) return `monitor ${id}: pr must be a positive integer`;
      return { ...base, type: "github_pr", repo, pr };
    }
    case "github_workflow": {
      const repo = typeof o.repo === "string" ? o.repo.trim() : "";
      if (!REPO_RE.test(repo)) return `monitor ${id}: repo must be owner/name`;
      const workflow = cleanStr(o.workflow, 200);
      if (!workflow) return `monitor ${id}: workflow is required`;
      const branch = cleanStr(o.branch, 200) || undefined;
      return { ...base, type: "github_workflow", repo, workflow, ...(branch ? { branch } : {}) };
    }
    case "github_branch": {
      const repo = typeof o.repo === "string" ? o.repo.trim() : "";
      if (!REPO_RE.test(repo)) return `monitor ${id}: repo must be owner/name`;
      const branch = cleanStr(o.branch, 200);
      if (!branch) return `monitor ${id}: branch is required`;
      return { ...base, type: "github_branch", repo, branch };
    }
    case "http_ping": {
      const url = httpUrl(o.url);
      if (!url) return `monitor ${id}: url must be a valid http or https URL`;
      let expectedStatus: number | undefined;
      if (o.expected_status !== undefined && o.expected_status !== null) {
        const s = typeof o.expected_status === "number" ? o.expected_status : Number(o.expected_status);
        if (!Number.isInteger(s) || s < 100 || s > 599) return `monitor ${id}: expected_status must be an HTTP status code (100-599)`;
        expectedStatus = s;
      }
      return { ...base, type: "http_ping", url, ...(expectedStatus !== undefined ? { expected_status: expectedStatus } : {}) };
    }
    default:
      return `monitor ${id}: unsupported type ${String(o.type)}`;
  }
}

export async function loadMonitors(file: string): Promise<LoadMonitorsResult> {
  let raw: string;
  try {
    raw = await readFile(file, "utf8");
  } catch (e: any) {
    if (e?.code === "ENOENT") return { monitors: [], warnings: [] };
    throw new Error(`Could not read ${file}: ${e?.message ?? e}`);
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (e: any) {
    throw new Error(`Invalid JSON in ${file}: ${e?.message ?? e}`);
  }
  if (!Array.isArray(parsed)) {
    throw new Error(`${file} must contain a JSON array of monitors.`);
  }
  const monitors: Monitor[] = [];
  const warnings: string[] = [];
  const seen = new Set<string>();
  for (let i = 0; i < parsed.length; i++) {
    const item = parseMonitor(parsed[i]);
    if (typeof item === "string") {
      warnings.push(`entry ${i}: ${item}`);
      continue;
    }
    if (seen.has(item.id.toLowerCase())) {
      warnings.push(`entry ${i}: duplicate monitor id ${item.id}`);
      continue;
    }
    seen.add(item.id.toLowerCase());
    monitors.push(item);
  }
  return { monitors, warnings };
}

async function atomicWriteJson(file: string, data: unknown): Promise<void> {
  await mkdir(dirname(file), { recursive: true, mode: 0o700 });
  const tmp = `${file}.tmp.${process.pid}.${Date.now()}`;
  await writeFile(tmp, `${JSON.stringify(data, null, 2)}\n`, { encoding: "utf8", mode: 0o600 });
  await rename(tmp, file);
}

export async function saveMonitors(file: string, monitors: Monitor[]): Promise<void> {
  await atomicWriteJson(file, monitors);
}

export async function loadState(file: string): Promise<WatchersState> {
  try {
    const raw = await readFile(file, "utf8");
    const doc = JSON.parse(raw);
    if (!doc || typeof doc !== "object" || Array.isArray(doc)) return { monitors: {} };
    const monitors =
      doc.monitors && typeof doc.monitors === "object" && !Array.isArray(doc.monitors)
        ? (doc.monitors as Record<string, MonitorState>)
        : {};
    const last_checked = typeof doc.last_checked === "string" ? doc.last_checked : undefined;
    return { monitors, ...(last_checked ? { last_checked } : {}) };
  } catch {
    return { monitors: {} };
  }
}

export async function saveState(file: string, state: WatchersState): Promise<void> {
  await atomicWriteJson(file, state);
}

/** 4-stage fuzzy match: exact ID, PR number, substring in ID, substring in name. */
export function findMonitor(monitors: Monitor[], query: string): Monitor | null {
  const q = query.trim().toLowerCase();
  if (!q) return null;

  for (const m of monitors) {
    if (m.id.toLowerCase() === q) return m;
  }
  for (const m of monitors) {
    if (m.type === "github_pr" && String(m.pr) === q) return m;
  }
  for (const m of monitors) {
    if (m.id.toLowerCase().includes(q)) return m;
  }
  for (const m of monitors) {
    if (m.name && m.name.toLowerCase().includes(q)) return m;
  }
  return null;
}

/** Web URL for a monitor (used for click-through links and plugin panel items). */
export function monitorUrl(m: Monitor, state?: MonitorState): string {
  const htmlUrl = typeof state?.html_url === "string" ? httpUrl(state.html_url) : "";
  if (htmlUrl) return htmlUrl;
  switch (m.type) {
    case "github_pr":
      return `https://github.com/${m.repo}/pull/${m.pr}`;
    case "github_workflow":
      return `https://github.com/${m.repo}/actions/workflows/${encodeURIComponent(m.workflow)}`;
    case "github_branch":
      return `https://github.com/${m.repo}/commits/${encodeURIComponent(m.branch)}`;
    case "http_ping":
      return m.url;
  }
}

/** Concise one-line description of a monitor's target and latest observed state. */
export function monitorSummary(m: Monitor, state?: MonitorState): string {
  switch (m.type) {
    case "github_pr": {
      const prState = state?.merged ? "merged" : typeof state?.state === "string" ? state.state : "pending";
      return `${m.repo} PR #${m.pr} (${prState})`;
    }
    case "github_workflow": {
      const concl = typeof state?.conclusion === "string" && state.conclusion ? state.conclusion : "pending";
      return `${m.repo} ${m.workflow}${m.branch ? ` @ ${m.branch}` : ""} (${concl})`;
    }
    case "github_branch": {
      const sha = typeof state?.sha === "string" && state.sha ? state.sha.slice(0, 8) : "pending";
      return `${m.repo} ${m.branch} (${sha})`;
    }
    case "http_ping": {
      const code = typeof state?.status_code === "number" ? `HTTP ${state.status_code}` : "pending";
      return `${m.url} (${code})`;
    }
  }
}
