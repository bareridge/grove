// Antigravity CLI (agy) transcripts. The location is documented by Google
// (hooks docs: transcriptPath); the record format is not, so this reads it
// defensively and passes anything it doesn't recognize through as a tool row.
//
//   ~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/transcript.jsonl
//
// An account with its own state folder keeps the same layout there (accounts.ts).
//
// herdr's integration reports the conversation only when a prompt is sent; before
// that, the folder's newest conversation in ~/.gemini/antigravity-cli/history.jsonl.
//
// Checked against real transcripts: records carry step_index, source
// (USER_EXPLICIT, SYSTEM, MODEL), type (USER_INPUT, PLANNER_RESPONSE, GENERIC,
// SYSTEM_MESSAGE, CHECKPOINT), status (DONE, RUNNING, ERROR), created_at, content,
// error and, on PLANNER_RESPONSE, thinking and tool_calls [{name, args}].
// Argument values are JSON text ("\"ls\""). A call's result is the next GENERIC
// step, one per call and in call order, its content headed by Created At lines.
import { open, stat } from "node:fs/promises";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";
import type { AccountFolders } from "./accounts";
import { agyConversation, agyPathConversation, CONVERSATION_ID } from "./agyparent";
import { clip, MAX_DETAIL, MAX_RESULT, type ChatAdapter, type ChatOp, type LocatedTranscript } from "./types";

export function agyRoots(env: Record<string, string | undefined>) {
  const home = env.HOME || homedir();
  const roots: string[] = [];
  if (env.ANTIGRAVITY_CLI_ROOT) roots.push(env.ANTIGRAVITY_CLI_ROOT);
  roots.push(join(home, ".gemini", "antigravity-cli"));
  return [...new Set(roots)];
}

export const agyTranscriptPath = (root: string, conversationId: string) =>
  join(root, "brain", conversationId, ".system_generated", "logs", "transcript.jsonl");

/** What agy's history.jsonl is read of: its end, where the newest prompts are. */
export const AGY_HISTORY_TAIL = 1 << 20;

/**
 * The newest conversation agy's prompt history (<root>/history.jsonl) has for a folder.
 * Each line is one prompt typed into agy: {display, timestamp, workspace, conversationId}
 * (conversationId missing on some). Only the file's last AGY_HISTORY_TAIL bytes are read.
 */
export async function agyNewestForFolder(root: string, cwd: string): Promise<string | null> {
  return (await newestPrompt(root, cwd))?.id ?? null;
}

async function newestPrompt(root: string, cwd: string): Promise<{ id: string; at: number } | null> {
  const want = cwd.replace(/\/+$/, "");
  let text = "";
  try {
    const f = await open(join(root, "history.jsonl"), "r");
    try {
      const size = (await f.stat()).size;
      const start = Math.max(0, size - AGY_HISTORY_TAIL);
      const buf = Buffer.alloc(size - start);
      await f.read(buf, 0, buf.length, start);
      text = buf.toString("utf8");
      if (start > 0) text = text.slice(text.indexOf("\n") + 1); // drop the cut first line
    } finally {
      await f.close();
    }
  } catch {
    return null;
  }
  let best: { id: string; at: number } | null = null;
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    let r: any;
    try {
      r = JSON.parse(line);
    } catch {
      continue;
    }
    const id = str(r?.conversationId);
    const ws = str(r?.workspace).replace(/\/+$/, "");
    const at = typeof r?.timestamp === "number" ? r.timestamp : 0;
    if (!id || !CONVERSATION_ID.test(id) || ws !== want) continue;
    if (!best || at >= best.at) best = { id, at };
  }
  return best;
}

