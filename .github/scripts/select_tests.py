"""CI's test selector: which tests/test_*.py a pull request needs (test.yml).

For a pull request targeting `edge`, the tests are picked by what they EXECUTE, not by what words they
mention. An edge run records an execution map (.github/scripts/testmap/): for every function of the top-level
modules, the tests (node ids) that ran it, the `grove` subprocesses the tests start included. A pull request then
runs:

  - every test file that executed a function the diff changes or removes (`grove.py::Grove.run`): whole files, as
    CI runs them (`--granularity file`, the default). `--granularity test` is optional: it picks a test alone by
    its node id (a parametrized one included), and a whole file where the map stands a file for the test (one
    that uses a shared fixture), with the ids passed in an args file;
  - the tests that executed a direct caller or callee of one, when the name resolves to one function only;
  - for a changed module-level constant (or import), the tests that executed a function using the name, or use
    it themselves;
  - every test file the pull request changes, and every test file the map has not seen, or saw at another
    version (a test added to edge after the map was recorded);
  - for a changed non-Python file or Markdown, the tests that read it from the checkout
    (`CHECKOUT / "install.sh"` in tests/test_install_scripts.py), and, for any changed file that is not a test, the
    tests that scan the whole checkout (the private-identifier scan in tests/test_pack.py).

tests/contract always runs, on its own, and is never part of the selection.

The FULL suite runs (mode=full) when the selector cannot tell, and says why:
  - the event is not a pull request to `edge` (a push, a release PR to main, workflow_call),
  - the PR carries the `full-ci` label,
  - there is no execution map, or the map does not line up with the PR's base (a top-level module differs
    from the version the map was recorded at, another OS or map format),
  - shared test or build infrastructure changed (INFRA),
  - a changed file is Markdown the skills pin, or a non-Python file no test reads, or a Python file the map
    does not cover (not a top-level module), or gone,
  - a changed line is module-level or class-level code that is not a constant or an import, or a constant
    used when the module loads,
  - a changed function existed at the base and no test executes it.

    python .github/scripts/select_tests.py <base-ref> --event pull_request --base-branch edge --labels "a,b"
        [--map testmap.json] [--github-output FILE] [--json FILE]

prints why each test file was picked (or why the suite is full), and writes
`mode=full|subset|none` and `files=<space separated>` to --github-output.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import platform
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

MAP_VERSION = 2
NEIGHBOR_SHARE, NEIGHBOR_MIN = 0.1, 5  # a caller or callee that more than a tenth of the test files (at least 5) execute is left out
INFRA = ["tests/conftest.py", "pyproject.toml", "uv.lock", ".github/workflows/test.yml", ".github/scripts/select_tests.py",
         ".github/scripts/testmap/*", "constraints.txt", "tests/fake_board.py", "tests/pack/*", "tests/userspace.py"]
IGNORED = ["docs/*", "tests/contract/*"]  # docs pin nothing; the contract always runs
TESTS = re.compile(r"^tests/test_[^/]*\.py$")
FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])}: {r.stderr.strip()}")
    return r.stdout


def parse(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def refs(node: ast.AST) -> set[str]:
    """Every name a piece of code mentions: variables and attributes."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out.add(n.attr)
    return out


def imports(tree: ast.AST) -> set[str]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            out.add(n.module.split(".")[0])
    return out


# ---- reading a diff -------------------------------------------------------------------------------------------

def diff_lines(diff: str) -> dict[str, dict[str, set[int]]]:
    """{path: {"new": added line numbers, "old": removed line numbers}} from a -U0 diff; a path is the new side's
    (the old side's for a deleted file)."""
    out: dict[str, dict[str, set[int]]] = {}
    old_path = path = None
    o = n = 0
    for line in diff.splitlines():
        if line.startswith("--- "):
            old_path = line[6:] if line.startswith("--- a/") else None
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else old_path
            if path:
                out.setdefault(path, {"new": set(), "old": set()})
        elif line.startswith("@@") and path:
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", line)
            o, n = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
        elif path and line.startswith("+") and not line.startswith("+++"):
            out[path]["new"].add(n)
            n += 1
        elif path and line.startswith("-") and not line.startswith("---"):
            out[path]["old"].add(o)
            o += 1
    return out


