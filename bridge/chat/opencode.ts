// OpenCode (2.x) sessions. OpenCode keeps no transcript file: every session lives
// in one SQLite database, which the bridge opens read-only and polls.
//
//   $XDG_DATA_HOME/opencode/opencode.db   (else ~/.local/share/opencode/opencode.db;
//                                          `opencode debug paths db` prints it)
//
// herdr's OpenCode integration reports the session id (ses_...) as the pane's agent
// session. Checked against OpenCode 2.4 (its OpenAPI document, and sessions it wrote):
//
//   session_message (id, session_id, type, seq, time_updated, data)
//     One row per message, updated in place while it streams. `data` is the message
//     without its id and type: together they are the API's Session.Message.Info.
//     type: user, assistant, shell, synthetic, system, skill, compaction, idle,
//     agent-switched, model-switched, location-switched.
//     An assistant message's content is [{type: text|reasoning|tool, ...}], a tool
//     {id, name, state: {status: streaming|running|completed|error, input, content, error}},
//     and it carries model {id, providerID} and tokens {input, output, reasoning, cache {read, write}}.
//   session_part (message_id, ordinal, type, call_id, time_updated, data)
//     Content kept beside its message; when a message has parts, they are its content.
//   session_inbox (id, session_id, type, payload, enqueued_seq)
//     What was sent but not yet delivered. A delivered item becomes a message with the same id.
import { Database } from "bun:sqlite";
import { stat } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { clip, MAX_DETAIL, MAX_RESULT, type ChatAdapter, type ChatItem, type ChatOp, type LocatedTranscript } from "./types";

const SESSION_ID = /^ses_[A-Za-z0-9]{8,64}$/;
/** Messages read when a chat opens; each is one or more items. */
export const OPENCODE_BACKLOG = 300;

export function openCodeDb(env: Record<string, string | undefined>) {
  const data = env.XDG_DATA_HOME || join(env.HOME || homedir(), ".local", "share");
  return join(data, "opencode", "opencode.db");
}

function openReadOnly(path: string) {
  const db = new Database(path, { readonly: true });
  db.exec("PRAGMA busy_timeout = 2000");
  return db;
}

export async function locateOpenCode(opts: { sessionId?: string; env: Record<string, string | undefined> }): Promise<LocatedTranscript | null> {
  if (!opts.sessionId || !SESSION_ID.test(opts.sessionId)) return null;
  const path = openCodeDb(opts.env);
  try {
    if (!(await stat(path)).isFile()) return null;
  } catch {
    return null;
  }
  let db: Database | null = null;
  try {
    db = openReadOnly(path);
    const hit = db.query("SELECT 1 FROM session_v2 WHERE id = ?").get(opts.sessionId);
    return hit ? { path, guessed: false, session: opts.sessionId } : null;
  } catch {
    return null;
  } finally {
    db?.close();
  }
}

/** A message row as the API returns it: the row's id and type over its data. */
function messageOf(row: any, parts?: any[]) {
  let data: any = {};
  try {
    data = JSON.parse(row.data);
  } catch {}
  const msg = { ...(data && typeof data === "object" ? data : {}), id: row.id, type: row.type, seq: row.seq };
  if (parts?.length) {
    msg.content = parts.map((p) => {
      let d: any = {};
      try {
        d = JSON.parse(p.data);
      } catch {}
      return { type: p.type, ...(p.call_id ? { id: p.call_id } : {}), ...(d && typeof d === "object" ? d : {}) };
    });
  }
  return msg;
}

const inboxText = (payload: string) => {
  try {
    const p = JSON.parse(payload);
    return typeof p?.text === "string" ? p.text : "";
  } catch {
    return "";
  }
};

export interface OpenCodeFollow {
  path: string;
  session: string;
  onLines: (lines: any[], initial: boolean) => void;
  onError?: (e: Error) => void;
  pollMs?: number;
}

/**
 * Polls one session's rows. Hands the parser each message that is new or changed
 * (as the API would return it), each new queued message ({inbox: ...}), and each
 * queued message withdrawn before delivery ({inboxGone: text}).
 */
