// `send` with a `once` key types at most once per key (docs/bridge-protocol.md, "send").
//
// A phone that sends a queued prompt and loses the connection before the `ok` arrives can't
// tell whether the bridge typed it. It sends again with the same key after reconnecting, and
// the bridge, which remembers keys it has typed, answers `ok` with `duplicate: true` instead
// of typing the prompt a second time. Keys live in memory: a bridge restart forgets them, a
// window of a moment that's accepted (see docs/how-we-work.md, "Offline chats").

export const ONCE_TTL_MS = 24 * 60 * 60 * 1000;
export const ONCE_MAX = 2000;
export const ONCE_KEY_MAX = 128;

export class OnceKeys {
  private seen = new Map<string, number>();
  constructor(private now: () => number = Date.now, private ttl = ONCE_TTL_MS, private max = ONCE_MAX) {}

  /** A key a client may use: a non-empty string of at most [ONCE_KEY_MAX] characters. */
  static valid(k: unknown): k is string {
    return typeof k === "string" && k.length > 0 && k.length <= ONCE_KEY_MAX;
  }

  /**
   * Claims [key] for typing: true the first time, false when it was claimed before (and not
   * released). Claimed before typing, so a resend arriving while the first is still being
   * typed is a duplicate too.
   */
  claim(key: string): boolean {
    this.prune();
    if (this.seen.has(key)) return false;
    this.seen.set(key, this.now());
    while (this.seen.size > this.max) this.seen.delete(this.seen.keys().next().value!);
    return true;
  }

  /** Typing failed: the key may be tried again. */
  release(key: string) {
    this.seen.delete(key);
  }

  private prune() {
    const cut = this.now() - this.ttl;
    for (const [k, at] of this.seen) {
      if (at >= cut) break; // insertion order is time order
      this.seen.delete(k);
    }
  }
}
