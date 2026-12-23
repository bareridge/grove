"""Merge what the recorder wrote into the execution map select_tests.py reads.

    python .github/scripts/testmap/merge.py <recorder dir> <map.json> [--root .]

The map says, for each repo function (`grove.py::Grove.run`), which tests execute it (node ids), and fingerprints
what it was recorded against: the git blob of every top-level module and every tests/test_*.py, so the
selector can tell whether the map still lines up with a pull request's base. Refuses (exit 1) when nothing
was recorded: an empty map must never pass for a real one.
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

VERSION = 2


def blob(root: Path, rel: str) -> str:
    r = subprocess.run(["git", "hash-object", rel], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError(f"git hash-object {rel}: {r.stderr.strip()}")
    return r.stdout.strip()


def build(raw: Path, root: Path) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from recorder import unescape
    funcs: dict[str, set[str]] = {}
    uses: dict[str, set[str]] = {}  # template -> the tests that used it
    for p in sorted(raw.glob("*.tsv")):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            if parts[1] == "@template":
                uses.setdefault(parts[2], set()).add(unescape(parts[0]))
            else:
                funcs.setdefault(f"{parts[1]}::{parts[2]}", set()).add(unescape(parts[0]))
    for key, ts in list(funcs.items()):  # what a template's build ran counts for every test that used the template
        for tid in [x for x in ts if x.startswith("template:")]:
            ts.discard(tid)
            ts |= uses.get(tid[len("template:"):], set())
        if not ts:
            del funcs[key]
    if not funcs:
        raise SystemExit(f"nothing recorded in {raw}")
    ids = sorted({t for ts in funcs.values() for t in ts})
    index = {t: i for i, t in enumerate(ids)}
    modules = sorted(p.name for p in root.glob("*.py"))
    tests = sorted(p.relative_to(root).as_posix() for p in (root / "tests").glob("test_*.py"))
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
    return {
        "version": VERSION, "commit": head, "python": platform.python_version(), "os": platform.system(),
        "modules": {m: blob(root, m) for m in modules},
        "test_blobs": {t: blob(root, t) for t in tests},
        "tests": ids,  # node ids, or a bare file when the whole file stands for the test
        "funcs": {k: sorted(index[t] for t in ts) for k, ts in sorted(funcs.items())},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("raw")
    ap.add_argument("out")
    ap.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    m = build(Path(a.raw), Path(a.root).resolve())
    Path(a.out).write_text(json.dumps(m, separators=(",", ":")), encoding="utf-8")
    print(f"execution map: {len(m['funcs'])} functions, {len(m['tests'])} tests, python {m['python']} on {m['os']} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
