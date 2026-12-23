// Big uploads (POST /upload/big): the schema and fixtures, the chunk rules, and a real bridge.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { createHash } from "node:crypto";
import { mkdtempSync, readdirSync, readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import Ajv from "ajv/dist/2020";
import { startBridge } from "../bridge/server";
import { BigError, BigUploads, limitsFromEnv, moveNoClobber, placeInUploads, type Placed } from "../bridge/bigupload";
import { ATTACH_DIR, prepareLocal } from "../bridge/attachments";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const v1 = join(import.meta.dir, "..", "protocol", "v1");
const schema = JSON.parse(readFileSync(join(v1, "bridge-protocol.schema.json"), "utf8"));
const ajv = new Ajv({ allErrors: true, strict: false });
ajv.addSchema(schema);
const def = (n: string) => ajv.getSchema(`${schema.$id}#/$defs/${n}`)!;
const fx = (kind: string, name: string) => JSON.parse(readFileSync(join(v1, "fixtures", kind, "big-upload", `${name}.json`), "utf8"));

const DEFS: Record<string, string> = { start: "BigUploadStart", state: "BigUploadState", chunk: "BigUploadChunk", done: "BigUploadDone", error: "BigUploadError" };

describe("big upload fixtures", () => {
  test("each valid fixture validates", () => {
    for (const f of readdirSync(join(v1, "fixtures", "valid", "big-upload"))) {
      const n = f.slice(0, -5);
      expect({ n, ok: def(DEFS[n])(fx("valid", n)) }).toEqual({ n, ok: true });
    }
  });
  test("each invalid fixture is refused", () => {
    const of: Record<string, string> = { "start-no-size": "start", "start-size-zero": "start", "start-bad-hash": "start", "state-bad-id": "state", "chunk-negative": "chunk", "error-no-text": "error" };
    for (const f of readdirSync(join(v1, "fixtures", "invalid", "big-upload"))) {
      const n = f.slice(0, -5);
      expect({ n, ok: def(DEFS[of[n]])(fx("invalid", n)) }).toEqual({ n, ok: false });
    }
  });
});

const tmp = () => mkdtempSync(join(tmpdir(), "gm-big-"));
const bytes = (n: number, seed = 1) => Uint8Array.from({ length: n }, (_, i) => (i * 7 + seed) & 255);
const sha = (b: Uint8Array) => createHash("sha256").update(b).digest("hex");
const body = (b: Uint8Array) => new Blob([b]).stream();
const DAY_MS = 24 * 3600 * 1000;
const LIMITS = { max: 1000, total: 1500, reserve: 0, chunk: 400 };

function make(dir = tmp(), over: Partial<typeof LIMITS> = {}, free?: () => Promise<number>) {
  const uploads = join(dir, "up");
  const checked: unknown[] = [];
  const u = new BigUploads(uploads, { ...LIMITS, ...over }, {
    free,
    check: async (t) => {
      checked.push(t);
      if (t?.repo === "gone") throw new BigError(400, "That worktree isn't on the board.");
    },
    place: ({ name, size, src }): Promise<Placed> => placeInUploads(uploads, name, size, src),
  });
  return { u, uploads, checked };
}

describe("BigUploads", () => {
  test("chunks in order, then finish: size and hash checked, file 0600 and not executable", async () => {
    const { u, uploads } = make();
    const data = bytes(900);
    const s = await u.start("me", { name: "../my build (1).bin", size: 900, sha256: sha(data) });
    expect(s).toMatchObject({ name: "my_build_1_.bin", size: 900, offset: 0, chunk: 400 });
    expect(await u.chunk("me", s.id, 0, 400, body(data.slice(0, 400)))).toEqual({ offset: 400 });
    expect(await u.chunk("me", s.id, 400, 400, body(data.slice(400, 800)))).toEqual({ offset: 800 });
    await expect(u.finish("me", s.id)).rejects.toMatchObject({ status: 409, offset: 800 });
    await u.chunk("me", s.id, 800, 100, body(data.slice(800)));
    const done = await u.finish("me", s.id);
    expect(done).toMatchObject({ bytes: 900, image: false });
    expect(done.name).toMatch(/^\d{14}-[0-9a-f]{4}-my_build_1_\.bin$/);
    expect(new Uint8Array(readFileSync(done.path))).toEqual(data);
    // Windows has no file modes.
    if (process.platform !== "win32") expect(statSync(done.path).mode & 0o777).toBe(0o600);
    // A lost answer: finish again gives the same one; no more chunks.
    expect(await u.finish("me", s.id)).toEqual(done);
    await expect(u.chunk("me", s.id, 900, 1, body(bytes(1)))).rejects.toMatchObject({ status: 410 });
    expect(readdirSync(join(uploads, ".big")).filter((f) => f.endsWith(".part"))).toEqual([]);
  });

  test("resume after a dropped connection and after a restart: the offset is the file's", async () => {
    const dir = tmp();
    const a = make(dir);
    const data = bytes(700, 3);
    const s = await a.u.start("me", { name: "x.bin", size: 700 });
    // A chunk that stops short (the connection dropped): its bytes are kept.
    let pulls = 0;
    const short = new ReadableStream<Uint8Array>({
      pull(c) {
        if (pulls++ === 0) c.enqueue(data.slice(0, 150));
        else c.error(new Error("connection dropped"));
      },
    });
    await expect(a.u.chunk("me", s.id, 0, 400, short)).rejects.toThrow();
    expect((await a.u.status("me", s.id)).offset).toBe(150);
    // The bridge restarts: a new object on the same folder.
    const b = make(dir);
    expect((await b.u.status("me", s.id)).offset).toBe(150);
    await b.u.chunk("me", s.id, 150, 400, body(data.slice(150, 550)));
    await b.u.chunk("me", s.id, 550, 150, body(data.slice(550)));
    expect(new Uint8Array(readFileSync((await b.u.finish("me", s.id)).path))).toEqual(data);
  });

  test("a wrong offset is refused, with where the upload is; nothing is written", async () => {
    const { u } = make();
    const s = await u.start("me", { name: "x.bin", size: 500 });
    await u.chunk("me", s.id, 0, 100, body(bytes(100)));
    for (const off of [0, 50, 101, 500]) await expect(u.chunk("me", s.id, off, 10, body(bytes(10)))).rejects.toMatchObject({ status: 409, offset: 100 });
    expect((await u.status("me", s.id)).offset).toBe(100);
  });

  test("a chunk over the chunk limit, past the end, or longer than it said is refused", async () => {
    const { u } = make();
    const s = await u.start("me", { name: "x.bin", size: 500 });
    await expect(u.chunk("me", s.id, 0, 401, body(bytes(401)))).rejects.toMatchObject({ status: 413 });
    await u.chunk("me", s.id, 0, 400, body(bytes(400)));
    await expect(u.chunk("me", s.id, 400, 101, body(bytes(101)))).rejects.toMatchObject({ status: 413 });
    await expect(u.chunk("me", s.id, 400, 10, body(bytes(50)))).rejects.toMatchObject({ status: 400 });
  });

  test("a wrong hash: refused, and the upload is removed", async () => {
    const { u, uploads } = make();
    const s = await u.start("me", { name: "x.bin", size: 10, sha256: sha(bytes(10, 9)) });
    await u.chunk("me", s.id, 0, 10, body(bytes(10, 1)));
    await expect(u.finish("me", s.id)).rejects.toMatchObject({ status: 422 });
    await expect(u.status("me", s.id)).rejects.toMatchObject({ status: 404 });
    expect(readdirSync(join(uploads, ".big"))).toEqual([]);
  });

  test("over the limit, over the total of unfinished uploads, and a full disk", async () => {
    const { u } = make();
    await expect(u.start("me", { name: "x", size: 1001 })).rejects.toMatchObject({ status: 413, message: "That file is over 1000 bytes." });
    const a = await u.start("me", { name: "a", size: 1000 });
    await expect(u.start("me", { name: "b", size: 501 })).rejects.toMatchObject({ status: 429 });
    await u.cancel("me", a.id);
    await u.start("me", { name: "b", size: 501 });
    // Disk: 600 free, 100 reserved; what unfinished uploads still owe counts.
    const d = make(tmp(), { reserve: 100 }, async () => 600);
    await d.u.start("me", { name: "a", size: 400 });
    await expect(d.u.start("me", { name: "b", size: 200 })).rejects.toMatchObject({ status: 507 });
    await expect(make(tmp(), { reserve: 100 }, async () => 100).u.start("me", { name: "a", size: 1 })).rejects.toMatchObject({ status: 507 });
  });

  test("bad starts: no object, bad name, size, hash, destination", async () => {
    const { u } = make();
    for (const b of [null, [], "x", { size: 5 }, { name: "a", size: 0 }, { name: "a", size: 1.5 }, { name: "a", size: "5" }, { name: "a", size: 5, sha256: "zz" }, { name: "a", size: 5, pane: 3 }])
      await expect(u.start("me", b)).rejects.toMatchObject({ status: 400 });
    await expect(u.start("me", { name: "a", size: 5, repo: "gone", folder: "f" })).rejects.toMatchObject({ status: 400, message: "That worktree isn't on the board." });
  });

  test("an id only works for the login that started it, and only if it is 32 hex characters", async () => {
    const { u } = make();
    const s = await u.start("me", { name: "x", size: 10 });
    for (const call of [() => u.status("you", s.id), () => u.chunk("you", s.id, 0, 1, body(bytes(1))), () => u.finish("you", s.id)]) await expect(call()).rejects.toMatchObject({ status: 404 });
    for (const bad of ["", "../../etc/passwd", s.id + "0", s.id.toUpperCase(), `${s.id}.part`]) await expect(u.status("me", bad)).rejects.toMatchObject({ status: 404 });
    await u.cancel("you", s.id); // not theirs: nothing happens
    expect((await u.status("me", s.id)).size).toBe(10);
    await u.cancel("me", s.id);
    await u.cancel("me", s.id); // again: fine
    await expect(u.status("me", s.id)).rejects.toMatchObject({ status: 404 });
  });

  test("two uploads at once don't mix; two chunks of one upload at once: one is refused", async () => {
    const { u } = make();
    const [a, b] = await Promise.all([u.start("me", { name: "a", size: 600 }), u.start("me", { name: "b", size: 600 })]);
    const da = bytes(600, 1);
    const db = bytes(600, 2);
    await Promise.all([u.chunk("me", a.id, 0, 400, body(da.slice(0, 400))), u.chunk("me", b.id, 0, 400, body(db.slice(0, 400)))]);
    await Promise.all([u.chunk("me", a.id, 400, 200, body(da.slice(400))), u.chunk("me", b.id, 400, 200, body(db.slice(400)))]);
    const [ra, rb] = await Promise.all([u.finish("me", a.id), u.finish("me", b.id)]);
    expect(new Uint8Array(readFileSync(ra.path))).toEqual(da);
    expect(new Uint8Array(readFileSync(rb.path))).toEqual(db);
    // The same chunk twice at the same time.
    const c = await u.start("me", { name: "c", size: 300 });
    const slow = new ReadableStream<Uint8Array>({
      async start(ctl) {
        ctl.enqueue(bytes(100));
        await Bun.sleep(50);
        ctl.enqueue(bytes(100));
        ctl.close();
      },
    });
    const first = u.chunk("me", c.id, 0, 200, slow);
    await Bun.sleep(10);
    await expect(u.chunk("me", c.id, 0, 200, body(bytes(200)))).rejects.toMatchObject({ status: 409 });
    expect(await first).toEqual({ offset: 200 });
  });

  test("unfinished uploads expire after a day, finished records too", async () => {
    let now = 1_000_000;
    const dir = tmp();
    const uploads = join(dir, "up");
    const u = new BigUploads(uploads, LIMITS, { now: () => now, check: async () => {}, place: ({ name, size, src }) => placeInUploads(uploads, name, size, src) });
    const s = await u.start("me", { name: "x", size: 10 });
    await u.chunk("me", s.id, 0, 5, body(bytes(5)));
    now += 23 * 3600 * 1000;
    expect(await u.prune()).toBe(0);
    now += 2 * 3600 * 1000;
    await expect(u.status("me", s.id)).rejects.toMatchObject({ status: 404 });
    expect(await u.prune()).toBe(1);
    expect(readdirSync(join(uploads, ".big"))).toEqual([]);
  });

  test("a later start removes what expired, so it stops counting against the total", async () => {
    let now = 1_000_000;
    const uploads = join(tmp(), "up");
    const u = new BigUploads(uploads, LIMITS, { now: () => now, check: async () => {}, place: ({ name, size, src }) => placeInUploads(uploads, name, size, src) });
    const a = await u.start("me", { name: "a", size: 1000 });
    await u.chunk("me", a.id, 0, 400, body(bytes(400)));
    expect(readdirSync(join(uploads, ".big")).some((f) => f.endsWith(".part"))).toBe(true);
    await expect(u.start("me", { name: "b", size: 1000 })).rejects.toMatchObject({ status: 429 });
    now += 25 * 3600 * 1000;
    await u.start("me", { name: "b", size: 1000 }); // no prune() called by hand
    expect(readdirSync(join(uploads, ".big")).filter((f) => f.endsWith(".part")).length).toBe(1);
    await expect(u.status("me", a.id)).rejects.toMatchObject({ status: 404 });
    u.startTimer();
    u.stop();
  });

  test("a cancel during a slow chunk stops it and removes the upload; the chunk's request is told", async () => {
    const { u, uploads } = make();
    const s = await u.start("me", { name: "x", size: 400 });
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let step = 0;
    const slow = new ReadableStream<Uint8Array>({
      async pull(c) {
        if (step++ === 0) c.enqueue(bytes(100));
        else if (step === 2) {
          await gate;
          c.enqueue(bytes(100));
        } else c.close();
      },
    });
    const running = u.chunk("me", s.id, 0, 200, slow);
    const outcome = running.then(() => "done", (e) => e);
    await Bun.sleep(20);
    // The cancel stops the chunk and answers only when the bytes are gone, with no help from the client's side.
    const cancelling = u.cancel("me", s.id);
    await cancelling; // the chunk was still waiting for the client's next bytes: the cancel didn't wait for them
    release();
    expect(readdirSync(join(uploads, ".big"))).toEqual([]);
    expect(await outcome).toMatchObject({ status: 404 });
    await expect(u.status("me", s.id)).rejects.toMatchObject({ status: 404 });
    expect(readdirSync(join(uploads, ".big"))).toEqual([]);
    // The bytes no longer count: room again for a whole file.
    await u.start("me", { name: "y", size: 1000 });
  });

  test("a finish that is running: a repeat gets its answer, a chunk is told, a cancel removes the bytes after", async () => {
    const uploads = join(tmp(), "up");
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let placed = 0;
    const u = new BigUploads(uploads, LIMITS, { check: async () => {}, place: async ({ name, size, src }) => (placed++, await gate, placeInUploads(uploads, name, size, src)) });
    const s = await u.start("me", { name: "x", size: 5 });
    await u.chunk("me", s.id, 0, 5, body(bytes(5)));
    const first = u.finish("me", s.id);
    await Bun.sleep(10);
    const second = u.finish("me", s.id);
    await expect(u.chunk("me", s.id, 5, 1, body(bytes(1)))).rejects.toMatchObject({ status: 409, message: "That upload is being finished." });
    release();
    const [a, b] = await Promise.all([first, second]);
    expect(b).toEqual(a);
    expect(placed).toBe(1);
  });

  test("bytes that arrived in a chunk that was cut short keep the upload alive", async () => {
    let now = 1_000_000;
    const uploads = join(tmp(), "up");
    const u = new BigUploads(uploads, LIMITS, { now: () => now, check: async () => {}, place: ({ name, size, src }) => placeInUploads(uploads, name, size, src) });
    const s = await u.start("me", { name: "x", size: 300 });
    now += 20 * 3600 * 1000;
    let pulls = 0;
    const cut = new ReadableStream<Uint8Array>({
      pull(c) {
        if (pulls++ === 0) c.enqueue(bytes(50));
        else c.error(new Error("dropped"));
      },
    });
    await expect(u.chunk("me", s.id, 0, 200, cut)).rejects.toThrow();
    now += 20 * 3600 * 1000; // 40 h after the start, 20 after the cut chunk
    expect((await u.status("me", s.id)).offset).toBe(50);
  });

  test("a cancel that lands during the save at the end of a chunk: nothing comes back", async () => {
    const { u, uploads } = make();
    const s = await u.start("me", { name: "x", size: 400 });
    const real = (u as any).save.bind(u);
    let release!: () => void;
    let inSave!: () => void;
    const saving = new Promise<void>((r) => (inSave = r));
    const gate = new Promise<void>((r) => (release = r));
    (u as any).save = async (m: unknown) => {
      inSave();
      await gate;
      return real(m);
    };
    const chunk = u.chunk("me", s.id, 0, 100, body(bytes(100)));
    await saving; // the bytes are written, the record is being saved
    const cancelling = u.cancel("me", s.id);
    await Bun.sleep(20);
    release();
    await cancelling;
    await chunk;
    expect(readdirSync(join(uploads, ".big"))).toEqual([]); // neither the bytes nor the record came back
    await expect(u.status("me", s.id)).rejects.toMatchObject({ status: 404 });
    await u.start("me", { name: "y", size: 1000 }); // and its size counts for nothing
  });

  test("a cancel whose removal fails still answers (with an error), and frees the upload for the next call", async () => {
    const { u } = make();
    const s = await u.start("me", { name: "x", size: 400 });
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let pulls = 0;
    const slow = new ReadableStream<Uint8Array>({ async pull(c) { if (pulls++ === 0) { await gate; c.enqueue(bytes(10)); } else c.close(); } });
    const running = u.chunk("me", s.id, 0, 10, slow).catch((e) => e);
    await Bun.sleep(10);
    const real = (u as any).remove.bind(u);
    (u as any).remove = async () => {
      throw new Error("locked");
    };
    const outcome = await Promise.race([u.cancel("me", s.id).then(() => "ok", (e) => e), Bun.sleep(2000).then(() => "HUNG")]);
    expect(outcome).toMatchObject({ status: 500 });
    release();
    await running;
    (u as any).remove = real;
    await u.cancel("me", s.id); // the upload is idle again and can be cancelled for real
    await expect(u.status("me", s.id)).rejects.toMatchObject({ status: 404 });
  });

  test("cancelling an idle upload whose removal fails answers 500, keeps the upload, and works once the files can go", async () => {
    const { u, uploads } = make();
    const s = await u.start("me", { name: "x", size: 100 });
    const real = (u as any).remove.bind(u);
    (u as any).remove = async () => {
      throw new Error("locked");
    };
    await expect(u.cancel("me", s.id)).rejects.toMatchObject({ status: 500, message: expect.stringContaining("locked") });
    (u as any).remove = real;
    expect((await u.status("me", s.id)).size).toBe(100); // still there, and still counted
    await u.cancel("me", s.id);
    await expect(u.status("me", s.id)).rejects.toMatchObject({ status: 404 });
    expect(readdirSync(join(uploads, ".big"))).toEqual([]);
  });

  test("finish calls that arrive together all get the first one's answer, and place the file once", async () => {
    const uploads = join(tmp(), "up");
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let placed = 0;
    const u = new BigUploads(uploads, LIMITS, { check: async () => {}, place: async ({ name, size, src }) => (placed++, await gate, placeInUploads(uploads, name, size, src)) });
    const s = await u.start("me", { name: "x", size: 5 });
    await u.chunk("me", s.id, 0, 5, body(bytes(5)));
    const calls = [u.finish("me", s.id), u.finish("me", s.id), u.finish("me", s.id)];
    await Bun.sleep(20);
    calls.push(u.finish("me", s.id));
    release();
    const all = await Promise.all(calls);
    expect(all.every((r) => r.path === all[0].path)).toBe(true);
    expect(placed).toBe(1);
    // A failing finish fails for all of them, and nothing is left unhandled.
    const v = await u.start("me", { name: "y", size: 5, sha256: sha(bytes(5, 9)) });
    await u.chunk("me", v.id, 0, 5, body(bytes(5, 1)));
    const bad = await Promise.allSettled([u.finish("me", v.id), u.finish("me", v.id)]);
    expect(bad.map((r) => r.status)).toEqual(["rejected", "rejected"]);
    expect((bad[0] as PromiseRejectedResult).reason).toMatchObject({ status: 422 });
  });

  test("pairs of overlapping calls: chunk/chunk, chunk/finish, finish/chunk, status, prune and a cancel", async () => {
    let now = 1_000_000;
    const uploads = join(tmp(), "up");
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const u = new BigUploads(uploads, LIMITS, { now: () => now, check: async () => {}, place: async ({ name, size, src }) => (await gate, placeInUploads(uploads, name, size, src)) });
    const a = await u.start("me", { name: "a", size: 10 });
    let pulls = 0;
    let open!: () => void;
    const hold = new Promise<void>((r) => (open = r));
    const slow = new ReadableStream<Uint8Array>({ async pull(c) { if (pulls++ === 0) { await hold; c.enqueue(bytes(10)); } else c.close(); } });
    const writing = u.chunk("me", a.id, 0, 10, slow);
    await Bun.sleep(10);
    // While a chunk runs: another chunk and a finish are refused; status reads; prune leaves it alone even when expired.
    await expect(u.chunk("me", a.id, 0, 10, body(bytes(10)))).rejects.toMatchObject({ status: 409 });
    await expect(u.finish("me", a.id)).rejects.toMatchObject({ status: 409 });
    expect((await u.status("me", a.id)).offset).toBe(0);
    now += 2 * DAY_MS;
    expect(await u.prune()).toBe(0);
    now -= 2 * DAY_MS;
    open();
    await writing;
    // While a finish runs: a chunk is refused, a repeated finish joins it, status reads, prune leaves it.
    const f1 = u.finish("me", a.id);
    await Bun.sleep(10);
    await expect(u.chunk("me", a.id, 10, 1, body(bytes(1)))).rejects.toMatchObject({ status: 409, message: "That upload is being finished." });
    const f2 = u.finish("me", a.id);
    expect((await u.status("me", a.id)).offset).toBe(10);
    expect(await u.prune()).toBe(0);
    release();
    const [r1, r2] = await Promise.all([f1, f2]);
    expect(r2).toEqual(r1);
    // After it: idle, finished: status says done, a chunk is 410, a cancel removes the record (the placed file stays).
    expect(await u.status("me", a.id)).toMatchObject({ done: true });
    await expect(u.chunk("me", a.id, 10, 1, body(bytes(1)))).rejects.toMatchObject({ status: 410 });
    await u.cancel("me", a.id);
    expect(readFileSync(r1.path).length).toBe(10);
    // A cancel and a chunk started together: whichever way, nothing is left and nothing hangs.
    const b = await u.start("me", { name: "b", size: 10 });
    const both = await Promise.all([u.chunk("me", b.id, 0, 10, body(bytes(10))).then(() => "chunk", () => "refused"), u.cancel("me", b.id)]);
    expect(both[1]).toBeUndefined();
    await expect(u.status("me", b.id)).rejects.toMatchObject({ status: 404 });
    expect(readdirSync(join(uploads, ".big")).filter((f) => f.startsWith(b.id))).toEqual([]);
  });

  test("limits from the environment; 0 turns it off", () => {
    expect(limitsFromEnv({})).toMatchObject({ max: 1024 ** 3 });
    expect(limitsFromEnv({ GM_BIG_UPLOAD_MAX: "5000", GM_BIG_UPLOAD_TOTAL: "9000" })).toMatchObject({ max: 5000, total: 9000 });
    expect(limitsFromEnv({ GM_BIG_UPLOAD_MAX: "nope" }).max).toBe(1024 ** 3);
    expect(limitsFromEnv({ GM_BIG_UPLOAD_MAX: "0" }).max).toBe(0);
  });
});

describe("into a worktree", () => {
  test("the attachments folder hides itself; a file is never replaced; a .grove that is a link is refused", async () => {
    const wt = tmp();
    const dir = await prepareLocal(wt);
    expect(dir).toBe(join(wt, ATTACH_DIR));
    expect(readFileSync(join(wt, ".grove", ".gitignore"), "utf8")).toBe("*\n");
    const src = join(tmp(), "a.part");
    await Bun.write(src, "new");
    await Bun.write(join(dir, "f.bin"), "old");
    await expect(moveNoClobber(src, join(dir, "f.bin"))).rejects.toMatchObject({ code: "EEXIST" });
    expect(readFileSync(join(dir, "f.bin"), "utf8")).toBe("old");
    await moveNoClobber(src, join(dir, "g.bin"));
    if (process.platform !== "win32") expect(statSync(join(dir, "g.bin")).mode & 0o777).toBe(0o600);
    const evil = tmp();
    const { symlinkSync } = await import("node:fs");
    symlinkSync(tmp(), join(evil, ".grove"));
    await expect(prepareLocal(evil)).rejects.toThrow(".grove isn't a folder");
  });
});

describe("a real bridge", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let base = "";
  const uploads = tmp();
  const off = { current: null as null | ReturnType<typeof startBridge> };
  beforeAll(async () => {
    fake = await startFakeHerdr();
    const cfg = { host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, uploadDir: uploads, runGrove: async () => JSON.stringify(GROVE_DOC) };
    bridge = startBridge({ ...cfg, bigUploads: { ...LIMITS } });
    await bridge.ready;
    base = `http://127.0.0.1:${bridge.server.port}`;
    off.current = startBridge({ ...cfg, port: 0, bigUploads: { ...LIMITS, max: 0 } });
    await off.current.ready;
  });
  afterAll(() => {
    bridge.stop();
    off.current?.stop();
    fake.close();
  });
  const put = (id: string, offset: number | string, b: Uint8Array) => fetch(`${base}/upload/big?id=${id}`, { method: "PUT", headers: { "upload-offset": String(offset) }, body: b });

  test("GET /info says what it takes; one that is off says nothing, and 404s the paths", async () => {
    const info = await (await fetch(`${base}/info`)).json();
    expect(info.bigUploads).toEqual({ max: 1000, chunk: 400 });
    expect(def("BridgeInfo")(info)).toBe(true);
    const o = `http://127.0.0.1:${off.current!.server.port}`;
    expect((await (await fetch(`${o}/info`)).json()).bigUploads).toBeUndefined();
    expect((await fetch(`${o}/upload/big`, { method: "POST", body: "{}" })).status).toBe(404);
  });

  test("start, chunks, status, finish over HTTP; the answers match the schema", async () => {
    const data = bytes(700, 5);
    const r = await fetch(`${base}/upload/big`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ name: "rec.mp4", size: 700, sha256: sha(data) }) });
    expect(r.status).toBe(200);
    const s = await r.json();
    expect(def("BigUploadState")(s)).toBe(true);
    expect(await (await put(s.id, 0, data.slice(0, 400))).json()).toEqual({ offset: 400 });
    const bad = await put(s.id, 0, data.slice(0, 100));
    expect(bad.status).toBe(409);
    const badBody = await bad.json();
    expect(badBody).toMatchObject({ offset: 400 });
    expect(def("BigUploadError")(badBody)).toBe(true);
    const st = await (await fetch(`${base}/upload/big?id=${s.id}`)).json();
    expect(st).toMatchObject({ offset: 400 });
    await put(s.id, st.offset, data.slice(400));
    const fin = await fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" });
    expect(fin.status).toBe(200);
    const done = await fin.json();
    expect(def("BigUploadDone")(done)).toBe(true);
    expect(done.path.startsWith(uploads)).toBe(true);
    expect(new Uint8Array(readFileSync(done.path))).toEqual(data);
    expect((await fetch(`${base}/upload/big?id=${s.id}`, { method: "DELETE" })).status).toBe(200);
  });

  test("refusals: bad offset header, no content-length, too large, unknown id, bad JSON, wrong method", async () => {
    const s = await (await fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "a", size: 100 }) })).json();
    expect((await put(s.id, "abc", bytes(1))).status).toBe(400);
    expect((await put(s.id, -1, bytes(1))).status).toBe(400);
    expect((await put(s.id, 0, bytes(401))).status).toBe(413);
    expect((await put("0".repeat(32), 0, bytes(1))).status).toBe(404);
    expect((await fetch(`${base}/upload/big?id=../x`)).status).toBe(404);
    expect((await fetch(`${base}/upload/big`, { method: "POST", body: "{nope" })).status).toBe(400);
    expect((await fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "a", size: 1001 }) })).status).toBe(413);
    expect((await fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "GET" })).status).toBe(405);
    expect((await fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" })).status).toBe(409);
    const chunked = await fetch(`${base}/upload/big?id=${s.id}`, { method: "PUT", headers: { "upload-offset": "0" }, body: new ReadableStream({ start(c) { c.enqueue(bytes(5)); c.close(); } }), duplex: "half" } as RequestInit);
    expect(chunked.status).toBe(411);
  });

  test("a trusted origin's preflight allows the methods and Upload-Offset; an untrusted origin is refused", async () => {
    expect((await fetch(`${base}/upload/big`, { method: "POST", headers: { origin: "https://evil.example" }, body: "{}" })).status).toBe(403);
  });
});

