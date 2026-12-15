import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { realpath } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { mobile } from "../bridge/mobile";
import type { FileAuditEntry } from "../bridge/mobile/files";
import { startBridge } from "../bridge/server";
import { startFakeHerdr, type FakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const PNG_BYTES = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d]);
const JPEG_BYTES = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]);
const GIF_BYTES = new TextEncoder().encode("GIF89a\x01\x00\x01\x00");
const WEBP_BYTES = new Uint8Array([0x52, 0x49, 0x46, 0x46, 0x10, 0x00, 0x00, 0x00, 0x57, 0x45, 0x42, 0x50]);
const SVG_TEXT = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>';
const HTML_TEXT = "<!doctype html><html><body><h1>Chart</h1><script>console.log(1)</script></body></html>";

describe("GET /file", () => {
  let root: string;
  let wt1: string;
  let wt2: string;
  let siblingEvil: string;
  let outsideDir: string;
  let uploadDir: string;
  let secretsDir: string;
  let vaultDir: string;
  let tokenFile: string;
  let notifyDir: string;
  let fake: FakeHerdr;
  let bridge: ReturnType<typeof startBridge>;
  let baseUrl: string;
  const audits: FileAuditEntry[] = [];

  beforeAll(async () => {
    root = await realpath(mkdtempSync(join(tmpdir(), "gm-files-")));
    wt1 = join(root, "wt1");
    wt2 = join(root, "wt2");
    siblingEvil = join(root, "wt1-evil");
    outsideDir = join(root, "outside");
    uploadDir = join(root, "uploads");
    secretsDir = join(root, "secrets");
    vaultDir = join(root, "vault");
    notifyDir = join(root, "notify");
    tokenFile = join(root, "op-token");

    for (const d of [wt1, wt2, siblingEvil, outsideDir, uploadDir, secretsDir, vaultDir, notifyDir]) {
      mkdirSync(d, { recursive: true });
    }
    mkdirSync(join(wt1, "charts"), { recursive: true });
    mkdirSync(join(wt1, ".git"), { recursive: true });
    mkdirSync(join(wt1, ".claude"), { recursive: true });

    // Valid files in wt1
    writeFileSync(join(wt1, "shot.png"), PNG_BYTES);
    writeFileSync(join(wt1, "photo.jpg"), JPEG_BYTES);
    writeFileSync(join(wt1, "anim.gif"), GIF_BYTES);
    writeFileSync(join(wt1, "pic.webp"), WEBP_BYTES);
    writeFileSync(join(wt1, "charts", "plot.svg"), SVG_TEXT);
    writeFileSync(join(wt1, "charts", "report.html"), HTML_TEXT);

    // Valid file in wt2 (pane w2:p1)
    writeFileSync(join(wt2, "other.png"), PNG_BYTES);

    // Valid file in uploadDir
    writeFileSync(join(uploadDir, "from-phone.png"), PNG_BYTES);

    // Forbidden files inside wt1
    writeFileSync(join(wt1, ".env"), "SECRET=123");
    writeFileSync(join(wt1, ".env.local"), "SECRET=456");
    writeFileSync(join(wt1, ".env.png"), PNG_BYTES);
    writeFileSync(join(wt1, ".claude", "settings.local.json"), '{"allow":[]}');
    writeFileSync(join(wt1, ".git", "config"), "[core]\n\trepositoryformatversion = 0\n");
    writeFileSync(join(wt1, ".git", "pic.png"), PNG_BYTES);

    // Outside & sibling & secrets files
    writeFileSync(join(outsideDir, "secret.png"), PNG_BYTES);
    writeFileSync(join(siblingEvil, "a.png"), PNG_BYTES);
    writeFileSync(join(secretsDir, "leak.png"), PNG_BYTES);
    writeFileSync(join(vaultDir, "vault.png"), PNG_BYTES);
    writeFileSync(join(notifyDir, "sub.png"), PNG_BYTES);
    writeFileSync(tokenFile, "ops_token_value");

    // Symlink escapes inside wt1
    symlinkSync(join(outsideDir, "secret.png"), join(wt1, "escape.png"));
    symlinkSync(join(wt1, ".env"), join(wt1, "link-env.png"));
    symlinkSync(outsideDir, join(wt1, "escape-dir"));

    // Wrong types & oversized file
    writeFileSync(join(wt1, "notes.txt"), "hello");
    writeFileSync(join(wt1, "app.js"), "console.log(1);");
    writeFileSync(join(wt1, "data.json"), '{"a":1}');
    writeFileSync(join(wt1, "doc.pdf"), "%PDF-1.4\n");
    writeFileSync(join(wt1, "bin.html"), new Uint8Array([0x00, 0x01, 0x02, 0x03]));
    writeFileSync(join(wt1, "fake.png"), "not a png");
    writeFileSync(join(wt1, "bad.svg"), "<html>not svg</html>");
    writeFileSync(join(wt1, "big.png"), new Uint8Array([...PNG_BYTES, ...new Uint8Array(2048)]));

    fake = await startFakeHerdr({
      workspaces: [
        { workspace_id: "w1", number: 1, label: "wt1", focused: true, pane_count: 1, tab_count: 1, active_tab_id: "w1:t1", agent_status: "idle" },
        { workspace_id: "w2", number: 2, label: "wt2", focused: false, pane_count: 1, tab_count: 1, active_tab_id: "w2:t1", agent_status: "idle" },
      ],
      panes: [
        { pane_id: "w1:p1", terminal_id: "t1", workspace_id: "w1", tab_id: "w1:t1", title: "claude", cwd: wt1, focused: true, agent: "claude", agent_id: "claude", status: "idle" },
        { pane_id: "w2:p1", terminal_id: "t2", workspace_id: "w2", tab_id: "w2:t1", title: "claude", cwd: wt2, focused: false, agent: "claude", agent_id: "claude", status: "idle" },
      ],
    });

    const boardDoc = {
      ...GROVE_DOC,
      rows: [
        { ...GROVE_DOC.rows[0], id: "demo\0" + wt1, path: wt1, folder: "wt1", workspace: "w1" },
        { ...GROVE_DOC.rows[0], id: "demo\0" + wt2, path: wt2, folder: "wt2", workspace: "w2" },
      ],
    };

    const env = {
      GM_SECRETS_DIR: secretsDir,
      GM_VAULT_DIR: vaultDir,
      GM_SECRETS_TOKEN_FILE: tokenFile,
      GM_NOTIFY_DIR: notifyDir,
    };

    bridge = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      uploadDir,
      env,
      runGrove: async () => JSON.stringify(boardDoc),
      extensions: [
        mobile({
          notifyDir,
          deliveries: {},
          maxFileBytes: 1024,
          auditFile: (e) => audits.push(e),
        }),
      ],
    });
    await bridge.ready;
    baseUrl = `http://127.0.0.1:${bridge.server.port}`;
  });

  afterAll(() => {
    bridge.stop();
    fake.close();
    rmSync(root, { recursive: true, force: true });
  });

  const getFile = (path?: string, pane?: string) => {
    const u = new URL(`${baseUrl}/file`);
    if (path !== undefined) u.searchParams.set("path", path);
    if (pane !== undefined) u.searchParams.set("pane", pane);
    return fetch(u);
  };

  test("serves PNG, JPEG, GIF, WebP, SVG, and HTML from the pane's worktree (absolute and relative) and from uploadDir", async () => {
    const pngRes = await getFile(join(wt1, "shot.png"), "w1:p1");
    expect(pngRes.status).toBe(200);
    expect(pngRes.headers.get("content-type")).toBe("image/png");
    expect(pngRes.headers.get("x-content-type-options")).toBe("nosniff");
    expect(pngRes.headers.get("cache-control")).toBe("no-store");
    expect(pngRes.headers.get("content-security-policy")).toBeNull();
    expect(new Uint8Array(await pngRes.arrayBuffer())).toEqual(PNG_BYTES);

    const jpgRes = await getFile("photo.jpg", "w1:p1");
    expect(jpgRes.status).toBe(200);
    expect(jpgRes.headers.get("content-type")).toBe("image/jpeg");

    const gifRes = await getFile("anim.gif", "w1:p1");
    expect(gifRes.status).toBe(200);
    expect(gifRes.headers.get("content-type")).toBe("image/gif");

    const webpRes = await getFile("pic.webp", "w1:p1");
    expect(webpRes.status).toBe(200);
    expect(webpRes.headers.get("content-type")).toBe("image/webp");

    const svgRes = await getFile("charts/plot.svg", "w1:p1");
    expect(svgRes.status).toBe(200);
    expect(svgRes.headers.get("content-type")).toBe("image/svg+xml");
    expect(svgRes.headers.get("content-security-policy")).toContain("sandbox allow-scripts");
    expect(svgRes.headers.get("referrer-policy")).toBe("no-referrer");
    expect(await svgRes.text()).toBe(SVG_TEXT);

    const htmlRes = await getFile("charts/report.html", "w1:p1");
    expect(htmlRes.status).toBe(200);
    expect(htmlRes.headers.get("content-type")).toBe("text/html; charset=utf-8");
    expect(htmlRes.headers.get("content-security-policy")).toContain("default-src 'none'");
    expect(htmlRes.headers.get("referrer-policy")).toBe("no-referrer");
    expect(await htmlRes.text()).toBe(HTML_TEXT);

    // uploadDir works with and without pane
    const upNoPane = await getFile(join(uploadDir, "from-phone.png"));
    expect(upNoPane.status).toBe(200);
    const upWithPane = await getFile(join(uploadDir, "from-phone.png"), "w1:p1");
    expect(upWithPane.status).toBe(200);
  });

  test("records an audit entry with path and metadata, never content", async () => {
    audits.length = 0;
    const res = await getFile("charts/report.html", "w1:p1");
    expect(res.status).toBe(200);
    expect(audits).toHaveLength(1);
    expect(audits[0]).toMatchObject({
      user: "local",
      path: await realpath(join(wt1, "charts", "report.html")),
      type: "text/html; charset=utf-8",
      bytes: HTML_TEXT.length,
      pane: "w1:p1",
    });
    expect(JSON.stringify(audits[0])).not.toContain("Chart");
  });

  test("refuses files outside allowed roots, .. traversal, sibling prefix, missing pane, and other pane's worktree", async () => {
    expect((await getFile(join(outsideDir, "secret.png"), "w1:p1")).status).toBe(403);
    expect((await getFile("../outside/secret.png", "w1:p1")).status).toBe(403);
    expect((await getFile(join(wt1, "..", "outside", "secret.png"), "w1:p1")).status).toBe(403);
    expect((await getFile(join(siblingEvil, "a.png"), "w1:p1")).status).toBe(403);
    // Worktree file without pane is refused
    expect((await getFile(join(wt1, "shot.png"))).status).toBe(403);
    // Another pane's worktree is refused
    expect((await getFile(join(wt2, "other.png"), "w1:p1")).status).toBe(403);
    // Root directory itself is refused
    expect((await getFile(wt1, "w1:p1")).status).toBe(403);
  });

  test("refuses symlink escapes", async () => {
    expect((await getFile("escape.png", "w1:p1")).status).toBe(403);
    expect((await getFile("link-env.png", "w1:p1")).status).toBe(403);
    expect((await getFile("escape-dir/secret.png", "w1:p1")).status).toBe(403);
  });

  test("refuses .env*, *.local.json, .git/, and secrets/vault/notify paths", async () => {
    expect((await getFile(".env", "w1:p1")).status).toBe(403);
    expect((await getFile(".env.local", "w1:p1")).status).toBe(403);
    expect((await getFile(".env.png", "w1:p1")).status).toBe(403);
    expect((await getFile(".claude/settings.local.json", "w1:p1")).status).toBe(403);
    expect((await getFile(".git/config", "w1:p1")).status).toBe(403);
    expect((await getFile(".git/pic.png", "w1:p1")).status).toBe(403);
    expect((await getFile(join(secretsDir, "leak.png"), "w1:p1")).status).toBe(403);
    expect((await getFile(join(vaultDir, "vault.png"), "w1:p1")).status).toBe(403);
    expect((await getFile(join(notifyDir, "sub.png"), "w1:p1")).status).toBe(403);
    expect((await getFile(tokenFile, "w1:p1")).status).toBe(403);
  });

  test("refuses oversized files (413) and unsupported or spoofed types (415)", async () => {
    expect((await getFile("big.png", "w1:p1")).status).toBe(413);
    for (const name of ["notes.txt", "app.js", "data.json", "doc.pdf", "bin.html", "fake.png", "bad.svg"]) {
      expect({ name, status: (await getFile(name, "w1:p1")).status }).toEqual({ name, status: 415 });
    }
  });

  test("returns 400 for missing/relative path without pane and 404 for unknown pane or missing file inside root", async () => {
    expect((await getFile()).status).toBe(400);
    expect((await getFile("shot.png")).status).toBe(400);
    expect((await getFile("missing.png", "w1:p1")).status).toBe(404);
    expect((await getFile("shot.png", "no:such")).status).toBe(404);
  });
});

