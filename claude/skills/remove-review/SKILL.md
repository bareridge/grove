---
name: remove-review
description: Older name of the /remove skill, for a PR's review checkout when the review is done. Use /remove instead, and only when the user asks for the checkout to be removed.
---

# Remove a review checkout (older name)

This skill is now `/remove`, which removes any worktree grove made: a ticket's, a quick change's or a review checkout. Invoke the `remove` skill with the arguments `<repo> review-PR<N>` (from `$ARGUMENTS` = `<repo> <PR#>`), or none when this session is inside the checkout, and follow it.
