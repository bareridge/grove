"""CI's userspace gate (.github/scripts/userspace_gate.py), run on a scratch
repo laid out like this one: adding to the contract passes; changing it
passes only as its own commit, saying so, called out in the PR."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from userspace import CHECKOUT, cs  # noqa: F401

GATE = CHECKOUT / ".github" / "scripts" / "userspace_gate.py"


class Repo:
    def __init__(self, root: Path, env: dict):
        self.root, self.env = root, env
        (root / ".github" / "scripts").mkdir(parents=True)
        (root / "tests" / "contract" / "pinned").mkdir(parents=True)
        shutil.copy2(GATE, root / ".github" / "scripts" / GATE.name)
        shutil.copy2(CHECKOUT / "tests" / "contract" / "shapes.py", root / "tests" / "contract" / "shapes.py")
        self.git("init", "-q")
        self.commit("start", {"tests/contract/pinned/board.json": json.dumps({"object": {"a": "string", "b": "number"}}),
                              "tests/contract/pinned/commands.txt": "tickets\nboard --json\n",
                              "tests/contract/test_x.py": "def test_x():\n    assert 1\n", "grove.py": "x = 1\n"})
        self.git("branch", "base")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True, capture_output=True, text=True).stdout

    def commit(self, msg: str, files: dict[str, str | None]) -> None:
        for name, text in files.items():
            if text is None:
                (self.root / name).unlink()
            else:
                (self.root / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def gate(self, body: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(self.root / ".github" / "scripts" / GATE.name), "base"], cwd=self.root,
                              env={**self.env, "PR_BODY": body}, capture_output=True, text=True)


def repo(cs) -> Repo:
    return Repo(cs.root / "gate", {k: v for k, v in cs.env.items() if k != "PYTHONPATH"} | {"PYTHONIOENCODING": "utf-8"})


def test_adding_passes(cs):
    r = repo(cs)
    r.commit("more", {"tests/contract/pinned/board.json": json.dumps({"object": {"a": "string", "b": "number", "c": "array"}}),
                      "tests/contract/pinned/commands.txt": "tickets\nboard --json\nqueue --json\n",
                      "tests/contract/test_x.py": "def test_x():\n    assert 1\n\n\ndef test_y():\n    assert 2\n",
                      "grove.py": "x = 2\n"})
    g = r.gate()
    assert g.returncode == 0 and "No userspace change" in g.stdout, g.stdout + g.stderr


def test_a_change_must_be_its_own_commit_say_so_and_be_called_out(cs):
    r = repo(cs)
    r.commit("drop b", {"tests/contract/pinned/board.json": json.dumps({"object": {"a": "string"}}), "grove.py": "x = 3\n"})
    g = r.gate()
    assert g.returncode == 1, g.stdout
    assert "board.json: $.b: gone" in g.stdout
    assert "a commit of its own" in g.stdout and 'must say "userspace change"' in g.stdout and "by its subject line" in g.stdout


def test_saying_the_words_is_not_calling_it_out(cs):
    """A description that says "no userspace change" (or names another) does not call this one out."""
    r = repo(cs)
    r.commit("userspace change: b is gone", {"tests/contract/pinned/board.json": json.dumps({"object": {"a": "string"}})})
    g = r.gate("No userspace change in this PR.")
    assert g.returncode == 1 and "by its subject line" in g.stdout, g.stdout


def test_a_change_done_right_passes(cs):
    r = repo(cs)
    r.commit("grove: x", {"grove.py": "x = 4\n"})
    r.commit("userspace change: board's b is gone, nothing reads it (the bridge dropped it in 2.0)",
             {"tests/contract/pinned/board.json": json.dumps({"object": {"a": ["null", "string"]}}),
              "tests/contract/pinned/commands.txt": "tickets\n", "tests/contract/test_x.py": None})
    g = r.gate("Userspace change, for you to approve: userspace change: board's b is gone, nothing reads it (the bridge "
               "dropped it in 2.0)")
    assert g.returncode == 0, g.stdout
    for why in ("$.b: gone", "$.a: null, pinned as string", "no longer pins 'board --json'", "test_x.py: deleted"):
        assert why in g.stdout, (why, g.stdout)
    assert os.path.exists(r.root / "grove.py")


def test_the_readme_is_free_to_change(cs):
    r = repo(cs)
    r.commit("readme", {"tests/contract/README.md": "# The contract\n"})
    r.commit("readme reworded", {"tests/contract/README.md": "# The userspace contract\n", "grove.py": "x = 5\n"})
    g = r.gate()
    assert g.returncode == 0 and "No userspace change" in g.stdout, g.stdout
