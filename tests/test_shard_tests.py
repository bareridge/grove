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


def test_durations_are_read_per_system_and_a_missing_or_broken_file_means_none(tmp_path):
    f = tmp_path / "d.json"
    f.write_text('{"windows": {"tests/test_a.py": 30.5}, "linux": {"tests/test_a.py": 4}}', encoding="utf-8")
    assert sh.load_durations(f, "windows") == {"tests/test_a.py": 30.5}
    assert sh.load_durations(f, "linux") == {"tests/test_a.py": 4.0}
    assert sh.load_durations(f, "macos") == {}  # a system with no record: weigh by count
    assert sh.load_durations(tmp_path / "none.json", "linux") == {}
    f.write_text("{not json", encoding="utf-8")
    assert sh.load_durations(f, "linux") == {}


@pytest.mark.parametrize("name, system", [("ubuntu-latest", "linux"), ("windows-latest", "windows"), ("macos-latest", "macos"),
                                          ("Darwin", "macos"), ("Linux", "linux")])
def test_runner_names_map_to_systems(name, system):
    assert sh.system_name(name) == system


def test_junit_seconds_add_up_per_test_file(tmp_path):
    (tmp_path / "tests").mkdir()
    for n in ("test_a", "test_b"):
        (tmp_path / "tests" / f"{n}.py").write_text("", encoding="utf-8")
    x = tmp_path / "junit.xml"
    x.write_text('<testsuites><testsuite>'
                 '<testcase classname="tests.test_a" name="t1" time="1.25"/>'
                 '<testcase classname="tests.test_a.TestK" name="t2" time="2.0"/>'  # a class in the file
                 '<testcase classname="tests.test_b" name="t1[x]" time="0.5"/>'
                 '<testcase classname="tests.test_gone" name="t" time="9"/>'  # no such file: ignored
                 '</testsuite></testsuites>', encoding="utf-8")
    assert sh.junit_seconds([x], tmp_path) == {"tests/test_a.py": 3.2, "tests/test_b.py": 0.5}


def test_a_new_file_is_weighed_by_its_count_against_the_recorded_ones():
    d = {f"tests/test_{c}.py": float(n) for c, n in (("a", 90), ("b", 50), ("c", 40), ("d", 20), ("e", 20))}  # 10 s a test on the average
    out = sh.split(IDS + [f"tests/test_new.py::test_{i}" for i in range(30)], 2, d)  # f: no record; new: 30 tests, no record
    assert any("tests/test_new.py" in s for s in out) and any("tests/test_f.py" in s for s in out)
    # the median recorded file takes 10 s a test, so the new file's 30 tests weigh 300 s: it stands nearly alone
    new_shard = next(s for s in out if "tests/test_new.py" in s)
    assert "tests/test_a.py" not in new_shard
    assert out == sh.split(IDS + [f"tests/test_new.py::test_{i}" for i in range(30)], 2, d)  # stable


def test_a_recorded_zero_is_a_record_not_a_missing_one():
    # test_a is skipped whole on this system (0.0 s recorded): it must weigh nothing, not its count times the median
    d = {"tests/test_a.py": 0.0, "tests/test_b.py": 10.0, "tests/test_c.py": 8.0, "tests/test_d.py": 4.0, "tests/test_e.py": 4.0, "tests/test_f.py": 2.0}
    out = sh.split(IDS, 2, d)
    loads = [sum(d[f] for f in s) for s in out]
    assert abs(loads[0] - loads[1]) <= 2  # 28 s dealt out as 14 and 14; test_a's 9 tests do not count
    assert any("tests/test_a.py" in s for s in out)  # and it is still placed


@pytest.mark.parametrize("text", ["[]", "3", "null", '{"linux": []}', '{"linux": 5}', '{"linux": {"tests/test_a.py": "slow", "tests/test_b.py": true, "tests/test_c.py": 2}}'])
def test_durations_of_the_wrong_shape_fall_back_instead_of_failing(tmp_path, text):
    f = tmp_path / "d.json"
    f.write_text(text, encoding="utf-8")
    got = sh.load_durations(f, "linux")
    assert got in ({}, {"tests/test_c.py": 2.0})


def junit(*cases: tuple[str, float]) -> str:
    return "<testsuites><testsuite>" + "".join(f'<testcase classname="{c}" name="t" time="{t}"/>' for c, t in cases) + "</testsuite></testsuites>"


def refresh_world(tmp_path, monkeypatch, reports: dict[str, str], old: dict | None = None):
    """A scratch repo (tests/test_a.py, test_b.py) and a gh that 'downloads' the given artifacts: name -> junit text."""
    import json
    (tmp_path / "tests").mkdir()
    (tmp_path / ".github").mkdir()
    for n in ("a", "b"):
        (tmp_path / "tests" / f"test_{n}.py").write_text("", encoding="utf-8")
    dur = tmp_path / ".github" / "test-durations.json"
    if old is not None:
        dur.write_text(json.dumps(old), encoding="utf-8")

    def fake_run(cmd, **kw):
        out = Path(cmd[cmd.index("-D") + 1])
        for name, text in reports.items():
            (out / name).mkdir()
            (out / name / "junit.xml").write_text(text, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(sh.subprocess, "run", fake_run)
    return dur


def test_refresh_rewrites_the_systems_it_covers_and_keeps_the_others(tmp_path, monkeypatch):
    import json
    old = {"macos": {"tests/test_a.py": 99.0}, "linux": {"tests/test_a.py": 1.0, "tests/test_gone.py": 5.0}}
    dur = refresh_world(tmp_path, monkeypatch, {
        "junit-ubuntu-latest-1": junit(("tests.test_a", 1.5), ("tests.test_a.TestK", 0.5)),
        "junit-ubuntu-latest-2": junit(("tests.test_b", 3.0)),
    }, old)
    assert sh.refresh("1", None, dur) == 0
    data = json.loads(dur.read_text(encoding="utf-8"))
    assert data["linux"] == {"tests/test_a.py": 2.0, "tests/test_b.py": 3.0}  # summed per file, the vanished file dropped
    assert data["macos"] == {"tests/test_a.py": 99.0}  # not in this run: the old numbers stay


def test_refresh_keeps_a_skipped_file_as_zero(tmp_path, monkeypatch):
    import json
    dur = refresh_world(tmp_path, monkeypatch, {"junit-windows-latest-1": junit(("tests.test_a", 0.0), ("tests.test_b", 2.0))})
    assert sh.refresh("1", None, dur) == 0
    assert json.loads(dur.read_text(encoding="utf-8"))["windows"] == {"tests/test_a.py": 0.0, "tests/test_b.py": 2.0}


@pytest.mark.parametrize("reports", [
    {"junit-windows-latest-1": junit(("tests.test_a", 1.0)), "junit-windows-latest-3": junit(("tests.test_b", 1.0))},  # shard 2 missing
    {"junit-windows-latest-1": junit(("tests.test_a", 1.0))},  # the shard that ran test_b never reported
    {},  # no reports at all
])
def test_refresh_refuses_an_incomplete_set_and_leaves_the_file_alone(tmp_path, monkeypatch, reports):
    import json
    old = {"windows": {"tests/test_a.py": 7.0, "tests/test_b.py": 8.0}}
    dur = refresh_world(tmp_path, monkeypatch, reports, old)
    with pytest.raises(SystemExit):
        sh.refresh("1", None, dur)
    assert json.loads(dur.read_text(encoding="utf-8")) == old
