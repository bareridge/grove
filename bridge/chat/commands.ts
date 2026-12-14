// The slash commands the phone offers when you type "/". Claude Code's built-ins
// are a fixed list; custom commands and skills are read from the folders Claude
// itself reads (user and project, commands/*.md and skills/*/SKILL.md).
import { readdir, readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

export interface SlashCommand {
  name: string;
  description: string;
  kind: "builtin" | "command" | "skill";
}

const BUILTIN: [string, string][] = [
  ["clear", "Start a new conversation"],
  ["compact", "Summarize the conversation to free up context"],
  ["context", "Show what is using the context window"],
  ["cost", "Show token usage for this session"],
  ["usage", "Show plan usage and limits"],
  ["model", "Switch the model"],
  ["resume", "Resume an earlier conversation"],
  ["rewind", "Go back to an earlier point"],
  ["init", "Create a CLAUDE.md for this project"],
  ["memory", "Edit memory files"],
  ["config", "Open settings"],
  ["status", "Show version, model and account"],
  ["permissions", "Manage tool permissions"],
  ["mcp", "Manage MCP servers"],
  ["agents", "Manage subagents"],
  ["review", "Review a pull request"],
  ["security-review", "Review pending changes for security issues"],
  ["export", "Export the conversation"],
  ["doctor", "Check the installation"],
  ["help", "Show help and commands"],
];

// agy's own list (its "/" menu), without the entries that only make sense at a keyboard.
const AGY_BUILTIN: [string, string][] = [
  ["clear", "Clear the conversation and start a new one"],
  ["compact", "Summarize the conversation to free up context"],
  ["context", "Visualize current context usage"],
  ["usage", "View model quota usage"],
  ["model", "Set a model"],
  ["effort", "Set the reasoning effort"],
  ["plan", "Plan carefully before executing a task"],
  ["goal", "Run until a goal is completely fulfilled"],
  ["diff", "View uncommitted changes and per-turn diffs"],
  ["copy", "Copy the last response"],
  ["fork", "Branch the current conversation"],
  ["resume", "Browse and resume past conversations"],
  ["rewind", "Rewind to a previous message"],
  ["rename", "Rename the conversation"],
  ["tasks", "View background tasks"],
  ["skills", "List available skills"],
  ["agents", "List custom agents"],
  ["mcp", "Manage MCP servers"],
  ["permissions", "Manage tool permissions"],
  ["browser", "Invoke a browser agent for web tasks"],
  ["help", "Show commands and keybindings"],
];

/** Pulls `description:` (and `name:`) out of a markdown file's frontmatter. */
export function frontmatter(text: string): { name?: string; description?: string } {
  const m = text.match(/^---\r?\n([\s\S]*?)\r?\n---/);
  const out: { name?: string; description?: string } = {};
  if (!m) return out;
  for (const line of m[1].split(/\r?\n/)) {
    const kv = line.match(/^(name|description):\s*(.*)$/);
    if (kv) out[kv[1] as "name" | "description"] = kv[2].replace(/^["']|["']$/g, "").trim();
  }
  return out;
}

const SAFE_NAME = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/;
const clipDesc = (s: string) => (s.length > 140 ? s.slice(0, 139) + "…" : s);

async function scanCommands(dir: string): Promise<SlashCommand[]> {
  let files: string[] = [];
  try {
    files = await readdir(dir);
  } catch {
    return [];
  }
  const out: SlashCommand[] = [];
  for (const f of files.slice(0, 200)) {
    if (!f.endsWith(".md")) continue;
    const name = f.slice(0, -3);
    if (!SAFE_NAME.test(name)) continue;
    let description = "";
    try {
      description = frontmatter((await readFile(join(dir, f), "utf8")).slice(0, 2000)).description ?? "";
    } catch {}
    out.push({ name, description: clipDesc(description), kind: "command" });
  }
  return out;
}

async function scanSkills(dir: string): Promise<SlashCommand[]> {
  let dirs: string[] = [];
  try {
    dirs = await readdir(dir);
  } catch {
    return [];
  }
  const out: SlashCommand[] = [];
  for (const d of dirs.slice(0, 200)) {
    let fm: { name?: string; description?: string };
    try {
      fm = frontmatter((await readFile(join(dir, d, "SKILL.md"), "utf8")).slice(0, 2000));
    } catch {
      continue;
    }
    const name = fm.name || d;
    if (SAFE_NAME.test(name)) out.push({ name, description: clipDesc(fm.description ?? ""), kind: "skill" });
  }
  return out;
}

export async function listCommands(agent: string | undefined, cwd: string | undefined, env: Record<string, string | undefined> = process.env): Promise<SlashCommand[]> {
  const kind = agent?.toLowerCase();
  if (kind !== "claude" && kind !== "agy") return [];
  const builtin = kind === "agy" ? AGY_BUILTIN : BUILTIN;
  const home = env.HOME || homedir();
  const roots = [join(home, ".claude"), ...(cwd && cwd.startsWith("/") ? [join(cwd, ".claude")] : [])];
  const found = (await Promise.all(roots.flatMap((r) => [scanCommands(join(r, "commands")), scanSkills(join(r, "skills"))]))).flat();
  const seen = new Set<string>();
  const all: SlashCommand[] = [];
  for (const c of [...builtin.map(([name, description]) => ({ name, description, kind: "builtin" as const })), ...found]) {
    if (seen.has(c.name)) continue;
    seen.add(c.name);
    all.push(c);
  }
  return all;
}
