"""setup with a managed file assembled from parts: dev/CLAUDE.md pulls in
dev/conventions.md (the pack's repos, Jira and Confluence conventions) at
its include line. install writes the assembled text, status compares it, and
capture puts a live edit back into the file it belongs to, or says it cannot.

The real files prove the split changed nothing installed; small made-up parts
pin where capture places an edit.
"""
import pytest

from test_info import assembled_claude_md, parse_table, with_setup_files

MARKER = "<!-- grove: include dev/conventions.md -->"


def state(sb, src: str = "dev/CLAUDE.md") -> str:
    return parse_table(sb.grove("setup", "status").out, "STATE", "REPO", "MACHINE")[src]["STATE"]


def repo_text(sb, rel: str) -> str:
    return (sb.tool / rel).read_bytes().decode("utf-8").replace("\r", "")


# --- the real files ---------------------------------------------------------

def test_the_split_installs_the_same_claude_md(sb):
    """dev/CLAUDE.md holds the include line where the Jira and Confluence
    sections were (and, ahead of them, what it said of this team's repos); the
    installed file has them back in place, no marker, and a
    live file installed before the split is the same, so install leaves it."""
    with_setup_files(sb)
    template, part = repo_text(sb, "dev/CLAUDE.md"), repo_text(sb, "dev/conventions.md")
    assert template.count(MARKER + "\n") == 1 and "## Jira conventions" not in template
    assert part.startswith("## This team's repos\n") and "\n\n## Jira conventions\n" in part and "### Writing a description or comment" in part
    assert "## Confluence conventions" in part and "## GitHub Issues" not in part

    whole = assembled_claude_md(sb).decode("utf-8")
    assert "<!--" not in whole
    heads = [ln for ln in whole.splitlines() if ln.startswith("## ")]
    assert heads == ["## The layout", "## The launcher tab", "## Rules", "## Two environments", "## This team's repos", "## Jira conventions",
                     "## Confluence conventions", "## GitHub Issues conventions"]
    assert "\n\n## This team's repos\n" in whole and "\n\n## Jira conventions\n" in whole and "\n\n## GitHub Issues conventions\n" in whole

    (sb.dev / "CLAUDE.md").write_bytes(whole.encode("utf-8"))  # as the one-file dev/CLAUDE.md installed it
    assert state(sb) == "same"
    assert f"unchanged  {sb.dev / 'CLAUDE.md'}" in sb.grove("setup", "install").out
    assert "dev/conventions.md in place of its include line" in sb.grove("setup", "status").out


def test_capture_puts_a_live_jira_edit_into_the_conventions_file(sb):
    with_setup_files(sb)
    sb.grove("setup", "install")
    template = repo_text(sb, "dev/CLAUDE.md")
    live = sb.dev / "CLAUDE.md"
    text = live.read_text(encoding="utf-8")
    site = next(ln for ln in text.splitlines() if ln.startswith("- Site `"))
    live.write_bytes(text.replace(site + "\n", site + "\n- A live Jira rule.\n").encode("utf-8"))
    assert state(sb) == "edited"

    out = sb.grove("setup", "capture").out
    assert "updated    dev/conventions.md  (part of dev/CLAUDE.md)" in out
    assert repo_text(sb, "dev/CLAUDE.md") == template
    assert site + "\n- A live Jira rule.\n" in repo_text(sb, "dev/conventions.md")
    assert state(sb) == "same"


# --- made-up parts: where an edit goes --------------------------------------

TEMPLATE = ("# Top\n\nIntro.\n\n## Before\n- b1\n- b2\n\n" + MARKER + "\n\n## After\n- a1\n")
PART = "## Part one\n- p1\n- p2\n\n## Part two\n- q1\n"
WHOLE = TEMPLATE.replace(MARKER + "\n", PART)


def small_setup(sb) -> None:
    with_setup_files(sb)
    (sb.tool / "dev" / "CLAUDE.md").write_bytes(TEMPLATE.encode("utf-8"))
    (sb.tool / "dev" / "conventions.md").write_bytes(PART.encode("utf-8"))
    sb.grove("setup", "install")
    assert (sb.dev / "CLAUDE.md").read_bytes().decode("utf-8") == WHOLE


