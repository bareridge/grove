import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { ACCOUNTS_TTL_MS, accountFolders, parseAccountFolders } from "../bridge/chat/accounts";
import { agyTranscriptPath, locateAgy } from "../bridge/chat/agy";
import { claudeProjectFolder, locateClaude } from "../bridge/chat/claude";
import type { Groves } from "../bridge/groves";
import { Usage } from "../bridge/usage";

const ID = "aaaaaaaa-1111-2222-3333-444444444444";
const OTHER = "bbbbbbbb-1111-2222-3333-444444444444";
const CWD = "/home/me/dev/demo/quick-X";

let home: string;
beforeEach(async () => {
  home = await mkdtemp(join(tmpdir(), "gm-accounts-"));
});
afterEach(() => rm(home, { recursive: true, force: true }));

async function write(path: string, text = "") {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, text);
  return path;
}

const mine = () => join(home, ".gemini", "antigravity-cli");

/** A conversation in an agy state folder: its transcript, and its prompt in the history. */
async function conversation(root: string, id: string, timestamp: number) {
  await write(join(root, "history.jsonl"), JSON.stringify({ workspace: CWD, conversationId: id, timestamp }) + "\n");
  return write(agyTranscriptPath(root, id));
}

describe("an account's Antigravity folder", () => {
  test("has its conversation found by id, the person's own folder first", async () => {
    const env = { HOME: home };
    const accounts = { agy: [join(home, "org")], claude: [] };
    const theirs = await conversation(join(home, "org"), ID, 1);
    expect(await locateAgy({ sessionId: ID, env })).toBeNull();
    expect(await locateAgy({ sessionId: ID, env, accounts })).toEqual({ path: theirs, guessed: false });
    const own = await conversation(mine(), ID, 1);
    expect(await locateAgy({ sessionId: ID, env, accounts })).toEqual({ path: own, guessed: false });
  });

  test("without an id, the newest across the accounts wins, not the first folder with one", async () => {
    const env = { HOME: home };
    const accounts = { agy: [join(home, "a"), join(home, "missing"), join(home, "b")], claude: [] };
    const own = await conversation(mine(), ID, 100);
    expect(await locateAgy({ cwd: CWD, env, accounts })).toEqual({ path: own, guessed: true });
    await conversation(join(home, "a"), OTHER, 50);
    expect(await locateAgy({ cwd: CWD, env, accounts })).toEqual({ path: own, guessed: true });
    const newer = await conversation(join(home, "b"), OTHER, 200);
    expect(await locateAgy({ cwd: CWD, env, accounts })).toEqual({ path: newer, guessed: true });
  });
});

test("an account's Claude Code folder is searched for chats and counted in usage", async () => {
  const dir = join(home, "org", "claude");
  const env = { HOME: home };
  const accounts = { agy: [], claude: [dir] };
  const line = { type: "assistant", cwd: CWD, timestamp: new Date().toISOString(), message: { id: "msg_1", role: "assistant", model: "claude-test", content: [], usage: { input_tokens: 10, output_tokens: 5 } } };
  const path = await write(join(dir, "projects", claudeProjectFolder(CWD), `${ID}.jsonl`), JSON.stringify(line) + "\n");
  expect(await locateClaude({ sessionId: ID, env })).toBeNull();
  expect(await locateClaude({ sessionId: ID, env, accounts })).toEqual({ path, guessed: false });
  expect(await locateClaude({ cwd: CWD, env, accounts })).toEqual({ path, guessed: true });
  const usage = new Usage({ env, dir: join(home, "usage"), accounts: async () => accounts });
  expect(JSON.stringify(await usage.summary({}))).toContain("claude-test");
});

describe("what grove says of its accounts", () => {
  const doc = (...accounts: object[]) => JSON.stringify({ accounts });
  const grove = (run: (args: string[]) => Promise<string>, spec: object = {}) => ({ entries: [{ spec: { id: "local", herdr: "bridge", wsl: null, ...spec }, run }] }) as unknown as Groves;
  const own = { id: "" };

  test("only absolute state folders of agy and Claude Code are taken", () => {
    const out = doc({ agent: "agy", state: "/s/a" }, { agent: "claude", state: "/s/c" }, { agent: "agy", state: null }, { agent: "agy", state: "rel" }, { agent: "codex", state: "/s/x" });
    expect(parseAccountFolders(out)).toEqual({ agy: ["/s/a"], claude: ["/s/c"] });
  });

  test("a grove that fails (a broken config, too old for --json) or prints something else has none", async () => {
    const none = { agy: [], claude: [] };
    expect(await accountFolders(grove(async () => Promise.reject(new Error("config.json could not be read"))), own)).toEqual(none);
    for (const out of ["", "ACCOUNT  AGENT", "{}", doc()]) expect(await accountFolders(grove(async () => out), own)).toEqual(none);
  });

  test("an account added while the bridge runs is found after a while", async () => {
    let out = doc();
    const groves = grove(async () => out);
    expect((await accountFolders(groves, own, 0)).agy).toEqual([]);
    out = doc({ agent: "agy", state: "/s/new" });
    expect((await accountFolders(groves, own, 1)).agy).toEqual([]);
    expect((await accountFolders(groves, own, ACCOUNTS_TTL_MS)).agy).toEqual(["/s/new"]);
  });

  test("a WSL grove's accounts are its own herdr's, not the bridge's", async () => {
    const groves = grove(async () => doc({ agent: "agy", state: "/s/wsl" }), { id: "wsl", herdr: "wsl", wsl: "" });
    expect((await accountFolders(groves, own)).agy).toEqual([]);
    expect((await accountFolders(groves, { id: "wsl" })).agy).toEqual(["/s/wsl"]);
  });
});