export async function locateAgy(opts: {
  sessionId?: string;
  sessionPath?: string;
  cwd?: string;
  env: Record<string, string | undefined>;
  accounts?: AccountFolders;
}): Promise<LocatedTranscript | null> {
  const home = opts.env.HOME || homedir();
  const roots = [...new Set([...agyRoots(opts.env), ...(opts.accounts?.agy ?? [])])];
  const sessionPath = opts.sessionPath?.startsWith("~/") ? join(home, opts.sessionPath.slice(2)) : opts.sessionPath;
  // herdr may have been told a subagent's conversation: show the one that started it.
  const reported = opts.sessionId || agyPathConversation(sessionPath ?? "");
  const conversation = reported ? agyConversation(roots, reported) : null;
  if (conversation && conversation.top !== reported) {
    const path = agyTranscriptPath(conversation.root, conversation.top);
    try {
      if ((await stat(path)).isFile()) return { path, guessed: false };
    } catch {}
  }
  if (sessionPath) {
    const p = sessionPath;
    if (isAbsolute(p) && p.endsWith(".jsonl")) {
      try {
        if ((await stat(p)).isFile()) return { path: p, guessed: false };
      } catch {}
    }
  }
  if (opts.sessionId) {
    if (!CONVERSATION_ID.test(opts.sessionId)) return null;
    for (const root of roots) {
      const p = agyTranscriptPath(root, opts.sessionId);
      try {
        if ((await stat(p)).isFile()) return { path: p, guessed: false };
      } catch {}
    }
    return null;
  }
  // No conversation from herdr yet: agy reports it only when a prompt is sent, so a pane
  // just started or resumed has none. Use the folder's newest conversation from agy's
  // prompt history, and say it's a guess.
  if (opts.sessionPath || !opts.cwd) return null;
  const newestIn = async (root: string) => {
    const newest = await newestPrompt(root, opts.cwd!);
    if (!newest) return null;
    const path = agyTranscriptPath(root, newest.id);
    try {
      return (await stat(path)).isFile() ? { path, at: newest.at } : null;
    } catch {
      return null;
    }
  };
  // The person's own folders are one place, the first that has a conversation; each account's
  // is another, and the newest prompt among them wins, so no account's older chat is shown.
  let best: { path: string; at: number } | null = null;
  for (const root of agyRoots(opts.env)) if ((best = await newestIn(root))) break;
  for (const root of opts.accounts?.agy ?? []) {
    const found = await newestIn(root);
    if (found && (!best || found.at > best.at)) best = found;
  }
  return best ? { path: best.path, guessed: true } : null;
}

const str = (v: unknown) => (typeof v === "string" ? v : "");
const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");

/** Pulls what the person typed out of agy's wrapped user turn. */
export function agyUserText(content: string) {
  const req = content.match(/<USER_REQUEST>([\s\S]*?)<\/USER_REQUEST>/);
  const text = req ? req[1] : content.replace(/<ADDITIONAL_METADATA>[\s\S]*?<\/ADDITIONAL_METADATA>/g, "");
  return text.trim();
}

/**
 * agy writes every argument value as JSON text: a command arrives as the string
 * "\"ls -la\"" and a number as "5000". Decode strings that hold a JSON string;
 * leave anything else (including JSON arrays and objects) as it is.
 */
export function agyArgs(args: unknown): Record<string, unknown> {
  let a: any = args;
  if (typeof a === "string") {
    try {
      a = JSON.parse(a);
    } catch {
      return {};
    }
  }
  if (!a || typeof a !== "object" || Array.isArray(a)) return {};
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(a)) {
    if (typeof v === "string" && v.startsWith('"')) {
      try {
        const d = JSON.parse(v);
        if (typeof d === "string") {
          out[k] = d;
          continue;
        }
      } catch {}
    }
    out[k] = v;
  }
  return out;
}

/** A result step's content opens with Created At / Completed At lines; drop them. */
export function agyResultText(content: string) {
  return content
    .replace(/^(?:\s*(?:Created|Completed) At: .*(?:\n|$))+/, "")
    .replace(/^Command exited with code \d+\.\n+(?:Command output:\n)?/, (m) => (/code 0\./.test(m) ? "" : m.replace(/\n+Command output:\n?$/, "\n")))
    .trim();
}

