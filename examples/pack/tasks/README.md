# tasks

The pack's tasks: scripts that make working with one repo easier, run by `grove task <name>` (or `grove serve` for the one called `serve`) in a checkout of that repo. One folder per repo, one script per task:

```
tasks/
  <repo>/
    serve.ps1     Windows: .ps1, .cmd, .bat, .py
    serve.sh      WSL / Linux / macOS: .sh, .py, an executable
```

A task here is for anyone working on that repo. A developer's own tasks live in their own repo instead, in a folder named by `"tasks"` in their local `config.json`, and win over these. A repo's own way to run itself (`.wp-env.json`, a compose file, `package.json`'s `dev` script) needs no task at all: `grove serve` finds it.

A task runs in the checkout (`grove task` is run inside it: a worktree, or main), with Ctrl+C switched on and these set:

| Variable | What |
|---|---|
| `GROVE_REPO` | the repo's name |
| `GROVE_CHECKOUT` | the checkout it runs in |
| `GROVE_BASE` | the repo's base clone, `<dev>/<repo>/main`: where data, caches and `*.local.json` live |
| `GROVE_TASK` | the task's name |

Names starting with `_` or `.` are helpers, never listed or run.
