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
// With GM_SECRETS_LINKS set (and only then: otherwise none of these exist), the same page answers a linked peer's requests:
//   GET  /secret/link/<peer>/<id>           the page (the same one)
//   GET  /secret/link/<peer>/<id>/info      the peer's request as the page shows it, and which local passkeys the peer's phone trusts
//   POST /secret/link/<peer>/<id>/provide   the sealed value and the passkey's assertion, forwarded untouched; the peer checks them
//   POST /secret/link/<peer>/trust          {credentialId} -> {state, match, expires}: asks the peer's phone to trust a local passkey (post again to poll)
//
// With the vault on (GM_VAULT=on; absent otherwise, and then none of these exist) a passkey can use it from the browser:
//   GET  /secret/vault                 the page
//   GET  /secret/vault/state           {installed, setup, passkeys: [{credentialId, name, vault}], pending: [{id, op, name, worktree, agent, expires}]}
//   POST /secret/vault/enroll/begin    {credentialId} -> {challenge}
//   POST /secret/vault/enroll          {credentialId, recipient, assertion...} -> {id, expires, nonce, claim}: asks a paired phone to seal the vault key to `recipient`
//   GET  /secret/vault/enroll/<id>     -> {state, key?}: the phone's sealed box (kept until the page confirms, or a few minutes)
//   POST /secret/vault/enroll/<id>/confirm {claim}: the page holds its wrapped copy; only now is the passkey enabled
//   POST /secret/vault/request         {op, name?} -> {id, expires}: a store, reveal, list or forget of the page's own
//   POST /secret/vault/off             {credentialId}: switches the passkey's vault off for every browser that has it
//   POST /secret/<id>/unseal           a vault-enabled passkey answers a vault request
//   (GET /secret/<id>/info of a vault request answers {kind: "vault", ...})
//
// Every route sits behind the bridge's login like the rest. The page loads no third-party code
// (a strict CSP), nothing is cached, and no route ever receives a plain value: only sealed bytes
// and signatures. Answers to a failed assertion are one fixed message.
import { createHash, randomBytes } from "node:crypto";
import { join } from "node:path";
import type { HttpContext, HttpHandler } from "../extension";
import type { Broker } from "./broker";
import type { DeviceKeys } from "./keys";
import { KEM_CT, MAX_FILE, rawKemKey, rawRequesterKey } from "./input";
import { challengeOf, checkRegistration, enrollText, passkeyKey, PASSKEY_REFUSED, rpIdOf, verifyAssertion } from "./passkey";
import type { BrowserVault } from "./browser-vault";
import type { LinkClient } from "./link-client";
import { matchCode } from "./link";

const PAGE_DIR = join(import.meta.dir, "page");
const ASSETS: Record<string, string> = {
  "page.js": "text/javascript; charset=utf-8",
  "seal.js": "text/javascript; charset=utf-8",
  "pair.js": "text/javascript; charset=utf-8",
  "vault.js": "text/javascript; charset=utf-8",
  "vaultseal.js": "text/javascript; charset=utf-8",
  "page.css": "text/css; charset=utf-8",
};
const ID = /^[0-9a-f-]{36}$/;
const MAX_BODY = 128 * 1024;
// Room for a sealed file at the limit (base64, with the hybrid seal's key) and an assertion: only the routes that take a sealed answer read this much.
const MAX_BODY_FILE = Math.ceil(((MAX_FILE + 32 + 12 + 16 + KEM_CT) * 4) / 3) + MAX_BODY;
// How many such bodies are read at once; another is refused until one is done (each is held in memory while it is read).
const MAX_BIG_BODIES = 2;
// A linked provide forwards up to ~7 MB over the link to the peer, which then checks it: more than the 10 s of a small message, or the page says nothing was handed over when it was.
const LINK_PROVIDE_MS = 120_000;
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

