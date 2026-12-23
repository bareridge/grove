"""CI's sharding of the full suite (.github/scripts/shard_tests.py, testmap/shard_ran.py): the shards are a
partition of the tests, the same split every time, and a shard that is missing, repeated or short fails the run."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

CHECKOUT = Path(__file__).resolve().parents[1]
SCRIPT = CHECKOUT / ".github" / "scripts" / "shard_tests.py"
spec = importlib.util.spec_from_file_location("shard_tests", SCRIPT)
sh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sh)

IDS = [f"tests/test_{f}.py::test_{n}" for f, count in (("a", 9), ("b", 5), ("c", 4), ("d", 2), ("e", 2), ("f", 1)) for n in range(count)]


def test_the_shards_partition_the_files():
    out = sh.split(IDS, 3, {})
    files = [f for shard in out for f in shard]
    assert sorted(files) == sorted({i.split("::")[0] for i in IDS})  # each file in exactly one shard
    assert len(files) == len(set(files))


def test_the_split_is_stable_and_balanced():
    assert sh.split(IDS, 3, {}) == sh.split(list(reversed(IDS)), 3, {})
    loads = [sum(sum(1 for i in IDS if i.startswith(f + "::")) for f in shard) for shard in sh.split(IDS, 3, {})]
    assert max(loads) - min(loads) <= 4  # 23 tests in three shards, the heaviest file (9) alone in one


def test_recorded_durations_outweigh_counts_and_a_file_without_one_still_runs():
    # test_f has one test but a long recorded time; test_a has none recorded and is guessed from the others
    out = sh.split(IDS, 2, {"tests/test_f.py": 1000.0, "tests/test_b.py": 5.0, "tests/test_c.py": 4.0, "tests/test_d.py": 2.0, "tests/test_e.py": 2.0})
    assert ["tests/test_f.py"] in out  # alone in its shard
    assert any("tests/test_a.py" in shard for shard in out)


def test_more_shards_than_files_leaves_some_empty_but_loses_nothing():
    out = sh.split(IDS, 10, {})
    assert sum(len(s) for s in out) == 6


def run_verify(tmp_path, ran: dict[str, list[str]], ids: list[str], shards: int):
    for name, lines in ran.items():
        (tmp_path / name).write_text("".join(f"{x}\n" for x in lines), encoding="utf-8")
    sh.collect = lambda: ids
    sys.argv = ["shard_tests.py", "verify", "--ran", str(tmp_path), "--shards", str(shards)]
    return sh.main()


def test_verify_passes_when_every_test_ran_once(tmp_path):
    assert run_verify(tmp_path, {"ran-1.txt": IDS[:10], "ran-2.txt": IDS[10:]}, IDS, 2) == 0


@pytest.mark.parametrize("ran, why", [
    ({"ran-1.txt": IDS[:10], "ran-2.txt": IDS[11:]}, "1 missing"),
    ({"ran-1.txt": IDS[:11], "ran-2.txt": IDS[10:]}, "1 repeated"),
    ({"ran-1.txt": IDS[:10], "ran-2.txt": IDS[10:] + ["tests/test_x.py::test_x"]}, "extra"),
    ({"ran-1.txt": IDS}, "a shard never reported"),
])
def test_verify_fails_otherwise(tmp_path, ran, why):
    with pytest.raises(SystemExit):
        run_verify(tmp_path, ran, IDS, 2)


def test_plan_writes_this_shards_files(tmp_path):
    r = subprocess.run([sys.executable, str(SCRIPT), "plan", "--shards", "2", "--index", "1", "--args-file", str(tmp_path / "a.txt")],
                       capture_output=True, text=True, encoding="utf-8", cwd=CHECKOUT)
    r2 = subprocess.run([sys.executable, str(SCRIPT), "plan", "--shards", "2", "--index", "2", "--args-file", str(tmp_path / "b.txt")],
                        capture_output=True, text=True, encoding="utf-8", cwd=CHECKOUT)
    assert r.returncode == 0 and r2.returncode == 0, (r.stderr, r2.stderr)
    a = set((tmp_path / "a.txt").read_text(encoding="utf-8").split())
    b = set((tmp_path / "b.txt").read_text(encoding="utf-8").split())
    assert a and b and not a & b
    assert all(f.startswith("tests/") and "contract" not in f for f in a | b)
