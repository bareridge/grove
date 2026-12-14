import { afterAll, describe, expect, test } from "bun:test";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { channelFor, CHANNEL_BRANCH, checkForUpdate, checkState, currentChannel, ghChecks, githubRepo, PREVIOUS_KEY, type CheckState, type ReadChecks } from "../bridge/update";

const tmp = mkdtempSync(join(tmpdir(), "gm-update-"));
afterAll(() => rmSync(tmp, { recursive: true, force: true }));
// Each test runs a dozen or more git commands, and process start-up on Windows is slow
// enough to pass bun's 5s default, so these get longer.
const SLOW = 30_000;
// stdin closed: on Windows a push to a local bare repo with stdin left as a pipe takes seconds.
const git = (cwd: string, ...a: string[]) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", ...a], { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();

function repos() {
  const origin = join(tmp, `origin-${Math.random().toString(36).slice(2)}.git`);
  git(tmp, "init", "-q", "--bare", "-b", "main", origin);
  const work = join(tmp, `work-${Math.random().toString(36).slice(2)}`);
  git(tmp, "clone", "-q", origin, work);
  writeFileSync(join(work, "a.txt"), "1");
  git(work, "add", "."), git(work, "commit", "-qm", "one"), git(work, "push", "-q", "origin", "HEAD:main");
  const mine = join(tmp, `mine-${Math.random().toString(36).slice(2)}`);
  git(tmp, "clone", "-q", "-b", "main", origin, mine);
  const push = (file: string, text = "x") => {
    mkdirSync(join(work, file, ".."), { recursive: true });
    writeFileSync(join(work, file), text);
    git(work, "add", "."), git(work, "commit", "-qm", file), git(work, "push", "-q", "origin", "HEAD:main");
    return git(work, "rev-parse", "HEAD");
  };
  return { mine, push };
}

/** A check reader that answers from a table (anything missing has no checks) and counts its calls. */
function fakeChecks(states: Record<string, CheckState>) {
  const asked: string[] = [];
  const read: ReadChecks = async (sha) => (asked.push(sha), states[sha] ?? "none");
  return { read, asked };
}

describe("auto update", () => {
  test("up to date does nothing", async () => {
    const { mine } = repos();
    expect(await checkForUpdate({ root: mine })).toMatchObject({ updated: false, reason: "up to date" });
  }, SLOW);

  test("a web-only change fast-forwards and does not ask for a restart", async () => {
    const { mine, push } = repos();
    push("web/app.js");
    const r = await checkForUpdate({ root: mine });
    expect(r).toMatchObject({ updated: true, restart: false, files: ["web/app.js"] });
    expect(git(mine, "log", "--oneline", "-1")).toContain("web/app.js");
  }, SLOW);

  test("bridge code asks for a restart, and a moved lockfile reinstalls first", async () => {
    const { mine, push } = repos();
    push("bridge/server.ts");
    push("bun.lock");
    let installed = 0;
    const r = await checkForUpdate({ root: mine, install: async () => void installed++ });
    expect(r).toMatchObject({ updated: true, restart: true });
    expect(installed).toBe(1);
  }, SLOW);

  test("a dirty checkout, another branch or local commits are left alone", async () => {
    const a = repos();
    a.push("web/x.js");
    writeFileSync(join(a.mine, "a.txt"), "changed");
    expect(await checkForUpdate({ root: a.mine })).toMatchObject({ updated: false, reason: "uncommitted changes in the checkout" });
    git(a.mine, "checkout", "-q", "--", "a.txt");
    git(a.mine, "checkout", "-q", "-b", "feature");
    expect(await checkForUpdate({ root: a.mine })).toMatchObject({ updated: false, reason: "not on main" });
    git(a.mine, "checkout", "-q", "main");
    writeFileSync(join(a.mine, "local.txt"), "x");
    git(a.mine, "add", "."), git(a.mine, "commit", "-qm", "local");
    const r = await checkForUpdate({ root: a.mine });
    expect(r.updated).toBe(false);
    expect((r as any).reason).toContain("not a fast-forward");
  }, SLOW);
});

