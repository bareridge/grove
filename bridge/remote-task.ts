// A task run for a linked machine: `task.run` runs `grove remote-task` (a checkout of the
// pushed commit here, the repo's task in it) and relays what it prints as `task.out`,
// `task.file` and `task.end`. grove decides; this only checks the fields, streams, and kills
// the run when the connection goes.
import { spawn } from "node:child_process";

/** Marks a line grove's remote-task prints as a result, not the task's own output. */
export const RESULT_MARK = "\x1e";

/** Starts grove with these arguments; its stdout comes to on.chunk, then done says how it ended. */
export type StreamGrove = (args: string[], on: { chunk: (data: string) => void }) => { done: Promise<{ code: number | null; stderr: string }>; kill: () => void };

export function spawnGrove(command: string | string[]): StreamGrove {
  const [bin, ...pre] = typeof command === "string" ? [command] : command;
  return (args, on) => {
    const child = spawn(bin, [...pre, ...args], { stdio: ["ignore", "pipe", "pipe"] });
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (d: string) => on.chunk(d));
    child.stderr.setEncoding("utf8").on("data", (d: string) => (stderr = (stderr + d).slice(-1500)));
    const done = new Promise<{ code: number | null; stderr: string }>((resolve) => {
      child.on("error", (e) => resolve({ code: null, stderr: String(e.message) }));
      child.on("close", (code) => resolve({ code, stderr }));
    });
    return { done, kill: () => void child.kill("SIGTERM") };
  };
}

const REPO = /^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$/;
const TASK = /^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$/;
const BRANCH = /^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._\/-]{0,120}$/;
const COMMIT = /^[0-9a-f]{40}$/;
/** A path inside the checkout: relative, no `..`, no drive or backslash. */
export const SAFE_PATH = /^(?!\/)(?!.*(^|\/)\.\.(\/|$))[^\\:\0]{1,200}$/;
export const MAX_ARGS = 32;
export const MAX_OUTPUTS = 32;
export const MAX_RUNNING = 2;

export type TaskPlan = { args: string[] } | string;

/** The `grove remote-task` arguments for a task.run, or why it is refused. */
export function planTask(m: any): TaskPlan {
  const s = (v: unknown) => (typeof v === "string" ? v : "");
  if (!REPO.test(s(m.repo))) return "Unknown repo.";
  if (!COMMIT.test(s(m.commit))) return "A commit is its full 40-character hash.";
  if (!TASK.test(s(m.name))) return "That isn't a task name.";
  const args = m.args === undefined ? [] : m.args;
  if (!Array.isArray(args) || args.length > MAX_ARGS || args.some((x: unknown) => typeof x !== "string" || x.length > 500 || x.includes("\0"))) return `A task takes up to ${MAX_ARGS} arguments, each text of up to 500 characters.`;
  const outputs = m.outputs === undefined ? [] : m.outputs;
  if (!Array.isArray(outputs) || outputs.length > MAX_OUTPUTS || outputs.some((x: unknown) => typeof x !== "string" || !SAFE_PATH.test(x))) return `Outputs are up to ${MAX_OUTPUTS} paths inside the checkout (relative, no "..").`;
  if (m.branch !== undefined && !BRANCH.test(s(m.branch))) return "That isn't a branch name.";
  return {
    args: ["remote-task", ...outputs.map((o: string) => `--output=${o}`), ...(m.branch ? [`--branch=${m.branch}`] : []), s(m.repo), s(m.commit), s(m.name), "--", ...args],
  };
}

/**
 * Runs grove with the plan's arguments, relaying its result lines as `task.out`, `task.file`
 * and one `task.end`. Returns what stops it (the connection went: no `task.end` then).
 */
export function streamTask(id: unknown, stream: StreamGrove, args: string[], emit: (msg: object) => void): () => void {
  let buf = "";
  let end: { code?: number; missing?: string[] } | null = null;
  const text = (t: string) => t && emit({ t: "task.out", id, text: t });
  const line = (l: string) => {
    if (!l.startsWith(RESULT_MARK)) return text(l + "\n");
    const m = /^(\S+) (.*)$/.exec(l.slice(1));
    let doc: any;
    try {
      doc = JSON.parse(m?.[2] ?? "");
    } catch {
      return;
    }
    if (m?.[1] === "grove-file" && typeof doc?.path === "string") emit({ t: "task.file", id, path: doc.path, offset: doc.offset ?? 0, size: doc.size ?? 0, data: String(doc.data ?? ""), last: doc.last === true });
    else if (m?.[1] === "grove-end") end = { code: typeof doc?.code === "number" ? doc.code : 1, missing: Array.isArray(doc?.missing) ? doc.missing.filter((x: unknown) => typeof x === "string") : [] };
  };
  const run = stream(args, {
    chunk: (d) => {
      buf += d;
      let i: number;
      while ((i = buf.indexOf("\n")) >= 0) {
        line(buf.slice(0, i).replace(/\r$/, ""));
        buf = buf.slice(i + 1);
      }
      // A progress line with no newline yet is shown at once; a result line waits for its end.
      if (buf && !buf.startsWith(RESULT_MARK)) {
        text(buf);
        buf = "";
      }
    },
  });
  let stopped = false;
  void run.done.then(({ code, stderr }) => {
    if (buf) line(buf);
    if (stopped) return;
    const e = end as { code?: number; missing?: string[] } | null;
    if (e) emit({ t: "task.end", id, ok: e.code === 0 && !e.missing?.length, code: e.code, ...(e.missing?.length ? { missing: e.missing, message: `The task did not make: ${e.missing.join(", ")}` } : {}) });
    else emit({ t: "task.end", id, ok: false, code: code ?? undefined, message: stderr.trim().split("\n").pop() || "grove ended without a result: is grove there new enough for remote-task?" });
  });
  return () => {
    stopped = true;
    run.kill();
  };
}

/**
 * Starts a run for a connection and keeps its stop function only while it runs: the entry goes
 * when its `task.end` is sent, including a refusal sent before start returns.
 */
export function trackTask(tasks: Set<() => void>, start: (emit: (msg: object) => void) => () => void, emit: (msg: object) => void): void {
  let stop: (() => void) | null = null;
  let ended = false;
  const stopIt = start((msg) => {
    if ((msg as { t?: string }).t === "task.end") {
      ended = true;
      if (stop) tasks.delete(stop);
    }
    emit(msg);
  });
  stop = stopIt;
  if (!ended) tasks.add(stopIt);
}
