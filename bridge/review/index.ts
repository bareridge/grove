// The review extension: the one door GitHub itself knocks on. Pressing "Run full review" on the
// review bot's check run makes GitHub POST a `check_run` webhook (action `requested_action`) to
// /review/webhook. That path is the only one a bridge serves with no tailnet login: it is reached
// from the internet (Tailscale Funnel, for that path only), so a request is trusted for nothing
// but a valid X-Hub-Signature-256 over its body, made with a secret only this bridge and the
// GitHub App know (GM_REVIEW_WEBHOOK_SECRET). grove decides the rest (`grove review-press
// --webhook`: the repo, the PR, the head, the policy); the bridge only checks the signature, then
// relays. Off unless GM_REVIEW_WEBHOOK_SECRET is set; nothing in the core imports this folder.
import { createHmac, timingSafeEqual } from "node:crypto";
import { execGrove, type RunGrove } from "../grove";
import type { BridgeExtension, BridgeHost, HttpHandler } from "../extension";

/** A check_run payload is a few KB (it also travels in an environment variable, which Linux caps near 128 KB). */
export const MAX_BODY = 64 * 1024;

export interface ReviewConfig {
  /** GM_REVIEW_WEBHOOK_SECRET: the App's webhook secret. Without it the route answers 401 to everything. */
  secret?: string;
  /** How to run grove (tests give a fake). */
  run?: RunGrove;
  /** The grove command, like the core's (GM_GROVE; default `grove`). */
  groveCommand?: string;
}

export function reviewConfigFromEnv(env: Record<string, string | undefined> = process.env): ReviewConfig {
  return { secret: env.GM_REVIEW_WEBHOOK_SECRET?.trim() || undefined, groveCommand: env.GM_GROVE?.trim() || undefined };
}

/** GitHub's `sha256=<hex of the HMAC-SHA256 of the raw body>`, compared in constant time. */
export function validSignature(secret: string, body: Uint8Array, header: string | null): boolean {
  if (!secret || !header?.startsWith("sha256=")) return false;
  const want = createHmac("sha256", secret).update(body).digest();
  const got = Buffer.from(header.slice(7), "hex");
  return got.length === want.length && timingSafeEqual(got, want);
}

const text = (status: number, body: string) => new Response(status === 204 ? null : body, { status, headers: { "content-type": "text/plain", "cache-control": "no-store" } });

export function review(config: ReviewConfig = {}) {
  return (host: BridgeHost): BridgeExtension => {
    const run = config.run ?? execGrove(config.groveCommand || "grove", 60000);
    const handler: HttpHandler = async (req) => {
      if (req.method !== "POST") return text(405, "POST only");
      if (Number(req.headers.get("content-length") ?? 0) > MAX_BODY) return text(413, "Too large");
      const body = new Uint8Array(await req.arrayBuffer());
      if (body.length > MAX_BODY) return text(413, "Too large");
      const sig = req.headers.get("x-hub-signature-256");
      if (!config.secret || !validSignature(config.secret, body, sig)) return text(401, "Bad signature");
      // Only a check run's pressed action is for grove; ping and every other event is acknowledged and dropped.
      if (req.headers.get("x-github-event") !== "check_run") return text(204, "");
      try {
        // grove verifies the signature again, with the same secret, and acts; the body reaches it in the environment (RunGrove closes stdin).
        const out = await run(["review-press", "--webhook", "--signature", sig!], {
          env: { GROVE_REVIEW_WEBHOOK_SECRET: config.secret, GROVE_REVIEW_WEBHOOK_BODY: Buffer.from(body).toString("base64") },
          timeoutMs: 60000,
        });
        host.log(`review webhook: ${out.trim().split("\n").pop() ?? ""}`);
        return text(202, "Queued");
      } catch (e: any) {
        host.log(`review webhook: ${(e?.stderr ?? e?.message ?? "failed").toString().trim().split("\n").pop()}`);
        return text(202, "Not acted on"); // GitHub gains nothing from a retry; grove's reason is in the log
      }
    };
    return {
      name: "review",
      messages: {},
      publicHttp: {
        "/review/webhook": handler,
      },
    };
  };
}
