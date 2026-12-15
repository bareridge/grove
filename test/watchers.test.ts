import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { mobile } from "../bridge/mobile";
import { checkAction, execPlugin, GrovePlugins, slimStatus } from "../bridge/plugins";
import { startBridge } from "../bridge/server";
import {
  findMonitor,
  loadMonitors,
  loadState,
  parseMonitor,
  pluginAction,
  pluginInfo,
  pluginStatus,
  runCycle,
  saveMonitors,
  saveState,
  watchers,
  watchersConfigFromEnv,
  watchersPaths,
  type Fetch,
  type Monitor,
} from "../bridge/watchers";
import { runWatchersCli } from "../bridge/watchers/cli";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

function tempDir(prefix: string): string {
  return mkdtempSync(join(tmpdir(), prefix));
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("watchers store", () => {
  test("watchersPaths resolves env overrides and defaults", () => {
    const home = join("/home", "alice");
    const defaultDir = join(home, ".config", "grove-bridge", "watchers");
    expect(watchersPaths({ HOME: home })).toEqual({
      dir: defaultDir,
      monitorsFile: join(defaultDir, "monitors.json"),
      stateFile: join(defaultDir, "state.json"),
    });
    const customDir = join("/var", "lib", "watchers");
    expect(watchersPaths({ GM_WATCHERS_DIR: customDir })).toEqual({
      dir: customDir,
      monitorsFile: join(customDir, "monitors.json"),
      stateFile: join(customDir, "state.json"),
    });
    const etcDir = join("/etc", "watchers");
    expect(watchersPaths({ GM_WATCHERS_FILE: join(etcDir, "m.json") }).stateFile).toBe(join(etcDir, "state.json"));
  });

  test("parseMonitor validates all 4 types and rejects malformed entries", () => {
    expect(parseMonitor({ id: "pr-42", type: "github_pr", repo: "acme/app", pr: 42 })).toEqual({
      id: "pr-42",
      type: "github_pr",
      repo: "acme/app",
      pr: 42,
      enabled: true,
    });
    expect(
      parseMonitor({ id: "wf-1", type: "github_workflow", repo: "acme/app", workflow: "ci.yml", branch: "main" }),
    ).toEqual({
      id: "wf-1",
      type: "github_workflow",
      repo: "acme/app",
      workflow: "ci.yml",
      branch: "main",
      enabled: true,
    });
    expect(parseMonitor({ id: "br-1", type: "github_branch", repo: "acme/app", branch: "release" })).toEqual({
      id: "br-1",
      type: "github_branch",
      repo: "acme/app",
      branch: "release",
      enabled: true,
    });
    expect(parseMonitor({ id: "hp-1", type: "http_ping", url: "https://status.example.test/health" })).toEqual({
      id: "hp-1",
      type: "http_ping",
      url: "https://status.example.test/health",
      enabled: true,
    });

    expect(typeof parseMonitor({ id: "bad id", type: "http_ping", url: "https://status.example.test" })).toBe("string");
    expect(typeof parseMonitor({ id: "pr", type: "github_pr", repo: "nope", pr: 1 })).toBe("string");
    expect(typeof parseMonitor({ id: "pr", type: "github_pr", repo: "acme/app", pr: 0 })).toBe("string");
    expect(typeof parseMonitor({ id: "hp", type: "http_ping", url: "ftp://example.test" })).toBe("string");
    expect(typeof parseMonitor({ id: "hp", type: "http_ping", url: "https://a.test", expected_status: 99 })).toBe(
      "string",
    );
    expect(
      typeof parseMonitor({ id: "pr", type: "github_pr", repo: "acme/app", pr: 1, worktree: "not-a-row" }),
    ).toBe("string");
  });

  test("loadMonitors, saveMonitors, loadState, saveState, and findMonitor", async () => {
    const dir = tempDir("gm-watchers-store-");
    try {
      const mFile = join(dir, "monitors.json");
      const sFile = join(dir, "state.json");

      expect(await loadMonitors(mFile)).toEqual({ monitors: [], warnings: [] });
      expect(await loadState(sFile)).toEqual({ monitors: {} });

      const list: Monitor[] = [
        { id: "acme-pr42", name: "Acme Auth Fix PR #42", type: "github_pr", repo: "acme/app", pr: 42, enabled: true },
        { id: "ci-main", name: "Main CI", type: "github_workflow", repo: "acme/app", workflow: "ci.yml", enabled: true },
      ];
      await saveMonitors(mFile, list);
      const loaded = await loadMonitors(mFile);
      expect(loaded.monitors).toEqual(list);
      expect(loaded.warnings).toEqual([]);

      await saveState(sFile, { monitors: { "acme-pr42": { state: "open", merged: false } }, last_checked: "2026-01-01T00:00:00Z" });
      expect((await loadState(sFile)).monitors["acme-pr42"]).toEqual({ state: "open", merged: false });

      expect(findMonitor(list, "ACME-PR42")?.id).toBe("acme-pr42");
      expect(findMonitor(list, "42")?.id).toBe("acme-pr42");
      expect(findMonitor(list, "pr42")?.id).toBe("acme-pr42");
      expect(findMonitor(list, "auth fix")?.id).toBe("acme-pr42");
      expect(findMonitor(list, "missing")).toBeNull();

      writeFileSync(mFile, "{not json", "utf8");
      await expect(loadMonitors(mFile)).rejects.toThrow(/Invalid JSON/);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("watchers engine", () => {
  const monitors: Monitor[] = [
    { id: "pr42", type: "github_pr", repo: "acme/app", pr: 42, enabled: true, worktree: "app/GH-42" },
    { id: "ci", type: "github_workflow", repo: "acme/app", workflow: "ci.yml", branch: "main", enabled: true },
    { id: "br", type: "github_branch", repo: "acme/app", branch: "main", enabled: true },
    { id: "hp", name: "API", type: "http_ping", url: "https://status.example.test/health", expected_status: 200, enabled: true },
    { id: "muted", type: "http_ping", url: "https://muted.example.test/", enabled: false },
  ];

  test("records baseline on first run and alerts on state transitions", async () => {
    let phase = 1;
    const fakeFetch: Fetch = async (input) => {
      const url = String(input);
      if (url.includes("/pulls/42")) {
        if (phase === 1) return jsonResponse({ state: "open", merged: false, comments: 1, title: "Fix auth", html_url: "https://github.com/acme/app/pull/42" });
        if (phase === 2) return jsonResponse({ state: "open", merged: false, comments: 3, title: "Fix auth", html_url: "https://github.com/acme/app/pull/42" });
        return jsonResponse({ state: "closed", merged: true, comments: 3, title: "Fix auth", html_url: "https://github.com/acme/app/pull/42" });
      }
      if (url.includes("/actions/workflows/")) {
        if (phase === 1) return jsonResponse({ workflow_runs: [{ id: 100, conclusion: "success", html_url: "https://github.com/acme/app/actions/runs/100" }] });
        if (phase === 2) return jsonResponse({ workflow_runs: [{ id: 101, conclusion: "failure", html_url: "https://github.com/acme/app/actions/runs/101" }] });
        return jsonResponse({ workflow_runs: [{ id: 102, conclusion: "success", html_url: "https://github.com/acme/app/actions/runs/102" }] });
      }
      if (url.includes("/commits/main")) {
        if (phase === 1) return jsonResponse({ sha: "aaaa11112222", commit: { message: "Initial" }, html_url: "https://github.com/acme/app/commit/aaaa11112222" });
        return jsonResponse({ sha: "bbbb33334444", commit: { message: "Add feature\n\ndetails" }, html_url: "https://github.com/acme/app/commit/bbbb33334444" });
      }
      if (url.includes("status.example.test")) {
        if (phase === 1) return new Response("ok", { status: 200 });
        if (phase === 2) return new Response("err", { status: 503 });
        return new Response("ok", { status: 200 });
      }
      throw new Error(`unexpected URL ${url}`);
    };

    const r1 = await runCycle(monitors, { monitors: {} }, { fetch: fakeFetch });
    expect(r1.checked).toBe(4);
    expect(r1.alerts).toEqual([]);
    expect(r1.errors).toEqual([]);

    phase = 2;
    const delivered: string[] = [];
    const r2 = await runCycle(monitors, r1.state, {
      fetch: fakeFetch,
      alert: (a) => {
        delivered.push(`${a.monitorId}:${a.priority}:${a.title}`);
      },
    });
    expect(r2.alerts.map((a) => `${a.monitorId}:${a.priority}`)).toEqual([
      "pr42:high",
      "ci:high",
      "br:default",
      "hp:high",
    ]);
    expect(delivered.length).toBe(4);
    expect(r2.alerts[0].worktree).toBe("app/GH-42");

    phase = 3;
    const r3 = await runCycle(monitors, r2.state, { fetch: fakeFetch });
    expect(r3.alerts.map((a) => `${a.monitorId}:${a.priority}:${a.title}`)).toEqual([
      "pr42:urgent:PR #42 merged",
      "ci:high:ci.yml (main) passed",
      "hp:high:API recovered",
    ]);
  });

  test("isolates per-monitor fetch errors and alert delivery failures", async () => {
    const m: Monitor[] = [
      { id: "broken", type: "github_pr", repo: "acme/app", pr: 1, enabled: true },
      { id: "hp", type: "http_ping", url: "https://status.example.test/health", enabled: true },
    ];
    const fakeFetch: Fetch = async (input) => {
      if (String(input).includes("/pulls/1")) return new Response("rate limit", { status: 403 });
      return new Response("down", { status: 500 });
    };

    const logs: string[] = [];
    const res = await runCycle(
      m,
      { monitors: { hp: { status_code: 200 } } },
      {
        fetch: fakeFetch,
        log: (l) => logs.push(l),
        alert: () => {
          throw new Error("delivery failed");
        },
      },
    );
    expect(res.checked).toBe(2);
    expect(res.errors.length).toBe(1);
    expect(res.errors[0].id).toBe("broken");
    expect(res.alerts.length).toBe(1);
    expect(logs.some((l) => l.includes("delivery failed"))).toBe(true);
  });
});

describe("watchers plugin contract 1 and CLI", () => {
  test("status and actions pass bridge slimStatus/checkAction and work via GrovePlugins", async () => {
    const dir = tempDir("gm-watchers-plugin-");
    try {
      const mFile = join(dir, "monitors.json");
      const sFile = join(dir, "state.json");
      await saveMonitors(mFile, [
        { id: "acme-pr42", name: "PR #42", type: "github_pr", repo: "acme/app", pr: 42, enabled: true, worktree: "app/GH-42" },
        { id: "health", name: "Health", type: "http_ping", url: "https://status.example.test/health", enabled: false },
      ]);
      await saveState(sFile, { monitors: { "acme-pr42": { state: "open", merged: false }, health: { status_code: 200 } } });

      expect(pluginInfo("1.2.0")).toEqual({ id: "watchers", name: "Watchers", contract: 1, version: "1.2.0" });

      const { monitors } = await loadMonitors(mFile);
      const state = await loadState(sFile);
      const rawStatus = pluginStatus(monitors, state);
      const slim = slimStatus(rawStatus);
      expect(slim.rows["app/GH-42"].badges[0].text).toBe("watch: PR #42");
      expect(slim.panel?.title).toBe("Watchers");
      expect(slim.panel?.items.length).toBe(2);

      // Verify bridge's checkAction accepts unsub, sub, list, command, add, remove.
      expect("argv" in checkAction(slim, { action: "unsub", args: { target: "acme-pr42" } }, () => true)).toBe(true);
      expect("argv" in checkAction(slim, { action: "sub", args: { target: "health" } }, () => true)).toBe(true);
      expect("argv" in checkAction(slim, { action: "command", args: { text: "unsub 42" } }, () => true)).toBe(true);

      // Run actions directly.
      const unsubRes = await pluginAction("command", { text: "unsub 42" }, { monitorsFile: mFile, stateFile: sFile });
      expect(unsubRes.ok).toBe(true);
      expect((await loadMonitors(mFile)).monitors.find((m) => m.id === "acme-pr42")?.enabled).toBe(false);

      const subRes = await pluginAction("sub", { target: "acme-pr42" }, { monitorsFile: mFile, stateFile: sFile });
      expect(subRes.ok).toBe(true);
      expect((await loadMonitors(mFile)).monitors.find((m) => m.id === "acme-pr42")?.enabled).toBe(true);

      const addRes = await pluginAction(
        "add",
        { id: "br-main", type: "github_branch", target: "acme/app@main", name: "Main Branch" },
        { monitorsFile: mFile, stateFile: sFile },
      );
      expect(addRes.ok).toBe(true);
      expect((await loadMonitors(mFile)).monitors.some((m) => m.id === "br-main")).toBe(true);

      const remRes = await pluginAction("remove", { target: "br-main" }, { monitorsFile: mFile, stateFile: sFile });
      expect(remRes.ok).toBe(true);
      expect((await loadMonitors(mFile)).monitors.some((m) => m.id === "br-main")).toBe(false);

      // End-to-end through CLI and GrovePlugins + execPlugin.
      const cliEnv = { ...process.env, GM_WATCHERS_FILE: mFile, GM_WATCHERS_STATE: sFile };
      const infoOut = await runWatchersCli(["grove-plugin", "info", "--json"], cliEnv);
      expect(infoOut.exitCode).toBe(0);
      expect(JSON.parse(infoOut.stdout).id).toBe("watchers");

      const statusOut = await runWatchersCli(["grove-plugin", "status", "--json"], cliEnv);
      expect(statusOut.exitCode).toBe(0);
      expect(JSON.parse(statusOut.stdout).panel.title).toBe("Watchers");

      const errOut = await runWatchersCli(["grove-plugin", "action", "unknown", "--json"], cliEnv);
      expect(errOut.exitCode).toBe(1);
      expect(JSON.parse(errOut.stdout).error).toBe("unknown_action");

      // Execute the real cli.ts through GrovePlugins.
      const baseRun = execPlugin();
      const gp = new GrovePlugins((argv, ms) => baseRun(["bun", ...argv], ms), () => {});
      gp.declare([
        {
          id: "watchers",
          name: "Watchers",
          command: [join(import.meta.dir, "..", "bridge", "watchers", "cli.ts"), "--monitors", mFile, "--state", sFile],
          contract: 1,
          available: true,
          why: "",
        },
      ]);
      gp.poll(true);
      for (let i = 0; i < 100 && !gp.view()[0]?.read; i++) await Bun.sleep(20);
      expect(gp.view()[0].read).toBe(true);
      expect(gp.view()[0].panel?.title).toBe("Watchers");

      const actResult = await gp.perform({ plugin: "watchers", action: "list" }, () => false);
      expect(actResult.ok).toBe(true);
      expect(actResult.message).toContain("acme-pr42");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("watchers bridge extension", () => {
  let fake: FakeHerdr;
  beforeAll(async () => {
    fake = await startFakeHerdr();
  });
  afterAll(() => fake.close());

  test("delivers alerts through mobile notifier into notices and history, and fails safe on missing/corrupt files", async () => {
    const dir = tempDir("gm-watchers-ext-");
    const mFile = join(dir, "monitors.json");
    const sFile = join(dir, "state.json");
    const notifyDir = join(dir, "notify");

    let statusToReturn = 200;
    const fakeFetch: Fetch = async () => new Response("status", { status: statusToReturn });

    let announce: ((n: any) => void) | undefined;
    const mob = mobile({ notifyDir, deliveries: {}, notifyBatchMs: 20 });
    const wat = watchers({
      ...watchersConfigFromEnv({ GM_WATCHERS_FILE: mFile, GM_WATCHERS_STATE: sFile, GM_WATCHERS_SECONDS: "60" }),
      fetch: fakeFetch,
      notify: (n) => announce?.(n),
    });

    let watExt: ReturnType<typeof wat> | null = null;
    const bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [
        (host) => {
          const m = mob(host);
          announce = (n) => (m as any).notifier.announce(n);
          return m;
        },
        (host) => {
          watExt = wat(host);
          return watExt;
        },
      ],
    });

    try {
      await bridge.ready;
      const ws = new WebSocket(`ws://127.0.0.1:${bridge.server.port}/ws`);
      const msgs: any[] = [];
      ws.onmessage = (e) => msgs.push(JSON.parse(String(e.data)));
      await new Promise((r) => (ws.onopen = r));
      ws.send(JSON.stringify({ t: "notices.watch" }));

      // Missing monitors.json fails safe.
      expect(await watExt!.tick()).toEqual([]);

      // Corrupt monitors.json fails safe.
      writeFileSync(mFile, "{bad", "utf8");
      expect(await watExt!.tick()).toEqual([]);

      // Valid monitor: first tick records baseline, second tick alerts on 503.
      await saveMonitors(mFile, [
        { id: "api-health", name: "API Health", type: "http_ping", url: "https://status.example.test/health", enabled: true },
      ]);
      expect(await watExt!.tick()).toEqual([]);

      statusToReturn = 503;
      const alerts = await watExt!.tick();
      expect(alerts.length).toBe(1);

      for (let i = 0; i < 100 && !msgs.some((m) => m.t === "notices"); i++) await Bun.sleep(20);
      const batch = msgs.find((m) => m.t === "notices");
      expect(batch?.notices?.[0]?.kind).toBe("agent");
      expect(batch?.notices?.[0]?.title).toBe("API Health down or changed");
      expect(batch?.notices?.[0]?.agent).toBe("watchers");

      ws.send(JSON.stringify({ t: "notices.history", id: 99, kind: "agent" }));
      for (let i = 0; i < 100 && !msgs.some((m) => m.id === 99); i++) await Bun.sleep(20);
      const hist = msgs.find((m) => m.id === 99);
      expect(hist?.notices?.some((n: any) => n.title === "API Health down or changed")).toBe(true);

      ws.close();
    } finally {
      bridge.stop();
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
