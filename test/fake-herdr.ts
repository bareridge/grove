// A stand-in for the herdr server's socket API and its observe command,
// shaped after herdr 0.9.x (src/api/schema and src/client/terminal_sessions.rs).
import { createServer, type Server, type Socket } from "node:net";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { socketAddress } from "../bridge/herdr";

// The fake observe CLI (fake-herdr-cli.ts) as a real binary: Windows can't spawn
// a shell script, and a binary spawns the same everywhere. Built with
// `bun build --compile` and kept in tmpdir under a hash of its source and the
// Bun version, so it is built once rather than left behind by every run.
function fakeCli(): string {
  const src = join(import.meta.dir, "fake-herdr-cli.ts");
  const key = Bun.hash(readFileSync(src, "utf8") + Bun.version).toString(36);
  const dir = join(tmpdir(), `gm-fake-cli-${key}`);
  const out = join(dir, process.platform === "win32" ? "herdr.exe" : "herdr");
  if (existsSync(out)) return out;
  mkdirSync(dir, { recursive: true });
  const build = mkdtempSync(join(dir, "build-"));
  const tmp = join(build, process.platform === "win32" ? "herdr.exe" : "herdr");
  const r = Bun.spawnSync([process.execPath, "build", "--compile", src, "--outfile", tmp], { stdout: "ignore", stderr: "pipe" });
  if (r.exitCode !== 0) throw new Error(`building the fake herdr CLI failed: ${r.stderr.toString()}`);
  if (!existsSync(out)) renameSync(tmp, out);
  rmSync(build, { recursive: true, force: true });
  return out;
}

export interface FakeHerdr {
  socketPath: string;
  herdrBin: string;
  calls: { method: string; params: any }[];
  setStatus(paneId: string, status: string): void;
  setScreen(paneId: string, text: string): void;
  /** Answer typing (send_text, send_keys) only after this many ms, as a busy herdr might. */
  setTypingDelay(ms: number): void;
  /** For each typing request, how many earlier ones were still unanswered when it arrived. */
  typingOverlap: number[];
  push(event: unknown): void;
  close(): void;
}

export function snapshotFor(panes: any[], extra?: { workspaces: any[] }) {
  if (extra)
    return {
      version: "0.9.5",
      protocol: 22,
      focused_pane_id: panes[0]?.pane_id ?? "",
      workspaces: extra.workspaces,
      tabs: extra.workspaces.map((w) => ({ tab_id: `${w.workspace_id}:t1`, workspace_id: w.workspace_id, number: 1, label: "main", focused: false, pane_count: w.pane_count, agent_status: w.agent_status })),
      panes,
      layouts: [],
      agents: [],
    };
  return {
    version: "0.9.5",
    protocol: 22,
    focused_pane_id: "w1:p1",
    workspaces: [
      { workspace_id: "w1", number: 1, label: "api (grove)", focused: true, pane_count: 2, tab_count: 1, active_tab_id: "w1:t1", agent_status: "blocked" },
    ],
    tabs: [{ tab_id: "w1:t1", workspace_id: "w1", number: 1, label: "main", focused: true, pane_count: 2, agent_status: "blocked" }],
    panes,
    layouts: [
      {
        workspace_id: "w1",
        tab_id: "w1:t1",
        zoomed: false,
        area: { x: 0, y: 0, width: 160, height: 40 },
        focused_pane_id: "w1:p1",
        panes: [
          { pane_id: "w1:p1", focused: true, rect: { x: 0, y: 0, width: 100, height: 40 } },
          { pane_id: "w1:p2", focused: false, rect: { x: 100, y: 0, width: 60, height: 40 } },
        ],
        splits: [],
      },
    ],
    agents: [],
  };
}

export function startFakeHerdr(opts?: { panes?: any[]; workspaces?: any[] }): Promise<FakeHerdr> {
  const dir = mkdtempSync(join(tmpdir(), "gm-fake-"));
  const socketPath = join(dir, "herdr.sock");
  const panes = opts?.panes ?? [
    {
      pane_id: "w1:p1",
      terminal_id: "term_1",
      workspace_id: "w1",
      tab_id: "w1:t1",
      focused: true,
      agent: "claude",
      agent_status: "blocked",
      terminal_title_stripped: "Fix login bug",
      cwd: "/home/me/api",
      agent_session: { source: "herdr:claude", agent: "claude", kind: "id", value: "5b0c3a1e-7f2d-4c11-9a8e-1f2e3d4c5b6a" },
    } as any,
    { pane_id: "w1:p2", terminal_id: "term_2", workspace_id: "w1", tab_id: "w1:t1", focused: false, agent_status: "unknown", cwd: "/home/me/dev" },
  ];
  const calls: { method: string; params: any }[] = [];
  const typingOverlap: number[] = [];
  let typingDelay = 0;
  let typingOpen = 0;
  const subscribers = new Set<Socket>();
  const screens = new Map<string, string>();

  const server: Server = createServer((sock) => {
    sock.setEncoding("utf8");
    let buf = "";
    sock.on("data", (chunk: string) => {
      buf += chunk;
      let nl: number;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl);
        buf = buf.slice(nl + 1);
        const req = JSON.parse(line);
        calls.push({ method: req.method, params: req.params });
        // Like real herdr, close after answering anything but a subscription.
        const reply = (result: unknown) => {
          sock.write(JSON.stringify({ id: req.id, result }) + "\n");
          if (req.method !== "events.subscribe") sock.end();
        };
        switch (req.method) {
          case "session.snapshot":
            reply({ type: "session_snapshot", snapshot: snapshotFor(panes, opts?.workspaces ? { workspaces: opts.workspaces } : undefined) });
            break;
          case "pane.read":
            reply({
              type: "pane_read",
              read: { pane_id: req.params.pane_id, workspace_id: "w1", tab_id: "w1:t1", source: req.params.source, format: "text", text: screens.get(req.params.pane_id) ?? "", revision: 1, truncated: false },
            });
            break;
          case "workspace.create":
          case "workspace.rename":
          case "workspace.close":
            reply({ type: "ok" });
            break;
          case "pane.send_text":
          case "pane.send_keys":
            typingOverlap.push(typingOpen++);
            setTimeout(() => {
              typingOpen--;
              reply({ type: "ok" });
            }, typingDelay);
            break;
          case "events.subscribe":
            subscribers.add(sock);
            sock.on("close", () => subscribers.delete(sock));
            reply({ type: "subscription_started" });
            break;
          default:
            sock.write(JSON.stringify({ id: req.id, error: { code: "unknown_method", message: req.method } }) + "\n");
        }
      }
    });
    sock.on("error", () => {});
  });

  const herdrBin = fakeCli();
  return new Promise((resolve) => {
    // Listen where herdr does: the path itself, or on Windows the pipe named after it.
    server.listen(socketAddress(socketPath), () =>
      resolve({
        socketPath,
        herdrBin,
        calls,
        setStatus(paneId, status) {
          const p = panes.find((x) => x.pane_id === paneId);
          if (p) p.agent_status = status;
        },
        setScreen(paneId, text) {
          screens.set(paneId, text);
        },
        setTypingDelay(ms) {
          typingDelay = ms;
        },
        typingOverlap,
        push(event) {
          for (const s of subscribers) s.write(JSON.stringify(event) + "\n");
        },
        close() {
          for (const s of subscribers) s.destroy();
          server.close(() => rmSync(dir, { recursive: true, force: true }));
        },
      }),
    );
  });
}