# ---- the functions of a module ----------------------------------------------------------------------------------

class Unit:
    """A function (or a class) of a module: its qualified name as Python reports it (co_qualname), and its span."""

    def __init__(self, node: ast.AST, qualname: str, kind: str):
        self.node, self.qualname, self.kind = node, qualname, kind
        decorators = [d.lineno for d in getattr(node, "decorator_list", [])]
        self.start = min([node.lineno] + decorators)  # type: ignore[attr-defined]
        self.end = node.end_lineno or node.lineno  # type: ignore[attr-defined]
        self.name = node.name  # type: ignore[attr-defined]


def units(tree: ast.Module) -> list[Unit]:
    out: list[Unit] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNC):
                u = Unit(child, prefix + child.name, "func")
                out.append(u)
                walk(child, u.qualname + ".<locals>.")
            elif isinstance(child, ast.ClassDef):
                u = Unit(child, prefix + child.name, "class")
                out.append(u)
                walk(child, u.qualname + ".")
            elif not isinstance(child, ast.Lambda):
                walk(child, prefix)

    walk(tree, "")
    return out


class Unmappable(Exception):
    pass


def bound_names(stmt: ast.stmt) -> set[str] | None:
    """The names a constant-like statement defines (an assignment or an import), or None for any other statement."""
    if isinstance(stmt, ast.Assign):
        return {n.id for t in stmt.targets for n in ast.walk(t) if isinstance(n, ast.Name)}
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        return {stmt.target.id}
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        return {(a.asname or a.name).split(".")[0] for a in stmt.names}
    return None


def locate(rel: str, tree: ast.Module, us: list[Unit], lines: set[int]) -> tuple[set[str], set[str], dict[str, set[str]]]:
    """(function qualnames, module-level constant names, class -> its body constants that changed) the given lines of one module
    touch. Unmappable for a line in code that is none of them: module-level or class-level code other than a
    constant or an import."""
    funcs: set[str] = set()
    consts: set[str] = set()
    classes: dict[str, set[str]] = {}  # class qualname -> the constants of its body that changed
    for n in sorted(lines):
        inside = [u for u in us if u.start <= n <= u.end]
        fn = [u for u in inside if u.kind == "func"]
        if fn:
            funcs.add(max(fn, key=lambda u: u.start).qualname)  # the innermost
            continue
        # a class body, or the module itself: the statement directly in it that holds the line
        owner = max(inside, key=lambda u: u.start) if inside else None
        scope = owner.node if owner else tree
        stmt = next((s for s in getattr(scope, "body", []) if s.lineno <= n <= (s.end_lineno or s.lineno)), None)
        if stmt is None:
            if inside and n < min(s.lineno for s in scope.body):  # type: ignore[attr-defined]
                raise Unmappable(f"{rel}:{n} is a class header")
            continue  # a comment or a blank line between statements
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            continue  # a docstring
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue  # its own span was found above; a class's blank lines
        names = bound_names(stmt)
        if names is None:
            raise Unmappable(f"{rel}:{n} is module-level code ({type(stmt).__name__}), not a function or a constant")
        if owner is not None:  # a constant in a class body: a framework may read it (Textual's BINDINGS, CSS)
            classes.setdefault(owner.qualname, set()).update(names)
        else:
            consts |= names
    return funcs, consts, classes


def class_family(classes: set[tuple[str, str]], mods: dict) -> list[str]:
    """Key prefixes (`grove_tui.py::WrapUp.`) of the given (module, class qualname) classes and of every class in
    the repo that inherits from one of them, by name, however far down."""
    info = []  # (rel, qualname, simple name, base names)
    for rel, (tree, us) in mods.items():
        for u in us:
            if u.kind == "class":
                bases = {b.id if isinstance(b, ast.Name) else b.attr for b in u.node.bases if isinstance(b, (ast.Name, ast.Attribute))}
                info.append((rel, u.qualname, u.name, bases))
    family = {(rel, q) for rel, q in classes}
    names = {q.rsplit(".", 1)[-1] for _, q in classes}
    grown = True
    while grown:
        grown = False
        for rel, q, name, bases in info:
            if (rel, q) not in family and bases & names:
                family.add((rel, q))
                names.add(name)
                grown = True
    return sorted(f"{rel}::{q}." for rel, q in family)


