"""grove update: update the engine checkout to the newest release on the pack's
channel (or its held tag), reinstall when dependencies/packaging changed, run
grove setup install from the new release, and print what changed.

    grove update                 move to the newest release on the pack's channel (or its held tag)
    grove update --to <tag>      check out a specific release tag (e.g. v1.2.0 to go back)
    grove update --check         check whether a newer release is out without changing anything
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CACHE_NAME = "engine-update.json"
PENDING_PREFIX = "engine-update-pending-"
DEFAULT_MAX_AGE = 3600
CHECK_TIMEOUT = 5
FETCH_TIMEOUT = 60
LOG_CAP = 30
RELEASE_NOTES_CAP = 5

PLAIN_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
DESCRIBE_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)-(\d+)-g[0-9a-f]+$")


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git_run(args: list[str], cwd: Path, timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=_git_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def normalize_tag(g, raw: str) -> str:
    """Normalize a tag like '1.2.0' or 'v1.2.0' to 'v1.2.0' and validate it."""
    tag = (raw or "").strip()
    if PLAIN_VERSION_RE.match(tag):
        tag = f"v{tag}"
    if not g.RELEASE_TAG_RE.match(tag):
        raise g.Fail(f"Not a release tag: {raw!r} (expected something like v1.2.1).")
    return tag


def parse_ls_remote(output: str) -> tuple[dict[str, str], str]:
    """Parse `git ls-remote --tags --heads origin` output into (tag->sha, edge_head_sha).
    A peeled annotated tag ref (`refs/tags/<tag>^{}`) overrides the tag object SHA."""
    tags: dict[str, str] = {}
    peeled: set[str] = set()
    edge_head = ""
    for line in output.splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, ref = parts[0].strip(), parts[1].strip()
        if not sha:
            continue
        if ref == "refs/heads/edge":
            edge_head = sha
        elif ref.startswith("refs/tags/"):
            name = ref[len("refs/tags/"):]
            if name.endswith("^{}"):
                tag = name[:-3]
                tags[tag] = sha
                peeled.add(tag)
            elif name not in peeled:
                tags[name] = sha
    return tags, edge_head


def latest_for_channel(g, remote_tags: dict[str, str], channel: str, edge_head: str = "") -> tuple[str, str] | None:
    """Pick the newest (tag, commit_sha) for the given channel ('stable' or 'edge')."""
    if channel == "stable":
        found = [
            ((int(m.group(1)), int(m.group(2)), int(m.group(3))), tag, sha)
            for tag, sha in remote_tags.items()
            if (m := g.STABLE_TAG_RE.match(tag))
        ]
        if not found:
            return None
        _, tag, sha = max(found)
        return tag, sha
    if channel == "edge":
        edge_tags = [
            (tuple(int(x) for x in m.groups()), tag, sha)
            for tag, sha in remote_tags.items()
            if (m := g.EDGE_TAG_RE.match(tag))
        ]
        if not edge_tags:
            return None
        if edge_head:
            at_head = [x for x in edge_tags if x[2] == edge_head]
            if at_head:
                _, tag, sha = max(at_head)
                return tag, sha
        _, tag, sha = max(edge_tags)
        return tag, sha
    return None


def is_newer(
    g,
    channel: str,
    current_tag: str | None,
    current_sha: str,
    latest_tag: str,
    latest_sha: str,
    engine_dir: Path | None = None,
) -> bool:
    """Return True if latest_tag/latest_sha is newer than the currently checked-out commit."""
    if not latest_tag:
        return False
    if latest_sha and current_sha and current_sha == latest_sha:
        return False
    if current_tag and current_tag == latest_tag:
        return False
    if engine_dir and latest_sha and current_sha and (engine_dir / ".git").exists():
        r = _git_run(["merge-base", "--is-ancestor", latest_sha, "HEAD"], cwd=engine_dir)
        if r.returncode == 0:
            return False
    if channel == "stable":
        lm = g.STABLE_TAG_RE.match(latest_tag)
        if not lm:
            return False
        latest_ver = tuple(int(x) for x in lm.groups())
        if not current_tag:
            return True
        if m := g.STABLE_TAG_RE.match(current_tag):
            return tuple(int(x) for x in m.groups()) < latest_ver
        if m := g.EDGE_TAG_RE.match(current_tag):
            return (int(m.group(1)), int(m.group(2)), int(m.group(3))) <= latest_ver
        if m := DESCRIBE_RE.match(current_tag):
            return (int(m.group(1)), int(m.group(2)), int(m.group(3))) < latest_ver
        return True
    if channel == "edge":
        lm = g.EDGE_TAG_RE.match(latest_tag)
        if not lm:
            return False
        latest_key = tuple(int(x) for x in lm.groups())
        if current_tag and (m := g.EDGE_TAG_RE.match(current_tag)):
            cur_key = tuple(int(x) for x in m.groups())
            return cur_key < latest_key
        return True
    return False


def ls_remote(engine_dir: Path, timeout: float = CHECK_TIMEOUT) -> tuple[dict[str, str], str] | None:
    """Query origin's tags and heads with a timeout. Returns None on any error."""
    try:
        r = _git_run(["ls-remote", "--tags", "--heads", "origin"], cwd=engine_dir, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return parse_ls_remote(r.stdout)


def _cache_path(g) -> Path:
    return Path(g.STATE_DIR) / CACHE_NAME


def _read_cache(g) -> dict | None:
    path = _cache_path(g)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if g.state_newer(path, data):
        return None
    return data


def _atomic_write_json(g, path: Path, payload: dict) -> None:
    if path.exists() and g.state_newer(path):
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(g.stamped(payload), f, indent=2)
                f.write("\n")
            g.sibling_module("grove_fs").replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError:
        pass


def _write_cache(g, channel: str, origin: str, latest: str, latest_sha: str) -> None:
    _atomic_write_json(g, _cache_path(g), {
        "channel": channel,
        "origin": origin,
        "latest": latest,
        "latest_sha": latest_sha,
        "checked_at": time.time(),
    })


def _pending_path(g, engine_dir: Path) -> Path:
    key = hashlib.sha256(os.path.realpath(engine_dir).encode("utf-8")).hexdigest()[:12]
    return Path(g.STATE_DIR) / f"{PENDING_PREFIX}{key}.json"


def _read_pending(g, engine_dir: Path) -> dict | None:
    path = _pending_path(g, engine_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if g.state_newer(path, data):
        return None
    if data.get("engine") != os.path.realpath(engine_dir):
        return None
    return data


def _write_pending(g, engine_dir: Path, data: dict) -> None:
    _atomic_write_json(g, _pending_path(g, engine_dir), data)


def _clear_pending(g, engine_dir: Path) -> None:
    path = _pending_path(g, engine_dir)
    if path.exists() and g.state_newer(path):
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _origin_url(g, engine_dir: Path) -> str:
    return g.git_out("remote", "get-url", "origin", cwd=engine_dir) if (engine_dir / ".git").exists() else ""


def check_update(g, *, max_age: float = 0, write_cache: bool = False) -> dict | None:
    """Check whether an engine update (or held tag mismatch) is available.
    Returns {"mode", "channel", "current", "latest"} or None."""
    if g.engine_submodule_pin():
        return None
    engine_dir = Path(g.ENGINE_HOME)
    held = g.PACK_ENGINE["tag"]
    if held:
        if not (engine_dir / ".git").exists():
            return None
        running = g.git_out("rev-parse", "HEAD", cwd=engine_dir)
        want = g.git_out("rev-parse", "--verify", "--quiet", f"refs/tags/{held}^{{commit}}", cwd=engine_dir)
        if running and running != want:
            cur = g.engine_release(engine_dir) or running[:7]
            return {"mode": "tag", "channel": None, "current": cur, "latest": held}
        return None
    channel = g.PACK_ENGINE["channel"]
    if not channel or not (engine_dir / ".git").exists():
        return None
    origin = _origin_url(g, engine_dir)
    if not origin:
        return None
    current_sha = g.git_out("rev-parse", "HEAD", cwd=engine_dir)
    current_tag = g.engine_release(engine_dir)
    latest_tag = ""
    latest_sha = ""
    used_cache = False
    if max_age > 0:
        cached = _read_cache(g)
        if (
            cached
            and cached.get("channel") == channel
            and cached.get("origin") == origin
            and (time.time() - float(cached.get("checked_at", 0))) < max_age
        ):
            used_cache = True
            latest_tag = str(cached.get("latest") or "")
            latest_sha = str(cached.get("latest_sha") or "")
            if not latest_tag:
                return None
    if not used_cache:
        found = ls_remote(engine_dir, timeout=CHECK_TIMEOUT)
        if found is None:
            if write_cache:
                _write_cache(g, channel, origin, "", "")
            return None
        remote_tags, edge_head = found
        picked = latest_for_channel(g, remote_tags, channel, edge_head)
        if not picked:
            if write_cache:
                _write_cache(g, channel, origin, "", "")
            return None
        latest_tag, latest_sha = picked
        if write_cache:
            _write_cache(g, channel, origin, latest_tag, latest_sha)
    if is_newer(g, channel, current_tag or None, current_sha, latest_tag, latest_sha, engine_dir):
        return {"mode": "channel", "channel": channel, "current": current_tag or current_sha[:7], "latest": latest_tag}
    return None


def status_summary(g) -> dict:
    """Live, read-only status summary for `grove setup status` (never writes cache)."""
    channel = g.PACK_ENGINE["channel"]
    engine_dir = Path(g.ENGINE_HOME)
    current_tag = g.engine_release(engine_dir)
    current_sha = g.git_out("rev-parse", "HEAD", cwd=engine_dir) if (engine_dir / ".git").exists() else ""
    out = {"channel": channel, "current": current_tag or current_sha[:7], "latest": "", "newer": False, "error": False}
    if not channel or g.engine_submodule_pin() or not (engine_dir / ".git").exists():
        out["error"] = True
        return out
    origin = _origin_url(g, engine_dir)
    if not origin:
        out["error"] = True
        return out
    found = ls_remote(engine_dir, timeout=CHECK_TIMEOUT)
    if found is None:
        out["error"] = True
        return out
    remote_tags, edge_head = found
    picked = latest_for_channel(g, remote_tags, channel, edge_head)
    if not picked:
        return out
    latest_tag, latest_sha = picked
    out["latest"] = latest_tag
    out["newer"] = is_newer(g, channel, current_tag or None, current_sha, latest_tag, latest_sha, engine_dir)
    return out


def validate_engine_checkout(g) -> Path:
    """Validate that ENGINE_DIR is a clean, standalone checkout suitable for `grove update`."""
    engine_dir = Path(g.ENGINE_DIR)
    if not (engine_dir / ".git").exists():
        raise g.Fail(f"Engine at {engine_dir} is not a git checkout, so grove update cannot change it.")
    if g.engine_submodule_pin():
        raise g.Fail(
            f"This pack pins {engine_dir} as a git submodule. To update a submodule, bump its pin in the pack "
            f"(or switch the pack to follow a channel: see README: Moving from a submodule)."
        )
    if os.path.realpath(engine_dir) != os.path.realpath(g.ENGINE_HOME):
        raise g.Fail(
            f"Running from {engine_dir}, not the installed engine home {g.ENGINE_HOME}. "
            f"Run the installed `grove update` instead."
        )
    if (engine_dir / ".git").is_file():
        raise g.Fail(f"{engine_dir} is a git worktree, not a standalone checkout. Run the installed `grove update`.")
    if not _origin_url(g, engine_dir):
        raise g.Fail(f"{engine_dir} has no 'origin' remote.")
    if g.git_out("status", "--porcelain", cwd=engine_dir):
        raise g.Fail(
            f"{engine_dir} has uncommitted changes. Clean or discard them before running grove update "
            f"(engine changes belong in a worktree of the engine repo)."
        )
    if g.git_out("rev-list", "-n", "1", "HEAD", "--not", "--remotes", cwd=engine_dir):
        raise g.Fail(
            f"{engine_dir} has commits not on any remote branch. Move them to a worktree of the engine repo "
            f"before running grove update."
        )
    return engine_dir


def needs_reinstall(g, engine_dir: Path, old_sha: str, new_sha: str) -> list[str]:
    """Reasons the editable tool install should be reinstalled after moving old_sha -> new_sha."""
    reasons: list[str] = []
    r = _git_run(["diff", "--name-only", old_sha, new_sha, "--", "pyproject.toml", "constraints.txt", "uv.lock"], cwd=engine_dir)
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            name = line.strip()
            if name:
                reasons.append(f"{name} changed")
    _, _, dep_warning = g.dependency_drift("textual")
    if dep_warning:
        reasons.append(dep_warning)
    return reasons


def _reinstall_cmd(engine_dir: Path) -> list[str]:
    cmd = ["uv", "tool", "install", "--editable", "--reinstall", str(engine_dir)]
    constraints = engine_dir / "constraints.txt"
    if constraints.is_file():
        cmd += ["--constraints", str(constraints)]
    return cmd


def _reinstall_display(engine_dir: Path) -> str:
    constraints = engine_dir / "constraints.txt"
    base = f'uv tool install --editable --reinstall "{engine_dir}"'
    return f'{base} --constraints "{constraints}"' if constraints.is_file() else base


def _gh_release_notes(g, slug: str, tag: str, cwd: Path) -> dict | None:
    code, out = g.gh_run(["release", "view", tag, "-R", slug, "--json", "tagName,name,body,url"], cwd=cwd)
    if code != 0 or not out.strip():
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _intermediate_tags(g, engine_dir: Path, old_sha: str, new_sha: str, target_tag: str, channel: str) -> list[str]:
    r = _git_run(["tag", "--merged", new_sha, "--no-merged", old_sha], cwd=engine_dir)
    if r.returncode != 0:
        return [target_tag]
    use_edge = channel == "edge"
    matched = []
    for raw in r.stdout.splitlines():
        t = raw.strip()
        if not t:
            continue
        if use_edge:
            if m := g.EDGE_TAG_RE.match(t):
                matched.append((tuple(int(x) for x in m.groups()), t))
        else:
            if m := g.STABLE_TAG_RE.match(t):
                matched.append(((int(m.group(1)), int(m.group(2)), int(m.group(3))), t))
    matched.sort()
    tags = [t for _, t in matched]
    if target_tag not in tags:
        tags.append(target_tag)
    if len(tags) > RELEASE_NOTES_CAP:
        tags = tags[-RELEASE_NOTES_CAP:]
    return tags


def release_notes(g, engine_dir: Path, old_sha: str, new_sha: str, old_rel: str, target_tag: str, channel: str) -> str:
    """Format what changed between old_sha and new_sha using gh release notes, else git log."""
    is_rollback = _git_run(["merge-base", "--is-ancestor", new_sha, old_sha], cwd=engine_dir).returncode == 0
    is_forward = not is_rollback and _git_run(["merge-base", "--is-ancestor", old_sha, new_sha], cwd=engine_dir).returncode == 0
    slug = g.engine_github_repo(engine_dir) if g.gh_exe() else None
    if slug:
        tags = _intermediate_tags(g, engine_dir, old_sha, new_sha, target_tag, channel) if is_forward else [target_tag]
        sections = []
        for tag in tags:
            data = _gh_release_notes(g, slug, tag, engine_dir)
            if not data:
                continue
            title = data.get("name") or data.get("tagName") or tag
            body = (data.get("body") or "").strip()
            url = (data.get("url") or "").strip()
            head = f"{title} ({url})" if url else title
            sections.append(f"{head}\n{body}" if body else head)
        if sections:
            label = f"Release notes for {target_tag}:" if is_rollback else "What changed:"
            return label + "\n\n" + "\n\n".join(sections)
    # Fallback to git log
    rng = f"{new_sha}..{old_sha}" if is_rollback else f"{old_sha}..{new_sha}"
    r = _git_run(["log", "--format=  - %s (%h)", "-n", str(LOG_CAP + 1), rng], cwd=engine_dir)
    lines = [l for l in r.stdout.splitlines() if l.strip()] if r.returncode == 0 else []
    if not lines:
        return f"Moved {old_rel or old_sha[:7]} -> {target_tag}."
    more = ""
    if len(lines) > LOG_CAP:
        more = f"\n  ... and {len(lines) - LOG_CAP} more"
        lines = lines[:LOG_CAP]
    header = (
        f"Rolled back {old_rel or old_sha[:7]} -> {target_tag} (commits no longer included):"
        if is_rollback
        else f"What changed ({old_rel or old_sha[:7]} -> {target_tag}):"
    )
    return header + "\n" + "\n".join(lines) + more


def _cmd_check(g) -> int:
    channel = g.PACK_ENGINE["channel"]
    held = g.PACK_ENGINE["tag"]
    rel = g.engine_release(Path(g.ENGINE_HOME)) or "untagged"
    if not channel and not held:
        raise g.Fail(
            'This pack does not set "engine" in pack.json (e.g. {"channel": "stable"} or {"tag": "v1.2.1"}). '
            "Use --to <tag> to check out a specific release."
        )
    if held:
        upd = check_update(g, max_age=0, write_cache=False)
        if upd:
            print(f"{rel} (held at {held} in pack.json) — run `grove update` to move to {held}.")
        else:
            print(f"{rel} (held at {held} in pack.json, up to date).")
        return 0
    summary = status_summary(g)
    if summary["newer"]:
        print(f"{summary['current']} (channel: {channel}) — newer release available: {summary['latest']}. Run `grove update`.")
    elif summary["error"]:
        raise g.Fail(f"{summary['current']} (channel: {channel}) — could not check origin for newer releases.")
    else:
        print(f"{summary['current']} (channel: {channel}, up to date).")
    return 0


def _swap_capable() -> bool:
    """True when this grove runs from a uv tool environment on Windows: the reinstall removes the
    environment it runs from, which Windows refuses (GH-223), so it is done by a helper after this exits."""
    return os.name == "nt" and (Path(sys.prefix) / "uv-receipt.toml").is_file()


def _swap_prepare(g, engine_dir: Path, state: dict) -> dict:
    """Before anything moves: find what runs from grove's environment, refuse when it is the person's own,
    stop the bridge service grove set up (state["restart_bridge"] says to start it again), return the plan."""
    ws = g.sibling_module("grove_winswap")
    uv = shutil.which("uv")
    if not uv:
        raise g.Fail(f"uv is not on PATH, so grove could not reinstall itself. Run:\n  {_reinstall_display(engine_dir)}")
    base = getattr(sys, "_base_executable", "") or ""
    env_dir = os.path.realpath(sys.prefix)
    if not base or not Path(base).is_file() or ws.under(os.path.realpath(base), env_dir):
        raise g.Fail("Could not find the Python that grove's environment is built on, so the reinstall cannot "
                     f"be handed over. Nothing was changed. Run:\n  {_reinstall_display(engine_dir)}")
    bin_dir = subprocess.run([uv, "tool", "dir", "--bin"], capture_output=True, text=True, errors="replace").stdout.strip()
    shims = [str(Path(bin_dir) / "grove.exe")] if bin_dir else []
    try:
        plan = ws.classify(ws.processes(), env_dir, shims, os.getpid(), ws.task_installed())
    except (OSError, ValueError) as e:
        raise g.Fail(f"Could not tell what is running from grove's environment ({e}). Nothing was changed.")
    if plan["others"]:
        lines = "\n".join(f"  {ws.describe(p)}" for p in plan["others"])
        raise g.Fail(
            "These are running from grove's own environment, and Windows cannot replace it while they run:\n"
            f"{lines}\nClose them and run `grove update` again. Nothing was stopped and nothing was changed."
        )
    if plan["bridge_above"]:
        raise g.Fail(
            "This command was started by the bridge service (" + ws.describe(plan["bridge_above"][0]) + "), and stopping "
            "the bridge for the reinstall would stop this command with it. Run `grove update` from a terminal the bridge "
            "did not start (open a new one on the machine). Nothing was stopped and nothing was changed."
        )
    if plan["bridge"]:
        g.step("Stopping the bridge service for the reinstall")
        state["restart_bridge"] = True
        left = ws.stop_bridge(env_dir, shims, str(engine_dir), os.getpid())
        if left:
            lines = "\n".join(f"  {ws.describe(p)}" for p in left)
            raise g.Fail(f"Could not stop the bridge service; still running:\n{lines}\n"
                         "If the logon task needs an elevated shell to stop, run this from one. Nothing was changed.")
    return {"uv": uv, "base": base, "env": env_dir, "bin": bin_dir, "self_chain": plan["mine"]}


def _dependency_modules(engine_dir: Path) -> list[str]:
    """The import names of the engine's dependencies (they equal the distribution names for the ones grove has)."""
    try:
        import tomllib
        deps = tomllib.loads((engine_dir / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
        return [m.group(0).replace("-", "_") for d in deps if (m := re.match(r"[A-Za-z0-9_.-]+", d))]
    except Exception:  # noqa: BLE001
        return []


def _swap_hand_over(g, engine_dir: Path, swap: dict, state: dict, new_sha: str, reasons: list[str], restore_sha: str = "") -> str:
    """Start the helper that replaces the environment once this command has exited; returns what to tell the person."""
    ws = g.sibling_module("grove_winswap")
    log = Path(g.STATE_DIR) / "engine-update.log"
    pending = _pending_path(g, engine_dir)
    constraints = engine_dir / "constraints.txt"
    uv_cmd = [swap["uv"], "tool", "install", "--editable", "--force", str(engine_dir)]
    if constraints.is_file():
        uv_cmd += ["--constraints", str(constraints)]
    grove_py = str(engine_dir / "grove.py")
    ws.spawn_helper({
        "python": swap["base"], "env": swap["env"], "uv": uv_cmd, "cwd": str(engine_dir),
        "verify": [sys.executable, grove_py, "--version"], "imports": _dependency_modules(engine_dir), "setup": [sys.executable, grove_py, "setup", "install"],
        "wait_pids": swap["self_chain"], "log": str(log), "to_sha": new_sha, "restore_sha": restore_sha,
        "pending": str(pending) if pending.is_file() else "", "restart_bridge": bool(state.get("restart_bridge")),
    })
    state["handed_off"] = True
    again = " The bridge service is started again there." if state.get("restart_bridge") else ""
    return (f"Reinstalling the grove command ({', '.join(reasons[:3])}): Windows will not replace it while this command runs, "
            f"so it finishes in the background in a few seconds, then runs grove setup install.{again} Until then `grove` may "
            f"not answer; if the new version fails to install the old one is put back. What happened: {log}")


def main(g, a) -> int:
    state: dict = {}
    try:
        return _main(g, a, state)
    except BaseException:
        if state.get("restart_bridge") and not state.get("handed_off"):
            ok, out = g.sibling_module("grove_winswap").start_bridge()
            if not ok:
                g.note(f"The bridge service could not be started again ({out}): run `grove bridge restart`.")
        raise


def _main(g, a, state: dict) -> int:
    if getattr(a, "check", False):
        return _cmd_check(g)

    to_arg = getattr(a, "to", None)
    channel = g.PACK_ENGINE["channel"]
    held = g.PACK_ENGINE["tag"]
    if not to_arg and not channel and not held:
        raise g.Fail(
            'This pack does not set "engine" in pack.json (e.g. {"channel": "stable"} or {"tag": "v1.2.1"}). '
            "Pass --to <tag> or configure \"engine\" in pack.json."
        )

    engine_dir = validate_engine_checkout(g)
    old_sha = g.git_out("rev-parse", "HEAD", cwd=engine_dir)
    old_rel = g.engine_release(engine_dir)
    origin = _origin_url(g, engine_dir)

    g.step("Fetching engine releases")
    remote_info = ls_remote(engine_dir, timeout=FETCH_TIMEOUT)
    if remote_info is None:
        raise g.Fail(f"Could not reach origin ({origin}) to read release tags.")
    remote_tags, edge_head = remote_info

    remote_latest: tuple[str, str] | None = None
    if channel:
        remote_latest = latest_for_channel(g, remote_tags, channel, edge_head)

    if to_arg:
        target_tag = normalize_tag(g, to_arg)
    elif held:
        target_tag = held
    else:
        if not remote_latest:
            raise g.Fail(f"No {channel} release tags found on origin.")
        target_tag = remote_latest[0]

    if target_tag not in remote_tags:
        raise g.Fail(f"Release tag {target_tag} was not found on origin.")

    fetch_r = _git_run(["fetch", "--tags", "--force", "origin"], cwd=engine_dir, timeout=FETCH_TIMEOUT)
    if fetch_r.returncode != 0:
        msg = (fetch_r.stderr or fetch_r.stdout).strip()
        raise g.Fail(f"git fetch --tags --force origin failed: {msg}")

    new_sha = g.git_out("rev-parse", "--verify", "--quiet", f"refs/tags/{target_tag}^{{commit}}", cwd=engine_dir)
    if not new_sha:
        raise g.Fail(f"Release tag {target_tag} was not found on origin.")
    if new_sha != remote_tags[target_tag]:
        raise g.Fail(f"Release tag {target_tag} on origin ({remote_tags[target_tag][:7]}) did not match fetched tag.")

    swap: dict | None = None
    restore_sha = ""
    pending = _read_pending(g, engine_dir)
    real_engine = os.path.realpath(engine_dir)

    if old_sha == new_sha:
        pending_for_here = pending if (pending and pending.get("to_sha") == new_sha) else None
        reinstall_reasons = (
            list(pending_for_here.get("reinstall_reasons") or [])
            if (pending_for_here and pending_for_here.get("reinstall"))
            else []
        )
        _, _, dep_warning = g.dependency_drift("textual")
        if dep_warning and dep_warning not in reinstall_reasons:
            reinstall_reasons.append(dep_warning)
        need_setup = bool(pending_for_here and pending_for_here.get("setup")) or bool(reinstall_reasons)
        restore_sha = (pending_for_here or {}).get("installed_sha") or ""
        if reinstall_reasons and _swap_capable():
            swap = _swap_prepare(g, engine_dir, state)
        if not reinstall_reasons and not need_setup:
            if pending:
                _clear_pending(g, engine_dir)
            if channel and remote_latest:
                _write_cache(g, channel, origin, remote_latest[0], remote_latest[1])
            g.ok(f"Already on {target_tag}" + (f" (channel: {channel})" if channel and not to_arg else "") + ".")
            return 0
        orig_sha = pending_for_here["from_sha"] if pending_for_here and pending_for_here.get("from_sha") else old_sha
        orig_rel = pending_for_here.get("from_rel", old_rel) if pending_for_here else old_rel
        pending_data = dict(pending_for_here) if pending_for_here else None
    else:
        if channel == "edge" and not (to_arg or held or pending) and _git_run(["merge-base", "--is-ancestor", new_sha, old_sha], cwd=engine_dir).returncode == 0:
            # With no tag at edge's head the newest tag by number can be an old one this checkout already contains.
            g.ok(f"Already up to date ({old_rel or old_sha[:7]} contains {target_tag}).")
            return 0
        if pending and pending.get("to_sha") == old_sha:
            installed_sha = pending.get("installed_sha") or (
                pending["from_sha"] if pending.get("reinstall") and pending.get("from_sha") else old_sha
            )
            orig_sha = pending.get("from_sha") or old_sha
            orig_rel = pending.get("from_rel", old_rel)
        else:
            installed_sha = old_sha
            orig_sha = old_sha
            orig_rel = old_rel
        reinstall_reasons = needs_reinstall(g, engine_dir, installed_sha, new_sha)
        restore_sha = installed_sha
        if reinstall_reasons and _swap_capable():
            swap = _swap_prepare(g, engine_dir, state)

        g.step(f"Checking out {target_tag}")
        co_r = _git_run(["checkout", "--detach", f"refs/tags/{target_tag}"], cwd=engine_dir)
        if co_r.returncode != 0:
            msg = (co_r.stderr or co_r.stdout).strip()
            raise g.Fail(f"Could not check out {target_tag}: {msg}")
        pending_data = {
            "engine": real_engine,
            "from_sha": orig_sha,
            "from_rel": orig_rel,
            "installed_sha": installed_sha,
            "to_sha": new_sha, "restore_sha": restore_sha,
            "to_tag": target_tag,
            "reinstall": bool(reinstall_reasons),
            "reinstall_reasons": reinstall_reasons,
            "setup": True,
        }
        _write_pending(g, engine_dir, pending_data)
        need_setup = True
        g.ok(f"Checked out {target_tag} ({old_rel or old_sha[:7]} -> {target_tag}).")

    handed_off = False
    if reinstall_reasons and swap:
        handed_off = _swap_hand_over(g, engine_dir, swap, state, new_sha, reinstall_reasons, restore_sha)
    elif reinstall_reasons:
        g.step("Reinstalling grove command (" + ", ".join(reinstall_reasons[:3]) + ")")
        uv = shutil.which("uv")
        if not uv:
            raise g.Fail(
                f"uv is not on PATH, so grove could not reinstall itself. Run:\n  {_reinstall_display(engine_dir)}"
            )
        cmd = [uv, *_reinstall_cmd(engine_dir)[1:]]
        ri_r = subprocess.run(cmd, cwd=engine_dir, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if ri_r.returncode != 0:
            msg = (ri_r.stderr or ri_r.stdout).strip()
            raise g.Fail(
                f"Reinstall failed: {msg}\nRun manually:\n  {_reinstall_display(engine_dir)}"
            )
        if pending_data is not None:
            pending_data["installed_sha"] = new_sha
            pending_data["reinstall"] = False
            pending_data["reinstall_reasons"] = []
            _write_pending(g, engine_dir, pending_data)
        g.ok("Reinstalled grove command.")

    if need_setup and not handed_off:
        g.step("Running grove setup install")
        si_r = subprocess.run(
            [sys.executable, str(engine_dir / "grove.py"), "setup", "install"],
            cwd=engine_dir,
            stdin=subprocess.DEVNULL,
            capture_output=False,
        )
        if si_r.returncode != 0:
            raise g.Fail(f"grove setup install exited with {si_r.returncode}.")

    if not handed_off:
        _clear_pending(g, engine_dir)
    if channel and remote_latest:
        _write_cache(g, channel, origin, remote_latest[0], remote_latest[1])

    print()
    if handed_off:
        if orig_sha != new_sha:
            print(release_notes(g, engine_dir, orig_sha, new_sha, orig_rel, target_tag, channel))
            print()
        g.note(handed_off)
    elif orig_sha != new_sha:
        print(release_notes(g, engine_dir, orig_sha, new_sha, orig_rel, target_tag, channel))
    elif old_sha != new_sha:
        print(release_notes(g, engine_dir, old_sha, new_sha, old_rel, target_tag, channel))
    else:
        g.ok(f"Repaired grove install on {target_tag}.")

    if to_arg:
        if channel and remote_latest and target_tag != remote_latest[0]:
            print()
            g.note(
                f"Note: the pack follows the {channel} channel ({remote_latest[0]} is latest). "
                f"The next `grove update` will move back to {remote_latest[0]}. "
                f'To stay on {target_tag}, set "engine": {{"tag": "{target_tag}"}} in pack.json.'
            )
        elif held and target_tag != held:
            print()
            g.note(
                f"Note: pack.json holds this pack at {held}. "
                f"The next `grove update` will move back to {held}. "
                f'To stay on {target_tag}, update "engine": {{"tag": "{target_tag}"}} in pack.json.'
            )
    return 0
