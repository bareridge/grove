// The share extension: links to hand out.
// - Prompt links: a signed link that opens Grove Mobile with a ready-made draft for a repo or a
//   worktree (prompt.ts). It never sends anything by itself.
// - Watch links: a time-limited, revocable, read-only link to one worktree's chat for someone
//   on the tailnet (links.ts). What a viewer writes waits for the owner's approval. Off unless
//   GM_SHARE_WATCH=on.
// See docs/bridge-protocol.md ("Share links"). Nothing in the core imports this folder;
// bridge/main.ts adds it unless GM_SHARE=off.
import { homedir, hostname } from "node:os";
import { join } from "node:path";
import { accountFolders } from "../chat/accounts";
import { agyAdapter } from "../chat/agy";
import { claudeAdapter } from "../chat/claude";
import { ChatFeed } from "../chat/feed";
import { openCodeAdapter } from "../chat/opencode";
import type { ChatAdapter } from "../chat/types";
import type { BridgeExtension, BridgeHost, Conn, HttpHandler } from "../extension";
import type { PaneView } from "../state";
import { agentPane } from "../worktree-pane";
import { DEFAULT_MINUTES, MAX_MINUTES, MIN_MINUTES, WATCH_PATH, WatchLinks, type SharedMessage } from "./links";
import { watchPage, promptPage } from "./page";
import { loadKey, MAX_DAYS, PROMPT_PATH, promptError, promptLinks, readPromptLink, type Prompt } from "./prompt";

/** What a phone's push needs to know of a viewer's message: the shape of a mobile `Notice`. */
export interface ShareNotice {
  id: string;
  kind: "waiting";
  what: "message to approve";
  grove: string;
  groveName: string;
  title: string;
  body: string;
  tag: string;
  at: number;
}

export interface ShareConfig {
  /** `GM_SHARE=off` turns it all off. */
  enabled?: boolean;
  /** Watch links (GM_SHARE_WATCH=on). Off by default. */
  watch?: boolean;
  /** Where the prompt key and the watch links are kept (GM_SHARE_DIR). */
  dir?: string;
  /** The bridge's address for links (GM_PUBLIC_URL); default the address the asking client came in on. */
  publicUrl?: string;
  /** How a notice reaches paired devices: the mobile extension's notifier, given by main.ts. */
  notify?: (n: ShareNotice) => void;
  /** Tests: the clock, and how long to wait for grove's board. */
  now?: () => number;
  boardMs?: number;
}

const on = (v: string | undefined) => /^(on|1|true|yes)$/i.test(v ?? "");
const off = (v: string | undefined) => /^(off|0|false|no)$/i.test(v ?? "");
const defaultDir = (env: Record<string, string | undefined>) => env.GM_SHARE_DIR || join(env.HOME || homedir(), ".config", "grove-bridge", "share");

export function shareConfigFromEnv(env: Record<string, string | undefined> = process.env): ShareConfig {
  return { enabled: !off(env.GM_SHARE), watch: on(env.GM_SHARE_WATCH), dir: defaultDir(env), publicUrl: env.GM_PUBLIC_URL?.trim().replace(/\/+$/, "") || undefined };
}

const ADAPTERS: ChatAdapter[] = [claudeAdapter, agyAdapter, openCodeAdapter];
const adapterFor = (p: PaneView) => ADAPTERS.find((a) => p.agent_id && a.agents.includes(p.agent_id.toLowerCase()));
/** Changes when the chat should be reopened: another agent, session or folder. */
const chatKey = (p: PaneView) => [p.pane_id, p.agent_id, p.session?.kind, p.session?.value, p.cwd].join("|");