export function followOpenCode({ path, session, onLines, onError, pollMs = 700 }: OpenCodeFollow): () => void {
  let db: Database | null = null;
  let stopped = false;
  let initial = true;
  let since = 0;
  let partsSince = 0;
  const seen = new Map<string, number>();
  const inbox = new Map<string, string>();

  const partsFor = (ids: string[]) => {
    const out = new Map<string, any[]>();
    if (!ids.length) return out;
    const rows = db!
      .query(`SELECT message_id, ordinal, type, call_id, data FROM session_part WHERE session_id = ? AND message_id IN (${ids.map(() => "?").join(",")}) ORDER BY message_id, ordinal`)
      .all(session, ...ids) as any[];
    for (const r of rows) out.set(r.message_id, [...(out.get(r.message_id) ?? []), r]);
    return out;
  };

  function poll() {
    if (stopped) return;
    try {
      db ??= openReadOnly(path);
      let rows: any[];
      if (initial) {
        rows = (db.query("SELECT id, type, seq, time_updated, data FROM session_message WHERE session_id = ? ORDER BY seq DESC LIMIT ?").all(session, OPENCODE_BACKLOG) as any[]).reverse();
      } else {
        rows = db.query("SELECT id, type, seq, time_updated, data FROM session_message WHERE session_id = ? AND time_updated >= ? ORDER BY seq").all(session, since) as any[];
        rows = rows.filter((r) => seen.get(r.id) !== r.time_updated);
      }
      // Content kept as parts: a changed part re-sends its whole message.
      const partRows = db.query("SELECT message_id, MAX(time_updated) AS t FROM session_part WHERE session_id = ? AND time_updated >= ? GROUP BY message_id").all(session, partsSince) as any[];
      for (const p of partRows) partsSince = Math.max(partsSince, p.t);
      const ids = new Set(rows.map((r) => r.id));
      const extra = initial ? [] : partRows.map((p) => p.message_id).filter((id: string) => !ids.has(id) && seen.has(id));
      if (extra.length) {
        rows.push(...(db.query(`SELECT id, type, seq, time_updated, data FROM session_message WHERE id IN (${extra.map(() => "?").join(",")})`).all(...extra) as any[]));
        rows.sort((a, b) => a.seq - b.seq);
      }
      const parts = partsFor(rows.map((r) => r.id));
      const lines: any[] = [];
      for (const r of rows) {
        seen.set(r.id, r.time_updated);
        since = Math.max(since, r.time_updated);
        lines.push(messageOf(r, parts.get(r.id)));
      }

      const queued = db.query("SELECT id, type, payload, time_created FROM session_inbox WHERE session_id = ? ORDER BY enqueued_seq").all(session) as any[];
      const now = new Set<string>();
      for (const q of queued) {
        if (q.type !== "user") continue;
        now.add(q.id);
        if (inbox.has(q.id)) continue;
        const text = inboxText(q.payload);
        inbox.set(q.id, text);
        if (!seen.has(q.id)) lines.push({ inbox: { id: q.id, text, time: q.time_created } });
      }
      for (const [id, text] of inbox) {
        if (now.has(id)) continue;
        inbox.delete(id);
        // Delivered: its message (same id) replaces it. Withdrawn: drop it.
        if (!seen.has(id) && !db.query("SELECT 1 FROM session_message WHERE id = ?").get(id)) lines.push({ inboxGone: text });
      }

      if (lines.length || initial) onLines(lines, initial);
      initial = false;
    } catch (e: any) {
      // A locked or replaced database: start over with a fresh handle next time.
      db?.close();
      db = null;
      onError?.(e);
    }
  }

  poll();
  const timer = setInterval(poll, pollMs);
  return () => {
    stopped = true;
    clearInterval(timer);
    db?.close();
    db = null;
  };
}

const str = (v: unknown) => (typeof v === "string" ? v : "");
const iso = (ms: unknown) => (typeof ms === "number" && Number.isFinite(ms) ? new Date(ms).toISOString() : undefined);
const firstLine = (s: string, max = 160) => s.split("\n")[0].slice(0, max);

/** One line saying what a tool call does. */
export function openCodeToolSummary(name: string, input: unknown) {
  const a: any = input && typeof input === "object" ? input : {};
  const s =
    str(a.description) ||
    str(a.command) ||
    str(a.filePath) ||
    str(a.path) ||
    str(a.pattern) ||
    str(a.query) ||
    str(a.url) ||
    str(a.prompt) ||
    str(Object.values(a).find((v) => typeof v === "string"));
  return firstLine(s);
}

function toolDetail(input: unknown) {
  if (typeof input === "string") return input; // still streaming: partial JSON
  const a: any = input && typeof input === "object" ? input : {};
  if (str(a.command)) return str(a.command);
  if (typeof a.oldString === "string" && typeof a.newString === "string") {
    const minus = a.oldString.split("\n").map((l: string) => "- " + l);
    const plus = a.newString.split("\n").map((l: string) => "+ " + l);
    return [str(a.filePath), ...minus, ...plus].filter(Boolean).join("\n");
  }
  return Object.keys(a).length ? JSON.stringify(a, null, 2) : "";
}

function toolResultText(state: any) {
  const content: any[] = Array.isArray(state?.content) ? state.content : [];
  const text = content
    .map((c) => (c?.type === "text" ? str(c.text) : c?.type === "file" ? `[file: ${str(c.name) || str(c.uri)}]` : ""))
    .filter(Boolean)
    .join("\n");
  const err = str(state?.error?.message);
  return err && text ? `${err}\n${text}` : err || text;
}

function errorItem(id: string, err: any, ts?: string): ChatItem | null {
  const msg = str(err?.message) || str(err?.type);
  return msg ? { id, kind: "tool", tool: "error", summary: firstLine(msg), result: { ok: false, text: clip(msg, MAX_RESULT) }, ts } : null;
}

const modelName = (m: any) => str(m?.id);

