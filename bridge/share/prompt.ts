// Prompt links: a ready-made prompt for a repo or a worktree, in a link that opens Grove
// Mobile with it as a draft. The bridge signs each one with a key only it holds (HMAC-SHA256),
// so the app can tell a link this bridge made from one someone typed: it asks the bridge to
// read the link (`share.prompt.open`), and only a link that checks out becomes a draft. A
// prompt link never sends anything by itself; the person reads the draft and sends it.
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

/** The app's own link scheme: `grove-mobile://prompt?...`. */
export const APP_SCHEME = "grove-mobile";
/** Where the bridge serves a prompt link as a page: `https://<bridge>/share/prompt?...`. */
export const PROMPT_PATH = "/share/prompt";

export const MAX_PROMPT = 4000;
export const MAX_DAYS = 365;

export interface Prompt {
  grove: string;
  repo: string;
  /** "" for a prompt about a repo, not one worktree of it. */
  folder: string;
  text: string;
  /** When it stops working (ms); 0 for never. */
  expires: number;
}

/** A grove, repo or folder name as it can be put in a link: one line, 1-100 characters. */
const NAME = /^[^\r\n\0]{1,100}$/;

/** What is signed: every field, the text last (the fields before it hold no newline, so it can't be shifted). */
function signedText(p: Prompt): string {
  return ["grove-prompt-v1", p.grove, p.repo, p.folder, String(p.expires), p.text].join("\n");
}

/** The bridge's prompt key: 32 random bytes in `file` (0600), made the first time one is needed. */
export function loadKey(file: string): Buffer {
  try {
    const raw = readFileSync(file);
    if (raw.length >= 32) return raw;
  } catch {}
  const key = randomBytes(32);
  mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, key, { mode: 0o600 });
  renameSync(tmp, file);
  return key;
}

const sign = (key: Buffer, p: Prompt) => createHmac("sha256", key).update(signedText(p)).digest("base64url");

/** Why a prompt can't be made into a link ("" when it can). */
export function promptError(p: { grove?: unknown; repo?: unknown; folder?: unknown; text?: unknown }): string {
  if (typeof p.grove !== "string" || !NAME.test(p.grove)) return "Which grove? (grove)";
  if (typeof p.repo !== "string" || !NAME.test(p.repo)) return "Name the repo the prompt is for (repo).";
  if (p.folder !== undefined && p.folder !== "" && (typeof p.folder !== "string" || !NAME.test(p.folder))) return "folder is a worktree's folder name.";
  if (typeof p.text !== "string" || !p.text.trim()) return "A prompt link needs the prompt (text).";
  if (p.text.length > MAX_PROMPT) return `A prompt link holds up to ${MAX_PROMPT} characters.`;
  return "";
}

/** The query both forms of a link carry. */
function query(key: Buffer, p: Prompt): URLSearchParams {
  const q = new URLSearchParams({ v: "1", grove: p.grove, repo: p.repo });
  if (p.folder) q.set("folder", p.folder);
  if (p.expires) q.set("exp", String(p.expires));
  q.set("text", p.text);
  q.set("sig", sign(key, p));
  return q;
}

/** Both forms of a signed link: the app's (`grove-mobile://prompt?bridge=...`) and the bridge's page (`https://.../share/prompt?...`). */
export function promptLinks(key: Buffer, p: Prompt, base: string): { link: string; url: string } {
  const q = query(key, p);
  const app = new URLSearchParams({ bridge: base });
  for (const [k, v] of q) app.set(k, v);
  return { link: `${APP_SCHEME}://prompt?${app}`, url: base ? `${base}${PROMPT_PATH}?${q}` : "" };
}

/** The query of a link in either form, or of a bare query string. */
function queryOf(link: string): URLSearchParams | null {
  const s = link.trim();
  if (!s || s.length > 3 * MAX_PROMPT + 2000) return null;
  if (!s.includes("://")) return new URLSearchParams(s.startsWith("?") ? s.slice(1) : s);
  try {
    const u = new URL(s);
    if (u.protocol === `${APP_SCHEME}:` ? u.host !== "prompt" && u.pathname.replace(/^\/+/, "") !== "prompt" : u.pathname !== PROMPT_PATH) return null;
    return u.searchParams;
  } catch {
    return null;
  }
}

/** A link this bridge signed, read back; or why it isn't one. Expiry is checked against `now`. */
export function readPromptLink(key: Buffer, link: unknown, now = Date.now()): Prompt | string {
  const bad = "This prompt link wasn't made by this bridge, or it was changed.";
  const q = typeof link === "string" ? queryOf(link) : null;
  if (!q) return "That isn't a prompt link.";
  if (q.get("v") !== "1") return "This prompt link is from a newer bridge: update this one.";
  const exp = q.get("exp") ?? "0";
  if (!/^\d{1,15}$/.test(exp)) return bad;
  const p: Prompt = { grove: q.get("grove") ?? "", repo: q.get("repo") ?? "", folder: q.get("folder") ?? "", text: q.get("text") ?? "", expires: Number(exp) };
  if (promptError(p)) return bad;
  const want = Buffer.from(sign(key, p));
  const got = Buffer.from(q.get("sig") ?? "");
  if (got.length !== want.length || !timingSafeEqual(got, want)) return bad;
  if (p.expires && p.expires <= now) return "This prompt link has expired.";
  return p;
}
