"""A Node project's worktree gets npm ci when it has a package-lock.json, so the
lockfile is never rewritten and the worktree starts clean; npm install when it
has none. The npm stub logs each call instead of running npm."""
import json

import pytest

PACKAGE = {"package.json": '{"name": "demo", "version": "1.0.0"}\n'}
LOCK = {"package-lock.json": '{"name": "demo", "lockfileVersion": 3, "packages": {}}\n'}
NPM_CI, NPM_INSTALL = "ci --no-fund --no-audit", "install --no-fund --no-audit"


def test_lockfile_gets_npm_ci(sb):
    sb.add_repo("node", files={**PACKAGE, **LOCK})
    sb.grove("new-quick", "node", "Lock")
    assert sb.calls("npm") == [NPM_CI]
    assert sb.git("status", "--porcelain", cwd=sb.dev / "node" / "quick-Lock") == ""


def test_no_lockfile_gets_npm_install(sb):
    sb.add_repo("node", files=PACKAGE)
    sb.grove("new-quick", "node", "NoLock")
    assert sb.calls("npm") == [NPM_INSTALL]


def test_review_with_lockfile_gets_npm_ci(sb):
    sb.add_repo("node", files={**PACKAGE, **LOCK})
    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "node.git"), str(author), cwd=sb.root)
    sha = sb.commit(author, {"feature.txt": "one\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/12/head", cwd=author)
    sb.set_pr(12, title="Add a feature", headRefOid=sha)
    sb.grove("new-review", "node", "12")
    assert sb.calls("npm") == [NPM_CI]


def test_no_package_json_no_npm(sb, repo):
    sb.grove("new-quick", "demo", "Plain")
    assert sb.calls("npm") == []


@pytest.mark.parametrize("mode, lock, expected", [
    ("install", True, [NPM_INSTALL]),  # the explicit override still rewrites the lockfile if npm wants to
    ("ci", False, [NPM_INSTALL]),      # ci with nothing to install from: npm install, with a warning
    ("none", True, []),
])
def test_explicit_node_setting_overrides_auto(sb, mode, lock, expected):
    sb.add_repo("node", files={**PACKAGE, **(LOCK if lock else {})})
    (sb.tool / "config.json").write_text(json.dumps({"worktree": {"node": {"node": mode}}}), encoding="utf-8")
    r = sb.grove("new-quick", "node", "Mode")
    assert sb.calls("npm") == expected
    if mode == "ci":
        assert "no package-lock.json" in r.text


def test_groves_own_checkout_gets_no_npm(sb):
    """grove's own repo carries the bridge's package.json (Bun) at its root: a
    worktree of it gets no npm step, as before the bridge moved in. An explicit
    node setting still applies."""
    sb.add_repo("grove", files={**PACKAGE, "grove.py": "# engine\n", "bridge/main.ts": "// bridge\n"})
    sb.grove("new-quick", "grove", "Own")
    assert sb.calls("npm") == []
    (sb.tool / "config.json").write_text(json.dumps({"worktree": {"grove": {"node": "install"}}}), encoding="utf-8")
    sb.grove("new-quick", "grove", "Own2")
    assert sb.calls("npm") == [NPM_INSTALL]
