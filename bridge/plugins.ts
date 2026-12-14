// Grove plugins (grove plugin contract 1, #57): programs a grove's pack declares, which add
// badges and links to worktree rows, a panel of their own, and actions. The grove engine
// only lists them (`grove info --json`, `features.plugins`: id, name, command, contract,
// available, why) and never runs one. The bridge does, per grove:
// - `<command> grove-plugin status --json`, polled while a phone watches the board;
// - `<command> grove-plugin action <id> --json [--row <repo>/<folder>] [--arg name=value]...`,
//   only for an action the latest status declared, its row on the grove's board and its
//   args checked against the declaration.
// Always with execFile (no shell) and a timeout. What a plugin prints is read the way the
// board is: the fields we know, each checked and trimmed, the rest ignored. Nothing here
// knows any particular plugin.
import { execFile } from "node:child_process";

/** The plugin contract this bridge speaks. */
export const PLUGIN_CONTRACT = 1;

/** One plugin as the grove declares it (`features.plugins`). */
export interface PluginDecl {
  id: string;
  name: string;
  command: string[];
  contract: number;
  /** The grove found command[0] on PATH. */
  available: boolean;
  why: string;
}

export type Tone = "info" | "attention" | "warn";
export interface PluginBadge {
  text: string;
  tone: Tone;
}
export interface PluginLink {
  label: string;
  url: string;
}
export interface PluginArg {
  name: string;
  label: string;
  type: "string" | "enum";
  options: string[];
  required: boolean;
}
export interface PluginAction {
  id: string;
  label: string;
  scope: "row" | "panel" | "global";
  /** Ask before running it, with this text; "" for no question. */
  confirm: string;
  args: PluginArg[];
}
export interface PluginItem {
  title: string;
  subtitle: string;
  url: string;
  /** Ids of declared actions (scope panel or global) offered on this item. */
  actions: string[];
}
export interface PluginPanel {
  title: string;
  items: PluginItem[];
}
/** `status --json`, trimmed. */
export interface PluginStatus {
  rows: Record<string, { badges: PluginBadge[]; links: PluginLink[] }>;
  panel: PluginPanel | null;
  actions: PluginAction[];
}

/** What a client is told about one plugin of a grove (`GroveInfo.plugins`). */
export interface PluginView {
  id: string;
  name: string;
  /** It can run here: the grove found it, and it speaks this bridge's contract. */
  available: boolean;
  /** Why not, when it isn't available. */
  why: string;
  /** Why its last status couldn't be read ("" when it could). */
  error: string;
  /** Its status has been read at least once. */
  read: boolean;
  panel: PluginPanel | null;
  actions: PluginAction[];
}

/** One plugin's part of a worktree row (`GroveRow.plugins`). */
export interface RowPlugin {
  id: string;
  name: string;
  badges: PluginBadge[];
  links: PluginLink[];
}

export interface PluginResult {
  ok: boolean;
  message: string;
  url: string;
}

export type RunPlugin = (argv: string[], timeoutMs: number) => Promise<string>;

const ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const str = (v: unknown, max: number) => (typeof v === "string" ? v.replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, max) : "");
const httpUrl = (v: unknown) => {
  const s = typeof v === "string" ? v.trim() : "";
  if (s.length > 2000) return "";
  try {
    const u = new URL(s);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
  } catch {
    return "";
  }
};
const list = (v: unknown, max: number): unknown[] => (Array.isArray(v) ? v.slice(0, max) : []);
const obj = (v: unknown): Record<string, any> | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, any>) : null);

