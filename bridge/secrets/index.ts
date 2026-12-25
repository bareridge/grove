// The secrets extension: a 1Password secret broker. An agent asks on a local socket for a
// reference, the bridge tells paired phones (no secret in it), and only a phone's signed
// approval releases the value, to the asking process alone. See docs/bridge-protocol.md
// ("Secrets") for the messages and the README for setting it up.
// Nothing in the core imports this folder; bridge/main.ts adds it unless GM_SECRETS=off.
import { appendFileSync, mkdirSync } from "node:fs";
import { hostname, homedir } from "node:os";
import { join } from "node:path";
import type { BridgeExtension, Conn, ExtensionFactory } from "../extension";
import { Broker, LINK_TRUST_WHAT, type AuditEntry, type PendingRequest } from "./broker";
import { DeviceKeys } from "./keys";
import { opReader, tokenFile, type RunOp, runOp } from "./op";
import { locateOnHost, worktreeName, type Where } from "../peer";
import { listenLoopback, loopbackFile, loopbackWanted } from "../peer";
import { listenSecrets, secretsHandle } from "./socket";
import { secretWeb } from "./web";
import { MAX_FILE } from "./input";
import { linkMessages, LinkTrust, trustList } from "./link";
import { LinkClient, linkTargets } from "./link-client";
import type { VaultFactory } from "./vault";

/** What a phone's push needs to know of a request: the shape of a mobile `Notice`, with no secret in it. */
export interface SecretNotice {
  id: string;
  kind: "waiting";
  what: "secret requested";
  grove: string;
  groveName: string;
  title: string;
  body: string;
  tag: string;
  pane?: string;
  at: number;
}

export interface SecretsConfig {
  /** `GM_SECRETS=off` turns it all off. */
  enabled?: boolean;
  /** Where the paired devices' public keys and the audit trail are kept (GM_SECRETS_DIR). */
  dir?: string;
  /** The request socket (GM_SECRETS_SOCKET). */
  socketPath?: string;
  /** The one vault that may be asked of (GM_SECRETS_VAULT, default "Grove"). */
  vault?: string;
  /** The 1Password source (`GM_SECRETS_OP=on`): off unless set. Typed input needs no 1Password. */
  op?: boolean;
  /** The service account's token file (GM_SECRETS_TOKEN_FILE). */
  tokenFile?: string;
  /** Tests give their own `op`. */
  runOp?: RunOp;
  /** Tests give a reader that doesn't need a token file. */
  readSecret?: (ref: string) => Promise<string>;
  /** How a notice reaches paired devices: the mobile extension's notifier, given by main.ts. */
  notify?: (n: SecretNotice) => void;
  ttlMs?: number;
  inputTtlMs?: number;
  approveTtlMs?: number;
  grantMs?: number;
  /** The vault (bridge/secrets/vault/), given by main.ts only when GM_VAULT=on: absent, none of its code is loaded. */
  sealed?: VaultFactory;
  /** This bridge's address for links (`https://<name>`): given by main.ts, which knows the port. Absent: no link is printed. */
  baseUrl?: () => Promise<string | null>;
  /**
   * One passkey for linked machines (opt-in; both off by default, and then nothing about them exists).
   * `links` (GM_SECRETS_LINKS): peers (WebSocket addresses) whose typed requests this bridge also shows a page for.
   * `trust` (GM_SECRETS_TRUST): origins of linked bridges whose passkeys this bridge's phone may approve to answer here.
   */
  links?: string[];
  trust?: string[];
  /** Tests give their own WebSocket for the link to a peer. */
  linkWS?: typeof WebSocket;
  /** Tests give their own view of /proc. */
  peer?: Parameters<typeof listenSecrets>[0]["peer"];
  /** Also take the requests on 127.0.0.1 behind a handshake, for Python on Windows (GM_LOOPBACK; on by default there only). */
  loopback?: boolean;
}

const defaultDir = (env: Record<string, string | undefined>) => env.GM_SECRETS_DIR || join(env.HOME || homedir(), ".config", "grove-bridge", "secrets");

export function secretsConfigFromEnv(env: Record<string, string | undefined> = process.env): SecretsConfig {
  const dir = defaultDir(env);
  return {
    enabled: !/^(off|0|false|no)$/i.test(env.GM_SECRETS ?? ""),
    dir,
    socketPath: env.GM_SECRETS_SOCKET || (env.XDG_RUNTIME_DIR ? join(env.XDG_RUNTIME_DIR, "grove-bridge", "secrets.sock") : join(dir, "secrets.sock")),
    vault: env.GM_SECRETS_VAULT || "Grove",
    op: /^(on|1|true|yes)$/i.test(env.GM_SECRETS_OP ?? ""),
    tokenFile: tokenFile(env),
    links: linkTargets(env.GM_SECRETS_LINKS).urls,
    trust: trustList(env.GM_SECRETS_TRUST).origins,
  };
}

