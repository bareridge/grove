// MCP over stdio, for a client that starts its server as a process (`bun bridge/mcp/stdio.ts`).
// It reads this machine's groves and herdr itself, like the bridge does, so it needs no
// running bridge, no Tailscale and no port: the process is the client's own. Read-only unless
// started with --act (or GM_MCP_ACCESS=act). Messages are one JSON object per line.
// Logs go to stderr: stdout is the protocol's.
import { createInterface } from "node:readline";
import { accountFolders } from "../chat/accounts";
import { resolveSocketPath } from "../herdr";
import { Herdrs } from "../herdrs";
import { Groves, grovesFromEnv } from "../groves";
import { jiraFromEnv } from "../grove-actions";
import { McpServer, type Access } from "./rpc";
import { makeRuntime } from "./runtime";
import { makeTools } from "./tools";

export async function runStdio(input: NodeJS.ReadableStream, output: { write(s: string): unknown }, access: Access, env: Record<string, string | undefined> = process.env) {
  const specs = grovesFromEnv(env).specs;
  const herdrs: Herdrs = new Herdrs({ socketPath: resolveSocketPath(env), specs, env, accounts: (h) => accountFolders(groves, h) });
  const groves = new Groves(specs, { herdrError: (id) => herdrs.errorOf(id), jira: jiraFromEnv(env) });
  const rt = makeRuntime(groves, herdrs, env);
  const server = new McpServer(makeTools(rt), { name: "grove-bridge", version: "1" });
  const out = (o: unknown) => void output.write(JSON.stringify(o) + "\n");
  await herdrs.start().catch((e) => console.error(`herdr: ${e?.message ?? e}`));
  const release = rt.hold(); // one client, so the board is kept read for as long as it is connected
  herdrs.onChange((v) => rt.events.session(v, (p) => ({ workspace: p.workspace })));
  rt.events.session(herdrs.view, () => ({}));
  rt.events.on((e) => out(McpServer.notification(e)));

  const rl = createInterface({ input });
  const pending = new Set<Promise<unknown>>();
  rl.on("line", (line) => {
    if (!line.trim()) return;
    let m: any;
    try {
      m = JSON.parse(line);
    } catch {
      return out({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } });
    }
    const p = (async () => {
      const r = m?.method === "initialize" ? { jsonrpc: "2.0", id: m.id ?? null, result: server.initialize(m.params) } : await server.handle(m, access);
      if (r) out(r);
    })().finally(() => pending.delete(p));
    pending.add(p);
  });
  await new Promise<void>((resolve) => rl.once("close", resolve));
  await Promise.all(pending);
  release();
  herdrs.stop();
}

if (import.meta.main) {
  const access: Access = process.argv.includes("--act") || /^act$/i.test(process.env.GM_MCP_ACCESS ?? "") ? "act" : "read";
  console.error(`grove-bridge MCP on stdio (${access})`);
  await runStdio(process.stdin, process.stdout, access);
  process.exit(0);
}
