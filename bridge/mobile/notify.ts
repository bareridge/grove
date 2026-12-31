// Notifications: the moments that need you, told to your phone with the app closed.
//
// Three parts, kept apart so each can move on its own:
// - ChangeDetector: what changed and needs you, from what grove and herdr already say
//   (grove's board JSON, herdr's pane states). It re-derives no workflow rule: it
//   compares one read of a field with the last read of the same field. It is small and
//   has no I/O, so it can move into grove itself one day (grove tui has its own version
//   for my PRs), and the bridge would then pass grove's changes on as they are.
// - Delivery: how a notice reaches a device. Web Push (webpush.ts) is the one there is
//   today; a native app's own channel would be another, behind the same interface.
// - Notifier: runs the reads only while someone has subscribed, batches what the
//   detector finds, sends each subscription what it asked for, and tells every open
//   client that asked (the `notices` event) about each batch.
import { mkdirSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { BoardUpdate } from "../grove";
import type { Groves, GroveSpec } from "../groves";
import { HELPER_TAB, type SessionView } from "../state";

// ---- notices ---------------------------------------------------------------------

/** The kinds a device can switch on or off. `agent`: a message an agent or script sent (`grove notify`, agent.ts). */
export const KINDS = ["waiting", "finished", "pr", "review", "agent"] as const;
export type NoticeKind = (typeof KINDS)[number];

/** An agent message's priority, as the sender gave it: a device maps it to how loudly it shows. */
export const PRIORITIES = ["low", "default", "high", "urgent"] as const;
export type Priority = (typeof PRIORITIES)[number];

/** One change that needs you. This is the `notices` event's item: see the README. */
export interface Notice {
  /** Unique to this notice. */
  id: string;
  kind: NoticeKind;
  /** What happened: waiting, finished, approved, changes requested, checks failing, merged, review requested. */
  what: string;
  /** The grove it came from ("" for a pane of the bridge's herdr no grove claims), and that grove's name. */
  grove: string;
  groveName: string;
  /** Short, without the grove: "PR approved: acme-web #88". */
  title: string;
  body: string;
  /** Notices with the same tag are about the same thing: a newer one replaces an older one on a device. */
  tag: string;
  /** What a tap opens: a pane (keyed as the session view keys it), or a web page (a PR). Neither: the app. */
  pane?: string;
  url?: string;
  /** When it was seen (ms). */
  at: number;
  /** Agent messages (kind `agent`) only: how urgent the sender says it is. */
  priority?: Priority;
  /** Agent messages only: the machine (bridge name) it was sent on, the sender's worktree (`repo/folder`) and agent. */
  machine?: string;
  worktree?: string;
  agent?: string;
}

const agentChange = (prev: string | undefined, next: string): "waiting" | "finished" | "" => {
  if (prev === undefined || prev === next) return "";
  if (next === "blocked") return "waiting";
  if (prev === "working" && (next === "done" || next === "idle")) return "finished";
  return "";
};

/** grove's words for a PR of mine ("approved", "changes requested", ...) as one state, plus a ! when checks fail. */
const mineState = (review: string, failing: boolean) => (/changes requested/i.test(review) ? "changes" : /approved/i.test(review) ? "approved" : "") + (failing ? "!" : "");

const short = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
const repoName = (repo: string) => repo.split("/").pop() || repo;

// ---- change detection --------------------------------------------------------------

/** What the detector remembers of each grove. A part that is undefined hasn't been read yet. */
export interface GroveMemory {
  /** Row id to its agent's state (only groves whose herdr the bridge doesn't show). */
  agents?: Record<string, string>;
  /** URLs of the PRs asking for my review. */
  reviews?: string[];
  /** URL of each of my open PRs to its state (mineState). */
  mine?: Record<string, string>;
  /** Row id to its PR's URL and state (OPEN, MERGED, CLOSED). */
  prs?: Record<string, [string, string]>;
}

export interface Memory {
  v: 1;
  /** When it was last changed (ms). */
  at: number;
  groves: Record<string, GroveMemory>;
  /** Pane key to its agent's state, for every herdr the bridge shows (its own, and a grove's own: "wsl/w1:p1"). */
  herdr?: Record<string, string>;
  /** A PR's change seen by two groves (one GitHub account in both) is told once: id to when it was told. */
  recent: Record<string, number>;
}

export const emptyMemory = (): Memory => ({ v: 1, at: 0, groves: {}, recent: {} });

/** How long a PR's change, once told, isn't told again by another grove's read. */
const RECENT_MS = 30 * 60000;

export interface GroveLabel {
  id: string;
  name: string;
}

/**
 * Compares each read with the last read of the same thing. The rules:
 * - The first read of anything announces nothing; it is only remembered.
 * - One notice per change: a change is told when it's seen, and remembered.
 * - A read that failed, or didn't get a part (no review requests read, a local read
 *   with no PRs), changes nothing in memory for that part, so nothing is told twice
 *   when it comes back.
 * - Agents: a state going to blocked is "waiting"; working going to done or idle is
 *   "finished". PRs of mine: rising to approved, changes requested or failing checks,
 *   and a worktree's PR going to MERGED. Review requests: a URL that wasn't there.
 */
export class ChangeDetector {
  constructor(public memory: Memory = emptyMemory()) {}

  /** Forget everything: the next read of each thing is a first read again. */
  reset() {
    this.memory = emptyMemory();
  }

  /** Notes the time, and lets go of told changes older than RECENT_MS. Called before each read is compared. */
  private stamp(now: number) {
    this.memory.at = now;
    for (const [k, t] of Object.entries(this.memory.recent)) if (now - t > RECENT_MS) delete this.memory.recent[k];
  }

  /** A grove's board update. `herdr`: the bridge shows its herdr's panes, so its agents are told from there instead. */
  grove(g: GroveLabel & { herdr: boolean }, u: BoardUpdate, now = Date.now()): Notice[] {
    if (!("board" in u)) return []; // a grove that can't be read changes nothing
    this.stamp(now);
    const b = u.board;
    const mem = (this.memory.groves[g.id] ??= {});
    const out: Notice[] = [];
    const base = { grove: g.id, groveName: g.name, at: now };

    if (!g.herdr) {
      const next: Record<string, string> = {};
      for (const r of b.rows) {
        if (!r.agentTop) continue;
        next[r.id] = r.agentTop;
        const what = mem.agents && agentChange(mem.agents[r.id], r.agentTop);
        if (!what) continue;
        const tag = `agent:${g.id}:${r.id}`;
        out.push({ ...base, id: `${tag}:${what}:${now}`, kind: what, what, tag, title: `${what === "waiting" ? "Waiting on you" : "Finished"}: ${r.folder} (${r.repo})`, body: r.summary || r.agent });
      }
      mem.agents = next;
    }

    if (b.remote) {
      const told = (n: Notice) => {
        if (this.memory.recent[n.id]) return;
        this.memory.recent[n.id] = now;
        out.push(n);
      };
      if (b.reviewsRead) {
        const urls = b.reviews.map((p) => p.url).filter(Boolean);
        if (mem.reviews) {
          const had = new Set(mem.reviews);
          for (const p of b.reviews)
            if (p.url && !had.has(p.url))
              told({ ...base, id: `review:${p.url}`, kind: "review", what: "review requested", tag: `pr:${p.url}`, title: `Review requested: ${repoName(p.repo)} #${p.number}`, body: p.title + (p.author ? ` (${p.author})` : ""), url: p.url });
        }
        mem.reviews = urls;
      }
      if (b.mineRead) {
        const next: Record<string, string> = {};
        for (const p of b.mine) {
          if (!p.url) continue;
          const state = mineState(p.review, p.failing);
          next[p.url] = state;
          const was = mem.mine?.[p.url];
          if (was === undefined) continue;
          const rose = (s: string) => state.includes(s) && !was.includes(s);
          const what = rose("changes") ? "changes requested" : rose("!") ? "checks failing" : rose("approved") ? "approved" : "";
          if (!what) continue;
          const title = { "changes requested": "Changes requested", "checks failing": "Checks failing", approved: "PR approved" }[what];
          told({ ...base, id: `pr:${p.url}:${what}`, kind: "pr", what, tag: `pr:${p.url}`, title: `${title}: ${repoName(p.repo)} #${p.number}`, body: p.title, url: p.url });
        }
        mem.mine = next;
      }
      const prs: Record<string, [string, string]> = {};
      for (const r of b.rows) {
        if (r.kind === "review") continue; // someone else's PR, checked out to review
        const was = mem.prs?.[r.id];
        if (!r.pr?.url) {
          if (was) prs[r.id] = was; // not read this time (grove's pr_errors): keep what we knew
          continue;
        }
        prs[r.id] = [r.pr.url, r.pr.state];
        if (mem.prs && was && was[1] !== "MERGED" && r.pr.state === "MERGED")
          told({ ...base, id: `pr:${r.pr.url}:merged`, kind: "pr", what: "merged", tag: `pr:${r.pr.url}`, title: `PR merged: ${r.repo} #${r.pr.number}`, body: r.pr.title || r.summary, url: r.pr.url });
      }
      mem.prs = prs;
    }
    return out;
  }

  /**
   * Every herdr the bridge shows (the session view): each agent pane's state. A pane's
   * herdr is "" for the bridge's own, else the grove whose own herdr it is, and its key
   * starts with that grove ("wsl/w1:p1"). A herdr that can't be reached changes nothing
   * for its panes. `groveOf` names a pane's grove when the pane doesn't say.
   */
  herdr(view: SessionView, groveOf: (pane: SessionView["panes"][number]) => GroveLabel | null, now = Date.now()): Notice[] {
    const down = new Set((view.herdrs ?? []).filter((h) => !h.connected).map((h) => h.id));
    if (!view.connected) down.add("");
    if (!view.herdrs && down.has("")) return [];
    this.stamp(now);
    const prev = this.memory.herdr;
    const next: Record<string, string> = {};
    const out: Notice[] = [];
    // A pane key's herdr: the grove before "/" (herdr's own ids never have one), else the bridge's own.
    const herdrOf = (key: string) => (key.includes("/") ? key.slice(0, key.indexOf("/")) : "");
    if (prev) for (const [k, st] of Object.entries(prev)) if (down.has(herdrOf(k))) next[k] = st;
    for (const p of view.panes) {
      if (!p.agent) continue;
      next[p.pane_id] = p.status;
      // A helper's pane is in the view only while it waits (state.ts), so it arrives already blocked.
      const was = prev?.[p.pane_id] ?? (HELPER_TAB.test(p.tab) ? "working" : undefined);
      const what = prev && agentChange(was, p.status);
      if (!what) continue;
      const g = groveOf(p);
      const tag = `agent:herdr:${p.pane_id}`;
      // A helper's prompt is its task's: the notice names the helper.
      const helper = HELPER_TAB.test(p.tab) ? `helper ${p.tab.slice(p.tab.lastIndexOf(".") + 1)}` : "";
      out.push({
        id: `${tag}:${what}:${now}`,
        kind: what,
        what,
        grove: g?.id ?? "",
        groveName: g?.name ?? "",
        tag,
        title: `${what === "waiting" ? "Waiting on you" : "Finished"}: ${p.workspace}`,
        body: [helper, p.name, p.title].filter(Boolean).join(" · "),
        pane: p.pane_id,
        at: now,
      });
    }
    this.memory.herdr = next;
    return out;
  }
}

// ---- what a device is sent ------------------------------------------------------

/** A stretch of each day with no notices, in the device's own time zone: minutes since midnight, `to` may be past midnight. */
export interface QuietHours {
  from: number;
  to: number;
  /** An IANA zone ("Europe/Amsterdam"), the device's: the bridge's own clock may be in another one. */
  tz: string;
}

/**
 * A device's switches: which kinds it wants, which groves it hears from (a grove set to
 * false is muted; one not listed is on), quiet hours, and quiet (nothing at all for now).
 */
export interface Prefs {
  kinds: Record<NoticeKind, boolean>;
  groves: Record<string, boolean>;
  /** Worktrees (`repo/folder`) whose agent messages it doesn't get are false; one not listed is on. */
  worktrees: Record<string, boolean>;
  quietHours: QuietHours | null;
  quiet: boolean;
  /** Routine notices within GROUP_MS of the last push are held and sent together. Absent: off. */
  group?: boolean;
}

export const defaultPrefs = (): Prefs => ({ kinds: { waiting: true, finished: true, pr: true, review: true, agent: true }, groves: {}, worktrees: {}, quietHours: null, quiet: false });

const validZone = (tz: unknown): tz is string => {
  if (typeof tz !== "string" || !tz || tz.length > 64) return false;
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: tz });
    return true;
  } catch {
    return false;
  }
};
const minuteOfDay = (m: unknown): m is number => Number.isInteger(m) && (m as number) >= 0 && (m as number) < 1440;

