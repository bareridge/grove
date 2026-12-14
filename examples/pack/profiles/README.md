# profiles

Worktree setup a developer can choose: `profiles/<name>.json`, picked by `"profile": "<name>"` in their local `config.json` (in the pack's base clone). Committed, so others can use it. It is one of three layers, each overriding the one before key by key: grove's built-in setup (a `.venv` by uv for a Python project, `npm ci` / `npm install` for a Node one, main's `.env` copied), then the profile, then `config.json`'s own `"worktree"` section (that machine only).

```json
{
  "description": "What this profile is for.",
  "worktree": {
    "my-app": { "copy": ["config/dev_settings.py"], "run": ["make dev-assets"] }
  }
}
```

Per repo: `copy` (single small files from main; never folders, `data/`, `out/`, caches or `*.local.json`), `python` (`auto`, `uv-sync`, `requirements`, `none`), `node` (`auto`, `install`, `ci`, `none`), `run` (commands run in the new worktree) and `runInReview` (a review checkout skips `run` steps unless this is true: they would run the PR's code). Only paths and commands, never secrets. `grove policy <repo>` shows the setup a repo gets and where each value comes from.
