"""grove triage: a snapshot of grove's state and logs and a playbook brief for
the agent that diagnoses it. It reads only (the snapshot and the brief are its
own files under ~/.grove), finds what is wrong in the repo lists, masks
secrets, runs even when the pack is broken, and leaves every other command as
it was."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from test_board import grove_mod  # noqa: F401 (fixture)

# A fake GitHub token, built at runtime so secret scanners never see a token-shaped literal.
FAKE_GH_TOKEN = "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123"


def write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def triage(sb, *args: str) -> dict:
    r = sb.grove("triage", "--no-agent", "--json", *args)
    return json.loads(r.out)


def test_a_broken_repo_policy_is_found_and_explained(sb, repo):
    """The issue's "done when": a deliberately broken policy, found and explained,
    with a brief that has the agent draft an issue."""
    write(sb.tool / "repos.local.json", {"repos": [
        {"name": "broken", "url": "https://example.invalid/broken.git", "tracker": "jira:DEMO",
         "defaultChange": "tiket", "directPush": "false", "defualtChange": "quick"},
    ]})
    # grove itself reads it as before, quietly: no tracker, so quick changes, and directPush on.
    row = next(l.split() for l in sb.grove("policy").out.splitlines() if l.startswith("broken "))
    assert row[1:6] == ["repos.local.json", "work", "none", "quick", "true"]

    doc = triage(sb, "new-ticket", "refuses", "broken")
    assert doc["version"] == 1 and doc["ok"] and doc["opened"] is False
    problems = "\n".join(doc["problems"])
    assert 'broken: "tracker" is the string "jira:DEMO"' in problems
    assert "grove reads this as no tracker" in problems and "new-ticket refuses it" in problems
    assert "--set tracker=jira:DEMO" in problems
    assert '"defaultChange" is ticket or quick, not "tiket"' in problems
    assert '"directPush" is true or false, not "false": grove reads it as true' in problems
    assert '"defualtChange" is not a key grove reads, so it is ignored (did you mean "defaultChange"?)' in problems

    snapshot = Path(doc["snapshot"]).read_text(encoding="utf-8")
    assert "new-ticket refuses broken" in snapshot
    for section in ("## grove itself", "## Repo lists checked", "## grove info", "## grove policy", "## grove tickets",
                    "## herdr", "## grove's logs", "## The bridge's log", "## Known open issues", "## Config files"):
        assert section in snapshot
    assert '"tracker" is the string "jira:DEMO"' in snapshot
    brief = Path(doc["brief"]).read_text(encoding="utf-8")
    assert doc["snapshot"] in brief and "issue-draft.md" in brief and "Ask the user before" in brief
    assert Path(doc["folder"]).parent == sb.home / ".grove" / "triage"
    assert doc["prompt"] == f"Read your brief at {doc['brief']} and follow it."


def test_good_repo_lists_have_no_problems(sb, repo):
    doc = triage(sb)
    assert doc["problems"] == []
    assert "No problems found in the repo lists." in Path(doc["snapshot"]).read_text(encoding="utf-8")


def test_it_runs_when_the_pack_is_broken_and_other_commands_still_refuse(sb, repo):
    (sb.tool / "pack.json").write_text("{ not json", encoding="utf-8")
    refused = sb.grove("policy", ok=False)
    assert "could not be read" in refused.text
    doc = triage(sb)
    snapshot = Path(doc["snapshot"]).read_text(encoding="utf-8")
    assert "pack errors (every command but triage refuses while there is one): " in snapshot
    assert "pack.json could not be read" in snapshot


def test_secrets_are_masked(sb, repo):
    sb.env["MY_SERVICE_TOKEN"] = "s3cr3t-value-123"
    logs = sb.home / ".grove" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "demo-quick-X.log").write_text(
        "reaping demo quick-X\nused s3cr3t-value-123 here\ngh says "+FAKE_GH_TOKEN+"\n"
        "Authorization: Bearer abcdef0123456789\nJIRA_API_TOKEN=xyzxyzxyz123\n", encoding="utf-8")
    doc = triage(sb, "it", "says", "s3cr3t-value-123")
    text = Path(doc["snapshot"]).read_text(encoding="utf-8") + Path(doc["brief"]).read_text(encoding="utf-8")
    assert "reaping demo quick-X" in text
    for secret in ("s3cr3t-value-123", FAKE_GH_TOKEN, "abcdef0123456789", "xyzxyzxyz123"):
        assert secret not in text
    assert "<redacted>" in text


def test_outside_herdr_it_prints_how_to_start_the_agent(sb, repo):
    r = sb.grove("triage", "something", "broke")
    assert "outside herdr, start it yourself" in r.out
    # POSIX: cd '<folder>' && claude '<prompt>'; Windows: a line each, double-quoted (triage_start_lines).
    assert ('claude "Read your brief at' if sys.platform == "win32" else "&& claude 'Read your brief at") in r.out
    assert len(list((sb.home / ".grove" / "triage").iterdir())) == 1


def test_no_agent_starts_nothing(sb, repo):
    r = sb.grove("triage", "--no-agent")
    assert "no agent (--no-agent)" in r.text and 'claude "' not in r.out


# --- Windows, forced on Linux: CI runs Linux only -----------------------------------------

def test_on_windows_the_start_command_works_in_cmd_and_windows_powershell(grove_mod, tmp_path):
    folder = tmp_path / "Jane Doe" / ".grove" / "triage" / "20261214-090000"
    lines = grove_mod.triage_start_lines(folder, "Read your brief at C:\\Users\\Jane Doe\\x.md and follow it.", windows=True)
    assert lines == [f'cd "{folder}"', 'claude "Read your brief at C:\\Users\\Jane Doe\\x.md and follow it."']
    assert not any("&&" in l or ";" in l for l in lines)  # Windows PowerShell 5.1 has no &&, cmd no ;
    posix = grove_mod.triage_start_lines(folder, "Read your brief at /h/x.md and follow it.", windows=False)
    assert posix == [f"cd '{folder}' && claude 'Read your brief at /h/x.md and follow it.'"]


def test_on_windows_the_bridge_log_is_read_from_the_bridge_tasks_file_and_journalctl_never_runs(grove_mod, monkeypatch):
    ran = []
    monkeypatch.setattr(grove_mod, "triage_run", lambda args, **kw: ran.append(args) or "exit 0\nfrom journal")
    monkeypatch.setattr(grove_mod.shutil, "which", lambda name, *a, **kw: "/usr/bin/" + name)
    assert "No bridge log found" in grove_mod.bridge_log("win32") and ran == []
    log = grove_mod.STATE_DIR / "grove-bridge.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(b"".join(f"line {i}\r\n".encode() for i in range(100)))  # the Windows task writes CRLF
    out = grove_mod.bridge_log("win32")
    assert out.startswith(f"{log} (last 40 lines)") and "line 99" in out and "line 59" not in out and "\r" not in out
    assert ran == []
    log.unlink()
    assert grove_mod.bridge_log("linux").startswith("journalctl --user -u grove-bridge") and ran[0][0] == "journalctl"


def test_grove_runs_in_the_snapshot_speak_utf8_whatever_the_console_code_page(grove_mod, monkeypatch):
    seen = {}

    def run(args, **kw):
        seen.update(args=args, env=kw.get("env"))
        return subprocess.CompletedProcess(args, 0, stdout="▾ demo · ok".encode("utf-8"))
    monkeypatch.setattr(grove_mod.subprocess, "run", run)
    assert grove_mod.triage_grove("policy") == "exit 0\n▾ demo · ok"
    assert seen["env"]["PYTHONIOENCODING"] == "utf-8" and seen["env"]["PYTHONUTF8"] == "1"
    assert seen["args"][1:] == [str(grove_mod.HERE / "grove.py"), "policy"]
