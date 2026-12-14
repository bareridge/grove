#!/usr/bin/env bun
// Points Claude Code's statusLine at scripts/statusline.ts so the phone can show
// plan limits. Keeps a backup, and chains any status line you already had.
//   bun scripts/install-statusline.ts            install
//   bun scripts/install-statusline.ts --remove   put the old setting back
import { copyFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

const dir = process.env.CLAUDE_CONFIG_DIR || join(homedir(), ".claude");
const file = join(dir, "settings.json");
const backup = join(dir, "settings.json.grove-mobile-backup");
const script = resolve(import.meta.dir, "statusline.ts");
const ours = `${process.execPath} ${script}`;

const settings = existsSync(file) ? JSON.parse(readFileSync(file, "utf8")) : {};
const current: string = settings.statusLine?.command ?? "";

if (process.argv.includes("--remove")) {
  if (!current.includes(script)) {
    console.log("The Grove Bridge status line isn't installed.");
    process.exit(0);
  }
  const chain = current.match(/--chain (\S+)/)?.[1];
  if (chain) settings.statusLine = { ...settings.statusLine, command: Buffer.from(chain, "base64").toString("utf8") };
  else delete settings.statusLine;
  writeFileSync(file, JSON.stringify(settings, null, 2) + "\n");
  console.log("Removed. Your previous status line is back.");
  process.exit(0);
}

if (current.includes(script)) {
  console.log("Already installed.");
  process.exit(0);
}
if (existsSync(file)) copyFileSync(file, backup);
const chain = current ? ` --chain ${Buffer.from(current).toString("base64")}` : "";
settings.statusLine = { type: "command", ...(settings.statusLine ?? {}), command: ours + chain };
writeFileSync(file, JSON.stringify(settings, null, 2) + "\n");
console.log(`Installed. Backup: ${backup}${current ? "\nYour previous status line still runs and is shown." : ""}\nRestart Claude Code sessions (or send a message) for plan limits to appear in the app.`);
