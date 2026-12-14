import { describe, expect, test } from "bun:test";
import { mobile } from "../bridge/mobile";
import { AppReleaseProxy, parseSha256, pickAppRelease, type GitHubRelease } from "../bridge/mobile/app-release";
import { startBridge } from "../bridge/server";

const RELEASES: GitHubRelease[] = [
  {
    tag_name: "v0.4.2-edge.10",
    draft: true,
    prerelease: true,
    published_at: "2026-04-02T00:00:00Z",
    html_url: "https://github.com/example/grove-mobile/releases/tag/v0.4.2-edge.10",
    assets: [{ id: 99, name: "grove-mobile-edge-0.4.2-edge.10.apk", size: 1000 }],
  },
  {
    tag_name: "v0.4.2-edge.5",
    draft: false,
    prerelease: true,
    published_at: "2026-04-01T12:00:00Z",
    html_url: "https://github.com/example/grove-mobile/releases/tag/v0.4.2-edge.5",
    assets: [
      { id: 21, name: "grove-mobile-edge-0.4.2-edge.5.apk", size: 2048 },
      { id: 22, name: "grove-mobile-edge-0.4.2-edge.5.apk.sha256", size: 90 },
    ],
  },
  {
    tag_name: "v0.4.2-edge.4",
    draft: false,
    prerelease: true,
    published_at: "2026-04-01T10:00:00Z",
    html_url: "https://github.com/example/grove-mobile/releases/tag/v0.4.2-edge.4",
    assets: [{ id: 20, name: "grove-mobile-edge-0.4.2-edge.4.apk", size: 2000 }],
  },
  {
    tag_name: "v0.4.1",
    draft: false,
    prerelease: false,
    published_at: "2026-03-30T00:00:00Z",
    html_url: "https://github.com/example/grove-mobile/releases/tag/v0.4.1",
    assets: [
      { id: 11, name: "grove-mobile-0.4.1.apk", size: 4096 },
      { id: 12, name: "grove-mobile-0.4.1.apk.sha256", size: 80 },
    ],
  },
  {
    tag_name: "v0.4.0",
    draft: false,
    prerelease: false,
    published_at: "2026-03-20T00:00:00Z",
    html_url: "https://github.com/example/grove-mobile/releases/tag/v0.4.0",
    assets: [{ id: 10, name: "grove-mobile-0.4.0.apk", size: 4000 }],
  },
];

const SHA = "a".repeat(64);

describe("pickAppRelease", () => {
  test("picks newest non-draft stable release with APK and optional sha256", () => {
    const r = pickAppRelease(RELEASES, "stable");
    expect(r?.tag).toBe("v0.4.1");
    expect(r?.version).toBe("0.4.1");
    expect(r?.assetName).toBe("grove-mobile-0.4.1.apk");
    expect(r?.assetId).toBe(11);
    expect(r?.sha256AssetId).toBe(12);
    expect(r?.prerelease).toBe(false);
  });

  test("picks newest non-draft edge pre-release with edge APK", () => {
    const r = pickAppRelease(RELEASES, "edge");
    expect(r?.tag).toBe("v0.4.2-edge.5");
    expect(r?.version).toBe("0.4.2-edge.5");
    expect(r?.assetName).toBe("grove-mobile-edge-0.4.2-edge.5.apk");
    expect(r?.assetId).toBe(21);
    expect(r?.sha256AssetId).toBe(22);
    expect(r?.prerelease).toBe(true);
  });

  test("ignores releases without an APK asset", () => {
    const onlyNotes: GitHubRelease[] = [{ tag_name: "v0.5.0", draft: false, prerelease: false, assets: [] }];
    expect(pickAppRelease(onlyNotes, "stable")).toBeNull();
  });

  test("parses sha256sum output and bare hex", () => {
    expect(parseSha256(`${SHA.toUpperCase()}  grove-mobile-0.4.1.apk\n`)).toBe(SHA);
    expect(parseSha256(SHA)).toBe(SHA);
    expect(parseSha256("not a hash")).toBe("");
  });
});

