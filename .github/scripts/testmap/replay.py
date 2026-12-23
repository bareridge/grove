"""Replay past pull requests through the selector, and break what they changed on purpose.

    python .github/scripts/testmap/replay.py 181 178 180            # how much of the suite each would run
    python .github/scripts/testmap/replay.py 181 177 --break        # and: break a changed function, a selected test fails?

For each pull request (a number in this repo's GitHub, merged or open) it
  1. checks out the PR's base in a scratch worktree and records the execution map there with a full run
     (cached by base commit in --work, so a second run of the same PR is quick),
  2. checks out the PR's head, runs the selector as CI does (`select_tests.py <base> --map ...`), whole files and
     single tests both, runs each selection (it must pass on the unbroken head) and prints files, tests and seconds,
  3. with --break, for up to --break-max of the functions the PR changed: inserts `raise RuntimeError` as the
     function's first statement, runs the SELECTED tests, and says whether one failed (it must), then restores it.

Needs `gh`, git, a venv with pytest + pytest-xdist (--python), and Python 3.12+. Tests run with -n --jobs and,
when --lock names a file and flock exists, under that lock (one full run at a time on a shared machine).
The scratch worktrees are removed at the end unless --keep.
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]


def sh(*cmd, cwd=REPO, check=True, env=None, capture=True) -> subprocess.CompletedProcess:
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=capture, text=True, encoding="utf-8")
    if check and r.returncode:
        raise SystemExit(f"{' '.join(map(str, cmd))[:200]}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    return r


def load_selector():
    spec = importlib.util.spec_from_file_location("select_tests", REPO / ".github" / "scripts" / "select_tests.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Runner:
    def __init__(self, python: str, jobs: int, lock: str | None):
        self.python, self.jobs = python, jobs
        self.lock = [shutil.which("flock"), os.path.expanduser(lock)] if lock and shutil.which("flock") else []

    def pytest(self, cwd: Path, args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
        cmd = [*self.lock, self.python, "-m", "pytest", "-n", str(self.jobs), "-q", "-p", "no:cacheprovider", *args]
        return sh(*cmd, cwd=cwd, check=False, env={**os.environ, **(env or {})})

    def count(self, cwd: Path, files: list[str]) -> int:
        r = sh(self.python, "-m", "pytest", "--collect-only", "-q", "-n", "0", "-p", "no:cacheprovider", *files, cwd=cwd, check=False)
        m = re.search(r"(\d+) tests? collected", r.stdout) or re.search(r"^(\d+)/\d+ tests collected", r.stdout, re.M)
        if m:
            return int(m.group(1))
        return sum(1 for line in r.stdout.splitlines() if "::" in line)


def worktree(path: Path, rev: str) -> Path:
    if not path.exists():
        sh("git", "worktree", "add", "--detach", path, rev)
    return path


def pr_range(n: int) -> tuple[str, str, str]:
    """(base sha, head sha, state): a merged PR's merge commit and its first parent; an open one's head and its
    merge base with the base branch."""
    j = json.loads(sh("gh", "pr", "view", n, "-R", "bareridge/grove", "--json", "state,mergeCommit,headRefOid,baseRefName").stdout)
    sh("git", "fetch", "-q", "origin", f"pull/{n}/head", f"{j['baseRefName']}")
    if j["state"] == "MERGED":
        head = j["mergeCommit"]["oid"]
        return sh("git", "rev-parse", f"{head}^1").stdout.strip(), head, "merged"
    head = j["headRefOid"]
    return sh("git", "merge-base", f"origin/{j['baseRefName']}", head).stdout.strip(), head, "open"


def patch_conftest(wt: Path) -> None:
    """An older base has no recorder hook in World() in its tests/conftest.py (a world built once per process is
    credited to every test that uses it): lay the same edit over it."""
    c = wt / "tests" / "conftest.py"
    text = c.read_text(encoding="utf-8")
    if "use_template" in text:
        return
    old = "        tpl = template(\"world\", name)\n        if tpl is None:\n            build()\n"
    if old not in text:
        print("  warning: tests/conftest.py has no world() build to mark; worlds count for the first test only")
        return
    text = text.replace(old, "        tpl = template(\"world\", name)\n        rec = sys.modules.get(\"recorder\")\n        if rec:\n"
                        "            rec.use_template(f\"world:{name}\")\n        if tpl is None:\n"
                        "            with rec.template_build(f\"world:{name}\") if rec else contextlib.nullcontext():\n                build()\n")
    if "import contextlib" not in text:
        text = text.replace("import atexit\n", "import atexit\nimport contextlib\n", 1)
    c.write_text(text, encoding="utf-8")


def record_map(run: Runner, work: Path, base: str) -> Path:
    out = work / f"map3-{base[:9]}.json"
    if out.exists():
        return out
    wt = worktree(work / f"base-{base[:9]}", base)
    raw = work / f"raw-{base[:9]}"
    shutil.rmtree(raw, ignore_errors=True)
    shutil.copytree(HERE, wt / ".github" / "scripts" / "testmap", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    patch_conftest(wt)
    env = {"TESTMAP_DIR": str(raw), "TESTMAP_ROOT": str(wt), "PYTHONPATH": str(wt / ".github" / "scripts" / "testmap")}
    t = time.time()
    r = run.pytest(wt, ["-p", "pytest_testmap", "--ignore=tests/contract", "-o", "faulthandler_timeout=240"], env)
    print(f"  recorded the map at {base[:9]} in {time.time() - t:.0f}s: {r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-300:]}")
    sh(sys.executable, HERE / "merge.py", raw, out, "--root", wt)
    shutil.rmtree(raw, ignore_errors=True)
    return out


def select(sel_path: Path, wt: Path, base: str, map_file: Path, granularity: str) -> dict:
    out = wt / f"selection-{granularity}.json"
    args = wt / f"args-{granularity}.txt"
    sh(sys.executable, sel_path, base, "--event", "pull_request", "--base-branch", "edge", "--map", map_file, "--json", out,
       "--granularity", granularity, "--args-file", args, cwd=wt)
    r = json.loads(out.read_text())
    r["args"] = args
    return r


def break_function(sel, path: Path, qualname: str) -> bool:
    """Insert `raise RuntimeError` as the first statement of the function; False when it cannot be done safely."""
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    node = next((u.node for u in sel.units(tree) if u.kind == "func" and u.qualname == qualname), None)
    if node is None:
        return False
    body = node.body
    first = body[1] if len(body) > 1 and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
        and isinstance(body[0].value.value, str) else body[0]
    if first.lineno == node.lineno:  # `def f(): return 1` on one line
        return False
    lines = text.splitlines(keepends=True)
    lines.insert(first.lineno - 1, " " * first.col_offset + 'raise RuntimeError("testmap: broken on purpose")\n')
    path.write_text("".join(lines), encoding="utf-8")
    return True


# Edits a framework or a name lookup turns into behaviour with no call in the diff: (what, file, old text, new text).
KINDS = [
    ("a class constant Textual reads (WrapUp.BINDINGS: no space binding)", "grove_tui.py", 'Binding("space", "tick", "tick"), ', ""),
    ("a new method of an existing class (WrapUp.on_key)", "grove_tui.py",
     "    def on_mount(self) -> None:\n        table = self.query_one(DataTable)\n        for label, key in ((\"\", \"tick\"), (\"WHAT\"",
     "    def on_key(self, event) -> None:\n        raise RuntimeError(\"testmap: a new method\")\n\n    def on_mount(self) -> None:\n        table = self.query_one(DataTable)\n        for label, key in ((\"\", \"tick\"), (\"WHAT\""),
    ("a class constant and an unused constant together (WrapUp.BINDINGS, DEFAULT_MAX_AGE)", "grove_update.py", "@both", None),
    ("two constants, one used and one used by nothing (CACHE_NAME, DEFAULT_MAX_AGE)", "grove_update.py", None, None),
]


def kinds(run: Runner, work: Path) -> int:
    """Edit the current commit in the three ways the selector once missed, select as CI does, run the selection."""
    base = sh("git", "rev-parse", "HEAD").stdout.strip()
    map_file = record_map(run, work, base)
    bad = 0
    for what, rel, old, new in KINDS:
        wt = work / f"kinds-{base[:9]}"
        if wt.exists():
            sh("git", "worktree", "remove", "--force", wt)
        worktree(wt, base)
        path = wt / rel
        text = path.read_text(encoding="utf-8")
        if old == "@both":  # the BINDINGS edit is in grove_tui.py: this one changes the unused constant in its own file
            text = text.replace("DEFAULT_MAX_AGE = 3600", "DEFAULT_MAX_AGE = 3601")
            tui = wt / "grove_tui.py"
            tui.write_text(tui.read_text(encoding="utf-8").replace('Binding("space", "tick", "tick"), ', ""), encoding="utf-8")
        elif old is None:
            text = text.replace('CACHE_NAME = "engine-update.json"', 'CACHE_NAME = "engine-update2.json"').replace("DEFAULT_MAX_AGE = 3600", "DEFAULT_MAX_AGE = 3601")
        else:
            assert text.count(old) == 1, (what, text.count(old))
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8")
        sh("git", "-c", "user.name=replay", "-c", "user.email=replay@example.invalid", "commit", "-qam", what, cwd=wt)
        shutil.copy2(REPO / ".github" / "scripts" / "select_tests.py", wt / ".github" / "scripts" / "select_tests.py")
        r = select(wt / ".github" / "scripts" / "select_tests.py", wt, base, map_file, "file")
        print(f"\n{what}\n  selection: {r['mode']}, {len(r['files'])} whole files, {len(r['ids'])} single tests; {r['why'][0][:160]}")
        if r["mode"] == "subset":
            res = run.pytest(wt, [f"@{r['args']}", "-x", "-o", "faulthandler_timeout=240"])
            failed = [l for l in res.stdout.splitlines() if l.startswith(("FAILED", "ERROR"))][:1]
            print(f"  run: {'a selected test FAILED' if res.returncode else 'NO selected test failed'} {failed[0][:150] if failed else ''}")
            bad += not res.returncode
        else:
            print("  the full suite would run")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prs", nargs="*", type=int)
    ap.add_argument("--kinds", action="store_true", help="instead of PRs: edit the current commit in the three ways a framework or a name lookup reaches code without a call (a class constant, a new method, two constants)")
    ap.add_argument("--work", default=str(Path.home() / ".cache" / "grove-testmap-replay"))
    ap.add_argument("--python", default=str(REPO / ".venv" / "bin" / "python"), help="a Python 3.12+ with pytest and pytest-xdist")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--lock", default="~/.cache/grove-test.lock")
    ap.add_argument("--granularity", choices=("test", "file"), default="test", help="which selection the breaks run")
    ap.add_argument("--break", dest="brk", action="store_true")
    ap.add_argument("--break-max", type=int, default=2)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args(argv)
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    run = Runner(a.python, a.jobs, a.lock)
    if a.kinds:
        return kinds(run, work)
    sel = load_selector()
    rows, broke = [], []
    total_cache: dict[str, int] = {}
    for n in a.prs:
        base, head, state = pr_range(n)
        print(f"#{n} ({state}): base {base[:9]} head {head[:9]}")
        map_file = record_map(run, work, base)
        wt = worktree(work / f"head-{head[:9]}", head)
        shutil.copy2(REPO / ".github" / "scripts" / "select_tests.py", wt / ".github" / "scripts" / "select_tests.py")
        total = total_cache.setdefault(base, run.count(wt, ["tests", "--ignore=tests/contract"]))
        all_files = len(list((wt / "tests").glob("test_*.py")))
        sels = {g: select(wt / ".github" / "scripts" / "select_tests.py", wt, base, map_file, g) for g in ("file", "test")}
        row = {}
        for g, r in sels.items():
            if r["mode"] != "subset":
                row[g] = (r["mode"], all_files, total, None, True)
                continue
            n_tests = run.count(wt, r["files"]) + len(r["ids"]) if r["files"] else len(r["ids"])
            # unbroken, the selection must pass; pytest's own time (collection and tests, no lock wait)
            res = run.pytest(wt, [f"@{r['args']}", "-o", "faulthandler_timeout=240"])
            m = re.search(r" in ([\d.]+)s", res.stdout.strip().splitlines()[-1] if res.stdout.strip() else "")
            row[g] = ("subset", len(r["files"]) + len({i.split("::")[0] for i in r["ids"]} - set(r["files"])), n_tests, float(m.group(1)) if m else None, res.returncode == 0)
            if res.returncode:
                print(f"   !! the {g} selection FAILS on the unbroken head:\n" + "\n".join(res.stdout.splitlines()[-8:]))
        rows.append((n, state, row, all_files, total))
        for line in sels[a.granularity]["why"][:30]:
            print("   " + line)
        res = sels[a.granularity]
        if a.brk and res["mode"] == "subset":
            todo = [k for k in res["changed"] if k.split("::", 1)[0].endswith(".py")][: max(a.break_max * 3, 6)]
            done = 0
            for k in todo:
                if done >= a.break_max:
                    break
                rel, q = k.split("::", 1)
                p = wt / rel
                if not p.is_file() or not break_function(sel, p, q):
                    continue
                done += 1
                r = run.pytest(wt, [f"@{res['args']}", "-x", "-o", "faulthandler_timeout=240"])
                failed = [l for l in r.stdout.splitlines() if l.startswith(("FAILED", "ERROR"))][:2]
                sh("git", "checkout", "--", rel, cwd=wt)
                verdict = "a selected test FAILED" if r.returncode else "NO selected test failed"
                hit = re.match(r"(?:FAILED|ERROR) (tests/[^:\s]+)", failed[0]) if failed else None
                tid = failed[0].split(" ")[1].split(" - ")[0] if failed else ""
                alone = tid in res["ids"] or (hit and hit.group(1) in res["files"])
                via = f"selected as {'itself' if tid in res['ids'] else 'its whole file'}" if alone else ""
                print(f"   break {k}: {verdict} {failed[0] if failed else ''} [{via}]")
                broke.append((n, k, bool(r.returncode), f"{failed[0] if failed else ''} [{via}]"))
    print("\nPR     state   whole files                                       | single tests   (files, tests, seconds, passes unbroken)")
    for n, state, row, all_files, total in rows:
        cells = []
        for g in ("file", "test"):
            mode, files, tests, secs, ok = row[g]
            cells.append(f"{mode:6} {files:2}/{all_files} files {tests:4}/{total} tests {('%5.0fs' % secs) if secs else '   n/a'} {'ok' if ok else 'FAILS'}")
        print(f"#{n:<5} {state:7} " + " | ".join(cells))
    if broke:
        print("\nbroken on purpose:")
        for n, k, failed, why in broke:
            print(f"#{n:<5} {k:55} {'fails' if failed else 'PASSES (not caught)'}  {why}")
    if not a.keep:
        for p in work.glob("head-*"):
            sh("git", "worktree", "remove", "--force", p, check=False)
    return 1 if any(not f for _, _, f, _ in broke) else 0


if __name__ == "__main__":
    sys.exit(main())