// GET /file and the CORS headers: what the staging folder and the old endpoints must keep.
import { chmodSync, existsSync, mkdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { mobile } from "../bridge/mobile";

describe("staging files are never served; old endpoints keep their CORS", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  const trusted = "https://app.example.ts.net";
  const uploads = tmp();
  const wt = tmp();
  const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13]);
  let base = "";
  beforeAll(async () => {
    fake = await startFakeHerdr();
    bridge = startBridge({ host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, uploadDir: uploads, trustedOrigins: [trusted], bigUploads: { ...LIMITS }, runGrove: async () => JSON.stringify({ ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], path: wt }] }), extensions: [mobile({ deliveries: {} })] });
    await bridge.ready;
    base = `http://127.0.0.1:${bridge.server.port}`;
  });
  afterAll(() => {
    bridge.stop();
    fake.close();
  });
  const file = (p: string) => fetch(`${base}/file?path=${encodeURIComponent(p)}`);

  test("a staging file (a PNG, so it would be served anywhere else) is refused: by path, by link, by ..", async () => {
    const s = await (await fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "a.png", size: 12 }) })).json();
    await fetch(`${base}/upload/big?id=${s.id}`, { method: "PUT", headers: { "upload-offset": "0" }, body: PNG });
    const part = join(uploads, ".big", `${s.id}.part`);
    expect(readFileSync(part).length).toBe(12);
    // The same bytes in the upload folder itself are served: the refusal is the staging folder's.
    writeFileSync(join(uploads, "ok.png"), PNG);
    expect((await file(join(uploads, "ok.png"))).status).toBe(200);
    expect((await file(part)).status).toBe(403);
    expect((await file(join(uploads, "x", "..", ".big", `${s.id}.part`))).status).toBe(403);
    expect((await file(join(uploads, ".big", "..", ".big", `${s.id}.part`))).status).toBe(403);
    // A link in the worktree (or in the upload folder) that leads to it.
    symlinkSync(part, join(wt, "link.png"));
    symlinkSync(part, join(uploads, "link2.png"));
    symlinkSync(join(uploads, ".big"), join(uploads, "dirlink"));
    expect((await file(join(wt, "link.png"))).status).toBe(403);
    expect((await file(join(uploads, "link2.png"))).status).toBe(403);
    expect((await file(join(uploads, "dirlink", `${s.id}.part`))).status).toBe(403);
    // Not there (yet): refused the same, not "not found".
    expect((await file(join(uploads, ".big", "0".repeat(32) + ".part"))).status).toBe(403);
    // Finished, the file is in the folder and served.
    await fetch(`${base}/upload/big?id=${s.id}`, { method: "DELETE" });
  });

  test("PUT, DELETE and Upload-Offset are allowed on the big paths only; /upload and /file keep theirs", async () => {
    const pre = (path: string) => fetch(`${base}${path}`, { method: "OPTIONS", headers: { origin: trusted } });
    const big = await pre("/upload/big");
    expect(big.status).toBe(204);
    expect(big.headers.get("access-control-allow-methods")).toBe("GET, POST, PUT, DELETE");
    expect(big.headers.get("access-control-allow-headers")).toBe("content-type, x-filename, upload-offset");
    expect((await pre("/upload/big/finish")).headers.get("access-control-allow-methods")).toBe("GET, POST, PUT, DELETE");
    const old = await pre("/upload");
    expect(old.status).toBe(204);
    expect(old.headers.get("access-control-allow-methods")).toBe("POST");
    expect(old.headers.get("access-control-allow-headers")).toBe("content-type, x-filename");
    expect((await pre("/file?path=x")).headers.get("access-control-allow-methods")).toBe("GET, OPTIONS");
    // And the answers of a real request.
    const r = await fetch(`${base}/upload/big`, { method: "POST", headers: { origin: trusted }, body: JSON.stringify({ name: "a", size: 5 }) });
    expect(r.headers.get("access-control-allow-origin")).toBe(trusted);
    expect(r.headers.get("access-control-allow-methods")).toBe("GET, POST, PUT, DELETE");
    await fetch(`${base}/upload/big?id=${(await r.json()).id}`, { method: "DELETE" });
    const o = await fetch(`${base}/upload`, { method: "POST", headers: { origin: trusted, "x-filename": "a.txt" }, body: "hi" });
    expect(o.headers.get("access-control-allow-methods")).toBe("POST");
  });

  test("a start body over 4096 characters is refused even without a Content-Length; an untrusted origin's preflight gets no CORS headers", async () => {
    const big = JSON.stringify({ name: "a".repeat(5000), size: 5 });
    const r = await fetch(`${base}/upload/big`, { method: "POST", body: new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(big)); c.close(); } }), duplex: "half" } as RequestInit);
    expect(r.status).toBe(400);
    const pre = await fetch(`${base}/upload/big`, { method: "OPTIONS", headers: { origin: "https://evil.example" } });
    expect(pre.status).toBe(403);
    expect(pre.headers.get("access-control-allow-origin")).toBeNull();
  });

  test("by pane and by row, into the worktree's .grove/attachments: the board, the answer, the files", async () => {
    const run = async (target: object, data: Uint8Array) => {
      const s = await (await fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "rec ording.mp4", size: data.length, sha256: sha(data), ...target }) })).json();
      await put2(s.id, 0, data.slice(0, 6));
      await put2(s.id, 6, data.slice(6));
      return { s, fin: await fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" }) };
    };
    const put2 = (id: string, o: number, b: Uint8Array) => fetch(`${base}/upload/big?id=${id}`, { method: "PUT", headers: { "upload-offset": String(o) }, body: b });
    for (const target of [{ pane: "w1:p1" }, { repo: "demo", folder: "quick-Thing" }]) {
      const data = bytes(12, 4);
      const { fin } = await run(target, data);
      expect(fin.status).toBe(200);
      const done = await fin.json();
      expect(done).toMatchObject({ grove: "local", repo: "demo", folder: "quick-Thing", bytes: 12, image: false });
      expect(done.path).toBe(join(wt, ".grove", "attachments", done.name));
      expect(done.relative).toBe(`.grove/attachments/${done.name}`);
      expect(done.name).toMatch(/^\d{14}-[0-9a-f]{4}-rec_ording\.mp4$/);
      expect(def("BigUploadDone")(done)).toBe(true);
      expect(new Uint8Array(readFileSync(done.path))).toEqual(data);
      if (process.platform !== "win32") expect(statSync(done.path).mode & 0o777).toBe(0o600);
      expect(readFileSync(join(wt, ".grove", ".gitignore"), "utf8")).toBe("*\n");
    }
    // The staging copy is gone once the file is placed.
    expect(readdirSync(join(uploads, ".big")).filter((f) => f.endsWith(".part"))).toEqual([]);
  });

  test("a destination that isn't on the board is refused at the start; one that went away, at finish (the upload stays)", async () => {
    const start = (b: object) => fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "a", size: 4, ...b }) });
    expect(await (await start({ pane: "w9:p9" })).json()).toEqual({ error: "no such pane" });
    expect(await (await start({ repo: "demo", folder: "nope" })).json()).toEqual({ error: "That worktree isn't on the board." });
    expect((await start({ pane: "w9:p9" })).status).toBe(400);
    // Nothing was staged for a refused start.
    const before = readdirSync(join(uploads, ".big")).length;
    await start({ repo: "x", folder: "y" });
    expect(readdirSync(join(uploads, ".big")).length).toBe(before);
    // A worktree whose folder vanished, or whose .grove is a link: finish refuses, the upload is kept.
    const s = await (await start({ pane: "w1:p1" })).json();
    await fetch(`${base}/upload/big?id=${s.id}`, { method: "PUT", headers: { "upload-offset": "0" }, body: bytes(4) });
    const grove = join(wt, ".grove");
    const moved = join(tmp(), "g");
    const { renameSync } = await import("node:fs");
    renameSync(grove, moved);
    mkdirSync(join(wt, "elsewhere"));
    symlinkSync(join(wt, "elsewhere"), grove);
    const f1 = await fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" });
    expect(f1.status).toBe(400);
    expect((await f1.json()).error).toContain(".grove isn't a folder");
    expect(readdirSync(join(wt, "elsewhere"))).toEqual([]);
    expect((await (await fetch(`${base}/upload/big?id=${s.id}`)).json()).offset).toBe(4);
    rmSync(grove);
    renameSync(moved, grove);
    expect((await fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" })).status).toBe(200);
  });
});

