// Client for the herdr TUI socket API: newline-delimited JSON over a Unix socket
// (a named pipe on Windows). Docs: https://herdr.dev/docs/socket-api/
import { createConnection } from "node:net";
import { homedir } from "node:os";
import { posix, win32 } from "node:path";

export type AgentStatus = "idle" | "working" | "blocked" | "done" | "unknown";

export interface PaneInfo {
  pane_id: string;
  terminal_id: string;
  workspace_id: string;
  tab_id: string;
  focused: boolean;
  cwd?: string;
  foreground_cwd?: string;
  label?: string;
  agent?: string;
  display_agent?: string;
  title?: string;
  terminal_title_stripped?: string;
  agent_status: AgentStatus;
  /** The agent's own session, reported by herdr's agent integrations. */
  agent_session?: AgentSessionInfo;
}

export interface AgentSessionInfo {
  source: string;
  agent: string;
  kind: "id" | "path";
  value: string;
}

export interface WorkspaceInfo {
  workspace_id: string;
  number: number;
  label: string;
  focused: boolean;
  agent_status: AgentStatus;
}

export interface TabInfo {
  tab_id: string;
  workspace_id: string;
  number: number;
  label: string;
  agent_status: AgentStatus;
}

export interface LayoutRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface PaneLayoutSnapshot {
  workspace_id: string;
  tab_id: string;
  area: LayoutRect;
  panes: { pane_id: string; focused: boolean; rect: LayoutRect }[];
}

export interface SessionSnapshot {
  version: string;
  protocol: number;
  focused_pane_id?: string;
  workspaces: WorkspaceInfo[];
  tabs: TabInfo[];
  panes: PaneInfo[];
  layouts: PaneLayoutSnapshot[];
  agents: Record<string, unknown>[];
}

export class HerdrError extends Error {
  constructor(
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

/**
 * Socket path, resolved the way herdr resolves it. The config folder is
 * XDG_CONFIG_HOME if set, else ~/.config, or %APPDATA% on Windows (checked
 * against `herdr status` from herdr 0.9.5 on Windows 11).
 */
export function resolveSocketPath(
  env: Record<string, string | undefined> = process.env,
  platform: string = process.platform,
): string {
  if (env.HERDR_SOCKET_PATH) return env.HERDR_SOCKET_PATH;
  const win = platform === "win32";
  const { join } = win ? win32 : posix;
  const config =
    env.XDG_CONFIG_HOME ||
    (win ? env.APPDATA || join(env.USERPROFILE || homedir(), "AppData", "Roaming") : join(env.HOME || homedir(), ".config"));
  if (env.HERDR_SESSION) return join(config, "herdr", "sessions", env.HERDR_SESSION, "herdr.sock");
  return join(config, "herdr", "herdr.sock");
}

const PIPE_PREFIX = /^\\\\[.?]\\pipe\\/i;

/**
 * What node:net connects to for a socket path. herdr on Windows listens on the
 * named pipe \\.\pipe\<socket path>; the herdr.sock file there only holds its
 * pid. The herdr CLI still takes the plain path (it refuses the pipe form).
 */
export function socketAddress(socketPath: string, platform: string = process.platform): string {
  if (platform !== "win32" || PIPE_PREFIX.test(socketPath)) return socketPath;
  return `\\\\.\\pipe\\${socketPath}`;
}

/** A line-based connection to herdr's socket API: one JSON message per line. */
export interface HerdrLink {
  write(line: string): void;
  /** Closes it from this side; the handler's close isn't called. */
  close(): void;
}

export interface LinkHandler {
  line(line: string): void;
  /** The other side ended it, or it failed. Called at most once, never synchronously. */
  close(reason: string): void;
}

/** Opens a connection to one herdr: its local socket, or a channel through a relay (relay.ts). */
export type Dial = (h: LinkHandler) => HerdrLink;

/** Connections to herdr's socket on this machine (the named pipe on Windows). */
export function socketDial(socketPath: string): Dial {
  return (h) => {
    const s = createConnection({ path: socketAddress(socketPath) });
    s.setEncoding("utf8");
    let buf = "";
    let done = false;
    let open = false;
    const queued: string[] = [];
    const end = (reason: string) => {
      if (done) return;
      done = true;
      s.destroy();
      h.close(reason);
    };
    s.once("connect", () => {
      open = true;
      for (const l of queued.splice(0)) s.write(l + "\n");
    });
    s.on("data", (chunk: string) => {
      buf += chunk;
      let nl: number;
      while (!done && (nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) h.line(line);
      }
    });
    s.once("error", (e) => end(e.message));
    s.once("close", () => end("closed"));
    return {
      write: (line) => {
        if (done) return;
        if (open) s.write(line + "\n");
        else queued.push(line);
      },
      close: () => {
        done = true;
        s.destroy();
      },
    };
  };
}

/**
 * Request/response client. herdr's socket answers one request per connection and
 * then closes it (checked against herdr 0.9.5), so each request opens its own.
 */
export class HerdrClient {
  private nextId = 1;
  /** The local socket's path, or "" when it talks through a relay. */
  readonly socketPath: string;
  readonly dial: Dial;

  constructor(
    target: string | Dial,
    private timeoutMs = 10_000,
  ) {
    this.socketPath = typeof target === "string" ? target : "";
    this.dial = typeof target === "string" ? socketDial(target) : target;
  }

  request<T = any>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    const id = `gm_${this.nextId++}`;
    return new Promise<T>((resolve, reject) => {
      let done = false;
      const end = (fn: () => void) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        link.close();
        fn();
      };
      const link = this.dial({
        line: (line) => {
          let msg: any;
          try {
            msg = JSON.parse(line);
          } catch {
            return;
          }
          if (msg.id !== id) return;
          if (msg.error) end(() => reject(new HerdrError(msg.error.code ?? "error", msg.error.message ?? "herdr error")));
          else end(() => resolve(msg.result));
        },
        close: (reason) => end(() => reject(new HerdrError("closed", reason === "closed" ? "herdr socket closed" : reason))),
      });
      const timer = setTimeout(() => end(() => reject(new HerdrError("timeout", `${method} timed out`))), this.timeoutMs);
      link.write(JSON.stringify({ id, method, params }));
    });
  }

