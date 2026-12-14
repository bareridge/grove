// The share extension: signed prompt links, and watch links a tailnet guest opens read-only,
// whose messages wait for the owner's approval.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { claudeProjectFolder } from "../bridge/chat/claude";
import { startBridge } from "../bridge/server";
import { share, type ShareNotice } from "../bridge/share";
import { hashToken, WatchLinks } from "../bridge/share/links";
import { loadKey, promptLinks, readPromptLink } from "../bridge/share/prompt";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const SID = "5b0c3a1e-7f2d-4c11-9a8e-1f2e3d4c5b6a";
const scratch = mkdtempSync(join(tmpdir(), "gm-share-"));
afterAll(() => rmSync(scratch, { recursive: true, force: true }));

describe("prompt links", () => {
  const key = loadKey(join(scratch, "unit", "prompt.key"));
  const p = { grove: "local", repo: "demo", folder: "quick-Thing", text: "Rebase on main,\nthen run the tests.", expires: 0 };

  test("the key is made once, readable only by its owner, and kept", () => {
    const file = join(scratch, "unit", "prompt.key");
    expect(loadKey(file).equals(key)).toBe(true);
    if (process.platform !== "win32") expect((Bun.file(file) as any).size).toBe(32);
  });

  test("both forms read back as the same draft", () => {
    const { link, url } = promptLinks(key, p, "https://box.example.ts.net");
    expect(link.startsWith("grove-mobile://prompt?bridge=https%3A%2F%2Fbox.example.ts.net&v=1&")).toBe(true);
    expect(url.startsWith("https://box.example.ts.net/share/prompt?v=1&")).toBe(true);
    expect(readPromptLink(key, link)).toEqual(p);
    expect(readPromptLink(key, url)).toEqual(p);
    expect(readPromptLink(key, new URL(url).search)).toEqual(p);
  });

  test("a changed, foreign, expired or malformed link is refused", () => {
    const { url } = promptLinks(key, p, "https://box.example.ts.net");
    const changed = new URL(url);
    changed.searchParams.set("text", "rm -rf everything");
    expect(readPromptLink(key, changed.toString())).toBe("This prompt link wasn't made by this bridge, or it was changed.");
    const moved = new URL(url);
    moved.searchParams.set("folder", "quick-Other");
    expect(readPromptLink(key, moved.toString())).toContain("wasn't made by this bridge");
    expect(readPromptLink(loadKey(join(scratch, "other", "prompt.key")), url)).toContain("wasn't made by this bridge");
    const soon = promptLinks(key, { ...p, expires: 1000 }, "").link;
    expect(readPromptLink(key, soon, 999)).toEqual({ ...p, expires: 1000 });
    expect(readPromptLink(key, soon, 1000)).toBe("This prompt link has expired.");
    expect(readPromptLink(key, "https://box.example.ts.net/elsewhere?v=1")).toBe("That isn't a prompt link.");
    expect(readPromptLink(key, url.replace("v=1", "v=2"))).toContain("newer bridge");
    expect(readPromptLink(key, 42)).toBe("That isn't a prompt link.");
  });
});

describe("watch links", () => {
  test("keep no token on disk, open only while live, and lose their messages when revoked", () => {
    let t = 1_000_000;
    const file = join(scratch, "store", "watch-links.json");
    const links = new WatchLinks(file, () => t);
    const made = links.create({ grove: "local", repo: "demo", folder: "quick-Thing", path: "/dev/demo/quick-Thing", by: "owner@example.com", viewer: "", minutes: 10 });
    if (typeof made === "string") throw new Error(made);
    const saved = readFileSync(file, "utf8");
    expect(saved).not.toContain(made.token);
    expect(saved).toContain(hashToken(made.token));
    expect(links.open(made.token)?.id).toBe(made.link.id);
    expect(links.open("x".repeat(32))).toBeNull();

    const again = new WatchLinks(file, () => t);
    again.load();
    expect(again.open(made.token)?.id).toBe(made.link.id);

    const link = links.open(made.token)!;
    for (let i = 0; i < 3; i++) expect(typeof links.addMessage(link, "friend@example.com", `hi ${i}`)).toBe("object");
    expect(links.addMessage(link, "friend@example.com", "one more")).toContain("3 messages waiting");
    expect(links.addMessage(link, "friend@example.com", "x".repeat(2001))).toContain("up to 2000");
    expect(links.addMessage(link, "friend@example.com", "  ")).toBe("Write a message first.");
    expect(links.revoke(made.link.id)).toBe(true);
    expect(links.messages).toEqual([]);
    expect(links.open(made.token)).toBeNull();

    const brief = links.create({ grove: "local", repo: "demo", folder: "f", path: "/p", by: "o", viewer: "", minutes: 5 });
    if (typeof brief === "string") throw new Error(brief);
    t += 5 * 60_000;
    expect(links.open(brief.token)).toBeNull();
    expect(links.sweep()).toEqual([brief.link.id]);
    expect(links.list(() => 0)).toEqual([]);
  });
});

