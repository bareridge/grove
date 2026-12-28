// The Grove board for the phone: `grove board --json` (the rows grove tui shows),
// trimmed to what the app draws. One shared poller serves every phone watching:
// the local read (worktrees, herdr, git: about half a second) every few seconds,
// the full read (GitHub PRs, tickets, review requests) once a minute, and nothing
// at all while no phone has the Grove tab open.
import { execFile } from "node:child_process";
import { slimPlugins, type PluginDecl } from "./plugins";
import { CHAT_AGENTS } from "./state";

export interface GrovePr {
  number: number;
  state: string;
  draft: boolean;
  decision: string;
  url: string;
  title: string;
  checks: { passed: number; failed: number; pending: number };
}

export interface GroveRow {
  id: string;
  repo: string;
  folder: string;
  path: string;
  branch: string;
  kind: string;
  state: string;
  agent: string;
  agentTop: string;
  /** herdr's workspace id, to match the app's panes. */
  workspace: string | null;
  ticket: string;
  ticketStatus: string;
  summary: string;
  pr: GrovePr | null;
  ahead: number;
  behind: number;
  dirty: number;
  base: string;
  /** The epic this worktree belongs to: its integration branch, or a step cut from it. */
  epic: string;
  /** This worktree is the epic's integration branch (its steps' base). */
  epicBranch: boolean;
  needsYou: boolean;
  removing: boolean;
  model: string;
  urls: string[];
  /** The ticket on GitHub (GitHub-tracked repos only). */
  ticketUrl: string;
  /** Something grove started (grove serve, a task) is running in the worktree. */
  running: boolean;
  /** My open PR on this branch, for a reviewer nudge. */
  nudge: { number: number; reviewers: string[]; review: string; waitingDays: number } | null;
  /** Each agent in the worktree with its permission mode (`grove mode`), as grove says it; absent when grove sends none. */
  modes?: RowMode[];
  /** `grove pins`: whether it is pinned, the name it was given ("" for none) and its order by use. Absent from an older grove. */
  pinned?: boolean;
  name?: string;
  use?: number;
  /** The task's helpers (`grove helper`): absent for a task with none, and from an older grove. */
  helpers?: RowHelper[];
  helperCount?: number;
}

/** One helper of a task. It has no row or session pane of its own: it is reached from here. */
export interface RowHelper {
  name: string;
  /** Its part of the work (cut at 2000 characters); "" from an older grove. */
  task: string;
  /** `queued`, `working`, `waiting_leader`, `waiting_user`, `done` or `stopped`, as grove says it; "" from an older grove. */
  stage: string;
  /** Its commits are all in the branch it was cut from. */
  merged: boolean;
  agent: string;
  /** The pane to `chat` or `watch`; "" while it has none here. */
  pane: string;
  /** True when that pane can be shown as a chat. */
  chat: boolean;
}

export function slimHelpers(v: unknown): RowHelper[] {
  if (!Array.isArray(v)) return [];
  return v
    .filter((h) => h && typeof h === "object" && str((h as any).name))
    .map((h: any) => {
      const agent = str(h.agent);
      const pane = str(h.pane);
      return { name: str(h.name), task: str(h.task), stage: str(h.stage), merged: h.merged === true, agent, pane, chat: !!pane && CHAT_AGENTS.has(agent.toLowerCase()) };
    });
}

/** One agent's permission mode: grove's name (`ask`, `edits`, `auto`, `full`, or the agent's own for one grove has none for), the agent's own name, and where grove read it. */
export interface RowMode {
  agent: string;
  mode: string;
  native: string;
  from: string;
}

export interface GroveReview {
  repo: string;
  number: number;
  title: string;
  url: string;
  author: string;
  draft: boolean;
}

/** A PR the review bot skipped or light-reviewed at its current head; only sent with autoReviewTiers. */
export interface GroveBotSkipped {
  repo: string;
  number: number;
  sha: string;
  mode: "skip" | "light";
  why: string;
  title: string;
  url: string;
}

export interface GroveMine {
  repo: string;
  number: number;
  title: string;
  url: string;
  review: string;
  draft: boolean;
  failing: boolean;
}

