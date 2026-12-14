// Keeps one pane's chat: tails its transcript through an adapter and hands
// the phone the whole recent history once, then only what's new or changed.
import { tailJsonl } from "./tail";
import type { ChatAdapter, ChatItem, ChatMeta, ChatOp, LocatedTranscript, UsageSample } from "./types";

/** Items the phone gets when a chat opens. Older ones stay in the terminal's scrollback. */
export const MAX_ITEMS = 400;

export interface ChatUpdate {
  reset: boolean;
  items: ChatItem[];
  /** Ids of items that are gone (a queued message that was delivered). */
  removed?: string[];
  /** Model and token counts, when they changed. */
  meta?: ChatMeta;
}

export class ChatFeed {
  private items = new Map<string, ChatItem>();
  private order: string[] = [];
  private stopTail: (() => void) | null = null;
  private parse: (line: any) => ChatOp[];
  private removed = new Set<string>();
  private samples = new Map<string, UsageSample>();
  private lastSample: UsageSample | null = null;
  private metaDirty = false;

  readonly path: string;
  private loc: LocatedTranscript;

  constructor(
    private adapter: ChatAdapter,
    where: string | LocatedTranscript,
  ) {
    this.loc = typeof where === "string" ? { path: where, guessed: false } : where;
    this.path = this.loc.path;
    this.parse = adapter.parser();
  }

  start(onUpdate: (u: ChatUpdate) => void, onError?: (e: Error) => void) {
    const onLines = (lines: any[], initial: boolean) => {
      const changed = this.apply(lines);
      const removed = [...this.removed];
      this.removed.clear();
      const meta = this.metaDirty ? this.meta() : undefined;
      this.metaDirty = false;
      if (initial) onUpdate({ reset: true, items: this.recent(), meta: this.meta() });
      else if (changed.length || removed.length || meta) onUpdate({ reset: false, items: changed, removed, meta });
    };
    this.stopTail = this.adapter.follow ? this.adapter.follow(this.loc, onLines, onError) : tailJsonl({ path: this.path, onError, onLines });
  }

  stop() {
    this.stopTail?.();
    this.stopTail = null;
  }

  meta(): ChatMeta {
    const totals = { input: 0, output: 0, cacheRead: 0, cacheCreate: 0, responses: 0 };
    for (const u of this.samples.values()) {
      totals.input += u.input;
      totals.output += u.output;
      totals.cacheRead += u.cacheRead;
      totals.cacheCreate += u.cacheCreate;
      totals.responses++;
    }
    const l = this.lastSample;
    return { model: l?.model, context: l ? l.input + l.cacheRead + l.cacheCreate + l.output : 0, totals };
  }

  recent(): ChatItem[] {
    return this.order.slice(-MAX_ITEMS).map((id) => this.items.get(id)!);
  }

  /** Applies transcript lines and returns the items that are new or changed. */
  apply(lines: any[]): ChatItem[] {
    const touched = new Set<string>();
    for (const line of lines) {
      let ops;
      try {
        ops = this.parse(line);
      } catch {
        continue;
      }
      for (const op of ops) {
        if (op.op === "add") {
          const prev = this.items.get(op.item.id);
          if (!prev) this.order.push(op.item.id);
          // Keep a result that arrived before a re-sent tool line.
          this.items.set(op.item.id, prev?.result && !op.item.result ? { ...op.item, result: prev.result } : op.item);
          touched.add(op.item.id);
        } else if (op.op === "usage") {
          this.samples.set(op.sample.id, op.sample);
          this.lastSample = op.sample;
          this.metaDirty = true;
        } else if (op.op === "drop") {
          const id = this.order.find((i) => {
            const it = this.items.get(i);
            return it?.queued && (!op.text || it.text === op.text);
          }) ?? this.order.find((i) => this.items.get(i)?.queued);
          if (id) {
            this.order.splice(this.order.indexOf(id), 1);
            this.items.delete(id);
            touched.delete(id);
            this.removed.add(id);
          }
        } else {
          const tool = this.items.get(op.ref);
          if (!tool) continue;
          this.items.set(op.ref, { ...tool, result: op.result });
          touched.add(op.ref);
        }
      }
    }
    // Bound memory on very long sessions.
    if (this.order.length > MAX_ITEMS * 3) {
      const drop = this.order.splice(0, this.order.length - MAX_ITEMS * 2);
      for (const id of drop) this.items.delete(id);
    }
    return [...touched].filter((id) => this.items.has(id)).map((id) => this.items.get(id)!);
  }
}
