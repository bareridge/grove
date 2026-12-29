// Keeps a current view of the herdr session: snapshot on start, then
// re-snapshot whenever an event says something changed (and on a slow poll,
// as a backstop for missed events).
import { HerdrClient, LIFECYCLE_EVENTS, subscribe, type AgentSessionInfo, type AgentStatus, type SessionSnapshot } from "./herdr";
import { correctAgyStatus } from "./chat/agyscreen";

export interface PaneView {
  pane_id: string;
  workspace_id: string;
  tab_id: string;
  workspace: string;
  tab: string;
  name: string;
  agent?: string;
  status: AgentStatus;
  title?: string;
  cwd?: string;
  cols?: number;
  rows?: number;
  /** herdr's agent id, like "claude" or "agy" (agent above is the display name). */
  agent_id?: string;
  /** The agent's own session (Claude session id, AGY conversation id). */
  session?: AgentSessionInfo;
  /** True when the phone can show this pane as a chat. */
  chat?: boolean;
  /** The herdr it is in: "" for the bridge's own, else the grove whose own herdr it is (herdrs.ts). */
  herdr?: string;
  /** The grove it belongs to, when the bridge serves more than one and that is known. */
  grove?: string;
}

export interface SessionView {
  connected: boolean;
  error?: string;
  version?: string;
  panes: PaneView[];
  /** Every herdr the bridge reads, when it reads more than its own (herdrs.ts). */
  herdrs?: HerdrStatus[];
}

export interface HerdrStatus {
  /** "" for the bridge's own herdr, else the grove whose own herdr it is. */
  id: string;
  /** The grove its panes belong to ("" when several groves share it). */
  grove: string;
  connected: boolean;
  error?: string;
  version?: string;
}

/** Agents the chat view can read transcripts for. */
export const CHAT_AGENTS = new Set(["claude", "agy", "opencode"]);
const chatAgent = (agent?: string) => (agent ? CHAT_AGENTS.has(agent.toLowerCase()) : false);

const STATUS_ORDER: Record<AgentStatus, number> = { blocked: 0, done: 1, working: 2, idle: 3, unknown: 4 };

/** grove's label for a helper's tab (grove helper: helper-<leader folder>.<name>). */
export const HELPER_TAB = /^helper-.+\.[A-Za-z0-9][A-Za-z0-9-]*$/;

export function toView(snap: SessionSnapshot): SessionView {
  return splitView(snap).view;
}

/**
 * The view phones are sent, and apart from it the agents of the helpers left out of it: a
 * client reaches one by the pane its task's row names (`chat`, `watch`), never from the session.
 */
export function splitView(snap: SessionSnapshot): { view: SessionView; hidden: PaneView[] } {
  const ws = new Map(snap.workspaces.map((w) => [w.workspace_id, w]));
  const tabs = new Map(snap.tabs.map((t) => [t.tab_id, t]));
  const rects = new Map<string, { width: number; height: number }>();
  for (const l of snap.layouts ?? []) for (const p of l.panes) rects.set(p.pane_id, p.rect);
  // A helper works for its task's agent, not for the user: no chat or notification of its own.
  // One waiting at a prompt stays, since only the user can answer that.
  const listed = (p: SessionSnapshot["panes"][number]) => p.agent_status === "blocked" || !HELPER_TAB.test(tabs.get(p.tab_id)?.label ?? "");
  const paneView = (p: SessionSnapshot["panes"][number]): PaneView => {
    const agent = p.display_agent || p.agent;
    const rect = rects.get(p.pane_id);
    return {
      pane_id: p.pane_id,
      workspace_id: p.workspace_id,
      tab_id: p.tab_id,
      workspace: ws.get(p.workspace_id)?.label ?? p.workspace_id,
      tab: tabs.get(p.tab_id)?.label ?? p.tab_id,
      name: p.label || agent || p.terminal_title_stripped || p.pane_id,
      agent,
      status: p.agent_status ?? "unknown",
      title: p.terminal_title_stripped || p.title,
      cwd: p.foreground_cwd || p.cwd,
      cols: rect?.width,
      rows: rect?.height,
      session: p.agent_session,
      agent_id: p.agent,
      chat: chatAgent(p.agent),
    };
  };
  const panes = snap.panes.filter(listed).map(paneView);
  panes.sort(byUrgency);
  const hidden = snap.panes.filter((p) => p.agent && !listed(p)).map(paneView);
  return { view: { connected: true, version: snap.version, panes }, hidden };
}

