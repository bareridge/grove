// Measures how long a keystroke takes to show up in `herdr terminal session
// observe`, which is what the phone's terminal view waits on.
//
//   bun scripts/latency.ts <pane_id>
//   bun scripts/latency.ts --wsl[=<distro>] <pane_id>   a pane of the herdr inside WSL,
//                                                        through the bridge's relay
//
// Use a scratch pane sitting at a shell prompt: it types a space and then a
// backspace into it, 8 times. Gaps between frames on an idle pane are not lag,
// since herdr only sends a frame when the screen changes.
import { HerdrClient, resolveSocketPath } from "../bridge/herdr";
import { Relay, wslRelayCommand } from "../bridge/relay";
import { observe } from "../bridge/stream";

const wsl = process.argv.find((a) => a.startsWith("--wsl"));
const pane = process.argv.slice(2).find((a) => !a.startsWith("--"));
if (!pane) {
  console.error("usage: bun scripts/latency.ts [--wsl[=<distro>]] <pane_id>   (a scratch shell pane)");
  process.exit(2);
}
const socketPath = resolveSocketPath(process.env);
const relay = wsl ? new Relay(wslRelayCommand(wsl.split("=")[1] || undefined)) : undefined;
const client = new HerdrClient(relay ? relay.dial : socketPath);
const ROUNDS = 8;
const TIMEOUT_MS = 10_000;

let waiter: ((t: number) => void) | null = null;
let first: () => void;
const ready = new Promise<void>((r) => (first = r));
let frames = 0;
const stop = observe({
  herdrBin: process.env.HERDR_BIN || "herdr",
  socketPath,
  relay,
  paneId: pane,
  cols: 100,
  rows: 30,
  onFrame: () => {
    frames++;
    if (frames === 1) first();
    waiter?.(performance.now());
    waiter = null;
  },
  onClose: (reason) => {
    console.error(`observer closed: ${reason}`);
    process.exit(1);
  },
});

const nextFrame = () =>
  new Promise<number>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("no frame within 10 s")), TIMEOUT_MS);
    waiter = (t) => {
      clearTimeout(timer);
      resolve(t);
    };
  });

async function time(send: () => Promise<unknown>) {
  const frame = nextFrame();
  const t0 = performance.now();
  await send();
  const acked = performance.now();
  const shown = await frame;
  return { api: acked - t0, frame: shown - t0 };
}

await ready;
await Bun.sleep(500);
const samples: { api: number; frame: number }[] = [];
try {
  for (let i = 0; i < ROUNDS; i++) {
    samples.push(await time(() => client.sendText(pane, " ")));
    await Bun.sleep(300);
    samples.push(await time(() => client.sendKeys(pane, ["backspace"])));
    await Bun.sleep(300);
  }
} catch (e) {
  console.error(String(e));
} finally {
  stop();
  relay?.stop();
}
if (!samples.length) process.exit(1);
const ms = (xs: number[]) => {
  const s = [...xs].sort((a, b) => a - b);
  const q = (p: number) => s[Math.min(s.length - 1, Math.floor(p * s.length))].toFixed(0);
  return `median ${q(0.5)} ms, p90 ${q(0.9)} ms, max ${s[s.length - 1].toFixed(0)} ms`;
};
console.log(`${samples.length} keystrokes on ${pane}`);
console.log(`  api reply:      ${ms(samples.map((s) => s.api))}`);
console.log(`  frame on screen: ${ms(samples.map((s) => s.frame))}`);
process.exit(0);
