// The preview extension: look at a worktree's dev server from the phone. An agent starts
// `npm run dev` in its worktree on this machine; `preview.list` says which ports that
// worktree's processes listen on, `preview.open` hands back a link, and the preview
// listener (proxy.ts) proxies that port, HTTP and websockets (hot reload), on its own
// tailnet-served port, behind the same Tailscale login as the bridge.
//
// Off unless the machine turns it on (GM_PREVIEW=1), and never further than the tailnet:
// the listener is on loopback like the bridge, and `tailscale serve` is the way in.
// Which worktrees there are is grove's board: a worktree is named by its grove, repo and
// folder, and only one the board lists right now is looked at.
// See docs/bridge-protocol.md ("Previews"). Nothing in the core imports this folder;
// bridge/main.ts adds it when GM_PREVIEW is on.
import { randomBytes } from "node:crypto";
import type { Server } from "bun";
import type { BridgeExtension, BridgeHost, Conn } from "../extension";
import { listeningPorts, type PreviewPort } from "./ports";
import { OPEN_PATH, startPreviewServer, type Target } from "./proxy";

export interface PreviewConfig {
  /** Loopback address the listener binds (GM_HOST: the bridge's own). */
  host?: string;
  /** Its port (GM_PREVIEW_PORT, default 7342; 0 picks one, for tests). */
  port?: number;
  /** The https port `tailscale serve` gives it (GM_PREVIEW_HTTPS_PORT, default 8443), which clients are told. */
  httpsPort?: number;
  /** The listener's address as clients reach it (GM_PREVIEW_URL), when they can't work it out: `https://<machine>.<tailnet>.ts.net:8443`. */
  publicUrl?: string;
  /** How long a preview link lasts unused (default 12 hours). */
  idleMs?: number;
  /** Reads a worktree's listening ports (tests give their own); default /proc. */
  scan?: (worktree: string) => Promise<PreviewPort[]>;
  /** The OS, as process.platform says it (tests force another): only Linux has the /proc this reads. */
  platform?: string;
}

const on = (v: string | undefined) => /^(1|on|true|yes)$/i.test(v ?? "");

/** Whether this machine turned previews on: GM_PREVIEW=1. Off by default. */
export const previewEnabled = (env: Record<string, string | undefined>) => on(env.GM_PREVIEW);

export function previewConfigFromEnv(env: Record<string, string | undefined> = process.env): PreviewConfig {
  const num = (v: string | undefined, d: number) => (v && /^\d{1,5}$/.test(v) && Number(v) < 65536 ? Number(v) : d);
  const url = (env.GM_PREVIEW_URL ?? "").trim().replace(/\/+$/, "");
  return {
    host: env.GM_HOST || "127.0.0.1",
    port: num(env.GM_PREVIEW_PORT, 7342),
    httpsPort: num(env.GM_PREVIEW_HTTPS_PORT, 8443),
    publicUrl: /^https?:\/\/[^/\s]+$/.test(url) ? url : undefined,
  };
}

interface Preview extends Target {
  grove: string;
  repo: string;
  path: string;
  lastUsed: number;
  checkedAt: number;
  ok: boolean;
  checking: Promise<boolean> | null;
}

/** A port's worktree is checked again at most this often while it is browsed (Vite asks for hundreds of files). */
const RECHECK_MS = 10_000;
const MAX_PREVIEWS = 64;
const FOLDER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$/;

export interface PreviewExtension extends BridgeExtension {
  /** The listener, once started (tests read its port). */
  readonly server: Server | null;
}

