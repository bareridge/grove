import { describe, expect, test } from "bun:test";
import { GroveActions } from "../bridge/grove-actions";
import { GroveBoard, slimBoard, type RunGrove } from "../bridge/grove";
import { GROVE_DOC } from "./grove-fixture";

const POLICY = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECTPUSH  AUTOREVIEW  TICKETSFOLDER\ndemo  x  work  github:me/demo  quick  false  false  -\nother  x  work  none  quick  true  false  -\njw  x  work  jira:JW  ticket  false  false  -\n\nWorktree setup\nREPO  SETTING  VALUE  FROM\ndemo  copy  .env  built-in\n";

function setup() {
  const calls: { args: string[]; env?: Record<string, string> }[] = [];
  const run: RunGrove = async (args, opts) => {
    if (args[0] === "policy" && args.length === 1) return POLICY;
    if (args[0] === "board") return JSON.stringify(GROVE_DOC);
    calls.push({ args, env: opts?.env });
    return "done\n";
  };
  const board = new GroveBoard({ run });
  (board as any).latest = slimBoard(GROVE_DOC) && { board: slimBoard(GROVE_DOC) };
  const ghCalls: string[][] = [];
  const gh = async (args: string[]) => {
    ghCalls.push(args);
    if (args[1] === "create") return "https://github.com/me/demo/issues/42\n";
    return JSON.stringify([{ number: 7, title: "Old", labels: [{ name: "bug" }], url: "u7", updatedAt: "2026-01-01" }, { number: 9, title: "New", labels: [], url: "u9", updatedAt: "2026-02-01" }]);
  };
  return { calls, ghCalls, actions: new GroveActions(run, board, gh), row: GROVE_DOC.rows[0] };
}

