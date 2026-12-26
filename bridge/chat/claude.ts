// Claude Code transcripts: ~/.claude/projects/<folder>/<session-id>.jsonl,
// one JSON object per line. Assistant turns are written one content block per
// line (text, thinking, tool_use); tool results come back as user lines.
import { readdir, stat } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { AccountFolders } from "./accounts";
import { clip, MAX_DETAIL, MAX_RESULT, type ChatAdapter, type ChatCard, type ChatItem, type ChatOp, type LocatedTranscript } from "./types";

const SESSION_ID = /^[A-Za-z0-9-]{8,80}$/;

export function claudeProjectsDirs(env: Record<string, string | undefined>, accounts?: AccountFolders) {
  const dirs: string[] = [];
  if (env.CLAUDE_CONFIG_DIR) dirs.push(join(env.CLAUDE_CONFIG_DIR, "projects"));
  dirs.push(join(env.HOME || homedir(), ".claude", "projects"));
  for (const dir of accounts?.claude ?? []) dirs.push(join(dir, "projects"));
  return [...new Set(dirs)];
}

/** Claude Code names a project's folder after its cwd, with every other character turned into "-". */
export const claudeProjectFolder = (cwd: string) => cwd.replace(/[^A-Za-z0-9]/g, "-");

async function isFile(p: string) {
  try {
    return (await stat(p)).isFile();
  } catch {
    return false;
  }
}

export async function locateClaude(opts: {
  sessionId?: string;
  cwd?: string;
  env: Record<string, string | undefined>;
  accounts?: AccountFolders;
}): Promise<LocatedTranscript | null> {
  const roots = claudeProjectsDirs(opts.env, opts.accounts);
  const id = opts.sessionId && SESSION_ID.test(opts.sessionId) ? opts.sessionId : undefined;
  if (id) {
    for (const root of roots) {
      if (opts.cwd) {
        const p = join(root, claudeProjectFolder(opts.cwd), `${id}.jsonl`);
        if (await isFile(p)) return { path: p, guessed: false };
      }
    }
    // The session may have started in another folder (cd inside Claude, worktrees).
    for (const root of roots) {
      let folders: string[] = [];
      try {
        folders = await readdir(root);
      } catch {
        continue;
      }
      for (const f of folders) {
        const p = join(root, f, `${id}.jsonl`);
        if (await isFile(p)) return { path: p, guessed: false };
      }
    }
  }
  // No session id from herdr (integration not installed): use the newest transcript for this folder.
  if (!opts.cwd) return null;
  let best: { path: string; mtime: number } | null = null;
  for (const root of roots) {
    const dir = join(root, claudeProjectFolder(opts.cwd));
    let names: string[] = [];
    try {
      names = await readdir(dir);
    } catch {
      continue;
    }
    for (const n of names) {
      if (!n.endsWith(".jsonl")) continue;
      const p = join(dir, n);
      try {
        const s = await stat(p);
        if (!best || s.mtimeMs > best.mtime) best = { path: p, mtime: s.mtimeMs };
      } catch {}
    }
  }
  return best ? { path: best.path, guessed: true } : null;
}

const str = (v: unknown) => (typeof v === "string" ? v : "");

function shortPath(p: string, cwd?: string) {
  if (cwd && p.startsWith(cwd + "/")) return p.slice(cwd.length + 1);
  return p;
}

/** One line for a tool call, the way Claude Code's own UI labels it. */
export function toolSummary(name: string, input: any, cwd?: string): string {
  const i = input && typeof input === "object" ? input : {};
  switch (name) {
    case "Bash":
      return str(i.description) || str(i.command).split("\n")[0];
    case "Read":
    case "Write":
    case "Edit":
    case "MultiEdit":
    case "NotebookEdit":
      return shortPath(str(i.file_path) || str(i.notebook_path), cwd);
    case "Grep":
      return `${str(i.pattern)}${i.path ? ` in ${shortPath(str(i.path), cwd)}` : ""}`;
    case "Glob":
      return str(i.pattern);
    case "WebFetch":
      return str(i.url);
    case "WebSearch":
      return str(i.query);
    case "Task":
    case "Agent":
      return str(i.description) || str(i.prompt).split("\n")[0];
    case "TodoWrite":
      return "Updated the to-do list";
    default: {
      const first = Object.values(i).find((v) => typeof v === "string") as string | undefined;
      return first ? first.split("\n")[0] : "";
    }
  }
}