/** One thing a grove can or can't do here, and what is missing when it can't. */
export interface Feature {
  available: boolean;
  why: string;
}

/** What a grove says it can do (its `grove` object's `features`), as the app reads it. */
export interface GroveFeatures {
  /** The trackers its repos use (jira, github, none); null when the grove doesn't say. */
  trackers: string[] | null;
  epics: Feature;
  herdr: Feature;
  tasks: Feature;
  serve: Feature;
  /**
   * Continuing a change on another machine: `grove handoff` here, `new-ticket|new-quick
   * --from-branch` there (#48). Unlike the others it is off unless the grove says it has it,
   * since no grove older than it does, and a `handoff` contract other than ours turns it off.
   */
  handoff: Feature;
}

/** Who a grove is and what it can do: the `grove` object at the top of its board. */
export interface GroveSelf {
  name: string;
  environment: string;
  host: string;
  version: string;
  /** The contract versions it says it speaks ({board: 1, epic: 1, info: 1}); null when it doesn't list them. */
  contracts: Record<string, number> | null;
  features: GroveFeatures;
  /** The plugins its pack declares (`features.plugins`, grove plugin contract 1); [] when none. */
  plugins: PluginDecl[];
  /** Why this bridge can't read this grove's board (a contract it doesn't speak), or "". */
  unsupported: string;
}

/** The contract versions this bridge reads: `grove board --json` and `grove epic --json`. */
export const READS = { board: 1, epic: 1, handoff: 1 } as const;

const YES: Feature = { available: true, why: "" };
const NO_HANDOFF: Feature = { available: false, why: "this grove is older than grove handoff: update grove to continue its work on another machine" };
/** An older grove that doesn't say what it can do: everything, exactly as before (and no handoff, which came later). */
export const ASSUMED: GroveFeatures = { trackers: null, epics: YES, herdr: YES, tasks: YES, serve: YES, handoff: NO_HANDOFF };

export interface GroveBoardDoc {
  /** The grove's own name for itself (the board's `grove` object), or "" when it doesn't say. */
  groveName: string;
  /** The board's `grove` object, or null from a grove that doesn't send one. */
  self: GroveSelf | null;
  at: number;
  remote: boolean;
  herdr: boolean;
  rows: GroveRow[];
  reviews: GroveReview[];
  mine: GroveMine[];
  /** The PRs the review bot skipped or light-reviewed (act on them with `review-press`); absent when none. */
  botSkipped?: GroveBotSkipped[];
  notes: string[];
  /** A full read got the review requests (false when it couldn't, or on a local read). */
  reviewsRead?: boolean;
  /** A full read got my PRs (false when it couldn't, or on a local read). */
  mineRead?: boolean;
  /** The machine's load (`grove load --json`: free memory, agents, room), for other machines' groves to
   *  balance work; absent from a grove that doesn't send it. */
  load?: MachineLoad;
}

/** What grove says of the machine's load, passed on as it is (only plain values; grove decides what they mean). */
export type MachineLoad = Record<string, string | number | boolean | null>;

export function slimLoad(v: unknown): MachineLoad | undefined {
  if (!v || typeof v !== "object" || Array.isArray(v)) return undefined;
  const out: MachineLoad = {};
  for (const [k, x] of Object.entries(v as Record<string, unknown>)) {
    if (x === null || typeof x === "string" || typeof x === "boolean" || (typeof x === "number" && Number.isFinite(x))) out[k] = x;
  }
  return out;
}

const str = (v: unknown) => (typeof v === "string" ? v : "");
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);

/** CheckRun and StatusContext entries from gh's statusCheckRollup, counted. */
export function countChecks(rollup: unknown) {
  const out = { passed: 0, failed: 0, pending: 0 };
  if (!Array.isArray(rollup)) return out;
  for (const c of rollup) {
    const status = str(c?.status).toUpperCase();
    const verdict = str(c?.conclusion || c?.state).toUpperCase();
    if (c?.__typename === "StatusContext" || (!status && c?.state)) {
      if (verdict === "SUCCESS") out.passed++;
      else if (verdict === "FAILURE" || verdict === "ERROR") out.failed++;
      else out.pending++;
    } else if (status && status !== "COMPLETED") out.pending++;
    else if (["SUCCESS", "NEUTRAL", "SKIPPED"].includes(verdict)) out.passed++;
    else if (verdict) out.failed++;
    else out.pending++;
  }
  return out;
}

