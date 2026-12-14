// Pairing a phone: the bridge shows its own https address as a QR code, in its start-up output
// and with `bun run pair`. The code holds only the address `tailscale serve` gives the machine,
// never a secret: who gets in is Tailscale's business (docs/bridge-protocol.md, Connecting).

import { execFile } from "node:child_process";
import { encodeQr, renderQr } from "./qr";

/** What `tailscale` printed, as a command's output; tests give their own. */
export type RunTailscale = (args: string[]) => Promise<string>;

const run: RunTailscale = (args) =>
  new Promise((resolve, reject) =>
    execFile("tailscale", args, { timeout: 5000, windowsHide: true }, (err, out) => (err ? reject(err) : resolve(String(out)))),
  );

/** "host.tailnet.ts.net." as an https address; port 443 is left out. */
export function httpsAddress(host: string, port?: number | string): string {
  const h = host.replace(/\.$/, "").toLowerCase();
  return `https://${h}${port && String(port) !== "443" ? `:${port}` : ""}`;
}

/**
 * The address a phone reaches this bridge at. `GM_PUBLIC_URL` wins (a machine tailscale can't
 * be asked on); then the HTTPS name `tailscale serve` already has for this port; then the
 * machine's own tailnet name, which is where `tailscale serve --bg <port>` puts it.
 * Returns null when there is none, and `serving` says whether serve is set up for it.
 */
export async function bridgeAddress(port: number, env: Record<string, string | undefined> = process.env, tailscale: RunTailscale = run): Promise<{ url: string; serving: boolean } | null> {
  const given = env.GM_PUBLIC_URL?.trim();
  if (given) return { url: given.replace(/\/+$/, ""), serving: true };
  try {
    const serve = JSON.parse(await tailscale(["serve", "status", "--json"]));
    for (const [hostport, site] of Object.entries<any>(serve?.Web ?? {})) {
      const handlers = Object.values<any>(site?.Handlers ?? {});
      if (handlers.some((h) => typeof h?.Proxy === "string" && new RegExp(`:${port}(/|$)`).test(h.Proxy))) {
        const i = hostport.lastIndexOf(":");
        return { url: httpsAddress(hostport.slice(0, i), hostport.slice(i + 1)), serving: true };
      }
    }
  } catch {
    // No tailscale, or serve not set up: fall through to the machine's own name.
  }
  try {
    const status = JSON.parse(await tailscale(["status", "--json"]));
    const name = status?.Self?.DNSName;
    if (typeof name === "string" && name) return { url: httpsAddress(name), serving: false };
  } catch {
    // Not on a tailnet.
  }
  return null;
}

/** The lines to print for pairing: the code and the address, or why there is none. */
export async function pairingText(port: number, env: Record<string, string | undefined> = process.env, tailscale?: RunTailscale): Promise<string> {
  const found = await bridgeAddress(port, env, tailscale);
  if (!found) return "Pairing: no Tailscale address found for this machine. Is Tailscale running? Then run `tailscale serve --bg " + port + "`.";
  const lines = [`Pair a phone: in the app, tap + and Scan, or type ${found.url}`, renderQr(encodeQr(found.url))];
  if (!found.serving) lines.push(`That address works once you run: tailscale serve --bg ${port}`);
  return lines.join("\n");
}