# ---- the repo's functions, for callers, callees and constants ------------------------------------------------

def repo_modules(root: Path, names) -> dict[str, tuple[ast.Module, list[Unit]]]:
    out = {}
    for rel in sorted(names):
        p = root / rel
        if not p.is_file():
            continue
        tree = parse(p.read_text(encoding="utf-8", errors="replace"))
        if tree is not None:
            out[rel] = (tree, units(tree))
    return out


def call_targets(node: ast.AST, stems: set[str]) -> set[str]:
    """Names a piece of code CALLS as `name(...)`, `self.name(...)`, `cls.name(...)` or `<module>.name(...)`."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                out.add(f.id)
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and (f.value.id in ("self", "cls") or f.value.id in stems):
                out.add(f.attr)
    return out


def neighbors_of(keys: set[str], mods: dict) -> dict[str, str]:
    """{caller or callee key: the changed key it neighbours}, for the top-level functions and methods whose simple
    name is defined once in the repo (a name defined twice cannot say which one a call means; the map already
    holds every test that ran the changed function itself). A nested function is no neighbour: its parent is."""
    by_name: dict[str, list[str]] = {}
    node_of: dict[str, ast.AST] = {}
    for rel, (tree, us) in mods.items():
        for u in us:
            if u.kind == "func":
                k = f"{rel}::{u.qualname}"
                by_name.setdefault(u.name, []).append(k)
                node_of[k] = u.node
    stems = {Path(r).stem for r in mods}
    out: dict[str, str] = {}
    for key in sorted(keys):
        if key not in node_of:
            continue
        name = node_of[key].name  # type: ignore[attr-defined]
        for callee in sorted(call_targets(node_of[key], stems)):  # callees
            hit = by_name.get(callee, [])
            if len(hit) == 1 and hit[0] != key and "<locals>" not in hit[0]:
                out.setdefault(hit[0], key)
        if len(by_name.get(name, [])) == 1:  # callers
            for k, n2 in node_of.items():
                if k != key and "<locals>" not in k and name in call_targets(n2, stems):
                    out.setdefault(k, key)
    return out


def constant_users(consts: set[str], mods: dict) -> tuple[set[str], set[str], str | None]:
    """(function keys that use any of the names, the names with those derived from them, a reason when one is used
    by code that runs while a module loads). A module-level assignment built from a changed name changes that
    name's value too (`ORDER = [SECTIONS...]`): its own users follow."""
    names = set(consts)
    grown = True
    while grown:
        grown = False
        for rel, (tree, us) in mods.items():
            scopes = [tree.body] + [u.node.body for u in us if u.kind == "class"]
            for body in scopes:
                for s in body:
                    if isinstance(s, (*FUNC, ast.ClassDef, ast.Import, ast.ImportFrom)):
                        continue
                    bound = bound_names(s)
                    used = names & refs(getattr(s, "value", None) or s)
                    if bound and used and not bound <= names:
                        names |= bound
                        grown = True
                    elif used and not bound:
                        return set(), names, f"{', '.join(sorted(used))} is used by {rel}:{s.lineno}, which runs when the module loads"
    users: set[str] = set()
    for rel, (tree, us) in mods.items():
        for u in us:
            if u.kind == "func" and names & refs(u.node):
                users.add(f"{rel}::{u.qualname}")
    return users, names, None


# ---- the selection ---------------------------------------------------------------------------------------------

