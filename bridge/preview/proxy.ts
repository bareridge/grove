// The preview listener: a second loopback port (GM_PREVIEW_PORT), served on the tailnet on an
// https port of its own, that proxies one worktree's dev server, HTTP and websockets, so its
// page runs at the root of an origin as it expects (absolute paths, Vite's /@vite/client and
// its hot-reload socket all work unchanged).
//
// Which preview a request is for is a cookie: GET /__grove/preview/<token> (the link the
// bridge hands out with `preview.open`) sets it and redirects to the page. One preview per
// browser at a time, then; opening another switches. The token only routes: every request
// still needs the Tailscale login (the same `authorize` as the bridge), and it must be the
// login that opened the preview.
//
// It is a separate origin from the bridge on purpose: the dev server's page is code the
// bridge didn't write, and on the bridge's own origin it could open /ws as the user.
import type { Server, ServerWebSocket } from "bun";
import { connectHost } from "./ports";

export const OPEN_PATH = "/__grove/preview/";
export const COOKIE = "grove_preview";

/** One open preview, as the listener needs it. */
export interface Target {
  token: string;
  user: string;
  port: number;
  address: string;
  folder: string;
}

export interface PreviewServerOptions {
  host: string;
  port: number;
  authorize(req: Request): { ok: true; user: string } | { ok: false; status: number };
  /** The open preview a token names, or null. */
  lookup(token: string): Target | null;
  /** Whether the target's port is still the worktree's (cached by the caller). */
  verify(t: Target): Promise<boolean>;
  /** No Tailscale check (GM_ALLOW_LOCAL): the cookie can't be Secure on plain http. */
  local?: boolean;
}

type Frame = string | Uint8Array;
/** One proxied socket: what came from each side before the other was ready. */
type WsData = { upstream: WebSocket; pending: Frame[] | null; client: ServerWebSocket<WsData> | null; toClient: Frame[]; closed: { code: number; reason: string } | null };

/** Headers that belong to one hop, never passed on (RFC 9110 7.6.1), and what only the bridge should see. */
const DROP = new Set([
  "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection", "te", "trailer",
  "transfer-encoding", "upgrade", "host", "accept-encoding", "content-length",
  "tailscale-user-login", "tailscale-user-name", "tailscale-user-profile-pic", "tailscale-headers-info",
]);
/** Set by the WebSocket client itself on the upstream handshake. */
const WS_OWN = new Set(["sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions", "sec-websocket-protocol"]);

function cookieOf(req: Request): string {
  for (const part of (req.headers.get("cookie") ?? "").split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k === COOKIE) return v.join("=");
  }
  return "";
}

/** The request's headers as the dev server should get them: hop headers, the login and our cookie gone, Origin and Referer its own. */
export function upstreamHeaders(req: Request, base: string, skip: Set<string> = new Set()): Headers {
  const h = new Headers();
  const self = new URL(req.url);
  for (const [k, v] of req.headers) {
    if (DROP.has(k) || skip.has(k)) continue;
    if (k === "cookie") {
      const rest = v.split(";").map((p) => p.trim()).filter((p) => p && !p.startsWith(`${COOKIE}=`)).join("; ");
      if (rest) h.set(k, rest);
      continue;
    }
    if (k === "origin" || k === "referer") {
      // A dev server checks these against itself (Vite's CORS and websocket checks).
      try {
        const u = new URL(v);
        h.set(k, k === "origin" ? base : base + u.pathname + u.search);
      } catch {}
      continue;
    }
    h.set(k, v);
  }
  // Forwarded-for headers let a dev server build absolute links to the address the browser sees.
  h.set("x-forwarded-host", req.headers.get("x-forwarded-host") ?? self.host);
  h.set("x-forwarded-proto", req.headers.get("x-forwarded-proto") ?? (req.headers.get("tailscale-user-login") ? "https" : self.protocol.replace(":", "")));
  return h;
}

/** A redirect to the dev server's own address points back through the proxy instead. */
export function rewriteLocation(loc: string, port: number): string {
  try {
    const u = new URL(loc);
    if (/^(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)$/.test(u.hostname) && Number(u.port || 80) === port) return u.pathname + u.search + u.hash;
  } catch {}
  return loc;
}

const page = (status: number, title: string, body: string) =>
  new Response(
    `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${title}</title>` +
      `<body style="font:16px system-ui;margin:2rem;max-width:36rem"><h1 style="font-size:1.2rem">${title}</h1><p>${body}</p>`,
    { status, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } },
  );

const escape = (s: string) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

/** A close code the other side may be sent (1005 and 1006 are only ever reported, never sent). */
const sendable = (code: number) => (code === 1000 || (code >= 3000 && code <= 4999) || (code >= 1001 && code <= 1014 && code !== 1005 && code !== 1006) ? code : 1000);

