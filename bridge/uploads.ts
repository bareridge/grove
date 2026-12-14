// Files and photos sent from the phone. They are saved on this computer, and
// the app puts the saved path in the message so the agent can read the file.
import { mkdir, readdir, stat, unlink, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

export const MAX_UPLOAD = 25 * 1024 * 1024;
const KEEP_MS = 7 * 24 * 3600 * 1000;
const IMAGE = /\.(png|jpe?g|gif|webp|heic|heif|bmp)$/i;

export const uploadDir = (env: Record<string, string | undefined> = process.env) =>
  env.GM_UPLOAD_DIR || join(env.HOME || homedir(), ".cache", "grove-mobile", "uploads");

/** A safe file name: no folders, no odd characters, never empty. */
export function safeName(raw: string) {
  const base = raw.split(/[\\/]/).pop() ?? "";
  const clean = base.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._]+/, "").slice(-100);
  return clean || "file";
}

export async function saveUpload(dir: string, rawName: string, bytes: Uint8Array) {
  if (bytes.byteLength > MAX_UPLOAD) throw new Error(`That file is over ${MAX_UPLOAD / 1024 / 1024} MB.`);
  if (!bytes.byteLength) throw new Error("That file is empty.");
  await mkdir(dir, { recursive: true, mode: 0o700 });
  const name = safeName(rawName);
  const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
  const path = join(dir, `${stamp}-${crypto.randomUUID().slice(0, 4)}-${name}`);
  await writeFile(path, bytes, { mode: 0o600 });
  return { path, name, bytes: bytes.byteLength, image: IMAGE.test(name) };
}

/** Removes uploads older than a week so the folder doesn't grow forever. */
export async function pruneUploads(dir: string, now = Date.now()) {
  let files: string[] = [];
  try {
    files = await readdir(dir);
  } catch {
    return 0;
  }
  let n = 0;
  for (const f of files) {
    try {
      const p = join(dir, f);
      if (now - (await stat(p)).mtimeMs > KEEP_MS) {
        await unlink(p);
        n++;
      }
    } catch {}
  }
  return n;
}
