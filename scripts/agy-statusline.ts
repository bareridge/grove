#!/usr/bin/env bun
// Antigravity status line command. Saves the plan quota agy reports (its statusLine hook,
// https://antigravity.google/docs/cli/statusline) for the Grove Bridge, then prints a
// one-line status. With `--chain <base64 command>` it runs your previous status line
// command with the same input and prints that instead. Nothing else of the payload is kept.
import { spawnSync } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import { agyQuota, saveAgyQuota } from "../bridge/status";

const raw = await Bun.stdin.text();
let input: any = null;
try {
  input = JSON.parse(raw);
} catch {}

const quota = input ? agyQuota(input) : null;
if (quota?.windows.length) {
  // The state folder this agy writes its conversations in: an account's own has its own.
  const transcript = typeof input.transcript_path === "string" ? input.transcript_path : "";
  const root = transcript.match(/^(.+?)[\\/]brain[\\/]/)?.[1] ?? join(process.env.HOME || homedir(), ".gemini", "antigravity-cli");
  try {
    await saveAgyQuota(root, quota);
  } catch {}
}

const i = process.argv.indexOf("--chain");
if (i > 0 && process.argv[i + 1]) {
  const cmd = Buffer.from(process.argv[i + 1], "base64").toString("utf8");
  // The shell agy itself would use: sh, or cmd on Windows.
  const r = spawnSync(cmd, { shell: true, input: raw, encoding: "utf8" });
  process.stdout.write(r.stdout ?? "");
} else if (input) {
  console.log([input.model?.display_name, ...(quota?.windows ?? []).map((w) => `${w.id} ${Math.round(w.pct)}%`)].filter(Boolean).join(" · "));
}