/** `features.plugins` from a grove's `grove` object: the well-formed entries, each id once. */
export function slimPlugins(v: unknown): PluginDecl[] {
  const seen = new Set<string>();
  const out: PluginDecl[] = [];
  for (const p of list(v, 20)) {
    const o = obj(p);
    if (!o || typeof o.id !== "string" || !ID.test(o.id) || seen.has(o.id)) continue;
    seen.add(o.id);
    const command = Array.isArray(o.command) && o.command.length && o.command.every((c: unknown) => typeof c === "string" && c !== "") ? (o.command as string[]).slice(0, 20) : [];
    out.push({
      id: o.id,
      name: str(o.name, 40) || o.id,
      command,
      contract: typeof o.contract === "number" ? o.contract : 0,
      available: o.available === true,
      why: str(o.why, 300),
    });
  }
  return out;
}

/** Why a declared plugin can't run here, or "" when it can. */
export function unusable(d: PluginDecl): string {
  if (!d.available) return d.why || `${d.name} isn't installed on this machine`;
  if (!d.command.length) return `the grove gives no command for ${d.name}`;
  if (d.contract !== PLUGIN_CONTRACT) return `${d.name} speaks plugin contract ${d.contract || "(none)"}, and this app reads contract ${PLUGIN_CONTRACT}: update one of them`;
  return "";
}

const TONES: Tone[] = ["info", "attention", "warn"];
const SCOPES = ["row", "panel", "global"] as const;

function slimAction(a: unknown): PluginAction | null {
  const o = obj(a);
  if (!o || typeof o.id !== "string" || !ID.test(o.id)) return null;
  const scope = SCOPES.find((s) => s === o.scope);
  if (!scope) return null;
  const names = new Set<string>();
  const args: PluginArg[] = [];
  for (const x of list(o.args, 10)) {
    const g = obj(x);
    if (!g || typeof g.name !== "string" || !ID.test(g.name) || names.has(g.name)) continue;
    names.add(g.name);
    const type = g.type === "enum" ? "enum" : "string";
    const options = type === "enum" ? [...new Set(list(g.options, 30).map((v) => str(v, 100)).filter(Boolean))] : [];
    if (type === "enum" && !options.length) continue;
    args.push({ name: g.name, label: str(g.label, 80) || g.name, type, options, required: g.required === true });
  }
  return { id: o.id, label: str(o.label, 60) || o.id, scope, confirm: str(o.confirm, 300), args };
}

/** `status --json`, read: the fields of contract 1, checked and trimmed; links only http(s). */
export function slimStatus(doc: unknown): PluginStatus {
  const o = obj(doc) ?? {};
  const actions: PluginAction[] = [];
  for (const a of list(o.actions, 30)) {
    const s = slimAction(a);
    if (s && !actions.some((x) => x.id === s.id)) actions.push(s);
  }
  const rows: PluginStatus["rows"] = {};
  const r = obj(o.rows) ?? {};
  for (const key of Object.keys(r).slice(0, 500)) {
    if (!/^[^/\s]+\/[^/\s]+$/.test(key) || key.length > 200) continue;
    const v = obj(r[key]);
    if (!v) continue;
    const badges = list(v.badges, 4)
      .map((b) => obj(b))
      .filter((b): b is Record<string, any> => !!b && !!str(b.text, 40))
      .map((b) => ({ text: str(b.text, 40), tone: TONES.find((t) => t === b.tone) ?? "info" }));
    const links = list(v.links, 6)
      .map((l) => obj(l))
      .filter((l): l is Record<string, any> => !!l && !!httpUrl(l.url))
      .map((l) => ({ label: str(l.label, 40) || "Open", url: httpUrl(l.url) }));
    if (badges.length || links.length) rows[key] = { badges, links };
  }
  const p = obj(o.panel);
  const offered = new Set(actions.filter((a) => a.scope !== "row").map((a) => a.id));
  const panel: PluginPanel | null = p
    ? {
        title: str(p.title, 60),
        items: list(p.items, 50)
          .map((i) => obj(i))
          .filter((i): i is Record<string, any> => !!i && !!str(i.title, 120))
          .map((i) => ({
            title: str(i.title, 120),
            subtitle: str(i.subtitle, 200),
            url: httpUrl(i.url),
            actions: [...new Set(list(i.actions, 10).filter((a): a is string => typeof a === "string" && offered.has(a)))],
          })),
      }
    : null;
  return { rows, panel, actions };
}

