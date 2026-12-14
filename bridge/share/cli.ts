// `bun run share:prompt -- --repo <repo> [--folder <folder>] [--grove <id>] [--days <n>] [--base <url>] <text | ->`
// Prints a signed prompt link, for a PR comment or a message: the same link `share.prompt.create`
// makes, signed with this machine's bridge key (GM_SHARE_DIR/prompt.key). Run it as the user the
// bridge runs as, on the bridge's machine. `-` reads the prompt from stdin.
import { execFileSync } from "node:child_process";
import { join } from "node:path";
import { grovesFromEnv } from "../groves";
import { shareConfigFromEnv } from "./index";
import { loadKey, MAX_DAYS, promptError, promptLinks } from "./prompt";

const args = process.argv.slice(2);
const opts: Record<string, string> = {};
const rest: string[] = [];
for (let i = 0; i < args.length; i++) {
  const a = args[i];
  if (a.startsWith("--") && i + 1 < args.length) opts[a.slice(2)] = args[++i];
  else rest.push(a);
}
const die = (msg: string) => {
  console.error(msg);
  process.exit(1);
};

const text = rest.length === 1 && rest[0] === "-" ? await Bun.stdin.text() : rest.join(" ");
const specs = grovesFromEnv(process.env).specs;
const grove = opts.grove ?? (specs.length === 1 ? specs[0].id : "");
if (!grove) die("Which grove? This bridge serves more than one: --grove <id>.");
const days = Number(opts.days ?? 0);
if (!Number.isInteger(days) || days < 0 || days > MAX_DAYS) die(`--days is 0 (never expires) to ${MAX_DAYS}.`);
const p = { grove, repo: opts.repo ?? "", folder: opts.folder ?? "", text: text.trim(), expires: days ? Date.now() + days * 86_400_000 : 0 };
const why = promptError(p);
if (why) die(why);

/** The bridge's https address: --base, GM_PUBLIC_URL, or this machine's tailnet name. */
function address(): string {
  const given = (opts.base ?? shareConfigFromEnv().publicUrl ?? "").replace(/\/+$/, "");
  if (given) return given;
  try {
    const name = JSON.parse(execFileSync("tailscale", ["status", "--json"], { timeout: 5000, encoding: "utf8" }))?.Self?.DNSName;
    if (typeof name === "string" && name) return `https://${name.replace(/\.$/, "").toLowerCase()}`;
  } catch {}
  return "";
}

const base = address();
const links = promptLinks(loadKey(join(shareConfigFromEnv().dir!, "prompt.key")), p, base);
if (links.url) console.log(links.url);
console.log(links.link);
if (!base) console.error("No address for this bridge (no --base, GM_PUBLIC_URL or Tailscale): only the app link was made.");
