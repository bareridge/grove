// Installing the vault's binary: the fork's release for this machine (bareridge/openbao,
// built and smoke-tested in its own CI), checked against a SHA-256 that is written down
// in this file, not read from the release it checks. Run by the machine's owner on
// purpose (`bun run vault:install`); the bridge never downloads anything by itself.
//
// What it leaves in the vault folder: `bao` (`bao.exe`), `config/` (the fork's template and
// policy, which the bridge renders), and `bao.sha256`, the binary's own hash, which the
// bridge checks again at every start.
import { createHash } from "node:crypto";
import { chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { defaultVaultDir, ensureDir, paths, VaultError } from "./bao";

export const REPO = "bareridge/openbao";
export const DEFAULT_TAG = "v2.7.3-grove.2";

/** The SHA-256 of each package of a release, as that release's SHA256SUMS lists them. */
export const PINNED: Record<string, Record<string, string>> = {
  "v2.7.3-grove.2": {
    "bao-darwin-amd64.tar.gz": "4a3144883dbf6228abe40de098b3bbab3ec3e0e8c60d7082d2637c601b6c4001",
    "bao-darwin-arm64.tar.gz": "629b56e7747ffae18cdcd258c3cd3044fdd8af3b82e97144f0ac0ae6b4024847",
    "bao-linux-amd64.tar.gz": "be9ac720986d8e1c3e5fcbbe6f7e4cf48b676d270445a1881db4604570182d3d",
    "bao-linux-arm64.tar.gz": "3a65bc41735a66f40919f7ff82973299b425fd720d8cb5bc0a0ab9811aedae11",
    "bao-windows-amd64.zip": "4368fffcb4272eed45776088269b7cf3ca9197ae443bb00389e34530157791cc",
    "bao-windows-arm64.zip": "3851efda728e7c30c1b0cecd20907e6da4bb7ebb0059ef3914b2c031c8230e13",
  },
};

/** The package for a machine, named as the fork's releases name them. */
export function packageFor(platform: string = process.platform, arch: string = process.arch): string {
  const os = platform === "win32" ? "windows" : platform === "darwin" ? "darwin" : platform === "linux" ? "linux" : "";
  const cpu = arch === "x64" ? "amd64" : arch === "arm64" ? "arm64" : "";
  if (!os || !cpu) throw new VaultError(`There is no vault build for ${platform}/${arch}.`, "missing");
  return `bao-${os}-${cpu}.${os === "windows" ? "zip" : "tar.gz"}`;
}

export interface InstallOptions {
  dir?: string;
  tag?: string;
  /** The hash to trust for a release that isn't pinned above (GM_VAULT_SHA256): the package's own SHA-256. */
  sha256?: string;
  platform?: string;
  arch?: string;
  /** Tests give their own download. */
  fetch?: (url: string) => Promise<Uint8Array>;
  /** Tests give their own unpacking: (archive, into) -> void. Default: the system `tar`, which reads zip on Windows. */
  extract?: (archive: string, into: string) => void;
  log?: (line: string) => void;
}

const download = async (url: string) => {
  const r = await fetch(url, { redirect: "follow" });
  if (!r.ok) throw new VaultError(`Couldn't download ${url} (${r.status}).`, "missing");
  return new Uint8Array(await r.arrayBuffer());
};

const untar = (archive: string, into: string) => {
  const r = Bun.spawnSync(["tar", "-xf", archive, "-C", into]);
  if (!r.success) throw new VaultError("Couldn't unpack the vault's package (is `tar` installed?).", "missing");
};

/** Downloads, checks and installs the binary. Returns the installed binary's SHA-256. */
export async function installBao(o: InstallOptions = {}): Promise<string> {
  const log = o.log ?? (() => {});
  const platform = o.platform ?? process.platform;
  const dir = o.dir ?? defaultVaultDir(process.env);
  const tag = o.tag ?? DEFAULT_TAG;
  const pkg = packageFor(platform, o.arch);
  const want = PINNED[tag]?.[pkg] ?? o.sha256?.toLowerCase();
  if (!want || !/^[0-9a-f]{64}$/.test(want)) throw new VaultError(`${tag} isn't a release this bridge knows. To use it anyway, give the package's SHA-256 (GM_VAULT_SHA256).`, "missing");
  ensureDir(dir, platform);
  const bytes = await (o.fetch ?? download)(`https://github.com/${REPO}/releases/download/${tag}/${pkg}`);
  const got = createHash("sha256").update(bytes).digest("hex");
  if (got !== want) throw new VaultError(`The downloaded ${pkg} doesn't match its checksum: not installed.`, "tampered");
  log(`${pkg}: checksum matches`);

  const work = mkdtempSync(join(dir, ".install-"));
  try {
    const archive = join(work, pkg);
    writeFileSync(archive, bytes);
    const out = join(work, "x");
    mkdirSync(out);
    (o.extract ?? untar)(archive, out);
    // The package is one folder (bao-<os>-<cpu>/) holding bao, config/ and the licence.
    const top = readdirSync(out).length === 1 && existsSync(join(out, readdirSync(out)[0], "config")) ? join(out, readdirSync(out)[0]) : out;
    const p = paths(dir, platform);
    const bin = join(top, platform === "win32" ? "bao.exe" : "bao");
    if (!existsSync(bin) || !existsSync(join(top, "config", "grove.hcl.tmpl")) || !existsSync(join(top, "config", "grove-bridge-policy.hcl"))) throw new VaultError("The package doesn't have the files a vault build has.", "missing");
    mkdirSync(join(dir, "config"), { recursive: true });
    for (const f of ["grove.hcl.tmpl", "grove-bridge-policy.hcl"]) copyFileSync(join(top, "config", f), join(dir, "config", f));
    // A new file beside the old, then renamed over it: a running bao keeps its own copy.
    copyFileSync(bin, `${p.bin}.new`);
    if (platform !== "win32") chmodSync(`${p.bin}.new`, 0o755);
    renameSync(`${p.bin}.new`, p.bin);
    const sum = createHash("sha256").update(readFileSync(p.bin)).digest("hex");
    writeFileSync(p.sum, sum + "\n");
    log(`installed ${p.bin}`);
    return sum;
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
}