/**
 * An action as asked, checked against what the plugin declared: the argv after the plugin's
 * command, or why it is refused. `onBoard` says whether a row key is a worktree on the grove's board.
 */
export function checkAction(status: PluginStatus, ask: { action?: unknown; row?: unknown; args?: unknown }, onBoard: (row: string) => boolean): { argv: string[] } | { why: string } {
  const a = status.actions.find((x) => x.id === ask.action);
  if (!a) return { why: "The plugin doesn't offer that action (any more)." };
  const argv = ["grove-plugin", "action", a.id, "--json"];
  if (a.scope === "row") {
    if (typeof ask.row !== "string" || !ask.row) return { why: `${a.label} is for a worktree: say which.` };
    if (!onBoard(ask.row)) return { why: "That worktree isn't on the board." };
    argv.push("--row", ask.row);
  } else if (ask.row !== undefined && ask.row !== null && ask.row !== "") return { why: `${a.label} isn't for a worktree.` };
  const given = ask.args === undefined || ask.args === null ? {} : obj(ask.args);
  if (!given) return { why: "args is an object of name: value." };
  for (const name of Object.keys(given)) if (!a.args.some((x) => x.name === name)) return { why: `${a.label} takes no ${name}.` };
  for (const x of a.args) {
    const v = given[x.name];
    if (v === undefined || v === null || v === "") {
      if (x.required) return { why: `${x.label} is needed.` };
      continue;
    }
    if (typeof v !== "string") return { why: `${x.label} must be text.` };
    if (v.length > 2000 || v.includes("\0")) return { why: `${x.label} is too long.` };
    if (x.type === "enum" && !x.options.includes(v)) return { why: `${x.label} must be one of: ${x.options.join(", ")}.` };
    argv.push("--arg", `${x.name}=${v}`);
  }
  return { argv };
}

/** The plugin's own `{error, message}` on stdout when it failed and printed one, shown as it is; else "". */
function ownWords(e: any): string {
  try {
    const d = obj(JSON.parse(String(e?.stdout ?? "")));
    return (d && (str(d.message, 1000) || str(d.error, 200))) || "";
  } catch {
    return "";
  }
}

/** Why running a plugin failed: its own words, else the error's first line. */
function failure(e: any): string {
  const own = ownWords(e);
  if (own) return own;
  if (e?.code === "ENOENT") return "its command isn't installed on this machine";
  if (e?.killed || e?.signal === "SIGTERM") return "it took too long to answer";
  return String(e?.stderr || e?.message || e).trim().split("\n")[0].slice(0, 300) || "it failed";
}

/**
 * Runs a plugin: `prefix` (the program and arguments that start it where the grove is, like
 * WSL's `wsl.exe ... bash -lc 'exec "$@"'`), then its command and the contract's arguments.
 * No shell on our side; stdin is closed (wsl.exe waits for it).
 */
export function execPlugin(prefix: string[] = []): RunPlugin {
  return (argv, timeoutMs) =>
    new Promise((resolve, reject) => {
      const [bin, ...rest] = [...prefix, ...argv];
      const child = execFile(bin, rest, { timeout: timeoutMs, maxBuffer: 2 * 1024 * 1024 }, (err, stdout, stderr) => (err ? reject(Object.assign(err, { stdout, stderr })) : resolve(stdout)));
      child.stdin?.end();
    });
}

/** How long a status or an action may take: the contract says under 5 s; WSL adds its start. */
const STATUS_MS = 8000;
const ACTION_MS = 15000;

interface State {
  status: PluginStatus | null;
  error: string;
  at: number;
  busy: boolean;
}