/** Quiet hours as a client sent them: null turns them off, an empty stretch (from = to) too; anything else invalid is ignored (undefined). */
function cleanQuietHours(q: any): QuietHours | null | undefined {
  if (q === null) return null;
  if (!q || typeof q !== "object" || !minuteOfDay(q.from) || !minuteOfDay(q.to) || !validZone(q.tz)) return undefined;
  return q.from === q.to ? null : { from: q.from, to: q.to, tz: q.tz };
}

/** A worktree's name as notices carry it: `repo/folder`. */
export const WORKTREE_RE = /^[A-Za-z0-9._-]{1,100}(\/[A-Za-z0-9._-]{1,100})?$/;

/** A list of switches by name (`groves`, `worktrees`): given, it replaces the whole list; not given, the old one stays. */
function cleanSwitches(given: unknown, old: Record<string, boolean> | undefined, name: RegExp): Record<string, boolean> {
  if (!given || typeof given !== "object" || Array.isArray(given)) return { ...(old ?? {}) };
  const out: Record<string, boolean> = {};
  for (const [id, on] of Object.entries(given).slice(0, 100)) if (name.test(id) && typeof on === "boolean") out[id] = on;
  return out;
}

/** Only the fields given change. `groves` and `worktrees`, when given, replace their list: muted ones are few, and a client sends them all. */
export function cleanPrefs(p: any, base: Prefs = defaultPrefs()): Prefs {
  // A subscription saved before a kind existed gets it on: defaults first, then what it had.
  const kinds = { ...defaultPrefs().kinds, ...(base.kinds ?? {}) };
  for (const k of KINDS) if (typeof p?.kinds?.[k] === "boolean") kinds[k] = p.kinds[k];
  const groves = cleanSwitches(p?.groves, base.groves, /^[A-Za-z0-9_-]{1,64}$/);
  const worktrees = cleanSwitches(p?.worktrees, base.worktrees, WORKTREE_RE);
  const q = cleanQuietHours(p?.quietHours);
  const group = typeof p?.group === "boolean" ? p.group : base.group;
  // Kept out until a client sets it, so an older one sees the Prefs it always did.
  return { kinds, groves, worktrees, quietHours: q === undefined ? base.quietHours ?? null : q, quiet: typeof p?.quiet === "boolean" ? p.quiet : base.quiet, ...(typeof group === "boolean" ? { group } : {}) };
}

