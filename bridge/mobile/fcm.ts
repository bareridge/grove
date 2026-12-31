// Sends pushes through Firebase Cloud Messaging (HTTP v1), from a service-account key
// that stays on this machine (GM_FCM_KEY_FILE, a path: the key never goes in the repo
// or in the environment). No Firebase library: the key signs a short-lived JWT that is
// traded for an access token, and each push is one POST. The message holds only what
// a notice's Payload holds, minus its words: how many updates, what they are about (the
// tag) and what a tap opens, as high-priority *data*, so the app wakes and asks the bridge
// for the details. Google never sees a title, a PR's name or an agent's words.
import { createSign } from "node:crypto";
import { readFileSync } from "node:fs";
import type { Fetch } from "../grove-actions";
import { isQuiet, type Delivery, type DeliveryResult, type Payload, type PushOptions } from "./notify";

export interface ServiceAccount {
  project_id: string;
  client_email: string;
  private_key: string;
  token_uri?: string;
}

const SCOPE = "https://www.googleapis.com/auth/firebase.messaging";
const TOKEN_URI = "https://oauth2.googleapis.com/token";
const b64url = (b: Buffer | string) => Buffer.from(b).toString("base64url");

export function readServiceAccount(path: string): ServiceAccount {
  const k = JSON.parse(readFileSync(path, "utf8"));
  for (const f of ["project_id", "client_email", "private_key"]) if (typeof k?.[f] !== "string" || !k[f]) throw new Error(`${path} is not a service-account key (no ${f})`);
  return k;
}

/** The signed request for an access token (an RS256 JWT, valid for an hour). */
export function signAssertion(key: ServiceAccount, nowSec: number): string {
  const head = b64url(JSON.stringify({ alg: "RS256", typ: "JWT" }));
  const body = b64url(JSON.stringify({ iss: key.client_email, scope: SCOPE, aud: key.token_uri || TOKEN_URI, iat: nowSec, exp: nowSec + 3600 }));
  const sig = createSign("RSA-SHA256").update(`${head}.${body}`).sign(key.private_key);
  return `${head}.${body}.${b64url(sig)}`;
}

/** What Google gets: counts and where a tap goes, never words. FCM's data values are all strings. */
export function dataOf(p: Payload, options: PushOptions = {}): Record<string, string> {
  const out: Record<string, string> = { count: String(p.count), tag: p.tag.startsWith("pr:") ? "pr" : p.tag.split(":")[0] };
  if (options.sub) out.sub = options.sub;
  if (p.open.startsWith("/")) out.open = p.open; // a pane in the app; a PR's web page stays here
  // Which channel the app shows it in, and how loudly: a kind's name and a priority, no words.
  if (p.kind) out.kind = p.kind;
  if (p.priority) out.priority = p.priority;
  return out;
}

/** A token the phone's app got from Firebase: opaque, no spaces. */
export const validToken = (t: unknown): t is string => typeof t === "string" && t.length >= 20 && t.length <= 4096 && !/\s/.test(t);

export class FcmSender {
  private access: { token: string; until: number } | null = null;

  constructor(
    private key: ServiceAccount,
    private http: Fetch = fetch,
    private now: () => number = Date.now,
  ) {}

  private async accessToken(): Promise<string> {
    if (this.access && this.now() < this.access.until - 60000) return this.access.token;
    const res = await this.http(this.key.token_uri || TOKEN_URI, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "urn:ietf:params:oauth:grant-type:jwt-bearer", assertion: signAssertion(this.key, Math.floor(this.now() / 1000)) }),
    });
    const doc: any = await res.json().catch(() => ({}));
    if (!res.ok || typeof doc.access_token !== "string") throw new Error(`Google refused the key: ${doc.error_description || doc.error || res.status}`);
    this.access = { token: doc.access_token, until: this.now() + (Number(doc.expires_in) || 3600) * 1000 };
    return doc.access_token;
  }

  async send(token: string, payload: Payload, options?: PushOptions): Promise<"ok" | "invalid"> {
    const res = await this.http(`https://fcm.googleapis.com/v1/projects/${encodeURIComponent(this.key.project_id)}/messages:send`, {
      method: "POST",
      headers: { authorization: `Bearer ${await this.accessToken()}`, "content-type": "application/json" },
      body: JSON.stringify({ message: { token, data: dataOf(payload, options), android: { priority: isQuiet(payload) ? "NORMAL" : "HIGH", ttl: "3600s" } } }),
    });
    if (res.ok) return "ok";
    if (res.status === 401) this.access = null; // an expired token: the next push asks again
    const err: any = (await res.json().catch(() => ({}))).error ?? {};
    const code = JSON.stringify(err.details ?? "") + String(err.status ?? "");
    // The token itself is dead: the app was removed or its token rotated.
    if (res.status === 404 || /UNREGISTERED|INVALID_ARGUMENT/.test(code)) return "invalid";
    throw new Error(`FCM answered ${res.status}: ${err.message ?? ""}`.trim());
  }
}