describe("GET /file auth, Origin, CORS, and mobile toggle", () => {
  let root: string;
  let uploadDir: string;
  let fake: FakeHerdr;

  beforeAll(async () => {
    root = await realpath(mkdtempSync(join(tmpdir(), "gm-files-auth-")));
    uploadDir = join(root, "uploads");
    mkdirSync(uploadDir, { recursive: true });
    writeFileSync(join(uploadDir, "shot.png"), PNG_BYTES);
    fake = await startFakeHerdr();
  });

  afterAll(() => {
    fake.close();
    rmSync(root, { recursive: true, force: true });
  });

  test("enforces Tailscale login, allowUsers, Origin, and CORS headers", async () => {
    const trusted = "https://app.example.ts.net";
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: ["alice@example.com"],
      allowLocal: false,
      trustedOrigins: [trusted],
      uploadDir,
      runGrove: async () => JSON.stringify(GROVE_DOC),
      extensions: [mobile({ deliveries: {} })],
    });
    await b.ready;
    try {
      const url = `http://127.0.0.1:${b.server.port}/file?path=${encodeURIComponent(join(uploadDir, "shot.png"))}`;
      // No Tailscale header -> 401
      expect((await fetch(url)).status).toBe(401);
      // Wrong Tailscale user -> 403
      expect((await fetch(url, { headers: { "tailscale-user-login": "bob@example.com" } })).status).toBe(403);
      // Untrusted Origin -> 403
      expect((await fetch(url, { headers: { "tailscale-user-login": "alice@example.com", origin: "https://evil.example" } })).status).toBe(403);
      // Trusted Origin -> 200 with CORS
      const ok = await fetch(url, { headers: { "tailscale-user-login": "alice@example.com", origin: trusted } });
      expect(ok.status).toBe(200);
      expect(ok.headers.get("access-control-allow-origin")).toBe(trusted);
      // OPTIONS preflight from trusted Origin -> 204
      const pre = await fetch(url, { method: "OPTIONS", headers: { "tailscale-user-login": "alice@example.com", origin: trusted } });
      expect(pre.status).toBe(204);
      expect(pre.headers.get("access-control-allow-origin")).toBe(trusted);
      expect(pre.headers.get("access-control-allow-methods")).toContain("GET");
    } finally {
      b.stop();
    }
  });

  test("is not served when the mobile extension is off", async () => {
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: fake.socketPath,
      herdrBin: fake.herdrBin,
      allowUsers: [],
      allowLocal: true,
      uploadDir,
      runGrove: async () => JSON.stringify(GROVE_DOC),
    });
    await b.ready;
    try {
      const res = await fetch(`http://127.0.0.1:${b.server.port}/file?path=${encodeURIComponent(join(uploadDir, "shot.png"))}`);
      expect(res.status).toBe(404);
    } finally {
      b.stop();
    }
  });
});