def checkout_reads(tree: ast.Module | None) -> tuple[list[tuple[str, ...]], bool]:
    """What a test reads of the checkout itself: the path prefixes of every `CHECKOUT / "dir" / "file"` it builds
    (`("claude", "skills")`), and whether it walks the whole tree (`CHECKOUT.rglob(...)`, a repo-wide scan)."""
    prefixes, wide = [], False
    if tree is None:
        return prefixes, wide
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "CHECKOUT" \
                and n.attr in ("rglob", "glob", "iterdir", "walk"):
            wide = wide or n.attr != "glob"  # CHECKOUT.glob("*") is one level; `CHECKOUT / "x" / ...` chains are handled below
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div):
            parts, cur = [], n
            while isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
                parts.append(cur.right)
                cur = cur.left
            if isinstance(cur, ast.Name) and cur.id == "CHECKOUT":
                consts = tuple(p.value for p in reversed(parts) if isinstance(p, ast.Constant) and isinstance(p.value, str))
                pre = []
                for p in reversed(parts):  # the leading constant parts only: a variable ends what is known
                    if isinstance(p, ast.Constant) and isinstance(p.value, str):
                        pre.extend(x for x in p.value.split("/") if x)
                    else:
                        break
                if consts or pre:
                    prefixes.append(tuple(pre))
    return prefixes, wide


def reads_file(prefixes: list[tuple[str, ...]], rel: str) -> bool:
    parts = tuple(rel.split("/"))
    return any(pre and parts[:len(pre)] == pre for pre in prefixes)


def test_texts(root: Path) -> dict[str, tuple[str, ast.Module | None]]:
    out = {}
    for p in sorted((root / "tests").glob("test_*.py")):
        text = p.read_text(encoding="utf-8", errors="replace")
        out[p.relative_to(root).as_posix()] = (text, parse(text))
    return out


