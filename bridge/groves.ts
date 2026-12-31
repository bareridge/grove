// More than one grove behind one bridge (issue #7's "one bridge, two groves"): a PC
// running Windows and WSL has two groves, each with its own herdr (herdrs.ts reads both). The bridge keeps one board poller
// and one set of actions per grove, merges the boards with every row tagged by its
// grove, and sends each action to the grove its row came from. Every check an action
// gets (the worktree is on the board, the epic is shown, the repo is known) is made by
// that grove's own GroveActions against that grove's own board, so a folder that only
// grove A has is refused for grove B.
import { MAX_RUNNING, planTask, spawnGrove, streamTask, type StreamGrove } from "./remote-task";
import { type MachineLoad, ASSUMED, execGrove, GroveBoard, type BoardUpdate, type GroveFeatures, type GroveSelf, type GroveBoardDoc, type GroveBotSkipped, type GroveMine, type GroveReview, type GroveRow, type RunGrove } from "./grove";
import { execGh, GroveActions, type ActionResult, type Fetch, type JiraAuth, type RepoRow, type RunGh, type TicketRow } from "./grove-actions";
import type { EpicPlan } from "./epic";
import type { SwitchThread } from "./switch";
import { scopedId } from "./herdrs";
import { execPlugin, GrovePlugins, type PluginResult, type PluginView, type RowPlugin, type RunPlugin } from "./plugins";

/** One grove the bridge serves: how to run it, and how the app labels it. */
export interface GroveSpec {
  id: string;
  /** The configured display name ("" to use the grove's own, else the id). */
  name: string;
  /** The program and the arguments before grove's own, like ["grove"]. */
  command: string[];
  /**
   * Which herdr its workspaces are in: "bridge" (the bridge's own herdr), "wsl" (a herdr
   * inside its WSL distro, reached through a relay; relay.ts), or "none" (rows show their
   * agent's state from grove, but no panes).
   */
  herdr: "bridge" | "wsl" | "none";
  /** The WSL distro it runs in ("" for WSL's default), or null when it isn't a WSL grove. */
  wsl: string | null;
  /** A #rrggbb colour for its badge, or "" for the app's own. */
  color: string;
}

const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,30}$/;
const COLOR = /^#[0-9a-fA-F]{6}$/;
const DISTRO = /^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$/;

/**
 * WSL's grove, run from Windows. wsl.exe would start in the bridge's own folder, and a
 * Windows folder WSL can't enter fails ("chdir(/mnt/c/...) failed"), so it starts in
 * the home folder; a login shell puts ~/.local/bin (where grove installs) on PATH;
 * `exec grove "$@"` passes every argument through untouched, with no shell parsing.
 */
export function wslCommand(distro?: string): string[] {
  return ["wsl.exe", ...(distro ? ["-d", distro] : []), "--cd", "~", "-e", "bash", "-lc", 'exec grove "$@"', "grove"];
}

/**
 * What starts a grove's plugin where the grove is: inside WSL for a WSL grove (the same way
 * as its grove, with any program on PATH), else nothing, as the plugin runs on this machine.
 * A grove with a command of its own (`command`) runs its plugins on this machine too.
 */
export function pluginPrefix(spec: GroveSpec): string[] {
  if (spec.wsl === null || spec.command[0] !== "wsl.exe") return [];
  return ["wsl.exe", ...(spec.wsl ? ["-d", spec.wsl] : []), "--cd", "~", "-e", "bash", "-lc", 'exec "$@"', "plugin"];
}

/**
 * The groves from GM_GROVES: a JSON list of {id, name?, command?, wsl?, herdr?, color?}.
 * Unset, it is one grove, the local `grove` (or GM_GROVE), exactly as before.
 * A grove with `wsl` (true, or a distro's name) runs WSL's grove and, unless `herdr`
 * says otherwise, has its own herdr inside WSL ("wsl"), not the bridge's.
 */
export function grovesFromEnv(env: Record<string, string | undefined>): { specs: GroveSpec[]; error: string } {
  const single: GroveSpec[] = [{ id: "local", name: "", command: [env.GM_GROVE || "grove"], herdr: "bridge", wsl: null, color: "" }];
  const raw = (env.GM_GROVES || "").trim();
  if (!raw) return { specs: single, error: "" };
  try {
    return { specs: parseGroves(JSON.parse(raw)), error: "" };
  } catch (e: any) {
    return { specs: single, error: `GM_GROVES ignored: ${e?.message ?? e}` };
  }
}

