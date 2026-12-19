"""CI's test selector: which tests/test_*.py a pull request needs (test.yml).

For a pull request targeting `edge`, the diff against the base is mapped the way
grove_review.build_context maps it: the changed files and the symbols
(functions, classes, module-level constants) inside them, then one degree out:

  - callers and callees: repo functions that mention a changed symbol, and the
    repo-defined names a changed function mentions;
  - importing modules: repo modules that import a changed module;
  - tests: every tests/test_*.py that imports one of those modules, names one
    of those symbols, or names one of those modules' files (`grove_review.py`).

tests/contract always runs, on its own, and is never part of the selection.

It falls back to the FULL suite (mode=full) when
  - the event is not a pull request to `edge` (a push, a release PR to main,
    workflow_call from release.yml),
  - the PR carries the `full-ci` label,
  - shared test or build infrastructure changed (INFRA),
  - a changed file is not Python (and not Markdown/docs), or is gone,
  - a changed Python line cannot be tied to a symbol, or
  - a changed source file matches no test at all.

    python .github/scripts/select_tests.py <base-ref> --event pull_request --base-branch edge --labels "a,b"
        [--github-output FILE]

prints why each test file was picked (or why the suite is full), and writes
`mode=full|subset|none` and `files=<space separated>` to --github-output.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from grove_review import changed_lines, python_symbols  # noqa: E402  (the review bot's own diff reading)

INFRA = ["tests/conftest.py", "pyproject.toml", "uv.lock", ".github/workflows/test.yml", ".github/scripts/select_tests.py",
         "constraints.txt", "tests/fake_board.py", "tests/pack/*", "tests/userspace.py"]
IGNORED = ["docs/*", "tests/contract/*"]  # docs pin nothing; the contract always runs
SKIP_DIRS = {".venv", "node_modules", ".git", "__pycache__"}
TESTS = re.compile(r"^tests/test_[^/]*\.py$")


def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])}: {r.stderr.strip()}")
    return r.stdout


def refs(node: ast.AST) -> set[str]:
    """Every name a piece of code mentions: variables, attributes, called functions."""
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


def parse(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def removed_names(diff: str) -> dict[str, set[str]]:
    """{path: names} of the functions, classes and top-level constants a diff removes or rewrites: gone from
    the new side, so only the diff still has them."""
    out: dict[str, set[str]] = {}
    path = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif path and line.startswith("-") and not line.startswith("---"):
            m = re.match(r"-\s*(?:async\s+)?(?:def|class)\s+(\w+)", line) or re.match(r"-([A-Za-z_]\w*)\s*(?::[^=]*)?=[^=]", line)
            if m:
                out.setdefault(path, set()).add(m.group(1))
    return out


class Unmappable(Exception):
    pass


def changed_names(rel: str, text: str, lines: set[int]) -> set[str]:
    """The symbols of one changed source file the changed lines touch; Unmappable when a line is in none."""
    tree = parse(text)
    if tree is None:
        raise Unmappable(f"{rel} does not parse")
    names: set[str] = set()
    for n in sorted(lines):
        hit = [s for s in python_symbols(text) if s["start"] <= n <= s["end"]]
        if hit:  # the innermost symbol, and every enclosing class/function (a method changes its class's behaviour)
            names.update(s["name"] for s in hit)
            continue
        top = [s for s in tree.body if s.lineno <= n <= (s.end_lineno or s.lineno)]
        if not top:
            continue  # a comment or blank line between statements
        s = top[0]
        if isinstance(s, ast.Assign):
            names.update(t.id for t in s.targets if isinstance(t, ast.Name))
        elif isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name):
            names.add(s.target.id)
        elif isinstance(s, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in s.names)
        elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str):
            continue  # a module docstring
        else:
            raise Unmappable(f"{rel}:{n} is module-level code ({type(s).__name__}), not a symbol")
    return names


def repo_sources(root: Path) -> dict[str, tuple[str, ast.Module]]:
    out = {}
    for p in sorted(root.rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        if SKIP_DIRS & set(p.relative_to(root).parts) or rel.startswith("tests/"):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        tree = parse(text)
        if tree is not None:
            out[rel] = (text, tree)
    return out


def defined(tree: ast.Module) -> set[str]:
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}


def one_degree(rel: str, names: set[str], sources: dict) -> tuple[set[str], set[str]]:
    """(names, modules) one degree out of a changed file's changed names."""
    stem = Path(rel).stem
    all_names, modules = set(names), {stem}
    text, tree = sources[rel]
    # callees: repo-defined names a changed function mentions
    repo_defined = set().union(*(defined(t) for _, t in sources.values()))
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name in names:
            all_names |= refs(n) & repo_defined
    for other, (otext, otree) in sources.items():
        if other == rel:
            continue
        if stem in imports(otree):
            modules.add(Path(other).stem)  # importing modules
        for n in ast.walk(otree):  # callers: a function that mentions a changed name
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and names & refs(n):
                all_names.add(n.name)
                modules.add(Path(other).stem)
    for n in ast.walk(tree):  # callers in the same file
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name not in names and names & refs(n):
            all_names.add(n.name)
    return all_names, modules


