"""grove deps finishes a worktree's setup; a failed one leaves no half-built
.venv. grove task / grove serve run a repo's tasks, found in config.json's
"tasks" folders and then team-pack's tasks/, or the repo's own way to run."""
import json
import os

WINDOWS = os.name == "nt"

# A task that says where it ran and what it was given.
REPORT = ("import json, os, sys\n"
          "print('TASK ' + json.dumps({k: os.environ.get(k) for k in ('GROVE_REPO', 'GROVE_CHECKOUT', 'GROVE_BASE', 'GROVE_TASK')}"
          " | {'cwd': os.getcwd(), 'args': sys.argv[1:], 'from': %r}))\n")


def config(sb, **data) -> None:
    (sb.tool / "config.json").write_text(json.dumps(data), encoding="utf-8")


def task(folder, repo: str, name: str, label: str) -> None:
    (folder / repo).mkdir(parents=True, exist_ok=True)
    (folder / repo / f"{name}.py").write_text(REPORT % label, encoding="utf-8")


def reported(out: str) -> dict:
    return json.loads(next(line for line in out.splitlines() if line.startswith("TASK "))[5:])


# --- deps ---------------------------------------------------------------------

def test_a_failed_install_leaves_no_venv_and_deps_finishes_it(sb):
    # Offline (the sandbox's UV_OFFLINE), a package uv has never cached cannot
    # be installed: uv venv works, uv pip install fails.
    sb.add_repo("py", files={"requirements.txt": "grove-test-no-such-package==1.0\n"})
    r = sb.grove("new-quick", "py", "Broken")
    wt = sb.dev / "py" / "quick-Broken"
    assert wt.is_dir()
    assert not (wt / ".venv").exists(), r  # not an empty venv that looks finished
    assert "half-built .venv is removed" in r.err
    assert "setup is incomplete" in r.err and "grove deps" in r.err
    assert "4/4 ready" not in r.out

    r = sb.grove("deps", ok=False, cwd=wt)
    assert "still incomplete" in r.err

    sb.commit(wt, {"requirements.txt": "# nothing to install\n"}, "fix requirements")
    r = sb.grove("deps", cwd=wt)
    assert (wt / ".venv" / "pyvenv.cfg").is_file(), r
    assert "dependencies are in place" in r.out


def test_deps_by_name_restores_a_copy(sb):
    repo = sb.add_repo("demo", files={".gitignore": ".venv\n.env\n"})
    (repo / ".env").write_text("A=1\n", encoding="utf-8")
    sb.grove("new-quick", "demo", "Env")
    wt = sb.dev / "demo" / "quick-Env"
    (wt / ".env").unlink()
    sb.grove("deps", "demo", "quick-Env")
    assert (wt / ".env").read_text(encoding="utf-8") == "A=1\n"


# --- tasks --------------------------------------------------------------------

def test_a_task_runs_in_the_checkout_with_its_paths_and_args(sb, repo):
    task(sb.tool / "tasks", "demo", "hello", "shared")
    sb.grove("new-quick", "demo", "Tasks")
    wt = sb.dev / "demo" / "quick-Tasks"
    r = sb.grove("task", "hello", "one", "--two", cwd=wt)
    got = reported(r.out)
    assert got["from"] == "shared"
    assert got["args"] == ["one", "--two"]
    assert os.path.realpath(got["cwd"]) == os.path.realpath(wt)
    assert got["GROVE_REPO"] == "demo" and got["GROVE_TASK"] == "hello"
    assert os.path.realpath(got["GROVE_CHECKOUT"]) == os.path.realpath(wt)
    assert os.path.realpath(got["GROVE_BASE"]) == os.path.realpath(repo)


def test_config_tasks_win_over_shared_ones_and_list_shows_where(sb, repo):
    mine = sb.root / "mine"
    task(sb.tool / "tasks", "demo", "serve", "shared")
    task(sb.tool / "tasks", "demo", "seed", "shared")
    task(mine, "demo", "serve", "mine")
    task(mine, "other", "serve", "other repo")
    (mine / "demo" / "_helper.py").write_text("raise SystemExit('a helper is never run')\n", encoding="utf-8")
    config(sb, tasks=[str(mine)])

    r = sb.grove("task", cwd=repo)  # main runs tasks too
    assert "seed" in r.out and "serve" in r.out and "_helper" not in r.out
    serve_line = next(line for line in r.out.splitlines() if line.strip().startswith("serve"))
    assert str(mine) in serve_line and "config.json" in serve_line
    assert reported(sb.grove("serve", cwd=repo).out)["from"] == "mine"
    assert reported(sb.grove("task", "seed", cwd=repo).out)["from"] == "shared"


def test_serve_falls_back_to_the_repos_own_way_to_run(sb):
    base = sb.add_repo("web", files={"package.json": json.dumps({"scripts": {"dev": "vite", "start": "node ."}})})
    r = sb.grove("serve", "--port", "5173", cwd=base)
    assert "package.json's dev script" in r.out
    assert sb.calls("npm") == ["run dev --port 5173"]


def test_no_task_says_where_tasks_go(sb, repo):
    r = sb.grove("task", cwd=repo)
    assert "No tasks for demo" in r.out
    r = sb.grove("serve", ok=False, cwd=repo)
    assert "no task 'serve'" in r.err and "package.json" in r.err


def test_a_failing_task_passes_its_exit_code(sb, repo):
    (sb.tool / "tasks" / "demo").mkdir(parents=True)
    (sb.tool / "tasks" / "demo" / "fail.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    assert sb.grove("task", "fail", ok=None, cwd=repo).code == 3


def test_task_outside_a_checkout_is_refused(sb, repo):
    r = sb.grove("task", ok=False, cwd=sb.root)
    assert "Not inside a checkout" in r.err


def test_a_bad_tasks_setting_is_refused(sb, repo):
    config(sb, tasks="not-a-list")
    assert '"tasks" is a list of folders' in sb.grove("task", ok=False, cwd=repo).err
