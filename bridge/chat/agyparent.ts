// Which conversation an Antigravity one belongs to. herdr's hook (PreInvocation) runs for
// subagents too and reports the subagent's conversation as the pane's session. agy records
// who started whom in <root>/conversation_summaries.db (conversation_summaries.
// parent_conversation_id, empty for a top-level one; subagents may nest). Read-only, and
// Google doesn't document it: anything unexpected means the reported id, unchanged.
import { Database, type Statement } from "bun:sqlite";
import { statSync } from "node:fs";
import { join } from "node:path";
import type { AgentSessionInfo } from "../herdr";

export const CONVERSATION_ID = /^[A-Za-z0-9-]{8,80}$/;
/** How far up a chain of subagents is followed. */
export const AGY_MAX_DEPTH = 16;
/** How long an answer that may still change is kept: agy may not have written the row yet. */
export const AGY_PARENT_TTL_MS = 3000;
const CACHE_MAX = 1000;

export interface AgyConversation {
  /** The top-level conversation: the asked one when it has no parent. */
  top: string;
  /** The state folder whose database knows it. */
  root: string;
}

const cache = new Map<string, { until: number; found: AgyConversation | null }>();

/** One database's answer: null when it has no row for the conversation or can't be read. */
function lookUp(root: string, id: string): { found: AgyConversation; final: boolean } | null {
  const path = join(root, "conversation_summaries.db");
  let db: Database | null = null;
  let q: Statement | null = null;
  try {
    if (!statSync(path).isFile()) return null;
    db = new Database(path, { readonly: true });
    db.exec("PRAGMA busy_timeout = 100");
    q = db.prepare("SELECT parent_conversation_id AS parent FROM conversation_summaries WHERE conversation_id = ?");
    const seen = new Set<string>();
    let at = id;
    while (seen.size <= AGY_MAX_DEPTH) {
      seen.add(at);
      const row = q.get(at) as { parent?: unknown } | null;
      // A parent with no row of its own is as far up as the database goes.
      if (!row) return at === id ? null : { found: { top: at, root }, final: false };
      const parent = typeof row.parent === "string" ? row.parent : "";
      if (!parent) return { found: { top: at, root }, final: at !== id };
      if (!CONVERSATION_ID.test(parent) || seen.has(parent)) return null;
      at = parent;
    }
    return null; // deeper than agy nests: not a layout this reads
  } catch {
    return null;
  } finally {
    q?.finalize(); // or Windows keeps the file open
    db?.close();
  }
}

/** The first of the state folders that knows the conversation, and its top-level parent there. */
export function agyConversation(roots: Iterable<string>, id: string, now = Date.now()): AgyConversation | null {
  if (!CONVERSATION_ID.test(id)) return null;
  const list = [...new Set(roots)];
  const key = [id, ...list].join("\0");
  const hit = cache.get(key);
  if (hit && now < hit.until) return hit.found;
  let answer: ReturnType<typeof lookUp> = null;
  for (const root of list) if ((answer = lookUp(root, id))) break;
  if (cache.size >= CACHE_MAX) cache.clear();
  // A subagent's parent never changes; everything else is asked again soon.
  cache.set(key, { until: answer?.final ? Infinity : now + AGY_PARENT_TTL_MS, found: answer?.found ?? null });
  return answer?.found ?? null;
}

/** The conversation id in a transcript's path, "" when the path isn't a transcript of agy's. */
export const agyPathConversation = (path: string) =>
  path.match(/[\\/]brain[\\/]([A-Za-z0-9-]{8,80})[\\/]\.system_generated[\\/]/)?.[1] ?? "";

/**
 * A pane's session with a subagent's conversation replaced by its top-level one, so everything
 * that reads the session gets the pane's own. The account folders are only asked for when the
 * person's own folders don't know the conversation.
 */
export async function agyTopSession(
  session: AgentSessionInfo,
  roots: string[],
  accountRoots: () => Promise<string[]>,
): Promise<AgentSessionInfo> {
  const id = session.kind === "id" ? session.value : agyPathConversation(session.value);
  if (!id) return session;
  const found = agyConversation(roots, id) ?? agyConversation(await accountRoots(), id);
  if (!found || found.top === id) return session;
  // A path keeps its own form, with the parent's conversation in the subagent's place.
  return { ...session, value: session.kind === "id" ? found.top : session.value.replace(id, found.top) };
}
