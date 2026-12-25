// The real `grove notify` against a real bridge, end to end: the bridge's own code over a fake herdr, in a throwaway home,
// with a fake phone (a recording push delivery). On Windows this is the proof that Python, which has no Unix sockets
// there, gets through the loopback listener; elsewhere GM_LOOPBACK=on makes the same path run. Needs `uv sync` (CI does it).
// GROVE_E2E_PYTHON picks the interpreter (the bridge-test workflow runs 3.9 and the newest).
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir, userInfo } from "node:os";
import { join } from "node:path";
import { startBridge } from "../bridge/server";
import { mobile, mobileConfigFromEnv, notifySocketPath } from "../bridge/mobile";
import { loopbackFile } from "../bridge/peer";
import type { Delivery, Payload } from "../bridge/mobile/notify";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const haveUv = Bun.which("uv") !== null && existsSync(join(import.meta.dir, "..", ".venv"));
const KEYS = ["GM_NOTIFY_SOCKET", "GROVE_NOTIFY_SOCKET", "XDG_RUNTIME_DIR", "GM_NOTIFY_DIR", "GM_LOOPBACK"];
const saved: Record<string, string | undefined> = {};
const target = { endpoint: "https://push.example.test/device-1", keys: { p256dh: "made-up", auth: "made-up" } };

describe.skipIf(!haveUv && !process.env.CI)("grove notify against the real bridge", () => {
  let fake: FakeHerdr;
  let home: string;
  let env: Record<string, string>;
  const sent: Payload[] = [];
  let bridge: ReturnType<typeof startBridge>;

  const grove = async (args: string[], stdin?: string) => {
    const py = process.env.GROVE_E2E_PYTHON;
    const p = Bun.spawn(["uv", "run", ...(py ? ["--python", py] : []), "grove", "notify", ...args], {
      cwd: join(import.meta.dir, ".."),
      env: { ...process.env, ...env, GROVE_PACK: join(import.meta.dir, "..", "examples", "pack"), GROVE_DEV_ROOT: join(home, "dev"), UV_NO_SYNC: "1" },
      stdin: stdin === undefined ? "ignore" : new TextEncoder().encode(stdin),
      stdout: "pipe",
      stderr: "pipe",
    });
    const timer = setTimeout(() => p.kill(), 60_000);
    const [out, err] = await Promise.all([new Response(p.stdout).text(), new Response(p.stderr).text()]);
    clearTimeout(timer);
    return { code: await p.exited, out, err };
  };
  const until = async (ok: () => boolean, ms = 5000) => {
    for (const end = Date.now() + ms; Date.now() < end; await Bun.sleep(20)) if (ok()) return;
    throw new Error("timed out");
  };

  beforeAll(async () => {
    home = mkdtempSync(join(tmpdir(), "gm-e2e-"));
    // A throwaway home for both sides: the bridge and grove work out the same default paths from it. Only off Windows is the
    // loopback listener asked for; on Windows it must come up by default.
    env = { HOME: home, USERPROFILE: home, ...(process.platform === "win32" ? {} : { GM_LOOPBACK: "on" }) };
    // The child runs with these unset (a developer's own would point it at their real bridge); put back after.
    for (const k of KEYS) {
      saved[k] = process.env[k];
      delete process.env[k];
    }
    fake = await startFakeHerdr();
    const delivery: Delivery = {
      target: (t: any) => (t?.endpoint?.startsWith("https://") ? t : null),
      key: (t) => t.endpoint,
      info: async () => ({ publicKey: "made-up-key" }),
      send: async (_t, payload) => (sent.push(payload), { ok: true }),
    };
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      name: "e2e",
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [mobile({ ...mobileConfigFromEnv(env), notifyBatchMs: 30, deliveries: { webpush: delivery } })],
    });
    await bridge.ready;
    const ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
    await new Promise((r) => (ws.onopen = r));
    const done = new Promise((r) => (ws.onmessage = (e) => JSON.parse(String(e.data)).id === 1 && r(null)));
    ws.send(JSON.stringify({ t: "notify.subscribe", id: 1, delivery: "webpush", target, label: "Made-up phone" }));
    await done;
  });
  afterAll(() => {
    for (const k of KEYS) saved[k] === undefined ? delete process.env[k] : (process.env[k] = saved[k]);
    bridge?.stop();
    fake?.close();
    rmSync(home, { recursive: true, force: true });
  });

  test("the token file is this user's alone", async () => {
    const file = loopbackFile(notifySocketPath(env));
    expect(existsSync(file)).toBe(true);
    if (process.platform !== "win32") return;
    const acl = Bun.spawnSync(["icacls", file]).stdout.toString();
    // Every entry names this user, the administrators or the system: nobody else, and no "everyone" group.
    const who = acl.replace(file, "").split(/\r?\n/).map((l) => l.trim().match(/^(.+?):\(/)?.[1]?.toLowerCase()).filter(Boolean) as string[];
    expect(who.length).toBeGreaterThan(0);
    // (the first line starts with the file's path, so each ends with the name)
    for (const w of who) expect(["nt authority\\system", "builtin\\administrators", `\\${userInfo().username.toLowerCase()}`].some((n) => w.endsWith(n))).toBe(true);
    expect(who.some((w) => w.endsWith(`\\${userInfo().username.toLowerCase()}`))).toBe(true);
    expect(JSON.parse(readFileSync(file, "utf8")).port).toBeGreaterThan(0);
  });

  test("grove notify --strict reaches the phone and exits 0", async () => {
    const r = await grove(["--strict", "E2E title", "E2E body"]);
    expect({ code: r.code, err: r.err }).toEqual({ code: 0, err: "" });
    expect(r.out).toContain("Sent.");
    await until(() => sent.some((p) => p.title === "E2E title" || p.body.includes("E2E title")));
  });

  test("grove notify --hook Stop does too", async () => {
    const r = await grove(["--strict", "--hook", "Stop"], JSON.stringify({ hook_event_name: "Stop", cwd: join(home, "dev", "repo", "GH-1-Thing") }));
    expect({ code: r.code, err: r.err }).toEqual({ code: 0, err: "" });
    await until(() => sent.some((p) => p.title === "Finished" || p.body.includes("Finished")));
  });

  test("with the bridge's file gone, --strict says so and exits 22", async () => {
    const file = loopbackFile(notifySocketPath(env));
    const keep = readFileSync(file);
    rmSync(file);
    const r = await grove(["--strict", "x"]);
    expect(r.code).toBe(22);
    expect(r.err).toContain("restart");
    await Bun.write(file, keep);
  });
});
