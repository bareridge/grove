// `bun run vault:install`: downloads the vault's binary (bareridge/openbao's release for this
// machine), checks it against the checksum pinned in install.ts, and installs it into the
// vault folder (GM_VAULT_DIR). The machine's owner runs it; the bridge never downloads by itself.
//   bun run vault:install                      the release this bridge knows
//   GM_VAULT_VERSION=v2.7.3-grove.3 GM_VAULT_SHA256=<the package's sha256> bun run vault:install
import { defaultVaultDir } from "./bao";
import { installBao } from "./install";

if (process.argv[2] !== "install") {
  console.error("usage: bun run vault:install");
  process.exit(2);
}
const env = process.env;
try {
  await installBao({ dir: defaultVaultDir(env), tag: env.GM_VAULT_VERSION || undefined, sha256: env.GM_VAULT_SHA256 || undefined, log: (l) => console.log(l) });
  console.log("The vault's binary is installed. Turn the vault on with GM_VAULT=on and set it up from the phone.");
} catch (e: any) {
  console.error(e?.message ?? e);
  process.exit(1);
}
