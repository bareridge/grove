"""CI's test selector (.github/scripts/select_tests.py): a pull request to edge runs the tests that EXECUTE what its
diff changes (an execution map recorded on a full run), and the whole suite when it cannot tell."""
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
    "lib.py": "LIMIT = 3\n\n\ndef helper(x):\n    return x + LIMIT\n\n\ndef other():\n    return 1\n\n\nclass Box:\n    size = 2\n\n    def grow(self):\n        return self.size + 1\n",
    "app.py": "import lib\n\n\ndef run():\n    return lib.helper(1)\n\n\ndef unrelated():\n    return 5\n\n\ndef loop():\n    return run() + unrelated()\n",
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


TESTS_ = ["tests/test_app.py::test_run", "tests/test_lib.py::test_helper", "tests/test_other.py"]  # the last stands for its whole file
# what the recorder saw: test_lib runs helper and Box.grow; test_app runs run (which calls helper) and unrelated; nothing runs other()
MAP = {"version": 2, "commit": "c" * 40, "os": __import__("platform").system(), "modules": {"lib.py": "x", "app.py": "y"},
       "test_blobs": {}, "tests": TESTS_,
       "funcs": {"lib.py::helper": [0, 1], "lib.py::Box.grow": [1], "app.py::run": [0], "app.py::unrelated": [0], "app.py::loop": [0]}}


def pick(tmp_path, change, testmap=MAP, **kw):
    root, changed, diff = repo(tmp_path, change)

    def old(rel):
        r = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=root, capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    kw.setdefault("old_source", old)
    kw.setdefault("granularity", "file")
    return st.select(root, changed, diff, testmap=testmap, **kw)


def sub(r, *files):
    assert r["mode"] == "subset", r
    assert r["files"] == sorted(files), r


def test_changed_function_selects_the_tests_that_executed_it(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("x + LIMIT", "x + LIMIT + 1")}, neighbors=False)
    sub(r, "tests/test_app.py", "tests/test_lib.py")  # both ran helper
    assert r["changed"] == ["lib.py::helper"] and "lib.py::helper" in r["why"][0]


def test_a_single_test_is_picked_on_its_own_unless_the_map_stands_a_file_for_it(tmp_path):
    r = pick(tmp_path / "a", {"lib.py": BASE["lib.py"].replace("x + LIMIT", "x + LIMIT + 1")}, granularity="test", neighbors=False)
    assert r["mode"] == "subset" and r["files"] == [] and r["ids"] == ["tests/test_app.py::test_run", "tests/test_lib.py::test_helper"]
    assert r["why"][0].startswith("tests/test_app.py: 1 of its tests: executes lib.py::helper")
    m = dict(MAP, funcs={**MAP["funcs"], "lib.py::helper": [1, 2]})  # test_other stands whole for something that ran helper
    r = pick(tmp_path / "b", {"lib.py": BASE["lib.py"].replace("x + LIMIT", "x + LIMIT + 1")}, testmap=m, granularity="test", neighbors=False)
    assert r["files"] == ["tests/test_other.py"] and r["ids"] == ["tests/test_lib.py::test_helper"]


def test_a_file_picked_whole_swallows_its_single_tests(tmp_path):
    change = {"lib.py": BASE["lib.py"].replace("x + LIMIT", "x + LIMIT + 1"), "tests/test_lib.py": BASE["tests/test_lib.py"] + "\n"}
    r = pick(tmp_path, change, granularity="test", neighbors=False)
    assert r["files"] == ["tests/test_lib.py"] and r["ids"] == ["tests/test_app.py::test_run"]


def test_a_test_that_only_mentions_the_name_is_not_selected(tmp_path):
    BASE["tests/test_words.py"] = "def test_w():\n    helper = 'helper words: lib.helper run'\n"
    try:
        r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("x + LIMIT", "x + LIMIT + 1")})
    finally:
        BASE.pop("tests/test_words.py")
    assert "tests/test_words.py" not in r["files"]


def test_only_the_function_that_changed_counts(tmp_path):
    r = pick(tmp_path, {"app.py": BASE["app.py"].replace("return 5", "return 6")}, neighbors=False)
    sub(r, "tests/test_app.py")


def test_a_method_is_found_by_its_qualified_name(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("self.size + 1", "self.size + 2")})
    sub(r, "tests/test_lib.py")
    assert r["changed"] == ["lib.py::Box.grow"]


def test_callers_and_callees_with_one_definition_are_neighbours(tmp_path):
    r = pick(tmp_path, {"app.py": BASE["app.py"].replace("lib.helper(1)", "lib.helper(2)")})  # run changed
    assert "tests/test_app.py" in r["files"]
    assert "tests/test_lib.py" in r["files"]  # run calls lib.helper, which test_lib executes
    assert any("calls or is called by" in w for w in r["why"])
    r = pick(tmp_path / "n", {"app.py": BASE["app.py"].replace("lib.helper(1)", "lib.helper(2)")}, neighbors=False)
    sub(r, "tests/test_app.py")


