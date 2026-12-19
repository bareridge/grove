"""CI's test selector (.github/scripts/select_tests.py): a pull request to edge runs the tests its diff
reaches, one degree out, and the whole suite when it cannot tell."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("select_tests", CHECKOUT / ".github" / "scripts" / "select_tests.py")
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

BASE = {
    "lib.py": "LIMIT = 3\n\n\ndef helper(x):\n    return x + LIMIT\n\n\ndef other():\n    return 1\n",
    "app.py": "import lib\n\n\ndef run():\n    return lib.helper(1)\n\n\ndef unrelated():\n    return 5\n",
    "tests/test_lib.py": "import lib\n\n\ndef test_helper():\n    assert lib.helper(1) == 4\n",
    "tests/test_app.py": "import app\n\n\ndef test_run():\n    assert app.run() == 4\n",
    "tests/test_other.py": "def test_x():\n    assert 1\n",
    "tests/conftest.py": "",
    "README.md": "x\n",
}


def repo(tmp_path: Path, change: dict[str, str | None]):
    """A scratch git repo: BASE committed, then `change` applied (None deletes); returns (root, changed, diff)."""
    tmp_path.mkdir(parents=True, exist_ok=True)

    def git(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout
    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.invalid")
    for rel, text in BASE.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    git("add", "-A")
    git("commit", "-qm", "base")
    for rel, text in change.items():
        if text is None:
            (tmp_path / rel).unlink()
        else:
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).write_text(text)
    git("add", "-A")
    changed = git("diff", "--cached", "--name-only", "--no-renames").splitlines()
    return tmp_path, changed, git("diff", "--cached", "-U0", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/")


def pick(tmp_path, change, **kw):
    root, changed, diff = repo(tmp_path, change)
    return st.select(root, changed, diff, **kw)


def test_changed_function_selects_its_tests_and_callers_tests(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("x + LIMIT", "x + LIMIT + 1")})
    assert r["mode"] == "subset"
    assert r["files"] == ["tests/test_app.py", "tests/test_lib.py"]  # lib's own, and app (imports lib, calls helper)
    assert all("lib.py" in w for w in r["why"])


def test_unrelated_change_keeps_unrelated_tests_out(tmp_path):
    r = pick(tmp_path, {"app.py": BASE["app.py"].replace("return 5", "return 6")})
    assert r["mode"] == "subset" and r["files"] == ["tests/test_app.py"]


def test_changed_constant_reaches_its_users(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("LIMIT = 3", "LIMIT = 4")})
    assert r["mode"] == "subset" and "tests/test_lib.py" in r["files"] and "tests/test_other.py" not in r["files"]


def test_changed_test_runs_itself(tmp_path):
    r = pick(tmp_path, {"tests/test_other.py": "def test_x():\n    assert 2\n"})
    assert r == {"mode": "subset", "files": ["tests/test_other.py"], "why": ["tests/test_other.py: changed itself"]}


def test_docs_only_needs_nothing_beyond_the_contract(tmp_path):
    assert pick(tmp_path, {"docs/x.md": "y\n"})["mode"] == "none"
    assert pick(tmp_path / "b", {"README.md": "y\n"})["mode"] == "none"  # no test reads it


def test_markdown_a_test_reads_runs_that_test(tmp_path):
    BASE["tests/test_ref.py"] = "def test_r():\n    open('README.md')\n"
    try:
        r = pick(tmp_path, {"README.md": "new\n"})
    finally:
        BASE.pop("tests/test_ref.py")
    assert r["mode"] == "subset" and r["files"] == ["tests/test_ref.py"]


def test_pinned_markdown_is_full(tmp_path):
    assert pick(tmp_path / "a", {"dev/CLAUDE.md": "x\n"})["mode"] == "full"
    assert pick(tmp_path / "b", {"claude/skills/s/SKILL.md": "x\n"})["mode"] == "full"


def test_infrastructure_is_full(tmp_path):
    for rel in ("tests/conftest.py", "pyproject.toml", ".github/workflows/test.yml", "uv.lock"):
        assert pick(tmp_path / rel.replace("/", "_"), {rel: "changed\n"})["mode"] == "full", rel


def test_non_python_file_is_full(tmp_path):
    assert pick(tmp_path, {"claude/skills/x.txt": "hi\n"})["mode"] == "full"


def test_deleted_source_file_is_full(tmp_path):
    assert pick(tmp_path, {"lib.py": None})["mode"] == "full"


def test_deleted_test_is_fine(tmp_path):
    assert pick(tmp_path, {"tests/test_other.py": None})["mode"] == "none"


def test_module_level_code_is_full(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"] + "\nif LIMIT:\n    print(LIMIT)\n"})
    assert r["mode"] == "full" and "module-level" in r["why"][0]


def test_source_no_test_reaches_is_full(tmp_path):
    r = pick(tmp_path, {"newmod.py": "def brand_new():\n    return 1\n"})
    assert r["mode"] == "full" and "no test matches newmod.py" in r["why"][0]


def test_events_branches_and_labels_are_full(tmp_path):
    change = {"app.py": BASE["app.py"].replace("return 5", "return 6")}
    assert pick(tmp_path / "a", change, event="push")["mode"] == "full"
    assert pick(tmp_path / "b", change, base_branch="main")["mode"] == "full"
    r = pick(tmp_path / "c", change, labels=("bug", "full-ci"))
    assert r["mode"] == "full" and "full-ci" in r["why"][0]


def test_cli_prints_and_writes_outputs(tmp_path):
    out = tmp_path / "out"
    r = subprocess.run([sys.executable, str(CHECKOUT / ".github" / "scripts" / "select_tests.py"), "HEAD",
                        "--event", "push", "--github-output", str(out)], cwd=CHECKOUT, capture_output=True, text=True)
    assert r.returncode == 0 and "test selection: full" in r.stdout
    assert out.read_text().splitlines() == ["mode=full", "files="]


def test_shared_test_module_runs_its_importers(tmp_path):
    base = dict(BASE)
    base["tests/test_shared.py"] = "def helper():\n    return 1\n"
    base["tests/test_user.py"] = "from test_shared import helper\n\n\ndef test_u():\n    assert helper()\n"
    BASE.update(base)
    try:
        r = pick(tmp_path / "a", {"tests/test_shared.py": "def helper():\n    return 2\n"})
        assert r["files"] == ["tests/test_shared.py", "tests/test_user.py"]
        r = pick(tmp_path / "b", {"tests/test_shared.py": None})  # deleted: its consumers still run
        assert r["mode"] == "subset" and r["files"] == ["tests/test_user.py"]
    finally:
        for k in ("tests/test_shared.py", "tests/test_user.py"):
            BASE.pop(k)


def test_deleted_function_still_selects_its_tests(tmp_path):
    src = BASE["lib.py"].replace("def other():\n    return 1\n", "")
    r = pick(tmp_path, {"lib.py": src.rstrip("\n") + "\n"})
    assert r["mode"] == "subset"
    # `other` is named by no test: nothing is lost, but the removed name is looked for
    assert st.removed_names("+++ b/lib.py\n-def other():\n-    return 1\n-LIMIT = 3\n") == {"lib.py": {"other", "LIMIT"}}


def test_deleted_function_named_by_a_test_selects_that_test(tmp_path):
    root, changed, diff = repo(tmp_path, {"lib.py": BASE["lib.py"].replace("def other():\n    return 1\n", "")})
    (root / "tests" / "test_named.py").write_text("def test_n():\n    other = 1  # about other\n")
    r = st.select(root, changed, diff)
    assert "tests/test_named.py" in r["files"]
