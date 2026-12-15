// Git reads for the diff extension: a tree of a worktree as it is now (made with a throwaway
// index, so the repo's own index, refs and working files are never touched), and the bounded
// diff of two trees. Read-only as far as the worktree goes.
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

export interface GitResult {
  ok: boolean;
  out: string;
}

/** Runs git in `cwd`; `env` is added to the process's. Never throws. */
export async function git(cwd: string, args: string[], env: Record<string, string> = {}): Promise<GitResult> {
  try {
    const p = Bun.spawn(["git", "-c", "core.quotepath=off", ...args], {
      cwd,
      env: { ...process.env, GIT_OPTIONAL_LOCKS: "0", GIT_TERMINAL_PROMPT: "0", ...env },
      stdout: "pipe",
      stderr: "pipe",
      stdin: "ignore",
    });
    const [out] = await Promise.all([new Response(p.stdout).text(), new Response(p.stderr).text()]);
    return { ok: (await p.exited) === 0, out };
  } catch {
    return { ok: false, out: "" };
  }
}

/** Whether `cwd` is inside a git work tree. */
export async function isWorktree(cwd: string): Promise<boolean> {
  const r = await git(cwd, ["rev-parse", "--is-inside-work-tree"]);
  return r.ok && r.out.trim() === "true";
}

/** A tree id of the worktree's files now: HEAD plus every change and new file, minus what .gitignore hides. */
export async function snapshotTree(cwd: string): Promise<string | null> {
  const dir = await mkdtemp(join(tmpdir(), "gm-diff-"));
  try {
    const env = { GIT_INDEX_FILE: join(dir, "index") };
    // A repo with no commit yet has no HEAD to start the index from: it starts empty.
    if ((await git(cwd, ["rev-parse", "--verify", "-q", "HEAD"])).ok) {
      if (!(await git(cwd, ["read-tree", "HEAD"], env)).ok) return null;
    }
    if (!(await git(cwd, ["add", "-A", "--", "."], env)).ok) return null;
    const t = await git(cwd, ["write-tree"], env);
    return t.ok ? t.out.trim() : null;
  } finally {
    await rm(dir, { recursive: true, force: true }).catch(() => {});
  }
}

/** The branch a worktree is compared with in the branch view: the remote's default, else main or master. */
export async function baseBranch(cwd: string): Promise<{ name: string; commit: string } | null> {
  const head = await git(cwd, ["symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"]);
  const candidates = [head.ok ? head.out.trim() : "", "origin/main", "main", "origin/master", "master"].filter(Boolean);
  for (const name of candidates) {
    const mb = await git(cwd, ["merge-base", name, "HEAD"]);
    if (mb.ok && mb.out.trim()) return { name, commit: mb.out.trim() };
  }
  return null;
}

export type DiffStatus = "added" | "modified" | "deleted" | "renamed";

export interface DiffFile {
  path: string;
  oldPath?: string;
  status: DiffStatus;
  added: number | null;
  deleted: number | null;
  binary: boolean;
  collapsed: boolean;
  cut: "file" | "total" | null;
  diff: string;
}

export interface DiffResult {
  files: DiffFile[];
  stats: { files: number; added: number; deleted: number };
  truncated: boolean;
}

export interface DiffLimits {
  maxFile: number;
  maxTotal: number;
  /** Most files listed; the rest are only counted. */
  maxFiles: number;
}

/** `.git`, `.env*` or `*.local.json` in a path: never shown, as GET /file never serves them. */
const isForbiddenName = (path: string) => {
  const segs = path.replace(/\\/g, "/").split("/").filter(Boolean);
  const base = segs[segs.length - 1] ?? "";
  return segs.some((s) => s.toLowerCase() === ".git") || /^\.env(\..+)?$/i.test(base) || /\.local\.json$/i.test(base);
};

const LOCK = /(^|\/)(package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|uv\.lock|poetry\.lock|Pipfile\.lock|Cargo\.lock|Gemfile\.lock|composer\.lock|go\.sum|packages\.lock\.json)$/;
const GENERATED = /(\.min\.(js|css)|\.map|\.snap|\.pb\.go|_pb2\.py)$/;

/** Lock and generated files: listed with their counts, never with content. */
export const isCollapsed = (path: string) => LOCK.test(path) || GENERATED.test(path) || isForbiddenName(path);

