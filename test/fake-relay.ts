// A stand-in for bridge/wsl-relay.py, speaking the same protocol over stdin/stdout, so the
// bridge's tests can put a second fake herdr behind a relay on any OS (Windows can't run
// the Python relay against a fake herdr's named pipe).
//
//   bun test/fake-relay.ts <socketPath> <herdrBin> <home>
import { spawn } from "node:child_process";
import { createConnection, type Socket } from "node:net";
import { socketAddress } from "../bridge/herdr";

const [socketPath, herdrBin, home] = process.argv.slice(2);
const emit = (o: unknown) => process.stdout.write(JSON.stringify(o) + "\n");
const chans = new Map<number, { write?: (l: string) => void; end: () => void }>();

function lines(c: number) {
  let buf = "";
  return (chunk: string) => {
    buf += chunk;
    let nl: number;
    while ((nl = buf.indexOf("\n")) >= 0) {
      emit({ c, data: buf.slice(0, nl) });
      buf = buf.slice(nl + 1);
    }
  };
}

function close(c: number, why: string) {
  if (!chans.delete(c)) return;
  if (why) emit({ c, close: why });
}

function onMessage(m: any) {
  const c = m.c;
  if (m.open) {
    const s: Socket = createConnection({ path: socketAddress(socketPath) });
    s.setEncoding("utf8");
    const queued: string[] = [];
    let open = false;
    s.on("connect", () => {
      open = true;
      for (const l of queued.splice(0)) s.write(l + "\n");
    });
    s.on("data", lines(c));
    s.on("error", (e) => close(c, e.message));
    s.on("close", () => close(c, "closed"));
    chans.set(c, { write: (l) => (open ? s.write(l + "\n") : queued.push(l)), end: () => s.destroy() });
  } else if (m.observe) {
    const o = m.observe;
    const p = spawn(herdrBin, ["terminal", "session", "observe", o.pane, "--cols", String(o.cols), "--rows", String(o.rows)], {
      env: { ...process.env, HERDR_SOCKET_PATH: socketPath },
      stdio: ["ignore", "pipe", "pipe"],
    });
    p.stdout!.setEncoding("utf8");
    p.stdout!.on("data", lines(c));
    p.on("exit", (code) => close(c, code === 0 ? "closed" : `observer exited ${code}`));
    chans.set(c, { end: () => p.kill() });
  } else if (typeof m.data === "string") chans.get(c)?.write?.(m.data);
  else if (m.close) {
    chans.get(c)?.end();
    chans.delete(c);
  }
}

let buf = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk: string) => {
  buf += chunk;
  let nl: number;
  while ((nl = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, nl).trim();
    buf = buf.slice(nl + 1);
    if (line) onMessage(JSON.parse(line));
  }
});
process.stdin.on("end", () => {
  for (const ch of chans.values()) ch.end();
  process.exit(0);
});
emit({ ready: 1, socket: socketPath, home, distro: "" });