function slimPr(pr: any, kind: string): GrovePr | null {
  if (!pr || typeof pr !== "object" || !num(pr.number)) return null;
  // A review checkout's "PR" is only its number and a status line ("PR open, approved").
  if (kind === "review") {
    const text = str(pr.review);
    const state = /merged/i.test(text) ? "MERGED" : /closed/i.test(text) ? "CLOSED" : "OPEN";
    return {
      number: pr.number,
      state,
      draft: /draft/i.test(text),
      decision: /approved/i.test(text) ? "APPROVED" : /changes/i.test(text) ? "CHANGES_REQUESTED" : "",
      url: "",
      title: "",
      checks: { passed: 0, failed: 0, pending: 0 },
    };
  }
  return {
    number: pr.number,
    state: str(pr.state),
    draft: !!pr.isDraft,
    decision: str(pr.reviewDecision),
    url: str(pr.url),
    title: str(pr.title),
    checks: countChecks(pr.statusCheckRollup),
  };
}

/** grove's per-row `modes` (grove 1.x `board --json`), passed on as strings; entries that aren't objects are dropped. */
export function slimModes(v: unknown): RowMode[] {
  if (!Array.isArray(v)) return [];
  return v.filter((m) => m && typeof m === "object").map((m: any) => ({ agent: str(m.agent), mode: str(m.mode), native: str(m.native), from: str(m.from) }));
}

export function slimRow(r: any): GroveRow {
  const kind = str(r.kind);
  const git = r.git && typeof r.git === "object" ? r.git : {};
  const models = Array.isArray(r.models) ? r.models : [];
  const model = str(models[0]?.model || models[0]?.name);
  const modes = slimModes(r.modes);
  const helpers = slimHelpers(r.helpers);
  const urls = Array.isArray(r.running) ? r.running.flatMap((x: any) => (x?.urls && typeof x.urls === "object" ? Object.values(x.urls).map(str) : [])) : [];
  return {
    id: str(r.id) || `${str(r.repo)}\0${str(r.path)}`,
    repo: str(r.repo),
    folder: str(r.folder),
    path: str(r.path),
    branch: str(r.branch),
    kind,
    state: str(r.state),
    agent: str(r.agent),
    agentTop: str(r.agent_top),
    workspace: typeof r.workspace === "string" ? r.workspace : null,
    ticket: str(r.ticket),
    ticketStatus: str(r.status),
    summary: str(r.summary),
    pr: slimPr(r.pr, kind),
    ahead: num(git.ahead),
    behind: num(git.behind),
    dirty: num(git.dirty),
    base: str(r.base),
    epic: str(r.epic),
    epicBranch: !!r.epic_branch,
    needsYou: !!r.needs_you,
    removing: !!r.pending,
    model,
    urls: urls.filter(Boolean),
    ...(typeof r.pinned === "boolean" ? { pinned: r.pinned, name: str(r.name), use: num(r.use) } : {}),
    ticketUrl: str(r.tracker) === "github" && str(r.tracker_repo) && /^GH-(\d+)$/.test(str(r.ticket)) ? `https://github.com/${str(r.tracker_repo)}/issues/${str(r.ticket).slice(3)}` : "",
    running: Array.isArray(r.running) && r.running.length > 0,
    nudge:
      r.mine && typeof r.mine === "object" && num(r.mine.number)
        ? { number: num(r.mine.number), reviewers: (Array.isArray(r.mine.reviewers) ? r.mine.reviewers : []).map(str).filter(Boolean), review: str(r.mine.review), waitingDays: num(r.mine.waiting_days) }
        : null,
    ...(modes.length ? { modes } : {}),
    ...(helpers.length ? { helpers, helperCount: helpers.length } : {}),
  };
}