export interface SecretsExtension extends BridgeExtension {
  broker: Broker;
  keys: DeviceKeys;
  socketPath: string;
}

/** "repo/folder": the last two parts of a path, which names a worktree (`<dev>/<repo>/<folder>`). */
export { worktreeName };

export function secrets(cfg: SecretsConfig = {}): ExtensionFactory {
  return (host): SecretsExtension => {
    const dir = cfg.dir ?? defaultDir(host.env);
    const socketPath = cfg.socketPath ?? join(dir, "secrets.sock");
    const keys = new DeviceKeys(join(dir, "devices.json"));
    const watchers = new Set<Conn>();
    const audit = (e: AuditEntry) => {
      try {
        mkdirSync(dir, { recursive: true, mode: 0o700 });
        appendFileSync(join(dir, "audit.log"), JSON.stringify(e) + "\n", { mode: 0o600 });
      } catch (err: any) {
        host.log(`secrets: couldn't write the audit trail: ${err?.message ?? err}`);
      }
    };
    let link: ReturnType<typeof linkMessages> | null = null;
    const onChange = (pending: PendingRequest[], added?: PendingRequest) => {
      link?.changed();
      for (const c of watchers) c.send({ t: "secrets.pending", requests: pending, files: true, fileMax: MAX_FILE });
      if (added)
        cfg.notify?.({
          id: `secret:${added.id}`,
          kind: "waiting",
          what: "secret requested",
          grove: "",
          groveName: "",
          // Where and who and which reference: never a value, and not the agent's own reason text.
          title: added.what === LINK_TRUST_WHAT ? "Linked bridge passkey: approve on this phone" : added.op === "enroll" ? "Vault in a browser: approve on this phone" : `${added.kind === "pair" ? "Browser passkey" : added.kind === "approve" ? "Approval requested" : "Secret requested"}: ${added.kind === "pair" ? "approve on this phone" : added.worktree || "an agent"}`,
          body: added.what === LINK_TRUST_WHAT ? `A linked bridge asks this one to trust a passkey (${(added.detail ?? "").split("\n").join(", ")})` : added.op === "enroll" ? `A browser asks to keep a copy of the vault key behind a passkey (${(added.detail ?? "").split("\n").join(", ")})` : added.kind === "pair" ? `A browser asks to register a passkey (${(added.detail ?? "").split("\n").join(", ")})` : `${added.agent || "An agent"} ${added.kind === "approve" ? `asks to ${added.what}` : `wants ${added.kind === "input" ? `a value for ${added.name}` : added.kind === "vault" ? `to unseal the vault to ${added.op}${added.name ? ` ${added.name}` : ""}` : added.ref}`}`,
          tag: `secret:${added.id}`,
          at: Date.now(),
        });
    };
    const broker = new Broker({
      keys,
      machine: host.env.GM_NAME || hostname(),
      readSecret: cfg.readSecret ?? opReader(cfg.tokenFile ?? tokenFile(host.env), cfg.runOp ?? runOp),
      audit,
      onChange,
      vault: cfg.vault ?? host.env.GM_SECRETS_VAULT ?? "Grove",
      op: () => cfg.op ?? /^(on|1|true|yes)$/i.test(host.env.GM_SECRETS_OP ?? ""),
      inputTtlMs: cfg.inputTtlMs,
      approveTtlMs: cfg.approveTtlMs,
      ttlMs: cfg.ttlMs,
      grantMs: cfg.grantMs,
      enabled: () => cfg.enabled !== false,
    });
    /** The worktree and agent for a process: the agent pane that holds it (the one running it, when several share a directory). */
    const locate = async (peer: { pid: number; cwd: string }): Promise<Where> => {
      const { worktree, agent } = await locateOnHost(host, peer);
      return { worktree, agent };
    };
    // The vault is a part of this extension (it shares the paired devices, the pending list and the audit trail), and it is
    // contained: whatever it does wrong, the rest of this extension and the bridge go on.
    let vaultPart: ReturnType<VaultFactory> | null = null;
    try {
      vaultPart = cfg.sealed?.({ broker, log: host.log }) ?? null;
    } catch (e: any) {
      host.log(`vault: not started: ${String(e?.message ?? e).slice(0, 100)}`);
    }
    // One passkey for linked machines: each half exists only when its own setting names something.
    const linkTrust = cfg.trust?.length ? new LinkTrust(join(dir, "linked-passkeys.json"), cfg.trust) : null;
    link = linkTrust ? linkMessages({ trust: linkTrust, broker }) : null;
    const linkClient = cfg.links?.length ? new LinkClient(cfg.links, { origin: async () => (await cfg.baseUrl?.()) ?? null, log: host.log, WS: cfg.linkWS }) : null;
    const web = secretWeb({ broker, keys, vault: vaultPart?.browser, link: linkClient ?? undefined });
    /** A passkey of this bridge was removed: tell the peers that trusted it (best effort: a peer's own removal is what counts). */
    const untrustEverywhere = (credentialId: string) => {
      for (const p of linkClient?.peers ?? []) if (p.connected && p.origin) void p.ask("secrets.link.untrust", { origin: p.origin, credentialId });
    };
    let socket: { stop(): void } | null = null;
    let loopback: { stop(): void } | null = null;
    const stopWatching = (conn: Conn) => void watchers.delete(conn);

    return {
      name: "secrets",
      broker,
      keys,
      socketPath,
      // The page where a person types a requested value, approved with a passkey (bridge/secrets/web.ts).
      httpPrefix: {
        "/secret/": (req, ctx) => (cfg.enabled === false ? null : web(req, ctx)),
      },
      // The messages are described in docs/bridge-protocol.md ("Secrets").
      messages: {
        ...vaultPart?.messages,
        ...link?.messages,
        "secrets.register": async (conn, m) => {
          const err = await keys.register(m);
          conn.send(err ? { t: "error", id: m.id, message: err } : { t: "ok", id: m.id });
        },
        "secrets.watch": (conn, m) => {
          watchers.add(conn);
          conn.send({ t: "secrets.pending", requests: broker.pending(), files: true, fileMax: MAX_FILE });
          conn.send({ t: "ok", id: m.id });
        },
        "secrets.unwatch": (conn, m) => {
          stopWatching(conn);
          conn.send({ t: "ok", id: m.id });
        },
        // Passkeys registered from a desktop browser: listed and removed here (a phone has no entry in this list).
        "secrets.passkeys": (conn, m) => conn.send({ t: "secrets.passkeys", id: m.id, passkeys: [...keys.passkeyList(), ...(linkTrust?.summary() ?? [])] }),
        "secrets.passkey.remove": async (conn, m) => {
          if (linkTrust && (await linkTrust.remove(m.device))) {
            broker.record({ event: "unpaired", device: m.device, note: "linked passkey" });
            link?.changed(); // the watching bridges' pages stop offering it
            return conn.send({ t: "ok", id: m.id });
          }
          const credentialId = keys.get(m.device)?.credentialId;
          if (!(await keys.removePasskey(m.device))) return conn.send({ t: "error", id: m.id, message: "No passkey has that id." });
          broker.record({ event: "unpaired", device: m.device, note: "passkey" });
          conn.send({ t: "ok", id: m.id });
          if (credentialId) untrustEverywhere(credentialId);
        },
        "secrets.provide": (conn, m) => {
          const err = broker.provide(m);
          conn.send(err ? { t: "error", id: m.id, message: err } : { t: "ok", id: m.id });
        },
        "secrets.decide": async (conn, m) => {
          const err = await broker.decide(m);
          conn.send(err ? { t: "error", id: m.id, message: err } : { t: "ok", id: m.id });
        },
      },
      start: async () => {
        if (cfg.enabled === false) return;
        await keys.load();
        await linkTrust?.load();
        for (const bad of trustList(host.env.GM_SECRETS_TRUST).bad) host.log(`secrets: GM_SECRETS_TRUST: "${bad.slice(0, 60)}" isn't an https origin; ignored`);
        for (const bad of linkTargets(host.env.GM_SECRETS_LINKS).bad) host.log(`secrets: GM_SECRETS_LINKS: "${bad.slice(0, 60)}" isn't a bridge address; ignored`);
        linkClient?.start();
        const asking: Parameters<typeof listenSecrets>[0] = { path: socketPath, broker, keys, locate, peer: cfg.peer, ops: vaultPart?.socketOps, baseUrl: cfg.baseUrl, log: host.log, linkPending: linkClient ? () => linkClient.peers.map((p) => ({ key: p.key, requests: p.connected ? p.requests : [] })) : undefined, linkedPasskeys: linkTrust ? () => linkTrust.summary() : undefined, removeLinked: linkTrust ? async (id) => ((await linkTrust.remove(id)) ? (link?.changed(), true) : false) : undefined, passkeyRemoved: untrustEverywhere };
        socket = listenSecrets(asking);
        // Python on Windows has no Unix sockets: the same requests on a loopback port, behind a handshake (bridge/peer.ts).
        // If its token file cannot be locked down to this user the listener is not made: there is no weaker way in.
        if (cfg.loopback ?? loopbackWanted(host.env)) {
          try {
            loopback = listenLoopback({ file: loopbackFile(socketPath), handle: secretsHandle(asking), name: "secrets", log: host.log });
            host.log(`secrets: and on loopback, port and token in ${loopbackFile(socketPath)}`);
          } catch (e: any) {
            host.log(`secrets: no loopback listener: ${e?.message ?? e}`);
          }
        }
        host.log(`secrets: asking on ${socketPath}; ${keys.list.length} paired device${keys.list.length === 1 ? "" : "s"}`);
      },
      stop: () => {
        broker.stop();
        linkClient?.stop();
        vaultPart?.stop();
        socket?.stop();
        socket = null;
        loopback?.stop();
        loopback = null;
      },
      close: (conn) => (stopWatching(conn), link?.close(conn)),
    };
  };
}