const PING_MS = 15_000;
const LOCATE_RETRY_MS = 3000;
const SWEEP_MS = 30_000;
const MAX_VIEWERS = 20;
const SSE_HEADERS = { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store, no-transform", connection: "keep-alive", "referrer-policy": "no-referrer" };

interface Viewer {
  user: string;
  send(ev: unknown): void;
  close(): void;
}

/** One watch link being watched: its viewers, and the chat they share. */
interface Live {
  id: string;
  viewers: Set<Viewer>;
  feed: ChatFeed | null;
  key: string;
  status: string;
  retry: ReturnType<typeof setInterval> | null;
  /** Bumped on every reopen, so a late locate of an older pane is dropped. */
  gen: number;
}

export interface ShareExtension extends BridgeExtension {
  links: WatchLinks;
  /** One sweep for expired links, as the timer takes it (tests call it). */
  sweep(): void;
}

export function share(cfg: ShareConfig = {}) {
  return (host: BridgeHost): ShareExtension => {
    const now = cfg.now ?? Date.now;
    const dir = cfg.dir ?? defaultDir(host.env);
    const watchOn = cfg.watch === true;
    const machine = host.env.GM_NAME?.trim() || hostname();
    const links = new WatchLinks(join(dir, "watch-links.json"), now);
    let key: Buffer | null = null;
    const promptKey = () => (key ??= loadKey(join(dir, "prompt.key")));
    const owners = new Set<Conn>();
    const live = new Map<string, Live>();
    let sweepTimer: ReturnType<typeof setInterval> | null = null;
    let offView: (() => void) | null = null;

    const fail = (conn: Conn, m: any, message: string) => conn.send({ t: "error", id: m.id, message });
    const watching = (id: string) => live.get(id)?.viewers.size ?? 0;
    const state = () => ({ t: "share.links", watch: watchOn, links: links.list(watching), messages: links.messages });
    const tellOwners = () => {
      const s = state();
      for (const c of owners) c.send(s);
    };
    const base = (origin: string) => cfg.publicUrl || origin;

    /** grove's board now, or after a short wait for its first read. */
    const board = async () => {
      if (host.groves.latest?.board) return host.groves.latest.board;
      let stop = () => {};
      await new Promise<void>((resolve) => {
        const t = setTimeout(resolve, cfg.boardMs ?? 20_000);
        stop = host.groves.subscribe((u) => {
          if (u.board) {
            clearTimeout(t);
            resolve();
          }
        });
      });
      stop();
      return host.groves.latest?.board ?? null;
    };

    // ---- the chat a link's viewers share ----

    const toViewers = (l: Live, ev: unknown) => {
      for (const v of l.viewers) v.send(ev);
    };

    const closeFeed = (l: Live) => {
      l.gen++;
      l.feed?.stop();
      l.feed = null;
      if (l.retry) clearInterval(l.retry);
      l.retry = null;
    };

    /** Opens (or reopens) the chat of a link's worktree, for its viewers. */
    const openFeed = (l: Live) => {
      closeFeed(l);
      const link = links.get(l.id);
      if (!link) return;
      const p = agentPane(host.groves, host.herdrs, { grove: link.grove, path: link.path });
      l.key = p ? chatKey(p) : "";
      l.status = p?.status ?? "";
      if (!p) return toViewers(l, { type: "waiting", reason: "No agent is running in this worktree right now." });
      toViewers(l, { type: "agent", status: p.status, agent: p.agent ?? "" });
      const adapter = adapterFor(p);
      const found = host.herdrs.pane(p.pane_id);
      if (!adapter || !found) return toViewers(l, { type: "waiting", reason: "This agent's chat can't be shown yet." });
      const gen = l.gen;
      const tryLocate = async () => {
        const env = found.host.transcriptEnv();
        const loc = env
          ? await adapter.locate({ sessionId: p.session?.kind === "id" ? p.session.value : undefined, sessionPath: p.session?.kind === "path" ? p.session.value : undefined, cwd: p.cwd, env, accounts: await accountFolders(host.groves, found.host) })
          : null;
        if (gen !== l.gen || l.feed) return true;
        if (!loc) return false;
        if (l.retry) clearInterval(l.retry);
        l.retry = null;
        // What the phone's chat shows, without the parts that are for the owner: no prompt cards, no status line.
        l.feed = new ChatFeed(adapter, loc);
        l.feed.start((u) => gen === l.gen && toViewers(l, { type: "chat", reset: u.reset, items: u.items, removed: u.removed }));
        return true;
      };
      void tryLocate().then((ok) => {
        if (ok || gen !== l.gen) return;
        toViewers(l, { type: "waiting", reason: "Waiting for the conversation to start." });
        l.retry = setInterval(() => void tryLocate(), LOCATE_RETRY_MS);
      });
    };

    /** Ends every viewer of a link (revoked or expired), and its chat. */
    const endLink = (id: string, reason: string) => {
      const l = live.get(id);
      if (!l) return;
      live.delete(id);
      closeFeed(l);
      for (const v of l.viewers) {
        v.send({ type: "end", reason });
        v.close();
      }
    };

    const sweep = () => {
      for (const id of links.sweep()) {
        host.log(`share: watch link ${id} expired`);
        endLink(id, "This link has expired.");
      }
    };

    // ---- the viewer's HTTP routes (any tailnet login, with the link's token) ----

    const json = (status: number, body: unknown) => Response.json(body, { status, headers: { "cache-control": "no-store", "referrer-policy": "no-referrer" } });
    const GONE = "This link doesn't work: it was revoked, it expired, or it's mistyped.";

    /** The link a viewer's request opens, or the answer that refuses it. */
    const linkFor = (req: Request, user: string) => {
      sweep();
      const link = links.open(req.headers.get("x-share-token"));
      if (!link) return json(404, { error: GONE });
      if (link.viewer && link.viewer !== user && !host.allowLocal) return json(403, { error: "This link was made for someone else." });
      return link;
    };

    const page: HttpHandler = (req) => {
      if (!watchOn) return null;
      if (req.method !== "GET") return new Response("GET only.", { status: 405, headers: { allow: "GET" } });
      return watchPage(machine);
    };

    const events: HttpHandler = (req, { user }) => {
      if (!watchOn) return null;
      if (req.method !== "GET") return new Response("GET only.", { status: 405, headers: { allow: "GET" } });
      const link = linkFor(req, user);
      if (link instanceof Response) return link;
      let l = live.get(link.id);
      if (l && l.viewers.size >= MAX_VIEWERS) return json(429, { error: "Too many people are watching this link." });
      const enc = new TextEncoder();
      let ctl!: ReadableStreamDefaultController<Uint8Array>;
      let ping: ReturnType<typeof setInterval> | null = null;
      let closed = false;
      const viewer: Viewer = {
        user,
        send: (ev) => {
          if (closed) return;
          try {
            ctl.enqueue(enc.encode(`data: ${JSON.stringify(ev)}\n\n`));
          } catch {}
        },
        close: () => {
          if (closed) return;
          closed = true;
          if (ping) clearInterval(ping);
          try {
            ctl.close();
          } catch {}
          const at = live.get(link.id);
          if (at?.viewers.delete(viewer) && !at.viewers.size) {
            closeFeed(at);
            live.delete(link.id);
          }
          tellOwners();
        },
      };
      const stream = new ReadableStream<Uint8Array>({
        start(c) {
          ctl = c;
          viewer.send({ type: "hello", machine, grove: link.grove, repo: link.repo, folder: link.folder, expires: link.expires });
          if (!l) {
            l = { id: link.id, viewers: new Set([viewer]), feed: null, key: "", status: "", retry: null, gen: 0 };
            live.set(link.id, l);
            openFeed(l);
          } else {
            l.viewers.add(viewer);
            if (l.status) viewer.send({ type: "agent", status: l.status });
            if (l.feed) viewer.send({ type: "chat", reset: true, items: l.feed.recent() });
            else if (!l.key) viewer.send({ type: "waiting", reason: "No agent is running in this worktree right now." });
          }
          ping = setInterval(() => {
            try {
              ctl.enqueue(enc.encode(": ping\n\n"));
            } catch {}
          }, PING_MS);
          host.log(`share: ${user} is watching ${link.repo}/${link.folder} (link ${link.id})`);
          tellOwners();
        },
        cancel() {
          viewer.close();
        },
      });
      return new Response(stream, { headers: SSE_HEADERS });
    };

    const message: HttpHandler = async (req, { user }) => {
      if (!watchOn) return null;
      if (req.method !== "POST") return new Response("POST only.", { status: 405, headers: { allow: "POST" } });
      const link = linkFor(req, user);
      if (link instanceof Response) return link;
      if (Number(req.headers.get("content-length") ?? 0) > 16_384) return json(413, { error: "That message is too long." });
      let body: any;
      try {
        body = await req.json();
      } catch {
        return json(400, { error: "Send JSON: {\"text\": \"...\"}." });
      }
      const m = links.addMessage(link, user, body?.text);
      if (typeof m === "string") return json(m.startsWith("You have") ? 429 : 400, { error: m });
      host.log(`share: ${user} sent a message to approve for ${link.repo}/${link.folder}`);
      tellOwners();
      const e = host.groves.entries.find((x) => x.spec.id === link.grove);
      cfg.notify?.({
        id: `share:${m.id}`,
        kind: "waiting",
        what: "message to approve",
        grove: link.grove,
        groveName: e ? host.groves.nameOf(e) : "",
        title: `Message to approve: ${link.folder} (${link.repo})`,
        // Who, not what: the words are read in the app, from the bridge.
        body: `${user} sent a message for its agent.`,
        tag: `share:${m.id}`,
        at: now(),
      });
      return json(202, { id: m.id, state: "waiting for the owner" });
    };

    /** Tells the viewer who sent a message what became of it. */
    const tellSender = (m: SharedMessage, state: string) => {
      const l = live.get(m.link);
      if (l) for (const v of l.viewers) if (v.user === m.from) v.send({ type: "message", id: m.id, state });
    };

    // ---- the prompt link's page (allowed logins only) ----

    const promptRoute: HttpHandler = (req, { url, origin }) => {
      if (req.method !== "GET") return null;
      const p = readPromptLink(promptKey(), url.search, now());
      const app = typeof p === "string" ? "" : promptLinks(promptKey(), p, base(origin)).link;
      return promptPage(p, app);
    };

    return {
      name: "share",
      links,
      sweep,
      // The messages are described in docs/bridge-protocol.md ("Share links").
      messages: {
        "share.prompt.create": (conn, m) => {
          const e = host.groves.pick(m.grove);
          if (typeof e === "string") return fail(conn, m, e);
          const days = m.days === undefined ? 0 : Number(m.days);
          if (!Number.isInteger(days) || days < 0 || days > MAX_DAYS) return fail(conn, m, `days is 0 (never expires) to ${MAX_DAYS}.`);
          const p: Prompt = { grove: e.spec.id, repo: m.repo, folder: m.folder ?? "", text: m.text, expires: days ? now() + days * 86_400_000 : 0 };
          const why = promptError(p);
          if (why) return fail(conn, m, why);
          conn.send({ t: "share.prompt", id: m.id, ...promptLinks(promptKey(), p, base(conn.origin)), expires: p.expires });
        },
        "share.prompt.open": (conn, m) => {
          const p = readPromptLink(promptKey(), m.link, now());
          if (typeof p === "string") return fail(conn, m, p);
          conn.send({ t: "share.draft", id: m.id, ...p });
        },
        "share.link.create": async (conn, m) => {
          if (!watchOn) return fail(conn, m, "Watch links are off on this bridge (GM_SHARE_WATCH=on turns them on).");
          const e = host.groves.pick(m.grove);
          if (typeof e === "string") return fail(conn, m, e);
          if (typeof m.repo !== "string" || typeof m.folder !== "string" || !m.repo || !m.folder) return fail(conn, m, "Name the worktree: repo and folder.");
          const minutes = m.minutes === undefined ? DEFAULT_MINUTES : Number(m.minutes);
          if (!Number.isInteger(minutes) || minutes < MIN_MINUTES || minutes > MAX_MINUTES) return fail(conn, m, `minutes is ${MIN_MINUTES} to ${MAX_MINUTES}.`);
          const viewer = m.viewer === undefined ? "" : typeof m.viewer === "string" ? m.viewer.trim().toLowerCase() : null;
          if (viewer === null || viewer.length > 200) return fail(conn, m, "viewer is a Tailscale login.");
          const b = await board();
          const row = b?.rows.find((r) => r.grove === e.spec.id && r.repo === m.repo && r.folder === m.folder);
          if (!row?.path) return fail(conn, m, b ? "That worktree isn't on grove's board." : "grove's board couldn't be read yet.");
          const made = links.create({ grove: e.spec.id, repo: row.repo, folder: row.folder, path: row.path, by: conn.user, viewer, minutes });
          if (typeof made === "string") return fail(conn, m, made);
          host.log(`share: ${conn.user} made watch link ${made.link.id} for ${row.repo}/${row.folder} (${minutes} min${viewer ? `, for ${viewer}` : ""})`);
          const { path: _p, hash: _h, ...link } = made.link;
          const at = base(conn.origin);
          conn.send({ t: "share.link", id: m.id, link: { ...link, watching: 0 }, url: at ? `${at}${WATCH_PATH}#${made.token}` : "" });
          tellOwners();
        },
        "share.link.revoke": (conn, m) => {
          if (typeof m.link !== "string" || !links.revoke(m.link)) return fail(conn, m, "There's no such watch link (it may have expired).");
          host.log(`share: ${conn.user} revoked watch link ${m.link}`);
          endLink(m.link, "The owner stopped sharing this.");
          conn.send({ t: "ok", id: m.id });
          tellOwners();
        },
        "share.watch": (conn, m) => {
          sweep();
          owners.add(conn);
          conn.send(state());
          conn.send({ t: "ok", id: m.id });
        },
        "share.unwatch": (conn, m) => {
          owners.delete(conn);
          conn.send({ t: "ok", id: m.id });
        },
        "share.decide": async (conn, m) => {
          const msg = links.message(m.message);
          if (!msg) return fail(conn, m, "That message isn't waiting (it was answered, or its link was revoked).");
          if (m.decision !== "approve" && m.decision !== "deny") return fail(conn, m, 'decision is "approve" or "deny"');
          if (m.decision === "deny") {
            links.dropMessage(msg.id);
            tellSender(msg, "declined");
            conn.send({ t: "ok", id: m.id });
            return tellOwners();
          }
          const link = links.get(msg.link);
          const p = link ? agentPane(host.groves, host.herdrs, { grove: link.grove, path: link.path }) : null;
          const found = p ? host.herdrs.pane(p.pane_id) : null;
          if (!found) return fail(conn, m, "No agent is running in that worktree now: the message is still waiting.");
          await found.host.client.sendText(found.id, msg.text);
          await found.host.client.sendKeys(found.id, ["enter"]);
          links.dropMessage(msg.id);
          host.log(`share: ${conn.user} approved a message from ${msg.from} for ${msg.repo}/${msg.folder}`);
          tellSender(msg, "sent to the agent");
          conn.send({ t: "ok", id: m.id });
          tellOwners();
        },
      },
      http: {
        "/share/prompt": promptRoute,
      },
      guestHttp: {
        "/share/watch": page,
        "/share/watch/events": events,
        "/share/watch/message": message,
      },
      start: () => {
        if (cfg.enabled === false) return;
        if (watchOn) links.load();
        sweepTimer = setInterval(sweep, SWEEP_MS);
        sweepTimer.unref?.();
        // The agent restarted, or its session changed (a /clear): the viewers' chat is reopened.
        offView = host.herdrs.onChange(() => {
          for (const l of live.values()) {
            const link = links.get(l.id);
            const p = link ? agentPane(host.groves, host.herdrs, { grove: link.grove, path: link.path }) : null;
            if ((p ? chatKey(p) : "") !== l.key) openFeed(l);
            else if (p && p.status !== l.status) {
              l.status = p.status;
              toViewers(l, { type: "agent", status: p.status, agent: p.agent ?? "" });
            }
          }
        });
        host.log(`share: prompt links on; watch links ${watchOn ? `on (${links.list(watching).length} open)` : "off (GM_SHARE_WATCH=on)"}`);
      },
      stop: () => {
        if (sweepTimer) clearInterval(sweepTimer);
        offView?.();
        for (const id of [...live.keys()]) endLink(id, "The bridge stopped.");
      },
      close: (conn) => void owners.delete(conn),
    };
  };
}

export { PROMPT_PATH, WATCH_PATH };
