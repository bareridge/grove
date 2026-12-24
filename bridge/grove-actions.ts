// What the phone may ask grove to do. Every action is a fixed grove subcommand with
// arguments checked here first: no shell, no free-form flags, never --force, and a
// worktree only by a repo and folder that the board lists right now.
import { execFile } from "node:child_process";
import { READS, type GroveBoard, type RunGrove } from "./grove";
import { slimEpic, type EpicPlan } from "./epic";
import { slimTimeline, type SwitchThread } from "./switch";

/** Runs gh with the given arguments (tests give their own). */
export type RunGh = (args: string[]) => Promise<string>;
export const execGh: RunGh = (args) =>
  new Promise((resolve, reject) =>
    execFile("gh", args, { timeout: 30000, maxBuffer: 8 * 1024 * 1024 }, (err, stdout, stderr) =>
      err ? reject(Object.assign(err, { stdout, stderr })) : resolve(stdout),
    ),
  );

export interface JiraAuth {
  site: string; // yourname.atlassian.net
  email: string;
  token: string;
}
export type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

/** Jira credentials from the same variables grove uses, or null. */
export function jiraFromEnv(env: Record<string, string | undefined>): JiraAuth | null {
  const site = (env.JIRA_SITE || "").replace(/^https?:\/\//, "").replace(/\/+$/, "");
  return site && env.JIRA_EMAIL && env.JIRA_API_TOKEN ? { site, email: env.JIRA_EMAIL, token: env.JIRA_API_TOKEN } : null;
}

/** One open ticket: a GitHub issue or a Jira issue, in a repo grove tracks. */
export interface TicketRow {
  source: "github" | "jira";
  repo: string;
  key: string; // GH-12 or PROJ-123, as a worktree's ticket reads
  start: string; // what `grove new-ticket` takes: #12 or PROJ-123
  title: string;
  status: string; // Jira's status; "open" for GitHub
  labels: string[];
  url: string;
  updatedAt: string;
}

export interface RepoRow {
  name: string;
  from: string;
  scope: string;
  tracker: string;
  defaultChange: string;
  directPush: boolean;
  autoReview: boolean;
  ticketsFolder: string;
}

/**
 * `grove handoff --json`'s answer when the work can go on elsewhere (contract `handoff` 1):
 * the branch is on origin and the worktree clean, and `command` is what continues it on
 * another machine (`grove new-ticket|new-quick ... --from-branch [--base] [--note]`).
 */
export interface HandoffDoc {
  repo: string;
  folder: string;
  branch: string;
  base: string;
  head: string;
  subject: string;
  /** Commits origin has that this worktree lacks: the other machine continues from origin's. */
  behind: number;
  note: string;
  command: string[];
}

export type ActionResult = { ok: boolean; out: string; handoff?: HandoffDoc };

const BRANCH = /^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._\/-]{0,120}$/;
const AGENT = /^[a-z][a-z0-9-]{0,20}$/;
const NOTE_MAX = 2000;

/** The note as grove gets it: one option `--note=<text>`, so a note that starts with "-" is still the note. */
const noteArg = (note: string) => (note ? [`--note=${note}`] : []);

/**
 * The command `grove handoff` printed for another machine, checked and rebuilt: only
 * new-ticket or new-quick, with the options a hand-over has (--from-branch, --base, --note,
 * --agent), each value checked. Anything else is refused, never passed through.
 */
