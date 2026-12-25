// Which pages may talk to this bridge. The bridge trusts the Tailscale login header that
// `tailscale serve` adds to every request from a tailnet device. That header comes from
// the device, not from the page: any page the phone's browser opens, on any site, could
// open a WebSocket to the bridge and the header would be added all the same (cross-site
// WebSocket hijacking). Browsers say which page is asking in the Origin header, and a page
// can't change it, so the bridge accepts a browser only from its own origin and from the
// origins it has been told to trust (GM_TRUSTED_ORIGINS: the other bridges whose app talks
// to this one).
//
// A request with no Origin header is not from a browser page (browsers always send one on a
// WebSocket handshake and on a cross-origin POST). A native app, a script or a test sends
// none, and gets in under the same login rules as anyone else: GM_ALLOW_USERS still decides.
// The hijacking above needs a browser, and a browser can't leave the header out.

/** "https://box.example.ts.net" from what a person types: an origin, or a bare host (https). */
export function normalizeOrigin(raw: string): string | null {
  const s = raw.trim();
  if (!s) return null;
  try {
    const u = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(s) ? s : `https://${s}`);
    if (u.protocol !== "https:" && u.protocol !== "http:") return null;
    if (u.username || u.password || (u.pathname !== "/" && u.pathname !== "") || u.search || u.hash) return null;
    return u.origin.toLowerCase();
  } catch {
    return null;
  }
}

/** GM_TRUSTED_ORIGINS: a comma-separated list of origins. What can't be read is named, not guessed. */
export function trustedOriginsFromEnv(env: Record<string, string | undefined>): { origins: string[]; bad: string[] } {
  const origins: string[] = [];
  const bad: string[] = [];
  for (const raw of (env.GM_TRUSTED_ORIGINS || "").split(",")) {
    if (!raw.trim()) continue;
    const o = normalizeOrigin(raw);
    if (o) origins.includes(o) || origins.push(o);
    else bad.push(raw.trim());
  }
  return { origins, bad };
}

const LOOPBACK = /^(127\.\d+\.\d+\.\d+|localhost|\[::1\])(:\d+)?$/i;

/**
 * Whether a request may use the bridge, by its Origin:
 * - no Origin: not a browser page; allowed (the login rules still apply);
 * - the bridge's own origin: the Origin's host is the Host the request was sent to. Only
 *   through `tailscale serve` (its login header present, the address its certificate
 *   proves) or on a loopback address, so a page on a rebinding DNS name that points at the
 *   bridge doesn't count as the bridge's own;
 * - an origin in `trusted`, exactly (scheme, host and port);
 * - anything else, including "null" (a sandboxed or file page), is refused.
 */
export function originAllowed(req: Request, trusted: readonly string[]): boolean {
  const origin = req.headers.get("origin");
  if (origin === null) return true;
  let o: URL;
  try {
    o = new URL(origin);
  } catch {
    return false;
  }
  if (trusted.includes(o.origin.toLowerCase())) return true;
  const host = (req.headers.get("host") || "").toLowerCase();
  if (!host || o.host.toLowerCase() !== host) return false;
  return req.headers.has("tailscale-user-login") || LOOPBACK.test(host);
}

/** The CORS headers for a trusted page on another origin (the upload endpoint), or none. `big`: for the big-upload paths only, which also take GET, PUT and DELETE and the Upload-Offset header. */
export function corsHeaders(req: Request, trusted: readonly string[], big = false): Record<string, string> {
  const origin = req.headers.get("origin");
  if (!origin || !trusted.includes(origin.toLowerCase())) return {};
  return {
    "access-control-allow-origin": origin,
    "access-control-allow-methods": big ? "GET, POST, PUT, DELETE" : "POST",
    "access-control-allow-headers": big ? "content-type, x-filename, upload-offset" : "content-type, x-filename",
    "access-control-max-age": "600",
    vary: "origin",
  };
}