describe("channels", () => {
  test("GM_UPDATE_CHANNEL wins; unset, the edge branch is edge and anything else stable", () => {
    expect(channelFor(undefined, "main")).toBe("stable");
    expect(channelFor(undefined, "edge")).toBe("edge");
    expect(channelFor("", "feature")).toBe("stable");
    expect(channelFor("edge", "main")).toBe("edge");
    expect(channelFor(" Stable ", "edge")).toBe("stable");
    expect(channelFor("nightly", "edge")).toBe("edge"); // not a channel: ignored
    expect(CHANNEL_BRANCH).toEqual({ stable: "main", edge: "edge" });
  });

  test("the Windows install script maps each channel to the same branch", () => {
    // scripts/windows/install-bridge-task.ps1 keeps its own copy (it runs before any bun code).
    const ps1 = readFileSync(join(import.meta.dir, "..", "scripts", "windows", "install-bridge-task.ps1"), "utf8");
    const m = /\$ChannelBranch = @\{ stable = '([^']+)'; edge = '([^']+)' \}/.exec(ps1);
    expect(m && { stable: m[1], edge: m[2] }).toEqual(CHANNEL_BRANCH);
    expect(ps1).toContain("[ValidateSet('stable', 'edge')]");
    expect(ps1).toContain('set `"GM_UPDATE_CHANNEL=$Channel`"');
    // -Rollback reads the commit the bridge kept before its last update.
    expect(ps1).toContain(`$PreviousKey = '${PREVIOUS_KEY}'`);
    // The launcher runs the daemon's entry point.
    expect(ps1).toContain("bridge/main.ts");
  });

  test("an edge checkout follows origin/edge and leaves main alone", async () => {
    const { mine, push } = repos();
    git(mine, "push", "-q", "origin", "HEAD:edge");
    git(mine, "checkout", "-q", "-b", "edge", "--track", "origin/edge");
    expect(await currentChannel(mine, undefined)).toBe("edge");
    push("web/main-only.js"); // main moves; edge doesn't
    expect(await checkForUpdate({ root: mine, branch: "edge" })).toMatchObject({ updated: false, reason: "up to date" });
    expect(await checkForUpdate({ root: mine })).toMatchObject({ updated: false, reason: "not on main" });
    git(mine, "fetch", "-q", "origin", "main");
    git(mine, "push", "-q", "origin", "origin/main:edge"); // main promoted to edge
    const r = await checkForUpdate({ root: mine, branch: "edge" });
    expect(r).toMatchObject({ updated: true, files: ["web/main-only.js"] });
  }, SLOW);
});

describe("rollback record", () => {
  test("an update keeps the commit it moved from in the checkout's git config", async () => {
    const { mine, push } = repos();
    const before = git(mine, "rev-parse", "HEAD");
    push("web/app.js");
    expect(await checkForUpdate({ root: mine })).toMatchObject({ updated: true });
    expect(git(mine, "config", PREVIOUS_KEY)).toBe(before);
  }, SLOW);
});