export function continueArgs(command: unknown): { repo: string; args: string[] } | string {
  const bad = "That isn't a hand-over command grove printed.";
  if (!Array.isArray(command) || command.length > 20 || command.some((x) => typeof x !== "string")) return bad;
  const a = (command[0] === "grove" ? command.slice(1) : command) as string[];
  const [sub, repo, ...rest] = a;
  if ((sub !== "new-quick" && sub !== "new-ticket") || !REPO.test(repo ?? "")) return bad;
  const head: string[] = [];
  if (sub === "new-quick") {
    if (!NAME.test(rest[0] ?? "")) return "A name is 1 to 40 letters, digits and hyphens.";
    head.push(rest.shift()!);
  } else {
    if (!KEY.test(rest[0] ?? "")) return "A ticket is GH-12, #12 or PROJ-123.";
    head.push(rest.shift()!);
    if (rest[0] && !rest[0].startsWith("-")) {
      if (!NAME.test(rest[0])) return "A name is 1 to 40 letters, digits and hyphens.";
      head.push(rest.shift()!);
    }
  }
  let from = false, base = "", note = "", agent = "";
  while (rest.length) {
    const opt = rest.shift()!;
    const eq = opt.indexOf("=");
    const [flag, inline] = opt.startsWith("--") && eq > 0 ? [opt.slice(0, eq), opt.slice(eq + 1)] : [opt, null];
    const value = () => (inline ?? rest.shift() ?? "");
    if (flag === "--from-branch" && inline === null) from = true;
    else if (flag === "--base") { base = value(); if (!BRANCH.test(base)) return "That base isn't a branch name."; }
    else if (flag === "--note") { note = value().trim(); if (note.length > NOTE_MAX) return `A hand-over note is up to ${NOTE_MAX} characters.`; }
    else if (flag === "--agent") { agent = value(); if (!AGENT.test(agent)) return "That isn't an agent grove names."; }
    else return `grove printed an option this bridge doesn't pass on: ${flag.slice(0, 40)}`;
  }
  if (!from) return "A hand-over continues a pushed branch: the command needs --from-branch.";
  return { repo, args: [sub, repo, ...head, "--from-branch", ...(base ? ["--base", base] : []), ...(agent ? ["--agent", agent] : []), ...noteArg(note)] };
}

/** A handoff document from grove's JSON, or null when it isn't one this bridge reads. */
export function slimHandoff(o: any): HandoffDoc | null {
  if (!o || typeof o !== "object" || o.ok !== true || (o.version !== undefined && o.version !== 1)) return null;
  const s = (v: unknown) => (typeof v === "string" ? v : "");
  if (!Array.isArray(o.command) || o.command.some((x: unknown) => typeof x !== "string")) return null;
  return {
    repo: s(o.repo), folder: s(o.folder), branch: s(o.branch), base: s(o.base) || "main", head: s(o.head), subject: s(o.subject),
    behind: typeof o.behind === "number" && o.behind > 0 ? o.behind : 0, note: s(o.note), command: o.command,
  };
}

/** The last line of output that parses as a JSON object, or null. */
function lastJson(out: string): any {
  for (const line of out.split("\n").reverse()) {
    const t = line.trim();
    if (!t.startsWith("{")) continue;
    try {
      return JSON.parse(t);
    } catch {}
  }
  return null;
}

const KEY = /^(GH-\d+|#?\d+|[A-Z][A-Z0-9]+-\d+)$/;
const EPIC_KEY = /^[A-Z][A-Z0-9]+-\d+$/;
const NAME = /^[A-Za-z0-9][A-Za-z0-9-]{0,39}$/;
const FOLDER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$/;
const MODEL = /^[a-z0-9][a-z0-9.\-]{0,39}$/i;
const REPO = /^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$/;
const ACCOUNT = /^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$/;
const SCOPE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,30}$/;
const TRACKER = /^(none|github:[\w.-]+\/[\w.-]+|jira:[A-Z][A-Z0-9]+)$/;
const AGENT_NAME = /^[a-z0-9][a-z0-9-]{0,29}$/i;
const PERMISSION_MODES = ["ask", "edits", "auto", "full"];
const URL_OK = /^(https:\/\/[\w.-]+\/[\w./-]+?(\.git)?|git@[\w.-]+:[\w./-]+?(\.git)?)$/;
// The policy keys the phone may change, and what each takes.
const POLICY: Record<string, (v: string) => boolean> = {
  scope: (v) => v === "work" || v === "personal",
  defaultChange: (v) => v === "ticket" || v === "quick",
  directPush: (v) => v === "true" || v === "false",
  autoReview: (v) => v === "true" || v === "false",
  tracker: (v) => TRACKER.test(v),
};