/** Agents first, the most urgent first, then by workspace. */
export const byUrgency = (a: PaneView, b: PaneView) =>
  Number(!a.agent) - Number(!b.agent) ||
  STATUS_ORDER[a.status] - STATUS_ORDER[b.status] ||
  a.workspace.localeCompare(b.workspace) ||
  a.pane_id.localeCompare(b.pane_id);

export class SessionState {
  view: SessionView = { connected: false, panes: [] };
  /** The helpers' agents the view leaves out (splitView). */
  hidden: PaneView[] = [];
  private hiddenJson = "[]";
  private listeners = new Set<(v: SessionView) => void>();
  private refreshTimer: ReturnType<typeof setTimeout> | null = null;
  private refreshing = false;
  private again = false;
  private stopLifecycle: (() => void) | null = null;
  private stopStatus: (() => void) | null = null;
  private statusPaneKey = "";
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private stopped = false;
  /** Run over a fresh view before it is published (herdrs.ts). */
  prepare?: (view: SessionView) => Promise<void>;

  constructor(
    private client: HerdrClient,
    private pollMs = 5000,
  ) {}

  onChange(fn: (v: SessionView) => void) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  start() {
    this.stopped = false;
    this.watchLifecycle();
    this.pollTimer = setInterval(() => this.refresh(), this.pollMs);
    return this.refresh();
  }

  stop() {
    this.stopped = true;
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.stopLifecycle?.();
    this.stopStatus?.();
  }

  /** Debounced refresh, so a burst of events costs one snapshot. */
  schedule() {
    if (this.refreshTimer) return;
    this.refreshTimer = setTimeout(() => {
      this.refreshTimer = null;
      this.refresh();
    }, 120);
  }

  async refresh() {
    if (this.refreshing) {
      this.again = true;
      return;
    }
    this.refreshing = true;
    try {
      const snap = await this.client.snapshot();
      await correctAgyStatus(snap.panes, (id) => this.client.readPane(id));
      const { view, hidden } = splitView(snap);
      try {
        await this.prepare?.(hidden.length ? { ...view, panes: [...view.panes, ...hidden] } : view);
      } catch {}
      this.publish(view, hidden);
      this.watchStatuses();
    } catch (e: any) {
      this.publish({ connected: false, error: e?.message ?? String(e), panes: this.view.panes });
    } finally {
      this.refreshing = false;
      if (this.again) {
        this.again = false;
        this.schedule();
      }
    }
  }

  private publish(v: SessionView, hidden = this.hidden) {
    const json = JSON.stringify(hidden);
    const changed = JSON.stringify(v) !== JSON.stringify(this.view) || json !== this.hiddenJson;
    this.view = v;
    this.hidden = hidden;
    this.hiddenJson = json;
    if (changed) for (const fn of this.listeners) fn(v);
  }

  private watchLifecycle() {
    if (this.stopped) return;
    this.stopLifecycle = subscribe(
      this.client.dial,
      LIFECYCLE_EVENTS,
      () => this.schedule(),
      () => {
        if (!this.stopped) setTimeout(() => this.watchLifecycle(), 2000);
      },
    );
  }

  /** agent_status_changed needs a pane id, so resubscribe when the pane set changes. */
  private watchStatuses() {
    const ids = [...this.view.panes, ...this.hidden].map((p) => p.pane_id).sort();
    const key = ids.join(",");
    if (key === this.statusPaneKey || this.stopped) return;
    this.statusPaneKey = key;
    this.stopStatus?.();
    this.stopStatus = null;
    if (!ids.length) return;
    this.stopStatus = subscribe(
      this.client.dial,
      ids.map((pane_id) => ({ type: "pane.agent_status_changed", pane_id })),
      () => this.schedule(),
      (reason) => {
        if (reason === "unsubscribed" || this.stopped) return;
        // A pane vanished or events were lost: refresh, then resubscribe.
        this.statusPaneKey = "";
        this.schedule();
      },
    );
  }
}