export function parseGroves(list: unknown): GroveSpec[] {
  if (!Array.isArray(list) || !list.length) throw new Error("it should be a non-empty JSON list of groves");
  const seen = new Set<string>();
  return list.map((g: any, i) => {
    const where = `grove ${i + 1}`;
    if (!g || typeof g !== "object") throw new Error(`${where} isn't an object`);
    const id = typeof g.id === "string" ? g.id : "";
    if (!ID.test(id)) throw new Error(`${where}: an id is letters, digits, - and _ (up to 31)`);
    if (seen.has(id.toLowerCase())) throw new Error(`two groves have the id ${id}`);
    seen.add(id.toLowerCase());
    const wsl = g.wsl === true || (typeof g.wsl === "string" && g.wsl !== "");
    if (typeof g.wsl === "string" && g.wsl && !DISTRO.test(g.wsl)) throw new Error(`${id}: wsl is true or a distro's name`);
    let command: string[];
    if (g.command !== undefined) {
      if (wsl) throw new Error(`${id}: give command or wsl, not both`);
      if (!Array.isArray(g.command) || !g.command.length || !g.command.every((c: unknown) => typeof c === "string" && c !== "")) throw new Error(`${id}: command is a list of strings, the program first`);
      command = g.command;
    } else command = wsl ? wslCommand(typeof g.wsl === "string" ? g.wsl : undefined) : ["grove"];
    const name = typeof g.name === "string" ? g.name.trim().slice(0, 40) : "";
    const color = typeof g.color === "string" && COLOR.test(g.color) ? g.color : "";
    if (g.herdr !== undefined && typeof g.herdr !== "boolean" && g.herdr !== "wsl") throw new Error(`${id}: herdr is true, false or "wsl"`);
    if (g.herdr === "wsl" && !wsl) throw new Error(`${id}: herdr "wsl" needs wsl`);
    const herdr = g.herdr === true ? "bridge" : g.herdr === false ? "none" : g.herdr === "wsl" || wsl ? "wsl" : "bridge";
    return { id, name, command, herdr, wsl: wsl ? (typeof g.wsl === "string" ? g.wsl : "") : null, color };
  });
}

/** What the app is told about each grove: its label, and why it can't be read, if it can't. */
export interface GroveInfo {
  id: string;
  name: string;
  color: string;
  /** This bridge shows its panes: it shares the bridge's herdr, or has its own the bridge reaches. */
  herdr: boolean;
  /** Why its own herdr can't be reached right now ("" when it can, or it has none of its own). */
  herdrError: string;
  error: string;
  /** Its board has been read at least once. */
  read: boolean;
  /** It answered in a contract this bridge doesn't read: `error` says which. */
  unsupported: boolean;
  /** What it can do, from its `grove` object; everything for an older grove that doesn't say. */
  features: GroveFeatures;
  /** Its grove_version, from its `grove` object; "" when it doesn't say. */
  version: string;
  /** The contract versions it says it speaks ({board: 1, epic: 1}); null when it doesn't list them. */
  contracts: Record<string, number> | null;
  /** The plugins it declares, each with its status's panel and actions; absent for a grove with none. */
  plugins?: PluginView[];
}

/** A board whose rows, review requests and PRs each say which grove they came from. */
// Each grove's own `self` goes in `groves` (GroveInfo.features), not in the merged board.
export type MergedBoard = Omit<GroveBoardDoc, "rows" | "reviews" | "mine" | "self"> & {
  /** `plugins`: what each plugin says of the row; absent when none says anything. */
  rows: (GroveRow & { grove: string; plugins?: RowPlugin[] })[];
  reviews: (GroveReview & { grove: string })[];
  mine: (GroveMine & { grove: string })[];
  /** What the review bot skipped or light-reviewed; absent when none. */
  botSkipped?: (GroveBotSkipped & { grove: string })[];
};

export interface GroveUpdate {
  groves: GroveInfo[];
  /** Every readable grove's board, merged; null until one has been read. */
  board: MergedBoard | null;
  /** Set when no grove could be read. */
  error?: string;
}