# (live edit: old, new), and the part it must land in (None: refused)
PLACED = {
    "a line inside the part": (("- p2\n", "- p2 edited\n"), "part"),
    "the part's first heading": (("## Part one\n", "## Part 1\n"), "part"),
    "a bullet after the part's last line": (("- q1\n", "- q1\n- q2\n"), "part"),
    "the part's last line deleted": (("- q1\n\n## After", "\n## After"), "part"),
    "a line in the template": (("- a1\n", "- a1 edited\n"), "template"),
    "a bullet after the template's last line before the part": (("- b2\n", "- b2\n- b3\n"), "template"),
    "an extra blank line before the part": (("- b2\n\n", "- b2\n\n\n"), "template"),
    "a new section between the template and the part": (("- b2\n\n", "- b2\n\n## New\n- n1\n\n"), None),
    "a new section between the part and the template": (("- q1\n\n", "- q1\n\n## New\n- n1\n\n"), None),
    "a bullet joining the two sides": (("- q1\n\n## After", "- q1\n- x\n## After"), None),
}


@pytest.mark.parametrize("case", sorted(PLACED))
def test_capture_places_an_edit_or_refuses(sb, case):
    (old, new), where = PLACED[case]
    small_setup(sb)
    assert WHOLE.count(old) == 1
    live = WHOLE.replace(old, new)
    (sb.dev / "CLAUDE.md").write_bytes(live.encode("utf-8"))
    r = sb.grove("setup", "capture")
    template, part = repo_text(sb, "dev/CLAUDE.md"), repo_text(sb, "dev/conventions.md")
    if where is None:
        assert (template, part) == (TEMPLATE, PART), "a refused capture writes nothing"
        assert "dev/CLAUDE.md: not captured, nothing written" in r.err
        assert "dev/CLAUDE.md and dev/conventions.md meet" in r.err
        assert state(sb) == "edited"
        return
    assert "not captured" not in r.err
    if where == "part":
        assert template == TEMPLATE and part == (PART.replace(old, new) if old in PART else PART.replace("- q1\n", ""))
    else:
        assert part == PART and template == TEMPLATE.replace(old, new)
    assert template.replace(MARKER + "\n", part) == live
    assert state(sb) == "same"


def test_capture_refuses_an_include_line_typed_into_the_live_file(sb):
    small_setup(sb)
    (sb.dev / "CLAUDE.md").write_bytes((WHOLE + "\n" + MARKER + "\n").encode("utf-8"))
    r = sb.grove("setup", "capture")
    assert "would not assemble back" in r.err
    assert (repo_text(sb, "dev/CLAUDE.md"), repo_text(sb, "dev/conventions.md")) == (TEMPLATE, PART)


def test_status_knows_versions_from_commits_that_changed_only_the_part(sb):
    """A live file assembled at any commit is outdated, not edited, though the
    commit changed only the part; and so is one from before the split."""
    with_setup_files(sb)
    sb.git("init", "-q", str(sb.tool), cwd=sb.root)
    sb.commit(sb.tool, {"dev/CLAUDE.md": WHOLE}, "one file")
    sb.commit(sb.tool, {"dev/CLAUDE.md": TEMPLATE, "dev/conventions.md": PART}, "split")
    v2 = PART.replace("- q1\n", "- q1\n- q2\n")
    sb.commit(sb.tool, {"dev/conventions.md": v2}, "the part only")
    sb.commit(sb.tool, {"dev/conventions.md": v2.replace("- p1", "- p1 now")}, "the part again")
    live = sb.dev / "CLAUDE.md"
    for older in (WHOLE, TEMPLATE.replace(MARKER + "\n", v2)):
        live.write_bytes(older.encode("utf-8"))
        assert state(sb) == "outdated"
    live.write_bytes(WHOLE.replace("- a1", "- a1 mine").encode("utf-8"))
    assert state(sb) == "edited"
    sb.grove("setup", "install")
    assert live.read_bytes().decode("utf-8") == TEMPLATE.replace(MARKER + "\n", v2.replace("- p1", "- p1 now"))
    assert state(sb) == "same"


def test_a_missing_part_is_named(sb):
    small_setup(sb)
    (sb.tool / "dev" / "conventions.md").unlink()
    r = sb.grove("setup", "status", ok=False)
    assert "dev/CLAUDE.md includes dev/conventions.md, which is not in" in r.out + r.err