def test_changed_constant_reaches_the_functions_that_use_it(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("LIMIT = 3", "LIMIT = 4")})
    sub(r, "tests/test_app.py", "tests/test_lib.py")  # helper uses LIMIT


def test_a_constant_used_when_the_module_loads_is_full(tmp_path):
    base = BASE["lib.py"].replace("LIMIT = 3\n", "LIMIT = 3\nprint(LIMIT)\n")
    BASE["lib.py"], saved = base, BASE["lib.py"]
    try:
        r = pick(tmp_path, {"lib.py": base.replace("LIMIT = 3", "LIMIT = 4")})
    finally:
        BASE["lib.py"] = saved
    assert r["mode"] == "full" and "runs when the module loads" in r["why"][0]


def test_a_constant_built_from_a_changed_one_passes_the_change_on(tmp_path):
    base = BASE["lib.py"] + "\nDOUBLE = LIMIT * 2\n\n\ndef twice():\n    return DOUBLE\n"
    BASE["lib.py"], saved = base, BASE["lib.py"]
    try:
        m = dict(MAP, funcs={**MAP["funcs"], "lib.py::twice": [2]})
        r = pick(tmp_path, {"lib.py": base.replace("LIMIT = 3", "LIMIT = 4")}, testmap=m, neighbors=False)
    finally:
        BASE["lib.py"] = saved
    sub(r, "tests/test_app.py", "tests/test_lib.py", "tests/test_other.py")  # helper uses LIMIT; twice uses DOUBLE


def test_a_variable_named_like_a_function_is_no_neighbour(tmp_path):
    src = BASE["app.py"].replace("def unrelated():\n    return 5", "def unrelated():\n    helper = 5\n    return helper")
    r = pick(tmp_path, {"app.py": src})
    assert "tests/test_lib.py" not in r["files"]  # `helper` there is a local, not a call of lib.helper


def test_a_changed_function_no_test_executes_is_full(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("return 1", "return 2")})
    assert r["mode"] == "full" and "lib.py::other is executed by no test" in r["why"][0]


def test_a_deleted_function_selects_the_tests_that_ran_it(tmp_path):
    src = BASE["app.py"].replace("def unrelated():\n    return 5\n\n\n", "").replace("unrelated()", "5")
    r = pick(tmp_path, {"app.py": src}, neighbors=False)
    assert r["mode"] == "subset" and "tests/test_app.py" in r["files"]
    assert "app.py::unrelated" in r["changed"]


def test_a_line_removed_at_the_end_of_a_function_belongs_to_that_function(tmp_path):
    src = BASE["lib.py"].replace("        return self.size + 1\n", "        pass\n")
    r = pick(tmp_path, {"lib.py": src}, neighbors=False)
    assert r["changed"] == ["lib.py::Box.grow"]


