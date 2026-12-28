// The bridge daemon: `bun bridge/main.ts` (`bun start`). The core Grove host API, plus the
// mobile extension (phone notifications and pairing) unless GM_MOBILE=0. The mobile code is
// only imported when it is on, so a bridge for the Grove TUI alone never loads it.
import { join } from "node:path";
import type { ExtensionFactory } from "./extension";
import { failoverConfigFromEnv, startFailover } from "./failover";
import { configFromEnv, startBridge } from "./server";
import { CHANNEL_BRANCH, checkForUpdate, currentChannel, currentVersion, respawn } from "./update";

const cfg = configFromEnv();
const env = cfg.env ?? process.env;
const root = join(import.meta.dir, "..");
cfg.version = await currentVersion(root);
// Read once: the channel is the checkout's branch (or GM_UPDATE_CHANNEL), which an update never changes.
cfg.channel = await currentChannel(root, env.GM_UPDATE_CHANNEL);

const withMobile = env.GM_MOBILE !== "0";
const extensions: ExtensionFactory[] = [];
let pairingText: ((port: number) => Promise<string>) | null = null;
// The secrets extension tells phones through the mobile extension's notifier, when there is one.
let announce: ((n: any) => void) | undefined;
// ... and as an event to MCP clients (never with a value), when that extension is on.
let announceMcp: ((n: any) => void) | undefined;
if (withMobile) {
  const m = await import("./mobile");
  const make = m.mobile(m.mobileConfigFromEnv(env, cfg.channel));
  extensions.push((host) => {
    const x = make(host);
    announce = (n) => (x as unknown as { notifier: { announce(n: unknown): void } }).notifier.announce(n);
    return x;
  });
  pairingText = (port) => m.pairingText(port, env);
}
// GM_SECRETS=off is the kill switch: the extension isn't even loaded.
if (!/^(off|0|false|no)$/i.test(env.GM_SECRETS ?? "")) {
  const s = await import("./secrets");
  // The vault (a sealed OpenBao for remembered secrets) is off unless this machine turns it on (GM_VAULT=on): its code isn't loaded otherwise.
  const v = /^(1|on|true|yes)$/i.test(env.GM_VAULT ?? "") ? await import("./secrets/vault") : null;
  // The address a typed request's link names: GM_PUBLIC_URL, tailscale serve's name, or this machine's tailnet name.
  // Remembered for 30 seconds: finding it can run `tailscale`, and grove tui asks while a request waits.
  let known: { url: string | null; at: number } | null = null;
  const baseUrl = async () => {
    if (known && Date.now() - known.at < 30_000) return known.url;
    known = { url: (await (await import("./mobile/pairing")).bridgeAddress(cfg.port, env))?.url ?? null, at: Date.now() };
    return known.url;
  };
  extensions.push(s.secrets({ ...s.secretsConfigFromEnv(env), baseUrl, sealed: v?.vault(v.vaultConfigFromEnv(env)), notify: (n) => (announce?.(n), announceMcp?.(n)) }));
}
// GM_SCHEDULES=off is the kill switch for firing grove's schedules and relaying their approvals: not even loaded.
// A run waiting for an answer is told to phones through the mobile extension's notifier, like a secret request.
if (!/^(off|0|false|no)$/i.test(env.GM_SCHEDULES ?? "")) {
  const s = await import("./schedules");
  extensions.push(s.schedules({ ...s.schedulesConfigFromEnv(env), notify: (n) => announce?.(n) }));
}
// GM_WATCHERS=off is the kill switch for 24/7 watchers (GitHub PR/workflow/branch & HTTP health checks): not even loaded.
if (!/^(off|0|false|no)$/i.test(env.GM_WATCHERS ?? "")) {
  const w = await import("./watchers");
  extensions.push(w.watchers({ ...w.watchersConfigFromEnv(env), notify: (n) => announce?.(n) }));
}
// GM_MCP=off is the kill switch for the MCP server (Streamable HTTP at /mcp): not even loaded.
if (!/^(off|0|false|no)$/i.test(env.GM_MCP ?? "")) {
  const m = await import("./mcp");
  const make = m.mcp(m.mcpConfigFromEnv(env));
  extensions.push((host) => {
    const x = make(host) as ReturnType<ReturnType<typeof m.mcp>>;
    announceMcp = (n) => (x as unknown as { announceSecret(n: unknown): void }).announceSecret(n);
    return x;
  });
}
// Previews of a worktree's dev server are off unless this machine turns them on (GM_PREVIEW=1): not loaded otherwise.
if (/^(1|on|true|yes)$/i.test(env.GM_PREVIEW ?? "")) {
  const p = await import("./preview");
  extensions.push(p.preview(p.previewConfigFromEnv(env)));
}
// The Taildrop inbox (files shared from the phone) is off unless this machine turns it on (GM_INBOX=1): not loaded otherwise.
// A file that arrives is told to phones through the mobile extension's notifier.
// Nothing about it may keep the bridge from starting: a load failure is logged and the inbox is left out.
if (/^(1|on|true|yes)$/i.test(env.GM_INBOX ?? "")) {
  try {
    const i = await import("./inbox");
    extensions.push(i.inbox({ ...i.inboxConfigFromEnv(env), notify: (n) => announce?.(n) }));
  } catch (e: any) {
    console.error(`inbox: not loaded: ${e?.message ?? e}`);
  }
}
// GM_DIFF=off is the kill switch for turn diffs (what an agent's turn changed, read from git): not even loaded.
if (!/^(off|0|false|no)$/i.test(env.GM_DIFF ?? "")) {
  const d = await import("./diff");
  extensions.push(d.diff(d.diffConfigFromEnv(env)));
}
// GM_PINS=off is the kill switch for shared pins, names and use (grove pins): not even loaded.
if (!/^(off|0|false|no)$/i.test(env.GM_PINS ?? "")) {
  const p = await import("./pins");
  extensions.push(p.pins());
}
// GM_SHARE=off is the kill switch for prompt and watch links: not even loaded. Watch links are
// off within it unless GM_SHARE_WATCH=on. A viewer's message to approve is told to phones like a secret request.
if (!/^(off|0|false|no)$/i.test(env.GM_SHARE ?? "")) {
  const s = await import("./share");
  extensions.push(s.share({ ...s.shareConfigFromEnv(env), notify: (n) => announce?.(n) }));
}
// The review webhook (the Run full review button) exists only when GM_REVIEW_WEBHOOK_SECRET is set: not even loaded otherwise.
if (env.GM_REVIEW_WEBHOOK_SECRET?.trim()) {
  const r = await import("./review");
  extensions.push(r.review(r.reviewConfigFromEnv(env)));
}
// GM_FEEDBACK=off is the kill switch for reports from the app (grove feedback): not even loaded.
if (!/^(off|0|false|no)$/i.test(env.GM_FEEDBACK ?? "")) {
  const f = await import("./feedback");
  extensions.push(f.feedback(f.feedbackConfigFromEnv(env)));
}
cfg.extensions = extensions;