def test_matches(tests: dict[str, tuple[str, ast.Module | None]], names: set[str], modules: set[str]) -> dict[str, str]:
    """{test file: why} for the tests that import one of the modules or name one of the names."""
    found = {}
    for rel, (text, tree) in tests.items():
        why = None
        imp = imports(tree) & modules if tree else set()
        if imp:
            why = f"imports {', '.join(sorted(imp))}"
        else:
            files = [m for m in sorted(modules) if f"{m}.py" in text]
            word = [n for n in sorted(names) if re.search(rf"\b{re.escape(n)}\b", text)]
            if files:
                why = f"names {files[0]}.py"
            elif word:
                why = "names " + ", ".join(word[:4]) + (", ..." if len(word) > 4 else "")
        if why:
            found[rel] = why
    return found


def test_texts(root: Path) -> dict[str, tuple[str, ast.Module | None]]:
    out = {}
    for p in sorted((root / "tests").glob("test_*.py")):
        text = p.read_text(encoding="utf-8", errors="replace")
        out[p.relative_to(root).as_posix()] = (text, parse(text))
    return out


def select(root: Path, changed: list[str], diff: str, *, event: str = "pull_request", base_branch: str = "edge",
           labels: tuple[str, ...] = ()) -> dict:
    """{"mode": full|subset|none, "files": [...], "why": [lines]}."""
    def full(reason: str) -> dict:
        return {"mode": "full", "files": [], "why": [f"full suite: {reason}"]}

    root = Path(root)
    if event != "pull_request":
        return full(f"{event}, not a pull request")
    if base_branch != "edge":
        return full(f"the pull request targets {base_branch}, not edge")
    if "full-ci" in labels:
        return full("the full-ci label")
    lines_of = changed_lines(diff)
    gone = removed_names(diff)
    picked: dict[str, str] = {}
    sources = None
    tests = None
    for rel in changed:
        if matches(rel, IGNORED):
            continue
        if rel.endswith(".md") and rel.startswith(("dev/", "claude/")):  # the skills and dev/CLAUDE.md pin grove calls, read by many tests
            return full(f"{rel} is pinned Markdown (the skills and dev/ are part of the contract)")
        if rel.endswith(".md"):  # Markdown some test reads (README.md, dev/CLAUDE.md): the tests naming the file run
            if tests is None:
                tests = test_texts(root)
            base = Path(rel).name
            for t, (text, _) in tests.items():
                if base in text:
                    picked.setdefault(t, f"names {base} (changed)")
            continue
        if matches(rel, INFRA):
            return full(f"{rel} is shared test/build infrastructure")
        path = root / rel
        if not rel.endswith(".py"):
            return full(f"{rel} is not Python")
        if TESTS.match(rel):  # a test module others import (fixtures, helpers): its importers run too, gone or not
            stem = Path(rel).stem
            if path.is_file():
                picked[rel] = "changed itself"
            for t in sorted(root.joinpath("tests").glob("test_*.py")):
                tr = t.relative_to(root).as_posix()
                tt = parse(t.read_text(encoding="utf-8", errors="replace"))
                if tr != rel and tt is not None and stem in imports(tt):
                    picked.setdefault(tr, f"imports {stem} (changed)")
            continue
        if not path.is_file():
            return full(f"{rel} is gone, its dependents cannot be mapped")
        if rel.startswith("tests/"):
            return full(f"{rel} is test support code")
        if sources is None:
            sources = repo_sources(root)
            tests = tests or test_texts(root)
        if rel not in sources:
            return full(f"{rel} does not parse")
        if not lines_of.get(rel):
            return full(f"the diff has no readable changed lines for {rel}")
        try:
            names = changed_names(rel, sources[rel][0], lines_of[rel]) | gone.get(rel, set())
        except Unmappable as e:
            return full(str(e))
        all_names, modules = one_degree(rel, names, sources)
        found = test_matches(tests, all_names, modules)
        found.pop(rel, None)
        if not found:
            return full(f"no test matches {rel} ({', '.join(sorted(names)) or 'no symbols'})")
        for t, why in found.items():
            picked.setdefault(t, f"{why} (via {rel})")
    if not picked:
        return {"mode": "none", "files": [], "why": ["no changed code needs tests beyond tests/contract"]}
    return {"mode": "subset", "files": sorted(picked), "why": [f"{t}: {w}" for t, w in sorted(picked.items())]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--event", default="pull_request")
    ap.add_argument("--base-branch", default="edge")
    ap.add_argument("--labels", default="")
    ap.add_argument("--github-output")
    a = ap.parse_args(argv)
    labels = tuple(x.strip() for x in a.labels.split(",") if x.strip())
    try:
        changed = git("diff", "--name-only", "--no-renames", f"{a.base}...HEAD").splitlines()
        diff = git("diff", "-U0", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", f"{a.base}...HEAD")
        r = select(ROOT, changed, diff, event=a.event, base_branch=a.base_branch, labels=labels)
    except Exception as e:  # cannot be mapped safely: the whole suite
        r = {"mode": "full", "files": [], "why": [f"full suite: selector failed ({type(e).__name__}: {e})"]}
    print(f"test selection: {r['mode']}")
    for line in r["why"]:
        print("  " + line)
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as f:
            f.write(f"mode={r['mode']}\nfiles={' '.join(r['files'])}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
