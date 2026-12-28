// Where the configured accounts' agents keep their transcripts. An account with its own state
// folder (grove's "accounts") writes there and not in the person's own, and under bwrap the
// bridge, outside the sandbox, sees it nowhere else. grove says which folders these are
// (`grove account --json`): where config.json is and what an account defaults to are its rules.
import { isAbsolute } from "node:path";
import type { Groves } from "../groves";
import { wslHome, type HerdrHost } from "../herdrs";

export interface AccountFolders {
  /** Antigravity state folders, each in the place of ~/.gemini/antigravity-cli. */
  agy: string[];
  /** Claude Code config folders, each in the place of ~/.claude. */
  claude: string[];
  /** The account each of those folders belongs to, by folder. */
  names?: Record<string, string>;
}

/** grove is asked again after this long, so an account added while the bridge runs is found. */
export const ACCOUNTS_TTL_MS = 30_000;
const ASK_TIMEOUT_MS = 10_000;

export const noAccounts = (): AccountFolders => ({ agy: [], claude: [] });

/** Reads `grove account --json`; anything that isn't what it prints is no accounts. */
export function parseAccountFolders(out: string): AccountFolders {
  const folders = noAccounts();
  try {
    for (const a of JSON.parse(out).accounts) {
      const kind = a?.agent;
      if ((kind !== "agy" && kind !== "claude") || typeof a.state !== "string" || !isAbsolute(a.state)) continue;
      folders[kind as "agy" | "claude"].push(a.state);
      if (typeof a.name === "string" && a.name) (folders.names ??= {})[a.state] ??= a.name;
    }
  } catch {
    return noAccounts();
  }
  return folders;
}

const cache = new WeakMap<object, { at: number; folders: Promise<AccountFolders> }>();

/**
 * The account folders for one herdr's agents, as paths this process can read: the bridge's own
 * herdr has this machine's groves', a WSL herdr its grove's. None when grove has no accounts,
 * is too old to say, or can't read its config.
 */
export async function accountFolders(groves: Groves, host: Pick<HerdrHost, "id" | "relay">, now = Date.now()): Promise<AccountFolders> {
  const mine = groves.entries.filter((e) => (host.id ? e.spec.id === host.id : e.spec.herdr === "bridge" && e.spec.wsl === null));
  const each = await Promise.all(
    mine.map((e) => {
      let hit = cache.get(e);
      if (!hit || now - hit.at >= ACCOUNTS_TTL_MS) {
        const folders = Promise.resolve()
          .then(() => e.run(["account", "--json"], { timeoutMs: ASK_TIMEOUT_MS }))
          .then(parseAccountFolders, noAccounts);
        cache.set(e, (hit = { at: now, folders }));
      }
      return hit.folders;
    }),
  );
  const info = host.relay?.info;
  const readable = (p: string) => (info ? wslHome({ ...info, home: p }) : p);
  const names = Object.fromEntries(each.flatMap((f) => Object.entries(f.names ?? {})).map(([dir, name]) => [readable(dir), name]));
  return { agy: each.flatMap((f) => f.agy).map(readable), claude: each.flatMap((f) => f.claude).map(readable), ...(Object.keys(names).length ? { names } : {}) };
}
