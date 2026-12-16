# CLAUDE.md — the bridge (`bridge/`)

Part of the grove repo, kept as its own folder of notes: paths below are from the repo's root, and the grove engine's own rules (`dev/CLAUDE.md`, `tests/contract/`: never break userspace) apply too. The bridge is optional: nothing in grove's Python imports it, and a grove user with no bridge sees no change.

The Grove Bridge: a Bun daemon, one per machine (`bridge/`), its protocol (`docs/bridge-protocol.md`, `protocol/v1/`), and a Python client (`python/`). The README says how it is shaped and how to run it; read it before a change.

## Principles
- **grove decides, the bridge relays.** Workflow rules live in grove and reach the bridge as `grove ... --json`; actions run `grove` commands, whose checks and refusals are passed on as they are. Never re-derive a grove rule in the bridge or a client. A feature that needs workflow data grove doesn't give yet needs a grove change first.
- **The JSON is a contract,** both grove's and the bridge's own. Read the fields you know, ignore the rest, never assume a field a grove might not send. Bridge Protocol v1 only adds: a new message or field, never a changed meaning.
- **The core stays core.** `bridge/server.ts` and what it imports serve every client; anything only some clients need (push, pairing) is an extension (`bridge/extension.ts`), like `bridge/mobile/`. The core never imports an extension (`test/extension.test.ts` checks).
- **Generic.** No company names, ticket keys, people, machine names, tailnet addresses or real data in code, tests, fixtures, commits or PRs. Personal values are settings or install parameters, never defaults.

## Working here
- Small PRs. Tests: `bun test`, `bun run typecheck`, and `cd python && uv run pytest` (grove's own tests are `uv run pytest` at the root, under the lock in the working notes) (CI runs them on every PR; keep them green). A fix comes with a test.
- Test data is made up, in the real shape (`test/*-fixture.ts`, `protocol/v1/fixtures/`).
- A change to the bridge's messages or HTTP endpoints updates, in the same PR: `docs/bridge-protocol.md` (`test/protocol.test.ts` fails until it does), the schema and a fixture in `protocol/v1/` (`test/schema.test.ts`), and the schema's copy in `python/grove_bridge_client/` (`test/release.test.ts`).
- Docs change in the same PR as the code they describe.
- Releases are tags `vX.Y.Z`, one version across `package.json`, `python/pyproject.toml` and `grove_bridge_client.__version__` (README: Releases).
- PR descriptions explain the why for a reader learning from them.
