// A made-up `grove epic <EPIC> --json` document in the real shape, and the board rows
// that go with it: an epic whose integration branch has a worktree, one step merged,
// one in review, one waiting on it, one ready to start, and a stray worktree.
import { GROVE_DOC } from "./grove-fixture";

const pr = (number: number, o: any = {}) => ({
  number,
  state: "open",
  gh_state: "OPEN",
  draft: false,
  review: "",
  mergeable: "mergeable",
  checks: "passing",
  base: "DEMO-2-Engine",
  url: `https://example.test/pr/${number}`,
  title: `PR ${number}`,
  elsewhere: false,
  ...o,
});
const tree = (folder: string, agent = "idle") => ({ repo: "demo", path: `/dev/demo/${folder}`, folder, branch: folder, elsewhere: false, agent, pending: false });

export const EPIC_DOC = {
  epic: "DEMO-1",
  summary: "Rebuild the report engine",
  status: "In Progress",
  jira: true,
  jira_why: "",
  repo: "demo",
  branch: "DEMO-2-Engine",
  branch_key: "DEMO-2",
  branch_folder: "DEMO-2-Engine",
  ahead: 4,
  behind: 1,
  pr: pr(20, { state: "draft, review required", draft: true, review: "review required", checks: "", base: "main" }),
  pr_why: "",
  rows: [
    { key: "DEMO-2", is_branch_ticket: true, status: "In Progress", summary: "The engine's integration branch", worktrees: [tree("DEMO-2-Engine")], pr: pr(20, { state: "draft, review required", draft: true, review: "review required", checks: "", base: "main" }), waits_on: [["DEMO-3", "Done"]], stray: false },
    { key: "DEMO-3", is_branch_ticket: false, status: "Done", summary: "A new data model", worktrees: [], pr: pr(21, { state: "merged", gh_state: "MERGED", mergeable: "unknown", checks: "" }), waits_on: [], stray: false },
    { key: "DEMO-4", is_branch_ticket: false, status: "In Review", summary: "Charts on the new model", worktrees: [tree("DEMO-4-Charts", "working")], pr: pr(22, { review: "review required", checks: "pending" }), waits_on: [["DEMO-3", "Done"]], stray: false },
    { key: "DEMO-5", is_branch_ticket: false, status: "Backlog", summary: "Export the charts", worktrees: [], pr: null, waits_on: [["DEMO-4", "In Review"]], stray: false },
    { key: "DEMO-6", is_branch_ticket: false, status: "Backlog", summary: "Schedule reports", worktrees: [], pr: null, waits_on: [], stray: false },
    { key: null, is_branch_ticket: false, status: "(not a child)", summary: "", worktrees: [tree("quick-Tidy")], pr: null, waits_on: [], stray: true },
  ],
  steps: 4,
  done: 1,
  open: ["DEMO-4", "DEMO-5", "DEMO-6"],
  branch_open: true,
  warnings: [],
  herdr_why: "",
};

const boardRow = (folder: string, o: any) => ({
  ...GROVE_DOC.rows[0],
  id: `demo\0/dev/demo/${folder}`,
  path: `/dev/demo/${folder}`,
  folder,
  branch: folder,
  kind: "ticket",
  state: "active",
  agent: "idle",
  agent_top: "idle",
  workspace: null,
  needs_you: false,
  pr: null,
  ...o,
});

/** The board with the epic on it: its branch's row (epic_branch) and a step cut from it, besides the fixture's row. */
export const EPIC_BOARD_DOC = {
  ...GROVE_DOC,
  rows: [
    ...GROVE_DOC.rows,
    boardRow("DEMO-2-Engine", { ticket: "DEMO-2", base: "main", epic: "DEMO-1", epic_branch: true }),
    boardRow("DEMO-4-Charts", { ticket: "DEMO-4", base: "DEMO-2-Engine", epic: "DEMO-1", epic_branch: false, state: "in review" }),
  ],
};
