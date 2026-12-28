// The tools an agent gets: read the board, a worktree, a transcript, tickets, an epic,
// usage and events; and, only on an `act` connection, start a quick change or a ticket,
// prompt an agent, answer its question, finish, nudge a reviewer. Never remove, never
// force: those aren't tools at all.
//
// grove decides, the bridge relays: every act runs the same checked grove action the phone's
// buttons run (`Groves.perform`), and an answer or a refusal comes back as grove said it.
import { ChatFeed } from "../chat/feed";
import { keysToChoose, parseScreenPrompt } from "../chat/prompt";
import type { ChatAdapter, ChatItem, ChatMeta } from "../chat/types";
import { accountFolders } from "../chat/accounts";
import { agyAdapter } from "../chat/agy";
import { claudeAdapter } from "../chat/claude";
import { openCodeAdapter } from "../chat/opencode";
import type { GroveRow } from "../grove";
import { HELPER_TAB, type PaneView } from "../state";
import { readLive, statusDir } from "../status";
import { paneOf, type Runtime } from "./runtime";
import { Refusal, type Tool, type ToolOut } from "./rpc";

const ADAPTERS: ChatAdapter[] = [claudeAdapter, agyAdapter, openCodeAdapter];
const adapterFor = (p: PaneView) => ADAPTERS.find((a) => p.agent_id && a.agents.includes(p.agent_id.toLowerCase()));

const MAX_PROMPT = 8000;
const ITEM_TEXT = 1500;

// ---- reading arguments ----------------------------------------------------------------

const str = (a: Record<string, unknown>, k: string, max = 200): string => {
  const v = a[k];
  if (v === undefined || v === null || v === "") return "";
  if (typeof v !== "string") throw new Refusal(`${k} is a string.`);
  if (v.length > max) throw new Refusal(`${k} is up to ${max} characters.`);
  return v;
};
const need = (a: Record<string, unknown>, k: string, max?: number) => {
  const v = str(a, k, max);
  if (!v) throw new Refusal(`${k} is needed.`);
  return v;
};
const int = (a: Record<string, unknown>, k: string, dflt: number, min: number, max: number) => {
  const v = a[k];
  if (v === undefined || v === null) return dflt;
  if (typeof v !== "number" || !Number.isInteger(v)) throw new Refusal(`${k} is a whole number.`);
  return Math.min(max, Math.max(min, v));
};

const schema = (properties: Record<string, unknown>, required: string[] = []) => ({ type: "object", properties, required, additionalProperties: false });
const S = (description: string) => ({ type: "string", description });
const grove = S("The grove's id, when this bridge serves more than one (grove_board lists them).");
const where = {
  repo: S("The repo's name, as grove_board shows it."),
  folder: S("The worktree's folder, like GH-12-ShortName or quick-ShortName."),
  grove,
};

const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

// ---- the board ------------------------------------------------------------------------

type Row = GroveRow & { grove: string };

async function rowOf(rt: Runtime, a: Record<string, unknown>): Promise<Row> {
  const repo = need(a, "repo", 80), folder = need(a, "folder", 120), g = str(a, "grove", 40);
  const rows = (await rt.board()).rows.filter((r) => r.repo === repo && r.folder === folder && (!g || r.grove === g));
  if (!rows.length) throw new Refusal(`No worktree ${repo}/${folder} is on the board.`);
  if (rows.length > 1) throw new Refusal(`${repo}/${folder} is in more than one grove (${rows.map((r) => r.grove).join(", ")}): pass grove.`);
  return rows[0];
}

const prOf = (r: GroveRow) => (r.pr ? { number: r.pr.number, state: r.pr.state, draft: r.pr.draft, decision: r.pr.decision, checks: r.pr.checks, url: r.pr.url } : null);

const summary = (rt: Runtime, r: Row) => {
  const pane = paneOf(rt, r);
  return {
    grove: r.grove, repo: r.repo, folder: r.folder, kind: r.kind, state: r.state, agent: r.agent, needsYou: r.needsYou,
    ticket: r.ticket || undefined, summary: r.summary || undefined, pr: prOf(r), epic: r.epic || undefined,
    pane: pane?.pane_id, // the agent's pane, for tools that take one
  };
};

// ---- a worktree's agent ---------------------------------------------------------------

function needPane(rt: Runtime, row: Row): PaneView {
  const pane = paneOf(rt, row);
  if (!pane) throw new Refusal(`${row.repo}/${row.folder} has no agent running that this bridge can see. Open it first (grove open) in its own tab.`);
  return pane;
}

/** A helper's pane (shown while it waits) is never an agent's to type into or answer: only the user's. */
function notAHelpers(pane: PaneView): PaneView {
  if (HELPER_TAB.test(pane.tab)) throw new Refusal(`A helper (tab ${pane.tab}) waits at a prompt there. Only the user can answer it.`);
  return pane;
}