describe("grove actions", () => {
  test("starts a quick change in a known repo only, with a safe name", async () => {
    const { actions, calls } = setup();
    expect((await actions.perform({ action: "new-quick", repo: "demo", name: "Fix-It" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["new-quick", "demo", "Fix-It"]);
    expect(calls[0].env?.HERDR_ENV).toBe("1");
    for (const bad of [{ repo: "nope", name: "x" }, { repo: "demo", name: "a b; rm" }, { repo: "demo", name: "--force" }]) {
      expect((await actions.perform({ action: "new-quick", ...bad })).ok).toBe(false);
    }
    expect(calls.length).toBe(1);
  });

  test("a ticket key is checked, and remove never gets --force", async () => {
    const { actions, calls, row } = setup();
    expect((await actions.perform({ action: "new-ticket", repo: "demo", key: "x y" })).ok).toBe(false);
    expect((await actions.perform({ action: "new-ticket", repo: "demo", key: "GH-12", name: "Thing" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["new-ticket", "demo", "GH-12", "Thing"]);
    const r = await actions.perform({ action: "remove", repo: row.repo, folder: row.folder, force: true });
    expect(calls.at(-1)?.args.includes("--force")).toBe(false);
    expect(r.ok === (calls.at(-1)?.args[0] === "remove")).toBe(true);
  });

  test("a worktree that is not on the board is refused", async () => {
    const { actions, calls } = setup();
    const r = await actions.perform({ action: "remove", repo: "demo", folder: "nothing-here" });
    expect(r.ok).toBe(false);
    expect(calls.length).toBe(0);
  });
});

describe("issues", () => {
  test("lists open issues of GitHub-tracked repos only, newest first", async () => {
    const { actions, ghCalls } = setup();
    const r = await actions.tickets();
    expect(r.tickets.filter((i) => i.source === "github").map((i) => [i.repo, i.key, i.start, i.labels])).toEqual([["demo", "GH-9", "#9", []], ["demo", "GH-7", "#7", ["bug"]]]);
    expect(ghCalls.length).toBe(1);
    expect(ghCalls[0]).toContain("me/demo");
  });

  test("creates an issue only in a GitHub-tracked repo, with a title", async () => {
    const { actions, ghCalls } = setup();
    const ok = await actions.perform({ action: "issue-new", repo: "demo", title: "  Fix it ", body: "why" });
    expect(ok).toEqual({ ok: true, out: "https://github.com/me/demo/issues/42" });
    expect(ghCalls[0]).toEqual(["issue", "create", "-R", "me/demo", "--title", "Fix it", "--body", "why", "--assignee", "@me"]);
    expect((await actions.perform({ action: "issue-new", repo: "other", title: "x" })).ok).toBe(false);
    expect((await actions.perform({ action: "issue-new", repo: "demo", title: " " })).ok).toBe(false);
  });

  test("an existing issue starts as a ticket by its number", async () => {
    const { actions, calls } = setup();
    expect((await actions.perform({ action: "new-ticket", repo: "demo", key: "#7" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["new-ticket", "demo", "#7"]);
  });
});

describe("more actions", () => {
  test("a review needs a PR number; park closes a worktree that is on the board", async () => {
    const { actions, calls, row } = setup();
    expect((await actions.perform({ action: "new-review", repo: "demo", number: "12; ls" })).ok).toBe(false);
    expect((await actions.perform({ action: "new-review", repo: "demo", number: "12" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["new-review", "demo", "12"]);
    await actions.perform({ action: "close", repo: row.repo, folder: row.folder });
    expect(calls.at(-1)?.args).toEqual(["close", row.repo, row.folder]);
  });

  test("filing an issue can start it as a ticket in one go", async () => {
    const { actions, calls } = setup();
    const r = await actions.perform({ action: "issue-new", repo: "demo", title: "Do it", start: true, name: "DoIt" });
    expect(r.ok).toBe(true);
    expect(calls.at(-1)?.args).toEqual(["new-ticket", "demo", "#42", "DoIt"]);
  });
});

describe("jira, repos and policy", () => {
  const jiraDoc = { issues: [{ key: "JW-4", fields: { summary: "Fix login", status: { name: "In Progress" }, labels: ["web"], updated: "2026-03-01T00:00:00.000Z" } }] };

  test("Jira tickets come from the REST API with basic auth, and are skipped with a reason when there are no credentials", async () => {
    const { calls: _c, ghCalls: _g } = setup();
    const urls: { url: string; auth: string }[] = [];
    const http = (async (url: string, init?: RequestInit) => {
      urls.push({ url, auth: String((init?.headers as any)?.Authorization) });
      return new Response(JSON.stringify(jiraDoc), { status: 200 });
    }) as any;
    const mk = (jira: any) => {
      const t = setup();
      return new GroveActions(async (a) => (a[0] === "policy" ? POLICY : "{}"), (t.actions as any).board, async () => "[]", jira, http);
    };
    const withJira = await mk({ site: "x.atlassian.net", email: "a@b.c", token: "t" }).tickets(true);
    expect(withJira.tickets).toEqual([{ source: "jira", repo: "jw", key: "JW-4", start: "JW-4", title: "Fix login", status: "In Progress", labels: ["web"], url: "https://x.atlassian.net/browse/JW-4", updatedAt: "2026-03-01T00:00:00.000Z" }]);
    expect(urls[0].url).toContain("project%20%3D%20%22JW%22");
    expect(urls[0].auth).toBe("Basic " + Buffer.from("a@b.c:t").toString("base64"));
    const without = await mk(null).tickets(true);
    expect(without.tickets).toEqual([]);
    expect(without.errors[0]).toContain("jw:");
  });

  test("the repos list is parsed from grove policy", async () => {
    const { actions } = setup();
    const rows = await actions.repos();
    expect(rows.map((r) => [r.name, r.tracker, r.defaultChange, r.directPush])).toEqual([["demo", "github:me/demo", "quick", false], ["other", "none", "quick", true], ["jw", "jira:JW", "ticket", false]]);
  });

  test("the repos list reads each value by its column's header, as grove prints it today", async () => {
    // grove policy as it prints now: PROTECTED sits between DIRECTPUSH and AUTOREVIEW.
    const today = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECTPUSH  PROTECTED  AUTOREVIEW  TICKETSFOLDER\n" +
      "app  repos.local.json  work  jira:JW  ticket  false  true  false  -\n" +
      "notes  repos.local.json  work  jira:JW  ticket  true  false  true  tickets\n\nWorktree setup\n";
    const actions = new GroveActions(async () => today, new GroveBoard({ run: async () => "{}" }));
    const rows = await actions.repos();
    expect(rows.map((r) => [r.name, r.directPush, r.autoReview, r.ticketsFolder])).toEqual([["app", false, false, ""], ["notes", true, true, "tickets"]]);
  });

  test("a column the grove doesn't print reads as its default", async () => {
    const older = "REPO  FROM  SCOPE  TRACKER  DEFAULT  DIRECTPUSH\napp  x  work  none  quick  true\n";
    const actions = new GroveActions(async () => older, new GroveBoard({ run: async () => "{}" }));
    expect(await actions.repos()).toEqual([{ name: "app", from: "x", scope: "work", tracker: "none", defaultChange: "quick", directPush: true, autoReview: false, ticketsFolder: "" }]);
  });

  test("policy changes take only known keys and values", async () => {
    const { actions, calls } = setup();
    expect((await actions.perform({ action: "policy-set", repo: "demo", key: "directPush", value: true })).ok).toBe(true);
    expect(calls[0].args).toEqual(["policy", "demo", "--set", "directPush=true"]);
    for (const bad of [{ key: "url", value: "x" }, { key: "scope", value: "everyone" }, { key: "tracker", value: "github:a b" }, { key: "directPush", value: "yes" }])
      expect((await actions.perform({ action: "policy-set", repo: "demo", ...bad })).ok).toBe(false);
    expect(calls.length).toBe(1);
  });

  test("add-repo checks the name, url and policy values", async () => {
    const { actions, calls } = setup();
    const ok = await actions.perform({ action: "add-repo", repo: "newrepo", url: "https://github.com/me/newrepo.git", scope: "personal", tracker: "github:me/newrepo", defaultChange: "quick", directPush: true });
    expect(ok.ok).toBe(true);
    expect(calls[0].args).toEqual(["add-repo", "newrepo", "https://github.com/me/newrepo.git", "--scope", "personal", "--tracker", "github:me/newrepo", "--default-change", "quick", "--direct-push"]);
    for (const bad of [{ repo: "a b" }, { repo: "ok", url: "file:///etc/passwd" }, { repo: "ok", url: "https://x/y; rm" }, { repo: "ok", scope: "x" }])
      expect((await actions.perform({ action: "add-repo", ...bad })).ok).toBe(false);
    expect(calls.length).toBe(1);
  });

  test("prune removes done and reviewed worktrees one by one and reports failures", async () => {
    const t = setup();
    const doc = slimBoard({ ...GROVE_DOC, rows: [
      { ...GROVE_DOC.rows[0], folder: "quick-A", state: "done" },
      { ...GROVE_DOC.rows[0], folder: "quick-B", state: "reviewed" },
      { ...GROVE_DOC.rows[0], folder: "quick-C", state: "active" },
    ] });
    (t.actions as any).board.latest = { board: doc };
    const seen: string[] = [];
    (t.actions as any).run = async (a: string[]) => {
      if (a[0] === "remove") {
        seen.push(a[2]);
        if (a[2] === "quick-B") throw Object.assign(new Error("x"), { stderr: "not merged" });
      }
      return "";
    };
    const r = await t.actions.perform({ action: "prune" });
    expect(seen).toEqual(["quick-A", "quick-B"]);
    expect(r.out).toContain("Removed 1 of 2.");
    expect(r.out).toContain("quick-B");
  });

  test("a nudge needs a PR number and a message", async () => {
    const { actions, calls } = setup();
    expect((await actions.perform({ action: "nudge", repo: "demo", number: "7", message: "" })).ok).toBe(false);
    expect((await actions.perform({ action: "nudge", repo: "demo", number: "7", message: "Please look" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["nudge", "demo", "7", "--message", "Please look"]);
  });
});

describe("switch-agent and mode", () => {
  test("switch-agent runs grove's command with herdr's env, with and without a model", async () => {
    const { actions, calls, row } = setup();
    expect((await actions.perform({ action: "switch-agent", repo: row.repo, folder: row.folder, agent: "opencode" })).ok).toBe(true);
    expect(calls[0].args).toEqual(["switch-agent", row.repo, row.folder, "opencode"]);
    expect(calls[0].env?.HERDR_ENV).toBe("1");
    expect((await actions.perform({ action: "switch-agent", repo: row.repo, folder: row.folder, agent: "claude", model: "opus" })).ok).toBe(true);
    expect(calls[1].args).toEqual(["switch-agent", row.repo, row.folder, "claude", "--model", "opus"]);
    expect((await actions.perform({ action: "switch-agent", repo: row.repo, folder: row.folder, agent: "codex", model: "" })).ok).toBe(true);
    expect(calls[2].args).toEqual(["switch-agent", row.repo, row.folder, "codex"]);
  });

  test("switch-agent refuses what isn't a worktree, an agent name or a model, without running grove", async () => {
    const { actions, calls, row } = setup();
    const go = (o: object) => actions.perform({ action: "switch-agent", repo: row.repo, folder: row.folder, agent: "claude", ...o });
    expect(await go({ folder: "quick-Gone" })).toEqual({ ok: false, out: "That worktree isn't on the board." });
    for (const agent of ["", "--force", "a b", "claude;ls", "-x", 5, "x".repeat(31)]) expect(await go({ agent })).toEqual({ ok: false, out: "That isn't an agent name." });
    for (const model of ["--note-only", "a b", "x".repeat(41)]) expect(await go({ model })).toEqual({ ok: false, out: "That isn't a model name." });
    expect((await actions.perform({ action: "switch-agent", repo: "nope", folder: row.folder, agent: "claude" })).out).toBe("Unknown repo.");
    expect(calls.length).toBe(0);
  });

  test("mode takes exactly ask, edits, auto or full", async () => {
    const { actions, calls, row } = setup();
    for (const mode of ["ask", "edits", "auto", "full"]) expect((await actions.perform({ action: "mode", repo: row.repo, folder: row.folder, mode })).ok).toBe(true);
    expect(calls.map((c) => c.args)).toEqual(["ask", "edits", "auto", "full"].map((m) => ["mode", row.repo, row.folder, m]));
    expect(calls[0].env?.HERDR_ENV).toBe("1");
    for (const mode of ["", "plan", "AUTO", "--force", undefined]) expect(await actions.perform({ action: "mode", repo: row.repo, folder: row.folder, mode })).toEqual({ ok: false, out: "That isn't a permission mode." });
    expect(await actions.perform({ action: "mode", repo: row.repo, folder: "quick-Gone", mode: "auto" })).toEqual({ ok: false, out: "That worktree isn't on the board." });
    expect(calls.length).toBe(4);
  });

  test("a grove without the commands, or one that refuses, answers ok:false with its own words, and the next action still works", async () => {
    const asked: string[][] = [];
    const run: RunGrove = async (args) => {
      if (args[0] === "policy" && args.length === 1) return POLICY;
      if (args[0] === "board") return JSON.stringify(GROVE_DOC);
      asked.push(args);
      if (args[0] === "switch-agent" || args[0] === "mode")
        throw Object.assign(new Error("exit 2"), { stderr: "grove: error: argument <command>: invalid choice: 'mode' (choose from 'new-ticket', 'model')", stdout: "" });
      return "done\n";
    };
    const board = new GroveBoard({ run });
    (board as any).latest = { board: slimBoard(GROVE_DOC) };
    const actions = new GroveActions(run, board);
    const row = GROVE_DOC.rows[0];
    for (const a of [{ action: "mode", mode: "auto" }, { action: "switch-agent", agent: "claude" }]) {
      const r = await actions.perform({ ...a, repo: row.repo, folder: row.folder });
      expect(r.ok).toBe(false);
      expect(r.out).toContain("invalid choice");
    }
    expect((await actions.perform({ action: "model", repo: row.repo, folder: row.folder, model: "opus" })).ok).toBe(true);
  });
});

describe("execGrove", () => {
  test("a read keeps stderr out of stdout, so a warning can't break the JSON", async () => {
    const { execGrove } = await import("../bridge/grove");
    const run = execGrove("sh");
    expect(await run(["-c", "echo '{}'; echo warn >&2"])).toBe("{}\n");
  });
});
