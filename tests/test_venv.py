"""A worktree with a Python project gets its own .venv, built by uv; an old
worktree's .venv link to main's venv is removed as a link, never followed."""
import os
import shutil

import pytest

WINDOWS = os.name == "nt"


def test_requirements_txt_gets_its_own_venv(sb):
    # An empty requirements.txt: uv venv + uv pip install, with nothing to download.
    base = sb.add_repo("py", files={"requirements.txt": "# nothing to install\n"})
    r = sb.grove("new-quick", "py", "Venv")
    wt = sb.dev / "py" / "quick-Venv"
    venv = wt / ".venv"
    assert (venv / "pyvenv.cfg").is_file(), r
    assert (venv / ("Scripts/python.exe" if WINDOWS else "bin/python")).exists()
    assert not os.path.islink(venv)
    assert ".venv ready" in r.out
    assert not (base / ".venv").exists()  # main got none
    sb.grove("remove-quick", "py", "Venv")
    assert not wt.exists()


def test_no_python_project_no_venv(sb, repo):
    sb.grove("new-quick", "demo", "Plain")
    assert not (sb.dev / "demo" / "quick-Plain" / ".venv").exists()


def make_link(kind: str, link, target) -> None:
    if kind == "junction":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as e:  # Windows without Developer Mode or admin
        pytest.skip(f"cannot create a directory symlink here: {e}")


@pytest.mark.parametrize("kind", ["symlink", pytest.param("junction", marks=pytest.mark.skipif(not WINDOWS, reason="junctions are Windows-only"))])
def test_old_venv_link_is_removed_without_touching_main_venv(sb, repo, kind):
    # A stand-in for main's venv, outside the worktree, with a canary in it.
    main_venv = sb.root / "main-venv"
    (main_venv / "lib").mkdir(parents=True)
    (main_venv / "pyvenv.cfg").write_text("version_info = 3.12.0\n", encoding="utf-8")
    (main_venv / "lib" / "canary.txt").write_text("still here\n", encoding="utf-8")

    sb.grove("new-quick", "demo", "Old")
    wt = sb.dev / "demo" / "quick-Old"
    make_link(kind, wt / ".venv", main_venv)
    assert (wt / ".venv" / "lib" / "canary.txt").is_file()

    r = sb.grove("remove-quick", "demo", "Old")
    assert "removed the old .venv link" in r.out
    assert not wt.exists()
    assert (main_venv / "lib" / "canary.txt").read_text(encoding="utf-8") == "still here\n"
    assert (main_venv / "pyvenv.cfg").is_file()


def test_old_venv_link_is_replaced_when_a_review_moves(sb, repo):
    # A review checkout from before had the link too: new-review again, after
    # the author pushed, drops the link and builds the checkout's own venv.
    main_venv = sb.root / "main-venv"
    main_venv.mkdir()
    (main_venv / "canary.txt").write_text("still here\n", encoding="utf-8")
    sb.commit(repo, {"requirements.txt": "\n"}, "python project")
    sb.git("push", "-q", "origin", "main", cwd=repo)
    author = sb.root / "author"
    sb.git("clone", "-q", str(sb.origin / "demo.git"), str(author), cwd=sb.root)
    head = sb.commit(author, {"one.txt": "1\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/3/head", cwd=author)
    sb.set_pr(3, headRefOid=head)
    sb.grove("new-review", "demo", "3")
    review = sb.dev / "demo" / "review-PR3"
    shutil.rmtree(review / ".venv")
    make_link("junction" if WINDOWS else "symlink", review / ".venv", main_venv)

    new = sb.commit(author, {"two.txt": "2\n"})
    sb.git("push", "-q", "origin", "HEAD:refs/pull/3/head", cwd=author)
    sb.set_pr(3, headRefOid=new)
    r = sb.grove("new-review", "demo", "3")
    assert "removed the old .venv link" in r.out, r
    assert (review / ".venv" / "pyvenv.cfg").is_file() and not os.path.islink(review / ".venv")
    assert [p.name for p in main_venv.iterdir()] == ["canary.txt"]