/** The notifier's way of reaching an Android app: a `fcm` subscription's target is `{token}`. */
export function fcmDelivery(sender: Pick<FcmSender, "send">, projectId: string, extra: Record<string, unknown> = {}): Delivery {
  return {
    target: (t: unknown) => (validToken((t as any)?.token) ? { token: (t as any).token } : null),
    key: (t: { token: string }) => t.token,
    info: async () => ({ project: projectId, ...extra }),
    async send(target: { token: string }, payload: Payload, options?: PushOptions): Promise<DeliveryResult> {
      try {
        return (await sender.send(target.token, payload, options)) === "ok" ? { ok: true } : { ok: false, gone: true, error: "Firebase no longer knows this token" };
      } catch (e: any) {
        return { ok: false, error: String(e?.message ?? e) };
      }
    },
  };
}

/** The Bare Ridge relay: a stateless Cloudflare Worker holding the one Firebase key official APK builds use. */
export const DEFAULT_FCM_RELAY_URL = "https://fcm-relay.jjrpf.com/push";

/** GM_FCM_RELAY_URL: unset = the default relay; off/0/false/no/none = no relay; else a custom https (or loopback http) URL. */
export function relayUrlFromEnv(env: Record<string, string | undefined>): string | null {
  const raw = (env.GM_FCM_RELAY_URL ?? "").trim();
  if (!raw) return DEFAULT_FCM_RELAY_URL;
  if (/^(off|0|false|no|none)$/i.test(raw)) return null;
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    throw new Error(`GM_FCM_RELAY_URL is not a URL: ${raw}`);
  }
  if (u.protocol !== "https:" && !(u.protocol === "http:" && /^(localhost|127\.0\.0\.1|\[::1\])$/.test(u.hostname))) throw new Error("GM_FCM_RELAY_URL must be https");
  return u.toString();
}

/**
 * Forwards a wake-up to a stateless push relay: one POST of the opaque token and dataOf(payload),
 * never a word of the notice. The relay applies per-token rate limits (and overrides) on its side.
 */
export class FcmRelaySender {
  /** A relay that refused `sub` isn't sent it again until then. */
  private noSubUntil = 0;

  constructor(
    private url: string,
    private http: Fetch = fetch,
    private now: () => number = Date.now,
  ) {}

  private post(token: string, data: Record<string, string>) {
    return this.http(this.url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token, data }), signal: AbortSignal.timeout(10_000) });
  }

  async send(token: string, payload: Payload, options?: PushOptions): Promise<"ok" | "invalid"> {
    const sub = this.now() >= this.noSubUntil ? options?.sub : undefined;
    let res = await this.post(token, dataOf(payload, { sub }));
    // A relay older than `sub` refuses a field it doesn't know: the push goes without it, as before.
    if (sub && res.status === 400 && /unknown data field.{0,4}sub\b/.test(await res.clone().text().catch(() => ""))) {
      this.noSubUntil = this.now() + 3600_000;
      res = await this.post(token, dataOf(payload));
    }
    if (res.ok) return "ok";
    if (res.status === 404 || res.status === 410) return "invalid";
    if (res.status === 429) {
      const wait = res.headers?.get?.("retry-after");
      throw new Error(`The push relay is rate-limiting this device${wait ? ` (retry after ${wait}s)` : ""}`);
    }
    const body: any = await res.json().catch(() => ({}));
    throw new Error(`The push relay answered ${res.status}: ${body?.error?.message ?? body?.error ?? ""}`.trim());
  }
}
