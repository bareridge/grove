// An epic's plan for the phone: `grove epic <EPIC> --json` (what grove tui's epic
// screen reads), with every field checked for its type and renamed the way the
// board's are. The phone draws it; grove decides everything it shows.

/** A PR as grove epic reports it: its state is grove's own words ("draft, review required"). */
export interface EpicPr {
  number: number;
  state: string;
  ghState: string; // OPEN, MERGED, CLOSED
  draft: boolean;
  review: string; // "approved", "changes requested", "review required" or ""
  mergeable: string; // "mergeable", "conflicting", "unknown"
  checks: string; // "passing", "pending", "failing" or ""
  base: string;
  url: string;
  title: string;
  /** It goes to another branch than it should. */
  elsewhere: boolean;
}

export interface EpicWorktree {
  repo: string;
  path: string;
  folder: string;
  branch: string;
  elsewhere: boolean;
  agent: string;
  pending: boolean;
}

export interface EpicRow {
  /** null for a worktree cut from the branch whose folder names no ticket. */
  key: string | null;
  isBranchTicket: boolean;
  status: string;
  summary: string;
  worktrees: EpicWorktree[];
  pr: EpicPr | null;
  /** The steps it waits on, with their status. */
  waitsOn: { key: string; status: string }[];
  /** A worktree cut from the branch that is no child of the epic. */
  stray: boolean;
}

export interface EpicPlan {
  epic: string;
  summary: string;
  status: string;
  jira: boolean;
  jiraWhy: string;
  repo: string;
  branch: string;
  branchKey: string;
  branchFolder: string;
  /** Commits on the branch that main lacks, and the reverse; null when grove couldn't count them. */
  ahead: number | null;
  behind: number | null;
  pr: EpicPr | null;
  prWhy: string;
  rows: EpicRow[];
  steps: number;
  done: number;
  /** The steps not finished yet, in the plan's order. */
  open: string[];
  branchOpen: boolean;
  warnings: string[];
  herdrWhy: string;
}

const str = (v: unknown) => (typeof v === "string" ? v : "");
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const count = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const list = (v: unknown): any[] => (Array.isArray(v) ? v : []);

function slimPr(pr: any): EpicPr | null {
  if (!pr || typeof pr !== "object" || !num(pr.number)) return null;
  return {
    number: num(pr.number),
    state: str(pr.state),
    ghState: str(pr.gh_state),
    draft: !!pr.draft,
    review: str(pr.review),
    mergeable: str(pr.mergeable),
    checks: str(pr.checks),
    base: str(pr.base),
    url: str(pr.url),
    title: str(pr.title),
    elsewhere: !!pr.elsewhere,
  };
}

function slimRow(r: any): EpicRow {
  return {
    key: str(r?.key) || null,
    isBranchTicket: !!r?.is_branch_ticket,
    status: str(r?.status),
    summary: str(r?.summary),
    worktrees: list(r?.worktrees).map((w) => ({
      repo: str(w?.repo),
      path: str(w?.path),
      folder: str(w?.folder),
      branch: str(w?.branch),
      elsewhere: !!w?.elsewhere,
      agent: str(w?.agent),
      pending: !!w?.pending,
    })),
    pr: slimPr(r?.pr),
    // grove writes each as a [key, status] pair.
    waitsOn: list(r?.waits_on)
      .filter((w) => Array.isArray(w) && str(w[0]))
      .map((w) => ({ key: str(w[0]), status: str(w[1]) })),
    stray: !!r?.stray,
  };
}

export function slimEpic(doc: any): EpicPlan {
  return {
    epic: str(doc.epic),
    summary: str(doc.summary),
    status: str(doc.status),
    jira: !!doc.jira,
    jiraWhy: str(doc.jira_why),
    repo: str(doc.repo),
    branch: str(doc.branch),
    branchKey: str(doc.branch_key),
    branchFolder: str(doc.branch_folder),
    ahead: count(doc.ahead),
    behind: count(doc.behind),
    pr: slimPr(doc.pr),
    prWhy: str(doc.pr_why),
    rows: list(doc.rows).map(slimRow),
    steps: num(doc.steps),
    done: num(doc.done),
    open: list(doc.open).map(str).filter(Boolean),
    branchOpen: !!doc.branch_open,
    warnings: list(doc.warnings).map(str).filter(Boolean),
    herdrWhy: str(doc.herdr_why),
  };
}