function toolDetail(name: string, input: any): string {
  const i = input && typeof input === "object" ? input : {};
  switch (name) {
    case "Bash":
      return str(i.command);
    case "Edit":
      return diff(str(i.old_string), str(i.new_string));
    case "MultiEdit":
      return (Array.isArray(i.edits) ? i.edits : []).map((e: any) => diff(str(e.old_string), str(e.new_string))).join("\n…\n");
    case "Write":
      return str(i.content);
    case "TodoWrite":
      return (Array.isArray(i.todos) ? i.todos : [])
        .map((t: any) => `${t.status === "completed" ? "✓" : t.status === "in_progress" ? "▸" : "○"} ${str(t.content)}`)
        .join("\n");
    case "Task":
    case "Agent":
      return str(i.prompt);
    default:
      return Object.keys(i).length ? JSON.stringify(i, null, 2) : "";
  }
}

const diff = (a: string, b: string) =>
  [...a.split("\n").map((l) => `- ${l}`), ...b.split("\n").map((l) => `+ ${l}`)].join("\n");

function resultText(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content))
    return content
      .map((c: any) => (c?.type === "text" ? str(c.text) : c?.type === "image" ? "[image]" : ""))
      .filter(Boolean)
      .join("\n");
  return "";
}

/** Text Claude Code adds to user turns that isn't something the person typed. */
function cleanUserText(t: string): { text: string; system?: boolean } | null {
  const cmd = t.match(/<command-name>([^<]*)<\/command-name>/);
  if (cmd) {
    const args = t.match(/<command-args>([^<]*)<\/command-args>/)?.[1]?.trim();
    return { text: `${cmd[1].trim()}${args ? " " + args : ""}` };
  }
  const out = t.match(/<local-command-stdout>([\s\S]*?)<\/local-command-stdout>/);
  if (out) return out[1].trim() ? { text: out[1].trim(), system: true } : null;
  if (/^\s*Caveat: /.test(t) || /^\s*<local-command-caveat>/.test(t)) return null;
  // A background task finished: Claude Code reports it as a user turn.
  const note = t.match(/^\s*<task-notification>[\s\S]*?<\/task-notification>\s*$/);
  if (note) {
    const summary = t.match(/<summary>([\s\S]*?)<\/summary>/)?.[1] ?? "";
    const plain = summary.replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/\s+/g, " ").trim();
    return plain ? { text: plain.length > 160 ? plain.slice(0, 159) + "…" : plain, system: true } : null;
  }
  if (/^\s*\[Request interrupted by user/.test(t)) return { text: "Interrupted", system: true };
  const stripped = t.replace(/<system-reminder>[\s\S]*?<\/system-reminder>/g, "").trim();
  return stripped ? { text: stripped } : null;
}