// ---- over a real bridge, with Tailscale's login header: an owner, and a guest not in GM_ALLOW_USERS ----

const OWNER = "owner@example.com";
const GUEST = "friend@example.com";
const as = (login: string | null, extra: Record<string, string> = {}): Record<string, string> => (login ? { "tailscale-user-login": login, ...extra } : extra);

function openWs(port: number, login: string) {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`, { headers: as(login) } as any);
  const msgs: any[] = [];
  ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
  const next = async (pred: (m: any) => boolean, ms = 4000) => {
    for (let waited = 0; waited < ms; waited += 10) {
      const i = msgs.findIndex(pred);
      if (i >= 0) return msgs.splice(i, 1)[0];
      await Bun.sleep(10);
    }
    throw new Error("timed out waiting for message");
  };
  const opened = new Promise((r) => (ws.onopen = r));
  return { ws, next, opened, msgs };
}

/** A watch link's event stream, read as a browser's fetch would. */
async function openEvents(port: number, token: string, login = GUEST) {
  const res = await fetch(`http://127.0.0.1:${port}/share/watch/events`, { headers: as(login, { "x-share-token": token }) });
  const events: any[] = [];
  let ended = false;
  if (res.ok) {
    void (async () => {
      const rd = res.body!.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await rd.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, i);
          buf = buf.slice(i + 2);
          for (const line of chunk.split("\n")) if (line.startsWith("data: ")) events.push(JSON.parse(line.slice(6)));
        }
      }
      ended = true;
    })();
  }
  const next = async (pred: (e: any) => boolean, ms = 4000) => {
    for (let waited = 0; waited < ms; waited += 10) {
      const i = events.findIndex(pred);
      if (i >= 0) return events.splice(i, 1)[0];
      await Bun.sleep(10);
    }
    throw new Error(`timed out waiting for an event; have ${JSON.stringify(events)}`);
  };
  return { res, next, ended: () => ended };
}

