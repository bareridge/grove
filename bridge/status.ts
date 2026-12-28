// What Claude Code's status line reports (plan limits, cost, context window).
// Claude Code only hands this to a statusLine command, so scripts/statusline.ts
// saves it here and the bridge reads it back for the phone.
import { createHash } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

export interface Limit {
  /** 0 to 100. */
  pct: number;
  /** Unix seconds. */
  resetsAt?: number;
}

export interface LiveStatus {
  /** When the status line last ran (ms). */
  at: number;
  model?: string;
  modelName?: string;
  costUsd?: number;
  context?: { size?: number; pct?: number | null };
  /** A session that ran through an account's own command (a gateway): the plan limits are the person's own account's, not its. */
  gateway?: boolean;
  limits: { fiveHour?: Limit; sevenDay?: Limit; spend?: Limit & { usedUsd?: number; limitUsd?: number; period?: string } };
}

export const statusDir = (env: Record<string, string | undefined> = process.env) =>
  env.GM_STATUS_DIR || join(env.HOME || homedir(), ".cache", "grove-mobile", "status");

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
const limit = (v: any): Limit | undefined => {
  const pct = num(v?.used_percentage ?? v?.pct);
  return pct === undefined ? undefined : { pct: Math.max(0, Math.min(100, pct)), resetsAt: num(v?.resets_at ?? v?.resetsAt) };
};

/** Pulls the parts the phone shows out of the status line's JSON. */
export function summarize(input: any, now = Date.now()): LiveStatus {
  const sp = input?.rate_limits?.spend_limit;
  const spend = limit(sp);
  return {
    at: now,
    model: typeof input?.model?.id === "string" ? input.model.id : undefined,
    modelName: typeof input?.model?.display_name === "string" ? input.model.display_name : undefined,
    costUsd: num(input?.cost?.total_cost_usd),
    context: input?.context_window ? { size: num(input.context_window.context_window_size), pct: num(input.context_window.used_percentage) ?? null } : undefined,
    limits: {
      fiveHour: limit(input?.rate_limits?.five_hour),
      sevenDay: limit(input?.rate_limits?.seven_day),
      spend: spend ? { ...spend, usedUsd: num(sp?.used_usd), limitUsd: num(sp?.limit_usd), period: typeof sp?.period === "string" ? sp.period : undefined } : undefined,
    },
  };
}

const SESSION = /^[A-Za-z0-9_-]{4,100}$/;

async function writeAtomic(path: string, data: unknown) {
  const tmp = `${path}.${process.pid}.tmp`;
  await writeFile(tmp, JSON.stringify(data), { mode: 0o600 });
  await rename(tmp, path);
}

/** One account's plan limit windows, the same shape for every agent. */
export interface AccountLimits {
  /** When the status line reported them (ms). */
  at: number;
  windows: { id: string; pct: number; resetsAt?: number; usedUsd?: number; limitUsd?: number; period?: string }[];
}

const limitsFile = (dir: string, configDir: string) => join(dir, `limits-${createHash("sha256").update(resolve(configDir)).digest("hex").slice(0, 16)}.json`);
/** Where agy's status line saves its quota: in the state folder, which is the account's own. */
export const AGY_QUOTA_FILE = "grove-quota.json";

const windows = (list: any): AccountLimits["windows"] =>
  Array.isArray(list) ? list.filter((w) => typeof w?.id === "string" && num(w.pct) !== undefined) : [];

async function readLimits(path: string): Promise<AccountLimits | undefined> {
  const j = await readJson(path);
  const list = windows(j?.windows);
  return list.length ? { at: num(j.at) ?? 0, windows: list } : undefined;
}

/** The limits of the Claude Code whose config folder this is. */
export const readAccountLimits = (dir: string, configDir: string) => readLimits(limitsFile(dir, configDir));
/** The limits of the agy whose state folder this is. */
export const readAgyQuota = (root: string) => readLimits(join(root, AGY_QUOTA_FILE));

/** agy's status line `quota`: a bucket id to {remaining_fraction, reset_time, disabled?}. */
export function agyQuota(input: any, now = Date.now()): AccountLimits {
  const buckets = input?.quota && typeof input.quota === "object" ? Object.entries<any>(input.quota) : [];
  return {
    at: now,
    windows: buckets.flatMap(([id, b]) => {
      const left = num(b?.remaining_fraction);
      if (left === undefined || b.disabled) return [];
      const reset = typeof b.reset_time === "string" ? Date.parse(b.reset_time) : NaN;
      const pct = Math.round((1 - Math.max(0, Math.min(1, left))) * 1000) / 10;
      return [{ id: id.slice(0, 80), pct, ...(Number.isFinite(reset) ? { resetsAt: Math.floor(reset / 1000) } : {}) }];
    }),
  };
}

export const saveAgyQuota = (root: string, limits: AccountLimits) => writeAtomic(join(root, AGY_QUOTA_FILE), limits);

export async function saveStatus(dir: string, sessionId: string | undefined, status: LiveStatus, configDir = process.env.CLAUDE_CONFIG_DIR || join(process.env.HOME || homedir(), ".claude")) {
  await mkdir(dir, { recursive: true, mode: 0o700 });
  // Plan limits belong to the account, so keep the latest where any chat can use them.
  if (status.limits.fiveHour || status.limits.sevenDay || status.limits.spend) {
    await writeAtomic(join(dir, "account.json"), status.limits);
    // And per config folder, so that the usage of several accounts shows each one's own.
    const list = Object.entries(status.limits).flatMap(([id, l]) => (l ? [{ id, ...l }] : []));
    await writeAtomic(limitsFile(dir, configDir), { at: status.at, windows: list } satisfies AccountLimits);
  }
  if (sessionId && SESSION.test(sessionId)) await writeAtomic(join(dir, `${sessionId}.json`), status);
}

async function readJson(path: string): Promise<any> {
  try {
    return JSON.parse(await readFile(path, "utf8"));
  } catch {
    return null;
  }
}

/** The session's status, with the account's plan limits filled in when the session has none. */
export async function readLive(dir: string, sessionId: string | undefined): Promise<LiveStatus | null> {
  const own = sessionId && SESSION.test(sessionId) ? await readJson(join(dir, `${sessionId}.json`)) : null;
  const account = await readJson(join(dir, "account.json"));
  if (!own && !account) return null;
  const status: LiveStatus = own && typeof own === "object" ? { limits: {}, ...own } : { at: 0, limits: {} };
  if (account && !status.gateway && !status.limits?.fiveHour && !status.limits?.sevenDay) status.limits = { ...account, ...status.limits };
  return status;
}
