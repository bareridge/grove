// Which herdr pane is a worktree's agent: the one running an agent in the worktree's folder.
// The MCP tools and watch links both name a worktree (grove, repo, folder) and need its pane.
import type { Groves } from "./groves";
import type { Herdrs } from "./herdrs";
import type { PaneView } from "./state";

const norm = (p: string) => p.replace(/\\/g, "/").replace(/\/+$/, "");
const same = (a: string, b: string) => (/^[A-Za-z]:/.test(a) ? a.toLowerCase() === b.toLowerCase() : a === b);

/** Whether `cwd` is `base` or inside it. */
export function inside(cwd: string, base: string): boolean {
  const c = norm(cwd), b = norm(base);
  if (!c || !b) return false;
  return same(c, b) || (/^[A-Za-z]:/.test(c) ? c.toLowerCase().startsWith(b.toLowerCase() + "/") : c.startsWith(b + "/"));
}

/** The agent pane of a worktree: the pane running an agent whose directory is the worktree, or inside it (the shallowest). */
export function agentPane(groves: Groves, herdrs: Herdrs, row: { grove: string; path: string }): PaneView | null {
  const own = groves.entries.find((e) => e.spec.id === row.grove)?.spec.herdr;
  let best: PaneView | null = null;
  for (const p of herdrs.view.panes) {
    if (!p.agent || !p.cwd || !inside(p.cwd, row.path)) continue;
    // A grove with its own herdr (WSL's) only claims that herdr's panes; the bridge's herdr's, only its groves'.
    if (own === "wsl" ? p.herdr !== row.grove : own === "bridge" ? !!p.herdr : false) continue;
    if (!best || norm(p.cwd).length < norm(best.cwd ?? "").length) best = p; // the shallowest: the agent's own folder, not a subfolder's
  }
  return best;
}