/** Whether `at` (ms) falls in the quiet hours, read on the device's own clock face. */
export function inQuietHours(q: QuietHours, at: number): boolean {
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone: q.tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(at));
  const m = Number(parts.find((x) => x.type === "hour")?.value) * 60 + Number(parts.find((x) => x.type === "minute")?.value);
  return q.from < q.to ? m >= q.from && m < q.to : m >= q.from || m < q.to;
}

/** What a device shows: one notification, which may stand for several notices. */
export interface Payload {
  title: string;
  body: string;
  tag: string;
  /** What a tap opens: a path in the app ("/?pane=w2:p1", "/") or a web page. */
  open: string;
  /** How many notices it stands for. */
  count: number;
  /** The kind of every notice it stands for, when they are all one kind. */
  kind?: NoticeKind;
  /** The highest priority among the agent messages it stands for, when there are any. */
  priority?: Priority;
}

const rank = (p: Priority) => PRIORITIES.indexOf(p);
/** The highest priority of the notices that have one. */
const topPriority = (notices: Notice[]): Priority | undefined =>
  notices.reduce<Priority | undefined>((top, n) => (n.priority && (!top || rank(n.priority) > rank(top)) ? n.priority : top), undefined);

/** A notice that is never held: something waiting on you, or an agent message sent as high or urgent. */
export const isUrgent = (n: Notice) => n.kind === "waiting" || n.priority === "high" || n.priority === "urgent";

/** Whether a push is only agent messages of low priority, which may arrive at normal priority. */
export const isQuiet = (p: Payload) => p.kind === "agent" && p.priority === "low";

/** What a tap on one notice opens: its pane, else its web page, else the app. */
const openOf = (n: Notice) => (n.pane ? `/?pane=${encodeURIComponent(n.pane)}` : n.url || "/");

/**
 * One notification for a batch of notices. One notice is shown as it is; several that
 * came together are collapsed into one that lists them and opens the app. With more
 * than one grove, every notification says which grove.
 */
