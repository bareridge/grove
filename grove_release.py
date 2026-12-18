"""grove release: cut a release of any repo grove manages, driven by the repo's `release` policy.

    grove release [<repo>] [<version>|patch|minor|major] [--dry-run] [--hold <PR#,...>] [--restart]

1. Plan     the last release tag, the PRs merged since (title, labels, linked issue), the next version
            (+0.0.1 unless minor, major or a version is asked for).
2. Prepare  a branch of its own: the version set in every version file, the repo's `prepare`
            commands, release notes written from the PRs.
3. Release PR  into the stable branch; its body is the notes plus a test list, a box per PR.
This is the first part: plan, --dry-run, prepare and the release PR. Merging, tagging, publishing,
downstream pins and the announcement are later parts; the policy already accepts their keys.

It stops where a person must act (the merge) or a step fails, and runs again from
there: its progress is kept in ~/.grove/release/<repo>.json. A repo with no `release` policy gets
the defaults detected from its manifests and its default branch. Nothing happens until it is run.

The policy (`grove policy <repo> --set release='<json>'`, or `none`):

    {"stable": "main", "from": "edge", "versionFiles": ["pyproject.toml"], "prepare": ["uv lock"],
     "tag": "v{version}", "preRelease": "{version}-edge.0",
     "downstream": [{"repo": "app", "pin": "package.json", "prepare": ["bun install"]}],
     "announce": "notify"}
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

RELEASE_KEYS = ("stable", "from", "versionFiles", "prepare", "tag", "preRelease", "downstream", "announce")
MANIFESTS = ("pyproject.toml", "package.json", "Cargo.toml", "build.gradle", "build.gradle.kts")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")
BREAKING_LABELS = ("breaking", "breaking-change", "major")
FEATURE_LABELS = ("feature", "enhancement", "feat", "minor")
SECTIONS = (("Breaking changes", BREAKING_LABELS), ("Features", FEATURE_LABELS),
            ("Fixes", ("bug", "fix", "bugfix")), ("Other changes", ()))
USERSPACE_LABELS = ("userspace", "userspace-change")


class ReleaseError(Exception):
    """A refusal or a failed step: printed, exit 1. Progress so far is kept; running again resumes."""


# --- the policy -----------------------------------------------------------------

def parse_policy_value(v: str) -> dict | None:
    """--set release=<json>: the section as a dict, or None for none (or empty)."""
    v = v.strip()
    if v.lower() in ("", "none", "null"):
        return None
    try:
        raw = json.loads(v)
    except ValueError as e:
        raise ValueError(f"release is a JSON object (or none): {e}") from None
    problems = validate(raw)
    if problems:
        raise ValueError("; ".join(problems))
    return raw


def validate(raw) -> list[str]:
    """What is wrong with a release section, one line each; [] when it is fine."""
    if not isinstance(raw, dict):
        return ["release is an object"]
    out = [f"unknown key '{k}' (one of {', '.join(RELEASE_KEYS)})" for k in raw if k not in RELEASE_KEYS]
    for k in ("stable", "from", "tag", "preRelease", "announce"):
        if k in raw and raw[k] is not None and not isinstance(raw[k], str):
            out.append(f"'{k}' is a string")
    for k in ("versionFiles", "prepare"):
        if k in raw and not (isinstance(raw[k], list) and all(isinstance(x, str) for x in raw[k])):
            out.append(f"'{k}' is a list of strings")
    if isinstance(raw.get("tag"), str) and "{version}" not in raw["tag"]:
        out.append("'tag' must contain {version}")
    if isinstance(raw.get("preRelease"), str) and "{version}" not in raw["preRelease"]:
        out.append("'preRelease' must contain {version}")
    d = raw.get("downstream", [])
    if not isinstance(d, list):
        out.append("'downstream' is a list")
    else:
        for i, x in enumerate(d):
            if not (isinstance(x, dict) and isinstance(x.get("repo"), str) and isinstance(x.get("pin"), str)):
                out.append(f"downstream[{i}] needs a 'repo' and a 'pin' file")
            elif "prepare" in x and not (isinstance(x["prepare"], list) and all(isinstance(p, str) for p in x["prepare"])):
                out.append(f"downstream[{i}].prepare is a list of strings")
    return out


def detect_version_files(root: Path, source=None) -> list[str]:
    """The common manifests that carry a version, in root; or, with source (a function giving a root
    file's text, or None when it is not there), in what source reads: the branch being released."""
    found = []
    for name in MANIFESTS:
        if source is not None:
            text = source(name)
            if text is not None and version_in(name, text) is not None:
                found.append(name)
        elif (root / name).is_file() and read_version(root / name) is not None:
            found.append(name)
    return found


def normalize(raw: dict | None, default_branch: str, root: Path | None = None, source=None) -> dict:
    """The release section with every default filled in. A repo with none works: the stable branch is
    its default branch, released from itself, the version files are the manifests found."""
    raw = raw if isinstance(raw, dict) else {}
    stable = raw.get("stable") or default_branch or "main"
    files = raw.get("versionFiles")
    if files is None:
        files = detect_version_files(root, source) if (root or source) else []
    return {
        "stable": stable,
        "from": raw.get("from") or stable,
        "versionFiles": list(files),
        "prepare": list(raw.get("prepare") or []),
        "tag": raw.get("tag") or "v{version}",
        "preRelease": raw.get("preRelease") or None,
        "downstream": [dict(x, prepare=list(x.get("prepare") or [])) for x in raw.get("downstream") or []],
        "announce": raw.get("announce") or None,
    }


# --- versions -------------------------------------------------------------------

def parse_version(v: str) -> tuple[int, int, int]:
    m = VERSION_RE.match(v.strip().lstrip("v"))
    if not m:
        raise ReleaseError(f"'{v}' is not a version (X.Y.Z)")
    return int(m[1]), int(m[2]), int(m[3])


def bump_version(current: str, kind: str) -> str:
    """patch, minor or major from current (a pre-release suffix is dropped first); or an explicit X.Y.Z."""
    if kind not in ("patch", "minor", "major"):
        parse_version(kind)
        return kind.lstrip("v")
    major, minor, patch = parse_version(current)
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[kind]


def tag_for(policy: dict, version: str) -> str:
    return policy["tag"].replace("{version}", version)


def version_from_tag(policy: dict, tag: str) -> str | None:
    pre, _, post = policy["tag"].partition("{version}")
    if not (tag.startswith(pre) and tag.endswith(post)):
        return None
    v = tag[len(pre):len(tag) - len(post) if post else None]
    m = VERSION_RE.match(v)
    return v if m and not m[4] else None  # X.Y.Z only: an edge pre-release tag is not a release


_TOML_VERSION = re.compile(r'^(\s*version\s*=\s*)(["\'])([^"\']+)\2', re.M)


def json_top_version(text: str):
    """(start, end) of the string value of the top-level "version" key of a JSON object, or None: a
    "version" nested in another object (a config section) is not the package's own."""
    depth, i, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        if c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if depth == 1 and text[i + 1:j] == "version":
                m = re.compile(r'\s*:\s*"([^"\\]*)"').match(text, j + 1)
                if m:
                    return m.start(1), m.end(1)
            i = j
        i += 1
    return None


def write_text(path: Path, text: str) -> None:
    """Write text exactly (no newline translation); Path.write_text only takes newline= from Python 3.10."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
_GRADLE_VERSION = re.compile(r'^(\s*version\s*=?\s*)(["\'])([^"\']+)\2', re.M)


def _table_span(text: str, headers: tuple[str, ...]) -> tuple[int, int] | None:
    """The span of the first TOML table among headers ([project], [package])."""
    for h in headers:
        m = re.search(rf"^\[{re.escape(h)}\]\s*$", text, re.M)
        if m:
            nxt = re.search(r"^\[", text[m.end():], re.M)
            return m.end(), m.end() + nxt.start() if nxt else len(text)
    return None


def _find(name: str, text: str):
    """(start, end) of the file's own version in text, or None."""
    if name.endswith(".json"):
        return json_top_version(text)
    if name.endswith(".toml"):
        span = _table_span(text, ("project", "package", "tool.poetry"))
        m = _TOML_VERSION.search(text, *span) if span else None
    elif name.endswith((".gradle", ".kts")):
        m = _GRADLE_VERSION.search(text)
    else:
        m = _TOML_VERSION.search(text)
    return (m.start(3), m.end(3)) if m else None


def version_in(name: str, text: str) -> str | None:
    hit = _find(name, text)
    return text[hit[0]:hit[1]] if hit else None


def read_text(path: Path) -> str:
    """The file's text exactly as stored (no newline translation, so CRLF files stay CRLF)."""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def read_version(path: Path) -> str | None:
    try:
        return version_in(path.name, read_text(path))
    except OSError:
        return None


def set_version(path: Path, new: str) -> str | None:
    """Write new as the file's version; the old one, or None when the file has none."""
    text = read_text(path)
    hit = _find(path.name, text)
    if not hit:
        return None
    write_text(path, text[:hit[0]] + new + text[hit[1]:])
    return text[hit[0]:hit[1]]


def replace_pin(path: Path, names: list[str], old_tag: str | None, new_tag: str) -> int:
    """Move a downstream's pin: on every line that names the upstream repo (any of names), the old tag
    (or, with none known, any X.Y.Z tag after a '#', '@' or '/') becomes new_tag. How many lines changed."""
    lines = read_text(path).splitlines(keepends=True)
    changed = 0
    for i, line in enumerate(lines):
        if not any(n.lower() in line.lower() for n in names):
            continue
        if old_tag and old_tag in line:
            new = line.replace(old_tag, new_tag)
        else:
            new = re.sub(r"(?<=[#@/=])v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", new_tag, line, count=1)
        if new != line:
            lines[i] = new
            changed += 1
    if changed:
        write_text(path, "".join(lines))
    return changed


# --- the PRs, the notes, the test list -----------------------------------------------

PR_REF_RE = re.compile(r"Merge pull request #(\d+)|\(#(\d+)\)\s*$")
CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
TEST_LINE_RE = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?(?:tests?|tested|testing|how (?:it was )?tested)(?:\*\*)?\s*[:\-]\s*(.+?)\s*$", re.I | re.M)


def pr_numbers(subjects: list[str]) -> list[int]:
    """PR numbers from commit subjects (merge commits and squash merges), oldest first, no repeats."""
    out: list[int] = []
    for s in subjects:
        m = PR_REF_RE.search(s)
        n = int(m[1] or m[2]) if m else None
        if n and n not in out:
            out.append(n)
    return out


def shape_pr(raw: dict) -> dict:
    """gh's PR JSON as the release plan holds it."""
    body = raw.get("body") or ""
    test = TEST_LINE_RE.search(body)
    return {"number": raw["number"], "title": (raw.get("title") or "").strip(), "url": raw.get("url", ""),
            "labels": [(l.get("name") if isinstance(l, dict) else str(l)).lower() for l in raw.get("labels") or []],
            "issues": sorted({int(n) for n in CLOSES_RE.findall(body)}),
            "test": test[1] if test else ""}


def section_of(pr: dict) -> str:
    for title, labels in SECTIONS:
        if labels and set(pr["labels"]) & set(labels):
            return title
    return SECTIONS[-1][0]


def release_notes(prs: list[dict], version: str, tag: str) -> str:
    """Notes from the PRs, grouped by label, a breaking or userspace change called out first."""
    out = [f"## {tag}", ""]
    callouts = [p for p in prs if set(p["labels"]) & set(BREAKING_LABELS + USERSPACE_LABELS)]
    if callouts:
        out += ["> **Heads up:** " + ", ".join(f"#{p['number']}" for p in callouts)
                + " change what people run today (breaking or userspace). Read them before updating.", ""]
    if not prs:
        out += ["No merged pull requests since the last release.", ""]
    for title, _ in SECTIONS:
        rows = [p for p in prs if section_of(p) == title]
        if rows:
            out += [f"### {title}", ""]
            out += [f"- {p['title']} (#{p['number']})" + (f", closes {', '.join('#' + str(i) for i in p['issues'])}" if p["issues"] else "")
                    for p in rows]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


BOX_RE = re.compile(r"^- \[( |x|X)\] #(\d+)\b", re.M)


def test_list(prs: list[dict], held: set[int] = frozenset()) -> str:
    """A box per PR with its own test line; a held-out PR is marked, not ticked."""
    out = ["### Tests", "", "Tick a box when that PR's change has been tested in this release. A box left empty blocks the merge "
           "unless the PR is held out (behind a flag that ships off) or `--allow-untested` is given.", ""]
    for p in prs:
        mark = " (held out)" if p["number"] in held else ""
        out.append(f"- [ ] #{p['number']} {p['title']}" + (f": {p['test']}" if p["test"] else ": no test line in the PR") + mark)
    return "\n".join(out) + "\n"


def unticked(body: str, held: set[int] = frozenset()) -> list[int]:
    """The PRs whose box is not ticked in the release PR's body and are not held out."""
    return [int(n) for box, n in BOX_RE.findall(body or "") if box == " " and int(n) not in held]


def pr_body(notes: str, prs: list[dict], held: set[int]) -> str:
    return notes + "\n" + test_list(prs, held)


# --- the run ----------------------------------------------------------------------------

class Release:
    """One run of grove release for one repo. g is the grove module (its helpers, its paths)."""

    def __init__(self, g, a):
        self.g, self.a = g, a
        self.repo, self.version_arg = self._repo_and_version()
        entry = g.find_repo(self.repo)
        if not entry:
            raise ReleaseError(f"{self.repo} is not a repo grove manages (grove policy lists them).")
        self.entry = entry
        # Where the repo's PRs live and the remote that reaches it (a fork's, not always the URL's upstream and origin).
        self.slug, self.remote = g.pr_home(self.repo)
        self.R = ["-R", self.slug] if self.slug else []  # no GitHub slug (a local origin): gh finds the repo from the clone
        self.base = Path(g.DEV_ROOT) / self.repo / "main"
        if not (self.base / ".git").exists():
            raise ReleaseError(f"{self.repo} has no base clone at {self.base}.")
        self.state_path = Path(g.STATE_DIR) / "release" / f"{self.repo}.json"
        self.state = self._load_state()
        self.policy = normalize(entry.get("release"), self._default_branch(), self.base)

    # -- plumbing
    def _repo_and_version(self) -> tuple[str, str | None]:
        """The repo and the version asked for. `grove release minor` inside a repo's folder is that repo's
        minor release (the first word is no repo, but a version); any other unknown name is refused."""
        name, version = getattr(self.a, "repo", None), getattr(self.a, "version", None)
        if name and not self.g.find_repo(name):
            if name in ("patch", "minor", "major") or VERSION_RE.match(name.lstrip("v")):
                if version:
                    raise ReleaseError(f"Two versions given ({name} and {version}): name the repo first, grove release <repo> <version>.")
                name, version = None, name
            else:
                raise ReleaseError(f"{name} is not a repo grove manages (grove policy lists them), nor a version (patch, minor, major, X.Y.Z).")
        if name:
            return name, version
        here = Path.cwd().resolve()
        dev = Path(self.g.DEV_ROOT).resolve()
        try:
            return here.relative_to(dev).parts[0], version
        except (ValueError, IndexError):
            raise ReleaseError("Name the repo: grove release <repo> (or run it inside one's folder).") from None

    def _load_state(self) -> dict:
        if getattr(self.a, "restart", False) or not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self, **kw) -> None:
        self.state.update(kw)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def done(self, step: str) -> bool:
        return step in self.state.get("done", [])

    def mark(self, step: str) -> None:
        self.save(done=[*self.state.get("done", []), step])

    def git(self, *args, cwd=None, check=True) -> str:
        r = subprocess.run(["git", *args], cwd=cwd or self.base, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode and check:
            raise ReleaseError(f"git {' '.join(args)} failed: {(r.stderr or r.stdout).strip().splitlines()[-1:] or r.returncode}")
        return r.stdout.strip()

    def gh_json(self, *args):
        data, why = self.g.gh_json(list(args), cwd=self.base)
        if data is None:
            raise ReleaseError(f"gh {' '.join(args[:3])} failed: {why}")
        return data

    def shell(self, command: str, cwd: Path) -> None:
        self.g.step(f"  $ {command}")
        r = subprocess.run(command, shell=True, cwd=cwd)
        if r.returncode:
            raise ReleaseError(f"'{command}' failed (exit {r.returncode}) in {cwd}. Fix it there and run grove release {self.repo} again.")

    def _default_branch(self) -> str:
        ref = self.git("symbolic-ref", "--short", f"refs/remotes/{self.remote}/HEAD", check=False)
        return ref.split("/", 1)[1] if "/" in ref else "main"

    # -- 1. plan
    def last_tag(self) -> str | None:
        pre, _, post = self.policy["tag"].partition("{version}")
        tags = self.git("tag", "--list", f"{pre}*{post}", "--sort=-v:refname", check=False).splitlines()
        tags = [t for t in tags if version_from_tag(self.policy, t)]
        return tags[0] if tags else None

    def show(self, ref: str, name: str) -> str | None:
        """A file's text at a ref, or None when it is not there."""
        r = subprocess.run(["git", "show", f"{ref}:{name}"], cwd=self.base, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None

    def plan(self) -> dict:
        self.git("fetch", "--tags", "--quiet", self.remote)
        src = f"{self.remote}/{self.policy['from']}"
        source = self.git("rev-parse", "--verify", "--quiet", src, check=False)
        if not source:
            raise ReleaseError(f"{src} does not exist: set the release policy's 'from' (grove policy {self.repo} --set release=...).")
        # What is released is the source branch as fetched: its manifests, not the base clone's checkout.
        self.policy = normalize(self.entry.get("release"), self._default_branch(), source=lambda n: self.show(src, n))
        last = self.last_tag()
        rng = f"{last}..{src}" if last else src
        subjects = self.git("log", "--first-parent", "--format=%s", rng, check=False).splitlines()
        prs = []
        for n in pr_numbers(subjects):
            raw = self.gh_json("pr", "view", str(n), *self.R, "--json", "number,title,url,labels,body")
            prs.append(shape_pr(raw))
        current = version_from_tag(self.policy, last) if last else None
        if current is None:
            files = self.policy["versionFiles"]
            text = self.show(src, files[0]) if files else None
            current = (version_in(files[0], text) if text is not None else None) or "0.0.0"
            current = re.sub(r"-.*$", "", current)
        want = self.version_arg or "patch"  # every release is +0.0.1 unless minor, major or a version is asked for
        version = bump_version(current, want)
        if last and parse_version(version) <= parse_version(current):
            raise ReleaseError(f"{version} is not above the last release ({current}).")
        tag = tag_for(self.policy, version)
        if self.git("tag", "--list", tag, check=False):
            raise ReleaseError(f"The tag {tag} already exists.")
        return {"last": last, "current": current, "version": version, "tag": tag, "prs": prs, "range": rng,
                "source": source, "versionFiles": self.policy["versionFiles"]}

    def print_plan(self, p: dict) -> None:
        g = self.g
        g.step(f"Release plan for {self.repo}: {p['last'] or 'no release yet'} -> {p['tag']}"
               f" ({self.policy['from']} -> {self.policy['stable']})")
        for pr in p["prs"]:
            labels = f" [{', '.join(pr['labels'])}]" if pr["labels"] else ""
            issues = f" closes {', '.join('#' + str(i) for i in pr['issues'])}" if pr["issues"] else ""
            print(f"  #{pr['number']} {pr['title']}{labels}{issues}")
            print(f"      test: {pr['test'] or 'none in the PR'}")
        if not p["prs"]:
            print("  (no merged pull requests since the last release)")
        print(f"  version files: {', '.join(p['versionFiles']) or 'none found'}")
        if self.policy["prepare"]:
            print(f"  prepare: {'; '.join(self.policy['prepare'])}")
        if self.policy["downstream"]:
            print(f"  downstream: {', '.join(d['repo'] for d in self.policy['downstream'])}")

    # -- 2 and 3. prepare, the release PR
    def worktree(self, p: dict) -> Path:
        return self.base.parent / f"quick-Release{p['version']}"

    def prepare(self, p: dict, held: set[int]) -> None:
        g = self.g
        wt = self.worktree(p)
        branch = f"quick-Release{p['version']}"
        if wt.exists():
            at = self.git("rev-parse", "HEAD", cwd=wt, check=False), self.git("rev-parse", "HEAD^", cwd=wt, check=False)
            if p["source"] not in at:
                raise ReleaseError(f"{wt} is from another state of {self.policy['from']} than this plan ({p['source'][:9]}): "
                                   f"remove it (grove remove {self.repo} {wt.name} --force) and run grove release {self.repo} again.")
        else:
            self.git("worktree", "add", "-b", branch, str(wt), p["source"])
        files = p["versionFiles"]
        if not files:
            g.warn("No version files found or listed: only the tag carries the version.")
        for f in files:
            if not (wt / f).resolve().is_relative_to(wt.resolve()):
                raise ReleaseError(f"{f} leaves the release worktree (a link to a file elsewhere): grove release does not write through it.")
            if not (wt / f).is_file():
                raise ReleaseError(f"{f} is not in {self.policy['from']} (policy release.versionFiles).")
            old = set_version(wt / f, p["version"])
            if old is None:
                raise ReleaseError(f"{f} has no version to set (policy release.versionFiles).")
            g.ok(f"  {f}: {old} -> {p['version']}")
        for c in self.policy["prepare"]:
            self.shell(c, wt)
        self.git("add", "-A", cwd=wt)
        if self.git("status", "--porcelain", cwd=wt):
            rules = (g.policy(self.entry).get("commitRules") or {})
            self.git("commit", *(["-s"] if rules.get("signoff") == "required" else []), "-m", f"Release {p['tag']}", cwd=wt)
        # The same checks any push of grove's goes through: commit rules, identity, the repo's preFinish.
        rng = [f"{p['source']}..HEAD"]
        why = g.commit_rules_refusal(wt, self.repo, rng, base=p["source"][:9]) or g.identity_refusal(wt, self.repo, rng)
        if why:
            raise ReleaseError(why)
        skipped = g.run_pre_finish(self.repo, wt, bool(getattr(self.a, "skip_pre_finish", False)))
        self.git("push", "-u", self.remote, branch, cwd=wt)
        notes = release_notes(p["prs"], p["version"], p["tag"])
        body = pr_body(notes, p["prs"], held) + (f"\n{skipped}\n" if skipped else "")
        body_file = self.state_path.with_suffix(".body.md")  # a file, not --body: a multi-line argument does not survive every shell
        body_file.write_text(body, encoding="utf-8")
        # An earlier run may have opened it and failed before saving: use that PR rather than failing on a second.
        open_prs = self.gh_json("pr", "list", *self.R, "--head", branch, "--base", self.policy["stable"], "--state", "open",
                                "--json", "number,url")
        if open_prs:
            url = open_prs[0]["url"]
            code, out = g.gh_run(["pr", "edit", str(open_prs[0]["number"]), *self.R, "--body-file", str(body_file)], cwd=wt)
            if code:
                g.warn(f"The release PR's body was not updated: {out.strip()}")
        else:
            code, out = g.gh_run(["pr", "create", *self.R, "--base", self.policy["stable"], "--head", branch,
                                  "--title", f"Release {p['tag']}", "--body-file", str(body_file)], cwd=wt)
            if code:
                raise ReleaseError(f"gh pr create failed: {out.strip()}")
            url = next((l.strip() for l in out.splitlines() if l.strip().startswith("http")), "")
        number = int(url.rstrip("/").rsplit("/", 1)[-1]) if url else 0
        self.save(pr=number, pr_url=url, branch=branch, notes=notes)
        g.ok(f"Release PR: {url}")

    # -- the whole
    def run(self) -> None:
        g, a = self.g, self.a
        held = {int(x) for x in re.findall(r"\d+", getattr(a, "hold", None) or "")}
        dry = getattr(a, "dry_run", False)
        if self.state.get("plan"):
            p = self.state["plan"]
            g.step(f"{'A' if dry else 'Resuming the'} {p['tag']} release of {self.repo}"
                   f"{' is in progress' if dry else ''} (grove release {self.repo} --restart starts over).")
            if dry:
                self.print_plan(p)
                g.note(f"--dry-run: nothing changed. {self.state.get('pr_url') or 'No release PR yet.'}")
                return
        else:
            p = self.plan()
            self.print_plan(p)
            if dry:
                g.note("--dry-run: nothing changed.")
                return
            self.save(plan=p, held=sorted(held), done=[])
        if self.done("prepared"):
            g.ok(f"The release PR is open: {self.state.get('pr_url')}")
        else:
            self.prepare(p, held | set(self.state.get("held", [])))
            self.mark("prepared")
        g.note("Next: review and merge the release PR (a person's step), then tag it. grove release does not merge or tag yet.")


def main(g, a) -> int:
    try:
        Release(g, a).run()
    except (ReleaseError, g.Fail) as e:
        print(f"\033[31m{e}\033[0m" if sys.stderr.isatty() else str(e), file=sys.stderr)
        return 1
    return 0
