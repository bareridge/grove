// Android APK release lookup and download proxy for the mobile extension.
// Uses the machine's authenticated `gh` CLI so phones on the tailnet can check for and
// download Android releases even when the repository is private, without storing a GitHub
// token on the phone.
import { execFile } from "node:child_process";
import type { RunGh } from "../grove-actions";
import type { Channel } from "../update";

export const DEFAULT_RELEASE_REPO = "bareridge/grove-mobile";
const CACHE_MS = 5 * 60_000;

const STABLE_TAG = /^v(\d+)\.(\d+)\.(\d+)$/;
const EDGE_TAG = /^v(\d+)\.(\d+)\.(\d+)-edge\.(\d+)$/;
const SHA256_RE = /\b([0-9a-fA-F]{64})\b/;

export interface GitHubAsset {
  id: number;
  name: string;
  size: number;
  browser_download_url?: string;
}

export interface GitHubRelease {
  tag_name: string;
  draft?: boolean;
  prerelease?: boolean;
  published_at?: string;
  html_url?: string;
  assets?: GitHubAsset[];
}

export interface AppReleaseInfo {
  tag: string;
  version: string;
  channel: Channel;
  prerelease: boolean;
  publishedAt: string;
  htmlUrl: string;
  assetName: string;
  assetId: number;
  size: number;
  sha256AssetId: number | null;
  sha256: string;
}

export interface AppReleasePublic {
  tag: string;
  version: string;
  channel: Channel;
  prerelease: boolean;
  publishedAt: string;
  htmlUrl: string;
  assetName: string;
  size: number;
  sha256: string;
  apkPath: string;
}

export type DownloadAsset = (repo: string, assetId: number) => Promise<ReadableStream<Uint8Array> | Uint8Array>;

/** Parse a `sha256sum` file ("<64 hex>  file.apk") or bare 64-hex string. */
export function parseSha256(text: string): string {
  const m = SHA256_RE.exec(text.trim());
  return m ? m[1].toLowerCase() : "";
}

function versionKey(tag: string, channel: Channel): number[] | null {
  if (channel === "edge") {
    const m = EDGE_TAG.exec(tag.trim());
    return m ? [Number(m[1]), Number(m[2]), Number(m[3]), Number(m[4])] : null;
  }
  const m = STABLE_TAG.exec(tag.trim());
  return m ? [Number(m[1]), Number(m[2]), Number(m[3]), 0] : null;
}

function compareKeys(a: number[], b: number[]): number {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d !== 0) return d;
  }
  return 0;
}

function pickApkAsset(assets: GitHubAsset[], channel: Channel): GitHubAsset | null {
  const apks = assets.filter((a) => typeof a?.name === "string" && a.name.endsWith(".apk") && typeof a.id === "number");
  if (!apks.length) return null;
  if (channel === "edge") {
    return apks.find((a) => a.name.includes("-edge-")) ?? apks[0];
  }
  return apks.find((a) => !a.name.includes("-edge-")) ?? apks[0];
}

/**
 * Pick the newest release matching [channel] from GitHub's `/releases` list:
 * - stable: non-draft, non-prerelease `vX.Y.Z` with a stable `.apk` asset
 * - edge: non-draft, prerelease `vX.Y.Z-edge.N` with an edge `.apk` asset
 */
export function pickAppRelease(releases: GitHubRelease[], channel: Channel): AppReleaseInfo | null {
  let best: { key: number[]; info: AppReleaseInfo } | null = null;
  for (const r of releases) {
    if (!r || r.draft) continue;
    const isPre = Boolean(r.prerelease);
    if (channel === "stable" && isPre) continue;
    if (channel === "edge" && !isPre) continue;
    const key = versionKey(String(r.tag_name ?? ""), channel);
    if (!key) continue;
    const assets = Array.isArray(r.assets) ? r.assets : [];
    const apk = pickApkAsset(assets, channel);
    if (!apk) continue;
    const shaAsset = assets.find((a) => a.name === `${apk.name}.sha256` && typeof a.id === "number") ?? null;
    const info: AppReleaseInfo = {
      tag: r.tag_name.trim(),
      version: r.tag_name.trim().replace(/^v/, ""),
      channel,
      prerelease: isPre,
      publishedAt: String(r.published_at ?? ""),
      htmlUrl: String(r.html_url ?? ""),
      assetName: apk.name,
      assetId: apk.id,
      size: typeof apk.size === "number" && apk.size >= 0 ? apk.size : 0,
      sha256AssetId: shaAsset ? shaAsset.id : null,
      sha256: "",
    };
    if (!best || compareKeys(key, best.key) > 0) best = { key, info };
  }
  return best?.info ?? null;
}

