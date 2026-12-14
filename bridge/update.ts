// Self-update for a bridge run from a git checkout: fast-forward to origin/main (the stable
// channel) or origin/edge (the edge channel) when the tree is clean, reinstall if the lockfile moved, and say what changed so the caller can
// restart (bridge code) or just tell phones to reload (web files only). With
// requireChecks it only moves to a commit whose GitHub checks all passed.
import { execFile, spawn } from "node:child_process";

/**
 * Runs a command with stdin closed and resolves with its stdout. Not execFile: that leaves
 * stdin as a pipe, and on Windows git then takes seconds over each fetch or push.
 */
function run(cmd: string, args: string[], cwd: string, timeout: number): Promise<string> {
  return new Promise((resolve, reject) => {
    let stdout = "";
    let stderr = "";
    const child = spawn(cmd, args, { cwd, timeout, stdio: ["ignore", "pipe", "pipe"], windowsHide: true });
    child.stdout.on("data", (d) => (stdout += d));
    child.stderr.on("data", (d) => (stderr += d));
    child.on("error", (err) => reject(Object.assign(err, { stderr })));
    child.on("close", (code) => (code === 0 ? resolve(stdout) : reject(Object.assign(new Error(`Command failed: ${cmd} ${args.join(" ")}`), { code, stderr }))));
  });
}

export type Git = (args: string[], cwd: string) => Promise<string>;
export const execGit: Git = async (args, cwd) => (await run("git", args, cwd, 120000)).trim();

export type UpdateResult =
  | { updated: false; reason: string; version: string }
  | { updated: true; from: string; to: string; restart: boolean; files: string[] };

/**
 * Which line of builds a bridge follows: "stable" is main (what releases are cut from),
 * "edge" is the edge branch (every commit there is also an edge pre-release of the app).
 */
export type Channel = "stable" | "edge";
export const CHANNEL_BRANCH: Record<Channel, string> = { stable: "main", edge: "edge" };

/**
 * The channel a bridge follows: GM_UPDATE_CHANNEL when it says stable or edge; otherwise
 * edge when the checkout is on the edge branch, so switching the checkout is enough, and
 * stable for anything else.
 */
export function channelFor(setting: string | undefined, branch: string): Channel {
  const s = (setting ?? "").trim().toLowerCase();
  if (s === "stable" || s === "edge") return s;
  return branch === CHANNEL_BRANCH.edge ? "edge" : "stable";
}

/** The checkout's channel, read from its branch and GM_UPDATE_CHANNEL. */
export async function currentChannel(root: string, setting: string | undefined, git: Git = execGit): Promise<Channel> {
  let branch = "";
  try {
    branch = await git(["rev-parse", "--abbrev-ref", "HEAD"], root);
  } catch {}
  return channelFor(setting, branch);
}

export interface UpdateOptions {
  root: string;
  branch?: string; // default main (the stable channel); CHANNEL_BRANCH.edge for edge
  git?: Git;
  /** Runs `bun install --frozen-lockfile` (tests give their own). */
  install?: (root: string) => Promise<void>;
  /** Only move to the newest commit whose checks all passed (GM_UPDATE_REQUIRE_CHECKS=1). */
  requireChecks?: boolean;
  /** Reads a commit's checks (default: GitHub's, through gh; tests give their own). */
  checks?: ReadChecks;
}

/** What a commit's checks add up to. "none" means nothing has reported on it yet. */
export type CheckState = "passed" | "failed" | "pending" | "none";
/** Reads one commit's checks. Throws when they can't be read: no gh, not logged in, offline. */
export type ReadChecks = (sha: string, root: string) => Promise<CheckState>;

/** The commit before the last update, kept in the checkout's own git config so it can be rolled back to. */
export const PREVIOUS_KEY = "grove-bridge.previous";
/** How far back from origin/main to look for a green commit. */
const MAX_CANDIDATES = 20;

const BRIDGE_CODE = /^(bridge\/|package\.json$|bun\.lock)/;
const LOCKFILES = /^(package\.json|bun\.lockb?|bun\.lock)$/;

export async function currentVersion(root: string, git: Git = execGit): Promise<string> {
  try {
    return await git(["rev-parse", "--short", "HEAD"], root);
  } catch {
    return "unknown";
  }
}

