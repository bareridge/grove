// Grove Bridge: one WebSocket (Bridge Protocol v1, docs/bridge-protocol.md) that carries a
// machine's groves, its herdr session state, live pane frames and typed input, plus a few
// HTTP endpoints. Optional parts (bridge/mobile/) plug in as extensions; bridge/main.ts
// is the daemon's entry point.
import { trackTask } from "./remote-task";
import { isAbsolute, join, normalize } from "node:path";
import type { ServerWebSocket } from "bun";
import { resolveSocketPath } from "./herdr";
import { Herdrs } from "./herdrs";
import type { PaneView } from "./state";
import { accountFolders } from "./chat/accounts";
import { agyAdapter } from "./chat/agy";
import { claudeAdapter } from "./chat/claude";
import { openCodeAdapter } from "./chat/opencode";
import { ChatFeed } from "./chat/feed";
import { keysToChoose, parseScreenPrompt, type ScreenPrompt } from "./chat/prompt";
import type { ChatAdapter } from "./chat/types";
import { clampDim, observe } from "./stream";
import { listCommands } from "./chat/commands";
import { parseAgyStatus } from "./chat/agystatus";
import type { RunGrove } from "./grove";
import type { RunPlugin } from "./plugins";
import { jiraFromEnv, type Fetch, type JiraAuth, type RunGh } from "./grove-actions";
import { Groves, grovesFromEnv, type GroveInfo, type GroveSpec } from "./groves";
import { CHANNEL_BRANCH, checkForUpdate, type Channel } from "./update";
import { readLive, statusDir } from "./status";
import { Usage } from "./usage";
import { basename } from "node:path";
import { hostname } from "node:os";
import { corsHeaders, originAllowed, trustedOriginsFromEnv } from "./origins";
import { OnceKeys } from "./once";
import { MAX_UPLOAD, pruneUploads, saveUpload, uploadDir } from "./uploads";
import { ATTACH_DIR, attachmentPath, prepareLocal, saveAttachment, writeLocal, writeWsl, writeWslFile } from "./attachments";
import { BigError, BigUploads, bigName, limitsFromEnv, moveNoClobber, placeInUploads, type BigLimits, type Placed, type Target } from "./bigupload";
import type { BridgeExtension, Conn, ExtensionFactory } from "./extension";

export interface BridgeConfig {
  host: string;
  port: number;
  socketPath: string;
  herdrBin: string;
  /** A web app to serve at / (GM_WEB_ROOT); none, and the bridge serves the API only. */
  webRoot?: string;
  /** Tailscale logins allowed in; empty means any tailnet user tailscale serve forwards. */
  allowUsers: string[];
  /** Skip the Tailscale identity check (local development only). */
  allowLocal: boolean;
  /** Where to look for agent transcripts (HOME, CLAUDE_CONFIG_DIR, ANTIGRAVITY_CLI_ROOT). */
  env?: Record<string, string | undefined>;
  /** Where phone uploads are saved (default ~/.cache/grove-mobile/uploads). */
  uploadDir?: string;
  /** Limits of big uploads; unset, from GM_BIG_UPLOAD_MAX, GM_BIG_UPLOAD_TOTAL and GM_BIG_UPLOAD_RESERVE. */
  bigUploads?: BigLimits;
  /** The groves this bridge serves (GM_GROVES; unset, the one local `grove`, or GM_GROVE). */
  groves?: GroveSpec[];
  /** Why GM_GROVES was ignored, if it was. */
  grovesError?: string;
  /** The build the phones are running, shown in Settings and compared after an update. */
  version?: string;
  /** The update channel it follows (GM_UPDATE_CHANNEL, or its checkout's branch): stable (main) or edge. */
  channel?: Channel;
  /** Origins besides its own whose pages may use this bridge (GM_TRUSTED_ORIGINS): other bridges' apps. */
  trustedOrigins?: string[];
  /** Entries of GM_TRUSTED_ORIGINS that aren't origins, to log. */
  badOrigins?: string[];
  /** What clients call this bridge (GM_NAME); default the machine's name. */
  name?: string;
  /** Tests give their own way to run grove (the one grove, or each by its spec), gh, and Jira. */
  runGrove?: RunGrove;
  runGroveFor?: (spec: GroveSpec) => RunGrove;
  /** Tests give their own way to run each grove's plugins (default execFile, inside WSL for a WSL grove). */
  runPluginFor?: (spec: GroveSpec) => RunPlugin;
  /** How often a plugin's status is read while a phone watches (default 15 s). */
  pluginMs?: number;
  /** Tests give their own relay command for a grove with its own herdr (default wsl-relay.py through wsl.exe). */
  relayFor?: (spec: GroveSpec) => string[];
  runGh?: RunGh;
  jira?: JiraAuth | null;
  http?: Fetch;
  /** Serve webRoot? Default yes when there is one; GM_SERVE_WEB=0 makes the bridge the API only. */
  serveWeb?: boolean;
  /** Optional parts, like bridge/mobile/'s notifications (bridge/main.ts adds those). */
  extensions?: ExtensionFactory[];
}