/**
 * The board's `grove` object (grove info --json's), read the way grove means it:
 * - no object at all is an older grove: null, and everything is assumed as before;
 * - an object with no `features` says who it is but not what it can do: everything assumed;
 * - a `features` object is the grove's word: a feature it doesn't list it doesn't have
 *   ("absent or false rather than guessed"), except `trackers`, where tickets come from
 *   each repo's own tracker anyway, so an unlisted one leaves them all shown;
 * - `contracts`, when sent, must include the versions this bridge reads: a board it
 *   doesn't read makes the grove unsupported, an epic plan it doesn't read turns epics off.
 */
export function slimSelf(g: unknown): GroveSelf | null {
  if (!g || typeof g !== "object" || Array.isArray(g)) return null;
  const o = g as any;
  const listed = o.features && typeof o.features === "object" && !Array.isArray(o.features) ? o.features : null;
  const feature = (name: string): Feature => {
    if (!listed) return YES;
    const f = listed[name];
    if (f === true) return YES;
    if (!f || typeof f !== "object") return { available: false, why: `this grove doesn't say it has ${name}` };
    return { available: f.available === true, why: f.available === true ? "" : str(f.why) || `${name} isn't available` };
  };
  const trackers = listed && Array.isArray(listed.trackers) ? [...new Set(listed.trackers.filter((t: unknown) => typeof t === "string" && t).map((t: string) => t.toLowerCase()))] as string[] : null;
  const contracts = o.contracts && typeof o.contracts === "object" && !Array.isArray(o.contracts) ? o.contracts : null;
  // What a contract version means for this bridge: "" when it reads it, else why not.
  const speaks = (doc: keyof typeof READS) => {
    if (!contracts) return "";
    const v = contracts[doc];
    if (v === READS[doc]) return "";
    return typeof v === "number" ? `grove's ${doc} JSON is version ${v}, and this app reads version ${READS[doc]}` : `grove doesn't list the ${doc} JSON (version ${READS[doc]}) among its contracts`;
  };
  let epics = feature("epics");
  const epicWhy = speaks("epic");
  if (epics.available && epicWhy) epics = { available: false, why: epicWhy };
  const boardWhy = speaks("board");
  // Absent means off: a grove that doesn't list handoff can't do it.
  let handoff = listed && listed.handoff ? feature("handoff") : NO_HANDOFF;
  const handoffWhy = speaks("handoff");
  if (handoff.available && handoffWhy) handoff = { available: false, why: handoffWhy };
  return {
    name: str(o.name).trim().slice(0, 40),
    environment: str(o.environment),
    host: str(o.host),
    version: str(o.grove_version),
    contracts: contracts ? (Object.fromEntries(Object.entries(contracts).filter(([, v]) => typeof v === "number" && Number.isFinite(v))) as Record<string, number>) : null,
    features: { trackers, epics, herdr: feature("herdr"), tasks: feature("tasks"), serve: feature("serve"), handoff },
    plugins: listed ? slimPlugins(listed.plugins) : [],
    unsupported: boardWhy ? `${boardWhy}: update grove-bridge, or grove, so both speak the same version.` : "",
  };
}

