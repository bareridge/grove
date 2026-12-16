# The userspace contract

**Never break userspace.** People run grove for their work every day, from their own installed skills, their own `config.json` and state, on Windows, WSL, Linux and macOS. What they run today is the contract: a change that breaks it is a bug in the change, whatever the reason. This suite turns that rule into a test that runs on every pull request, so it does not depend on anyone remembering it.

It was written against `main` as it was. Its command, old-install and no-new-requirement tests also pass unchanged on the commit before GH-37's machine balancing, which is how they caught that change making `new-ticket` and `new-quick` need psutil (fixed in the PR that added this suite).

## What it pins

| File | What |
|---|---|
| `test_contract_commands.py` | The commands used day to day, with Jira and the fixture pack (`tests/pack`, a team's pack like any other): `new-ticket` (Jira, `--no-jira`, no token, GitHub issue, `--base`, refusals), `new-quick`, `publish` / `publish-quick`, `remove` (merged, unmerged, `--force`, the older `remove-ticket` / `remove-quick` names), `new-review`, `tickets`, `holders`, `deps`, `policy` (and `--set`), `setup status`, `board`, and inside herdr `open`, `close` and `remove`. Exit codes (0 done, 1 refused with nothing changed, 2 a usage error), the lines a skill or the user reads (the worktree's path on a line of its own, the `herdr workspace "..."` step, `(base <branch>)`, `ShortName ... (from "...")`, the policy table and its Jira block), what reached Jira, gh and herdr, and the files written into a worktree. |
| `test_contract_json.py` | The JSON other programs parse: `board --json` (the bridge's input), `board --json --local`, `info --json`, and every command and flag grove takes (`pinned/commands.txt`, from `info --json`'s `commands`). |
| `test_contract_skills.py` | Every `grove ...` call in the skills and `dev/CLAUDE.md`, pinned in `pinned/skill-calls.txt`: a user's installed skills can be older than their grove, so each pinned call must still be taken. `handoff --json`'s shape. Paths: what grove prints is the native path (`C:\dev\...` on Windows), `<dev>` with forward slashes or a trailing separator works the same, calls from inside a worktree (or a subfolder of one) find it, WSL is its own environment. |
| `test_contract_old_installs.py` | Old installs keep working: `config.json` with full repo entries (before `repos.local.json`) and `policy --init-local` moving them, old `repos.json` entries (a retired key, a tracker with no `type`, `"tracker": null`), the `~/.grove/pack` pointer, and `~/.grove` state files as older versions wrote them, or unreadable. |
| `test_contract_minimal.py` | No new requirement: with no bridge, no Bun, no psutil, no herdr and no network, a day's commands still work. psutil is needed only where it always was (`holders`, `remove`'s holder check), herdr only inside herdr. |
| `test_contract_shapes.py`, `test_contract_gate.py` | The contract's own rules, checked: a pin that cannot fail guards nothing. |

`pinned/` holds what today's grove gives, as data. A `.json` there is a document's **shape**: every field's name and the JSON types it was seen with, nested (`shapes.py`). The rule: every pinned field is still there, and its value is one of the pinned types. New fields, commands, flags and lines may be added; none removed or retyped. A `.txt` is a list of lines, each of which must still be there.

## How it runs

Like the rest of `tests/`: the real `grove.py` as a subprocess, in a sandbox (`tests/conftest.py`), with fakes on the far side of the wire (`userspace.py`): Jira is answered by a `sitecustomize.py` for `https://jira.example.invalid` from a JSON file; herdr is a CLI stub over a JSON file; gh is the sandbox's stub plus `gh issue view` and the board's "my PRs" query. `hide()` takes a tool (or psutil) away and `no_network()` refuses every connection off the machine. herdr and Bun are hidden by default, so a machine's own herdr server is never read.

```
uv run pytest tests/contract
```

It runs on every pull request and every push to main, including changes to the skills (Markdown, but part of the contract). It runs on GitHub on Linux, macOS and Windows, as the suite's first step.

**Windows on Linux.** With no Windows run on an integration branch's PRs, what differs on Windows is forced on Linux where it can be: `no_loadavg()` takes away the load average Windows lacks (`test_windows_load_with_no_load_average`, the case the suite's first Windows run failed on), and `<dev>` is given with forward slashes and a trailing separator. What only a real Windows machine shows is listed in the PR that last changed it, and checked there before an integration branch reaches main.

## Changing the contract

Adding to it is free: a new test, a new pinned field (`GROVE_CONTRACT_WRITE=1 uv run pytest tests/contract` rewrites `pinned/` from today's grove; review the diff), a new command.

**Changing it is a userspace change**, and the user's to approve. That is anything that removes or weakens what is pinned: a field gone, made optional or given a new type, a pinned line gone, a test line removed or changed, a test deleted. It must be:

1. a commit of its own, touching nothing outside `tests/contract/`,
2. whose message says `userspace change` and why (who relied on it, why it can go),
3. in a PR whose description names it by its subject line (saying the words is not enough), so the user sees it before approving.

The userspace gate (`.github/scripts/userspace_gate.py`: GitHub's `userspace-gate` job on every PR, or `userspace_gate.py origin/<base> --pr <N>` by hand) refuses a PR that does otherwise, and lists every userspace change it found in the run's summary. This README pins nothing and is free to change.
