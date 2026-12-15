// CLI and grove plugin contract 1 entry point for bridge/watchers/.
// Usage:
//   bun bridge/watchers/cli.ts grove-plugin info --json
//   bun bridge/watchers/cli.ts grove-plugin status --json
//   bun bridge/watchers/cli.ts grove-plugin action <id> --json [--row <row>] [--arg name=value]...
//   bun bridge/watchers/cli.ts list | sub <target> | unsub <target> | check | remove <target> | command <text...>
import { PluginError, pluginAction, pluginInfo, pluginStatus } from "./plugin";
import { loadMonitors, loadState, watchersPaths } from "./store";

interface ParsedCli {
  monitorsFile?: string;
  stateFile?: string;
  json: boolean;
  row?: string;
  args: Record<string, string>;
  positionals: string[];
}

function parseCliArgs(argv: string[]): ParsedCli {
  const out: ParsedCli = { json: false, args: {}, positionals: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--json") {
      out.json = true;
    } else if (a === "--monitors" && i + 1 < argv.length) {
      out.monitorsFile = argv[++i];
    } else if (a === "--state" && i + 1 < argv.length) {
      out.stateFile = argv[++i];
    } else if (a === "--row" && i + 1 < argv.length) {
      out.row = argv[++i];
    } else if (a === "--arg" && i + 1 < argv.length) {
      const kv = argv[++i];
      const eq = kv.indexOf("=");
      if (eq <= 0) throw new PluginError(`Invalid --arg '${kv}', expected name=value`, "bad_args");
      out.args[kv.slice(0, eq)] = kv.slice(eq + 1);
    } else {
      out.positionals.push(a);
    }
  }
  return out;
}

export async function runWatchersCli(
  argv: string[],
  env: Record<string, string | undefined> = process.env,
): Promise<{ exitCode: number; stdout: string; stderr: string }> {
  let parsed: ParsedCli;
  try {
    parsed = parseCliArgs(argv);
  } catch (err: any) {
    const msg = err?.message ?? String(err);
    return {
      exitCode: 1,
      stdout: argv[0] === "grove-plugin" ? JSON.stringify({ error: "bad_args", message: msg }) : "",
      stderr: argv[0] === "grove-plugin" ? "" : msg,
    };
  }

  const paths = watchersPaths(env);
  const monitorsFile = parsed.monitorsFile ?? paths.monitorsFile;
  const stateFile = parsed.stateFile ?? paths.stateFile;
  const githubToken = env.GITHUB_TOKEN || env.GH_TOKEN || "";
  const isPlugin = parsed.positionals[0] === "grove-plugin";

  try {
    if (isPlugin) {
      const sub = parsed.positionals[1];
      if (sub === "info") {
        return { exitCode: 0, stdout: JSON.stringify(pluginInfo()), stderr: "" };
      }
      if (sub === "status") {
        const { monitors } = await loadMonitors(monitorsFile);
        const state = await loadState(stateFile);
        return { exitCode: 0, stdout: JSON.stringify(pluginStatus(monitors, state)), stderr: "" };
      }
      if (sub === "action") {
        const actionId = parsed.positionals[2];
        if (!actionId) throw new PluginError("action id is required", "bad_args");
        const res = await pluginAction(actionId, parsed.args, {
          monitorsFile,
          stateFile,
          checkOpts: { githubToken },
        });
        return {
          exitCode: 0,
          stdout: JSON.stringify({ ok: res.ok, message: res.message, ...(res.url ? { url: res.url } : {}) }),
          stderr: "",
        };
      }
      throw new PluginError(`Unknown grove-plugin subcommand '${sub ?? ""}'`, "bad_args");
    }

    const cmd = parsed.positionals[0] ?? "list";
    let res: { ok: true; message: string; url?: string };
    switch (cmd) {
      case "list":
      case "status":
        res = await pluginAction("list", {}, { monitorsFile, stateFile });
        break;
      case "sub":
        res = await pluginAction("sub", { target: parsed.positionals.slice(1).join(" ") }, { monitorsFile, stateFile });
        break;
      case "unsub":
        res = await pluginAction("unsub", { target: parsed.positionals.slice(1).join(" ") }, { monitorsFile, stateFile });
        break;
      case "remove":
        res = await pluginAction("remove", { target: parsed.positionals.slice(1).join(" ") }, { monitorsFile, stateFile });
        break;
      case "check":
        res = await pluginAction("check", {}, { monitorsFile, stateFile, checkOpts: { githubToken } });
        break;
      case "command":
        res = await pluginAction("command", { text: parsed.positionals.slice(1).join(" ") }, { monitorsFile, stateFile });
        break;
      default:
        throw new PluginError(
          `Unknown command '${cmd}'. Use: list | sub <id> | unsub <id> | check | remove <id> | command <text>`,
          "bad_args",
        );
    }

    return {
      exitCode: 0,
      stdout: parsed.json ? JSON.stringify(res) : res.message,
      stderr: "",
    };
  } catch (err: any) {
    const code = err instanceof PluginError ? err.code : "plugin_error";
    const message = err?.message ?? String(err);
    if (isPlugin || parsed.json) {
      return { exitCode: 1, stdout: JSON.stringify({ error: code, message }), stderr: "" };
    }
    return { exitCode: 1, stdout: "", stderr: message };
  }
}

if (import.meta.main) {
  const result = await runWatchersCli(process.argv.slice(2), process.env);
  if (result.stdout) console.log(result.stdout);
  if (result.stderr) console.error(result.stderr);
  process.exit(result.exitCode);
}
