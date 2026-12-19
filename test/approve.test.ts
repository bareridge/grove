// grove approve: an agent asks for a person's yes before a risky step. Only a registered
// device's signed approval (or a registered passkey's assertion) answers yes; deny, expiry,
// a wrong signature, a swapped request and a replay all release nothing.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { generateKeyPairSync, sign } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { approveRef, Broker, type AuditEntry, type PendingRequest } from "../bridge/secrets/broker";
import { approvalText, DeviceKeys } from "../bridge/secrets/keys";
import { PASSKEY_REFUSED } from "../bridge/secrets/passkey";
import { listenSecrets } from "../bridge/secrets/socket";
import { secretWeb } from "../bridge/secrets/web";
import { authenticator, ORIGIN } from "./passkey-fixture";

let dir: string;
beforeEach(() => void (dir = mkdtempSync(join(tmpdir(), "gm-approve-"))));
afterEach(() => rmSync(dir, { recursive: true, force: true }));

async function setup(over: { approveTtlMs?: number } = {}) {
  let t = 1_000_000;
  const keys = new DeviceKeys(join(dir, "devices.json"), () => t);
  const pair = generateKeyPairSync("ed25519");
  const raw = pair.publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
  const { code } = keys.newCode();
  expect(await keys.register({ code, device: "pixel", name: "Pixel", publicKey: raw })).toBeNull();
  const auth = authenticator();
  await keys.addPasskey({ credentialId: auth.credentialId, publicKey: auth.publicKey, alg: -7, counter: 0, name: "Desk" });
  const audit: AuditEntry[] = [];
  const broker = new Broker({ keys, machine: "node", vault: "Grove", now: () => t, audit: (e) => void audit.push(e), onChange: () => {}, readSecret: async () => "never-read", ...over });
  const ask = (what = "boot a test kernel", detail = "on the bench board", timeoutMs?: number, phoneOnly?: boolean) =>
    broker.approve({ what, detail, reason: "stage 1", timeoutMs, ...(phoneOnly ? { phoneOnly: true } : {}), worktree: "repo/GH-5-x", agent: "claude", command: "grove approve" });
  const answer = (r: PendingRequest, decision = "approve", scope = "once", over: Partial<Parameters<typeof approvalText>[0]> = {}, key = pair.privateKey) => ({
    request: r.id,
    device: "pixel",
    decision,
    scope,
    signature: sign(null, Buffer.from(approvalText({ request: r.id, ref: r.ref, nonce: r.nonce, expires: r.expires, decision, scope, ...over })), key).toString("base64"),
  });
  return { keys, broker, audit, ask, answer, auth, advance: (ms: number) => void (t += ms), pair };
}

