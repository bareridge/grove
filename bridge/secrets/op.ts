// Reading from 1Password with the `op` CLI and a service account limited to one vault.
// The account's token lives on this machine only: a file only this user can read, or a
// systemd credential. It is handed to `op` through its environment for one call, and is
// never logged or sent anywhere.
import { execFile } from "node:child_process";
import { readFile, stat } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

/** What `op` printed for one reference; tests give a fake. Rejects with a message that has no value in it. */
export type RunOp = (args: string[], env: Record<string, string>) => Promise<string>;

export const runOp: RunOp = (args, env) =>
  new Promise((resolve, reject) =>
    execFile(process.env.GM_OP_BIN || "op", args, { env: { ...process.env, ...env }, timeout: 20000, maxBuffer: 1 << 20, windowsHide: true }, (err, out, errOut) => {
      if (!err) return resolve(String(out));
      // op's own message says what went wrong (not signed in, no such item); it never echoes a value.
      const line = String(errOut || "").split("\n").find((l) => l.trim()) ?? "";
      const clean = line.replace(/^\[ERROR\]\s*\d{4}\/\d\d\/\d\d \d\d:\d\d:\d\d\s*/, "").slice(0, 160);
      reject(new Error(clean || ((err as any).code === "ENOENT" ? "the op command isn't installed" : "op failed")));
    }),
  );

/** Where the service account's token is looked for: GM_SECRETS_TOKEN_FILE, a systemd credential, then the default file. */
export function tokenFile(env: Record<string, string | undefined> = process.env): string {
  if (env.GM_SECRETS_TOKEN_FILE) return env.GM_SECRETS_TOKEN_FILE;
  if (env.CREDENTIALS_DIRECTORY) return join(env.CREDENTIALS_DIRECTORY, "op-service-account-token");
  return join(env.HOME || homedir(), ".config", "grove-bridge", "op-service-account-token");
}

/** The token, read when needed. Refuses a file other users can read. */
export async function readToken(file: string): Promise<string> {
  let st;
  try {
    st = await stat(file);
  } catch {
    throw new Error(`no 1Password service account token at ${file}`);
  }
  if (process.platform !== "win32" && (st.mode & 0o077) !== 0) throw new Error(`${file} can be read by other users: chmod 600 it`);
  const token = (await readFile(file, "utf8")).trim();
  if (!token) throw new Error(`${file} is empty`);
  return token;
}

/** `readSecret` for the broker: `op read <ref>` with the service account's token. */
export function opReader(tokenPath: string, run: RunOp = runOp) {
  return async (ref: string): Promise<string> => {
    const token = await readToken(tokenPath);
    const out = await run(["read", "--no-newline", ref], { OP_SERVICE_ACCOUNT_TOKEN: token });
    return out;
  };
}