describe("AppReleaseProxy", () => {
  test("caches per channel and refreshes when requested", async () => {
    let calls = 0;
    let clock = 1000;
    const proxy = new AppReleaseProxy({
      repo: "example/grove-mobile",
      now: () => clock,
      cacheMs: 60_000,
      runGh: async (args) => {
        calls++;
        if (args.some((s) => s.includes("/releases/assets/"))) return `${SHA}  grove-mobile-0.4.1.apk\n`;
        return JSON.stringify(RELEASES);
      },
    });
    const a = await proxy.latest("stable");
    expect(a?.sha256).toBe(SHA);
    expect(calls).toBe(2);
    await proxy.latest("stable");
    expect(calls).toBe(2); // cached
    await proxy.latest("stable", true);
    expect(calls).toBe(4); // refreshed
    clock += 61_000;
    await proxy.latest("stable");
    expect(calls).toBe(6); // expired
  });
});

describe("bridge /app-release HTTP endpoints", () => {
  test("serves metadata and streams APK for requested channel", async () => {
    const apkBytes = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 1, 2, 3, 4]);
    let ghCalls = 0;
    const seenRepos: string[] = [];
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: "/nonexistent/herdr.sock",
      herdrBin: "herdr",
      webRoot: ".",
      allowUsers: [],
      allowLocal: true,
      channel: "stable",
      env: { GM_RELEASE_REPO: "example/custom-mobile" },
      runGh: async (args) => {
        ghCalls++;
        seenRepos.push(args.join(" "));
        if (args.some((s) => s.includes("/releases/assets/"))) return `${SHA}  apk\n`;
        return JSON.stringify(RELEASES);
      },
      extensions: [
        mobile({
          deliveries: {},
          downloadReleaseAsset: async (repo, id) => {
            expect(repo).toBe("example/custom-mobile");
            expect(id).toBe(21);
            return apkBytes;
          },
        }),
      ],
    });
    try {
      const base = `http://127.0.0.1:${b.server.port}`;
      const stableRes = await fetch(`${base}/app-release`);
      expect(stableRes.status).toBe(200);
      expect(stableRes.headers.get("cache-control")).toBe("no-store");
      const stableJson: any = await stableRes.json();
      expect(stableJson.tag).toBe("v0.4.1");
      expect(stableJson.channel).toBe("stable");
      expect(stableJson.sha256).toBe(SHA);
      expect(stableJson.apkPath).toBe("/app-release/apk?channel=stable");
      expect(seenRepos[0]).toContain("repos/example/custom-mobile/releases");

      const beforeRefresh = ghCalls;
      await fetch(`${base}/app-release`);
      expect(ghCalls).toBe(beforeRefresh); // cached
      await fetch(`${base}/app-release?refresh=1`);
      expect(ghCalls).toBeGreaterThan(beforeRefresh); // refreshed

      const edgeApkRes = await fetch(`${base}/app-release/apk?channel=edge`);
      expect(edgeApkRes.status).toBe(200);
      expect(edgeApkRes.headers.get("content-type")).toBe("application/vnd.android.package-archive");
      expect(edgeApkRes.headers.get("content-disposition")).toContain("grove-mobile-edge-0.4.2-edge.5.apk");
      const got = new Uint8Array(await edgeApkRes.arrayBuffer());
      expect(got).toEqual(apkBytes);
    } finally {
      b.stop();
    }
  });

  test("returns 404 when no release matches and 502 when gh fails", async () => {
    let fail = false;
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: "/nonexistent/herdr.sock",
      herdrBin: "herdr",
      allowUsers: [],
      allowLocal: true,
      runGh: async () => {
        if (fail) throw new Error("gh not logged in");
        return JSON.stringify([]);
      },
      extensions: [mobile({ deliveries: {} })],
    });
    try {
      const base = `http://127.0.0.1:${b.server.port}`;
      const emptyMeta = await fetch(`${base}/app-release?channel=stable`);
      expect(emptyMeta.status).toBe(404);
      const emptyApk = await fetch(`${base}/app-release/apk?channel=stable`);
      expect(emptyApk.status).toBe(404);

      fail = true;
      const errMeta = await fetch(`${base}/app-release?channel=stable&refresh=1`);
      expect(errMeta.status).toBe(502);
      expect((await errMeta.json()).error).toContain("gh not logged in");
    } finally {
      b.stop();
    }
  });

  test("is not served when the mobile extension is off", async () => {
    const b = startBridge({
      host: "127.0.0.1",
      port: 0,
      socketPath: "/nonexistent/herdr.sock",
      herdrBin: "herdr",
      allowUsers: [],
      allowLocal: true,
    });
    try {
      const base = `http://127.0.0.1:${b.server.port}`;
      expect((await fetch(`${base}/app-release`)).status).toBe(404);
      expect((await fetch(`${base}/app-release/apk`)).status).toBe(404);
    } finally {
      b.stop();
    }
  });
});