describe("green only", () => {
  test("off by default: checks are never read", async () => {
    const { mine, push } = repos();
    push("web/app.js");
    const r = await checkForUpdate({ root: mine, checks: async () => { throw new Error("should not be asked"); } });
    expect(r).toMatchObject({ updated: true });
  }, SLOW);

  test("moves to the newest commit whose checks passed", async () => {
    const { mine, push } = repos();
    push("web/one.js");
    const two = push("web/two.js");
    const { read } = fakeChecks({ [two]: "passed" });
    const r = await checkForUpdate({ root: mine, requireChecks: true, checks: read });
    expect(r).toMatchObject({ updated: true, files: ["web/one.js", "web/two.js"] });
    expect(git(mine, "rev-parse", "HEAD")).toBe(two);
  }, SLOW);

  test("skips a newer commit still being checked, or failed, for an older green one", async () => {
    const { mine, push } = repos();
    const one = push("web/one.js");
    const two = push("bridge/server.ts");
    const three = push("web/three.js");
    const { read, asked } = fakeChecks({ [one]: "passed", [two]: "failed", [three]: "pending" });
    const r = await checkForUpdate({ root: mine, requireChecks: true, checks: read });
    // Only what reached `one` came in, so no bridge code and no restart.
    expect(r).toMatchObject({ updated: true, restart: false, files: ["web/one.js"] });
    expect(git(mine, "rev-parse", "HEAD")).toBe(one);
    expect(asked).toEqual([three, two, one]);
  }, SLOW);

  test("no checks yet means no update, said plainly", async () => {
    const { mine, push } = repos();
    const before = git(mine, "rev-parse", "HEAD");
    const sha = push("web/app.js");
    const r = await checkForUpdate({ root: mine, requireChecks: true, checks: fakeChecks({}).read });
    expect(r).toMatchObject({ updated: false, reason: `no green commit to move to: origin/main (${sha.slice(0, 7)}) has no checks yet` });
    expect(git(mine, "rev-parse", "HEAD")).toBe(before);
  }, SLOW);

  test("says why when the newest commit failed or is still running", async () => {
    const { mine, push } = repos();
    const sha = push("web/app.js");
    let r = await checkForUpdate({ root: mine, requireChecks: true, checks: fakeChecks({ [sha]: "failed" }).read });
    expect((r as any).reason).toEndWith("failed its checks");
    r = await checkForUpdate({ root: mine, requireChecks: true, checks: fakeChecks({ [sha]: "pending" }).read });
    expect((r as any).reason).toEndWith("has checks still running");
  }, SLOW);

  test("checks that can't be read (no gh, no login, offline) mean no update, and why", async () => {
    const { mine, push } = repos();
    const before = git(mine, "rev-parse", "HEAD");
    push("web/app.js");
    const r = await checkForUpdate({ root: mine, requireChecks: true, checks: async () => { throw new Error("gh is not installed"); } });
    expect(r).toMatchObject({ updated: false, reason: "can't read GitHub checks (gh is not installed), so not updating" });
    expect(git(mine, "rev-parse", "HEAD")).toBe(before);
  }, SLOW);

  test("ghChecks asks GitHub about the repo origin points at, and a non-GitHub origin can't be read", async () => {
    const calls: string[][] = [];
    const gh = async (args: string[]) => {
      calls.push(args);
      return args[1].endsWith("/status") ? JSON.stringify({ state: "pending", statuses: [] }) : JSON.stringify({ check_runs: [{ status: "completed", conclusion: "success" }] });
    };
    const read = ghChecks(gh, async () => "git@github.com:someone/grove-mobile.git");
    expect(await read("abc123", "/x")).toBe("passed");
    expect(calls.map((c) => c[1])).toEqual(["repos/someone/grove-mobile/commits/abc123/check-runs?per_page=100", "repos/someone/grove-mobile/commits/abc123/status"]);
    await expect(ghChecks(gh, async () => "C:/repos/origin.git")("abc123", "/x")).rejects.toThrow("origin isn't a GitHub repo");
  });

  test("checkState adds up check runs and statuses", () => {
    const run = (status: string, conclusion: string | null = null) => ({ status, conclusion });
    expect(checkState([], [])).toBe("none");
    expect(checkState([run("completed", "success"), run("completed", "skipped")], [{ state: "success" }])).toBe("passed");
    expect(checkState([run("completed", "success"), run("in_progress")], [])).toBe("pending");
    expect(checkState([], [{ state: "pending" }])).toBe("pending");
    expect(checkState([run("completed", "failure"), run("queued")], [])).toBe("failed");
    expect(checkState([run("completed", "success")], [{ state: "error" }])).toBe("failed");
    expect(checkState([run("completed", "cancelled")], [])).toBe("failed");
  });

  test("githubRepo reads https and ssh remotes", () => {
    expect(githubRepo("https://github.com/someone/grove-mobile.git")).toBe("someone/grove-mobile");
    expect(githubRepo("https://github.com/someone/grove-mobile")).toBe("someone/grove-mobile");
    expect(githubRepo("git@github.com:someone/grove-mobile.git\n")).toBe("someone/grove-mobile");
    expect(githubRepo("https://gitlab.com/someone/grove-mobile.git")).toBeNull();
  });
});
