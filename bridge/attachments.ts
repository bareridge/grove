// Attachments: a file or photo from the phone, saved in the worktree the agent works in,
// so the agent can open it by a path in its own folder. They go in <worktree>/.grove/attachments/,
// a folder that ignores itself (.grove/.gitignore is "*"): git never sees them, the worktree
// stays clean, and `grove remove` (git worktree remove) takes them away with the worktree.
//
// Which worktrees exist and where they are is grove's to say: the bridge only writes into a
// worktree on a grove's board (groves.ts, Groves.worktree), at the path the board gives.
import { spawn } from "node:child_process";
import { createReadStream } from "node:fs";
import { lstat, mkdir, writeFile } from "node:fs/promises";
import { join, posix, win32 } from "node:path";
import { safeName } from "./uploads";

/** The largest attachment: base64 in one WebSocket message, it stays under Bun's 16 MB frame limit. */
export const MAX_ATTACHMENT = 10 * 1024 * 1024;

/** Where they go, under the worktree; and the folder whose .gitignore hides them. */
export const ATTACH_DIR = ".grove/attachments";

export interface Sniffed {
  /** The media type the bytes are. */
  type: string;
  /** The extension the saved file gets ("" keeps the name's own, for text). */
  ext: string;
  image: boolean;
}

const startsWith = (b: Uint8Array, sig: number[], at = 0) => sig.every((x, i) => b[at + i] === x);
const ascii = (s: string) => [...s].map((c) => c.charCodeAt(0));

/**
 * What the bytes are, by their content, never by the name: a PNG, JPEG, GIF or WebP image,
 * a PDF, or UTF-8 text with no NUL bytes. Anything else (an executable, an archive, a HEIC
 * photo agents can't read) is refused with a reason to show.
 */
