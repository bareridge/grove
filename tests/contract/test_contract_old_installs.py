"""An install an older grove set up keeps working: its config.json,
repos.json / repos.local.json, git config and state files, as that grove
wrote them, load and behave the same. Each fixture here is a file in an
older version's format (from this repo's history), not today's.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

from userspace import CHECKOUT, cells, cs, table  # noqa: F401


def test_config_json_with_old_full_entries(cs):
    """Before repos.local.json, a developer's own repos were full entries in
    config.json's "repos", beside plain names: still read, with a warning."""
    cs.add_repo("demo")
    legacy = cs.add_repo("legacy")
    entry = cs.repos.pop()  # not in repos.json: only in config.json, as an older install had it
    cs.save_repos()
    (cs.tool / "config.json").write_text(json.dumps({"repos": ["demo", {**entry, "directPush": True}]}, indent=2),
                                         encoding="utf-8")
    r = cs.grove("policy")
    rows = {x["REPO"]: x for x in table(r.out)}
    assert cells(rows["legacy"], {"FROM": "", "DIRECTPUSH": ""}) == {"FROM": "config.json", "DIRECTPUSH": "true"}, r.out
    assert "grove policy --init-local moves them" in r.err
    cs.grove("new-quick", "legacy", "Old")
    assert (legacy.parent / "quick-Old").is_dir()
    cs.grove("publish", "legacy", "quick-Old")  # directPush from the old entry
    cs.grove("remove", "legacy", "quick-Old")


def test_init_local_moves_old_entries(cs):
    cs.add_repo("legacy")
    entry = cs.repos.pop()
    cs.save_repos()
    (cs.tool / "config.json").write_text(json.dumps({"repos": [entry]}), encoding="utf-8")
    cs.grove("policy", "--init-local")
    local = json.loads((cs.tool / "repos.local.json").read_text(encoding="utf-8"))
    assert [r["name"] for r in local["repos"]] == ["legacy"]
    r = cs.grove("policy", "legacy")
    assert table(r.out)[0]["FROM"] == "repos.local.json" and "--init-local" not in r.err


def test_old_repos_json_entries(cs):
    """Entries as older repos.json files had them: a retired key
    (workWorktree), a tracker with no "type" (Jira was the only kind), and
    "tracker": null for quick changes only."""
    cs.add_repo("old", tracker={"project": "PROJ"}, workWorktree=True)
    cs.add_repo("plain", tracker=None, defaultChange="quick", workWorktree=False)
    out = cs.grove("policy").out
    rows = {x["REPO"]: x for x in table(out)}
    assert cells(rows["old"], {"TRACKER": "", "DEFAULT": ""}) == {"TRACKER": "jira:PROJ", "DEFAULT": "ticket"}, out
    assert cells(rows["plain"], {"TRACKER": "", "DEFAULT": ""}) == {"TRACKER": "none", "DEFAULT": "quick"}, out
    cs.grove("new-ticket", "old", "PROJ-3", "Three", "--no-jira")
    cs.grove("new-ticket", "plain", "PROJ-3", "Three", "--no-jira", ok=False)
    cs.grove("new-quick", "plain", "Q")


def test_repos_json_with_no_entries_works_with_every_clone(cs):
    """No config.json: this machine works with every repo the lists have."""
    cs.add_repo("a")
    cs.add_repo("b")
    assert [x["REPO"] for x in table(cs.grove("policy").out)] == ["a", "b"]


def test_pack_named_by_the_pointer_file(cs):
    """~/.grove/pack, the pointer setup writes, names the pack's folder."""
    pack = cs.root / "elsewhere" / "pack"
    pack.mkdir(parents=True)
    shutil.copy2(cs.tool / "pack.json", pack / "pack.json")
    shutil.copy2(cs.tool / "repos.json", pack / "repos.json")
    (cs.home / ".grove").mkdir()
    (cs.home / ".grove" / "pack").write_text(str(pack) + "\n", encoding="utf-8")
    doc = json.loads(cs.grove("info", "--json").out)
    assert doc["pack_path"] == str(pack)


def test_state_files_from_older_versions(cs):
    """~/.grove's state as older versions left it, and unreadable: grove board
    still answers (each is rewritten or ignored, never a failure)."""
    cs.add_repo("demo")
    cs.grove("new-quick", "demo", "A")
    state = cs.home / ".grove"
    state.mkdir()
    (state / "review-requests.json").write_text(json.dumps({"asking": ["https://example.invalid/pull/1"]}), encoding="utf-8")
    (state / "my-prs.json").write_text(json.dumps({"prs": []}), encoding="utf-8")  # before "nudged"
    (state / "queue.json").write_text(json.dumps({"queue": []}), encoding="utf-8")
    cs.grove("board")
    cs.grove("board", "--json")
    cs.grove("tickets")
    for name in ("review-requests.json", "my-prs.json", "queue.json"):
        (state / name).write_text("{not json", encoding="utf-8")
    cs.grove("board")
    cs.grove("board", "--json")
    cs.grove("remove", "demo", "quick-A")