def test_a_new_function_needs_no_map_entry(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"] + "\n\ndef fresh():\n    return 9\n"})
    assert r["mode"] == "none"  # nothing calls it yet; a test that did would be a changed test


def test_a_brand_new_module_is_fine(tmp_path):
    assert pick(tmp_path, {"newmod.py": "def brand_new():\n    return 1\n"})["mode"] == "none"


def test_changed_test_runs_itself(tmp_path):
    r = pick(tmp_path, {"tests/test_other.py": "def test_x():\n    assert 2\n"})
    assert r == {"mode": "subset", "files": ["tests/test_other.py"], "ids": [], "why": ["tests/test_other.py: changed itself"], "changed": []}


def test_a_test_the_map_has_not_seen_runs(tmp_path):
    r = pick(tmp_path, {"app.py": BASE["app.py"].replace("return 5", "return 6")}, unknown=("tests/test_other.py",), neighbors=False)
    sub(r, "tests/test_app.py", "tests/test_other.py")


def test_no_map_is_full_when_code_changed_but_not_for_docs(tmp_path):
    r = pick(tmp_path / "a", {"app.py": BASE["app.py"].replace("return 5", "return 6")}, testmap=None, map_problem="x differs")
    assert r["mode"] == "full" and "x differs" in r["why"][0]
    assert pick(tmp_path / "b", {"docs/x.md": "y\n"}, testmap=None)["mode"] == "none"


def test_docs_only_needs_nothing_beyond_the_contract(tmp_path):
    assert pick(tmp_path, {"docs/x.md": "y\n"})["mode"] == "none"
    assert pick(tmp_path / "b", {"README.md": "y\n"})["mode"] == "none"  # no test reads it


def test_markdown_a_test_reads_runs_that_test(tmp_path):
    BASE["tests/test_ref.py"] = "def test_r():\n    (CHECKOUT / 'README.md').read_text()\n"
    try:
        r = pick(tmp_path, {"README.md": "new\n"})
    finally:
        BASE.pop("tests/test_ref.py")
    assert r["mode"] == "subset" and r["files"] == ["tests/test_ref.py"]


def test_a_non_python_file_runs_the_tests_that_name_it(tmp_path):
    BASE["tests/test_sh.py"] = "def test_s():\n    (CHECKOUT / 'install.sh').read_text()\n"
    try:
        sub(pick(tmp_path / "a", {"install.sh": "echo hi\n"}), "tests/test_sh.py")
        assert pick(tmp_path / "b", {"other.sh": "echo hi\n"})["mode"] == "full"  # no test names it
    finally:
        BASE.pop("tests/test_sh.py")


def test_a_test_that_scans_the_checkout_runs_for_any_changed_file(tmp_path):
    BASE["tests/test_scan.py"] = "def test_s():\n    list(CHECKOUT.rglob('*'))\n"
    try:
        r = pick(tmp_path, {"app.py": BASE["app.py"].replace("return 5", "return 6")}, neighbors=False)
        sub(r, "tests/test_app.py", "tests/test_scan.py")
        assert pick(tmp_path / "t", {"tests/test_other.py": "def test_x():\n    assert 3\n"})["files"] == ["tests/test_other.py"]
    finally:
        BASE.pop("tests/test_scan.py")


def test_a_neighbour_most_tests_execute_is_left_out(tmp_path):
    many = dict(MAP, tests=[f"tests/test_{i}.py" for i in range(20)], funcs={**MAP["funcs"], "app.py::unrelated": list(range(20))})
    for i in range(20):
        BASE[f"tests/test_{i}.py"] = "def test_x():\n    assert 1\n"
    try:
        r = pick(tmp_path, {"app.py": BASE["app.py"].replace("return run() + unrelated()", "return run() + unrelated() + 1")}, testmap=many)
    finally:
        for i in range(20):
            BASE.pop(f"tests/test_{i}.py")
    assert r["mode"] == "subset" and len(r["files"]) <= 2  # `loop` itself, not the twenty that run `unrelated`


def test_pinned_markdown_is_full(tmp_path):
    assert pick(tmp_path / "a", {"dev/CLAUDE.md": "x\n"})["mode"] == "full"
    assert pick(tmp_path / "b", {"claude/skills/s/SKILL.md": "x\n"})["mode"] == "full"


def test_infrastructure_is_full(tmp_path):
    for rel in ("tests/conftest.py", "pyproject.toml", ".github/workflows/test.yml", "uv.lock", ".github/scripts/testmap/merge.py"):
        assert pick(tmp_path / rel.replace("/", "_"), {rel: "changed\n"})["mode"] == "full", rel


def test_deleted_source_file_selects_what_ran_it(tmp_path):
    r = pick(tmp_path, {"lib.py": None})
    assert r["mode"] == "subset" and "tests/test_lib.py" in r["files"]


def test_deleted_test_is_fine(tmp_path):
    assert pick(tmp_path, {"tests/test_other.py": None})["mode"] == "none"


def test_module_level_code_is_full(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"] + "\nif LIMIT:\n    print(LIMIT)\n"})
    assert r["mode"] == "full" and "module-level" in r["why"][0]


def test_a_class_header_is_full(tmp_path):
    r = pick(tmp_path, {"lib.py": BASE["lib.py"].replace("class Box:", "class Box(object):")})
    assert r["mode"] == "full" and "class header" in r["why"][0]


def test_a_python_file_the_map_does_not_cover_is_full(tmp_path):
    BASE["tools/x.py"] = "def t():\n    return 1\n"
    try:
        r = pick(tmp_path, {"tools/x.py": "def t():\n    return 2\n"})
    finally:
        BASE.pop("tools/x.py")
    assert r["mode"] == "full" and "not a module the execution map covers" in r["why"][0]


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


# ---- does the map line up with the base? ----

def test_a_map_that_lines_up_lists_the_tests_it_has_not_seen():
    m = dict(MAP, modules={"lib.py": "a"}, test_blobs={"tests/test_a.py": "1", "tests/test_b.py": "2"})
    tree = {"lib.py": "a", "tests/test_a.py": "1", "tests/test_b.py": "changed", "tests/test_new.py": "3", "README.md": "z"}
    assert st.check_map(m, tree) == (None, ["tests/test_b.py", "tests/test_new.py"])


def test_a_map_recorded_at_another_module_version_does_not_line_up():
    m = dict(MAP, modules={"lib.py": "a"})
    problem, _ = st.check_map(m, {"lib.py": "b"})
    assert "lib.py" in problem and "recorded at" in problem
    assert st.check_map(m, {"lib.py": "a", "new.py": "q"})[0]  # a module the map never saw
    assert st.check_map(m, {})[0]  # a module gone from the base
    assert st.check_map(dict(m, version=99), {"lib.py": "a"})[0]
    assert st.check_map(dict(m, os="Plan9"), {"lib.py": "a"})[0]


# ---- what a framework or a name lookup reaches without a call in the diff ----

CLASSY = BASE["lib.py"].replace("    size = 2\n", "    size = 2\n    BINDINGS = ['a']\n") + "\n\nclass Crate(Box):\n    def pack(self):\n        return 1\n"
CLASSY_MAP = dict(MAP, funcs={**MAP["funcs"], "lib.py::Crate.pack": [0]})  # test_app ran Crate.pack, test_lib ran Box.grow


def classy(tmp_path, new_text, testmap=CLASSY_MAP, **kw):
    saved = BASE["lib.py"]
    BASE["lib.py"] = CLASSY
    try:
        return pick(tmp_path, {"lib.py": new_text}, testmap=testmap, **kw)
    finally:
        BASE["lib.py"] = saved


def test_a_changed_class_constant_runs_every_test_that_ran_the_class_or_a_subclass(tmp_path):
    r = classy(tmp_path, CLASSY.replace("BINDINGS = ['a']", "BINDINGS = []"))
    sub(r, "tests/test_app.py", "tests/test_lib.py")  # Box.grow, and Crate(Box).pack; no function names BINDINGS
    assert any("method of a class changed" in w for w in r["why"])


def test_a_changed_class_constant_of_a_class_no_test_ran_is_full(tmp_path):
    m = dict(CLASSY_MAP, funcs={k: v for k, v in CLASSY_MAP["funcs"].items() if "Box" not in k and "Crate" not in k})
    r = classy(tmp_path, CLASSY.replace("BINDINGS = ['a']", "BINDINGS = []"), testmap=m)
    assert r["mode"] == "full" and "no test executed a method of Box or a subclass" in r["why"][0]


def test_every_changed_name_needs_a_user_not_just_one(tmp_path):
    base = BASE["lib.py"] + "\nSPARE = 1\n"
    saved = BASE["lib.py"]
    BASE["lib.py"] = base
    try:
        both = base.replace("LIMIT = 3", "LIMIT = 4").replace("SPARE = 1", "SPARE = 2")
        r = pick(tmp_path / "a", {"lib.py": both})
        assert r["mode"] == "full" and "SPARE (changed) is used by no executed function and no test" in r["why"][0]
        assert pick(tmp_path / "b", {"lib.py": base.replace("LIMIT = 3", "LIMIT = 4")})["mode"] == "subset"
    finally:
        BASE["lib.py"] = saved


def test_a_new_method_of_an_existing_class_runs_the_tests_that_ran_the_class(tmp_path):
    r = classy(tmp_path, CLASSY.replace("    def grow(self):", "    def on_key(self):\n        return 0\n\n    def grow(self):"))
    sub(r, "tests/test_app.py", "tests/test_lib.py")
    assert any("on_key is a new method of Box" in w for w in r["why"])


def test_a_new_method_of_a_class_no_test_ran_is_full(tmp_path):
    m = dict(CLASSY_MAP, funcs={k: v for k, v in CLASSY_MAP["funcs"].items() if "Box" not in k and "Crate" not in k})
    r = classy(tmp_path, CLASSY.replace("    def grow(self):", "    def on_key(self):\n        return 0\n\n    def grow(self):"), testmap=m)
    assert r["mode"] == "full" and "on_key is a new method of Box" in r["why"][0]


def test_a_new_plain_function_still_needs_nothing(tmp_path):
    assert classy(tmp_path, CLASSY + "\n\ndef fresh():\n    return 1\n")["mode"] == "none"


def test_a_class_constant_does_not_vouch_for_an_unused_module_constant(tmp_path):
    base = CLASSY + "\nSPARE = 1\n"
    saved = BASE["lib.py"]
    BASE["lib.py"] = base
    try:
        both = base.replace("BINDINGS = ['a']", "BINDINGS = []").replace("SPARE = 1", "SPARE = 2")
        r = pick(tmp_path / "a", {"lib.py": both}, testmap=CLASSY_MAP)
        assert r["mode"] == "full" and "SPARE (changed) is used by no executed function and no test" in r["why"][0]
        assert pick(tmp_path / "b", {"lib.py": base.replace("BINDINGS = ['a']", "BINDINGS = []")}, testmap=CLASSY_MAP)["mode"] == "subset"
    finally:
        BASE["lib.py"] = saved