export function toPublicRelease(r: AppReleaseInfo): AppReleasePublic {
  return {
    tag: r.tag,
    version: r.version,
    channel: r.channel,
    prerelease: r.prerelease,
    publishedAt: r.publishedAt,
    htmlUrl: r.htmlUrl,
    assetName: r.assetName,
    size: r.size,
    sha256: r.sha256,
    apkPath: `/app-release/apk?channel=${r.channel}`,
  };
}

const defaultRunGh: RunGh = (args) =>
  new Promise((resolve, reject) => {
    execFile("gh", args, { encoding: "utf8", maxBuffer: 4 * 1024 * 1024, timeout: 30_000 }, (err, stdout, stderr) => {
      if (err) reject(new Error(stderr?.trim() || err.message));
      else resolve(stdout);
    });
  });

const defaultDownloadAsset: DownloadAsset = async (repo, assetId) => {
  const proc = Bun.spawn(["gh", "api", "-H", "Accept: application/octet-stream", `repos/${repo}/releases/assets/${assetId}`], {
    stdout: "pipe",
    stderr: "pipe",
  });
  return proc.stdout;
};

export interface AppReleaseProxyOptions {
  repo?: string;
  runGh?: RunGh;
  downloadAsset?: DownloadAsset;
  cacheMs?: number;
  now?: () => number;
}

export class AppReleaseProxy {
  private readonly repo: string;
  private readonly runGh: RunGh;
  private readonly downloadAsset: DownloadAsset;
  private readonly cacheMs: number;
  private readonly now: () => number;
  private readonly cache = new Map<Channel, { at: number; info: AppReleaseInfo | null }>();

  constructor(opts: AppReleaseProxyOptions = {}) {
    this.repo = opts.repo?.trim() || DEFAULT_RELEASE_REPO;
    this.runGh = opts.runGh ?? defaultRunGh;
    this.downloadAsset = opts.downloadAsset ?? defaultDownloadAsset;
    this.cacheMs = opts.cacheMs ?? CACHE_MS;
    this.now = opts.now ?? Date.now;
  }

  async latest(channel: Channel, refresh = false): Promise<AppReleaseInfo | null> {
    const hit = this.cache.get(channel);
    if (!refresh && hit && this.now() - hit.at < this.cacheMs) return hit.info;
    const raw = await this.runGh(["api", `repos/${this.repo}/releases?per_page=30`]);
    const list = JSON.parse(raw);
    if (!Array.isArray(list)) throw new Error("Unexpected response from GitHub Releases API.");
    const picked = pickAppRelease(list, channel);
    if (picked && picked.sha256AssetId != null) {
      try {
        const text = await this.runGh(["api", "-H", "Accept: application/octet-stream", `repos/${this.repo}/releases/assets/${picked.sha256AssetId}`]);
        picked.sha256 = parseSha256(text);
      } catch {
        // Checksum file is optional; leave sha256 empty if reading it fails.
      }
    }
    this.cache.set(channel, { at: this.now(), info: picked });
    return picked;
  }

  async download(channel: Channel, refresh = false): Promise<{ info: AppReleaseInfo; body: ReadableStream<Uint8Array> | Uint8Array } | null> {
    const info = await this.latest(channel, refresh);
    if (!info) return null;
    const body = await this.downloadAsset(this.repo, info.assetId);
    return { info, body };
  }
}
