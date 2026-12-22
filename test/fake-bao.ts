#!/usr/bin/env bun
// A stand-in for OpenBao's `bao`, enough of its HTTP API for the bridge's vault code: it
// starts SEALED on the Unix socket its config names, and keeps its (made-up) state in the
// vault folder, so a restart finds it as the last run left it. FAKE_BAO_MODE (in its
// environment) makes it misbehave: `crash-on-put` exits mid-write, `hang` never answers,
// `garbage` answers with what isn't JSON, `slow-start` takes seconds to listen, `log-body`
// writes every request body to its log (what a vault must not do: for the leak test's sake).
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

const conf = (process.argv.find((a) => a.startsWith("-config=")) ?? "").slice(8);
const text = readFileSync(conf, "utf8");
const sock = /address\s*=\s*"([^"]+)"/.exec(text)![1];
const dir = dirname(sock);
const stateFile = join(dir, "data", "fake-state.json");
const mode = process.env.FAKE_BAO_MODE ?? "";
// Made up: a real unseal key is 32 random bytes in base64.
const KEY = "ZmFrZS11bnNlYWwta2V5LWZvci10ZXN0cy0xMjM0NTY=";
type State = { init: boolean; approle: boolean; revoked: boolean; kv: Record<string, any>; secretId: string };
const load = (): State => (existsSync(stateFile) ? JSON.parse(readFileSync(stateFile, "utf8")) : { init: false, approle: false, revoked: false, kv: {}, secretId: "" });
const save = (s: State) => (mkdirSync(join(dir, "data"), { recursive: true }), writeFileSync(stateFile, JSON.stringify(s)));
let sealed = true;
const tokens = new Set<string>();
writeFileSync(join(dir, "fake.pid"), String(process.pid));
if (mode === "slow-start") await Bun.sleep(4000);

const json = (v: unknown, status = 200) => new Response(JSON.stringify(v), { status, headers: { "content-type": "application/json" } });
const err = (msg: string, status = 400) => json({ errors: [msg] }, status);

Bun.serve({
  unix: sock,
  async fetch(req) {
    const path = new URL(req.url).pathname.replace(/^\/v1\//, "");
    const body: any = req.method === "GET" || req.method === "DELETE" ? {} : await req.json().catch(() => ({}));
    if (mode === "log-body") console.log(JSON.stringify({ path, body }));
    else console.log(JSON.stringify({ path, method: req.method }));
    const token = req.headers.get("x-vault-token") ?? "";
    const s = load();
    if (mode === "hang" && path.startsWith("grove/")) return new Promise<Response>(() => {});
    if (path === "sys/seal-status") return json({ sealed, initialized: s.init });
    if (path === "sys/init") {
      if (s.init) return err("Vault is already initialized");
      s.init = true;
      save(s);
      return json({ keys_base64: [KEY], root_token: "root-token-fake" });
    }
    if (path === "sys/unseal") {
      if (body.key !== KEY) return err("failed to decrypt keys: cipher: message authentication failed");
      sealed = false;
      return json({ sealed: false });
    }
    if (path === "sys/seal") return sealed || !tokens.has(token) ? err("permission denied", 403) : ((sealed = true), new Response(null, { status: 204 }));
    if (sealed) return err("Vault is sealed", 503);
    const root = token === "root-token-fake" && !s.revoked;
    if (path === "auth/approle/login") {
      if (!s.approle || body.role_id !== "role-fake" || body.secret_id !== s.secretId) return err("invalid role or secret ID", 400);
      const t = "tok-" + tokens.size;
      tokens.add(t);
      return json({ auth: { client_token: t } });
    }
    if (path.startsWith("sys/") || path.startsWith("auth/")) {
      if (path === "auth/token/revoke-self") {
        s.revoked = true;
        save(s);
        return new Response(null, { status: 204 });
      }
      if (!root) return err("permission denied", 403);
      if (path === "auth/approle/role/grove-bridge/role-id") return json({ data: { role_id: "role-fake" } });
      if (path === "auth/approle/role/grove-bridge/secret-id") {
        s.secretId = "secret-id-fake";
        s.approle = true;
        save(s);
        return json({ data: { secret_id: s.secretId } });
      }
      return new Response(null, { status: 204 });
    }
    if (!tokens.has(token)) return err("permission denied", 403);
    if (path === "grove/metadata/") {
      const names = Object.keys(s.kv).sort();
      return names.length ? json({ data: { keys: names } }) : json({ errors: [] }, 404);
    }
    const name = path.replace(/^grove\/(data|metadata)\//, "");
    if (req.method === "POST") {
      if (mode === "crash-on-put") process.exit(3);
      s.kv[name] = body.data.kind ? body.data : body.data.value;
      save(s);
      return json({ data: { version: 1 } });
    }
    if (req.method === "DELETE") {
      delete s.kv[name];
      save(s);
      return new Response(null, { status: 204 });
    }
    if (!(name in s.kv)) return json({ errors: [] }, 404);
    if (mode === "garbage") return new Response("<html>not json</html>", { status: 200 });
    const v = s.kv[name];
    return json({ data: { data: typeof v === "object" && v ? v : { value: v } } });
  },
});