const stripAnsi = (t: string) => t.replace(/\x1b\[[0-9;]*[A-Za-z]/g, "");

/** Turns /context's printed output into numbers: "28.5k/300k tokens (10%)" and a line per category. */
export function parseContextOutput(raw: string): ChatCard | null {
  const text = stripAnsi(raw);
  if (!/Context usage/.test(text)) return null;
  const head = text.match(/(\d[\d.,]*[kKMm]?)\s*\/\s*(\d[\d.,]*[kKMm]?)\s*tokens\s*\((\d+(?:\.\d+)?)%\)/);
  if (!head) return null;
  const categories: { name: string; tokens: string; pct: number }[] = [];
  for (const line of text.split("\n")) {
    const m = line.match(/[⛁⛀⛶⛝]\s+([^:()⛁⛀⛶⛝]+?):\s*([\d.,]+[kKMm]?)\s*\(<?([\d.]+)%\)/);
    if (m) categories.push({ name: m[1].trim(), tokens: m[2], pct: Number(m[3]) });
  }
  const model = text.match(/\b(claude-[a-z0-9.-]+)/)?.[1];
  return { type: "context", model, used: head[1], total: head[2], pct: Number(head[3]), categories };
}

/**
 * /usage's printed report: a line per plan limit ("Current session: 64% used · resets ...")
 * and a "breakdown · sonnet: 100% · cache hit: 99%" line.
 */
export function parseUsageOutput(raw: string): ChatCard | null {
  const text = stripAnsi(raw).replace(/\[\d+m/g, "");
  const limits: { label: string; pct: number; resets?: string }[] = [];
  for (const line of text.split("\n")) {
    const m = line.match(/^\s*([A-Za-z][^:]{2,60}):\s*(\d+(?:\.\d+)?)%\s*used(?:\s*·\s*resets\s+(.+?))?\s*$/);
    if (m) limits.push({ label: m[1].trim(), pct: Number(m[2]), resets: m[3]?.trim() });
  }
  if (!limits.length) return null;
  const breakdown: { name: string; pct: number }[] = [];
  const b = text.match(/breakdown\s*·\s*(.+)/);
  if (b) {
    for (const part of b[1].split("·")) {
      const k = part.match(/^\s*([^:]+):\s*(\d+(?:\.\d+)?)%/);
      if (k) breakdown.push({ name: k[1].trim(), pct: Number(k[2]) });
    }
  }
  const plan = text.match(/using your (.+?) to power/i)?.[1];
  return { type: "usage", plan, limits, breakdown };
}

/** The session half of a usage record's structured usageReport. */
export function usageSession(report: any) {
  const s = report?.session;
  if (!s || typeof s !== "object") return undefined;
  const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
  const models = Object.entries(s.model_usage ?? {}).map(([name, u]: [string, any]) => ({
    name,
    costUsd: num(u?.costUSD) ?? 0,
    tokens: (num(u?.inputTokens) ?? 0) + (num(u?.outputTokens) ?? 0),
  }));
  return {
    costUsd: num(s.total_cost_usd),
    durationMs: num(s.total_duration_ms),
    linesAdded: num(s.total_lines_added),
    linesRemoved: num(s.total_lines_removed),
    models,
  };
}

/** A slash command's record: the line that ran it, then (for local commands) what it printed. */
function localCommand(line: any, ts?: string): ChatOp[] {
  const uuid = str(line.uuid);
  const content = str(line.content);
  const stdout = content.match(/<local-command-stdout>([\s\S]*?)(?:<\/local-command-stdout>|$)/);
  if (stdout) {
    const card = parseContextOutput(stdout[1]) ?? parseUsageOutput(stdout[1]);
    if (card?.type === "usage") card.session = usageSession(line.usageReport);
    if (card) return [{ op: "add", item: { id: uuid, kind: "card", card, ts } }];
    const body = stripAnsi(stdout[1]).trim();
    return body ? [{ op: "add", item: { id: uuid, kind: "card", card: { type: "output", text: clip(body, MAX_RESULT) }, ts } }] : [];
  }
  const name = content.match(/<command-name>([^<]+)<\/command-name>/)?.[1]?.trim();
  if (!name) return [];
  const args = content.match(/<command-args>([\s\S]*?)<\/command-args>/)?.[1]?.trim();
  return [{ op: "add", item: { id: uuid, kind: "user", text: args ? `${name} ${args}` : name, ts } }];
}

export function parseClaude(line: any, cwd?: string): ChatOp[] {
  if (!line || typeof line !== "object") return [];
  if (line.isSidechain) return [];
  const ts = str(line.timestamp) || undefined;
  const uuid = str(line.uuid);

  if (line.type === "system") {
    if (line.subtype === "local_command") return localCommand(line, ts);
    if (line.subtype === "compact_boundary") return [{ op: "add", item: { id: uuid, kind: "system", text: "Conversation compacted", ts } }];
    return [];
  }
  // A message sent while the agent was busy waits in a queue; it is delivered
  // either as the next turn (dequeue) or inline mid-turn (remove, plus a
  // queued_command attachment that carries the text).
  if (line.type === "queue-operation") {
    if (line.operation === "enqueue") {
      const text = cleanUserText(str(line.content))?.text || (line.content ? "" : "[attachment]");
      return text ? [{ op: "add", item: { id: `q:${str(line.timestamp) || uuid}`, kind: "user", text, ts, queued: true } }] : [];
    }
    if (line.operation === "dequeue" || line.operation === "remove") {
      return [{ op: "drop", text: line.operation === "remove" ? cleanUserText(str(line.content))?.text : undefined }];
    }
    return [];
  }
  if (line.type === "attachment" && line.attachment?.type === "queued_command" && line.attachment.commandMode !== "bash") {
    const c = cleanUserText(str(line.attachment.prompt));
    const id = `att:${str(line.attachment.source_uuid) || uuid}`;
    return c ? [{ op: "add", item: { id, kind: c.system ? "system" : "user", text: c.text, ts: str(line.attachment.timestamp) || ts } }] : [];
  }
  if (line.type !== "user" && line.type !== "assistant") return [];
  const msg = line.message;
  if (!msg) return [];
  const ops: ChatOp[] = [];

  if (line.type === "user") {
    if (line.isCompactSummary) return [{ op: "add", item: { id: uuid, kind: "system", text: "Conversation compacted", ts } }];
    const content = msg.content;
    const blocks: any[] = typeof content === "string" ? [{ type: "text", text: content }] : Array.isArray(content) ? content : [];
    blocks.forEach((b, n) => {
      if (b?.type === "tool_result") {
        ops.push({
          op: "result",
          ref: str(b.tool_use_id),
          result: { ok: !b.is_error, text: clip(resultText(b.content), MAX_RESULT) },
        });
      } else if (b?.type === "text" && !line.isMeta) {
        const c = cleanUserText(str(b.text));
        if (c) ops.push({ op: "add", item: { id: `${uuid}:${n}`, kind: c.system ? "system" : "user", text: c.text, ts } });
      } else if (b?.type === "image" && !line.isMeta) {
        ops.push({ op: "add", item: { id: `${uuid}:${n}`, kind: "user", text: "[image]", ts } });
      }
    });
    return ops;
  }

  const u = msg.usage;
  if (u && typeof u === "object" && str(msg.model) && !str(msg.model).startsWith("<")) {
    const n = (v: unknown) => (typeof v === "number" && v >= 0 ? v : 0);
    ops.push({
      op: "usage",
      sample: {
        id: str(msg.id) || uuid,
        model: str(msg.model),
        input: n(u.input_tokens),
        output: n(u.output_tokens),
        cacheRead: n(u.cache_read_input_tokens),
        cacheCreate: n(u.cache_creation_input_tokens),
      },
    });
  }
  const blocks: any[] = Array.isArray(msg.content) ? msg.content : [];
  blocks.forEach((b, n) => {
    const id = `${uuid}:${n}`;
    if (b?.type === "text" && str(b.text).trim()) {
      ops.push({ op: "add", item: { id, kind: "assistant", text: str(b.text), ts } });
    } else if (b?.type === "thinking" && str(b.thinking).trim()) {
      ops.push({ op: "add", item: { id, kind: "thinking", text: str(b.thinking), ts } });
    } else if (b?.type === "tool_use") {
      const item: ChatItem = {
        id: str(b.id) || id,
        kind: "tool",
        tool: str(b.name),
        summary: toolSummary(str(b.name), b.input, cwd),
        detail: clip(toolDetail(str(b.name), b.input), MAX_DETAIL),
        ts,
      };
      ops.push({ op: "add", item });
    }
  });
  return ops;
}

export const claudeAdapter: ChatAdapter = {
  agents: ["claude"],
  locate: ({ sessionId, cwd, env, accounts }) => locateClaude({ sessionId, cwd, env, accounts }),
  parser: () => (line) => parseClaude(line, typeof line?.cwd === "string" ? line.cwd : undefined),
};

