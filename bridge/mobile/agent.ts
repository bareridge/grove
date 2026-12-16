// Agent messages: what an agent or a script tells the user's phone (`grove notify`). They
// come in on a local socket (notify-socket.ts) or from a linked bridge (`notify.forward`),
// and leave as notices of kind `agent`, through the notifier like every other notice.
//
// This file has no I/O: it checks what was sent, makes the notice, and keeps the two
// limits that stop a looping agent from burying the phone (a rate per sender and for the
// bridge as a whole) and the same message sent twice (de-duplication).
import { randomUUID } from "node:crypto";
import { PRIORITIES, WORKTREE_RE, type GroveLabel, type Notice, type Priority } from "./notify";

/** What a sender asks to be shown, once checked. */
export interface AgentMessage {
  title: string;
  body: string;
  priority: Priority;
  /** A web page a tap may open (http or https). */
  link?: string;
  /** The sender's own key: a newer message with the same tag, from the same worktree, replaces an older one on a device. */
  tag?: string;
}

/** Where it came from. */
export interface Sender {
  /** The bridge name of the machine it was sent on. */
  machine: string;
  /** `repo/folder`, or "" when the sender isn't in a worktree. */
  worktree: string;
  /** The agent in that worktree's pane ("" for a script outside one). */
  agent: string;
  /** The herdr pane it was sent from, keyed as `session` keys it (only on the machine it was sent on). */
  pane?: string;
  grove?: GroveLabel | null;
}

const TITLE_MAX = 120;
const BODY_MAX = 1000;
const LINK_MAX = 2000;
export const TAG_RE = /^[A-Za-z0-9._:-]{1,64}$/;

/** A string with its control characters (but newlines in a body) made spaces, trimmed and cut. */
const text = (v: unknown, max: number, lines = false) =>
  typeof v === "string" ? v.replace(lines ? /[\u0000-\u0009\u000b-\u001f\u007f]/g : /[\u0000-\u001f\u007f]/g, " ").trim().slice(0, max) : "";

/** Checks what a sender gave: the message, or what is wrong with it. */
export function cleanMessage(m: any): AgentMessage | string {
  const title = text(m?.title, TITLE_MAX);
  if (!title) return "Give the message a title.";
  const priority = m?.priority === undefined || m?.priority === null || m?.priority === "" ? "default" : m.priority;
  if (!PRIORITIES.includes(priority)) return `priority is one of ${PRIORITIES.join(", ")}.`;
  const out: AgentMessage = { title, body: text(m?.body, BODY_MAX, true), priority };
  if (m?.link !== undefined && m?.link !== null && m?.link !== "") {
    let url: URL | null = null;
    try {
      url = typeof m.link === "string" && m.link.length <= LINK_MAX ? new URL(m.link) : null;
    } catch {}
    if (!url || (url.protocol !== "https:" && url.protocol !== "http:")) return "link is an http or https URL.";
    out.link = url.href;
  }
  if (m?.tag !== undefined && m?.tag !== null && m?.tag !== "") {
    if (typeof m.tag !== "string" || !TAG_RE.test(m.tag)) return "tag is 1-64 letters, digits, '.', '_', ':' or '-'.";
    out.tag = m.tag;
  }
  return out;
}

/** The notice for a message. Its tag is the same on every bridge that tells it, so a device shows it once. */
export function agentNotice(msg: AgentMessage, from: Sender, now = Date.now(), id = `msg:${randomUUID()}`): Notice {
  const n: Notice = {
    id,
    kind: "agent",
    what: "message",
    grove: from.grove?.id ?? "",
    groveName: from.grove?.name ?? "",
    title: msg.title,
    body: msg.body,
    tag: `msg:${from.machine}:${from.worktree || "-"}:${msg.tag ?? id}`,
    at: now,
    priority: msg.priority,
    machine: from.machine,
    worktree: from.worktree,
    agent: from.agent,
  };
  if (from.pane) n.pane = from.pane;
  if (msg.link) n.url = msg.link;
  return n;
}

