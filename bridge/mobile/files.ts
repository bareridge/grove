// Serves agent-written images and HTML from allowed roots (the pane's worktree and the
// bridge's uploads folder) over GET /file. Resolves symlinks and `..`, refuses secrets,
// vault, and internal files, sniffs content types, and caps file size.
import { open, realpath } from "node:fs/promises";
import { homedir } from "node:os";
import { basename, extname, isAbsolute, join, relative, resolve } from "node:path";

export const MAX_SERVE_FILE = 10 * 1024 * 1024;

export interface FileAuditEntry {
  at: number;
  user: string;
  path: string;
  type: string;
  bytes: number;
  pane?: string;
}

export type ServeResult =
  | { ok: true; bytes: Uint8Array; type: string; path: string; isHtmlOrSvg: boolean }
  | { ok: false; status: number; error: string };

const normCase = (p: string) => (process.platform === "win32" ? p.toLowerCase() : p);

/** Whether `target` is `base` or inside it. */
export function isInsideOrSame(target: string, base: string): boolean {
  const rel = relative(normCase(base), normCase(target));
  return rel === "" || (!rel.startsWith("..") && !isAbsolute(rel));
}

/** Whether `target` is strictly inside `root` (not the root directory itself). */
export function isStrictlyInside(target: string, root: string): boolean {
  const rel = relative(normCase(root), normCase(target));
  return rel !== "" && !rel.startsWith("..") && !isAbsolute(rel);
}

/** Paths kept by the secrets broker, vault, and notification state: never served. */
export function forbiddenPaths(env: Record<string, string | undefined>, notifyDir?: string): string[] {
  const home = env.HOME || env.USERPROFILE || homedir();
  const paths = [
    env.GM_SECRETS_DIR || join(home, ".config", "grove-bridge", "secrets"),
    env.GM_VAULT_DIR || join(home, ".local", "share", "grove-bridge", "vault"),
    env.GM_SECRETS_TOKEN_FILE ||
      (env.CREDENTIALS_DIRECTORY
        ? join(env.CREDENTIALS_DIRECTORY, "op-service-account-token")
        : join(home, ".config", "grove-bridge", "op-service-account-token")),
    notifyDir || env.GM_NOTIFY_DIR || join(home, ".config", "grove-bridge", "notify"),
  ];
  if (env.GM_FCM_KEY_FILE) paths.push(env.GM_FCM_KEY_FILE);
  return paths.map((p) => resolve(p));
}

/** Whether a path names `.git`, `.env*`, or `*.local.json`. */
export function isForbiddenName(filePath: string): boolean {
  const segments = filePath.replace(/\\/g, "/").split("/").filter(Boolean);
  if (segments.some((s) => s.toLowerCase() === ".git")) return true;
  const base = basename(filePath);
  return /^\.env(\..+)?$/i.test(base) || /\.local\.json$/i.test(base);
}

const startsWith = (b: Uint8Array, sig: number[], at = 0) =>
  b.length >= at + sig.length && sig.every((x, i) => b[at + i] === x);
const ascii = (s: string) => [...s].map((c) => c.charCodeAt(0));

function decodeUtf8(bytes: Uint8Array): string | null {
  if (bytes.includes(0)) return null;
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
}

