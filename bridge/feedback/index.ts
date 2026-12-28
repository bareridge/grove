// The feedback extension: a report about grove or the phone app, sent from the app. grove
// does the work (`grove feedback`: what the report says, the pictures' metadata, `gh`, and
// filing one request id once); this only checks what a client may name (pictures it
// uploaded to this bridge, nothing else on the machine) and relays.
// See docs/bridge-protocol.md ("Feedback"). Nothing in the core imports this folder;
// bridge/main.ts adds it unless GM_FEEDBACK=off.
import { spawn } from "node:child_process";
import { lstat, readFile, realpath } from "node:fs/promises";
import { dirname } from "node:path";
import type { BridgeExtension, BridgeHost, Conn } from "../extension";

export const MAX_PICTURES = 6;
export const MAX_PICTURE_BYTES = 10 * 1024 * 1024;
const MAX_TITLE = 200;
const MAX_TEXT = 16_000;
const REQUEST = /^[A-Za-z0-9_-]{8,64}$/;
/** gh uploading pictures on a slow line: longer than grove's own wait for gh (180 s). */
const SEND_MS = 5 * 60_000;
/** `--check` runs gh twice, 30 s each at most: longer than the bridge's usual wait for grove. */
const CHECK_MS = 90_000;
const CHECK_LATE = { reason: "failed", message: "grove did not answer in time. Nothing was sent: try again." };
const SEND_LATE = { reason: "unknown", message: "grove did not answer in time: the report may or may not have been filed. Look before sending it again." };
const OLD_GROVE = "This grove has no feedback command yet: update grove.";

export interface FeedbackConfig {
  /** `GM_FEEDBACK=off` turns it off. */
  enabled?: boolean;
  /** Copies an uploaded picture into a WSL distro for its grove: the path there, and how to remove it (tests give their own). */
  intoWsl?: (distro: string, bytes: Uint8Array) => Promise<{ path: string; remove: () => void }>;
}

export function feedbackConfigFromEnv(env: Record<string, string | undefined> = process.env): FeedbackConfig {
  return { enabled: !/^(off|0|false|no)$/i.test(env.GM_FEEDBACK ?? "") };
}

const wslArgs = (distro: string) => [...(distro ? ["-d", distro] : []), "-e", "sh", "-c"];

