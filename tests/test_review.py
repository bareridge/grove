"""new-review / remove-review against a PR that exists only as refs/pull/<N>/head
in the bare origin, as on GitHub; the gh stub answers gh pr view."""
import pytest


@pytest.fixture
def pr(sb, repo):
    """PR #12: one commit on top of main, pushed by its author to refs/pull/12/head."""
    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)

    def push(files: dict[str, str]) -> str:
        sha = sb.commit(author, files)
        sb.git("push", "-q", "origin", "HEAD:refs/pull/12/head", cwd=author)
        sb.set_pr(12, title="Add a feature", headRefOid=sha)
        return sha

    push({"feature.txt": "one\n"})
    return push


def test_new_review_checks_out_the_pr_detached(sb, repo, pr):
    sha = sb.git("ls-remote", str(sb.origin / "demo.git"), "refs/pull/12/head", cwd=sb.root).split()[0]
    r = sb.grove("new-review", "demo", "12")
    review = sb.dev / "demo" / "review-PR12"
    assert sb.git("rev-parse", "HEAD", cwd=review) == sha
    assert sb.git("branch", "--show-current", cwd=review) == ""  # detached
    assert sb.branches(repo) == ["main"]  # no local branch for it
    assert "Add a feature" in r.out
    assert "review-PR12: PR #12 open: Add a feature" in sb.grove("tickets", "demo").out


def test_new_review_again_moves_to_the_new_head(sb, repo, pr):
    sb.grove("new-review", "demo", "12")
    new = pr({"feature.txt": "two\n"})
    r = sb.grove("new-review", "demo", "12")
    review = sb.dev / "demo" / "review-PR12"
    assert sb.git("rev-parse", "HEAD", cwd=review) == new
    assert "new commits since the last look" in r.out
    assert "at PR #12's head already" in sb.grove("new-review", "demo", "12").out


def test_new_review_refuses_an_unknown_pr(sb, repo):
    assert "Cannot read PR #99" in sb.grove("new-review", "demo", "99", ok=False).err
    assert not (sb.dev / "demo" / "review-PR99").exists()


def test_remove_review(sb, repo, pr):
    sb.grove("new-review", "demo", "12")
    review = sb.dev / "demo" / "review-PR12"
    (review / "scratch.txt").write_text("x\n", encoding="utf-8")
    assert "read-only" in sb.grove("remove-review", "demo", "12", ok=False).err
    assert review.is_dir()
    sb.grove("remove-review", "demo", "12", "--force")
    assert not review.exists()
    assert sb.git("worktree", "list", "--porcelain", cwd=repo).count("worktree ") == 1
    assert "No review checkout" in sb.grove("remove-review", "demo", "12", ok=False).err