const byteLen = (s: string) => Buffer.byteLength(s, "utf8");

/** `s` cut to at most `max` bytes, at a line end, with a line saying how much more there was. */
function cutTo(s: string, max: number): string {
  const buf = Buffer.from(s, "utf8");
  if (buf.length <= max) return s;
  let head = buf.subarray(0, max).toString("utf8").replace(/�$/, "");
  const nl = head.lastIndexOf("\n");
  if (nl > 0) head = head.slice(0, nl + 1);
  const rest = buf.length - Buffer.byteLength(head, "utf8");
  return `${head}… ${rest} more bytes not shown\n`;
}

/** The files that differ between two trees, each with its bounded unified diff. */
export async function diffTrees(cwd: string, from: string, to: string, lim: DiffLimits): Promise<DiffResult | null> {
  const ns = await git(cwd, ["diff", "--no-color", "--no-ext-diff", "-M", "--name-status", "-z", from, to]);
  const num = await git(cwd, ["diff", "--no-color", "--no-ext-diff", "-M", "--numstat", "-z", from, to]);
  if (!ns.ok || !num.ok) return null;

  // name-status -z: STATUS\0path\0 (R/C: STATUS\0old\0new\0).
  const entries: { status: DiffStatus; path: string; oldPath?: string }[] = [];
  const parts = ns.out.split("\0");
  for (let i = 0; i < parts.length; ) {
    const code = parts[i++];
    if (!code) continue;
    if (code[0] === "R" || code[0] === "C") {
      const oldPath = parts[i++];
      const path = parts[i++];
      entries.push({ status: code[0] === "R" ? "renamed" : "added", path, ...(code[0] === "R" ? { oldPath } : {}) });
    } else {
      const path = parts[i++];
      entries.push({ status: code[0] === "A" ? "added" : code[0] === "D" ? "deleted" : "modified", path });
    }
  }

  // numstat -z: ADDED\tDELETED\tpath\0 (renames: ADDED\tDELETED\t\0old\0new\0); "-" for binary.
  const counts = new Map<string, { added: number | null; deleted: number | null }>();
  const np = num.out.split("\0");
  for (let i = 0; i < np.length; ) {
    const head = np[i++];
    const m = /^(-|\d+)\t(-|\d+)\t(.*)$/s.exec(head);
    if (!m) continue;
    let path = m[3];
    if (path === "") {
      i++; // old
      path = np[i++];
    }
    counts.set(path, { added: m[1] === "-" ? null : Number(m[1]), deleted: m[2] === "-" ? null : Number(m[2]) });
  }

  entries.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  const stats = { files: entries.length, added: 0, deleted: 0 };
  for (const e of entries) {
    const c = counts.get(e.path);
    stats.added += c?.added ?? 0;
    stats.deleted += c?.deleted ?? 0;
  }

  const files: DiffFile[] = [];
  let used = 0;
  let truncated = entries.length > lim.maxFiles;
  for (const e of entries.slice(0, lim.maxFiles)) {
    const c = counts.get(e.path) ?? { added: null, deleted: null };
    const binary = c.added === null && c.deleted === null;
    const collapsed = !binary && isCollapsed(e.path);
    const f: DiffFile = { path: e.path, ...(e.oldPath ? { oldPath: e.oldPath } : {}), status: e.status, added: c.added, deleted: c.deleted, binary, collapsed: collapsed || (binary && isForbiddenName(e.path)), cut: null, diff: "" };
    if (binary || collapsed) {
      files.push(f);
      if (collapsed) truncated = true;
      continue;
    }
    if (used >= lim.maxTotal) {
      f.cut = "total";
      truncated = true;
      files.push(f);
      continue;
    }
    const d = await git(cwd, ["diff", "--no-color", "--no-ext-diff", "-M", from, to, "--", ...(e.oldPath ? [e.oldPath] : []), e.path]);
    let text = d.ok ? d.out : "";
    const at = text.indexOf("\n@@");
    text = at >= 0 ? text.slice(at + 1) : "";
    const room = Math.min(lim.maxFile, lim.maxTotal - used);
    if (byteLen(text) > room) {
      text = cutTo(text, room);
      f.cut = room < lim.maxFile ? "total" : "file";
      truncated = true;
    }
    used += byteLen(text);
    f.diff = text;
    files.push(f);
  }
  return { files, stats, truncated };
}
