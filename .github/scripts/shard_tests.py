"""Split the full suite into shards, and check that the shards together ran every test exactly once.

    python .github/scripts/shard_tests.py plan    --shards N --index I --args-file F [--durations J] [--system S]
    python .github/scripts/shard_tests.py verify  --ran DIR --shards N
    python .github/scripts/shard_tests.py refresh RUN_ID [--repo OWNER/NAME]   # new durations from a finished run

plan: collects the tests (tests/contract excluded: it runs once per system, on its own), groups them by file
(a file's tests share its fixtures), and deals the files out so the shards weigh the same: heaviest file first, each
to the lightest shard so far. A file's weight is its recorded seconds on this system (--durations, default
.github/test-durations.json: {"linux": {"tests/test_x.py": 12.3}, "windows": {...}, "macos": {...}}; a Windows file
costs what it costs on Windows); a file with none (a new one) weighs its test count times the median seconds a test took among the files that have one (1 when none
does), so the split is stable and never drops a file. The same inputs always give the same split. Writes the
shard's files, one per line, to the args file (pytest "@file").

refresh: every shard of a run leaves its junit report (artifact junit-<runner>-<shard>); this adds up the seconds
per test file, per system, and rewrites the durations file with them (files that no longer exist are dropped, a
system the run did not cover keeps its old numbers). Commit the result; run it after tests are added or slow down.

verify: every shard's recorder (shard_ran.py) wrote the node ids it ran; collects the tests again and fails unless
the shards' ids are exactly the collected ones, each once.
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

DURATIONS = Path(__file__).resolve().parents[1] / "test-durations.json"
SYSTEMS = {"ubuntu": "linux", "windows": "windows", "macos": "macos", "linux": "linux", "darwin": "macos"}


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
    per_test = [durations[f] / n for f, n in files.items() if durations.get(f)]  # a file skipped whole (0.0) says nothing about a test's cost
    guess = statistics.median(per_test) if per_test else 1.0
    weight = {f: durations[f] if f in durations else n * guess for f, n in files.items()}  # a recorded 0.0 is a record: that file is skipped here
    out: list[list[str]] = [[] for _ in range(shards)]
    load = [0.0] * shards
    for f in sorted(files, key=lambda f: (-weight[f], f)):
        i = min(range(shards), key=lambda k: (load[k], k))
        out[i].append(f)
        load[i] += weight[f]
    print("shard weights:", ", ".join(f"{x:.0f}" for x in load), file=sys.stderr)
    return [sorted(o) for o in out]


def system_name(name: str | None = None) -> str:
    """linux | windows | macos, from a runner name (ubuntu-latest), a platform.system(), or this machine."""
    key = (name or platform.system()).lower().split("-")[0]
    return SYSTEMS.get(key, key)


def load_durations(path: str | Path | None, system: str | None = None) -> dict[str, float]:
    """One system's seconds per test file ({} when there is no file or no record: the split then weighs by count)."""
    if not path or not Path(path).is_file():
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError:
        return {}
    table = data.get(system or system_name()) if isinstance(data, dict) else None
    if not isinstance(table, dict):
        return {}
    return {f: float(x) for f, x in table.items() if isinstance(x, (int, float)) and not isinstance(x, bool)}


def junit_seconds(xml_files: list[Path], root: Path) -> dict[str, float]:
    """Seconds per test file from pytest junit reports (classname tests.test_x[.Class] names tests/test_x.py)."""
    out: dict[str, float] = {}
    for x in xml_files:
        for case in ET.parse(x).getroot().iter("testcase"):
            parts = (case.get("classname") or "").split(".")
            for n in range(len(parts), 0, -1):
                rel = "/".join(parts[:n]) + ".py"
                if (root / rel).is_file():
                    out[rel] = out.get(rel, 0.0) + float(case.get("time") or 0)
                    break
    return {f: round(t, 1) for f, t in sorted(out.items())}


def refresh(run_id: str, repo: str | None, path: Path = DURATIONS) -> int:
    root = path.parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        cmd = ["gh", "run", "download", run_id, "-p", "junit-*", "-D", tmp] + (["--repo", repo] if repo else [])
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        if r.returncode:
            sys.exit(f"gh run download failed: {r.stderr.strip()}")
        by_system: dict[str, list[Path]] = {}
        shards: dict[str, list[int]] = {}
        for d in sorted(Path(tmp).glob("junit-*")):
            runner, _, n = d.name[len("junit-"):].rpartition("-")
            system = system_name(runner)
            by_system.setdefault(system, []).extend(d.glob("*.xml"))
            shards.setdefault(system, []).append(int(n) if n.isdigit() else 0)
        if not by_system:
            sys.exit("that run left no junit reports (artifacts junit-*)")
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if not isinstance(data, dict):
            data = {}
        have = {p.relative_to(root).as_posix() for p in (root / "tests").glob("test_*.py")}
        new_tables: dict[str, dict[str, float]] = {}
        for system, files in by_system.items():
            table = junit_seconds(files, root)
            ids = sorted(shards[system])
            if ids != list(range(1, len(ids) + 1)):
                sys.exit(f"{system}: shard reports {ids} are not 1..{len(ids)}: a shard's report is missing, refusing to replace its numbers")
            if len(files) < len(ids):
                sys.exit(f"{system}: {len(ids)} shards but {len(files)} junit files: a report is empty or missing, refusing")
            if have - set(table):  # a shard that never reported leaves its files uncovered (a skipped file still reports, as 0)
                sys.exit(f"{system}: no record for {sorted(have - set(table))[:5]}: the run was cut short, refusing to replace the numbers")
            new_tables[system] = table
        for system, table in new_tables.items():
            data[system] = table
            print(f"{system}: {len(table)} files, {sum(table.values()):.0f} s of test time from {len(by_system[system])} shard reports")
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--shards", type=int, required=True)
    p.add_argument("--index", type=int, required=True, help="1-based")
    p.add_argument("--args-file", required=True)
    p.add_argument("--durations", default=str(DURATIONS))
    p.add_argument("--system", help="linux | windows | macos (default: this machine)")
    rf = sub.add_parser("refresh")
    rf.add_argument("run_id")
    rf.add_argument("--repo")
    v = sub.add_parser("verify")
    v.add_argument("--ran", required=True)
    v.add_argument("--shards", type=int, required=True)
    a = ap.parse_args()
    if a.cmd == "refresh":
        return refresh(a.run_id, a.repo)
    ids = collect()
    if a.cmd == "plan":
        if not 1 <= a.index <= a.shards:
            sys.exit(f"--index {a.index} is outside 1..{a.shards}")
        mine = split(ids, a.shards, load_durations(a.durations, a.system))[a.index - 1]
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