export function slimBoard(doc: any): GroveBoardDoc {
  const notes: string[] = [];
  if (str(doc.review_requests_why)) notes.push(`review requests not read: ${str(doc.review_requests_why)}`);
  if (str(doc.my_prs_why)) notes.push(`my PRs not read: ${str(doc.my_prs_why)}`);
  if (doc.herdr && !doc.herdr.read) notes.push(`herdr not read: ${str(doc.herdr.why)}`);
  const self = slimSelf(doc.grove);
  const botSkipped: GroveBotSkipped[] = (Array.isArray(doc.bot_skipped) ? doc.bot_skipped : [])
    .filter((p: any) => p && (p.mode === "skip" || p.mode === "light"))
    .map((p: any) => ({ repo: str(p.repo), number: num(p.pr), sha: str(p.sha), mode: p.mode, why: str(p.why), title: str(p.title), url: str(p.url) }));
  return {
    groveName: self?.name ?? "",
    self,
    at: num(doc.at) * 1000 || Date.now(),
    remote: !!doc.remote_read,
    herdr: !!doc.herdr?.read,
    rows: (Array.isArray(doc.rows) ? doc.rows : []).map(slimRow),
    reviews: (Array.isArray(doc.review_requests) ? doc.review_requests : []).map((p: any) => ({
      repo: str(p.repo),
      number: num(p.number),
      title: str(p.title),
      url: str(p.url),
      author: str(p.author?.login || p.author),
      draft: !!p.isDraft,
    })),
    mine: (Array.isArray(doc.my_prs) ? doc.my_prs : []).map((p: any) => ({
      repo: str(p.repo),
      number: num(p.number),
      title: str(p.title),
      url: str(p.url),
      review: str(p.review),
      draft: !!p.isDraft,
      failing: !!p.failing,
    })),
    ...(botSkipped.length ? { botSkipped } : {}),
    notes,
    reviewsRead: !!doc.remote_read && !str(doc.review_requests_why),
    mineRead: !!doc.remote_read && !str(doc.my_prs_why),
    ...(slimLoad(doc.load) ? { load: slimLoad(doc.load) } : {}),
  };
}

/**
 * Puts the last full read's network-sourced fields (PR, ticket, state) on a fresh
 * local read, so rows move with herdr and git every few seconds while GitHub is
 * asked once a minute.
 */
export function overlay(local: GroveBoardDoc, full: GroveBoardDoc | null): GroveBoardDoc {
  if (!full) return local;
  const byId = new Map(full.rows.map((r) => [r.id, r]));
  const rows = local.rows.map((r) => {
    const f = byId.get(r.id);
    if (!f) return r;
    const busy = r.agentTop === "working" || r.agentTop === "blocked";
    return {
      ...r,
      pr: f.pr,
      ticketStatus: f.ticketStatus || r.ticketStatus,
      summary: f.summary || r.summary,
      epic: f.epic || r.epic,
      epicBranch: r.epicBranch || f.epicBranch,
      state: busy ? "active" : f.state || r.state,
      needsYou: r.needsYou || (f.pr?.state === "OPEN" && (f.pr.checks.failed > 0 || f.pr.decision === "CHANGES_REQUESTED")),
    };
  });
  return { ...local, groveName: local.groveName || full.groveName, self: local.self ?? full.self, remote: true, rows, reviews: full.reviews, mine: full.mine, ...(full.botSkipped ? { botSkipped: full.botSkipped } : {}), reviewsRead: full.reviewsRead, mineRead: full.mineRead, notes: [...new Set([...local.notes, ...full.notes])] };
}

export interface RunOptions {
  cwd?: string;
  env?: Record<string, string>;
  timeoutMs?: number;
}
export type RunGrove = (args: string[], opts?: RunOptions) => Promise<string>;

/**
 * Runs grove as `command` (the program and any arguments before grove's own, like
 * `wsl.exe ... grove`) followed by `args`. No shell: each argument reaches grove as is.
 */
export function execGrove(command: string | string[], timeoutMs = 45000): RunGrove {
  const [bin, ...pre] = typeof command === "string" ? [command] : command;
  return (args, opts) =>
    new Promise((resolve, reject) => {
      const child = execFile(bin, [...pre, ...args], { timeout: opts?.timeoutMs ?? timeoutMs, maxBuffer: 16 * 1024 * 1024, env: { ...process.env, ...opts?.env }, cwd: opts?.cwd }, (err, stdout, stderr) => {
        // grove prints its refusals on stderr and exits non-zero: the caller gets both.
        if (err && !stdout && !(opts && "env" in opts)) reject(err);
        else if (err) reject(Object.assign(err, { stdout, stderr }));
        else resolve(opts && "env" in opts && stderr ? `${stdout}\n${stderr}` : stdout);
      });
      // grove never reads from the bridge, and wsl.exe doesn't exit until its stdin closes.
      child.stdin?.end();
    });
}

export interface GroveBoardOptions {
  run: RunGrove;
  localMs?: number;
  fullMs?: number;
}

/** A board, or why there is none: `unsupported` when the grove answered in a contract this bridge doesn't read. */
export type BoardUpdate = { board: GroveBoardDoc } | { error: string; unsupported?: boolean; groveName?: string };

