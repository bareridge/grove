// Running OpenBao (`bao`) for one approved operation, and nothing longer. The vault does
// not run between requests: for each one the bridge starts `bao server`, which comes up
// sealed, unseals it with the key the phone sent, does the one thing under `grove/`,
// seals it and stops it. A watchdog stops it whatever state it is in, and a stopped bao is
// a sealed one, so a crash or a hang ends sealed. See docs/vault.md.
//
// What this file never does: write the unseal key anywhere (it goes in a request body over
// the vault's own Unix socket, never in argv or the environment), log or keep a value, or
// put anything but a fixed message in an error (bao's own errors name paths and states,
// never values, and are cut short).
import { createHash } from "node:crypto";
import { chmodSync, closeSync, existsSync, mkdirSync, openSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir, userInfo } from "node:os";
import { join } from "node:path";
import { winKillOnClose } from "./winjob";

/** A vault failure with a message that is safe to show: never a key, a value or a token. */
export class VaultError extends Error {
  constructor(message: string, readonly code: "missing" | "tampered" | "start" | "unseal" | "failed" | "timeout" | "notfound" = "failed") {
    super(message);
  }
}

export interface BaoOptions {
  /** The vault directory (GM_VAULT_DIR). */
  dir: string;
  /** `process.platform`, forced by tests. */
  platform?: string;
  /** The whole operation, start to stop, may take this long (default 30 s). */
  timeoutMs?: number;
  /** How long the vault gets to come up (default 15 s). */
  startMs?: number;
  /** Where `fetch` goes, for tests that need a different transport. */
  fetchUnix?: (url: string, init: RequestInit & { unix: string }) => Promise<Response>;
  /** The environment bao is started with: only what it needs (tests add to it). */
  env?: Record<string, string | undefined>;
}

export const policyName = "grove-bridge";

/** Where everything lives inside the vault directory. */
export const paths = (dir: string, platform: string = process.platform) => ({
  bin: join(dir, platform === "win32" ? "bao.exe" : "bao"),
  sum: join(dir, "bao.sha256"),
  tmpl: join(dir, "config", "grove.hcl.tmpl"),
  policy: join(dir, "config", "grove-bridge-policy.hcl"),
  conf: join(dir, "grove.hcl"),
  sock: join(dir, "bao.sock"),
  data: join(dir, "data"),
  approle: join(dir, "approle"),
  log: join(dir, "server.log"),
});

export const defaultVaultDir = (env: Record<string, string | undefined>) => env.GM_VAULT_DIR || join(env.HOME || env.USERPROFILE || homedir(), ".local", "share", "grove-bridge", "vault");

const sha256File = (file: string) => createHash("sha256").update(readFileSync(file)).digest("hex");

/** Whether the binary is installed and is the one that was checked when it was installed. */
export function checkBinary(dir: string, platform: string = process.platform): void {
  const p = paths(dir, platform);
  if (!existsSync(p.bin) || !existsSync(p.tmpl) || !existsSync(p.policy)) throw new VaultError("The vault isn't installed on this machine (no bao binary).", "missing");
  let want = "";
  try {
    want = readFileSync(p.sum, "utf8").trim();
  } catch {}
  // Hashed at every start: a swapped binary would see the unseal key.
  if (!/^[0-9a-f]{64}$/.test(want) || sha256File(p.bin) !== want) throw new VaultError("The bao binary isn't the one that was installed (its checksum differs). Install it again.", "tampered");
}

/** The server configuration: the fork's template with the directory and the owner filled in. */
export function renderConfig(tmpl: string, o: { dir: string; user: string; group: string; platform?: string }): string {
  const win = (o.platform ?? process.platform) === "win32";
  // Forward slashes on Windows (C:/...): HCL reads a backslash as an escape.
  const dir = win ? o.dir.replace(/\\/g, "/") : o.dir;
  const lines = tmpl.replace(/\r\n?/g, "\n").split("\n");
  // Windows has no Unix owners or modes: the lines the template marks are dropped.
  const kept = win ? lines.filter((l) => !/#\s*unix-only\s*$/.test(l)) : lines;
  return kept.join("\n").replaceAll("@VAULT_DIR@", dir).replaceAll("@USER@", o.user).replaceAll("@GROUP@", o.group);
}

const groupName = (): string => {
  try {
    // `id -gn` isn't there on Windows; the group only matters on Unix.
    const r = Bun.spawnSync(["id", "-gn"]);
    return r.success ? String(r.stdout).trim() : String(userInfo().gid);
  } catch {
    return "";
  }
};

/** Makes the vault directory owner-only: mode 0700, or an owner-only NTFS ACL on Windows. */
export function ensureDir(dir: string, platform: string = process.platform): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  if (platform === "win32") {
    // Inheritance off, full control for this user only; the data, socket and audit log inherit it.
    const user = process.env.USERNAME || userInfo().username;
    const r = Bun.spawnSync(["icacls", dir, "/inheritance:r", "/grant:r", `${user}:(OI)(CI)F`]);
    if (!r.success) throw new VaultError("Couldn't make the vault folder owner-only (icacls failed).", "start");
    return;
  }
  chmodSync(dir, 0o700);
}

