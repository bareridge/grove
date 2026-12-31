// Sends pushes through UnifiedPush: the phone's distributor app (ntfy, Sunup, ...) gives the
// grove app an endpoint URL, and a wake-up is one POST to it. No Google or Firebase, and no
// secret on the bridge: the endpoint is the capability. The body is only what an FCM data
// message holds (dataOf: how many updates, their tag, where a tap goes, kind, priority and which subscription),
// never a title or any words; the app wakes and asks the bridge for the rest over the tailnet.
import { isIP } from "node:net";
import type { Fetch } from "../grove-actions";
import { dataOf } from "./fcm";
import type { Delivery, DeliveryResult, Payload, PushOptions } from "./notify";

export interface UnifiedPushTarget {
  endpoint: string;
}

/** True for an address the bridge must not be made to POST to: loopback, private, link-local, unspecified. */
export function isPrivateHost(host: string): boolean {
  const h = host.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.$/, "");
  if (h === "localhost" || h.endsWith(".localhost") || h.endsWith(".local") || h.endsWith(".internal")) return true;
  const v = isIP(h);
  if (v === 4) {
    const [a, b] = h.split(".").map(Number);
    return a === 0 || a === 10 || a === 127 || (a === 169 && b === 254) || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127);
  }
  if (v === 6) {
    if (h === "::" || h === "::1") return true;
    const mapped = h.match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/); // as typed
    if (mapped) return isPrivateHost(mapped[1]);
    const hex = h.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/); // as URL normalizes it
    if (hex) {
      const n = (parseInt(hex[1], 16) << 16) | parseInt(hex[2], 16);
      return isPrivateHost([n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join("."));
    }
    return /^f[cd]/.test(h) || /^fe[89ab]/.test(h); // unique-local, link-local
  }
  return false;
}

/** A distributor endpoint the bridge will POST to: an https URL of sane size, not aimed at this machine or its network. */
export function validEndpoint(e: unknown, o: { allowPrivate?: boolean } = {}): e is string {
  if (typeof e !== "string" || e.length > 2000) return false;
  try {
    const u = new URL(e);
    if (u.protocol !== "https:" || u.username || u.password) return false;
    return o.allowPrivate || !isPrivateHost(u.hostname);
  } catch {
    return false;
  }
}

/** UnifiedPush as one of the notifier's deliveries: a `unifiedpush` subscription's target is `{endpoint}`. */
export function unifiedPushDelivery(o: { http?: Fetch; allowPrivate?: boolean; ttl?: number } = {}): Delivery {
  const http = o.http ?? fetch;
  return {
    target: (t: unknown) => (validEndpoint((t as any)?.endpoint, o) ? { endpoint: (t as any).endpoint } : null),
    key: (t: UnifiedPushTarget) => t.endpoint,
    info: async () => ({}),
    async send(target: UnifiedPushTarget, payload: Payload, options?: PushOptions): Promise<DeliveryResult> {
      try {
        const res = await http(target.endpoint, {
          method: "POST",
          headers: { "content-type": "application/json", ttl: String(o.ttl ?? 3600), urgency: "high" },
          body: JSON.stringify(dataOf(payload, options)),
          redirect: "error", // a redirect could aim the POST somewhere the endpoint check never saw
        });
        if (res.ok) return { ok: true };
        if (res.status === 404 || res.status === 410) return { ok: false, gone: true, error: `the distributor no longer knows this endpoint (${res.status})` };
        const text = (await res.text().catch(() => "")).trim().slice(0, 200);
        return { ok: false, error: `the distributor answered ${res.status}${text ? `: ${text}` : ""}` };
      } catch (e: any) {
        return { ok: false, error: `push failed: ${e?.message ?? e}` };
      }
    },
  };
}
