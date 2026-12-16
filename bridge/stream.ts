// Live terminal view of one pane through `herdr terminal session observe`.
// Observe mode is read-only: it never resizes the pane or takes input, so
// watching from the phone leaves the desktop layout alone.
import { spawn, type ChildProcess } from "node:child_process";
import type { Relay } from "./relay";

export interface Frame {
  type: "terminal.frame";
  seq: number;
  encoding: "ansi";
  width: number;
  height: number;
  full: boolean;
  bytes: string; // base64
}

export interface ObserveOptions {
  herdrBin: string;
  socketPath: string;
  /** Observe through this relay (a herdr inside WSL) instead of running herdrBin here. */
  relay?: Relay;
  paneId: string;
  cols: number;
  rows: number;
  onFrame: (f: Frame) => void;
  onClose: (reason: string) => void;
}

const PANE_ID = /^[A-Za-z0-9_:.-]{1,64}$/;

export function clampDim(n: unknown, fallback: number, max: number) {
  const v = Math.floor(Number(n));
  return Number.isFinite(v) && v >= 2 ? Math.min(v, max) : fallback;
}

/** Reads observe's JSON lines: frames go to onFrame, terminal.closed ends it. */
function frameReader(o: ObserveOptions, finish: (reason: string) => void) {
  return (line: string) => {
    if (!line.trim()) return;
    try {
      const msg = JSON.parse(line);
      if (msg.type === "terminal.frame") o.onFrame(msg);
      else if (msg.type === "terminal.closed") finish(msg.reason ?? "closed");
    } catch {
      /* ignore partial or foreign lines */
    }
  };
}

export function observe(o: ObserveOptions): () => void {
  if (!PANE_ID.test(o.paneId)) {
    o.onClose("invalid pane id");
    return () => {};
  }
  let done = false;
  const finish = (reason: string) => {
    if (done) return;
    done = true;
    o.onClose(reason);
  };
  const read = frameReader(o, finish);
  if (o.relay) {
    const link = o.relay.observe(o.paneId, o.cols, o.rows, { line: read, close: finish });
    return () => {
      done = true;
      link.close();
    };
  }
  const child: ChildProcess = spawn(
    o.herdrBin,
    ["terminal", "session", "observe", o.paneId, "--cols", String(o.cols), "--rows", String(o.rows)],
    { env: { ...process.env, HERDR_SOCKET_PATH: o.socketPath }, stdio: ["ignore", "pipe", "pipe"] },
  );
  let buf = "";
  let err = "";
  child.stdout!.setEncoding("utf8");
  child.stdout!.on("data", (chunk: string) => {
    buf += chunk;
    let nl: number;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl);
      buf = buf.slice(nl + 1);
      read(line);
    }
  });
  child.stderr!.setEncoding("utf8");
  child.stderr!.on("data", (c: string) => {
    if (err.length < 2000) err += c;
  });
  child.once("error", (e) => finish(e.message));
  child.once("exit", (code) => finish(code === 0 ? "closed" : err.trim() || `observer exited ${code}`));
  return () => {
    done = true;
    child.kill("SIGTERM");
  };
}