def select(root: Path, changed: list[str], diff: str, *, event: str = "pull_request", base_branch: str = "edge",
           labels: tuple[str, ...] = (), testmap: dict | None = None, map_problem: str | None = None,
           unknown: tuple[str, ...] = (), old_source=None, neighbors: bool = True, granularity: str = "file") -> dict:
    """{"mode": full|subset|none, "files": [whole test files], "ids": [single tests], "why": [lines], "changed": [function keys]}.
    granularity "test": a test the map saw execute a function is picked on its own (its node id), unless the map
    stands a whole file for it; "file": always the whole file.
    old_source(rel) is the base's text of a file (None: it did not exist)."""
    def full(reason: str) -> dict:
        return {"mode": "full", "files": [], "ids": [], "why": [f"full suite: {reason}"], "changed": []}

    root = Path(root)
    if event != "pull_request":
        return full(f"{event}, not a pull request")
    if base_branch != "edge":
        return full(f"the pull request targets {base_branch}, not edge")
    if "full-ci" in labels:
        return full("the full-ci label")
    if old_source is None:
        def old_source(rel):
            return None
    lines_of = diff_lines(diff)
    picked: dict[str, list[str]] = {}  # whole test files -> why
    one: dict[str, list[str]] = {}  # single tests (node ids) -> why

    def note(test: str, why: str) -> None:
        if why not in picked.setdefault(test, []):
            picked[test].append(why)

    def note_one(test: str, why: str) -> None:
        if why not in one.setdefault(test, []):
            one[test].append(why)

    keys: dict[str, str] = {}  # changed function key -> why it changed
    consts: dict[str, set[str]] = {}  # rel -> constant names changed
    class_marks: dict[tuple[str, str], str] = {}  # (module, class) -> why every test that ran its methods should run
    class_names: set[str] = set()  # constants changed in a class body
    module_names: set[str] = set()  # constants changed at module level
    tests = None
    touched = False  # a file other than a test or a doc changed
    for rel in changed:
        if matches(rel, IGNORED):
            continue
        touched = touched or not TESTS.match(rel)
        if rel.endswith(".md") and rel.startswith(("dev/", "claude/")):  # the skills and dev/CLAUDE.md pin grove calls, read by many tests
            return full(f"{rel} is pinned Markdown (the skills and dev/ are part of the contract)")
        if rel.endswith(".md"):  # Markdown some test reads (README.md): the tests that read it run
            tests = tests or test_texts(root)
            for t, (_, tree) in tests.items():
                if reads_file(checkout_reads(tree)[0], rel):
                    note(t, f"reads {rel} (changed)")
            touched = True
            continue
        if matches(rel, INFRA):
            return full(f"{rel} is shared test/build infrastructure")
        path = root / rel
        if not rel.endswith(".py"):  # a file a test reads from the checkout (install.sh); none does: the suite
            tests = tests or test_texts(root)
            named = [t for t, (_, tree) in tests.items() if reads_file(checkout_reads(tree)[0], rel)]
            if not named:
                return full(f"{rel} is not Python and no test reads it")
            for t in named:
                note(t, f"reads {rel} (changed)")
            touched = True
            continue
        if TESTS.match(rel):  # a test module others import (fixtures, helpers): its importers run too, gone or not
            stem = Path(rel).stem
            if path.is_file():
                note(rel, "changed itself")
            for t in sorted(root.joinpath("tests").glob("test_*.py")):
                tr = t.relative_to(root).as_posix()
                tt = parse(t.read_text(encoding="utf-8", errors="replace"))
                if tr != rel and tt is not None and stem in imports(tt):
                    note(tr, f"imports {stem} (changed)")
            continue
        if rel.startswith("tests/"):
            return full(f"{rel} is test support code")
        # a source module: looked up in the execution map; a test that reads the file itself runs too
        tests = tests or test_texts(root)
        for tn, (_, ttree) in tests.items():
            if reads_file(checkout_reads(ttree)[0], rel):
                note(tn, f"reads {rel} (changed)")
        if testmap is None:
            return full(map_problem or "there is no execution map")
        old = old_source(rel)
        gone = not path.is_file()
        if "/" in rel or rel not in testmap["modules"]:
            if old is None and not gone:
                continue  # a brand-new module: only changed tests and changed callers can run it, and they are picked
            return full(f"{rel} is not a module the execution map covers")
        if gone:  # every function it had, from the map
            ks = [k for k in testmap["funcs"] if k.startswith(rel + "::")]
            if not ks:
                return full(f"{rel} is gone and no test executed it")
            for k in ks:
                keys[k] = "removed with its module"
            continue
        new_tree = parse(path.read_text(encoding="utf-8", errors="replace"))
        old_tree = parse(old) if old is not None else None
        if new_tree is None or (old is not None and old_tree is None):
            return full(f"{rel} does not parse")
        lines = lines_of.get(rel)
        if not lines or not (lines["new"] or lines["old"]):
            return full(f"the diff has no readable changed lines for {rel}")
        try:
            new_f, new_c, new_k = locate(rel, new_tree, units(new_tree), lines["new"])
            old_f, old_c, old_k = locate(rel, old_tree, units(old_tree), lines["old"]) if old_tree else (set(), set(), set())
        except Unmappable as e:
            return full(str(e))
        existing = {u.qualname for u in units(old_tree)} if old_tree else set()
        old_classes = {u.qualname for u in units(old_tree) if u.kind == "class"} if old_tree else set()
        module_names |= new_c | old_c
        for ks in (*new_k.values(), *old_k.values()):
            class_names |= ks
        consts.setdefault(rel, set()).update(*new_k.values(), *old_k.values())  # their users are looked up too
        for c in sorted(set(new_k) | set(old_k)):  # a framework reads class constants itself: whatever ran the class (or a subclass) runs
            class_marks[(rel, c)] = f"a constant in the body of {c} changed"
        for q in sorted(new_f):  # a new method has no map entry and no caller in the diff (on_key, on_mount, an override)
            if q not in existing and "." in q and q.rsplit(".", 1)[0] in old_classes:
                class_marks[(rel, q.rsplit(".", 1)[0])] = f"{q.rsplit('.', 1)[1]} is a new method of {q.rsplit('.', 1)[0]}"
        for q in sorted(new_f | old_f):
            keys[f"{rel}::{q}"] = "changed" if q in new_f else "removed"
        consts.setdefault(rel, set()).update(new_c | old_c)
        for q in sorted(new_f | old_f):  # a changed function that existed and that no test executes
            k = f"{rel}::{q}"
            if q in existing and k not in testmap["funcs"]:
                return full(f"{k} is executed by no test")
    names = set().union(*consts.values()) if consts else set()
    if keys or names or class_marks:
        if testmap is None:
            return full(map_problem or "there is no execution map")
        mods = repo_modules(root, testmap["modules"])
    funcs = testmap["funcs"] if testmap else {}
    ran = testmap["tests"] if testmap else []
    n_files = len({x.split("::")[0] for x in ran})

    def add(key: str, why: str) -> None:
        for i in funcs.get(key, []):
            tid = ran[i]
            f = tid.split("::")[0]
            if not (root / f).is_file():
                continue
            if "::" not in tid or granularity == "file":  # the map stands a whole file for it, or files were asked for
                note(f, why)
            else:
                note_one(tid, why)

    for k, why in sorted(keys.items()):
        add(k, f"executes {k} ({why})")
    if class_marks:
        prefixes = class_family(set(class_marks), mods)
        ks = [k for k in funcs if k.startswith(tuple(prefixes))]
        for (rel, c), why in sorted(class_marks.items()):
            if not any(k.startswith(tuple(class_family({(rel, c)}, mods))) for k in funcs):
                return full(f"{why}, and no test executed a method of {c} or a subclass")
        for k in sorted(ks):
            add(k, f"executes {k}, a method of a class changed in the diff or of a subclass ({'; '.join(sorted(set(class_marks.values())))[:80]})")
    tests = tests or test_texts(root)
    for nm in sorted(names):  # each changed name on its own: one used constant does not vouch for an unused one
        users, derived, loads = constant_users({nm}, mods)
        if loads:
            return full(loads)
        found = nm in class_names and nm not in module_names  # only a class-body name; one changed at module level too needs its own user.
        # a class-body constant: the class's tests were picked above, or the suite is full
        for k in sorted(users):
            if k in funcs:
                found = True
                add(k, f"executes {k}, which uses {', '.join(sorted(derived & refs_of(mods, k)))}")
        for tn, (_, tree) in tests.items():
            if tree is not None and derived & refs(tree):
                found = True
                note(tn, f"uses {', '.join(sorted(derived & refs(tree)))} (changed)")
        if not found:
            return full(f"{nm} (changed) is used by no executed function and no test")
    if neighbors and keys:
        for k, of in sorted(neighbors_of(set(keys), mods).items()):
            if len({ran[i].split("::")[0] for i in funcs.get(k, [])}) <= max(NEIGHBOR_MIN, NEIGHBOR_SHARE * n_files):  # `ok` or `dim`, which most tests run, says nothing about this change
                add(k, f"executes {k}, which calls or is called by {of} (changed)")
    if touched:  # a test that scans the whole checkout (the private-identifier scan) sees every file
        tests = tests or test_texts(root)
        for tn, (_, ttree) in tests.items():
            if checkout_reads(ttree)[1]:
                note(tn, "scans every file of the checkout")
    for t in unknown:
        if (root / t).is_file():
            note(t, "not in the execution map, or changed since it was recorded")
    ids = sorted(i for i in one if i.split("::")[0] not in picked)  # a file picked whole already has them
    if not picked and not ids:
        return {"mode": "none", "files": [], "ids": [], "why": ["no changed code needs tests beyond tests/contract"], "changed": sorted(keys)}
    why = [f"{f}: {'; '.join(w[:3])}" for f, w in sorted(picked.items())]
    by_file: dict[str, list[str]] = {}
    for i in ids:
        by_file.setdefault(i.split("::")[0], []).append(i)
    for f, group in sorted(by_file.items()):
        reasons: list[str] = []
        for i in group:
            reasons += [w for w in one[i] if w not in reasons]
        why.append(f"{f}: {len(group)} of its tests: {'; '.join(reasons[:3])}")
    return {"mode": "subset", "files": sorted(picked), "ids": ids, "why": why, "changed": sorted(keys)}


