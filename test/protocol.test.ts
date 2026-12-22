// Keeps docs/bridge-protocol.md true: every message the bridge handles or sends, every
// grove action and every HTTP path in the bridge's code must be documented there, and
// everything documented there must still be in the code. The names are read from the
// code itself, so a PR that adds a message without documenting it goes red here.
//
// A Windows checkout has CRLF line endings (git's core.autocrlf), so every file is read
// with its line endings made "\n" first, and the parsers work line by line.
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const root = join(import.meta.dir, "..");
const lf = (text: string) => text.replace(/\r\n?/g, "\n");
const read = (rel: string) => lf(readFileSync(join(root, rel), "utf8"));

const all = (re: RegExp, text: string) => [...text.matchAll(re)].map((m) => m[1]);
const uniq = (xs: string[]) => [...new Set(xs)].sort();
const missing = (want: string[], have: string[]) => want.filter((x) => !have.includes(x));

interface Names {
  /** Messages to the bridge. */
  to: string[];
  /** Messages from the bridge. */
  from: string[];
  /** grove.do's actions. */
  actions: string[];
  /** HTTP paths other than "/". */
  paths: string[];
}

/** The bridge's code: server.ts, grove-actions.ts, groves.ts, and every file under bridge/ (for what it sends, and extensions' messages). */
interface Code {
  server: string;
  groveActions: string;
  groves: string;
  all: string[];
}

/** The quoted keys of an extension's `messages: {` or `http: {` table. */
function extensionKeys(text: string, table: string, keyRe: string): string[] {
  // "http: {" but not the end of "guestHttp: {".
  const at = text.search(new RegExp(`(?<![A-Za-z])${table}: \\{`));
  if (at < 0) return [];
  // The table ends at the first line indented as shallowly as "messages:" / "http:" itself, closing it.
  const lines = text.slice(at).split("\n");
  const indent = (text.slice(text.lastIndexOf("\n", at) + 1, at).match(/^\s*/) ?? [""])[0].length;
  const body: string[] = [];
  for (const l of lines.slice(1)) {
    if (l.trim() && l.length - l.trimStart().length <= indent) break;
    body.push(l);
  }
  return all(new RegExp(`^\\s{${indent + 2}}"(${keyRe})":`, "gm"), body.join("\n"));
}

function codeNames(code: Code): Names {
  const server = lf(code.server);
  // The `case "..."` labels of the switch in handle(): what the bridge accepts.
  const start = server.indexOf("switch (m.t) {");
  const end = server.indexOf("default:", start);
  if (start < 0 || end < 0) throw new Error("can't find handle()'s switch (m.t) in bridge/server.ts: update this test");
  const ga = lf(code.groveActions);
  return {
    // Plus the keys of each extension's `messages: { "name": handler }` table.
    to: uniq([...all(/case "([^"]+)":/g, server.slice(start, end)), ...code.all.flatMap((f) => extensionKeys(lf(f), "messages", "[a-z][a-z.]*"))]),
    // Every `{ t: "..." }` the bridge builds, in any of its files.
    from: uniq(code.all.flatMap((f) => all(/\{\s*t:\s*"([^"]+)"/g, lf(f)))),
    // The cases and comparisons on m.action, and the epic steps' table.
    actions: uniq([...all(/case "([a-z][a-z-]*)":/g, ga), ...all(/action === "([a-z][a-z-]*)"/g, ga + lf(code.groves)), ...all(/^\s*"(epic-[a-z]+)":/gm, ga)]),
    // Core HTTP paths in server.ts, plus each extension's `http: { "/path": handler }` table (and `httpPrefix`, whose keys are prefixes).
    paths: uniq([...all(/url\.pathname === "(\/[^"]*)"/g, server), ...code.all.flatMap((f) => ["http", "guestHttp", "httpPrefix", "publicHttp"].flatMap((t) => extensionKeys(lf(f), t, "\\/[^\"\\s]*")))]).filter((p) => p !== "/"),
  };
}

function docNames(text: string): Names {
  const lines = lf(text).split("\n");
  const heading = (dir: "to" | "from") => new RegExp(`^### \`([^\`]+)\` \\(${dir} the bridge\\)\\s*$`);
  const pick = (re: RegExp, from = lines) => uniq(from.map((l) => re.exec(l)?.[1]).filter((x): x is string => !!x));
  // The table headed `| Action | Fields | Runs |`: its rows, down to the first line that isn't one.
  const top = lines.findIndex((l) => l.startsWith("| Action | Fields | Runs |"));
  if (top < 0) throw new Error('docs/bridge-protocol.md has no "| Action | Fields | Runs |" table');
  let bottom = top;
  while (bottom + 1 < lines.length && lines[bottom + 1].startsWith("|")) bottom++;
  return {
    to: pick(heading("to")),
    from: pick(heading("from")),
    actions: pick(/^\| `([a-z][a-z-]*)` \|/, lines.slice(top + 1, bottom + 1)),
    paths: pick(/^### `(?:GET|POST|PUT|DELETE) (\/[^`\s]*)`/).filter((p) => p !== "/"),
  };
}

const doc = read("docs/bridge-protocol.md");
const bridgeFiles = [...new Bun.Glob("**/*.ts").scanSync({ cwd: join(root, "bridge") })].map((f) => read(join("bridge", f)));
const code = codeNames({ server: read("bridge/server.ts"), groveActions: read("bridge/grove-actions.ts"), groves: read("bridge/groves.ts"), all: bridgeFiles });
const documented = docNames(doc);

describe("docs/bridge-protocol.md", () => {
  test("the code is read (these lists aren't empty by mistake)", () => {
    expect(code.to.length).toBeGreaterThan(10);
    expect(code.from.length).toBeGreaterThan(10);
    expect(code.actions.length).toBeGreaterThan(10);
    expect(code.paths.length).toBeGreaterThan(1);
  });

  test("reads the same names whatever the line endings (a Windows checkout has CRLF)", () => {
    const crlf = (s: string) => s.replace(/\n/g, "\r\n");
    expect(docNames(crlf(doc))).toEqual(documented);
    expect(docNames(doc.replace(/\n/g, "\r"))).toEqual(documented);
    const server = read("bridge/server.ts");
    const asCrlf = codeNames({ server: crlf(server), groveActions: crlf(read("bridge/grove-actions.ts")), groves: crlf(read("bridge/groves.ts")), all: bridgeFiles.map(crlf) });
    expect(asCrlf).toEqual(code);
  });

  test("documents every message the bridge handles, as ### `name` (to the bridge)", () => {
    expect(missing(code.to, documented.to)).toEqual([]);
  });

  test("documents every message the bridge sends, as ### `name` (from the bridge)", () => {
    expect(missing(code.from, documented.from)).toEqual([]);
  });

  test("documents every grove.do action, as a row of the Action table", () => {
    expect(missing(code.actions, documented.actions)).toEqual([]);
  });

  test("documents every HTTP path, as ### `METHOD /path`", () => {
    expect(missing(code.paths, documented.paths)).toEqual([]);
  });

  test("documents nothing the code no longer has", () => {
    expect(missing(documented.to, code.to)).toEqual([]);
    expect(missing(documented.from, code.from)).toEqual([]);
    expect(missing(documented.actions, code.actions)).toEqual([]);
    expect(missing(documented.paths, code.paths)).toEqual([]);
  });
});
