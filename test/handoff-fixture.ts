// Made-up `grove handoff --json` answers (contract `handoff` 1), in the real shape, and a
// `grove` object of a grove that can hand work over. No real repos, people or machines.
import { GROVE_SELF } from "./grove-fixture";

/** A grove whose `grove info` says it has handoff (features.handoff, contracts.handoff 1). */
export const GROVE_SELF_HANDOFF = {
  ...GROVE_SELF,
  contracts: { ...GROVE_SELF.contracts, handoff: 1 },
  features: { ...GROVE_SELF.features, handoff: { available: true, why: "" } },
  commands: ["handoff --json --note", "new-quick --agent --base --from-branch --model --note", "new-ticket --agent --base --from-branch --model --no-code --no-jira --note"],
};

/** The worktree is clean and its branch pushed: what to run on the other machine. */
export const HANDOFF_OK = {
  version: 1,
  ok: true,
  repo: "demo",
  folder: "GH-12-Widget",
  branch: "GH-12-Widget",
  base: "main",
  head: "0123456789abcdef0123456789abcdef01234567",
  subject: "Draw the widget's first frame",
  behind: 0,
  note: "Tests for the empty state are left.",
  command: ["grove", "new-ticket", "demo", "GH-12", "Widget", "--from-branch", "--note", "Tests for the empty state are left."],
};

/** A quick change cut from an integration branch: the command carries --base. */
export const HANDOFF_OK_QUICK = {
  ...HANDOFF_OK,
  folder: "quick-Tidy",
  branch: "quick-Tidy",
  base: "PROJ-1-Platform",
  behind: 2,
  note: "",
  subject: "Tidy the settings page",
  command: ["grove", "new-quick", "demo", "Tidy", "--from-branch", "--base", "PROJ-1-Platform"],
};

/** Refused: work would be left behind. grove prints this and exits non-zero. */
export const HANDOFF_DIRTY = {
  version: 1,
  ok: false,
  why: "/dev/demo/GH-12-Widget has uncommitted changes, which the other machine would not get. Commit and push them first:\n     M src/widget.ts",
};

export const HANDOFF_UNPUSHED = {
  version: 1,
  ok: false,
  why: "GH-12-Widget has 2 commit(s) not on origin, which the other machine would not get. Push them first: git push",
};