export function sniff(bytes: Uint8Array): Sniffed | string {
  if (startsWith(bytes, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return { type: "image/png", ext: ".png", image: true };
  if (startsWith(bytes, [0xff, 0xd8, 0xff])) return { type: "image/jpeg", ext: ".jpg", image: true };
  if (startsWith(bytes, ascii("GIF87a")) || startsWith(bytes, ascii("GIF89a"))) return { type: "image/gif", ext: ".gif", image: true };
  if (startsWith(bytes, ascii("RIFF")) && startsWith(bytes, ascii("WEBP"), 8)) return { type: "image/webp", ext: ".webp", image: true };
  if (startsWith(bytes, ascii("%PDF-"))) return { type: "application/pdf", ext: ".pdf", image: false };
  if (startsWith(bytes, ascii("ftyp"), 4)) return "HEIC and other camera formats can't be attached: send the photo as a JPEG or PNG.";
  if (!bytes.includes(0)) {
    try {
      new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      return { type: "text/plain", ext: "", image: false };
    } catch {}
  }
  return "Only images (PNG, JPEG, GIF, WebP), PDFs and text files can be attached.";
}

/** The saved file's name: the client's, made safe, with the extension its bytes call for. */
export function attachmentName(raw: string, s: Sniffed, stamp = new Date()) {
  let name = safeName(raw);
  if (s.ext) {
    const dot = name.lastIndexOf(".");
    const own = dot > 0 ? name.slice(dot).toLowerCase() : "";
    const same = own === s.ext || (s.ext === ".jpg" && own === ".jpeg");
    if (!same) name = (dot > 0 ? name.slice(0, dot) : name) + s.ext;
  } else if (!name.includes(".")) name += ".txt";
  const at = stamp.toISOString().replace(/[-:T]/g, "").slice(0, 14);
  return `${at}-${crypto.randomUUID().slice(0, 4)}-${name}`;
}

/** Writes `bytes` as <worktree>/.grove/attachments/<name>, the worktree already being there. */
export type WriteAttachment = (worktree: string, name: string, bytes: Uint8Array) => Promise<void>;

/** On this machine's own file system. */
/** Makes <worktree>/.grove/attachments and its .gitignore ready, refusing a worktree or .grove that isn't a plain folder. */
export async function prepareLocal(worktree: string) {
  const st = await lstat(worktree).catch(() => null);
  if (!st?.isDirectory()) throw new Error("That worktree's folder isn't there.");
  const grove = join(worktree, ".grove");
  // A .grove that is a link (a repo could commit one) could point anywhere: not followed.
  const g = await lstat(grove).catch(() => null);
  if (g && !g.isDirectory()) throw new Error("This worktree's .grove isn't a folder: nothing was saved.");
  await mkdir(join(grove, "attachments"), { recursive: true, mode: 0o700 });
  await writeFile(join(grove, ".gitignore"), "*\n", { flag: "wx" }).catch((e) => {
    if (e?.code !== "EEXIST") throw e;
  });
  return join(grove, "attachments");
}

export const writeLocal: WriteAttachment = async (worktree, name, bytes) => {
  await writeFile(join(await prepareLocal(worktree), name), bytes, { mode: 0o600, flag: "wx" });
};

// The same steps in sh, for a worktree inside WSL: $1 the worktree, $2 the name, the bytes on stdin.
const WSL_SCRIPT = [
  "set -e",
  "umask 077",
  '[ -d "$1" ] || { echo "That worktree\'s folder isn\'t there." >&2; exit 3; }',
  '[ ! -L "$1/.grove" ] && { [ ! -e "$1/.grove" ] || [ -d "$1/.grove" ]; } || { echo "This worktree\'s .grove isn\'t a folder: nothing was saved." >&2; exit 3; }',
  'mkdir -p "$1/.grove/attachments"',
  '[ -e "$1/.grove/.gitignore" ] || printf "*\\n" > "$1/.grove/.gitignore"',
  'set -C',
  'cat > "$1/.grove/attachments/$2"',
].join("; ");

/** The command that writes an attachment inside a WSL distro ("" for WSL's default). */
export function wslWriteCommand(distro: string, worktree: string, name: string): string[] {
  return ["wsl.exe", ...(distro ? ["-d", distro] : []), "-e", "sh", "-c", WSL_SCRIPT, "sh", worktree, name];
}

/** Writes through wsl.exe, the bytes on its stdin: a WSL grove's worktree is a Linux path. */
export function writeWsl(distro: string, run = spawn): WriteAttachment {
  return (worktree, name, bytes) =>
    new Promise((resolve, reject) => {
      const [bin, ...args] = wslWriteCommand(distro, worktree, name);
      const child = run(bin, args, { stdio: ["pipe", "ignore", "pipe"], windowsHide: true });
      let err = "";
      child.stderr?.on("data", (d) => (err += d));
      child.on("error", reject);
      child.on("close", (code) => (code === 0 ? resolve() : reject(new Error(err.trim().split("\n").pop() || `wsl.exe exited ${code}`))));
      // A refusal exits before reading stdin: the broken pipe is not the error, the exit is.
      child.stdin?.on("error", () => {});
      child.stdin?.end(Buffer.from(bytes));
    });
}

/** Where the saved file is, as the agent's machine names it: a Linux path for a WSL grove, else this machine's own. */
export const attachmentPath = (worktree: string, name: string, wsl: boolean, platform: string = process.platform) =>
  (wsl || platform !== "win32" ? posix.join : win32.join)(worktree, ATTACH_DIR, name);

export interface Attached {
  path: string;
  relative: string;
  name: string;
  bytes: number;
  type: string;
  image: boolean;
}

/** Checks and saves one attachment: the bytes decoded from base64, their size, their type. */
export async function saveAttachment(o: { worktree: string; wsl: boolean; write: WriteAttachment; name: unknown; data: unknown; platform?: string }): Promise<Attached> {
  if (typeof o.data !== "string" || !o.data) throw new Error("No file was sent (data is its bytes in base64).");
  // Checked before decoding: base64 is 4 characters for every 3 bytes.
  if (o.data.length > Math.ceil(MAX_ATTACHMENT / 3) * 4 + 4) throw new Error(`That file is over ${MAX_ATTACHMENT / 1024 / 1024} MB.`);
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(o.data)) throw new Error("data isn't base64.");
  const bytes = new Uint8Array(Buffer.from(o.data, "base64"));
  if (!bytes.byteLength) throw new Error("That file is empty.");
  if (bytes.byteLength > MAX_ATTACHMENT) throw new Error(`That file is over ${MAX_ATTACHMENT / 1024 / 1024} MB.`);
  const s = sniff(bytes);
  if (typeof s === "string") throw new Error(s);
  const name = attachmentName(typeof o.name === "string" ? o.name : "file", s);
  await o.write(o.worktree, name, bytes);
  return { path: attachmentPath(o.worktree, name, o.wsl, o.platform), relative: `${ATTACH_DIR}/${name}`, name, bytes: bytes.byteLength, type: s.type, image: s.image };
}

// A big file, already on this machine's disk, into a WSL worktree: streamed through wsl.exe into
// a temporary name and renamed when it is all there, so the name never holds half a file.
const WSL_FILE_SCRIPT = WSL_SCRIPT.replace(
  'cat > "$1/.grove/attachments/$2"',
  't="$1/.grove/attachments/.$2.tmp"; trap \'rm -f "$t"\' EXIT; cat > "$t"; [ ! -e "$1/.grove/attachments/$2" ]; mv "$t" "$1/.grove/attachments/$2"; trap - EXIT',
);

/** Streams the file at `src` into a WSL worktree's .grove/attachments/<name>. */
export function writeWslFile(distro: string, run = spawn) {
  return (worktree: string, name: string, src: string) =>
    new Promise<void>((resolve, reject) => {
      const args = [...(distro ? ["-d", distro] : []), "-e", "sh", "-c", WSL_FILE_SCRIPT, "sh", worktree, name];
      const child = run("wsl.exe", args, { stdio: ["pipe", "ignore", "pipe"], windowsHide: true });
      let err = "";
      child.stderr?.on("data", (d) => (err += d));
      child.on("error", reject);
      child.on("close", (code) => (code === 0 ? resolve() : reject(new Error(err.trim().split("\n").pop() || `wsl.exe exited ${code}`))));
      child.stdin?.on("error", () => {});
      // If src can't be read, wsl.exe is stopped and told why, not left waiting for bytes.
      createReadStream(src)
        .on("error", (e) => {
          child.kill();
          reject(e);
        })
        .pipe(child.stdin!);
    });
}
