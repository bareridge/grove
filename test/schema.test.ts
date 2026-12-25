// Keeps protocol/v1/ true: the JSON Schema has a definition for every message the doc lists
// (and no other), every fixture validates (or, under invalid/, doesn't), the doc's own JSON
// examples validate, and so does every message a real bridge sends in a session.
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import Ajv from "ajv/dist/2020";
import { startBridge } from "../bridge/server";
import { mobile } from "../bridge/mobile";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const root = join(import.meta.dir, "..");
const v1 = join(root, "protocol", "v1");
const lf = (text: string) => text.replace(/\r\n?/g, "\n");
const schema = JSON.parse(readFileSync(join(v1, "bridge-protocol.schema.json"), "utf8"));
const doc = lf(readFileSync(join(root, "docs", "bridge-protocol.md"), "utf8"));

// Not strict: ajv's strict mode also lints valid 2020-12 (a `required` in a oneOf branch).
// The schema itself is still checked against the 2020-12 meta-schema.
const ajv = new Ajv({ allErrors: true, strict: false });
ajv.addSchema(schema);
const validator = (def: string) => {
  const v = ajv.getSchema(`${schema.$id}#/$defs/${def}`);
  if (!v) throw new Error(`no $defs/${def} in the schema`);
  return v;
};
const toBridge = validator("ToBridge");
const fromBridge = validator("FromBridge");
const bridgeInfo = validator("BridgeInfo");
const fileError = validator("FileError");
const why = (v: ReturnType<typeof validator>) => ajv.errorsText(v.errors?.slice(0, 5));

const defsOf = (dir: "to" | "from") => Object.keys(schema.$defs).filter((k) => k.startsWith(`${dir}.`)).map((k) => k.slice(dir.length + 1)).sort();
const documented = (dir: "to" | "from") => {
  const re = new RegExp(`^### \`([^\`]+)\` \\(${dir} the bridge\\)\\s*$`);
  return [...new Set(doc.split("\n").map((l) => re.exec(l)?.[1]).filter((x): x is string => !!x))].sort();
};
const fixtures = (kind: string) =>
  readdirSync(join(v1, "fixtures", kind))
    .filter((f) => f.endsWith(".json"))
    .map((f) => ({ name: f.slice(0, -5), msg: JSON.parse(readFileSync(join(v1, "fixtures", kind, f), "utf8")) }));

describe("protocol/v1 schema", () => {
  test("defines exactly the messages docs/bridge-protocol.md documents, each direction", () => {
    expect(defsOf("to")).toEqual(documented("to"));
    expect(defsOf("from")).toEqual(documented("from"));
    expect(schema.$defs.ToBridge.oneOf.length).toBe(defsOf("to").length);
    expect(schema.$defs.FromBridge.oneOf.length).toBe(defsOf("from").length);
  });

  test("each message definition pins its `t`", () => {
    for (const dir of ["to", "from"] as const) for (const t of defsOf(dir)) expect(schema.$defs[`${dir}.${t}`].properties.t).toEqual({ const: t });
  });
});

describe("protocol/v1 fixtures", () => {
  for (const [dir, v] of [["to", toBridge], ["from", fromBridge]] as const) {
    test(`valid/${dir}: one per message, named for it, and each validates`, () => {
      const fs = fixtures(`valid/${dir}`);
      expect(fs.map((f) => f.name).sort()).toEqual(defsOf(dir));
      for (const f of fs) {
        expect(f.msg.t).toBe(f.name);
        expect({ f: f.name, ok: v(f.msg), why: why(v) }).toEqual({ f: f.name, ok: true, why: "No errors" });
      }
    });
    test(`invalid/${dir}: each is refused`, () => {
      const fs = fixtures(`invalid/${dir}`);
      expect(fs.length).toBeGreaterThan(3);
      for (const f of fs) expect({ f: f.name, ok: v(f.msg) }).toEqual({ f: f.name, ok: false });
    });
  }

  test("valid/info validates as GET /info's body", () => {
    for (const f of fixtures("valid/info")) expect({ ok: bridgeInfo(f.msg), why: why(bridgeInfo) }).toEqual({ ok: true, why: "No errors" });
  });

  test("valid/file-error validates as GET /file's error body", () => {
    for (const f of fixtures("valid/file-error")) expect({ ok: fileError(f.msg), why: why(fileError) }).toEqual({ ok: true, why: "No errors" });
  });
});

