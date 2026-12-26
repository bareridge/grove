// The chat model the phone renders. Adapters turn an agent's own transcript
// lines into these, so the app doesn't need to know any agent's format.

import type { AccountFolders } from "./accounts";

export type ChatKind = "user" | "assistant" | "thinking" | "tool" | "system" | "card";

/** A command's output the phone draws as its own element instead of plain text. */
export type ChatCard =
  | {
      type: "usage";
      plan?: string;
      limits: { label: string; pct: number; resets?: string }[];
      breakdown: { name: string; pct: number }[];
      /** From the record's structured usageReport, when it has one. */
      session?: {
        costUsd?: number;
        durationMs?: number;
        linesAdded?: number;
        linesRemoved?: number;
        models: { name: string; costUsd: number; tokens: number }[];
      };
    }
  | {
      type: "context";
      model?: string;
      used: string;
      total: string;
      pct: number;
      categories: { name: string; tokens: string; pct: number }[];
    }
  | { type: "output"; command?: string; text: string };

export interface ToolResult {
  ok: boolean;
  text: string;
}

export interface ChatItem {
  /** Stable id: a later item with the same id replaces the earlier one. */
  id: string;
  kind: ChatKind;
  /** Markdown for user/assistant/thinking/system. */
  text?: string;
  /** Tool name, for kind "tool". */
  tool?: string;
  /** One line saying what the tool call does: the command, the file, the query. */
  summary?: string;
  /** What the call sent, shown when the row is opened (a command, a diff). */
  detail?: string;
  /** Filled in when the tool's result arrives. */
  result?: ToolResult;
  /** ISO time. */
  ts?: string;
  /** For kind "card". */
  card?: ChatCard;
  /** A message the person sent that the agent hasn't picked up yet. */
  queued?: boolean;
}

/** Token counts from one model response, as the transcript records them. */
export interface UsageSample {
  /** The response's id, so a response written as several lines is counted once. */
  id: string;
  model: string;
  input: number;
  output: number;
  cacheRead: number;
  cacheCreate: number;
}

/** What the phone shows in the usage indicator. */
export interface ChatMeta {
  model?: string;
  /** Tokens in the context after the latest response. */
  context: number;
  /** Tokens across the whole conversation (input, output and cache). */
  totals: { input: number; output: number; cacheRead: number; cacheCreate: number; responses: number };
}

/** What an adapter gets out of one transcript line. */
export type ChatOp =
  | { op: "add"; item: ChatItem }
  | { op: "result"; ref: string; result: ToolResult }
  /** A queued message was delivered or withdrawn: drop the oldest one (the one with this text, if given). */
  | { op: "drop"; text?: string }
  | { op: "usage"; sample: UsageSample };

export interface ChatAdapter {
  /** herdr agent ids this adapter reads, like "claude". */
  agents: string[];
  /** Finds the transcript file for a pane, or null. */
  locate(opts: { sessionId?: string; sessionPath?: string; cwd?: string; env: Record<string, string | undefined>; accounts?: AccountFolders }): Promise<LocatedTranscript | null>;
  /** A parser for one transcript. It may keep state, such as calls waiting for results. */
  parser(): (line: any) => ChatOp[];
  /**
   * Follows a located transcript, handing its records to the parser (initial: the
   * first batch, the recent history). Without it the transcript is a JSONL file, tailed.
   */
  follow?(loc: LocatedTranscript, onLines: (lines: any[], initial: boolean) => void, onError?: (e: Error) => void): () => void;
}

export interface LocatedTranscript {
  path: string;
  /** True when no session id was reported and this is the newest transcript for the pane's folder. */
  guessed: boolean;
  /** The session inside it, when one store holds many (OpenCode's database). */
  session?: string;
}

export const MAX_DETAIL = 6000;
export const MAX_RESULT = 6000;

export function clip(s: string, max: number) {
  return s.length > max ? s.slice(0, max) + `\n… ${s.length - max} more characters` : s;
}
