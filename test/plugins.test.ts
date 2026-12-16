import { describe, expect, test } from "bun:test";
import { chmodSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { RunGrove } from "../bridge/grove";
import { slimSelf } from "../bridge/grove";
import { Groves, parseGroves, pluginPrefix, type GroveSpec, type GroveUpdate } from "../bridge/groves";
import { checkAction, execPlugin, slimPlugins, slimStatus, unusable, type RunPlugin } from "../bridge/plugins";
import { GROVE_DOC, GROVE_DOC_B } from "./grove-fixture";
import { GROVE_DOC_PLUGINS, NOTES_OK, NOTES_REFUSED, NOTES_STATUS, PLUGINS_DECLARED } from "./plugin-fixture";

const SPECS: GroveSpec[] = parseGroves([
  { id: "a", name: "Desk" },
  { id: "b", name: "Box", wsl: true },
]);

/**
 * Two groves: "a" declares plugins (or not, with `plain`), "b" never does. Plugin runs are
 * recorded with their grove; `answer` decides what a plugin prints for an action.
 */
function setup(o: { plain?: boolean; answer?: (argv: string[]) => Promise<string> } = {}) {
  const runs: { grove: string; argv: string[] }[] = [];
  const run = (spec: GroveSpec): RunGrove => async (args) => {
    if (args[0] === "board") return JSON.stringify(spec.id === "a" ? (o.plain ? GROVE_DOC : GROVE_DOC_PLUGINS) : GROVE_DOC_B);
    return "done\n";
  };
  const runPlugin = (spec: GroveSpec): RunPlugin => async (argv) => {
    runs.push({ grove: spec.id, argv });
    if (argv.includes("status")) return JSON.stringify(NOTES_STATUS);
    return o.answer ? o.answer(argv) : JSON.stringify(NOTES_OK);
  };
  const groves = new Groves(SPECS, { run, runPlugin, gh: async () => "[]", localMs: 10000, fullMs: 10000, pluginMs: 60000 });
  return { groves, runs };
}

/** Subscribes and waits until `ready` holds of the latest update. */
async function until(groves: Groves, ready: (u: GroveUpdate) => boolean) {
  let last: GroveUpdate | null = null;
  const stop = groves.subscribe((u) => (last = u));
  for (let i = 0; i < 100 && !(last && ready(last)); i++) await Bun.sleep(10);
  return { last: last! as GroveUpdate, stop };
}
const statusRead = (u: GroveUpdate) => !!u.groves[0]?.plugins?.[0]?.read && u.groves.every((g) => g.read);

describe("what a grove declares", () => {
  test("features.plugins is read with the grove object; a grove that lists none has none", () => {
    expect(slimSelf(GROVE_DOC_PLUGINS.grove)!.plugins.map((p) => [p.id, p.available, p.command])).toEqual([
      ["notes", true, ["grove-notes", "--quiet"]],
      ["chat", false, ["grove-chat"]],
    ]);
    expect(slimSelf({ name: "x", features: {} })!.plugins).toEqual([]);
    expect(slimSelf({ name: "x" })!.plugins).toEqual([]);
  });

  test("malformed entries are dropped, ids are kept once, and a bad command can't run", () => {
    const d = slimPlugins([{ id: "-x" }, { id: "ok", command: "grove-ok", contract: 1, available: true }, { id: "ok", command: ["dup"] }, "nope", { id: "two", command: ["two"], contract: 2, available: true }]);
    expect(d.map((p) => p.id)).toEqual(["ok", "two"]);
    expect(unusable(d[0])).toContain("no command");
    expect(unusable(d[1])).toContain("contract 2");
    expect(unusable(slimPlugins(PLUGINS_DECLARED)[1])).toBe("grove-chat isn't on PATH");
    expect(unusable(slimPlugins(PLUGINS_DECLARED)[0])).toBe("");
  });
});

describe("a plugin's status", () => {
  test("read as contract 1 says: badges, links, panel and actions, with unknown tones made info", () => {
    const s = slimStatus({ ...NOTES_STATUS, rows: { ...NOTES_STATUS.rows, "demo/x": { badges: [{ text: "hi", tone: "loud" }] } } });
    expect(s.rows["demo/quick-Thing"]).toEqual({ badges: [{ text: "2 unread", tone: "attention" }], links: [{ label: "Open notes", url: "https://notes.example.test/demo/quick-Thing" }] });
    expect(s.rows["demo/x"].badges[0].tone).toBe("info");
    expect(s.panel!.items.map((i) => [i.title, i.actions])).toEqual([["Team room", ["leave"]], ["Drafts", []]]);
    expect(s.actions.map((a) => [a.id, a.scope, a.confirm])).toEqual([["pin", "row", ""], ["leave", "panel", "Leave the team room?"], ["invite", "global", ""]]);
    expect(s.actions[2].args[0]).toEqual({ name: "role", label: "Role", type: "enum", options: ["reader", "writer"], required: false });
  });

  test("what isn't safe to draw or run is dropped: non-http links, bad ids and scopes, an item offering an undeclared action", () => {
    const s = slimStatus({
      rows: { "demo/a": { links: [{ label: "x", url: "javascript:alert(1)" }, { label: "f", url: "file:///etc/passwd" }] }, "not a key": { badges: [{ text: "x" }] } },
      panel: { title: "P", items: [{ title: "i", url: "data:text/html,x", actions: ["nope", "--rm"] }] },
      actions: [{ id: "--rm", label: "x", scope: "row" }, { id: "ok", scope: "everywhere" }, { id: "ok2", scope: "row", args: [{ name: "a=b" }, { name: "e", type: "enum", options: [] }] }],
    });
    expect(s.rows).toEqual({});
    expect(s.panel!.items[0]).toEqual({ title: "i", subtitle: "", url: "", actions: [] });
    expect(s.actions.map((a) => [a.id, a.args.length])).toEqual([["ok2", 0]]);
    expect(slimStatus("nonsense")).toEqual({ rows: {}, panel: null, actions: [] });
  });
});

describe("checking an action against its declaration", () => {
  const s = slimStatus(NOTES_STATUS);
  const onBoard = (k: string) => k === "demo/quick-Thing";
  test("a row action needs a row on the board; its args become --arg name=value, as single arguments", () => {
    expect(checkAction(s, { action: "pin", row: "demo/quick-Thing", args: { text: "--danger; rm -rf ~" } }, onBoard)).toEqual({ argv: ["grove-plugin", "action", "pin", "--json", "--row", "demo/quick-Thing", "--arg", "text=--danger; rm -rf ~"] });
    expect(checkAction(s, { action: "pin", args: { text: "x" } }, onBoard)).toEqual({ why: "Pin a note is for a worktree: say which." });
    expect(checkAction(s, { action: "pin", row: "demo/quick-Gone", args: { text: "x" } }, onBoard)).toEqual({ why: "That worktree isn't on the board." });
    expect(checkAction(s, { action: "pin", row: "demo/quick-Thing" }, onBoard)).toEqual({ why: "Note is needed." });
  });
  test("panel and global actions take no row; undeclared actions, args and enum values are refused", () => {
    expect(checkAction(s, { action: "leave" }, onBoard)).toEqual({ argv: ["grove-plugin", "action", "leave", "--json"] });
    expect(checkAction(s, { action: "leave", row: "demo/quick-Thing" }, onBoard)).toEqual({ why: "Leave the room isn't for a worktree." });
    expect(checkAction(s, { action: "delete-all" }, onBoard)).toEqual({ why: "The plugin doesn't offer that action (any more)." });
    expect(checkAction(s, { action: "invite", args: { role: "owner" } }, onBoard)).toEqual({ why: "Role must be one of: reader, writer." });
    expect(checkAction(s, { action: "invite", args: { role: "reader", extra: "1" } }, onBoard)).toEqual({ why: "Invite takes no extra." });
    expect(checkAction(s, { action: "invite", args: { role: 3 } }, onBoard)).toEqual({ why: "Role must be text." });
    expect(checkAction(s, { action: "invite", args: {} }, onBoard)).toEqual({ argv: ["grove-plugin", "action", "invite", "--json"] });
  });
});

describe("plugins behind the bridge", () => {
  test("a grove that declares plugins: its status is read, its rows get badges and links, its grove the panel and actions", async () => {
    const { groves, runs } = setup();
    const { last, stop } = await until(groves, statusRead);
    stop();
    const [a, b] = last.groves;
    expect(a.plugins!.map((p) => [p.id, p.available, p.why, p.read])).toEqual([
      ["notes", true, "", true],
      ["chat", false, "grove-chat isn't on PATH", false],
    ]);
    expect(a.plugins![0].panel!.title).toBe("Notes");
    expect(a.plugins![0].actions.map((x) => x.id)).toEqual(["pin", "leave", "invite"]);
    // The grove without plugins says nothing of them, and its rows carry none.
    expect("plugins" in b).toBe(false);
    const rowA = last.board!.rows.find((r) => r.grove === "a")!;
    const rowB = last.board!.rows.find((r) => r.grove === "b")!;
    expect(rowA.plugins).toEqual([{ id: "notes", name: "Notes", badges: [{ text: "2 unread", tone: "attention" }], links: [{ label: "Open notes", url: "https://notes.example.test/demo/quick-Thing" }] }]);
    expect("plugins" in rowB).toBe(false);
    // Only the installed plugin ran, with its own command first, and only in its grove.
    expect(runs).toEqual([{ grove: "a", argv: ["grove-notes", "--quiet", "grove-plugin", "status", "--json"] }]);
  });

  test("a grove without plugins looks exactly as before: no plugins field anywhere, nothing run", async () => {
    const { groves, runs } = setup({ plain: true });
    const { last, stop } = await until(groves, (u) => u.groves.every((g) => g.read));
    stop();
    expect(JSON.stringify(last)).not.toContain("plugins");
    expect(runs).toEqual([]);
  });

  test("an action runs with its checked argv in its grove, answers as the plugin said, and status is read again", async () => {
    const { groves, runs } = setup();
    const { stop } = await until(groves, statusRead);
    const r = await groves.pluginDo({ grove: "a", plugin: "notes", action: "pin", row: "demo/quick-Thing", args: { text: "Look at the tests" } });
    expect(r).toEqual(NOTES_OK);
    expect(runs[1]).toEqual({ grove: "a", argv: ["grove-notes", "--quiet", "grove-plugin", "action", "pin", "--json", "--row", "demo/quick-Thing", "--arg", "text=Look at the tests"] });
    for (let i = 0; i < 50 && runs.length < 3; i++) await Bun.sleep(10);
    expect(runs[2].argv.slice(-2)).toEqual(["status", "--json"]);
    stop();
  });

  test("refusals: the plugin's own, an unknown or uninstalled plugin, the wrong grove, a row not on that grove's board", async () => {
    const { groves, runs } = setup({ answer: async () => Promise.reject(Object.assign(new Error("exit 1"), { stdout: JSON.stringify(NOTES_REFUSED) })) });
    const { stop } = await until(groves, statusRead);
    expect(await groves.pluginDo({ grove: "a", plugin: "notes", action: "leave" })).toEqual({ ok: false, message: "You aren't in that room.", url: "" });
    expect((await groves.pluginDo({ grove: "a", plugin: "nope", action: "leave" })).message).toBe("That plugin isn't one this grove has.");
    expect((await groves.pluginDo({ grove: "a", plugin: "chat", action: "x" })).message).toBe("Chat isn't available: grove-chat isn't on PATH.");
    expect((await groves.pluginDo({ grove: "b", plugin: "notes", action: "leave" })).message).toBe("That plugin isn't one this grove has.");
    expect((await groves.pluginDo({ plugin: "notes", action: "leave" })).message).toBe("Which grove? This bridge serves more than one.");
    const before = runs.length;
    expect((await groves.pluginDo({ grove: "a", plugin: "notes", action: "pin", row: "demo/quick-Other", args: { text: "x" } })).message).toBe("That worktree isn't on the board.");
    expect(runs.length).toBe(before);
    stop();
  });

  test("a status that fails says why on its plugin; one that isn't JSON too", async () => {
    let n = 0;
    const run = (): RunGrove => async () => JSON.stringify(GROVE_DOC_PLUGINS);
    const groves = new Groves([SPECS[0]], {
      run,
      gh: async () => "[]",
      runPlugin: () => async () => (n++ ? "not json" : Promise.reject(Object.assign(new Error("spawn grove-notes ENOENT"), { code: "ENOENT" }))),
      localMs: 10000,
      fullMs: 10000,
      pluginMs: 60000,
    });
    const { last, stop } = await until(groves, (u) => !!u.groves[0]?.plugins?.[0]?.error);
    expect(last.groves[0].plugins![0].error).toBe("Notes: its command isn't installed on this machine");
    groves.refresh();
    const again = await until(groves, (u) => !!u.groves[0]?.plugins?.[0]?.error.includes("JSON"));
    expect(again.last.groves[0].plugins![0].error).toBe("Notes answered with something that isn't JSON");
    again.stop();
    stop();
  });
});

describe("running a plugin", () => {
  test("a WSL grove's plugins start inside WSL, any other grove's here", () => {
    expect(pluginPrefix(SPECS[0])).toEqual([]);
    expect(pluginPrefix(SPECS[1])).toEqual(["wsl.exe", "--cd", "~", "-e", "bash", "-lc", 'exec "$@"', "plugin"]);
    expect(pluginPrefix(parseGroves([{ id: "w", wsl: "Debian" }])[0]).slice(0, 3)).toEqual(["wsl.exe", "-d", "Debian"]);
  });

  test.skipIf(process.platform === "win32")("execFile, no shell: every argument reaches the program as is, and stdin is closed", async () => {
    const dir = mkdtempSync(join(tmpdir(), "gm-plugin-"));
    const bin = join(dir, "fake-plugin");
    writeFileSync(bin, `#!/bin/sh\ncat >/dev/null\nprintf '%s\\n' "$@"\n`);
    chmodSync(bin, 0o755);
    const out = await execPlugin()([bin, "grove-plugin", "action", "pin", "--arg", "text=$(whoami); `id` > x"], 5000);
    expect(out.trim().split("\n")).toEqual(["grove-plugin", "action", "pin", "--arg", "text=$(whoami); `id` > x"]);
  });
});