describe("share links over the bridge", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let port: number;
  const notices: ShareNotice[] = [];
  let transcript = "";
  const doc = { ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], path: "/home/me/api", folder: "quick-Api", repo: "api" }] };

  beforeAll(async () => {
    const home = join(scratch, "home");
    const dir = join(home, ".claude", "projects", claudeProjectFolder("/home/me/api"));
    mkdirSync(dir, { recursive: true });
    transcript = join(dir, `${SID}.jsonl`);
    writeFileSync(
      transcript,
      [
        { type: "user", uuid: "u1", message: { role: "user", content: "Fix the login bug" } },
        { type: "assistant", uuid: "a1", message: { content: [{ type: "text", text: "Looking at it." }] } },
      ]
        .map((l) => JSON.stringify(l))
        .join("\n") + "\n",
    );
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [OWNER],
      allowLocal: false,
      env: { HOME: home },
      runGrove: async () => JSON.stringify(doc),
      extensions: [share({ watch: true, dir: join(scratch, "bridge"), notify: (n) => void notices.push(n) })],
    });
    await bridge.ready;
    port = bridge.server.port!;
  });
  afterAll(() => {
    bridge.stop();
    fake.close();
  });

  test("an owner makes a prompt link, and the bridge reads it back as a draft, nothing sent", async () => {
    const o = openWs(port, OWNER);
    await o.opened;
    expect((await o.next((m) => m.t === "bridge")).bridge.extensions).toEqual(["share"]);
    o.ws.send(JSON.stringify({ t: "share.prompt.create", id: 1, repo: "api", folder: "quick-Api", text: "Add a test for <the> fix" }));
    const made = await o.next((m) => m.id === 1);
    expect(made).toMatchObject({ t: "share.prompt", expires: 0 });
    expect(made.url.startsWith(`https://127.0.0.1:${port}/share/prompt?`)).toBe(true);
    fake.calls.length = 0;
    o.ws.send(JSON.stringify({ t: "share.prompt.open", id: 2, link: made.link }));
    expect(await o.next((m) => m.id === 2)).toEqual({ t: "share.draft", id: 2, grove: "local", repo: "api", folder: "quick-Api", text: "Add a test for <the> fix", expires: 0 });
    expect(fake.calls.filter((c) => c.method.startsWith("pane.send"))).toEqual([]);
    o.ws.send(JSON.stringify({ t: "share.prompt.open", id: 3, link: made.link.replace("fix", "fox") }));
    expect(await o.next((m) => m.id === 3)).toMatchObject({ t: "error", message: expect.stringContaining("wasn't made by this bridge") });
    o.ws.send(JSON.stringify({ t: "share.prompt.create", id: 4, repo: "api", text: "" }));
    expect(await o.next((m) => m.id === 4)).toMatchObject({ t: "error" });

    // The https form is a page for the owner: the draft, escaped, and the app link. A guest isn't let in.
    const path = new URL(made.url);
    const page = await fetch(`http://127.0.0.1:${port}${path.pathname}${path.search}`, { headers: as(OWNER) });
    expect(page.status).toBe(200);
    const html = await page.text();
    expect(html).toContain("Add a test for &#60;the&#62; fix");
    expect(html).toContain("grove-mobile://prompt?");
    expect(page.headers.get("content-security-policy")).toContain("default-src 'none'");
    expect((await fetch(`http://127.0.0.1:${port}${path.pathname}${path.search}`, { headers: as(GUEST) })).status).toBe(403);
    o.ws.close();
  });

  test("a guest on the tailnet watches a worktree's chat read-only; a message waits for the owner; revoking ends it", async () => {
    const o = openWs(port, OWNER);
    await o.opened;
    o.ws.send(JSON.stringify({ t: "share.watch", id: 1 }));
    expect(await o.next((m) => m.t === "share.links")).toEqual({ t: "share.links", watch: true, links: [], messages: [] });
    o.ws.send(JSON.stringify({ t: "share.link.create", id: 2, repo: "api", folder: "quick-Api", minutes: 30 }));
    const made = await o.next((m) => m.id === 2);
    expect(made.t).toBe("share.link");
    expect(made.link).toMatchObject({ grove: "local", repo: "api", folder: "quick-Api", by: OWNER, viewer: "", watching: 0 });
    const token = made.url.split("#")[1];
    expect(made.url).toBe(`https://127.0.0.1:${port}/share/watch#${token}`);

    // The guest gets nothing else of the bridge, and nothing without a login or from another site.
    expect((await fetch(`http://127.0.0.1:${port}/info`, { headers: as(GUEST) })).status).toBe(403);
    expect((await fetch(`http://127.0.0.1:${port}/share/watch`, { headers: as(null) })).status).toBe(401);
    expect((await fetch(`http://127.0.0.1:${port}/share/watch`, { headers: as(GUEST, { origin: "https://evil.example" }) })).status).toBe(403);
    const page = await fetch(`http://127.0.0.1:${port}/share/watch`, { headers: as(GUEST) });
    expect(page.status).toBe(200);
    expect(await page.text()).not.toContain(token);
    expect((await fetch(`http://127.0.0.1:${port}/share/watch/events`, { headers: as(GUEST, { "x-share-token": "y".repeat(32) }) })).status).toBe(404);

    const v = await openEvents(port, token);
    expect(v.res.headers.get("content-type")).toContain("text/event-stream");
    expect(await v.next((e) => e.type === "hello")).toMatchObject({ repo: "api", folder: "quick-Api", grove: "local" });
    const chat = await v.next((e) => e.type === "chat" && e.reset);
    expect(chat.items.map((i: any) => [i.kind, i.text])).toEqual([
      ["user", "Fix the login bug"],
      ["assistant", "Looking at it."],
    ]);
    expect((await o.next((m) => m.t === "share.links" && m.links[0]?.watching === 1)).links).toHaveLength(1);
    // Live: what the agent writes next reaches the guest.
    appendFileSync(transcript, JSON.stringify({ type: "assistant", uuid: "a2", message: { content: [{ type: "text", text: "Found it." }] } }) + "\n");
    expect((await v.next((e) => e.type === "chat" && !e.reset)).items).toEqual([{ id: "a2:0", kind: "assistant", text: "Found it.", ts: undefined }]);

    // A message: nothing typed yet, the owner is told (and phones, with who but not what).
    fake.calls.length = 0;
    const post = (text: string) => fetch(`http://127.0.0.1:${port}/share/watch/message`, { method: "POST", headers: as(GUEST, { "x-share-token": token, "content-type": "application/json" }), body: JSON.stringify({ text }) });
    const sent = await post("Could you also check the logout path?");
    expect(sent.status).toBe(202);
    const { id: msgId } = await sent.json();
    const waiting = await o.next((m) => m.t === "share.links" && m.messages.length === 1);
    expect(waiting.messages[0]).toMatchObject({ id: msgId, from: GUEST, text: "Could you also check the logout path?", repo: "api", folder: "quick-Api" });
    expect(fake.calls.filter((c) => c.method.startsWith("pane.send"))).toEqual([]);
    expect(notices.map((n) => [n.what, n.title, n.body])).toEqual([["message to approve", "Message to approve: quick-Api (api)", `${GUEST} sent a message for its agent.`]]);

    o.ws.send(JSON.stringify({ t: "share.decide", id: 3, message: msgId, decision: "approve" }));
    expect(await o.next((m) => m.id === 3)).toEqual({ t: "ok", id: 3 });
    expect(fake.calls.filter((c) => c.method.startsWith("pane.send")).map((c) => c.params)).toEqual([
      { pane_id: "w1:p1", text: "Could you also check the logout path?" },
      { pane_id: "w1:p1", keys: ["enter"] },
    ]);
    expect(await v.next((e) => e.type === "message")).toEqual({ type: "message", id: msgId, state: "sent to the agent" });
    o.ws.send(JSON.stringify({ t: "share.decide", id: 4, message: msgId, decision: "approve" }));
    expect((await o.next((m) => m.id === 4)).t).toBe("error");

    const second = await (await post("And the signup page?")).json();
    o.ws.send(JSON.stringify({ t: "share.decide", id: 5, message: second.id, decision: "deny" }));
    await o.next((m) => m.id === 5);
    expect(await v.next((e) => e.type === "message")).toEqual({ type: "message", id: second.id, state: "declined" });
    expect(fake.calls.filter((c) => c.method.startsWith("pane.send"))).toHaveLength(2);

    // Revoked: the open stream is told and closed, and the link opens nothing more.
    o.ws.send(JSON.stringify({ t: "share.link.revoke", id: 6, link: made.link.id }));
    expect(await o.next((m) => m.id === 6)).toEqual({ t: "ok", id: 6 });
    expect(await v.next((e) => e.type === "end")).toEqual({ type: "end", reason: "The owner stopped sharing this." });
    for (let i = 0; i < 200 && !v.ended(); i++) await Bun.sleep(10);
    expect(v.ended()).toBe(true);
    expect((await fetch(`http://127.0.0.1:${port}/share/watch/events`, { headers: as(GUEST, { "x-share-token": token }) })).status).toBe(404);
    expect((await post("still there?")).status).toBe(404);
    o.ws.close();
  });

  test("a link made for one login refuses another", async () => {
    const o = openWs(port, OWNER);
    await o.opened;
    o.ws.send(JSON.stringify({ t: "share.link.create", id: 1, repo: "api", folder: "quick-Api", viewer: "Someone@Example.com" }));
    const made = await o.next((m) => m.id === 1);
    expect(made.link.viewer).toBe("someone@example.com");
    const token = made.url.split("#")[1];
    expect((await openEvents(port, token, GUEST)).res.status).toBe(403);
    const ok = await openEvents(port, token, "someone@example.com");
    expect(ok.res.status).toBe(200);
    await ok.next((e) => e.type === "hello");
    o.ws.send(JSON.stringify({ t: "share.link.create", id: 2, repo: "api", folder: "nope" }));
    expect(await o.next((m) => m.id === 2)).toMatchObject({ t: "error", message: "That worktree isn't on grove's board." });
    o.ws.send(JSON.stringify({ t: "share.link.create", id: 3, repo: "api", folder: "quick-Api", minutes: 1 }));
    expect(await o.next((m) => m.id === 3)).toMatchObject({ t: "error", message: "minutes is 5 to 1440." });
    o.ws.send(JSON.stringify({ t: "share.link.revoke", id: 4, link: made.link.id }));
    await o.next((m) => m.id === 4);
    o.ws.close();
  });
});

describe("watch links off (the default)", () => {
  test("refuse to be made, and a guest gets no further than before", async () => {
    const fake = await startFakeHerdr();
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [OWNER],
      allowLocal: false,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [share({ dir: join(scratch, "off") })],
    });
    await b.ready;
    try {
      const port = b.server.port!;
      expect((await fetch(`http://127.0.0.1:${port}/share/watch`, { headers: as(GUEST) })).status).toBe(403);
      expect((await fetch(`http://127.0.0.1:${port}/share/watch/events`, { headers: as(GUEST, { "x-share-token": "z".repeat(32) }) })).status).toBe(403);
      const o = openWs(port, OWNER);
      await o.opened;
      o.ws.send(JSON.stringify({ t: "share.link.create", id: 1, repo: "demo", folder: "quick-Thing" }));
      expect(await o.next((m) => m.id === 1)).toMatchObject({ t: "error", message: expect.stringContaining("GM_SHARE_WATCH=on") });
      o.ws.send(JSON.stringify({ t: "share.watch", id: 2 }));
      expect(await o.next((m) => m.t === "share.links")).toEqual({ t: "share.links", watch: false, links: [], messages: [] });
      o.ws.close();
    } finally {
      b.stop();
      fake.close();
    }
  });
});