export function preview(cfg: PreviewConfig = {}) {
  return (host: BridgeHost): PreviewExtension => {
    const scan = cfg.scan ?? ((p: string) => listeningPorts(p));
    const idleMs = cfg.idleMs ?? 12 * 3600_000;
    const previews = new Map<string, Preview>();
    let server: Server | null = null;
    let listenError = "";

    const error = (conn: Conn, m: any, message: string) => conn.send({ t: "error", id: m.id, message });

    /** The worktree a message names, on its grove's board right now; else why not. */
    const worktreeOf = (m: any): { grove: string; repo: string; folder: string; path: string } | string => {
      const e = host.groves.pick(m.grove);
      if (typeof e === "string") return e;
      if (e.spec.wsl !== null) return "Previews aren't available for a WSL grove from this bridge: run a bridge inside WSL.";
      const platform = cfg.platform ?? process.platform;
      if (platform !== "linux") return `Previews need Linux's /proc: this bridge runs on ${platform}.`;
      const repo = typeof m.repo === "string" ? m.repo : "";
      const folder = typeof m.folder === "string" ? m.folder : "";
      const u = e.board.latest;
      const row = FOLDER.test(folder) && u && "board" in u ? u.board.rows.find((r) => r.repo === repo && r.folder === folder) : undefined;
      if (!row || !row.path) return "That worktree isn't on the board.";
      return { grove: e.spec.id, repo, folder, path: row.path };
    };

    const owned = async (path: string, port: number, address: string) => (await scan(path)).some((p) => p.port === port && p.address === address);

    const lookup = (token: string): Target | null => {
      const p = token ? previews.get(token) : undefined;
      if (!p) return null;
      if (Date.now() - p.lastUsed > idleMs) {
        previews.delete(token);
        return null;
      }
      p.lastUsed = Date.now();
      return p;
    };

    const verify = (t: Target): Promise<boolean> => {
      const p = previews.get(t.token);
      if (!p) return Promise.resolve(false);
      if (Date.now() - p.checkedAt < RECHECK_MS) return Promise.resolve(p.ok);
      // One look at a time per preview, however many requests are waiting on it.
      return (p.checking ??= owned(p.path, p.port, p.address)
        .catch(() => false)
        .then((ok) => {
          p.ok = ok;
          p.checkedAt = Date.now();
          p.checking = null;
          return ok;
        }));
    };

    return {
      name: "preview",
      get server() {
        return server;
      },
      messages: {
        "preview.list": async (conn, m) => {
          const w = worktreeOf(m);
          if (typeof w === "string") return error(conn, m, w);
          const ports = await scan(w.path);
          conn.send({ t: "preview.ports", id: m.id, grove: w.grove, repo: w.repo, folder: w.folder, ports });
        },
        "preview.open": async (conn, m) => {
          const w = worktreeOf(m);
          if (typeof w === "string") return error(conn, m, w);
          if (!server) return error(conn, m, `The preview listener isn't running: ${listenError || "the bridge is starting"}.`);
          const port = m.port;
          if (!Number.isInteger(port) || port < 1 || port > 65535) return error(conn, m, "Which port? Give one preview.list listed.");
          const ports = (await scan(w.path)).filter((p) => p.port === port);
          if (!ports.length) return error(conn, m, `Nothing in ${w.folder} listens on port ${port}.`);
          // Bound twice (IPv4 and IPv6, as Vite on localhost can be): loopback IPv4 first.
          const pick = ports.find((p) => p.address === "127.0.0.1") ?? ports.find((p) => p.address === "0.0.0.0") ?? ports[0];
          const same = [...previews.values()].find((p) => p.user === conn.user && p.grove === w.grove && p.repo === w.repo && p.folder === w.folder && p.port === port);
          const now = Date.now();
          const p: Preview = same ?? {
            token: randomBytes(16).toString("hex"),
            user: conn.user,
            ...w,
            port,
            address: pick.address,
            lastUsed: now,
            checkedAt: now,
            ok: true,
            checking: null,
          };
          Object.assign(p, { address: pick.address, lastUsed: now, checkedAt: now, ok: true });
          previews.set(p.token, p);
          // The oldest unused go first past the cap.
          if (previews.size > MAX_PREVIEWS) {
            const oldest = [...previews.values()].sort((a, b) => a.lastUsed - b.lastUsed).slice(0, previews.size - MAX_PREVIEWS);
            for (const o of oldest) previews.delete(o.token);
          }
          const path = OPEN_PATH + p.token;
          const base = cfg.publicUrl ?? (host.allowLocal ? `http://127.0.0.1:${server.port}` : "");
          conn.send({
            t: "preview",
            id: m.id,
            grove: w.grove,
            repo: w.repo,
            folder: w.folder,
            port,
            address: pick.address,
            path,
            httpsPort: cfg.httpsPort ?? 8443,
            ...(base ? { url: base + path } : {}),
          });
        },
        "preview.close": (conn, m) => {
          const p = typeof m.path === "string" ? previews.get(m.path.slice(m.path.lastIndexOf("/") + 1)) : undefined;
          if (p && p.user === conn.user) previews.delete(p.token);
          conn.send({ t: "ok", id: m.id });
        },
      },
      start() {
        try {
          server = startPreviewServer({ host: cfg.host ?? "127.0.0.1", port: cfg.port ?? 7342, authorize: host.authorize, lookup, verify, local: host.allowLocal });
          host.log(`previews on http://${cfg.host ?? "127.0.0.1"}:${server.port} (tailscale serve --bg --https=${cfg.httpsPort ?? 8443} http://127.0.0.1:${server.port})`);
        } catch (e: any) {
          listenError = `port ${cfg.port ?? 7342}: ${e?.message ?? e}`;
          host.log(`previews: couldn't listen on ${listenError}`);
        }
      },
      stop() {
        server?.stop(true);
        server = null;
        previews.clear();
      },
    };
  };
}
