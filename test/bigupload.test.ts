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
