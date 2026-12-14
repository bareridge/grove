## This team's repos
- `my-pack` is this pack (README: `<dev>/my-pack/main/README.md`); no tracker, so a change to the workflow is a quick change.
- `my-app` is `protected`: every change a PR, whatever its policy says.
- What runs only from a base clone: scheduled jobs, data and caches (the "Data lives once" rule).

## Jira conventions
For repos whose tracker is `jira:PROJ` (the repo's policy).
- Site `jira.example.com`, project `PROJ`.
- New issues are type **Task**. Bug for defects; Sub-task under a Task.
- **Assign a new ticket to the person it is created for**, at creation, unless they name someone else.
- **Every ticket gets at least one label**, at creation; reuse a label already in use.
- Statuses: the project's own; `pack.json`'s `jira` names the one for each role (start, review, done, declined).

### Writing a description or comment
- **Shape**: `<h2>Why</h2>` (the problem, one short paragraph), `<h2>What</h2>` (the deliverables, a list), `<h2>Done when</h2>` (how to tell it is finished).
- Keep them short: a reader skims the card.

## Confluence conventions
- Space `PROJ`; never a personal space.
- **One page per topic** (a system or process), not per ticket, linked both ways with the tickets that change it.