describe("docs/bridge-protocol.md's examples", () => {
  test("every JSON example of a message validates", () => {
    const blocks = [...doc.matchAll(/```json\n([\s\S]*?)```/g)].map((m) => m[1]);
    // A block holds one message, or several, one per line (continuation lines start with a space).
    const msgs = blocks.flatMap((b) => b.split(/\n(?=\{)/).map((s) => s.trim()).filter(Boolean)).map((s) => JSON.parse(s));
    expect(msgs.length).toBeGreaterThan(10);
    for (const m of msgs) expect({ t: m.t, ok: toBridge(m) || fromBridge(m) }).toEqual({ t: m.t, ok: true });
  });
});

describe("a real bridge's messages", () => {
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  beforeAll(async () => {
    fake = await startFakeHerdr();
    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [mobile({ deliveries: {} })],
    });
    await bridge.ready;
  });
  afterAll(() => {
    bridge.stop();
    fake.close();
  });

  test("validate against FromBridge, and what the client sent against ToBridge", async () => {
    const port = bridge.server.port;
    const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
    const got: any[] = [];
    ws.onmessage = (e) => got.push(JSON.parse(String(e.data)));
    await new Promise((r) => (ws.onopen = r));
    const sent: any[] = [
      { t: "grove.watch" },
      { t: "bridge.get" },
      { t: "watch", pane: "w1:p1", cols: 80, rows: 24 },
      { t: "send", id: 1, pane: "w1:p1", text: "hi", submit: true },
      { t: "keys", id: 2, pane: "w1:p1", keys: ["esc"] },
      // Not valid v1 (the schema refuses it), sent to see the bridge's error.
      { t: "keys", id: 3, pane: "w1:p1", keys: ["not a key"], invalid: true },
      { t: "send", id: 4, pane: "nope", text: "x" },
      { t: "commands", pane: "w1:p1" },
      { t: "epic.get", epic: "NOPE-1" },
      { t: "switch.get" },
      { t: "grove.do", id: 5, action: "open", repo: "nope", folder: "nope" },
      { t: "plugin.do", id: 6, plugin: "nope", action: "x" },
      { t: "update.check" },
      { t: "notify.get", id: 7 },
      { t: "notices.watch" },
      { t: "refresh" },
    ];
    for (const { invalid, ...m } of sent) {
      expect({ t: m.t, ok: toBridge(m) }).toEqual({ t: m.t, ok: !invalid });
      ws.send(JSON.stringify(m));
    }
    ws.send("not json");
    const want = ["bridge", "session", "grove", "frame", "ok", "error", "commands", "epic", "switch", "grove.result", "plugin.result", "update"];
    for (let i = 0; i < 300 && !want.every((t) => got.some((m) => m.t === t)); i++) await Bun.sleep(10);
    ws.close();
    expect(want.filter((t) => !got.some((m) => m.t === t))).toEqual([]);
    for (const m of got) expect({ t: m.t, ok: fromBridge(m), why: why(fromBridge) }).toEqual({ t: m.t, ok: true, why: "No errors" });
    const info = await (await fetch(`http://127.0.0.1:${port}/info`)).json();
    expect({ ok: bridgeInfo(info), why: why(bridgeInfo) }).toEqual({ ok: true, why: "No errors" });
    expect(info.extensions).toEqual(["mobile"]);
  });
});
