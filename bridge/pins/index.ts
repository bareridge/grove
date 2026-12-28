// The pins extension: the pins and given names of this machine's agents, and how much each
// is used, shared by every phone and `grove tui`. grove keeps them (`grove pins`, in
// grove_pins.py); this only finds the grove an ask is for and passes it on, naming panes
// as the app does. Messages: docs/bridge-protocol.md ("Pins, names and the order by use").
import type { BridgeExtension, BridgeHost, Conn, ExtensionFactory } from "../extension";
import type { Groves } from "../groves";
import { scopedId } from "../herdrs";

type Entry = Groves["entries"][number];

/** One agent as a client knows it: its pane (when it was named by one), its worktree, and what is kept of it. */
export interface PinnedAgent {
  grove: string;
  pane?: string;
  repo: string;
  folder: string;
  name: string;
  pinned: boolean;
  use: number;
}

const MAX_ITEMS = 500;
/** Items per `grove pins import`: a command line has a length. */
const CHUNK = 50;
const NAME = 60;

const str = (v: unknown, max = 200) => (typeof v === "string" && v.length <= max ? v : "");
/** A repo or folder name grove can take as an argument: never one read as an option. */
const word = (v: unknown) => (str(v) && !str(v).startsWith("-") ? str(v) : "");

const agent = (grove: string, a: any, pane?: string): PinnedAgent => ({
  grove,
  ...(pane ? { pane } : {}),
  repo: str(a?.repo),
  folder: str(a?.folder),
  name: str(a?.name),
  pinned: a?.pinned === true,
  use: typeof a?.use === "number" && Number.isFinite(a.use) ? a.use : 0,
});

/** Why a grove command failed, in words for a person. */
function why(e: any) {
  const out = String(e?.stderr || e?.message || e).trim();
  if (/invalid choice: 'pins'/.test(out)) return "This grove is older than grove pins: update grove.";
  return out.split("\n").filter(Boolean).pop() ?? "grove pins failed";
}

async function run(e: Entry, args: string[]): Promise<any> {
  return JSON.parse(await e.run(["pins", ...args, "--json"]));
}