interface Entry {
  spec: GroveSpec;
  /** Runs this grove's command: what extensions use for a grove command of their own. */
  run: RunGrove;
  board: GroveBoard;
  actions: GroveActions;
  stream: StreamGrove;
  latest: BoardUpdate | null;
  /** The grove's name for itself, from its last board that said. */
  ownName: string;
  /** Who it is and what it can do, from its last board (null: an older grove that doesn't say). */
  self: GroveSelf | null;
  /** Its plugins, polled with its board while a phone watches. */
  plugins: GrovePlugins;
}

export interface GrovesOptions {
  /** A board whose only news is the load's measurements is sent at most this often (default 60 s). */
  refreshMs?: number;
  /** How to run each grove (tests give their own); default its command. */
  run?: (spec: GroveSpec) => RunGrove;
  gh?: RunGh;
  jira?: JiraAuth | null;
  http?: Fetch;
  localMs?: number;
  fullMs?: number;
  /** Why a grove's own herdr can't be reached right now, "" when it can (server.ts asks its herdrs). */
  herdrError?: (id: string) => string;
  /** How to run each grove's plugins (tests give their own); default execFile, inside WSL for a WSL grove. */
  runPlugin?: (spec: GroveSpec) => RunPlugin;
  /** How to stream each grove's remote tasks (tests give their own); default its command. */
  stream?: (spec: GroveSpec) => StreamGrove;
  /** A plugin's status is read at most this often while a phone watches (default 15 s). */
  pluginMs?: number;
}

/**
 * A row's herdr workspace as the app's panes name it. A grove with its own herdr (WSL's)
 * numbers its workspaces itself: its "w8" is not the bridge's "w8". Its workspace ids get the
 * grove in front, as its panes' do (herdrs.ts), so a row only ever claims its own herdr's panes.
 */
const rowWorkspace = (spec: GroveSpec, r: GroveRow) =>
  r.workspace && spec.herdr === "wsl" ? scopedId(spec.id, r.workspace) : spec.herdr === "bridge" ? r.workspace : null;

/** A row's helpers, their panes named as the bridge knows them; "" where it shows no herdr of that grove. */
const rowHelpers = (spec: GroveSpec, r: GroveRow) =>
  r.helpers
    ? { helpers: r.helpers.map((h) => (spec.herdr === "bridge" || !h.pane ? h : spec.herdr === "wsl" ? { ...h, pane: scopedId(spec.id, h.pane) } : { ...h, pane: "", chat: false })) }
    : {};

/** A worktree on a grove's board, where an attachment may be saved. */
export interface BoardWorktree {
  spec: GroveSpec;
  repo: string;
  folder: string;
  path: string;
}

/** How often a board whose only news is the load's measurements is sent again. */
const LOAD_REFRESH_MS = 60000;

/** A load without what changes by itself: whether there is room, how many agents and why stay (a full machine's "why" counts its free memory). */
const steadyLoad = ({ at: _at, cpuPercent: _cpu, freeMemoryMB: _free, why, ...rest }: MachineLoad) => ({ ...rest, why: typeof why === "string" ? why.replace(/\d+/g, "#") : why });

const firstLine = (e: any) => String(e?.stderr || e?.message || e).trim().split("\n")[0];

export class Groves {
  readonly entries: Entry[];
  private listeners = new Set<(u: GroveUpdate) => void>();
  private stops: (() => void)[] = [];
  private lastJson = "";
  private lastShown = "";
  private sentAt = 0;
  private refreshMs: number;
  private herdrError: (id: string) => string;
  latest: GroveUpdate | null = null;

  constructor(specs: GroveSpec[], o: GrovesOptions = {}) {
    this.herdrError = o.herdrError ?? (() => "");
    this.refreshMs = o.refreshMs ?? LOAD_REFRESH_MS;
    this.entries = specs.map((spec) => {
      const run = o.run ? o.run(spec) : execGrove(spec.command);
      const board = new GroveBoard({ run, localMs: o.localMs, fullMs: o.fullMs });
      const plugins = new GrovePlugins(o.runPlugin ? o.runPlugin(spec) : execPlugin(pluginPrefix(spec)), () => this.republish(), o.pluginMs);
      return { spec, run, board, actions: new GroveActions(run, board, o.gh ?? execGh, o.jira ?? null, o.http ?? fetch), stream: o.stream ? o.stream(spec) : spawnGrove(spec.command), latest: null, ownName: "", self: null, plugins };
    });
  }

