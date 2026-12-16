// Watch links: a time-limited, revocable link that lets someone on the tailnet watch one
// worktree's chat, read-only. The link carries a random token; the bridge keeps only its
// SHA-256, so the file the links are kept in can't be turned back into a link. A message a
// viewer sends doesn't reach the agent: it waits, here, for the owner's approval.
import { createHash, randomBytes } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

/** Where a watch link's page is: the token follows in the fragment, which a browser never sends. */
export const WATCH_PATH = "/share/watch";

export const DEFAULT_MINUTES = 60;
export const MIN_MINUTES = 5;
export const MAX_MINUTES = 24 * 60;
export const MAX_LINKS = 50;
export const MAX_MESSAGE = 2000;
/** A viewer's messages waiting at once, per link. */
export const MAX_WAITING = 3;

/** A watch link as the owner's clients see it: never its token. */
export interface WatchLink {
  id: string;
  grove: string;
  repo: string;
  folder: string;
  /** Who made it (a Tailscale login, or "local"). */
  by: string;
  /** Only this login may open it; "" for anyone on the tailnet with the link. */
  viewer: string;
  created: number;
  expires: number;
  /** Viewers watching now. */
  watching: number;
}

interface Stored extends Omit<WatchLink, "watching"> {
  /** The worktree's folder, read from grove's board when the link was made. */
  path: string;
  /** SHA-256 of the token, hex. */
  hash: string;
}

/** A viewer's message, waiting for the owner. */
export interface SharedMessage {
  id: string;
  /** The watch link it came through. */
  link: string;
  grove: string;
  repo: string;
  folder: string;
  /** The viewer's login. */
  from: string;
  text: string;
  at: number;
}

export const hashToken = (token: string) => createHash("sha256").update(token).digest("hex");
const newId = () => randomBytes(6).toString("hex");

export class WatchLinks {
  private links = new Map<string, Stored>();
  private byHash = new Map<string, string>();
  /** Messages waiting for the owner, oldest first. They aren't kept across a restart. */
  messages: SharedMessage[] = [];

  constructor(private file: string, private now: () => number = Date.now) {}

  load() {
    try {
      const saved = JSON.parse(readFileSync(this.file, "utf8"));
      for (const l of Array.isArray(saved) ? saved : [])
        if (l && typeof l.id === "string" && typeof l.hash === "string" && typeof l.path === "string" && Number.isFinite(l.expires)) this.put(l);
    } catch {}
    this.sweep();
  }

  private save() {
    try {
      mkdirSync(dirname(this.file), { recursive: true, mode: 0o700 });
      const tmp = `${this.file}.${process.pid}.tmp`;
      writeFileSync(tmp, JSON.stringify([...this.links.values()]), { mode: 0o600 });
      renameSync(tmp, this.file);
    } catch {}
  }

  private put(l: Stored) {
    this.links.set(l.id, l);
    this.byHash.set(l.hash, l.id);
  }

  /** A new link; its token is returned this once and never kept. */
  create(o: { grove: string; repo: string; folder: string; path: string; by: string; viewer: string; minutes: number }): { link: Stored; token: string } | string {
    this.sweep();
    if (this.links.size >= MAX_LINKS) return `This bridge has ${MAX_LINKS} watch links open: revoke one first.`;
    const token = randomBytes(24).toString("base64url");
    const now = this.now();
    const link: Stored = { id: newId(), grove: o.grove, repo: o.repo, folder: o.folder, path: o.path, by: o.by, viewer: o.viewer, created: now, expires: now + o.minutes * 60_000, hash: hashToken(token) };
    this.put(link);
    this.save();
    return { link, token };
  }

  /** The live link a token opens, or null (unknown, revoked or expired). */
  open(token: unknown): Stored | null {
    if (typeof token !== "string" || !/^[A-Za-z0-9_-]{16,64}$/.test(token)) return null;
    const id = this.byHash.get(hashToken(token));
    const l = id ? this.links.get(id) : undefined;
    return l && l.expires > this.now() ? l : null;
  }

  get(id: string): Stored | undefined {
    return this.links.get(id);
  }

  /** Takes a link away, and the messages that came through it. Returns whether there was one. */
  revoke(id: string): boolean {
    const l = this.links.get(id);
    if (!l) return false;
    this.links.delete(id);
    this.byHash.delete(l.hash);
    this.messages = this.messages.filter((m) => m.link !== id);
    this.save();
    return true;
  }

  /** Drops the links that have expired; returns their ids. */
  sweep(): string[] {
    const gone = [...this.links.values()].filter((l) => l.expires <= this.now()).map((l) => l.id);
    for (const id of gone) this.revoke(id);
    return gone;
  }

  list(watching: (id: string) => number): WatchLink[] {
    return [...this.links.values()].map(({ path: _p, hash: _h, ...l }) => ({ ...l, watching: watching(l.id) }));
  }

  /** A viewer's message, to wait for the owner; or why it can't. */
  addMessage(link: Stored, from: string, text: unknown): SharedMessage | string {
    if (typeof text !== "string" || !text.trim()) return "Write a message first.";
    if (text.length > MAX_MESSAGE) return `A message holds up to ${MAX_MESSAGE} characters.`;
    if (this.messages.filter((m) => m.link === link.id && m.from === from).length >= MAX_WAITING) return `You have ${MAX_WAITING} messages waiting already: wait for the owner to answer them.`;
    const m: SharedMessage = { id: newId(), link: link.id, grove: link.grove, repo: link.repo, folder: link.folder, from, text, at: this.now() };
    this.messages.push(m);
    return m;
  }

  message(id: unknown): SharedMessage | undefined {
    return this.messages.find((m) => m.id === id);
  }

  dropMessage(id: string) {
    this.messages = this.messages.filter((m) => m.id !== id);
  }
}