function argsSummary(name: string, args: any) {
  const a = agyArgs(args);
  const s =
    str(a.toolSummary) ||
    str(a.CommandLine) ||
    str(a.command) ||
    str(a.Path) ||
    str(a.AbsolutePath) ||
    str(a.TargetFile) ||
    str(a.path) ||
    str(a.query) ||
    str(a.Query) ||
    str(a.url) ||
    str(Object.values(a).find((v) => typeof v === "string"));
  return s.split("\n")[0];
}

function argsDetail(raw: any) {
  const { toolAction, toolSummary, ...rest } = agyArgs(raw);
  const cmd = str(rest.CommandLine) || str(rest.command);
  if (cmd) return cmd;
  return Object.keys(rest).length ? JSON.stringify(rest, null, 2) : "";
}

export function agyParser() {
  // Calls from planner steps still waiting for their result step.
  const pending: { id: string; name: string }[] = [];

  return function parse(line: any): ChatOp[] {
    if (!line || typeof line !== "object") return [];
    const step = line.step_index ?? line.stepIndex;
    const type = str(line.type);
    const source = str(line.source);
    const content = str(line.content);
    const ts = str(line.created_at) || str(line.createdAt) || undefined;
    const base = `s${step ?? ""}:${type}`;
    const failed = /error|fail|cancel/i.test(str(line.status));

    if (type === "USER_INPUT" || source.startsWith("USER")) {
      const text = agyUserText(content);
      return text ? [{ op: "add", item: { id: base, kind: "user", text, ts } }] : [];
    }
    // Bookkeeping steps the model sees but the person didn't do.
    if (/HISTORY|EPHEMERAL|CHECKPOINT|MEMORY|SYSTEM_PROMPT|SYSTEM_MESSAGE/.test(type)) return [];

    // An API failure between turns: its own row, never the result of a pending call.
    if (type === "ERROR_MESSAGE") {
      const err = str(line.error) || content;
      return err.trim()
        ? [{ op: "add", item: { id: base, kind: "tool", tool: "error", summary: err.split("\n")[0].slice(0, 160), result: { ok: false, text: clip(err, MAX_RESULT) }, ts } }]
        : [];
    }

    if (type === "PLANNER_RESPONSE") {
      const ops: ChatOp[] = [];
      const thinking = str(line.thinking);
      if (thinking.trim()) ops.push({ op: "add", item: { id: `${base}:think`, kind: "thinking", text: thinking, ts } });
      if (content.trim()) ops.push({ op: "add", item: { id: `${base}:text`, kind: "assistant", text: content, ts } });
      const calls: any[] = Array.isArray(line.tool_calls) ? line.tool_calls : Array.isArray(line.toolCalls) ? line.toolCalls : [];
      calls.forEach((c, n) => {
        const name = str(c?.name);
        const id = `${base}:t${n}`;
        pending.push({ id, name });
        ops.push({
          op: "add",
          item: { id, kind: "tool", tool: name, summary: argsSummary(name, c?.args), detail: clip(argsDetail(c?.args), MAX_DETAIL), ts },
        });
      });
      return ops;
    }

    // Anything else is a step the agent ran: match it to the call that asked for it.
    const err = str(line.error);
    const body = agyResultText(content);
    const exitFailed = /^Command exited with code [1-9]/.test(body);
    const result = { ok: !failed && !exitFailed, text: clip(err && !body ? err : err ? `${err}\n${body}` : body, MAX_RESULT) };
    const at = pending.findIndex((p) => norm(p.name) === norm(type));
    const hit = at >= 0 ? pending.splice(at, 1)[0] : pending.shift();
    if (hit) return [{ op: "result", ref: hit.id, result }];
    if (!body) return [];
    return [{ op: "add", item: { id: base, kind: "tool", tool: type.toLowerCase(), summary: body.split("\n")[0].slice(0, 120), result, ts } }];
  };
}

export const agyAdapter: ChatAdapter = {
  agents: ["agy"],
  locate: ({ sessionId, sessionPath, cwd, env, accounts }) => locateAgy({ sessionId, sessionPath, cwd, env, accounts }),
  parser: agyParser,
};
