"""The execution map's recording half (.github/scripts/testmap/): what the recorder wrote, merged into the map the
selector reads, and a recording that never fails a run."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import CHECKOUT

TESTMAP = CHECKOUT / ".github" / "scripts" / "testmap"
sys.path.insert(0, str(TESTMAP))
spec = importlib.util.spec_from_file_location("testmap_merge", TESTMAP / "merge.py")
merge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(merge)


def git_repo(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir(parents=True)
    (tmp_path / "lib.py").write_text("def f():\n    return 1\n")
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x"], cwd=tmp_path, check=True)
    return tmp_path


def test_the_map_says_which_tests_ran_a_function(tmp_path):
    root = git_repo(tmp_path / "repo")
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "p1.tsv").write_text("tests/test_a.py::test_a[x\\ty]\tlib.py\tf\ntests/test_a.py::test_b\tlib.py\tf\n")
    (raw / "p2.tsv").write_text("tests/test_a.py::test_b\tlib.py\tg\n")
    m = merge.build(raw, root)
    assert m["tests"] == ["tests/test_a.py::test_a[x\ty]", "tests/test_a.py::test_b"]  # a tab in an id survives
    assert m["funcs"] == {"lib.py::f": [0, 1], "lib.py::g": [1]}
    assert set(m["modules"]) == {"lib.py"} and set(m["test_blobs"]) == {"tests/test_a.py"}


def test_what_a_template_build_ran_is_credited_to_every_test_that_used_it(tmp_path):
    root = git_repo(tmp_path / "repo")
    raw = tmp_path / "raw"
    raw.mkdir()
    # test_a built the world (recorded for it), test_b only copied it; test_c used neither
    (raw / "p1.tsv").write_text("template:world:board\tlib.py\tbuild\ntests/test_a.py::test_a\t@template\tworld:board\n"
                                "tests/test_a.py::test_b\t@template\tworld:board\ntests/test_a.py::test_c\tlib.py\tother\n")
    m = merge.build(raw, root)
    assert m["tests"] == ["tests/test_a.py::test_a", "tests/test_a.py::test_b", "tests/test_a.py::test_c"]
    assert m["funcs"]["lib.py::build"] == [0, 1] and m["funcs"]["lib.py::other"] == [2]


def test_nothing_recorded_is_no_map(tmp_path):
    root = git_repo(tmp_path / "repo")
    (tmp_path / "raw").mkdir()
    with pytest.raises(SystemExit):
        merge.build(tmp_path / "raw", root)


def test_a_python_without_sys_monitoring_warns_and_records_nothing(tmp_path, monkeypatch, capsys):
    import pytest_testmap as plugin
    import recorder
    monkeypatch.setattr(plugin, "ACTIVE", True)
    monkeypatch.setattr(recorder, "SUPPORTED", False)
    plugin.pytest_configure(None)  # no UsageError: recording never fails a run
    assert plugin.ACTIVE is False and "::warning::execution map: not recording" in capsys.readouterr().err
