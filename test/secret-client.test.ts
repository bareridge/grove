// The real `grove secret run` and `grove approve` against the real bridge, end to end: the bridge's own code over a fake
// herdr, in a throwaway home, with a fake phone (a registered device key that answers what is pending). On Windows this is
// the proof that Python, with no Unix sockets there, gets through the loopback listener; elsewhere GM_LOOPBACK=on makes the
// same path run. A secret's value is checked to be nowhere but the child's environment: not in what grove printed, not in
// the bridge's log or audit trail. Needs `uv sync` (CI does it). GROVE_E2E_PYTHON picks the interpreter.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { createCipheriv, createHash, createPublicKey, diffieHellman, generateKeyPairSync, hkdfSync, randomBytes, sign } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { startBridge } from "../bridge/server";
import { secrets, secretsConfigFromEnv, type SecretsExtension } from "../bridge/secrets";
import { hashOf, inputText } from "../bridge/secrets/input";
import { approvalText } from "../bridge/secrets/keys";
import type { PendingRequest } from "../bridge/secrets/broker";
import { loopbackFile } from "../bridge/peer";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const haveUv = Bun.which("uv") !== null && existsSync(join(import.meta.dir, "..", ".venv"));
const VALUE = "e2e-not-a-real-secret-7f3a91";
const KEYS = ["GM_SECRETS_SOCKET", "GROVE_SECRETS_SOCKET", "GM_SECRETS_DIR", "XDG_RUNTIME_DIR", "GM_LOOPBACK"];
const saved: Record<string, string | undefined> = {};
const SPKI_X25519 = Buffer.from("302a300506032b656e032100", "hex");

