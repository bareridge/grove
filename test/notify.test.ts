import { describe, expect, test } from "bun:test";
import { mkdtempSync, readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { slimBoard, type BoardUpdate, type RunGrove } from "../bridge/grove";
import { Groves, parseGroves } from "../bridge/groves";
import { ChangeDetector, cleanPrefs, defaultPrefs, forPrefs, inQuietHours, Notifier, payloadFor, Subscriptions, type Delivery, type Notice, type Payload } from "../bridge/mobile/notify";
import type { SessionView } from "../bridge/state";

// ---- made-up boards in grove's real shape -------------------------------------------

const pr = (number: number, o: any = {}) => ({ number, state: "OPEN", isDraft: false, reviewDecision: "", url: `https://example.test/pr/${number}`, title: `PR ${number}`, statusCheckRollup: [], ...o });
const row = (folder: string, o: any = {}) => ({ id: `demo\0/dev/demo/${folder}`, repo: "demo", path: `/dev/demo/${folder}`, folder, branch: folder, kind: "quick", state: "active", agent: "idle", agent_top: "idle", workspace: null, summary: `Made-up ${folder}`, pr: null, git: {}, ...o });
const mine = (number: number, o: any = {}) => ({ repo: "me/demo", number, title: `Mine ${number}`, url: `https://example.test/pr/${number}`, review: "none yet", isDraft: false, failing: false, ...o });
const review = (number: number) => ({ repo: "me/demo", number, title: `Theirs ${number}`, url: `https://example.test/pr/${number}`, author: { login: "sam" }, isDraft: false });

function doc(o: { rows?: any[]; reviews?: any[]; mine?: any[]; local?: boolean; why?: { reviews?: string; mine?: string } } = {}): BoardUpdate {
  return {
    board: slimBoard({
      version: 1,
      at: 1700000000,
      remote_read: !o.local,
      herdr: { read: true, why: "" },
      rows: o.rows ?? [],
      review_requests: o.local ? [] : (o.reviews ?? []),
      review_requests_why: o.why?.reviews ?? "",
      my_prs: o.local ? [] : (o.mine ?? []),
      my_prs_why: o.why?.mine ?? "",
    }),
  };
}

const DESK = { id: "desk", name: "Desk", herdr: true };
const BOX = { id: "box", name: "Box", herdr: false };
const whats = (ns: Notice[]) => ns.map((n) => `${n.kind}:${n.what}:${n.title}`);

const view = (panes: [string, string, string?][]): SessionView => ({
  connected: true,
  panes: panes.map(([pane_id, status, agent = "claude"]) => ({ pane_id, workspace_id: pane_id.split(":")[0], tab_id: "t", workspace: `ws ${pane_id}`, tab: "main", name: agent, agent, status: status as any })),
});

describe("what changed: agents", () => {
  test("herdr: the first read is silent, then blocked is waiting and working to done is finished, once each", () => {
    const d = new ChangeDetector();
    const groveOf = () => ({ id: "desk", name: "Desk" });
    expect(d.herdr(view([["w1:p1", "working"], ["w2:p1", "blocked"]]), groveOf, 1)).toEqual([]);
    const n = d.herdr(view([["w1:p1", "done"], ["w2:p1", "blocked"]]), groveOf, 2);
    expect(whats(n)).toEqual(["finished:finished:Finished: ws w1:p1"]);
    expect(n[0]).toMatchObject({ pane: "w1:p1", grove: "desk", groveName: "Desk", tag: "agent:herdr:w1:p1" });
    expect(d.herdr(view([["w1:p1", "done"], ["w2:p1", "blocked"]]), groveOf, 3)).toEqual([]);
    expect(whats(d.herdr(view([["w1:p1", "blocked"], ["w2:p1", "working"]]), groveOf, 4))).toEqual(["waiting:waiting:Waiting on you: ws w1:p1"]);
    // Blocked to working (you answered) is nothing; plain terminals are never told.
    expect(d.herdr(view([["w1:p1", "working"], ["w2:p1", "working"], ["w3:p1", "blocked", ""]]), groveOf, 5)).toEqual([]);
  });

  test("a grove's own herdr (WSL's): its panes are told with its grove, and it going away changes nothing for them", () => {
    const d = new ChangeDetector();
    const two = (own: [string, string][], wsl: [string, string][] | null): SessionView => {
      const v = view([...own, ...(wsl ?? [])]);
      for (const p of v.panes) if (p.pane_id.startsWith("wsl/")) Object.assign(p, { herdr: "wsl", grove: "wsl" });
      return { ...v, herdrs: [{ id: "", grove: "", connected: true }, { id: "wsl", grove: "wsl", connected: wsl !== null }] };
    };
    const groveOf = (p: any) => (p.grove === "wsl" ? { id: "wsl", name: "WSL" } : { id: "win", name: "Windows" });
    d.herdr(two([["w1:p1", "working"]], [["wsl/w1:p1", "working"]]), groveOf);
    const n = d.herdr(two([["w1:p1", "working"]], [["wsl/w1:p1", "blocked"]]), groveOf);
    expect(n.map((x) => [x.pane, x.grove, x.groveName, x.what])).toEqual([["wsl/w1:p1", "wsl", "WSL", "waiting"]]);
    // WSL's herdr goes away: its panes leave the view, and nothing is told; the bridge's own carry on.
    expect(whats(d.herdr(two([["w1:p1", "done"]], null), groveOf))).toEqual(["finished:finished:Finished: ws w1:p1"]);
    // Back, unchanged: nothing. Then a change: told once.
    expect(d.herdr(two([["w1:p1", "done"]], [["wsl/w1:p1", "blocked"]]), groveOf)).toEqual([]);
    expect(whats(d.herdr(two([["w1:p1", "done"]], [["wsl/w1:p1", "done"]]), groveOf))).toEqual([]);
    expect(whats(d.herdr(two([["w1:p1", "done"]], [["wsl/w1:p1", "working"]]), groveOf))).toEqual([]);
    expect(whats(d.herdr(two([["w1:p1", "done"]], [["wsl/w1:p1", "idle"]]), groveOf))).toEqual(["finished:finished:Finished: ws wsl/w1:p1"]);
  });

  test("a helper's pane arrives only when it waits, and that is told", () => {
    const d = new ChangeDetector();
    const helper = view([["w1:p1", "working"], ["w1:p2", "blocked"]]);
    helper.panes[1].tab = "helper-PROJ-1-Task.one";
    d.herdr(view([["w1:p1", "working"]]), () => null);
    expect(d.herdr(helper, () => null).map((n) => [n.pane, n.what])).toEqual([["w1:p2", "waiting"]]);
    expect(d.herdr(helper, () => null)).toEqual([]);
    const again = new ChangeDetector();
    again.herdr(view([["w1:p1", "working"]]), () => null);
    expect(again.herdr(helper, () => null)[0].body).toStartWith("helper one · ");
  });

  test("herdr not reachable changes nothing, and a new pane is only remembered", () => {
    const d = new ChangeDetector();
    d.herdr(view([["w1:p1", "working"]]), () => null);
    expect(d.herdr({ connected: false, panes: [] }, () => null)).toEqual([]);
    expect(d.herdr(view([["w1:p1", "working"], ["w2:p1", "blocked"]]), () => null)).toEqual([]);
    expect(whats(d.herdr(view([["w1:p1", "done"], ["w2:p1", "blocked"]]), () => null))).toEqual(["finished:finished:Finished: ws w1:p1"]);
  });

  test("a grove whose agents aren't in the bridge's herdr is told from its rows", () => {
    const d = new ChangeDetector();
    expect(d.grove(BOX, doc({ local: true, rows: [row("quick-A", { agent_top: "working" })] }))).toEqual([]);
    const n = d.grove(BOX, doc({ local: true, rows: [row("quick-A", { agent_top: "blocked" })] }));
    expect(whats(n)).toEqual(["waiting:waiting:Waiting on you: quick-A (demo)"]);
    expect(n[0]).toMatchObject({ grove: "box", groveName: "Box", body: "Made-up quick-A" });
    expect(n[0].pane).toBeUndefined();
    // The same rows in a grove that shares the bridge's herdr: herdr tells those, not grove.
    const h = new ChangeDetector();
    h.grove(DESK, doc({ rows: [row("quick-A", { agent_top: "working" })] }));
    expect(h.grove(DESK, doc({ rows: [row("quick-A", { agent_top: "blocked" })] }))).toEqual([]);
  });
});

describe("what changed: PRs and review requests", () => {
  test("my PRs: approved, changes requested, failing checks, each once; a new PR is only remembered", () => {
    const d = new ChangeDetector();
    expect(d.grove(DESK, doc({ mine: [mine(1), mine(2, { review: "approved" })] }))).toEqual([]);
    expect(whats(d.grove(DESK, doc({ mine: [mine(1, { review: "approved" }), mine(2, { review: "approved" }), mine(3, { failing: true })] })))).toEqual(["pr:approved:PR approved: demo #1"]);
    expect(d.grove(DESK, doc({ mine: [mine(1, { review: "approved" }), mine(2, { review: "approved" }), mine(3, { failing: true })] }))).toEqual([]);
    const n = d.grove(DESK, doc({ mine: [mine(1, { review: "approved", failing: true }), mine(2, { review: "changes requested" }), mine(3, { failing: true })] }));
    expect(whats(n)).toEqual(["pr:checks failing:Checks failing: demo #1", "pr:changes requested:Changes requested: demo #2"]);
    expect(n[1]).toMatchObject({ url: "https://example.test/pr/2", tag: "pr:https://example.test/pr/2", body: "Mine 2" });
  });

  test("a worktree's PR merging is told; someone else's PR checked out to review is not", () => {
    const d = new ChangeDetector();
    const rows = (state: string) => [row("quick-A", { pr: pr(5, { state }) }), row("review-PR6", { kind: "review", pr: { number: 6, review: `PR ${state.toLowerCase()}` } })];
    d.grove(DESK, doc({ rows: rows("OPEN") }));
    expect(whats(d.grove(DESK, doc({ rows: rows("MERGED") })))).toEqual(["pr:merged:PR merged: demo #5"]);
    expect(d.grove(DESK, doc({ rows: rows("MERGED") }))).toEqual([]);
  });

  test("a PR grove couldn't read this time keeps what was known, so its merge is still told", () => {
    const d = new ChangeDetector();
    d.grove(DESK, doc({ rows: [row("quick-A", { pr: pr(5) })] }));
    expect(d.grove(DESK, doc({ rows: [row("quick-A", { pr: null })] }))).toEqual([]);
    expect(whats(d.grove(DESK, doc({ rows: [row("quick-A", { pr: pr(5, { state: "MERGED" }) })] })))).toEqual(["pr:merged:PR merged: demo #5"]);
  });

  test("review requests: a new one is told once; one asked again after it went is told again", () => {
    const d = new ChangeDetector();
    expect(d.grove(DESK, doc({ reviews: [review(9)] }), 0)).toEqual([]);
    const n = d.grove(DESK, doc({ reviews: [review(9), review(10)] }), 1);
    expect(whats(n)).toEqual(["review:review requested:Review requested: demo #10"]);
    expect(n[0]).toMatchObject({ body: "Theirs 10 (sam)", url: "https://example.test/pr/10" });
    expect(d.grove(DESK, doc({ reviews: [review(9), review(10)] }), 2)).toEqual([]);
    d.grove(DESK, doc({ reviews: [review(9)] }), 3);
    // Asked again later (after the half hour a told change is held back for): told again.
    expect(whats(d.grove(DESK, doc({ reviews: [review(9), review(10)] }), 3 + 31 * 60000))).toEqual(["review:review requested:Review requested: demo #10"]);
  });

  test("a local read, or a full read that couldn't get review requests or my PRs, changes nothing for them", () => {
    const d = new ChangeDetector();
    d.grove(DESK, doc({ reviews: [review(9)], mine: [mine(1)] }));
    expect(d.grove(DESK, doc({ local: true }))).toEqual([]);
    expect(d.grove(DESK, doc({ reviews: [], mine: [], why: { reviews: "gh not on PATH", mine: "gh not on PATH" } }))).toEqual([]);
    // Back: the same review request and PR are not new.
    expect(d.grove(DESK, doc({ reviews: [review(9)], mine: [mine(1)] }))).toEqual([]);
  });
});

describe("what changed: several groves", () => {
  test("a grove that fails changes nothing, and the other grove carries on", () => {
    const d = new ChangeDetector();
    d.grove(DESK, doc({ reviews: [review(9)] }));
    d.grove(BOX, doc({ rows: [row("quick-B", { agent_top: "working" })] }));
    expect(d.grove(BOX, { error: "grove board failed: wsl.exe not found" })).toEqual([]);
    expect(whats(d.grove(DESK, doc({ reviews: [review(9), review(11)] })))).toEqual(["review:review requested:Review requested: demo #11"]);
    // Box comes back with what it had: nothing; with a change: that change, labelled Box.
    expect(d.grove(BOX, doc({ rows: [row("quick-B", { agent_top: "working" })] }))).toEqual([]);
    const n = d.grove(BOX, doc({ rows: [row("quick-B", { agent_top: "done" })] }));
    expect(n.map((x) => [x.grove, x.groveName, x.what])).toEqual([["box", "Box", "finished"]]);
  });

  test("each grove's first read is silent, even when another grove has been read before", () => {
    const d = new ChangeDetector();
    d.grove(DESK, doc({ reviews: [review(9)] }));
    expect(d.grove(BOX, doc({ reviews: [review(9), review(12)] }))).toEqual([]);
  });

  test("the same PR change seen by two groves (one GitHub account) is told once", () => {
    const d = new ChangeDetector();
    d.grove(DESK, doc({ mine: [mine(1)] }), 0);
    d.grove({ ...BOX, herdr: true }, doc({ mine: [mine(1)] }), 0);
    expect(whats(d.grove(DESK, doc({ mine: [mine(1, { review: "approved" })] }), 1000))).toEqual(["pr:approved:PR approved: demo #1"]);
    expect(d.grove({ ...BOX, herdr: true }, doc({ mine: [mine(1, { review: "approved" })] }), 2000)).toEqual([]);
  });
});

const note = (o: Partial<Notice>): Notice => ({ id: "x", kind: "waiting", what: "waiting", grove: "desk", groveName: "Desk", title: "Waiting on you: api", body: "claude", tag: "agent:herdr:w1:p1", pane: "w1:p1", at: 1, ...o });

describe("what a device is sent", () => {
  test("one notice: as it is, opening its pane or its PR; the grove only with several groves", () => {
    expect(payloadFor([note({})], false)).toEqual({ title: "Waiting on you: api", body: "claude", tag: "agent:herdr:w1:p1", open: "/?pane=w1%3Ap1", count: 1, kind: "waiting" });
    expect(payloadFor([note({})], true)!.title).toBe("Desk · Waiting on you: api");
    expect(payloadFor([note({ pane: undefined, url: "https://example.test/pr/2", kind: "pr" })], true)!.open).toBe("https://example.test/pr/2");
    expect(payloadFor([note({ pane: undefined })], false)!.open).toBe("/");
    expect(payloadFor([], true)).toBeNull();
  });

  test("several at once collapse into one that lists them and opens the app", () => {
    const six = Array.from({ length: 6 }, (_, i) => note({ title: `Finished: ws${i}` }));
    const p = payloadFor(six, true)!;
    expect(p).toMatchObject({ title: "6 updates in Desk", tag: "grove-mobile", open: "/", count: 6 });
    expect(p.body.split("\n")).toEqual(["Desk · Finished: ws0", "Desk · Finished: ws1", "Desk · Finished: ws2", "Desk · Finished: ws3", "and 2 more"]);
    expect(payloadFor([note({}), note({ groveName: "Box" })], true)!.title).toBe("2 updates");
    expect(payloadFor([note({}), note({})], false)!.title).toBe("2 updates");
  });

  test("payloads stay small", () => {
    const p = payloadFor([note({ title: "x".repeat(500), body: "y".repeat(5000) })], true)!;
    expect(JSON.stringify(p).length).toBeLessThan(500);
  });

  test("a device's switches: kinds off are left out, quiet sends nothing", () => {
    const ns = [note({ kind: "waiting" }), note({ kind: "pr" }), note({ kind: "review" })];
    const prefs = defaultPrefs();
    prefs.kinds.pr = false;
    expect(forPrefs(ns, prefs).map((n) => n.kind)).toEqual(["waiting", "review"]);
    expect(forPrefs(ns, { ...prefs, quiet: true })).toEqual([]);
  });

  test("a muted grove is left out; a notice of no grove always passes", () => {
    const ns = [note({ grove: "desk" }), note({ grove: "box" }), note({ grove: "" })];
    const prefs = cleanPrefs({ groves: { box: false, desk: true } });
    expect(forPrefs(ns, prefs).map((n) => n.grove)).toEqual(["desk", ""]);
  });

  test("quiet hours are read on the device's clock, across midnight, by when the notice was seen", () => {
    // 2026-01-15 is winter: Amsterdam is UTC+1, New York UTC-5.
    const at = (utc: string) => Date.parse(`2026-01-15T${utc}:00Z`);
    const night = { from: 22 * 60, to: 7 * 60, tz: "Europe/Amsterdam" };
    expect(inQuietHours(night, at("21:30"))).toBe(true); // 22:30 there
    expect(inQuietHours(night, at("05:59"))).toBe(true); // 06:59
    expect(inQuietHours(night, at("06:00"))).toBe(false); // 07:00: over
    expect(inQuietHours(night, at("20:59"))).toBe(false); // 21:59
    const lunch = { from: 12 * 60, to: 13 * 60, tz: "America/New_York" };
    expect(inQuietHours(lunch, at("17:30"))).toBe(true); // 12:30 there
    expect(inQuietHours(lunch, at("12:30"))).toBe(false); // 07:30 there

    const prefs = cleanPrefs({ quietHours: night });
    expect(forPrefs([note({ at: at("23:00") }), note({ at: at("12:00") })], prefs).map((n) => n.at)).toEqual([at("12:00")]);
  });

  test("switches as a client sends them: only the fields given change, nonsense is ignored", () => {
    const base = cleanPrefs({ quietHours: { from: 60, to: 120, tz: "Europe/Amsterdam" }, groves: { desk: false } });
    expect(base.quietHours).toEqual({ from: 60, to: 120, tz: "Europe/Amsterdam" });
    expect(cleanPrefs({ kinds: { pr: false } }, base)).toMatchObject({ groves: { desk: false }, quietHours: base.quietHours });
    expect(cleanPrefs({ quietHours: { from: 60, to: 120, tz: "Not/AZone" } }, base).quietHours).toEqual(base.quietHours);
    expect(cleanPrefs({ quietHours: { from: 60.5, to: 9999, tz: "UTC" } }, base).quietHours).toEqual(base.quietHours);
    expect(cleanPrefs({ quietHours: { from: 60, to: 60, tz: "UTC" } }, base).quietHours).toBeNull(); // an empty stretch is off
    expect(cleanPrefs({ quietHours: null }, base).quietHours).toBeNull();
    expect(cleanPrefs({ groves: { "bad id!": false, ok: "yes", box: false } }, base).groves).toEqual({ box: false });
    // A subscription saved before these switches existed reads as everything on.
    expect(cleanPrefs({ kinds: { waiting: true }, quiet: false })).toEqual(defaultPrefs());
  });
});

const tmp = () => mkdtempSync(join(tmpdir(), "gm-notify-test-"));
const endpoint = (n: number) => ({ endpoint: `https://push.example.test/${n}`, keys: { p256dh: "k", auth: "a" } });
const keyOf = (t: any) => t.endpoint;

describe("subscriptions", () => {
  test("kept in a file of their own, one per device, updated when the device subscribes again", async () => {
    const dir = tmp();
    const s = new Subscriptions(dir);
    await s.load();
    const a = await s.put({ delivery: "webpush", target: endpoint(1), user: "me", label: "Phone", prefs: defaultPrefs() }, keyOf);
    const again = await s.put({ delivery: "webpush", target: endpoint(1), user: "me", label: "Phone again", prefs: defaultPrefs() }, keyOf);
    expect(again.id).toBe(a.id);
    await s.put({ delivery: "webpush", target: endpoint(2), user: "me", label: "Tablet", prefs: defaultPrefs() }, keyOf);
    const back = new Subscriptions(dir);
    await back.load();
    expect(back.list.map((x) => x.label)).toEqual(["Phone again", "Tablet"]);
    expect(await back.remove(a.id)).toBe(true);
    expect(await back.remove(a.id)).toBe(false);
    expect(JSON.parse(readFileSync(join(dir, "subscriptions.json"), "utf8")).length).toBe(1);
    if (process.platform !== "win32") expect(statSync(join(dir, "subscriptions.json")).mode & 0o077).toBe(0);
  });
});

// ---- the notifier, with a fake grove, a stand-in herdr and a fake delivery ----------

function rig(dir = tmp(), batchMs = 10) {
  let boardDoc: any = { version: 1, at: 1, remote_read: true, herdr: { read: true, why: "" }, rows: [], review_requests: [review(9)], review_requests_why: "", my_prs: [], my_prs_why: "" };
  const reads: string[][] = [];
  const run: RunGrove = async (args) => {
    reads.push(args);
    return JSON.stringify(boardDoc);
  };
  const groves = new Groves(parseGroves([{ id: "desk", name: "Desk" }]), { run: () => run, localMs: 5, fullMs: 5 });
  const listeners = new Set<(v: SessionView) => void>();
  const state = {
    view: view([["w1:p1", "working"]]),
    onChange(fn: (v: SessionView) => void) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    set(v: SessionView) {
      this.view = v;
      for (const fn of listeners) fn(v);
    },
  };
  const sent: { target: any; payload: Payload }[] = [];
  let gone = false;
  const fake: Delivery = {
    target: (t: any) => (t?.endpoint ? t : null),
    key: keyOf,
    info: async () => ({ publicKey: "fake" }),
    send: async (target, payload) => (gone ? { ok: false, gone: true, error: "410" } : (sent.push({ target, payload }), { ok: true })),
  };
  const notifier = new Notifier({ dir, groves, herdrs: state, deliveries: { fake }, fullMs: 20, localMs: 0, batchMs });
  return {
    dir,
    notifier,
    reads,
    state,
    sent,
    setBoard: (o: any) => (boardDoc = { ...boardDoc, ...o }),
    goGone: () => (gone = true),
  };
}
const until = async (cond: () => boolean, ms = 2000) => {
  for (const end = Date.now() + ms; Date.now() < end; await Bun.sleep(10)) if (cond()) return;
  throw new Error("timed out");
};

describe("the notifier", () => {
  test("reads nothing until someone subscribes; then the first read is silent and a change is sent once", async () => {
    const r = rig();
    await r.notifier.start();
    await Bun.sleep(60);
    expect(r.reads.length).toBe(0);
    expect(r.notifier.reading).toBe(false);

    const sub = await r.notifier.subscribe({ delivery: "fake", target: endpoint(1), label: "Phone" }, "me");
    expect(typeof sub).not.toBe("string");
    await until(() => r.reads.length > 0);
    await Bun.sleep(40);
    expect(r.sent).toEqual([]);

    r.state.set(view([["w1:p1", "blocked"]]));
    await until(() => r.sent.length === 1);
    expect(r.sent[0].payload).toMatchObject({ title: "Waiting on you: ws w1:p1", open: "/?pane=w1%3Ap1" });
    r.setBoard({ review_requests: [review(9), review(10)] });
    await until(() => r.sent.length === 2);
    expect(r.sent[1].payload.title).toBe("Review requested: demo #10");
    await Bun.sleep(80);
    expect(r.sent.length).toBe(2);
    r.notifier.stop();
  });

  test("things seen together go out as one; switches and quiet apply per device; quiet everywhere stops the reads", async () => {
    const r = rig(tmp(), 200); // a batch spans several board reads, so both changes land in one
    await r.notifier.start();
    const a = (await r.notifier.subscribe({ delivery: "fake", target: endpoint(1) }, "me")) as any;
    const b = (await r.notifier.subscribe({ delivery: "fake", target: endpoint(2), prefs: { kinds: { waiting: false } } }, "me")) as any;
    await until(() => r.reads.length > 0);
    await Bun.sleep(40);
    r.state.set(view([["w1:p1", "blocked"], ["w2:p1", "working"]]));
    r.setBoard({ review_requests: [review(9), review(10)] });
    await until(() => r.sent.length === 2);
    await Bun.sleep(40);
    const to = (n: number) => r.sent.filter((s) => s.target.endpoint.endsWith(`/${n}`)).map((s) => s.payload.title);
    expect(to(1)).toEqual(["2 updates"]);
    expect(to(2)).toEqual(["Review requested: demo #10"]);

    await r.notifier.setPrefs(a.id, { quiet: true });
    r.state.set(view([["w1:p1", "done"], ["w2:p1", "working"]]));
    await Bun.sleep(60);
    expect(to(1).length).toBe(1);
    await r.notifier.setPrefs(b.id, { quiet: true });
    expect(r.notifier.reading).toBe(false);
    const n = r.reads.length;
    await Bun.sleep(60);
    expect(r.reads.length).toBe(n);
    r.notifier.stop();
  });

  test("what was seen survives a restart: a change while the bridge was down is told once, not again", async () => {
    const r = rig();
    await r.notifier.start();
    await r.notifier.subscribe({ delivery: "fake", target: endpoint(1) }, "me");
    await until(() => r.reads.length > 0);
    await Bun.sleep(1200); // memory is saved a second after a read
    r.notifier.stop();

    const again = rig(r.dir);
    again.setBoard({ review_requests: [review(9), review(10)] });
    await again.notifier.start();
    await until(() => again.sent.length === 1);
    expect(again.sent[0].payload.title).toBe("Review requested: demo #10");
    await Bun.sleep(80);
    expect(again.sent.length).toBe(1);
    again.notifier.stop();
  });

  test("a client listening to the event gets every batch, whatever any device's switches say", async () => {
    const r = rig();
    await r.notifier.start();
    const got: Notice[][] = [];
    const stop = r.notifier.listen((ns) => got.push(ns));
    await until(() => r.reads.length > 0);
    await Bun.sleep(40);
    r.state.set(view([["w1:p1", "done"]]));
    await until(() => got.length === 1);
    expect(got[0].map((n) => n.what)).toEqual(["finished"]);
    stop();
    expect(r.notifier.reading).toBe(false);
    r.notifier.stop();
  });

  test("a test notification goes to that device only; a device the push service says is gone is removed", async () => {
    const r = rig();
    await r.notifier.start();
    const a = (await r.notifier.subscribe({ delivery: "fake", target: endpoint(1), prefs: { quiet: true } }, "me")) as any;
    await r.notifier.subscribe({ delivery: "fake", target: endpoint(2) }, "me");
    expect(await r.notifier.test(a.id)).toEqual({ ok: true });
    expect(r.sent.map((s) => [s.target.endpoint, s.payload.title])).toEqual([["https://push.example.test/1", "Test notification"]]);
    expect((await r.notifier.test("nope")).ok).toBe(false);
    r.goGone();
    expect((await r.notifier.test(a.id)).gone).toBe(true);
    expect(r.notifier.subs.list.length).toBe(1);
    expect(await r.notifier.subscribe({ delivery: "carrier-pigeon", target: endpoint(3) }, "me")).toStartWith("This bridge can't deliver");
    expect(await r.notifier.subscribe({ delivery: "fake", target: {} }, "me")).toStartWith("That isn't");
    r.notifier.stop();
  });
});