/** A WSL grove reads Linux paths: the bytes go into a folder of their own inside WSL. */
export function intoWsl(distro: string, bytes: Uint8Array, run = spawn) {
  return new Promise<{ path: string; remove: () => void }>((resolve, reject) => {
    const script = 'umask 077; d=$(mktemp -d) && cat > "$d/picture" && echo "$d/picture"';
    const child = run("wsl.exe", [...wslArgs(distro), script], { stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    let out = "";
    child.stdout?.on("data", (d) => (out += d));
    child.on("error", reject);
    child.on("close", (code) => {
      const path = out.trim();
      if (code !== 0 || !path.endsWith("/picture")) return reject(new Error("A picture couldn't be copied into WSL."));
      const remove = () => void run("wsl.exe", [...wslArgs(distro), 'rm -rf -- "$1"', "sh", dirname(path).replace(/\\/g, "/")], { stdio: "ignore", windowsHide: true }).on("error", () => {});
      resolve({ path, remove });
    });
    child.stdin?.on("error", () => {});
    child.stdin?.end(Buffer.from(bytes));
  });
}

/** What `grove feedback --json` printed, whether it ended well or not; null when it printed no document. */
export function readDoc(out: unknown): any {
  try {
    const doc = JSON.parse(String(out));
    return doc && typeof doc === "object" && doc.version === 1 ? doc : null;
  } catch {
    return null;
  }
}

interface Ran {
  doc: any;
  /** Why there is no document. */
  reason?: string;
  message?: string;
}

/** The picture a client named, as the upload folder holds it: a file POST /upload saved there, never a link or another path. */
export async function uploaded(dir: string, path: unknown): Promise<string | null> {
  if (typeof path !== "string" || !path) return null;
  try {
    const st = await lstat(path);
    if (!st.isFile() || st.size > MAX_PICTURE_BYTES) return null;
    const real = await realpath(path);
    return dirname(real) === (await realpath(dir)) ? real : null;
  } catch {
    return null;
  }
}

export function feedback(cfg: FeedbackConfig = {}) {
  return (host: BridgeHost): BridgeExtension => {
    /** The sends running now, by request id: the same id again waits for the same answer. */
    const running = new Map<string, Promise<any>>();

    /** The grove that files it: the one named, else one on this machine, else the first. */
    const entryFor = (id: unknown) => {
      const all = host.groves.entries;
      if (typeof id === "string" && id) return all.find((e) => e.spec.id === id);
      return all.find((e) => e.spec.wsl === null) ?? all[0];
    };

    const run = async (entry: (typeof host.groves.entries)[number], args: string[], timeoutMs: number, late: typeof SEND_LATE): Promise<Ran> => {
      try {
        const out = await entry.run(args, { timeoutMs });
        const doc = readDoc(out);
        return doc ? { doc } : { doc: null, reason: "failed", message: "grove feedback didn't answer JSON." };
      } catch (e: any) {
        const doc = readDoc(e?.stdout);
        if (doc) return { doc };
        // Before anything reads the error: its message quotes the command, the user's text with it.
        if (e?.killed || e?.signal) return { doc: null, ...late };
        const why = String(e?.stderr || e?.message || e);
        if (/invalid choice|unrecognized arguments/i.test(why)) return { doc: null, reason: "old-grove", message: OLD_GROVE };
        const line = why.replace(/\x1b\[[0-9;]*m/g, "").split("\n").map((l) => l.trim()).filter((l) => l && !/^Command failed:/.test(l)).pop();
        return { doc: null, reason: "failed", message: (line || "grove failed").slice(0, 300) };
      }
    };

    async function check(conn: Conn, m: any) {
      const entry = entryFor(m.grove);
      const answer = (body: Record<string, unknown>) => conn.send({ t: "feedback.status", id: m.id, ...body });
      if (!entry) return answer({ ready: false, attach: false, reason: "bad-input", message: "That grove isn't one this bridge serves." });
      const r = await run(entry, ["feedback", "--check", "--json"], CHECK_MS, CHECK_LATE);
      if (!r.doc) return answer({ grove: entry.spec.id, ready: false, attach: false, reason: r.reason, message: r.message });
      const { version: _v, ok: _ok, ...doc } = r.doc;
      answer({ grove: entry.spec.id, ...doc });
    }

    /** grove's arguments for a client's report, or why it can't be one. */
    async function argsFor(m: any): Promise<{ args: string[]; pictures: string[] } | string> {
      if (m.target !== "grove" && m.target !== "app") return 'target is "grove" or "app".';
      if (typeof m.text !== "string" || !m.text.trim()) return "There is no text: say what is wrong or what you would like.";
      if (m.text.length > MAX_TEXT) return `The text is over ${MAX_TEXT} characters.`;
      if (m.title !== undefined && (typeof m.title !== "string" || m.title.length > MAX_TITLE)) return `The title is over ${MAX_TITLE} characters.`;
      if (m.kind !== undefined && m.kind !== "bug" && m.kind !== "idea") return 'kind is "bug" or "idea".';
      const given: unknown = m.textOnly === true ? [] : (m.pictures ?? []);
      if (!Array.isArray(given) || given.length > MAX_PICTURES) return `At most ${MAX_PICTURES} pictures in one report.`;
      const pictures: string[] = [];
      for (const p of given) {
        const real = await uploaded(host.uploadDir, p);
        if (!real) return "A picture isn't one uploaded to this bridge (it may have expired), or is over 10 MB: upload it again.";
        pictures.push(real);
      }
      const args = ["feedback", "--yes", "--json", `--request=${m.request}`];
      if (m.target === "app") args.push("--app");
      if (m.kind) args.push(`--${m.kind}`);
      if (m.title) args.push(`--title=${m.title}`);
      return { args, pictures };
    }

    async function file(user: string, m: any): Promise<Record<string, unknown>> {
      const failed = (reason: string, message: string) => ({ ok: false, reason, message });
      const entry = entryFor(m.grove);
      if (!entry) return failed("bad-input", "That grove isn't one this bridge serves.");
      const built = await argsFor(m);
      if (typeof built === "string") return failed("bad-input", built);
      const copies: { path: string; remove: () => void }[] = [];
      try {
        for (const p of built.pictures) {
          if (entry.spec.wsl === null) built.args.push(`--screenshot=${p}`);
          else {
            const copy = await (cfg.intoWsl ?? intoWsl)(entry.spec.wsl, await readFile(p));
            copies.push(copy);
            built.args.push(`--screenshot=${copy.path}`);
          }
        }
        const r = await run(entry, [...built.args, "--", m.text], SEND_MS, SEND_LATE);
        if (!r.doc) return failed(r.reason!, r.message!);
        const { version: _v, ...doc } = r.doc;
        if (doc.ok) host.log(`feedback: ${user}: ${doc.duplicate ? "already filed" : "filed"} ${doc.url}`);
        return doc;
      } catch (e: any) {
        return failed("failed", e?.message ?? "The report couldn't be sent.");
      } finally {
        for (const c of copies) c.remove();
      }
    }

    async function send(conn: Conn, m: any) {
      const answer = (body: Record<string, unknown>) => conn.send({ t: "feedback.sent", id: m.id, request: m.request, ...body });
      if (typeof m.request !== "string" || !REQUEST.test(m.request)) return answer({ ok: false, reason: "bad-input", message: "request is 8 to 64 letters, digits, _ or -." });
      const already = running.get(m.request);
      if (already) {
        const doc = await already;
        return answer(doc.ok ? { ...doc, duplicate: true } : doc);
      }
      const job = file(conn.user, m).finally(() => running.delete(m.request));
      running.set(m.request, job);
      answer(await job);
    }

    return {
      name: "feedback",
      messages: {
        "feedback.check": check,
        "feedback.send": send,
      },
    };
  };
}