export function payloadFor(notices: Notice[], multi: boolean): Payload | null {
  if (!notices.length) return null;
  const label = (n: Notice) => (multi && n.groveName ? `${n.groveName} · ${n.title}` : n.title);
  const kinds = new Set(notices.map((n) => n.kind));
  const extra = (p: Payload): Payload => {
    if (kinds.size === 1) p.kind = notices[0].kind;
    const top = topPriority(notices);
    if (top) p.priority = top;
    return p;
  };
  if (notices.length === 1) {
    const n = notices[0];
    // An agent message with no words of its own says who sent it.
    const body = n.kind === "agent" && !n.body ? [n.worktree, n.agent].filter(Boolean).join(" · ") : n.body;
    return extra({ title: short(label(n), 100), body: short(body, 240), tag: n.tag, open: openOf(n), count: 1 });
  }
  const groves = [...new Set(notices.map((n) => n.groveName).filter(Boolean))];
  const where = multi && groves.length === 1 ? ` in ${groves[0]}` : "";
  const lines = notices.slice(0, 4).map((n) => short(label(n), 90));
  if (notices.length > 4) lines.push(`and ${notices.length - 4} more`);
  return extra({ title: `${notices.length} updates${where}`, body: lines.join("\n"), tag: "grove-mobile", open: "/", count: notices.length });
}

/**
 * The notices of a batch that a device's switches let through: its kinds, its groves (a
 * notice of no grove always passes), its worktrees (an agent message from a muted one is
 * kept out), and not seen in its quiet hours. Quiet hours are judged by when the notice
 * was seen, so one held back then isn't sent once they end.
 */
export const forPrefs = (notices: Notice[], prefs: Prefs) =>
  prefs.quiet
    ? []
    : notices.filter(
        (n) =>
          prefs.kinds[n.kind] !== false &&
          !(n.grove && prefs.groves?.[n.grove] === false) &&
          !(n.worktree && prefs.worktrees?.[n.worktree] === false) &&
          !(prefs.quietHours && inQuietHours(prefs.quietHours, n.at)),
      );

// ---- subscriptions -------------------------------------------------------------

/** A device that wants notices, and how to reach it. */
export interface Subscription {
  id: string;
  /** Which Delivery reaches it: "webpush" today. */
  delivery: string;
  /** What that delivery needs (for Web Push, the browser's endpoint and keys). Never sent to clients. */
  target: any;
  /** The login that subscribed it. */
  user: string;
  /** What the device called itself, like "Android · Chrome". */
  label: string;
  prefs: Prefs;
  created: number;
}

/** A subscription as clients see it: no target. */
export const publicSub = (s: Subscription) => ({ id: s.id, delivery: s.delivery, label: s.label, prefs: s.prefs, created: s.created });

let tmpSeq = 0;
async function writeJson(path: string, data: unknown) {
  const tmp = `${path}.${process.pid}.${++tmpSeq}.tmp`;
  await writeFile(tmp, JSON.stringify(data), { mode: 0o600 });
  await rename(tmp, path);
}
async function readJson(path: string): Promise<any> {
  try {
    return JSON.parse(await readFile(path, "utf8"));
  } catch {
    return null;
  }
}

/** Subscriptions, kept in `dir/subscriptions.json` (this user only). */
export class Subscriptions {
  list: Subscription[] = [];
  constructor(private dir: string) {}

  async load() {
    const saved = await readJson(join(this.dir, "subscriptions.json"));
    this.list = Array.isArray(saved) ? saved.filter((s) => s && typeof s.id === "string" && typeof s.delivery === "string").map((s) => ({ ...s, prefs: cleanPrefs(s.prefs) })) : [];
  }
  async save() {
    await mkdir(this.dir, { recursive: true, mode: 0o700 });
    await writeJson(join(this.dir, "subscriptions.json"), this.list);
  }
  get(id: unknown) {
    return this.list.find((s) => s.id === id);
  }
  /** The subscription of this delivery and target key (a Web Push endpoint), if there is one. */
  find(delivery: string, key: string, keyOf: (t: any) => string) {
    return this.list.find((s) => s.delivery === delivery && keyOf(s.target) === key);
  }
  /** Adds one, or updates the one with the same target (a browser subscribing again). */
  async put(s: Omit<Subscription, "id" | "created">, keyOf: (t: any) => string): Promise<Subscription> {
    const old = this.find(s.delivery, keyOf(s.target), keyOf);
    const sub: Subscription = old ? { ...old, ...s } : { ...s, id: crypto.randomUUID(), created: Date.now() };
    this.list = [...this.list.filter((x) => x !== old), sub];
    await this.save();
    return sub;
  }
  async update(id: string, change: Partial<Subscription>) {
    const s = this.get(id);
    if (!s) return null;
    Object.assign(s, change);
    await this.save();
    return s;
  }
  async remove(id: string) {
    const n = this.list.length;
    this.list = this.list.filter((s) => s.id !== id);
    if (this.list.length !== n) await this.save();
    return this.list.length !== n;
  }
}

// ---- delivery -------------------------------------------------------------------

export interface DeliveryResult {
  ok: boolean;
  /** The device is gone for good: its subscription is removed. */
  gone?: boolean;
  error?: string;
}

/** What a push may say besides the payload. */
export interface PushOptions {
  /** The subscription's id, so an app paired with several bridges wakes only the one that sent it. */
  sub?: string;
}

/** One way of reaching a device. Web Push is one; a native app's channel would be another. */
export interface Delivery {
  /** Checks a target a client sent: what to store, or null when it isn't one. */
  target(t: unknown): any | null;
  /** The target's identity, so a device subscribing again updates its subscription. */
  key(target: any): string;
  send(target: any, payload: Payload, options?: PushOptions): Promise<DeliveryResult>;
  /** What clients need to subscribe (for Web Push, the bridge's public key). */
  info(): Promise<Record<string, unknown>>;
}

// ---- the notifier ----------------------------------------------------------------

export const notifyDir = (env: Record<string, string | undefined> = process.env) => env.GM_NOTIFY_DIR || join(env.HOME || homedir(), ".cache", "grove-mobile", "notify");