/** Runs `sh` beside bao to kill it at the deadline even if the bridge is gone (Linux and macOS). */
// It kills only if the pid is still a `bao` (Linux prints `bao`, macOS the whole path), never a process that took the pid after bao ended.
const KILLER = 'sleep "$1"; case "$(ps -p "$2" -o comm= 2>/dev/null)" in bao|*/bao) kill -9 "$2";; esac';

const minimalEnv = (platform: string, extra: Record<string, string | undefined> = {}): Record<string, string> => {
  const src = process.env;
  const keep = platform === "win32" ? ["PATH", "SystemRoot", "USERPROFILE", "TEMP", "TMP"] : ["PATH", "HOME"];
  const env: Record<string, string> = {};
  for (const k of keep) if (src[k]) env[k] = src[k]!;
  for (const [k, v] of Object.entries(extra)) if (v !== undefined) env[k] = v;
  return env;
};

type Json = Record<string, any>;

/** A request to the running vault. Its `token` is the short-lived one, never the root. */
export interface Client {
  call(method: string, path: string, body?: Json, token?: string): Promise<Json | null>;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export class Bao {
  private platform: string;
  private p: ReturnType<typeof paths>;
  private timeoutMs: number;
  private startMs: number;
  /** One operation at a time: the socket and the storage are single-user. */
  private chain: Promise<unknown> = Promise.resolve();

  constructor(private o: BaoOptions) {
    this.platform = o.platform ?? process.platform;
    this.p = paths(o.dir, this.platform);
    this.timeoutMs = o.timeoutMs ?? 30000;
    this.startMs = o.startMs ?? 15000;
  }

  /** Whether the vault has been set up here: its storage and the bridge's AppRole exist. */
  get isSetUp(): boolean {
    return existsSync(this.p.approle) && existsSync(this.p.data);
  }
  get isInstalled(): boolean {
    try {
      checkBinary(this.o.dir, this.platform);
      return true;
    } catch {
      return false;
    }
  }

  /** Runs `fn` with a running, sealed bao, then stops it: whatever `fn` does, the vault ends the run stopped. */
  private session<T>(fn: (c: Client) => Promise<T>): Promise<T> {
    const run = this.chain.then(() => this.runOnce(fn));
    this.chain = run.catch(() => {});
    return run;
  }

  private async runOnce<T>(fn: (c: Client) => Promise<T>): Promise<T> {
    checkBinary(this.o.dir, this.platform);
    ensureDir(this.o.dir, this.platform);
    const conf = renderConfig(readFileSync(this.p.tmpl, "utf8"), { dir: this.o.dir, user: userInfo().username, group: groupName(), platform: this.platform });
    writeFileSync(this.p.conf, conf, { mode: 0o600 });
    try {
      unlinkSync(this.p.sock);
    } catch {}
    const log = openSync(this.p.log, "w", 0o600);
    const deadline = Math.ceil(this.timeoutMs / 1000);
    let proc: ReturnType<typeof Bun.spawn> | null = null;
    let killer: ReturnType<typeof Bun.spawn> | null = null;
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      proc?.kill(9);
    }, this.timeoutMs);
    try {
      try {
        proc = Bun.spawn([this.p.bin, "server", `-config=${this.p.conf}`], { env: minimalEnv(this.platform, this.o.env), stdin: "ignore", stdout: log, stderr: log, windowsHide: true } as any);
      } catch {
        throw new VaultError("The vault couldn't be started (bao won't run on this machine).", "start");
      }
      if (this.platform === "win32") winKillOnClose(proc.pid);
      else killer = Bun.spawn(["sh", "-c", KILLER, "sh", String(deadline), String(proc.pid)], { stdin: "ignore", stdout: "ignore", stderr: "ignore" });
      const exited = proc.exited.then(() => "exited" as const);
      const client = this.client();
      const up = await Promise.race([this.waitUp(client), exited]);
      if (up === "exited" || up !== true) throw new VaultError("The vault didn't start. Its own log is server.log in the vault folder.", "start");
      return await Promise.race([fn(client), exited.then(() => Promise.reject(new VaultError(timedOut ? "The vault took too long and was stopped." : "The vault stopped in the middle of the request.", timedOut ? "timeout" : "failed")))]);
    } catch (e) {
      if (timedOut && !(e instanceof VaultError && e.code === "timeout")) throw new VaultError("The vault took too long and was stopped.", "timeout");
      throw e;
    } finally {
      clearTimeout(timer);
      // Stopping bao seals it: nothing is kept unsealed across a stop.
      try {
        proc?.kill(9);
        await proc?.exited;
      } catch {}
      killer?.kill(9);
      closeSync(log);
      try {
        unlinkSync(this.p.sock);
      } catch {}
    }
  }

  private client(): Client {
    const get = this.o.fetchUnix ?? ((url, init) => fetch(url, init as any));
    return {
      call: async (method, path, body, token) => {
        const headers: Record<string, string> = { "content-type": "application/json" };
        if (token) headers["x-vault-token"] = token;
        let res: Response;
        try {
          res = await get(`http://bao/v1/${path}`, { method, headers, body: body ? JSON.stringify(body) : undefined, unix: this.p.sock });
        } catch {
          throw new VaultError("The vault stopped answering.", "failed");
        }
        const text = await res.text();
        let json: Json | null = null;
        try {
          json = text ? JSON.parse(text) : null;
        } catch {}
        if (res.status === 404 && !json?.errors?.length) return null;
        if (!res.ok) {
          // bao's own errors say what was wrong (a state, a path); never a value. Cut short anyway.
          const why = Array.isArray(json?.errors) && json!.errors.length ? String(json!.errors[0]).slice(0, 160) : `status ${res.status}`;
          throw new VaultError(`The vault refused: ${why}`, res.status === 403 ? "unseal" : "failed");
        }
        return json;
      },
    };
  }

  private async waitUp(c: Client): Promise<boolean> {
    for (const start = Date.now(); Date.now() - start < this.startMs; ) {
      if (existsSync(this.p.sock)) {
        try {
          await c.call("GET", "sys/seal-status");
          return true;
        } catch {}
      }
      await sleep(40);
    }
    return false;
  }

  /** The AppRole login and the unseal, for one operation: a token that lasts 60 seconds. */
  private async open(c: Client, unsealKey: string): Promise<string> {
    let status: Json | null;
    try {
      status = await c.call("PUT", "sys/unseal", { key: unsealKey });
    } catch (e) {
      throw new VaultError("The vault wouldn't unseal with that key.", "unseal");
    }
    if (!status || status.sealed !== false) throw new VaultError("The vault wouldn't unseal with that key.", "unseal");
    return await this.login(c);
  }

  private async login(c: Client): Promise<string> {
    let cred: { role_id?: string; secret_id?: string };
    try {
      cred = JSON.parse(readFileSync(this.p.approle, "utf8"));
    } catch {
      throw new VaultError("The vault's credentials for the bridge are missing or unreadable. Set the vault up again.", "failed");
    }
    const r = await c.call("POST", "auth/approle/login", { role_id: cred.role_id, secret_id: cred.secret_id });
    const token = r?.auth?.client_token;
    if (typeof token !== "string") throw new VaultError("The vault wouldn't give the bridge a token.", "failed");
    return token;
  }

  /** Seals through the bridge's token (the policy allows it), then the process is stopped. */
  private async seal(c: Client, token: string) {
    try {
      await c.call("PUT", "sys/seal", undefined, token);
    } catch {} // stopping it seals it anyway
  }

  /** Unseals with the phone's key, runs `fn` with a client and the token, and seals. */
  with<T>(unsealKey: string, fn: (api: Api) => Promise<T>): Promise<T> {
    return this.session(async (c) => {
      const token = await this.open(c, unsealKey);
      try {
        return await fn(api(c, token));
      } finally {
        await this.seal(c, token);
      }
    });
  }

  /**
   * First-time setup: initialise (one key, threshold one), unseal, mount `grove/`, write the
   * policy, make the AppRole, keep its credentials in `approle`, revoke the root token and
   * seal. Returns the unseal key, for the phone: it is kept nowhere here.
   */
  setup(): Promise<string> {
    return this.session(async (c) => {
      if (this.isSetUp) throw new VaultError("The vault is already set up. To start again, remove its folder.", "failed");
      const policy = readFileSync(this.p.policy, "utf8");
      const init = await c.call("PUT", "sys/init", { secret_shares: 1, secret_threshold: 1 });
      const key = init?.keys_base64?.[0];
      const root = init?.root_token;
      if (typeof key !== "string" || typeof root !== "string") throw new VaultError("The vault didn't initialise.", "failed");
      try {
        const st = await c.call("PUT", "sys/unseal", { key });
        if (st?.sealed !== false) throw new VaultError("The vault wouldn't unseal after it was initialised.", "failed");
        await c.call("POST", "sys/mounts/grove", { type: "kv", options: { version: "2" } }, root);
        await c.call("PUT", `sys/policies/acl/${policyName}`, { policy }, root);
        await c.call("POST", "sys/auth/approle", { type: "approle" }, root);
        await c.call("POST", `auth/approle/role/${policyName}`, { token_policies: policyName, token_ttl: "60s", token_max_ttl: "120s" }, root);
        const role = (await c.call("GET", `auth/approle/role/${policyName}/role-id`, undefined, root))?.data?.role_id;
        const secret = (await c.call("POST", `auth/approle/role/${policyName}/secret-id`, {}, root))?.data?.secret_id;
        if (typeof role !== "string" || typeof secret !== "string") throw new VaultError("The vault didn't make the bridge's credentials.", "failed");
        writeFileSync(this.p.approle, JSON.stringify({ role_id: role, secret_id: secret }), { mode: 0o600 });
        // The root token is revoked: Grove keeps none, and nothing can be done with root afterwards.
        await c.call("POST", "auth/token/revoke-self", undefined, root);
        const token = await this.login(c);
        await this.seal(c, token);
      } catch (e) {
        // A half-made vault is worse than none: start again from nothing.
        try {
          unlinkSync(this.p.approle);
        } catch {}
        throw e;
      }
      return key;
    });
  }
}

