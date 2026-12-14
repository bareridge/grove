import { describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ChatFeed, type ChatUpdate } from "../bridge/chat/feed";
import { locateOpenCode, openCodeAdapter, openCodeDb, openCodeParser } from "../bridge/chat/opencode";
import { CHAT_AGENTS } from "../bridge/state";
import { makeOpenCodeDb, OC_SESSION, ocMessages, putMessage } from "./opencode-fixture";

const withId = (m: (typeof ocMessages)[number]) => ({ ...m.data, id: m.id, type: m.type, seq: m.seq });

describe("OpenCode sessions", () => {
  test("turns messages into chat items", () => {
    const feed = new ChatFeed(openCodeAdapter, "/dev/null");
    const items = feed.apply(ocMessages.map(withId));
    expect(items.map((i) => [i.kind, i.tool ?? ""])).toEqual([
      ["user", ""],
      ["thinking", ""],
      ["assistant", ""],
      ["tool", "bash"],
      ["tool", "edit"],
      ["tool", "shell"],
      ["tool", "error"],
    ]);
    const bash = items.find((i) => i.tool === "bash")!;
    expect(bash).toMatchObject({ summary: "List files", detail: "ls", result: { ok: true, text: "a.txt\nb.txt" } });
    expect(items.find((i) => i.tool === "edit")).toMatchObject({ summary: "src/a.ts", result: { ok: false, text: "File not found" } });
    expect(items.find((i) => i.tool === "shell")).toMatchObject({ summary: "echo hi", result: { ok: true, text: "hi" } });
    expect(items[0].ts).toBe(new Date(1764900000000).toISOString());
    expect(feed.meta()).toMatchObject({ model: "example-model", context: 100 + 25 + 1000 + 50 });
  });

  test("ignores what it doesn't know, and running tools have no result yet", () => {
    const parse = openCodeParser();
    expect(parse({ id: "m", type: "location-switched", time: { created: 1 } })).toEqual([]);
    expect(parse({ id: "m", type: "something-new" })).toEqual([]);
    expect(parse(null)).toEqual([]);
    const ops = parse({ id: "m", type: "assistant", content: [{ type: "tool", id: "c", name: "read", state: { status: "running", input: { filePath: "a.md" } } }] });
    expect(ops).toEqual([{ op: "add", item: expect.objectContaining({ id: "m:c", summary: "a.md" }) }]);
    expect((ops[0] as any).item.result).toBeUndefined();
  });

  test("finds the database and the session", async () => {
    const home = mkdtempSync(join(tmpdir(), "gm-oc-"));
    expect(openCodeDb({ HOME: home })).toBe(join(home, ".local", "share", "opencode", "opencode.db"));
    expect(openCodeDb({ HOME: home, XDG_DATA_HOME: "/data" })).toBe(join("/data", "opencode", "opencode.db"));
    expect(await locateOpenCode({ sessionId: OC_SESSION, env: { HOME: home } })).toBeNull(); // no database yet
    mkdirSync(join(home, ".local", "share", "opencode"), { recursive: true });
    makeOpenCodeDb(openCodeDb({ HOME: home })).close();
    expect(await locateOpenCode({ sessionId: OC_SESSION, env: { HOME: home } })).toEqual({ path: openCodeDb({ HOME: home }), guessed: false, session: OC_SESSION });
    expect(await locateOpenCode({ sessionId: "ses_someotherAAAAAAAAAAAA", env: { HOME: home } })).toBeNull();
    expect(await locateOpenCode({ sessionId: "../etc", env: { HOME: home } })).toBeNull();
    expect(CHAT_AGENTS.has("opencode")).toBe(true);
  });

  test("follows the session live: new and changed messages, queued ones", async () => {
    const dir = mkdtempSync(join(tmpdir(), "gm-ocdb-"));
    const path = join(dir, "opencode.db");
    const db = makeOpenCodeDb(path);
    const updates: ChatUpdate[] = [];
    const feed = new ChatFeed(openCodeAdapter, { path, guessed: false, session: OC_SESSION });
    feed.start((u) => updates.push(u));
    const wait = async (pred: () => boolean) => {
      const end = Date.now() + 4000;
      while (!pred() && Date.now() < end) await Bun.sleep(20);
      expect(pred()).toBe(true);
    };
    try {
      await wait(() => updates.length > 0);
      expect(updates[0].reset).toBe(true);
      expect(updates[0].items).toHaveLength(7);

      // A message sent while the agent works waits in the inbox, then is delivered under the same id.
      db.query("INSERT INTO session_inbox VALUES (?, ?, 'user', ?, 'queue', 0, 1, 5)").run("msg_0006aaaaaaaaaaaaaaaaaaaaaa", OC_SESSION, JSON.stringify({ text: "and the tests?" }));
      await wait(() => updates.some((u) => u.items.some((i) => i.queued)));
      db.query("DELETE FROM session_inbox").run();
      putMessage(db, "msg_0006aaaaaaaaaaaaaaaaaaaaaa", "user", 6, { time: { created: 1764900005000 }, text: "and the tests?" }, 1764900005000);
      await wait(() => updates.some((u) => u.items.some((i) => i.id === "msg_0006aaaaaaaaaaaaaaaaaaaaaa" && !i.queued)));

      // A streaming answer is the same row, updated in place.
      const msg = { time: { created: 1764900006000 }, agent: "build", model: { id: "example-model", providerID: "example" }, content: [{ type: "text", text: "Run" }] };
      putMessage(db, "msg_0007aaaaaaaaaaaaaaaaaaaaaa", "assistant", 7, msg, 1764900006000);
      await wait(() => updates.some((u) => u.items.some((i) => i.text === "Run")));
      putMessage(db, "msg_0007aaaaaaaaaaaaaaaaaaaaaa", "assistant", 7, { ...msg, content: [{ type: "text", text: "Running them now." }] }, 1764900006500);
      await wait(() => updates.some((u) => u.items.some((i) => i.id === "msg_0007aaaaaaaaaaaaaaaaaaaaaa:0" && i.text === "Running them now.")));

      // Withdrawn before delivery: dropped.
      db.query("INSERT INTO session_inbox VALUES (?, ?, 'user', ?, 'queue', 0, 2, 6)").run("msg_0008aaaaaaaaaaaaaaaaaaaaaa", OC_SESSION, JSON.stringify({ text: "never mind" }));
      await wait(() => updates.some((u) => u.items.some((i) => i.text === "never mind")));
      db.query("DELETE FROM session_inbox").run();
      await wait(() => updates.some((u) => u.removed?.includes("msg_0008aaaaaaaaaaaaaaaaaaaaaa")));
    } finally {
      feed.stop();
      db.close();
    }
  });
});