export interface NotifierOptions {
  dir: string;
  groves: Groves;
  /** The panes of every herdr the bridge shows, and their changes (herdrs.ts). */
  herdrs: { view: SessionView; onChange(fn: (v: SessionView) => void): () => unknown };
  deliveries: Record<string, Delivery>;
  /** A full grove read (PRs, review requests) this often while no phone has the board open. */
  fullMs?: number;
  /** A local grove read this often, for groves whose herdr the bridge doesn't show (0: never). */
  localMs?: number;
  /** Notices seen within this long of each other go out as one batch. */
  batchMs?: number;
  /** How long after a push a `group` subscription's routine notices are held (GROUP_MS). */
  groupMs?: number;
  /** A notice sent to a `live` connection that ends within this long is pushed (LIVE_MS). */
  liveMs?: number;
  log?: (line: string) => void;
}

export const GROUP_MS = 5 * 60000;
export const LIVE_MS = 45000;
const HELD_FILE = "held.json";

/** A connection listening for notices. `live` with a `sub`: the app is on screen, so that subscription isn't pushed to. */
interface Stream {
  send(ns: Notice[]): void;
  sub?: string;
  live: boolean;
}

/** What is kept of one subscription's pushes: when the last went, and what waits for the next. */
interface Group {
  last: number;
  held: Notice[];
}

/** Remembered state older than this is not trusted: the first read after it is silent again. */
const STALE_MS = 24 * 3600000;

/** How many notices, and for how long, the bridge keeps to answer `notices.watch`'s `since`. */
const REPLAY_MAX = 50;
const REPLAY_MS = 3600000;

/** Agent messages are kept longer, so the app's list shows what it missed: the last 200 of 7 days, across restarts. */
export const KEEP_MAX = 200;
export const KEEP_MS = 7 * 24 * 3600000;
const KEPT_FILE = "messages.json";

export class Notifier {
  readonly subs: Subscriptions;
  readonly detector = new ChangeDetector();
  private streams = new Set<Stream>();
  private groups = new Map<string, Group>();
  private groupTimers = new Map<string, ReturnType<typeof setTimeout>>();
  /** Per subscription, what went to a live connection lately and when: pushed if that connection ends soon. */
  private liveSent = new Map<string, { n: Notice; at: number }[]>();
  private heldOnDisk = false;
  private stopReads: (() => void) | null = null;
  private pending: Notice[] = [];
  /** The last notices sent, so an app woken by a push (which has no words) can ask what it was about. */
  private recent: Notice[] = [];
  /** Agent messages, kept for KEEP_MS (KEPT_FILE). */
  private kept: Notice[] = [];
  private batchTimer: ReturnType<typeof setTimeout> | null = null;
  private saveTimer: ReturnType<typeof setTimeout> | null = null;
  private loaded = false;

  constructor(private o: NotifierOptions) {
    this.subs = new Subscriptions(o.dir);
  }

  /** Loads the subscriptions and what was last seen, and starts reading if anyone has subscribed. */
  async start() {
    await this.subs.load();
    const mem = await readJson(join(this.o.dir, "memory.json"));
    // After a restart, the reads carry on from what was seen before it: nothing is told twice.
    if (mem?.v === 1 && Date.now() - (mem.at || 0) < STALE_MS) this.detector.memory = { ...mem, recent: mem.recent ?? {} };
    const kept = await readJson(join(this.o.dir, KEPT_FILE));
    if (Array.isArray(kept)) this.kept = this.trimKept(kept.filter((n) => n && n.kind === "agent" && typeof n.id === "string" && typeof n.at === "number"));
    this.stopped = false;
    await this.loadHeld();
    this.loaded = true;
    this.reconsider(false);
  }

  stop() {
    this.stopReads?.();
    this.stopReads = null;
    if (this.batchTimer) clearTimeout(this.batchTimer);
    if (this.saveTimer) clearTimeout(this.saveTimer);
    for (const t of this.groupTimers.values()) clearTimeout(t);
    this.groupTimers.clear();
    // Stopping ends the live connections: what went to one just now is pushed after the restart.
    for (const [id, sent] of this.liveSent) this.hold(id, this.lately(sent));
    this.liveSent.clear();
    this.saveHeld();
    this.stopped = true;
    this.flushKeptSync();
  }

  /** Someone wants notices: a subscription that isn't quiet, or a client listening to the event. */
  get wanted() {
    return this.streams.size > 0 || this.subs.list.some((s) => !s.prefs.quiet);
  }
  get reading() {
    return !!this.stopReads;
  }

  /**
   * Reads run only while notices are wanted. When they start again after a pause, the
   * first read is silent: what changed while nobody listened isn't told late.
   */
  private reconsider(fresh = true) {
    if (!this.loaded) return;
    if (this.wanted && !this.stopReads) {
      if (fresh) this.detector.reset();
      const { groves, herdrs } = this.o;
      const offGroves = groves.watch((spec, u) => this.found(this.detector.grove({ id: spec.id, name: this.groveName(spec.id), herdr: spec.herdr !== "none" }, u)), {
        fullMs: this.o.fullMs ?? 300000,
        localMs: this.o.localMs ?? 60000,
      });
      const onView = (v: SessionView) => this.found(this.detector.herdr(v, (p) => this.groveOfPane(p)));
      const offState = herdrs.onChange(onView);
      onView(herdrs.view);
      this.stopReads = () => {
        offGroves();
        offState();
      };
    } else if (!this.wanted && this.stopReads) {
      this.stopReads();
      this.stopReads = null;
    }
  }

  private groveName(id: string) {
    return this.o.groves.info().find((g) => g.id === id)?.name ?? id;
  }

