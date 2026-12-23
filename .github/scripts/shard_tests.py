"""Split the full suite into shards, and check that the shards together ran every test exactly once.

    python .github/scripts/shard_tests.py plan   --shards N --index I --args-file F [--durations J]
    python .github/scripts/shard_tests.py verify --ran DIR            [--durations J]

plan: collects the tests (tests/contract excluded: it runs once per system, on its own), groups them by file
(a file's tests share its fixtures), and deals the files out so the shards weigh the same: heaviest file first, each
to the lightest shard so far. A file's weight is its recorded seconds (--durations, {"tests/test_x.py": 12.3}); a
file with none weighs its test count times the median seconds a test took among the files that have one (1 when none
does), so the split is stable and never drops a file. The same inputs always give the same split. Writes the
shard's files, one per line, to the args file (pytest "@file").

verify: every shard's recorder (shard_ran.py) wrote the node ids it ran; collects the tests again and fails unless
the shards' ids are exactly the collected ones, each once.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from pathlib import Path


def collect() -> list[str]:
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-n", "0", "-p", "no:cacheprovider",
                        "--ignore=tests/contract"], capture_output=True, text=True, encoding="utf-8")
    ids = [ln.strip() for ln in r.stdout.splitlines() if "::" in ln and not ln.startswith(" ")]
    if r.returncode or not ids:
        sys.exit(f"collecting the tests failed ({r.returncode}):\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    return ids


def split(ids: list[str], shards: int, durations: dict[str, float]) -> list[list[str]]:
    files: dict[str, int] = {}
    for tid in ids:
        f = tid.split("::", 1)[0]
        files[f] = files.get(f, 0) + 1
    per_test = [durations[f] / n for f, n in files.items() if durations.get(f)]
    guess = statistics.median(per_test) if per_test else 1.0
    weight = {f: durations.get(f) or n * guess for f, n in files.items()}
    out: list[list[str]] = [[] for _ in range(shards)]
    load = [0.0] * shards
    for f in sorted(files, key=lambda f: (-weight[f], f)):
        i = min(range(shards), key=lambda k: (load[k], k))
        out[i].append(f)
        load[i] += weight[f]
    print("shard weights:", ", ".join(f"{x:.0f}" for x in load), file=sys.stderr)
    return [sorted(o) for o in out]


def load_durations(path: str | None) -> dict[str, float]:
    return json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).is_file() else {}


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--shards", type=int, required=True)
    p.add_argument("--index", type=int, required=True, help="1-based")
    p.add_argument("--args-file", required=True)
    p.add_argument("--durations")
    v = sub.add_parser("verify")
    v.add_argument("--ran", required=True)
    v.add_argument("--shards", type=int, required=True)
    a = ap.parse_args()
    ids = collect()
    if a.cmd == "plan":
        if not 1 <= a.index <= a.shards:
            sys.exit(f"--index {a.index} is outside 1..{a.shards}")
        mine = split(ids, a.shards, load_durations(a.durations))[a.index - 1]
        Path(a.args_file).write_text("\n".join(mine) + "\n", encoding="utf-8")
        print(f"shard {a.index}/{a.shards}: {len(mine)} files")
        return 0
    files = sorted(Path(a.ran).glob("ran-*.txt"))
    if len(files) != a.shards:
        sys.exit(f"{len(files)} shards reported, expected {a.shards}: the suite is not proven complete")
    seen: dict[str, int] = {}
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line:
                seen[line] = seen.get(line, 0) + 1
    want = set(ids)
    missing = sorted(want - set(seen))
    extra = sorted(set(seen) - want)
    twice = sorted(t for t, n in seen.items() if n > 1)
    if missing or extra or twice or len(ids) != len(want):
        for label, xs in (("never ran", missing), ("ran but not collected", extra), ("ran more than once", twice)):
            for t in xs[:20]:
                print(f"{label}: {t}")
        sys.exit(f"the shards did not run every test exactly once ({len(missing)} missing, {len(twice)} repeated)")
    print(f"all {len(want)} tests ran exactly once across {a.shards} shards")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
