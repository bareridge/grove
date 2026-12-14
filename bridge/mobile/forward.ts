// Forwarding agent messages to linked bridges (GM_NOTIFY_FORWARD): a machine whose bridge
// has no phone subscribed (or no Firebase key) passes each agent message on to the bridges
// that do, and they tell their devices like any other notice. One short WebSocket per
// message, as any client connects: through `tailscale serve`, as this machine's login.
// A forwarded message is never forwarded again, so two bridges that list each other don't
// loop; the receiver also drops an id it has told already.
import type { Notice } from "./notify";

/** A bridge's WebSocket address from what a user wrote: wss://host[:port]/ws, an https:// address or a bare host[:port] (both mean wss://<it>/ws), or ws:// on loopback for a test. */
export function forwardUrl(raw: string): string | null {
  const s = raw.trim();
  if (!s) return null;
  try {
    if (/^wss?:\/\//i.test(s)) {
      const u = new URL(s);
      if (u.protocol === "ws:" && !["127.0.0.1", "localhost", "[::1]"].includes(u.hostname)) return null;
      if (u.pathname === "/" || u.pathname === "") u.pathname = "/ws";
      return u.href;
    }
    if (s.includes("://") && !/^https:\/\//i.test(s)) return null;
    const u = new URL(/^https:\/\//i.test(s) ? s : `https://${s}`);
    if (u.protocol !== "https:" || u.username || u.password) return null;
    return `wss://${u.host}/ws`;
  } catch {
    return null;
  }
}

/** GM_NOTIFY_FORWARD: comma-separated bridges. What isn't one is listed under `bad`. */
export function forwardTargets(raw: string | undefined): { urls: string[]; bad: string[] } {
  const urls: string[] = [];
  const bad: string[] = [];
  for (const part of (raw ?? "").split(",").map((x) => x.trim()).filter(Boolean)) {
    const u = forwardUrl(part);
    if (u) {
      if (!urls.includes(u)) urls.push(u);
    } else bad.push(part);
  }
  return { urls, bad };
}

export type ForwardFn = (url: string, notice: Notice) => Promise<string | null>;

/**
 * Sends one notice to one bridge: waits for its `bridge` message, checks it runs the mobile
 * extension, sends `notify.forward` and waits for the answer. Null when it took it, else why not.
 */
export const forwardOnce =
  (timeoutMs = 10000, WS: typeof WebSocket = WebSocket): ForwardFn =>
  (url, notice) =>
    new Promise((resolve) => {
      let done = false;
      let ws: WebSocket;
      const finish = (err: string | null) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        try {
          ws.close();
        } catch {}
        resolve(err);
      };
      const timer = setTimeout(() => finish("no answer"), timeoutMs);
      try {
        ws = new WS(url);
      } catch (e: any) {
        return finish(String(e?.message ?? e));
      }
      ws.onerror = () => finish("couldn't connect");
      ws.onclose = (e) => finish(`closed (${e.code})`);
      ws.onmessage = (e) => {
        let m: any;
        try {
          m = JSON.parse(String(e.data));
        } catch {
          return;
        }
        if (m?.t === "bridge") {
          if (!Array.isArray(m.bridge?.extensions) || !m.bridge.extensions.includes("mobile")) return finish("that bridge has no mobile extension");
          // A message to that bridge, as a client sends it (so `id` first: it isn't one this bridge sends its own clients).
          ws.send(JSON.stringify({ id: "fwd", t: "notify.forward", notice }));
        } else if (m?.id === "fwd" && m.t === "ok") finish(null);
        else if (m?.id === "fwd" && m.t === "error") finish(String(m.message ?? "refused"));
      };
    });