export function secretWeb(o: { broker: Broker; keys: DeviceKeys; vault?: BrowserVault; link?: LinkClient; now?: () => number }): HttpHandler {
  const now = o.now ?? Date.now;
  /** The challenge handed out for a pairing code, so the registration answers this one. */
  const challenges = new Map<string, { challenge: string; user: string }>();
  /** The one registration waiting on a phone: while it waits, or is approved and unspent, no other ask is taken. `state` follows the phone's answer. */
  let phone: { id: string; challenge: string; match: string; user: string; expires: number; state: "waiting" | "approved" | "denied" | "expired"; name: string; cancel: () => void } | null = null;
  let asks: number[] = [];
  let fails: number[] = [];
  /** A challenge handed out for a passkey that wants the vault in its browser (one use, two minutes). */
  const enrollChallenges = new Map<string, { challenge: string; expires: number }>();
  let enrollAsks: number[] = [];
  let vaultAsks: number[] = [];
  const tooMany = () => {
    fails = fails.filter((t) => t > now() - PAIR_WINDOW);
    return fails.length >= PAIR_FAILS;
  };

  let bigBodies = 0;
  /** Why a body was refused when it is something to tell the page (too big, too busy): the page says it to the person, instead of "nothing was handed over". */
  const why = new WeakMap<Request, Response>();
  const refusedBody = (req: Request) => why.get(req) ?? fixed(400, PASSKEY_REFUSED);
  /** The JSON object of a POST, or null. `max` is the most bytes it may have: a too-long one is refused from its Content-Length, or as soon as the bytes read pass it, never read to the end. */
  async function body(req: Request, ctx: HttpContext, max = MAX_BODY): Promise<Record<string, unknown> | null> {
    // A page of another site can't use the login: the Origin of a POST must be this bridge's own address.
    const origin = req.headers.get("origin");
    if (origin && origin !== ctx.origin) return null;
    const declared = Number(req.headers.get("content-length") ?? 0);
    const tooBig = () => (why.set(req, fixed(413, `That is bigger than this bridge takes (${Math.floor(MAX_FILE / 1048576)} MiB for a file).`)), null);
    if (!(declared >= 0) || declared > max) return tooBig();
    const big = max > MAX_BODY;
    if (big) {
      if (bigBodies >= MAX_BIG_BODIES) return (why.set(req, fixed(429, "This bridge is taking other large answers: try again in a moment.")), null);
      bigBodies++;
    }
    try {
      const reader = req.body?.getReader();
      if (!reader) return null;
      const chunks: Uint8Array[] = [];
      let n = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        n += value.length;
        if (n > max) {
          void reader.cancel().catch(() => {});
          return tooBig();
        }
        chunks.push(value);
      }
      const v = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      return v && typeof v === "object" && !Array.isArray(v) ? v : null;
    } catch {
      return null;
    } finally {
      if (big) bigBodies--;
    }
  }

  /** A short browser name from the User-Agent, for the card (it is only a label). */
  const browserOf = (ua: string | null) => {
    const m = /(Edg|OPR|Firefox)\/[\d.]+/.exec(ua ?? "") ?? /(Chrome|Safari)\/[\d.]+/.exec(ua ?? "");
    const n = m ? { Edg: "Edge", OPR: "Opera" }[m[1] as string] ?? m[1] : "a browser";
    const os = /Windows|Android|iPhone|iPad|Mac OS X|Linux/.exec(ua ?? "")?.[0];
    return os ? `${n} on ${os}` : n;
  };

  const vaultPasskeys = () => o.keys.list.filter((d) => d.kind === "passkey" && d.vault).map((d) => d.credentialId);

  /** The routes of the vault in a browser: null when none of them is this request's. */
  async function vaultRoutes(req: Request, ctx: HttpContext, parts: string[]): Promise<Response | null> {
    const vault = o.vault!;
    const [, a, b, c] = parts;
    const get = req.method === "GET";
    const post = req.method === "POST";

    if (get && a === "vault" && parts.length === 2) return file("vault.html", "text/html; charset=utf-8");
    if (get && a === "vault" && b === "state" && parts.length === 3) {
      return json({
        ...vault.status(),
        passkeys: o.keys.list.filter((d) => d.kind === "passkey").map((d) => ({ credentialId: d.credentialId, name: d.name, vault: !!d.vault })),
        pending: vault.pending().map((r) => ({ id: r.id, op: r.op, name: r.name, worktree: r.worktree, agent: r.agent, expires: r.expires })),
      });
    }

    if (post && a === "vault" && b === "enroll" && c === "begin" && parts.length === 4) {
      const m = await body(req, ctx);
      const d = m ? o.keys.passkeyByCredential(m.credentialId) : undefined;
      if (!m || !d) return fixed(400, PASSKEY_REFUSED);
      const e = { challenge: randomBytes(32).toString("base64url"), expires: now() + 2 * 60000 };
      enrollChallenges.set(d.credentialId!, e);
      return json({ challenge: e.challenge });
    }

    if (post && a === "vault" && b === "enroll" && parts.length === 3) {
      const m = await body(req, ctx);
      const refuse = (why: string, device?: string) => {
        o.broker.record({ event: "refused", device, note: `vault in a browser: ${why}` });
        return fixed(400, PASSKEY_REFUSED);
      };
      if (!m) return refuse("not a JSON object");
      const d = o.keys.passkeyByCredential(m.credentialId);
      if (!d) return refuse("that passkey isn't registered");
      const issued = enrollChallenges.get(d.credentialId!);
      enrollChallenges.delete(d.credentialId!); // one use, whatever follows
      if (!issued || issued.expires <= now()) return refuse("no live challenge for that passkey", d.id);
      if (typeof m.recipient !== "string" || !rawRequesterKey(m.recipient)) return refuse("the recipient isn't an X25519 public key", d.id);
      // `recipient2` is optional (a page that knows `grove-vault-v2` sends it); one that is malformed is refused, not dropped.
      if (m.recipient2 !== undefined && !rawKemKey(m.recipient2)) return refuse("recipient2 isn't an ML-KEM-768 encapsulation key", d.id);
      const v = verifyAssertion(
        { credentialId: d.credentialId!, publicKey: d.publicKey, alg: d.alg!, counter: d.counter ?? 0 },
        { origin: ctx.origin, challenge: challengeOf(enrollText({ credentialId: d.credentialId!, challenge: issued.challenge, recipient: m.recipient, recipient2: m.recipient2 as string | undefined })), authenticatorData: m.authenticatorData, clientDataJSON: m.clientDataJSON, signature: m.signature },
      );
      if (!v.ok) return refuse(v.why, d.id);
      enrollAsks = enrollAsks.filter((t) => t > now() - PAIR_WINDOW);
      if (enrollAsks.length >= PAIR_ASKS) return fixed(429, "Too many asks. Wait a few minutes.");
      await o.keys.setCounter(d.id, v.counter);
      // No match code here: the phone derives it from `recipient` itself, so nothing this bridge says can stand in for it.
      const detail = `Browser: ${browserOf(req.headers.get("user-agent")).slice(0, 60)}\nPasskey name: ${d.name.slice(0, 60) || "Passkey"}`;
      const r = await vault.enroll({ device: d.id, recipient: m.recipient, ...(m.recipient2 ? { recipient2: m.recipient2 as string } : {}), detail });
      if ("error" in r) return fixed(409, r.error);
      enrollAsks.push(now());
      return json({ id: r.id, expires: r.expires, nonce: r.nonce, claim: r.claim });
    }

    if (get && a === "vault" && b === "enroll" && ID.test(c ?? "") && parts.length === 4) return json(vault.enrollState(c));

    // The page has opened the box and keeps the wrapped copy: only now is the passkey enabled (and only for the asker, who holds the claim).
    if (post && a === "vault" && b === "enroll" && ID.test(c ?? "") && parts.length === 5 && parts[4] === "confirm") {
      const m = await body(req, ctx);
      if (!m || !(await vault.enrollConfirm(c, m.claim))) return fixed(400, "That didn't go through. Nothing was enabled.");
      return json({ ok: true });
    }

    if (post && a === "vault" && b === "request" && parts.length === 3) {
      const m = await body(req, ctx);
      if (!m || typeof m.op !== "string" || (m.name !== undefined && typeof m.name !== "string")) return fixed(400, "That request wasn't accepted.");
      vaultAsks = vaultAsks.filter((t) => t > now() - PAIR_WINDOW);
      if (vaultAsks.length >= 10) return fixed(429, "Too many asks. Wait a few minutes.");
      if (!vaultPasskeys().length) return fixed(409, "No passkey is enabled for the vault in a browser. Enable one first.");
      const r = await vault.open(m.op, m.name as string | undefined);
      if ("error" in r) return fixed(400, r.error);
      vaultAsks.push(now());
      return json(r);
    }

    if (post && a === "vault" && b === "off" && parts.length === 3) {
      const m = await body(req, ctx);
      if (!m || !(await vault.off(m.credentialId))) return fixed(400, "That passkey doesn't use the vault.");
      return json({ ok: true });
    }

    if (post && ID.test(a ?? "") && b === "unseal" && parts.length === 3) {
      const m = await body(req, ctx, MAX_BODY_FILE);
      if (!m) return refusedBody(req);
      const r = await vault.unseal({ ...m, request: a }, ctx.origin);
      return json(r.body, r.status);
    }
    return null;
  }

  /** The routes for a linked peer's requests: null when none of them is this request's. */
  async function linkRoutes(req: Request, ctx: HttpContext, parts: string[]): Promise<Response | null> {
    const [, , key, a, b] = parts;
    const peer = o.link!.peer(key);
    if (!peer) return fixed(404, "Not found.");
    const get = req.method === "GET";
    const post = req.method === "POST";
    const isPage = get && ID.test(a ?? "") && parts.length === 4;
    const isInfo = get && ID.test(a ?? "") && b === "info" && parts.length === 5;
    const isProvide = post && ID.test(a ?? "") && b === "provide" && parts.length === 5;
    const isTrust = post && a === "trust" && parts.length === 4;
    if (!isPage && !isInfo && !isProvide && !isTrust) return null;
    if (isPage) return file("request.html", "text/html; charset=utf-8");
    // The passkey is for the address the peer was told this bridge has: a page opened at another name could not use it.
    if (!peer.connected || !peer.origin) return fixed(409, "The link to that bridge is down.");
    if (ctx.origin !== peer.origin) return fixed(409, `Open this page at ${peer.origin}.`);
    const locals = o.keys.list.filter((d) => d.kind === "passkey");

    if (isInfo) {
      const r = peer.request(a);
      if (!r) return fixed(404, "That request isn't waiting.");
      return json({
        ...r,
        peer: peer.host,
        credentials: locals.filter((d) => peer.credentials.includes(d.credentialId!)).map((d) => d.credentialId),
        untrusted: locals.filter((d) => !peer.credentials.includes(d.credentialId!)).map((d) => ({ credentialId: d.credentialId, name: d.name })),
      });
    }

    const m = await body(req, ctx, isProvide ? MAX_BODY_FILE : MAX_BODY);
    if (!m) return refusedBody(req);
    if (isProvide) {
      const credentialId = m.credentialId;
      if (typeof credentialId !== "string" || !peer.credentials.includes(credentialId) || !o.keys.passkeyByCredential(credentialId) || !peer.request(a)) {
        o.broker.record({ event: "refused", request: a, note: "linked passkey: not one the peer trusts, or the request isn't waiting" });
        return fixed(400, PASSKEY_REFUSED);
      }
      // Forwarded as they came: this bridge neither opens nor changes them, and the peer checks them itself.
      const r = await peer.ask("secrets.link.provide", { origin: peer.origin, request: a, credentialId, ciphertext: m.ciphertext, seal: m.seal, kind: m.kind, filename: m.filename, authenticatorData: m.authenticatorData, clientDataJSON: m.clientDataJSON, signature: m.signature }, LINK_PROVIDE_MS);
      if (r.t !== "ok") o.broker.record({ event: "refused", request: a, device: o.keys.passkeyByCredential(credentialId)?.id, note: "linked passkey: the peer refused it" });
      return r.t === "ok" ? json({ ok: true }) : fixed(400, PASSKEY_REFUSED);
    }

    // isTrust: ask the peer's phone to trust one of this bridge's passkeys.
    const d = o.keys.passkeyByCredential(m.credentialId);
    if (!d) return fixed(400, "That passkey isn't registered here.");
    // No limit here: the page polls this route while the peer's phone decides, and the peer limits new asks itself.
    const r = await peer.ask("secrets.link.trust", { origin: peer.origin, credentialId: d.credentialId, publicKey: d.publicKey, alg: d.alg, name: d.name });
    if (r.t !== "secrets.link.trust") return fixed(409, typeof r.message === "string" ? r.message.slice(0, 200) : "That didn't go through.");
    // The peer's own code (derived from the key it was sent) must equal this bridge's: a peer that was sent another key shows another code.
    const match = matchCode(d.credentialId!, d.publicKey);
    return json({ state: r.state, match: r.match === match ? match : "", expires: r.expires, error: r.error });
  }

  return async (req, ctx) => {
    const path = ctx.url.pathname.replace(/\/+$/, "");
    const parts = path.split("/").filter(Boolean); // ["secret", ...]
    if (parts[0] !== "secret") return null;
    const [, a, b] = parts;

    if (o.vault) {
      const handled = await vaultRoutes(req, ctx, parts);
      if (handled) return handled;
    }
    if (o.link && a === "link") {
      const handled = await linkRoutes(req, ctx, parts);
      if (handled) return handled;
    }

    if (req.method === "GET" && a === "_" && parts.length === 3) return Object.hasOwn(ASSETS, b) ? file(b, ASSETS[b]) : fixed(404, "Not found.");
    if (req.method === "GET" && a === "pair" && parts.length === 2) return file("pair.html", "text/html; charset=utf-8");
    if (req.method === "GET" && ID.test(a ?? "") && parts.length === 2) return file("request.html", "text/html; charset=utf-8");

    if (req.method === "GET" && ID.test(a ?? "") && b === "info" && parts.length === 3) {
      const vr = o.vault?.info(a);
      if (vr) {
        return json({
          kind: "vault",
          id: vr.id,
          op: vr.op,
          name: vr.name ?? "",
          vaultKey: vr.vaultKey,
          ...(vr.vaultKey2 ? { vaultKey2: vr.vaultKey2 } : {}),
          fingerprint: vr.fingerprint,
          nonce: vr.nonce,
          expires: vr.expires,
          reason: vr.reason,
          worktree: vr.worktree,
          agent: vr.agent,
          machine: vr.machine,
          credentials: vaultPasskeys(),
        });
      }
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
        ...(r.pubkey2 ? { pubkey2: r.pubkey2 } : {}),
        ...(r.want ? { want: r.want } : {}),
        nonce: r.nonce,
        expires: r.expires,
        credentials: o.keys.list.filter((d) => d.kind === "passkey").map((d) => d.credentialId),
      });
    }

    if (req.method === "POST" && ID.test(a ?? "") && b === "provide" && parts.length === 3) {
      const m = await body(req, ctx, MAX_BODY_FILE);
      if (!m) return refusedBody(req);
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
      return json({ id: mine.id, expires: mine.expires, challenge: mine.challenge, user: mine.user, match: mine.match, ...(o.vault ? { prf: true } : {}) });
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
      return json(o.vault ? { ...c, prf: true } : c);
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
