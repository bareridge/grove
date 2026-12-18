// The desktop side of typed secrets: a page on the bridge where a person types the value a
// request asks for, sealed in the browser, approved with a passkey (bridge/secrets/passkey.ts).
//
//   GET  /secret/<id>            the page for one request
//   GET  /secret/<id>/info       what the page shows: the request as a phone sees it, and the registered credential ids
//   POST /secret/<id>/provide    the sealed value and the passkey's assertion
//   POST /secret/<id>/approve    a passkey's assertion that approves an approval request (grove approve)
//   GET  /secret/pair            the page that registers a passkey
//   POST /secret/pair/begin      {code} -> a challenge, if the code is live
//   POST /secret/pair/finish     {code, ...registration} -> registers the passkey
//   POST /secret/pair/phone      {name} -> {id, expires, challenge, user, match}: asks a paired phone to approve a registration (no code);
//                                409 while another ask is waiting or approved, 429 after too many asks; the page and the card show the same `match` code
//   GET  /secret/pair/phone/<id>  -> {state: "waiting" | "approved" | "denied" | "expired"}
//   (finish takes {request: <id>, ...registration} in place of {code, ...})
//   GET  /secret/_/<file>        the page's own script and style
//
// Every route sits behind the bridge's login like the rest. The page loads no third-party code
// (a strict CSP), nothing is cached, and no route ever receives a plain value: only sealed bytes
// and signatures. Answers to a failed assertion are one fixed message.
import { createHash, randomBytes } from "node:crypto";
import { join } from "node:path";
import type { HttpContext, HttpHandler } from "../extension";
import type { Broker } from "./broker";
import type { DeviceKeys } from "./keys";
import { challengeOf, checkRegistration, passkeyKey, PASSKEY_REFUSED, rpIdOf } from "./passkey";

const PAGE_DIR = join(import.meta.dir, "page");
const ASSETS: Record<string, string> = {
  "page.js": "text/javascript; charset=utf-8",
  "seal.js": "text/javascript; charset=utf-8",
  "pair.js": "text/javascript; charset=utf-8",
  "page.css": "text/css; charset=utf-8",
};
const ID = /^[0-9a-f-]{36}$/;
const MAX_BODY = 16 * 1024;
const PAIR_FAILS = 5;
const PAIR_ASKS = 5;
const PAIR_WINDOW = 5 * 60000;

/** Headers on every answer: nothing cached, nothing but this page's own code runs. */
const HEADERS = {
  "cache-control": "no-store",
  "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
  "x-frame-options": "DENY",
};
const json = (body: unknown, status = 200) => Response.json(body, { status, headers: HEADERS });
const fixed = (status: number, message: string) => json({ error: message }, status);
const file = (name: string, type: string) => new Response(Bun.file(join(PAGE_DIR, name)), { headers: { ...HEADERS, "content-type": type } });