const tail = (s: string, n = 1500) => {
  const t = s.replace(/\x1b\[[0-9;]*[A-Za-z]/g, "").trim();
  return t.length > n ? "…" + t.slice(-n) : t;
};

type Plan = { args: string[]; env?: Record<string, string>; timeoutMs?: number; epic?: string; handoff?: boolean };

// What each epic action asks of `grove epic`, and how long it may take.
const EPIC_STEP: Record<string, { flag: string; timeoutMs: number; herdr?: boolean }> = {
  "epic-start": { flag: "--start", timeoutMs: 180000, herdr: true }, // a worktree, its dependencies, a workspace
  "epic-merge": { flag: "--merge", timeoutMs: 180000 }, // GitHub's merge, then a pull in the branch's worktree
  "epic-done": { flag: "--done", timeoutMs: 60000 }, // Jira only
};

export class GroveActions {
  private repoRows: { at: number; rows: RepoRow[] } | null = null;
  private ticketCache: { at: number; tickets: TicketRow[]; errors: string[] } | null = null;
  private epics = new Map<string, { at: number; plan: Promise<EpicPlan> }>();

  constructor(
    private run: RunGrove,
    private board: GroveBoard,
    private gh: RunGh = execGh,
    private jira: JiraAuth | null = null,
    private http: Fetch = fetch,
  ) {}

  /** `grove policy`'s first table as rows, read at most every 30 s. Each value is
   *  read by its column's header, not its place: grove adds columns (PROTECTED came
   *  between DIRECTPUSH and AUTOREVIEW), and a column this grove doesn't print reads
   *  as its default. */
  async repos(force = false): Promise<RepoRow[]> {
    if (!force && this.repoRows && Date.now() - this.repoRows.at < 30000) return this.repoRows.rows;
    const out = await this.run(["policy"]);
    const rows: RepoRow[] = [];
    let col: Map<string, number> | null = null;
    for (const line of out.split("\n")) {
      if (!col) {
        if (/^REPO\s/.test(line)) col = new Map(line.trim().split(/\s+/).map((h, i) => [h, i]));
        continue;
      }
      if (!line.trim()) break; // only the first table: the repos
      const c = line.trim().split(/\s+/);
      const get = (h: string) => { const i = col!.get(h); return i === undefined ? "" : c[i] ?? ""; };
      if (c.length < 5) continue;
      const tickets = get("TICKETSFOLDER");
      rows.push({ name: get("REPO"), from: get("FROM"), scope: get("SCOPE"), tracker: get("TRACKER"), defaultChange: get("DEFAULT"), directPush: get("DIRECTPUSH") === "true", autoReview: get("AUTOREVIEW") === "true", ticketsFolder: tickets && tickets !== "-" ? tickets : "" });
    }
    this.repoRows = { at: Date.now(), rows };
    return rows;
  }

  async knownRepos(force = false): Promise<Set<string>> {
    return new Set((await this.repos(force)).map((r) => r.name));
  }

  /** Open tickets of every repo tracked in GitHub Issues or Jira (cached 60 s; force to reread). */
  async tickets(force = false): Promise<{ tickets: TicketRow[]; errors: string[] }> {
    if (!force && this.ticketCache && Date.now() - this.ticketCache.at < 60000) return this.ticketCache;
    const repos = await this.repos(true);
    const tickets: TicketRow[] = [];
    const errors: string[] = [];
    await Promise.all(
      repos.map(async (r) => {
        const gh = /^github:(.+)$/.exec(r.tracker)?.[1];
        const jira = /^jira:(.+)$/.exec(r.tracker)?.[1];
        try {
          if (gh) {
            const out = await this.gh(["issue", "list", "-R", gh, "--state", "open", "--limit", "50", "--json", "number,title,labels,url,updatedAt"]);
            for (const i of JSON.parse(out))
              tickets.push({ source: "github", repo: r.name, key: `GH-${i.number}`, start: `#${i.number}`, title: i.title, status: "open", labels: (i.labels || []).map((l: any) => l.name), url: i.url, updatedAt: i.updatedAt });
          } else if (jira) {
            if (!this.jira) throw new Error("JIRA_SITE, JIRA_EMAIL and JIRA_API_TOKEN are not set for the bridge");
            tickets.push(...(await this.jiraIssues(r.name, jira)));
          }
        } catch (e: any) {
          errors.push(`${r.name}: ${String(e?.stderr || e?.message || e).split("\n")[0]}`);
        }
      }),
    );
    tickets.sort((a, b) => (a.updatedAt < b.updatedAt ? 1 : -1));
    this.ticketCache = { at: Date.now(), tickets, errors };
    return this.ticketCache;
  }

  private async jiraIssues(repo: string, project: string): Promise<TicketRow[]> {
    const j = this.jira!;
    const jql = `project = "${project}" AND statusCategory != Done ORDER BY updated DESC`;
    const url = `https://${j.site}/rest/api/3/search/jql?jql=${encodeURIComponent(jql)}&fields=summary,status,labels,updated&maxResults=50`;
    const res = await this.http(url, { headers: { Authorization: "Basic " + Buffer.from(`${j.email}:${j.token}`).toString("base64"), Accept: "application/json" } });
    if (!res.ok) throw new Error(`Jira answered ${res.status}`);
    const doc: any = await res.json();
    return (doc.issues || []).map((i: any) => ({
      source: "jira" as const,
      repo,
      key: i.key,
      start: i.key,
      title: i.fields?.summary ?? i.key,
      status: i.fields?.status?.name ?? "",
      labels: i.fields?.labels ?? [],
      url: `https://${j.site}/browse/${i.key}`,
      updatedAt: i.fields?.updated ?? "",
    }));
  }

  /**
   * The repo of an epic the board shows (its integration branch's, else a step's), or null.
   * Only these epics are read or acted on.
   */
  epicRepo(epic: string): string | null {
    const u = this.board.latest;
    if (!EPIC_KEY.test(epic) || !u || !("board" in u)) return null;
    const rows = u.board.rows.filter((r) => r.epic === epic && REPO.test(r.repo));
    return (rows.find((r) => r.epicBranch) ?? rows[0])?.repo ?? null;
  }

  /** `grove epic <EPIC> --json`, reread when the last read is older than maxAgeMs (one read at a time per epic). */
  async epic(epic: string, maxAgeMs = 10000): Promise<EpicPlan> {
    const repo = this.epicRepo(epic);
    if (!repo) throw new Error("That epic isn't on the board.");
    const had = this.epics.get(epic);
    if (had && Date.now() - had.at < maxAgeMs) return had.plan;
    const plan = this.run(["epic", epic, "--json", "--repo", repo]).then((out) => slimEpic(JSON.parse(out)));
    this.epics.set(epic, { at: Date.now(), plan });
    plan.catch(() => this.epics.get(epic)?.plan === plan && this.epics.delete(epic));
    return plan;
  }

  /** `grove timeline --json`: the moves between agents and accounts, one thread per Desk or worktree. */
  async timeline(): Promise<SwitchThread[]> {
    return slimTimeline(JSON.parse(await this.run(["timeline", "--json"])));
  }

  /** The grove arguments for an epic action: the epic must be on the board, the step a row of its plan. */
  private async planEpic(m: any): Promise<Plan | string> {
    const epic = typeof m.epic === "string" ? m.epic : "";
    const repo = this.epicRepo(epic);
    if (!repo) return "That epic isn't on the board.";
    const base = ["epic", epic, "--repo", repo];
    if (m.action === "epic-add") {
      const summary = (typeof m.summary === "string" ? m.summary : "").replace(/\s+/g, " ").trim();
      if (!summary || summary.length > 200) return "Give the step a summary (up to 200 characters).";
      // --add=<summary>: a summary that starts with "-" is still the summary, not an option.
      return { args: [...base, `--add=${summary}`], timeoutMs: 120000, epic };
    }
    const step = EPIC_STEP[m.action];
    if (!step) return "Unknown action.";
    const key = typeof m.key === "string" ? m.key : "";
    if (!EPIC_KEY.test(key)) return "A step is a ticket key, like PROJ-123.";
    let plan: EpicPlan;
    try {
      plan = await this.epic(epic, 10 * 60000);
    } catch (e: any) {
      return `grove epic failed: ${String(e?.stderr || e?.message || e).split("\n")[0]}`;
    }
    if (!plan.rows.some((r) => r.key === key)) return `${key} isn't a step of ${epic}.`;
    return {
      args: [...base, step.flag, key, ...(m.anyway === true ? ["--anyway"] : [])],
      env: step.herdr ? { HERDR_ENV: "1" } : undefined,
      timeoutMs: step.timeoutMs,
      epic,
    };
  }

  private onBoard(repo: string, folder: string): boolean {
    const u = this.board.latest;
    return !!u && "board" in u && u.board.rows.some((r) => r.repo === repo && r.folder === folder);
  }

  /** Checks the request and returns the grove arguments, or the reason it was refused. */
  async plan(m: any): Promise<Plan | string> {
    const str = (v: unknown) => (typeof v === "string" ? v : "");
    const repo = str(m.repo);
    const herdr = { HERDR_ENV: "1" };
    if (/^epic-/.test(str(m.action))) return this.planEpic(m);
    if (m.action === "add-repo") {
      if (!NAME.test(repo)) return "A repo name is letters, digits and hyphens.";
      if (str(m.url) && !URL_OK.test(str(m.url))) return "That isn't a clone URL.";
      const args = ["add-repo", repo, ...(str(m.url) ? [str(m.url)] : [])];
      for (const [flag, key] of [["--scope", "scope"], ["--tracker", "tracker"], ["--default-change", "defaultChange"]] as const) {
        if (m[key] == null || m[key] === "") continue;
        if (!POLICY[key](str(m[key]))) return `${key} isn't a value grove takes.`;
        args.push(flag, str(m[key]));
      }
      if (m.directPush === true) args.push("--direct-push");
      return { args, timeoutMs: 300000 };
    }
    if (m.action === "continue") {
      const c = continueArgs(m.command);
      if (typeof c === "string") return c;
      if (!(await this.knownRepos()).has(c.repo)) return `${c.repo} isn't a repo of this grove: add it here first (grove add-repo), then continue.`;
      return { args: c.args, env: herdr, timeoutMs: 240000 };
    }
    if (m.action === "switch-bulk") {
      // Every session running `from` that hit its limit (or, without `limited`, all of them), carried to `to`.
      const from = str(m.from), to = str(m.to), account = str(m.account), scope = str(m.scope), only = str(m.repo);
      if (!AGENT_NAME.test(from) || !AGENT_NAME.test(to)) return "That isn't an agent name.";
      if (account && !ACCOUNT.test(account)) return "That isn't an account name.";
      if (scope && !SCOPE.test(scope)) return "That isn't a scope.";
      if (only && (!REPO.test(only) || !(await this.knownRepos()).has(only))) return "Unknown repo.";
      return { args: ["switch", "--from", from, "--to", to, ...(m.limited === false ? [] : ["--limited"]), ...(scope ? ["--scope", scope] : []),
        ...(only ? ["--repo", only] : []), ...(account ? ["--account", account] : [])], env: herdr, timeoutMs: 300000 };
    }
    if (m.action === "switch" && m.desk === true) {
      const to = str(m.to), account = str(m.account), model = str(m.model);
      if (!AGENT_NAME.test(to)) return "That isn't an agent name.";
      if (account && !ACCOUNT.test(account)) return "That isn't an account name.";
      if (model && !MODEL.test(model)) return "That isn't a model name.";
      return { args: ["switch", "desk", "--to", to, ...(account ? ["--account", account] : []), ...(model ? ["--model", model] : [])], env: herdr, timeoutMs: 180000 };
    }
    if (!REPO.test(repo) || !(await this.knownRepos()).has(repo)) return "Unknown repo.";
    switch (m.action) {
      case "handoff": {
        const folder = str(m.folder);
        if (!FOLDER.test(folder) || !this.onBoard(repo, folder)) return "That worktree isn't on the board.";
        const note = str(m.note).trim();
        if (note.length > NOTE_MAX) return `A hand-over note is up to ${NOTE_MAX} characters.`;
        // grove fetches origin to check the branch is pushed, so it may take a moment.
        return { args: ["handoff", repo, folder, "--json", ...noteArg(note)], timeoutMs: 90000, handoff: true };
      }
      case "policy-set": {
        const key = str(m.key);
        const value = String(m.value);
        if (!(key in POLICY) || !POLICY[key](value)) return "grove doesn't take that policy value.";
        return { args: ["policy", repo, "--set", `${key}=${value}`] };
      }
      case "new-quick":
        if (!NAME.test(str(m.name))) return "A name is 1 to 40 letters, digits and hyphens.";
        return { args: ["new-quick", repo, str(m.name)], env: herdr, timeoutMs: 180000 };
      case "new-ticket": {
        if (!KEY.test(str(m.key))) return "A ticket is GH-12, #12 or PROJ-123.";
        const name = str(m.name);
        if (name && !NAME.test(name)) return "A name is 1 to 40 letters, digits and hyphens.";
        return { args: ["new-ticket", repo, str(m.key), ...(name ? [name] : [])], env: herdr, timeoutMs: 180000 };
      }
      case "new-review":
        if (!/^\d{1,7}$/.test(String(m.number ?? ""))) return "A PR number is digits.";
        return { args: ["new-review", repo, String(m.number)], env: herdr, timeoutMs: 180000 };
      case "review-press": {
        // The Run full review button: grove labels the PR full-review (its own checks: autoReviewTiers, the PR open, the head still the one asked about).
        if (!/^\d{1,7}$/.test(String(m.number ?? ""))) return "A PR number is digits.";
        const sha = str(m.sha);
        if (sha && !/^[0-9a-f]{7,64}$/i.test(sha)) return "A commit is hex digits.";
        return { args: ["review-press", repo, String(m.number), ...(sha ? ["--sha", sha] : [])], timeoutMs: 60000 };
      }
      case "nudge": {
        const text = str(m.message).trim();
        if (!/^\d{1,7}$/.test(String(m.number ?? "")) || !text || text.length > 2000) return "A nudge needs a PR number and a message.";
        return { args: ["nudge", repo, String(m.number), "--message", text] };
      }
      case "issue-new":
        return "issue-new";
      case "open":
      case "close":
      case "stop":
      case "remove":
      case "model":
      case "switch-agent":
      case "switch":
      case "mode": {
        const folder = str(m.folder);
        if (!FOLDER.test(folder) || !this.onBoard(repo, folder)) return "That worktree isn't on the board.";
        if (m.action === "open") return { args: ["open", repo, folder, "--no-focus"], env: herdr };
        if (m.action === "close") return { args: ["close", repo, folder], env: herdr };
        if (m.action === "stop") return { args: ["stop", repo, folder], env: herdr };
        if (m.action === "remove") return { args: ["remove", repo, folder, ...(m.closeHolders === true ? ["--close-holders"] : [])], env: herdr, timeoutMs: 120000 };
        if (m.action === "switch-agent") {
          // grove stops the worktree's agent and starts the other with a note: never --force, never --note-only.
          const model = str(m.model);
          if (!AGENT_NAME.test(str(m.agent))) return "That isn't an agent name.";
          if (model && !MODEL.test(model)) return "That isn't a model name.";
          return { args: ["switch-agent", repo, folder, str(m.agent), ...(model ? ["--model", model] : [])], env: herdr, timeoutMs: 120000 };
        }
        if (m.action === "switch") {
          // Across agents and accounts, with a handoff note: grove waits for the old agent to settle (refusing when it is still working), then closes it and starts the new one.
          const model = str(m.model), account = str(m.account);
          if (!AGENT_NAME.test(str(m.to))) return "That isn't an agent name.";
          if (account && !ACCOUNT.test(account)) return "That isn't an account name.";
          if (model && !MODEL.test(model)) return "That isn't a model name.";
          return { args: ["switch", `${repo}/${folder}`, "--to", str(m.to), ...(account ? ["--account", account] : []), ...(model ? ["--model", model] : [])], env: herdr, timeoutMs: 180000 };
        }
        if (m.action === "mode") {
          if (!PERMISSION_MODES.includes(str(m.mode))) return "That isn't a permission mode.";
          return { args: ["mode", repo, folder, str(m.mode)], env: herdr };
        }
        if (!MODEL.test(str(m.model))) return "That isn't a model name.";
        return { args: ["model", str(m.model), repo, folder], env: herdr };
      }
      default:
        return "Unknown action.";
    }
  }

  /** gh issue create in a GitHub-tracked repo; the answer is the new issue's URL. */
  private async newIssue(m: any): Promise<ActionResult> {
    const slug = /^github:(.+)$/.exec((await this.repos()).find((r) => r.name === m.repo)?.tracker ?? "")?.[1];
    const title = typeof m.title === "string" ? m.title.trim() : "";
    const body = typeof m.body === "string" ? m.body.slice(0, 8000) : "";
    if (!slug) return { ok: false, out: "That repo doesn't track its tickets in GitHub Issues." };
    if (!title || title.length > 200) return { ok: false, out: "Give the issue a title (up to 200 characters)." };
    try {
      const out = await this.gh(["issue", "create", "-R", slug, "--title", title, "--body", body, "--assignee", "@me"]);
      this.ticketCache = null;
      const url = out.trim().split("\n").pop() || "";
      const n = /\/issues\/(\d+)$/.exec(url)?.[1];
      if (m.start === true && n) {
        const started = await this.perform({ action: "new-ticket", repo: m.repo, key: `#${n}`, name: m.name });
        return { ok: started.ok, out: started.ok ? `Filed #${n} and started it.\n${started.out}` : `Filed ${url}, but starting it failed: ${started.out}` };
      }
      return { ok: true, out: url || "Created." };
    } catch (e: any) {
      return { ok: false, out: tail(String(e?.stderr || e?.message || e)) };
    }
  }

  /** Removes every done and reviewed worktree, one at a time as `grove remove` would (never --force). */
  private async prune(): Promise<ActionResult> {
    const u = this.board.latest;
    const rows = u && "board" in u ? u.board.rows.filter((r) => (r.state === "done" || r.state === "reviewed") && r.kind !== "main" && FOLDER.test(r.folder)) : [];
    if (!rows.length) return { ok: true, out: "Nothing is done yet." };
    const lines: string[] = [];
    let removed = 0;
    for (const r of rows) {
      try {
        await this.run(["remove", r.repo, r.folder], { env: { HERDR_ENV: "1" }, timeoutMs: 120000 });
        removed++;
      } catch (e: any) {
        lines.push(`${r.folder}: ${tail(String(e?.stderr || e?.stdout || e?.message || e), 160).split("\n").pop()}`);
      }
    }
    this.board.refresh();
    return { ok: removed > 0 || !lines.length, out: [`Removed ${removed} of ${rows.length}.`, ...lines].join("\n") };
  }

  /**
   * grove handoff --json: changes nothing, so no board refresh. Its JSON is the answer: the
   * document when the work can go on elsewhere, else grove's reason (`why`) as it printed it.
   */
  private async handoff(plan: Plan): Promise<ActionResult> {
    let out: string;
    try {
      out = await this.run(plan.args, { timeoutMs: plan.timeoutMs });
    } catch (e: any) {
      const doc = lastJson(String(e?.stdout ?? ""));
      const why = doc && doc.ok === false && typeof doc.why === "string" && doc.why.trim() ? doc.why.trim() : "";
      return { ok: false, out: why || tail(`${e?.stderr ?? ""}\n${e?.stdout ?? ""}`) || String(e?.message ?? e).split("\n")[0] };
    }
    const raw = lastJson(out);
    if (raw && raw.ok === false) return { ok: false, out: String(raw.why ?? "grove refused.") };
    const doc = slimHandoff(raw);
    if (!doc) return { ok: false, out: `grove handoff answered in a shape this bridge doesn't read (handoff JSON version ${READS.handoff}): update grove-bridge or grove.` };
    const at = [doc.head.slice(0, 10), doc.subject].filter(Boolean).join(" ");
    const lines = [`${doc.branch} is on origin and its worktree is clean: it can be continued on another machine.`];
    if (at) lines.push(`At ${at}${doc.base !== "main" ? ` (base ${doc.base})` : ""}.`);
    if (doc.behind) lines.push(`origin has ${doc.behind} commit(s) this worktree lacks: the other machine continues from origin's.`);
    return { ok: true, out: lines.join("\n"), handoff: doc };
  }

  async perform(m: any): Promise<ActionResult> {
    if (m.action === "prune") return this.prune();
    let plan;
    try {
      plan = await this.plan(m);
    } catch (e: any) {
      return { ok: false, out: `grove policy failed: ${String(e?.message ?? e).split("\n")[0]}` };
    }
    if (plan === "issue-new") return this.newIssue(m);
    if (typeof plan === "string") return { ok: false, out: plan };
    if (plan.handoff) return this.handoff(plan);
    try {
      const out = await this.run(plan.args, { env: plan.env, timeoutMs: plan.timeoutMs });
      if (plan.epic) this.epics.delete(plan.epic);
      this.repoRows = null;
      this.board.refresh();
      return { ok: true, out: tail(out) };
    } catch (e: any) {
      if (plan.epic) this.epics.delete(plan.epic);
      this.board.refresh();
      return { ok: false, out: tail(`${e?.stderr ?? ""}\n${e?.stdout ?? ""}`) || String(e?.message ?? e).split("\n")[0] };
    }
  }
}
