// The Model Context Protocol, the part that is the same on every transport: JSON-RPC 2.0
// messages in, answers out. `initialize`, `tools/list`, `tools/call`, `ping` and
// `logging/setLevel` are all an agent needs to read and drive grove; resources and prompts
// aren't offered (the capabilities say so). The transports are http.ts (Streamable HTTP, on
// the bridge) and stdio.ts (a process a local client starts).

/** What a connection may do: read the board, or also act on it. Chosen when the client connects. */
export type Access = "read" | "act";

export const PROTOCOL_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"];

export interface ToolOut {
  /** What the agent reads. An object or list is shown as JSON. */
  data: unknown;
  isError?: boolean;
}

export interface Tool {
  name: string;
  description: string;
  access: Access;
  inputSchema: Record<string, unknown>;
  run(args: Record<string, unknown>): Promise<ToolOut>;
}

/** What a tool throws to refuse with a reason the agent should read. */
export class Refusal extends Error {}

const MAX_OUT = 60_000;

const text = (data: unknown) => {
  const s = typeof data === "string" ? data : JSON.stringify(data, null, 1);
  return s.length > MAX_OUT ? s.slice(0, MAX_OUT) + "\n… (cut: ask for less)" : s;
};

type Id = string | number | null;
const ok = (id: Id, result: unknown) => ({ jsonrpc: "2.0", id, result });
const fail = (id: Id, code: number, message: string) => ({ jsonrpc: "2.0", id, error: { code, message } });

export class McpServer {
  constructor(
    private tools: Tool[],
    private info: { name: string; version: string },
  ) {}

  /** The tools a connection may see: an act tool isn't even listed to a read-only one. */
  visible(access: Access) {
    return this.tools.filter((t) => t.access === "read" || access === "act");
  }

  initialize(params: any) {
    const asked = typeof params?.protocolVersion === "string" ? params.protocolVersion : "";
    return {
      protocolVersion: PROTOCOL_VERSIONS.includes(asked) ? asked : PROTOCOL_VERSIONS[0],
      capabilities: { tools: { listChanged: false }, logging: {} },
      serverInfo: this.info,
      instructions:
        "Grove: one change = one branch = one worktree = one agent. Read the board with grove_board, then a worktree with grove_worktree. " +
        "Act tools (grove_start_quick, grove_prompt, ...) exist only on a connection made with access=act. " +
        "grove_events tells what happened (an agent waiting or finished, a PR changed) since an event id.",
    };
  }

  /**
   * One request or notification of a session. A notification (no id) gets no answer (null).
   * `initialize` is the transport's: it makes the session whose access this is.
   */
  async handle(msg: any, access: Access): Promise<object | null> {
    if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") {
      // A response to a request of ours (we make none) or junk: nothing to answer.
      return msg && "id" in msg && !("result" in msg) && !("error" in msg) ? fail(msg.id ?? null, -32600, "Invalid request") : null;
    }
    const id: Id | undefined = "id" in msg ? msg.id : undefined;
    if (id === undefined) return null; // notifications/initialized, notifications/cancelled, ...
    switch (msg.method) {
      case "ping":
        return ok(id, {});
      case "logging/setLevel":
        return ok(id, {});
      case "tools/list":
        return ok(id, {
          tools: this.visible(access).map((t) => ({
            name: t.name,
            description: t.description,
            inputSchema: t.inputSchema,
            annotations: { readOnlyHint: t.access === "read", destructiveHint: false, openWorldHint: false },
          })),
        });
      case "tools/call": {
        const name = msg.params?.name;
        const tool = this.tools.find((t) => t.name === name);
        if (!tool) return fail(id, -32602, `Unknown tool: ${String(name).slice(0, 60)}`);
        if (tool.access === "act" && access !== "act")
          return ok(id, {
            isError: true,
            content: [{ type: "text", text: `${tool.name} changes things, and this connection is read-only. Connect with access=act to use it.` }],
          });
        const args = msg.params?.arguments;
        if (args !== undefined && (typeof args !== "object" || args === null || Array.isArray(args))) return fail(id, -32602, "arguments is an object");
        try {
          const out = await tool.run(args ?? {});
          return ok(id, { content: [{ type: "text", text: text(out.data) }], ...(out.isError ? { isError: true } : {}) });
        } catch (e: any) {
          // A refusal, or grove's own words, as the tool's answer: the agent reads and adapts.
          const why = e instanceof Refusal ? e.message : String(e?.message ?? e).split("\n")[0];
          return ok(id, { isError: true, content: [{ type: "text", text: why }] });
        }
      }
      default:
        return fail(id, -32601, `Method not found: ${msg.method.slice(0, 60)}`);
    }
  }

  /** The notification an event goes out as: the standard logging one, which every client can show. */
  static notification(data: unknown) {
    return { jsonrpc: "2.0", method: "notifications/message", params: { level: "info", logger: "grove", data } };
  }
}