export function secretWeb(o: { broker: Broker; keys: DeviceKeys; now?: () => number }): HttpHandler {
  const now = o.now ?? Date.now;
  /** The challenge handed out for a pairing code, so the registration answers this one. */
  const challenges = new Map<string, { challenge: string; user: string }>();
  /** The one registration waiting on a phone: while it waits, or is approved and unspent, no other ask is taken. `state` follows the phone's answer. */
  let phone: { id: string; challenge: string; match: string; user: string; expires: number; state: "waiting" | "approved" | "denied" | "expired"; name: string; cancel: () => void } | null = null;
  let asks: number[] = [];
  let fails: number[] = [];
  const tooMany = () => {
    fails = fails.filter((t) => t > now() - PAIR_WINDOW);
    return fails.length >= PAIR_FAILS;
  };

  async function body(req: Request, ctx: HttpContext): Promise<Record<string, unknown> | null> {
    // A page of another site can't use the login: the Origin of a POST must be this bridge's own address.
    const origin = req.headers.get("origin");
    if (origin && origin !== ctx.origin) return null;
    if (Number(req.headers.get("content-length") ?? 0) > MAX_BODY) return null;
    try {
      const text = await req.text();
      if (text.length > MAX_BODY) return null;
      const v = JSON.parse(text);
      return v && typeof v === "object" && !Array.isArray(v) ? v : null;
    } catch {
      return null;
    }
  }

  /** A short browser name from the User-Agent, for the card (it is only a label). */
  const browserOf = (ua: string | null) => {
    const m = /(Edg|OPR|Firefox)\/[\d.]+/.exec(ua ?? "") ?? /(Chrome|Safari)\/[\d.]+/.exec(ua ?? "");
    const n = m ? { Edg: "Edge", OPR: "Opera" }[m[1] as string] ?? m[1] : "a browser";
    const os = /Windows|Android|iPhone|iPad|Mac OS X|Linux/.exec(ua ?? "")?.[0];
    return os ? `${n} on ${os}` : n;
  };

  return async (req, ctx) => {
    const path = ctx.url.pathname.replace(/\/+$/, "");
    const parts = path.split("/").filter(Boolean); // ["secret", ...]
    if (parts[0] !== "secret") return null;
    const [, a, b] = parts;

    if (req.method === "GET" && a === "_" && parts.length === 3) return Object.hasOwn(ASSETS, b) ? file(b, ASSETS[b]) : fixed(404, "Not found.");
    if (req.method === "GET" && a === "pair" && parts.length === 2) return file("pair.html", "text/html; charset=utf-8");
    if (req.method === "GET" && ID.test(a ?? "") && parts.length === 2) return file("request.html", "text/html; charset=utf-8");

    if (req.method === "GET" && ID.test(a ?? "") && b === "info" && parts.length === 3) {
      const ap = o.broker.waitingApprove(a);
      if (ap) {
        return json({
          kind: "approve",
          id: ap.id,
          what: ap.what,
          detail: ap.detail,
          reason: ap.reason,
          worktree: ap.worktree,
          agent: ap.agent,
          machine: ap.machine,
          nonce: ap.nonce,
          expires: ap.expires,
          challenge: challengeOf(o.broker.approveText(ap)),
          credentials: o.keys.list.filter((d) => d.kind === "passkey").map((d) => d.credentialId),
        });
      }
      const r = o.broker.waitingInput(a);
      if (!r) return fixed(404, "That request isn't waiting.");
      return json({
        id: r.id,
        name: r.name,
        label: r.label,
        reason: r.reason,
        worktree: r.worktree,
        agent: r.agent,
        machine: r.machine,
        fingerprint: r.fingerprint,
        pubkey: r.pubkey,
        nonce: r.nonce,
        expires: r.expires,
        credentials: o.keys.list.filter((d) => d.kind === "passkey").map((d) => d.credentialId),
      });
    }

    if (req.method === "POST" && ID.test(a ?? "") && b === "provide" && parts.length === 3) {
      const m = await body(req, ctx);
      if (!m) return fixed(400, PASSKEY_REFUSED);
      const err = await o.broker.providePasskey({ ...m, request: a }, ctx.origin);
      return err ? fixed(400, err) : json({ ok: true });
    }

    if (req.method === "POST" && ID.test(a ?? "") && b === "approve" && parts.length === 3) {
      const m = await body(req, ctx);
      if (!m) return fixed(400, PASSKEY_REFUSED);
      const err = await o.broker.approvePasskey({ ...m, request: a }, ctx.origin);
      return err ? fixed(400, err) : json({ ok: true });
    }

    if (req.method === "POST" && a === "pair" && b === "phone" && parts.length === 3) {
      const m = await body(req, ctx);
      if (!m) return fixed(400, "That request wasn't accepted.");
      // One ask at a time, never replaced: a second page can't push its own card in front of the first's.
      if (phone && phone.expires > now() && phone.state !== "denied") return fixed(409, "Another registration is waiting for a phone. Finish or wait for it, then try again.");
      asks = asks.filter((t) => t > now() - PAIR_WINDOW);
      if (asks.length >= PAIR_ASKS) return fixed(429, "Too many asks. Wait a few minutes.");
      const name = typeof m.name === "string" ? m.name.trim().slice(0, 60) : "";
      const challenge = randomBytes(32).toString("base64url");
      const h = createHash("sha256").update(challenge).digest("hex").slice(0, 8).toUpperCase();
      const match = `${h.slice(0, 4)}-${h.slice(4)}`;
      const r = o.broker.pairRequest({ browser: browserOf(req.headers.get("user-agent")), name, match });
      if (!r.id) return fixed(409, "No phone is paired to approve this. Use the code from the terminal.");
      asks.push(now());
      const mine = { id: r.id, challenge, match, user: randomBytes(16).toString("base64url"), expires: r.expires, state: "waiting" as "waiting" | "approved" | "denied" | "expired", name, cancel: r.cancel };
      phone = mine;
      void r.done.then((out) => {
        if (mine.state === "waiting") mine.state = out.ok ? "approved" : /in time/.test(out.error) ? "expired" : "denied";
      });
      return json({ id: mine.id, expires: mine.expires, challenge: mine.challenge, user: mine.user, match: mine.match });
    }

    if (req.method === "GET" && a === "pair" && b === "phone" && parts.length === 4) {
      if (!phone || phone.id !== parts[3]) return json({ state: "expired" });
      if (phone.state !== "denied" && phone.expires <= now()) return json({ state: "expired" });
      return json({ state: phone.state });
    }

    if (req.method === "POST" && a === "pair" && b === "begin" && parts.length === 3) {
      const m = await body(req, ctx);
      if (!m || tooMany()) return fixed(400, "That code isn't valid.");
      if (!o.keys.codeValid(m.code)) return (fails.push(now()), fixed(400, "That code isn't valid."));
      const code = m.code as string;
      const c = { challenge: randomBytes(32).toString("base64url"), user: randomBytes(16).toString("base64url") };
      challenges.set(code, c);
      return json(c);
    }

    if (req.method === "POST" && a === "pair" && b === "finish" && parts.length === 3) {
      const m = await body(req, ctx);
      const bad = () => (fails.push(now()), fixed(400, "That registration wasn't accepted."));
      if (!m || tooMany()) return bad();
      // Either a live one-time code, or the registration a paired phone approved.
      const byPhone = typeof m.request === "string" && typeof m.code !== "string";
      if (!byPhone && typeof m.code !== "string") return bad();
      const asked = byPhone ? (phone && phone.id === m.request && phone.state === "approved" && phone.expires > now() ? phone : undefined) : challenges.get(m.code as string);
      if (!asked || (!byPhone && !o.keys.codeValid(m.code))) return bad();
      const r = checkRegistration({ origin: ctx.origin, challenge: asked.challenge, credentialId: m.credentialId, publicKey: m.publicKey, alg: m.alg, authenticatorData: m.authenticatorData, clientDataJSON: m.clientDataJSON });
      if (!r.ok || !rpIdOf(ctx.origin) || !passkeyKey(r.passkey.publicKey, r.passkey.alg)) {
        o.broker.record({ event: "refused", note: `passkey registration: ${r.ok ? "bad key" : r.why}` });
        return bad();
      }
      const phoneName = byPhone ? phone?.name : undefined;
      if (byPhone) phone = null;
      else {
        o.keys.spendCode(m.code);
        challenges.delete(m.code as string);
      }
      const savedName: string = byPhone ? (phoneName ?? "") : typeof m.name === "string" ? m.name : "";
      const err = await o.keys.addPasskey({ ...r.passkey, name: savedName });
      if (err) return fixed(400, err);
      o.broker.record({ event: "paired", device: o.keys.passkeyByCredential(r.passkey.credentialId)?.id, note: byPhone ? "passkey, approved on a phone" : "passkey" });
      return json({ ok: true });
    }

    return fixed(404, "Not found.");
  };
}
