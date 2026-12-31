// The mobile extension: notifications for phones (Web Push, Firebase Cloud Messaging, and
// the in-app notices event), agent messages (`grove notify`, on a local socket, and from
// linked bridges), the pairing QR code a phone scans to add this bridge, and the Android
// APK release proxy (/app-release, /app-release/apk).
// Nothing in the core imports this folder; bridge/main.ts adds it unless GM_MOBILE=0.
import { mkdtempSync } from "node:fs";
import { hostname, tmpdir } from "node:os";
import { join } from "node:path";
import type { BridgeExtension, Conn, ExtensionFactory } from "../extension";
import { listenLines, listenLoopback, locateOnHost, loopbackFile, loopbackWanted, peerOf } from "../peer";
import type { Channel } from "../update";
import { AppReleaseProxy, toPublicRelease, type DownloadAsset } from "./app-release";
import { AgentGate, agentNotice, cleanMessage, forwardedNotice, type Limits } from "./agent";
import { FcmRelaySender, FcmSender, fcmDelivery, readServiceAccount, relayUrlFromEnv } from "./fcm";
import { readAllowedFile, type FileAuditEntry } from "./files";
import { forwardOnce, forwardTargets, type ForwardFn } from "./forward";
import { Notifier, notifyDir, publicSub, type Delivery, type Notice } from "./notify";
import { unifiedPushDelivery } from "./unifiedpush";
import { loadVapid, webPushDelivery, type VapidKeys } from "./webpush";

export { pairingText } from "./pairing";

export interface MobileConfig {
  /** Where notification state lives: the push keys, subscriptions, what was last seen (GM_NOTIFY_DIR). */
  notifyDir?: string;
  /** A Firebase service-account key's path (GM_FCM_KEY_FILE): notices then also reach Android apps. */
  fcmKeyFile?: string;
  /** The stateless push relay for fcm wake-ups (GM_FCM_RELAY_URL; unset = Bare Ridge's, null = none). A key file wins over it. */
  fcmRelayUrl?: string | null;
  /** What is wrong with GM_FCM_RELAY_URL, when it can't be used: said in the log, and there is no relay. */
  fcmRelayProblem?: string;
  /** UnifiedPush delivery on or off (GM_UNIFIEDPUSH=on|off); unset = on for the edge channel only. */
  unifiedPush?: boolean;
  /** How notices reach devices; default Web Push (and FCM with a key). Tests give a fake. */
  deliveries?: Record<string, Delivery>;
  /** Background reads for notifications: a full grove read this often (GM_NOTIFY_FULL_MINUTES, default 5). */
  notifyFullMs?: number;
  /** A local read of groves with their own herdr this often (GM_NOTIFY_LOCAL_SECONDS, default 60; 0 never). */
  notifyLocalMs?: number;
  /** Notices this close together go out as one (default 1.5 s). */
  notifyBatchMs?: number;
  /** How long a live connection has to answer a ping after a notice (LIVE_PROBE_MS). */
  liveProbeMs?: number;
  /** The contact address Web Push services are given (GM_PUSH_CONTACT). */
  pushContact?: string;
  /** GitHub repository (`owner/repo`) whose Android releases `/app-release` proxies (GM_RELEASE_REPO). */
  releaseRepo?: string;
  /** Tests give their own APK asset downloader for `/app-release/apk` (default `gh api`). */
  downloadReleaseAsset?: DownloadAsset;
  /** The local socket agents send messages on (GM_NOTIFY_SOCKET); none without it (GM_AGENT_NOTIFY=off, and the tests unless they ask). */
  notifySocket?: string;
  /** Also take the same requests on 127.0.0.1 behind a handshake, for Python on Windows (GM_LOOPBACK; on by default there only). */
  notifyLoopback?: boolean;
  /** The rate limits and de-duplication of agent messages (tests make them small). */
  agentLimits?: Limits;
  /** Linked bridges every agent message sent here is forwarded to (GM_NOTIFY_FORWARD). */
  forward?: string[];
  /** Tests give their own way of forwarding. */
  forwardFn?: ForwardFn;
  /** Tests give their own view of /proc. */
  peer?: typeof peerOf;
  /** Maximum bytes served by GET /file (default 10 MB). */
  maxFileBytes?: number;
  /** Called with an audit entry whenever GET /file serves a file. */
  auditFile?: (entry: FileAuditEntry) => void;
}