export const ADAPTERS: ChatAdapter[] = [claudeAdapter, agyAdapter, openCodeAdapter];

const adapterFor = (p: PaneView) => ADAPTERS.find((a) => p.agent_id && a.agents.includes(p.agent_id.toLowerCase()));

/** Changes when the chat should be reopened: another agent, session or folder. */
const chatKey = (p: PaneView) => [p.agent_id, p.session?.kind, p.session?.value, p.cwd].join("|");

/** How often a blocked pane's screen is re-read for its dialog. */
/** Deletes a draft of up to 12 lines in the agent's input box. */
export const CLEAR_INPUT = Array.from({ length: 12 }, () => ["ctrl+u", "backspace"]).flat();
const PROMPT_POLL_MS = 600;
const STATUS_POLL_MS = 4000;
const AGY_POLL_MS = 3000;
/** How often to look again for a transcript that isn't there yet. */
const LOCATE_RETRY_MS = 3000;

export function configFromEnv(env = process.env): BridgeConfig {
  const groves = grovesFromEnv(env);
  const trusted = trustedOriginsFromEnv(env);
  return {
    host: env.GM_HOST || "127.0.0.1",
    port: Number(env.GM_PORT || 7341),
    socketPath: resolveSocketPath(env),
    herdrBin: env.HERDR_BIN || "herdr",
    webRoot: env.GM_WEB_ROOT || undefined,
    allowUsers: (env.GM_ALLOW_USERS || "")
      .split(",")
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean),
    allowLocal: env.GM_ALLOW_LOCAL === "1",
    env,
    groves: groves.specs,
    grovesError: groves.error || undefined,
    serveWeb: env.GM_SERVE_WEB !== "0",
    trustedOrigins: trusted.origins,
    badOrigins: trusted.bad,
    name: (env.GM_NAME || "").trim().slice(0, 40) || undefined,
  };
}

/**
 * The version of what this bridge sends and accepts over /ws and /info, for clients that
 * talk to several bridges. 1: the `bridge` message and /info, `bridge.get`, the Origin
 * check with GM_TRUSTED_ORIGINS, and every grove row, ask and answer keyed by grove.
 * A bridge that sends no `bridge` message is older than 1. Raised only when a client
 * would need to know; additive changes keep it.
 */
export const PROTOCOL = 1;

/** Who a bridge is and how it is: the `bridge` message and GET /info. */
export interface BridgeInfo {
  protocol: number;
  /** What clients call it: GM_NAME, else the machine's name. */
  name: string;
  /** The machine's own name. */
  machine: string;
  /** The grove-bridge build it runs (a commit), or "dev". */
  version: string;
  /** The update channel it follows: "stable" (main) or "edge" (the edge branch). */
  channel: Channel;
  /** Its herdr: whether it is reachable now, herdr's version, and why not. */
  herdr: { connected: boolean; version: string; error: string };
  /** Every grove it serves, as `grove` updates list them. */
  groves: GroveInfo[];
  /** The optional parts it runs (like "mobile"): a client asks for an extension's messages only if it is listed. */
  extensions: string[];
  /** Present when it takes big uploads (POST /upload/big): the largest file and the largest chunk, in bytes. */
  bigUploads?: { max: number; chunk: number };
}

const KEY = /^((ctrl|alt|shift)\+)*([a-z0-9]|enter|esc|tab|up|down|left|right|backspace|delete|pageup|pagedown|home|end|space|f[0-9]{1,2})$/;
export function validKey(k: unknown): k is string {
  return typeof k === "string" && KEY.test(k);
}

const MAX_TEXT = 64 * 1024;
/** Messages shorter than this go uncompressed. */
const COMPRESS_FROM = 1024;

interface ChatState {
  pane: string;
  key: string;
  feed: ChatFeed | null;
  timers: ReturnType<typeof setInterval>[];
  prompt: string;
  closed: boolean;
  /** The last status line data sent, as JSON, so only changes go out. */
  status?: string;
}

type WsData = { user: string; origin: string; stopWatch: (() => void) | null; watching: string | null; chat: ChatState | null; groveStop: (() => void) | null; tasks?: Set<() => void>; typing?: Promise<void>; heard?: number; conn?: Conn; ext?: Record<string, unknown> };

/** Messages that type into a pane. One connection's are run one after another, in the order they came. */
const TYPING = new Set(["send", "keys", "choose"]);

export function authorize(req: Request, cfg: BridgeConfig): { ok: true; user: string } | { ok: false; status: number; login?: string } {
  if (cfg.allowLocal) return { ok: true, user: "local" };
  // tailscale serve sets these on requests from tailnet users. The bridge only
  // listens on loopback, so they can't come from the network directly.
  const login = req.headers.get("tailscale-user-login")?.toLowerCase();
  if (!login) return { ok: false, status: 401 };
  if (cfg.allowUsers.length && !cfg.allowUsers.includes(login)) return { ok: false, status: 403, login };
  return { ok: true, user: login };
}

/** The address a request came in on, as a page names it: https through tailscale serve, http on loopback. */
export function requestOrigin(req: Request): string {
  const host = (req.headers.get("host") || "").toLowerCase();
  if (!host) return "";
  return `${req.headers.has("tailscale-user-login") ? "https" : "http"}://${host}`;
}

