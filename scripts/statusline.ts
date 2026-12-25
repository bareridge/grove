#!/usr/bin/env bun
// Claude Code status line command. Saves what Claude Code reports (plan limits,
// cost, context window) for the Grove Bridge, then prints a one-line
// status. With `--chain <base64 command>` it runs your previous status line
// command with the same input and prints that instead.
import { spawnSync } from "node:child_process";
import { saveStatus, statusDir, summarize } from "../bridge/status";

const raw = await Bun.stdin.text();
let input: any = null;
try {
  input = JSON.parse(raw);
} catch {}

// grove's start script for an account with its own command (a gateway) sets this: that session's plan limits are
// not the person's own account's, so none are saved as its, and the account's are never shown for it.
const gateway = !!process.env.GROVE_ACCOUNT_COMMAND;
const summary = (i: any) => {
  const s = summarize(i);
  return gateway ? { ...s, limits: {}, gateway: true } : s;
};

if (input) {
  try {
    await saveStatus(statusDir(), typeof input.session_id === "string" ? input.session_id : undefined, summary(input));
  } catch {}
}

const i = process.argv.indexOf("--chain");
if (i > 0 && process.argv[i + 1]) {
  const cmd = Buffer.from(process.argv[i + 1], "base64").toString("utf8");
  const r = spawnSync("sh", ["-c", cmd], { input: raw, encoding: "utf8" });
  process.stdout.write(r.stdout ?? "");
} else if (input) {
  const s = summary(input);
  const parts = [s.modelName ?? s.model, s.context?.pct != null ? `ctx ${Math.round(s.context.pct)}%` : "", s.limits.fiveHour ? `5h ${Math.round(s.limits.fiveHour.pct)}%` : "", s.limits.sevenDay ? `7d ${Math.round(s.limits.sevenDay.pct)}%` : ""];
  console.log(parts.filter(Boolean).join(" · "));
}
