// The MCP extension: the bridge as a Model Context Protocol server, so any agent (Claude
// Code, OpenCode, ChatGPT, anything that speaks MCP) can read and drive grove without a shell.
// Streamable HTTP at /mcp, behind the same Tailscale login and Origin checks as the app;
// stdio for a local client is stdio.ts. See docs/bridge-protocol.md ("MCP").
// Nothing in the core imports this folder; bridge/main.ts adds it unless GM_MCP=off.
import { randomUUID } from "node:crypto";
import type { BridgeExtension, ExtensionFactory, HttpHandler } from "../extension";
import type { SecretNotice } from "../secrets";
import type { PaneView } from "../state";
import { EventLog, type GroveEvent } from "./events";
import { makeRuntime, paneOf, type Runtime } from "./runtime";
import { McpServer, PROTOCOL_VERSIONS, type Access } from "./rpc";
import { makeTools } from "./tools";

export interface McpConfig {
  /** `GM_MCP=off` turns it all off. */
  enabled?: boolean;
  /** The most any connection may do (GM_MCP_ACCESS): "read" makes this bridge's MCP read-only whatever a client asks. Default "act". */
  maxAccess?: Access;
  /** A session with nothing for this long is forgotten (ms; default one hour). */
  idleMs?: number;
}

export function mcpConfigFromEnv(env: Record<string, string | undefined> = process.env): McpConfig {
  return {
    enabled: !/^(off|0|false|no)$/i.test(env.GM_MCP ?? ""),
    maxAccess: /^(read|ro|readonly|read-only)$/i.test(env.GM_MCP_ACCESS ?? "") ? "read" : "act",
  };
}

export interface McpExtension extends BridgeExtension {
  runtime: Runtime;
  /** A secret was requested: told as an event, with no value (main.ts passes the secrets extension's notices here). */
  announceSecret(n: SecretNotice): void;
  sessions(): number;
}

interface Session {
  id: string;
  access: Access;
  user: string;
  last: number;
  /** The notification stream a client opened with GET, if any. */
  stream: { send(data: string): void; close(): void } | null;
  release: (() => void) | null;
}

