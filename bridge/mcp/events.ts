// What happened, for an agent that asks (`grove_events`) or is told (a notification):
// an agent waiting on a question or finished, a worktree's PR changing. Like the mobile
// extension's detector it re-derives no workflow rule: it compares one read of a field
// with the last read of the same field, and says what grove and herdr said.
import type { BoardUpdate } from "../grove";
import type { SessionView } from "../state";

export interface GroveEvent {
  /** Counts up from 1 while the bridge runs; `grove_events since` takes it. */
  id: number;
  at: number;
  event: "agent.waiting" | "agent.finished" | "pr.changed" | "secret.requested";
  [k: string]: unknown;
}

const KEEP = 200;

export class EventLog {
  private log: GroveEvent[] = [];
  private next = 1;
  private waiters = new Set<() => void>();
  private listeners = new Set<(e: GroveEvent) => void>();
  // What was last seen, so a first read tells nothing and a re-read of the same thing tells nothing.
  private panes: Record<string, string> | null = null;
  private prs = new Map<string, { state: string; decision: string; failed: number }>();

  push(e: Omit<GroveEvent, "id" | "at">): GroveEvent {
    const ev = { ...e, id: this.next++, at: Date.now() } as GroveEvent;
    this.log.push(ev);
    if (this.log.length > KEEP) this.log.shift();
    for (const l of this.listeners) l(ev);
    for (const w of [...this.waiters]) w();
    return ev;
  }

  /** The id of the latest event (0: none yet), for a client that wants only what comes next. */
  get last() {
    return this.next - 1;
  }

  since(id: number, limit = 50): GroveEvent[] {
    return this.log.filter((e) => e.id > id).slice(0, limit);
  }

  /** Events after `id`; when there are none, waits up to ms for one. */
  async wait(id: number, ms: number, limit = 50): Promise<GroveEvent[]> {
    const have = this.since(id, limit);
    if (have.length || ms <= 0) return have;
    await new Promise<void>((resolve) => {
      const done = () => {
        clearTimeout(t);
        this.waiters.delete(done);
        resolve();
      };
      const t = setTimeout(done, ms);
      this.waiters.add(done);
    });
    return this.since(id, limit);
  }

  on(fn: (e: GroveEvent) => void) {
    this.listeners.add(fn);
    return () => void this.listeners.delete(fn);
  }

  /** herdr's panes: an agent going to blocked is waiting; working going to done or idle is finished. */
  session(view: SessionView, where: (p: SessionView["panes"][number]) => Record<string, unknown>) {
    if (!view.connected) return; // herdr unreachable: nothing changed
    const next: Record<string, string> = {};
    for (const p of view.panes) {
      if (!p.agent) continue;
      next[p.pane_id] = p.status;
      const was = this.panes?.[p.pane_id];
      if (was === undefined || was === p.status) continue;
      const what = p.status === "blocked" ? "agent.waiting" : was === "working" && (p.status === "done" || p.status === "idle") ? "agent.finished" : "";
      if (what) this.push({ event: what, pane: p.pane_id, agent: p.agent, status: p.status, ...where(p) });
    }
    this.panes = next;
  }

  /** A grove's board: a worktree's PR changing state, review decision, or getting failing checks. */
  board(grove: string, u: BoardUpdate) {
    if (!("board" in u) || !u.board.remote) return; // PRs are read in the full read only
    const seen = new Set<string>();
    for (const r of u.board.rows) {
      if (!r.pr?.url || r.kind === "review") continue;
      const key = `${grove}\0${r.id}`;
      seen.add(key);
      const now = { state: r.pr.state, decision: r.pr.decision, failed: r.pr.checks.failed };
      const was = this.prs.get(key);
      this.prs.set(key, now);
      if (!was) continue;
      const changed: Record<string, unknown> = {};
      if (was.state !== now.state) changed.state = [was.state, now.state];
      if (was.decision !== now.decision) changed.decision = [was.decision, now.decision];
      if (was.failed === 0 && now.failed > 0) changed.checks = "failing";
      if (Object.keys(changed).length) this.push({ event: "pr.changed", grove, repo: r.repo, folder: r.folder, number: r.pr.number, url: r.pr.url, changed });
    }
  }
}
