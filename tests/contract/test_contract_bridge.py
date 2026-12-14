"""The bridge lives in this repo (bridge/, package.json, bun.lock, python/, test/,
protocol/), and a grove user with no bridge sees no change at all: the same
install, the same startup, the same output from every command. These pin the
ways it could leak into grove: what `uv tool install` ships, what grove.py
imports, and what grove runs on a machine that has none of Bun or the bridge."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from userspace import Contract, cs  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def test_the_install_ships_the_same_modules():
    """uv tool install builds from pyproject.toml: its modules are named, so the
    bridge's python/ (grove_bridge_client) and the Bun files are not picked up."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    mods = re.search(r"(?m)^py-modules = \[(.*?)\]", text).group(1)
    assert set(re.findall(r'"([^"]+)"', mods)) >= {"grove", "grove_tui", "grove_peers", "grove_secret", "grove_schedule"}
    assert "grove_bridge_client" not in text and "packages" not in text.split("[tool.setuptools]", 1)[1].split("[tool.pytest", 1)[0].replace("py-modules", "")
    assert "bridge" not in re.search(r"(?m)^dependencies = \[(.*?)\]", text).group(1)


def test_nothing_of_grove_imports_the_bridge():
    for py in ROOT.glob("*.py"):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert not [n for n in names if n.split(".")[0] in ("grove_bridge_client", "bridge")], (py.name, names)


def test_a_worktree_of_this_repo_runs_no_npm(cs):
    """With package.json at the root for the bridge, a grove worktree must not
    start running npm install (the user's own checkout of this repo)."""
    cs.add_repo("engine", files={"package.json": '{"name": "grove-bridge"}\n', "grove.py": "#\n", "bridge/main.ts": "//\n"})
    cs.grove("new-quick", "engine", "Plain")
    assert cs.calls("npm") == []