/** The agent-message socket's default: beside the secrets socket in the user's runtime folder, else in GM_NOTIFY_DIR. */
export const notifySocketPath = (env: Record<string, string | undefined> = process.env) =>
  env.GM_NOTIFY_SOCKET || (env.XDG_RUNTIME_DIR ? join(env.XDG_RUNTIME_DIR, "grove-bridge", "notify.sock") : join(notifyDir(env), "notify.sock"));

/** A bad GM_FCM_RELAY_URL never stops the bridge, and never falls back to the default relay: the user asked for another one. */
function relayConfig(env: Record<string, string | undefined>): Pick<MobileConfig, "fcmRelayUrl" | "fcmRelayProblem"> {
  try {
    return { fcmRelayUrl: relayUrlFromEnv(env) };
  } catch (e: any) {
    return { fcmRelayUrl: null, fcmRelayProblem: String(e?.message ?? e) };
  }
}

/** GM_UNIFIEDPUSH: on/off wins on either channel; otherwise UnifiedPush is on for the edge channel only. */
export function unifiedPushFromEnv(env: Record<string, string | undefined>, channel?: Channel): boolean | undefined {
  const v = (env.GM_UNIFIEDPUSH ?? "").trim();
  if (/^(on|1|true|yes)$/i.test(v)) return true;
  if (/^(off|0|false|no)$/i.test(v)) return false;
  return channel ? channel === "edge" : undefined;
}

/** `channel` is the bridge's update channel (main.ts reads it before this), which decides UnifiedPush unless GM_UNIFIEDPUSH says. */
export function mobileConfigFromEnv(env: Record<string, string | undefined> = process.env, channel?: Channel): MobileConfig {
  return {
    unifiedPush: unifiedPushFromEnv(env, channel),
    fcmKeyFile: env.GM_FCM_KEY_FILE || undefined,
    ...relayConfig(env),
    notifyDir: notifyDir(env),
    notifyFullMs: Math.max(1, Number(env.GM_NOTIFY_FULL_MINUTES) || 5) * 60000,
    notifyLocalMs: env.GM_NOTIFY_LOCAL_SECONDS === "0" ? 0 : Math.max(10, Number(env.GM_NOTIFY_LOCAL_SECONDS) || 60) * 1000,
    pushContact: env.GM_PUSH_CONTACT || undefined,
    releaseRepo: env.GM_RELEASE_REPO || undefined,
    // GM_AGENT_NOTIFY=off: no socket for agent messages (the rest of the extension runs as before).
    notifySocket: /^(off|0|false|no)$/i.test(env.GM_AGENT_NOTIFY ?? "") ? undefined : notifySocketPath(env),
    notifyLoopback: loopbackWanted(env),
    forward: forwardTargets(env.GM_NOTIFY_FORWARD).urls,
  };
}

export interface MobileExtension extends BridgeExtension {
  notifier: Notifier;
}

const NOTICES = "mobile.noticesStop";
/** How long a live connection has to answer a ping after a notice, before it is taken for dead. */
const LIVE_PROBE_MS = 30000;