  get multi() {
    return this.entries.length > 1;
  }

  /** A grove's display name: its own (the board's `grove` object), else the configured one, else its id. */
  nameOf(e: Entry) {
    return e.ownName || e.spec.name || e.spec.id;
  }

  info(): GroveInfo[] {
    return this.entries.map((e) => ({
      id: e.spec.id,
      name: this.nameOf(e),
      color: e.spec.color,
      herdr: e.spec.herdr !== "none",
      herdrError: e.spec.herdr === "wsl" ? this.herdrError(e.spec.id) : "",
      error: e.latest && "error" in e.latest ? e.latest.error : "",
      read: !!e.latest && "board" in e.latest,
      unsupported: this.unsupported(e),
      features: e.self?.features ?? ASSUMED,
      version: e.self?.version ?? "",
      contracts: e.self?.contracts ?? null,
      // Only a grove that declares plugins says anything of them: one without looks as before.
      ...(e.plugins.any && !this.unsupported(e) ? { plugins: e.plugins.view() } : {}),
    }));
  }

  private unsupported(e: Entry) {
    return !!e.latest && "error" in e.latest && !!e.latest.unsupported;
  }

  /** Why a grove has no epics ("" when it has them, or doesn't say), for a refusal. */
  epicsWhy(e: Entry): string {
    const f = e.self?.features.epics;
    if (!f || f.available) return "";
    return `Epics aren't available ${this.multi ? `in ${this.nameOf(e)}` : "here"}: ${f.why}`;
  }

  /** Why a grove can't hand work over or take it ("" when it can), for a refusal. */
  handoffWhy(e: Entry): string {
    const f = (e.self?.features ?? ASSUMED).handoff;
    if (f.available) return "";
    return `Continuing work on another machine isn't available ${this.multi ? `in ${this.nameOf(e)}` : "here"}: ${f.why}`;
  }

  /** The grove an ask is for: the one named, or the only one. Otherwise the reason it can't be picked. */
  pick(id: unknown): Entry | string {
    if (typeof id === "string" && id) return this.entries.find((e) => e.spec.id === id) ?? "That grove isn't one this bridge serves.";
    if (!this.multi) return this.entries[0];
    return "Which grove? This bridge serves more than one.";
  }

  /** Polls every grove while someone watches; each change is sent merged. */
  subscribe(fn: (u: GroveUpdate) => void): () => void {
    this.listeners.add(fn);
    if (this.latest) fn(this.latest);
    if (this.listeners.size === 1) {
      this.stops = this.entries.map((e) =>
        e.board.subscribe((u) => {
          this.note(e, u);
          // Plugins are read with the board, only while a phone watches (never for notifications).
          e.plugins.declare(this.unsupported(e) ? [] : (e.self?.plugins ?? []));
          e.plugins.poll();
          this.publish();
        }),
      );
    }
    return () => {
      this.listeners.delete(fn);
      if (this.listeners.size) return;
      for (const s of this.stops) s();
      this.stops = [];
    };
  }

  /** A grove's latest read, and who it says it is. */
  private note(e: Entry, u: BoardUpdate) {
    e.latest = u;
    if ("board" in u) e.self = u.board.self;
    const name = "board" in u ? u.board.groveName : u.groveName;
    if (name) e.ownName = name;
  }

  /**
   * Every grove's board, read in the background (for notifications): each update with
   * its grove. While no phone watches, each grove is read fully every fullMs, and a grove
   * whose herdr the bridge doesn't show (`herdr: false`) also locally every localMs (0 for
   * never), because grove's read is then the only way its agents are seen.
   */
  watch(fn: (spec: GroveSpec, u: BoardUpdate) => void, every: { fullMs: number; localMs: number }): () => void {
    const stops = this.entries.map((e) =>
      e.board.watch(
        (u) => {
          this.note(e, u);
          fn(e.spec, u);
        },
        { fullMs: every.fullMs, localMs: e.spec.herdr === "none" ? every.localMs : 0 },
      ),
    );
    return () => stops.forEach((s) => s());
  }