const hostOf = (rt: Runtime, pane: PaneView) => {
  const f = rt.herdrs.pane(pane.pane_id);
  if (!f) throw new Refusal("That agent's pane has closed.");
  return f;
};

/** The recent conversation of a pane's agent: items and what it has used. */
async function transcript(rt: Runtime, pane: PaneView): Promise<{ items: ChatItem[]; meta: ChatMeta; sessionId: string } | null> {
  const adapter = adapterFor(pane);
  const f = rt.herdrs.pane(pane.pane_id);
  const env = f?.host.transcriptEnv();
  if (!f || !adapter || !env) return null;
  const loc = await adapter.locate({
    sessionId: pane.session?.kind === "id" ? pane.session.value : undefined,
    sessionPath: pane.session?.kind === "path" ? pane.session.value : undefined,
    cwd: pane.cwd,
    env,
    accounts: await accountFolders(rt.groves, f.host),
  });
  if (!loc) return null;
  const feed = new ChatFeed(adapter, loc);
  try {
    await new Promise<void>((resolve) => {
      const t = setTimeout(resolve, 5000);
      feed.start(
        (u) => u.reset && (clearTimeout(t), resolve()),
        () => (clearTimeout(t), resolve()),
      );
    });
    const base = loc.path.split(/[\\/]/).pop() ?? "";
    return { items: feed.recent(), meta: feed.meta(), sessionId: base.replace(/\.jsonl$/, "") };
  } finally {
    feed.stop();
  }
}

const slimItem = (i: ChatItem) => ({
  kind: i.kind,
  ...(i.text ? { text: clip(i.text, ITEM_TEXT) } : {}),
  ...(i.tool ? { tool: i.tool, summary: i.summary, ...(i.result ? { ok: i.result.ok, result: clip(i.result.text, 400) } : {}) } : {}),
  ...(i.queued ? { queued: true } : {}),
  ...(i.ts ? { at: i.ts } : {}),
});

/** What a blocked agent is asking, read off its screen. */
async function question(rt: Runtime, pane: PaneView) {
  if (pane.status !== "blocked") return null;
  const f = rt.herdrs.pane(pane.pane_id);
  if (!f) return null;
  try {
    const screen = await f.host.client.readPane(f.id, "visible");
    const p = parseScreenPrompt(screen);
    if (p) return { context: p.context, options: p.options.map((o) => ({ index: o.index, label: o.label })), selected: p.selected };
    return { context: screen.split("\n").filter((l) => l.trim()).slice(-12).join("\n"), options: [], selected: 0 };
  } catch {
    return null;
  }
}

// ---- the tools ------------------------------------------------------------------------

const done = (data: unknown): ToolOut => ({ data });

/** An action's answer as grove gave it: its refusal is the tool's error, in its own words. */
async function act(rt: Runtime, m: Record<string, unknown>): Promise<ToolOut> {
  const r = await rt.groves.perform(m);
  return { data: r.out || (r.ok ? "Done." : "grove refused."), isError: !r.ok };
}

