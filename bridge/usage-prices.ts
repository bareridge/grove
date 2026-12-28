// API list prices, USD per million tokens, from https://platform.claude.com/docs/en/about-claude/pricing
// (checked 2026-12-13). A subscription isn't billed per token, so a cost here is "what
// the same tokens would cost on the API": an estimate. Cache writes use the 5-minute
// price (transcripts don't say which duration was used). Gemini's are from
// https://ai.google.dev/gemini-api/docs/pricing (checked 2026-12-27). A model with no entry is
// counted in tokens only, and listed as unpriced. GM_USAGE_PRICES names a JSON file of
// the same shape that adds to or replaces these.
import { readFileSync } from "node:fs";

export interface Price {
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
}
export type Prices = Record<string, Price>;

const p = (input: number, output: number, cacheRead: number, cacheWrite = input * 1.25): Price => ({ input, output, cacheRead, cacheWrite });

/** Keyed by the model id's start, with dots as dashes: "claude-opus-4-5" matches "claude-opus-4-5-20251101". */
export const PRICES: Prices = {
  "claude-fable-5-2": p(8, 40, 0.2, 10),
  "claude-mythos-5-2": p(8, 40, 0.2, 10),
  "claude-fable-5-1": p(10, 50, 0.25),
  "claude-mythos-5-1": p(10, 50, 0.25),
  "claude-fable-5": p(10, 50, 1),
  "claude-mythos-5": p(10, 50, 1),
  "claude-opus-5-5": p(4, 20, 0.2, 5),
  "claude-opus-5": p(5, 25, 0.5),
  "claude-opus-4-8": p(5, 25, 0.5),
  "claude-opus-4-7": p(5, 25, 0.5),
  "claude-opus-4-6": p(5, 25, 0.5),
  "claude-opus-4-5": p(5, 25, 0.5),
  "claude-opus-4-1": p(15, 75, 1.5),
  "claude-opus-4": p(15, 75, 1.5),
  "claude-sonnet-5-5": p(2, 10, 0.1, 2.5),
  "claude-sonnet-5": p(2, 10, 0.2, 2.5),
  "claude-sonnet-4": p(3, 15, 0.3),
  // Haiku 5.5 costs more for a prompt over 100k tokens; a per-day count can't tell, so this is the lower price.
  "claude-haiku-5-5": p(0.1, 0.5, 0.01),
  "claude-haiku-4-5": p(1, 5, 0.1),
  "gemini-4-carbon": p(4, 20, 0.2),
  "gemini-4-neon": p(3, 15, 0.15),
  "gemini-4-helium": p(1.5, 7.5, 0.075),
  "gemini-helium": p(1.5, 7.5, 0.075),
  "gemini-4-hydrogen": p(1.5, 7.5, 0.075),
};

let extra: Prices | undefined;
function fromFile(env: Record<string, string | undefined>): Prices {
  if (extra) return extra;
  extra = {};
  const path = env.GM_USAGE_PRICES;
  if (path) {
    try {
      const j = JSON.parse(readFileSync(path, "utf8"));
      for (const [k, v] of Object.entries<any>(j))
        if ([v?.input, v?.output, v?.cacheRead, v?.cacheWrite].every((n) => typeof n === "number" && n >= 0)) extra[k.toLowerCase()] = v;
    } catch {}
  }
  return extra;
}

/** The price for a model id, the longest matching prefix winning; undefined when unknown. */
export function priceFor(model: string, table?: Prices, env: Record<string, string | undefined> = process.env): Price | undefined {
  const id = (model.split("/").pop() ?? "").toLowerCase().replace(/\./g, "-");
  const all = table ?? { ...PRICES, ...fromFile(env) };
  const best = Object.keys(all)
    .filter((k) => id.startsWith(k))
    // "claude-opus-5" must not claim "claude-opus-5-5-…": the next character has to end the name or start a date.
    .filter((k) => id.length === k.length || id[k.length] === "-")
    .sort((a, b) => b.length - a.length)[0];
  return best ? all[best] : undefined;
}
