# Bridge Protocol v1: schema and fixtures

The machine-readable half of [Bridge Protocol v1](../../docs/bridge-protocol.md), for clients in any language (TypeScript in grove-mobile, Kotlin in its Android app, Python in [`python/`](../../python/README.md) for the Grove TUI) to check themselves against one source of truth.

| File | What it is |
| --- | --- |
| `bridge-protocol.schema.json` | JSON Schema (draft 2020-12). Validate against `#/$defs/ToBridge` (anything a client sends), `#/$defs/FromBridge` (anything the bridge sends), `#/$defs/BridgeInfo` (`GET /info`'s body, and the `bridge` message's `bridge`), or `#/$defs/FileError` (`GET /file` error JSON). Each message is also its own definition: `#/$defs/to.watch`, `#/$defs/from.grove`, ... |
| `fixtures/valid/to/<t>.json` | One example of every message to the bridge, named for its `t`. Each validates against `ToBridge` |
| `fixtures/valid/from/<t>.json` | One example of every message from the bridge. Each validates against `FromBridge` |
| `fixtures/valid/info/*.json` | Examples of `GET /info`'s body |
| `fixtures/valid/file-error/*.json` | Examples of `GET /file`'s JSON error body |
| `fixtures/invalid/{to,from}/*.json` | Messages that must **not** validate: a client's validator should refuse each |

All data in the fixtures is made up.

## The rules the schema keeps

- **Additive.** Every object allows fields it doesn't list: a newer bridge may send more, and a client ignores what it doesn't know. A field the doc marks optional isn't `required` here.
- **Unknown message types.** `ToBridge` lists only v1's messages, so a client checking what it sends catches a typo. `FromBridge` lists v1's too, but a client must not reject a message whose `t` it doesn't know: skip it.
- **Extensions.** Some messages belong to an extension, and their descriptions say which: `notify.*`, `notices.*` and `notices` to `mobile`, `secrets.*` to `secrets`, `schedules.*` to `schedules`, `share.*` to `share`, `inbox.*` and `inbox` to `inbox`, `pins.*` and `pins` to `pins`, `feedback.*` to `feedback`. A bridge that doesn't list that extension in `bridge.extensions` answers them `unknown message <t>`.
- **Where they disagree, the bridge's code is right.** `test/schema.test.ts` holds them together: the schema has a definition for exactly the messages `docs/bridge-protocol.md` documents, every fixture and every JSON example in the doc validates, and so does every message a real bridge sends in a test session.

## Validating

TypeScript (ajv):

```ts
import Ajv from "ajv/dist/2020";
const schema = await Bun.file("protocol/v1/bridge-protocol.schema.json").json();
const ajv = new Ajv({ strict: false });
ajv.addSchema(schema);
const fromBridge = ajv.getSchema(`${schema.$id}#/$defs/FromBridge`)!;
fromBridge({ t: "version", version: "a1b2c3d" }); // true
```

Python (`jsonschema`): the client package ships a copy of this schema; see [`python/README.md`](../../python/README.md#validating).

```python
from grove_bridge_client import schema
schema.validate_from_bridge({"t": "version", "version": "a1b2c3d"})
```

## Versions

This folder is v1, as `bridge.protocol` is `1`. Additive changes edit it in place (with a fixture for anything new). A breaking change, if one is ever unavoidable, gets a `v2/` beside it, and v1 stays for bridges that still speak it.
