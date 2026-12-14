"""CI's userspace gate (tests/contract/README.md, "Changing the contract").

For a pull request, every commit in <base>..HEAD that changes the userspace
contract, rather than adding to it, is a userspace change:

  - a pinned shape (tests/contract/pinned/*.json) that loses a field, makes an
    always-there field optional, or gives a field a type it did not have
    (shapes.broken of the old pin against the new);
  - a pinned list (pinned/*.txt) that loses a line;
  - any other file in tests/contract/ with a line removed or changed, or
    deleted (a test made weaker is the same as a pin removed). Its README
    (Markdown) pins nothing, and is free to change.

Adding is free: new tests, new pinned fields, new lines. A userspace change
must be a commit of its own (nothing outside tests/contract/) whose message
says "userspace change" and why, and the PR's description must name it by its
subject line (which survives a rebase, where its hash does not), for the user
to approve: a description that merely says the words does not count. Anything
else fails the gate.

    python .github/scripts/userspace_gate.py <base-ref>               (PR_BODY in the environment: GitHub Actions)
    python .github/scripts/userspace_gate.py <base-ref> --pr <N>      (the description read with gh, or by hand)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "contract"))
from shapes import broken  # noqa: E402

CONTRACT = "tests/contract/"
PINNED = CONTRACT + "pinned/"
MARK = "userspace change"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def show(rev: str, path: str) -> str | None:
    r = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return r.stdout if r.returncode == 0 else None


def changes(sha: str) -> list[str]:
    """What sha changes in the contract, as reasons; empty when it only adds."""
    out = []
    for line in git("diff", "--numstat", "--no-renames", f"{sha}^", sha, "--", CONTRACT).splitlines():
        added, removed, path = line.split("\t", 2)
        old, new = show(f"{sha}^", path), show(sha, path)
        if old is None or path.endswith(".md"):
            continue  # a new file only adds; the README pins nothing
        if new is None:
            out.append(f"{path}: deleted")
        elif path.startswith(PINNED) and path.endswith(".json"):
            out += [f"{path}: {x}" for x in broken(json.loads(old), json.loads(new))]
        elif path.startswith(PINNED):
            gone = set(old.splitlines()) - set(new.splitlines()) - {""}
            out += [f"{path}: no longer pins {x!r}" for x in sorted(gone)]
        elif removed != "0":
            out.append(f"{path}: {removed} line(s) removed or changed")
    return out


def pr_body(n: str) -> str:
    """PR #n's description, read with gh (its repo from this checkout's origin)."""
    r = subprocess.run(["gh", "pr", "view", n, "--json", "body", "-q", ".body"], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8")
    if r.returncode:
        sys.exit(f"userspace gate: could not read PR #{n}'s description with gh: {r.stderr.strip()}")
    return r.stdout


def main(base: str, pr: str | None = None) -> int:
    body = (pr_body(pr) if pr else os.environ.get("PR_BODY") or "").lower()
    commits = git("rev-list", "--reverse", "--no-merges", f"{base}..HEAD").split()
    flagged, problems = [], []
    for sha in commits:
        why = changes(sha)
        if not why:
            continue
        subject = git("log", "-1", "--format=%s", sha).strip()
        message = git("log", "-1", "--format=%B", sha).lower()
        flagged.append((sha, subject, why))
        outside = [p for p in git("diff", "--name-only", "--no-renames", f"{sha}^", sha).splitlines() if not p.startswith(CONTRACT)]
        if outside:
            problems.append(f"{sha[:8]} {subject}: a userspace change is a commit of its own; it also changes {', '.join(outside)}")
        if MARK not in message:
            problems.append(f"{sha[:8]} {subject}: its message must say \"{MARK}\" and why")
    for sha, subject, _ in flagged:
        if subject.lower() not in body:
            problems.append(f"{sha[:8]} {subject}: the PR's description must call this {MARK} out by its subject line, "
                            "for the user to approve")

    lines = [f"## Userspace contract: {len(commits)} commit(s) checked"]
    if not flagged:
        lines.append("No userspace change: the contract is only added to.")
    for sha, subject, why in flagged:
        lines.append(f"- **userspace change** `{sha[:8]}` {subject}")
        lines += [f"  - {w}" for w in why]
    if problems:
        lines.append("\n**Refused:**")
        lines += [f"- {p}" for p in problems]
    text = "\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    pr = None
    if "--pr" in args:
        i = args.index("--pr")
        pr = args[i + 1]
        del args[i:i + 2]
    sys.exit(main(args[0] if args else "origin/main", pr))