const MAX_SESSIONS = 50;
const SSE_PING_MS = 5000;
const SSE_HEADERS = { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache, no-transform", connection: "keep-alive" };

/** `?access=act` on the URL a client is given: the permission level it connects with. Absent: read-only. */
export function requestedAccess(url: URL): Access | null {
  const a = (url.searchParams.get("access") ?? "read").toLowerCase();
  return a === "read" || a === "act" ? a : null;
}

export function mcp(cfg: McpConfig = {}): ExtensionFactory {
  return (host): McpExtension => {
    const max: Access = cfg.maxAccess ?? "act";
    const idleMs = cfg.idleMs ?? 3600_000;
    const events = new EventLog();
    const rt = makeRuntime(host.groves, host.herdrs, host.env, events);
    const server = new McpServer(makeTools(rt), { name: "grove-bridge", version: "1" });
    const sessions = new Map<string, Session>();
    let sweep: ReturnType<typeof setInterval> | null = null;
    let offView: (() => void) | null = null;
    let offEvents: (() => void) | null = null;

    const drop = (s: Session) => {
      s.stream?.close();
      s.release?.();
      sessions.delete(s.id);
    };

    const where = (p: PaneView) => {
      const row = rt.groves.latest?.board?.rows.find((r) => r.kind !== "main" && paneOf(rt, r)?.pane_id === p.pane_id);
      return row ? { grove: row.grove, repo: row.repo, folder: row.folder } : { workspace: p.workspace };
    };

    const text = (e: GroveEvent) => `data: ${JSON.stringify(McpServer.notification(e))}\n\n`;

    const json = (body: unknown, init: ResponseInit & { headers?: Record<string, string> } = {}, cors: Record<string, string> = {}) =>
      new Response(JSON.stringify(body), { ...init, headers: { "content-type": "application/json", ...cors, ...(init.headers ?? {}) } });
    const plain = (status: number, message: string, cors: Record<string, string>, extra: Record<string, string> = {}) =>
      new Response(message, { status, headers: { "content-type": "text/plain; charset=utf-8", ...cors, ...extra } });

    const handler: HttpHandler = async (req, { url, user, cors }) => {
      const sid = req.headers.get("mcp-session-id") ?? "";
      if (req.method === "POST") {
        let body: any;
        try {
          body = await req.json();
        } catch {
          return json({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }, { status: 400 }, cors);
        }
        const list: any[] = Array.isArray(body) ? body : [body];
        const init = list.find((m) => m?.method === "initialize");
        if (init) {
          const access = requestedAccess(url);
          if (!access) return plain(400, "access is read or act.", cors);
          if (access === "act" && max === "read") return plain(403, "This bridge allows read-only MCP connections (GM_MCP_ACCESS=read). Connect without access=act.", cors);
          if (sessions.size >= MAX_SESSIONS) {
            const oldest = [...sessions.values()].sort((a, b) => a.last - b.last)[0];
            if (oldest) drop(oldest);
          }
          const s: Session = { id: randomUUID(), access, user, last: Date.now(), stream: null, release: null };
          sessions.set(s.id, s);
          host.log(`mcp: ${user} connected (${access})`);
          return json({ jsonrpc: "2.0", id: init.id ?? null, result: { ...server.initialize(init.params) } }, { headers: { "mcp-session-id": s.id } }, cors);
        }
        const s = sessions.get(sid);
        if (!sid) return plain(400, "Mcp-Session-Id is missing: initialize first.", cors);
        if (!s || s.user !== user) return plain(404, "Unknown session: initialize again.", cors);
        s.last = Date.now();
        const answers = (await Promise.all(list.map((m) => server.handle(m, s.access)))).filter((x) => x !== null);
        if (!answers.length) return new Response(null, { status: 202, headers: cors });
        return json(Array.isArray(body) ? answers : answers[0], {}, cors);
      }
      if (req.method === "GET") {
        // The stream the bridge tells events on (a client that ignores it can poll grove_events).
        if (!(req.headers.get("accept") ?? "").includes("text/event-stream")) return plain(406, "Accept: text/event-stream.", cors);
        const s = sessions.get(sid);
        if (!sid) return plain(400, "Mcp-Session-Id is missing: initialize first.", cors);
        if (!s || s.user !== user) return plain(404, "Unknown session: initialize again.", cors);
        s.last = Date.now();
        s.stream?.close();
        s.release ??= rt.hold(); // the board is read while a client listens
        let ping: ReturnType<typeof setInterval>;
        let ctl!: ReadableStreamDefaultController<Uint8Array>;
        const enc = new TextEncoder();
        const me = {
          send: (d: string) => {
            try {
              ctl.enqueue(enc.encode(d));
            } catch {}
          },
          close: () => {
            clearInterval(ping);
            if (s.stream === me) s.stream = null;
            try {
              ctl.close();
            } catch {}
          },
        };
        const stream = new ReadableStream<Uint8Array>({
          start(c) {
            ctl = c;
            c.enqueue(enc.encode(": grove\n\n"));
          },
          cancel() {
            me.close();
          },
        });
        ping = setInterval(() => {
          s.last = Date.now();
          me.send(": ping\n\n");
        }, SSE_PING_MS);
        s.stream = me;
        return new Response(stream, { headers: { ...SSE_HEADERS, ...cors } });
      }
      if (req.method === "DELETE") {
        const s = sessions.get(sid);
        if (s && s.user === user) drop(s);
        return new Response(null, { status: s ? 200 : 404, headers: cors });
      }
      return plain(405, "POST, GET or DELETE.", cors, { allow: "POST, GET, DELETE" });
    };

    return {
      name: "mcp",
      runtime: rt,
      messages: {},
      http: {
        "/mcp": handler,
      },
      sessions: () => sessions.size,
      announceSecret(n) {
        // Where and who and which reference, as the phone's notice says it: never a value.
        events.push({ event: "secret.requested", title: n.title, body: n.body });
      },
      start() {
        offView = host.herdrs.onChange((v) => events.session(v, where));
        events.session(host.herdrs.view, () => ({})); // the first read is the baseline
        offEvents = events.on((e) => {
          for (const s of sessions.values()) s.stream?.send(text(e));
        });
        sweep = setInterval(() => {
          for (const s of sessions.values()) if (Date.now() - s.last > idleMs) drop(s);
        }, 60_000);
        sweep.unref?.();
      },
      stop() {
        offView?.();
        offEvents?.();
        if (sweep) clearInterval(sweep);
        for (const s of [...sessions.values()]) drop(s);
      },
    };
  };
}

export { PROTOCOL_VERSIONS };