export function makeTools(rt: Runtime): Tool[] {
  const tools: Tool[] = [
    {
      name: "grove_board",
      access: "read",
      description: "The board: every worktree with its agent's state, its ticket and PR, plus review requests and my open PRs. Start here.",
      inputSchema: schema({
        repo: S("Only this repo."),
        needs_you: { type: "boolean", description: "Only worktrees whose agent needs someone: waiting on a question, or finished." },
        grove,
      }),
      async run(a) {
        const repo = str(a, "repo", 80), g = str(a, "grove", 40);
        const b = await rt.board();
        const rows = b.rows.filter((r) => (!repo || r.repo === repo) && (!g || r.grove === g) && (a.needs_you !== true || r.needsYou) && r.kind !== "main");
        return done({
          groves: rt.groves.info().map((x) => ({ id: x.id, name: x.name, error: x.error || undefined })),
          worktrees: rows.map((r) => summary(rt, r)),
          reviewRequests: b.reviews.filter((p) => !repo || p.repo === repo).map((p) => ({ repo: p.repo, number: p.number, title: p.title, author: p.author, url: p.url })),
          myPrs: b.mine.filter((p) => !repo || p.repo === repo).map((p) => ({ repo: p.repo, number: p.number, title: p.title, review: p.review, failing: p.failing, url: p.url })),
          notes: b.notes,
        });
      },
    },
    {
      name: "grove_worktree",
      access: "read",
      description: "One worktree in detail: its branch, ticket, PR, git state, its agent's pane, and the question its agent is blocked on, if it is.",
      inputSchema: schema(where, ["repo", "folder"]),
      async run(a) {
        const r = await rowOf(rt, a);
        const pane = paneOf(rt, r);
        return done({
          ...summary(rt, r),
          path: r.path, branch: r.branch, base: r.base, ticketStatus: r.ticketStatus || undefined, ticketUrl: r.ticketUrl || undefined,
          git: { ahead: r.ahead, behind: r.behind, dirty: r.dirty }, model: r.model || undefined, running: r.running, urls: r.urls, removing: r.removing,
          agentPane: pane ? { pane: pane.pane_id, agent: pane.agent, status: pane.status, title: pane.title } : null,
          question: pane ? await question(rt, pane) : null,
        });
      },
    },
    {
      name: "grove_transcript",
      access: "read",
      description: "The last messages and tool calls of a worktree's agent (Claude Code, agy, OpenCode), oldest first. Long texts are cut.",
      inputSchema: schema({ ...where, limit: { type: "integer", description: "How many items, 1 to 100 (default 20)." } }, ["repo", "folder"]),
      async run(a) {
        const r = await rowOf(rt, a);
        const pane = needPane(rt, r);
        const t = await transcript(rt, pane);
        if (!t) return done({ items: [], note: "No transcript is readable for this agent (yet)." });
        return done({ agent: pane.agent, status: pane.status, items: t.items.slice(-int(a, "limit", 20, 1, 100)).map(slimItem) });
      },
    },
    {
      name: "grove_tickets",
      access: "read",
      description: "Open tickets of every repo tracked in GitHub Issues or Jira. `start` is what grove_start_ticket takes as key.",
      inputSchema: schema({ grove, refresh: { type: "boolean", description: "Read again instead of using what is kept for a minute." } }),
      async run(a) {
        const t = await rt.groves.tickets(a.refresh === true, str(a, "grove", 40) || undefined);
        return done({ tickets: t.tickets.map((x) => ({ grove: x.grove, repo: x.repo, key: x.key, start: x.start, title: x.title, status: x.status, labels: x.labels, url: x.url })), errors: t.errors });
      },
    },
    {
      name: "grove_epic",
      access: "read",
      description: "An epic's plan: its steps with status, worktree, agent and PR, and the integration PR. The epic must be on the board.",
      inputSchema: schema({ epic: S("The epic's key, like PROJ-123."), grove }, ["epic"]),
      async run(a) {
        return done(await rt.groves.epic(str(a, "grove", 40), need(a, "epic", 40), 10000));
      },
    },
    {
      name: "grove_usage",
      access: "read",
      description: "Usage: the account's plan limits (when Claude Code's status line is set up to report them) and, for a worktree, its agent's model, context size, tokens and cache hits.",
      inputSchema: schema(where),
      async run(a) {
        const out: Record<string, unknown> = {};
        const live = await readLive(statusDir(rt.env), undefined);
        out.plan = live?.limits ?? null;
        if (str(a, "repo") || str(a, "folder")) {
          const pane = needPane(rt, await rowOf(rt, a));
          const t = await transcript(rt, pane);
          if (t) {
            const own = await readLive(statusDir(rt.env), t.sessionId);
            out.worktree = { agent: pane.agent, model: t.meta.model, context: t.meta.context, totals: t.meta.totals, costUsd: own?.costUsd };
          } else out.worktree = null;
        }
        return done(out);
      },
    },
    {
      name: "grove_events",
      access: "read",
      description:
        "What happened: an agent waiting on a question or finished, a PR changed, a secret requested (never its value). Pass the last id you saw as `since` (0 or none: just the latest id). With wait_seconds, waits for the next event. Use this to see an agent finish.",
      inputSchema: schema({
        since: { type: "integer", description: "The id of the last event you have; you get those after it." },
        wait_seconds: { type: "integer", description: "Wait up to this long (0 to 55) when there is nothing yet." },
      }),
      async run(a) {
        const since = a.since === undefined ? rt.events.last : int(a, "since", 0, 0, Number.MAX_SAFE_INTEGER);
        const wait = int(a, "wait_seconds", 0, 0, 55) * 1000;
        if (wait) {
          const release = rt.hold(); // the board is read while an agent waits for its changes
          try {
            await rt.board().catch(() => {});
            return done({ events: await rt.events.wait(since, wait), last: rt.events.last });
          } finally {
            release();
          }
        }
        return done({ events: rt.events.since(since), last: rt.events.last });
      },
    },

    // ---- act ----
    {
      name: "grove_start_quick",
      access: "act",
      description: "Start a quick change (no ticket, still a PR): a worktree from the freshly pulled main, with its agent. Hand back the path; the work happens in that agent.",
      inputSchema: schema({ repo: where.repo, name: S("A short name: 1 to 40 letters, digits and hyphens."), grove }, ["repo", "name"]),
      async run(a) {
        await rt.board();
        return act(rt, { action: "new-quick", repo: need(a, "repo", 80), name: need(a, "name", 40), grove: str(a, "grove", 40) });
      },
    },
    {
      name: "grove_start_ticket",
      access: "act",
      description: "Start a ticket (GH-12, #12 or PROJ-123) in a repo grove manages: its worktree and agent.",
      inputSchema: schema({ repo: where.repo, key: S("The ticket: GH-12, #12 or PROJ-123."), name: S("An optional short name."), grove }, ["repo", "key"]),
      async run(a) {
        await rt.board();
        return act(rt, { action: "new-ticket", repo: need(a, "repo", 80), key: need(a, "key", 40), name: str(a, "name", 40), grove: str(a, "grove", 40) });
      },
    },
    {
      name: "grove_prompt",
      access: "act",
      description: "Type a message to a worktree's agent and send it, as a person would. Refused while the agent is waiting on a question: answer that with grove_answer.",
      inputSchema: schema({ ...where, text: S("The message (up to 8000 characters).") }, ["repo", "folder", "text"]),
      async run(a) {
        const text = need(a, "text", MAX_PROMPT).trim();
        if (!text) throw new Refusal("text is needed.");
        const r = await rowOf(rt, a);
        const pane = notAHelpers(needPane(rt, r));
        if (pane.status === "blocked") throw new Refusal("That agent is waiting on a question. Read it with grove_worktree and answer with grove_answer.");
        const f = hostOf(rt, pane);
        await f.host.client.sendText(f.id, text);
        await f.host.client.sendKeys(f.id, ["enter"]);
        return done(`Sent to ${r.repo}/${r.folder}'s ${pane.agent}. It was ${pane.status}.`);
      },
    },
    {
      name: "grove_answer",
      access: "act",
      description: "Answer the question a worktree's agent is blocked on by choosing one of its options (see `question` in grove_worktree). Pass its label too, so a changed question is refused.",
      inputSchema: schema({ ...where, index: { type: "integer", description: "The option's index, from 0." }, label: S("The option's label, as grove_worktree showed it.") }, ["repo", "folder", "index"]),
      async run(a) {
        const r = await rowOf(rt, a);
        const pane = notAHelpers(needPane(rt, r));
        const f = hostOf(rt, pane);
        const index = int(a, "index", -1, -1, 99);
        // The screen is read again, so the keys match where the cursor is now.
        const prompt = parseScreenPrompt(await f.host.client.readPane(f.id, "visible"));
        if (!prompt || index < 0 || index >= prompt.options.length) throw new Refusal("That choice is no longer on screen. Look again with grove_worktree.");
        const label = str(a, "label", 300);
        if (label && prompt.options[index].label !== label) throw new Refusal("The choices changed. Look again with grove_worktree before you pick.");
        await f.host.client.sendKeys(f.id, keysToChoose(prompt, index));
        return done(`Chose "${prompt.options[index].label}".`);
      },
    },
    {
      name: "grove_finish",
      access: "act",
      description: "Tell a ticket's or quick change's agent to finish: it runs its /finish-ticket skill (rebase, push, a PR; a Jira ticket moves to review). Only when the agent is idle or done, so it isn't cut off.",
      inputSchema: schema(where, ["repo", "folder"]),
      async run(a) {
        const r = await rowOf(rt, a);
        if (r.kind === "main" || r.kind === "review") throw new Refusal(`${r.folder} is a ${r.kind} checkout: there is nothing to finish.`);
        const pane = notAHelpers(needPane(rt, r));
        if (pane.status === "blocked" || pane.status === "working") throw new Refusal(`That agent is ${pane.status === "blocked" ? "waiting on a question" : "still working"}: finish it when it is idle or done.`);
        const f = hostOf(rt, pane);
        await f.host.client.sendText(f.id, "/finish-ticket");
        await f.host.client.sendKeys(f.id, ["enter"]);
        return done(`Told ${r.repo}/${r.folder}'s ${pane.agent} to finish. Watch grove_events for its PR.`);
      },
    },
    {
      name: "grove_nudge",
      access: "act",
      description: "Nudge the reviewers of my open PR (grove nudge), with a message.",
      inputSchema: schema({ repo: where.repo, number: { type: "integer", description: "The PR's number." }, message: S("What to say (up to 2000 characters)."), grove }, ["repo", "number", "message"]),
      async run(a) {
        await rt.board();
        return act(rt, { action: "nudge", repo: need(a, "repo", 80), number: int(a, "number", 0, 1, 9_999_999), message: need(a, "message", 2000), grove: str(a, "grove", 40) });
      },
    },
  ];
  return tools;
}