export function openCodeParser() {
  return function parse(line: any): ChatOp[] {
    if (!line || typeof line !== "object") return [];
    if (line.inbox) {
      const q = line.inbox;
      return str(q.text) ? [{ op: "add", item: { id: str(q.id), kind: "user", text: str(q.text), ts: iso(q.time), queued: true } }] : [];
    }
    if ("inboxGone" in line) return [{ op: "drop", text: str(line.inboxGone) || undefined }];

    const id = str(line.id);
    if (!id) return [];
    const ts = iso(line.time?.created);
    switch (line.type) {
      case "user": {
        const files: any[] = Array.isArray(line.files) ? line.files : [];
        const names = files.map((f) => str(f?.name) || str(f?.source?.path)).filter(Boolean);
        const text = [str(line.text), ...names.map((n) => `[file: ${n}]`)].filter(Boolean).join("\n");
        return text ? [{ op: "add", item: { id, kind: "user", text, ts } }] : [];
      }
      case "assistant": {
        const ops: ChatOp[] = [];
        const content: any[] = Array.isArray(line.content) ? line.content : [];
        content.forEach((c, n) => {
          const cid = `${id}:${n}`;
          if (c?.type === "text" && str(c.text).trim()) ops.push({ op: "add", item: { id: cid, kind: "assistant", text: c.text, ts } });
          else if (c?.type === "reasoning" && str(c.text).trim()) ops.push({ op: "add", item: { id: cid, kind: "thinking", text: c.text, ts } });
          else if (c?.type === "tool") {
            const name = str(c.name) || "tool";
            const state = c.state ?? {};
            const done = state.status === "completed" || state.status === "error";
            const item: ChatItem = {
              id: `${id}:${str(c.id) || n}`,
              kind: "tool",
              tool: name,
              summary: openCodeToolSummary(name, state.input),
              detail: clip(toolDetail(state.input), MAX_DETAIL),
              ts: iso(c.time?.created) ?? ts,
            };
            if (done) item.result = { ok: state.status === "completed", text: clip(toolResultText(state), MAX_RESULT) };
            ops.push({ op: "add", item });
          }
        });
        const err = line.error && errorItem(`${id}:error`, line.error, ts);
        if (err) ops.push({ op: "add", item: err });
        const t = line.tokens;
        if (t && typeof t === "object") {
          const n = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
          const sample = { id, model: modelName(line.model), input: n(t.input), output: n(t.output) + n(t.reasoning), cacheRead: n(t.cache?.read), cacheCreate: n(t.cache?.write) };
          if (sample.input || sample.output || sample.cacheRead || sample.cacheCreate) ops.push({ op: "usage", sample });
        }
        return ops;
      }
      case "shell": {
        const cmd = str(line.command);
        const item: ChatItem = { id, kind: "tool", tool: "shell", summary: firstLine(cmd), detail: clip(cmd, MAX_DETAIL), ts };
        if (line.status && line.status !== "running") {
          const out = str(line.output?.output).trimEnd();
          const ok = line.status === "exited" && line.exit === 0;
          item.result = { ok, text: clip(ok ? out : [`${line.status === "exited" ? `exit ${line.exit}` : line.status}`, out].filter(Boolean).join("\n"), MAX_RESULT) };
        }
        return [{ op: "add", item }];
      }
      case "synthetic": {
        // A shell command's output handed back to the model: its shell row shows it already.
        if (line.metadata?.source === "shell") return [];
        const text = str(line.description) || str(line.text);
        return text.trim() ? [{ op: "add", item: { id, kind: "system", text, ts } }] : [];
      }
      case "system": {
        const text = str(line.description) || str(line.text);
        return text.trim() ? [{ op: "add", item: { id, kind: "system", text, ts } }] : [];
      }
      case "skill":
        return [{ op: "add", item: { id, kind: "system", text: `Skill: ${str(line.name) || str(line.skill)}`, ts } }];
      case "compaction": {
        if (line.status === "failed") {
          const err = errorItem(id, line.error ?? { message: "Compaction failed" }, ts);
          return err ? [{ op: "add", item: err }] : [];
        }
        return [{ op: "add", item: { id, kind: "system", text: line.status === "running" ? "Compacting the conversation…" : "Conversation compacted", ts } }];
      }
      case "idle": {
        if (line.outcome === "failed") {
          const err = errorItem(id, line.error ?? { message: "The turn failed" }, ts);
          return err ? [{ op: "add", item: err }] : [];
        }
        return line.outcome === "interrupted" ? [{ op: "add", item: { id, kind: "system", text: "Interrupted", ts } }] : [];
      }
      case "model-switched":
        return modelName(line.model) ? [{ op: "add", item: { id, kind: "system", text: `Model: ${modelName(line.model)}`, ts } }] : [];
      case "agent-switched":
        return str(line.agent) ? [{ op: "add", item: { id, kind: "system", text: `Agent: ${str(line.agent)}`, ts } }] : [];
      default:
        return [];
    }
  };
}

export const openCodeAdapter: ChatAdapter = {
  agents: ["opencode"],
  locate: ({ sessionId, env }) => locateOpenCode({ sessionId, env }),
  parser: openCodeParser,
  follow: (loc, onLines, onError) => followOpenCode({ path: loc.path, session: loc.session ?? "", onLines, onError }),
};