/**
 * One grove's plugins: what it declares, each one's latest status, and its actions. `poll`
 * reads each usable plugin's status at most every `everyMs` (sooner when forced), one read
 * per plugin at a time; `onChange` is called after each read.
 */
export class GrovePlugins {
  private decls: PluginDecl[] = [];
  private states = new Map<string, State>();

  constructor(
    private run: RunPlugin,
    private onChange: () => void,
    private everyMs = 15000,
  ) {}

  get any() {
    return this.decls.length > 0;
  }

  /** The grove's latest list; a plugin no longer listed is forgotten. */
  declare(decls: PluginDecl[]) {
    this.decls = decls;
    for (const id of [...this.states.keys()]) if (!decls.some((d) => d.id === id && !unusable(d))) this.states.delete(id);
  }

  poll(force = false) {
    const now = Date.now();
    for (const d of this.decls) {
      if (unusable(d)) continue;
      const s = this.states.get(d.id) ?? { status: null, error: "", at: 0, busy: false };
      this.states.set(d.id, s);
      if (s.busy || (!force && now - s.at < this.everyMs)) continue;
      s.busy = true;
      s.at = now;
      void this.run([...d.command, "grove-plugin", "status", "--json"], STATUS_MS)
        .then((out) => {
          s.status = slimStatus(JSON.parse(out));
          s.error = "";
        })
        .catch((e) => {
          // The last good status stays shown, under the reason the new one failed.
          s.error = e instanceof SyntaxError ? `${d.name} answered with something that isn't JSON` : `${d.name}: ${failure(e)}`;
        })
        .finally(() => {
          s.busy = false;
          this.onChange();
        });
    }
  }

  view(): PluginView[] {
    return this.decls.map((d) => {
      const why = unusable(d);
      const s = this.states.get(d.id);
      return { id: d.id, name: d.name, available: !why, why, error: why ? "" : (s?.error ?? ""), read: !!s?.status, panel: why ? null : (s?.status?.panel ?? null), actions: why ? [] : (s?.status?.actions ?? []) };
    });
  }

  /** Every usable plugin's badges and links for one row (`<repo>/<folder>`), in declared order. */
  rowFor(key: string): RowPlugin[] {
    const out: RowPlugin[] = [];
    for (const d of this.decls) {
      const r = this.states.get(d.id)?.status?.rows[key];
      if (r && !unusable(d)) out.push({ id: d.id, name: d.name, badges: r.badges, links: r.links });
    }
    return out;
  }

  /** Runs one declared action, checked; its status is read again afterwards. */
  async perform(ask: { plugin?: unknown; action?: unknown; row?: unknown; args?: unknown }, onBoard: (row: string) => boolean): Promise<PluginResult> {
    const d = this.decls.find((x) => x.id === ask.plugin);
    if (!d) return { ok: false, message: "That plugin isn't one this grove has.", url: "" };
    const why = unusable(d);
    if (why) return { ok: false, message: `${d.name} isn't available: ${why}.`, url: "" };
    const status = this.states.get(d.id)?.status;
    if (!status) return { ok: false, message: `${d.name} hasn't said what it offers yet: try again in a moment.`, url: "" };
    const checked = checkAction(status, ask, onBoard);
    if ("why" in checked) return { ok: false, message: checked.why, url: "" };
    try {
      const out = obj(JSON.parse(await this.run([...d.command, ...checked.argv], ACTION_MS))) ?? {};
      const ok = out.ok === true;
      return { ok, message: str(out.message, 1000) || (ok ? "Done." : str(out.error, 200) || `${d.name} didn't do it.`), url: httpUrl(out.url) };
    } catch (e) {
      // A refusal the plugin printed is shown as it said it; anything else says which plugin failed.
      return { ok: false, message: e instanceof SyntaxError ? `${d.name} answered with something that isn't JSON.` : ownWords(e) || `${d.name}: ${failure(e)}`, url: "" };
    } finally {
      this.poll(true);
    }
  }
}