  async snapshot(): Promise<SessionSnapshot> {
    const r = await this.request<{ snapshot: SessionSnapshot }>("session.snapshot");
    return r.snapshot;
  }

  sendText(paneId: string, text: string) {
    return this.request("pane.send_text", { pane_id: paneId, text });
  }

  sendKeys(paneId: string, keys: string[]) {
    return this.request("pane.send_keys", { pane_id: paneId, keys });
  }

  createWorkspace(label: string, cwd?: string) {
    const params: Record<string, unknown> = { label };
    if (cwd) params.cwd = cwd;
    return this.request("workspace.create", params);
  }

  renameWorkspace(workspaceId: string, label: string) {
    return this.request("workspace.rename", { workspace_id: workspaceId, label });
  }

  closeWorkspace(workspaceId: string) {
    return this.request("workspace.close", { workspace_id: workspaceId });
  }

  /** Plain text of the pane's screen (source "visible") or recent scrollback. */
  async readPane(paneId: string, source: "visible" | "recent" = "visible", lines?: number): Promise<string> {
    const params: Record<string, unknown> = { pane_id: paneId, source, format: "text", strip_ansi: true };
    if (lines) params.lines = lines;
    const r = await this.request("pane.read", params);
    return r?.read?.text ?? "";
  }

  close() {}
}

/**
 * A long-lived events.subscribe connection. Calls onEvent for every pushed
 * line and onClose when the server ends it (including `events_lost`).
 * Events are only used as "something changed" signals; state always comes
 * from a fresh session.snapshot, as herdr's docs recommend.
 */
export function subscribe(
  target: string | Dial,
  subscriptions: Record<string, unknown>[],
  onEvent: (msg: any) => void,
  onClose: (reason: string) => void,
): () => void {
  const dial = typeof target === "string" ? socketDial(target) : target;
  let closed = false;
  const end = (reason: string) => {
    if (closed) return;
    closed = true;
    link.close();
    onClose(reason);
  };
  const link = dial({
    line: (line) => {
      if (closed) return;
      let msg: any;
      try {
        msg = JSON.parse(line);
      } catch {
        return;
      }
      if (msg.error) return end(msg.error.code ?? "error");
      if (msg.id === "gm_sub" && msg.result?.type === "subscription_started") return;
      onEvent(msg);
    },
    close: (reason) => end(reason),
  });
  link.write(JSON.stringify({ id: "gm_sub", method: "events.subscribe", params: { subscriptions } }));
  return () => end("unsubscribed");
}

/** Lifecycle events with no per-pane filter. */
export const LIFECYCLE_EVENTS = [
  "workspace.created",
  "workspace.updated",
  "workspace.renamed",
  "workspace.closed",
  "tab.created",
  "tab.closed",
  "tab.renamed",
  "pane.created",
  "pane.closed",
  "pane.updated",
  "pane.exited",
  "pane.agent_detected",
].map((type) => ({ type }));
