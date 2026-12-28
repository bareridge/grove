// Pairing a phone: the bridge shows its own https address as a QR code, in its start-up output
// and with `grove bridge pair` or `bun run pair`. The code holds only the address `tailscale serve` gives the machine,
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
 * With `keep443` (grove bridge pair): when serve isn't set up for this port and port 443 serves
 * something else, the address is the one on the bridge's own port, and `taken` says so.
 */
export async function bridgeAddress(port: number, env: Record<string, string | undefined> = process.env, tailscale: RunTailscale = run, keep443 = false): Promise<{ url: string; serving: boolean; taken?: true } | null> {
  const given = env.GM_PUBLIC_URL?.trim();
  if (given) return { url: given.replace(/\/+$/, ""), serving: true };
  let taken = false;
  try {
    const serve = JSON.parse(await tailscale(["serve", "status", "--json"]));
    // A `tailscale serve` left running in a terminal is listed under Foreground; only grove bridge pair looks there.
    const serves: any[] = keep443 ? [serve, ...Object.values<any>(serve?.Foreground ?? {})] : [serve];
    for (const [hostport, site] of serves.flatMap((s) => Object.entries<any>(s?.Web ?? {}))) {
      const handlers = Object.values<any>(site?.Handlers ?? {});
      if (handlers.some((h) => typeof h?.Proxy === "string" && new RegExp(`:${port}(/|$)`).test(h.Proxy))) {
        const i = hostport.lastIndexOf(":");
        return { url: httpsAddress(hostport.slice(0, i), hostport.slice(i + 1)), serving: true };
      }
    }
    taken = keep443 && serves.some((s) => s?.TCP?.["443"] || Object.keys(s?.Web ?? {}).some((h) => h.endsWith(":443")));
  } catch {
    // No tailscale, or serve not set up: fall through to the machine's own name.
  }
  try {
    const status = JSON.parse(await tailscale(["status", "--json"]));
    const name = status?.Self?.DNSName;
    if (typeof name === "string" && name) return taken ? { url: httpsAddress(name, port), serving: false, taken: true } : { url: httpsAddress(name), serving: false };
  } catch {
    // Not on a tailnet.
  }
  return null;
}

/** The code, or, in a terminal too narrow for it (wrapped, no camera reads it), a line that says so. */
function qrLines(url: string, columns?: number): string {
  const qr = encodeQr(url);
  const width = qr.size + 4; // renderQr's quiet zone, two modules on each side
  if (columns && columns < width) return `This window is too narrow for the QR code (${columns} columns, it needs ${width}): widen it and run this again, or type the address.`;
  return renderQr(qr);
}

/**
 * The lines to print for pairing: the code and the address, or why there is none (`found` false).
 * `grove` is how `grove bridge pair` asks: it never names what another service has on port 443.
 */
export async function pairing(port: number, env: Record<string, string | undefined> = process.env, tailscale?: RunTailscale, grove?: { columns?: number }): Promise<{ text: string; found: boolean }> {
  const found = await bridgeAddress(port, env, tailscale, !!grove);
  if (!found) return { text: "Pairing: no Tailscale address found for this machine. Is Tailscale running? Then run `tailscale serve --bg " + port + "`.", found: false };
  const lines = [`Pair a phone: in the app, tap + and Scan, or type ${found.url}`, qrLines(found.url, grove?.columns)];
  if (found.taken) lines.push(`That address works once you run: tailscale serve --bg --https=${port} ${port}   (port 443 already serves something else)`);
  else if (!found.serving) lines.push(`That address works once you run: tailscale serve --bg ${port}`);
  return { text: lines.join("\n"), found: true };
}

export async function pairingText(port: number, env: Record<string, string | undefined> = process.env, tailscale?: RunTailscale): Promise<string> {
  return (await pairing(port, env, tailscale)).text;
}