const b = startBridge(cfg);
await b.ready;
// `grove failover` on a timer, when config.json has "failover" (GM_FAILOVER=off turns it off). A sweep still running
// when the bridge stops is left to finish: grove's lock keeps the next one away.
const failover = startFailover(b.groves, failoverConfigFromEnv(env), (l) => console.log(l));
// A stop from the supervisor or a Ctrl-C still saves the usage counts the debounce was holding.
for (const sig of ["SIGTERM", "SIGINT"] as const) process.on(sig, () => { failover.stop(); b.stop(); process.exit(0); });
const onUpdated = (r: Extract<Awaited<ReturnType<typeof checkForUpdate>>, { updated: true }>) => {
  console.log(`updated ${r.from} -> ${r.to} (${r.files.length} files)${r.restart ? ", restarting" : ""}`);
  b.setVersion(r.to);
  if (!r.restart) return;
  // Under a supervisor (systemd, the Windows launcher's loop) exiting is enough; otherwise
  // start ourselves again, detached, with nothing watching it and its output going nowhere.
  setTimeout(() => {
    failover.stop();
    b.stop();
    if (env.GM_SUPERVISED !== "1") respawn();
    process.exit(0);
  }, 1500);
};
// GM_MANAGED=1 (grove bridge): grove's checkout moves it, and `grove bridge run` restarts this on the new code.
const managed = env.GM_MANAGED === "1";
if (!managed) (globalThis as any).__gmOnUpdate = onUpdated;
if (!managed && env.GM_AUTO_UPDATE !== "0") {
  const every = Math.max(1, Number(env.GM_UPDATE_MINUTES) || 30) * 60000;
  const requireChecks = env.GM_UPDATE_REQUIRE_CHECKS === "1";
  let lastReason = "";
  const tick = async () => {
    const r = await checkForUpdate({ root, branch: CHANNEL_BRANCH[cfg.channel!], requireChecks });
    if (r.updated) return onUpdated(r);
    // Green only can hold an update back for a while; say why in the log, once per reason.
    if (requireChecks && r.reason !== "up to date" && r.reason !== lastReason) console.log(`not updating: ${r.reason}`);
    lastReason = r.reason;
  };
  setTimeout(tick, 30000);
  setInterval(tick, every);
}
console.log(`grove-bridge on http://${cfg.host}:${cfg.port} (herdr socket ${cfg.socketPath}, ${cfg.channel} channel, extensions: ${b.extensions.map((x) => x.name).join(", ") || "none"})`);
// A local-development bridge (no Tailscale check) has no phone to pair.
if (!cfg.allowLocal && pairingText) void pairingText(cfg.port).then((t) => console.log(t)).catch(() => {});
if (cfg.grovesError) console.error(cfg.grovesError);
if (cfg.badOrigins?.length) console.error(`GM_TRUSTED_ORIGINS: not origins, ignored: ${cfg.badOrigins.join(", ")}`);
if (cfg.trustedOrigins?.length) console.log(`trusted origins: ${cfg.trustedOrigins.join(", ")}`);
if (cfg.webRoot && cfg.serveWeb !== false) console.log(`serving the web app in ${cfg.webRoot}`);
if ((cfg.groves?.length ?? 0) > 1) console.log(`groves: ${cfg.groves!.map((g) => `${g.id} (${g.command.join(" ")})`).join(", ")}`);
for (const h of b.herdrs.hosts) {
  const v = h.state.view;
  const which = h.id ? `${h.id}'s own herdr` : "herdr";
  if (!v.connected) console.warn(`${which} not reachable yet: ${v.error ?? h.relay?.error ?? ""}`);
}