/** A forwarded notice, as a linked bridge sent it: rebuilt from the fields it may carry, never taken as it is. */
export function forwardedNotice(n: any, now = Date.now()): Notice | string {
  if (!n || typeof n !== "object" || n.kind !== "agent") return "Only agent messages are forwarded.";
  const msg = cleanMessage({ title: n.title, body: n.body, priority: n.priority, link: n.url });
  if (typeof msg === "string") return msg;
  const machine = text(n.machine, 40);
  if (!machine) return "A forwarded message names its machine.";
  const worktree = typeof n.worktree === "string" && WORKTREE_RE.test(n.worktree) ? n.worktree : "";
  const id = typeof n.id === "string" && /^msg:[A-Za-z0-9-]{1,64}$/.test(n.id) ? n.id : undefined;
  if (!id) return "A forwarded message keeps its id.";
  const tag = typeof n.tag === "string" && n.tag.length <= 300 && n.tag.startsWith(`msg:${machine}:`) ? n.tag : undefined;
  // When it was sent, as long as it isn't from the future or long ago: else now.
  const at = typeof n.at === "number" && n.at <= now + 60000 && n.at > now - 3600000 ? n.at : now;
  const out = agentNotice(msg, { machine, worktree, agent: text(n.agent, 40) }, at, id);
  if (tag) out.tag = tag;
  return out;
}

/** A token bucket per key: `burst` at once, then one more each `everyMs`. */
export class RateLimit {
  private buckets = new Map<string, { tokens: number; at: number }>();
  constructor(
    private burst: number,
    private everyMs: number,
  ) {}

  /** 0 when one may go now (and takes it), else how long (ms) until one may. */
  take(key: string, now = Date.now()): number {
    const b = this.buckets.get(key) ?? { tokens: this.burst, at: now };
    b.tokens = Math.min(this.burst, b.tokens + (now - b.at) / this.everyMs);
    b.at = now;
    this.buckets.set(key, b);
    if (this.buckets.size > 1000) for (const [k, v] of this.buckets) if (v.tokens >= this.burst) this.buckets.delete(k);
    if (b.tokens >= 1) {
      b.tokens -= 1;
      return 0;
    }
    return Math.ceil((1 - b.tokens) * this.everyMs);
  }
}

export interface Limits {
  /** Per sender (machine and worktree): this many at once, then one each `senderEveryMs`. */
  senderBurst?: number;
  senderEveryMs?: number;
  /** For the bridge as a whole. */
  allBurst?: number;
  allEveryMs?: number;
  /** The same message from the same sender within this long is told once. */
  dedupMs?: number;
}

export type Accepted = { notice: Notice } | { duplicate: Notice } | { error: string; retryAfter?: number };

/** Lets a message through, or says why not: a duplicate of one just told, or over a rate. */
export class AgentGate {
  private sender: RateLimit;
  private all: RateLimit;
  private dedupMs: number;
  /** Recently told: what a message says (its sender included) to its notice. */
  private told = new Map<string, Notice>();
  /** Ids already told: a forwarded message that comes again (or comes back) isn't told twice. */
  private ids = new Map<string, number>();

  constructor(l: Limits = {}) {
    this.sender = new RateLimit(l.senderBurst ?? 5, l.senderEveryMs ?? 30000);
    this.all = new RateLimit(l.allBurst ?? 20, l.allEveryMs ?? 6000);
    this.dedupMs = l.dedupMs ?? 10 * 60000;
  }

  private sweep(now: number) {
    for (const [k, n] of this.told) if (now - n.at > this.dedupMs) this.told.delete(k);
    for (const [k, at] of this.ids) if (now - at > 2 * 3600000) this.ids.delete(k);
  }

  /** Lets `notice` through (it is now told), or not. */
  pass(notice: Notice, now = Date.now()): Accepted {
    this.sweep(now);
    if (this.ids.has(notice.id)) return { duplicate: notice };
    // A message's tag ends in its own id when the sender gave none: that part doesn't make it different.
    const tag = notice.tag.endsWith(`:${notice.id}`) ? "" : notice.tag;
    const key = JSON.stringify([notice.machine, notice.worktree, notice.title, notice.body, notice.url ?? "", tag, notice.priority]);
    const same = this.told.get(key);
    if (same) return { duplicate: same };
    const who = `${notice.machine}/${notice.worktree || "-"}`;
    const wait = this.sender.take(who, now) || this.all.take("", now);
    if (wait) return { error: `Too many messages: try again in ${Math.ceil(wait / 1000)} s.`, retryAfter: Math.ceil(wait / 1000) };
    this.told.set(key, notice);
    this.ids.set(notice.id, now);
    return { notice };
  }
}
