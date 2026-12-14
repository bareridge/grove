## This team's repos
- `team-pack` is this pack (README: `<dev>/team-pack/main/README.md`); no tracker, so tuning the workflow asks nobody for a ticket.
- `work-app` is `protected`: every change a PR, whatever its policy says.
- `services` lives in WSL, the other shared repos on Windows.
- `workspace` resolves `data/` and `out/` to main with `python workspace.py`.

## Jira conventions
For repos whose tracker is `jira:PROJ` (the repo's policy).
- Site `jira.example.invalid`, project `PROJ`.
- New issues are type **Task**, never Story. Bug for defects; Sub-task under a Task.
- **Every ticket gets at least one label**, at creation. Reuse a label already in use rather than coining a variant.
- Statuses: Backlog, In Progress (start), **Awaiting Review** (review), **Done** (done), Declined (declined); `pack.json`'s `jira` holds the roles.

### Writing a description or comment
Descriptions and comments are HTML, which Jira turns into its own format. Keep them short: a reader skims the card.
- **Shape**: `<h2>Why</h2>`, `<h2>What</h2>`, `<h2>Done when</h2>`.

## Confluence conventions
- Space **PROJ**; never a personal space.
- **One page per topic**, not per ticket.