describe("grove approve: the broker", () => {
  test("a signed yes from a registered device approves, once, and is audited with what and who", async () => {
    const s = await setup();
    const r = s.ask();
    const req = s.broker.pending()[0];
    expect(req).toMatchObject({ kind: "approve", what: "boot a test kernel", detail: "on the bench board", worktree: "repo/GH-5-x", agent: "claude", machine: "node" });
    expect(req.ref).toBe(approveRef("boot a test kernel", "on the bench board"));
    expect(await s.broker.decide(s.answer(req))).toBeNull();
    expect(await r.done).toEqual({ ok: true, approved: true, device: "pixel", request: req.id });
    expect(s.broker.pending()).toEqual([]);
    expect(s.audit.map((e) => e.event)).toEqual(["requested", "approved"]);
    expect(s.audit[1]).toMatchObject({ what: "boot a test kernel", device: "pixel", worktree: "repo/GH-5-x", agent: "claude" });
    // Nothing is read for an approval, and a replay finds nothing waiting.
    expect(await s.broker.decide(s.answer(req))).toMatch(/isn't waiting/);
  });

  test("a signed no is a denial", async () => {
    const s = await setup();
    const r = s.ask();
    expect(await s.broker.decide(s.answer(s.broker.pending()[0], "deny"))).toBeNull();
    expect(await r.done).toEqual({ ok: false, error: "Denied." });
    expect(s.audit.at(-1)).toMatchObject({ event: "denied", what: "boot a test kernel", device: "pixel" });
  });

  test("no answer in time expires, at the asker's own timeout (clamped)", async () => {
    const s = await setup({ approveTtlMs: 30000 });
    const r = s.ask();
    expect(s.broker.pending()[0].expires - 1_000_000).toBe(30000);
    const quick = s.ask("flash firmware", "", 1); // below the floor: 10 s
    expect(s.broker.pending()[1].expires - 1_000_000).toBe(10000);
    const long = s.ask("another", "", 99 * 3600000); // above the cap: 1 h
    expect(s.broker.pending()[2].expires - 1_000_000).toBe(3600000);
    r.cancel();
    quick.cancel();
    long.cancel();
    expect(await r.done).toMatchObject({ ok: false });
  });

  test("a lapsed request refuses a late yes", async () => {
    const s = await setup({ approveTtlMs: 20000 });
    s.ask();
    const req = s.broker.pending()[0];
    s.advance(21000);
    expect(await s.broker.decide(s.answer(req))).toMatch(/lapsed/);
  });

  test("an unanswered approval expires on its timer: an error, an `expired` record, off the waiting list", async () => {
    const s = await setup({ approveTtlMs: 40 });
    const r = s.ask();
    expect(s.broker.pending()).toHaveLength(1);
    expect(await r.done).toEqual({ ok: false, error: "Nobody approved it in time." });
    expect(s.broker.pending()).toEqual([]);
    expect(s.audit.map((e) => e.event)).toEqual(["requested", "expired"]);
    expect(s.audit[1]).toMatchObject({ what: "boot a test kernel", detail: "on the bench board" });
  });

  test("a cancelled approval (its asker went away) is its own record", async () => {
    const s = await setup();
    const r = s.ask();
    r.cancel();
    expect(await r.done).toEqual({ ok: false, error: "The request was cancelled." });
    expect(s.audit.map((e) => e.event)).toEqual(["requested", "cancelled"]);
  });

  test("text over the limits is refused, never cut: what 120, detail 600", async () => {
    const s = await setup();
    expect(await s.ask("w".repeat(121)).done).toMatchObject({ ok: false, error: expect.stringMatching(/at most 120/) });
    expect(await s.ask("ok", "d".repeat(601)).done).toMatchObject({ ok: false, error: expect.stringMatching(/at most 600/) });
    expect(s.broker.pending()).toEqual([]);
    const r = s.ask("w".repeat(120), "d".repeat(600));
    expect(s.broker.pending()[0]).toMatchObject({ what: "w".repeat(120), detail: "d".repeat(600) });
    r.cancel();
  });

  test("the records keep the detail and the signed ref, so a decision ties to what the person saw", async () => {
    const s = await setup();
    s.ask("flash firmware", "board A");
    s.ask("flash firmware", "board B");
    const [a, b] = s.broker.pending();
    expect(await s.broker.decide(s.answer(a))).toBeNull();
    expect(await s.broker.decide(s.answer(b, "deny"))).toBeNull();
    const ev = (e: string, id: string) => s.audit.find((x) => x.event === e && x.request === id);
    expect(ev("requested", a.id)).toMatchObject({ detail: "board A", ref: approveRef("flash firmware", "board A") });
    expect(ev("approved", a.id)).toMatchObject({ detail: "board A", ref: approveRef("flash firmware", "board A") });
    expect(ev("denied", b.id)).toMatchObject({ detail: "board B", ref: approveRef("flash firmware", "board B") });
  });

  test("a wrong signature, another device's key, another request's text or a changed scope release nothing", async () => {
    const s = await setup();
    const r = s.ask();
    const req = s.broker.pending()[0];
    const other = generateKeyPairSync("ed25519");
    const cases: Record<string, any> = {
      "wrong key": s.answer(req, "approve", "once", {}, other.privateKey),
      "another request's id": s.answer(req, "approve", "once", { request: "00000000-0000-0000-0000-000000000000" }),
      "another ref (what changed)": s.answer(req, "approve", "once", { ref: approveRef("something else", "") }),
      "signed deny, sent as approve": { ...s.answer(req, "deny"), decision: "approve" },
      "garbage": { request: req.id, device: "pixel", decision: "approve", signature: "AAAA" },
      "unknown device": { ...s.answer(req), device: "nobody" },
    };
    for (const [name, m] of Object.entries(cases)) expect({ name, err: await s.broker.decide(m) }).toEqual({ name, err: expect.any(String) });
    expect(s.broker.pending()).toHaveLength(1); // still waiting
    expect(s.audit.filter((e) => e.event === "approved")).toEqual([]);
    // A worktree scope is not a thing for an approval, even signed.
    expect(await s.broker.decide(s.answer(req, "approve", "worktree"))).toMatch(/scope is once/);
    expect(s.broker.pending()).toHaveLength(1);
    expect(await s.broker.decide(s.answer(req))).toBeNull();
    expect(await r.done).toMatchObject({ ok: true, approved: true });
  });

  test("an approve for another kind of request, and a typed-input answer for an approval, are refused", async () => {
    const s = await setup();
    const r = s.ask();
    const req = s.broker.pending()[0];
    expect(s.broker.provide({ request: req.id, device: "pixel", ciphertext: "A".repeat(80), signature: "x" })).toMatch(/1Password reference|isn't a sealed|signature/);
    expect(s.broker.pending()).toHaveLength(1);
    r.cancel();
  });

  test("refuses with no what, with secrets off, and with no device paired; cleans control characters", async () => {
    const s = await setup();
    expect(await s.ask("   ").done).toEqual({ ok: false, error: "Say what is to be approved." });
    const empty = new Broker({ keys: new DeviceKeys(join(dir, "none.json")), machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => "" });
    expect(await empty.approve({ what: "x", detail: "", reason: "", worktree: "", agent: "", command: "" }).done).toMatchObject({ ok: false, error: expect.stringMatching(/No phone is paired/) });
    const off = new Broker({ keys: s.keys, machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => "", enabled: () => false });
    expect(await off.approve({ what: "x", detail: "", reason: "", worktree: "", agent: "", command: "" }).done).toMatchObject({ ok: false, error: expect.stringMatching(/switched off/) });
    const r = s.ask("boot\n\u0007the   kernel", "line1\nline2");
    const req = s.broker.pending()[0];
    expect(req.what).toBe("boot the kernel");
    expect(req.detail).toBe("line1\nline2"); // newlines in the detail are kept
    r.cancel();
  });

  test("phoneOnly requires a paired phone even when a passkey is registered", async () => {
    const keys = new DeviceKeys(join(dir, "passkey-only.json"));
    const auth = authenticator();
    await keys.addPasskey({ credentialId: auth.credentialId, publicKey: auth.publicKey, alg: -7, counter: 0, name: "Desk" });
    const broker = new Broker({ keys, machine: "n", vault: "Grove", audit: () => {}, onChange: () => {}, readSecret: async () => "" });
    expect(await broker.approve({ what: "release v1", detail: "", reason: "", phoneOnly: true, worktree: "", agent: "", command: "" }).done).toEqual({
      ok: false,
      error: "No phone is paired to approve on this bridge.",
    });
    const normal = broker.approve({ what: "boot kernel", detail: "", reason: "", worktree: "", agent: "", command: "" });
    expect(broker.pending()).toHaveLength(1);
    normal.cancel();
    expect(await normal.done).toMatchObject({ ok: false });
  });
});

describe("grove approve: the socket", () => {
  const ask = (path: string, msg: unknown) =>
    new Promise<any>((resolve, reject) => {
      const c = connect(path);
      let buf = "";
      c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
      c.on("data", (d) => (buf += d));
      c.on("end", () => resolve(JSON.parse(buf)));
      c.on("error", reject);
    });
  const askLines = (path: string, msg: unknown) =>
    new Promise<any[]>((resolve, reject) => {
      const c = connect(path);
      let buf = "";
      c.on("connect", () => c.write(JSON.stringify(msg) + "\n"));
      c.on("data", (d) => (buf += d));
      c.on("end", () => resolve(buf.trim().split("\n").map((l) => JSON.parse(l))));
      c.on("error", reject);
    });

  test("op approve waits for the signed yes and answers approved, with no value", async () => {
    const s = await setup();
    const path = join(dir, "s.sock");
    const l = listenSecrets({ path, broker: s.broker, keys: s.keys, locate: () => ({ worktree: "repo/GH-5-x", agent: "claude" }), peer: (pid) => ({ pid: pid as number, cwd: "/x", command: "grove approve" }) });
    try {
      await Bun.sleep(50);
      const got = ask(path, { op: "approve", what: "change boot policy", detail: "Stage 1", reason: "bring-up", pid: process.pid, cwd: "/x" });
      let req: PendingRequest | undefined;
      for (let i = 0; i < 200 && !req; i++) (req = s.broker.pending()[0]), await Bun.sleep(10);
      expect(req).toMatchObject({ kind: "approve", what: "change boot policy", worktree: "repo/GH-5-x", agent: "claude", command: "grove approve" });
      expect(await s.broker.decide(s.answer(req!))).toBeNull();
      expect(await got).toEqual({ ok: true, approved: true, device: "pixel", request: req!.id });
    } finally {
      l.stop();
    }
  });

  test("a denial is an error answer, and an empty `what` is refused", async () => {
    const s = await setup();
    const path = join(dir, "s2.sock");
    const l = listenSecrets({ path, broker: s.broker, keys: s.keys, locate: () => ({ worktree: "", agent: "" }), peer: (pid) => ({ pid: pid as number, cwd: "/x", command: "x" }) });
    try {
      await Bun.sleep(50);
      expect(await ask(path, { op: "approve", what: "", pid: process.pid, cwd: "/x" })).toMatchObject({ ok: false });
      const got = ask(path, { op: "approve", what: "flash", pid: process.pid, cwd: "/x" });
      let req: PendingRequest | undefined;
      for (let i = 0; i < 200 && !req; i++) (req = s.broker.pending()[0]), await Bun.sleep(10);
      await s.broker.decide(s.answer(req!, "deny"));
      expect(await got).toEqual({ ok: false, error: "Denied." });
    } finally {
      l.stop();
    }
  });

  test("op approve with phoneOnly suppresses the desktop link and marks the request", async () => {
    const s = await setup();
    const path = join(dir, "s3.sock");
    const l = listenSecrets({
      path,
      broker: s.broker,
      keys: s.keys,
      baseUrl: async () => ORIGIN,
      locate: () => ({ worktree: "repo/GH-5-x", agent: "claude" }),
      peer: (pid) => ({ pid: pid as number, cwd: "/x", command: "grove release --merge" }),
    });
    try {
      await Bun.sleep(50);
      const got = askLines(path, { op: "approve", what: "release v1", detail: "tag v1", phoneOnly: true, link: true, pid: process.pid, cwd: "/x" });
      let req: PendingRequest | undefined;
      for (let i = 0; i < 200 && !req; i++) (req = s.broker.pending()[0]), await Bun.sleep(10);
      expect(req).toMatchObject({ kind: "approve", what: "release v1", phoneOnly: true });
      expect(await s.broker.decide(s.answer(req!))).toBeNull();
      expect(await got).toEqual([{ ok: true, approved: true, device: "pixel", request: req!.id }]);
    } finally {
      l.stop();
    }
  });
});

describe("grove approve: the desktop page", () => {
  async function web() {
    const s = await setup();
    const handler = secretWeb({ broker: s.broker, keys: s.keys });
    const call = async (method: string, path: string, body?: unknown, headers: Record<string, string> = {}) => {
      const req = new Request(`${ORIGIN}${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers });
      return (await handler(req, { url: new URL(req.url), user: "u", cors: {}, origin: ORIGIN }))!;
    };
    return { ...s, call };
  }
  const textOf = (s: Awaited<ReturnType<typeof web>>, r: PendingRequest) => s.broker.approveText(r);

  test("info shows the request, and a passkey assertion over its approval text approves", async () => {
    const s = await web();
    const r = s.ask();
    const req = s.broker.pending()[0];
    const info = await (await s.call("GET", `/secret/${req.id}/info`)).json();
    expect(info).toMatchObject({ kind: "approve", what: "boot a test kernel", detail: "on the bench board", worktree: "repo/GH-5-x", agent: "claude", machine: "node", credentials: [s.auth.credentialId] });
    expect(info.pubkey).toBeUndefined();
    const res = await s.call("POST", `/secret/${req.id}/approve`, s.auth.assert(textOf(s, req), { counter: 1 }), { origin: ORIGIN });
    expect(res.status).toBe(200);
    expect(await r.done).toMatchObject({ ok: true, approved: true });
    expect(s.audit.at(-1)).toMatchObject({ event: "approved", what: "boot a test kernel", note: "passkey" });
    expect((await s.call("GET", `/secret/${req.id}/info`)).status).toBe(404);
  });

  test("another request's text, no user verification, a wrong origin, a replay and a typed-input id are all refused with the fixed message", async () => {
    const s = await web();
    const r = s.ask();
    const req = s.broker.pending()[0];
    const text = textOf(s, req);
    const url = `/secret/${req.id}/approve`;
    for (const body of [s.auth.assert("another text"), s.auth.assert(text, { flags: 1 }), s.auth.assert(text, { clientOrigin: "https://evil.example.com" }), {}]) {
      const res = await s.call("POST", url, body, { origin: ORIGIN });
      expect({ status: res.status, error: (await res.json()).error }).toEqual({ status: 400, error: PASSKEY_REFUSED });
    }
    expect((await s.call("POST", url, s.auth.assert(text, { counter: 1 }), { origin: "https://evil.example.com" })).status).toBe(400);
    expect(s.broker.pending()).toHaveLength(1);
    const good = s.auth.assert(text, { counter: 1 });
    expect((await s.call("POST", url, good, { origin: ORIGIN })).status).toBe(200);
    expect((await s.call("POST", url, good, { origin: ORIGIN })).status).toBe(400); // replay
    await r.done;
  });

  test("a phoneOnly approval is hidden from /info, refuses passkey approval, and still accepts a phone", async () => {
    const s = await web();
    const r = s.ask("Merge, tag, publish demo #99", "release v1.2.2", undefined, true);
    const req = s.broker.pending()[0];
    expect(req.phoneOnly).toBe(true);
    expect(s.broker.waitingApprove(req.id)).toBeNull();
    expect((await s.call("GET", `/secret/${req.id}/info`)).status).toBe(404);
    const text = textOf(s, req);
    const assertBody = s.auth.assert(text, { counter: 1 });
    const res = await s.call("POST", `/secret/${req.id}/approve`, assertBody, { origin: ORIGIN });
    expect({ status: res.status, error: (await res.json()).error }).toEqual({ status: 400, error: PASSKEY_REFUSED });
    expect(await s.broker.approvePasskey({ ...assertBody, request: req.id }, ORIGIN)).toBe(PASSKEY_REFUSED);
    expect(s.audit.at(-1)).toMatchObject({ event: "refused", request: req.id, note: "passkey: that request requires a phone" });
    expect(s.broker.pending()).toHaveLength(1);
    expect(await s.broker.decide(s.answer(req))).toBeNull();
    expect(await r.done).toEqual({ ok: true, approved: true, device: "pixel", request: req.id });
  });
});
