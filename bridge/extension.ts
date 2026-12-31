// Optional parts of a bridge. The core (server.ts) serves the Grove host API: herdr panes,
// chat, groves, plugins, uploads. Anything only some clients need (push notifications and
// pairing for phones: bridge/mobile/) plugs in as an extension, so a bridge started without
// it carries none of its code, keys or background reads.
import type { Groves } from "./groves";
import type { Herdrs } from "./herdrs";
import type { Fetch, RunGh } from "./grove-actions";
import type { Channel } from "./update";

/** What a bridge lends its extensions. */
export interface BridgeHost {
  /** What clients call this bridge (`bridge.name`). */
  name?: string;
  groves: Groves;
  herdrs: Herdrs;
  env: Record<string, string | undefined>;
  /** No Tailscale check: every connection is "local", and may change anything. */
  allowLocal: boolean;
  /** The bridge's own check of a request (the Tailscale login, or "local"), for an extension that listens on a port of its own. */
  authorize(req: Request): { ok: true; user: string } | { ok: false; status: number };
  /** The update channel this bridge follows (stable or edge). */
  channel: Channel;
  /** Where phone uploads are saved (default ~/.cache/grove-mobile/uploads). */
  uploadDir: string;
  runGh?: RunGh;
  http?: Fetch;
  log: (line: string) => void;
}

/** One WebSocket connection, as an extension sees it. */
export interface Conn {
  /** The Tailscale login it came in as ("local" in local mode). */
  readonly user: string;
  /** The address it came in on, as a page would name it ("https://box.example.ts.net"; "" when unknown). */
  readonly origin: string;
  send(msg: unknown): void;
  /** Pings the other side and drops the connection when nothing comes back within `withinMs`. */
  checkAlive?(withinMs: number): void;
  /** Per-connection state an extension keeps, by its own key. */
  readonly data: Record<string, unknown>;
}

/** A message handler: `m` is the parsed message, as the client sent it. */
export type Handler = (conn: Conn, m: any) => void | Promise<void>;

/** An authenticated, Origin-checked HTTP request handed to an extension route. */
export interface HttpContext {
  url: URL;
  /** The Tailscale login it came in as ("local" in local mode). */
  user: string;
  /** CORS headers for a trusted origin (empty otherwise). */
  cors: Record<string, string>;
  /** The address it came in on, as a page would name it ("https://box.example.ts.net"). */
  origin: string;
  /** A guest route only: true when the login is on the tailnet but not one of GM_ALLOW_USERS. */
  guest?: boolean;
}

/** An HTTP route handler; returning null falls through to the rest of the server. */
export type HttpHandler = (req: Request, ctx: HttpContext) => Response | null | Promise<Response | null>;

export interface BridgeExtension {
  /** Its name, listed in the `bridge` message's `extensions`, so a client knows what it may ask. */
  name: string;
  /** The message types it handles, by `t`. A type the core handles can't be taken over. */
  messages: Record<string, Handler>;
  /** HTTP paths it handles, by pathname (e.g. "/app-release"). Core paths can't be taken over. */
  http?: Record<string, HttpHandler>;
  /**
   * HTTP path prefixes it handles (e.g. "/secret/"): any pathname that starts with one, after the exact
   * `http` paths. The login and Origin checks apply as for `http`. Core paths can't be taken over.
   */
  httpPrefix?: Record<string, HttpHandler>;
  /**
   * HTTP paths served with no login at all, ahead of every check (a webhook from GitHub, which has no
   * tailnet login). The handler is the only guard: it must verify a signature itself and answer anything
   * else with an error. Exact paths; core paths can't be taken over.
   */
  publicHttp?: Record<string, HttpHandler>;
  /**
   * HTTP paths it serves to any tailnet login, also one GM_ALLOW_USERS leaves out (still never
   * without a login, and still Origin-checked). The extension decides who gets what, by a token
   * of its own: a watch link. Core paths can't be taken over.
   */
  guestHttp?: Record<string, HttpHandler>;
  /** Called once herdr is reachable (the bridge's `ready`). */
  start?(): void | Promise<void>;
  stop?(): void;
  /** A connection closed: drop what it held. */
  close?(conn: Conn): void;
}

/** Makes an extension for one bridge. */
export type ExtensionFactory = (host: BridgeHost) => BridgeExtension;