export class GroveBoard {
  latest: BoardUpdate | null = null;
  private full: GroveBoardDoc | null = null;
  private listeners = new Set<(u: BoardUpdate) => void>();
  /** Background listeners (notifications): they keep the board read, slowly, while no phone watches. */
  private watchers = new Set<(u: BoardUpdate) => void>();
  private slow = { fullMs: 300000, localMs: 0 };
  private mode: "" | "fast" | "slow" = "";
  private timers: ReturnType<typeof setInterval>[] = [];
  private busy = { local: false, full: false };
  private lastJson = "";

  constructor(private o: GroveBoardOptions) {}

  /** Starts polling with the first listener, stops with the last. Gets the latest read at once. */
  subscribe(fn: (u: BoardUpdate) => void): () => void {
    this.listeners.add(fn);
    if (this.latest) fn(this.latest);
    this.reschedule();
    return () => {
      this.listeners.delete(fn);
      this.reschedule();
    };
  }

  /**
   * Like subscribe, for a reader in the background: while a phone watches, it gets the
   * phone's reads at no extra cost; while none does, the board is read on the slower
   * schedule given (a full read every fullMs, a local one every localMs, 0 for none).
   */
  watch(fn: (u: BoardUpdate) => void, every: { fullMs: number; localMs: number }): () => void {
    this.watchers.add(fn);
    this.slow = every;
    if (this.latest) fn(this.latest);
    this.reschedule();
    return () => {
      this.watchers.delete(fn);
      this.reschedule();
    };
  }

  /** The latest board; with none read yet, read once now (the quick, local way). */
  async current(): Promise<BoardUpdate | null> {
    if (!this.latest) await this.read(false);
    return this.latest;
  }

  /** Reads now (the phone's pull to refresh), the full way. */
  refresh() {
    void this.read(true);
  }

  /** Phones watching: every few seconds. Only background readers: slowly. Nobody: no reads at all. */
  private reschedule() {
    const want = this.listeners.size ? "fast" : this.watchers.size ? "slow" : "";
    if (want === this.mode) return;
    const was = this.mode;
    this.mode = want;
    for (const t of this.timers) clearInterval(t);
    this.timers = [];
    if (!want) return;
    const fullMs = want === "fast" ? (this.o.fullMs ?? 60000) : this.slow.fullMs;
    const localMs = want === "fast" ? (this.o.localMs ?? 5000) : this.slow.localMs;
    // A phone opening the board reads at once, and so does the first background reader;
    // a phone leaving hands over to the slow schedule without an extra read.
    if (want === "fast" || !was) void this.read(true);
    if (localMs > 0) this.timers.push(setInterval(() => void this.read(false), localMs));
    this.timers.push(setInterval(() => void this.read(true), fullMs));
  }

  private async read(full: boolean) {
    const k = full ? "full" : "local";
    if (this.busy[k]) return;
    this.busy[k] = true;
    try {
      const out = await this.o.run(full ? ["board", "--json"] : ["board", "--json", "--local"]);
      const doc = slimBoard(JSON.parse(out));
      // A board in a version this bridge doesn't read is shown as unsupported, never half-drawn.
      if (doc.self?.unsupported) return this.publish({ error: doc.self.unsupported, unsupported: true, groveName: doc.groveName });
      if (full) this.full = doc;
      this.publish({ board: full ? doc : overlay(doc, this.full) });
    } catch (e: any) {
      const missing = e?.code === "ENOENT";
      this.publish({ error: missing ? "The grove command isn't installed on this machine." : `grove board failed: ${String(e?.message ?? e).split("\n")[0].slice(0, 200)}` });
    } finally {
      this.busy[k] = false;
    }
  }

  private publish(u: BoardUpdate) {
    // A read that changed nothing (the common case) isn't sent again.
    const json = JSON.stringify("board" in u ? { ...u.board, at: 0 } : u);
    if (json === this.lastJson) return;
    this.lastJson = json;
    this.latest = u;
    for (const fn of this.listeners) fn(u);
    for (const fn of this.watchers) fn(u);
  }
}