  refresh() {
    // Someone asked: the next read is sent even if only the load moved.
    this.lastJson = "";
    this.sentAt = 0;
    for (const e of this.entries) {
      e.board.refresh();
      e.plugins.poll(true);
    }
  }

  /** Every readable grove's board as one: rows tagged with their grove, ids unique across groves. */
  merge(): GroveUpdate {
    const groves = this.info();
    const read = this.entries.filter((e) => e.latest && "board" in e.latest);
    if (!read.length) {
      const failed = this.entries.filter((e) => e.latest && "error" in e.latest);
      // Nothing to draw yet: no message until one grove answers, an error once all have failed.
      if (failed.length < this.entries.length) return { groves, board: null };
      const error = this.multi ? failed.map((e) => `${this.nameOf(e)}: ${(e.latest as { error: string }).error}`).join(" ") : (failed[0].latest as { error: string }).error;
      return { groves, board: null, error };
    }
    const docs = read.map((e) => ({ e, doc: (e.latest as { board: GroveBoardDoc }).board }));
    const seen = new Set<string>();
    const once = <T extends { url: string }>(x: T) => !x.url || (!seen.has(x.url) && !!seen.add(x.url));
    const label = (e: Entry, note: string) => (this.multi ? `${this.nameOf(e)}: ${note}` : note);
    const rows = docs.flatMap(({ e, doc }) =>
      doc.rows.map((r) => ({
        ...r,
        id: `${e.spec.id}\0${r.id}`,
        grove: e.spec.id,
        workspace: rowWorkspace(e.spec, r),
        ...rowHelpers(e.spec, r),
        ...this.rowPlugins(e, r),
      })),
    );
    // Review requests and my PRs come from GitHub, the same account in every grove: each once.
    const reviews: (GroveReview & { grove: string })[] = docs.flatMap(({ e, doc }) => doc.reviews.map((p) => ({ ...p, grove: e.spec.id }))).filter(once);
    seen.clear();
    const mine: (GroveMine & { grove: string })[] = docs.flatMap(({ e, doc }) => doc.mine.map((p) => ({ ...p, grove: e.spec.id }))).filter(once);
    seen.clear();
    const botSkipped: (GroveBotSkipped & { grove: string })[] = docs.flatMap(({ e, doc }) => (doc.botSkipped ?? []).map((p) => ({ ...p, grove: e.spec.id }))).filter(once);
    const first = docs[0].doc;
    return {
      groves,
      board: {
        groveName: this.multi ? "" : first.groveName,
        at: Math.max(...docs.map((d) => d.doc.at)),
        remote: docs.some((d) => d.doc.remote),
        herdr: docs.every((d) => d.doc.herdr),
        rows,
        reviews,
        mine,
        ...(botSkipped.length ? { botSkipped } : {}),
        notes: docs.flatMap(({ e, doc }) => doc.notes.map((n) => label(e, n))),
        // One machine, whatever groves it runs: the first grove that says what its load is.
        ...(docs.find((d) => d.doc.load)?.doc.load ? { load: docs.find((d) => d.doc.load)!.doc.load } : {}),
      },
    };
  }

  /** A row's plugins (`<repo>/<folder>` in their status), only when one says something of it. */
  private rowPlugins(e: Entry, r: GroveRow): { plugins?: RowPlugin[] } {
    if (!e.plugins.any) return {};
    const p = e.plugins.rowFor(`${r.repo}/${r.folder}`);
    return p.length ? { plugins: p } : {};
  }

  /**
   * Runs a plugin's action in the grove it names: only an action the plugin's latest status
   * declared, for a row on that grove's board when it is a row's, with its args checked.
   */
  async pluginDo(m: any): Promise<PluginResult> {
    const e = this.pick(m?.grove);
    if (typeof e === "string") return { ok: false, message: e, url: "" };
    if (this.unsupported(e)) return { ok: false, message: (e.latest as { error: string }).error, url: "" };
    const rows = e.latest && "board" in e.latest ? e.latest.board.rows : [];
    return e.plugins.perform(m ?? {}, (key) => rows.some((r) => `${r.repo}/${r.folder}` === key));
  }