/** Sniffs image and HTML/SVG types from magic bytes and (for text formats) extension. */
export function sniffServedFile(filePath: string, bytes: Uint8Array): { type: string; isHtmlOrSvg: boolean } | null {
  if (startsWith(bytes, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return { type: "image/png", isHtmlOrSvg: false };
  if (startsWith(bytes, [0xff, 0xd8, 0xff])) return { type: "image/jpeg", isHtmlOrSvg: false };
  if (startsWith(bytes, ascii("GIF87a")) || startsWith(bytes, ascii("GIF89a"))) return { type: "image/gif", isHtmlOrSvg: false };
  if (startsWith(bytes, ascii("RIFF")) && startsWith(bytes, ascii("WEBP"), 8)) return { type: "image/webp", isHtmlOrSvg: false };
  const ext = extname(filePath).toLowerCase();
  if (ext === ".bmp" && startsWith(bytes, ascii("BM"))) return { type: "image/bmp", isHtmlOrSvg: false };
  if (ext === ".svg") {
    const text = decodeUtf8(bytes);
    if (text === null) return null;
    const trimmed = text.replace(/^\uFEFF/, "").trimStart();
    const lower = trimmed.toLowerCase();
    if ((lower.startsWith("<svg") || lower.startsWith("<?xml") || lower.startsWith("<!doctype")) && /<svg[\s>]/i.test(trimmed)) {
      return { type: "image/svg+xml", isHtmlOrSvg: true };
    }
    return null;
  }
  if (ext === ".html" || ext === ".htm") {
    if (decodeUtf8(bytes) !== null) return { type: "text/html; charset=utf-8", isHtmlOrSvg: true };
    return null;
  }
  return null;
}

function formatMaxSize(maxBytes: number): string {
  if (maxBytes >= 1024 * 1024 && maxBytes % (1024 * 1024) === 0) return `${maxBytes / (1024 * 1024)} MB`;
  if (maxBytes >= 1024 && maxBytes % 1024 === 0) return `${maxBytes / 1024} KB`;
  return `${maxBytes} bytes`;
}

async function isUnderForbidden(candidate: string, realTarget: string | null, env: Record<string, string | undefined>, notifyDir?: string): Promise<boolean> {
  const list = forbiddenPaths(env, notifyDir);
  for (const f of list) {
    if (isInsideOrSame(candidate, f)) return true;
    if (realTarget && isInsideOrSame(realTarget, f)) return true;
    const realF = await realpath(f).catch(() => null);
    if (realF) {
      if (isInsideOrSame(candidate, realF)) return true;
      if (realTarget && isInsideOrSame(realTarget, realF)) return true;
    }
  }
  return false;
}

export async function readAllowedFile(opts: {
  rawPath: string | null;
  pane?: string | null;
  worktree?: string | null;
  uploadDir: string;
  env: Record<string, string | undefined>;
  notifyDir?: string;
  maxBytes?: number;
}): Promise<ServeResult> {
  const { rawPath, pane, worktree, uploadDir, env, notifyDir } = opts;
  const maxBytes = opts.maxBytes ?? MAX_SERVE_FILE;

  if (typeof rawPath !== "string" || !rawPath.trim() || rawPath.length > 4096 || rawPath.includes("\0")) {
    return { ok: false, status: 400, error: "Give a file path." };
  }

  let candidate: string;
  if (isAbsolute(rawPath)) {
    candidate = resolve(rawPath);
  } else if (worktree) {
    candidate = resolve(worktree, rawPath);
  } else if (pane) {
    return { ok: false, status: 403, error: "That pane isn't in a worktree on the board." };
  } else {
    return { ok: false, status: 400, error: "Give an absolute path, or name the pane." };
  }

  const rootInputs = [worktree, uploadDir].filter((r): r is string => typeof r === "string" && r.length > 0);
  const roots = await Promise.all(
    rootInputs.map(async (r) => ({
      raw: resolve(r),
      real: await realpath(r).catch(() => null),
    })),
  );

  // Big uploads' staging folder (bridge/bigupload.ts): unfinished, unchecked files, never served.
  const staging = join(resolve(uploadDir), ".big");
  const stagingReal = await realpath(staging).catch(() => null);
  const inStaging = (p: string) => isInsideOrSame(p, staging) || (stagingReal !== null && isInsideOrSame(p, stagingReal));

  let realTarget: string;
  try {
    realTarget = await realpath(candidate);
  } catch (e: any) {
    if (e?.code === "ENOENT" || e?.code === "ENOTDIR") {
      const insideRawOrReal = roots.some((r) => isStrictlyInside(candidate, r.raw) || (r.real !== null && isStrictlyInside(candidate, r.real)));
      if (!insideRawOrReal) return { ok: false, status: 403, error: "That file is outside the allowed folders." };
      if (isForbiddenName(candidate) || inStaging(candidate) || (await isUnderForbidden(candidate, null, env, notifyDir))) {
        return { ok: false, status: 403, error: "That file can't be served." };
      }
      return { ok: false, status: 404, error: "File not found." };
    }
    return { ok: false, status: 403, error: "That file can't be read." };
  }

  if (!roots.some((r) => r.real !== null && isStrictlyInside(realTarget, r.real))) {
    return { ok: false, status: 403, error: "That file is outside the allowed folders." };
  }

  if (isForbiddenName(candidate) || isForbiddenName(realTarget) || inStaging(candidate) || inStaging(realTarget) || (await isUnderForbidden(candidate, realTarget, env, notifyDir))) {
    return { ok: false, status: 403, error: "That file can't be served." };
  }

  let fh: Awaited<ReturnType<typeof open>> | null = null;
  let bytes: Uint8Array;
  try {
    fh = await open(realTarget, "r");
    const st = await fh.stat();
    if (!st.isFile()) return { ok: false, status: 403, error: "Only regular files can be served." };
    if (st.size > maxBytes) return { ok: false, status: 413, error: `That file is too large (${formatMaxSize(maxBytes)} max).` };
    if (st.size === 0) return { ok: false, status: 415, error: "Only images and HTML files can be served." };

    const buf = Buffer.allocUnsafe(maxBytes + 1);
    let total = 0;
    while (total <= maxBytes) {
      const { bytesRead } = await fh.read(buf, total, buf.length - total, total);
      if (bytesRead === 0) break;
      total += bytesRead;
    }
    if (total > maxBytes) return { ok: false, status: 413, error: `That file is too large (${formatMaxSize(maxBytes)} max).` };
    if (total === 0) return { ok: false, status: 415, error: "Only images and HTML files can be served." };
    bytes = new Uint8Array(buf.buffer, buf.byteOffset, total);
  } catch {
    return { ok: false, status: 403, error: "That file can't be read." };
  } finally {
    await fh?.close().catch(() => {});
  }

  const sniffed = sniffServedFile(realTarget, bytes);
  if (!sniffed) return { ok: false, status: 415, error: "Only images and HTML files can be served." };

  return { ok: true, bytes, type: sniffed.type, path: realTarget, isHtmlOrSvg: sniffed.isHtmlOrSvg };
}