/** The pins extension, for startBridge's `extensions`. */
export function pins(): ExtensionFactory {
  return (host: BridgeHost): BridgeExtension => {
    const { groves, herdrs } = host;
    const label = (e: Entry, s: string) => (groves.multi ? `${groves.nameOf(e)}: ${s}` : s);
    /** The key a pane of this grove's herdr has on the bridge; null when the bridge doesn't show its panes. */
    const paneKey = (e: Entry, pane: string) => (e.spec.herdr === "none" ? null : scopedId(e.spec.herdr === "wsl" ? e.spec.id : "", pane));

    /** The grove a pane of the session belongs to, and the id its herdr knows it by. */
    const paneOwner = async (key: string): Promise<{ e: Entry; pane: string } | string> => {
      const found = herdrs.pane(key);
      if (!found) return "no such pane";
      const own = found.host.id || found.pane.grove;
      let e = own ? groves.entries.find((x) => x.spec.id === own) : undefined;
      if (!e) {
        const shared = groves.entries.filter((x) => x.spec.herdr === "bridge");
        const wt = shared.length > 1 ? await groves.worktree({ workspace: found.pane.workspace_id }) : "";
        e = typeof wt === "string" ? shared[0] : shared.find((x) => x.spec.id === wt.spec.id);
      }
      return e ? { e, pane: found.id } : "No grove keeps that pane.";
    };

    /** `grove pins pin|unpin|name|open` for the pane, or the worktree (grove, repo, folder), a message names. */
    const change = async (conn: Conn, m: any, action: string, extra: string[]) => {
      const reply = (r: Record<string, unknown>) => conn.send({ t: "pins.result", ...(m.id !== undefined ? { id: m.id } : {}), ...r });
      const no = (error: string) => reply({ ok: false, error });
      let e: Entry;
      let target: string[];
      let pane: string | undefined;
      if (str(m.pane)) {
        const o = await paneOwner(m.pane);
        if (typeof o === "string") return no(o);
        [e, target, pane] = [o.e, [`--pane=${o.pane}`], m.pane];
      } else {
        const picked = groves.pick(m.grove);
        if (typeof picked === "string") return no(picked);
        if (!word(m.repo) || !word(m.folder)) return no("Name a pane, or a repo and a folder.");
        [e, target] = [picked, [m.repo, m.folder]];
      }
      try {
        const out = await run(e, [action, ...target, ...extra]);
        reply({ ok: true, agent: agent(e.spec.id, out.agent, pane) });
      } catch (err) {
        no(label(e, why(err)));
      }
    };

    const get = async (conn: Conn, m: any) => {
      const picked = str(m.grove) ? groves.pick(m.grove) : null;
      const errors: string[] = typeof picked === "string" ? [picked] : [];
      const asked = picked === null ? groves.entries : typeof picked === "string" ? [] : [picked];
      const found = new Map<string, PinnedAgent>();
      await Promise.all(
        asked.map(async (e) => {
          try {
            const doc = await run(e, ["list"]);
            for (const a of Array.isArray(doc.agents) ? doc.agents : []) {
              const key = paneKey(e, str(a?.pane));
              // Two groves can share one herdr: the one with the pane's worktree knows it.
              if (key && str(a?.pane) && (!found.has(key) || a.repo)) found.set(key, agent(e.spec.id, a, key));
            }
          } catch (err) {
            errors.push(label(e, why(err)));
          }
        }),
      );
      conn.send({ t: "pins", ...(m.id !== undefined ? { id: m.id } : {}), agents: [...found.values()], errors });
    };

    const importBook = async (conn: Conn, m: any) => {
      const reply = (r: Record<string, unknown>) => conn.send({ t: "pins.result", ...(m.id !== undefined ? { id: m.id } : {}), ...r });
      if (!Array.isArray(m.items) || m.items.length > MAX_ITEMS) return reply({ ok: false, error: `items is a list of at most ${MAX_ITEMS}.` });
      const per = new Map<Entry, Record<string, unknown>[]>();
      const give = (e: Entry, item: Record<string, unknown>) => per.set(e, [...(per.get(e) ?? []), item]);
      for (const raw of m.items) {
        const session = str(raw?.session);
        const name = typeof raw?.name === "string" ? raw.name.trim().slice(0, NAME) : "";
        const item = { ...(session ? { session } : {}), ...(name ? { name } : {}), ...(raw?.pinned === true ? { pinned: true } : {}) };
        const key = str(raw?.pane) || (session ? (herdrs.view.panes.find((p) => p.session?.value === session)?.pane_id ?? "") : "");
        const owner = key ? await paneOwner(key) : "";
        if (typeof owner !== "string") give(owner.e, { ...item, pane: owner.pane });
        // Not on screen now: each grove keeps it, and the one that has it again shows it.
        else if (session || str(raw?.pane)) for (const e of groves.entries) give(e, { ...item, ...(str(raw?.pane) ? { pane: str(raw.pane) } : {}) });
      }
      const failed: string[] = [];
      for (const [e, items] of per) {
        try {
          for (let i = 0; i < items.length; i += CHUNK) await run(e, ["import", `--items=${JSON.stringify(items.slice(i, i + CHUNK))}`]);
        } catch (err) {
          failed.push(label(e, why(err)));
        }
      }
      reply(failed.length ? { ok: false, error: failed.join(" ") } : { ok: true });
    };

    const guard = (fn: (conn: Conn, m: any) => unknown) => async (conn: Conn, m: any) => {
      try {
        await fn(conn, m ?? {});
      } catch (e) {
        conn.send({ t: "pins.result", ...(m?.id !== undefined ? { id: m.id } : {}), ok: false, error: why(e) });
      }
    };

    return {
      name: "pins",
      messages: {
        "pins.get": guard(get),
        "pins.pin": guard((conn, m) => change(conn, m, m.pinned === false ? "unpin" : "pin", [])),
        "pins.name": guard((conn, m) => change(conn, m, "name", [`--name=${typeof m.name === "string" ? m.name.slice(0, NAME) : ""}`])),
        "pins.open": guard((conn, m) => change(conn, m, "open", [])),
        "pins.import": guard(importBook),
      },
    };
  };
}