  /**
   * The worktree a request names, only when it is on its grove's board: by `grove`, `repo`
   * and `folder`, as grove.do names a row, or by the herdr workspace of a pane (`workspace`).
   * The board read last is used; with none read yet, it is read once now.
   */
  async worktree(m: { grove?: unknown; repo?: unknown; folder?: unknown; workspace?: string }): Promise<BoardWorktree | string> {
    const rowsOf = async (e: Entry) => {
      const u = e.board.latest ?? (await e.board.current());
      return u && "board" in u ? u.board.rows : [];
    };
    if (m.workspace !== undefined) {
      for (const e of this.entries) {
        const r = m.workspace ? (await rowsOf(e)).find((x) => rowWorkspace(e.spec, x) === m.workspace) : undefined;
        if (r?.path) return { spec: e.spec, repo: r.repo, folder: r.folder, path: r.path };
      }
      return "That pane isn't in a worktree on the board.";
    }
    const e = this.pick(m.grove);
    if (typeof e === "string") return e;
    const r = (await rowsOf(e)).find((x) => x.repo === m.repo && x.folder === m.folder);
    if (!r || !r.path) return "That worktree isn't on the board.";
    return { spec: e.spec, repo: r.repo, folder: r.folder, path: r.path };
  }

  /** The path of every worktree on the groves' latest boards, read from each grove's own last read (so background reads count); null until one has been read. */
  worktreePaths(): string[] | null {
    const read = this.entries.filter((e) => e.latest && "board" in e.latest);
    if (!read.length) return null;
    return read.flatMap((e) => (e.latest as { board: GroveBoardDoc }).board.rows.map((r) => r.path).filter(Boolean));
  }

  /** Sends the groves again, as when a grove's own herdr comes or goes. */
  republish() {
    if (this.listeners.size) this.publish();
  }

  private publish() {
    const u = this.merge();
    const json = JSON.stringify(u.board ? { ...u, board: { ...u.board, at: 0 } } : u);
    if (json === this.lastJson) return;
    if (!u.board && !u.error) {
      this.lastJson = json;
      return; // nothing to show yet
    }
    this.latest = u;
    // The load's measurements differ on every read and no screen shows them: on their own
    // they are sent only now and then, for another machine's grove deciding where to start.
    const shown = u.board?.load ? JSON.stringify({ ...u, board: { ...u.board, at: 0, load: steadyLoad(u.board.load) } }) : json;
    const now = Date.now();
    if (shown === this.lastShown && now - this.sentAt < this.refreshMs) return;
    this.lastJson = json;
    this.lastShown = shown;
    this.sentAt = now;
    for (const fn of this.listeners) fn(u);
  }

  /** Runs an action in the grove it names. Clean up with no grove named cleans up in every grove. */
  async perform(m: any): Promise<ActionResult> {
    if (m?.action === "prune" && !m.grove && this.multi) {
      const out: string[] = [];
      let ok = true;
      for (const e of this.entries) {
        const r = await e.actions.perform({ action: "prune" });
        ok &&= r.ok;
        out.push(`${this.nameOf(e)}: ${r.out}`);
      }
      return { ok, out: out.join("\n") };
    }
    const e = this.pick(m?.grove);
    if (typeof e === "string") return { ok: false, out: e };
    if (this.unsupported(e)) return { ok: false, out: (e.latest as { error: string }).error };
    // grove would refuse too; its own word on what it can do is said before anything runs.
    if (/^epic-/.test(String(m?.action)) && this.epicsWhy(e)) return { ok: false, out: this.epicsWhy(e) };
    if ((m?.action === "handoff" || m?.action === "continue") && this.handoffWhy(e)) return { ok: false, out: this.handoffWhy(e) };
    return e.actions.perform(m);
  }

  private tasksRunning = 0;