export function startPreviewServer(o: PreviewServerOptions): Server {
  return Bun.serve<WsData, {}>({
    hostname: o.host,
    port: o.port,
    async fetch(req, srv) {
      const auth = o.authorize(req);
      if (!auth.ok) return new Response(auth.status === 401 ? "Open this through tailscale serve" : "Forbidden", { status: auth.status });
      const url = new URL(req.url);

      if (url.pathname.startsWith(OPEN_PATH)) {
        const token = url.pathname.slice(OPEN_PATH.length);
        const t = o.lookup(token);
        if (!t || t.user !== auth.user) return page(404, "This preview isn't open", "Open it again from Grove: a preview link lasts while it is used, and not past a restart of the bridge.");
        const to = url.searchParams.get("to") ?? "/";
        const where = to.startsWith("/") && !to.startsWith("//") ? to : "/";
        const secure = o.local ? "" : "; Secure";
        return new Response(null, { status: 302, headers: { location: where, "set-cookie": `${COOKIE}=${token}; Path=/; HttpOnly; SameSite=Lax${secure}`, "cache-control": "no-store" } });
      }

      const t = o.lookup(cookieOf(req));
      if (!t || t.user !== auth.user) return page(404, "No preview is open here", "Open a worktree's dev server from Grove first.");
      if (!(await o.verify(t))) return page(502, "The dev server isn't running", `Nothing in ${escape(t.folder)} listens on port ${t.port} now. Start it again, then reload.`);

      const host = connectHost(t.address);
      const base = `http://${host}:${t.port}`;

      if (req.headers.get("upgrade")?.toLowerCase() === "websocket") {
        const protocols = (req.headers.get("sec-websocket-protocol") ?? "").split(",").map((s) => s.trim()).filter(Boolean);
        const headers = Object.fromEntries(upstreamHeaders(req, base, WS_OWN));
        const upstream = new WebSocket(`ws://${host}:${t.port}${url.pathname}${url.search}`, { protocols, headers } as any);
        upstream.binaryType = "arraybuffer";
        const opened = await new Promise<boolean>((resolve) => {
          const timer = setTimeout(() => resolve(false), 5000);
          upstream.onopen = () => (clearTimeout(timer), resolve(true));
          upstream.onerror = () => (clearTimeout(timer), resolve(false));
          upstream.onclose = () => (clearTimeout(timer), resolve(false));
        });
        if (!opened) {
          try {
            upstream.close();
          } catch {}
          return new Response("The dev server refused the websocket", { status: 502 });
        }
        const data: WsData = { upstream, pending: [], client: null, toClient: [], closed: null };
        // The dev server may speak first (Vite sends "connected" at once): kept until the browser's side is open.
        upstream.onmessage = (e) => {
          const f: Frame = typeof e.data === "string" ? e.data : new Uint8Array(e.data as ArrayBuffer);
          if (data.client) data.client.send(f);
          else data.toClient.push(f);
        };
        upstream.onclose = (e) => {
          if (data.client) data.client.close(sendable(e.code), e.reason);
          else data.closed = { code: sendable(e.code), reason: e.reason };
        };
        upstream.onerror = () => data.client?.close(1011, "dev server error");
        const ok = srv.upgrade(req, { data, headers: upstream.protocol ? { "Sec-WebSocket-Protocol": upstream.protocol } : undefined });
        if (!ok) {
          upstream.close();
          return new Response("WebSocket upgrade failed", { status: 400 });
        }
        return;
      }

      const headers = upstreamHeaders(req, base);
      let res: Response;
      try {
        res = await fetch(base + url.pathname + url.search, {
          method: req.method,
          headers,
          body: req.method === "GET" || req.method === "HEAD" ? undefined : req.body,
          redirect: "manual",
          // A streamed request body needs this in fetch; Bun takes it as is.
          duplex: "half",
        } as RequestInit);
      } catch {
        return page(502, "The dev server isn't answering", `Port ${t.port} in ${escape(t.folder)} didn't answer. Reload once it is up.`);
      }
      const out = new Headers();
      for (const [k, v] of res.headers) {
        if (k === "connection" || k === "keep-alive" || k === "transfer-encoding" || k === "content-encoding" || k === "content-length") continue;
        if (k === "set-cookie") continue; // appended one by one below, so several stay several
        out.set(k, k === "location" ? rewriteLocation(v, t.port) : v);
      }
      for (const c of res.headers.getSetCookie()) out.append("set-cookie", c);
      return new Response(res.body, { status: res.status, statusText: res.statusText, headers: out });
    },
    websocket: {
      open(ws: ServerWebSocket<WsData>) {
        const d = ws.data;
        d.client = ws;
        for (const f of d.toClient) ws.send(f);
        d.toClient = [];
        if (d.closed) return ws.close(d.closed.code, d.closed.reason);
        for (const m of d.pending ?? []) d.upstream.send(m);
        d.pending = null;
      },
      message(ws, msg) {
        const m: Frame = typeof msg === "string" ? msg : new Uint8Array(msg);
        if (ws.data.pending) ws.data.pending.push(m);
        else if (ws.data.upstream.readyState === WebSocket.OPEN) ws.data.upstream.send(m);
      },
      close(ws, code, reason) {
        const up = ws.data.upstream;
        if (up.readyState === WebSocket.OPEN || up.readyState === WebSocket.CONNECTING) up.close(sendable(code), reason);
      },
    },
  });
}
