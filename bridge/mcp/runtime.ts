// What the tools stand on: the bridge's groves and herdrs, the board kept fresh while an
// agent uses it, and the log of events. The extension (index.ts) builds one from its host;
// stdio.ts builds one of its own.
import type { MergedBoard } from "../groves";
import type { Groves } from "../groves";
import type { Herdrs } from "../herdrs";
import type { PaneView } from "../state";
import { EventLog } from "./events";
import { agentPane, inside } from "../worktree-pane";

export interface Runtime {
  groves: Groves;
  herdrs: Herdrs;
  env: Record<string, string | undefined>;
  events: EventLog;
  /** The board, read now or recently; waits for the first read. */
  board(): Promise<MergedBoard>;
  /** Keeps the board read in the background (the bridge reads grove only while someone wants it) until released. */
  hold(): () => void;
}

/** How long the board stays read after the last use, so an agent's next call finds it warm. */
const LINGER_MS = 60_000;
const FIRST_READ_MS = 25_000;
const COLD_MS = 2_500;

export function makeRuntime(groves: Groves, herdrs: Herdrs, env: Record<string, string | undefined>, events = new EventLog()): Runtime {
  let stop: (() => void) | null = null;
  let holds = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const waiting = new Set<() => void>();
  const start = () => {
    if (stop) return;
    stop = groves.subscribe((u) => {
      for (const e of groves.entries) if (e.latest) events.board(e.spec.id, e.latest);
      for (const w of [...waiting]) w();
      void u;
    });
  };
  const maybeStop = () => {
    if (holds > 0 || !stop) return;
    timer = setTimeout(() => {
      if (holds === 0) {
        stop?.();
        stop = null;
      }
    }, LINGER_MS);
    timer.unref?.();
  };
  const touch = () => {
    if (timer) clearTimeout(timer);
    timer = null;
    start();
    maybeStop();
  };
  return {
    groves,
    herdrs,
    env,
    events,
    hold() {
      holds++;
      touch();
      let released = false;
      return () => {
        if (released) return;
        released = true;
        holds--;
        maybeStop();
      };
    },
    async board() {
      const cold = !stop;
      touch();
      const have = () => groves.latest?.board ?? null;
      // Read again after a while unread: what is kept from the last time may be old. A board
      // that hasn't changed publishes nothing, so the wait is short, and then it is current.
      if (cold && have()) groves.refresh();
      if (have() && !cold) return have()!;
      await new Promise<void>((resolve) => {
        const t = setTimeout(done, have() ? COLD_MS : FIRST_READ_MS);
        function done() {
          clearTimeout(t);
          waiting.delete(done);
          resolve();
        }
        waiting.add(done);
      });
      const b = have();
      if (b) return b;
      throw new Error(groves.latest?.error || "grove's board couldn't be read yet.");
    },
  };
}

export { inside };

/** The agent pane of a worktree: the pane running an agent whose directory is the worktree, or inside it (the shallowest). */
export function paneOf(rt: Runtime, row: { grove: string; path: string }): PaneView | null {
  return agentPane(rt.groves, rt.herdrs, row);
}