  /**
   * `task.run`: a repo's task on a commit of its origin, run by this grove for a linked
   * machine. Everything it says goes to emit (task.out, task.file, then one task.end); the
   * returned function stops it (the connection closed). Refusals are a task.end, nothing run.
   */
  startTask(m: any, emit: (msg: object) => void): () => void {
    const refuse = (message: string) => {
      emit({ t: "task.end", id: m?.id, ok: false, message });
      return () => {};
    };
    const e = this.pick(m?.grove);
    if (typeof e === "string") return refuse(e);
    if (this.unsupported(e)) return refuse((e.latest as { error: string }).error);
    const plan = planTask(m);
    if (typeof plan === "string") return refuse(plan);
    if (this.tasksRunning >= MAX_RUNNING) return refuse(`${this.nameOf(e)} is running ${MAX_RUNNING} tasks for linked machines already: try again when one ends.`);
    this.tasksRunning++;
    let held = true;
    const release = () => {
      if (held) this.tasksRunning--;
      held = false;
    };
    let stop = () => {};
    let gone = false;
    void e.actions.knownRepos().then(
      (known) => {
        if (gone) return;
        if (!known.has(m.repo)) {
          release();
          refuse("Unknown repo.");
          return;
        }
        stop = streamTask(m.id, e.stream, plan.args, (msg) => {
          if ((msg as { t: string }).t === "task.end") release();
          emit(msg);
        });
      },
      (err) => {
        release();
        refuse(`grove policy failed: ${firstLine(err)}`);
      },
    );
    return () => {
      gone = true;
      release();
      stop();
    };
  }

  private chosen(id: unknown): Entry[] | string {
    if (typeof id === "string" && id) {
      const e = this.pick(id);
      return typeof e === "string" ? e : [e];
    }
    return this.entries;
  }

  /** Each grove's repos (from its grove policy), tagged with the grove; a grove that fails says why. */
  async repos(force: boolean, grove?: unknown): Promise<{ repos: (RepoRow & { grove: string })[]; errors: string[] }> {
    const entries = this.chosen(grove);
    if (typeof entries === "string") return { repos: [], errors: [entries] };
    const parts = await Promise.all(
      entries.map(async (e) => {
        if (this.unsupported(e)) return { repos: [], error: `${this.multi ? this.nameOf(e) + ": " : ""}${(e.latest as { error: string }).error}` };
        try {
          return { repos: (await e.actions.repos(force)).map((r) => ({ ...r, grove: e.spec.id })), error: "" };
        } catch (err) {
          return { repos: [], error: `${this.multi ? this.nameOf(e) + ": " : ""}grove policy failed: ${firstLine(err)}` };
        }
      }),
    );
    return { repos: parts.flatMap((p) => p.repos), errors: parts.map((p) => p.error).filter(Boolean) };
  }

  /** Open tickets of each grove's tracked repos, tagged with the grove. The same repo in two groves lists its tickets under each. */
  async tickets(force: boolean, grove?: unknown): Promise<{ repos: { grove: string; name: string }[]; tickets: (TicketRow & { grove: string })[]; errors: string[] }> {
    const entries = this.chosen(grove);
    if (typeof entries === "string") return { repos: [], tickets: [], errors: [entries] };
    const parts = await Promise.all(
      entries.map(async (e) => {
        const label = (s: string) => (this.multi ? `${this.nameOf(e)}: ${s}` : s);
        if (this.unsupported(e)) return { repos: [], tickets: [], errors: [label((e.latest as { error: string }).error)] };
        try {
          const repos = (await e.actions.repos()).map((r) => ({ grove: e.spec.id, name: r.name }));
          const t = await e.actions.tickets(force);
          return { repos, tickets: t.tickets.map((x) => ({ ...x, grove: e.spec.id })), errors: t.errors.map(label) };
        } catch (err) {
          return { repos: [], tickets: [], errors: [label(firstLine(err))] };
        }
      }),
    );
    const tickets = parts.flatMap((p) => p.tickets).sort((a, b) => (a.updatedAt < b.updatedAt ? 1 : -1));
    return { repos: parts.flatMap((p) => p.repos), tickets, errors: parts.flatMap((p) => p.errors) };
  }

  /** The moves between agents and accounts, from one grove. A grove without `grove timeline` says so. */
  async timeline(grove: unknown): Promise<SwitchThread[]> {
    const e = this.pick(grove);
    if (typeof e === "string") throw new Error(e);
    if (this.unsupported(e)) throw new Error((e.latest as { error: string }).error);
    return e.actions.timeline();
  }

  /** An epic's plan, from the grove whose board shows it. */
  async epic(grove: unknown, key: string, maxAgeMs: number): Promise<EpicPlan> {
    const e = this.pick(grove);
    if (typeof e === "string") throw new Error(e);
    if (this.epicsWhy(e)) throw new Error(this.epicsWhy(e));
    return e.actions.epic(key, maxAgeMs);
  }
}
