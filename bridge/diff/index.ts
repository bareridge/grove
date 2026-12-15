// The diff extension: what an agent's turn changed in its worktree, for review on a phone.
// It notes a tree of the worktree when a pane's agent starts working (the state before the
// turn), and `diff.get` answers with the files that differ from it, or from the branch the
// worktree is cut from. Read-only, and only ever the worktree of a pane on a grove's board:
// the client names a pane, never a path. Messages: docs/bridge-protocol.md ("Turn diffs").
import type { BridgeExtension, Conn, ExtensionFactory } from "../extension";
import type { SessionView } from "../state";
import { baseBranch, diffTrees, isWorktree, snapshotTree, type DiffLimits } from "./git";

export interface DiffConfig {
  /** Default and largest bytes of diff per file / per answer. */
  maxFile?: number;
  maxTotal?: number;
}

export const diffConfigFromEnv = (_env: Record<string, string | undefined> = process.env): DiffConfig => ({});

const FILE = { min: 1_000, max: 100_000, def: 20_000 };
const TOTAL = { min: 10_000, max: 500_000, def: 200_000 };
const MAX_FILES = 500;

const clamp = (v: unknown, r: { min: number; max: number; def: number }) =>
  typeof v === "number" && Number.isFinite(v) ? Math.min(r.max, Math.max(r.min, Math.floor(v))) : r.def;

interface Baseline {
  tree: string;
  path: string;
}

/** The diff extension, for startBridge's `extensions`. */
export function diff(cfg: DiffConfig = {}): ExtensionFactory {
  return (host): BridgeExtension => {
    const defaults = { file: cfg.maxFile ?? FILE.def, total: cfg.maxTotal ?? TOTAL.def };
    /** The tree noted when each pane's current (or last) turn began. */
    const baselines = new Map<string, Baseline>();
    const status = new Map<string, string>();
    const noting = new Set<string>();
    let off: (() => void) | null = null;

    const note = async (pane: string, workspace: string) => {
      if (noting.has(pane)) return;
      noting.add(pane);
      try {
        const wt = await host.groves.worktree({ workspace });
        if (typeof wt === "string" || !(await isWorktree(wt.path))) return;
        const tree = await snapshotTree(wt.path);
        if (tree) baselines.set(pane, { tree, path: wt.path });
      } catch {
        // No baseline: a request answers with the branch view and says so.
      } finally {
        noting.delete(pane);
      }
    };

    const onView = (v: SessionView) => {
      const seen = new Set<string>();
      for (const p of v.panes) {
        if (!p.agent) continue;
        seen.add(p.pane_id);
        const before = status.get(p.pane_id);
        status.set(p.pane_id, p.status);
        // A turn begins when the agent goes from not working to working. A pane first seen
        // already working (the bridge just started) has no known start.
        if (p.status === "working" && before !== undefined && before !== "working") void note(p.pane_id, p.workspace_id);
      }
      for (const k of [...status.keys()]) {
        if (seen.has(k)) continue;
        status.delete(k);
        baselines.delete(k);
      }
    };

    const answer = async (conn: Conn, m: any) => {
      const pane = typeof m.pane === "string" ? m.pane : "";
      const want = m.base === "branch" ? "branch" : "turn";
      const reply = (r: Record<string, unknown>) => conn.send({ t: "diff", ...(m.id !== undefined ? { id: m.id } : {}), pane, base: want, ...r });
      const found = pane ? host.herdrs.pane(pane) : null;
      if (!found) return reply({ error: "no such pane" });
      const wt = await host.groves.worktree({ workspace: found.pane.workspace_id });
      if (typeof wt === "string") return reply({ error: "That pane isn't in a worktree." });
      const cwd = wt.path;
      if (!(await isWorktree(cwd))) return reply({ error: "Not a git worktree." });
      const lim: DiffLimits = { maxFile: clamp(m.maxFile, { ...FILE, def: defaults.file }), maxTotal: clamp(m.maxTotal, { ...TOTAL, def: defaults.total }), maxFiles: MAX_FILES };

      // A turn's baseline is only good for the worktree it was noted in.
      const mark = baselines.get(pane);
      const turn = want === "turn" && mark && mark.path === cwd ? mark : null;
      let base = want;
      let ref: string;
      let from: string;
      let why: string | undefined;
      if (turn) {
        from = turn.tree;
        ref = found.pane.status === "working" ? "turn start" : "last turn";
      } else {
        const b = await baseBranch(cwd);
        if (!b) return reply({ error: "No base branch to compare with." });
        from = b.commit;
        ref = b.name;
        base = "branch";
        if (want === "turn") why = "No turn baseline yet: showing the branch diff.";
      }
      const now = await snapshotTree(cwd);
      if (!now) return reply({ error: "Could not read the worktree." });
      const r = await diffTrees(cwd, from, now, lim);
      if (!r) return reply({ error: "Could not read the changes." });
      reply({ base, ref, ...r, ...(why ? { note: why } : {}) });
    };

    return {
      name: "diff",
      messages: {
        "diff.get": (conn, m) =>
          answer(conn, m ?? {}).catch((e) => conn.send({ t: "diff", ...(m?.id !== undefined ? { id: m.id } : {}), pane: typeof m?.pane === "string" ? m.pane : "", base: m?.base === "branch" ? "branch" : "turn", error: `Could not read the changes: ${e?.message ?? e}` })),
      },
      start: () => {
        for (const p of host.herdrs.view.panes) if (p.agent) status.set(p.pane_id, p.status);
        off = host.herdrs.onChange(onView);
      },
      stop: () => {
        off?.();
        off = null;
      },
    };
  };
}

