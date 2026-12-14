---
name: review-pr
description: Review the pull request checked out in this review checkout (<dev>/<repo>/review-PR<N>, made by /start-review, grove new-review or grove tui's autoReview), read-only. Walks the change file by file against main, verifies its claims by running code (extracted functions, temp or in-memory databases, throwaway copies) rather than assuming, compiles it and runs the existing tests, and ends with GREEN LIGHT or CHANGES NEEDED, the reasons ranked by risk, what could not be verified, and a paste-ready review comment. Nothing is edited, committed, pushed or posted unless the user asks. With a brief asking for a second look (autoReview), it is a little critical but proportionate, and asks whether to post an approval, a request for changes or a comment. Use when the user says "review this PR", "/review-pr", "is PR 401 good to merge?", or "look over the changes" in a review-PR<N> folder.
---

# Review a PR, read-only

Run this inside a review checkout: `git rev-parse --show-toplevel` is `<dev>/<repo>/review-PR<N>` (`<dev>` is `C:\dev` on Windows, `~/dev` in WSL). If it is anything else (a ticket or quick worktree, a base clone), stop: say a review happens in its own checkout, which the launcher makes (`/start-review <repo> <N>`), offer that, and stop.

## Ground rules

These hold for the whole review unless the user explicitly asks otherwise, for that one thing:
- **Read-only.** No edits to the checkout's files, no commits, no pushes, no branches. Scratch work (extracted functions, copies, test databases, notes) goes in this session's scratchpad or a temp folder outside the checkout. If running the tests leaves untracked files that are not gitignored, delete exactly those afterwards, so `git status` is clean again.
- **Nothing live.** No calls to live APIs or services, no production or shared databases, no file shares, no mail, no real job or scheduler runs, no deploys. Code that would reach one is exercised with that call stubbed or pointed at a temp or in-memory stand-in (SQLite `:memory:`, a temp folder, a fake client), or it goes under "could not verify".
- **Nothing on GitHub.** Reading the PR with `gh` is fine; no PR comments, reviews, approvals or label changes. The comment at the end is a draft for the user to paste.
- Data lives once: the checkout has no `data/` or `out/` of its own; anything that reads them must resolve to main's copy, read-only, or use a throwaway copy.
- Follow the repo's own CLAUDE.md / AGENTS.md (in the checkout) for how its code is run and tested.
- **Answer in words, not command lines.** Commands here are for you to run; when the user asks what comes next, do it or offer to.

## A second look

When the brief or the user asks for a second look (grove tui's `autoReview` asks for one: a teammate asked for this review, and in that repo grove checks the PR out and starts you on it without being asked), the author has already reviewed their own change before asking. Take that as given and adjust:
- **Be a little critical, not exhaustive.** Spend the time on what a careful author still misses: behaviour that changed for a caller or a job, an edge case or bad input, error handling, SQL, dates, money, anything run on a schedule, and whether it does what the PR and its ticket say. Do not walk through what is plainly fine just to say so.
- **Every finding still verified** (step 4) or marked read-only. A few real findings beat a long list.
- **Nits are few and labelled as nits**; style the repo's tools or conventions do not ask for is not a finding.
- **Proportionate verdict.** Nothing blocking means GREEN LIGHT, with should-fix items as notes for the author; CHANGES NEEDED is for what would break, mislead or lose data.
- **Asked again after a push** (the checkout moved to the PR's new head, and you reviewed it before in this session): what changed since your last look first, then whether your earlier points were addressed.

## Steps

1. **Know the PR.** `N` is the folder's number.
   ```
   gh pr view <N> --json number,title,body,author,state,isDraft,baseRefName,headRefName,headRefOid,url,files,commits
   git fetch origin main --quiet
   git rev-parse HEAD
   ```
   If `HEAD` is not `headRefOid`, the author has pushed since the checkout was made: tell the user and offer to move it to the new head (`grove new-review <repo> <N>`, which lists the new commits; run it on a yes), and review the PR's head, not a stale one. Note the base branch; it is usually `main`. Read the PR body and any linked ticket (a Jira key through the Jira MCP, its tool prefix and cloudId as `grove policy <repo>` prints them; or a GitHub issue with `gh`) so you know what it claims to do.

2. **See the whole change.** Against the merge base, so only the PR's own changes show:
   ```
   git diff --stat origin/main...HEAD
   git log --oneline origin/main..HEAD
   git diff origin/main...HEAD
   ```

3. **Walk it file by file.** For each changed file (related small files may go together): what changed, and how behaviour now differs from main, in terms of what a user, a caller or a job sees. Read enough of the surrounding unchanged code to know who calls what changed and what they rely on. Look in particular for: a changed signature, return value, default, query, schema, config key or file path and every place that uses it; error handling and what happens on bad or missing input; SQL (joins, filters, NULLs, transactions); dates, time zones, money and rounding; anything run on a schedule; secrets or credentials in the diff; and whether the change does what the PR body and ticket say, no more and no less.

4. **Verify, do not assume.** For every claim the review rests on (a bug, a fix, "this query now excludes X", "this is unreachable"), run something that shows it, where it can be run safely:
   - extract the function or query into a scratch script and call it with inputs that hit the edge cases, before and after (main's version from `git show origin/main:<path>`);
   - build the tables it needs in SQLite `:memory:` or a temp database, with a handful of rows chosen to show the difference;
   - copy a file or folder it processes to a temp folder and run it on the copy;
   - stub out the live call (an API client, a mailer, a share path) and assert on what would have been sent.
   Say which findings were shown by running code and which by reading only.

5. **Compile and run the existing tests.** Compile what changed in the language's own way (Python: `python -m compileall -q <changed .py files>` with the checkout's `.venv`; JavaScript or TypeScript: the repo's build or `tsc --noEmit` if it has one). Then run the tests that already exist for the folders the PR touches, as the repo's CLAUDE.md / AGENTS.md says to; the full suite if it is quick. Note any test that was already failing on main (run it there in a throwaway way, or say it is unknown). Do not write new test files into the checkout; a test of your own lives in the scratchpad.

6. **Report.** In this order:
   - **The verdict, one line:** `GREEN LIGHT: <why>` or `CHANGES NEEDED: <the main reason>`.
   - **Reasons, ranked by risk**, highest first: each with `file:line`, what goes wrong or right and for whom, and how it was verified (ran X / read only). Blocking issues first, then should-fix, then nits.
   - **Not verified:** what could not be checked and why (it needs production data, a live API, a real job run, a person's knowledge), so the user knows what the green light does not cover.
   - **Tests:** what was compiled and run, with results.
   - **A paste-ready comment** for the PR, in a fenced block, ready to paste: for GREEN LIGHT an approval comment (what was checked, how, and anything left for the author to watch); for CHANGES NEEDED the requested changes, each with its file and a concrete suggestion. Do not post it: ask whether to post it as an approval, a request for changes or a comment (GREEN LIGHT suggests approve, CHANGES NEEDED request changes). When the user says which: `gh pr review <N> --approve --body-file <file>` (or `--request-changes`, or `--comment`), the body as they last saw it or as they edited it, and say it was posted with the PR's link.

7. **Leave it as it was.** `git status` in the checkout must be clean and `HEAD` still the PR head. When the review is done, offer in one line to remove the checkout (the `remove` skill: in this tab it goes once the tab closes, or from the launcher); do not run it unless asked.
