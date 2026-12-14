// A made-up `grove board --json` document in the real shape.
export const GROVE_DOC = {
  version: 1,
  at: 1700000000,
  herdr: { read: true, why: "" },
  rows: [
    {
      id: "demo\0/dev/demo/quick-Thing",
      repo: "demo",
      path: "/dev/demo/quick-Thing",
      folder: "quick-Thing",
      branch: "quick-Thing",
      kind: "quick",
      state: "in review",
      agent: "blocked",
      agent_top: "blocked",
      workspace: "w1",
      ticket: "",
      status: "",
      summary: "A made-up change",
      pr: { number: 7, state: "OPEN", isDraft: false, reviewDecision: "", url: "https://example.test/pr/7", title: "A made-up change", statusCheckRollup: [{ __typename: "CheckRun", status: "COMPLETED", conclusion: "FAILURE" }] },
      git: { ahead: 2, behind: 0, dirty: 1 },
      models: [{ model: "sonnet-5.5", context: 1000 }],
      running: [],
      needs_you: true,
      pending: false,
    },
  ],
  review_requests: [],
  my_prs: [],
};

/**
 * A second grove on the same machine (like WSL beside Windows): the same repo name, a
 * folder grove A doesn't have, Linux paths, its own herdr whose workspace "w1" is not
 * grove A's "w1", the same row id shape, and a name of its own in its `grove` object.
 */
export const GROVE_DOC_B = {
  ...GROVE_DOC,
  grove: { name: "Linux box", environment: "wsl" },
  rows: [
    {
      ...GROVE_DOC.rows[0],
      id: "demo\0/home/me/dev/demo/quick-Other",
      path: "/home/me/dev/demo/quick-Other",
      folder: "quick-Other",
      branch: "quick-Other",
      workspace: "w1",
      needs_you: false,
      agent: "idle",
      agent_top: "idle",
    },
  ],
  review_requests: [{ repo: "demo", number: 3, title: "Shared review", author: { login: "sam" }, url: "https://example.test/pr/3", isDraft: false }],
};

/**
 * A made-up `grove` object, as `grove info --json` prints it and `board --json` and
 * `epic --json` start with: who the grove is, the contracts it speaks, what it can do.
 */
export const GROVE_SELF = {
  version: 1,
  name: "Desk PC",
  environment: "windows",
  host: "DESK-01",
  dev_root: "C:\\dev",
  pack: "team-setup",
  pack_path: "C:\\dev\\team-setup\\main",
  grove_version: "1.0.0+abc1234",
  contracts: { board: 1, epic: 1, info: 1 },
  features: {
    trackers: ["github", "jira", "none"],
    epics: { available: true, why: "" },
    herdr: { available: true, why: "" },
    tasks: { available: true, why: "", repos: { demo: ["serve"] } },
    serve: { available: true, why: "", repos: ["demo"] },
  },
};

/** The same grove where it can't do much: no Jira login, so no epics; GitHub only; no tasks. */
export const GROVE_SELF_BARE = {
  ...GROVE_SELF,
  name: "Linux box",
  environment: "wsl",
  features: {
    trackers: ["github", "none"],
    epics: { available: false, why: "no JIRA_EMAIL / JIRA_API_TOKEN" },
    herdr: { available: true, why: "" },
    tasks: { available: false, why: "no repo here has a task", repos: {} },
    serve: { available: false, why: "no repo here has a serve task", repos: [] },
  },
};