describe.skipIf(!haveUv && !process.env.CI)("grove secret and grove approve against the real bridge", () => {
  let fake: FakeHerdr;
  let home: string;
  let env: Record<string, string>;
  let bridge: ReturnType<typeof startBridge>;
  let ext: SecretsExtension;
  let phoneTimer: ReturnType<typeof setInterval>;
  let decision = "approve";
  const log: string[] = [];
  const realLog = console.log;

  // The phone: an Ed25519 key registered with the bridge, answering what is pending.
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const answered = new Set<string>();
  const phoneAnswers = async (r: PendingRequest) => {
    if (r.kind === "input") {
      const raw = Buffer.from(r.pubkey!, "base64");
      const e = generateKeyPairSync("x25519");
      const epk = e.publicKey.export({ format: "der", type: "spki" }).subarray(-32);
      const shared = diffieHellman({ privateKey: e.privateKey, publicKey: createPublicKey({ key: Buffer.concat([SPKI_X25519, raw]), format: "der", type: "spki" }) });
      const key = Buffer.from(hkdfSync("sha256", shared, Buffer.concat([epk, raw]), `grove-input-v1\n${r.id}`, 32));
      const iv = randomBytes(12);
      const c = createCipheriv("aes-256-gcm", key, iv);
      c.setAAD(Buffer.from(`${r.id}\n${r.nonce}`));
      const bytes = Buffer.concat([epk, iv, c.update(Buffer.from(VALUE)), c.final(), c.getAuthTag()]);
      const text = inputText({ request: r.id, name: r.name!, nonce: r.nonce, expires: r.expires, fingerprint: r.fingerprint!, ciphertextHash: hashOf(bytes), file: null });
      return ext.broker.provide({ device: "pixel", request: r.id, ciphertext: bytes.toString("base64"), signature: sign(null, Buffer.from(text), privateKey).toString("base64") });
    }
    const text = approvalText({ request: r.id, ref: r.ref, nonce: r.nonce, expires: r.expires, decision, scope: "once" });
    return ext.broker.decide({ device: "pixel", request: r.id, decision, scope: "once", signature: sign(null, Buffer.from(text), privateKey).toString("base64") });
  };

  const grove = async (args: string[]) => {
    const py = process.env.GROVE_E2E_PYTHON;
    const p = Bun.spawn(["uv", "run", ...(py ? ["--python", py] : []), "grove", ...args], {
      cwd: join(import.meta.dir, ".."),
      env: { ...process.env, ...env, GROVE_PACK: join(import.meta.dir, "..", "examples", "pack"), GROVE_DEV_ROOT: join(home, "dev"), UV_NO_SYNC: "1" },
      stdin: "ignore",
      stdout: "pipe",
      stderr: "pipe",
    });
    const timer = setTimeout(() => p.kill(), 90_000);
    const [out, err] = await Promise.all([new Response(p.stdout).text(), new Response(p.stderr).text()]);
    clearTimeout(timer);
    return { code: await p.exited, out, err };
  };

  beforeAll(async () => {
    home = mkdtempSync(join(tmpdir(), "gm-sec-e2e-"));
    env = { HOME: home, USERPROFILE: home, ...(process.platform === "win32" ? {} : { GM_LOOPBACK: "on" }) };
    for (const k of KEYS) {
      saved[k] = process.env[k];
      delete process.env[k];
    }
    console.log = (...a: unknown[]) => void log.push(a.join(" ")); // the bridge's log
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      name: "e2e",
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      // Only off Windows is the loopback listener asked for; on Windows it must come up by default.
      extensions: [secrets({ ...secretsConfigFromEnv(env), ...(process.platform === "win32" ? {} : { loopback: true }) })],
    });
    await bridge.ready;
    ext = bridge.extensions.find((x) => x.name === "secrets") as SecretsExtension;
    const { code } = ext.keys.newCode();
    const raw = publicKey.export({ format: "der", type: "spki" }).subarray(-32).toString("base64");
    expect(await ext.keys.register({ code, device: "pixel", name: "Pixel", publicKey: raw })).toBeNull();
    phoneTimer = setInterval(() => {
      for (const r of ext.broker.pending()) {
        if (answered.has(r.id)) continue;
        answered.add(r.id);
        void phoneAnswers(r).then((err) => err && log.push(`phone: ${err}`));
      }
    }, 50);
  });
  afterAll(() => {
    clearInterval(phoneTimer);
    console.log = realLog;
    for (const k of KEYS) saved[k] === undefined ? delete process.env[k] : (process.env[k] = saved[k]);
    bridge?.stop();
    fake?.close();
    rmSync(home, { recursive: true, force: true });
  });

  test("the secrets token file is this user's alone, and has its own token", async () => {
    const file = loopbackFile(ext.socketPath);
    expect(existsSync(file)).toBe(true);
    expect(JSON.parse(readFileSync(file, "utf8")).token).toMatch(/^[0-9a-f]{64}$/);
    if (process.platform !== "win32") return;
    const acl = Bun.spawnSync(["icacls", file]).stdout.toString();
    const who = acl.replace(file, "").split(/\r?\n/).map((l) => l.trim().match(/^(.+?):\(/)?.[1]?.toLowerCase()).filter(Boolean) as string[];
    const user = `\\${(process.env.USERNAME ?? "").toLowerCase()}`;
    expect(who.length).toBeGreaterThan(0);
    for (const w of who) expect(["nt authority\\system", "builtin\\administrators", user].some((n) => w.endsWith(n))).toBe(true);
    expect(who.some((w) => w.endsWith(user))).toBe(true);
  });

  test("grove secret run hands the value to the command's environment and nowhere else", async () => {
    // The command prints a hash of what it got: the value itself is not on any command line in this test either.
    const want = createHash("sha256").update(VALUE).digest("hex");
    const r = await grove(["secret", "run", "--env", "E2E_SECRET", "--", "python", "-c", "import hashlib, os; print('got', hashlib.sha256(os.environ['E2E_SECRET'].encode()).hexdigest())"]);
    expect({ code: r.code, got: r.out.trim() }).toEqual({ code: 0, got: `got ${want}` });
    for (const text of [r.out, r.err, log.join("\n"), readFileSync(join(home, ".config", "grove-bridge", "secrets", "audit.log"), "utf8")]) expect(text).not.toContain(VALUE);
  });

  test("grove approve exits 0 when the phone approves, and 20 when it denies", async () => {
    const yes = await grove(["approve", "e2e step", "--detail", "a made-up command", "--timeout", "60"]);
    expect({ code: yes.code, err: yes.err.includes("Traceback") }).toEqual({ code: 0, err: false });
    expect(yes.out).toContain("Approved");
    decision = "deny";
    const no = await grove(["approve", "e2e step two", "--timeout", "60"]);
    decision = "approve";
    expect(no.code).toBe(20);
  });

  test("with the bridge's file gone, grove approve says to restart it and exits 22", async () => {
    const file = loopbackFile(ext.socketPath);
    const keep = readFileSync(file);
    rmSync(file);
    const r = await grove(["approve", "x", "--timeout", "10"]);
    await Bun.write(file, keep);
    expect(r.code).toBe(22);
    expect(r.err).toContain("restart");
  });
});