export async function checkForUpdate(o: UpdateOptions): Promise<UpdateResult> {
  const git = o.git ?? execGit;
  const branch = o.branch ?? "main";
  const version = await currentVersion(o.root, git);
  const no = (reason: string): UpdateResult => ({ updated: false, reason, version });
  try {
    if ((await git(["rev-parse", "--abbrev-ref", "HEAD"], o.root)) !== branch) return no(`not on ${branch}`);
    if (await git(["status", "--porcelain", "--untracked-files=no"], o.root)) return no("uncommitted changes in the checkout");
    await git(["fetch", "--quiet", "origin", branch], o.root);
    const behind = Number(await git(["rev-list", "--count", `HEAD..origin/${branch}`], o.root));
    if (!behind) return no("up to date");
    try {
      await git(["merge-base", "--is-ancestor", "HEAD", `origin/${branch}`], o.root);
    } catch {
      return no("local commits aren't on origin: not a fast-forward");
    }
    let target = `origin/${branch}`;
    if (o.requireChecks) {
      const green = await newestGreen(o.root, branch, git, o.checks ?? ghChecks());
      if ("reason" in green) return no(green.reason);
      target = green.sha;
    }
    const from = await git(["rev-parse", "HEAD"], o.root);
    const files = (await git(["diff", "--name-only", "HEAD", target], o.root)).split("\n").filter(Boolean);
    await git(["merge", "--ff-only", "--quiet", target], o.root);
    await git(["config", PREVIOUS_KEY, from], o.root);
    if (files.some((f) => LOCKFILES.test(f))) await (o.install ?? defaultInstall)(o.root);
    return { updated: true, from: from.slice(0, 7), to: await currentVersion(o.root, git), restart: files.some((f) => BRIDGE_CODE.test(f)), files };
  } catch (e: any) {
    return no(`update failed: ${String(e?.stderr || e?.message || e).split("\n")[0]}`);
  }
}

/** The newest commit main moved through, ahead of HEAD, whose checks all passed; or why there is none. */
async function newestGreen(root: string, branch: string, git: Git, read: ReadChecks): Promise<{ sha: string } | { reason: string }> {
  // --first-parent: the commits main itself moved through, not ones from inside a merged branch.
  const ahead = (await git(["rev-list", "--first-parent", `--max-count=${MAX_CANDIDATES}`, `HEAD..origin/${branch}`], root)).split("\n").filter(Boolean);
  let newest: CheckState | undefined;
  for (const sha of ahead) {
    let state: CheckState;
    try {
      state = await read(sha, root);
    } catch (e: any) {
      return { reason: `can't read GitHub checks (${String(e?.stderr || e?.message || e).trim().split("\n")[0]}), so not updating` };
    }
    newest ??= state;
    if (state === "passed") return { sha };
  }
  const what = { none: "has no checks yet", pending: "has checks still running", failed: "failed its checks", passed: "" }[newest ?? "none"];
  return { reason: `no green commit to move to: origin/${branch} (${ahead[0]?.slice(0, 7)}) ${what}` };
}

/** Adds up one commit's check runs (Actions, apps) and commit statuses: any failure fails it, anything unfinished leaves it pending. */
export function checkState(runs: { status: string; conclusion: string | null }[], statuses: { state: string }[]): CheckState {
  if (!runs.length && !statuses.length) return "none";
  const ok = new Set(["success", "neutral", "skipped"]);
  if (runs.some((r) => r.status === "completed" && !ok.has(r.conclusion ?? "")) || statuses.some((s) => s.state === "failure" || s.state === "error")) return "failed";
  if (runs.some((r) => r.status !== "completed") || statuses.some((s) => s.state === "pending")) return "pending";
  return "passed";
}

/** owner/name from a GitHub remote URL (https or ssh), or null for anything else. */
export function githubRepo(url: string): string | null {
  const m = url.trim().match(/github\.com[:/]([^/\s]+\/[^/\s]+?)(?:\.git)?\/?$/i);
  return m ? m[1] : null;
}

export type Gh = (args: string[], cwd: string) => Promise<string>;
const execGh: Gh = (args, cwd) =>
  run("gh", args, cwd, 30000).catch((e) => {
    throw e?.code === "ENOENT" ? new Error("gh is not installed") : e;
  });

/** Reads checks from GitHub with `gh api`, for the repo origin points at. */
export function ghChecks(gh: Gh = execGh, git: Git = execGit): ReadChecks {
  return async (sha, root) => {
    const repo = githubRepo(await git(["remote", "get-url", "origin"], root));
    if (!repo) throw new Error("origin isn't a GitHub repo");
    const runs = JSON.parse(await gh(["api", `repos/${repo}/commits/${sha}/check-runs?per_page=100`], root));
    const status = JSON.parse(await gh(["api", `repos/${repo}/commits/${sha}/status`], root));
    return checkState(runs.check_runs ?? [], status.statuses ?? []);
  };
}

async function defaultInstall(root: string): Promise<void> {
  await new Promise<void>((resolve, reject) =>
    execFile(process.execPath, ["install", "--frozen-lockfile"], { cwd: root, timeout: 300000 }, (err) => (err ? reject(err) : resolve())),
  );
}

/**
 * Starts the same command again, detached, once the old server has let go of its port. Its
 * output goes nowhere and nothing watches it, so a supervisor (GM_SUPERVISED=1) is better.
 */
export function respawn(): void {
  const { spawn } = require("node:child_process") as typeof import("node:child_process");
  const child = spawn(process.execPath, process.argv.slice(1), { detached: true, stdio: "ignore", env: process.env, cwd: process.cwd() });
  child.unref();
}