const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".webmanifest": "application/manifest+json",
  ".json": "application/json",
};

export function startBridge(cfg: BridgeConfig) {
  const sockets = new Set<ServerWebSocket<WsData>>();
  // `send` keys already typed, for every connection: a resend after a reconnect is one too.
  const once = new OnceKeys();
  let version = cfg.version ?? "dev";
  const specs = cfg.groves?.length ? cfg.groves : grovesFromEnv(cfg.env ?? {}).specs;
  // The bridge's own herdr, and the own herdr of each grove that has one (WSL's).
  const herdrs: Herdrs = new Herdrs({ socketPath: cfg.socketPath, specs, env: cfg.env ?? process.env, relayFor: cfg.relayFor, accounts: (h) => accountFolders(groves, h) });
  const groves = new Groves(specs, {
    herdrError: (id) => herdrs.errorOf(id),
    run: cfg.runGroveFor ?? (cfg.runGrove ? () => cfg.runGrove! : undefined),
    gh: cfg.runGh,
    runPlugin: cfg.runPluginFor,
    pluginMs: cfg.pluginMs,
    jira: cfg.jira === undefined ? jiraFromEnv(cfg.env ?? process.env) : cfg.jira,
    http: cfg.http,
  });

  // Compressed when the client offered permessage-deflate; small messages aren't worth it.
  const sendText = (ws: ServerWebSocket<WsData>, text: string) => ws.send(text, text.length >= COMPRESS_FROM);
  const send = (ws: ServerWebSocket<WsData>, obj: unknown) => sendText(ws, JSON.stringify(obj));
  /** A ping now; no pong or message within `withinMs` means the connection is gone. */
  const checkAlive = (ws: ServerWebSocket<WsData>, withinMs: number) => {
    const asked = Date.now();
    ws.ping();
    const timer = setTimeout(() => {
      if ((ws.data.heard ?? 0) < asked && sockets.has(ws)) ws.terminate();
    }, withinMs);
    timer.unref?.();
  };
  const trusted = cfg.trustedOrigins ?? [];
  const name = cfg.name || hostname();
  const info = (): BridgeInfo => ({
    protocol: PROTOCOL,
    name,
    machine: hostname(),
    version,
    channel: cfg.channel ?? "stable",
    herdr: { connected: herdrs.own.state.view.connected, version: herdrs.own.state.view.version ?? "", error: herdrs.own.state.view.error ?? "" },
    groves: groves.info(),
    extensions: extensions.map((x) => x.name),
    ...(big.enabled ? { bigUploads: { max: big.limits.max, chunk: big.limits.chunk } } : {}),
  });

  const env = cfg.env ?? process.env;
  const uploads = cfg.uploadDir ?? uploadDir(env);
  void pruneUploads(uploads);

  /** The worktree a big upload is for, as files.upload finds it: by pane or by row. */
  const bigWorktree = async (t: Target) => {
    if (t.pane !== undefined) {
      const found = herdrs.pane(t.pane)?.pane;
      if (!found) throw new BigError(400, "no such pane");
    }
    const wt = await groves.worktree(t.pane !== undefined ? { workspace: herdrs.pane(t.pane)!.pane.workspace_id } : t);
    if (typeof wt === "string") throw new BigError(400, wt);
    return wt;
  };
  const big = new BigUploads(uploads, cfg.bigUploads ?? limitsFromEnv(cfg.env ?? process.env), {
    check: async (t) => {
      if (t) await bigWorktree(t);
    },
    place: async ({ name, size, target, src }): Promise<Placed> => {
      if (!target) return placeInUploads(uploads, name, size, src);
      const wt = await bigWorktree(target);
      const saved = bigName(name);
      const wsl = wt.spec.wsl !== null;
      try {
        if (wsl) await writeWslFile(wt.spec.wsl!)(wt.path, saved, src);
        else await moveNoClobber(src, join(await prepareLocal(wt.path), saved));
      } catch (e: any) {
        throw new BigError(400, e?.message ?? "That file couldn't be saved.");
      }
      return { path: attachmentPath(wt.path, saved, wsl), relative: `${ATTACH_DIR}/${saved}`, name: saved, bytes: size, image: /\.(png|jpe?g|gif|webp|bmp)$/i.test(name), grove: wt.spec.id, repo: wt.repo, folder: wt.folder };
    },
  });
  if (big.enabled) {
    void big.prune().catch(() => {});
    big.startTimer();
  }
  const usage = new Usage({ env, accounts: () => accountFolders(groves, herdrs.own) });
  const extensions: BridgeExtension[] = (cfg.extensions ?? []).map((make) =>
    make({ name, groves, herdrs, env, allowLocal: cfg.allowLocal, authorize: (req) => authorize(req, cfg), channel: cfg.channel ?? "stable", uploadDir: uploads, runGh: cfg.runGh, http: cfg.http, log: (l) => console.log(l) }),
  );
  /** Each message type an extension handles, to its handler. The core's own types come first. */
  const extHandlers = new Map(extensions.flatMap((x) => Object.entries(x.messages)));
  /** Each HTTP path an extension handles, to its handler. The core's own paths come first. */
  const extHttp = new Map(extensions.flatMap((x) => Object.entries(x.http ?? {})));
  /** Each HTTP path prefix an extension serves (a page at /secret/<id>), to its handler. */
  const extPrefix = extensions.flatMap((x) => Object.entries(x.httpPrefix ?? {}));
  /** Each HTTP path an extension serves to any tailnet login (a watch link's viewer), to its handler. */
  const extGuest = new Map(extensions.flatMap((x) => Object.entries(x.guestHttp ?? {})));
  /** Each HTTP path an extension serves with no login (a signed webhook), to its handler. */
  const extPublic = new Map(extensions.flatMap((x) => Object.entries(x.publicHttp ?? {})));
  const CORE_PATHS = new Set(["/ws", "/upload", "/healthz", "/info"]);
  const connOf = (ws: ServerWebSocket<WsData>): Conn =>
    (ws.data.conn ??= { user: ws.data.user, origin: ws.data.origin, send: (msg) => send(ws, msg), checkAlive: (ms) => checkAlive(ws, ms), data: (ws.data.ext ??= {}) });

  let lastSession = "";
  herdrs.onChange((view) => {
    groves.republish(); // a grove's own herdr came or went: its herdrError changed
    const msg = JSON.stringify({ t: "session", view });
    // Only a helper's pane, which the view leaves out, may have changed: its open chats still follow.
    const same = msg === lastSession;
    lastSession = msg;
    for (const ws of sockets) {
      if (!same) sendText(ws, msg);
      const c = ws.data.chat;
      if (!c) continue;
      const p = herdrs.pane(c.pane)?.pane;
      if (!p) {
        closeChat(ws);
        send(ws, { t: "chat.unavailable", pane: c.pane, reason: "The pane closed." });
      } else if (chatKey(p) !== c.key) openChat(ws, c.pane); // new session, like after /clear
    }
  });

  function closeChat(ws: ServerWebSocket<WsData>) {
    const c = ws.data.chat;
    if (!c) return;
    c.closed = true;
    c.feed?.stop();
    for (const t of c.timers) clearInterval(t);
    ws.data.chat = null;
  }

  async function pollPrompt(ws: ServerWebSocket<WsData>, c: ChatState) {
    const found = herdrs.pane(c.pane);
    const p = found?.pane;
    let prompt: ScreenPrompt | null = null;
    if (found && p?.status === "blocked") {
      try {
        prompt = parseScreenPrompt(await found.host.client.readPane(found.id, "visible"));
      } catch {}
    }
    if (c.closed) return;
    const json = JSON.stringify(prompt);
    if (json === c.prompt) return;
    c.prompt = json;
    // A blocked pane with no list we can read still gets a card, with the screen's last lines.
    if (!prompt && p?.status === "blocked") {
      let screen = "";
      try {
        screen = (await found!.host.client.readPane(found!.id, "visible")).split("\n").filter((l) => l.trim()).slice(-12).join("\n");
      } catch {}
      if (c.closed) return;
      return send(ws, { t: "prompt", pane: c.pane, prompt: { context: screen, options: [], selected: 0 } });
    }
    send(ws, { t: "prompt", pane: c.pane, prompt });
  }

  async function openChat(ws: ServerWebSocket<WsData>, pane: string) {
    closeChat(ws);
    const found = herdrs.pane(pane);
    if (!found) return send(ws, { t: "chat.unavailable", pane, reason: "No such pane." });
    const { pane: p, host, id: hostPane } = found;
    const adapter = adapterFor(p);
    if (!adapter) return send(ws, { t: "chat.unavailable", pane, reason: "Chat view isn't available for this agent yet." });
    const c: ChatState = { pane, key: chatKey(p), feed: null, timers: [], prompt: "", closed: false };
    ws.data.chat = c;
    c.timers.push(setInterval(() => pollPrompt(ws, c), PROMPT_POLL_MS));
    pollPrompt(ws, c);
    if (p.agent_id?.toLowerCase() === "agy") {
      let last = "";
      const pollAgy = async () => {
        let st = null;
        try {
          st = parseAgyStatus(await host.client.readPane(hostPane, "visible"));
        } catch {}
        const json = JSON.stringify(st);
        if (c.closed || !st || json === last) return;
        last = json;
        send(ws, { t: "agy", pane, status: st });
      };
      c.timers.push(setInterval(pollAgy, AGY_POLL_MS));
      void pollAgy();
    }

    const tryLocate = async () => {
      // Its herdr's agents keep their transcripts in that herdr's home (WSL's, for a WSL pane).
      const env = host.transcriptEnv();
      if (!env) return false;
      const loc = await adapter.locate({
        sessionId: p.session?.kind === "id" ? p.session.value : undefined,
        sessionPath: p.session?.kind === "path" ? p.session.value : undefined,
        cwd: p.cwd,
        env,
        accounts: await accountFolders(groves, host),
      });
      if (c.closed || c.feed) return true;
      if (!loc) return false;
      c.feed = new ChatFeed(adapter, loc);
      if (adapter === claudeAdapter) {
        // Claude Code's status line (see scripts/statusline.ts) is where plan limits come from.
        const sid = basename(loc.path, ".jsonl");
        const pollStatus = async () => {
          const st = await readLive(statusDir(env), sid);
          const json = JSON.stringify(st);
          if (c.closed || json === c.status) return;
          c.status = json;
          send(ws, { t: "status", pane, status: st });
        };
        c.timers.push(setInterval(pollStatus, STATUS_POLL_MS));
        void pollStatus();
      }
      c.feed.start(
        (u) => !c.closed && send(ws, { t: "chat", pane, reset: u.reset, items: u.items, removed: u.removed, meta: u.meta, guessed: loc.guessed }),
        () => {},
      );
      return true;
    };
    if (await tryLocate()) return;
    send(ws, {
      t: "chat.unavailable",
      pane,
      waiting: true,
      reason: p.session ? "Waiting for the conversation to start." : "No session reported for this pane yet. Send a message, or use the terminal view.",
    });
    const retry = setInterval(async () => {
      if (await tryLocate()) clearInterval(retry);
    }, LOCATE_RETRY_MS);
    c.timers.push(retry);
  }

  async function handle(ws: ServerWebSocket<WsData>, raw: string) {
    let m: any;
    try {
      m = JSON.parse(raw);
    } catch {
      return send(ws, { t: "error", message: "bad json" });
    }
    if (!TYPING.has(m.t)) return dispatch(ws, m);
    // herdr takes each request on a socket of its own, so two sent at once can land either way
    // round. A phone typing key by key sends a message per key: each waits for the one before,
    // so "ls" never reaches the pane as "sl". Other messages (a slow grove action) don't wait.
    const before = ws.data.typing ?? Promise.resolve();
    let done!: () => void;
    ws.data.typing = new Promise<void>((r) => (done = r));
    await before;
    try {
      await dispatch(ws, m);
    } finally {
      done();
    }
  }

  async function dispatch(ws: ServerWebSocket<WsData>, m: any) {
    const pane = typeof m.pane === "string" ? m.pane : "";
    // The pane as the app knows it (keyed by its herdr), its herdr, and that herdr's own id for it.
    const found = herdrs.pane(pane);
    const known = found?.pane;
    const target = found?.id ?? "";
    const client = found?.host.client;
    try {
      switch (m.t) {
        case "watch": {
          ws.data.stopWatch?.();
          if (!known) return send(ws, { t: "closed", pane, reason: "no such pane" });
          ws.data.watching = pane;
          const cols = clampDim(m.cols ?? known.cols, 80, 400);
          const rows = clampDim(m.rows ?? known.rows, 24, 200);
          ws.data.stopWatch = observe({
            herdrBin: cfg.herdrBin,
            socketPath: cfg.socketPath,
            relay: found!.host.relay,
            paneId: target,
            cols,
            rows,
            onFrame: (f) => send(ws, { t: "frame", pane, full: f.full, width: f.width, height: f.height, bytes: f.bytes }),
            onClose: (reason) => {
              if (ws.data.watching === pane) send(ws, { t: "closed", pane, reason });
            },
          });
          return;
        }
        case "grove.watch": {
          ws.data.groveStop?.();
          ws.data.groveStop = groves.subscribe((u) => send(ws, { t: "grove", ...u }));
          return;
        }
        case "bridge.get":
          return send(ws, { t: "bridge", bridge: info() });
        case "grove.unwatch":
          ws.data.groveStop?.();
          ws.data.groveStop = null;
          return;
        case "update.check": {
          const apply = (globalThis as any).__gmOnUpdate;
          const channel = cfg.channel ?? "stable";
          if (!apply) return send(ws, { t: "update", updated: false, reason: "this bridge doesn't update itself", version, channel });
          const r = await checkForUpdate({ root: join(import.meta.dir, ".."), branch: CHANNEL_BRANCH[channel], requireChecks: (cfg.env ?? process.env).GM_UPDATE_REQUIRE_CHECKS === "1" });
          if (r.updated) apply(r);
          return send(ws, { t: "update", ...r, channel });
        }
        // Tickets and repos of every grove (or the one named), each row tagged with its grove.
        case "tickets.list":
          return send(ws, { t: "tickets", ...(await groves.tickets(m.force === true, m.grove)) });
        case "repos.list": {
          const r = await groves.repos(m.force === true, m.grove);
          return send(ws, { t: "repos", repos: r.repos, error: r.errors.join(" ") });
        }
        // Tokens, cache hits and cost from this machine's agent transcripts; a client merges machines.
        case "usage.summary": {
          const days = typeof m.days === "number" ? m.days : undefined;
          try {
            return send(ws, { t: "usage", id: m.id, ...(await usage.summary({ days, force: m.force === true, machine: name })) });
          } catch (e: any) {
            return send(ws, { t: "usage", id: m.id, machine: name, error: String(e?.message || e).slice(0, 300) });
          }
        }
        case "epic.get": {
          const epic = typeof m.epic === "string" ? m.epic : "";
          const grove = typeof m.grove === "string" ? m.grove : "";
          try {
            send(ws, { t: "epic", epic, grove, plan: await groves.epic(grove, epic, m.force === true ? 0 : 10000) });
          } catch (e: any) {
            const why = String(e?.stderr || e?.message || e).trim().split("\n").pop() || "grove epic failed.";
            send(ws, { t: "epic", epic, grove, error: why.slice(0, 300) });
          }
          return;
        }
        case "switch.get": {
          const grove = typeof m.grove === "string" ? m.grove : "";
          try {
            send(ws, { t: "switch", grove, threads: await groves.timeline(grove) });
          } catch (e: any) {
            const why = String(e?.stderr || e?.message || e).trim().split("\n").pop() || "grove timeline failed.";
            send(ws, { t: "switch", grove, error: why.slice(0, 300) });
          }
          return;
        }
        // An action runs in the grove its row came from (m.grove), and only there.
        case "grove.do": {
          const r = await groves.perform(m);
          return send(ws, { t: "grove.result", id: m.id, action: m.action, grove: m.grove, ...r });
        }
        // A task for a linked machine: streamed back as task.out / task.file, then task.end.
        // The run stops with the connection, and an unfinished one's counter is released.
        case "task.run": {
          trackTask((ws.data.tasks ??= new Set()), (emit) => groves.startTask(m, emit), (msg) => send(ws, msg));
          return;
        }
        case "plugin.do": {
          const r = await groves.pluginDo(m);
          return send(ws, { t: "plugin.result", id: m.id, grove: m.grove, plugin: m.plugin, action: m.action, ...r });
        }
        // A file for an agent, saved in its worktree's .grove/attachments/ (attachments.ts).
        case "files.upload": {
          if (m.pane !== undefined && !known) return send(ws, { t: "error", id: m.id, message: "no such pane" });
          const wt = await groves.worktree(m.pane !== undefined ? { workspace: known!.workspace_id } : m);
          if (typeof wt === "string") return send(ws, { t: "error", id: m.id, message: wt });
          // A WSL grove's worktree is a Linux path, written inside WSL; any other is on this machine.
          const write = wt.spec.wsl !== null ? writeWsl(wt.spec.wsl) : writeLocal;
          const saved = await saveAttachment({ worktree: wt.path, wsl: wt.spec.wsl !== null, write, name: m.name, data: m.data });
          return send(ws, { t: "files.uploaded", id: m.id, grove: wt.spec.id, repo: wt.repo, folder: wt.folder, ...saved });
        }
        case "grove.refresh":
          groves.refresh();
          return;
        case "unwatch":
          ws.data.stopWatch?.();
          ws.data.stopWatch = null;
          ws.data.watching = null;
          return;
        case "send": {
          if (!known) return send(ws, { t: "error", id: m.id, message: "no such pane" });
          const text = typeof m.text === "string" ? m.text : "";
          if (text.length > MAX_TEXT) return send(ws, { t: "error", id: m.id, message: "text too long" });
          // With a `once` key, a resend of something already typed is answered, not typed again.
          const key = OnceKeys.valid(m.once) ? `${pane}\n${m.once}` : null;
          if (key && !once.claim(key)) return send(ws, { t: "ok", id: m.id, duplicate: true });
          try {
            // A slash command typed after a half-written draft would run as "draft/usage",
            // so empty the agent's input box first (lines are joined by backspace).
            if (m.clear) await client!.sendKeys(target, CLEAR_INPUT);
            if (text) await client!.sendText(target, text);
            if (m.submit) await client!.sendKeys(target, ["enter"]);
          } catch (e) {
            if (key) once.release(key);
            throw e;
          }
          return send(ws, { t: "ok", id: m.id });
        }
        case "keys": {
          if (!known) return send(ws, { t: "error", id: m.id, message: "no such pane" });
          const keys = Array.isArray(m.keys) ? m.keys : [];
          if (!keys.length || keys.length > 32 || !keys.every(validKey))
            return send(ws, { t: "error", id: m.id, message: "unsupported key" });
          await client!.sendKeys(target, keys);
          return send(ws, { t: "ok", id: m.id });
        }
        case "chat":
          await openChat(ws, pane);
          return;
        case "unchat":
          closeChat(ws);
          return;
        case "choose": {
          if (!known) return send(ws, { t: "error", id: m.id, message: "no such pane" });
          const index = Number(m.index);
          // Re-read the screen so the keys match where the cursor is now.
          const prompt = parseScreenPrompt(await client!.readPane(target, "visible"));
          if (!prompt || !Number.isInteger(index) || index < 0 || index >= prompt.options.length)
            return send(ws, { t: "error", id: m.id, message: "That choice is no longer on screen." });
          if (typeof m.label === "string" && prompt.options[index].label !== m.label)
            return send(ws, { t: "error", id: m.id, message: "The choices changed. Look again before you pick." });
          await client!.sendKeys(target, keysToChoose(prompt, index));
          if (ws.data.chat) ws.data.chat.prompt = "";
          return send(ws, { t: "ok", id: m.id });
        }
        case "space.create": {
          const label = typeof m.label === "string" ? m.label.trim() : "";
          const cwd = typeof m.cwd === "string" ? m.cwd.trim() : "";
          if (!label || label.length > 80) return send(ws, { t: "error", id: m.id, message: "Give the space a name (up to 80 characters)." });
          if (cwd && (!isAbsolute(cwd) || cwd.length > 500)) return send(ws, { t: "error", id: m.id, message: "The folder must be an absolute path." });
          // A new space opens in the bridge's own herdr.
          await herdrs.own.client.createWorkspace(label, cwd || undefined);
          await herdrs.own.state.refresh();
          return send(ws, { t: "ok", id: m.id });
        }
        case "space.rename":
        case "space.close": {
          const space = typeof m.space === "string" ? m.space : "";
          const where = herdrs.view.panes.some((p) => p.workspace_id === space) ? herdrs.resolve(space) : null;
          if (!where) return send(ws, { t: "error", id: m.id, message: "no such space" });
          if (m.t === "space.close") {
            await where.host.client.closeWorkspace(where.id);
          } else {
            const label = typeof m.label === "string" ? m.label.trim() : "";
            if (!label || label.length > 80) return send(ws, { t: "error", id: m.id, message: "Give the space a name (up to 80 characters)." });
            await where.host.client.renameWorkspace(where.id, label);
          }
          await where.host.state.refresh();
          return send(ws, { t: "ok", id: m.id });
        }
        case "commands": {
          if (!known) return send(ws, { t: "commands", pane, commands: [] });
          return send(ws, { t: "commands", pane, commands: await listCommands(known.agent_id ?? known.agent, known.cwd) });
        }
        case "refresh":
          await herdrs.refresh();
          return send(ws, { t: "session", view: herdrs.view, version });
        default: {
          const h = typeof m.t === "string" ? extHandlers.get(m.t) : undefined;
          if (h) return await h(connOf(ws), m);
          return send(ws, { t: "error", id: m.id, message: `unknown message ${m.t}` });
        }
      }
    } catch (e: any) {
      send(ws, { t: "error", id: m.id, message: e?.message ?? String(e) });
    }
  }

  /** POST/GET/PUT/DELETE /upload/big and POST /upload/big/finish (bigupload.ts): the login, origin and CORS checks were made by the caller. */
  async function bigRoute(req: Request, url: URL, user: string, cors: Record<string, string>): Promise<Response> {
    const reply = (body: unknown, status = 200) => Response.json(body, { status, headers: cors });
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    const id = url.searchParams.get("id") ?? "";
    try {
      if (url.pathname === "/upload/big/finish") {
        if (req.method !== "POST") return reply({ error: "Use POST." }, 405);
        // Hashing and moving a big file sends nothing for a while: Bun's idle timeout (10 s) must not cut it off.
        server.timeout(req, 0);
        return reply(await big.finish(user, id));
      }
      if (req.method === "POST") {
        if (Number(req.headers.get("content-length") ?? 0) > 4096) return reply({ error: "That isn't a JSON object." }, 400);
        let body: unknown;
        try {
          const text = await req.text();
          if (text.length > 4096) throw new Error("too long");
          body = JSON.parse(text);
        } catch {
          return reply({ error: "That isn't a JSON object." }, 400);
        }
        return reply(await big.start(user, body));
      }
      if (req.method === "GET") return reply(await big.status(user, id));
      if (req.method === "DELETE") {
        // A cancel answers when a running chunk or finish has ended, which can take as long as a finish: no idle timeout.
        server.timeout(req, 0);
        await big.cancel(user, id);
        return reply({ ok: true });
      }
      if (req.method === "PUT") {
        const raw = req.headers.get("upload-offset") ?? "";
        const offset = /^\d{1,15}$/.test(raw) ? Number(raw) : NaN;
        if (!Number.isSafeInteger(offset)) return reply({ error: "Upload-Offset is a whole number of bytes." }, 400);
        const cl = req.headers.get("content-length");
        if (cl === null || !/^\d{1,15}$/.test(cl)) return reply({ error: "Content-Length is needed." }, 411);
        return reply(await big.chunk(user, id, offset, Number(cl), req.body));
      }
      return reply({ error: "Use GET, PUT, POST or DELETE." }, 405);
    } catch (e: any) {
      if (e instanceof BigError) return reply({ error: e.message, ...(e.offset !== undefined ? { offset: e.offset } : {}) }, e.status);
      return reply({ error: e?.message ?? "Upload failed." }, 400);
    }
  }

  const server = Bun.serve<WsData, {}>({
    hostname: cfg.host,
    port: cfg.port,
    async fetch(req, srv) {
      const auth = authorize(req, cfg);
      const url = new URL(req.url);
      // A public route (a signed webhook) answers before any login check: its handler's signature check is all it has.
      const publicRoute = CORE_PATHS.has(url.pathname) ? undefined : extPublic.get(url.pathname);
      if (publicRoute) {
        const res = await publicRoute(req, { url, user: "", cors: {}, origin: "" });
        if (res) return res;
      }
      // A guest route (a watch link) is for anyone on the tailnet: its extension checks its own token.
      const guestRoute = CORE_PATHS.has(url.pathname) ? undefined : extGuest.get(url.pathname);
      if (guestRoute && (auth.ok || auth.login)) {
        if (!originAllowed(req, trusted)) return new Response("This page's origin isn't trusted by this bridge (GM_TRUSTED_ORIGINS)", { status: 403 });
        const res = await guestRoute(req, { url, user: auth.ok ? auth.user : auth.login!, cors: {}, origin: requestOrigin(req), guest: !auth.ok });
        if (res) return res;
      }
      if (!auth.ok) return new Response(auth.status === 401 ? "Open this through tailscale serve" : "Forbidden", { status: auth.status });
      // A page on another site can't use the phone's Tailscale login: see origins.ts.
      if (!originAllowed(req, trusted)) return new Response("This page's origin isn't trusted by this bridge (GM_TRUSTED_ORIGINS)", { status: 403 });
      if (url.pathname === "/ws") {
        if (srv.upgrade(req, { data: { user: auth.user, origin: requestOrigin(req), stopWatch: null, watching: null, chat: null, groveStop: null } })) return;
        return new Response("WebSocket upgrade failed", { status: 400 });
      }
      // A trusted bridge's app uploads here for a pane of this bridge: a cross-origin POST.
      const cors = corsHeaders(req, trusted);
      if (url.pathname === "/upload" && req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
      if (url.pathname === "/upload" && req.method === "POST") {
        const len = Number(req.headers.get("content-length") ?? 0);
        if (len > MAX_UPLOAD) return Response.json({ error: "That file is too large (25 MB max)." }, { status: 413, headers: cors });
        try {
          const raw = req.headers.get("x-filename") ?? "file";
          let name = raw;
          try {
            name = decodeURIComponent(raw);
          } catch {}
          return Response.json(await saveUpload(uploads, name, new Uint8Array(await req.arrayBuffer())), { headers: cors });
        } catch (e: any) {
          return Response.json({ error: e?.message ?? "Upload failed." }, { status: 400, headers: cors });
        }
      }
      if (big.enabled && (url.pathname === "/upload/big" || url.pathname === "/upload/big/finish")) return bigRoute(req, url, auth.user, corsHeaders(req, trusted, true));
      if (url.pathname === "/healthz") return Response.json({ ok: true, herdr: herdrs.own.state.view.connected });
      if (url.pathname === "/info") return Response.json(info());
      const extRoute = extHttp.get(url.pathname) ?? (CORE_PATHS.has(url.pathname) ? undefined : extPrefix.find(([p]) => url.pathname.startsWith(p))?.[1]);
      if (extRoute) {
        const res = await extRoute(req, { url, user: auth.user, cors, origin: requestOrigin(req) });
        if (res) return res;
      }
      // A web app is served only from a webRoot (GM_WEB_ROOT), unless GM_SERVE_WEB=0; native clients only use /ws, /upload, /healthz and /info.
      if (!cfg.webRoot || cfg.serveWeb === false) return new Response("This bridge serves the API only.", { status: 404 });
      const rel = url.pathname === "/" ? "/index.html" : url.pathname;
      const path = normalize(join(cfg.webRoot, rel));
      if (!path.startsWith(normalize(cfg.webRoot))) return new Response("Not found", { status: 404 });
      const file = Bun.file(path);
      if (!(await file.exists())) return new Response("Not found", { status: 404 });
      const ext = path.slice(path.lastIndexOf("."));
      return new Response(file, {
        headers: { "content-type": TYPES[ext] ?? "application/octet-stream", "cache-control": "no-cache" },
      });
    },
    websocket: {
      // A files.upload carries up to 10 MB as base64 (attachments.ts): it fits in Bun's default, said here.
      maxPayloadLength: 16 * 1024 * 1024,
      // One shared compressor, not one per client: little memory, on a small machine too.
      perMessageDeflate: true,
      pong(ws) {
        ws.data.heard = Date.now();
      },
      open(ws) {
        sockets.add(ws);
        send(ws, { t: "bridge", bridge: info() });
        send(ws, { t: "session", view: herdrs.view, version });
      },
      message(ws, msg) {
        ws.data.heard = Date.now();
        handle(ws, typeof msg === "string" ? msg : msg.toString());
      },
      close(ws) {
        for (const stop of ws.data.tasks ?? []) stop();
        ws.data.groveStop?.();
        ws.data.stopWatch?.();
        if (ws.data.conn) for (const x of extensions) x.close?.(ws.data.conn);
        closeChat(ws);
        sockets.delete(ws);
      },
    },
  });

  const ready = herdrs.start().then(async () => {
    for (const x of extensions) await x.start?.();
  });
  return {
    server,
    herdrs,
    groves,
    extensions,
    ready,
    get version() {
      return version;
    },
    /** A new build is in place: every open phone is told, and reloads itself when idle. */
    setVersion(v: string) {
      version = v;
      for (const ws of sockets) send(ws, { t: "version", version });
    },
    stop() {
      for (const ws of sockets) {
        ws.data.stopWatch?.();
        closeChat(ws);
      }
      for (const x of extensions) x.stop?.();
      herdrs.stop();
      big.stop();
      usage.flushSync();
      server.stop(true);
    },
  };
}