  /**
   * The grove a pane belongs to: the one it names (herdrs.ts says so for a grove's own
   * herdr, and for the bridge's own when one grove uses it); else the grove whose board
   * shows its workspace; else nothing.
   */
  groveOfPane(p: SessionView["panes"][number]): GroveLabel | null {
    const entries = this.o.groves.entries;
    const named = p.grove ? entries.find((e) => e.spec.id === p.grove) : undefined;
    const hit = named ?? entries.find((e) => e.spec.herdr === "bridge" && e.latest && "board" in e.latest && e.latest.board.rows.some((r) => r.workspace === p.workspace_id)) ?? (entries.filter((e) => e.spec.herdr === "bridge").length === 1 && !p.herdr ? entries.find((e) => e.spec.herdr === "bridge") : undefined);
    return hit ? { id: hit.spec.id, name: this.o.groves.nameOf(hit) } : null;
  }

  /** A notice from outside the reads (a secret waiting on you): batched and sent like any other. */
  announce(notice: Notice) {
    this.found([notice]);
  }

  private found(notices: Notice[]) {
    this.saveSoon();
    if (!notices.length) return;
    this.pending.push(...notices);
    this.batchTimer ??= setTimeout(() => void this.flush(), this.o.batchMs ?? 1500);
  }

  private saveSoon() {
    this.saveTimer ??= setTimeout(async () => {
      this.saveTimer = null;
      try {
        await mkdir(this.o.dir, { recursive: true, mode: 0o700 });
        await writeJson(join(this.o.dir, "memory.json"), this.detector.memory);
      } catch (e: any) {
        this.o.log?.(`notify: couldn't save what was seen: ${e?.message ?? e}`);
      }
    }, 1000);
  }

  /** Sends a batch: every listening client gets all of it, each subscription what its switches let through. */
  async flush() {
    if (this.batchTimer) clearTimeout(this.batchTimer);
    this.batchTimer = null;
    const batch = this.pending;
    this.pending = [];
    if (!batch.length) return;
    this.recent = [...this.recent, ...batch].filter((n) => Date.now() - n.at < REPLAY_MS).slice(-REPLAY_MAX);
    const messages = batch.filter((n) => n.kind === "agent");
    if (messages.length) {
      this.kept = this.trimKept([...this.kept, ...messages]);
      this.keptRev++;
      void this.saveKept();
    }
    for (const st of this.streams) st.send(batch);
    await Promise.all(
      this.subs.list.map((s) => {
        const wanted = forPrefs(batch, s.prefs);
        if (!this.isLive(s.id)) return this.push(s, wanted);
        this.sentLive(s.id, wanted);
      }),
    );
  }

  // ---- grouping and live connections ---------------------------------------------

  private isLive(id: string) {
    for (const st of this.streams) if (st.live && st.sub === id) return true;
    return false;
  }

  private lately(sent: { n: Notice; at: number }[]) {
    const since = Date.now() - (this.o.liveMs ?? LIVE_MS);
    return sent.filter((x) => x.at >= since).map((x) => x.n);
  }

  private sentLive(id: string, notices: Notice[]) {
    if (!notices.length) return;
    const since = Date.now() - (this.o.liveMs ?? LIVE_MS);
    this.liveSent.set(id, [...(this.liveSent.get(id) ?? []).filter((x) => x.at >= since), ...notices.map((n) => ({ n, at: Date.now() }))]);
  }

  private group(id: string): Group {
    let g = this.groups.get(id);
    if (!g) this.groups.set(id, (g = { last: 0, held: [] }));
    return g;
  }

  /** Adds to what waits for a subscription's next push; a newer notice of the same thing replaces the older. */
  private hold(id: string, notices: Notice[]) {
    if (!notices.length) return;
    const g = this.group(id);
    const tags = new Set(notices.map((n) => n.tag));
    g.held = [...g.held.filter((n) => !tags.has(n.tag)), ...notices].slice(-REPLAY_MAX);
  }

  /** Pushes notices to one subscription, or holds them when it groups and was pushed to lately. */
  private push(s: Subscription, notices: Notice[]): Promise<DeliveryResult> | void {
    if (!notices.length) return;
    const g = this.group(s.id);
    if (s.prefs.group && !notices.some(isUrgent) && Date.now() - g.last < (this.o.groupMs ?? GROUP_MS)) {
      this.hold(s.id, notices);
      this.schedule(s.id);
      this.saveHeld();
      return;
    }
    return this.sendNow(s, notices);
  }

  /** One push with `notices` and everything held for this subscription, the urgent ones first. */
  private sendNow(s: Subscription, notices: Notice[]): Promise<DeliveryResult> {
    const g = this.group(s.id);
    // What was held is judged again: a switch turned off since, or quiet hours begun.
    let all = notices;
    if (g.held.length) {
      const quietNow = !!s.prefs.quietHours && inQuietHours(s.prefs.quietHours, Date.now());
      const fresh = new Set(notices);
      this.hold(s.id, notices);
      all = forPrefs(g.held, s.prefs).filter((n) => fresh.has(n) || !quietNow);
      all.sort((a, b) => Number(isUrgent(b)) - Number(isUrgent(a)));
      g.held = [];
    }
    clearTimeout(this.groupTimers.get(s.id));
    this.groupTimers.delete(s.id);
    if (all.length) g.last = Date.now();
    this.saveHeld();
    return this.deliver(s, payloadFor(all, this.o.groves.multi));
  }

  private schedule(id: string) {
    if (this.groupTimers.has(id)) return;
    const s = this.subs.get(id);
    const wait = s?.prefs.group ? Math.max(0, this.group(id).last + (this.o.groupMs ?? GROUP_MS) - Date.now()) : 0;
    this.groupTimers.set(
      id,
      setTimeout(() => {
        this.groupTimers.delete(id);
        const sub = this.subs.get(id);
        // With the app on screen it has had these already, or gets them as it starts listening.
        if (sub && !this.isLive(id)) void this.sendNow(sub, []);
      }, wait),
    );
  }

  /** Grouping turned off: what was held goes now, not in up to GROUP_MS. */
  private releaseUngrouped(s: Subscription) {
    if (!s.prefs.group && this.groups.get(s.id)?.held.length) void this.sendNow(s, []);
  }