/** What one approved operation may do: use `grove/`, nothing else. */
export interface Api {
  /** A file is kept as base64 in `value`, with `kind: "file"` and its name beside it; a text value is as it always was. */
  put(name: string, value: string, file?: { kind: "file"; filename: string }): Promise<void>;
  get(name: string): Promise<string>;
  /** `get`, and what kind of value it is (a file's name is shown, never used as a path). */
  entry(name: string): Promise<{ value: string; kind?: "file"; filename?: string }>;
  list(): Promise<string[]>;
  forget(name: string): Promise<void>;
}

function api(c: Client, token: string): Api {
  return {
    async put(name, value, file) {
      await c.call("POST", `grove/data/${name}`, { data: file ? { value, kind: file.kind, filename: file.filename } : { value } }, token);
    },
    async entry(name) {
      const r = await c.call("GET", `grove/data/${name}`, undefined, token);
      const d = r?.data?.data;
      if (typeof d?.value !== "string") throw new VaultError(`The vault has no secret called ${name}.`, "notfound");
      return d.kind === "file" && typeof d.filename === "string" ? { value: d.value, kind: "file", filename: d.filename } : { value: d.value };
    },
    async get(name) {
      const r = await c.call("GET", `grove/data/${name}`, undefined, token);
      const v = r?.data?.data?.value;
      if (typeof v !== "string") throw new VaultError(`The vault has no secret called ${name}.`, "notfound");
      return v;
    },
    async list() {
      const r = await c.call("GET", "grove/metadata/?list=true", undefined, token);
      const keys = r?.data?.keys;
      return Array.isArray(keys) ? keys.filter((k): k is string => typeof k === "string" && !k.endsWith("/")).sort() : [];
    },
    async forget(name) {
      // The metadata path removes every version of it.
      await c.call("DELETE", `grove/metadata/${name}`, undefined, token);
    },
  };
}