def refs_of(mods: dict, key: str) -> set[str]:
    rel, q = key.split("::", 1)
    for u in mods[rel][1]:
        if u.qualname == q:
            return refs(u.node)
    return set()


# ---- does the map line up with the PR's base? ---------------------------------------------------------------

def check_map(testmap: dict, tree: dict[str, str]) -> tuple[str | None, list[str]]:
    """(why the map cannot be used, the test files to run for being unknown to it), given {path: blob} of the base:
    the top-level modules must be exactly what the map was recorded at; a test file the map has not seen at this
    version is not mapped, so it runs."""
    if testmap.get("version") != MAP_VERSION:
        return f"the execution map has format {testmap.get('version')}, not {MAP_VERSION}", []
    if testmap.get("os") != platform.system():
        return f"the execution map is from {testmap.get('os')}, this is {platform.system()}", []
    mods = {p: b for p, b in tree.items() if "/" not in p and p.endswith(".py")}
    for p in sorted(set(mods) | set(testmap["modules"])):
        if mods.get(p) != testmap["modules"].get(p):
            return f"{p} at the PR's base is not the version the execution map (commit {testmap['commit'][:9]}) was recorded at", []
    unknown = sorted(p for p, b in tree.items() if TESTS.match(p) and testmap["test_blobs"].get(p) != b)
    return None, unknown