  private forget(id: string) {
    clearTimeout(this.groupTimers.get(id));
    this.groupTimers.delete(id);
    this.liveSent.delete(id);
    if (this.groups.delete(id)) this.saveHeld();
  }

  private async loadHeld() {
    const saved = await readJson(join(this.o.dir, HELD_FILE));
    if (saved?.v !== 1) return;
    this.heldOnDisk = true;
    const now = Date.now();
    for (const [id, g] of Object.entries<any>(saved.subs ?? {})) {
      if (!this.subs.get(id)) continue;
      const held: Notice[] = Array.isArray(g?.held) ? g.held.filter((n: any) => n && typeof n.id === "string" && typeof n.at === "number" && now - n.at < REPLAY_MS) : [];
      this.groups.set(id, { last: Number(g?.last) || 0, held });
      if (!held.length) continue;
      // The app a push wakes asks for them by time, so they are known again.
      this.recent = [...this.recent.filter((n) => !held.some((h) => h.id === n.id)), ...held];
      this.schedule(id);
    }
  }

  /** Written at once, so a killed bridge keeps what it held. Nothing is written for subscriptions that never group or hold. */
  private saveHeld() {
    if (this.stopped || !this.loaded) return;
    const since = Date.now() - (this.o.groupMs ?? GROUP_MS);
    const subs = Object.fromEntries([...this.groups].filter(([id, g]) => g.held.length || (g.last > since && this.subs.get(id)?.prefs.group)));
    if (!this.heldOnDisk && !Object.keys(subs).length) return;
    const path = join(this.o.dir, HELD_FILE);
    const tmp = `${path}.${process.pid}.${++tmpSeq}.tmp`;
    try {
      mkdirSync(this.o.dir, { recursive: true, mode: 0o700 });
      writeFileSync(tmp, JSON.stringify({ v: 1, subs }), { mode: 0o600 });
      renameSync(tmp, path);
      this.heldOnDisk = true;
    } catch (e: any) {
      this.o.log?.(`notify: couldn't save the held notices: ${e?.message ?? e}`);
    }
  }

  private trimKept(ns: Notice[]) {
    const now = Date.now();
    return ns.filter((n) => now - n.at < KEEP_MS).slice(-KEEP_MAX);
  }

  /** One save at a time (a rename over a file being renamed fails on Windows), each writing what is kept by then. */
  private saving: Promise<void> = Promise.resolve();
  private saveKept() {
    this.saving = this.saving.then(() => this.writeKept());
    return this.saving;
  }
  private async writeKept() {
    if (this.stopped) return; // stop() has written what there was
    const rev = this.keptRev;
    const path = join(this.o.dir, KEPT_FILE);
    const tmp = `${path}.${process.pid}.${++tmpSeq}.tmp`;
    try {
      await mkdir(this.o.dir, { recursive: true, mode: 0o700 });
      await writeFile(tmp, JSON.stringify(this.kept), { mode: 0o600 });
      if (this.stopped) return void unlinkSync(tmp); // not a stale list over the one stop() wrote
      renameSync(tmp, path); // not awaited: no rename is ever under way while stop() runs, and none is left to finish after it
      this.savedRev = Math.max(this.savedRev, rev);
    } catch (e: any) {
      this.o.log?.(`notify: couldn't save the agent messages: ${e?.message ?? e}`);
    }
  }

  private keptRev = 0;
  private savedRev = 0;
  private stopped = false;

  /** For stop(): writes the kept list if the last save hasn't put it in place. */
  private flushKeptSync() {
    if (this.savedRev >= this.keptRev) return;
    const path = join(this.o.dir, KEPT_FILE);
    const tmp = `${path}.${process.pid}.${++tmpSeq}.tmp`;
    try {
      mkdirSync(this.o.dir, { recursive: true, mode: 0o700 });
      writeFileSync(tmp, JSON.stringify(this.kept), { mode: 0o600 });
      renameSync(tmp, path);
      this.savedRev = this.keptRev;
    } catch (e: any) {
      this.o.log?.(`notify: couldn't save the agent messages: ${e?.message ?? e}`);
    }
  }

  /** What was sent and is still kept, oldest first: the last hour's notices and the agent messages of KEEP_MS, by id once. */
  private known(): Notice[] {
    const now = Date.now();
    const byId = new Map<string, Notice>();
    for (const n of this.kept) byId.set(n.id, n);
    for (const n of this.recent) if (now - n.at < REPLAY_MS) byId.set(n.id, n);
    return [...byId.values()].sort((a, b) => a.at - b.at);
  }

  /**
   * The notices kept, oldest first, for the app's lists (`notices.history`): of one kind or
   * all, sent before a time or any, the last `limit` (1-200, default 50).
   */
  history(o: { kind?: unknown; before?: unknown; limit?: unknown } = {}): Notice[] {
    const kind = typeof o.kind === "string" ? o.kind : undefined;
    const before = typeof o.before === "number" && Number.isFinite(o.before) ? o.before : undefined;
    const limit = Number.isInteger(o.limit) ? Math.min(KEEP_MAX, Math.max(1, o.limit as number)) : 50;
    return this.known()
      .filter((n) => (!kind || n.kind === kind) && (before === undefined || n.at < before))
      .slice(-limit);
  }

  /** How many subscriptions a notice would reach now (their switches let it through). */
  reaches(n: Notice): number {
    return this.subs.list.filter((s) => forPrefs([n], s.prefs).length > 0).length;
  }

  private missingLogged = new Set<string>();