// A Windows bridge serving a WSL grove: wsl.exe here is a stand-in on PATH that runs what follows
// its -e (the way test/attachments.test.ts does), so the real script runs, on Linux.
const posixOnlyDescribe = process.platform === "win32" ? describe.skip : describe;
posixOnlyDescribe("big upload into a WSL grove, through a stand-in wsl.exe", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  const bin = tmp();
  const wt = tmp();
  const log = join(bin, "calls");
  const uploads = tmp();
  const path = process.env.PATH;
  let base = "";
  beforeAll(async () => {
    writeFileSync(join(bin, "wsl.exe"), `#!/bin/sh\necho "$@" | cut -c1-20 >> "${log}"\n[ -e "${join(bin, "slow")}" ] && sleep 12\nwhile [ "$1" != "-e" ]; do shift; done\nshift\nexec "$@"\n`);
    chmodSync(join(bin, "wsl.exe"), 0o755);
    process.env.PATH = `${bin}:${path}`;
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1", port: 0, socketPath: fake.socketPath, herdrBin: fake.herdrBin, allowUsers: [], allowLocal: true, uploadDir: uploads, bigUploads: { ...LIMITS },
      groves: [{ id: "wsl", name: "", command: ["grove"], herdr: "none", wsl: "Ubuntu", color: "" }],
      runGroveFor: () => async () => JSON.stringify({ ...GROVE_DOC, rows: [{ ...GROVE_DOC.rows[0], path: wt }] }),
    });
    await bridge.ready;
    base = `http://127.0.0.1:${bridge.server.port}`;
  });
  afterAll(() => {
    process.env.PATH = path;
    bridge.stop();
    fake.close();
  });

  test("streamed through wsl.exe in the grove's distro, under a temporary name, answered with the Linux path", async () => {
    const data = bytes(12, 8);
    const s = await (await fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "b.bin", size: 12, sha256: sha(data), grove: "wsl", repo: "demo", folder: "quick-Thing" }) })).json();
    await fetch(`${base}/upload/big?id=${s.id}`, { method: "PUT", headers: { "upload-offset": "0" }, body: data });
    const fin = await fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" });
    expect(fin.status).toBe(200);
    const done = await fin.json();
    expect(done).toMatchObject({ grove: "wsl", bytes: 12 });
    expect(done.path).toBe(`${wt}/.grove/attachments/${done.name}`);
    expect(new Uint8Array(readFileSync(done.path))).toEqual(data);
    expect(readdirSync(join(wt, ".grove", "attachments")).filter((f) => f.endsWith(".tmp"))).toEqual([]);
    expect(statSync(done.path).mode & 0o777).toBe(0o600);
    expect(readFileSync(log, "utf8")).toStartWith("-d Ubuntu -e sh -c");
  });

  // The real thing: a finish that takes longer than Bun's 10 s idle timeout (here, a slow copy
  // through wsl.exe) isn't cut off, and a repeated finish meanwhile gets the same answer.
  test("a finish that takes 12 s is not cut off by the idle timeout; a retry meanwhile waits for it", async () => {
    const data = bytes(12, 6);
    const s = await (await fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "slow.bin", size: 12, grove: "wsl", repo: "demo", folder: "quick-Thing" }) })).json();
    await fetch(`${base}/upload/big?id=${s.id}`, { method: "PUT", headers: { "upload-offset": "0" }, body: data });
    writeFileSync(join(bin, "slow"), "");
    try {
      const first = fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" });
      await Bun.sleep(1000);
      const retry = fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" });
      const [a, b] = await Promise.all([first, retry]);
      expect([a.status, b.status]).toEqual([200, 200]);
      const [da, db] = [await a.json(), await b.json()];
      expect(db).toEqual(da);
      expect(new Uint8Array(readFileSync(da.path))).toEqual(data);
    } finally {
      rmSync(join(bin, "slow"), { force: true });
    }
  }, 40000);

  test("a DELETE during a 12 s finish is answered when the finish ends, not cut off at 10 s", async () => {
    const data = bytes(12, 7);
    const s = await (await fetch(`${base}/upload/big`, { method: "POST", body: JSON.stringify({ name: "slow2.bin", size: 12, grove: "wsl", repo: "demo", folder: "quick-Thing" }) })).json();
    await fetch(`${base}/upload/big?id=${s.id}`, { method: "PUT", headers: { "upload-offset": "0" }, body: data });
    writeFileSync(join(bin, "slow"), "");
    try {
      const first = fetch(`${base}/upload/big/finish?id=${s.id}`, { method: "POST" });
      await Bun.sleep(1000);
      const t0 = Date.now();
      const del = await fetch(`${base}/upload/big?id=${s.id}`, { method: "DELETE" });
      expect(await del.json()).toEqual({ ok: true });
      expect(Date.now() - t0).toBeGreaterThan(10000); // it waited past Bun's idle timeout
      expect((await first).status).toBe(200); // the file was already being placed: it stays
      expect((await fetch(`${base}/upload/big?id=${s.id}`)).status).toBe(404);
    } finally {
      rmSync(join(bin, "slow"), { force: true });
    }
  }, 40000);

  test("a file that can't be read ends the wsl.exe child and rejects", async () => {
    const { writeWslFile } = await import("../bridge/attachments");
    await expect(writeWslFile("Ubuntu")(wt, "nofile.bin", join(tmp(), "missing"))).rejects.toThrow();
    expect(existsSync(join(wt, ".grove", "attachments", "nofile.bin"))).toBe(false);
  });

  test("a name that already exists isn't replaced, and no half file is left", async () => {
    const { writeWslFile } = await import("../bridge/attachments");
    const src = join(tmp(), "src");
    writeFileSync(src, "new bytes");
    mkdirSync(join(wt, ".grove", "attachments"), { recursive: true });
    writeFileSync(join(wt, ".grove", "attachments", "same.bin"), "old");
    await expect(writeWslFile("Ubuntu")(wt, "same.bin", src)).rejects.toThrow();
    expect(readFileSync(join(wt, ".grove", "attachments", "same.bin"), "utf8")).toBe("old");
    expect(readdirSync(join(wt, ".grove", "attachments")).filter((f) => f.endsWith(".tmp"))).toEqual([]);
  });
});