/** The mobile extension, for startBridge's `extensions`. */
export function mobile(cfg: MobileConfig = {}): ExtensionFactory {
  return (host): MobileExtension => {
    // A bridge given no folder (the tests) gets a fresh one of its own, so it never reads or
    // sends to this machine's real subscriptions.
    const dir = cfg.notifyDir ?? mkdtempSync(join(tmpdir(), "gm-notify-"));
    let vapid: Promise<VapidKeys> | null = null;
    const deliveries: Record<string, Delivery> = {
      webpush: webPushDelivery(() => (vapid ??= loadVapid(dir)), { contact: cfg.pushContact || "https://github.com/bareridge/grove" }),
    };
    // Not tested on a real phone yet: off on the stable channel unless GM_UNIFIEDPUSH=on.
    if (cfg.unifiedPush ?? host.channel === "edge") deliveries.unifiedpush = unifiedPushDelivery({ http: host.http });
    if (cfg.fcmKeyFile) {
      try {
        const key = readServiceAccount(cfg.fcmKeyFile);
        deliveries.fcm = fcmDelivery(new FcmSender(key, host.http), key.project_id);
      } catch (e: any) {
        host.log(`push: Firebase is off: ${e?.message ?? e}`);
      }
    }
    if (cfg.fcmRelayProblem) host.log(`push: the push relay is off: ${cfg.fcmRelayProblem}`);
    // No key file (or a bad one): wake-ups go through the relay unless it is switched off.
    if (!deliveries.fcm && cfg.fcmRelayUrl) deliveries.fcm = fcmDelivery(new FcmRelaySender(cfg.fcmRelayUrl, host.http), "relay", { relay: true });
    const notifier = new Notifier({
      dir,
      groves: host.groves,
      herdrs: host.herdrs,
      deliveries: cfg.deliveries ?? deliveries,
      fullMs: cfg.notifyFullMs,
      localMs: cfg.notifyLocalMs,
      batchMs: cfg.notifyBatchMs,
      log: host.log,
    });
    /** A subscription the asking login may change: its own (anyone's in local mode). */
    const ownSub = (conn: Conn, id: unknown) => {
      const s = notifier.subs.get(id);
      return s && (host.allowLocal || s.user === conn.user) ? s : null;
    };
    const stopNotices = (conn: Conn) => {
      (conn.data[NOTICES] as (() => void) | undefined)?.();
      delete conn.data[NOTICES];
    };
    const appReleases = new AppReleaseProxy({
      repo: cfg.releaseRepo ?? host.env.GM_RELEASE_REPO,
      runGh: host.runGh,
      downloadAsset: cfg.downloadReleaseAsset,
    });
    const releaseChannel = (raw: string | null): Channel => (raw === "edge" ? "edge" : raw === "stable" ? "stable" : host.channel);

    // ---- agent messages ----
    const machine = host.name || host.env.GM_NAME || hostname();
    const gate = new AgentGate(cfg.agentLimits);
    const forwardTo = cfg.forward ?? [];
    const forward = cfg.forwardFn ?? forwardOnce();
    /** Tells a notice (batched, pushed, kept), or says why not. A message sent here goes on to the linked bridges too. */
    const tell = (n: Notice, local: boolean) => {
      const r = gate.pass(n);
      if ("error" in r) return { ok: false, error: r.error, retryAfter: r.retryAfter };
      if ("duplicate" in r) return { ok: true, id: r.duplicate.id, duplicate: true, devices: notifier.reaches(r.duplicate) };
      notifier.announce(r.notice);
      if (local)
        for (const url of forwardTo)
          void forward(url, r.notice).then((err) => {
            if (err) host.log(`notify: couldn't forward an agent message to ${url}: ${err}`);
          });
      return { ok: true, id: r.notice.id, devices: notifier.reaches(r.notice) };
    };
    const peerFor = cfg.peer ?? peerOf;
    // The socket's one-line requests, described in docs/bridge-protocol.md ("Agent messages").
    const onLine = async (line: string) => {
      let m: any;
      try {
        m = JSON.parse(line);
      } catch {
        return { ok: false, error: "Send one JSON object per line." };
      }
      if (m?.op === "ping") return { ok: true, machine, devices: notifier.subs.list.filter((s) => !s.prefs.quiet && s.prefs.kinds.agent !== false).length };
      if (m?.op !== "notify") return { ok: false, error: 'op is "notify" or "ping".' };
      const peer = peerFor(m.pid, m.cwd);
      if (!peer) return { ok: false, error: "That pid isn't a process of this user." };
      const msg = cleanMessage(m);
      if (typeof msg === "string") return { ok: false, error: msg };
      const where = await locateOnHost(host, peer);
      return tell(agentNotice(msg, { machine, worktree: where.worktree, agent: where.agent, pane: where.pane?.pane_id, grove: where.pane ? notifier.groveOfPane(where.pane) : null }), true);
    };
    let socket: { stop(): void } | null = null;
    let loopback: { stop(): void } | null = null;

    return {
      name: "mobile",
      notifier,
      // The messages are described in docs/bridge-protocol.md ("Notifications").
      messages: {
        "notify.get": async (conn, m) => conn.send({ t: "ok", id: m.id, ...(await notifier.info(notifier.lookup(m.delivery, m.target))) }),
        "notify.subscribe": async (conn, m) => {
          const r = await notifier.subscribe(m, conn.user);
          if (typeof r === "string") return conn.send({ t: "error", id: m.id, message: r });
          conn.send({ t: "ok", id: m.id, subscription: publicSub(r) });
        },
        "notify.prefs": async (conn, m) => {
          const s = ownSub(conn, m.sub) && (await notifier.setPrefs(m.sub, m.prefs));
          if (!s) return conn.send({ t: "error", id: m.id, message: "That device isn't subscribed." });
          conn.send({ t: "ok", id: m.id, subscription: publicSub(s) });
        },
        "notify.unsubscribe": async (conn, m) => {
          if (ownSub(conn, m.sub)) await notifier.unsubscribe(m.sub);
          conn.send({ t: "ok", id: m.id });
        },
        "notify.test": async (conn, m) => {
          if (!ownSub(conn, m.sub)) return conn.send({ t: "error", id: m.id, message: "That device isn't subscribed." });
          const r = await notifier.test(m.sub);
          conn.send(r.ok ? { t: "ok", id: m.id } : { t: "error", id: m.id, message: r.gone ? `The device's subscription has ended (${r.error}). Turn notifications off and on again.` : r.error });
        },
        "notices.watch": (conn, m) => {
          const subId = typeof m.sub === "string" && ownSub(conn, m.sub) ? m.sub : undefined;
          const live = m.live === true && !!subId;
          const before = conn.data[NOTICES] as (() => void) | undefined;
          conn.data[NOTICES] = notifier.listen(
            (notices) => {
              conn.send({ t: "notices", notices });
              // A dead connection is found out well within LIVE_MS, so its notices are pushed.
              if (live) conn.checkAlive?.(cfg.liveProbeMs ?? LIVE_PROBE_MS);
            },
            typeof m.since === "number" && Number.isFinite(m.since) ? m.since : undefined,
            subId,
            live,
          );
          // Stopped after the new one listens: watching again on one connection isn't the app leaving.
          before?.();
        },
        "notices.unwatch": (conn) => stopNotices(conn),
        "notices.history": (conn, m) => conn.send({ t: "ok", id: m.id, notices: notifier.history({ kind: m.kind, before: m.before, limit: m.limit }) }),
        "notify.forward": (conn, m) => {
          const n = forwardedNotice(m.notice);
          if (typeof n === "string") return conn.send({ t: "error", id: m.id, message: n });
          const r = tell(n, false); // never forwarded again: two bridges that list each other don't loop
          conn.send(r.ok ? { t: "ok", id: m.id, duplicate: r.duplicate === true } : { t: "error", id: m.id, message: r.error });
        },
      },
      http: {
        "/app-release": async (req, { url, cors }) => {
          if (req.method !== "GET") return null;
          const ch = releaseChannel(url.searchParams.get("channel"));
          const refresh = url.searchParams.get("refresh") === "1";
          try {
            const found = await appReleases.latest(ch, refresh);
            if (!found) return Response.json({ error: `No ${ch} Android release found.` }, { status: 404, headers: cors });
            return Response.json(toPublicRelease(found), { headers: { ...cors, "cache-control": "no-store" } });
          } catch (e: any) {
            return Response.json({ error: e?.message ?? "Could not read GitHub Releases." }, { status: 502, headers: cors });
          }
        },
        "/app-release/apk": async (req, { url, cors }) => {
          if (req.method !== "GET") return null;
          const ch = releaseChannel(url.searchParams.get("channel"));
          const refresh = url.searchParams.get("refresh") === "1";
          try {
            const got = await appReleases.download(ch, refresh);
            if (!got) return new Response(`No ${ch} Android release found.`, { status: 404, headers: cors });
            const safeName = got.info.assetName.replace(/[^A-Za-z0-9._-]/g, "_");
            const headers: Record<string, string> = {
              ...cors,
              "content-type": "application/vnd.android.package-archive",
              "content-disposition": `attachment; filename="${safeName}"`,
              "cache-control": "no-store",
            };
            if (got.info.size > 0) headers["content-length"] = String(got.info.size);
            return new Response(got.body as BodyInit, { headers });
          } catch (e: any) {
            return Response.json({ error: e?.message ?? "Could not download APK." }, { status: 502, headers: cors });
          }
        },
        "/file": async (req, { url, user, cors }) => {
          if (req.method === "OPTIONS") {
            return new Response(null, {
              status: 204,
              headers: Object.keys(cors).length ? { ...cors, "access-control-allow-methods": "GET, OPTIONS" } : {},
            });
          }
          if (req.method !== "GET") return null;
          const rawPath = url.searchParams.get("path");
          const pane = url.searchParams.get("pane");
          let worktree: string | null = null;
          if (pane) {
            const found = host.herdrs.pane(pane);
            if (!found) return Response.json({ error: "No such pane." }, { status: 404, headers: { ...cors, "cache-control": "no-store" } });
            const wt = await host.groves.worktree({ workspace: found.pane.workspace_id });
            worktree = typeof wt === "string" ? null : wt.path;
          }
          const res = await readAllowedFile({
            rawPath,
            pane,
            worktree,
            uploadDir: host.uploadDir,
            env: host.env,
            notifyDir: dir,
            maxBytes: cfg.maxFileBytes,
          });
          if (!res.ok) {
            return Response.json({ error: res.error }, { status: res.status, headers: { ...cors, "cache-control": "no-store" } });
          }
          const entry: FileAuditEntry = {
            at: Date.now(),
            user,
            path: res.path,
            type: res.type,
            bytes: res.bytes.byteLength,
            ...(pane ? { pane } : {}),
          };
          host.log(`file: ${entry.user} served ${entry.path} (${entry.type}, ${entry.bytes} B${entry.pane ? `, pane ${entry.pane}` : ""})`);
          cfg.auditFile?.(entry);
          const headers: Record<string, string> = {
            ...cors,
            "content-type": res.type,
            "content-length": String(res.bytes.byteLength),
            "x-content-type-options": "nosniff",
            "cache-control": "no-store",
          };
          if (res.isHtmlOrSvg) {
            headers["content-security-policy"] =
              "sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; font-src data:";
            headers["referrer-policy"] = "no-referrer";
          }
          return new Response(res.bytes as BodyInit, { status: 200, headers });
        },
      },
      start: async () => {
        await notifier.start();
        if (!cfg.notifySocket) return;
        // If the socket can't be made, agent messages are off and everything else runs on.
        try {
          socket = listenLines({ path: cfg.notifySocket, handle: onLine, name: "notify", log: host.log });
          host.log(`notify: agent messages on ${cfg.notifySocket}${forwardTo.length ? `, forwarded to ${forwardTo.join(", ")}` : ""}`);
          if (cfg.notifyLoopback) {
            try {
              loopback = listenLoopback({ file: loopbackFile(cfg.notifySocket), handle: onLine, name: "notify", log: host.log });
              host.log(`notify: and on loopback, port and token in ${loopbackFile(cfg.notifySocket)}`);
            } catch (e: any) {
              host.log(`notify: no loopback listener: ${e?.message ?? e}`);
            }
          }
        } catch (e: any) {
          host.log(`notify: no agent messages: couldn't listen on ${cfg.notifySocket}: ${e?.message ?? e}`);
        }
      },
      stop: () => {
        notifier.stop();
        socket?.stop();
        socket = null;
        loopback?.stop();
        loopback = null;
      },
      close: stopNotices,
    };
  };
}