  private async deliver(s: Subscription, payload: Payload | null): Promise<DeliveryResult> {
    if (!payload) return { ok: true };
    const d = this.o.deliveries[s.delivery];
    if (!d) {
      // A subscription made when this delivery was on (UnifiedPush on edge) is kept, not delivered to; said once.
      if (!this.missingLogged.has(s.delivery)) {
        this.missingLogged.add(s.delivery);
        this.o.log?.(`notify: this bridge can't deliver by ${s.delivery} now; its subscriptions are kept and skipped`);
      }
      return { ok: false, error: `this bridge can't deliver by ${s.delivery}` };
    }
    const r = await d.send(s.target, payload, { sub: s.id });
    if (r.gone) {
      this.forget(s.id);
      await this.subs.remove(s.id);
      this.o.log?.(`notify: ${s.label || s.id} unsubscribed itself (${r.error}); removed`);
      this.reconsider();
    } else if (!r.ok) this.o.log?.(`notify: ${s.label || s.id}: ${r.error}`);
    return r;
  }

  /**
   * Listens to every batch (the `notices` event); while anyone listens, the reads run.
   * With `sub`, only what that subscription's switches let through, as they are when each
   * batch comes: an app woken by a push asks this way, so it shows what the push was for
   * and nothing its switches keep out. A subscription that is gone filters nothing.
   */
  listen(fn: (notices: Notice[]) => void, since?: number, sub?: string, live = false): () => void {
    const pass = (ns: Notice[]) => {
      const s = sub ? this.subs.get(sub) : undefined;
      return s ? forPrefs(ns, s.prefs) : ns;
    };
    const out = (ns: Notice[]) => {
      const kept = pass(ns);
      if (kept.length) fn(kept);
    };
    const stream: Stream = { send: out, sub, live: live && !!sub };
    this.streams.add(stream);
    this.reconsider();
    // What waits for this subscription's next push reaches the app now, on screen.
    const g = stream.live ? this.groups.get(sub!) : undefined;
    const waiting = g?.held ?? [];
    if (g && waiting.length) {
      g.held = [];
      clearTimeout(this.groupTimers.get(sub!));
      this.groupTimers.delete(sub!);
      this.saveHeld();
    }
    // An app woken by a push comes for the words the push left out: what it hasn't seen yet
    // (the last hour's notices, and the agent messages kept longer).
    // Everything held goes, however far back the app asks: it is pushed by no one later.
    const after = since === undefined ? [] : this.known().filter((n) => n.at > since);
    const found = [...new Map([...after, ...waiting].map((n) => [n.id, n])).values()];
    const messages = found.filter((n) => n.kind === "agent");
    out([...found.filter((n) => n.kind !== "agent").slice(-REPLAY_MAX), ...messages].sort((a, b) => a.at - b.at));
    if (stream.live) this.sentLive(sub!, forPrefs(waiting, this.subs.get(sub!)?.prefs ?? defaultPrefs()));
    return () => {
      if (!this.streams.delete(stream)) return;
      this.reconsider();
      if (!stream.live || this.isLive(sub!)) return;
      // The app left the screen, or its connection died: what went to it just now may not have arrived.
      const lost = this.lately(this.liveSent.get(sub!) ?? []);
      this.liveSent.delete(sub!);
      const s = this.subs.get(sub!);
      if (s && !this.stopped) void this.push(s, forPrefs(lost, s.prefs));
    };
  }

  /** What a client needs to know: the kinds, each delivery's info, and its own subscription. */
  async info(sub?: Subscription | null) {
    const deliveries: Record<string, Record<string, unknown>> = {};
    for (const [k, d] of Object.entries(this.o.deliveries)) {
      try {
        deliveries[k] = await d.info();
      } catch (e: any) {
        deliveries[k] = { error: String(e?.message ?? e) };
      }
    }
    return { kinds: [...KINDS], deliveries, subscription: sub ? publicSub(sub) : null };
  }

  /** The subscription a client has, by its delivery and target (a Web Push endpoint). */
  lookup(delivery: unknown, target: unknown) {
    const d = typeof delivery === "string" ? this.o.deliveries[delivery] : undefined;
    const t = d?.target(target);
    return d && t ? this.subs.find(delivery as string, d.key(t), d.key) ?? null : null;
  }

  async subscribe(m: { delivery?: unknown; target?: unknown; label?: unknown; prefs?: unknown }, user: string): Promise<Subscription | string> {
    const name = typeof m.delivery === "string" ? m.delivery : "";
    const d = this.o.deliveries[name];
    if (!d) return `This bridge can't deliver by ${name || "that"}.`;
    const target = d.target(m.target);
    if (!target) return "That isn't a subscription this bridge can send to.";
    const old = this.subs.find(name, d.key(target), d.key);
    const sub = await this.subs.put(
      { delivery: name, target, user, label: typeof m.label === "string" ? m.label.slice(0, 60) : old?.label ?? "", prefs: cleanPrefs(m.prefs, old?.prefs) },
      d.key,
    );
    this.reconsider();
    this.releaseUngrouped(sub);
    return sub;
  }

  async setPrefs(id: string, prefs: unknown) {
    const s = this.subs.get(id);
    if (!s) return null;
    await this.subs.update(id, { prefs: cleanPrefs(prefs, s.prefs) });
    this.releaseUngrouped(s);
    this.reconsider();
    return s;
  }

  async unsubscribe(id: string) {
    this.forget(id);
    const ok = await this.subs.remove(id);
    this.reconsider();
    return ok;
  }

  /** Sends one subscription a test notification now, whatever its switches say. */
  async test(id: string): Promise<DeliveryResult> {
    const s = this.subs.get(id);
    if (!s) return { ok: false, error: "That device isn't subscribed." };
    const names = this.o.groves.info().map((g) => g.name);
    const n: Notice = {
      id: `test:${Date.now()}`,
      kind: "waiting",
      what: "test",
      grove: "",
      groveName: "",
      title: "Test notification",
      body: `Notifications from ${names.length > 1 ? names.join(" and ") : "your grove"} reach this device.`,
      tag: "grove-mobile-test",
      at: Date.now(),
    };
    return this.deliver(s, payloadFor([n], false));
  }
}
