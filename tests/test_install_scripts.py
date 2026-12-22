"""GH-171: install.sh / install.ps1, the one-command setup."""
from __future__ import annotations

import shutil
import subprocess

import pytest

from conftest import CHECKOUT

SH = CHECKOUT / "install.sh"
PS1 = CHECKOUT / "install.ps1"


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_install_sh_parses():
    assert subprocess.run(["bash", "-n", str(SH)]).returncode == 0


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_install_sh_dry_run_changes_nothing(tmp_path):
    r = subprocess.run(["bash", str(SH), "--dry-run", "--dev", str(tmp_path / "dev"), "acme/team-pack"],
                       capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    assert "team-pack/main" in r.stdout and "grove setup install" in r.stdout
    assert "grove-mobile" in r.stdout
    assert not (tmp_path / "dev").exists()


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_install_sh_rejects_a_bare_name(tmp_path):
    r = subprocess.run(["bash", str(SH), "--dry-run", "justaname"], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode != 0 and "owner/name" in r.stderr


@pytest.mark.skipif(not shutil.which("pwsh"), reason="needs pwsh")
def test_install_ps1_parses():
    cmd = f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{PS1}',[ref]$null,[ref]$e); exit $e.Count"
    assert subprocess.run(["pwsh", "-NoProfile", "-Command", cmd]).returncode == 0