def base_tree(base_commit: str) -> dict[str, str]:
    out = {}
    for line in git("ls-tree", "-r", base_commit).splitlines():
        meta, path = line.split("\t", 1)
        out[path] = meta.split()[2]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--event", default="pull_request")
    ap.add_argument("--base-branch", default="edge")
    ap.add_argument("--labels", default="")
    ap.add_argument("--map", help="the execution map (testmap/merge.py), when there is one")
    ap.add_argument("--no-neighbors", action="store_true", help="only the functions the diff changes, not their callers and callees")
    ap.add_argument("--granularity", choices=("test", "file"), default="file", help="pick single tests the map saw execute a change, or their whole files")
    ap.add_argument("--args-file", help="write the pytest arguments (whole files, then test ids), one per line, for `pytest @FILE`")
    ap.add_argument("--github-output")
    ap.add_argument("--json", help="write the whole result here")
    a = ap.parse_args(argv)
    labels = tuple(x.strip() for x in a.labels.split(",") if x.strip())
    try:
        changed = git("diff", "--name-only", "--no-renames", f"{a.base}...HEAD").splitlines()
        diff = git("diff", "-U0", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", f"{a.base}...HEAD")
        testmap, problem, unknown, old_source = None, "there is no execution map for this run", [], None
        if a.map and Path(a.map).is_file():
            try:
                testmap = json.loads(Path(a.map).read_text(encoding="utf-8"))
                merge_base = git("merge-base", a.base, "HEAD").strip()
                problem, unknown = check_map(testmap, base_tree(merge_base))
                if problem:
                    testmap = None

                def old_source(rel, _b=merge_base):
                    try:
                        return git("show", f"{_b}:{rel}")
                    except RuntimeError:
                        return None
            except (ValueError, KeyError, OSError) as e:
                testmap, problem = None, f"the execution map is unreadable ({type(e).__name__}: {e})"
        r = select(ROOT, changed, diff, event=a.event, base_branch=a.base_branch, labels=labels, testmap=testmap,
                   map_problem=problem, unknown=tuple(unknown), old_source=old_source, neighbors=not a.no_neighbors, granularity=a.granularity)
    except Exception as e:  # cannot be mapped safely: the whole suite
        r = {"mode": "full", "files": [], "ids": [], "why": [f"full suite: selector failed ({type(e).__name__}: {e})"], "changed": []}
    print(f"test selection: {r['mode']}")
    for line in r["why"]:
        print("  " + line)
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as f:
            f.write(f"mode={r['mode']}\nfiles={' '.join(r['files'])}\n")
    if a.args_file:  # a file, not a command line: Windows allows about 8000 characters and a hundred test ids can pass that
        Path(a.args_file).write_text("".join(x + "\n" for x in [*r["files"], *r.get("ids", [])]), encoding="utf-8")
    if a.json:
        Path(a.json).write_text(json.dumps(r, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
