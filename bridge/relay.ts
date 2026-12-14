// A herdr the bridge can't open a socket to: WSL's, from a bridge on Windows. One
// long-lived relay process inside WSL (wsl-relay.py, started through wsl.exe) carries
// any number of channels over its stdin and stdout, each a connection to that herdr's
// socket or a `herdr terminal session observe` stream. Starting wsl.exe costs a quarter
// to a full second, so it's started once, not per request: a keystroke then costs a
// line written to a pipe, as it does on the bridge's own herdr.
import { spawn, type ChildProcess } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Dial, HerdrLink, LinkHandler } from "./herdr";

/** What the relay says about where it runs, once it starts. */
export interface RelayInfo {
  socket: string;
  /** Its home folder, as the herdr side sees it ("/home/me"). */
  home: string;
  /** WSL's distro name, "" when not in WSL. */
  distro: string;
}

/** A relay that keeps failing (no python3, WSL broken) is started again at most this often. */
const RETRY_MS = 5000;

/**
 * The command that runs wsl-relay.py in WSL: one argument, base64, so no quoting on the
 * way through wsl.exe and bash can change it. A login shell, like the grove command, so
 * herdr's install folder (~/.local/bin) is on PATH.
 */
export function wslRelayCommand(distro?: string, session = ""): string[] {
  // A Windows checkout has CRLF line ends; the relay runs on Linux.
  const code = Buffer.from(readFileSync(join(import.meta.dir, "wsl-relay.py"), "utf8").replace(/\r\n/g, "\n")).toString("base64");
  const boot = `import base64;exec(compile(base64.b64decode('${code}'),'wsl-relay.py','exec'))`;
  return ["wsl.exe", ...(distro ? ["-d", distro] : []), "--cd", "~", "-e", "bash", "-lc", 'exec python3 -u -c "$0" "$@"', boot, session];
}

export class Relay {
  private child: ChildProcess | null = null;
  private chans = new Map<number, LinkHandler>();
  private next = 1;
  private startedAt = 0;
  private stopped = false;
  /** Set once the relay has said where it runs. */
  info: RelayInfo | null = null;
  /** Why the relay isn't running, if it isn't. */
  error = "";

  constructor(
    private command: string[],
    private onInfo: (info: RelayInfo) => void = () => {},
  ) {}

  private ensure(): ChildProcess | null {
    if (this.child) return this.child;
    if (this.stopped || Date.now() - this.startedAt < RETRY_MS) return null;
    this.startedAt = Date.now();
    let child: ChildProcess;
    try {
      // stdin stays open: it's the relay's input, and wsl.exe only exits once it closes.
      child = spawn(this.command[0], this.command.slice(1), { stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    } catch (e: any) {
      this.error = e?.message ?? String(e);
      return null;
    }
    this.child = child;
    let out = "";
    let err = "";
    child.stdout!.setEncoding("utf8");
    child.stdout!.on("data", (chunk: string) => {
      out += chunk;
      let nl: number;
      while ((nl = out.indexOf("\n")) >= 0) {
        const line = out.slice(0, nl);
        out = out.slice(nl + 1);
        let m: any;
        try {
          m = JSON.parse(line);
        } catch {
          continue;
        }
        if (m.ready) {
          this.error = "";
          this.info = { socket: String(m.socket ?? ""), home: String(m.home ?? ""), distro: String(m.distro ?? "") };
          this.onInfo(this.info);
          continue;
        }
        const h = this.chans.get(m.c);
        if (!h) continue;
        if (typeof m.data === "string") h.line(m.data);
        else if (m.close !== undefined) {
          this.chans.delete(m.c);
          h.close(String(m.close));
        }
      }
    });
    child.stderr!.setEncoding("utf8");
    child.stderr!.on("data", (c: string) => {
      err = (err + c).slice(-2000);
    });
    child.stdin!.on("error", () => {});
    const gone = (why: string) => {
      if (this.child !== child) return;
      this.child = null;
      // wsl.exe's own messages come as UTF-16; drop the NULs so the reason stays readable.
      const said = err.replace(/\0/g, "").trim().split("\n").filter(Boolean).pop();
      this.error = said || why;
      const chans = [...this.chans.values()];
      this.chans.clear();
      for (const h of chans) h.close(this.error);
    };
    child.once("error", (e) => gone(e.message));
    child.once("exit", (code) => gone(`the herdr relay exited (${code})`));
    return child;
  }

  private send(child: ChildProcess, msg: unknown) {
    child.stdin!.write(JSON.stringify(msg) + "\n");
  }

  private open(h: LinkHandler, first: Record<string, unknown>): HerdrLink {
    const child = this.ensure();
    if (!child) {
      queueMicrotask(() => h.close(this.error || "the herdr relay isn't running"));
      return { write() {}, close() {} };
    }
    const c = this.next++;
    this.chans.set(c, h);
    this.send(child, { c, ...first });
    return {
      write: (line) => {
        if (this.chans.has(c) && this.child === child) this.send(child, { c, data: line });
      },
      close: () => {
        if (this.chans.delete(c) && this.child === child) this.send(child, { c, close: 1 });
      },
    };
  }

  /** A connection to the relayed herdr's socket. */
  dial: Dial = (h) => this.open(h, { open: "socket" });

  /** `herdr terminal session observe` on the relayed herdr, one JSON line each. */
  observe(pane: string, cols: number, rows: number, h: LinkHandler): HerdrLink {
    return this.open(h, { observe: { pane, cols, rows } });
  }

  /** Ends the relay: closing its stdin ends every channel and the relay itself. */
  stop() {
    this.stopped = true;
    const child = this.child;
    if (!child) return;
    child.stdin!.end();
    setTimeout(() => child.kill(), 2000).unref?.();
  }
}
